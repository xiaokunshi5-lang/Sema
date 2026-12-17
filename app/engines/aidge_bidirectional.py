"""Experimental Alibaba Cloud Chinese-English bidirectional realtime translator."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import queue
import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

import certifi
from alibabacloud_aidge20260428.client import Client
from alibabacloud_aidge20260428.models import RealtimeSpeechTranslationRequest
from alibabacloud_tea_openapi.utils_models import Config
from alibabacloud_tea_openapi.websocket_utils import GeneralWebSocketHandler
from darabonba.runtime import RuntimeOptions

from app.engines.base import EngineState, RealtimeTranslatorEngine

MAX_TRACKED_SEGMENTS = 256
MAX_TRACKED_TRANSCRIPTIONS = 512
MAX_SEEN_USAGE_IDS = 2048
AUDIO_QUEUE_CHUNKS = 16
SESSION_FINISH_DRAIN_SEC = 3.0
SEGMENT_FINALIZE_GRACE_SEC = 1.5
UNMATCHED_SOURCE_TTL_SEC = 10.0
PENDING_SEGMENT_TTL_SEC = 30.0
RECONNECT_BASE_SEC = 1.0
RECONNECT_CAP_SEC = 16.0
THREAD_JOIN_TIMEOUT_SEC = 2.0

_KNOWN_EVENT_TYPES = frozenset(
    {
        "SessionCreate",
        "SessionCreated",
        "SessionUpdate",
        "SessionUpdated",
        "SessionFinish",
        "SessionFinished",
        "InputAudioBufferAppend",
        "InputAudioBufferCommit",
        "InputAudioBufferCommitted",
        "InputAudioBufferClear",
        "InputAudioBufferCleared",
        "InputAudioBufferSpeechStarted",
        "InputAudioBufferSpeechStopped",
        "SegmentStarted",
        "SegmentDone",
        "LanguageDetected",
        "TranscriptionTextDelta",
        "TranscriptionDone",
        "TranslationTextDelta",
        "TranslationTextDone",
        "TranslationAudioDelta",
        "TranslationAudioDone",
        "UsageReported",
        "RealtimeError",
        "ConversationItemCreated",
        "ConversationItemInputAudioTranscriptionText",
        "ConversationItemInputAudioTranscriptionCompleted",
        "ConversationItemInputAudioTranscriptionFailed",
        "ResponseCreated",
        "ResponseDone",
        "ResponseTextText",
        "ResponseTextDelta",
        "ResponseTextDone",
        "ResponseAudioDelta",
        "ResponseAudioDone",
        "ResponseAudioTranscriptText",
        "ResponseAudioTranscriptDelta",
        "ResponseAudioTranscriptDone",
        "ResponseOutputItemAdded",
        "ResponseOutputItemDone",
        "ResponseContentPartAdded",
        "ResponseContentPartDone",
    }
)
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_SAFE_ERROR_CODE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_SAFE_FINISH_REASONS = frozenset({"completed", "cancelled", "error"})
_NORMAL_SEGMENT_FINISH_REASONS = frozenset({"completed", "normal", "stop", "end_turn"})
_AUTH_ERROR_MARKERS = ("401", "403", "auth", "accesskey", "unauthorized", "forbidden")
_QUOTA_ERROR_MARKERS = ("quota", "429", "402", "throttl", "rate_limit", "ratelimit", "insufficient")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _ms_value(value: Any) -> int | float | None:
    number = _number(value)
    if number is None:
        return None
    return int(number) if number.is_integer() else number


def _first_ms(*values: Any) -> int | float | None:
    for value in values:
        result = _ms_value(value)
        if result is not None:
            return result
    return None


def _integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[+-]?\d+", text):
            try:
                return int(text)
            except ValueError:
                return None
    return None


def _text_value(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def _safe_token(value: Any, *, fallback: str = "") -> str:
    token = _text_value(value).strip()
    if token and _SAFE_TOKEN_RE.fullmatch(token):
        return token
    return fallback


def _safe_error_code(value: Any) -> str:
    code = _text_value(value).strip()
    if code and _SAFE_ERROR_CODE_RE.fullmatch(code):
        return code
    return "error"


def _safe_usage_id(value: Any) -> tuple[str, str]:
    raw = _text_value(value).strip()
    if not raw:
        return "", ""
    if len(raw) <= 256:
        dedup_key = raw
    else:
        dedup_key = "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()
    if _SAFE_TOKEN_RE.fullmatch(raw):
        return dedup_key, raw
    return dedup_key, "opaque:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _classify_protocol_code(code: str) -> EngineState:
    folded = code.casefold()
    if any(marker in folded for marker in _AUTH_ERROR_MARKERS):
        return EngineState.AUTH_ERROR
    if any(marker in folded for marker in _QUOTA_ERROR_MARKERS):
        return EngineState.QUOTA_ERROR
    return EngineState.RECONNECTING


def _classify_exception_state(error: Exception) -> EngineState:
    message = str(error).casefold()
    if any(marker in message for marker in _AUTH_ERROR_MARKERS):
        return EngineState.AUTH_ERROR
    if any(marker in message for marker in _QUOTA_ERROR_MARKERS):
        return EngineState.QUOTA_ERROR
    return EngineState.RECONNECTING


class _AidgeProtocolError(RuntimeError):
    """Sanitized protocol error that never carries upstream message text."""

    def __init__(
        self,
        code: str,
        *,
        fatal: bool | None = None,
        retryable: bool | None = None,
    ) -> None:
        self.code = _safe_error_code(code)
        self.fatal = fatal
        self.retryable = retryable
        self.engine_state = _classify_protocol_code(self.code)
        super().__init__(f"aidge_{self.code}")


class _EventHandler(GeneralWebSocketHandler):
    def __init__(self) -> None:
        super().__init__()
        # Keep billing/tail events intact; unbounded queue avoids silently dropping UsageReported.
        self.events: queue.Queue[dict[str, Any] | Exception] = queue.Queue()

    def _put(self, event: dict[str, Any] | Exception) -> None:
        self.events.put(event)

    def handle_general_message(self, session: Any, message: dict[str, Any]) -> None:
        if isinstance(message, dict):
            body = message.get("body", message)
        else:
            body = message
        if isinstance(body, (bytes, bytearray)):
            try:
                body = bytes(body).decode("utf-8")
            except UnicodeDecodeError:
                return
        if isinstance(body, str):
            try:
                body = json.loads(body)
            except json.JSONDecodeError:
                return
        if isinstance(body, dict):
            self._put(body)

    def handle_error(self, session: Any, error: Exception) -> None:
        self._put(error)

    def after_connection_closed(self, session: Any, code: int, reason: str) -> None:
        self._put(ConnectionError(f"WebSocket closed: {code} {reason}"))


class AidgeBidirectionalAdapter(RealtimeTranslatorEngine):
    """One upstream socket; Alibaba detects zh/en and translates in either direction."""

    def __init__(
        self,
        *,
        access_key_id: str,
        access_key_secret: str,
        event_callback: Any,
        window_id: str = "main",
        channel_id: str = "main",
        language_pair: tuple[str, str] = ("zh", "en"),
        connector: Any = None,
        session_finish_drain: float = SESSION_FINISH_DRAIN_SEC,
        segment_finalize_grace: float = SEGMENT_FINALIZE_GRACE_SEC,
        unmatched_source_ttl: float = UNMATCHED_SOURCE_TTL_SEC,
        pending_segment_ttl: float = PENDING_SEGMENT_TTL_SEC,
        reconnect_base: float = RECONNECT_BASE_SEC,
        reconnect_cap: float = RECONNECT_CAP_SEC,
        thread_join_timeout: float = THREAD_JOIN_TIMEOUT_SEC,
        monotonic_clock: Callable[[], float] | None = None,
        **_: Any,
    ) -> None:
        self.access_key_id = access_key_id.strip()
        self.access_key_secret = access_key_secret.strip()
        self.event_callback = event_callback
        self.window_id, self.channel_id = window_id, channel_id
        if len(language_pair) != 2 or set(language_pair) != {"zh", "en"}:
            raise ValueError("aidge_bidirectional_supports_zh_en_only")
        self.language_pair = tuple(language_pair)
        self.source_lang, self.target_lang = "auto", "zh"
        self.provider = "aidge_bidirectional"
        self._connector = connector or self._sdk_connect
        self._session_finish_drain = max(0.0, float(session_finish_drain))
        self._segment_finalize_grace = max(0.0, float(segment_finalize_grace))
        self._unmatched_source_ttl = max(0.0, float(unmatched_source_ttl))
        self._pending_segment_ttl = max(0.0, float(pending_segment_ttl))
        self._reconnect_base = max(0.0, float(reconnect_base))
        self._reconnect_cap = max(self._reconnect_base, float(reconnect_cap))
        self._thread_join_timeout = max(0.0, float(thread_join_timeout))
        self._clock = monotonic_clock or time.monotonic

        self._state = EngineState.IDLE
        self._lock = threading.RLock()
        self._socket_lock = threading.RLock()
        self._close_lock = threading.RLock()
        self._socket: Any = None
        self._handler: _EventHandler | None = None
        self._stop = threading.Event()
        self._finishing = threading.Event()
        self._finish_received = threading.Event()
        self._finish_done = threading.Event()
        self._thread: threading.Thread | None = None
        self._audio: queue.Queue[bytes] = queue.Queue(maxsize=AUDIO_QUEUE_CHUNKS)
        self._session_update_count = 0
        self._session_active = False
        self._finish_sent = False
        self._finish_timed_out = False
        self._finish_started_at: float | None = None
        self._finish_deadline: float | None = None
        self._finish_wait_ms: float | None = None
        self._finish_usage_complete: bool | None = None
        self._finish_reason = ""
        self._handshake_state = "idle"
        self._connection_attempt_count = 0
        self._reconnect_count = 0
        self._next_reconnect_backoff = 0.0
        self._event_seq = 0

        # All fields below are protected by _lock and are privacy-safe counters/timestamps.
        self._segments: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._terminal_segments: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._transcriptions: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._used_transcription_ids: OrderedDict[str, str] = OrderedDict()

        self._event_counts: dict[str, int] = {}
        self._event_total = 0
        self._last_event_type = ""
        self._last_event_at_ms: int | None = None
        self._last_event_monotonic: float | None = None

        self._segment_started_count = 0
        self._segment_done_count = 0
        self._segments_finalized_count = 0
        self._segments_fallback_finalized_count = 0
        self._segments_discarded_count = 0
        self._segments_expired_unmatched_count = 0
        self._segments_expired_incomplete_count = 0
        self._late_segment_done_count = 0
        self._last_segment_start_ms: int | float | None = None
        self._last_segment_end_ms: int | float | None = None
        self._last_segment_finalized_at_ms: int | None = None

        self._transcription_delta_count = 0
        self._transcription_done_count = 0
        self._transcription_completed_count = 0
        self._transcription_error_count = 0
        self._transcription_stale_count = 0
        self._transcription_expired_count = 0
        self._last_transcription_start_ms: int | float | None = None
        self._last_transcription_end_ms: int | float | None = None
        self._last_transcription_revision: int | None = None
        self._last_transcription_at_ms: int | None = None

        self._translation_delta_count = 0
        self._translation_done_count = 0
        self._translation_partial_emitted_count = 0
        self._translation_final_emitted_count = 0
        self._translation_late_delta_ignored_count = 0
        self._last_translation_at_ms: int | None = None

        self._usage_event_count = 0
        self._usage_unique_count = 0
        self._usage_duplicate_count = 0
        self._usage_invalid_count = 0
        self._usage_total_input_audio_seconds = 0
        self._usage_by_type: dict[str, int] = {}
        self._usage_seen: OrderedDict[str, None] = OrderedDict()
        self._last_usage: dict[str, Any] | None = None
        self._last_usage_at_ms: int | None = None

        self._error_count = 0
        self._last_error_code = ""
        self._last_error_fatal: bool | None = None
        self._last_error_retryable: bool | None = None
        self._last_error_at_ms: int | None = None

    @property
    def current_state(self) -> EngineState:
        with self._lock:
            return self._state

    @property
    def session_update_count(self) -> int:
        with self._lock:
            return self._session_update_count

    def _diagnostics_summary_locked(self) -> dict[str, Any]:
        age_ms: float | None = None
        if self._last_event_monotonic is not None:
            age_ms = round(max(0.0, (self._clock() - self._last_event_monotonic) * 1000), 1)
        pending = len(self._segments)
        return {
            "handshake_state": self._handshake_state,
            "event_count": self._event_total,
            "last_event_type": self._last_event_type,
            "last_event_age_ms": age_ms,
            "pending_segments": pending,
            "has_unfinalized_segments": pending > 0,
            "finish_timed_out": self._finish_timed_out,
        }

    def diagnostics_summary(self) -> dict[str, Any]:
        """Return a lightweight privacy-safe summary suitable for engine_state events."""

        with self._lock:
            return self._diagnostics_summary_locked()

    def diagnostics_snapshot(self) -> dict[str, Any]:
        """Return privacy-safe observability data without subtitle text or credentials."""

        with self._lock:
            now_mono = self._clock()
            now_wall_ms = int(time.time() * 1000)
            age_ms: float | None = None
            if self._last_event_monotonic is not None:
                age_ms = round(max(0.0, (now_mono - self._last_event_monotonic) * 1000), 1)
            pending_segments = list(self._segments.values())
            tracked_transcriptions = list(self._transcriptions.values())
            last_usage = dict(self._last_usage) if self._last_usage is not None else None
            return {
                "provider": self.provider,
                "state": self._state.value,
                "handshake_state": self._handshake_state,
                "socket_connected": self._socket is not None,
                "session_active": self._session_active,
                "session_update_count": self._session_update_count,
                "connection_attempts": self._connection_attempt_count,
                "reconnect_count": self._reconnect_count,
                "snapshot_at_ms": now_wall_ms,
                "event_total": self._event_total,
                "event_counts": dict(self._event_counts),
                "last_event_type": self._last_event_type,
                "last_event_at_ms": self._last_event_at_ms,
                "last_event_monotonic": self._last_event_monotonic,
                "last_event_age_ms": age_ms,
                "has_unfinalized_segments": bool(pending_segments),
                "segments": {
                    "started": self._segment_started_count,
                    "done": self._segment_done_count,
                    "finalized": self._segments_finalized_count,
                    "fallback_finalized": self._segments_fallback_finalized_count,
                    "discarded": self._segments_discarded_count,
                    "expired_unmatched": self._segments_expired_unmatched_count,
                    "expired_incomplete": self._segments_expired_incomplete_count,
                    "late_done_ignored": self._late_segment_done_count,
                    "pending": len(pending_segments),
                    "pending_with_source": sum(
                        1 for item in pending_segments if item.get("source_confirmed")
                    ),
                    "pending_with_translation_final": sum(
                        1 for item in pending_segments if item.get("translation_final")
                    ),
                    "unfinalized": bool(pending_segments),
                    "last_start_ms": self._last_segment_start_ms,
                    "last_end_ms": self._last_segment_end_ms,
                    "last_finalized_at_ms": self._last_segment_finalized_at_ms,
                },
                "transcriptions": {
                    "delta_events": self._transcription_delta_count,
                    "done_events": self._transcription_done_count,
                    "completed": self._transcription_completed_count,
                    "errors": self._transcription_error_count,
                    "stale_ignored": self._transcription_stale_count,
                    "expired": self._transcription_expired_count,
                    "tracked": len(tracked_transcriptions),
                    "final_unassigned": sum(
                        1 for item in tracked_transcriptions if item.get("final")
                    ),
                    "last_revision": self._last_transcription_revision,
                    "last_start_ms": self._last_transcription_start_ms,
                    "last_end_ms": self._last_transcription_end_ms,
                    "last_event_at_ms": self._last_transcription_at_ms,
                },
                "translations": {
                    "delta_events": self._translation_delta_count,
                    "done_events": self._translation_done_count,
                    "partial_emitted": self._translation_partial_emitted_count,
                    "final_emitted": self._translation_final_emitted_count,
                    "late_delta_ignored": self._translation_late_delta_ignored_count,
                    "pending": sum(1 for item in pending_segments if item.get("translation_final")),
                    "last_event_at_ms": self._last_translation_at_ms,
                },
                "usage": {
                    "events": self._usage_event_count,
                    "unique_records": self._usage_unique_count,
                    "duplicates_ignored": self._usage_duplicate_count,
                    "invalid_records": self._usage_invalid_count,
                    "total_input_audio_seconds": self._usage_total_input_audio_seconds,
                    "by_type": dict(self._usage_by_type),
                    "last": last_usage,
                    "last_event_at_ms": self._last_usage_at_ms,
                },
                "errors": {
                    "count": self._error_count,
                    "last_code": self._last_error_code,
                    "last_fatal": self._last_error_fatal,
                    "last_retryable": self._last_error_retryable,
                    "last_at_ms": self._last_error_at_ms,
                },
                "finish": {
                    "sent": self._finish_sent,
                    "received": self._finish_received.is_set(),
                    "timed_out": self._finish_timed_out,
                    "usage_complete": self._finish_usage_complete,
                    "reason": self._finish_reason,
                    "wait_ms": self._finish_wait_ms,
                    "budget_ms": round(self._session_finish_drain * 1000),
                },
            }

    def state_event(self) -> dict[str, Any]:
        with self._lock:
            state = self._state
            summary = self._diagnostics_summary_locked()
        return {
            "type": "engine_state",
            "state": state.value,
            "reason": "experimental_bidirectional",
            "health_status": state.value,
            "window_id": self.window_id,
            "channel_id": self.channel_id,
            "reconnect_attempt": self._reconnect_count,
            "backoff_seconds": round(self._next_reconnect_backoff, 3),
            "diagnostics": summary,
        }

    def _set_state(self, state: EngineState, reason: str = "") -> None:
        with self._lock:
            changed = state != self._state
            self._state = state
        if changed and self.event_callback:
            try:
                self.event_callback({**self.state_event(), "reason": reason or state.value})
            except Exception:
                pass

    def _emit(self, payload: dict[str, Any]) -> None:
        if self.event_callback:
            try:
                self.event_callback(payload)
            except Exception:
                pass

    def _sdk_connect(self, handler: _EventHandler) -> Any:
        client = Client(
            Config(
                access_key_id=self.access_key_id,
                access_key_secret=self.access_key_secret,
                endpoint="aidge.cn-beijing.aliyuncs.com",
                ca=certifi.where(),
            )
        )
        runtime = RuntimeOptions(
            web_socket_handler=handler,
            web_socket_handshake_timeout=15000,
            web_socket_enable_reconnect=False,
            ignore_ssl=False,
            autoretry=False,
            max_attempts=1,
        )
        return client.realtime_speech_translation_with_options(
            RealtimeSpeechTranslationRequest(), runtime
        ).web_socket_client

    def connect(self) -> bool:
        if not self.access_key_id or not self.access_key_secret:
            with self._lock:
                self._handshake_state = "auth_error"
            self._set_state(EngineState.AUTH_ERROR, "missing_aidge_access_key")
            return False
        with self._lock:
            if self._thread and self._thread.is_alive():
                return True
            self._stop.clear()
            self._finishing.clear()
            self._finish_received.clear()
            self._finish_done.clear()
            self._finish_sent = False
            self._finish_timed_out = False
            self._finish_started_at = None
            self._finish_deadline = None
            self._finish_wait_ms = None
            self._finish_usage_complete = None
            self._finish_reason = ""
            self._session_active = False
            self._handshake_state = "connecting"
            self._next_reconnect_backoff = 0.0
            thread = threading.Thread(
                target=self._run,
                name="aidge-bidirectional",
                daemon=True,
            )
            self._thread = thread
        self._clear_audio_queue()
        self._set_state(EngineState.CONNECTING, "aidge_connecting")
        thread.start()
        return True

    @staticmethod
    def _send(socket: Any, kind: str, **fields: Any) -> None:
        socket.ws_client.send_text(
            json.dumps(
                {"type": kind, "event_id": str(uuid.uuid4()), **fields},
                ensure_ascii=False,
            )
        )

    def _send_on_socket(self, socket: Any, kind: str, **fields: Any) -> bool:
        with self._socket_lock:
            if self._socket is not socket or self._stop.is_set():
                raise ConnectionError("aidge_socket_closed")
            if kind == "InputAudioBufferAppend" and (self._finishing.is_set() or self._finish_sent):
                return False
            self._send(socket, kind, **fields)
            return True

    def _clear_audio_queue(self) -> None:
        while True:
            try:
                self._audio.get_nowait()
            except queue.Empty:
                return

    def _wait_event(self, handler: _EventHandler, expected: str, timeout: float) -> dict[str, Any]:
        deadline = self._clock() + timeout
        while not self._stop.is_set() and not self._finishing.is_set():
            remaining = deadline - self._clock()
            if remaining <= 0:
                raise TimeoutError(f"aidge_timeout_waiting_{expected}")
            try:
                event = handler.events.get(timeout=min(0.05, remaining))
            except queue.Empty:
                continue
            if isinstance(event, Exception):
                raise event
            kind = str(event.get("type") or "")
            if kind == expected and self._extract_protocol_error(event) is None:
                with self._lock:
                    self._observe_event_locked(event)
                    if expected == "SessionCreated":
                        self._handshake_state = "session_created"
                    elif expected == "SessionUpdated":
                        self._handshake_state = "session_updated"
                return event
            protocol_error = self._handle_event(event)
            if protocol_error is not None:
                raise protocol_error
        raise RuntimeError("aidge_stopped")

    def _drain_queued_events(self, handler: _EventHandler) -> None:
        while not self._finish_received.is_set():
            try:
                event = handler.events.get_nowait()
            except queue.Empty:
                return
            if isinstance(event, Exception):
                continue
            protocol_error = self._handle_event(event)
            if protocol_error is not None:
                return

    def _run(self) -> None:
        delay = self._reconnect_base
        terminal_state: EngineState | None = None
        while not self._stop.is_set():
            if self._finishing.is_set():
                break

            # A reconnect must never replay audio accepted by a previous upstream session.
            self._clear_audio_queue()
            stale_payloads: list[dict[str, Any]] = []
            with self._lock:
                self._settle_pending_segments_locked(
                    self._clock(), stale_payloads, reason="reconnect"
                )
                self._transcriptions.clear()
                self._terminal_segments.clear()
                self._used_transcription_ids.clear()
                self._session_active = False
                self._handshake_state = "connecting"
                self._connection_attempt_count += 1
            for payload in stale_payloads:
                self._emit(payload)

            handler: _EventHandler = _EventHandler()
            socket: Any = None
            reconnect_needed = False
            unsolicited_finished = False
            try:
                socket = self._connector(handler)
                if self._stop.is_set() or self._finishing.is_set():
                    try:
                        socket.close()
                    except Exception:
                        pass
                    break
                with self._socket_lock:
                    self._socket, self._handler = socket, handler
                    self._finish_received.clear()
                    self._finish_done.clear()
                    self._finish_sent = False
                    self._finish_deadline = None

                self._send_on_socket(
                    socket,
                    "SessionCreate",
                    session={"mode": "bidirectional", "language_pair": list(self.language_pair)},
                )
                self._wait_event(handler, "SessionCreated", 20)
                if self._stop.is_set() or self._finishing.is_set():
                    break
                self._send_on_socket(
                    socket,
                    "SessionUpdate",
                    session={
                        "input_audio": {
                            "format": "pcm_s16le",
                            "sample_rate": 16000,
                            "channels": 1,
                        },
                        "output": {"modalities": ["text"]},
                        "transcription": {"enabled": True},
                        "turn_detection": {
                            "type": "server_vad",
                            "threshold": 0.2,
                            "silence_duration_ms": 800,
                        },
                    },
                )
                self._wait_event(handler, "SessionUpdated", 20)
                with self._lock:
                    self._session_update_count += 1
                    self._session_active = True
                    self._handshake_state = "ready"
                    self._next_reconnect_backoff = 0.0
                self._set_state(EngineState.READY, "aidge_ready")
                delay = self._reconnect_base

                while not self._stop.is_set():
                    self._expire_pending()
                    now = self._clock()
                    if self._finishing.is_set():
                        deadline = self._finish_deadline
                        if deadline is not None and now >= deadline:
                            self._drain_queued_events(handler)
                            if not self._finish_received.is_set():
                                with self._lock:
                                    self._finish_timed_out = True
                                    self._handshake_state = "timed_out"
                                    self._finish_done.set()
                            break
                    else:
                        try:
                            chunk = self._audio.get_nowait()
                        except queue.Empty:
                            chunk = None
                        if chunk:
                            encoded = base64.b64encode(chunk).decode("ascii")
                            with self._socket_lock:
                                if (
                                    not self._finishing.is_set()
                                    and not self._stop.is_set()
                                    and self._socket is socket
                                    and not self._finish_sent
                                ):
                                    self._send(
                                        socket,
                                        "InputAudioBufferAppend",
                                        audio=encoded,
                                    )

                    if self._finish_received.is_set():
                        unsolicited_finished = not self._finishing.is_set()
                        break
                    try:
                        event = handler.events.get(timeout=0.02)
                    except queue.Empty:
                        continue
                    if isinstance(event, Exception):
                        if self._finishing.is_set() and self._finish_received.is_set():
                            break
                        raise event
                    protocol_error = self._handle_event(event)
                    if protocol_error is not None:
                        raise protocol_error
                    if self._finish_received.is_set():
                        unsolicited_finished = not self._finishing.is_set()
                        break
            except Exception as error:
                if not self._stop.is_set() and not self._finishing.is_set():
                    if isinstance(error, _AidgeProtocolError):
                        state = error.engine_state
                    else:
                        state = _classify_exception_state(error)
                    with self._lock:
                        self._handshake_state = state.value
                    self._set_state(state, "aidge_connection_failed")
                    if state in {EngineState.AUTH_ERROR, EngineState.QUOTA_ERROR}:
                        terminal_state = state
                    else:
                        reconnect_needed = True
            finally:
                with self._socket_lock:
                    if self._socket is socket:
                        self._socket = self._handler = None
                    self._finish_deadline = None
                with self._lock:
                    self._session_active = False
                self._clear_audio_queue()
                if socket is not None:
                    try:
                        socket.close()
                    except Exception:
                        pass
                if self._finishing.is_set() and not self._finish_done.is_set():
                    with self._lock:
                        if not self._finish_received.is_set():
                            self._finish_timed_out = True
                            self._handshake_state = "timed_out"
                        self._finish_done.set()
                cleanup_payloads: list[dict[str, Any]] = []
                with self._lock:
                    self._settle_pending_segments_locked(
                        self._clock(), cleanup_payloads, reason="connection_closed"
                    )
                    self._transcriptions.clear()
                    self._terminal_segments.clear()
                for payload in cleanup_payloads:
                    self._emit(payload)

            if terminal_state is not None:
                break
            if unsolicited_finished:
                with self._lock:
                    self._handshake_state = "finished"
                self._set_state(EngineState.CLOSED, "aidge_session_finished")
                break
            if self._finishing.is_set() or self._stop.is_set():
                break
            if not reconnect_needed:
                break
            with self._lock:
                self._reconnect_count += 1
                self._handshake_state = "reconnecting"
                self._next_reconnect_backoff = delay
            if self._stop.wait(delay):
                break
            with self._lock:
                self._next_reconnect_backoff = 0.0
            delay = min(
                self._reconnect_cap,
                delay * 2 if delay > 0 else self._reconnect_cap,
            )

        if self._stop.is_set() or self._finishing.is_set():
            with self._lock:
                if self._finish_timed_out:
                    self._handshake_state = "timed_out"
                elif self._finish_received.is_set():
                    self._handshake_state = "finished"
            self._set_state(EngineState.CLOSED, "aidge_closed")

    def _remember(
        self,
        mapping: OrderedDict[str, dict[str, Any]],
        key: str,
        value: dict[str, Any],
        *,
        limit: int = MAX_TRACKED_SEGMENTS,
    ) -> None:
        mapping[key] = value
        mapping.move_to_end(key)
        while len(mapping) > limit:
            mapping.popitem(last=False)

    def _safe_event_type(self, kind: str, event: dict[str, Any]) -> str:
        if kind in _KNOWN_EVENT_TYPES:
            return kind
        if kind.casefold() in {"error", "realtimeerror"}:
            return "RealtimeError"
        if "Code" in event:
            return "Error"
        return "Other"

    def _observe_event_locked(self, event: dict[str, Any]) -> tuple[str, int, float]:
        kind = str(event.get("type") or "")
        safe_type = self._safe_event_type(kind, event)
        self._event_counts[safe_type] = self._event_counts.get(safe_type, 0) + 1
        self._event_total += 1
        self._last_event_type = safe_type
        now = self._clock()
        self._last_event_monotonic = now
        self._last_event_at_ms = int(time.time() * 1000)
        self._event_seq += 1
        return kind, self._event_seq, now

    def _extract_protocol_error(
        self, event: dict[str, Any]
    ) -> tuple[str, bool | None, bool | None] | None:
        kind = str(event.get("type") or "")
        nested = event.get("error") if isinstance(event.get("error"), dict) else {}
        if kind.casefold() in {"error", "realtimeerror"}:
            code = nested.get("code") or event.get("code") or kind
            fatal = nested.get("fatal") if isinstance(nested.get("fatal"), bool) else None
            retryable = (
                nested.get("retryable") if isinstance(nested.get("retryable"), bool) else None
            )
            return _safe_error_code(code), fatal, retryable
        if "Code" in event:
            raw_code = str(event.get("Code") or "").strip()
            if raw_code.casefold() not in {"", "0", "200", "ok", "success"}:
                return _safe_error_code(raw_code), None, None
        return None

    def _record_protocol_error_locked(
        self,
        code: str,
        fatal: bool | None,
        retryable: bool | None,
    ) -> None:
        self._error_count += 1
        self._last_error_code = _safe_error_code(code)
        self._last_error_fatal = fatal
        self._last_error_retryable = retryable
        self._last_error_at_ms = int(time.time() * 1000)

    def _new_segment(self, segment_id: str, seq: int, now: float) -> dict[str, Any]:
        return {
            "id": None,
            "segment_id": segment_id,
            "start": None,
            "end": None,
            "source": "",
            "target": "",
            "source_lang": "",
            "target_lang": "",
            "created_seq": seq,
            "created_at": now,
            "started": False,
            "started_at": None,
            "translation_final": False,
            "translation_done_at": None,
            "translation_done_seq": None,
            "segment_done": False,
            "segment_done_at": None,
            "segment_done_seq": None,
            "finish_reason": "",
            "matched_transcription_id": None,
            "source_confirmed": False,
            "source_matched_at": None,
            "source_end": None,
            "delta_text": "",
            "delta_stash": "",
            "last_emitted_signature": None,
            "final_emitted": False,
        }

    def _segment_for_locked(self, segment_id: str, seq: int, now: float) -> dict[str, Any] | None:
        if segment_id in self._terminal_segments:
            return None
        segment = self._segments.get(segment_id)
        if segment is None:
            segment = self._new_segment(segment_id, seq, now)
            self._remember(self._segments, segment_id, segment)
        return segment

    def _apply_languages_locked(self, segment: dict[str, Any], event: dict[str, Any]) -> None:
        source_language = _text_value(event.get("source_language")).strip().lower()
        target_language = _text_value(event.get("target_language")).strip().lower()
        if source_language in self.language_pair:
            segment["source_lang"] = source_language
        if target_language in self.language_pair:
            segment["target_lang"] = target_language
        direction = _text_value(event.get("direction")).strip().lower()
        for separator in ("->", "→"):
            if separator in direction:
                left, right = direction.split(separator, 1)
                left, right = left.strip(), right.strip()
                if left in self.language_pair and right in self.language_pair and left != right:
                    segment["source_lang"] = left
                    segment["target_lang"] = right
                break

    def _apply_segment_times_locked(self, segment: dict[str, Any], event: dict[str, Any]) -> None:
        start = _first_ms(event.get("start_ms"), event.get("start_time"))
        end = _first_ms(event.get("end_ms"), event.get("end_time"))
        if start is not None:
            segment["start"] = start
            self._last_segment_start_ms = start
        if end is not None:
            segment["end"] = end
            self._last_segment_end_ms = end
        self._apply_languages_locked(segment, event)

    def _remember_terminal_locked(self, segment_id: str, status: str) -> None:
        self._terminal_segments[segment_id] = {"status": status}
        self._terminal_segments.move_to_end(segment_id)
        while len(self._terminal_segments) > MAX_TRACKED_SEGMENTS:
            self._terminal_segments.popitem(last=False)

    def _discard_segment_locked(self, segment_id: str, segment: dict[str, Any]) -> None:
        self._segments.pop(segment_id, None)
        segment["final_emitted"] = True
        self._remember_terminal_locked(segment_id, "discarded")
        self._segments_discarded_count += 1

    def _normalized_segment_finish_reason(self, value: Any) -> str:
        reason = _text_value(value).strip().casefold()
        if not reason:
            return ""
        return _safe_token(reason, fallback="invalid").casefold()

    def _active_match_score(
        self, segment: dict[str, Any], transcription: dict[str, Any]
    ) -> tuple[int, int, int] | None:
        snapshot = str(transcription.get("snapshot") or "")
        if not snapshot.strip():
            return None
        segment_start = _number(segment.get("start"))
        segment_end = _number(segment.get("end"))
        transcription_start = _number(transcription.get("start"))
        transcription_end = _number(transcription.get("end"))
        if segment_start is None or transcription_start is None:
            return None
        offset = transcription_start - segment_start
        if offset < -150 or offset > 700:
            return None
        if transcription_end is not None and transcription_end <= segment_start + 40:
            return None
        if segment_end is not None and transcription_end is not None:
            duration = max(1.0, segment_end - segment_start)
            overlap = min(segment_end, transcription_end) - max(segment_start, transcription_start)
            minimum_overlap = min(80.0, max(20.0, duration * 0.1))
            if overlap < minimum_overlap:
                return None
        return (
            int(round(abs(offset))),
            -int(transcription.get("updated_seq") or 0),
            -len(snapshot),
        )

    def _refresh_provisional_sources_locked(self) -> None:
        unconfirmed = [
            (segment_id, segment)
            for segment_id, segment in self._segments.items()
            if not segment.get("source_confirmed") and not segment.get("matched_transcription_id")
        ]
        candidates = [
            (transcription_id, transcription)
            for transcription_id, transcription in self._transcriptions.items()
            if not transcription.get("final") and str(transcription.get("snapshot") or "").strip()
        ]
        pairs: list[tuple[tuple[int, int, int], int, str, str]] = []
        for segment_id, segment in unconfirmed:
            for transcription_id, transcription in candidates:
                score = self._active_match_score(segment, transcription)
                if score is not None:
                    pairs.append(
                        (
                            score,
                            int(segment.get("created_seq") or 0),
                            transcription_id,
                            segment_id,
                        )
                    )
        pairs.sort()
        assigned_segments: set[str] = set()
        claimed_transcriptions: set[str] = set()
        source_by_segment: dict[str, str] = {}
        for _score, _created_seq, transcription_id, segment_id in pairs:
            if segment_id in assigned_segments or transcription_id in claimed_transcriptions:
                continue
            source_by_segment[segment_id] = str(
                self._transcriptions[transcription_id].get("snapshot") or ""
            )
            assigned_segments.add(segment_id)
            claimed_transcriptions.add(transcription_id)

        remaining = [
            (transcription_id, transcription)
            for transcription_id, transcription in candidates
            if transcription_id not in claimed_transcriptions
            and _number(transcription.get("start")) is None
        ]
        remaining.sort(
            key=lambda item: (
                int(item[1].get("first_seq") or 0),
                item[0],
            )
        )
        for segment_id, segment in sorted(
            unconfirmed, key=lambda item: int(item[1].get("created_seq") or 0)
        ):
            if segment_id in assigned_segments:
                continue
            segment_start = _number(segment.get("start"))
            created_seq = int(segment.get("created_seq") or 0)
            for transcription_id, transcription in remaining:
                if transcription_id in claimed_transcriptions:
                    continue
                if int(transcription.get("first_seq") or 0) < created_seq:
                    continue
                transcription_end = _number(transcription.get("end"))
                if (
                    segment_start is not None
                    and transcription_end is not None
                    and transcription_end <= segment_start + 40
                ):
                    continue
                source_by_segment[segment_id] = str(transcription.get("snapshot") or "")
                assigned_segments.add(segment_id)
                claimed_transcriptions.add(transcription_id)
                break

        for segment_id, segment in unconfirmed:
            source = source_by_segment.get(segment_id, "")
            if str(segment.get("source") or "") != source:
                segment["source"] = source

    def _final_match_score(
        self, segment: dict[str, Any], transcription: dict[str, Any]
    ) -> tuple[Any, ...] | None:
        segment_start = _number(segment.get("start"))
        segment_end = _number(segment.get("end"))
        transcription_start = _number(transcription.get("start"))
        transcription_end = _number(transcription.get("end"))
        if transcription_start is None and transcription_end is None:
            return None
        if segment_start is not None and segment_end is not None and segment_end < segment_start:
            return None

        start_gap: float | None = None
        if segment_start is not None and transcription_start is not None:
            offset = transcription_start - segment_start
            # Aidge's ASR transcription can legitimately begin a few hundred
            # milliseconds before the matching translation segment boundary.
            # A -200 ms ceiling dropped short utterances (for example "谢谢。")
            # after an English segment even though the final transcription,
            # translation, and SegmentDone events had all arrived.
            if offset < -600 or offset > 900:
                return None
            start_gap = abs(offset)
        if (
            segment_start is not None
            and transcription_end is not None
            and transcription_end <= segment_start + 40
        ):
            return None
        if (
            segment_end is not None
            and transcription_start is not None
            and transcription_start >= segment_end
        ):
            return None

        end_gap: float | None = None
        overlap_ratio = 0.0
        if segment_end is not None and transcription_end is not None:
            end_gap = abs(transcription_end - segment_end)
            if start_gap is not None:
                overlap = min(segment_end, transcription_end) - max(
                    segment_start, transcription_start
                )
                duration = max(1.0, segment_end - segment_start)
                if overlap <= 0:
                    return None
                overlap_ratio = overlap / duration
                minimum_overlap = min(160.0, max(40.0, duration * 0.15))
                if overlap < minimum_overlap or end_gap > 2500:
                    return None
            elif end_gap > 1200:
                return None

        if start_gap is not None:
            return (
                0,
                round(start_gap, 3),
                -round(overlap_ratio, 4),
                round(end_gap if end_gap is not None else 10000.0, 3),
            )
        if end_gap is not None and segment_start is None:
            segment_seq = int(segment.get("created_seq") or 0)
            transcription_seq = int(
                transcription.get("done_seq") or transcription.get("updated_seq") or 0
            )
            if transcription_seq and transcription_seq < segment_seq:
                return None
            return (1, round(end_gap, 3), 0.0, 0.0)
        return None

    def _assign_waiting_final_transcriptions_locked(self, now: float) -> None:
        waiting = sorted(
            list(self._transcriptions.items()),
            key=lambda item: (
                int(item[1].get("done_seq") or item[1].get("updated_seq") or 0),
                item[0],
            ),
        )
        for transcription_id, transcription in waiting:
            if not transcription.get("final"):
                continue
            if transcription_id not in self._transcriptions:
                continue
            text = str(transcription.get("text") or "").strip()
            if not text:
                continue
            candidates: list[tuple[tuple[Any, ...], int, str]] = []
            for segment_id, segment in self._segments.items():
                if segment.get("source_confirmed") or segment.get("matched_transcription_id"):
                    continue
                score = self._final_match_score(segment, transcription)
                if score is not None:
                    candidates.append(
                        (
                            score,
                            int(segment.get("created_seq") or 0),
                            segment_id,
                        )
                    )
            chosen_segment_id: str | None = None
            if candidates:
                candidates.sort(key=lambda item: (item[0], item[1], item[2]))
                chosen_segment_id = candidates[0][2]
            else:
                transcription_start = _number(transcription.get("start"))
                transcription_end = _number(transcription.get("end"))
                done_seq = int(
                    transcription.get("done_seq") or transcription.get("updated_seq") or 0
                )
                has_start = transcription_start is not None
                has_end = transcription_end is not None
                eligible: list[tuple[int, str]] = []
                for segment_id, segment in self._segments.items():
                    if segment.get("source_confirmed") or segment.get("matched_transcription_id"):
                        continue
                    created_seq = int(segment.get("created_seq") or 0)
                    if not done_seq or created_seq > done_seq:
                        continue
                    segment_start = _number(segment.get("start"))
                    segment_end = _number(segment.get("end"))
                    if not has_start and not has_end:
                        eligible.append((created_seq, segment_id))
                    elif has_start and not has_end and segment_start is None:
                        eligible.append((created_seq, segment_id))
                    elif has_end and not has_start and segment_end is None:
                        eligible.append((created_seq, segment_id))
                    elif segment_start is None and segment_end is None:
                        eligible.append((created_seq, segment_id))
                if eligible:
                    eligible.sort()
                    chosen_segment_id = eligible[0][1]
            if chosen_segment_id is None:
                continue
            segment = self._segments.get(chosen_segment_id)
            if segment is None:
                continue
            segment["source"] = text
            segment["source_confirmed"] = True
            segment["matched_transcription_id"] = transcription_id
            segment["source_matched_at"] = now
            segment["source_end"] = _ms_value(transcription.get("end"))
            self._transcriptions.pop(transcription_id, None)
            self._used_transcription_ids[transcription_id] = chosen_segment_id
            self._used_transcription_ids.move_to_end(transcription_id)
            while len(self._used_transcription_ids) > MAX_TRACKED_TRANSCRIPTIONS:
                self._used_transcription_ids.popitem(last=False)

    def _build_payload_locked(
        self, segment_id: str, segment: dict[str, Any], *, is_final: bool
    ) -> dict[str, Any] | None:
        source_lang = str(segment.get("source_lang") or "")
        target_lang = str(segment.get("target_lang") or "")
        if (
            source_lang not in self.language_pair
            or target_lang not in self.language_pair
            or source_lang == target_lang
        ):
            return None
        source = str(segment.get("source") or "").strip()
        target = str(segment.get("target") or "").rstrip()
        if not target or (is_final and not source):
            return None
        sentence_id = segment.get("id")
        if sentence_id is None:
            sentence_id = abs(hash(segment_id)) % 2_000_000_000
            segment["id"] = sentence_id
        return {
            "type": "subtitle",
            "window_id": self.window_id,
            "channel_id": self.channel_id,
            "id": sentence_id,
            "sentence_id": sentence_id,
            "source_text": source,
            "target_text": target,
            "source": source,
            "target": target,
            "source_lang": source_lang,
            "target_lang": target_lang,
            "direction": f"{source_lang}->{target_lang}",
            "is_final": bool(is_final),
        }

    def _emit_partial_locked(
        self,
        segment_id: str,
        segment: dict[str, Any],
        payloads: list[dict[str, Any]],
    ) -> None:
        payload = self._build_payload_locked(segment_id, segment, is_final=False)
        if payload is None:
            return
        signature = (
            payload["source_text"],
            payload["target_text"],
            payload["source_lang"],
            payload["target_lang"],
            False,
        )
        if segment.get("last_emitted_signature") == signature:
            return
        segment["last_emitted_signature"] = signature
        payloads.append(payload)
        self._translation_partial_emitted_count += 1

    def _finalize_segment_locked(
        self,
        segment_id: str,
        segment: dict[str, Any],
        payloads: list[dict[str, Any]],
        *,
        fallback_boundary: bool,
    ) -> bool:
        if (
            not segment.get("translation_final")
            or not segment.get("source_confirmed")
            or not str(segment.get("source") or "").strip()
            or not str(segment.get("target") or "").rstrip()
        ):
            return False
        payload = self._build_payload_locked(segment_id, segment, is_final=True)
        if payload is None:
            return False
        if fallback_boundary:
            if segment.get("end") is None:
                source_end = _ms_value(segment.get("source_end"))
                if source_end is not None:
                    segment["end"] = source_end
                    self._last_segment_end_ms = source_end
            self._segments_fallback_finalized_count += 1
        segment["last_emitted_signature"] = (
            payload["source_text"],
            payload["target_text"],
            payload["source_lang"],
            payload["target_lang"],
            True,
        )
        segment["final_emitted"] = True
        payloads.append(payload)
        self._segments_finalized_count += 1
        self._translation_final_emitted_count += 1
        self._last_segment_finalized_at_ms = int(time.time() * 1000)
        self._segments.pop(segment_id, None)
        self._remember_terminal_locked(segment_id, "final")
        return True

    def _advance_segment_locked(
        self,
        segment_id: str,
        segment: dict[str, Any],
        now: float,
        payloads: list[dict[str, Any]],
    ) -> None:
        if segment_id not in self._segments or segment.get("final_emitted"):
            return
        finish_reason = str(segment.get("finish_reason") or "")
        if finish_reason and finish_reason not in _NORMAL_SEGMENT_FINISH_REASONS:
            self._discard_segment_locked(segment_id, segment)
            return
        source = str(segment.get("source") or "").strip()
        target = str(segment.get("target") or "").rstrip()
        ready = bool(
            segment.get("translation_final")
            and segment.get("source_confirmed")
            and source
            and target
        )
        if ready:
            if segment.get("segment_done"):
                self._finalize_segment_locked(
                    segment_id,
                    segment,
                    payloads,
                    fallback_boundary=False,
                )
                return
            ready_at = max(
                _number(segment.get("translation_done_at")) or now,
                _number(segment.get("source_matched_at")) or now,
            )
            if now >= ready_at + self._segment_finalize_grace:
                self._finalize_segment_locked(
                    segment_id,
                    segment,
                    payloads,
                    fallback_boundary=True,
                )
                return
        self._emit_partial_locked(segment_id, segment, payloads)

    def _reconcile_locked(self, now: float, payloads: list[dict[str, Any]]) -> None:
        self._assign_waiting_final_transcriptions_locked(now)
        self._refresh_provisional_sources_locked()
        for segment_id, segment in list(self._segments.items()):
            self._advance_segment_locked(segment_id, segment, now, payloads)
        self._expire_pending_locked(now)

    def _expire_pending_locked(self, now: float) -> None:
        for segment_id, segment in list(self._segments.items()):
            created_at = _number(segment.get("created_at")) or now
            overall_deadline = created_at + self._pending_segment_ttl
            if segment.get("translation_final") and not segment.get("source_confirmed"):
                anchors = [
                    value
                    for value in (
                        _number(segment.get("translation_done_at")),
                        _number(segment.get("segment_done_at")),
                    )
                    if value is not None
                ]
                anchor = max(anchors) if anchors else created_at
                if now >= anchor + self._unmatched_source_ttl or now >= overall_deadline:
                    self._segments.pop(segment_id, None)
                    self._remember_terminal_locked(segment_id, "expired_unmatched")
                    self._segments_expired_unmatched_count += 1
                    continue
            if now >= overall_deadline:
                self._segments.pop(segment_id, None)
                self._remember_terminal_locked(segment_id, "expired_incomplete")
                self._segments_expired_incomplete_count += 1

        cutoff = now - max(self._pending_segment_ttl, self._unmatched_source_ttl)
        for transcription_id, transcription in list(self._transcriptions.items()):
            updated_at = _number(transcription.get("updated_at") or transcription.get("first_at"))
            if updated_at is not None and updated_at <= cutoff:
                self._transcriptions.pop(transcription_id, None)
                self._transcription_expired_count += 1

    def _expire_pending(self, now: float | None = None) -> None:
        payloads: list[dict[str, Any]] = []
        with self._lock:
            current = self._clock() if now is None else float(now)
            self._reconcile_locked(current, payloads)
        for payload in payloads:
            self._emit(payload)

    def _settle_pending_segments_locked(
        self,
        now: float,
        payloads: list[dict[str, Any]],
        *,
        reason: str,
    ) -> None:
        del reason
        self._assign_waiting_final_transcriptions_locked(now)
        self._refresh_provisional_sources_locked()
        for segment_id, segment in list(self._segments.items()):
            finish_reason = str(segment.get("finish_reason") or "")
            if finish_reason and finish_reason not in _NORMAL_SEGMENT_FINISH_REASONS:
                self._discard_segment_locked(segment_id, segment)
                continue
            ready = bool(
                segment.get("translation_final")
                and segment.get("source_confirmed")
                and str(segment.get("source") or "").strip()
                and str(segment.get("target") or "").rstrip()
            )
            if ready and self._finalize_segment_locked(
                segment_id,
                segment,
                payloads,
                fallback_boundary=not bool(segment.get("segment_done")),
            ):
                continue
            self._segments.pop(segment_id, None)
            if segment.get("translation_final") and not segment.get("source_confirmed"):
                self._remember_terminal_locked(segment_id, "expired_unmatched")
                self._segments_expired_unmatched_count += 1
            else:
                self._remember_terminal_locked(segment_id, "expired_incomplete")
                self._segments_expired_incomplete_count += 1

    def _record_usage_locked(self, event: dict[str, Any], now_wall_ms: int) -> None:
        self._usage_event_count += 1
        self._last_usage_at_ms = now_wall_ms
        raw_usage_id = event.get("usage_id", event.get("usageId"))
        dedup_key, safe_usage_id = _safe_usage_id(raw_usage_id)
        if not dedup_key:
            self._usage_invalid_count += 1
            return

        usage_map = event.get("usageMap")
        if not isinstance(usage_map, dict):
            usage_map = event.get("usage_map")
        if not isinstance(usage_map, dict):
            usage_map = event.get("usage")
        if not isinstance(usage_map, dict):
            self._usage_invalid_count += 1
            return

        raw_seconds = usage_map.get(
            "InputAudioSeconds",
            usage_map.get(
                "input_audio_seconds",
                usage_map.get("inputAudioSeconds"),
            ),
        )
        input_audio_seconds: int | None = None
        if isinstance(raw_seconds, str) and re.fullmatch(r"\d+", raw_seconds.strip()):
            input_audio_seconds = int(raw_seconds.strip())
        elif (
            isinstance(raw_seconds, int) and not isinstance(raw_seconds, bool) and raw_seconds >= 0
        ):
            input_audio_seconds = raw_seconds
        elif (
            isinstance(raw_seconds, float)
            and math.isfinite(raw_seconds)
            and raw_seconds >= 0
            and raw_seconds.is_integer()
        ):
            input_audio_seconds = int(raw_seconds)

        raw_type = usage_map.get(
            "VoiceTranslationType",
            usage_map.get(
                "voice_translation_type",
                usage_map.get("voiceTranslationType"),
            ),
        )
        voice_type = _text_value(raw_type).strip().upper()
        if voice_type not in {"TEXT", "AUDIO_TEXT"}:
            voice_type = "UNKNOWN"

        if input_audio_seconds is None or voice_type == "UNKNOWN":
            self._usage_invalid_count += 1
            return
        if dedup_key in self._usage_seen:
            self._usage_duplicate_count += 1
            return

        self._usage_seen[dedup_key] = None
        self._usage_seen.move_to_end(dedup_key)
        while len(self._usage_seen) > MAX_SEEN_USAGE_IDS:
            self._usage_seen.popitem(last=False)
        self._usage_unique_count += 1
        self._usage_total_input_audio_seconds += input_audio_seconds
        self._usage_by_type[voice_type] = self._usage_by_type.get(voice_type, 0) + 1

        raw_status = _text_value(event.get("status")).strip()
        status = "MQ_ACCEPTED" if raw_status.casefold() == "mq_accepted" else "UNKNOWN"
        self._last_usage = {
            "usage_id": safe_usage_id,
            "status": status,
            "input_audio_seconds": input_audio_seconds,
            "voice_translation_type": voice_type,
            "received_at_ms": now_wall_ms,
        }

    def _apply_transcription_delta_locked(
        self,
        transcription_id: str,
        event: dict[str, Any],
        seq: int,
        now: float,
    ) -> None:
        self._transcription_delta_count += 1
        self._last_transcription_at_ms = int(time.time() * 1000)
        if transcription_id in self._used_transcription_ids:
            self._transcription_stale_count += 1
            return
        existing = self._transcriptions.get(transcription_id)
        if existing is not None and existing.get("final"):
            self._transcription_stale_count += 1
            return
        revision = _integer(event.get("revision"))
        previous_revision = _integer(existing.get("revision")) if existing is not None else None
        if revision is not None and previous_revision is not None and revision <= previous_revision:
            self._transcription_stale_count += 1
            return

        old_text = str(existing.get("text") or "") if existing is not None else ""
        old_stash = str(existing.get("stash") or "") if existing is not None else ""
        if "text" in event and event.get("text") is not None:
            text = _text_value(event.get("text"))
        else:
            text = old_text
        if "stash" in event and event.get("stash") is not None:
            stash = _text_value(event.get("stash"))
        else:
            stash = old_stash
        start = _first_ms(event.get("start_ms"), event.get("start_time"))
        end = _first_ms(event.get("end_ms"), event.get("end_time"))
        if start is None and existing is not None:
            start = existing.get("start")
        if end is None and existing is not None:
            end = existing.get("end")
        item = {
            "id": transcription_id,
            "text": text,
            "stash": stash,
            "snapshot": text + stash,
            "start": start,
            "end": end,
            "revision": revision if revision is not None else previous_revision,
            "final": False,
            "error": False,
            "first_seq": existing.get("first_seq", seq) if existing else seq,
            "updated_seq": seq,
            "done_seq": None,
            "first_at": existing.get("first_at", now) if existing else now,
            "updated_at": now,
            "done_at": None,
        }
        self._remember(
            self._transcriptions,
            transcription_id,
            item,
            limit=MAX_TRACKED_TRANSCRIPTIONS,
        )
        if item["revision"] is not None:
            self._last_transcription_revision = item["revision"]
        if start is not None:
            self._last_transcription_start_ms = start
        if end is not None:
            self._last_transcription_end_ms = end

    def _apply_transcription_done_locked(
        self,
        transcription_id: str,
        event: dict[str, Any],
        seq: int,
        now: float,
    ) -> None:
        self._transcription_done_count += 1
        self._last_transcription_at_ms = int(time.time() * 1000)
        if transcription_id in self._used_transcription_ids:
            self._transcription_stale_count += 1
            return
        existing = self._transcriptions.get(transcription_id)
        if existing is not None and existing.get("final"):
            self._transcription_stale_count += 1
            return
        revision = _integer(event.get("revision"))
        previous_revision = _integer(existing.get("revision")) if existing is not None else None
        if revision is not None and previous_revision is not None and revision < previous_revision:
            self._transcription_stale_count += 1
            return

        error_value = event.get("error")
        has_error = bool(error_value) if not isinstance(error_value, dict) else bool(error_value)
        if "text" in event and event.get("text") is not None:
            final_text = _text_value(event.get("text"))
        else:
            final_text = str(existing.get("text") or "") if existing is not None else ""
        if has_error and not final_text and existing is not None:
            final_text = str(existing.get("snapshot") or "")

        if has_error:
            self._transcription_error_count += 1
        else:
            self._transcription_completed_count += 1
        start = _first_ms(event.get("start_ms"), event.get("start_time"))
        end = _first_ms(event.get("end_ms"), event.get("end_time"))
        if start is None and existing is not None:
            start = existing.get("start")
        if end is None and existing is not None:
            end = existing.get("end")
        item = {
            "id": transcription_id,
            "text": final_text,
            "stash": "",
            "snapshot": final_text,
            "start": start,
            "end": end,
            "revision": revision if revision is not None else previous_revision,
            "final": True,
            "error": has_error,
            "first_seq": existing.get("first_seq", seq) if existing else seq,
            "updated_seq": seq,
            "done_seq": seq,
            "first_at": existing.get("first_at", now) if existing else now,
            "updated_at": now,
            "done_at": now,
        }
        self._transcriptions[transcription_id] = item
        self._transcriptions.move_to_end(transcription_id)
        while len(self._transcriptions) > MAX_TRACKED_TRANSCRIPTIONS:
            self._transcriptions.popitem(last=False)
        if item["revision"] is not None:
            self._last_transcription_revision = item["revision"]
        if start is not None:
            self._last_transcription_start_ms = start
        if end is not None:
            self._last_transcription_end_ms = end

    def _handle_event(self, event: dict[str, Any]) -> _AidgeProtocolError | None:
        payloads: list[dict[str, Any]] = []
        protocol_error: _AidgeProtocolError | None = None
        state_change: tuple[EngineState, str] | None = None
        with self._lock:
            kind, seq, now = self._observe_event_locked(event)
            now_wall_ms = int(time.time() * 1000)
            error_info = self._extract_protocol_error(event)
            if error_info is not None:
                code, fatal, retryable = error_info
                self._record_protocol_error_locked(code, fatal, retryable)
                protocol_error = _AidgeProtocolError(
                    code,
                    fatal=fatal,
                    retryable=retryable,
                )
                self._handshake_state = protocol_error.engine_state.value
                state_change = (
                    protocol_error.engine_state,
                    "aidge_upstream_error",
                )
            else:
                segment_id = str(event.get("segment_id") or "")
                reconcile = False
                if kind == "SessionFinished":
                    self._finish_received.set()
                    self._finish_done.set()
                    raw_usage_complete = event.get("usage_complete")
                    self._finish_usage_complete = (
                        raw_usage_complete if isinstance(raw_usage_complete, bool) else None
                    )
                    raw_reason = _text_value(event.get("reason")).strip().casefold()
                    self._finish_reason = raw_reason if raw_reason in _SAFE_FINISH_REASONS else ""
                    self._handshake_state = "finished"
                    self._settle_pending_segments_locked(now, payloads, reason="session_finished")
                    state_change = (EngineState.CLOSED, "aidge_session_finished")
                elif kind.casefold().startswith("usage"):
                    self._record_usage_locked(event, now_wall_ms)
                elif kind == "SegmentStarted" and segment_id:
                    segment = self._segment_for_locked(segment_id, seq, now)
                    if segment is not None:
                        segment["started"] = True
                        if segment.get("started_at") is None:
                            segment["started_at"] = now
                        self._apply_segment_times_locked(segment, event)
                        self._segment_started_count += 1
                        reconcile = True
                elif kind == "LanguageDetected" and segment_id:
                    segment = self._segment_for_locked(segment_id, seq, now)
                    if segment is not None:
                        self._apply_languages_locked(segment, event)
                        reconcile = True
                elif kind == "SegmentDone" and segment_id:
                    if segment_id in self._terminal_segments:
                        self._late_segment_done_count += 1
                    else:
                        segment = self._segment_for_locked(segment_id, seq, now)
                        if segment is not None:
                            segment["segment_done"] = True
                            if segment.get("segment_done_at") is None:
                                segment["segment_done_at"] = now
                            segment["segment_done_seq"] = seq
                            self._segment_done_count += 1
                            self._apply_segment_times_locked(segment, event)
                            finish_reason = self._normalized_segment_finish_reason(
                                event.get("finish_reason")
                            )
                            segment["finish_reason"] = finish_reason
                            if (
                                finish_reason
                                and finish_reason not in _NORMAL_SEGMENT_FINISH_REASONS
                            ):
                                self._discard_segment_locked(segment_id, segment)
                            else:
                                reconcile = True
                elif kind in {"TranscriptionTextDelta", "TranscriptionDone"}:
                    transcription_id = str(event.get("transcription_id") or event.get("id") or "")
                    if transcription_id:
                        if kind == "TranscriptionTextDelta":
                            self._apply_transcription_delta_locked(
                                transcription_id, event, seq, now
                            )
                        else:
                            self._apply_transcription_done_locked(transcription_id, event, seq, now)
                        reconcile = True
                elif kind in {"TranslationTextDelta", "TranslationTextDone"} and segment_id:
                    if segment_id in self._terminal_segments:
                        if kind == "TranslationTextDelta":
                            self._translation_late_delta_ignored_count += 1
                    else:
                        segment = self._segment_for_locked(segment_id, seq, now)
                        if segment is not None:
                            self._apply_segment_times_locked(segment, event)
                            if kind == "TranslationTextDelta":
                                self._translation_delta_count += 1
                                self._last_translation_at_ms = now_wall_ms
                                if segment.get("translation_final"):
                                    self._translation_late_delta_ignored_count += 1
                                else:
                                    if "text" in event and event.get("text") is not None:
                                        text = _text_value(event.get("text"))
                                    else:
                                        text = str(segment.get("delta_text") or "")
                                    if "stash" in event and event.get("stash") is not None:
                                        stash = _text_value(event.get("stash"))
                                    else:
                                        stash = str(segment.get("delta_stash") or "")
                                    segment["delta_text"] = text
                                    segment["delta_stash"] = stash
                                    segment["target"] = text + stash
                            else:
                                self._translation_done_count += 1
                                self._last_translation_at_ms = now_wall_ms
                                if not segment.get("translation_final"):
                                    if "text" in event and event.get("text") is not None:
                                        segment["target"] = _text_value(event.get("text"))
                                    segment["translation_final"] = True
                                    segment["translation_done_at"] = now
                                    segment["translation_done_seq"] = seq
                                    segment["delta_stash"] = ""
                            reconcile = True
                if reconcile:
                    self._reconcile_locked(now, payloads)
                else:
                    self._expire_pending_locked(now)
        for payload in payloads:
            self._emit(payload)
        if state_change is not None:
            self._set_state(*state_change)
        return protocol_error

    def send_audio_chunk(self, pcm_bytes: bytes) -> bool:
        if not pcm_bytes or len(pcm_bytes) > 10_240 or len(pcm_bytes) % 2:
            return False
        with self._lock:
            if (
                self._state != EngineState.READY
                or self._finish_received.is_set()
                or self._finishing.is_set()
                or self._stop.is_set()
            ):
                return False
            try:
                self._audio.put_nowait(bytes(pcm_bytes))
                return True
            except queue.Full:
                return False

    def send_audio(self, pcm_bytes: bytes) -> bool:
        """Backward-compatible alias for the engine audio data-plane contract."""

        return self.send_audio_chunk(pcm_bytes)

    def commit_turn(self) -> bool:
        return False

    def live_update_session(
        self,
        source_lang: str,
        target_lang: str,
        corpus_phrases: Any,
        hotwords: Any = None,
    ) -> bool:
        del corpus_phrases, hotwords
        return source_lang in {"auto", "zh", "en"} and target_lang in {"zh", "en"}

    def update_api_key(self, api_key: str, workspace_id: str | None = None) -> None:
        del api_key, workspace_id
        return None

    def clear_credentials(self) -> None:
        """Drop managed AccessKey material before closing a revoked session."""

        with self._lock:
            self.access_key_id = ""
            self.access_key_secret = ""

    def close(self) -> None:
        with self._close_lock:
            with self._lock:
                thread_alive = self._thread is not None and self._thread.is_alive()
                if self._stop.is_set() and not thread_alive:
                    return
                self._finishing.set()
                self._clear_audio_queue()
                now = self._clock()
                if self._finish_started_at is None:
                    self._finish_started_at = now
                if self._finish_deadline is None:
                    self._finish_deadline = now + self._session_finish_drain
                finish_deadline = self._finish_deadline
                session_ready = self._state == EngineState.READY and self._session_active
                if session_ready:
                    self._handshake_state = "finishing"

            sent_ok = True
            sent_any = False
            with self._socket_lock:
                socket = self._socket
                if socket is not None and session_ready and not self._finish_sent:
                    self._finish_sent = True
                    sent_any = True
                    try:
                        self._send(socket, "SessionFinish", reason="completed")
                    except Exception:
                        sent_ok = False
            if sent_any and not sent_ok:
                with self._lock:
                    self._finish_timed_out = True
                    self._handshake_state = "timed_out"
                    self._finish_done.set()

            should_wait = session_ready or sent_any
            wait_started = self._clock()
            if should_wait:
                remaining = max(0.0, finish_deadline - wait_started)
                self._finish_done.wait(timeout=remaining)
            wait_elapsed_ms = round((self._clock() - wait_started) * 1000, 1)
            with self._lock:
                self._finish_wait_ms = wait_elapsed_ms if should_wait else 0.0
                if should_wait and not self._finish_received.is_set():
                    self._finish_timed_out = True
                    self._handshake_state = "timed_out"
                self._finish_done.set()

            self._stop.set()
            self._clear_audio_queue()
            with self._socket_lock:
                socket = self._socket
            if socket is not None:
                try:
                    socket.close()
                except Exception:
                    pass
            thread = self._thread
            if (
                thread is not None
                and thread is not threading.current_thread()
                and thread.is_alive()
            ):
                thread.join(timeout=self._thread_join_timeout)
            if thread is not None and not thread.is_alive():
                with self._lock:
                    self._thread = None
            settle_payloads: list[dict[str, Any]] = []
            with self._lock:
                self._settle_pending_segments_locked(self._clock(), settle_payloads, reason="close")
                if self._finish_timed_out:
                    self._handshake_state = "timed_out"
                elif self._finish_received.is_set():
                    self._handshake_state = "finished"
                else:
                    self._handshake_state = "closed"
                self._session_active = False
                self._next_reconnect_backoff = 0.0
            for payload in settle_payloads:
                self._emit(payload)
            self._set_state(EngineState.CLOSED, "aidge_closed")
