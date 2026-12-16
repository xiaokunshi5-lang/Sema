"""Structured system-audio capture availability checks."""

from __future__ import annotations

from dataclasses import dataclass
import sys

from app.audio.backend import (
    AudioDeviceError,
    create_audio_backend,
    create_system_loopback_backend,
    is_loopback_device_name,
)


@dataclass(frozen=True, slots=True)
class SystemAudioProbe:
    """Pure inspection result shared by API and UI without opening a stream."""

    backend: str
    loopback_available: bool
    loopback_devices: list[dict[str, object]]
    input_devices: list[dict[str, object]]
    status: str
    hint: str = ""


def probe_system_audio(backend_name: str = "auto") -> SystemAudioProbe:
    selected_backend = backend_name
    if selected_backend == "auto" and sys.platform == "win32":
        selected_backend = "soundcard"

    if sys.platform == "win32" and selected_backend == "soundcard":
        loopback_backend = None
        microphone_backend = None
        try:
            try:
                loopback_backend = create_system_loopback_backend()
                capture_devices = loopback_backend.list_input_devices()
                loopback_error = None
            except AudioDeviceError as error:
                capture_devices = []
                loopback_error = error
            except Exception:
                capture_devices = []
                loopback_error = AudioDeviceError(
                    "loopback_probe_failed",
                    "Windows 系统回环探测失败",
                    "检查默认扬声器或耳机输出后重试。",
                )

            loopbacks = [
                {
                    "index": device.index,
                    "name": device.name,
                    "channels": device.max_input_channels,
                    "default_samplerate": device.default_samplerate,
                }
                for device in capture_devices
                if device.is_loopback or is_loopback_device_name(device.name)
            ]

            try:
                microphone_backend = create_audio_backend("sounddevice")
                microphone_devices = microphone_backend.list_input_devices()
                microphone_error = None
            except AudioDeviceError as error:
                microphone_devices = []
                microphone_error = error
            except Exception:
                microphone_devices = []
                microphone_error = AudioDeviceError(
                    "microphone_probe_failed",
                    "麦克风设备探测失败",
                    "检查 Windows 麦克风隐私权限后重试。",
                )

            inputs = [
                {
                    "index": device.index,
                    "name": device.name,
                    "channels": device.max_input_channels,
                    "default_samplerate": device.default_samplerate,
                }
                for device in microphone_devices
                if not device.is_loopback and not is_loopback_device_name(device.name)
            ]
            if loopbacks:
                status = "available"
                hint = ""
            else:
                status = "loopback_missing"
                hint = (
                    loopback_error.hint
                    if loopback_error is not None and loopback_error.hint
                    else "未找到 Windows 系统回环设备；请确认电脑有可用的扬声器或耳机输出。"
                )
            if not inputs and microphone_error is not None:
                hint = "; ".join(part for part in (hint, microphone_error.hint) if part)
            return SystemAudioProbe(
                backend="soundcard+sounddevice",
                loopback_available=bool(loopbacks),
                loopback_devices=loopbacks,
                input_devices=inputs,
                status=status,
                hint=hint,
            )
        finally:
            for backend in (loopback_backend, microphone_backend):
                if backend is None:
                    continue
                try:
                    backend.close()
                except Exception:
                    pass

    backend = None
    try:
        backend = create_audio_backend(selected_backend)
        devices = backend.list_input_devices()
    except AudioDeviceError as error:
        return SystemAudioProbe(
            backend=getattr(backend, "name", "unavailable"),
            loopback_available=False,
            loopback_devices=[],
            input_devices=[],
            status="loopback_missing",
            hint=error.hint or error.message,
        )
    except Exception:
        return SystemAudioProbe(
            backend=getattr(backend, "name", "unavailable"),
            loopback_available=False,
            loopback_devices=[],
            input_devices=[],
            status="loopback_missing",
            hint=(
                "未找到可用的系统回环设备；请检查系统音频输出与输入权限后重试。"
            ),
        )
    finally:
        if backend is not None:
            try:
                backend.close()
            except Exception:
                pass

    loopbacks = [
        {
            "index": device.index,
            "name": device.name,
            "channels": device.max_input_channels,
            "default_samplerate": device.default_samplerate,
        }
        for device in devices
        if device.is_loopback or is_loopback_device_name(device.name)
    ]
    inputs = [
        {
            "index": device.index,
            "name": device.name,
            "channels": device.max_input_channels,
            "default_samplerate": device.default_samplerate,
        }
        for device in devices
        if not device.is_loopback and not is_loopback_device_name(device.name)
    ]
    if loopbacks:
        hint = ""
    elif sys.platform == "win32":
        hint = "未找到 Windows 系统回环设备；请确认电脑有可用的扬声器或耳机输出。"
    else:
        hint = "安装 BlackHole 2ch 后，在音频 MIDI 设置中创建多输出设备。"
    return SystemAudioProbe(
        backend=backend.name,
        loopback_available=bool(loopbacks),
        loopback_devices=loopbacks,
        input_devices=inputs,
        status="available" if loopbacks else "loopback_missing",
        hint=hint,
    )
