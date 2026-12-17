from __future__ import annotations

import json
import queue
import threading
import time
import unittest
from collections.abc import Iterator
from typing import Any

from app.engines.base import EngineState
from app.engines.paraformer_qwen_mt import (
    AsrConnectConfig,
    AsrEvent,
    AsrWireFrame,
    DashScopeQwenMTFlashTranslator,
    ParaformerQwenMTAdapter,
    TranslationChunk,
    TranslationRequest,
    WebSocketClientAsrTransport,
)


def wait_until(predicate: Any, timeout: float = 1.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition_not_met_before_timeout")


class FakeAsrSession:
    def __init__(self, *, receive_error: BaseException | None = None) -> None:
        self.incoming: queue.Queue[AsrEvent] = queue.Queue()
        self.received_audio: list[bytes] = []
        self.commits = 0
        self.finishes = 0
        self.closed = False
        self.receive_error = receive_error
        self.send_started = threading.Event()
        self.send_gate: threading.Event | None = None

    def send_audio(self, pcm_bytes: bytes) -> None:
        self.received_audio.append(bytes(pcm_bytes))
        if self.send_gate is not None:
            self.send_started.set()
            self.send_gate.wait(1.0)

    def commit(self) -> None:
        self.commits += 1

    def finish(self) -> None:
        self.finishes += 1
        self.incoming.put(AsrEvent(segment_id="", text="", event_type="task_finished"))

    def receive(self, timeout: float) -> AsrEvent | None:
        if self.receive_error is not None:
            error, self.receive_error = self.receive_error, None
            raise error
        try:
            return self.incoming.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        self.closed = True


class FakeAsrTransport:
    def __init__(self, sessions: list[FakeAsrSession] | None = None) -> None:
        self.sessions = sessions or []
        self.configs: list[AsrConnectConfig] = []
        self.active_count = 0
        self.max_active_count = 0
        self.lock = threading.Lock()

    def open(self, config: AsrConnectConfig) -> FakeAsrSession:
        self.configs.append(config)
        if not self.sessions:
            self.sessions.append(FakeAsrSession())
        session = self.sessions[min(len(self.configs) - 1, len(self.sessions) - 1)]
        with self.lock:
            self.active_count += 1
            self.max_active_count = max(self.max_active_count, self.active_count)
        original_close = session.close

        def close() -> None:
            if not session.closed:
                with self.lock:
                    self.active_count -= 1
            original_close()

        session.close = close  # type: ignore[method-assign]
        return session


class RecordingTranslator:
    def __init__(self, chunks: list[TranslationChunk] | None = None) -> None:
        self.requests: list[TranslationRequest] = []
        self.chunks = chunks or [
            TranslationChunk(delta="译"),
            TranslationChunk(text=None, delta="文", is_final=True),
        ]
        self.request_event = threading.Event()

    def stream(self, request: TranslationRequest) -> Iterator[TranslationChunk]:
        self.requests.append(request)
        self.request_event.set()
        yield from self.chunks


class BlockingTranslator:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def stream(self, request: TranslationRequest) -> Iterator[TranslationChunk]:
        del request
        self.started.set()
        self.release.wait(1.0)
        yield TranslationChunk(text="done", is_final=True)

    def close(self) -> None:
        self.release.set()


class FakeCodec:
    def headers(self, config: AsrConnectConfig) -> list[str]:
        return [f"Authorization: Bearer {config.api_key}"]

    def initial_frames(self, config: AsrConnectConfig) -> list[AsrWireFrame]:
        return [AsrWireFrame(json.dumps({"model": config.model, "event": "start"}))]

    def audio_frame(self, pcm_bytes: bytes) -> AsrWireFrame:
        return AsrWireFrame(str(len(pcm_bytes)))

    def commit_frame(self) -> AsrWireFrame:
        return AsrWireFrame("commit")

    def finish_frame(self) -> AsrWireFrame:
        return AsrWireFrame("finish")

    def decode_message(self, payload: str | bytes) -> list[AsrEvent]:
        del payload
        return []


class FakeWebSocket:
    def __init__(self) -> None:
        self.sent: list[str | bytes] = []
        self.timeouts: list[float] = []
        self.closed = False

    def send(self, payload: str | bytes, opcode: int | None = None) -> None:
        del opcode
        self.sent.append(payload)

    def recv(self) -> str:
        return ""

    def settimeout(self, timeout: float) -> None:
        self.timeouts.append(timeout)

    def close(self) -> None:
        self.closed = True


class ParaformerQwenMTTests(unittest.TestCase):
    def make_engine(
        self,
        *,
        sessions: list[FakeAsrSession] | None = None,
        translator: Any | None = None,
        **kwargs: Any,
    ) -> tuple[ParaformerQwenMTAdapter, FakeAsrTransport, list[dict[str, Any]]]:
        transport = FakeAsrTransport(sessions)
        events: list[dict[str, Any]] = []
        engine = ParaformerQwenMTAdapter(
            asr_transport=transport,
            translator=translator or RecordingTranslator(),
            api_key="test-key",
            event_callback=events.append,
            reconnect_base=0.01,
            reconnect_cap=0.02,
            finish_drain_sec=0.01,
            receive_timeout=0.005,
            **kwargs,
        )
        return engine, transport, events

    def test_bidirectional_translation_reverses_from_asr_language(self) -> None:
        translator = RecordingTranslator(
            [
                TranslationChunk(delta="Hello", is_final=True),
            ]
        )
        engine, transport, events = self.make_engine(translator=translator)
        session = transport.sessions[0] if transport.sessions else None
        if session is None:
            session = FakeAsrSession()
            transport.sessions.append(session)
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)

        session.incoming.put(
            AsrEvent(
                segment_id="zh-1",
                text="你好",
                language="zh-CN",
                is_stable=True,
                is_final=True,
            )
        )
        wait_until(lambda: any(event.get("is_final") for event in events))
        self.assertEqual(events[-1]["direction"], "zh->en")
        self.assertEqual(events[-1]["target_text"], "Hello")

        translator.chunks = [TranslationChunk(delta="你好", is_final=True)]
        session.incoming.put(
            AsrEvent(
                segment_id="en-1",
                text="Hello",
                language="en-US",
                is_stable=True,
                is_final=True,
            )
        )
        wait_until(
            lambda: sum(1 for event in events if event.get("is_final")) >= 2
        )
        self.assertEqual(events[-1]["direction"], "en->zh")
        self.assertEqual(events[-1]["target_text"], "你好")
        self.assertEqual(transport.max_active_count, 1)
        engine.close()
        self.assertEqual(engine.current_state, EngineState.CLOSED)
        self.assertTrue(session.closed)
        self.assertEqual(session.finishes, 1)

    def test_unstable_partial_does_not_call_translator(self) -> None:
        translator = RecordingTranslator()
        engine, transport, events = self.make_engine(translator=translator)
        session = FakeAsrSession()
        transport.sessions.append(session)
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)
        session.incoming.put(
            AsrEvent(segment_id="seg", text="Hello", language="en", is_stable=False)
        )
        wait_until(lambda: any(event.get("type") == "subtitle" for event in events))
        self.assertEqual(translator.requests, [])
        subtitle = [event for event in events if event.get("type") == "subtitle"][-1]
        self.assertFalse(subtitle["is_final"])
        engine.close()

    def test_late_final_source_correction_keeps_same_sentence_id(self) -> None:
        translator = RecordingTranslator([TranslationChunk(text="第一版", is_final=True)])
        engine, transport, events = self.make_engine(translator=translator)
        session = FakeAsrSession()
        transport.sessions.append(session)
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)

        session.incoming.put(
            AsrEvent(
                segment_id="seg",
                text="Hello world",
                language="en",
                is_stable=True,
                is_final=True,
            )
        )
        wait_until(lambda: any(event.get("is_final") for event in events))
        sentence_id = events[-1]["sentence_id"]
        first_revision = events[-1]["revision"]

        translator.chunks = [TranslationChunk(text="修正译文", is_final=True)]
        session.incoming.put(
            AsrEvent(
                segment_id="seg",
                text="Hello, world!",
                language="en",
                is_stable=True,
                is_final=True,
            )
        )
        wait_until(
            lambda: any(
                event.get("is_final")
                and event.get("sentence_id") == sentence_id
                and event.get("revision", 0) > first_revision
                for event in events
            )
        )
        corrected = [
            event
            for event in events
            if event.get("sentence_id") == sentence_id and event.get("is_final")
        ][-1]
        self.assertEqual(corrected["source_text"], "Hello, world!")
        self.assertTrue(corrected["corrected"])
        self.assertEqual(corrected["target_text"], "修正译文")
        engine.close()

    def test_glossary_and_hotwords_reach_translation_request(self) -> None:
        translator = RecordingTranslator()
        engine, transport, events = self.make_engine(translator=translator)
        session = FakeAsrSession()
        transport.sessions.append(session)
        self.assertTrue(
            engine.live_update_session(
                "auto",
                "zh",
                {"HARRY": "哈利", "agent": "智能体"},
                ["Nanawwa"],
            )
        )
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)
        session.incoming.put(
            AsrEvent(
                segment_id="glossary",
                text="HARRY is an agent",
                language="en",
                is_stable=True,
                is_final=True,
            )
        )
        wait_until(lambda: bool(translator.requests))
        request = translator.requests[0]
        self.assertEqual(
            dict(request.glossary),
            {"HARRY": "哈利", "agent": "智能体"},
        )
        self.assertEqual(request.hotwords, ("Nanawwa",))
        wait_until(lambda: any(event.get("is_final") for event in events))
        serialized = json.dumps(events, ensure_ascii=False)
        self.assertNotIn("usage", serialized.casefold())
        self.assertNotIn("token", serialized.casefold())
        self.assertNotIn("cost", serialized.casefold())
        engine.close()

    def test_late_correction_survives_more_than_256_segments(self) -> None:
        events: list[dict[str, Any]] = []
        engine = ParaformerQwenMTAdapter(
            asr_transport=FakeAsrTransport([FakeAsrSession()]),
            translator=RecordingTranslator(),
            api_key="test-key",
            event_callback=events.append,
            max_tracked_segments=1_000,
            translation_queue_maxsize=4,
        )
        engine.handle_asr_event(
            AsrEvent(
                segment_id="oldest",
                text="first text",
                language="en",
                is_stable=True,
                is_final=True,
            )
        )
        original = [
            event
            for event in events
            if event.get("type") == "subtitle"
            and event.get("source_text") == "first text"
        ][-1]
        for index in range(300):
            engine.handle_asr_event(
                AsrEvent(
                    segment_id=f"later-{index}",
                    text=f"later text {index}",
                    language="en",
                    is_stable=True,
                    is_final=True,
                )
            )
        engine.handle_asr_event(
            AsrEvent(
                segment_id="oldest",
                text="first text corrected",
                language="en",
                is_stable=True,
                is_final=True,
            )
        )
        corrected = [
            event
            for event in events
            if event.get("type") == "subtitle"
            and event.get("source_text") == "first text corrected"
        ][-1]
        self.assertEqual(corrected["sentence_id"], original["sentence_id"])
        self.assertGreater(corrected["revision"], original["revision"])
        self.assertTrue(corrected["corrected"])

    def test_audio_queue_is_bounded_and_drops_oldest(self) -> None:
        translator = RecordingTranslator()
        session = FakeAsrSession()
        session.send_gate = threading.Event()
        transport = FakeAsrTransport([session])
        engine = ParaformerQwenMTAdapter(
            asr_transport=transport,
            translator=translator,
            api_key="test-key",
            audio_queue_maxsize=2,
            reconnect_base=0.01,
            finish_drain_sec=0.01,
            receive_timeout=0.005,
        )
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)
        self.assertTrue(engine.send_audio_chunk(b"a" * 320))
        self.assertTrue(session.send_started.wait(1.0))
        for value in (b"b", b"c", b"d", b"e"):
            self.assertTrue(engine.send_audio_chunk(value * 320))
        self.assertLessEqual(engine.queued_audio_frames, 2)
        self.assertGreater(engine.dropped_audio_frames, 0)
        session.send_gate.set()
        engine.close()

    def test_reconnect_closes_old_socket_and_never_replays_audio(self) -> None:
        first = FakeAsrSession()
        second = FakeAsrSession()
        transport = FakeAsrTransport([first, second])
        engine = ParaformerQwenMTAdapter(
            asr_transport=transport,
            translator=RecordingTranslator(),
            api_key="test-key",
            audio_queue_maxsize=8,
            reconnect_base=0.02,
            reconnect_cap=0.02,
            finish_drain_sec=0.01,
            receive_timeout=0.005,
        )
        first_disconnected = threading.Event()

        original_receive = first.receive

        def receive(timeout: float) -> AsrEvent | None:
            if first.received_audio and not first_disconnected.is_set():
                first_disconnected.set()
                raise RuntimeError("temporary disconnect")
            return original_receive(timeout)

        first.receive = receive  # type: ignore[method-assign]
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)
        for _ in range(6):
            self.assertTrue(engine.send_audio_chunk(b"x" * 320))
        self.assertTrue(first_disconnected.wait(1.0))
        wait_until(lambda: len(transport.configs) >= 2)
        wait_until(lambda: engine.current_state == EngineState.READY and transport.active_count == 1)
        time.sleep(0.03)
        self.assertTrue(first.closed)
        self.assertEqual(second.received_audio, [])
        self.assertEqual(transport.max_active_count, 1)
        engine.close()

    def test_close_flushes_queued_audio_before_finish_and_waits_for_task_finished(self) -> None:
        session = FakeAsrSession()
        session.send_gate = threading.Event()
        transport = FakeAsrTransport([session])
        engine = ParaformerQwenMTAdapter(
            asr_transport=transport,
            translator=RecordingTranslator(),
            api_key="test-key",
            finish_drain_sec=0.5,
            receive_timeout=0.005,
        )
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)
        self.assertTrue(engine.send_audio_chunk(b"a" * 320))
        self.assertTrue(session.send_started.wait(1.0))
        self.assertTrue(engine.send_audio_chunk(b"b" * 320))
        self.assertTrue(engine.send_audio_chunk(b"c" * 320))

        close_thread = threading.Thread(target=engine.close)
        close_thread.start()
        wait_until(lambda: engine._closing)
        session.send_gate.set()
        close_thread.join(timeout=1.0)

        self.assertFalse(close_thread.is_alive())
        self.assertEqual(session.received_audio, [b"a" * 320, b"b" * 320, b"c" * 320])
        self.assertEqual(session.finishes, 1)
        self.assertTrue(session.closed)
        self.assertEqual(engine.current_state, EngineState.CLOSED)

    def test_close_stays_within_finish_budget_and_interrupts_translation(self) -> None:
        translator = BlockingTranslator()
        session = FakeAsrSession()
        transport = FakeAsrTransport([session])
        engine = ParaformerQwenMTAdapter(
            asr_transport=transport,
            translator=translator,
            api_key="test-key",
            finish_drain_sec=0.5,
            thread_join_timeout=2.0,
            receive_timeout=0.005,
        )
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)
        session.incoming.put(AsrEvent(
            segment_id="blocked", text="Hello", language="en", is_final=True
        ))
        self.assertTrue(translator.started.wait(1.0))

        started = time.monotonic()
        engine.close()
        elapsed = time.monotonic() - started

        # finish_drain_sec is a grace budget; leave wall-clock headroom for
        # thread scheduling on loaded CI runners while still catching a 2 s block.
        self.assertLessEqual(elapsed, 0.5)
        self.assertFalse(engine._translation_thread and engine._translation_thread.is_alive())
        self.assertEqual(engine.current_state, EngineState.CLOSED)

    def test_close_keeps_blocked_opener_worker_visible_until_it_exits(self) -> None:
        opener_started = threading.Event()
        release_opener = threading.Event()

        def opener(*_args: Any, **_kwargs: Any) -> Any:
            opener_started.set()
            release_opener.wait(2.0)
            raise TimeoutError("test opener released")

        translator = DashScopeQwenMTFlashTranslator(
            api_key="test-key", opener=opener
        )
        session = FakeAsrSession()
        engine = ParaformerQwenMTAdapter(
            asr_transport=FakeAsrTransport([session]),
            translator=translator,
            api_key="test-key",
            finish_drain_sec=0.25,
            receive_timeout=0.005,
        )
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)
        session.incoming.put(AsrEvent(
            segment_id="blocked-opener", text="Hello", language="en", is_final=True
        ))
        self.assertTrue(opener_started.wait(1.0))

        started = time.monotonic()
        engine.close()
        elapsed = time.monotonic() - started

        self.assertLessEqual(elapsed, 0.5)
        translation_worker = engine._translation_thread
        self.assertIsNotNone(translation_worker)
        self.assertTrue(translation_worker.is_alive())
        self.assertEqual(engine.current_state, EngineState.RECONNECTING)
        self.assertFalse(engine.connect())

        release_opener.set()
        wait_until(lambda: engine.current_state == EngineState.CLOSED)
        self.assertIsNone(engine._translation_thread)

    def test_close_stays_bounded_when_session_close_blocks(self) -> None:
        class BlockingCloseSession(FakeAsrSession):
            def __init__(self) -> None:
                super().__init__()
                self.close_started = threading.Event()
                self.release_close = threading.Event()

            def close(self) -> None:
                self.close_started.set()
                self.release_close.wait(2.0)
                self.closed = True

        session = BlockingCloseSession()
        engine = ParaformerQwenMTAdapter(
            asr_transport=FakeAsrTransport([session]),
            translator=RecordingTranslator(),
            api_key="test-key",
            finish_drain_sec=0.25,
            receive_timeout=0.005,
        )
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)

        started = time.monotonic()
        engine.close()
        elapsed = time.monotonic() - started

        self.assertLessEqual(elapsed, 0.5)
        self.assertTrue(session.close_started.is_set())
        self.assertEqual(engine.current_state, EngineState.RECONNECTING)
        self.assertIsNotNone(engine._asr_thread)
        self.assertTrue(engine._asr_thread and engine._asr_thread.is_alive())
        self.assertFalse(engine.connect())

        session.release_close.set()
        wait_until(lambda: engine.current_state == EngineState.CLOSED)
        self.assertIsNone(engine._asr_thread)

    def test_terminal_asr_auth_failure_reclaims_translation_worker(self) -> None:
        session = FakeAsrSession(receive_error=RuntimeError("401 unauthorized"))
        engine = ParaformerQwenMTAdapter(
            asr_transport=FakeAsrTransport([session]),
            translator=RecordingTranslator(),
            api_key="test-key",
            receive_timeout=0.005,
        )
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.CLOSED)
        self.assertFalse(engine._running)
        self.assertIsNone(engine._asr_thread)
        self.assertIsNone(engine._translation_thread)
        self.assertTrue(session.closed)

    def test_close_and_missing_key_state_boundaries(self) -> None:
        transport = FakeAsrTransport([FakeAsrSession()])
        missing = ParaformerQwenMTAdapter(
            asr_transport=transport,
            translator=RecordingTranslator(),
            api_key="",
        )
        self.assertFalse(missing.connect())
        self.assertEqual(missing.current_state, EngineState.AUTH_ERROR)

        engine, _, _ = self.make_engine()
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)
        engine.close()
        self.assertEqual(engine.current_state, EngineState.CLOSED)

    def test_usage_like_asr_events_are_ignored(self) -> None:
        engine, transport, events = self.make_engine()
        session = FakeAsrSession()
        transport.sessions.append(session)
        self.assertTrue(engine.connect())
        wait_until(lambda: engine.current_state == EngineState.READY)
        session.incoming.put(
            AsrEvent(
                segment_id="usage",
                text="",
                event_type="usage",
            )
        )
        time.sleep(0.03)
        self.assertFalse(any(event.get("type") == "subtitle" for event in events))
        engine.close()

    def test_websocket_transport_uses_one_strict_tls_socket(self) -> None:
        connections: list[FakeWebSocket] = []

        def connector(*args: Any, **kwargs: Any) -> FakeWebSocket:
            del args
            self.assertEqual(kwargs["sslopt"]["cert_reqs"], 2)
            socket = FakeWebSocket()
            connections.append(socket)
            return socket

        transport = WebSocketClientAsrTransport(
            url="wss://example.invalid/realtime",
            codec=FakeCodec(),
            connector=connector,
        )
        session = transport.open(AsrConnectConfig(api_key="secret", model="model"))
        session.send_audio(b"1234")
        session.commit()
        session.finish()
        session.close()
        self.assertEqual(len(connections), 1)
        self.assertEqual(connections[0].sent, ['{"model": "model", "event": "start"}', "4", "commit", "finish"])
        self.assertTrue(connections[0].closed)
        with self.assertRaisesRegex(ValueError, "wss"):
            WebSocketClientAsrTransport(
                url="ws://example.invalid/realtime",
                codec=FakeCodec(),
            )


if __name__ == "__main__":
    unittest.main()
