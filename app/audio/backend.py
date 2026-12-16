"""Lazy, structured audio capture backends for the V2 Mac pipeline."""

from __future__ import annotations

import array
import importlib
import os
import queue
import sys
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable

from app.audio.pipeline import (
    AudioFlowDiagnostics,
    CHUNK_SAMPLES,
    SAMPLE_RATE,
    _audioop,
    downmix_to_mono,
)

AudioDataCallback = Callable[[bytes], None]

LOOPBACK_KEYWORDS = (
    "blackhole",
    "loopback",
    "soundflower",
    "stereo mix",
    "立体声混音",
    "virtual",
    "wave out",
    "what u hear",
)

MAC_PRIVACY_HINT = (
    "打开“系统设置 > 隐私与安全性 > 麦克风”，允许启动器访问麦克风后重试。"
)


@dataclass(frozen=True, slots=True)
class AudioDeviceInfo:
    """Normalized description of an input-capable audio device."""

    index: int
    name: str
    max_input_channels: int
    default_samplerate: float
    is_loopback: bool = False


class AudioDeviceError(RuntimeError):
    """Structured audio failure that callers can surface without crashing."""

    def __init__(self, code: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def __str__(self) -> str:
        if not self.hint:
            return f"{self.code}: {self.message}"
        return f"{self.code}: {self.message} ({self.hint})"

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message, "hint": self.hint}


def is_loopback_device_name(name: str) -> bool:
    """Return whether a device name matches known virtual loopback devices."""

    if not name:
        return False
    normalized = name.casefold()
    return any(keyword in normalized for keyword in LOOPBACK_KEYWORDS)


def _wrap_backend_error(
    backend_name: str,
    error: BaseException,
    *,
    device: int | None = None,
) -> AudioDeviceError:
    if isinstance(error, AudioDeviceError):
        return error

    raw_message = str(error).strip() or error.__class__.__name__
    normalized = raw_message.casefold()
    if isinstance(error, (ImportError, ModuleNotFoundError)):
        missing_module = getattr(error, "name", backend_name)
        code = f"{backend_name}_unavailable"
        message = f"{backend_name} 音频后端不可用（缺少 {missing_module}）"
        hint = "执行 uv sync --frozen 安装锁定依赖后重试。"
    elif any(token in normalized for token in ("permission", "denied", "not allowed")):
        code = "audio_permission_denied" if sys.platform == "win32" else "mic_permission_denied"
        message = "Windows 阻止了音频设备访问" if sys.platform == "win32" else "macOS 拒绝了麦克风访问"
        hint = (
            "检查 Windows 设置中的麦克风隐私权限，并允许桌面应用访问音频设备。"
            if sys.platform == "win32"
            else MAC_PRIVACY_HINT
        )
    elif device is not None and any(
        token in normalized for token in ("invalid", "device", "sample rate", "channel")
    ):
        code = "invalid_audio_device"
        message = f"无法打开音频设备 {device}: {raw_message}"
        hint = (
            "检查该设备仍然可用，并确认其默认采样率受支持。"
            if sys.platform == "win32"
            else MAC_PRIVACY_HINT
        )
    else:
        code = "audio_stream_error"
        message = f"{backend_name} 音频流失败: {raw_message}"
        hint = (
            "检查 Windows 音频输出设备和应用权限后重试。"
            if sys.platform == "win32"
            else MAC_PRIVACY_HINT
        )
    return AudioDeviceError(code, message, hint)


def _safe_status_flag(status: Any, name: str) -> bool:
    try:
        return bool(getattr(status, name, False))
    except Exception:
        return False


def _sounddevice_callback_status(status: Any) -> tuple[bool, bool]:
    """Decode sounddevice callback flags without formatting raw status text."""

    overflow = _safe_status_flag(status, "input_overflow")
    status_event = overflow or any(
        _safe_status_flag(status, name)
        for name in (
            "input_underflow",
            "output_underflow",
            "output_overflow",
            "priming_output",
        )
    )
    return status_event, overflow


def _pyaudio_callback_status(module: Any, status_flags: Any) -> tuple[bool, bool]:
    """Decode PyAudio callback flags without retaining or logging raw status."""

    try:
        value = 0 if status_flags is None else int(status_flags)
    except Exception:
        return False, False
    if value == 0:
        return False, False
    try:
        overflow_mask = int(getattr(module, "paInputOverflow", 2))
    except Exception:
        overflow_mask = 2
    return True, bool(value & overflow_mask)


class AudioCaptureBackend(ABC):
    """Common capture interface used by later Sidecar/session layers."""

    name: str

    def attach_diagnostics(
        self,
        diagnostics: AudioFlowDiagnostics | None,
    ) -> None:
        """Attach a bounded counter sink without changing capture semantics."""

        self._diagnostics = diagnostics

    @abstractmethod
    def list_input_devices(self) -> list[AudioDeviceInfo]:
        """Return all input-capable devices without opening a stream."""

    @abstractmethod
    def open_stream(
        self,
        samplerate: int = SAMPLE_RATE,
        blocksize: int = CHUNK_SAMPLES,
        channels: int = 1,
        device: int | None = None,
        callback: AudioDataCallback | None = None,
    ) -> None:
        """Open an explicitly requested stream; never called during import."""

    @abstractmethod
    def read(self, frames: int) -> bytes:
        """Read PCM frames from a blocking stream."""

    @abstractmethod
    def close(self) -> None:
        """Close the stream and release the physical device."""

    @abstractmethod
    def is_active(self) -> bool:
        """Return whether the underlying stream is currently active."""


