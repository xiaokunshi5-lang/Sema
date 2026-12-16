"""Concurrent microphone and WASAPI loopback capture with bounded mixing.

The adapter sits on top of :class:`AudioCaptureBackend` and keeps the device
callback threads as short as possible.  Each source callback only timestamps
and enqueues one bounded PCM chunk.  A dedicated mixer thread drains both
queues, reassembles complete PCM16 mono frames, pairs frames using monotonic
receipt time plus per-source sample-count extrapolation, and emits the mixed
stream off the realtime callback threads.

Alignment limitation
--------------------
The existing backend interface delivers PCM bytes without hardware capture
timestamps, stream positions, or a shared device clock.  Windows microphone
callbacks (PortAudio/sounddevice) and WASAPI loopback callbacks (SoundCard)
also run on independent threads and may have different driver buffering
latencies.  This module therefore performs bounded, approximate frame-level
alignment within ``alignment_tolerance_seconds`` and never performs a
sample-accurate cross-device shift.  When the skew exceeds the tolerance or a
source stalls, the available source is passed through at full level and the
timeline resynchronizes.

Consequences and known risks:

* Frames from two healthy sources can be paired when their capture windows are
  within the configured tolerance (62.5 ms for the default 50 ms frame).
* A constant driver-latency difference smaller than the tolerance is absorbed
  by the pairing window.  Larger offsets produce single-source frames until
  the streams realign.
* Identical content captured by both devices is not phase-coherent and can
  partially cancel if mixed at equal weight.  The adapter avoids unnecessary
  attenuation by passing a source through when the other is digitally silent.
* True sample-accurate synchronization requires extending the backend
  contract with device timestamps or shared-clock timestamps and resampling
  both streams in one clock domain.
"""

from __future__ import annotations

import array
import math
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from app.audio.backend import (
    AudioCaptureBackend,
    AudioDataCallback,
    AudioDeviceError,
    AudioDeviceInfo,
    SoundDeviceBackend,
    create_system_loopback_backend,
    is_loopback_device_name,
)
from app.audio.pipeline import (
    AudioFlowDiagnostics,
    CHUNK_SAMPLES,
    SAMPLE_RATE,
    calc_rms,
)

SOURCE_MICROPHONE = "microphone"
SOURCE_SYSTEM = "system"

DEFAULT_MAX_INPUT_FRAMES = 8
DEFAULT_MAX_OUTPUT_FRAMES = 8
DEFAULT_MAX_CALLBACK_BYTES = 65_536
DEFAULT_SOURCE_STALL_SECONDS = 0.35
DEFAULT_HEALTH_POLL_SECONDS = 0.10
DEFAULT_READ_TIMEOUT_SECONDS = 1.0
DEFAULT_CLOSE_TIMEOUT_SECONDS = 2.0
DEFAULT_SOURCE_OPEN_TIMEOUT_SECONDS = 5.0
DEFAULT_SILENCE_RMS = 8


def _sanitize_error_code(value: object, fallback: str) -> str:
    if isinstance(value, str):
        normalized = "".join(
            character
            for character in value.strip().casefold()
            if ("a" <= character <= "z")
            or ("0" <= character <= "9")
            or character == "_"
        )
        if normalized:
            return normalized[:64]
    return fallback


def _error_code(error: BaseException, fallback: str) -> str:
    try:
        raw_code = getattr(error, "code", None)
    except Exception:
        raw_code = None
    return _sanitize_error_code(raw_code, fallback)


class AudioSourceMode(str, Enum):
    """Capture modes shared with the application's ``audio_input`` setting."""

    MICROPHONE = SOURCE_MICROPHONE
    SYSTEM = SOURCE_SYSTEM
    BOTH = "both"

    @classmethod
    def parse(cls, value: "AudioSourceMode | str") -> "AudioSourceMode":
        if isinstance(value, cls):
            return value
        normalized = str(value).strip().casefold()
        for candidate in cls:
            if candidate.value == normalized:
                return candidate
        raise ValueError(
            "mode must be one of 'microphone', 'system', or 'both'"
        )

    @property
    def sources(self) -> tuple[str, ...]:
        if self is AudioSourceMode.MICROPHONE:
            return (SOURCE_MICROPHONE,)
        if self is AudioSourceMode.SYSTEM:
            return (SOURCE_SYSTEM,)
        return (SOURCE_MICROPHONE, SOURCE_SYSTEM)


@dataclass(slots=True)
class _SourceMetrics:
    state: str = "idle"
    error_code: str | None = None
    callbacks: int = 0
    callback_bytes: int = 0
    reported_callbacks: int = 0
    reported_callback_bytes: int = 0
    enqueued_chunks: int = 0
    rejected_chunks: int = 0
    input_overflows: int = 0
    dropped_input_chunks: int = 0
    dropped_input_bytes: int = 0
    odd_bytes_discarded: int = 0
    discarded_partial_bytes: int = 0
    frames_in: int = 0
    discontinuities: int = 0
    last_callback_monotonic: float | None = None
    last_error_monotonic: float | None = None


@dataclass(frozen=True, slots=True)
class _TimedFrame:
    pcm: bytes
    start_monotonic: float
    end_monotonic: float
    sequence: int


@dataclass(slots=True)
class _SourceRuntime:
    source: str
    metrics: _SourceMetrics = field(default_factory=_SourceMetrics)
    raw: deque[tuple[float, bytes]] = field(default_factory=deque)
    frames: deque[_TimedFrame] = field(default_factory=deque)
    partial: bytearray = field(default_factory=bytearray)
    partial_start: float | None = None
    next_expected_start: float | None = None
    next_sequence: int = 0
    reported_input_overflows: int = 0
    reported_rejected_chunks: int = 0
    reported_odd_bytes: int = 0


@dataclass(frozen=True, slots=True)
class _OutputPlan:
    microphone_frame: _TimedFrame | None = None
    system_frame: _TimedFrame | None = None
    single_source: str | None = None
    skew_seconds: float | None = None


