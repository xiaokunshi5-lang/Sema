"""Windows physical-microphone capture through sounddevice's multi-host PortAudio.

PyAudioWPatch provides reliable WASAPI loopback capture, but on some Windows
systems its WASAPI physical input endpoints fail with ``Invalid device`` while
the same microphones open through the WDM-KS host API. Sounddevice bundles a
PortAudio build with WDM-KS support, so physical microphones use this backend
while system audio continues to use ``WasapiBackend``.
"""

from __future__ import annotations

import importlib
import re
import threading
import time
from typing import Any

from app.audio.backend import (
    AudioCaptureBackend,
    AudioDataCallback,
    AudioDeviceError,
    AudioDeviceInfo,
    _wrap_backend_error,
    is_loopback_device_name,
)
from app.audio.pipeline import CHUNK_BYTES, CHUNK_SAMPLES, SAMPLE_RATE
from app.audio.wasapi import PCM16MonoResampler, _ChunkAssembler

OUTPUT_ONLY_KEYWORDS = (
    "speaker",
    "headphone",
    "output",
    "扬声器",
    "耳机",
    "hdmi",
    "display audio",
    "dp out",
)
MICROPHONE_KEYWORDS = (
    "microphone",
    "mic ",
    "mic(",
    "麦克风",
    "array",
    "阵列",
)
HOST_PRIORITY = {
    "windows wdm-ks": 0,
    "windows wasapi": 1,
    "windows directsound": 2,
    "mme": 3,
}
MICROPHONE_WATCHDOG_INTERVAL_SECONDS = 1.0
MICROPHONE_CALLBACK_STALE_SECONDS = 2.5
MICROPHONE_OPEN_TIMEOUT_SECONDS = 4.0
MICROPHONE_FIRST_CALLBACK_TIMEOUT_SECONDS = 0.8
VIRTUAL_INPUT_KEYWORDS = (
    "virtual",
    "remote",
    "steam",
    "voicemeeter",
    "vb-audio",
    "nvidia broadcast",
    "obs virtual",
    "虚拟",
    "远程",
)


def _logical_microphone_key(name: str) -> str:
    """Normalize cross-API spellings of the same logical microphone."""

    value = re.sub(r"[\(（\[【].*?[\)）\]】]", "", str(name or "")).strip().casefold()
    value = re.sub(r"[\s_\-]+", " ", value)
    value = value.replace("microphone array", "麦克风阵列")
    value = value.replace("mic array", "麦克风阵列")
    value = value.replace("microphone", "麦克风")
    value = re.sub(r"\bmic\b", "麦克风", value)
    if ("阵列" in value and "麦克风" in value) or "array" in value and (
        "mic" in value or "麦克风" in value
    ):
        return "麦克风阵列"
    return value


def _looks_like_microphone(name: str) -> bool:
    normalized = str(name or "").casefold()
    return any(keyword in normalized for keyword in MICROPHONE_KEYWORDS)


def _looks_like_output(name: str) -> bool:
    normalized = str(name or "").casefold()
    if _looks_like_microphone(normalized):
        return False
    return any(keyword in normalized for keyword in OUTPUT_ONLY_KEYWORDS)


def _looks_like_virtual_input(name: str) -> bool:
    normalized = str(name or "").casefold()
    return any(keyword in normalized for keyword in VIRTUAL_INPUT_KEYWORDS)


def _identity_tokens(name: str) -> set[str]:
    generic = {
        "audio",
        "device",
        "wave",
        "microphone",
        "mic",
        "input",
        "array",
        "sound",
        "hd",
        "remote",
        "0",
    }
    tokens = {
        token
        for token in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", str(name or "").casefold())
        if token not in generic
    }
    return tokens