class SoundDeviceBackend(AudioCaptureBackend):
    """Preferred zero-compile backend backed by bundled PortAudio wheels."""

    name = "sounddevice"
    OPEN_TIMEOUT_SECONDS = 5.0

    def __init__(self) -> None:
        self._module: Any | None = None
        self._stream: Any | None = None
        self._open_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._open_epoch = 0
        self._open_cancel: threading.Event | None = None
        self._open_thread: threading.Thread | None = None
        self.last_overflowed = False
        self._diagnostics: AudioFlowDiagnostics | None = None

    def _load_module(self) -> Any:
        if self._module is None:
            try:
                self._module = importlib.import_module("sounddevice")
            except (ImportError, OSError) as error:
                raise _wrap_backend_error(self.name, error) from error
        return self._module

    def is_available(self) -> bool:
        try:
            self._load_module()
        except AudioDeviceError:
            return False
        return True

    def list_input_devices(self) -> list[AudioDeviceInfo]:
        module = self._load_module()
        try:
            raw_devices = module.query_devices()
            try:
                host_apis = list(module.query_hostapis())
            except Exception:
                host_apis = []
            name_counts: dict[str, int] = {}
            for raw_device in raw_devices:
                if int(raw_device.get("max_input_channels", 0)) > 0:
                    raw_name = str(raw_device.get("name", ""))
                    name_counts[raw_name] = name_counts.get(raw_name, 0) + 1
            devices: list[AudioDeviceInfo] = []
            for index, raw_device in enumerate(raw_devices):
                channels = int(raw_device.get("max_input_channels", 0))
                if channels <= 0:
                    continue
                raw_name = str(raw_device.get("name", f"Input {index}"))
                name = raw_name
                host_index = raw_device.get("hostapi")
                if (
                    name_counts.get(raw_name, 0) > 1
                    and isinstance(host_index, int)
                    and 0 <= host_index < len(host_apis)
                ):
                    name = f"{raw_name} · {host_apis[host_index].get('name', 'audio API')}"
                devices.append(
                    AudioDeviceInfo(
                        index=index,
                        name=name,
                        max_input_channels=channels,
                        default_samplerate=float(
                            raw_device.get("default_samplerate", SAMPLE_RATE)
                        ),
                        is_loopback=is_loopback_device_name(name),
                    )
                )
            return devices
        except AudioDeviceError:
            raise
        except Exception as error:
            raise _wrap_backend_error(self.name, error) from error

    def open_stream(
        self,
        samplerate: int = SAMPLE_RATE,
        blocksize: int = CHUNK_SAMPLES,
        channels: int = 1,
        device: int | None = None,
        callback: AudioDataCallback | None = None,
    ) -> None:
        module = self._load_module()
        self.close()
        samplerate = int(samplerate)
        blocksize = int(blocksize)
        if samplerate <= 0 or blocksize <= 0:
            raise ValueError("samplerate and blocksize must be positive")
        if int(channels) != 1:
            raise ValueError("sounddevice backend emits mono PCM16 only")
        if not callable(callback) and callback is not None:
            raise TypeError("callback must be callable or None")

        with self._state_lock:
            self._open_epoch += 1
            epoch = self._open_epoch
            cancel_event = threading.Event()
            self._open_cancel = cancel_event
        result: dict[str, Any] = {"stream": None, "error": None}
        completed = threading.Event()
        worker = threading.Thread(
            target=self._open_stream_worker,
            args=(module, epoch, cancel_event, samplerate, blocksize, device, callback, result, completed),
            name="sounddevice-input-open",
            daemon=True,
        )
        with self._state_lock:
            self._open_thread = worker
        worker.start()
        if not completed.wait(self.OPEN_TIMEOUT_SECONDS):
            cancel_event.set()
            raise AudioDeviceError(
                "audio_stream_timeout",
                "麦克风设备启动超时",
                "检查输入设备或驱动后重试。",
            )
        with self._state_lock:
            stale = epoch != self._open_epoch or cancel_event.is_set()
            if self._open_thread is worker:
                self._open_thread = None
                self._open_cancel = None
        stream = result.get("stream")
        if stale:
            if stream is not None:
                self._close_stream(stream)
            raise AudioDeviceError("audio_stream_closed", "麦克风启动期间已被关闭")
        if result.get("error") is not None:
            error = result["error"]
            if isinstance(error, AudioDeviceError):
                raise error
            raise _wrap_backend_error(self.name, error, device=device) from error
        if stream is None:
            raise AudioDeviceError("audio_device_open_failed", "没有可用的麦克风输入设备")
        with self._state_lock:
            if epoch != self._open_epoch or cancel_event.is_set():
                stale = True
            else:
                self._stream = stream
                stale = False
        if stale:
            self._close_stream(stream)
            raise AudioDeviceError("audio_stream_closed", "麦克风启动期间已被关闭")

    @staticmethod
    def _convert_input_pcm16(
        raw_pcm: bytes,
        channels: int,
        source_rate: int,
        target_rate: int,
        resample_state: list[Any] | None = None,
    ) -> bytes:
        mono = downmix_to_mono(raw_pcm, channels)
        if source_rate == target_rate or not mono:
            return mono
        if _audioop is not None:
            try:
                converted, _state = _audioop.ratecv(
                    mono,
                    2,
                    1,
                    int(source_rate),
                    int(target_rate),
                    resample_state[0] if resample_state else None,
                )
                if resample_state is not None:
                    resample_state[0] = _state
                return converted
            except Exception:
                pass
        source = array.array("h")
        source.frombytes(mono[: len(mono) - len(mono) % 2])
        if sys.byteorder != "little":
            source.byteswap()
        target_count = max(1, round(len(source) * target_rate / source_rate))
        output = array.array("h")
        for index in range(target_count):
            position = index * source_rate / target_rate
            left = min(int(position), len(source) - 1)
            right = min(left + 1, len(source) - 1)
            fraction = position - left
            sample = round(source[left] * (1.0 - fraction) + source[right] * fraction)
            output.append(max(-32768, min(32767, sample)))
        if sys.byteorder != "little":
            output.byteswap()
        return output.tobytes()

    @staticmethod
    def _device_candidates(module: Any, requested_device: int | None) -> list[dict[str, Any]]:
        try:
            raw_devices = list(module.query_devices())
        except Exception as error:
            raise _wrap_backend_error("sounddevice", error, device=requested_device) from error
        if requested_device is not None:
            if requested_device < 0 or requested_device >= len(raw_devices):
                raise AudioDeviceError("invalid_audio_device", f"无效的音频设备 {requested_device}")
            raw_devices = [(requested_device, raw_devices[requested_device])]
        else:
            raw_devices = list(enumerate(raw_devices))
        try:
            host_apis = list(module.query_hostapis())
        except Exception:
            host_apis = []
        try:
            default_device = module.default.device[0]
        except Exception:
            default_device = None

        virtual_words = (
            "virtual",
            "remote",
            "远程",
            "虚拟",
            "uu",
            "steam",
            "cable",
            "loopback",
            "stereo mix",
            "立体声混音",
            "sound mapper",
            "声音映射器",
            "主声音捕获",
        )
        host_priority = {"wdm-ks": 0, "wasapi": 1, "directsound": 2, "mme": 3}
        candidates: list[dict[str, Any]] = []
        for index, raw_device in raw_devices:
            channels = int(raw_device.get("max_input_channels", 0))
            if channels <= 0:
                continue
            name = str(raw_device.get("name", f"Input {index}"))
            host_index = raw_device.get("hostapi")
            host_name = ""
            if isinstance(host_index, int) and 0 <= host_index < len(host_apis):
                host_name = str(host_apis[host_index].get("name", "")).casefold()
            normalized_name = name.casefold()
            host_rank = next(
                (rank for api, rank in host_priority.items() if api in host_name),
                4,
            )
            candidates.append({
                "index": int(index),
                "name": name,
                "channels": min(channels, 2),
                "samplerate": int(round(float(raw_device.get("default_samplerate", SAMPLE_RATE)))),
                "virtual": any(word in normalized_name for word in virtual_words),
                "name_rank": 0
                if any(
                    token in normalized_name
                    for token in ("amd", "amda", "array", "阵列", "microphone array")
                )
                else 1,
                "host_rank": host_rank,
                "is_default": int(index == default_device),
            })
        if requested_device is not None:
            return candidates
        candidates.sort(
            key=lambda item: (
                item["virtual"],
                item["name_rank"],
                item["host_rank"],
                -item["is_default"],
                item["index"],
            )
        )
        return candidates

    def _open_stream_worker(
        self,
        module: Any,
        epoch: int,
        cancel_event: threading.Event,
        samplerate: int,
        blocksize: int,
        requested_device: int | None,
        callback: AudioDataCallback | None,
        result: dict[str, Any],
        completed: threading.Event,
    ) -> None:
        last_error: Exception | None = None
        try:
            real_module = callable(getattr(module, "query_devices", None))
            if real_module:
                candidates = self._device_candidates(module, requested_device)
            else:
                # Minimal test doubles only provide RawInputStream.
                candidates = [
                    {
                        "index": requested_device,
                        "samplerate": samplerate,
                        "channels": 1,
                    }
                ]
            if not candidates:
                raise AudioDeviceError(
                    "audio_device_missing",
                    "没有可用的麦克风输入设备",
                    "连接麦克风或在声音设置中选择其他输入设备。",
                )
            for candidate in candidates:
                if cancel_event.is_set():
                    return
                source_rate = candidate["samplerate"] or SAMPLE_RATE
                channel_options = [1, 2] if candidate["channels"] >= 2 else [1]
                native_blocksize = max(0, round(blocksize * source_rate / samplerate))
                for input_channels in channel_options:
                    if cancel_event.is_set():
                        return
                    diagnostics = self._diagnostics
                    resample_state: list[Any] = [None]
                    first_callback = threading.Event()

                    def on_audio(
                        indata: Any,
                        _frames: int,
                        _time_info: Any,
                        status: Any,
                        *,
                        source_rate: int = source_rate,
                        input_channels: int = input_channels,
                        first_callback: threading.Event = first_callback,
                        resample_state: list[Any] = resample_state,
                        diagnostics: AudioFlowDiagnostics | None = diagnostics,
                    ) -> None:
                        first_callback.set()
                        status_event, overflow = _sounddevice_callback_status(status)
                        try:
                            data = self._convert_input_pcm16(
                                bytes(indata),
                                input_channels,
                                source_rate,
                                samplerate,
                                resample_state,
                            )
                        except Exception:
                            if diagnostics is not None:
                                diagnostics.record_callback(
                                    0,
                                    status_event=status_event,
                                    overflow=overflow,
                                    callback_failed=True,
                                    error_code="callback_buffer_error",
                                )
                            return
                        error_code: str | None = None
                        if callback is not None:
                            try:
                                callback(data)
                            except Exception:
                                error_code = "callback_handler_error"
                        if diagnostics is not None:
                            diagnostics.record_callback(
                                len(data),
                                status_event=status_event,
                                overflow=overflow,
                                callback_failed=error_code is not None,
                                error_code=error_code,
                            )

                    stream = None
                    try:
                        stream = module.RawInputStream(
                            samplerate=source_rate,
                            blocksize=native_blocksize,
                            channels=input_channels,
                            dtype="int16",
                            device=candidate["index"],
                            callback=on_audio if callback is not None else None,
                        )
                        stream.start()
                        if cancel_event.is_set() or epoch != self._open_epoch:
                            self._close_stream(stream)
                            return
                        if real_module and callback is not None:
                            active = bool(getattr(stream, "active", False))
                            if not active or not first_callback.wait(0.45):
                                raise AudioDeviceError(
                                    "audio_stream_inactive",
                                    "麦克风流没有产生音频回调",
                                    "请选择可用的实体麦克风后重试。",
                                )
                        result["stream"] = stream
                        completed.set()
                        return
                    except Exception as error:
                        last_error = error
                        if stream is not None:
                            self._close_stream(stream)
                        # Some WDM-KS devices require PortAudio's native buffer size.
                        if native_blocksize:
                            try:
                                stream = module.RawInputStream(
                                    samplerate=source_rate,
                                    blocksize=0,
                                    channels=input_channels,
                                    dtype="int16",
                                    device=candidate["index"],
                                    callback=on_audio if callback is not None else None,
                                )
                                stream.start()
                                if cancel_event.is_set() or epoch != self._open_epoch:
                                    self._close_stream(stream)
                                    return
                                if real_module and callback is not None:
                                    active = bool(getattr(stream, "active", False))
                                    if not active or not first_callback.wait(0.45):
                                        raise AudioDeviceError(
                                            "audio_stream_inactive",
                                            "麦克风流没有产生音频回调",
                                            "请选择可用的实体麦克风后重试。",
                                        )
                                result["stream"] = stream
                                completed.set()
                                return
                            except Exception as fallback_error:
                                last_error = fallback_error
                                if stream is not None:
                                    self._close_stream(stream)
        except Exception as error:
            last_error = error
        result["error"] = (
            last_error
            if isinstance(last_error, AudioDeviceError)
            else _wrap_backend_error(self.name, last_error or RuntimeError("open_failed"), device=requested_device)
        )
        completed.set()

    def read(self, frames: int) -> bytes:
        if self._stream is None:
            raise AudioDeviceError(
                "audio_stream_not_open",
                "音频流尚未打开",
                "先调用 open_stream()，再读取 PCM 数据。",
            )
        try:
            result = self._stream.read(frames)
            if isinstance(result, tuple):
                data, overflowed = result
                self.last_overflowed = bool(overflowed)
                return bytes(data)
            return bytes(result)
        except Exception as error:
            raise _wrap_backend_error(self.name, error) from error

    def close(self) -> None:
        with self._state_lock:
            self._open_epoch += 1
            cancel_event, self._open_cancel = self._open_cancel, None
            open_thread, self._open_thread = self._open_thread, None
            stream, self._stream = self._stream, None
        if cancel_event is not None:
            cancel_event.set()
        if stream is not None:
            self._close_stream(stream)
        if (
            open_thread is not None
            and open_thread is not threading.current_thread()
            and open_thread.is_alive()
        ):
            open_thread.join(timeout=1.0)

    @staticmethod
    def _close_stream(stream: Any) -> None:
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass

    def is_active(self) -> bool:
        with self._state_lock:
            stream = self._stream
        if stream is None:
            return False
        try:
            return bool(stream.active)
        except Exception:
            return False


