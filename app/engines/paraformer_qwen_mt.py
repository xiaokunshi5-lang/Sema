"""Experimental Paraformer ASR plus Qwen-MT streaming HTTP/SSE adapter.

The repository does not contain a checked-in, field-level protocol contract
for DashScope Paraformer realtime or Qwen-MT-Flash streaming SSE.  This module
therefore does not guess endpoints, JSON fields, SSE event names, or usage
payloads.  It provides:

* one bounded audio queue and one realtime ASR WebSocket owner;
* an injectable ASR transport and wire codec;
* an injectable streaming translator for the HTTP/SSE implementation;
* zh/en language reversal, monotonic sentence IDs, streaming updates, and
  late final-source corrections on the same sentence ID.

``WebSocketClientAsrTransport`` is the concrete WebSocket transport shell.  A
protocol adapter must provide ``AsrWireCodec`` using official documentation.
The translator transport remains independent because ``httpx`` is neither
declared nor installed in the current project environment.
"""

from __future__ import annotations

import hashlib
import json
import queue
import ssl
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlparse

import certifi
import websocket

from app.engines.base import (
    EngineErrorEvent,
    EngineState,
    EngineStateEvent,
    RealtimeTranslatorEngine,
    TranscriptDelta,
    TranscriptFinal,
)

AUDIO_QUEUE_MAXSIZE = 8
TRANSLATION_QUEUE_MAXSIZE = 64
MAX_TRACKED_SEGMENTS = 1_000
CONNECT_TIMEOUT_SEC = 15.0
RECEIVE_TIMEOUT_SEC = 0.05
FINISH_DRAIN_SEC = 0.25
TRANSLATION_DEBOUNCE_SEC = 0.35
MIN_INTERIM_TRANSLATION_INTERVAL_SEC = 1.2

TERMINAL_STATES = {EngineState.AUTH_ERROR, EngineState.CLOSED}
SUPPORTED_LANGUAGES = {"zh", "en"}

EngineCallback = Callable[[dict[str, Any]], None]


@dataclass(frozen=True, slots=True)
class AsrConnectConfig:
    """Protocol-neutral connection state handed to an injected ASR transport."""

    api_key: str = field(default="", repr=False)
    workspace_id: str = ""
    model: str = ""
    sample_rate: int = 16_000
    channels: int = 1
    audio_format: str = "pcm_s16le"
    glossary: tuple[tuple[str, str], ...] = ()
    hotwords: tuple[str, ...] = ()
    session_epoch: int = 0


@dataclass(frozen=True, slots=True)
class AsrEvent:
    """Normalized ASR event.

    ``text`` is the complete current text for ``segment_id`` rather than a
    provider-specific delta.  The injected wire codec owns any provider
    accumulation rules before producing this event.
    """

    segment_id: str
    text: str
    language: str = ""
    is_stable: bool = False
    is_final: bool = False
    start_ms: float | None = None
    end_ms: float | None = None
    provider_revision: int | None = None
    event_type: str = "transcript"


@dataclass(frozen=True, slots=True)
class TranslationRequest:
    """One stable or final ASR revision sent to the streaming translator."""

    segment_id: str
    sentence_id: int
    source_text: str
    source_lang: str
    target_lang: str
    source_revision: int
    source_is_final: bool
    model: str = ""
    glossary: tuple[tuple[str, str], ...] = ()
    hotwords: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TranslationChunk:
    """A streaming translation update with no billing or usage fields."""

    delta: str = ""
    text: str | None = None
    is_final: bool = False


@dataclass(frozen=True, slots=True)
class AsrWireFrame:
    """One frame emitted by an official-protocol ASR wire codec."""

    payload: str | bytes
    opcode: str = "text"


@runtime_checkable
class AsrSession(Protocol):
    """A transport-owned realtime ASR connection."""

    def send_audio(self, pcm_bytes: bytes) -> None:
        """Send one already-framed 16-bit PCM audio chunk."""

    def commit(self) -> None:
        """Request finalization of the current utterance."""

    def finish(self) -> None:
        """Request graceful upstream session completion."""

    def receive(self, timeout: float) -> AsrEvent | None:
        """Return one normalized event or ``None`` after a clean idle timeout."""

    def close(self) -> None:
        """Close the socket exactly once."""


@runtime_checkable
class AsrTransport(Protocol):
    """Creates one ASR session per call; reconnect policy belongs to the engine."""

    def open(self, config: AsrConnectConfig) -> AsrSession:
        """Open one realtime ASR WebSocket session."""


@runtime_checkable
class AsrWireCodec(Protocol):
    """Official-protocol codec supplied outside this provider-neutral module."""

    def headers(self, config: AsrConnectConfig) -> Sequence[str]:
        """Return websocket-client header lines."""

    def initial_frames(self, config: AsrConnectConfig) -> Sequence[AsrWireFrame]:
        """Return session setup frames in send order."""

    def audio_frame(self, pcm_bytes: bytes) -> AsrWireFrame:
        """Encode one audio chunk."""

    def commit_frame(self) -> AsrWireFrame | None:
        """Encode an utterance-finalization request."""

    def finish_frame(self) -> AsrWireFrame | None:
        """Encode graceful session completion."""

    def decode_message(self, payload: str | bytes) -> Iterable[AsrEvent]:
        """Normalize one inbound frame into zero or more ASR events."""


@runtime_checkable
class StreamingTranslator(Protocol):
    """Streaming HTTP/SSE translator implementation injected by its owner."""

    def stream(self, request: TranslationRequest) -> Iterator[TranslationChunk]:
        """Yield accumulated or delta translation chunks for one ASR revision."""


