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

MAX_TRACKED_SEGMENTS = 256
AUDIO_QUEUE_CHUNKS = 16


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
        self._thread: threading.Thread | None = None
        self._audio: queue.Queue[bytes] = queue.Queue(maxsize=AUDIO_QUEUE_CHUNKS)
        self._session_update_count = 0
        self._finish_received = threading.Event()
        self._segments: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._transcriptions: OrderedDict[str, dict[str, Any]] = OrderedDict()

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
                return True
            self._stop.clear()
            self._set_state(EngineState.CONNECTING)
            self._thread = threading.Thread(target=self._run, name="aidge-bidirectional", daemon=True)
            self._thread.start()
        return True

    @staticmethod
    def _send(socket: Any, kind: str, **fields: Any) -> None:
        socket.ws_client.send_text(json.dumps({"type": kind, "event_id": str(uuid.uuid4()), **fields}, ensure_ascii=False))

    def _wait_event(self, handler: _EventHandler, expected: str, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while not self._stop.is_set():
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

    def _run(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            handler, socket = _EventHandler(), None
            try:
                socket = self._connector(handler)
                with self._socket_lock:
                    self._socket, self._handler = socket, handler
                # Create and configure once per socket; live direction changes are not supported.
                self._send(socket, "SessionCreate", session={"mode": "bidirectional", "language_pair": list(self.language_pair)})
                self._wait_event(handler, "SessionCreated", 20)
                self._send(socket, "SessionUpdate", session={"input_audio": {"format": "pcm_s16le", "sample_rate": 16000, "channels": 1},
                    "output": {"modalities": ["text"]}, "transcription": {"enabled": True},
                    "turn_detection": {"type": "server_vad", "threshold": 0.2, "silence_duration_ms": 800}})
                self._wait_event(handler, "SessionUpdated", 20)
                self._session_update_count += 1
                self._set_state(EngineState.READY)
                delay = 1.0
                while not self._stop.is_set():
                    try:
                        chunk = self._audio.get_nowait()
                    except queue.Empty:
                        chunk = None
                    if chunk:
                        self._send(socket, "InputAudioBufferAppend", audio=base64.b64encode(chunk).decode("ascii"))
                    try:
                        event = handler.events.get(timeout=0.02)
                    except queue.Empty:
                        continue
                    if isinstance(event, Exception):
                        raise event
                    self._handle_event(event)
            except Exception as error:
                if not self._stop.is_set():
                    message = str(error).casefold()
                    state = EngineState.AUTH_ERROR if any(x in message for x in ("401", "403", "auth", "accesskey")) else EngineState.RECONNECTING
                    self._set_state(state, "aidge_connection_failed")
                    # Audio captured for the failed upstream session must never
                    # be replayed into a newly-created session after reconnect.
                    self._discard_queued_audio()
            finally:
                with self._socket_lock:
                    if self._socket is socket:
                        self._socket = self._handler = None
                if socket is not None:
                    try:
                        socket.close()
                    except Exception:
                        pass
            if self._stop.wait(delay):
                break
            delay = min(delay * 2, 16.0)
        self._set_state(EngineState.CLOSED)

    def _remember(self, mapping: OrderedDict[str, dict[str, Any]], key: str, value: dict[str, Any]) -> None:
        mapping[key] = value
        mapping.move_to_end(key)
        while len(mapping) > MAX_TRACKED_SEGMENTS:
            mapping.popitem(last=False)

    def _source_for(self, start: Any, end: Any, *, final_only: bool = False) -> str:
        if not isinstance(start, (int, float)):
            return ""
        segment_end = end if isinstance(end, (int, float)) else start
        candidates = []
        for item in self._transcriptions.values():
            if final_only and not item.get("final"):
                continue
            left, right = item.get("start"), item.get("end")
            if isinstance(left, (int, float)) and isinstance(right, (int, float)):
                overlap = max(0, min(segment_end, right) - max(start, left))
                if overlap or (left <= start <= right) or (start <= left <= segment_end):
                    candidates.append((overlap, item.get("text", "")))
        if not candidates:
            return ""
        return max(candidates, key=lambda candidate: candidate[0])[1]

    def _emit_segment(self, segment_id: str, item: dict[str, Any]) -> None:
        src, tgt = item.get("source_lang", ""), item.get("target_lang", "")
        if src not in self.language_pair or tgt not in self.language_pair or src == tgt:
            return
        source = item.get("source") or self._source_for(item.get("start"), item.get("end"))
        target = item.get("target", "")
        sid = item.setdefault("id", abs(hash(segment_id)) % 2_000_000_000)
        self._emit({"type": "subtitle", "window_id": self.window_id, "channel_id": self.channel_id,
                    "id": sid, "sentence_id": sid, "source_text": source, "target_text": target,
                    "source": source, "target": target, "source_lang": src, "target_lang": tgt,
                    "direction": f"{src}->{tgt}",
                    "is_final": bool(item.get("final") and item.get("source_final") and source)})

    def _handle_event(self, event: dict[str, Any]) -> None:
        kind = str(event.get("type") or "")
        if kind == "SessionFinished":
            self._finish_received.set()
            return
        # UsageReported/metering messages are intentionally discarded.
        if kind.casefold().startswith("usage"):
            return
        segment_id = str(event.get("segment_id") or "")
        if kind == "SegmentStarted" and segment_id:
            item = self._segments.setdefault(segment_id, {})
            item["start"] = event.get("start_ms", item.get("start"))
            self._remember(self._segments, segment_id, item)
            return
        if kind == "SegmentDone" and segment_id:
            item = self._segments.get(segment_id)
            if item is not None:
                item["end"] = event.get("end_ms", item.get("end"))
                item["source"] = self._source_for(item.get("start"), item.get("end"))
                item["source_final"] = bool(self._source_for(
                    item.get("start"), item.get("end"), final_only=True
                ))
                if event.get("finish_reason") in {"direction_changed", "direction_unconfirmed"}:
                    self._segments.pop(segment_id, None)
                elif item.get("final") and item.get("source_final") and item.get("source"):
                    self._emit_segment(segment_id, item)
                    self._segments.pop(segment_id, None)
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
                segment["source"] = self._source_for(segment.get("start"), segment.get("end"))
                segment["source_final"] = bool(self._source_for(
                    segment.get("start"), segment.get("end"), final_only=True
                ))
                self._emit_segment(sid, segment)
                if segment.get("final") and segment.get("source_final") and segment.get("source"):
                    self._segments.pop(sid, None)
            return
        if kind not in {"TranslationTextDelta", "TranslationTextDone"} or not segment_id:
            return
        item = self._segments.setdefault(segment_id, {})
        item.update({"source_lang": str(event.get("source_language") or item.get("source_lang") or ""),
                     "target_lang": str(event.get("target_language") or item.get("target_lang") or ""),
                     "start": event.get("start_ms", event.get("start_time", item.get("start"))),
                     "end": event.get("end_ms", event.get("end_time", item.get("end"))),
                     "target": str(event.get("text") or "") + (str(event.get("stash") or "") if kind.endswith("Delta") else ""),
                     "final": kind == "TranslationTextDone"})
        item["source"] = self._source_for(item["start"], item["end"])
        item["source_final"] = bool(self._source_for(
            item["start"], item["end"], final_only=True
        ))
        self._remember(self._segments, segment_id, item)
        self._emit_segment(segment_id, item)
        if item["final"] and item.get("source_final") and item.get("source"):
            self._segments.pop(segment_id, None)

    def send_audio_chunk(self, pcm_bytes: bytes) -> bool:
        if not pcm_bytes or len(pcm_bytes) > 10_240 or len(pcm_bytes) % 2:
            return False
        # Serialize the READY check and enqueue with connection-state changes.
        # Once a disconnect switches the state away from READY, no producer can
        # race in and repopulate the queue after stale audio has been discarded.
        with self._lock:
            if self._state != EngineState.READY:
                return False
            try:
                self._audio.put_nowait(bytes(pcm_bytes))
                return True
            except queue.Full:
                return False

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
        # Let the sender drain queued audio, then ask the server to finish and
        # continue consuming tail events for at most the project's 250 ms budget.
        drain_deadline = time.monotonic() + 0.25
        while not self._audio.empty() and time.monotonic() < drain_deadline:
            time.sleep(0.005)
        with self._socket_lock:
            socket = self._socket
            if socket is not None:
                try:
                    self._send(socket, "SessionFinish", reason="completed")
                except Exception:
                    pass
        self._finish_received.wait(max(0.0, drain_deadline - time.monotonic()))
        self._stop.set()
        with self._socket_lock:
            if socket is not None:
                try:
                    socket.close()
                except Exception:
                    pass
        thread = self._thread
        if thread and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=2.0)