def _soundcard_loopback_metadata(soundcard: Any) -> tuple[str, int]:
    speaker = soundcard.default_speaker()
    speaker_id = getattr(speaker, "id", None)
    if speaker is None or not speaker_id:
        raise RuntimeError("default_speaker_unavailable")
    microphone = soundcard.get_microphone(speaker_id, include_loopback=True)
    is_loopback = bool(getattr(microphone, "isloopback", False)) or is_loopback_device_name(
        str(getattr(microphone, "name", ""))
    )
    if not is_loopback:
        raise RuntimeError("default_speaker_loopback_unavailable")
    name = str(getattr(microphone, "name", getattr(speaker, "name", "Default system audio")))
    channels = min(max(1, int(getattr(microphone, "channels", 2) or 2)), 2)
    return name, channels


def _soundcard_worker_pcm16(samples: Any, source_rate: int, target_rate: int, channels: int) -> bytes:
    import numpy as np

    audio = np.asarray(samples, dtype=np.float32)
    if audio.ndim == 1:
        audio = audio.reshape(-1, channels) if channels > 1 else audio.reshape(-1, 1)
    if audio.shape[1] > 1:
        audio = audio.mean(axis=1)
    else:
        audio = audio[:, 0]
    if source_rate != target_rate and audio.size:
        target_length = max(1, round(audio.size * target_rate / source_rate))
        source_positions = np.arange(audio.size, dtype=np.float64)
        target_positions = np.arange(target_length, dtype=np.float64) * source_rate / target_rate
        audio = np.interp(target_positions, source_positions, audio).astype(np.float32)
    clipped = np.clip(audio, -1.0, 1.0)
    return (clipped * 32767.0).astype(np.int16).tobytes()


