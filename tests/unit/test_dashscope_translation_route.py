from __future__ import annotations

import io
import json
import threading
import unittest
import urllib.error
from collections.abc import Iterator
from typing import Any

from app.engines.paraformer_qwen_mt import (
    AsrConnectConfig,
    DashScopeParaformerCodec,
    DashScopeQwenMTFlashTranslator,
    TranslationRequest,
)


class FakeResponse:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()

    def __iter__(self) -> Iterator[bytes]:
        yield b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n'
        yield b'data: {"choices":[{"delta":{"content":" world"}}]}\n'
        yield b'data: [DONE]\n'


class JsonResponse(FakeResponse):
    def __init__(self, payload: dict[str, Any]) -> None:
        super().__init__()
        self.payload = payload

    def __iter__(self) -> Iterator[bytes]:
        yield json.dumps(self.payload).encode("utf-8")


class DashScopeRouteTests(unittest.TestCase):
    def test_paraformer_codec_builds_duplex_frames_and_parses_final(self) -> None:
        codec = DashScopeParaformerCodec()
        config = AsrConnectConfig(
            api_key="safe-test", workspace_id="workspace-safe", sample_rate=16000
        )
        self.assertEqual(
            codec.headers(config),
            (
                "Authorization: Bearer safe-test",
                "X-DashScope-WorkSpace: workspace-safe",
            ),
        )
        start = json.loads(codec.initial_frames(config)[0].payload)
        self.assertEqual(start["header"]["action"], "run-task")
        self.assertEqual(start["header"]["streaming"], "duplex")
        self.assertEqual(start["payload"]["model"], "paraformer-realtime-v2")
        self.assertEqual(start["payload"]["parameters"]["language_hints"], ["zh", "en"])
        self.assertEqual(codec.audio_frame(b"pcm").opcode, "binary")
        finish = json.loads(codec.finish_frame().payload)
        self.assertEqual(finish["header"]["action"], "finish-task")
        self.assertEqual(finish["header"]["streaming"], "duplex")
        self.assertTrue(finish["header"]["task_id"])
        self.assertEqual(finish["payload"], {"input": {}})
        event = {
            "header": {"event": "result-generated"},
            "payload": {"output": {"sentence": {
                "sentence_id": 4, "text": "你好", "sentence_end": True,
                "begin_time": 10, "end_time": 100,
            }}},
        }
        decoded = list(codec.decode_message(json.dumps(event)))
        self.assertEqual((decoded[0].segment_id, decoded[0].text), ("4", "你好"))
        self.assertTrue(decoded[0].is_final)

    def test_paraformer_begin_time_zero_is_a_stable_segment_identity(self) -> None:
        codec = DashScopeParaformerCodec()
        message = {
            "header": {"event": "result-generated"},
            "payload": {"output": {"sentence": {
                "text": "Hello", "begin_time": 0, "end_time": 120,
                "sentence_end": False,
            }}},
        }
        first = list(codec.decode_message(json.dumps(message)))[0]
        message["payload"]["output"]["sentence"]["text"] = "Hello world"
        second = list(codec.decode_message(json.dumps(message)))[0]
        self.assertEqual(first.segment_id, "0")
        self.assertEqual(second.segment_id, first.segment_id)

    def test_late_response_is_closed_if_opener_returns_after_shutdown(self) -> None:
        opener_started = threading.Event()
        release_opener = threading.Event()
        response = FakeResponse()
        translator = DashScopeQwenMTFlashTranslator(
            api_key="test-key",
            opener=lambda *_args, **_kwargs: (
                opener_started.set(),
                release_opener.wait(1.0),
                response,
            )[-1],
        )
        request = TranslationRequest(
            segment_id="s1", sentence_id=1, source_text="Hello", source_lang="en",
            target_lang="zh", source_revision=1, source_is_final=True,
        )
        errors: list[BaseException] = []

        def consume() -> None:
            try:
                list(translator.stream(request))
            except BaseException as error:
                errors.append(error)

        worker = threading.Thread(target=consume)
        worker.start()
        self.assertTrue(opener_started.wait(1.0))
        translator.close()
        release_opener.set()
        worker.join(timeout=1.0)

        self.assertFalse(worker.is_alive())
        self.assertTrue(response.closed)
        self.assertEqual(translator._active_responses, set())
        self.assertTrue(errors)

    def test_workspace_id_selects_private_endpoint(self) -> None:
        translator = DashScopeQwenMTFlashTranslator(
            api_key="test-key", workspace_id="workspace-safe"
        )
        self.assertEqual(
            translator._endpoint,
            "https://workspace-safe.cn-beijing.maas.aliyuncs.com"
            "/compatible-mode/v1/chat/completions",
        )

    def test_qwen_mt_translator_streams_text_with_glossary(self) -> None:
        captured: list[Any] = []

        def opener(request: Any, *, timeout: float) -> FakeResponse:
            captured.append((request, timeout))
            return FakeResponse()

        translator = DashScopeQwenMTFlashTranslator(api_key="test-key", opener=opener)
        request = TranslationRequest(
            segment_id="s1", sentence_id=1, source_text="你好", source_lang="zh",
            target_lang="en", source_revision=1, source_is_final=True,
            glossary=(("你好", "hello"),),
        )
        chunks = list(translator.stream(request))
        self.assertEqual([chunk.delta for chunk in chunks[:-1]], ["Hello", " world"])
        self.assertTrue(chunks[-1].is_final)
        http_request, _timeout = captured[0]
        body = json.loads(http_request.data)
        self.assertEqual(body["model"], "qwen-mt-flash")
        self.assertTrue(body["stream"])
        self.assertEqual(body["translation_options"]["terms"], [{"source": "你好", "target": "hello"}])
        self.assertNotIn("usage", body)
        self.assertEqual(http_request.get_header("Authorization"), "Bearer test-key")
        self.assertEqual(http_request.get_header("X-dashscope-sse"), "enable")

    def test_qwen_mt_translator_accepts_complete_json_fallback(self) -> None:
        translator = DashScopeQwenMTFlashTranslator(
            api_key="test-key",
            opener=lambda *_args, **_kwargs: JsonResponse(
                {"choices": [{"message": {"content": "你好"}}]}
            ),
        )
        request = TranslationRequest(
            segment_id="s1", sentence_id=1, source_text="Hello", source_lang="en",
            target_lang="zh", source_revision=1, source_is_final=True,
        )

        chunks = list(translator.stream(request))

        self.assertEqual(chunks[0].text, "你好")
        self.assertTrue(chunks[-1].is_final)

    def test_qwen_mt_translator_surfaces_json_error_code(self) -> None:
        translator = DashScopeQwenMTFlashTranslator(
            api_key="test-key",
            opener=lambda *_args, **_kwargs: JsonResponse(
                {"error": {"code": "ModelNotAvailable", "message": "private details"}}
            ),
        )
        request = TranslationRequest(
            segment_id="s1", sentence_id=1, source_text="Hello", source_lang="en",
            target_lang="zh", source_revision=1, source_is_final=True,
        )

        with self.assertRaisesRegex(RuntimeError, "ModelNotAvailable"):
            list(translator.stream(request))

    def test_qwen_mt_translator_preserves_only_safe_http_error_code(self) -> None:
        body = json.dumps({
            "code": "AllocationQuota.FreeTierOnly",
            "message": "private response details",
        }).encode("utf-8")

        def opener(*_args: Any, **_kwargs: Any) -> Any:
            raise urllib.error.HTTPError(
                "https://example.invalid/translate",
                403,
                "Forbidden",
                {},
                io.BytesIO(body),
            )

        translator = DashScopeQwenMTFlashTranslator(api_key="test-api-key", opener=opener)
        request = TranslationRequest(
            segment_id="s1", sentence_id=1, source_text="Hello", source_lang="en",
            target_lang="zh", source_revision=1, source_is_final=True,
        )

        with self.assertRaisesRegex(
            RuntimeError, "dashscope_http_403:AllocationQuota\\.FreeTierOnly"
        ) as raised:
            list(translator.stream(request))
        self.assertNotIn("private response details", str(raised.exception))
        self.assertNotIn("test-api-key", str(raised.exception))

    def test_qwen_mt_translator_never_exposes_api_key_as_provider_code(self) -> None:
        body = json.dumps({"code": "test-api-key"}).encode("utf-8")

        def opener(*_args: Any, **_kwargs: Any) -> Any:
            raise urllib.error.HTTPError(
                "https://example.invalid/translate", 403, "Forbidden", {}, io.BytesIO(body)
            )

        translator = DashScopeQwenMTFlashTranslator(api_key="test-api-key", opener=opener)
        request = TranslationRequest(
            segment_id="s1", sentence_id=1, source_text="Hello", source_lang="en",
            target_lang="zh", source_revision=1, source_is_final=True,
        )

        with self.assertRaisesRegex(RuntimeError, "dashscope_http_403$") as raised:
            list(translator.stream(request))
        self.assertNotIn("test-api-key", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
