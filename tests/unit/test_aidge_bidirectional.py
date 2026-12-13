from __future__ import annotations

import base64
import json
import time
import unittest
from typing import Any

from app.engines.aidge_bidirectional import AidgeBidirectionalAdapter
from app.config_store import ConfigStore, DEFAULT_SETTINGS
from app.engines.base import EngineState
from app.session_manager import SessionManager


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

    def test_final_transcription_replaces_partial_source_before_finalizing(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(access_key_id="x", access_key_secret="y", event_callback=events.append)
        engine._handle_event({"type": "SegmentStarted", "segment_id": "seg", "start_ms": 100})
        engine._handle_event({"type": "TranscriptionTextDelta", "transcription_id": "tr",
                              "start_ms": 0, "end_ms": 1200, "text": "", "stash": "Hi"})
        engine._handle_event({"type": "TranslationTextDone", "segment_id": "seg",
                              "source_language": "en", "target_language": "zh",
                              "start_ms": 100, "end_ms": 1100, "text": "你好"})
        self.assertFalse(events[-1]["is_final"])
        self.assertEqual(events[-1]["source_text"], "Hi")
        self.assertIn("seg", engine._segments)

        engine._handle_event({"type": "TranscriptionDone", "transcription_id": "tr",
                              "start_ms": 0, "end_ms": 1200, "text": "Hello"})
        self.assertEqual(events[-1]["source_text"], "Hello")
        self.assertTrue(events[-1]["is_final"])
        self.assertNotIn("seg", engine._segments)

    def test_reconnect_discards_audio_from_failed_session(self) -> None:
        sockets: list[FakeSocket] = []
        attempts = 0

        class DropOnAudioSocket(FakeSocket):
            def send_text(self, text: str) -> None:
                frame = json.loads(text)
                self.frames.append(frame)
                if frame["type"] == "InputAudioBufferAppend":
                    raise ConnectionError("simulated upstream disconnect")

        def connector(handler: Any) -> FakeSocket:
            nonlocal attempts
            attempts += 1
            socket = DropOnAudioSocket() if attempts == 1 else FakeSocket()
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
        for _ in range(6):
            self.assertTrue(engine.send_audio_chunk(b"\x00\x00" * 160))

        deadline = time.monotonic() + 5
        while (attempts < 2 or engine.current_state != EngineState.READY) and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertGreaterEqual(attempts, 2)
        self.assertEqual(engine.current_state, EngineState.READY)
        time.sleep(0.1)
        self.assertEqual(engine._audio.qsize(), 0)
        self.assertFalse(any(frame["type"] == "InputAudioBufferAppend" for frame in sockets[-1].frames))
        engine.close()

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

    def test_session_manager_routes_audio_to_bidirectional_engine(self) -> None:
        sockets: list[FakeSocket] = []

        def connector(handler: Any) -> FakeSocket:
            socket = FakeSocket()
            sockets.append(socket)
            handler.events.put({"type": "SessionCreated"})
            handler.events.put({"type": "SessionUpdated"})
            return socket

        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=lambda _event: None,
            connector=connector,
        )
        manager = SessionManager(needs_setup=lambda: False)
        manager.add_client("main", object())
        manager.register_engine("main", engine)
        try:
            self.assertTrue(engine.connect())
            deadline = time.monotonic() + 2
            while engine.current_state != EngineState.READY and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(engine.current_state, EngineState.READY)

            frame = b"\x01\x00" * 160
            self.assertTrue(manager.route_audio_frame("main", frame))
            deadline = time.monotonic() + 1
            while not any(
                item["type"] == "InputAudioBufferAppend"
                for item in sockets[0].frames
            ) and time.monotonic() < deadline:
                time.sleep(0.01)
            append = next(
                item
                for item in sockets[0].frames
                if item["type"] == "InputAudioBufferAppend"
            )
            self.assertEqual(
                append["audio"],
                base64.b64encode(frame).decode("ascii"),
            )
        finally:
            engine.close()


if __name__ == "__main__":
    unittest.main()