class DashScopeParaformerCodec:
    """Official DashScope Paraformer realtime WebSocket protocol codec."""

    requires_handshake = True
    _MODEL = "paraformer-realtime-v2"

    def headers(self, config: AsrConnectConfig) -> Sequence[str]:
        if not config.api_key:
            raise ValueError("dashscope_api_key_required")
        headers = [f"Authorization: Bearer {config.api_key}"]
        if config.workspace_id:
            headers.append(f"X-DashScope-WorkSpace: {config.workspace_id}")
        return tuple(headers)

    def initial_frames(self, config: AsrConnectConfig) -> Sequence[AsrWireFrame]:
        self._task_id = str(uuid.uuid4())
        frame = {
            "header": {
                "action": "run-task",
                "task_id": self._task_id,
                "streaming": "duplex",
            },
            "payload": {
                "task_group": "audio",
                "task": "asr",
                "function": "recognition",
                "model": self._MODEL,
                "parameters": {
                    "format": "pcm" if config.audio_format == "pcm_s16le" else config.audio_format,
                    "sample_rate": config.sample_rate,
                    "language_hints": ["zh", "en"],
                    "disfluency_removal_enabled": True,
                },
                "input": {},
            },
        }
        return (AsrWireFrame(json.dumps(frame, ensure_ascii=False)),)

    def audio_frame(self, pcm_bytes: bytes) -> AsrWireFrame:
        return AsrWireFrame(bytes(pcm_bytes), opcode="binary")

    def commit_frame(self) -> AsrWireFrame | None:
        return None

    def finish_frame(self) -> AsrWireFrame | None:
        task_id = getattr(self, "_task_id", "")
        if not task_id:
            return None
        return AsrWireFrame(
            json.dumps(
                {
                    "header": {
                        "action": "finish-task",
                        "task_id": task_id,
                        "streaming": "duplex",
                    },
                    "payload": {"input": {}},
                }
            )
        )

    def decode_message(self, payload: str | bytes) -> Iterable[AsrEvent]:
        if isinstance(payload, bytes):
            try:
                payload = payload.decode("utf-8")
            except UnicodeDecodeError:
                return ()
        try:
            message = json.loads(payload)
        except (TypeError, json.JSONDecodeError):
            return ()
        if not isinstance(message, dict):
            return ()
        header = message.get("header")
        body = message.get("payload")
        header = header if isinstance(header, dict) else {}
        body = body if isinstance(body, dict) else {}
        event = str(header.get("event") or "").casefold()
        if event == "task-finished":
            return (AsrEvent(segment_id="", text="", event_type="task_finished"),)
        if event in {"task-failed", "task_failed"}:
            code = str(header.get("error_code") or "asr_task_failed")
            raise RuntimeError(code)
        if event in {"task-started", "task_started"}:
            return (AsrEvent(segment_id="", text="", event_type="task_started"),)
        output = body.get("output")
        output = output if isinstance(output, dict) else body
        sentence = output.get("sentence")
        if not isinstance(sentence, dict):
            return ()
        if sentence.get("heartbeat") is True:
            return ()
        text = str(sentence.get("text") or "").strip()
        if not text:
            return ()
        raw_segment_id = next(
            (
                value
                for value in (
                    sentence.get("sentence_id"),
                    sentence.get("id"),
                    sentence.get("begin_time"),
                )
                if value is not None and str(value).strip() != ""
            ),
            None,
        )
        segment_id = str(raw_segment_id) if raw_segment_id is not None else str(uuid.uuid4())
        final = bool(sentence.get("sentence_end", False))
        language = str(sentence.get("language") or sentence.get("language_code") or "")
        return (
            AsrEvent(
                segment_id=segment_id,
                text=text,
                language=language,
                is_stable=not final,
                is_final=final,
                start_ms=sentence.get("begin_time"),
                end_ms=sentence.get("end_time"),
            ),
        )