class WindowsMicrophoneBackend(AudioCaptureBackend):
    """Capture a physical Windows microphone through sounddevice RawInputStream."""

    name = "sounddevice-mic"

    def __init__(
        self,
        module: Any | None = None,
        *,
        on_reenumeration_required: Any | None = None,
        device_selector: Any | None = None,
        strict_device: bool = False,
    ) -> None:
        self._module = module
        self._module_injected = module is not None
        self._on_reenumeration_required = on_reenumeration_required
        self._device_selector = device_selector
        self._strict_device = bool(strict_device)
        self._stream: Any | None = None
        self._callback: AudioDataCallback | None = None
        self._resampler: PCM16MonoResampler | None = None
        self._assembler: _ChunkAssembler | None = None
        self._device_index: int | None = None
        self._device_name = ""
        self._target_samplerate = SAMPLE_RATE
        self._target_blocksize = CHUNK_SAMPLES
        self._running = False
        self._closed = True
        self._watchdog_stop = threading.Event()
        self._watchdog_thread: threading.Thread | None = None
        self._last_callback_at = 0.0
        self._callback_count = 0
        self._first_callback_event = threading.Event()
        self._open_epoch = 0
        self._refresh_signalled = False
        self.last_error: AudioDeviceError | None = None
        self.reenumeration_error: AudioDeviceError | None = None
        self.input_reenumeration_error: AudioDeviceError | None = None
        self.rebuild_count = 0
        self.default_output_change_count = 0
        self.is_loopback = False

    @property
    def device_index(self) -> int | None:
        return self._device_index

    @property
    def device_name(self) -> str:
        return self._device_name

    @property
    def device_selector(self) -> Any | None:
        return self._device_selector

    def _load_module(self) -> Any:
        if self._module is None:
            try:
                self._module = importlib.import_module("sounddevice")
            except (ImportError, OSError) as error:
                raise _wrap_backend_error(self.name, error) from error
        return self._module

    def _raw_hosts(self) -> list[dict[str, Any]]:
        module = self._load_module()
        hosts = module.query_hostapis()
        return [dict(host) for host in hosts if isinstance(host, dict)]

    def _candidate_rows(self) -> list[dict[str, Any]]:
        module = self._load_module()
        raw_devices = module.query_devices()
        hosts = self._raw_hosts()
        rows: list[dict[str, Any]] = []
        for index, raw in enumerate(raw_devices):
            if not isinstance(raw, dict):
                continue
            channels = int(raw.get("max_input_channels", 0) or 0)
            if channels <= 0:
                continue
            name = str(raw.get("name") or f"Input {index}").strip()
            if is_loopback_device_name(name) or _looks_like_output(name):
                continue
            host_index = int(raw.get("hostapi", -1))
            host_name = str(
                hosts[host_index].get("name", "") if 0 <= host_index < len(hosts) else ""
            )
            host_key = host_name.casefold()
            rows.append(
                {
                    "index": index,
                    "name": name,
                    "channels": channels,
                    "rate": float(raw.get("default_samplerate") or SAMPLE_RATE),
                    "host_api": host_index,
                    "host_name": host_name,
                    "host_key": host_key,
                    "host_rank": HOST_PRIORITY.get(host_key, 4),
                    "microphone_like": _looks_like_microphone(name),
                    "virtual_like": _looks_like_virtual_input(name),
                    "logical_key": _logical_microphone_key(name),
                }
            )
        modern = [
            row
            for row in rows
            if row["host_key"] in {"windows wdm-ks", "windows wasapi"}
        ]
        candidates = modern or rows
        candidates.sort(
            key=lambda row: (
                1 if row["virtual_like"] else 0,
                0 if row["microphone_like"] else 1,
                row["host_rank"],
                row["index"],
            )
        )
        return candidates

    def list_input_devices(
        self,
        *,
        include_legacy_aliases: bool = False,
    ) -> list[AudioDeviceInfo]:
        try:
            rows = self._candidate_rows()
            wdm_microphones = [
                row
                for row in rows
                if row["host_key"] == "windows wdm-ks" and row["microphone_like"]
            ]
            visible_rows = (
                rows
                if include_legacy_aliases
                else (wdm_microphones or rows)
            )
        except AudioDeviceError:
            raise
        except Exception as error:
            raise _wrap_backend_error(self.name, error) from error
        return [
            AudioDeviceInfo(
                index=int(row["index"]),
                name=str(row["name"]),
                max_input_channels=int(row["channels"]),
                default_samplerate=float(row["rate"]),
                is_loopback=False,
            )
            for row in visible_rows
        ]

    def preferred_input_device(self) -> AudioDeviceInfo:
        rows = self._candidate_rows()
        if not rows:
            raise AudioDeviceError(
                "input_device_missing",
                "未找到可用的 Windows 麦克风",
                "确认 Windows 麦克风已启用后重试。",
            )
        index_to_row = {int(row["index"]): row for row in rows}
        hosts = self._raw_hosts()
        for host_name in ("windows wdm-ks", "windows wasapi"):
            for host in hosts:
                if str(host.get("name", "")).casefold() != host_name:
                    continue
                default_index = int(host.get("default_input_device", -1))
                row = index_to_row.get(default_index)
                if row is not None and not row["virtual_like"]:
                    return self._as_device(row)
        microphone_rows = [row for row in rows if row["microphone_like"]]
        return self._as_device((microphone_rows or rows)[0])

    @staticmethod
    def _as_device(row: dict[str, Any]) -> AudioDeviceInfo:
        return AudioDeviceInfo(
            index=int(row["index"]),
            name=str(row["name"]),
            max_input_channels=int(row["channels"]),
            default_samplerate=float(row["rate"]),
            is_loopback=False,
        )

    def _ordered_candidates(self, requested_index: int | None) -> list[dict[str, Any]]:
        rows = self._candidate_rows()
        if not rows:
            raise AudioDeviceError(
                "input_device_missing",
                "未找到可用的 Windows 麦克风",
                "确认 Windows 麦克风已启用后重试。",
            )
        if requested_index is None:
            preferred = self.preferred_input_device()
            head = [row for row in rows if int(row["index"]) == preferred.index]
            return head + [row for row in rows if int(row["index"]) != preferred.index][:5]
        requested = next(
            (row for row in rows if int(row["index"]) == requested_index),
            None,
        )
        if requested is None:
            raise AudioDeviceError(
                "input_device_missing",
                f"未找到已配置的麦克风: {requested_index}",
                "在设置页重新选择 Windows 麦克风后重试。",
            )
        equivalents = [
            row
            for row in rows
            if int(row["index"]) != requested_index
            and row["logical_key"] == requested["logical_key"]
            and row["host_rank"] <= requested["host_rank"]
        ]
        requested_tokens = _identity_tokens(requested["name"])
        equivalents.sort(
            key=lambda row: (
                -sum(
                    1
                    for token in requested_tokens
                    if token in str(row["name"]).casefold()
                ),
                int(row["host_rank"]),
                int(row["index"]),
            )
        )
        return [requested, *equivalents]

    def open_stream(
        self,
        samplerate: int = SAMPLE_RATE,
        blocksize: int = CHUNK_SAMPLES,
        channels: int = 1,
        device: int | None = None,
        callback: AudioDataCallback | None = None,
    ) -> None:
        del channels
        self.close()
        self._target_samplerate = max(1, int(samplerate))
        self._target_blocksize = max(1, int(blocksize))
        self._callback = callback
        self._closed = False
        self._running = True
        last_error: AudioDeviceError | None = None
        for row in self._ordered_candidates(device):
            try:
                self._open_row_bounded(row)
                self.last_error = None
                self._start_watchdog()
                return
            except Exception as error:
                last_error = (
                    error
                    if isinstance(error, AudioDeviceError)
                    else _wrap_backend_error(
                        self.name,
                        error,
                        device=int(row["index"]),
                    )
                )
                self.close()
                self._closed = False
                self._running = True
        self._running = False
        self._closed = True
        raise last_error or AudioDeviceError(
            "input_device_missing",
            "无法打开 Windows 麦克风",
            "在设置页重新选择 Windows 麦克风后重试。",
        )

    def _open_row_bounded(self, row: dict[str, Any]) -> None:
        self._open_epoch += 1
        epoch = self._open_epoch
        self._callback_count = 0
        self._first_callback_event.clear()
        self._last_callback_at = time.monotonic()
        done = threading.Event()
        failures: list[BaseException] = []

        def worker() -> None:
            try:
                self._open_row(row, epoch=epoch)
            except BaseException as error:
                failures.append(error)
            finally:
                done.set()

        thread = threading.Thread(
            target=worker,
            name="windows-microphone-open",
            daemon=True,
        )
        thread.start()
        if not done.wait(timeout=MICROPHONE_OPEN_TIMEOUT_SECONDS):
            self._open_epoch += 1
            self.close()
            raise AudioDeviceError(
                "audio_open_timeout",
                "Windows 麦克风打开超时",
                "检查音频驱动或切换到其他麦克风设备后重试。",
            )
        if failures:
            failure = failures[0]
            if isinstance(failure, AudioDeviceError):
                raise failure
            raise failure
        if not self._first_callback_event.wait(
            timeout=MICROPHONE_FIRST_CALLBACK_TIMEOUT_SECONDS
        ):
            self.close()
            raise AudioDeviceError(
                "audio_no_callbacks",
                "Windows 麦克风已打开但没有音频回调",
                "检查麦克风是否被静音或占用，然后重试。",
            )
        if not self.is_active():
            self.close()
            raise AudioDeviceError(
                "audio_stream_inactive",
                "Windows 麦克风流启动后未保持活动",
                "检查音频设备与权限后重试。",
            )

    def _open_row(self, row: dict[str, Any], *, epoch: int | None = None) -> None:
        module = self._load_module()
        callback = self._callback
        if callback is None:
            raise AudioDeviceError(
                "audio_stream_error",
                "Windows 麦克风需要回调采集模式",
                "重新开启实时翻译后重试。",
            )
        native_rate = max(1, int(round(float(row["rate"]))))
        native_channels = max(1, int(row["channels"]))
        native_blocksize = max(
            1,
            int(round(self._target_blocksize * native_rate / self._target_samplerate)),
        )
        resampler = PCM16MonoResampler(
            native_rate,
            native_channels,
            self._target_samplerate,
        )
        assembler = _ChunkAssembler(CHUNK_BYTES)

        def on_audio(
            in_data: Any,
            _frames: int,
            _time_info: Any,
            _status: Any,
        ) -> None:
            self._callback_count += 1
            self._last_callback_at = time.monotonic()
            self._first_callback_event.set()
            try:
                converted = resampler.feed(bytes(in_data))
                for frame in assembler.feed(converted):
                    callback(frame)
                self.last_error = None
            except Exception as error:
                self.last_error = _wrap_backend_error(
                    self.name,
                    error,
                    device=int(row["index"]),
                )

        stream = module.RawInputStream(
            device=int(row["index"]),
            channels=native_channels,
            samplerate=native_rate,
            blocksize=native_blocksize,
            dtype="int16",
            callback=on_audio,
        )
        if epoch is not None and epoch != self._open_epoch:
            try:
                stream.close()
            except Exception:
                pass
            raise AudioDeviceError(
                "audio_open_cancelled",
                "Windows 麦克风打开已取消",
                "重新开启实时翻译后重试。",
            )
        self._stream = stream
        self._resampler = resampler
        self._assembler = assembler
        self._device_index = int(row["index"])
        self._device_name = str(row["name"])
        self._last_callback_at = time.monotonic()
        try:
            stream.start()
        except Exception:
            self.close()
            raise
        if epoch is not None and epoch != self._open_epoch:
            self.close()
            raise AudioDeviceError(
                "audio_open_cancelled",
                "Windows 麦克风打开已取消",
                "重新开启实时翻译后重试。",
            )

    def _start_watchdog(self) -> None:
        self._watchdog_stop.clear()
        self._refresh_signalled = False
        self._last_callback_at = time.monotonic()
        thread = threading.Thread(
            target=self._watchdog_loop,
            name="windows-microphone-watchdog",
            daemon=True,
        )
        self._watchdog_thread = thread
        thread.start()

    def _watchdog_loop(self) -> None:
        while not self._watchdog_stop.wait(
            MICROPHONE_WATCHDOG_INTERVAL_SECONDS
        ):
            stream = self._stream
            if stream is None or self._refresh_signalled:
                return
            active = True
            try:
                active = bool(stream.active)
            except Exception:
                active = False
            stale = (
                time.monotonic() - self._last_callback_at
                > MICROPHONE_CALLBACK_STALE_SECONDS
            )
            if active and not stale:
                continue
            self._refresh_signalled = True
            self.last_error = AudioDeviceError(
                "audio_device_reenumeration_required",
                "Windows 麦克风已断开或停止提供音频数据",
                "检查麦克风连接与 Windows 隐私权限后重试。",
            )
            callback = self._on_reenumeration_required
            if callback is not None:
                try:
                    callback(self)
                except Exception:
                    pass
            return

    def read(self, frames: int) -> bytes:
        del frames
        raise AudioDeviceError(
            "microphone_callback_mode",
            "Windows 麦克风回调流不能阻塞读取",
            "使用 callback 参数消费 50 ms PCM 帧。",
        )

    def close(self) -> None:
        self._watchdog_stop.set()
        worker, self._watchdog_thread = self._watchdog_thread, None
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=2.0)
        stream, self._stream = self._stream, None
        self._running = False
        self._closed = True
        self._resampler = None
        self._assembler = None
        if stream is None:
            return
        try:
            stream.stop()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            pass

    def is_active(self) -> bool:
        stream = self._stream
        if stream is None:
            return False
        try:
            return bool(stream.active)
        except Exception:
            return self._running
