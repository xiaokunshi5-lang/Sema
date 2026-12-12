from __future__ import annotations

import json
import time
import unittest
from typing import Any

from app.engines.aidge_bidirectional import AidgeBidirectionalAdapter
from app.config_store import ConfigStore, DEFAULT_SETTINGS
from app.engines.base import EngineState


class FakeSocket:
    def __init__(self) -> None:
        self.ws_client = self
        self.frames: list[dict[str, Any]] = []
        self.closed = False

    def send_text(self, text: str) -> None:
        self.frames.append(json.loads(text))

    def close(self) -> None:
        self.closed = True


class AidgeBidirectionalTests(unittest.TestCase):
    def test_settings_normalization_keeps_mode_and_provider_in_sync(self) -> None:
        qwen = ConfigStore._normalize_aliases({**DEFAULT_SETTINGS, "active_provider": "qwen", "translation_mode": "single"})
        bidirectional = ConfigStore._normalize_aliases({**DEFAULT_SETTINGS, "active_provider": "qwen", "translation_mode": "bidirectional"})
        self.assertEqual(qwen["active_provider"], "qwen")
        self.assertEqual(qwen["translation_mode"], "single")
        self.assertEqual(bidirectional["active_provider"], "aidge_bidirectional")
        self.assertEqual(bidirectional["translation_mode"], "bidirectional")

    def test_language_pair_is_chinese_english_only(self) -> None:
        with self.assertRaisesRegex(ValueError, "zh_en_only"):
            AidgeBidirectionalAdapter(access_key_id="", access_key_secret="", event_callback=None,
                                      language_pair=("ja", "en"))

    def test_bidirectional_event_pairing_and_late_source_update(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(access_key_id="x", access_key_secret="y", event_callback=events.append)
        engine._handle_event({"type": "SegmentStarted", "segment_id": "seg", "start_ms": 1000})
        engine._handle_event({"type": "TranslationTextDone", "segment_id": "seg",
                              "source_language": "en", "target_language": "zh", "text": "你好"})
        self.assertEqual(len(events), 1)
        self.assertFalse(events[-1]["is_final"])
        engine._handle_event({"type": "TranscriptionDone", "transcription_id": "tr", "start_ms": 900,
                              "end_ms": 2100, "text": "Hello"})
        self.assertEqual(events[-1]["source_text"], "Hello")
        self.assertTrue(events[-1]["is_final"])
        self.assertEqual(events[-1]["direction"], "en->zh")

    def test_usage_events_are_dropped(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(access_key_id="x", access_key_secret="y", event_callback=events.append)
        engine._handle_event({"type": "UsageReported", "usage": {"tokens": 2}})
        self.assertEqual(events, [])

    def test_mock_connector_uses_one_socket_and_one_session_update(self) -> None:
        sockets: list[FakeSocket] = []

        def connector(handler: Any) -> FakeSocket:
            socket = FakeSocket()
            sockets.append(socket)
            handler.events.put({"type": "SessionCreated"})
            handler.events.put({"type": "SessionUpdated"})
            return socket

        engine = AidgeBidirectionalAdapter(access_key_id="x", access_key_secret="y",
                                           event_callback=lambda _event: None, connector=connector)
        self.assertTrue(engine.connect())
        deadline = time.monotonic() + 2
        while engine.current_state != EngineState.READY and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(engine.current_state, EngineState.READY)
        self.assertTrue(engine.send_audio_chunk(b"\x00" * 320))
        deadline = time.monotonic() + 1
        while not any(frame["type"] == "InputAudioBufferAppend" for frame in sockets[0].frames) and time.monotonic() < deadline:
            time.sleep(0.01)
        engine.close()
        self.assertEqual(len(sockets), 1)
        self.assertEqual(engine.session_update_count, 1)
        self.assertEqual(sum(frame["type"] == "SessionUpdate" for frame in sockets[0].frames), 1)
        self.assertIn("SessionFinish", [frame["type"] for frame in sockets[0].frames])
        self.assertEqual(engine.current_state, EngineState.CLOSED)


if __name__ == "__main__":
    unittest.main()