def _soundcard_discovery_worker(connection: Any, soundcard_module: Any = None) -> None:
    try:
        module = soundcard_module or importlib.import_module("soundcard")
        name, channels = _soundcard_loopback_metadata(module)
        connection.send({"state": "ready", "name": name, "channels": channels})
    except BaseException as error:
        try:
            connection.send({"state": "error", "detail": type(error).__name__})
        except (BrokenPipeError, EOFError, OSError):
            pass
    finally:
        try:
            connection.close()
        except OSError:
            pass


def _soundcard_capture_worker(
    audio_connection: Any,
    control_connection: Any,
    target_rate: int,
    target_blocksize: int,
    soundcard_module: Any = None,
) -> None:
    ready_sent = False
    try:
        module = soundcard_module or importlib.import_module("soundcard")
        name, channels = _soundcard_loopback_metadata(module)
        source_rate = 48_000
        source_blocksize = max(1, round(target_blocksize * source_rate / target_rate))
        microphone = module.get_microphone(
            module.default_speaker().id,
            include_loopback=True,
        )
        with microphone.recorder(
            samplerate=source_rate,
            channels=channels,
            blocksize=source_blocksize,
        ) as recorder:
            control_connection.send({
                "state": "ready",
                "name": name,
                "channels": channels,
                "samplerate": source_rate,
            })
            ready_sent = True
            while True:
                if control_connection.poll(0.005):
                    try:
                        command = control_connection.recv()
                    except (EOFError, OSError):
                        break
                    if command == "stop":
                        break
                samples = recorder.record(numframes=source_blocksize)
                audio_connection.send_bytes(
                    _soundcard_worker_pcm16(samples, source_rate, target_rate, channels)
                )
    except BaseException as error:
        try:
            control_connection.send({
                "state": "error",
                "code": "system_audio_worker_failed",
                "detail": type(error).__name__,
                "after_ready": ready_sent,
            })
        except (BrokenPipeError, EOFError, OSError):
            pass
    finally:
        for connection in (audio_connection, control_connection):
            try:
                connection.close()
            except OSError:
                pass


