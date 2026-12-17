from __future__ import annotations

import json
import ssl
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import certifi
from alibabacloud_tea_openapi import client as openapi_client
from darabonba.websocket import DefaultWebSocketClient

from app.config_store import DEFAULT_SETTINGS, ConfigStore
from app.engines.aidge_bidirectional import AidgeBidirectionalAdapter
from app.engines.base import EngineState
from app.session_manager import SessionManager, assert_business_event


def wait_until(predicate: Any, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def collect_keys(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            found.add(str(key))
            found.update(collect_keys(child))
    elif isinstance(value, list):
        for child in value:
            found.update(collect_keys(child))
    return found


class FakeSocket:
    def __init__(
        self,
        handler: Any = None,
        *,
        finish_tail: list[dict[str, Any]] | None = None,
        finish_delay: float = 0.02,
        reply_finished: bool = True,
    ) -> None:
        self.ws_client = self
        self.frames: list[dict[str, Any]] = []
        self.closed = False
        self.handler = handler
        self.finish_tail = list(finish_tail or [])
        self.finish_delay = finish_delay
        self.reply_finished = reply_finished
        self._frames_lock = threading.Lock()

    def send_text(self, text: str) -> None:
        frame = json.loads(text)
        with self._frames_lock:
            self.frames.append(frame)
        if (
            frame.get("type") == "SessionFinish"
            and self.reply_finished
            and self.handler is not None
        ):
            handler = self.handler
            tail = [dict(item) for item in self.finish_tail]
            delay = self.finish_delay

            def deliver() -> None:
                if delay > 0:
                    time.sleep(delay)
                for item in tail:
                    handler.events.put(item)
                handler.events.put(
                    {
                        "type": "SessionFinished",
                        "session_id": "sess",
                        "reason": "completed",
                        "usage_complete": True,
                    }
                )

            threading.Thread(
                target=deliver,
                name="aidge-test-tail",
                daemon=True,
            ).start()

    def close(self) -> None:
        self.closed = True

    def frame_types(self) -> list[str]:
        with self._frames_lock:
            return [str(frame.get("type") or "") for frame in self.frames]


class AidgeBidirectionalTests(unittest.TestCase):
    def test_settings_normalization_keeps_mode_and_provider_in_sync(self) -> None:
        qwen = ConfigStore._normalize_aliases(
            {
                **DEFAULT_SETTINGS,
                "active_provider": "qwen",
                "translation_mode": "single",
            }
        )
        bidirectional = ConfigStore._normalize_aliases(
            {
                **DEFAULT_SETTINGS,
                "active_provider": "qwen",
                "translation_mode": "bidirectional",
            }
        )
        self.assertEqual(qwen["active_provider"], "qwen")
        self.assertEqual(qwen["translation_mode"], "single")
        self.assertEqual(bidirectional["active_provider"], "aidge_bidirectional")
        self.assertEqual(bidirectional["translation_mode"], "bidirectional")

    def test_language_pair_is_chinese_english_only(self) -> None:
        with self.assertRaisesRegex(ValueError, "zh_en_only"):
            AidgeBidirectionalAdapter(
                access_key_id="",
                access_key_secret="",
                event_callback=None,
                language_pair=("ja", "en"),
            )

    def test_bidirectional_event_pairing_and_late_source_update(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "seg", "start_ms": 1000})
        engine._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "seg",
                "source_language": "en",
                "target_language": "zh",
                "text": "你好",
            }
        )
        self.assertEqual(len(events), 1)
        self.assertFalse(events[-1]["is_final"])
        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "tr",
                "start_ms": 900,
                "end_ms": 2100,
                "text": "Hello",
            }
        )
        self.assertFalse(events[-1]["is_final"])
        self.assertEqual(events[-1]["source_text"], "Hello")
        engine._handle_event({"type": "SegmentDone", "segment_id": "seg", "end_ms": 2200})
        self.assertEqual(events[-1]["source_text"], "Hello")
        self.assertTrue(events[-1]["is_final"])
        self.assertEqual(events[-1]["direction"], "en->zh")

    def test_contiguous_segments_wait_for_matching_transcription_and_final_boundary(
        self,
    ) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
        )
        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "previous",
                "start_ms": 0,
                "end_ms": 1750,
                "text": "Good morning, everyone.",
            }
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "next", "start_ms": 1720})
        engine._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "next",
                "source_language": "en",
                "target_language": "zh",
                "text": "我们已准备好开始季度业务回顾，并讨论下一轮产品发布计划。",
            }
        )
        self.assertFalse(events[-1]["is_final"])
        self.assertEqual(events[-1]["source_text"], "")

        engine._handle_event({"type": "SegmentDone", "segment_id": "next", "end_ms": 6840})
        self.assertFalse(events[-1]["is_final"])
        self.assertEqual(events[-1]["source_text"], "")

        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "current",
                "start_ms": 1912,
                "end_ms": 7250,
                "text": (
                    "We are ready to begin the quarterly business review and "
                    "discuss the next product launch plan."
                ),
            }
        )
        final_events = [event for event in events if event["is_final"]]
        self.assertEqual(len(final_events), 1)
        self.assertEqual(
            final_events[0]["source_text"],
            (
                "We are ready to begin the quarterly business review and "
                "discuss the next product launch plan."
            ),
        )
        self.assertEqual(
            final_events[0]["target_text"],
            "我们已准备好开始季度业务回顾，并讨论下一轮产品发布计划。",
        )
        snapshot = engine.diagnostics_snapshot()
        self.assertEqual(snapshot["segments"]["last_end_ms"], 6840)
        self.assertFalse(snapshot["has_unfinalized_segments"])

    def test_short_utterance_matches_transcription_starting_206ms_early(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "short", "start_ms": 7110})
        engine._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "short",
                "source_language": "zh",
                "target_language": "en",
                "text": "Thank you.",
            }
        )
        engine._handle_event({"type": "SegmentDone", "segment_id": "short", "end_ms": 7790})
        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "tr-short",
                "start_ms": 6904,
                "end_ms": 8100,
                "text": "谢谢。",
            }
        )
        finals = [event for event in events if event["is_final"]]
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0]["source_text"], "谢谢。")
        self.assertEqual(finals[0]["target_text"], "Thank you.")
        self.assertEqual(finals[0]["direction"], "zh->en")
        snapshot = engine.diagnostics_snapshot()
        self.assertFalse(snapshot["has_unfinalized_segments"])
        self.assertEqual(snapshot["segments"]["pending"], 0)

    def test_bidirectional_event_pairing_supports_chinese_to_english(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "zh-seg", "start_ms": 3000})
        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "zh-tr",
                "start_ms": 3000,
                "end_ms": 4200,
                "text": "我们开始吧",
            }
        )
        engine._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "zh-seg",
                "source_language": "zh",
                "target_language": "en",
                "text": "Let's begin",
                "start_ms": 3000,
                "end_ms": 4200,
            }
        )
        engine._handle_event({"type": "SegmentDone", "segment_id": "zh-seg", "end_ms": 4200})
        self.assertEqual(len(events), 2)
        self.assertEqual(events[-1]["source_text"], "我们开始吧")
        self.assertEqual(events[-1]["target_text"], "Let's begin")
        self.assertEqual(events[-1]["direction"], "zh->en")
        self.assertTrue(events[-1]["is_final"])

    def test_active_bilingual_partial_updates_without_previous_source_leak(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
        )
        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "previous",
                "start_ms": 0,
                "end_ms": 1750,
                "text": "Good morning, everyone.",
            }
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "next", "start_ms": 1720})
        engine._handle_event(
            {
                "type": "TranslationTextDelta",
                "segment_id": "next",
                "source_language": "en",
                "target_language": "zh",
                "text": "我们已准备好",
                "stash": "开始",
            }
        )
        self.assertEqual(events[-1]["source_text"], "")
        self.assertEqual(events[-1]["target_text"], "我们已准备好开始")
        self.assertFalse(events[-1]["is_final"])

        engine._handle_event(
            {
                "type": "TranscriptionTextDelta",
                "transcription_id": "current",
                "start_ms": 1912,
                "stash": "We are ready",
            }
        )
        self.assertEqual(events[-1]["source_text"], "We are ready")
        self.assertEqual(events[-1]["target_text"], "我们已准备好开始")
        self.assertFalse(events[-1]["is_final"])

    def test_full_snapshot_deltas_and_stale_event_guards(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "s", "start_ms": 1000})
        engine._handle_event(
            {
                "type": "LanguageDetected",
                "segment_id": "s",
                "direction": "en->zh",
                "source_language": "en",
                "target_language": "zh",
            }
        )
        engine._handle_event(
            {
                "type": "TranslationTextDelta",
                "segment_id": "s",
                "text": "Hello,",
                "stash": " welcome",
            }
        )
        self.assertEqual(events[-1]["target_text"], "Hello, welcome")
        engine._handle_event(
            {
                "type": "TranslationTextDelta",
                "segment_id": "s",
                "text": "Hello, welcome to",
                "stash": " Beijing",
            }
        )
        self.assertEqual(events[-1]["target_text"], "Hello, welcome to Beijing")

        engine._handle_event(
            {
                "type": "TranscriptionTextDelta",
                "transcription_id": "t1",
                "revision": 2,
                "start_ms": 1000,
                "text": "We are",
                "stash": " ready",
            }
        )
        self.assertEqual(events[-1]["source_text"], "We are ready")
        engine._handle_event(
            {
                "type": "TranscriptionTextDelta",
                "transcription_id": "t1",
                "revision": 1,
                "start_ms": 1000,
                "text": "STALE",
                "stash": " OLD",
            }
        )
        self.assertEqual(events[-1]["source_text"], "We are ready")
        engine._handle_event(
            {
                "type": "TranscriptionTextDelta",
                "transcription_id": "t1",
                "revision": 3,
                "start_ms": 1000,
                "text": "We are ready to",
                "stash": " go",
            }
        )
        self.assertEqual(events[-1]["source_text"], "We are ready to go")
        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "t1",
                "revision": 4,
                "text": "We are ready to go.",
            }
        )
        self.assertEqual(events[-1]["source_text"], "We are ready to go.")
        engine._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "s",
                "text": "你好，我们准备好出发。 ",
            }
        )
        engine._handle_event(
            {
                "type": "TranslationTextDelta",
                "segment_id": "s",
                "text": "STALE TARGET",
                "stash": "!",
            }
        )
        self.assertNotIn("STALE", events[-1]["target_text"])
        engine._handle_event({"type": "SegmentDone", "segment_id": "s", "end_ms": 3000})
        finals = [event for event in events if event["is_final"]]
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0]["source_text"], "We are ready to go.")
        self.assertEqual(finals[0]["target_text"], "你好，我们准备好出发。")
        snapshot = engine.diagnostics_snapshot()
        self.assertGreaterEqual(snapshot["transcriptions"]["stale_ignored"], 1)
        self.assertEqual(snapshot["translations"]["late_delta_ignored"], 1)

    def test_usage_reported_accumulates_dedupes_and_is_not_a_business_event(
        self,
    ) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
        )
        engine._handle_event(
            {
                "type": "UsageReported",
                "event_id": "evt-1",
                "usage_id": "u1",
                "status": "MQ_ACCEPTED",
                "usageMap": {
                    "InputAudioSeconds": "3",
                    "VoiceTranslationType": "AUDIO_TEXT",
                },
            }
        )
        engine._handle_event(
            {
                "type": "UsageReported",
                "event_id": "evt-duplicate",
                "usage_id": "u1",
                "status": "MQ_ACCEPTED",
                "usageMap": {
                    "InputAudioSeconds": "3",
                    "VoiceTranslationType": "AUDIO_TEXT",
                },
            }
        )
        engine._handle_event(
            {
                "type": "UsageReported",
                "event_id": "evt-2",
                "usage_id": "u2",
                "status": "MQ_ACCEPTED",
                "usageMap": {
                    "InputAudioSeconds": "2",
                    "VoiceTranslationType": "TEXT",
                },
            }
        )
        engine._handle_event({"type": "UsageReported", "usage": {"tokens": 2}})
        engine._handle_event(
            {
                "type": "UsageReported",
                "usage_id": "u3",
                "status": "MQ_ACCEPTED",
                "usage_map": {
                    "input_audio_seconds": "0",
                    "voice_translation_type": "TEXT",
                },
            }
        )
        self.assertEqual(events, [])
        snapshot = engine.diagnostics_snapshot()
        usage = snapshot["usage"]
        self.assertEqual(usage["events"], 5)
        self.assertEqual(usage["unique_records"], 3)
        self.assertEqual(usage["duplicates_ignored"], 1)
        self.assertEqual(usage["invalid_records"], 1)
        self.assertEqual(usage["total_input_audio_seconds"], 5)
        self.assertEqual(usage["by_type"], {"AUDIO_TEXT": 1, "TEXT": 2})
        self.assertEqual(usage["last"]["usage_id"], "u3")
        self.assertEqual(usage["last"]["status"], "MQ_ACCEPTED")
        self.assertEqual(usage["last"]["input_audio_seconds"], 0)
        self.assertEqual(usage["last"]["voice_translation_type"], "TEXT")
        self.assertNotIn("tokens", json.dumps(usage))
        state = engine.state_event()
        assert_business_event(state)
        self.assertNotIn("usage", collect_keys(state))
        self.assertNotIn("cost", collect_keys(state))

    def test_diagnostics_snapshot_and_state_event_are_privacy_safe(self) -> None:
        access_key_id = "AK_PRIVATE_CREDENTIAL_123"
        access_key_secret = "SK_PRIVATE_CREDENTIAL_456"
        source_secret = "PRIVATE_SOURCE_FRAGMENT"
        stash_secret = "PRIVATE_STASH_FRAGMENT"
        target_secret = "PRIVATE_TARGET_FRAGMENT"
        error_secret = "PRIVATE_ERROR_MESSAGE"
        event_type_secret = "PRIVATE_EVENT_TYPE"
        engine = AidgeBidirectionalAdapter(
            access_key_id=access_key_id,
            access_key_secret=access_key_secret,
            event_callback=lambda _event: None,
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "s", "start_ms": 100})
        engine._handle_event(
            {
                "type": "LanguageDetected",
                "segment_id": "s",
                "source_language": "en",
                "target_language": "zh",
                "direction": "en->zh",
            }
        )
        engine._handle_event(
            {
                "type": "TranscriptionTextDelta",
                "transcription_id": "t",
                "revision": 1,
                "start_ms": 100,
                "text": source_secret,
                "stash": stash_secret,
            }
        )
        engine._handle_event(
            {
                "type": "TranslationTextDelta",
                "segment_id": "s",
                "text": target_secret,
                "stash": stash_secret,
            }
        )
        engine._handle_event(
            {
                "type": "UsageReported",
                "usage_id": "u1",
                "status": "MQ_ACCEPTED",
                "usageMap": {
                    "InputAudioSeconds": "1",
                    "VoiceTranslationType": "TEXT",
                },
            }
        )
        engine._handle_event({"type": event_type_secret})
        error = engine._handle_event(
            {
                "type": "RealtimeError",
                "error": {
                    "code": "ServiceError",
                    "message": error_secret,
                    "fatal": True,
                    "retryable": True,
                },
            }
        )
        self.assertIsNotNone(error)
        snapshot = engine.diagnostics_snapshot()
        serialized = json.dumps(snapshot, ensure_ascii=False)
        for secret in (
            access_key_id,
            access_key_secret,
            source_secret,
            stash_secret,
            target_secret,
            error_secret,
            event_type_secret,
        ):
            self.assertNotIn(secret, serialized)
        self.assertIn("Other", snapshot["event_counts"])
        self.assertEqual(snapshot["event_counts"]["RealtimeError"], 1)
        self.assertEqual(snapshot["last_event_type"], "RealtimeError")
        self.assertIsInstance(snapshot["last_event_at_ms"], int)
        self.assertIsInstance(snapshot["last_event_age_ms"], (int, float))
        self.assertTrue(snapshot["has_unfinalized_segments"])
        self.assertTrue(snapshot["segments"]["unfinalized"])
        self.assertEqual(snapshot["segments"]["pending"], 1)
        self.assertEqual(snapshot["transcriptions"]["delta_events"], 1)
        self.assertEqual(snapshot["translations"]["delta_events"], 1)
        self.assertEqual(snapshot["usage"]["unique_records"], 1)
        self.assertEqual(snapshot["errors"]["last_code"], "ServiceError")
        self.assertTrue(snapshot["errors"]["last_fatal"])
        self.assertTrue(snapshot["errors"]["last_retryable"])
        self.assertIn("handshake_state", snapshot)

        state = engine.state_event()
        assert_business_event(state)
        serialized_state = json.dumps(state, ensure_ascii=False)
        for secret in (
            access_key_id,
            access_key_secret,
            source_secret,
            stash_secret,
            target_secret,
            error_secret,
            event_type_secret,
        ):
            self.assertNotIn(secret, serialized_state)
        self.assertNotIn("usage", collect_keys(state))
        self.assertNotIn("cost", collect_keys(state))

    def test_missing_segment_done_uses_bounded_grace_fallback(self) -> None:
        clock = [10.0]
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
            monotonic_clock=lambda: clock[0],
            segment_finalize_grace=1.0,
            unmatched_source_ttl=5.0,
            pending_segment_ttl=20.0,
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "s", "start_ms": 1000})
        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "t",
                "start_ms": 1050,
                "end_ms": 1800,
                "text": "Fallback source",
            }
        )
        engine._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "s",
                "source_language": "en",
                "target_language": "zh",
                "text": "回退译文",
            }
        )
        self.assertFalse(events[-1]["is_final"])
        clock[0] = 10.5
        engine._expire_pending()
        self.assertFalse(any(event["is_final"] for event in events))
        clock[0] = 11.01
        engine._expire_pending()
        finals = [
            event for event in events if event.get("type") == "subtitle" and event.get("is_final")
        ]
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0]["source_text"], "Fallback source")
        snapshot = engine.diagnostics_snapshot()
        self.assertEqual(snapshot["segments"]["fallback_finalized"], 1)
        self.assertEqual(snapshot["segments"]["pending"], 0)
        self.assertEqual(snapshot["segments"]["last_end_ms"], 1800)

        engine._handle_event(
            {
                "type": "SegmentDone",
                "segment_id": "s",
                "start_ms": 1000,
                "end_ms": 1900,
            }
        )
        self.assertEqual(len([event for event in events if event["is_final"]]), 1)
        self.assertEqual(engine.diagnostics_snapshot()["segments"]["late_done_ignored"], 1)

    def test_unmatched_source_expires_without_marking_final(self) -> None:
        clock = [20.0]
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
            monotonic_clock=lambda: clock[0],
            segment_finalize_grace=0.5,
            unmatched_source_ttl=2.0,
            pending_segment_ttl=10.0,
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "s", "start_ms": 1000})
        engine._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "s",
                "source_language": "en",
                "target_language": "zh",
                "text": "仅译文",
            }
        )
        engine._handle_event({"type": "SegmentDone", "segment_id": "s", "end_ms": 2000})
        self.assertFalse(any(event["is_final"] for event in events))

        clock[0] = 22.01
        engine._expire_pending()
        self.assertFalse(any(event["is_final"] for event in events))
        snapshot = engine.diagnostics_snapshot()
        self.assertEqual(snapshot["segments"]["expired_unmatched"], 1)
        self.assertEqual(snapshot["segments"]["pending"], 0)
        self.assertFalse(snapshot["has_unfinalized_segments"])

        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "late",
                "text": "Late source",
            }
        )
        self.assertFalse(any(event["is_final"] for event in events))

    def test_untranscribed_timestamps_match_by_order_without_leaking_old_source(
        self,
    ) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "s1", "start_ms": 1000})
        engine._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "s1",
                "source_language": "en",
                "target_language": "zh",
                "text": "第一句译文",
            }
        )
        engine._handle_event({"type": "SegmentDone", "segment_id": "s1", "end_ms": 2000})
        engine._handle_event({"type": "SegmentStarted", "segment_id": "s2", "start_ms": 3000})
        engine._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "s2",
                "source_language": "en",
                "target_language": "zh",
                "text": "第二句译文",
            }
        )
        engine._handle_event({"type": "SegmentDone", "segment_id": "s2", "end_ms": 4000})
        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "t1",
                "text": "First source",
            }
        )
        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "t2",
                "text": "Second source",
            }
        )
        finals = [event for event in events if event["is_final"]]
        self.assertEqual(len(finals), 2)
        self.assertEqual(finals[0]["source_text"], "First source")
        self.assertEqual(finals[0]["target_text"], "第一句译文")
        self.assertEqual(finals[1]["source_text"], "Second source")
        self.assertEqual(finals[1]["target_text"], "第二句译文")

        old_events: list[dict[str, Any]] = []
        other = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=old_events.append,
        )
        other._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "old",
                "text": "Old untimed source",
            }
        )
        other._handle_event({"type": "SegmentStarted", "segment_id": "new", "start_ms": 5000})
        other._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "new",
                "source_language": "en",
                "target_language": "zh",
                "text": "新译文",
            }
        )
        other._handle_event({"type": "SegmentDone", "segment_id": "new", "end_ms": 6000})
        self.assertFalse(any(event["is_final"] for event in old_events))
        self.assertTrue(all(event["source_text"] == "" for event in old_events))

    def test_direction_changed_segment_is_discarded_without_final(self) -> None:
        events: list[dict[str, Any]] = []
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
        )
        engine._handle_event({"type": "SegmentStarted", "segment_id": "s", "start_ms": 1000})
        engine._handle_event(
            {
                "type": "TranscriptionDone",
                "transcription_id": "t",
                "start_ms": 1000,
                "end_ms": 2000,
                "text": "source",
            }
        )
        engine._handle_event(
            {
                "type": "TranslationTextDone",
                "segment_id": "s",
                "source_language": "en",
                "target_language": "zh",
                "text": "译文",
            }
        )
        engine._handle_event(
            {
                "type": "SegmentDone",
                "segment_id": "s",
                "end_ms": 2000,
                "finish_reason": "direction_changed",
            }
        )
        self.assertFalse(any(event["is_final"] for event in events))
        snapshot = engine.diagnostics_snapshot()
        self.assertEqual(snapshot["segments"]["discarded"], 1)
        self.assertEqual(snapshot["segments"]["pending"], 0)

    def test_session_manager_routes_aidge_audio_through_send_audio_chunk(self) -> None:
        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=lambda _event: None,
        )
        engine._state = EngineState.READY
        manager = SessionManager(lambda: False)
        manager.register_engine("main", engine)
        manager.add_client("main", object())
        frame = b"\x01\x00" * 800

        self.assertTrue(manager.route_audio_frame("main", frame))
        self.assertEqual(engine._audio.get_nowait(), frame)

    def test_mock_connector_uses_one_socket_and_one_session_update(self) -> None:
        sockets: list[FakeSocket] = []

        def connector(handler: Any) -> FakeSocket:
            socket = FakeSocket(handler, finish_delay=0.01, reply_finished=True)
            sockets.append(socket)
            handler.events.put({"type": "SessionCreated"})
            handler.events.put({"type": "SessionUpdated"})
            return socket

        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=lambda _event: None,
            connector=connector,
            session_finish_drain=0.5,
        )
        self.assertTrue(engine.connect())
        self.assertTrue(wait_until(lambda: engine.current_state == EngineState.READY))
        self.assertTrue(engine.send_audio_chunk(b"\x00" * 320))
        self.assertTrue(wait_until(lambda: "InputAudioBufferAppend" in sockets[0].frame_types()))
        engine.close()
        self.assertEqual(len(sockets), 1)
        self.assertEqual(engine.session_update_count, 1)
        self.assertEqual(sockets[0].frame_types().count("SessionUpdate"), 1)
        self.assertIn("SessionFinish", sockets[0].frame_types())
        self.assertEqual(engine.current_state, EngineState.CLOSED)

    def test_close_drains_tail_events_and_blocks_audio_after_session_finish(
        self,
    ) -> None:
        tail_events = [
            {
                "type": "TranscriptionDone",
                "transcription_id": "tail-tr",
                "start_ms": 1000,
                "end_ms": 2000,
                "text": "Tail source",
            },
            {
                "type": "SegmentDone",
                "segment_id": "tail",
                "direction": "en->zh",
                "source_language": "en",
                "target_language": "zh",
                "start_ms": 1000,
                "end_ms": 2100,
            },
            {
                "type": "UsageReported",
                "usage_id": "billing-tail",
                "status": "MQ_ACCEPTED",
                "usageMap": {
                    "InputAudioSeconds": "2",
                    "VoiceTranslationType": "TEXT",
                },
            },
        ]
        sockets: list[FakeSocket] = []
        handlers: list[Any] = []
        events: list[dict[str, Any]] = []

        def connector(handler: Any) -> FakeSocket:
            socket = FakeSocket(
                handler,
                finish_tail=tail_events,
                finish_delay=0.04,
                reply_finished=True,
            )
            sockets.append(socket)
            handlers.append(handler)
            handler.events.put({"type": "SessionCreated"})
            handler.events.put({"type": "SessionUpdated"})
            return socket

        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
            connector=connector,
            session_finish_drain=0.8,
        )
        self.assertTrue(engine.connect())
        self.assertTrue(wait_until(lambda: engine.current_state == EngineState.READY))
        handlers[0].events.put({"type": "SegmentStarted", "segment_id": "tail", "start_ms": 1000})
        handlers[0].events.put(
            {
                "type": "TranslationTextDone",
                "segment_id": "tail",
                "source_language": "en",
                "target_language": "zh",
                "text": "尾部译文",
            }
        )
        self.assertTrue(
            wait_until(lambda: any(event.get("target_text") == "尾部译文" for event in events))
        )
        started = time.perf_counter()
        engine.close()
        elapsed = time.perf_counter() - started
        self.assertGreaterEqual(elapsed, 0.02)
        self.assertLess(elapsed, 0.8)
        finals = [
            event for event in events if event.get("type") == "subtitle" and event.get("is_final")
        ]
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0]["source_text"], "Tail source")
        self.assertEqual(finals[0]["target_text"], "尾部译文")
        snapshot = engine.diagnostics_snapshot()
        self.assertEqual(snapshot["usage"]["total_input_audio_seconds"], 2)
        self.assertTrue(snapshot["finish"]["sent"])
        self.assertTrue(snapshot["finish"]["received"])
        self.assertFalse(snapshot["finish"]["timed_out"])
        self.assertTrue(snapshot["finish"]["usage_complete"])
        self.assertEqual(snapshot["finish"]["reason"], "completed")
        self.assertGreater(snapshot["finish"]["wait_ms"], 0)
        frame_types = sockets[0].frame_types()
        finish_index = frame_types.index("SessionFinish")
        self.assertNotIn("InputAudioBufferAppend", frame_types[finish_index + 1 :])
        self.assertEqual(frame_types.count("SessionFinish"), 1)
        self.assertEqual(len(sockets), 1)
        self.assertFalse(engine.send_audio_chunk(b"\x00" * 320))

    def test_close_timeout_is_bounded_reported_and_does_not_reconnect(self) -> None:
        sockets: list[FakeSocket] = []

        def connector(handler: Any) -> FakeSocket:
            socket = FakeSocket(handler, reply_finished=False)
            sockets.append(socket)
            handler.events.put({"type": "SessionCreated"})
            handler.events.put({"type": "SessionUpdated"})
            return socket

        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=lambda _event: None,
            connector=connector,
            session_finish_drain=0.15,
            reconnect_base=0.05,
            thread_join_timeout=1.0,
        )
        self.assertTrue(engine.connect())
        self.assertTrue(wait_until(lambda: engine.current_state == EngineState.READY))
        engine.send_audio_chunk(b"\x01\x00" * 160)
        started = time.perf_counter()
        engine.close()
        elapsed = time.perf_counter() - started
        self.assertGreaterEqual(elapsed, 0.12)
        self.assertLess(elapsed, 0.7)
        snapshot = engine.diagnostics_snapshot()
        self.assertTrue(snapshot["finish"]["sent"])
        self.assertFalse(snapshot["finish"]["received"])
        self.assertTrue(snapshot["finish"]["timed_out"])
        self.assertGreaterEqual(snapshot["finish"]["wait_ms"], 100)
        self.assertEqual(engine.current_state, EngineState.CLOSED)
        frame_types = sockets[0].frame_types()
        finish_index = frame_types.index("SessionFinish")
        self.assertNotIn("InputAudioBufferAppend", frame_types[finish_index + 1 :])
        time.sleep(0.15)
        self.assertEqual(len(sockets), 1)

    def test_sdk_uses_certifi_ca_and_keeps_tls_verification_enabled(self) -> None:
        captured_runtime: dict[str, Any] = {}

        def fake_connect(_request: Any, runtime: dict[str, Any]) -> tuple[Any, Any]:
            captured_runtime.update(runtime)
            return mock.Mock(), mock.Mock()

        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=None,
        )
        with mock.patch.object(
            openapi_client,
            "new_websocket_client_and_connect",
            fake_connect,
        ):
            result = engine._sdk_connect(mock.sentinel.handler)

        self.assertIsNotNone(result)
        self.assertEqual(captured_runtime["ca"], certifi.where())
        self.assertTrue(Path(captured_runtime["ca"]).is_file())
        self.assertIs(captured_runtime["ignoreSSL"], False)

        sslopt = DefaultWebSocketClient(mock.Mock()).configure_tls(
            captured_runtime,
            "wss",
        )
        self.assertEqual(sslopt["cert_reqs"], ssl.CERT_REQUIRED)
        self.assertEqual(sslopt["ca_certs"], certifi.where())
        self.assertTrue(sslopt.get("check_hostname", True))

    def test_realtime_error_handling_clears_residual_audio_on_reconnect(self) -> None:
        sockets: list[FakeSocket] = []
        handlers: list[Any] = []
        events: list[dict[str, Any]] = []

        def connector(handler: Any) -> FakeSocket:
            socket = FakeSocket(handler, finish_delay=0.01, reply_finished=True)
            sockets.append(socket)
            handlers.append(handler)
            handler.events.put({"type": "SessionCreated"})
            handler.events.put({"type": "SessionUpdated"})
            return socket

        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=events.append,
            connector=connector,
            session_finish_drain=0.5,
            reconnect_base=0.15,
            reconnect_cap=0.15,
        )
        self.assertTrue(engine.connect())
        self.assertTrue(wait_until(lambda: engine.current_state == EngineState.READY))
        handlers[0].events.put(
            {
                "type": "RealtimeError",
                "error": {
                    "code": "InternalError",
                    "message": "PRIVATE_ERROR_BODY",
                    "fatal": True,
                    "retryable": True,
                },
            }
        )
        self.assertTrue(
            wait_until(
                lambda: (
                    engine.current_state != EngineState.READY
                    and engine.diagnostics_snapshot()["reconnect_count"] >= 1
                )
            )
        )
        engine._audio.put(b"\x01\x00" * 160)
        self.assertTrue(
            wait_until(lambda: len(sockets) == 2 and engine.current_state == EngineState.READY)
        )
        time.sleep(0.08)
        self.assertNotIn("InputAudioBufferAppend", sockets[1].frame_types())
        snapshot = engine.diagnostics_snapshot()
        self.assertEqual(snapshot["errors"]["last_code"], "InternalError")
        self.assertTrue(snapshot["errors"]["last_fatal"])
        self.assertTrue(snapshot["errors"]["last_retryable"])
        self.assertNotIn("PRIVATE_ERROR_BODY", json.dumps(snapshot))
        engine.close()
        time.sleep(0.08)
        self.assertEqual(len(sockets), 2)

    def test_main_loop_handles_code_errors_as_terminal_auth_failure(self) -> None:
        sockets: list[FakeSocket] = []

        def connector(handler: Any) -> FakeSocket:
            socket = FakeSocket(handler, reply_finished=False)
            sockets.append(socket)
            handler.events.put({"type": "SessionCreated"})
            handler.events.put({"type": "SessionUpdated"})
            handler.events.put({"type": "SystemNotice", "Code": "InvalidAccessKeyId"})
            return socket

        engine = AidgeBidirectionalAdapter(
            access_key_id="x",
            access_key_secret="y",
            event_callback=lambda _event: None,
            connector=connector,
            reconnect_base=0.05,
            reconnect_cap=0.05,
        )
        self.assertTrue(engine.connect())
        self.assertTrue(wait_until(lambda: engine.current_state == EngineState.AUTH_ERROR))
        self.assertTrue(wait_until(lambda: engine._thread is None or not engine._thread.is_alive()))
        self.assertEqual(len(sockets), 1)
        snapshot = engine.diagnostics_snapshot()
        self.assertEqual(snapshot["errors"]["last_code"], "InvalidAccessKeyId")
        self.assertEqual(snapshot["event_counts"]["Error"], 1)
        engine.close()


if __name__ == "__main__":
    unittest.main()
