"""Experimental Alibaba Cloud Chinese-English bidirectional realtime translator."""
from __future__ import annotations

import base64
import json
import queue
import threading
import time
import uuid
from collections import OrderedDict
from typing import Any

from alibabacloud_aidge20260428.client import Client
from alibabacloud_aidge20260428.models import RealtimeSpeechTranslationRequest
from alibabacloud_tea_openapi.utils_models import Config
from alibabacloud_tea_openapi.websocket_utils import GeneralWebSocketHandler
from darabonba.runtime import RuntimeOptions

from app.engines.base import EngineState, RealtimeTranslatorEngine

MAX_TRACKED_SEGMENTS = 1000
AUDIO_QUEUE_CHUNKS = 16
CLOSE_BUDGET_SEC = 0.25
CLOSE_JOIN_BUDGET_SEC = 0.20


class _EventHandler(GeneralWebSocketHandler):
    def __init__(self) -> None:
        super().__init__()
        self.events: queue.Queue[dict[str, Any] | Exception] = queue.Queue(maxsize=512)

    def _put(self, event: dict[str, Any] | Exception) -> None:
        try:
            self.events.put_nowait(event)
        except queue.Full:
            # Preserve recent transcript events; a congested stream reconnects on error.
            try:
                self.events.get_nowait()
                self.events.put_nowait(event)
            except (queue.Empty, queue.Full):
                pass

    def handle_general_message(self, session: Any, message: dict[str, Any]) -> None:
        body = message.get("body")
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

    def __init__(self, *, access_key_id: str, access_key_secret: str,
                 event_callback: Any, window_id: str = "main", channel_id: str = "main",
                 language_pair: tuple[str, str] = ("zh", "en"), connector: Any = None, **_: Any) -> None:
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
        self._state = EngineState.IDLE
        self._lock = threading.RLock()
        self._socket_lock = threading.RLock()
        self._socket: Any = None
        self._handler: _EventHandler | None = None
        self._stop = threading.Event()
        self._closing = threading.Event()
        self._worker_done = threading.Event()
        self._thread: threading.Thread | None = None
        self._audio: queue.Queue[bytes] = queue.Queue(maxsize=AUDIO_QUEUE_CHUNKS)
        self._session_update_count = 0
        self._finish_received = threading.Event()
        self._finish_sent = False
        self._close_deadline = 0.0
        self._segments: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._transcriptions: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._session_epoch = 0
        self._segment_sent_sequence = 0

    @property
    def current_state(self) -> EngineState:
        with self._lock:
            return self._state

    @property
    def session_update_count(self) -> int:
        return self._session_update_count

    def state_event(self) -> dict[str, Any]:
        return {"type": "engine_state", "state": self.current_state.value,
                "reason": "experimental_bidirectional", "health_status": self.current_state.value,
                "window_id": self.window_id, "channel_id": self.channel_id}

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
        client = Client(Config(access_key_id=self.access_key_id,
                               access_key_secret=self.access_key_secret,
                               endpoint="aidge.cn-beijing.aliyuncs.com"))
        runtime = RuntimeOptions(web_socket_handler=handler,
                                 web_socket_handshake_timeout=15000,
                                 web_socket_enable_reconnect=False,
                                 autoretry=False, max_attempts=1)
        return client.realtime_speech_translation_with_options(
            RealtimeSpeechTranslationRequest(), runtime).web_socket_client

    def connect(self) -> bool:
        if not self.access_key_id or not self.access_key_secret:
            self._set_state(EngineState.AUTH_ERROR, "missing_aidge_access_key")
            return False
        with self._lock:
            if self._thread and self._thread.is_alive():
                return not self._closing.is_set()
            if self._closing.is_set():
                self._closing.clear()
            self._finish_sent = False
            self._close_deadline = 0.0
            self._finish_received.clear()
            self._stop.clear()
            self._worker_done.clear()
            self._set_state(EngineState.CONNECTING)
            self._thread = threading.Thread(target=self._run, name="aidge-bidirectional", daemon=True)
            self._thread.start()
        return True

    @staticmethod
    def _send(socket: Any, kind: str, **fields: Any) -> None:
        socket.ws_client.send_text(json.dumps({"type": kind, "event_id": str(uuid.uuid4()), **fields}, ensure_ascii=False))

    def _wait_event(
        self,
        handler: _EventHandler,
        expected: str,
        timeout: float,
        *,
        allow_closing: bool = False,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while not self._stop.is_set():
            if self._closing.is_set() and not allow_closing:
                raise RuntimeError("aidge_closing")
            try:
                event = handler.events.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty as error:
                raise TimeoutError(f"aidge_timeout_waiting_{expected}") from error
            if isinstance(event, Exception):
                raise event
            kind = str(event.get("type") or "")
            if kind.casefold() in {"realtimeerror", "error"} or event.get("Code"):
                raise RuntimeError(f"aidge_{kind or 'error'}")
            if kind == expected:
                return event
            self._handle_event(event)
        raise RuntimeError("aidge_stopped")

    def _discard_queued_audio(self) -> None:
        while True:
            try:
                self._audio.get_nowait()
            except queue.Empty:
                return

    def _begin_upstream_session(self) -> None:
        self._session_epoch += 1
        self._segments.clear()
        self._transcriptions.clear()

    def _ensure_segment_sent_id(self, item: dict[str, Any]) -> int:
        sent_id = item.get("sent_id")
        if isinstance(sent_id, int) and sent_id > 0:
            return sent_id
        self._segment_sent_sequence += 1
        item["sent_id"] = self._segment_sent_sequence
        return self._segment_sent_sequence

    def _finish_upstream_session(self, socket: Any, handler: _EventHandler) -> None:
        with self._lock:
            if self._finish_sent:
                return
            self._finish_sent = True
            close_deadline = self._close_deadline
        try:
            self._send(socket, "SessionFinish", reason="completed")
        except Exception:
            return
        remaining = max(0.0, close_deadline - time.monotonic())
        if remaining <= 0:
            return
        try:
            self._wait_event(
                handler,
                "SessionFinished",
                remaining,
                allow_closing=True,
            )
        except (ConnectionError, RuntimeError, TimeoutError):
            pass

    def _run_sessions(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            if self._closing.is_set():
                break
            handler, socket = _EventHandler(), None
            upstream_session_created = False
            try:
                socket = self._connector(handler)
                if self._closing.is_set():
                    break
                self._begin_upstream_session()
                with self._lock:
                    self._finish_sent = False
                    self._finish_received.clear()
                with self._socket_lock:
                    self._socket, self._handler = socket, handler
                # Create and configure once per socket; live direction changes are not supported.
                self._send(socket, "SessionCreate", session={"mode": "bidirectional", "language_pair": list(self.language_pair)})
                self._wait_event(handler, "SessionCreated", 20)
                upstream_session_created = True
                self._send(socket, "SessionUpdate", session={"input_audio": {"format": "pcm_s16le", "sample_rate": 16000, "channels": 1},
                    "output": {"modalities": ["text"]}, "transcription": {"enabled": True},
                    "turn_detection": {"type": "server_vad", "threshold": 0.2, "silence_duration_ms": 800}})
                self._wait_event(handler, "SessionUpdated", 20)
                self._session_update_count += 1
                self._set_state(EngineState.READY)
                delay = 1.0
                while not self._stop.is_set():
                    if self._closing.is_set():
                        if upstream_session_created:
                            self._finish_upstream_session(socket, handler)
                        break
                    try:
                        chunk = self._audio.get_nowait()
                    except queue.Empty:
                        chunk = None
                    if chunk and not self._closing.is_set():
                        self._send(socket, "InputAudioBufferAppend", audio=base64.b64encode(chunk).decode("ascii"))
                    try:
                        event = handler.events.get(timeout=0.02)
                    except queue.Empty:
                        continue
                    if isinstance(event, Exception):
                        raise event
                    self._handle_event(event)
            except Exception as error:
                if not self._stop.is_set() and not self._closing.is_set():
                    message = str(error).casefold()
                    state = EngineState.AUTH_ERROR if any(x in message for x in ("401", "403", "auth", "accesskey")) else EngineState.RECONNECTING
                    self._set_state(state, "aidge_connection_failed")
                    # Audio captured for the failed upstream session must never
                    # be replayed into a newly-created session after reconnect.
                    self._discard_queued_audio()
            finally:
                if (
                    self._closing.is_set()
                    and socket is not None
                    and upstream_session_created
                ):
                    self._finish_upstream_session(socket, handler)
                with self._socket_lock:
                    if self._socket is socket:
                        self._socket = self._handler = None
                if socket is not None:
                    try:
                        socket.close()
                    except Exception:
                        pass
            if self._closing.is_set():
                break
            wait_until = time.monotonic() + delay
            while not self._stop.is_set() and not self._closing.is_set():
                remaining = wait_until - time.monotonic()
                if remaining <= 0:
                    break
                if self._stop.wait(min(0.05, remaining)):
                    break
            if self._stop.is_set() or self._closing.is_set():
                break
            delay = min(delay * 2, 16.0)

    def _run(self) -> None:
        try:
            self._run_sessions()
        finally:
            self._worker_done.set()
            if self._closing.is_set():
                self._set_state(EngineState.CLOSED)
            if self._closing.is_set():
                self._set_state(EngineState.CLOSED)

    def _remember(self, mapping: OrderedDict[str, dict[str, Any]], key: str, value: dict[str, Any]) -> None:
        mapping[key] = value
        mapping.move_to_end(key)
        while len(mapping) > MAX_TRACKED_SEGMENTS:
            mapping.popitem(last=False)

    def _source_candidates(
        self,
        start: Any,
        end: Any,
        *,
        final_only: bool = False,
    ) -> list[tuple[float, float, str, str]]:
        if not isinstance(start, (int, float)):
            return []
        segment_end = end if isinstance(end, (int, float)) else start
        point_match = segment_end <= start
        candidates: list[tuple[float, float, str, str]] = []
        for transcription_id, item in self._transcriptions.items():
            if final_only and not item.get("final"):
                continue
            left, right = item.get("start"), item.get("end")
            if not isinstance(left, (int, float)) or not isinstance(right, (int, float)):
                continue
            overlap = max(0, min(segment_end, right) - max(start, left))
            matches_start = point_match and left <= start < right
            text = str(item.get("text") or "").strip()
            if (overlap > 0 or matches_start) and text:
                candidates.append((left, right, transcription_id, text))
        candidates.sort(key=lambda candidate: (candidate[0], candidate[1]))
        return candidates

    def _source_for(
        self,
        start: Any,
        end: Any,
        *,
        final_only: bool = False,
        source_lang: str = "",
    ) -> str:
        candidates = self._source_candidates(start, end, final_only=final_only)
        separator = "" if source_lang.split("-", 1)[0].casefold() == "zh" else " "
        return separator.join(candidate[3] for candidate in candidates)

    def _source_is_final(self, start: Any, end: Any) -> bool:
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or end <= start:
            return False
        cursor = float(start)
        tolerance_ms = 100.0
        for left, right, _transcription_id, _text in self._source_candidates(
            start, end, final_only=True
        ):
            if left > cursor + tolerance_ms:
                return False
            cursor = max(cursor, right)
            if cursor >= end - tolerance_ms:
                return True
        return False

    def _source_transcription_ids(self, start: Any, end: Any) -> set[str]:
        return {
            transcription_id
            for _left, _right, transcription_id, _text in self._source_candidates(
                start, end, final_only=True
            )
        }

    @staticmethod
    def _normalize_language(value: Any) -> str:
        normalized = str(value or "").strip().casefold().replace("_", "-")
        primary = normalized.split("-", 1)[0]
        return primary if primary in {"zh", "en"} else ""

    def _emit_segment(self, segment_id: str, item: dict[str, Any]) -> None:
        src = self._normalize_language(item.get("source_lang"))
        tgt = self._normalize_language(item.get("target_lang"))
        if src not in self.language_pair or tgt not in self.language_pair or src == tgt:
            return
        item["source_lang"], item["target_lang"] = src, tgt
        target = str(item.get("target", ""))
        sent_id = self._ensure_segment_sent_id(item)
        is_final = bool(item.get("final") and target.strip())
        source = str(item.get("source", ""))
        source_is_final = bool(item.get("source_final"))
        if is_final and not source_is_final:
            source = ""
        signature = (source, target, src, tgt, is_final, source_is_final)
        if item.get("last_emitted_signature") == signature:
            return
        item["last_emitted_signature"] = signature
        self._emit({"type": "subtitle", "window_id": self.window_id, "channel_id": self.channel_id,
                    "id": sent_id, "sentence_id": sent_id, "sent_id": sent_id,
                    "segment_id": segment_id,
                    "source_text": source, "target_text": target,
                    "source": source, "target": target, "source_lang": src, "target_lang": tgt,
                    "source_is_final": source_is_final,
                    "direction": f"{src}->{tgt}", "is_final": is_final})

    def _handle_event(self, event: dict[str, Any]) -> None:
        kind = str(event.get("type") or "")
        if kind == "SessionFinished":
            self._finish_received.set()
            return
        # UsageReported/metering messages are intentionally discarded.
        if kind.casefold().startswith("usage"):
            return
        raw_segment_id = str(event.get("segment_id") or "")
        segment_id = (f"{self._session_epoch}:{raw_segment_id}"
                      if self._session_epoch and raw_segment_id else raw_segment_id)
        if kind == "SegmentStarted" and segment_id:
            item = self._segments.setdefault(segment_id, {})
            self._ensure_segment_sent_id(item)
            item["start"] = event.get("start_ms", item.get("start"))
            self._remember(self._segments, segment_id, item)
            return
        if kind == "SegmentDone" and segment_id:
            item = self._segments.get(segment_id)
            if item is not None:
                item["end"] = event.get("end_ms", item.get("end"))
                # A segment boundary is terminal for the current translation
                # even if the provider ended it with a delta (for example when
                # switching detected language direction). Keep the bounded
                # entry so a timestamped source transcript can correct it later.
                if str(item.get("target") or "").strip():
                    item["final"] = True
                item["source"] = self._source_for(
                    item.get("start"), item.get("end"), source_lang=item.get("source_lang", "")
                )
                item["source_final"] = self._source_is_final(item.get("start"), item.get("end"))
                if item["source_final"]:
                    item["source_transcription_ids"] = self._source_transcription_ids(
                        item.get("start"), item.get("end")
                    )
                if item.get("final") and item.get("target"):
                    self._emit_segment(segment_id, item)
            return
        if kind in {"TranscriptionTextDelta", "TranscriptionDone"}:
            transcription_id = str(event.get("transcription_id") or event.get("id") or "")
            if not transcription_id:
                return
            item = {"text": str(event.get("text") or "") + str(event.get("stash") or ""),
                    "start": event.get("start_ms", event.get("start_time")),
                    "end": event.get("end_ms", event.get("end_time")),
                    "final": kind == "TranscriptionDone"}
            self._remember(self._transcriptions, transcription_id, item)
            for sid, segment in list(self._segments.items()):
                known_source_ids = segment.get("source_transcription_ids", set())
                if segment.get("source_final") and transcription_id not in known_source_ids:
                    continue
                source = self._source_for(
                    segment.get("start"), segment.get("end"),
                    source_lang=segment.get("source_lang", ""),
                )
                source_final = self._source_is_final(segment.get("start"), segment.get("end"))
                if source != segment.get("source") or source_final != segment.get("source_final"):
                    segment["source"] = source
                    segment["source_final"] = source_final
                    if source_final:
                        segment["source_transcription_ids"] = self._source_transcription_ids(
                            segment.get("start"), segment.get("end")
                        )
                    self._emit_segment(sid, segment)
            return
        if kind not in {"TranslationTextDelta", "TranslationTextDone"} or not segment_id:
            return
        item = self._segments.setdefault(segment_id, {})
        self._ensure_segment_sent_id(item)
        item.update({"source_lang": str(event.get("source_language") or item.get("source_lang") or ""),
                     "target_lang": str(event.get("target_language") or item.get("target_lang") or ""),
                     "start": event.get("start_ms", event.get("start_time", item.get("start"))),
                     "end": event.get("end_ms", event.get("end_time", item.get("end"))),
                     "target": str(event.get("text") or "") + (str(event.get("stash") or "") if kind.endswith("Delta") else ""),
                     "final": kind == "TranslationTextDone"})
        item["source"] = self._source_for(
            item["start"], item["end"], source_lang=item.get("source_lang", "")
        )
        item["source_final"] = self._source_is_final(item["start"], item["end"])
        if item["source_final"]:
            item["source_transcription_ids"] = self._source_transcription_ids(
                item["start"], item["end"]
            )
        self._remember(self._segments, segment_id, item)
        if item.get("target", "").strip():
            self._emit_segment(segment_id, item)

    def send_audio_chunk(self, pcm_bytes: bytes) -> bool:
        if not pcm_bytes or len(pcm_bytes) > 10_240 or len(pcm_bytes) % 2:
            return False
        frame = bytes(pcm_bytes)
        # Close and enqueue share this lock. Once close starts, no producer can
        # repopulate the queue behind SessionFinish.
        with self._lock:
            if (
                self._state != EngineState.READY
                or self._closing.is_set()
                or self._finish_sent
            ):
                return False
            try:
                self._audio.put_nowait(frame)
            except queue.Full:
                # The realtime path must preserve the newest audio. Removing
                # one stale chunk is bounded and cannot block acquisition.
                try:
                    self._audio.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._audio.put_nowait(frame)
                except queue.Full:
                    return False
            return True

    def send_audio(self, pcm_bytes: bytes) -> bool:
        """Keep compatibility with SessionManager's provider-neutral audio API."""
        return self.send_audio_chunk(pcm_bytes)

    def commit_turn(self) -> bool:
        return False

    def live_update_session(self, source_lang: str, target_lang: str, corpus_phrases: Any, hotwords: Any = None) -> bool:
        return source_lang in {"auto", "zh", "en"} and target_lang in {"zh", "en"}

    def update_api_key(self, api_key: str, workspace_id: str | None = None) -> None:
        return None

    def close(self) -> None:
        started = time.monotonic()
        with self._lock:
            thread = self._thread
            if self._state == EngineState.CLOSED and not (
                thread and thread.is_alive()
            ):
                self._thread = None
                return
            self._closing.set()
            self._close_deadline = started + CLOSE_BUDGET_SEC
            self._discard_queued_audio()
            thread = self._thread

        if thread and thread is not threading.current_thread() and thread.is_alive():
            join_deadline = started + CLOSE_JOIN_BUDGET_SEC
            remaining = max(
                0.0,
                join_deadline - time.monotonic(),
            )
            thread.join(timeout=remaining)

        worker_alive = False
        with self._lock:
            thread = self._thread
            if thread and thread.is_alive():
                # A blocked transport send/close cannot be killed safely from
                # another thread. Keep the handle visible and report an honest
                # non-terminal state until a later close can reap the worker.
                worker_alive = True
            else:
                self._thread = None
                self._stop.set()
        if worker_alive:
            self._set_state(EngineState.RECONNECTING, "close_incomplete")
        else:
            self._set_state(EngineState.CLOSED)