class SoundCardLoopbackBackend(AudioCaptureBackend):
    """Run the unstable Windows SoundCard/WASAPI stack in a child process."""

    name = "soundcard-worker"
    DISCOVERY_TIMEOUT_SECONDS = 4.0
    START_TIMEOUT_SECONDS = 4.0

    def __init__(self) -> None:
        self._process_context = __import__("multiprocessing").get_context("spawn")
        self._process: Any | None = None
        self._control: Any | None = None
        self._audio_connection: Any | None = None
        self._receiver_thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        self._callback: AudioDataCallback | None = None
        self._diagnostics: AudioFlowDiagnostics | None = None
        self._queue: Any | None = None
        self._error: AudioDeviceError | None = None
        self._state_lock = threading.RLock()
        self._sample_rate = 48_000
        self._channels = 2
        self._device_name = "Default system audio"

    def attach_diagnostics(self, diagnostics: AudioFlowDiagnostics | None) -> None:
        self._diagnostics = diagnostics

    def _terminate_process(self, process: Any) -> None:
        try:
            if process.is_alive():
                process.terminate()
                process.join(timeout=1.0)
            if not process.is_alive():
                process.close()
        except (AssertionError, AttributeError, ValueError):
            pass

    def list_input_devices(self) -> list[AudioDeviceInfo]:
        receiver, sender = self._process_context.Pipe(duplex=False)
        process = self._process_context.Process(
            target=_soundcard_discovery_worker,
            args=(sender,),
            name="windows-loopback-discovery",
            daemon=True,
        )
        try:
            process.start()
            sender.close()
            if not receiver.poll(self.DISCOVERY_TIMEOUT_SECONDS):
                self._terminate_process(process)
                raise AudioDeviceError(
                    "loopback_probe_timeout",
                    "Windows 系统声音设备探测超时",
                    "麦克风采集仍可单独使用。",
                )
            result = receiver.recv()
            process.join(timeout=0.15)
            self._terminate_process(process)
            if result.get("state") != "ready":
                raise AudioDeviceError(
                    "loopback_missing",
                    "未找到可用的 Windows 系统回环设备",
                    "检查默认扬声器或耳机输出后重试。",
                )
            self._device_name = str(result["name"])
            self._channels = int(result["channels"])
            return [AudioDeviceInfo(0, self._device_name, self._channels, 48_000.0, True)]
        except AudioDeviceError:
            raise
        except Exception as error:
            self._terminate_process(process)
            raise _wrap_backend_error(self.name, error) from error
        finally:
            receiver.close()
            try:
                sender.close()
            except OSError:
                pass

    def open_stream(
        self,
        samplerate: int = SAMPLE_RATE,
        blocksize: int = CHUNK_SAMPLES,
        channels: int = 1,
        device: int | None = None,
        callback: AudioDataCallback | None = None,
    ) -> None:
        self.close()
        if int(channels) != 1:
            raise ValueError("Windows loopback capture supports mono PCM16 only")
        if device not in (None, 0):
            raise AudioDeviceError("invalid_audio_device", f"无效的系统回环设备 {device}")
        target_rate = int(samplerate)
        target_blocksize = int(blocksize)
        if target_rate <= 0 or target_blocksize <= 0:
            raise ValueError("samplerate and blocksize must be positive")
        if not callable(callback) and callback is not None:
            raise TypeError("callback must be callable or None")

        audio_receiver, audio_sender = self._process_context.Pipe(duplex=False)
        control_parent, control_child = self._process_context.Pipe(duplex=True)
        process = self._process_context.Process(
            target=_soundcard_capture_worker,
            args=(audio_sender, control_child, target_rate, target_blocksize),
            name="windows-loopback-capture",
            daemon=True,
        )
        try:
            process.start()
            audio_sender.close()
            control_child.close()
            if not control_parent.poll(self.START_TIMEOUT_SECONDS):
                self._terminate_process(process)
                raise AudioDeviceError(
                    "audio_stream_timeout",
                    "等待隔离的系统回环采集进程启动超时",
                    "麦克风输入仍可继续使用。",
                )
            status = control_parent.recv()
            if status.get("state") != "ready":
                self._terminate_process(process)
                detail = str(status.get("detail") or "unknown")
                raise AudioDeviceError(
                    str(status.get("code") or "loopback_open_failed"),
                    f"Windows 系统回环采集启动失败（{detail}）",
                    "检查默认扬声器或耳机输出后重试。",
                )

            stop_event = threading.Event()
            output_queue = queue.Queue(maxsize=16)
            receiver_thread = threading.Thread(
                target=self._receive_audio,
                args=(process, audio_receiver, control_parent, stop_event, callback, output_queue),
                name="windows-loopback-audio-pipe",
                daemon=True,
            )
            with self._state_lock:
                self._sample_rate = int(status.get("samplerate", 48_000))
                self._channels = int(status.get("channels", 2))
                self._device_name = str(status.get("name", self._device_name))
                self._process = process
                self._control = control_parent
                self._audio_connection = audio_receiver
                self._receiver_thread = receiver_thread
                self._stop_event = stop_event
                self._callback = callback
                self._queue = output_queue
                self._error = None
            receiver_thread.start()
        except Exception:
            self._terminate_process(process)
            for connection in (audio_receiver, control_parent, audio_sender, control_child):
                try:
                    connection.close()
                except OSError:
                    pass
            raise

    def _receive_audio(
        self,
        process: Any,
        audio_connection: Any,
        control_connection: Any,
        stop_event: threading.Event,
        callback: AudioDataCallback | None,
        output_queue: Any,
    ) -> None:
        while not stop_event.is_set():
            try:
                if audio_connection.poll(0.1):
                    pcm = audio_connection.recv_bytes()
                    if callback is not None:
                        callback_error = False
                        try:
                            callback(pcm)
                        except Exception:
                            callback_error = True
                        diagnostics = self._diagnostics
                        if diagnostics is not None:
                            diagnostics.record_callback(
                                len(pcm),
                                callback_failed=callback_error,
                                error_code="callback_handler_error" if callback_error else None,
                            )
                    else:
                        try:
                            output_queue.put_nowait(pcm)
                        except queue.Full:
                            try:
                                output_queue.get_nowait()
                                output_queue.put_nowait(pcm)
                            except queue.Empty:
                                pass
                    continue
                if control_connection.poll():
                    try:
                        status = control_connection.recv()
                    except (EOFError, OSError):
                        status = {"state": "error"}
                    if status.get("state") == "error":
                        break
                if not process.is_alive():
                    break
            except (EOFError, OSError, ValueError):
                break

        if not stop_event.is_set():
            error = AudioDeviceError(
                "system_audio_worker_crashed",
                "Windows 系统回环隔离进程已退出",
                "麦克风输入仍可继续使用。",
            )
            with self._state_lock:
                self._error = error
            diagnostics = self._diagnostics
            if diagnostics is not None:
                diagnostics.record_capture_error(error, error_code=error.code)

    def _to_pcm16(samples: Any, source_rate: int, target_rate: int, channels: int) -> bytes:
        return _soundcard_worker_pcm16(samples, source_rate, target_rate, channels)

    def read(self, frames: int) -> bytes:
        if int(frames) <= 0:
            raise ValueError("frames must be positive")
        output_queue = self._queue
        if output_queue is None:
            raise AudioDeviceError("audio_stream_not_open", "音频流尚未打开")
        try:
            return output_queue.get(timeout=1.0)
        except queue.Empty as error:
            raise AudioDeviceError("audio_stream_timeout", "系统回环音频读取超时") from error

    def close(self) -> None:
        with self._state_lock:
            process, self._process = self._process, None
            control, self._control = self._control, None
            audio_connection, self._audio_connection = self._audio_connection, None
            receiver_thread, self._receiver_thread = self._receiver_thread, None
            stop_event, self._stop_event = self._stop_event, None
            self._callback = None
            self._queue = None
        if stop_event is not None:
            stop_event.set()
        if control is not None:
            try:
                control.send("stop")
            except (BrokenPipeError, EOFError, OSError):
                pass
        if process is not None:
            process.join(timeout=1.0)
            if process.is_alive():
                self._terminate_process(process)
        if audio_connection is not None:
            try:
                audio_connection.close()
            except OSError:
                pass
        if control is not None:
            try:
                control.close()
            except OSError:
                pass
        if receiver_thread is not None and receiver_thread is not threading.current_thread():
            receiver_thread.join(timeout=1.0)
        if process is not None and not process.is_alive():
            try:
                process.close()
            except (AttributeError, ValueError):
                pass

    def is_active(self) -> bool:
        with self._state_lock:
            process = self._process
            thread = self._receiver_thread
            stop_event = self._stop_event
            error = self._error
        return bool(
            process is not None
            and thread is not None
            and thread.is_alive()
            and stop_event is not None
            and not stop_event.is_set()
            and error is None
            and process.is_alive()
        )