class DashScopeQwenMTFlashTranslator:
    """Qwen-MT-Flash streaming translation over DashScope's OpenAI-compatible API."""

    _ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    _LANGUAGE_NAMES = {"zh": "Chinese", "en": "English"}

    def __init__(
        self,
        *,
        api_key: str,
        endpoint: str | None = None,
        workspace_id: str = "",
        timeout: float = 8.0,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self._api_key = str(api_key or "").strip()
        workspace = str(workspace_id or "").strip()
        if endpoint:
            self._endpoint = endpoint
        elif workspace:
            self._endpoint = (
                f"https://{workspace}.cn-beijing.maas.aliyuncs.com"
                "/compatible-mode/v1/chat/completions"
            )
        else:
            self._endpoint = self._ENDPOINT
        self._timeout = max(1.0, float(timeout))
        self._opener = opener or urllib.request.urlopen
        self._response_lock = threading.Lock()
        self._active_responses: set[Any] = set()
        self._closed = False

    def close(self) -> None:
        with self._response_lock:
            self._closed = True
            responses = tuple(self._active_responses)
        for response in responses:
            try:
                response.close()
            except Exception:
                pass

    def stream(self, request: TranslationRequest) -> Iterator[TranslationChunk]:
        with self._response_lock:
            if self._closed:
                raise RuntimeError("translation_client_closed")
        if not self._api_key:
            raise ValueError("dashscope_api_key_required")
        source_lang = self._LANGUAGE_NAMES.get(request.source_lang)
        target_lang = self._LANGUAGE_NAMES.get(request.target_lang)
        if not source_lang or not target_lang or source_lang == target_lang:
            raise ValueError("qwen_mt_flash_supports_zh_en_translation")
        terms = [
            {"source": source.strip(), "target": target.strip()}
            for source, target in request.glossary
            if source.strip()
            and target.strip()
            and detect_language(source.strip()) == request.source_lang
        ]
        body: dict[str, Any] = {
            "model": request.model or "qwen-mt-flash",
            "messages": [{"role": "user", "content": request.source_text}],
            "stream": True,
            "translation_options": {
                "source_lang": source_lang,
                "target_lang": target_lang,
            },
        }
        if terms:
            body["translation_options"]["terms"] = terms
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        http_request = urllib.request.Request(
            self._endpoint,
            data=payload,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "X-DashScope-SSE": "enable",
            },
            method="POST",
        )
        try:
            response = self._opener(http_request, timeout=self._timeout)
        except urllib.error.HTTPError as error:
            provider_code = ""
            try:
                payload = json.loads(error.read().decode("utf-8", errors="replace"))
                details = payload.get("error", payload) if isinstance(payload, dict) else {}
                raw_code = details.get("code") if isinstance(details, dict) else None
                if isinstance(raw_code, str) and len(raw_code) <= 100 and all(
                    character.isalnum() or character in "._-" for character in raw_code
                ) and raw_code != self._api_key:
                    provider_code = raw_code
            except (OSError, UnicodeError, json.JSONDecodeError):
                pass
            suffix = f":{provider_code}" if provider_code else ""
            raise RuntimeError(f"dashscope_http_{error.code}{suffix}") from None
        with self._response_lock:
            rejected = self._closed
            if not rejected:
                self._active_responses.add(response)
        if rejected:
            try:
                response.close()
            finally:
                raise RuntimeError("translation_client_closed")
        try:
            with response:
                saw_sse_data = False
                non_sse_lines: list[str] = []
                for raw_line in response:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        if not saw_sse_data and line:
                            non_sse_lines.append(line)
                        continue
                    saw_sse_data = True
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(event, dict) and isinstance(event.get("error"), dict):
                        error = event["error"]
                        code = str(error.get("code") or "qwen_mt_stream_failed")
                        raise RuntimeError(code)
                    choices = event.get("choices") if isinstance(event, dict) else None
                    if not isinstance(choices, list) or not choices:
                        continue
                    choice = choices[0] if isinstance(choices[0], dict) else {}
                    delta = choice.get("delta") or choice.get("message") or {}
                    content = delta.get("content") if isinstance(delta, dict) else None
                    if isinstance(content, str) and content:
                        yield TranslationChunk(delta=content)
                if not saw_sse_data and non_sse_lines:
                    try:
                        event = json.loads("\n".join(non_sse_lines))
                    except json.JSONDecodeError:
                        event = None
                    if isinstance(event, dict) and isinstance(event.get("error"), dict):
                        error = event["error"]
                        code = str(error.get("code") or "qwen_mt_request_failed")
                        raise RuntimeError(code)
                    choices = event.get("choices") if isinstance(event, dict) else None
                    if isinstance(choices, list) and choices:
                        choice = choices[0] if isinstance(choices[0], dict) else {}
                        message = choice.get("message") or choice.get("delta") or {}
                        content = message.get("content") if isinstance(message, dict) else None
                        if isinstance(content, str) and content:
                            yield TranslationChunk(text=content)
                    else:
                        raise RuntimeError("qwen_mt_response_unrecognized")
                yield TranslationChunk(is_final=True)
        finally:
            with self._response_lock:
                self._active_responses.discard(response)


class WebSocketAsrSession:
    """Synchronous websocket-client session with a protocol-injected codec."""

    def __init__(self, socket: Any, codec: AsrWireCodec) -> None:
        self._socket = socket
        self._codec = codec
        self._pending: deque[AsrEvent] = deque()
        self._closed = False
        self._lock = threading.Lock()

    def _send_frame(self, frame: AsrWireFrame | None) -> None:
        if frame is None:
            return
        with self._lock:
            if self._closed:
                raise ConnectionError("asr_websocket_closed")
            opcode = (
                websocket.ABNF.OPCODE_BINARY
                if frame.opcode == "binary"
                else websocket.ABNF.OPCODE_TEXT
            )
            self._socket.send(frame.payload, opcode=opcode)

    def send_audio(self, pcm_bytes: bytes) -> None:
        self._send_frame(self._codec.audio_frame(bytes(pcm_bytes)))

    def commit(self) -> None:
        self._send_frame(self._codec.commit_frame())

    def finish(self) -> None:
        self._send_frame(self._codec.finish_frame())

    def receive(self, timeout: float) -> AsrEvent | None:
        deadline = time.monotonic() + max(0.0, timeout)
        while not self._pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            settimeout = getattr(self._socket, "settimeout", None)
            if callable(settimeout):
                settimeout(max(0.001, remaining))
            try:
                payload = self._socket.recv()
            except websocket.WebSocketTimeoutException:
                return None
            if payload in {"", b""}:
                raise ConnectionError("asr_websocket_closed")
            self._pending.extend(self._codec.decode_message(payload))
        return self._pending.popleft()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            self._socket.close()
        except Exception:
            pass


class WebSocketClientAsrTransport:
    """One-socket websocket-client transport with strict TLS."""

    def __init__(
        self,
        *,
        url: str,
        codec: AsrWireCodec,
        connector: Callable[..., Any] | None = None,
        ssl_context: ssl.SSLContext | None = None,
        connect_timeout: float = CONNECT_TIMEOUT_SEC,
    ) -> None:
        parsed = urlparse(url)
        if parsed.scheme != "wss" or not parsed.netloc:
            raise ValueError("asr_url_must_use_wss")
        self.url = url
        self.codec = codec
        self._connector = connector or websocket.create_connection
        self._connect_timeout = max(0.1, connect_timeout)
        self._ssl_context = ssl_context or ssl.create_default_context(cafile=certifi.where())
        self._ssl_context.verify_mode = ssl.CERT_REQUIRED
        self._ssl_context.check_hostname = True

    def open(self, config: AsrConnectConfig) -> AsrSession:
        socket = self._connector(
            self.url,
            header=list(self.codec.headers(config)),
            sslopt={
                "cert_reqs": ssl.CERT_REQUIRED,
                "context": self._ssl_context,
            },
            timeout=self._connect_timeout,
            enable_multithread=True,
        )
        session = WebSocketAsrSession(socket, self.codec)
        try:
            for frame in self.codec.initial_frames(config):
                session._send_frame(frame)
            if getattr(self.codec, "requires_handshake", False):
                deadline = time.monotonic() + self._connect_timeout
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("paraformer_handshake_timeout")
                    event = session.receive(min(remaining, 0.5))
                    if event is None:
                        continue
                    if event.event_type == "task_started":
                        break
                    session._pending.append(event)
                    if event.event_type in {"task_failed", "error"}:
                        raise RuntimeError("paraformer_task_start_failed")
        except Exception:
            session.close()
            raise
        return session


