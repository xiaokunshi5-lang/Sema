from __future__ import annotations

import base64
import json
import threading
import time
import unittest
from types import SimpleNamespace
from typing import Any

from app.engines.aidge_bidirectional import AidgeBidirectionalAdapter
from app.bypass.summary_worker import SummaryWorker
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


class AckingFakeSocket(FakeSocket):
    def __init__(self, handler: Any) -> None:
        super().__init__()
        self.handler = handler

    def send_text(self, text: str) -> None:
        super().send_text(text)
        frame = json.loads(text)
        if frame["type"] == "SessionFinish":
            self.handler.events.put({"type": "SessionFinished"})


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
                              "start_ms": 1000, "end_ms": 2000,
                              "source_language": "en", "target_language": "zh", "text": "你好"})
        self.assertEqual(len(events), 1)
        self.assertTrue(events[-1]["is_final"])
        original_id = events[-1]["id"]
        self.assertEqual(events[-1]["source_text"], "")
        engine._handle_event({"type": "TranscriptionDone", "transcription_id": "tr", "start_ms": 900,
                              "end_ms": 2100, "text": "Hello"})
        self.assertEqual(events[-1]["source_text"], "Hello")
        self.assertTrue(events[-1]["is_final"])
        self.assertEqual(events[-1]["id"], original_id)
        self.assertEqual(events[-1]["segment_id"], "seg")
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
        self.assertTrue(events[-1]["is_final"])
        self.assertEqual(events[-1]["source_text"], "")
        self.assertFalse(events[-1]["source_is_final"])
        self.assertIn("seg", engine._segments)

        engine._handle_event({"type": "TranscriptionDone", "transcription_id": "tr",
                              "start_ms": 0, "end_ms": 1200, "text": "Hello"})
        self.assertEqual(events[-1]["source_text"], "Hello")
        self.assertTrue(events[-1]["is_final"])
        self.assertIn("seg", engine._segments)
        self.assertEqual(events[-2]["id"], events[-1]["id"])

    def test_source_matching_joins_overlapping_chunks_and_excludes_touching_boundary(self) -> None:
        engine = AidgeBidirectionalAdapter(access_key_id="x", access_key_secret="y", event_callback=None)
        engine._transcriptions["first"] = {
            "start": 0, "end": 1000, "text": "Hello", "final": True,
        }
        engine._transcriptions["next"] = {
            "start": 1000, "end": 2000, "text": "next sentence", "final": True,
        }
        self.assertEqual(engine._source_for(0, 1000, source_lang="en"), "Hello")
        self.assertEqual(engine._source_for(0, 2000, final_only=True, source_lang="en"),
                         "Hello next sentence")

    def test_new_upstream_session_clears_old_state_and_namespaces_segment_ids(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(access_key_id="x", access_key_secret="y", event_callback=events.append)
        engine._handle_event({"type": "SegmentStarted", "segment_id": "reuse", "start_ms": 0})
        engine._handle_event({"type": "TranslationTextDone", "segment_id": "reuse",
                              "source_language": "en", "target_language": "zh", "text": "旧"})
        old_sent_id = events[-1]["sent_id"]
        engine._transcriptions["stale"] = {
            "start": 0, "end": 1000, "text": "stale", "final": True,
        }

        engine._begin_upstream_session()
        self.assertEqual(len(engine._segments), 0)
        self.assertEqual(len(engine._transcriptions), 0)
        engine._handle_event({"type": "SegmentStarted", "segment_id": "reuse", "start_ms": 0})
        engine._handle_event({"type": "TranslationTextDone", "segment_id": "reuse",
                              "source_language": "zh", "target_language": "en", "text": "new"})
        self.assertNotEqual(events[-1]["segment_id"], "reuse")
        self.assertNotEqual(events[-1]["sent_id"], old_sent_id)
        self.assertEqual(events[-1]["source_lang"], "zh")
        self.assertEqual(events[-1]["target_lang"], "en")

    def test_segment_done_does_not_reemit_unchanged_final_or_duplicate_summary(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(access_key_id="x", access_key_secret="y", event_callback=events.append)
        engine._handle_event({"type": "SegmentStarted", "segment_id": "seg", "start_ms": 0})
        engine._handle_event({"type": "TranscriptionDone", "transcription_id": "tr",
                              "start_ms": 0, "end_ms": 1000, "text": "Hello"})
        engine._handle_event({"type": "TranslationTextDone", "segment_id": "seg",
                              "source_language": "en", "target_language": "zh",
                              "start_ms": 0, "end_ms": 1000, "text": "你好"})
        emitted_count = len(events)
        engine._handle_event({"type": "SegmentDone", "segment_id": "seg", "end_ms": 1000})
        self.assertEqual(len(events), emitted_count)
        self.assertTrue(events[-1]["source_is_final"])
        self.assertEqual(events[-1]["source_text"], "Hello")

    def test_translation_final_survives_direction_change_without_timestamp_guessing(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(access_key_id="x", access_key_secret="y", event_callback=events.append)
        engine._handle_event({"type": "TranslationTextDone", "segment_id": "seg",
                              "source_language": "zh", "target_language": "en", "text": "Good morning"})
        engine._handle_event({"type": "SegmentDone", "segment_id": "seg",
                              "finish_reason": "direction_changed"})

        self.assertTrue(events[-1]["is_final"])
        self.assertEqual(events[-1]["source_text"], "")
        self.assertEqual(events[-1]["target_lang"], "en")
        self.assertIn("seg", engine._segments)
        engine._handle_event({"type": "TranscriptionDone", "transcription_id": "late",
                              "text": "早上好"})
        self.assertEqual(events[-1]["source_text"], "")

    def test_segment_boundary_finalizes_delta_and_late_source_updates_same_card(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x", access_key_secret="y", event_callback=events.append
        )
        engine._handle_event({
            "type": "SegmentStarted", "segment_id": "seg", "start_ms": 1000
        })
        engine._handle_event({
            "type": "TranslationTextDelta", "segment_id": "seg",
            "source_language": "en-US", "target_language": "zh-CN",
            "start_ms": 1000, "end_ms": 2000, "text": "你好",
        })
        self.assertFalse(events[-1]["is_final"])
        sent_id = events[-1]["sent_id"]

        engine._handle_event({
            "type": "SegmentDone", "segment_id": "seg", "end_ms": 2000,
            "finish_reason": "direction_changed",
        })
        self.assertTrue(events[-1]["is_final"])
        self.assertEqual(events[-1]["source_text"], "")
        self.assertEqual(events[-1]["sent_id"], sent_id)
        self.assertEqual(events[-1]["source_lang"], "en")
        self.assertEqual(events[-1]["target_lang"], "zh")

        engine._handle_event({
            "type": "TranscriptionDone", "transcription_id": "tr",
            "start_ms": 900, "end_ms": 2100, "text": "Hello",
        })
        self.assertEqual(events[-1]["source_text"], "Hello")
        self.assertTrue(events[-1]["is_final"])
        self.assertEqual(events[-1]["sent_id"], sent_id)

    def test_session_manager_reuses_sent_id_for_late_bidirectional_source(self) -> None:
        class RecordingSummary:
            settings = SimpleNamespace(enabled=True)

            def __init__(self) -> None:
                self.events: list[dict[str, Any]] = []

            def enqueue_final(self, event: dict[str, Any], *, generation: int) -> None:
                self.events.append(dict(event))

        summary = RecordingSummary()
        manager = SessionManager(needs_setup=lambda: False, summary_worker=summary)
        common = {
            "type": "subtitle", "window_id": "main", "channel_id": "main",
            "segment_id": "seg-1", "id": 321, "sent_id": 321,
            "source_is_final": False, "direction": "en->zh",
            "target_text": "你好", "target": "你好", "target_lang": "zh",
            "source_lang": "en", "is_final": True,
        }
        first = manager._finalize_subtitle_event(
            {**common, "source_text": "", "source": ""}, channel="main",
            source_lang="en", target_lang="zh", generation=0,
        )
        corrected = manager._finalize_subtitle_event(
            {**common, "source_text": "Hello there", "source": "Hello there",
             "source_is_final": True}, channel="main",
            source_lang="en", target_lang="zh", generation=0,
        )

        self.assertEqual(first["sent_id"], corrected["sent_id"])
        self.assertEqual(first["target_lang"], corrected["target_lang"])
        self.assertEqual(len(summary.events), 1)
        self.assertEqual(summary.events[0]["source_text"], "Hello there")
        repeated = manager._finalize_subtitle_event(
            {**common, "source_text": "Hello there", "source": "Hello there",
             "source_is_final": True}, channel="main",
            source_lang="en", target_lang="zh", generation=0,
        )
        self.assertEqual(repeated["sent_id"], corrected["sent_id"])
        # SummaryWorker coalesces same-generation utterances with the same sent_id.
        self.assertEqual(len(summary.events), 2)
        self.assertEqual(summary.events[-1]["source_text"], "Hello there")
        self.assertEqual(corrected["source_text"], "Hello there")
        self.assertEqual(manager._next_sent_id, 321)
        manager.reset_transcript_state()

    def test_preidentified_bidirectional_final_enters_summary_pipeline(self) -> None:
        class RecordingSummary:
            settings = SimpleNamespace(enabled=True)

            def __init__(self) -> None:
                self.events: list[dict[str, Any]] = []

            def enqueue_final(self, event: dict[str, Any], *, generation: int) -> None:
                self.events.append(dict(event))

        summary = RecordingSummary()
        manager = SessionManager(needs_setup=lambda: False, summary_worker=summary)
        event = {
            "type": "subtitle", "window_id": "main", "channel_id": "main",
            "direction": "en->zh", "sent_id": 1, "source_hash": "123456789abc",
            "source_is_final": True, "is_final": True,
            "source_text": "Hello", "target_text": "你好",
        }
        finalized = manager._finalize_subtitle_event(
            event, channel="main", source_lang="en", target_lang="zh", generation=0
        )
        self.assertEqual(finalized, event)
        self.assertEqual(len(summary.events), 1)
        self.assertEqual(summary.events[0]["source_text"], "Hello")
        self.assertEqual(summary.events[0]["sent_id"], 1)

    def test_summary_worker_replaces_late_source_for_same_sentence(self) -> None:
        worker = SummaryWorker({"summary_enabled": True})
        first = {
            "type": "subtitle", "window_id": "main", "sent_id": 8,
            "source_lang": "en", "target_lang": "zh", "source_text": "",
            "target_text": "你好", "is_final": True,
        }
        corrected = {
            **first, "source_text": "Hello there", "target_text": "你好",
        }
        worker.enqueue_final(first, generation=0)
        worker.enqueue_final(corrected, generation=0)
        worker.enqueue_final(corrected, generation=0)

        worker._drain_queue()

        self.assertEqual(len(worker._buffer), 1)
        self.assertEqual(worker._buffer[0].sent_id, 8)
        self.assertEqual(worker._buffer[0].source_text, "Hello there")
        self.assertEqual(worker._buffer[0].target_text, "你好")
        self.assertEqual(worker.pending_words, 2)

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
            socket = AckingFakeSocket(handler)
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

    def test_aidge_close_does_not_wait_beyond_finish_budget(self) -> None:
        sockets: list[FakeSocket] = []

        def connector(handler: Any) -> FakeSocket:
            socket = AckingFakeSocket(handler)
            sockets.append(socket)
            handler.events.put({"type": "SessionCreated"})
            handler.events.put({"type": "SessionUpdated"})
            return socket

        engine = AidgeBidirectionalAdapter(
            access_key_id="x", access_key_secret="y",
            event_callback=lambda _event: None, connector=connector,
        )
        self.assertTrue(engine.connect())
        deadline = time.monotonic() + 2
        while engine.current_state != EngineState.READY and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(engine.current_state, EngineState.READY)

        started = time.monotonic()
        engine.close()
        elapsed = time.monotonic() - started

        self.assertLessEqual(elapsed, 0.25)
        self.assertEqual(engine.current_state, EngineState.CLOSED)
        self.assertTrue(sockets[0].closed)
        self.assertFalse(engine._thread and engine._thread.is_alive())

    def test_close_interrupts_reconnect_backoff_and_reaps_worker(self) -> None:
        def connector(_handler: Any) -> FakeSocket:
            raise ConnectionError("simulated connect failure")

        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=lambda _event: None,
            connector=connector,
        )
        self.assertTrue(engine.connect())
        deadline = time.monotonic() + 2
        while engine.current_state != EngineState.RECONNECTING and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(engine.current_state, EngineState.RECONNECTING)

        started = time.monotonic()
        engine.close()
        elapsed = time.monotonic() - started

        self.assertLessEqual(elapsed, 0.25)
        self.assertEqual(engine.current_state, EngineState.CLOSED)
        self.assertIsNone(engine._thread)

    def test_audio_queue_drops_oldest_and_keeps_newest_frame(self) -> None:
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=lambda _event: None,
        )
        with engine._lock:
            engine._state = EngineState.READY

        frames = [
            marker.to_bytes(2, "little")
            for marker in range(17)
        ]
        for frame in frames:
            self.assertTrue(engine.send_audio_chunk(frame))

        queued = [engine._audio.get_nowait() for _ in range(engine._audio.qsize())]
        self.assertEqual(queued, frames[1:])

    def test_close_rejects_late_audio_and_keeps_blocked_finish_worker_visible(self) -> None:
        class BlockingFinishSocket(FakeSocket):
            def __init__(self) -> None:
                super().__init__()
                self.finish_started = threading.Event()
                self.release_finish = threading.Event()

            def send_text(self, text: str) -> None:
                frame = json.loads(text)
                if frame["type"] == "SessionFinish":
                    self.finish_started.set()
                    self.release_finish.wait(2.0)
                self.frames.append(frame)

        socket = BlockingFinishSocket()

        def connector(handler: Any) -> BlockingFinishSocket:
            handler.events.put({"type": "SessionCreated"})
            handler.events.put({"type": "SessionUpdated"})
            return socket

        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=lambda _event: None,
            connector=connector,
        )
        self.assertTrue(engine.connect())
        deadline = time.monotonic() + 2
        while engine.current_state != EngineState.READY and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(engine.current_state, EngineState.READY)

        started = time.monotonic()
        engine.close()
        elapsed = time.monotonic() - started

        self.assertLessEqual(elapsed, 0.25)
        self.assertTrue(socket.finish_started.is_set())
        self.assertNotEqual(engine.current_state, EngineState.CLOSED)
        self.assertIsNotNone(engine._thread)
        self.assertTrue(engine._thread and engine._thread.is_alive())
        self.assertFalse(engine.connect())
        self.assertFalse(engine.send_audio_chunk(b"\x01\x00"))

        socket.release_finish.set()
        self.assertIsNotNone(engine._thread)
        engine._thread.join(timeout=2.0)
        engine.close()

        self.assertEqual(engine.current_state, EngineState.CLOSED)
        self.assertIsNone(engine._thread)
        self.assertTrue(socket.closed)
        self.assertEqual(
            [frame["type"] for frame in socket.frames].count("SessionFinish"),
            1,
        )
        self.assertEqual(socket.frames[-1]["type"], "SessionFinish")

    def test_close_keeps_worker_visible_when_transport_close_blocks(self) -> None:
        class BlockingCloseSocket(FakeSocket):
            def __init__(self, handler: Any) -> None:
                super().__init__()
                self.handler = handler
                self.close_started = threading.Event()
                self.release_close = threading.Event()

            def send_text(self, text: str) -> None:
                super().send_text(text)
                frame = json.loads(text)
                if frame["type"] == "SessionFinish":
                    self.handler.events.put({"type": "SessionFinished"})

            def close(self) -> None:
                self.close_started.set()
                self.release_close.wait(2.0)
                super().close()

        socket: BlockingCloseSocket | None = None

        def connector(handler: Any) -> BlockingCloseSocket:
            nonlocal socket
            socket = BlockingCloseSocket(handler)
            handler.events.put({"type": "SessionCreated"})
            handler.events.put({"type": "SessionUpdated"})
            return socket

        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=lambda _event: None,
            connector=connector,
        )
        self.assertTrue(engine.connect())
        deadline = time.monotonic() + 2
        while engine.current_state != EngineState.READY and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(engine.current_state, EngineState.READY)
        self.assertIsNotNone(socket)

        started = time.monotonic()
        engine.close()
        elapsed = time.monotonic() - started

        self.assertLessEqual(elapsed, 0.25)
        self.assertTrue(socket and socket.close_started.is_set())
        self.assertNotEqual(engine.current_state, EngineState.CLOSED)
        self.assertIsNotNone(engine._thread)
        self.assertTrue(engine._thread and engine._thread.is_alive())

        self.assertIsNotNone(socket)
        socket.release_close.set()
        self.assertIsNotNone(engine._thread)
        engine._thread.join(timeout=2.0)
        engine.close()

        self.assertEqual(engine.current_state, EngineState.CLOSED)
        self.assertIsNone(engine._thread)
        self.assertTrue(socket.closed)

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