class SystemLoopbackBackend(AudioCaptureBackend):
    """Use an exposed stereo-mix input, otherwise native WASAPI loopback.

    SoundCard runs in an isolated process because several Windows audio drivers
    can terminate that process.  PortAudio's stereo-mix inputs (for example
    ``Stereo Mix``/``立体声混音``) are checked first because they avoid child
    process startup latency and are sufficient on systems that expose them.
    When no stereo-mix input exists, the isolated SoundCard WASAPI worker is
    used.  Device indices are backend-local, so this adapter remembers which
    backend produced the last enumeration and maps the selected device
    accordingly.
    """

    name = "system-loopback"
    FIRST_CALLBACK_TIMEOUT_SECONDS = 0.75

    def __init__(
        self,
        *,
        primary_backend: AudioCaptureBackend | None = None,
        fallback_backend: AudioCaptureBackend | None = None,
        primary_factory: Callable[[], AudioCaptureBackend] | None = None,
        fallback_factory: Callable[[], AudioCaptureBackend] | None = None,
    ) -> None:
        self._primary = primary_backend
        self._fallback = fallback_backend
        self._primary_factory = primary_factory or SoundCardLoopbackBackend
        self._fallback_factory = fallback_factory or SoundDeviceBackend
        self._diagnostics: AudioFlowDiagnostics | None = None
        self._lock = threading.RLock()
        self._listed_origin: str | None = None
        self._listed_indices: set[int] = set()
        self._active: AudioCaptureBackend | None = None
        self._active_origin: str | None = None
        self._last_error: AudioDeviceError | None = None

    @staticmethod
    def _loopbacks(devices: list[AudioDeviceInfo]) -> list[AudioDeviceInfo]:
        return [
            AudioDeviceInfo(
                index=device.index,
                name=device.name,
                max_input_channels=device.max_input_channels,
                default_samplerate=device.default_samplerate,
                is_loopback=True,
            )
            for device in devices
            if device.is_loopback or is_loopback_device_name(device.name)
        ]

    @staticmethod
    def _as_error(
        error: BaseException,
        code: str,
        message: str,
        hint: str,
    ) -> AudioDeviceError:
        if isinstance(error, AudioDeviceError):
            return error
        return AudioDeviceError(code, message, hint)

    def _get_primary(self) -> AudioCaptureBackend:
        if self._primary is None:
            self._primary = self._primary_factory()
        attach = getattr(self._primary, "attach_diagnostics", None)
        if callable(attach):
            attach(self._diagnostics)
        return self._primary

    def _get_fallback(self) -> AudioCaptureBackend:
        if self._fallback is None:
            self._fallback = self._fallback_factory()
        attach = getattr(self._fallback, "attach_diagnostics", None)
        if callable(attach):
            attach(self._diagnostics)
        return self._fallback

    def attach_diagnostics(
        self,
        diagnostics: AudioFlowDiagnostics | None,
    ) -> None:
        self._diagnostics = diagnostics
        for backend in (self._primary, self._fallback):
            if backend is None:
                continue
            attach = getattr(backend, "attach_diagnostics", None)
            if callable(attach):
                attach(diagnostics)

    @staticmethod
    def _close_backend(backend: AudioCaptureBackend | None) -> None:
        if backend is None:
            return
        try:
            backend.close()
        except Exception:
            pass

    def _close_active_locked(self) -> None:
        active, self._active = self._active, None
        self._active_origin = None
        self._close_backend(active)

    @staticmethod
    def _combined_hint(
        primary_error: AudioDeviceError | None,
        fallback_error: AudioDeviceError | None,
    ) -> str:
        hints: list[str] = []
        for error in (primary_error, fallback_error):
            if error is None or not error.hint or error.hint in hints:
                continue
            hints.append(error.hint)
        if hints:
            return "；".join(hints)
        return "确认默认扬声器或耳机输出可用，并在 Windows 声音设置中启用立体声混音。"

    def list_input_devices(self) -> list[AudioDeviceInfo]:
        with self._lock:
            self._close_active_locked()
            self._listed_origin = None
            self._listed_indices.clear()
            primary_error: AudioDeviceError | None = None
            fallback_error: AudioDeviceError | None = None

            fallback = self._get_fallback()
            try:
                fallback_devices = self._loopbacks(
                    list(fallback.list_input_devices())
                )
                if fallback_devices:
                    self._listed_origin = "fallback"
                    self._listed_indices = {
                        int(device.index) for device in fallback_devices
                    }
                    self._last_error = None
                    return fallback_devices
                fallback_error = AudioDeviceError(
                    "loopback_missing",
                    "PortAudio 未提供可用的立体声混音或回环输入",
                )
            except Exception as error:
                fallback_error = self._as_error(
                    error,
                    "loopback_fallback_failed",
                    "立体声混音或回环输入枚举失败",
                    "检查 Windows 音频输入设备与隐私权限后重试。",
                )
            finally:
                self._close_backend(fallback)

            primary = self._get_primary()
            try:
                primary_devices = self._loopbacks(
                    list(primary.list_input_devices())
                )
                if primary_devices:
                    self._listed_origin = "primary"
                    self._listed_indices = {
                        int(device.index) for device in primary_devices
                    }
                    self._last_error = None
                    return primary_devices
                primary_error = AudioDeviceError(
                    "loopback_missing",
                    "未找到可用的 WASAPI 系统回环设备",
                )
            except Exception as error:
                primary_error = self._as_error(
                    error,
                    "loopback_probe_failed",
                    "Windows WASAPI 系统回环探测失败",
                    "检查默认扬声器或耳机输出后重试。",
                )
            finally:
                self._close_backend(primary)

            self._last_error = AudioDeviceError(
                "loopback_missing",
                "未找到可用的系统回环音频设备",
                self._combined_hint(primary_error, fallback_error),
            )
            raise self._last_error

    def _open_fallback_locked(
        self,
        *,
        samplerate: int,
        blocksize: int,
        channels: int,
        device: int | None,
        callback: AudioDataCallback | None,
        primary_error: AudioDeviceError | None,
    ) -> None:
        fallback = self._get_fallback()
        try:
            loopbacks = self._loopbacks(
                list(fallback.list_input_devices())
            )
            if not loopbacks:
                raise AudioDeviceError(
                    "loopback_missing",
                    "未找到立体声混音或回环输入",
                    "在 Windows 声音设置中启用立体声混音后重试。",
                )
            indices = {int(item.index) for item in loopbacks}
            if (
                self._listed_origin == "fallback"
                and device is not None
                and int(device) in indices
            ):
                target_device = int(device)
            elif (
                self._listed_origin is None
                and device is not None
                and int(device) in indices
            ):
                target_device = int(device)
            else:
                target_device = int(loopbacks[0].index)
            fallback.open_stream(
                samplerate=samplerate,
                blocksize=blocksize,
                channels=channels,
                device=target_device,
                callback=callback,
            )
            self._active = fallback
            self._active_origin = "fallback"
            self._last_error = None
        except Exception as error:
            fallback_error = self._as_error(
                error,
                "loopback_fallback_failed",
                "立体声混音或回环输入启动失败",
                "确认立体声混音未被其他应用独占后重试。",
            )
            self._close_backend(fallback)
            self._last_error = AudioDeviceError(
                fallback_error.code
                if fallback_error.code == "loopback_missing"
                else "loopback_open_failed",
                "系统回环音频启动失败",
                self._combined_hint(primary_error, fallback_error),
            )
            raise self._last_error from error

    def open_stream(
        self,
        samplerate: int = SAMPLE_RATE,
        blocksize: int = CHUNK_SAMPLES,
        channels: int = 1,
        device: int | None = None,
        callback: AudioDataCallback | None = None,
    ) -> None:
        with self._lock:
            self._close_active_locked()
            if self._listed_origin == "fallback":
                self._open_fallback_locked(
                    samplerate=samplerate,
                    blocksize=blocksize,
                    channels=channels,
                    device=device,
                    callback=callback,
                    primary_error=None,
                )
                return

            primary = self._get_primary()
            primary_error: AudioDeviceError | None = None
            first_callback = threading.Event()

            def relay(data: bytes) -> None:
                first_callback.set()
                if callback is not None:
                    callback(data)

            try:
                primary.open_stream(
                    samplerate=samplerate,
                    blocksize=blocksize,
                    channels=channels,
                    device=device,
                    callback=relay if callback is not None else None,
                )
                if callback is not None and not first_callback.wait(
                    self.FIRST_CALLBACK_TIMEOUT_SECONDS
                ):
                    raise AudioDeviceError(
                        "audio_stream_inactive",
                        "系统回环采集未产生音频帧",
                        "检查默认扬声器输出后重试。",
                    )
                self._active = primary
                self._active_origin = "primary"
                self._last_error = None
                return
            except Exception as error:
                primary_error = self._as_error(
                    error,
                    "loopback_primary_failed",
                    "WASAPI 系统回环启动失败",
                    "检查默认扬声器或耳机输出后重试。",
                )
                self._close_backend(primary)

            self._open_fallback_locked(
                samplerate=samplerate,
                blocksize=blocksize,
                channels=channels,
                device=None,
                callback=callback,
                primary_error=primary_error,
            )

    def read(self, frames: int) -> bytes:
        active = self._active
        if active is None:
            raise AudioDeviceError(
                "audio_stream_not_open",
                "系统回环音频流尚未打开",
                "先调用 open_stream()，再读取 PCM 数据。",
            )
        return active.read(frames)

    def close(self) -> None:
        with self._lock:
            self._close_active_locked()
            self._close_backend(self._primary)
            self._close_backend(self._fallback)
            self._listed_origin = None
            self._listed_indices.clear()

    def is_active(self) -> bool:
        # Keep health polling non-blocking while a slow source is still opening.
        active = self._active
        if active is None:
            return False
        try:
            return bool(active.is_active())
        except Exception:
            return False

    def diagnostics_snapshot(self) -> dict[str, Any]:
        active = self._active
        origin = self._active_origin or self._listed_origin
        error = self._last_error
        return {
            "state": "running" if self.is_active() else "closed",
            "backend": active.name if active is not None else "",
            "origin": origin or "",
            "error_code": error.code if error is not None else None,
        }