def normalize_language(value: str) -> str:
    """Normalize ASR language labels such as ``zh-CN`` and ``en_US``."""

    normalized = str(value or "").strip().casefold().replace("_", "-")
    primary = normalized.split("-", 1)[0]
    return primary if primary in SUPPORTED_LANGUAGES else ""


def detect_language(text: str) -> str:
    """Deterministic zh/en fallback when an ASR event omits its language."""

    cjk_count = sum(
        1
        for character in text
        if "\u3400" <= character <= "\u4dbf" or "\u4e00" <= character <= "\u9fff"
    )
    latin_count = sum(1 for character in text if character.isascii() and character.isalpha())
    if cjk_count and cjk_count * 2 >= latin_count:
        return "zh"
    if latin_count:
        return "en"
    return ""


def _safe_error(error: BaseException | str, api_key: str = "") -> str:
    message = str(error)
    if api_key:
        message = message.replace(api_key, "[redacted]")
    return message


def _classify_error(error: BaseException | str) -> EngineState:
    message = str(error).casefold()
    if any(
        token in message
        for token in ("401", "403", "unauthorized", "forbidden", "invalid api key", "auth")
    ):
        return EngineState.AUTH_ERROR
    if any(
        token in message
        for token in ("429", "quota", "insufficient", "rate limit", "balance")
    ):
        return EngineState.QUOTA_ERROR
    return EngineState.RECONNECTING