class DualSourceAudioBackend(AudioCaptureBackend):
    """Run microphone and Windows system-loopback capture concurrently.

    ``device`` in :meth:`open_stream` follows the existing application
    convention: in ``system``/``both`` mode it selects the loopback device; in
    ``microphone`` mode it selects the microphone.  Use the explicit
    ``microphone_device`` and ``system_device`` keyword arguments (or the
    constructor defaults) when both indices must be supplied independently.
    """

    name = "dual-source"

    def __init__(
        self,
        *,
        mode: AudioSourceMode | str = AudioSourceMode.BOTH,
        microphone_backend: AudioCaptureBackend | None = None,
        system_backend: AudioCaptureBackend | None = None,
        microphone_backend_factory: Callable[[], AudioCaptureBackend] | None = None,
        system_backend_factory: Callable[[], AudioCaptureBackend] | None = None,
        microphone_device: int | None = None,
        system_device: int | None = None,
        max_input_frames: int = DEFAULT_MAX_INPUT_FRAMES,
        max_output_frames: int = DEFAULT_MAX_OUTPUT_FRAMES,
        max_callback_bytes: int = DEFAULT_MAX_CALLBACK_BYTES,
        alignment_tolerance_seconds: float | None = None,
        alignment_grace_seconds: float | None = None,
        discontinuity_gap_seconds: float | None = None,
        source_stall_seconds: float = DEFAULT_SOURCE_STALL_SECONDS,
        health_poll_seconds: float = DEFAULT_HEALTH_POLL_SECONDS,
        read_timeout_seconds: float = DEFAULT_READ_TIMEOUT_SECONDS,
        close_timeout_seconds: float = DEFAULT_CLOSE_TIMEOUT_SECONDS,
        source_open_timeout_seconds: float = DEFAULT_SOURCE_OPEN_TIMEOUT_SECONDS,
        microphone_weight: float = 0.5,
        system_weight: float = 0.5,
        mix_gain: float = 1.0,
        silence_rms: int = DEFAULT_SILENCE_RMS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._mode = AudioSourceMode.parse(mode)
        self._selected_sources = self._mode.sources

        if max_input_frames <= 0:
            raise ValueError("max_input_frames must be positive")
        if max_output_frames <= 0:
            raise ValueError("max_output_frames must be positive")
        if max_callback_bytes <= 0:
            raise ValueError("max_callback_bytes must be positive")
        if source_stall_seconds <= 0 or not math.isfinite(source_stall_seconds):
            raise ValueError("source_stall_seconds must be positive and finite")
        if health_poll_seconds <= 0 or not math.isfinite(health_poll_seconds):
            raise ValueError("health_poll_seconds must be positive and finite")
        if read_timeout_seconds <= 0 or not math.isfinite(read_timeout_seconds):
            raise ValueError("read_timeout_seconds must be positive and finite")
        if close_timeout_seconds < 0 or not math.isfinite(close_timeout_seconds):
            raise ValueError("close_timeout_seconds must be non-negative and finite")
        if source_open_timeout_seconds <= 0 or not math.isfinite(source_open_timeout_seconds):
            raise ValueError("source_open_timeout_seconds must be positive and finite")
        if alignment_tolerance_seconds is not None and (
            alignment_tolerance_seconds < 0
            or not math.isfinite(alignment_tolerance_seconds)
        ):
            raise ValueError("alignment_tolerance_seconds must be non-negative and finite")
        if alignment_grace_seconds is not None and (
            alignment_grace_seconds < 0 or not math.isfinite(alignment_grace_seconds)
        ):
            raise ValueError("alignment_grace_seconds must be non-negative and finite")
        if discontinuity_gap_seconds is not None and (
            discontinuity_gap_seconds <= 0
            or not math.isfinite(discontinuity_gap_seconds)
        ):
            raise ValueError("discontinuity_gap_seconds must be positive and finite")

        microphone_weight = float(microphone_weight)
        system_weight = float(system_weight)
        mix_gain = float(mix_gain)
        if (
            not math.isfinite(microphone_weight)
            or microphone_weight < 0
            or not math.isfinite(system_weight)
            or system_weight < 0
            or microphone_weight + system_weight <= 0
        ):
            raise ValueError("mix weights must be finite, non-negative, and not both zero")
        if not math.isfinite(mix_gain) or mix_gain <= 0:
            raise ValueError("mix_gain must be positive and finite")
        if int(silence_rms) < 0:
            raise ValueError("silence_rms must be non-negative")

        self._microphone_device = microphone_device
        self._system_device = system_device
        self._max_input_frames = int(max_input_frames)
        self._max_output_frames = int(max_output_frames)
        self._max_callback_bytes = int(max_callback_bytes)
        self._configured_alignment_tolerance = (
            None
            if alignment_tolerance_seconds is None
            else float(alignment_tolerance_seconds)
        )
        self._configured_alignment_grace = (
            None if alignment_grace_seconds is None else float(alignment_grace_seconds)
        )
        self._configured_discontinuity_gap = (
            None
            if discontinuity_gap_seconds is None
            else float(discontinuity_gap_seconds)
        )
        self._source_stall_seconds = float(source_stall_seconds)
        self._health_poll_seconds = float(health_poll_seconds)
        self._read_timeout_seconds = float(read_timeout_seconds)
        self._close_timeout_seconds = float(close_timeout_seconds)
        self._source_open_timeout_seconds = float(source_open_timeout_seconds)
        self._microphone_weight = microphone_weight
        self._system_weight = system_weight
        self._mix_gain = mix_gain
        self._silence_rms = int(silence_rms)
        self._clock = clock or time.monotonic

        self._microphone_backend_factory = microphone_backend_factory
        self._system_backend_factory = system_backend_factory
        self._backend_cache: dict[str, AudioCaptureBackend] = {}
        if microphone_backend is not None:
            self._backend_cache[SOURCE_MICROPHONE] = microphone_backend
        if system_backend is not None:
            self._backend_cache[SOURCE_SYSTEM] = system_backend

        self._condition = threading.Condition(threading.RLock())
        self._open_lock = threading.Lock()
        self._diagnostics: AudioFlowDiagnostics | None = None
        self._generation = 0
        self._closed = True
        self._has_opened = False
        self._worker: threading.Thread | None = None
        self._open_threads: list[threading.Thread] = []
        self._open_cancel_events: dict[tuple[int, str], threading.Event] = {}
        self._session_backends: dict[str, AudioCaptureBackend] = {}
        self._runtimes: dict[str, _SourceRuntime] = {}
        self._callback: AudioDataCallback | None = None
        self._output_queue: deque[bytes] = deque()
        self._read_buffer = bytearray()

        self._samplerate = SAMPLE_RATE
        self._blocksize = CHUNK_SAMPLES
        self._frame_bytes = CHUNK_SAMPLES * 2
        self._effective_max_callback_bytes = max(
            self._max_callback_bytes, self._frame_bytes
        )
        self._frame_duration = CHUNK_SAMPLES / SAMPLE_RATE
        self._alignment_tolerance = (
            self._frame_duration * 1.25
            if self._configured_alignment_tolerance is None
            else self._configured_alignment_tolerance
        )
        self._alignment_grace = (
            self._frame_duration * 1.5
            if self._configured_alignment_grace is None
            else self._configured_alignment_grace
        )
        self._discontinuity_gap = (
            max(0.15, self._frame_duration * 3.0)
            if self._configured_discontinuity_gap is None
            else self._configured_discontinuity_gap
        )
        self._jitter_tolerance = max(0.015, self._frame_duration * 0.35)

        self._started_monotonic: float | None = None
        self._last_health_poll = 0.0
        self._frames_mixed = 0
        self._frames_single_microphone = 0
        self._frames_single_system = 0
        self._frames_output = 0
        self._output_overflows = 0
        self._output_callback_errors = 0
        self._last_error_code: str | None = None
        self._last_error_monotonic: float | None = None
        self._last_mix_skew_ms: float | None = None
        self._max_mix_skew_ms: float | None = None

    @property
    def mode(self) -> AudioSourceMode:
        return self._mode

    def attach_diagnostics(self, diagnostics: AudioFlowDiagnostics | None) -> None:
        with self._condition:
            self._diagnostics = diagnostics

    def _default_microphone_backend(self) -> AudioCaptureBackend:
        return SoundDeviceBackend()

    def _default_system_backend(self) -> AudioCaptureBackend:
        if sys.platform != "win32":
            raise AudioDeviceError(
                "system_audio_unsupported",
                "当前平台未配置系统回环音频后端",
                "Windows 使用 WASAPI 回环采集；其他平台请注入对应的回环后端。",
            )
        return create_system_loopback_backend()

    def _backend_for(self, source: str) -> AudioCaptureBackend:
        with self._condition:
            cached = self._backend_cache.get(source)
        if cached is not None:
            return cached

        if source == SOURCE_MICROPHONE:
            factory = self._microphone_backend_factory
            backend = (
                factory() if factory is not None else self._default_microphone_backend()
            )
        elif source == SOURCE_SYSTEM:
            factory = self._system_backend_factory
            backend = (
                factory() if factory is not None else self._default_system_backend()
            )
        else:
            raise ValueError(f"unknown audio source: {source}")

        with self._condition:
            existing = self._backend_cache.setdefault(source, backend)
        return existing

    @staticmethod
    def _loopback_devices(
        devices: list[AudioDeviceInfo],
    ) -> list[AudioDeviceInfo]:
        loopbacks: list[AudioDeviceInfo] = []
        for device in devices:
            if device.is_loopback or is_loopback_device_name(device.name):
                loopbacks.append(
                    AudioDeviceInfo(
                        index=device.index,
                        name=device.name,
                        max_input_channels=device.max_input_channels,
                        default_samplerate=device.default_samplerate,
                        is_loopback=True,
                    )
                )
        return loopbacks

    def _list_source_devices(
        self,
        source: str,
        *,
        loopback_only: bool = False,
    ) -> list[AudioDeviceInfo]:
        backend = self._backend_for(source)
        try:
            devices = list(backend.list_input_devices())
        except AudioDeviceError:
            raise
        except Exception as error:
            raise AudioDeviceError(
                "audio_device_enumeration_failed",
                "音频设备枚举失败",
                "检查系统音频服务后重试。",
            ) from error
        if loopback_only:
            return self._loopback_devices(devices)
        return devices

    def list_microphone_devices(self) -> list[AudioDeviceInfo]:
        """Return microphone-backend devices using that backend's own indices."""

        return self._list_source_devices(SOURCE_MICROPHONE)

    def list_system_devices(self) -> list[AudioDeviceInfo]:
        """Return only loopback-capable system-audio devices."""

        return self._list_source_devices(SOURCE_SYSTEM, loopback_only=True)

    def list_input_devices(self) -> list[AudioDeviceInfo]:
        """Return the mode-appropriate device view.

        In ``system`` and ``both`` modes this preserves the existing
        application contract by returning loopback devices from the system
        backend.  Microphone devices are available through
        :meth:`list_microphone_devices` because separate backends use
        independent integer indices.
        """

        if self._mode is AudioSourceMode.MICROPHONE:
            return self.list_microphone_devices()
        return self.list_system_devices()

    def _now(self) -> float:
        try:
            return float(self._clock())
        except Exception:
            return time.monotonic()

    def _mark_source_active_locked(self, runtime: _SourceRuntime) -> None:
        """Restore a previously degraded source and clear its stale error code."""

        metrics = runtime.metrics
        if metrics.state not in {"stalled", "failed"}:
            return
        previous_error_code = metrics.error_code
        metrics.state = "active"
        metrics.error_code = None
        if (
            previous_error_code is None
            or self._last_error_code != previous_error_code
        ):
            return
        if any(
            other is not runtime
            and other.metrics.state in {"stalled", "failed"}
            and other.metrics.error_code == previous_error_code
            for other in self._runtimes.values()
        ):
            return
        self._last_error_code = None

    def _on_source_audio(
        self,
        source: str,
        data: Any,
        generation: int,
    ) -> None:
        received_at = self._now()
        try:
            raw = bytes(data)
        except Exception:
            with self._condition:
                if generation != self._generation or self._closed:
                    return
                runtime = self._runtimes.get(source)
                if runtime is None:
                    return
                runtime.metrics.callbacks += 1
                runtime.metrics.rejected_chunks += 1
                runtime.metrics.error_code = "callback_buffer_error"
                runtime.metrics.last_error_monotonic = received_at
                self._last_error_code = "callback_buffer_error"
                self._last_error_monotonic = received_at
                self._condition.notify_all()
            return

        with self._condition:
            if generation != self._generation or self._closed:
                return
            runtime = self._runtimes.get(source)
            if runtime is None:
                return
            metrics = runtime.metrics
            metrics.callbacks += 1
            metrics.callback_bytes += len(raw)
            metrics.last_callback_monotonic = received_at
            if metrics.state in {"stalled", "failed"}:
                self._mark_source_active_locked(runtime)
            if not raw:
                return

            if len(raw) % 2:
                metrics.odd_bytes_discarded += 1
                metrics.error_code = "odd_pcm_bytes_discarded"
                metrics.last_error_monotonic = received_at
                self._last_error_code = "odd_pcm_bytes_discarded"
                self._last_error_monotonic = received_at
                raw = raw[:-1]
                if not raw:
                    self._condition.notify_all()
                    return

            if len(raw) > self._effective_max_callback_bytes:
                metrics.rejected_chunks += 1
                metrics.error_code = "input_chunk_too_large"
                metrics.last_error_monotonic = received_at
                self._last_error_code = "input_chunk_too_large"
                self._last_error_monotonic = received_at
                self._condition.notify_all()
                return

            if len(runtime.raw) >= self._max_input_frames:
                dropped_at, dropped_pcm = runtime.raw.popleft()
                del dropped_at
                metrics.input_overflows += 1
                metrics.dropped_input_chunks += 1
                metrics.dropped_input_bytes += len(dropped_pcm)
                metrics.error_code = "input_queue_overflow"
                metrics.last_error_monotonic = received_at
                self._last_error_code = "input_queue_overflow"
                self._last_error_monotonic = received_at

            runtime.raw.append((received_at, raw))
            metrics.enqueued_chunks += 1
            self._condition.notify_all()

    def _ingest_chunk(
        self,
        runtime: _SourceRuntime,
        received_at: float,
        raw: bytes,
    ) -> tuple[list[_TimedFrame], int, int]:
        if not raw:
            return [], 0, 0

        sample_count = len(raw) // 2
        chunk_duration = sample_count / self._samplerate
        chunk_start_est = received_at - chunk_duration

        if runtime.partial and runtime.partial_start is not None:
            expected_start = runtime.partial_start + (
                (len(runtime.partial) // 2) / self._samplerate
            )
        else:
            expected_start = runtime.next_expected_start

        discontinuities = 0
        discarded_partial = 0
        if expected_start is None:
            chunk_start = chunk_start_est
        else:
            drift = chunk_start_est - expected_start
            if drift > self._jitter_tolerance:
                if runtime.partial:
                    discarded_partial += len(runtime.partial)
                    runtime.partial.clear()
                    discontinuities += 1
                elif drift > self._discontinuity_gap:
                    discontinuities += 1
                chunk_start = chunk_start_est
            else:
                # Preserve the continuous sample clock and absorb receipt jitter.
                chunk_start = expected_start

        if runtime.partial:
            if runtime.partial_start is None:
                runtime.partial_start = chunk_start
        else:
            runtime.partial_start = chunk_start

        runtime.partial.extend(raw)
        frames: list[_TimedFrame] = []
        while len(runtime.partial) >= self._frame_bytes:
            if runtime.partial_start is None:
                runtime.partial_start = chunk_start
            frame_start = runtime.partial_start
            pcm = bytes(runtime.partial[: self._frame_bytes])
            del runtime.partial[: self._frame_bytes]
            frame_end = frame_start + self._frame_duration
            frames.append(
                _TimedFrame(
                    pcm=pcm,
                    start_monotonic=frame_start,
                    end_monotonic=frame_end,
                    sequence=runtime.next_sequence,
                )
            )
            runtime.next_sequence += 1
            runtime.partial_start = frame_end

        if runtime.partial:
            runtime.next_expected_start = runtime.partial_start + (
                (len(runtime.partial) // 2) / self._samplerate
            )
        else:
            runtime.next_expected_start = runtime.partial_start

        return frames, discontinuities, discarded_partial

    def _drain_inputs(self, generation: int) -> None:
        with self._condition:
            if generation != self._generation or self._closed:
                return
            batches: dict[str, list[tuple[float, bytes]]] = {}
            callback_deltas: dict[str, tuple[int, int]] = {}
            gap_deltas: dict[str, int] = {}
            rejected_deltas: dict[str, int] = {}
            odd_deltas: dict[str, int] = {}
            diagnostics = self._diagnostics
            for source, runtime in self._runtimes.items():
                callback_deltas[source] = (
                    runtime.metrics.callbacks - runtime.metrics.reported_callbacks,
                    runtime.metrics.callback_bytes
                    - runtime.metrics.reported_callback_bytes,
                )
                runtime.metrics.reported_callbacks = runtime.metrics.callbacks
                runtime.metrics.reported_callback_bytes = runtime.metrics.callback_bytes
                if runtime.raw:
                    batches[source] = list(runtime.raw)
                    runtime.raw.clear()
                else:
                    batches[source] = []

                gap_deltas[source] = (
                    runtime.metrics.input_overflows
                    - runtime.reported_input_overflows
                )
                runtime.reported_input_overflows = runtime.metrics.input_overflows

                rejected_deltas[source] = (
                    runtime.metrics.rejected_chunks
                    - runtime.reported_rejected_chunks
                )
                runtime.reported_rejected_chunks = runtime.metrics.rejected_chunks

                odd_deltas[source] = (
                    runtime.metrics.odd_bytes_discarded
                    - runtime.reported_odd_bytes
                )
                runtime.reported_odd_bytes = runtime.metrics.odd_bytes_discarded

            runtimes = dict(self._runtimes)

        if diagnostics is not None:
            for source in self._selected_sources:
                callback_count, callback_bytes = callback_deltas[source]
                diagnostics.record_callback_batch(callback_count, callback_bytes)
            for source in batches:
                if gap_deltas[source] > 0:
                    diagnostics.record_capture_error(
                        None,
                        error_code=f"{source}_input_overflow",
                    )
                if rejected_deltas[source] > 0:
                    diagnostics.record_capture_error(
                        None,
                        error_code=f"{source}_input_chunk_rejected",
                    )
                if odd_deltas[source] > 0:
                    diagnostics.record_capture_error(
                        None,
                        error_code=f"{source}_odd_pcm_bytes",
                    )

        updates: list[tuple[str, list[_TimedFrame], int, int]] = []
        for source, entries in batches.items():
            runtime = runtimes.get(source)
            if runtime is None:
                continue

            discontinuity_delta = 0
            discarded_partial = 0
            if gap_deltas[source] > 0:
                if runtime.partial:
                    discarded_partial += len(runtime.partial)
                    runtime.partial.clear()
                runtime.partial_start = None
                runtime.next_expected_start = None
                discontinuity_delta += gap_deltas[source]

            new_frames: list[_TimedFrame] = []
            for received_at, pcm in entries:
                frames, discontinuities, discarded = self._ingest_chunk(
                    runtime,
                    received_at,
                    pcm,
                )
                new_frames.extend(frames)
                discontinuity_delta += discontinuities
                discarded_partial += discarded

            if new_frames or discontinuity_delta or discarded_partial:
                updates.append(
                    (
                        source,
                        new_frames,
                        discontinuity_delta,
                        discarded_partial,
                    )
                )

        if not updates:
            return

        with self._condition:
            if generation != self._generation or self._closed:
                return
            for source, new_frames, discontinuities, discarded in updates:
                runtime = self._runtimes.get(source)
                if runtime is None:
                    continue
                runtime.frames.extend(new_frames)
                runtime.metrics.frames_in += len(new_frames)
                runtime.metrics.discontinuities += discontinuities
                runtime.metrics.discarded_partial_bytes += discarded
            self._condition.notify_all()

    def _poll_backends(self, generation: int, now: float) -> None:
        with self._condition:
            if generation != self._generation or self._closed:
                return
            targets: list[tuple[str, AudioCaptureBackend, str]] = []
            for source in self._selected_sources:
                runtime = self._runtimes.get(source)
                backend = self._session_backends.get(source)
                if runtime is None or backend is None:
                    continue
                if runtime.metrics.state in {"idle", "failed", "closed"}:
                    continue
                targets.append((source, backend, runtime.metrics.state))

        observed: list[tuple[str, bool]] = []
        for source, backend, _state in targets:
            try:
                check = getattr(backend, "is_active", None)
                active = bool(check()) if callable(check) else True
            except Exception:
                active = False
            observed.append((source, active))

        failure_codes: list[str] = []
        with self._condition:
            if generation != self._generation or self._closed:
                return
            for source, active in observed:
                runtime = self._runtimes.get(source)
                if runtime is None:
                    continue
                metrics = runtime.metrics
                if not active:
                    if metrics.state not in {"failed", "closed", "idle", "opening"}:
                        code = f"{source}_capture_inactive"
                        metrics.state = "failed"
                        metrics.error_code = code
                        metrics.last_error_monotonic = now
                        self._last_error_code = code
                        self._last_error_monotonic = now
                        failure_codes.append(code)
                    continue

                if metrics.state not in {"active", "stalled"}:
                    continue
                reference = (
                    metrics.last_callback_monotonic
                    if metrics.last_callback_monotonic is not None
                    else self._started_monotonic
                )
                if (
                    reference is not None
                    and now - reference > self._source_stall_seconds
                    and metrics.state != "stalled"
                ):
                    code = f"{source}_capture_stalled"
                    metrics.state = "stalled"
                    metrics.error_code = code
                    metrics.last_error_monotonic = now
                    self._last_error_code = code
                    self._last_error_monotonic = now
            diagnostics = self._diagnostics if failure_codes else None

        if diagnostics is not None:
            for code in failure_codes:
                diagnostics.record_capture_error(None, error_code=code)

    def _counterpart_can_arrive_locked(self, source: str, now: float) -> bool:
        runtime = self._runtimes.get(source)
        if runtime is None:
            return False
        metrics = runtime.metrics
        if metrics.state in {"failed", "closed", "idle", "stalled"}:
            return False
        if metrics.state == "opening":
            return (
                self._started_monotonic is None
                or now - self._started_monotonic <= self._source_stall_seconds
            )
        if metrics.state != "active":
            return False
        reference = (
            metrics.last_callback_monotonic
            if metrics.last_callback_monotonic is not None
            else self._started_monotonic
        )
        return (
            reference is None
            or now - reference <= self._source_stall_seconds
        )

    def _plan_output_locked(
        self,
        generation: int,
        now: float,
    ) -> tuple[_OutputPlan | None, float | None]:
        if generation != self._generation or self._closed:
            return None, None

        if len(self._selected_sources) == 1:
            source = self._selected_sources[0]
            runtime = self._runtimes.get(source)
            if runtime is None or not runtime.frames:
                return None, None
            frame = runtime.frames.popleft()
            if source == SOURCE_MICROPHONE:
                return _OutputPlan(
                    microphone_frame=frame,
                    single_source=SOURCE_MICROPHONE,
                ), None
            return _OutputPlan(
                system_frame=frame,
                single_source=SOURCE_SYSTEM,
            ), None

        microphone = self._runtimes[SOURCE_MICROPHONE]
        system = self._runtimes[SOURCE_SYSTEM]
        microphone_frame = microphone.frames[0] if microphone.frames else None
        system_frame = system.frames[0] if system.frames else None

        if microphone_frame is not None and system_frame is not None:
            skew = (
                microphone_frame.start_monotonic
                - system_frame.start_monotonic
            )
            if abs(skew) <= self._alignment_tolerance:
                microphone.frames.popleft()
                system.frames.popleft()
                return _OutputPlan(
                    microphone_frame=microphone_frame,
                    system_frame=system_frame,
                    skew_seconds=skew,
                ), None
            if skew < 0:
                microphone.frames.popleft()
                return _OutputPlan(
                    microphone_frame=microphone_frame,
                    single_source=SOURCE_MICROPHONE,
                ), None
            system.frames.popleft()
            return _OutputPlan(
                system_frame=system_frame,
                single_source=SOURCE_SYSTEM,
            ), None

        if microphone_frame is not None:
            can_wait = self._counterpart_can_arrive_locked(SOURCE_SYSTEM, now)
            deadline = microphone_frame.end_monotonic + self._alignment_grace
            if not can_wait or now >= deadline:
                microphone.frames.popleft()
                return _OutputPlan(
                    microphone_frame=microphone_frame,
                    single_source=SOURCE_MICROPHONE,
                ), None
            return None, max(0.0, deadline - now)

        if system_frame is not None:
            can_wait = self._counterpart_can_arrive_locked(SOURCE_MICROPHONE, now)
            deadline = system_frame.end_monotonic + self._alignment_grace
            if not can_wait or now >= deadline:
                system.frames.popleft()
                return _OutputPlan(
                    system_frame=system_frame,
                    single_source=SOURCE_SYSTEM,
                ), None
            return None, max(0.0, deadline - now)

        return None, None

    def _mix_pcm(self, microphone_pcm: bytes, system_pcm: bytes) -> bytes:
        if len(microphone_pcm) != len(system_pcm):
            raise ValueError("aligned PCM frames must have equal byte length")

        microphone_rms = calc_rms(microphone_pcm)
        system_rms = calc_rms(system_pcm)
        if microphone_rms <= self._silence_rms and system_rms <= self._silence_rms:
            return bytes(len(microphone_pcm))
        if microphone_rms <= self._silence_rms:
            return bytes(system_pcm)
        if system_rms <= self._silence_rms:
            return bytes(microphone_pcm)

        microphone_gain = self._microphone_weight * self._mix_gain
        system_gain = self._system_weight * self._mix_gain

        microphone_samples = array.array("h")
        microphone_samples.frombytes(microphone_pcm)
        system_samples = array.array("h")
        system_samples.frombytes(system_pcm)
        if sys.byteorder != "little":
            microphone_samples.byteswap()
            system_samples.byteswap()

        mixed = array.array("h", [0]) * len(microphone_samples)
        for index in range(len(microphone_samples)):
            value = int(
                round(
                    microphone_samples[index] * microphone_gain
                    + system_samples[index] * system_gain
                )
            )
            if value > 32767:
                value = 32767
            elif value < -32768:
                value = -32768
            mixed[index] = value

        if sys.byteorder != "little":
            mixed.byteswap()
        return mixed.tobytes()

    def _compose_output(
        self,
        plan: _OutputPlan,
    ) -> tuple[bytes, str, float | None]:
        if plan.microphone_frame is not None and plan.system_frame is not None:
            return (
                self._mix_pcm(
                    plan.microphone_frame.pcm,
                    plan.system_frame.pcm,
                ),
                "mixed",
                plan.skew_seconds,
            )
        if plan.microphone_frame is not None:
            return plan.microphone_frame.pcm, SOURCE_MICROPHONE, None
        if plan.system_frame is not None:
            return plan.system_frame.pcm, SOURCE_SYSTEM, None
        raise ValueError("output plan contains no PCM frame")

    def _deliver_output(
        self,
        generation: int,
        pcm: bytes,
        kind: str,
        skew_seconds: float | None,
    ) -> None:
        with self._condition:
            if generation != self._generation or self._closed:
                return
            self._frames_output += 1
            if kind == "mixed":
                self._frames_mixed += 1
                skew_ms = abs(float(skew_seconds or 0.0)) * 1000.0
                self._last_mix_skew_ms = skew_ms
                if (
                    self._max_mix_skew_ms is None
                    or skew_ms > self._max_mix_skew_ms
                ):
                    self._max_mix_skew_ms = skew_ms
            elif kind == SOURCE_MICROPHONE:
                self._frames_single_microphone += 1
            else:
                self._frames_single_system += 1

            callback = self._callback
            diagnostics: AudioFlowDiagnostics | None = None
            if callback is None:
                if len(self._output_queue) >= self._max_output_frames:
                    self._output_queue.popleft()
                    self._output_overflows += 1
                    self._last_error_code = "output_queue_overflow"
                    self._last_error_monotonic = self._now()
                    diagnostics = self._diagnostics
                self._output_queue.append(pcm)
                self._condition.notify_all()

        if callback is None:
            if diagnostics is not None:
                diagnostics.record_capture_error(
                    None,
                    error_code="output_queue_overflow",
                )
            return

        try:
            callback(pcm)
        except Exception as error:
            with self._condition:
                if generation == self._generation:
                    self._output_callback_errors += 1
                    self._last_error_code = "callback_handler_error"
                    self._last_error_monotonic = self._now()
                    diagnostics = self._diagnostics
                else:
                    diagnostics = None
            if diagnostics is not None:
                diagnostics.record_capture_error(
                    error,
                    error_code="callback_handler_error",
                )

    def _worker_loop(self, generation: int) -> None:
        try:
            while True:
                with self._condition:
                    if generation != self._generation or self._closed:
                        return
                    now = self._now()

                if now - self._last_health_poll >= self._health_poll_seconds:
                    self._poll_backends(generation, now)
                    with self._condition:
                        if generation != self._generation or self._closed:
                            return
                        self._last_health_poll = now

                self._drain_inputs(generation)

                with self._condition:
                    if generation != self._generation or self._closed:
                        return
                    now = self._now()
                    plan, wait_hint = self._plan_output_locked(generation, now)
                    if plan is None:
                        poll_wait = self._health_poll_seconds - max(
                            0.0,
                            now - self._last_health_poll,
                        )
                        poll_wait = max(0.001, poll_wait)
                        timeout = (
                            poll_wait
                            if wait_hint is None
                            else min(wait_hint, poll_wait)
                        )
                        timeout = max(0.001, min(timeout, 0.05))
                        self._condition.wait(timeout=timeout)
                        continue

                pcm, kind, skew_seconds = self._compose_output(plan)
                self._deliver_output(generation, pcm, kind, skew_seconds)
        except Exception as error:
            with self._condition:
                if generation != self._generation:
                    return
                self._last_error_code = "mixer_worker_error"
                self._last_error_monotonic = self._now()
                for runtime in self._runtimes.values():
                    if runtime.metrics.state not in {"failed", "closed"}:
                        runtime.metrics.state = "failed"
                        runtime.metrics.error_code = "mixer_worker_error"
                        runtime.metrics.last_error_monotonic = self._last_error_monotonic
                diagnostics = self._diagnostics
                self._condition.notify_all()
            if diagnostics is not None:
                diagnostics.record_capture_error(
                    error,
                    error_code="mixer_worker_error",
                )

    def _open_source(
        self,
        source: str,
        generation: int,
        samplerate: int,
        blocksize: int,
        device: int | None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[AudioCaptureBackend | None, Exception | None]:
        backend: AudioCaptureBackend | None = None
        try:
            if cancel_event is not None and cancel_event.is_set():
                raise AudioDeviceError(
                    "audio_source_open_timeout",
                    f"{source} 音频源启动超时",
                )
            backend = self._backend_for(source)
            with self._condition:
                if generation != self._generation or self._closed:
                    raise AudioDeviceError(
                        "audio_stream_closed",
                        "音频采集在启动过程中被关闭",
                    )
                self._session_backends[source] = backend

            target_device = device
            if source == SOURCE_SYSTEM and target_device is None:
                loopbacks = self._loopback_devices(backend.list_input_devices())
                if cancel_event is not None and cancel_event.is_set():
                    raise AudioDeviceError(
                        "audio_source_open_timeout",
                        f"{source} 音频源启动超时",
                    )
                if not loopbacks:
                    raise AudioDeviceError(
                        "loopback_missing",
                        "未找到 Windows 系统回环音频设备",
                        "确认电脑存在可用的播放设备后重试。",
                    )
                target_device = loopbacks[0].index

            def on_audio(data: bytes) -> None:
                self._on_source_audio(source, data, generation)

            backend.open_stream(
                samplerate=samplerate,
                blocksize=blocksize,
                channels=1,
                device=target_device,
                callback=on_audio,
            )
            with self._condition:
                cancelled = cancel_event is not None and cancel_event.is_set()
                stale = generation != self._generation or self._closed
            if cancelled:
                try:
                    backend.close()
                except Exception:
                    pass
                raise AudioDeviceError(
                    "audio_source_open_timeout",
                    f"{source} 音频源启动超时",
                )
            if stale:
                try:
                    backend.close()
                except Exception:
                    pass
                raise AudioDeviceError(
                    "audio_stream_closed",
                    "音频采集在启动过程中被关闭",
                )
            return backend, None
        except Exception as error:
            if backend is not None:
                try:
                    backend.close()
                except Exception:
                    pass
                with self._condition:
                    if self._session_backends.get(source) is backend:
                        self._session_backends.pop(source, None)
            return backend, error

    def _run_open_worker(
        self,
        source: str,
        generation: int,
        samplerate: int,
        blocksize: int,
        device: int | None,
        cancel_event: threading.Event,
        results: dict[str, tuple[AudioCaptureBackend | None, Exception | None]],
        lock: threading.Lock,
    ) -> None:
        try:
            result = self._open_source(
                source,
                generation,
                samplerate,
                blocksize,
                device,
                cancel_event,
            )
            with lock:
                results[source] = result
        finally:
            with self._condition:
                self._open_cancel_events.pop((generation, source), None)
                current_thread = threading.current_thread()
                self._open_threads = [
                    thread for thread in self._open_threads if thread is not current_thread
                ]

    def open_stream(
        self,
        samplerate: int = SAMPLE_RATE,
        blocksize: int = CHUNK_SAMPLES,
        channels: int = 1,
        device: int | None = None,
        callback: AudioDataCallback | None = None,
        *,
        microphone_device: int | None = None,
        system_device: int | None = None,
    ) -> None:
        with self._open_lock:
            self._open_stream_impl(
                samplerate=samplerate,
                blocksize=blocksize,
                channels=channels,
                device=device,
                callback=callback,
                microphone_device=microphone_device,
                system_device=system_device,
            )

    def _open_stream_impl(
        self,
        samplerate: int,
        blocksize: int,
        channels: int,
        device: int | None,
        callback: AudioDataCallback | None,
        *,
        microphone_device: int | None,
        system_device: int | None,
    ) -> None:
        self.close()

        if int(channels) != 1:
            raise ValueError("dual-source capture supports mono PCM16 only")
        samplerate = int(samplerate)
        blocksize = int(blocksize)
        if samplerate <= 0:
            raise ValueError("samplerate must be positive")
        if blocksize <= 0:
            raise ValueError("blocksize must be positive")
        if not callable(callback) and callback is not None:
            raise TypeError("callback must be callable or None")

        if microphone_device is not None:
            selected_microphone_device = microphone_device
        elif device is not None and self._mode is AudioSourceMode.MICROPHONE:
            selected_microphone_device = device
        else:
            selected_microphone_device = self._microphone_device

        if system_device is not None:
            selected_system_device = system_device
        elif device is not None and self._mode is not AudioSourceMode.MICROPHONE:
            selected_system_device = device
        else:
            selected_system_device = self._system_device

        selected_devices = {
            SOURCE_MICROPHONE: selected_microphone_device,
            SOURCE_SYSTEM: selected_system_device,
        }

        with self._condition:
            self._generation += 1
            generation = self._generation
            self._closed = False
            self._has_opened = True
            self._callback = callback
            self._samplerate = samplerate
            self._blocksize = blocksize
            self._frame_bytes = blocksize * 2
            self._effective_max_callback_bytes = max(
                self._max_callback_bytes,
                self._frame_bytes,
            )
            self._frame_duration = blocksize / samplerate
            self._alignment_tolerance = (
                self._frame_duration * 1.25
                if self._configured_alignment_tolerance is None
                else self._configured_alignment_tolerance
            )
            self._alignment_grace = (
                self._frame_duration * 1.5
                if self._configured_alignment_grace is None
                else self._configured_alignment_grace
            )
            self._discontinuity_gap = (
                max(0.15, self._frame_duration * 3.0)
                if self._configured_discontinuity_gap is None
                else self._configured_discontinuity_gap
            )
            self._jitter_tolerance = max(0.015, self._frame_duration * 0.35)

            self._runtimes = {
                source: _SourceRuntime(source=source)
                for source in self._selected_sources
            }
            for runtime in self._runtimes.values():
                runtime.metrics.state = "opening"

            self._session_backends = {}
            self._output_queue = deque()
            self._read_buffer = bytearray()
            self._started_monotonic = self._now()
            self._last_health_poll = self._started_monotonic
            self._frames_mixed = 0
            self._frames_single_microphone = 0
            self._frames_single_system = 0
            self._frames_output = 0
            self._output_overflows = 0
            self._output_callback_errors = 0
            self._last_error_code = None
            self._last_error_monotonic = None
            self._last_mix_skew_ms = None
            self._max_mix_skew_ms = None

            worker = threading.Thread(
                target=self._worker_loop,
                args=(generation,),
                name="dual-audio-mixer",
                daemon=True,
            )
            self._worker = worker
            worker.start()

        results: dict[
            str,
            tuple[AudioCaptureBackend | None, Exception | None],
        ] = {}
        if len(self._selected_sources) == 1:
            source = self._selected_sources[0]
            results[source] = self._open_source(
                source,
                generation,
                samplerate,
                blocksize,
                selected_devices[source],
            )
            open_threads: list[threading.Thread] = []
        else:
            result_lock = threading.Lock()
            open_threads = []
            cancel_events: dict[str, threading.Event] = {}
            for source in self._selected_sources:
                cancel_event = threading.Event()
                cancel_events[source] = cancel_event
                thread = threading.Thread(
                    target=self._run_open_worker,
                    args=(
                        source,
                        generation,
                        samplerate,
                        blocksize,
                        selected_devices[source],
                        cancel_event,
                        results,
                        result_lock,
                    ),
                    name=f"dual-audio-open-{source}",
                    daemon=True,
                )
                open_threads.append(thread)
            with self._condition:
                if generation == self._generation:
                    self._open_threads.extend(open_threads)
                    self._open_cancel_events.update(
                        ((generation, source), cancel_event)
                        for source, cancel_event in cancel_events.items()
                    )
            for thread in open_threads:
                thread.start()
            deadline = time.monotonic() + self._source_open_timeout_seconds
            for thread in open_threads:
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
            for source, thread in zip(
                self._selected_sources,
                open_threads,
                strict=False,
            ):
                if not thread.is_alive():
                    continue
                cancel_events[source].set()
                with result_lock:
                    results[source] = (
                        None,
                        AudioDeviceError(
                            "audio_source_open_timeout",
                            f"{source} 音频源启动超时",
                            "此音频源未及时响应，已继续使用其他可用音频源。",
                        ),
                    )

        opened_at = self._now()
        failures: dict[str, Exception] = {}
        stale = False
        with self._condition:
            stale = generation != self._generation or self._closed
            if not stale:
                for source in self._selected_sources:
                    result = results.get(source)
                    if result is None:
                        error: Exception = AudioDeviceError(
                            "audio_source_not_started",
                            "音频源未完成启动",
                        )
                    else:
                        _backend, error = result
                    runtime = self._runtimes[source]
                    if error is None:
                        runtime.metrics.state = "active"
                    else:
                        failures[source] = error
                        code = _error_code(error, f"{source}_audio_open_failed")
                        runtime.metrics.state = "failed"
                        runtime.metrics.error_code = code
                        runtime.metrics.last_error_monotonic = opened_at
                        self._last_error_code = code
                        self._last_error_monotonic = opened_at
                diagnostics = self._diagnostics
            else:
                diagnostics = None

        if stale:
            raise AudioDeviceError(
                "audio_stream_closed",
                "音频采集在启动过程中被关闭",
            )

        if diagnostics is not None:
            for error in failures.values():
                diagnostics.record_capture_error(
                    error,
                    error_code=_error_code(error, "audio_source_open_failed"),
                )

        if failures and len(failures) == len(self._selected_sources):
            if len(self._selected_sources) == 1:
                source = self._selected_sources[0]
                error = failures[source]
                self.close()
                if isinstance(error, AudioDeviceError):
                    raise error
                raise AudioDeviceError(
                    "dual_audio_open_failed",
                    "音频设备启动失败",
                    "检查设备权限和系统音频服务后重试。",
                ) from error

            codes = ", ".join(
                f"{source}:{_error_code(failures[source], 'open_failed')}"
                for source in self._selected_sources
                if source in failures
            )
            self.close()
            raise AudioDeviceError(
                "dual_audio_open_failed",
                f"麦克风和系统声音均启动失败（{codes}）",
                "检查麦克风权限和 Windows 输出播放设备后重试。",
            ) from failures[self._selected_sources[0]]

    def read(self, frames: int) -> bytes:
        frame_count = int(frames)
        if frame_count <= 0:
            raise ValueError("frames must be positive")
        required_bytes = frame_count * 2

        with self._condition:
            if not self._has_opened:
                raise AudioDeviceError(
                    "audio_stream_not_open",
                    "音频流尚未打开",
                    "先调用 open_stream()，再读取 PCM 数据。",
                )
            if self._closed:
                raise AudioDeviceError(
                    "audio_stream_closed",
                    "音频流已关闭",
                    "重新调用 open_stream() 后再读取。",
                )

            deadline = time.monotonic() + self._read_timeout_seconds
            while True:
                while self._output_queue and len(self._read_buffer) < required_bytes:
                    self._read_buffer.extend(self._output_queue.popleft())
                if len(self._read_buffer) >= required_bytes:
                    data = bytes(self._read_buffer[:required_bytes])
                    del self._read_buffer[:required_bytes]
                    return data
                if self._closed:
                    raise AudioDeviceError("audio_stream_closed", "音频流已关闭")
                if self._worker is None or not self._worker.is_alive():
                    raise AudioDeviceError(
                        "audio_stream_closed",
                        "音频混音线程已停止",
                    )
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AudioDeviceError(
                        "audio_stream_timeout",
                        "等待音频数据超时",
                        "检查采集设备是否仍在输出数据。",
                    )
                self._condition.wait(timeout=min(remaining, 0.05))

    def close(self) -> None:
        with self._condition:
            generation = self._generation
            self._generation += 1
            self._closed = True
            self._callback = None
            open_threads = list(self._open_threads)
            self._open_threads.clear()
            cancel_events = list(self._open_cancel_events.values())
            self._open_cancel_events.clear()
            backends = list(self._session_backends.values())
            self._session_backends.clear()
            worker = self._worker
            self._output_queue.clear()
            self._read_buffer.clear()
            for runtime in self._runtimes.values():
                if runtime.metrics.state in {"opening", "active", "stalled"}:
                    runtime.metrics.state = "closed"
            self._condition.notify_all()

        for cancel_event in cancel_events:
            cancel_event.set()

        del generation
        current_thread = threading.current_thread()
        seen_backends: set[int] = set()
        for backend in backends:
            if id(backend) in seen_backends:
                continue
            seen_backends.add(id(backend))
            try:
                backend.close()
            except Exception:
                pass

        for thread in open_threads:
            if thread is not current_thread and thread.is_alive():
                thread.join(timeout=1.0)

        if (
            worker is not None
            and worker is not current_thread
            and worker.is_alive()
        ):
            worker.join(timeout=self._close_timeout_seconds)

        with self._condition:
            if self._worker is worker:
                self._worker = None
            self._condition.notify_all()

    def is_active(self) -> bool:
        with self._condition:
            if self._closed or self._worker is None:
                return False
            if not self._worker.is_alive():
                return False
            return any(
                runtime.metrics.state in {"opening", "active", "stalled"}
                for runtime in self._runtimes.values()
            )

    def _source_snapshot_locked(
        self,
        source: str,
    ) -> dict[str, Any]:
        runtime = self._runtimes.get(source)
        if runtime is None:
            return {
                "state": "idle",
                "error_code": None,
                "callbacks": 0,
                "callback_bytes": 0,
                "enqueued_chunks": 0,
                "rejected_chunks": 0,
                "input_overflows": 0,
                "dropped_input_chunks": 0,
                "dropped_input_bytes": 0,
                "odd_bytes_discarded": 0,
                "discarded_partial_bytes": 0,
                "frames_in": 0,
                "discontinuities": 0,
                "last_callback_monotonic": None,
                "last_error_monotonic": None,
                "raw_queue_depth": 0,
                "frame_queue_depth": 0,
                "queue_depth": 0,
                "partial_bytes": 0,
            }

        metrics = runtime.metrics
        raw_depth = len(runtime.raw)
        frame_depth = len(runtime.frames)
        return {
            "state": metrics.state,
            "error_code": metrics.error_code,
            "callbacks": metrics.callbacks,
            "callback_bytes": metrics.callback_bytes,
            "enqueued_chunks": metrics.enqueued_chunks,
            "rejected_chunks": metrics.rejected_chunks,
            "input_overflows": metrics.input_overflows,
            "dropped_input_chunks": metrics.dropped_input_chunks,
            "dropped_input_bytes": metrics.dropped_input_bytes,
            "odd_bytes_discarded": metrics.odd_bytes_discarded,
            "discarded_partial_bytes": metrics.discarded_partial_bytes,
            "frames_in": metrics.frames_in,
            "discontinuities": metrics.discontinuities,
            "last_callback_monotonic": metrics.last_callback_monotonic,
            "last_error_monotonic": metrics.last_error_monotonic,
            "raw_queue_depth": raw_depth,
            "frame_queue_depth": frame_depth,
            "queue_depth": raw_depth + frame_depth,
            "partial_bytes": len(runtime.partial),
        }

    def diagnostics_snapshot(self) -> dict[str, Any]:
        """Return a privacy-safe, bounded snapshot of dual-capture health."""

        with self._condition:
            sources = {
                source: self._source_snapshot_locked(source)
                for source in self._selected_sources
            }
            active_sources = [
                source
                for source, snapshot in sources.items()
                if snapshot["state"] == "active"
            ]
            usable_sources = [
                source
                for source, snapshot in sources.items()
                if snapshot["state"] in {"opening", "active", "stalled"}
            ]
            failed_sources = [
                source
                for source, snapshot in sources.items()
                if snapshot["state"] == "failed"
            ]
            stalled_sources = [
                source
                for source, snapshot in sources.items()
                if snapshot["state"] == "stalled"
            ]

            if self._closed:
                overall_state = "closed"
            elif not usable_sources:
                overall_state = "failed"
            elif failed_sources or stalled_sources:
                overall_state = "degraded"
            elif active_sources:
                overall_state = "running"
            else:
                overall_state = "starting"

            input_overflows = sum(
                int(snapshot["input_overflows"]) for snapshot in sources.values()
            )
            dropped_input_chunks = sum(
                int(snapshot["dropped_input_chunks"])
                for snapshot in sources.values()
            )
            dropped_input_bytes = sum(
                int(snapshot["dropped_input_bytes"])
                for snapshot in sources.values()
            )
            rejected_chunks = sum(
                int(snapshot["rejected_chunks"]) for snapshot in sources.values()
            )

            return {
                "backend": self.name,
                "mode": self._mode.value,
                "state": overall_state,
                "closed": self._closed,
                "samplerate": self._samplerate,
                "blocksize": self._blocksize,
                "channels": 1,
                "alignment_tolerance_ms": self._alignment_tolerance * 1000.0,
                "alignment_grace_ms": self._alignment_grace * 1000.0,
                "alignment_limitation": "callback_receipt_time_without_hardware_timestamps",
                "active_sources": active_sources,
                "usable_sources": usable_sources,
                "failed_sources": failed_sources,
                "stalled_sources": stalled_sources,
                "sources": sources,
                "frames_mixed": self._frames_mixed,
                "frames_single_microphone": self._frames_single_microphone,
                "frames_single_system": self._frames_single_system,
                "frames_output": self._frames_output,
                "last_mix_skew_ms": self._last_mix_skew_ms,
                "max_mix_skew_ms": self._max_mix_skew_ms,
                "input_overflows": input_overflows,
                "dropped_input_chunks": dropped_input_chunks,
                "dropped_input_bytes": dropped_input_bytes,
                "rejected_chunks": rejected_chunks,
                "output_queue_depth": len(self._output_queue),
                "output_overflows": self._output_overflows,
                "output_callback_errors": self._output_callback_errors,
                "overload_drops": dropped_input_chunks + self._output_overflows,
                "last_error_code": self._last_error_code,
                "last_error_monotonic": self._last_error_monotonic,
                "started_monotonic": self._started_monotonic,
            }