class PyAudioBackend(AudioCaptureBackend):
    """Optional compatibility backend; PyAudio is never imported at module load."""

    name = "pyaudio"

    def __init__(self) -> None:
        self._module: Any | None = None
        self._audio: Any | None = None
        self._stream: Any | None = None
        self._diagnostics: AudioFlowDiagnostics | None = None

    def _load_module(self) -> Any:
        if self._module is None:
            try:
                self._module = importlib.import_module("pyaudio")
            except (ImportError, OSError) as error:
                raise _wrap_backend_error(self.name, error) from error
        return self._module

    def is_available(self) -> bool:
        try:
            self._load_module()
        except AudioDeviceError:
            return False
        return True

    def _ensure_audio(self) -> Any:
        module = self._load_module()
        if self._audio is None:
            try:
                self._audio = module.PyAudio()
            except Exception as error:
                raise _wrap_backend_error(self.name, error) from error
        return self._audio

    def list_input_devices(self) -> list[AudioDeviceInfo]:
        audio = self._ensure_audio()
        try:
            devices: list[AudioDeviceInfo] = []
            for index in range(int(audio.get_device_count())):
                raw_device = audio.get_device_info_by_index(index)
                channels = int(raw_device.get("maxInputChannels", 0))
                if channels <= 0:
                    continue
                name = str(raw_device.get("name", f"Input {index}"))
                devices.append(
                    AudioDeviceInfo(
                        index=index,
                        name=name,
                        max_input_channels=channels,
                        default_samplerate=float(
                            raw_device.get("defaultSampleRate", SAMPLE_RATE)
                        ),
                        is_loopback=is_loopback_device_name(name),
                    )
                )
            return devices
        except Exception as error:
            raise _wrap_backend_error(self.name, error) from error

    def open_stream(
        self,
        samplerate: int = SAMPLE_RATE,
        blocksize: int = CHUNK_SAMPLES,
        channels: int = 1,
        device: int | None = None,
        callback: AudioDataCallback | None = None,
    ) -> None:
        module = self._load_module()
        self.close()
        audio = self._ensure_audio()

        stream_callback: Callable[..., tuple[None, int]] | None = None
        if callback is not None:
            diagnostics = self._diagnostics

            def on_audio(
                in_data: bytes,
                _frame_count: int,
                _time_info: Any,
                _status_flags: int,
            ) -> tuple[None, int]:
                status_event, overflow = _pyaudio_callback_status(
                    module,
                    _status_flags,
                )
                try:
                    data = bytes(in_data)
                except Exception:
                    if diagnostics is not None:
                        diagnostics.record_callback(
                            0,
                            status_event=status_event,
                            overflow=overflow,
                            callback_failed=True,
                            error_code="callback_buffer_error",
                        )
                    return (None, module.paContinue)

                error_code: str | None = None
                try:
                    callback(data)
                except Exception:
                    # PyAudio expects a control tuple from every invocation.
                    # Continue the stream while surfacing the failure in the
                    # diagnostic counters rather than terminating capture.
                    error_code = "callback_handler_error"
                if diagnostics is not None:
                    diagnostics.record_callback(
                        len(data),
                        status_event=status_event,
                        overflow=overflow,
                        callback_failed=error_code is not None,
                        error_code=error_code,
                    )
                return (None, module.paContinue)

            stream_callback = on_audio

        try:
            self._stream = audio.open(
                format=module.paInt16,
                channels=channels,
                rate=samplerate,
                input=True,
                input_device_index=device,
                frames_per_buffer=blocksize,
                stream_callback=stream_callback,
                start=stream_callback is None,
            )
            if stream_callback is not None:
                self._stream.start_stream()
        except Exception as error:
            self._stream = None
            raise _wrap_backend_error(self.name, error, device=device) from error

    def read(self, frames: int) -> bytes:
        if self._stream is None:
            raise AudioDeviceError(
                "audio_stream_not_open",
                "音频流尚未打开",
                "先调用 open_stream()，再读取 PCM 数据。",
            )
        try:
            return bytes(self._stream.read(frames, exception_on_overflow=False))
        except TypeError:
            try:
                return bytes(self._stream.read(frames))
            except Exception as error:
                raise _wrap_backend_error(self.name, error) from error
        except Exception as error:
            raise _wrap_backend_error(self.name, error) from error

    def close(self) -> None:
        stream, self._stream = self._stream, None
        audio, self._audio = self._audio, None
        if stream is not None:
            try:
                if stream.is_active():
                    stream.stop_stream()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if audio is not None:
            try:
                audio.terminate()
            except Exception:
                pass

    def is_active(self) -> bool:
        if self._stream is None:
            return False
        try:
            return bool(self._stream.is_active())
        except Exception:
            return False