class ParaformerQwenMTAdapter(RealtimeTranslatorEngine):
    """Experimental bidirectional zh/en adapter with bounded queues.

    The adapter owns exactly one realtime ASR session at a time and one
    translation worker.  A reconnect closes the failed session before opening
    its replacement and clears queued audio so old speech is never replayed.
    """

    def __init__(
        self,
        *,
        asr_transport: AsrTransport,
        translator: StreamingTranslator,
        api_key: str = "",
        workspace_id: str = "",
        source_lang: str = "auto",
        target_lang: str = "",
        model: str = "",
        language_pair: tuple[str, str] = ("zh", "en"),
        corpus_phrases: dict[str, str] | list[tuple[str, str]] | None = None,
        hotwords: list[str] | None = None,
        window_id: str = "main",
        channel_id: str = "main",
        event_callback: EngineCallback | None = None,
        on_delta: Callable[[TranscriptDelta], None] | None = None,
        on_final: Callable[[TranscriptFinal], None] | None = None,
        on_state_change: Callable[[EngineStateEvent], None] | None = None,
        on_error: Callable[[EngineErrorEvent], None] | None = None,
        audio_queue_maxsize: int = AUDIO_QUEUE_MAXSIZE,
        translation_queue_maxsize: int = TRANSLATION_QUEUE_MAXSIZE,
        max_tracked_segments: int = MAX_TRACKED_SEGMENTS,
        reconnect_base: float = 0.5,
        reconnect_cap: float = 16.0,
        receive_timeout: float = RECEIVE_TIMEOUT_SEC,
        finish_drain_sec: float = FINISH_DRAIN_SEC,
        thread_join_timeout: float = 2.0,
        reconnect_enabled: bool = True,
    ) -> None:
        pair = tuple(dict.fromkeys(normalize_language(item) for item in language_pair))
        if len(pair) != 2 or set(pair) != SUPPORTED_LANGUAGES:
            raise ValueError("paraformer_qwen_mt_supports_zh_en_only")
        normalized_target = normalize_language(target_lang)
        if target_lang and not normalized_target:
            raise ValueError("paraformer_qwen_mt_unsupported_target_language")

        self.provider = "paraformer_qwen_mt"
        self.api_key = str(api_key or "").strip()
        self.workspace_id = str(workspace_id or "").strip()
        self.source_lang = source_lang or "auto"
        self.target_lang = normalized_target
        self.model = model
        self.language_pair = pair
        self.window_id = window_id
        self.channel_id = channel_id
        self.event_callback = event_callback
        self.on_delta = on_delta
        self.on_final = on_final
        self.on_state_change = on_state_change
        self.on_error = on_error
        self._asr_transport = asr_transport
        self._translator = translator
        self._reconnect_base = max(0.0, reconnect_base)
        self._reconnect_cap = max(self._reconnect_base, reconnect_cap)
        self._receive_timeout = max(0.005, receive_timeout)
        self._finish_drain_sec = max(0.0, finish_drain_sec)
        self._thread_join_timeout = max(0.0, thread_join_timeout)
        self._reconnect_enabled = bool(reconnect_enabled)
        self._max_tracked_segments = max(1, int(max_tracked_segments))

        self._state = EngineState.IDLE
        self._state_reason = ""
        self._state_lock = threading.RLock()
        self._socket_lock = threading.RLock()
        self._session_send_lock = threading.RLock()
        self._finish_requested = threading.Event()
        self._running = False
        self._closing = False
        self._closing_deadline: float | None = None
        self._stop_event = threading.Event()
        self._active_session: AsrSession | None = None
        self._asr_thread: threading.Thread | None = None
        self._translation_thread: threading.Thread | None = None
        self._session_update_count = 0
        self._asr_epoch = 0
        self._anonymous_segment_key = ""
        self._anonymous_segment_seq = 0
        self._next_sentence_id = 0
        self._reconnect_attempt = 0
        self._ready_started_at: float | None = None

        self._corpus_phrases: OrderedDict[str, str] = OrderedDict(
            self._normalize_phrases(corpus_phrases)
        )
        self._hotwords = self._normalize_hotwords(hotwords)
        self._segments: OrderedDict[str, dict[str, Any]] = OrderedDict()

        self._audio_queue: queue.Queue[bytes] = queue.Queue(
            maxsize=max(1, int(audio_queue_maxsize))
        )
        self.dropped_audio_frames = 0
        self._translation_pending: OrderedDict[str, TranslationRequest] = OrderedDict()
        self._translation_queue: queue.Queue[str | None] = queue.Queue(
            maxsize=max(1, int(translation_queue_maxsize))
        )
        self.dropped_translation_updates = 0

    @staticmethod
    def _normalize_phrases(
        phrases: dict[str, str] | list[tuple[str, str]] | None,
    ) -> Iterable[tuple[str, str]]:
        if not phrases:
            return ()
        items = phrases.items() if isinstance(phrases, dict) else phrases
        return tuple(
            (str(source).strip(), str(target).strip())
            for source, target in items
            if str(source).strip()
        )

    @staticmethod
    def _normalize_hotwords(hotwords: list[str] | None) -> tuple[str, ...]:
        return tuple(
            dict.fromkeys(
                str(hotword).strip()
                for hotword in (hotwords or [])
                if str(hotword).strip()
            )
        )

    @property
    def current_state(self) -> EngineState:
        with self._state_lock:
            return self._state

    @property
    def session_update_count(self) -> int:
        with self._state_lock:
            return self._session_update_count

    @property
    def queued_audio_frames(self) -> int:
        return self._audio_queue.qsize()

    @property
    def active_asr_sessions(self) -> int:
        with self._socket_lock:
            return int(self._active_session is not None)

    @property
    def pending_translation_count(self) -> int:
        return len(self._translation_pending)

    def state_event(self) -> dict[str, Any]:
        with self._state_lock:
            state = self._state
            reason = self._state_reason
            attempt = self._reconnect_attempt
        return {
            "type": "engine_state",
            "state": state.value,
            "reason": reason,
            "health_status": state.value,
            "provider": self.provider,
            "reconnect_attempt": attempt,
            "window_id": self.window_id,
            "channel_id": self.channel_id,
        }

    def _emit_structured(self, callback: Callable[[Any], None] | None, event: Any) -> None:
        if callback is None:
            return
        try:
            callback(event)
        except Exception:
            pass

    def _emit_event(self, event: dict[str, Any]) -> None:
        callback = self.event_callback
        if callback is None:
            return
        try:
            callback(event)
        except Exception:
            pass

    def _set_state(self, state: EngineState, reason: str = "") -> None:
        safe_reason = _safe_error(reason, self.api_key)
        with self._state_lock:
            changed = self._state != state or self._state_reason != safe_reason
            self._state = state
            self._state_reason = safe_reason
        if not changed:
            return
        self._emit_structured(
            self.on_state_change,
            EngineStateEvent(
                window_id=self.window_id,
                channel_id=self.channel_id,
                state=state,
                reason=safe_reason,
            ),
        )
        self._emit_event(self.state_event())

    def _report_error(self, code: str, error: BaseException | str, *, recoverable: bool) -> None:
        message = _safe_error(error, self.api_key)
        self._emit_structured(
            self.on_error,
            EngineErrorEvent(
                window_id=self.window_id,
                channel_id=self.channel_id,
                code=code,
                message=message,
                recoverable=recoverable,
            ),
        )
        self._emit_event(
            {
                "type": "engine_error",
                "code": code,
                "message": message,
                "recoverable": recoverable,
                "provider": self.provider,
                "window_id": self.window_id,
                "channel_id": self.channel_id,
            }
        )

    def connect(self) -> bool:
        if not self.api_key:
            self._set_state(EngineState.AUTH_ERROR, "missing_api_key")
            return False
        with self._state_lock:
            if self._running:
                return True
            if any(
                thread is not None and thread.is_alive()
                for thread in (self._asr_thread, self._translation_thread)
            ):
                return False
            self._asr_thread = None
            self._translation_thread = None
            if any(
                thread is not None and thread.is_alive()
                for thread in (self._asr_thread, self._translation_thread)
            ):
                return False
            self._asr_thread = None
            self._translation_thread = None
            self._running = True
            self._closing = False
            self._closing_deadline = None
            self._finish_requested.clear()
            self._stop_event.clear()
            self._reconnect_attempt = 0
            self._set_state(EngineState.CONNECTING)
        self._translation_thread = threading.Thread(
            target=self._translation_loop,
            name="paraformer-qwen-mt-translator",
            daemon=True,
        )
        self._asr_thread = threading.Thread(
            target=self._asr_loop,
            name="paraformer-asr-reader",
            daemon=True,
        )
        self._translation_thread.start()
        self._asr_thread.start()
        return True

    def _connect_config(self) -> AsrConnectConfig:
        with self._state_lock:
            glossary = tuple(self._corpus_phrases.items())
            hotwords = self._hotwords
            epoch = self._asr_epoch + 1
        return AsrConnectConfig(
            api_key=self.api_key,
            workspace_id=self.workspace_id,
            model=self.model,
            glossary=glossary,
            hotwords=hotwords,
            session_epoch=epoch,
        )

    def _asr_loop(self) -> None:
        while not self._stop_event.is_set() and not self._closing:
            session: AsrSession | None = None
            try:
                self._clear_audio_queue()
                config = self._connect_config()
                session = self._asr_transport.open(config)
                with self._socket_lock:
                    if self._closing or self._stop_event.is_set():
                        session.close()
                        break
                    self._active_session = session
                with self._state_lock:
                    self._asr_epoch = config.session_epoch
                    self._session_update_count += 1
                    self._ready_started_at = time.monotonic()
                self._set_state(EngineState.READY)
                self._run_active_session(session)
            except Exception as error:
                state = _classify_error(error)
                self._report_error(
                    "asr_connection_failed",
                    error,
                    recoverable=state not in TERMINAL_STATES,
                )
                self._set_state(state, str(error))
            finally:
                with self._socket_lock:
                    if self._active_session is session:
                        self._active_session = None
                if session is not None:
                    try:
                        session.close()
                    except Exception:
                        pass

            if self._stop_event.is_set() or self._closing:
                break
            if self.current_state in TERMINAL_STATES:
                break
            self._clear_audio_queue()
            with self._state_lock:
                self._ready_started_at = None
                self._reconnect_attempt += 1
                attempt = self._reconnect_attempt
            if not self._reconnect_enabled:
                self._set_state(EngineState.CLOSED, "reconnect_disabled")
                break
            delay = min(
                self._reconnect_cap,
                self._reconnect_base * (2 ** min(attempt - 1, 5)),
            )
            self._set_state(EngineState.RECONNECTING, self._state_reason)
            if self._stop_event.wait(delay):
                break
        if not self._closing:
            # Authentication and transport terminal states must stop the
            # companion translator too; never publish CLOSED while its worker
            # or provider request is still alive.
            self.close()
        self._finalize_shutdown_from_worker()

    def _finalize_shutdown_from_worker(self) -> None:
        current = threading.current_thread()
        other = (
            self._translation_thread
            if current is self._asr_thread
            else self._asr_thread
        )
        if other is not None and other.is_alive():
            return
        with self._state_lock:
            if current is self._asr_thread:
                self._asr_thread = None
            elif current is self._translation_thread:
                self._translation_thread = None
            if other is not None and other.is_alive():
                return
            if self._asr_thread is None or not self._asr_thread.is_alive():
                self._asr_thread = None
            if self._translation_thread is None or not self._translation_thread.is_alive():
                self._translation_thread = None
            if self._asr_thread is None and self._translation_thread is None:
                self._set_state(EngineState.CLOSED)

    def _run_active_session(self, session: AsrSession) -> None:
        finish_sent = False
        while not self._stop_event.is_set():
            closing = self._closing
            deadline = self._closing_deadline
            finish_reserve = min(0.05, self._finish_drain_sec * 0.25)
            while not self._stop_event.is_set():
                if (
                    closing
                    and deadline is not None
                    and time.monotonic() >= deadline - finish_reserve
                ):
                    self._clear_audio_queue()
                    break
                try:
                    pcm_bytes = self._audio_queue.get_nowait()
                except queue.Empty:
                    break
                with self._session_send_lock:
                    if self._finish_requested.is_set():
                        continue
                    session.send_audio(pcm_bytes)

            if closing and not finish_sent:
                try:
                    with self._session_send_lock:
                        if not self._finish_requested.is_set():
                            session.finish()
                            self._finish_requested.set()
                except Exception as error:
                    self._report_error("asr_finish_failed", error, recoverable=True)
                    return
                finish_sent = True

            finish_sent = finish_sent or self._finish_requested.is_set()
            event = session.receive(self._receive_timeout)
            if event is not None:
                if finish_sent and event.event_type.casefold() == "task_finished":
                    return
                self.handle_asr_event(event)

            deadline = self._closing_deadline
            if finish_sent and deadline is not None and time.monotonic() >= deadline:
                return

    def handle_asr_event(self, event: AsrEvent) -> None:
        """Apply one normalized ASR event to the visible subtitle stream."""

        event_type = str(event.event_type or "transcript").casefold()
        if event_type != "transcript" and event_type != "final":
            return
        text = str(event.text or "").strip()
        if not text:
            return

        key = self._segment_key(event.segment_id)
        state = self._segments.get(key)
        if state is None:
            state = self._new_segment_state(key, event.segment_id)
        if state["source_final"] and not event.is_final:
            return

        language = normalize_language(event.language) or detect_language(text)
        if not language:
            self._report_error(
                "asr_language_unresolved",
                f"unresolved_language_for_segment:{event.segment_id}",
                recoverable=True,
            )
            return
        if language not in self.language_pair:
            self._report_error(
                "asr_language_unsupported",
                f"unsupported_language:{language}",
                recoverable=True,
            )
            return

        target_language = self._opposite_language(language)
        text_changed = text != state["source_text"]
        if text_changed:
            state["source_revision"] += 1
            state["translations_scheduled_revision"] = 0
            state["translation_final"] = False
            state["translated_revision"] = 0
            if state["source_final"] and event.is_final:
                state["corrected"] = True
        state["source_text"] = text
        state["source_lang"] = language
        state["target_lang"] = target_language
        state["source_final"] = state["source_final"] or bool(event.is_final)
        state["last_touched_at"] = time.monotonic()
        self._remember_segment(key, state)
        self._emit_subtitle(state)

        if event.is_final:
            self._schedule_translation(key, state)
        elif event.is_stable:
            now = time.monotonic()
            last_start = float(state.get("last_translation_started_at", 0.0))
            if now - last_start >= MIN_INTERIM_TRANSLATION_INTERVAL_SEC:
                self._schedule_translation(key, state)

        if not event.segment_id and event.is_final:
            self._anonymous_segment_key = ""

    def _new_segment_state(self, key: str, raw_segment_id: str) -> dict[str, Any]:
        with self._state_lock:
            self._next_sentence_id += 1
            sentence_id = self._next_sentence_id
        state = {
            "sentence_id": sentence_id,
            "raw_segment_id": raw_segment_id,
            "source_text": "",
            "target_text": "",
            "source_lang": "",
            "target_lang": "",
            "source_revision": 0,
            "translations_scheduled_revision": 0,
            "translated_revision": 0,
            "source_final": False,
            "translation_final": False,
            "corrected": False,
            "created_at": time.monotonic(),
            "last_touched_at": time.monotonic(),
        }
        self._segments[key] = state
        return state

    def _segment_key(self, raw_segment_id: str) -> str:
        segment_id = str(raw_segment_id or "").strip()
        if segment_id:
            return f"{self._asr_epoch}:{segment_id}"
        if not self._anonymous_segment_key:
            with self._state_lock:
                self._anonymous_segment_seq += 1
                sequence = self._anonymous_segment_seq
                epoch = self._asr_epoch
            self._anonymous_segment_key = f"{epoch}:anonymous:{sequence}"
        return self._anonymous_segment_key

    def _remember_segment(self, key: str, state: dict[str, Any]) -> None:
        self._segments[key] = state
        self._segments.move_to_end(key)
        while len(self._segments) > self._max_tracked_segments:
            self._segments.popitem(last=False)

    def _opposite_language(self, source_language: str) -> str:
        first, second = self.language_pair
        return second if source_language == first else first

    def _emit_subtitle(self, state: dict[str, Any]) -> None:
        source_text = state["source_text"]
        target_text = state["target_text"]
        source_language = state["source_lang"]
        target_language = state["target_lang"]
        is_final = bool(
            state["source_final"]
            and state["translation_final"]
            and state["translated_revision"] == state["source_revision"]
            and target_text
        )
        elapsed_ms = round((time.monotonic() - state["created_at"]) * 1_000, 3)
        payload = {
            "type": "subtitle",
            "id": state["sentence_id"],
            "sentence_id": state["sentence_id"],
            "sent_id": state["sentence_id"],
            "source_text": source_text,
            "target_text": target_text,
            "source": source_text,
            "target": target_text,
            "source_lang": source_language,
            "target_lang": target_language,
            "direction": f"{source_language}->{target_language}",
            "is_final": is_final,
            "source_is_final": bool(state["source_final"]),
            "translation_final": bool(state["translation_final"]),
            "revision": state["source_revision"],
            "corrected": bool(state["corrected"]),
            "source_hash": hashlib.sha256(source_text.encode("utf-8")).hexdigest()[:12],
            "provider": self.provider,
            "window_id": self.window_id,
            "channel_id": self.channel_id,
        }
        if is_final:
            self._emit_structured(
                self.on_final,
                TranscriptFinal(
                    window_id=self.window_id,
                    channel_id=self.channel_id,
                    sentence_id=state["sentence_id"],
                    source_text=source_text,
                    target_text=target_text,
                    latency_ms=elapsed_ms,
                ),
            )
            payload["latency_ms"] = elapsed_ms
        else:
            self._emit_structured(
                self.on_delta,
                TranscriptDelta(
                    window_id=self.window_id,
                    channel_id=self.channel_id,
                    sentence_id=state["sentence_id"],
                    source_text=source_text,
                    target_text=target_text,
                    ts_ms=int(time.time() * 1_000),
                    ttft_ms=elapsed_ms,
                ),
            )
        self._emit_event(payload)

    def _schedule_translation(self, key: str, state: dict[str, Any]) -> None:
        revision = state["source_revision"]
        if not state["source_text"] or state["translations_scheduled_revision"] == revision:
            return
        with self._state_lock:
            glossary = tuple(self._corpus_phrases.items())
            hotwords = self._hotwords
        request = TranslationRequest(
            segment_id=state["raw_segment_id"],
            sentence_id=state["sentence_id"],
            source_text=state["source_text"],
            source_lang=state["source_lang"],
            target_lang=state["target_lang"],
            source_revision=revision,
            source_is_final=bool(state["source_final"]),
            model=self.model,
            glossary=glossary,
            hotwords=hotwords,
        )
        state["translations_scheduled_revision"] = revision
        self._translation_pending[key] = request
        self._translation_pending.move_to_end(key)
        while True:
            try:
                self._translation_queue.put_nowait(key)
                break
            except queue.Full:
                try:
                    dropped_key = self._translation_queue.get_nowait()
                except queue.Empty:
                    continue
                self._translation_pending.pop(dropped_key, None)
                self.dropped_translation_updates += 1

    def _translation_loop(self) -> None:
        while True:
            try:
                key = self._translation_queue.get(timeout=0.1)
            except queue.Empty:
                if self._stop_event.is_set():
                    break
                continue
            if key is None:
                break

            batch = [key]
            first = self._translation_pending.get(key)
            if first is not None and not first.source_is_final:
                self._stop_event.wait(TRANSLATION_DEBOUNCE_SEC)
                while True:
                    try:
                        queued_key = self._translation_queue.get_nowait()
                    except queue.Empty:
                        break
                    if queued_key is None:
                        self._stop_event.set()
                        break
                    if queued_key not in batch:
                        batch.append(queued_key)

            for batch_key in batch:
                request = self._translation_pending.pop(batch_key, None)
                if request is None:
                    continue
                state = self._segments.get(batch_key)
                if state is None:
                    continue
                if not request.source_is_final:
                    previous_start = float(state.get("last_translation_started_at", 0.0))
                    wait = MIN_INTERIM_TRANSLATION_INTERVAL_SEC - (
                        time.monotonic() - previous_start
                    )
                    if previous_start and wait > 0 and self._stop_event.wait(wait):
                        break
                    latest = self._translation_pending.pop(batch_key, None)
                    if latest is not None:
                        request = latest
                    state = self._segments.get(batch_key)
                    if state is None or state["source_revision"] != request.source_revision:
                        continue
                if state["source_revision"] != request.source_revision:
                    continue
                state["last_translation_started_at"] = time.monotonic()
                self._stream_translation(batch_key, state, request)

            if self._stop_event.is_set():
                break

        close = getattr(self._translator, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
        if self._closing:
            self._finalize_shutdown_from_worker()

    def _stream_translation(
        self,
        key: str,
        state: dict[str, Any],
        request: TranslationRequest,
    ) -> None:
        accumulated = ""
        received_any = False
        finished = False
        stream: Iterator[TranslationChunk] | None = None
        try:
            stream = iter(self._translator.stream(request))
            for chunk in stream:
                current = self._segments.get(key)
                if (
                    self._closing
                    or self._stop_event.is_set()
                    or current is None
                    or current["source_revision"] != request.source_revision
                ):
                    return
                if chunk.text is not None:
                    accumulated = str(chunk.text)
                else:
                    accumulated += str(chunk.delta or "")
                if chunk.text is None and not chunk.delta:
                    continue
                received_any = True
                state["target_text"] = accumulated
                state["translation_final"] = bool(chunk.is_final)
                state["translated_revision"] = (
                    request.source_revision if chunk.is_final else 0
                )
                state["last_touched_at"] = time.monotonic()
                self._emit_subtitle(state)
                if chunk.is_final:
                    finished = True
                    return
            current = self._segments.get(key)
            if (
                current is None
                or current["source_revision"] != request.source_revision
                or not received_any
            ):
                if current is not None and current["source_revision"] == request.source_revision:
                    self._report_error(
                        "translation_empty",
                        f"empty_translation_for_sentence:{request.sentence_id}",
                        recoverable=True,
                    )
                return
            state["translation_final"] = True
            state["translated_revision"] = request.source_revision
            self._emit_subtitle(state)
        except Exception as error:
            self._report_error("translation_failed", error, recoverable=True)
        finally:
            if not finished and stream is not None:
                close = getattr(stream, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass

    def send_audio_chunk(self, pcm_bytes: bytes) -> bool:
        if not pcm_bytes:
            return False
        frame = bytes(pcm_bytes)
        with self._state_lock:
            if self._state != EngineState.READY or self._closing:
                return False
            try:
                self._audio_queue.put_nowait(frame)
                return True
            except queue.Full:
                try:
                    self._audio_queue.get_nowait()
                    self.dropped_audio_frames += 1
                except queue.Empty:
                    pass
                try:
                    self._audio_queue.put_nowait(frame)
                    return True
                except queue.Full:
                    return False

    def send_audio(self, pcm_bytes: bytes) -> bool:
        return self.send_audio_chunk(pcm_bytes)

    def commit_turn(self) -> bool:
        if self.current_state != EngineState.READY:
            return False
        with self._socket_lock:
            session = self._active_session
            if session is None:
                return False
            try:
                session.commit()
                return True
            except Exception as error:
                self._report_error("asr_commit_failed", error, recoverable=True)
                try:
                    session.close()
                except Exception:
                    pass
                return False

    def live_update_session(
        self,
        source_lang: str,
        target_lang: str,
        corpus_phrases: dict[str, str] | list[tuple[str, str]] | None,
        hotwords: list[str] | None = None,
    ) -> bool:
        normalized_source = str(source_lang or "auto").casefold()
        normalized_target = normalize_language(target_lang)
        if normalized_source not in {"auto", *SUPPORTED_LANGUAGES}:
            return False
        if target_lang and not normalized_target:
            return False
        with self._state_lock:
            self.source_lang = normalized_source
            self.target_lang = normalized_target
            self._corpus_phrases = OrderedDict(self._normalize_phrases(corpus_phrases))
            self._hotwords = self._normalize_hotwords(hotwords)
        return True

    def update_api_key(self, api_key: str, workspace_id: str | None = None) -> None:
        normalized = str(api_key or "").strip()
        normalized_workspace = (
            self.workspace_id if workspace_id is None else str(workspace_id).strip()
        )
        with self._state_lock:
            changed = normalized != self.api_key or normalized_workspace != self.workspace_id
            self.api_key = normalized
            self.workspace_id = normalized_workspace
        if changed and self._running:
            self._set_state(EngineState.RECONNECTING, "api_key_updated")
            with self._socket_lock:
                session = self._active_session
            if session is not None:
                try:
                    session.close()
                except Exception:
                    pass

    def _clear_audio_queue(self) -> None:
        while True:
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break

    def close(self) -> None:
        with self._state_lock:
            if (
                not self._running
                and self._state == EngineState.CLOSED
                and not any(
                    thread is not None and thread.is_alive()
                    for thread in (self._asr_thread, self._translation_thread)
                )
            ):
                return
            self._running = False
            self._closing = True
            deadline = time.monotonic() + min(FINISH_DRAIN_SEC, 0.15)
            self._closing_deadline = deadline
        self._set_state(EngineState.RECONNECTING, "closing")
        with self._socket_lock:
            session = self._active_session
        asr_thread = self._asr_thread
        finish_deadline = deadline - 0.05
        if asr_thread is not None and asr_thread is not threading.current_thread():
            asr_thread.join(timeout=max(0.0, finish_deadline - time.monotonic()))
        self._stop_event.set()

        def close_resource(resource: Any) -> None:
            try:
                resource.close()
            except Exception:
                pass

        if session is not None and asr_thread is not None and asr_thread.is_alive():
            threading.Thread(
                target=close_resource,
                args=(session,),
                name="paraformer-asr-close",
                daemon=True,
            ).start()
        try:
            self._translation_queue.put_nowait(None)
        except queue.Full:
            try:
                self._translation_queue.get_nowait()
                self._translation_queue.put_nowait(None)
            except (queue.Empty, queue.Full):
                pass
        close_translator = getattr(self._translator, "close", None)
        if callable(close_translator):
            threading.Thread(
                target=close_translator,
                name="paraformer-translator-close",
                daemon=True,
            ).start()

        current = threading.current_thread()
        for thread in (self._asr_thread, self._translation_thread):
            if thread is not None and thread is not current and thread.is_alive():
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
        self._clear_audio_queue()
        workers_alive = any(
            thread is not None and thread is not current and thread.is_alive()
            for thread in (self._asr_thread, self._translation_thread)
        )
        if workers_alive:
            self._set_state(EngineState.RECONNECTING, "shutdown_incomplete")
        else:
            self._asr_thread = None
            self._translation_thread = None
            self._set_state(EngineState.CLOSED)


ParaformerQwenMTEngine = ParaformerQwenMTAdapter