def create_audio_backend(preferred: str = "auto") -> AudioCaptureBackend:
    """Create a backend without touching hardware until open_stream() is called."""

    choice = (preferred or "auto").strip().casefold()
    if choice == "auto":
        choice = (os.environ.get("AUDIO_BACKEND") or "auto").strip().casefold()

    sounddevice_backend = SoundDeviceBackend()
    pyaudio_backend = PyAudioBackend()

    if choice in {"auto", "sounddevice"}:
        if choice == "sounddevice" or sounddevice_backend.is_available():
            return sounddevice_backend
    if choice in {"auto", "pyaudio"}:
        if choice == "pyaudio" or pyaudio_backend.is_available():
            return pyaudio_backend

    if choice == "soundcard":
        return SoundCardLoopbackBackend()
    if choice not in {"auto", "sounddevice", "pyaudio", "soundcard"}:
        raise AudioDeviceError(
            "invalid_audio_backend",
            f"未知音频后端: {choice}",
            "可选值为 auto、sounddevice 或 pyaudio。",
        )
    raise AudioDeviceError(
        "audio_backend_unavailable",
        "没有可用的音频采集后端",
        "执行 uv sync --frozen 安装 sounddevice；仅兼容旧环境时才手动安装 PyAudio。",
    )


def create_system_loopback_backend() -> AudioCaptureBackend:
    """Create the cross-backend system-loopback chain used by every mode."""

    return SystemLoopbackBackend()
