"""Mac V2 Sidecar entry point with dynamic port binding and safe setup."""

from __future__ import annotations

import argparse
import asyncio
import atexit
import hashlib
import json
import multiprocessing
import os
import re
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import shutil
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse
import urllib.request

import certifi
import uvicorn
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from app.audio import (
    AudioDeviceError,
    AudioPipeline,
    create_audio_backend,
    create_system_loopback_backend,
)
from app.audio.device_probe import probe_system_audio
from app.audio.dual_source import DEFAULT_CLOSE_TIMEOUT_SECONDS, DualSourceAudioBackend
from app.audio.pipeline import AudioFlowDiagnostics
from app.bypass.patch_worker import (
    CORRECTION_MODES,
    SUPPORTED_CORRECTION_MODELS,
    PatchWorker,
)
from app.bypass.summary_worker import SummaryWorker
from app.config_store import ConfigStore
from app.engines.aidge_bidirectional import AidgeBidirectionalAdapter
from app.engines import (
    DEFAULT_QWEN_WS_URL,
    EngineRegistry,
    OpenAICompatibleAdapter,
    QwenRealtimeAdapter,
    UnsupportedLanguagePairError,
    resolve_ws_url,
)
from app.glossary import GlossaryPersistError, GlossaryStore, QUERY_CATEGORIES
from app.platform_lock import exclusive_file_lock
from app.session_manager import (
    DEFAULT_ENGINE_CLOSE_TIMEOUT_SECONDS,
    SUPPORTED_CHANNELS,
    SessionController,
    SessionManager,
)
from app.transcript_exporter import SessionPersistenceManager

SOURCE_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ROOT = SOURCE_ROOT
BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", SOURCE_ROOT))
DEFAULT_RUNTIME_PORT_FILE = PROJECT_ROOT / ".agents" / "runtime_port"
SERVICE_ID = "harry-translate-v2"
AUDIO_INPUT_MODES = frozenset({"microphone", "system", "both"})
AUDIO_DEVICE_PROBE_TIMEOUT_SECONDS = 7.0
RUNTIME_READINESS_REFRESH_SECONDS = 2.0
AUDIO_RUNTIME_STOP_TIMEOUT_SECONDS = DEFAULT_CLOSE_TIMEOUT_SECONDS + 0.5
ENGINE_CLOSE_TIMEOUT_SECONDS = DEFAULT_ENGINE_CLOSE_TIMEOUT_SECONDS
OVERLAY_CONTROL_HOST = "127.0.0.1"
SUPPORTED_PAGES = ("/", "/en", "/zh", "/split", "/settings", "/hud", "/diagnostics")
OVERLAY_BINARY_CANDIDATES = (
    "src-tauri/target/debug/harry-translate-mac",
    "src-tauri/target/release/harry-translate-mac",
    "src-tauri/target/release/bundle/macos/HARRY Translate.app/Contents/MacOS/harry-translate-mac",
    "dist/HARRY Translate.app/Contents/MacOS/harry-translate-mac",
)


async def _probe_system_audio_bounded() -> tuple[Any | None, BaseException | None]:
    """Run the blocking hardware probe without poisoning loop shutdown.

    Windows loopback discovery runs in its own bounded worker, but packaging
    and driver startup can still take a few seconds.  The probe therefore runs
    on a daemon thread and returns a structured timeout instead of leaving an
    executor thread behind after an HTTP timeout.
    """

    loop = asyncio.get_running_loop()
    future: asyncio.Future[tuple[Any | None, BaseException | None]] = (
        loop.create_future()
    )

    def deliver(outcome: tuple[Any | None, BaseException | None]) -> None:
        if future.done():
            return
        value, error = outcome
        if error is not None:
            future.set_exception(error)
        else:
            future.set_result((value, None))

    def worker() -> None:
        try:
            outcome: tuple[Any | None, BaseException | None] = (
                probe_system_audio(),
                None,
            )
        except BaseException as error:
            outcome = (None, error)
        try:
            loop.call_soon_threadsafe(deliver, outcome)
        except RuntimeError:
            pass

    threading.Thread(
        target=worker,
        name="audio-device-probe",
        daemon=True,
    ).start()
    try:
        return await asyncio.wait_for(
            future,
            timeout=AUDIO_DEVICE_PROBE_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        return None, None


class PortBindingError(RuntimeError):
    """Raised when the configured port scan cannot reserve a socket."""


async def _stop_audio_runtime(runtime: Any | None) -> str | None:
    """Stop the blocking audio runtime off-loop within the shutdown budget."""

    if runtime is None:
        return None
    try:
        await asyncio.wait_for(
            asyncio.to_thread(runtime.stop),
            timeout=AUDIO_RUNTIME_STOP_TIMEOUT_SECONDS,
        )
    except Exception as error:
        return f"audio:{type(error).__name__}"
    return None


def _configured_microphone_device_index(
    devices: Any,
    configured_input: str,
) -> int | None:
    if not configured_input:
        return None
    for item in devices:
        if not item.is_loopback and item.name == configured_input:
            return int(item.index)
    raise AudioDeviceError(
        "configured_input_device_missing",
        f"所选麦克风不可用：{configured_input}",
        "在声音设置中选择当前连接的麦克风后重试。",
    )


class AudioRuntime:
    """Open the microphone only while at least one subtitle client is active."""

    def __init__(
        self,
        manager: SessionManager,
        settings_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.manager = manager
        self._settings_provider = settings_provider
        self.diagnostics = AudioFlowDiagnostics()
        self.pipeline = AudioPipeline(diagnostics=self.diagnostics)
        self.backend: Any | None = None
        self._lock = threading.RLock()
        self._lifecycle_lock = threading.Lock()
        self._generation = 0
        self._running = False
        self._start_failed = False
        self._session_phase = "idle"
        self._backend_reports_callbacks = False
        self._backend_name = ""
        self._backend_failure_details: dict[str, Any] | None = None
        self._started_monotonic: float | None = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def set_settings_provider(
        self,
        settings_provider: Callable[[], dict[str, Any]] | None,
    ) -> None:
        self._settings_provider = settings_provider

    def _on_audio(self, raw_pcm: bytes) -> None:
        generation = self._generation
        self._process_audio(raw_pcm, generation)

    def _process_audio(self, raw_pcm: bytes, generation: int) -> None:
        if generation != self._generation:
            return
        if not self._backend_reports_callbacks:
            self.diagnostics.record_callback(len(raw_pcm))
        try:
            frames = self.pipeline.slice_pcm_frames(raw_pcm)
        except Exception as error:
            self.diagnostics.record_capture_error(
                error,
                error_code="frame_slicing_error",
            )
            return

        for frame in frames:
            if generation != self._generation:
                return
            try:
                processed = self.pipeline.process_frame(
                    frame,
                    enable_agc=self.manager.audio_source != "system",
                )
            except Exception as error:
                self.diagnostics.record_capture_error(
                    error,
                    error_code="frame_processing_error",
                )
                continue
            accepted_by_any_channel = False
            for channel in SUPPORTED_CHANNELS:
                if generation != self._generation:
                    return
                try:
                    if bool(
                        self.manager.route_audio_frame(channel, processed)
                    ):
                        accepted_by_any_channel = True
                except Exception as error:
                    self.diagnostics.record_capture_error(
                        error,
                        error_code="route_dispatch_error",
                    )
            self.diagnostics.record_routed_frame(accepted=accepted_by_any_channel)

    def _reset_diagnostics_locked(self) -> None:
        self.diagnostics = AudioFlowDiagnostics()
        self.pipeline.diagnostics = self.diagnostics

    def start(self) -> bool:
        with self._lifecycle_lock:
            with self._lock:
                if self._running:
                    return True
                self._generation += 1
                generation = self._generation
                self._start_failed = False
                self._session_phase = "starting"
                self._backend_name = ""
                self._backend_failure_details = None
                self._reset_diagnostics_locked()
            backend: Any | None = None
            try:
                audio_source = self.manager.audio_source
                use_system_audio = audio_source in {"system", "both"}
                settings = self._settings_provider() if self._settings_provider else {}
                configured_input = str(
                    settings.get("input_device") or settings.get("audio_device") or ""
                ).strip()
                requested_backend = (
                    "system-loopback"
                    if use_system_audio and sys.platform == "win32"
                    else "auto"
                )
                use_dual_source = audio_source == "both"
                if use_dual_source:
                    if sys.platform == "win32":
                        backend = DualSourceAudioBackend(mode="both")
                    else:
                        backend = DualSourceAudioBackend(
                            mode="both",
                            microphone_backend_factory=lambda: create_audio_backend("auto"),
                            system_backend_factory=lambda: create_audio_backend("auto"),
                        )
                else:
                    backend = (
                        create_system_loopback_backend()
                        if requested_backend == "system-loopback"
                        else create_audio_backend(requested_backend)
                    )
                self._backend_name = _safe_audio_backend_name(backend)
                attach = getattr(backend, "attach_diagnostics", None)
                self._backend_reports_callbacks = callable(attach)
                if callable(attach):
                    attach(self.diagnostics)
                self._started_monotonic = time.monotonic()
                device = None

                def callback(raw_pcm: bytes) -> None:
                    self._process_audio(raw_pcm, generation)

                if use_dual_source:
                    try:
                        microphone_devices = backend.list_microphone_devices()
                    except AudioDeviceError:
                        if configured_input:
                            raise
                        microphone_devices = []
                    except Exception:
                        microphone_devices = []
                    microphone_device = _configured_microphone_device_index(
                        microphone_devices,
                        configured_input,
                    )
                    backend.open_stream(
                        callback=callback,
                        microphone_device=microphone_device,
                        # Loopback discovery runs inside the bounded per-source
                        # opener so a Windows audio driver cannot block startup.
                        system_device=None,
                    )
                elif use_system_audio:
                    devices = backend.list_input_devices()
                    loopbacks = [item for item in devices if item.is_loopback]
                    if not loopbacks:
                        raise AudioDeviceError(
                            "loopback_missing",
                            "未找到系统回环音频输入设备",
                            "检查系统声音输入设备后重试。",
                        )
                    device = loopbacks[0].index
                elif configured_input:
                    devices = backend.list_input_devices()
                    device = _configured_microphone_device_index(
                        devices,
                        configured_input,
                    )
                if not use_dual_source:
                    backend.open_stream(device=device, callback=callback)
            except Exception as error:
                if backend is not None:
                    snapshot_method = getattr(backend, "diagnostics_snapshot", None)
                    if callable(snapshot_method):
                        try:
                            candidate = snapshot_method()
                            if isinstance(candidate, dict):
                                self._backend_failure_details = candidate
                        except Exception:
                            self._backend_failure_details = {"state": "unavailable"}
                if backend is not None:
                    try:
                        backend.close()
                    except Exception:
                        pass
                self.diagnostics.record_capture_error(error)
                self._running = False
                self._backend_reports_callbacks = False
                self._started_monotonic = None
                self._start_failed = True
                self._session_phase = "error"
                raise
            with self._lock:
                self.backend = backend
                self._running = True
                self._session_phase = "running"
            return True

    def stop(self) -> None:
        with self._lifecycle_lock:
            with self._lock:
                backend = self.backend
                if (
                    backend is None
                    and not self._running
                    and self._session_phase == "idle"
                ):
                    self._start_failed = False
                    return
                self._generation += 1
                self.backend = None
                self._running = False
                self._start_failed = False
                self._started_monotonic = None
                self._session_phase = "stopping"
            try:
                if backend is not None:
                    backend.close()
            except Exception as error:
                with self._lock:
                    self._session_phase = "error"
                    self._start_failed = True
                    self._reset_diagnostics_locked()
                self.diagnostics.record_capture_error(error)
                raise
            finally:
                with self._lock:
                    if self.backend is None:
                        self._backend_reports_callbacks = False
                        if self._session_phase != "error":
                            self._session_phase = "idle"
                            self._start_failed = False
                            self._backend_failure_details = None
                            self._reset_diagnostics_locked()

    def diagnostics_snapshot(self) -> dict[str, Any]:
        """Return a privacy-safe snapshot of microphone and routing health."""

        with self._lock:
            running = self._running
            backend = self.backend
            backend_name = self._backend_name
            start_failed = self._start_failed
            started_at = self._started_monotonic
            session_generation = self._generation
            session_phase = self._session_phase
            diagnostics = self.diagnostics

        stream_active = False
        if running:
            if backend is None:
                stream_active = False
            else:
                active_check = getattr(backend, "is_active", None)
                if callable(active_check):
                    try:
                        stream_active = bool(active_check())
                    except Exception:
                        stream_active = False
                else:
                    stream_active = True

        snapshot = diagnostics.snapshot()
        backend_snapshot: dict[str, Any] | None = self._backend_failure_details
        if backend is not None:
            backend_snapshot_method = getattr(backend, "diagnostics_snapshot", None)
            if callable(backend_snapshot_method):
                try:
                    candidate = backend_snapshot_method()
                    if isinstance(candidate, dict):
                        backend_snapshot = candidate
                except Exception:
                    backend_snapshot = {"state": "unavailable"}
        if not running:
            status = "error" if start_failed else "idle"
        elif backend is None:
            status = "error"
        elif not stream_active:
            status = "stream_inactive"
        else:

            def _recent(timestamp_key: str) -> bool:
                timestamp = snapshot.get(timestamp_key)
                if timestamp is None:
                    return False
                return started_at is None or float(timestamp) >= started_at

            degraded = _recent("last_status_monotonic") or _recent(
                "last_capture_error_monotonic"
            )
            status = "degraded" if degraded else "running"

        snapshot.update(
            {
                "available": True,
                "status": status,
                "running": running,
                "session_generation": session_generation,
                "session_phase": session_phase,
                "backend": backend_name,
                "stream_active": stream_active,
                "audio_source": str(self.manager.audio_source),
            }
        )
        if backend_snapshot is not None:
            snapshot["backend_details"] = backend_snapshot
        return snapshot


def _safe_audio_backend_name(backend: Any | None) -> str:
    if backend is None:
        return ""
    try:
        raw_name = getattr(backend, "name", "")
    except Exception:
        raw_name = ""
    if isinstance(raw_name, str):
        normalized = raw_name.strip().casefold()
        if normalized in {
            "sounddevice",
            "pyaudio",
            "soundcard",
            "system-loopback",
            "dual-source",
        }:
            return normalized
    return "custom"


_SAFE_ENGINE_STATES = frozenset(
    {
        "idle",
        "connecting",
        "ready",
        "stopping",
        "reconnecting",
        "auth_error",
        "quota_error",
        "closed",
        "error",
    }
)
_SAFE_ENGINE_PHASES = frozenset(
    {"idle", "connecting", "ready", "stopping", "error", "reconnecting"}
)
_SAFE_ENGINE_HEALTH = _SAFE_ENGINE_STATES | frozenset(
    {
        "connected",
        "degraded_minimal_corpus",
        "reconnecting(backoff)",
    }
)
_SAFE_ENGINE_REASONS = frozenset(
    {
        "",
        "needs_setup",
        "waiting_for_client",
        "realtime_disabled",
        "session_starting",
        "session_stopping",
        "session_stopped",
        "session_ready",
        "session_reloading",
        "session_error",
        "session_start_failed",
        "engine_close_timeout",
        "engine_close_failed",
        "engine_connect_failed",
        "engine_create_failed",
        "replacing_session",
        "upstream_error",
        "upstream_closed",
        "authentication_failed",
        "quota_exceeded",
        "state_changed",
        "missing_api_key",
        "missing_aidge_access_key",
        "api_key_updated",
        "upstream_disconnected",
        "health_probe_timeout",
        "reconnect_disabled",
        "aidge_connection_failed",
        "experimental_bidirectional",
    }
)


def _safe_engine_state_payload(
    channel: str,
    raw: dict[str, Any],
) -> dict[str, Any]:
    state = str(raw.get("state") or "idle").strip().casefold()
    if state not in _SAFE_ENGINE_STATES:
        state = "error"
    reason = str(raw.get("reason") or "").strip().casefold()
    if reason not in _SAFE_ENGINE_REASONS:
        reason = {
            "auth_error": "authentication_failed",
            "quota_error": "quota_exceeded",
            "reconnecting": "upstream_error",
            "closed": "upstream_closed",
            "connecting": "session_starting",
            "ready": "session_ready",
            "stopping": "session_stopping",
            "error": "session_error",
        }.get(state, "state_changed")
    health_status = str(raw.get("health_status") or state).strip().casefold()
    if health_status not in _SAFE_ENGINE_HEALTH:
        health_status = state
    payload: dict[str, Any] = {
        "type": "engine_state",
        "channel": channel,
        "state": state,
        "health_status": health_status,
        "reason": reason,
    }
    phase = str(raw.get("phase") or "").strip().casefold()
    if phase in _SAFE_ENGINE_PHASES:
        payload["phase"] = phase
    for boolean_key in ("close_pending", "corpus_suspended"):
        value = raw.get(boolean_key)
        if isinstance(value, bool):
            payload[boolean_key] = value
    reconnect_attempt = raw.get("reconnect_attempt")
    if isinstance(reconnect_attempt, int) and not isinstance(
        reconnect_attempt,
        bool,
    ):
        payload["reconnect_attempt"] = min(max(reconnect_attempt, 0), 100_000)
    backoff_seconds = raw.get("backoff_seconds")
    if isinstance(backoff_seconds, (int, float)) and not isinstance(
        backoff_seconds,
        bool,
    ):
        payload["backoff_seconds"] = round(
            min(max(float(backoff_seconds), 0.0), 3_600.0),
            3,
        )
    session_generation = raw.get("session_generation")
    if isinstance(session_generation, int) and not isinstance(
        session_generation,
        bool,
    ):
        payload["session_generation"] = max(0, session_generation)
    return payload


def _correction_diagnostics_snapshot(worker: Any | None) -> dict[str, Any]:
    settings = getattr(worker, "settings", None)
    mode = str(getattr(settings, "mode", "llm")).strip().casefold()
    if mode not in CORRECTION_MODES:
        mode = "unknown"
    model = str(getattr(settings, "model", "")).strip()
    if model not in SUPPORTED_CORRECTION_MODELS:
        model = "unknown"

    def count(name: str) -> int:
        try:
            value = int(getattr(worker, name, 0) or 0)
        except (TypeError, ValueError):
            value = 0
        return max(0, value)

    return {
        "enabled": getattr(settings, "enabled", False) is True,
        "mode": mode,
        "model": model,
        "llm_call_count": count("llm_call_count"),
        "network_request_count": count("network_request_count"),
        "patches_emitted": count("patches_emitted"),
    }


def _audio_diagnostics_snapshot(runtime: Any | None) -> dict[str, Any]:
    if runtime is not None:
        snapshot_method = getattr(runtime, "diagnostics_snapshot", None)
        if callable(snapshot_method):
            try:
                snapshot = snapshot_method()
            except Exception:
                snapshot = None
            if isinstance(snapshot, dict):
                return snapshot

    snapshot = AudioFlowDiagnostics().snapshot()
    if runtime is None:
        snapshot.update(
            {
                "available": False,
                "status": "disabled",
                "running": False,
                "session_generation": 0,
                "session_phase": "disabled",
                "backend": "",
                "audio_source": "microphone",
                "stream_active": False,
            }
        )
        return snapshot

    try:
        running = bool(getattr(runtime, "is_running", False))
    except Exception:
        running = False
    snapshot.update(
        {
            "available": True,
            "status": "running" if running else "idle",
            "running": running,
            "session_generation": int(getattr(runtime, "_generation", 0)),
            "session_phase": "running" if running else "idle",
            "backend": "",
            "stream_active": running,
        }
    )
    return snapshot


def bind_server_socket(
    host: str = "127.0.0.1",
    preferred_port: int = 8000,
    max_scan: int = 21,
) -> socket.socket:
    """Reserve a socket immediately to avoid probe-then-bind races."""

    if not 0 <= preferred_port <= 65_535:
        raise ValueError("preferred_port must be between 0 and 65535")
    if max_scan <= 0:
        raise ValueError("max_scan must be positive")

    candidate_ports = [0] if preferred_port == 0 else range(
        preferred_port,
        min(65_536, preferred_port + max_scan),
    )
    for port in candidate_ports:
        candidate = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            candidate.bind((host, port))
            return candidate
        except OSError:
            candidate.close()
    raise PortBindingError(
        f"无法绑定 {host}:{preferred_port}"
        + ("" if preferred_port == 0 else f"..{preferred_port + max_scan - 1}")
    )


def write_runtime_port(path: Path, port: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            handle.write(f"{port}\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, path)
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass


def read_runtime_state(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


@contextmanager
def runtime_state_file_lock(path: Path) -> Any:
    """Serialize runtime-state ownership checks across Sidecar processes."""

    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(f"{path.name}.lock")
    with lock_path.open("a+b") as lock_handle:
        try:
            os.chmod(lock_path, 0o600)
        except OSError:
            pass
        with exclusive_file_lock(lock_handle):
            yield


def _runtime_state_pid(state: dict[str, Any]) -> int | None:
    try:
        return int(state.get("pid"))
    except (TypeError, ValueError):
        return None


def _runtime_state_port(state: dict[str, Any]) -> int | None:
    try:
        return int(state.get("port"))
    except (TypeError, ValueError):
        return None


def _pid_is_alive(pid: int | None) -> bool:
    if pid is None or pid <= 0:
        return False
    if sys.platform == "win32":
        import _winapi

        if pid > 0xFFFFFFFF:
            return False
        # On Windows os.kill(pid, 0) can terminate the target process.
        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except OSError as error:
            if error.winerror == 87:  # ERROR_INVALID_PARAMETER: no such PID
                return False
            if error.winerror == 5:  # ERROR_ACCESS_DENIED: do not overwrite its state
                return True
            raise
        try:
            return _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _runtime_state_matches(
    state: dict[str, Any],
    *,
    pid: int,
    port: int,
    instance_token: str,
) -> bool:
    return (
        _runtime_state_pid(state) == pid
        and _runtime_state_port(state) == port
        and state.get("instance_token") == instance_token
    )


def _write_runtime_state_unlocked(path: Path, payload: dict[str, Any]) -> None:
    temp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, path)
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass


def write_runtime_state(
    path: Path,
    *,
    pid: int,
    port: int,
    project_root: Path,
    frontend_fingerprint: str,
    overlay_control_url: str | None,
    instance_token: str,
    require_matching: bool = False,
) -> bool:
    """Atomically publish state after a lock-protected ownership check."""

    token = str(instance_token).strip()
    if not token:
        raise ValueError("instance_token_required")
    payload = {
        "service": SERVICE_ID,
        "pid": pid,
        "port": port,
        "project_root": str(project_root.resolve()),
        "frontend_fingerprint": frontend_fingerprint,
        "overlay_control_url": overlay_control_url,
        "instance_token": token,
    }
    with runtime_state_file_lock(path):
        existing = read_runtime_state(path)
        if existing:
            if require_matching:
                if not _runtime_state_matches(
                    existing,
                    pid=pid,
                    port=port,
                    instance_token=token,
                ):
                    return False
            else:
                existing_pid = _runtime_state_pid(existing)
                if (
                    existing_pid is not None
                    and existing_pid != pid
                    and _pid_is_alive(existing_pid)
                ):
                    return False
        _write_runtime_state_unlocked(path, payload)
    return True


def clear_runtime_state(
    path: Path,
    *,
    expected_pid: int,
    expected_port: int,
    expected_instance_token: str,
) -> bool:
    """Delete runtime state only when all ownership fields match under lock."""

    with runtime_state_file_lock(path):
        if not path.is_file():
            return True
        state = read_runtime_state(path)
        if not _runtime_state_matches(
            state,
            pid=expected_pid,
            port=expected_port,
            instance_token=expected_instance_token,
        ):
            return False
        try:
            path.unlink(missing_ok=True)
        except OSError:
            return False
    return True


def clear_runtime_port(path: Path, expected_port: int | None = None) -> None:
    try:
        if not path.is_file():
            return
        if expected_port is not None:
            current = path.read_text(encoding="utf-8").strip()
            if current != str(expected_port):
                return
        path.unlink(missing_ok=True)
    except OSError:
        pass


def frontend_fingerprint(frontend_dist: Path) -> str:
    """Return a short content fingerprint for the active frontend build."""

    digest = hashlib.sha256()
    files = sorted(
        (path for path in frontend_dist.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(frontend_dist).as_posix(),
    ) if frontend_dist.is_dir() else []
    if not files:
        digest.update(b"frontend-dist-missing")
    for path in files:
        relative = path.relative_to(frontend_dist).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        try:
            with path.open("rb") as handle:
                while chunk := handle.read(128 * 1024):
                    digest.update(chunk)
        except OSError:
            digest.update(b"<unreadable>")
    return digest.hexdigest()[:16]


def normalize_overlay_control_url(value: Any) -> str:
    """Accept only the exact loopback HTTP origin used by the native control server."""

    candidate = str(value or "").strip()
    if not candidate:
        raise ValueError("control_url_required")
    parsed = urlparse(candidate)
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("control_url_invalid_port") from error
    if (
        parsed.scheme != "http"
        or parsed.hostname != OVERLAY_CONTROL_HOST
        or port is None
        or not 1 <= port <= 65_535
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("control_url_must_be_loopback_origin")
    return f"http://{OVERLAY_CONTROL_HOST}:{port}"


def overlay_binary_path(project_root: Path) -> Path | None:
    """Resolve only project-owned precompiled Tauri binaries."""

    root = project_root.resolve()
    for relative in OVERLAY_BINARY_CANDIDATES:
        candidate = (root / relative).resolve()
        if not candidate.is_relative_to(root):
            continue
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def _overlay_control_json(
    control_url: str,
    action: str,
    *,
    method: str = "POST",
    timeout: float = 0.75,
) -> dict[str, Any] | None:
    normalized = normalize_overlay_control_url(control_url)
    if action not in {"health", "show", "hide", "shutdown"}:
        raise ValueError("unsupported_overlay_action")
    request = urllib.request.Request(
        f"{normalized}/{action}",
        data=b"" if method == "POST" else None,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            if not 200 <= int(response.status) < 300:
                return None
            payload = json.loads(response.read(4096).decode("utf-8"))
            return payload if isinstance(payload, dict) else None
    except Exception:
        return None


def _overlay_control_request(
    control_url: str,
    action: str,
    *,
    method: str = "POST",
    timeout: float = 0.75,
) -> bool:
    return (
        _overlay_control_json(
            control_url,
            action,
            method=method,
            timeout=timeout,
        )
        is not None
    )


def _overlay_control_health(
    control_url: str,
    *,
    timeout: float = 0.35,
) -> dict[str, Any] | None:
    payload = _overlay_control_json(
        control_url,
        "health",
        method="GET",
        timeout=timeout,
    )
    if (
        payload is None
        or payload.get("ok") is not True
        or not isinstance(payload.get("visible"), bool)
    ):
        return None
    return payload


def _overlay_process_running(application: FastAPI) -> bool:
    with application.state.overlay_process_lock:
        process = application.state.overlay_process
        if process is None:
            return False
        if process.poll() is None:
            return True
        application.state.overlay_process = None
        return False


def _stop_overlay_process(application: FastAPI) -> None:
    control_url = getattr(application.state, "overlay_control_url", None)
    shutdown_requested = bool(
        control_url
        and _overlay_control_request(control_url, "shutdown", timeout=0.75)
    )
    with application.state.overlay_process_lock:
        process = application.state.overlay_process
        application.state.overlay_process = None

    deadline = time.monotonic() + 1.5
    while shutdown_requested and time.monotonic() < deadline:
        if process is not None:
            if process.poll() is not None:
                return
        elif not _overlay_control_request(
            control_url,
            "health",
            method="GET",
            timeout=0.2,
        ):
            return
        time.sleep(0.05)

    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=1.5)
    except (OSError, subprocess.TimeoutExpired):
        try:
            process.kill()
            process.wait(timeout=0.5)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _safe_endpoint_label(url: str) -> str:
    parsed = urlparse(url)
    hostname = parsed.hostname or ""
    if hostname.endswith(".maas.aliyuncs.com"):
        suffix = ".".join(hostname.split(".")[1:])
        safe_host = f"<workspace>.{suffix}"
    else:
        safe_host = hostname
    query = "?model=qwen3.8-livetranslate-flash-realtime"
    return f"{parsed.scheme}://{safe_host}{parsed.path}{query}"


def _provider_test_checked_at() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _provider_test_snapshot(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    snapshot: dict[str, Any] = {}
    for key in (
        "ok",
        "provider",
        "routed_endpoint",
        "latency_ms",
        "error_code",
        "message",
        "hint",
        "checked_at",
        "handshake_stage",
        "upstream_error_code",
        "elapsed_ms",
    ):
        value = raw.get(key)
        if value is None:
            snapshot[key] = None
        elif isinstance(value, bool):
            snapshot[key] = value
        elif isinstance(value, (int, float)):
            if isinstance(value, float) and not (value == value and abs(value) != float("inf")):
                continue
            snapshot[key] = value
        elif isinstance(value, str):
            snapshot[key] = value[:240]
    missing_fields = raw.get("missing_fields")
    if isinstance(missing_fields, list):
        allowed_missing = {"access_key_id", "access_key_secret", "api_key"}
        snapshot["missing_fields"] = [
            item
            for item in missing_fields
            if isinstance(item, str) and item in allowed_missing
        ]
    return snapshot


def _provider_test_payload(
    provider: str,
    *,
    ok: bool,
    routed_endpoint: str = "",
    latency_ms: float | None = None,
    error_code: str | None = None,
    message: str = "",
    hint: str = "",
    checked_at: str | None = None,
    handshake_stage: str | None = None,
    upstream_error_code: str | None = None,
    missing_fields: list[str] | None = None,
    elapsed_ms: float | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": ok,
        "provider": provider,
        "routed_endpoint": routed_endpoint,
        "latency_ms": latency_ms,
        "error_code": error_code,
    }
    if message:
        payload["message"] = message
    if hint:
        payload["hint"] = hint
    if checked_at:
        payload["checked_at"] = checked_at
    if handshake_stage is not None:
        payload["handshake_stage"] = handshake_stage
    if upstream_error_code is not None:
        payload["upstream_error_code"] = upstream_error_code
    if missing_fields is not None:
        payload["missing_fields"] = list(missing_fields)
    if elapsed_ms is not None:
        payload["elapsed_ms"] = elapsed_ms
    return payload


_SAFE_PROBE_TOKEN = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


def _safe_probe_token(value: Any) -> str:
    token = str(value or "").strip()
    return token if _SAFE_PROBE_TOKEN.fullmatch(token) else ""


def _aidge_missing_credentials_result(
    missing_fields: list[str],
    *,
    checked_at: str | None = None,
) -> dict[str, Any]:
    labels: list[str] = []
    if "access_key_id" in missing_fields:
        labels.append("AccessKey ID")
    if "access_key_secret" in missing_fields:
        labels.append("AccessKey Secret")
    missing_label = " 和 ".join(labels) if labels else "阿里云 AccessKey"
    return _provider_test_payload(
        "aidge_bidirectional",
        ok=False,
        error_code="missing_api_key",
        message=f"还缺少 {missing_label}",
        hint="请填写并保存缺失项，然后重新点击“测试连接”。",
        checked_at=checked_at or _provider_test_checked_at(),
        handshake_stage="not_started",
        missing_fields=missing_fields,
        elapsed_ms=0.0,
    )


def probe_aidge_bidirectional_connection(
    *,
    access_key_id: str,
    access_key_secret: str,
    timeout: float = 18.0,
) -> dict[str, Any]:
    """Perform a bounded real Aidge session handshake without sending audio."""

    started = time.perf_counter()
    checked_at = _provider_test_checked_at()
    missing_fields: list[str] = []
    if not (access_key_id or "").strip():
        missing_fields.append("access_key_id")
    if not (access_key_secret or "").strip():
        missing_fields.append("access_key_secret")
    if missing_fields:
        return _aidge_missing_credentials_result(
            missing_fields,
            checked_at=checked_at,
        )

    engine: AidgeBidirectionalAdapter | None = None
    last_state = "idle"
    try:
        engine = AidgeBidirectionalAdapter(
            access_key_id=access_key_id.strip(),
            access_key_secret=access_key_secret.strip(),
            event_callback=lambda _event: None,
        )
        if not engine.connect():
            return _aidge_missing_credentials_result(
                ["access_key_id", "access_key_secret"],
                checked_at=checked_at,
            )

        deadline = time.monotonic() + max(0.1, float(timeout))
        while time.monotonic() < deadline:
            raw_state = getattr(engine, "current_state", "idle")
            last_state = str(getattr(raw_state, "value", raw_state) or "idle")
            if last_state == "ready":
                latency_ms = round((time.perf_counter() - started) * 1_000, 2)
                return _provider_test_payload(
                    "aidge_bidirectional",
                    ok=True,
                    routed_endpoint="Aidge 实时语音同传（会话握手成功）",
                    latency_ms=latency_ms,
                    message="连接成功，鉴权与实时会话握手已通过",
                    hint="测试未发送音频；开始实时翻译时会沿用这组已保存的凭据。",
                    checked_at=checked_at,
                    handshake_stage="ready",
                    elapsed_ms=latency_ms,
                )
            if last_state in {
                "auth_error",
                "quota_error",
                "reconnecting",
                "closed",
                "error",
            }:
                break
            time.sleep(0.05)

        diagnostics: dict[str, Any] = {}
        snapshot = getattr(engine, "diagnostics_snapshot", None)
        if callable(snapshot):
            try:
                candidate = snapshot()
                if isinstance(candidate, dict):
                    diagnostics = candidate
            except Exception:
                diagnostics = {}
        handshake_stage = _safe_probe_token(diagnostics.get("handshake_state"))
        if not handshake_stage:
            handshake_stage = _safe_probe_token(last_state)
        errors = diagnostics.get("errors")
        upstream_error_code = ""
        if isinstance(errors, dict):
            upstream_error_code = _safe_probe_token(errors.get("last_code"))
        elapsed_ms = round((time.perf_counter() - started) * 1_000, 2)

        if last_state == "auth_error" or handshake_stage == "auth_error":
            return _provider_test_payload(
                "aidge_bidirectional",
                ok=False,
                error_code="aidge_auth_failed",
                message="AccessKey 鉴权未通过",
                hint="请确认 AccessKey ID 与 Secret 相互匹配、未使用占位符，且账号已开通语音同传权限。",
                checked_at=checked_at,
                handshake_stage=handshake_stage or "auth_error",
                upstream_error_code=upstream_error_code,
                elapsed_ms=elapsed_ms,
            )
        if last_state == "quota_error" or handshake_stage == "quota_error":
            return _provider_test_payload(
                "aidge_bidirectional",
                ok=False,
                error_code="aidge_quota_exceeded",
                message="服务已限流或额度不足",
                hint="请检查阿里云账号余额、服务额度或稍后重试。",
                checked_at=checked_at,
                handshake_stage=handshake_stage or "quota_error",
                upstream_error_code=upstream_error_code,
                elapsed_ms=elapsed_ms,
            )
        if last_state in {"reconnecting", "error"}:
            return _provider_test_payload(
                "aidge_bidirectional",
                ok=False,
                error_code="aidge_connection_failed",
                message="无法连接阿里云实时同传服务",
                hint="请检查本机网络、代理/防火墙、DNS 与系统时间后重试。",
                checked_at=checked_at,
                handshake_stage=handshake_stage or last_state,
                upstream_error_code=upstream_error_code,
                elapsed_ms=elapsed_ms,
            )
        if last_state == "closed":
            return _provider_test_payload(
                "aidge_bidirectional",
                ok=False,
                error_code="aidge_connection_closed",
                message="连接在握手完成前被关闭",
                hint="请稍后重试；若持续出现，请检查账号权限与阿里云服务状态。",
                checked_at=checked_at,
                handshake_stage=handshake_stage or "closed",
                upstream_error_code=upstream_error_code,
                elapsed_ms=elapsed_ms,
            )
        return _provider_test_payload(
            "aidge_bidirectional",
            ok=False,
            error_code="aidge_handshake_timeout",
            message="连接握手超时",
            hint="请检查网络是否可达阿里云，或关闭代理后重试。",
            checked_at=checked_at,
            handshake_stage=handshake_stage or last_state or "connecting",
            upstream_error_code=upstream_error_code,
            elapsed_ms=elapsed_ms,
        )
    except Exception:
        elapsed_ms = round((time.perf_counter() - started) * 1_000, 2)
        return _provider_test_payload(
            "aidge_bidirectional",
            ok=False,
            error_code="aidge_probe_failed",
            message="本地连接测试未能完成",
            hint="请确认阿里云 SDK 依赖完整且版本正确，然后重试。",
            checked_at=checked_at,
            handshake_stage="probe_failed",
            elapsed_ms=elapsed_ms,
        )
    finally:
        if engine is not None:
            try:
                engine.close()
            except Exception:
                pass


def probe_provider_endpoint(
    *,
    provider: str,
    source_lang: str,
    target_lang: str,
    api_key: str,
    workspace_id: str,
    configured_url: str,
    model: str,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Perform a bounded TLS reachability check without starting a translation."""

    if provider != "qwen":
        return _provider_test_payload(
            provider,
            ok=False,
            error_code="provider_probe_not_implemented",
            message="该服务暂不支持连接测试",
            hint="请切换到 Qwen 或双向实验服务后再试。",
            checked_at=_provider_test_checked_at(),
        )
    try:
        url = resolve_ws_url(
            configured_url,
            api_key,
            model=model,
            workspace_id=workspace_id,
        )
        host = urlparse(url).hostname
        if not host:
            raise ValueError("endpoint_host_missing")
        started = time.perf_counter()
        context = ssl.create_default_context(cafile=certifi.where())
        with socket.create_connection((host, 443), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                tls.getpeercert()
        latency_ms = round((time.perf_counter() - started) * 1_000, 2)
        result = _provider_test_payload(
            provider,
            ok=True,
            routed_endpoint=_safe_endpoint_label(url),
            latency_ms=latency_ms,
            message="TLS 路由可用",
            hint="仅验证 DNS 与 TLS 可达性，不发送音频或翻译内容。",
            checked_at=_provider_test_checked_at(),
            elapsed_ms=latency_ms,
        )
        result["source_lang"] = source_lang
        result["target_lang"] = target_lang
        return result
    except Exception as error:
        return _provider_test_payload(
            provider,
            ok=False,
            error_code=_safe_probe_token(getattr(error, "code", None)) or "tls_probe_failed",
            message="TLS 路由不可用",
            hint="请检查网络、代理、系统时间或自定义服务地址后重试。",
            checked_at=_provider_test_checked_at(),
        )


def _health_audio() -> tuple[str, list[dict[str, Any]], dict[str, str] | None]:
    backend = None
    try:
        backend = create_audio_backend("auto")
        devices = [asdict(device) for device in backend.list_input_devices()]
        return backend.name, devices, None
    except AudioDeviceError as error:
        return "unavailable", [], error.as_dict()
    except Exception as error:
        return "unavailable", [], {
            "code": "audio_probe_failed",
            "message": str(error),
            "hint": "检查 macOS 麦克风权限与音频设备后重试。",
        }
    finally:
        if backend is not None:
            backend.close()


def _bootstrap_runtime_assets(root: Path) -> None:
    """Copy only the selected public packs into the writable app data root."""

    source_bank = BUNDLE_ROOT / "glossary_bank"
    target_bank = root / "glossary_bank"
    if source_bank.is_dir() and not target_bank.is_dir():
        target_bank.mkdir(parents=True, exist_ok=True)
        for name in ("00_base_emergency.json", "01_curated_everyday.json"):
            source = source_bank / name
            if source.is_file():
                shutil.copy2(source, target_bank / name)
    config_path = root / "config" / "glossary.json"
    if not config_path.is_file():
        config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "_version": "1.0",
            "description": "HARRY Translate runtime glossary",
            "asr_fixes": {},
            "terms_zh_to_en": {},
            "terms_en_to_zh": {},
            "_enabled_packs": ["00_base_emergency", "01_curated_everyday"],
        }
        temp_path = config_path.with_name(f".{config_path.name}.bootstrap.tmp")
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temp_path, config_path)


def create_app(
    project_root: Path | str = PROJECT_ROOT,
    *,
    enable_audio_capture: bool = True,
) -> FastAPI:
    root = Path(project_root).resolve()
    if getattr(sys, "frozen", False):
        _bootstrap_runtime_assets(root)
    frontend_dist = root / "frontend" / "dist"
    if not frontend_dist.is_dir():
        frontend_dist = BUNDLE_ROOT / "frontend" / "dist"
    frontend_digest = frontend_fingerprint(frontend_dist)
    overlay_path = overlay_binary_path(root)

    def store() -> ConfigStore:
        if application.state.config_store is None:
            application.state.config_store = ConfigStore(root)
        return application.state.config_store

    def runtime_needs_setup() -> bool:
        """Read the audio-thread setup gate without lazy init, disk I/O, or locks."""

        current_store = application.state.config_store
        return True if current_store is None else current_store.runtime_needs_setup

    async def _refresh_runtime_readiness_loop() -> None:
        """Refresh externally edited config off the audio and event-loop threads."""

        while True:
            await asyncio.sleep(RUNTIME_READINESS_REFRESH_SECONDS)
            try:
                current_store = application.state.config_store
                if current_store is not None:
                    await asyncio.to_thread(current_store.refresh_runtime_readiness)
            except asyncio.CancelledError:
                raise
            except Exception:
                continue

    config_bootstrap = ConfigStore(root)
    initial_settings = config_bootstrap.load_settings(create_if_missing=True)
    glossary_store = GlossaryStore(
        root,
        wire_budget_bytes=int(
            initial_settings.get("glossary_wire_budget_bytes", 4096)
        ),
        glossary_enabled=bool(initial_settings.get("glossary_enabled", True)),
    )

    def glossary() -> GlossaryStore:
        return glossary_store

    patch_worker = PatchWorker(
        initial_settings,
        glossary_engine=glossary_store.engine,
        api_key_provider=lambda: store().get_api_key(),
    )
    summary_worker = SummaryWorker(
        initial_settings,
        api_key_provider=lambda: store().get_api_key(),
    )
    manager = SessionManager(
        needs_setup=runtime_needs_setup,
        glossary_engine=glossary_store.engine,
        patch_worker=patch_worker,
        summary_worker=summary_worker,
        audio_source=str(initial_settings.get("audio_input") or "microphone"),
    )
    session_persistence = SessionPersistenceManager(root)
    runtime = AudioRuntime(manager) if enable_audio_capture else None
    if runtime is not None:
        configure_settings_provider = getattr(runtime, "set_settings_provider", None)
        if callable(configure_settings_provider):
            configure_settings_provider(lambda: store().load_settings())
    catalog_path = root / "config" / "provider_catalog.json"
    if not catalog_path.is_file():
        catalog_path = BUNDLE_ROOT / "config" / "provider_catalog.json"
    engine_registry = EngineRegistry(catalog_path)
    active_sockets: set[WebSocket] = set()
    passive_config_sockets: set[WebSocket] = set()
    config_socket_lock = asyncio.Lock()

    async def _close_socket(socket_to_close: WebSocket) -> None:
        try:
            await asyncio.wait_for(
                socket_to_close.close(code=1001),
                timeout=0.25,
            )
        except Exception:
            pass

    async def shutdown_active_sockets() -> None:
        sockets = tuple(active_sockets)
        if not sockets:
            return
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    *(_close_socket(socket_to_close) for socket_to_close in sockets),
                    return_exceptions=True,
                ),
                timeout=0.75,
            )
        except asyncio.TimeoutError:
            pass

    @asynccontextmanager
    async def lifespan(_application: FastAPI) -> Any:
        manager.bind_loop(asyncio.get_running_loop())
        await patch_worker.apply_settings(store().load_settings())
        await manager.apply_summary_settings(
            summary_worker,
            store().load_settings(),
        )
        readiness_refresh_task = asyncio.create_task(
            _refresh_runtime_readiness_loop()
        )
        try:
            yield
        finally:
            readiness_refresh_task.cancel()
            await asyncio.gather(
                readiness_refresh_task,
                return_exceptions=True,
            )
            await shutdown_active_sockets()
            await summary_worker.stop()
            await patch_worker.stop()
            if runtime is not None:
                application.state.audio_stop_error = await _stop_audio_runtime(runtime)
            await asyncio.to_thread(_stop_overlay_process, application)
            glossary().stop_background_load()
            await manager.stop_all()

    application = FastAPI(
        title="HARRY Translate V2 Mac",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origin_regex=(
            r"^(tauri://localhost|https?://(tauri\.localhost|127\.0\.0\.1|localhost)(:\d+)?)$"
        ),
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )
    application.state.project_root = root
    application.state.port = 0
    application.state.request_shutdown = None
    application.state.config_store = config_bootstrap
    application.state.glossary_store = glossary_store
    application.state.glossary_engine = glossary_store.engine
    application.state.engine_registry = engine_registry
    application.state.session_manager = manager
    application.state.patch_worker = patch_worker
    application.state.summary_worker = summary_worker
    application.state.session_persistence = session_persistence
    application.state.audio_runtime = runtime
    application.state.frontend_dist = frontend_dist
    application.state.frontend_fingerprint = frontend_digest
    application.state.overlay_binary = overlay_path
    application.state.overlay_control_url = None
    application.state.overlay_visible = False
    application.state.overlay_gate_active = False
    application.state.realtime_enabled = False
    application.state.overlay_stop_error = None
    application.state.audio_stop_error = None
    application.state.overlay_process = None
    application.state.overlay_process_lock = threading.RLock()
    application.state.overlay_launch_lock = asyncio.Lock()
    application.state.provider_test_lock = asyncio.Lock()
    application.state.last_connection_test = None
    application.state.runtime_state_path = None
    application.state.runtime_state_lock = threading.RLock()
    application.state.instance_token = None
    application.state.active_sockets = active_sockets
    application.state.passive_config_sockets = passive_config_sockets
    application.state.shutdown_active_sockets = shutdown_active_sockets
    lifecycle_lock = asyncio.Lock()
    patch_worker.bind_publisher(manager.publish_patch_event)
    summary_worker.bind_publisher(manager.publish_summary_event)
    last_config_engine_states: dict[str, str] = {}

    async def _broadcast_passive_config_event(event: dict[str, Any]) -> None:
        async with config_socket_lock:
            for config_socket in tuple(passive_config_sockets):
                try:
                    await asyncio.wait_for(
                        config_socket.send_json(event),
                        timeout=0.25,
                    )
                except Exception:
                    passive_config_sockets.discard(config_socket)
                    try:
                        await asyncio.wait_for(config_socket.close(), timeout=0.1)
                    except Exception:
                        pass

    def _engine_generation(channel: str) -> int:
        controller = manager.controller(channel)
        generation = getattr(controller, "generation", None)
        if isinstance(generation, int) and not isinstance(generation, bool):
            return max(0, generation)
        return manager.channel_generation(channel)

    def _safe_engine_states_snapshot() -> dict[str, dict[str, Any]]:
        states: dict[str, dict[str, Any]] = {}
        for channel in SUPPORTED_CHANNELS:
            raw = dict(manager.current_state_event(channel))
            if "session_generation" not in raw:
                raw["session_generation"] = _engine_generation(channel)
            states[channel] = _safe_engine_state_payload(channel, raw)
        return states

    async def _broadcast_config_engine_state(
        channel: str,
        event: dict[str, Any],
    ) -> None:
        if event.get("type") != "engine_state":
            return
        snapshot = dict(event)
        if "session_generation" not in snapshot:
            snapshot["session_generation"] = _engine_generation(channel)
        safe_event = _safe_engine_state_payload(channel, snapshot)
        signature = json.dumps(
            safe_event,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if last_config_engine_states.get(channel) == signature:
            return
        last_config_engine_states[channel] = signature
        await _broadcast_passive_config_event(safe_event)

    async def _emit_main_engine_state(
        state: str,
        reason: str,
        *,
        close_pending: bool = False,
    ) -> None:
        event: dict[str, Any] = {
            "type": "engine_state",
            "state": state,
            "health_status": state,
            "reason": reason,
            "channel": "main",
            "session_generation": _engine_generation("main"),
            "phase": state,
        }
        if close_pending:
            event["close_pending"] = True
        try:
            await manager.publish_event("main", event)
        except Exception:
            return

    manager.add_event_listener(_broadcast_config_engine_state)

    async def _restart_audio_capture_for_active_session() -> dict[str, Any]:
        if (
            runtime is None
            or manager.total_active_clients() == 0
        ):
            return {"ok": True, "status": "unchanged"}

        try:
            if runtime.is_running:
                stop_error = await _stop_audio_runtime(runtime)
                application.state.audio_stop_error = stop_error
                if stop_error is not None:
                    return {
                        "ok": False,
                        "status": "audio_restart_failed",
                        "error": stop_error,
                        "hint": "检查音频设备和权限后重试。",
                    }
            await asyncio.to_thread(runtime.start)
            application.state.audio_stop_error = None
            snapshot = runtime.diagnostics_snapshot()
            details = snapshot.get("backend_details")
            if isinstance(details, dict) and details.get("state") == "degraded":
                failed_sources = details.get("failed_sources")
                sources = details.get("sources")
                status = "audio_source_degraded"
                if isinstance(failed_sources, list) and isinstance(sources, dict):
                    for source in failed_sources:
                        source_details = sources.get(source)
                        if not isinstance(source_details, dict):
                            continue
                        candidate = source_details.get("error_code")
                        if isinstance(candidate, str) and candidate:
                            status = candidate
                            break
                return {
                    "ok": False,
                    "status": status,
                    "hint": "部分音频源未启动；请检查对应设备后重试。",
                }
        except AudioDeviceError as error:
            return {
                "ok": False,
                "status": error.code,
                "hint": error.hint,
            }
        except Exception:
            return {
                "ok": False,
                "status": "audio_restart_failed",
                "hint": "检查音频设备和权限后重试。",
            }
        return {"ok": True, "status": "restarted"}

    def _overlay_status_snapshot() -> dict[str, Any]:
        control_url = application.state.overlay_control_url
        process_running = _overlay_process_running(application)
        return {
            "ok": True,
            "service": SERVICE_ID,
            "running": bool(process_running or control_url),
            "visible": bool(application.state.overlay_visible),
            "realtime_enabled": bool(application.state.realtime_enabled),
            "gate_active": bool(application.state.overlay_gate_active),
            "stop_error": application.state.overlay_stop_error,
            "registered": bool(control_url),
            "control_url": control_url or "",
            "binary_available": overlay_path is not None,
            "fallback_url": "/hud?fallback=browser",
        }

    def _overlay_status_event() -> dict[str, Any]:
        return {
            "type": "overlay_status",
            "overlay": _overlay_status_snapshot(),
        }

    async def _broadcast_overlay_status() -> None:
        event = _overlay_status_event()
        await _broadcast_passive_config_event(event)

    async def _close_main_clients(reason: str) -> None:
        clients = tuple(manager.connected_clients.get("main", ()))
        if not clients:
            return
        del reason

        async def close_client(client: Any) -> None:
            manager.disconnect_client("main", client)
            active_sockets.discard(client)
            try:
                await asyncio.wait_for(client.close(code=1000), timeout=0.25)
            except Exception:
                pass

        await asyncio.gather(
            *(close_client(client) for client in clients),
            return_exceptions=True,
        )

    async def _stop_main_realtime(reason: str) -> bool:
        errors: list[str] = []
        async with lifecycle_lock:
            application.state.realtime_enabled = False
            application.state.overlay_stop_error = None
            manager.paused = True
            controller = manager.controller("main")
            prepare_stop = getattr(controller, "prepare_stop", None)
            if callable(prepare_stop):
                prepare_stop(reason)
            await _emit_main_engine_state("stopping", reason)
            await _close_main_clients(reason)
            if controller is not None:
                try:
                    await asyncio.wait_for(
                        controller.stop(),
                        timeout=ENGINE_CLOSE_TIMEOUT_SECONDS + 0.25,
                    )
                except asyncio.TimeoutError:
                    errors.append("controller:TimeoutError")
                    mark_timeout = getattr(controller, "mark_close_timeout", None)
                    if callable(mark_timeout):
                        mark_timeout()
                    await _emit_main_engine_state(
                        "error",
                        "engine_close_timeout",
                        close_pending=True,
                    )
                except Exception as error:
                    errors.append(f"controller:{type(error).__name__}")
                    await _emit_main_engine_state(
                        "error",
                        "engine_close_failed",
                    )
            if runtime is not None:
                stop_error = await _stop_audio_runtime(runtime)
                application.state.audio_stop_error = stop_error
                if stop_error is not None:
                    errors.append(stop_error)
            try:
                await manager.deactivate_channel_if_idle("main")
            except Exception as error:
                errors.append(f"manager:{type(error).__name__}")
            if not errors:
                await _emit_main_engine_state("idle", "session_stopped")
        if errors:
            application.state.overlay_stop_error = ",".join(errors)
        return not errors

    async def _show_overlay_control(control_url: str) -> bool:
        application.state.overlay_gate_active = True
        application.state.realtime_enabled = True
        application.state.overlay_stop_error = None
        manager.paused = False
        shown = await asyncio.to_thread(
            _overlay_control_request,
            control_url,
            "show",
        )
        application.state.overlay_visible = shown
        if shown:
            application.state.realtime_enabled = True
            manager.paused = False
        else:
            await _stop_main_realtime("overlay_show_failed")
        await _broadcast_overlay_status()
        return shown

    def qwen_factory(
        *,
        source_lang: str,
        target_lang: str,
        model: str,
        event_callback: Any,
        window_id: str = "",
        channel_id: str = "",
        **_kwargs: Any,
    ) -> QwenRealtimeAdapter:
        settings = store().load_settings()
        configured_url = store().get_env_value("QWEN_REALTIME_WS_URL")
        configured_url = configured_url or DEFAULT_QWEN_WS_URL
        workspace_id = (
            str(settings.get("workspace_id", "")).strip()
            or store().get_env_value("WORKSPACE_ID")
            or store().get_env_value("DASHSCOPE_WORKSPACE_ID")
        )
        return QwenRealtimeAdapter(
            api_key=store().get_api_key(),
            source_lang=source_lang,
            target_lang=target_lang,
            workspace_id=workspace_id,
            ws_url=configured_url,
            model=model,
            window_id=window_id,
            channel_id=channel_id,
            event_callback=event_callback,
            corpus_phrases=glossary().get_budgeted_corpus_phrases(
                source_lang=source_lang,
                target_lang=target_lang,
            ),
            hotwords=[],
        )

    def openai_factory(*, event_callback: Any, **_kwargs: Any) -> OpenAICompatibleAdapter:
        return OpenAICompatibleAdapter(event_callback=event_callback)

    def aidge_bidirectional_factory(
        *, event_callback: Any, window_id: str = "main", channel_id: str = "main", **_kwargs: Any
    ) -> AidgeBidirectionalAdapter:
        return AidgeBidirectionalAdapter(
            access_key_id=store().get_env_value("ALIBABA_CLOUD_ACCESS_KEY_ID"),
            access_key_secret=store().get_env_value("ALIBABA_CLOUD_ACCESS_KEY_SECRET"),
            event_callback=event_callback,
            window_id=window_id,
            channel_id=channel_id,
        )

    engine_registry.register("qwen", qwen_factory)
    engine_registry.register("openai_compatible", openai_factory)
    engine_registry.register("aidge_bidirectional", aidge_bidirectional_factory)

    def engine_factory(channel: str) -> Any:
        settings = store().load_settings()
        provider = str(settings.get("active_provider") or settings.get("provider") or "qwen")
        target_lang = (
            "en"
            if channel == "en"
            else "zh"
            if channel == "zh"
            else str(settings.get("target_lang") or "zh")
        )
        source_lang = str(settings.get("source_lang") or "auto")
        model = str(settings.get("active_model") or settings.get("model"))
        generation = manager.channel_generation(channel)

        def on_engine_event(event: dict[str, Any]) -> None:
            manager.publish_from_thread(channel, event, generation=generation)

        return engine_registry.create_engine(
            provider,
            source_lang=source_lang,
            target_lang=target_lang,
            model=model,
            window_id=channel,
            channel_id=channel,
            event_callback=on_engine_event,
        )

    for channel in SUPPORTED_CHANNELS:
        controller = SessionController(
            channel=channel,
            manager=manager,
            engine_factory=lambda channel_name=channel: engine_factory(channel_name),
            close_timeout_seconds=ENGINE_CLOSE_TIMEOUT_SECONDS,
        )
        manager.register_controller(channel, controller)
    manager.set_channel_languages(
        "main",
        str(initial_settings.get("source_lang") or "auto"),
        str(initial_settings.get("target_lang") or "zh"),
    )

    def persist_runtime_state() -> bool:
        state_path = getattr(application.state, "runtime_state_path", None)
        instance_token = getattr(application.state, "instance_token", None)
        if state_path is None or not instance_token:
            return False
        path = Path(state_path)
        with application.state.runtime_state_lock:
            return write_runtime_state(
                path,
                pid=os.getpid(),
                port=int(application.state.port),
                project_root=root,
                frontend_fingerprint=frontend_digest,
                overlay_control_url=application.state.overlay_control_url,
                instance_token=str(instance_token),
                require_matching=True,
            )

    @application.get("/api/health")
    def health(fast: bool = False) -> dict[str, Any]:
        config = store()
        if fast:
            audio_backend, devices, audio_error = "skipped", [], None
        else:
            audio_backend, devices, audio_error = _health_audio()
        audio_diagnostics = _audio_diagnostics_snapshot(runtime)
        correction_diagnostics = _correction_diagnostics_snapshot(patch_worker)
        engine_states = {
            channel: manager.current_state_event(channel) for channel in SUPPORTED_CHANNELS
        }
        engine_diagnostics = {
            channel: manager.engine_diagnostics_snapshot(channel)
            for channel in SUPPORTED_CHANNELS
        }
        return {
            "status": "ok",
            "service": SERVICE_ID,
            "pid": os.getpid(),
            "instance_token": getattr(application.state, "instance_token", None) or "",
            "project_root": str(root),
            "frontend_fingerprint": frontend_digest,
            "fast": fast,
            "port": int(application.state.port),
            "python_version": sys.version.split()[0],
            "audio_backend": audio_backend,
            "audio_devices": devices,
            "audio_error": audio_error,
            "audio_diagnostics": audio_diagnostics,
            "correction_diagnostics": correction_diagnostics,
            "engine_diagnostics": engine_diagnostics,
            "audio_stop_error": application.state.audio_stop_error,
            "env_exists": config.env_path.is_file(),
            "needs_setup": config.needs_setup,
            "key_mask": config.key_mask,
            "engine_states": engine_states,
            "permission_hint": (
                "请在设置页填写有效的 DASHSCOPE_API_KEY。"
                if config.needs_setup
                else ""
            ),
        }

    @application.post("/api/overlay/register")
    async def overlay_register(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        try:
            control_url = normalize_overlay_control_url(payload.get("control_url"))
        except ValueError as error:
            return JSONResponse(status_code=400, content={"error": str(error)})
        visible = payload.get("visible") is True
        existing_control_url = application.state.overlay_control_url
        if existing_control_url == control_url:
            stopped = True
            if not application.state.realtime_enabled:
                manager.paused = True
                stopped = await _stop_main_realtime("realtime_disabled")
            await _broadcast_overlay_status()
            return JSONResponse(
                status_code=200 if stopped else 503,
                content={
                    "ok": stopped,
                    "registered": True,
                    "control_url": control_url,
                    "visible": bool(application.state.overlay_visible),
                    "realtime_enabled": bool(application.state.realtime_enabled),
                    "stop_error": application.state.overlay_stop_error,
                },
            )
        application.state.overlay_control_url = control_url
        application.state.overlay_visible = visible
        application.state.overlay_gate_active = True
        application.state.realtime_enabled = visible
        if visible:
            application.state.overlay_stop_error = None
        manager.paused = not visible
        stopped = True
        if not visible:
            stopped = await _stop_main_realtime("realtime_disabled")
        await asyncio.to_thread(persist_runtime_state)
        await _broadcast_overlay_status()
        return JSONResponse(
            status_code=200 if stopped else 503,
            content={
                "ok": stopped,
                "registered": True,
                "control_url": control_url,
                "visible": visible,
                "realtime_enabled": visible,
                "stop_error": application.state.overlay_stop_error,
            }
        )

    async def _overlay_status_payload() -> dict[str, Any]:
        process_running = _overlay_process_running(application)
        control_url = application.state.overlay_control_url
        control_health: dict[str, Any] | None = None
        if control_url:
            try:
                control_health = await asyncio.wait_for(
                    asyncio.to_thread(
                        _overlay_control_health,
                        control_url,
                        timeout=0.2,
                    ),
                    timeout=0.3,
                )
            except asyncio.TimeoutError:
                control_health = None
        control_healthy = control_health is not None
        if control_health is not None:
            native_visible = bool(control_health["visible"])
            application.state.overlay_visible = native_visible
            if application.state.overlay_gate_active:
                application.state.realtime_enabled = native_visible
                manager.paused = not native_visible
                runtime_active = runtime is not None and runtime.is_running
                if not native_visible and (
                    manager.active_client_count("main") > 0 or runtime_active
                ):
                    await _stop_main_realtime("overlay_hidden")
        elif control_url and application.state.overlay_gate_active:
            application.state.realtime_enabled = False
            manager.paused = True
            runtime_active = runtime is not None and runtime.is_running
            if manager.active_client_count("main") > 0 or runtime_active:
                await _stop_main_realtime("overlay_control_unavailable")
        if (
            control_url
            and not control_healthy
            and not process_running
            and application.state.overlay_control_url == control_url
        ):
            application.state.overlay_control_url = None
            application.state.overlay_visible = False
            if application.state.overlay_gate_active:
                application.state.realtime_enabled = False
                manager.paused = True
            await asyncio.to_thread(persist_runtime_state)
        return _overlay_status_snapshot()

    @application.get("/api/overlay/status")
    async def overlay_status() -> dict[str, Any]:
        async with application.state.overlay_launch_lock:
            return await _overlay_status_payload()

    @application.post("/api/overlay/launch")
    async def overlay_launch() -> JSONResponse:
        async with application.state.overlay_launch_lock:
            control_url = application.state.overlay_control_url
            control_healthy = bool(
                control_url
                and await asyncio.to_thread(
                    _overlay_control_request,
                    control_url,
                    "health",
                    method="GET",
                    timeout=0.35,
                )
            )
            if control_url and control_healthy:
                shown = await _show_overlay_control(control_url)
                return JSONResponse(
                    status_code=200 if shown else 502,
                    content={
                        "ok": shown,
                        "action": "shown" if shown else "control_failed",
                        "running": True,
                        "visible": shown,
                        "realtime_enabled": application.state.realtime_enabled,
                        "control_url": control_url,
                    },
                )

            if control_url:
                await _stop_main_realtime("overlay_control_unavailable")
                application.state.overlay_control_url = None
                application.state.overlay_visible = False
                await asyncio.to_thread(persist_runtime_state)

            if _overlay_process_running(application):
                for _attempt in range(10):
                    await asyncio.sleep(0.05)
                    registered_url = application.state.overlay_control_url
                    if registered_url and await asyncio.to_thread(
                        _overlay_control_request,
                        registered_url,
                        "health",
                        method="GET",
                        timeout=0.2,
                    ):
                        shown = await _show_overlay_control(registered_url)
                        return JSONResponse(
                            content={
                                "ok": shown,
                                "action": "shown" if shown else "starting",
                                "running": True,
                                "visible": shown,
                                "realtime_enabled": application.state.realtime_enabled,
                                "control_url": registered_url,
                            }
                        )
                await _broadcast_overlay_status()
                return JSONResponse(
                    content={
                        "ok": True,
                        "action": "starting",
                        "running": True,
                        "visible": False,
                        "realtime_enabled": False,
                        "control_url": "",
                    }
                )

            if overlay_path is None:
                if application.state.overlay_gate_active:
                    await _stop_main_realtime("overlay_binary_unavailable")
                await _broadcast_overlay_status()
                return JSONResponse(
                    content={
                        "ok": True,
                        "action": "browser_fallback",
                        "running": False,
                        "visible": False,
                        "binary_available": False,
                        "fallback_url": "/hud?fallback=browser",
                    }
                )

            actual_port = int(application.state.port)
            if not 1 <= actual_port <= 65_535:
                await _stop_main_realtime("backend_port_unavailable")
                await _broadcast_overlay_status()
                return JSONResponse(
                    status_code=409,
                    content={"error": "backend_port_unavailable"},
                )
            environment = os.environ.copy()
            environment["HARRY_ATTACH_BACKEND_URL"] = (
                f"http://{OVERLAY_CONTROL_HOST}:{actual_port}"
            )
            environment["HARRY_OWNER_PID"] = str(os.getpid())
            instance_token = getattr(application.state, "instance_token", None)
            if instance_token:
                environment["HARRY_INSTANCE_TOKEN"] = str(instance_token)
            environment["HARRY_NO_OPEN_SETTINGS"] = "1"
            try:
                process = subprocess.Popen(
                    [str(overlay_path)],
                    cwd=str(root),
                    env=environment,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                await _stop_main_realtime("overlay_launch_failed")
                await _broadcast_overlay_status()
                return JSONResponse(
                    status_code=500,
                    content={"error": "overlay_launch_failed"},
                )
            with application.state.overlay_process_lock:
                application.state.overlay_process = process

            deadline = asyncio.get_running_loop().time() + 1.5
            while asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.05)
                registered_url = application.state.overlay_control_url
                if not registered_url:
                    continue
                if await asyncio.to_thread(
                    _overlay_control_request,
                    registered_url,
                    "health",
                    method="GET",
                    timeout=0.2,
                ):
                    shown = await _show_overlay_control(registered_url)
                    return JSONResponse(
                        content={
                            "ok": shown,
                            "action": "shown" if shown else "starting",
                            "running": True,
                            "visible": shown,
                            "realtime_enabled": application.state.realtime_enabled,
                            "binary_available": True,
                            "control_url": registered_url,
                        }
                    )
            await _broadcast_overlay_status()
            return JSONResponse(
                content={
                    "ok": True,
                    "action": "starting",
                    "running": True,
                    "visible": False,
                    "realtime_enabled": False,
                    "binary_available": True,
                }
            )

    @application.post("/api/overlay/hide")
    async def overlay_hide() -> JSONResponse:
        async with application.state.overlay_launch_lock:
            control_url = application.state.overlay_control_url
            application.state.overlay_gate_active = True
            application.state.realtime_enabled = False
            stopped = await _stop_main_realtime("realtime_disabled")
            if not control_url:
                application.state.overlay_visible = False
                await _broadcast_overlay_status()
                return JSONResponse(
                    status_code=200 if stopped else 503,
                    content={
                        "ok": stopped,
                        "action": "not_running",
                        "running": False,
                        "visible": False,
                        "realtime_enabled": False,
                        "stop_error": application.state.overlay_stop_error,
                    }
                )
            hidden = await asyncio.to_thread(
                _overlay_control_request,
                control_url,
                "hide",
            )
            if hidden:
                application.state.overlay_visible = False
            await _broadcast_overlay_status()
            if not hidden:
                status_code = 502
                action = "control_failed"
            elif not stopped:
                status_code = 503
                action = "stop_failed"
            else:
                status_code = 200
                action = "hidden"
            return JSONResponse(
                status_code=status_code,
                content={
                    "ok": hidden and stopped,
                    "action": action,
                    "running": True,
                    "visible": False if hidden else application.state.overlay_visible,
                    "realtime_enabled": False,
                    "stop_error": application.state.overlay_stop_error,
                    "control_url": control_url,
                },
            )

    @application.get("/api/audio/devices")
    async def audio_devices() -> dict[str, Any]:
        probe, probe_error = await _probe_system_audio_bounded()
        if probe is None:
            timed_out = probe_error is None
            return {
                "backend": (
                    "soundcard+sounddevice"
                    if sys.platform == "win32"
                    else "sounddevice"
                ),
                "status": "probe_timeout" if timed_out else "unavailable",
                "loopback_available": False,
                "loopback_devices": [],
                "input_devices": [],
                "hint": (
                    "音频设备探测超时，请检查音频驱动后重试。"
                    if timed_out
                    else "音频设备探测失败，请检查设备与权限后重试。"
                ),
            }
        return {
            "backend": probe.backend,
            "status": probe.status,
            "loopback_available": probe.loopback_available,
            "loopback_devices": probe.loopback_devices,
            "input_devices": probe.input_devices,
            "hint": probe.hint,
        }

    @application.post("/api/audio/input")
    async def select_audio_input(request: Request) -> dict[str, Any]:
        try:
            payload = await request.json()
        except Exception:
            return {"ok": False, "status": "invalid_json"}
        mode = payload.get("mode") if isinstance(payload, dict) else None
        if not isinstance(mode, str) or mode not in AUDIO_INPUT_MODES:
            return {"ok": False, "status": "invalid_mode"}
        probe, probe_error = await _probe_system_audio_bounded()
        async with lifecycle_lock:
            settings = store().update_settings({"audio_input": mode})
            manager.set_audio_source(mode)
            capture_restart = await _restart_audio_capture_for_active_session()
            await _broadcast_config_update(settings)

        capture_ok = isinstance(capture_restart, dict) and capture_restart.get("ok") is True
        capture_status = (
            str(capture_restart.get("status") or "")
            if isinstance(capture_restart, dict)
            else ""
        )
        capture_hint = (
            str(capture_restart.get("hint") or "")
            if isinstance(capture_restart, dict)
            else ""
        )
        capture_started = capture_ok and capture_status == "restarted"

        if not capture_ok:
            status = capture_status or "audio_restart_failed"
            hint = capture_hint or "音频采集启动失败，请检查设备后重试。"
            ok = False
        elif mode != "microphone" and capture_started:
            status = "available"
            hint = ""
            ok = True
        elif probe is None:
            timed_out = probe_error is None
            status = "probe_timeout" if timed_out else "unavailable"
            hint = (
                "音频设备探测超时，模式已保存；请检查音频驱动后重试。"
                if timed_out
                else "音频设备探测失败，模式已保存；请检查设备与权限后重试。"
            )
            ok = mode == "microphone"
        else:
            status = probe.status
            hint = probe.hint
            ok = mode == "microphone" or probe.status == "available"

        return {
            "ok": ok,
            "status": status,
            "channel_b_status": "available" if status == "available" else status,
            "system_audio_idle": mode != "microphone" and not capture_started,
            "hint": hint,
            "settings": settings,
            "capture_restart": capture_restart,
        }

    @application.get("/api/config")
    def get_config() -> dict[str, Any]:
        payload = store().public_config()
        payload["provider_catalog"] = engine_registry.get_catalog()
        payload["engine_states"] = {
            channel: manager.current_state_event(channel) for channel in SUPPORTED_CHANNELS
        }
        return payload

    @application.get("/api/summary")
    def get_summary() -> dict[str, Any]:
        if summary_worker.settings.enabled is not True:
            return {
                "enabled": False,
                "pinned": [],
                "archived": [],
            }
        return summary_worker.snapshot()

    @application.post("/api/summary/refresh")
    async def refresh_summary() -> JSONResponse:
        if summary_worker.settings.enabled is not True:
            return JSONResponse(
                status_code=409,
                content={"error": "summary_disabled"},
            )
        return JSONResponse(content=await summary_worker.refresh())

    @application.post("/api/session/save")
    async def save_session(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"error": "session_payload_required"})
        try:
            result = await asyncio.to_thread(session_persistence.save, payload)
        except ValueError as error:
            return JSONResponse(status_code=400, content={"error": str(error)})
        return JSONResponse(content=result)

    @application.post("/api/sessions/{session_id}")
    async def save_session_compat(session_id: str, request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"error": "session_payload_required"})
        payload = {**payload, "id": session_id}
        try:
            result = await asyncio.to_thread(session_persistence.save, payload)
        except ValueError as error:
            return JSONResponse(status_code=400, content={"error": str(error)})
        return JSONResponse(content=result)

    @application.get("/api/sessions/{session_id}")
    async def get_session(session_id: str) -> JSONResponse:
        try:
            payload = await asyncio.to_thread(session_persistence.load, session_id)
        except FileNotFoundError:
            return JSONResponse(status_code=404, content={"error": "session_not_found"})
        except ValueError as error:
            return JSONResponse(status_code=400, content={"error": str(error)})
        return JSONResponse(content=payload)

    @application.get("/api/session/latest")
    async def get_latest_session() -> dict[str, Any]:
        payload = await asyncio.to_thread(session_persistence.latest)
        return {"ok": True, "session": payload}

    @application.get("/api/export")
    async def export_session(session_id: str, format: str = "md") -> Response:
        try:
            result = await asyncio.to_thread(
                session_persistence.export,
                session_id,
                format,
            )
        except FileNotFoundError:
            return JSONResponse(status_code=404, content={"error": "session_not_found"})
        except ValueError as error:
            return JSONResponse(status_code=400, content={"error": str(error)})
        return Response(
            content=result.content,
            media_type=result.media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{result.filename}"',
                "Cache-Control": "no-store",
            },
        )

    def _config_event(settings: dict[str, Any]) -> dict[str, Any]:
        return {
            "type": "config_updated",
            "settings": settings,
            "needs_setup": store().needs_setup,
            "key_mask": store().key_mask,
            "aidge_credentials": store().alibaba_credentials_status(),
            "engine_states": _safe_engine_states_snapshot(),
        }

    async def _broadcast_config_update(settings: dict[str, Any]) -> None:
        event = _config_event(settings)
        await _broadcast_passive_config_event(event)
        for channel in SUPPORTED_CHANNELS:
            await manager.broadcast_to_channel(channel, event)

    @application.get("/api/glossary/packs")
    def glossary_packs() -> dict[str, Any]:
        return glossary().get_packs()

    @application.post("/api/glossary/packs/{pack_id}/toggle")
    async def toggle_glossary_pack(pack_id: str, request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        enabled = payload.get("enabled") if isinstance(payload, dict) else None
        if not isinstance(enabled, bool):
            return JSONResponse(status_code=400, content={"error": "enabled_required"})
        try:
            result = await asyncio.to_thread(glossary().toggle_pack, pack_id, enabled)
        except PermissionError:
            return JSONResponse(status_code=403, content={"error": "locked_pack"})
        except KeyError:
            return JSONResponse(status_code=404, content={"error": "pack_not_found"})
        except GlossaryPersistError as error:
            return JSONResponse(
                status_code=500,
                content={"error": "glossary_persist_failed", "detail": str(error)},
            )
        return JSONResponse(content=result)

    @application.get("/api/glossary/terms/active")
    def glossary_terms(
        category: str = "all",
        scope: str = "all",
        pack_id: str = "",
        q: str = "",
        limit: int = 100,
        offset: int = 0,
    ) -> Any:
        if category not in {"all", *QUERY_CATEGORIES}:
            return JSONResponse(
                status_code=400,
                content={"error": "invalid_category"},
            )
        return glossary().get_active_terms(
            category=category,
            scope=scope,
            pack_id=pack_id,
            query=q,
            limit=limit,
            offset=offset,
        )

    @application.get("/api/glossary/session")
    def glossary_session_list() -> dict[str, Any]:
        items = glossary().list_session_terms()
        return {
            "items": items,
            "count": len(items),
            "quota": glossary().get_quota_status(),
        }

    @application.post("/api/glossary/session/add")
    async def glossary_session_add(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"error": "invalid_json"})

        source = str(payload.get("source") or "").strip()
        target = str(payload.get("target") or "").strip()
        expr = str(payload.get("expr") or "").strip()
        if expr and (not source or not target):
            for separator in ("=>", "->", "=", "：", ":"):
                if separator in expr:
                    left, right = expr.split(separator, 1)
                    source = left.strip()
                    target = right.strip()
                    break

        bucket = str(payload.get("bucket") or "terms_trans")
        lang_key = str(payload.get("lang_key") or payload.get("direction") or "")
        direction = payload.get("direction")

        started = time.perf_counter()
        try:
            entry = glossary().add_session_term(
                source,
                target,
                bucket=bucket,
                lang_key=lang_key,
                direction=str(direction) if direction is not None else None,
            )
        except ValueError as error:
            return JSONResponse(status_code=400, content={"error": str(error)})
        elapsed_ms = (time.perf_counter() - started) * 1_000

        pushed = await asyncio.to_thread(
            manager.push_glossary_update,
            glossary(),
            bucket=entry.bucket,
            lang_key=entry.lang_key,
        )
        session_pool = getattr(application.state, "session_pool", None)
        if session_pool is not None:
            pushed.extend(
                await asyncio.to_thread(
                    session_pool.push_glossary_update,
                    glossary(),
                    bucket=entry.bucket,
                    lang_key=entry.lang_key,
                )
            )
        return JSONResponse(
            content={
                "ok": True,
                "item": entry.as_item(),
                "session_items": glossary().list_session_terms(),
                "pushed_channels": pushed,
                "elapsed_ms": round(elapsed_ms, 3),
                "quota": glossary().get_quota_status(),
            }
        )

    @application.post("/api/glossary/promote-term")
    async def glossary_promote_term(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"error": "invalid_json"})

        source = str(payload.get("source") or "").strip()
        raw_target = payload.get("target")
        target = str(raw_target).strip() if raw_target is not None else None
        bucket = str(payload.get("bucket") or "terms_trans")
        lang_key = str(payload.get("lang_key") or payload.get("direction") or "")
        direction = payload.get("direction")

        try:
            promoted = await asyncio.to_thread(
                glossary().promote_term,
                source,
                target,
                bucket=bucket,
                lang_key=lang_key,
                direction=str(direction) if direction is not None else None,
            )
        except ValueError as error:
            return JSONResponse(status_code=400, content={"error": str(error)})
        except KeyError:
            return JSONResponse(status_code=404, content={"error": "session_term_not_found"})
        except GlossaryPersistError as error:
            return JSONResponse(
                status_code=500,
                content={"error": "glossary_persist_failed", "detail": str(error)},
            )
        return JSONResponse(
            content={
                "ok": True,
                "item": promoted.as_item(),
                "session_items": glossary().list_session_terms(),
                "quota": glossary().get_quota_status(),
            }
        )

    @application.post("/api/glossary/session/clear")
    async def glossary_session_clear() -> JSONResponse:
        cleared = glossary().clear_session()
        pushed = await asyncio.to_thread(manager.push_glossary_update, glossary())
        session_pool = getattr(application.state, "session_pool", None)
        if session_pool is not None:
            pushed.extend(
                await asyncio.to_thread(session_pool.push_glossary_update, glossary())
            )
        return JSONResponse(
            content={
                "ok": True,
                "cleared": cleared,
                "session_items": [],
                "pushed_channels": pushed,
                "quota": glossary().get_quota_status(),
            }
        )

    @application.put("/api/config")
    async def put_config(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        patch = payload.get("settings", payload) if isinstance(payload, dict) else None
        if not isinstance(patch, dict):
            return JSONResponse(status_code=400, content={"error": "settings_required"})
        if "audio_input" in patch:
            audio_input = patch["audio_input"]
            if not isinstance(audio_input, str) or audio_input not in AUDIO_INPUT_MODES:
                return JSONResponse(
                    status_code=400,
                    content={"error": "invalid_audio_input"},
                )
        async with lifecycle_lock:
            before = store().load_settings()
            provider = str(
                patch.get("active_provider")
                or patch.get("provider")
                or before.get("active_provider")
                or "qwen"
            )
            source_lang = str(
                patch.get("source_lang") or before.get("source_lang") or "auto"
            )
            target_lang = str(
                patch.get("target_lang") or before.get("target_lang") or "zh"
            )
            try:
                engine_registry.validate_language_pair(
                    provider,
                    source_lang,
                    target_lang,
                )
            except UnsupportedLanguagePairError as error:
                return JSONResponse(status_code=400, content=error.as_dict())
            try:
                settings = store().update_settings(patch)
            except ValueError as error:
                return JSONResponse(status_code=400, content={"error": str(error)})
            glossary_store.set_corpus_policy(
                enabled=bool(settings.get("glossary_enabled", True)),
                wire_budget_bytes=int(
                    settings.get("glossary_wire_budget_bytes", 4096)
                ),
            )
            manager.set_audio_source(
                str(settings.get("audio_input") or "microphone")
            )
            manager.set_channel_languages(
                "main",
                str(settings.get("source_lang") or "auto"),
                str(settings.get("target_lang") or "zh"),
            )
            await patch_worker.apply_settings(settings)
            await manager.apply_summary_settings(summary_worker, settings)
            runtime_keys = {
                "active_provider",
                "active_model",
                "provider",
                "model",
                "source_lang",
                "target_lang",
                "workspace_id",
            }
            runtime_changed = any(
                before.get(key) != settings.get(key) for key in runtime_keys
            ) or before.get("translation_mode") != settings.get("translation_mode")
            audio_capture_changed = any(
                before.get(key) != settings.get(key)
                for key in ("audio_input", "input_device", "audio_device")
            )
            glossary_policy_changed = (
                before.get("glossary_enabled") != settings.get("glossary_enabled")
                or before.get("glossary_wire_budget_bytes")
                != settings.get("glossary_wire_budget_bytes")
            )
            capture_restart = {"ok": True, "status": "unchanged"}
            if (
                (runtime_changed or audio_capture_changed)
                and manager.total_active_clients() > 0
            ):
                if audio_capture_changed:
                    capture_restart = await _restart_audio_capture_for_active_session()
                channel = manager.active_channel
                controller = manager.controller(channel) if channel else None
                if (
                    runtime_changed
                    and controller is not None
                    and manager.active_client_count(channel) > 0
                ):
                    await controller.reload_session()
            elif glossary_policy_changed and manager.total_active_clients() > 0:
                await asyncio.to_thread(manager.push_glossary_update, glossary_store)
            await _broadcast_config_update(settings)
            public = store().public_config()
        return JSONResponse(
            content={
                **public,
                "provider_catalog": engine_registry.get_catalog(),
                "audio_capture_restart": capture_restart,
            }
        )

    @application.post("/api/session/switch")
    async def switch_session(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        requested_audio = payload.get("audio_input", payload.get("audio_source"))
        audio_mode: str | None = None
        if requested_audio is not None:
            audio_mode = str(requested_audio).strip()
            if audio_mode not in AUDIO_INPUT_MODES:
                return JSONResponse(
                    status_code=400,
                    content={"error": "invalid_audio_input"},
                )
        async with lifecycle_lock:
            before = store().load_settings()
            provider = str(
                before.get("active_provider") or before.get("provider") or "qwen"
            )
            source_lang = str(
                payload.get("source_lang") or before.get("source_lang") or "auto"
            )
            target_lang = str(
                payload.get("target_lang") or before.get("target_lang") or "zh"
            )
            try:
                engine_registry.validate_language_pair(
                    provider,
                    source_lang,
                    target_lang,
                )
            except UnsupportedLanguagePairError as error:
                return JSONResponse(status_code=400, content=error.as_dict())

            settings_patch: dict[str, Any] = {
                "source_lang": source_lang,
                "target_lang": target_lang,
            }
            if audio_mode is not None:
                settings_patch["audio_input"] = audio_mode

            settings = store().update_settings(settings_patch)
            manager.set_audio_source(
                str(settings.get("audio_input") or "microphone")
            )
            manager.set_channel_languages("main", source_lang, target_lang)
            capture_restart = {"ok": True, "status": "unchanged"}
            if before.get("audio_input") != settings.get("audio_input"):
                capture_restart = await _restart_audio_capture_for_active_session()
            channel_b_status = "idle"
            system_audio_idle = True
            audio_hint = ""
            if audio_mode in {"system", "both"}:
                if capture_restart.get("ok") is not True:
                    channel_b_status = str(
                        capture_restart.get("status") or "audio_restart_failed"
                    )
                    system_audio_idle = True
                    audio_hint = str(capture_restart.get("hint") or "")
                elif capture_restart.get("status") == "restarted" or (
                    runtime is not None and runtime.is_running
                ):
                    channel_b_status = "available"
                    system_audio_idle = False
                else:
                    channel_b_status = "configured"
                    system_audio_idle = True
            controller = manager.controller("main")
            if controller is not None and manager.active_client_count("main") > 0:
                await manager.activate_channel("main")
                await controller.reload_session()
            else:
                await manager.reset_channel_session_async("main")
                await manager.broadcast_to_channel(
                    "main",
                    {"type": "session_reset", "channel": "main"},
                )
            await _broadcast_config_update(settings)
            engine_state = manager.current_state_event("main")
        return JSONResponse(
            content={
                "ok": True,
                "settings": settings,
                "user_settings": settings,
                "channel_b_status": channel_b_status,
                "system_audio_idle": system_audio_idle,
                "hint": audio_hint,
                "engine_state": engine_state,
                "capture_restart": capture_restart,
            }
        )

    @application.post("/api/config/secrets")
    async def post_secret(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        if "alibaba_access_key_id" in payload or "alibaba_access_key_secret" in payload:
            try:
                store().set_alibaba_access_keys(
                    str(payload.get("alibaba_access_key_id") or ""),
                    str(payload.get("alibaba_access_key_secret") or ""),
                )
            except ValueError as error:
                return JSONResponse(status_code=400, content={"error": str(error)})
            key_mask = "已配置（不回传）" if store().alibaba_credentials_status()["ready"] else ""
        else:
            api_key = payload.get("api_key", "")
            try:
                key_mask = store().set_api_key(str(api_key))
            except ValueError as error:
                return JSONResponse(status_code=400, content={"error": str(error)})
        workspace_id = (
            str(store().load_settings().get("workspace_id", "")).strip()
            or store().get_env_value("WORKSPACE_ID")
            or store().get_env_value("DASHSCOPE_WORKSPACE_ID")
        )
        for channel in SUPPORTED_CHANNELS:
            controller = manager.controller(channel)
            engine = controller.engine if controller is not None else None
            if engine is not None:
                await asyncio.to_thread(
                    engine.update_api_key,
                    store().get_api_key(),
                    workspace_id,
                )
        await _broadcast_config_update(store().load_settings())
        return JSONResponse(
            content={
                "key_mask": key_mask,
                "api_key_masked": key_mask,
                "needs_setup": store().needs_setup,
                "aidge_credentials": store().alibaba_credentials_status(),
            }
        )

    @application.get("/api/providers/catalog")
    def provider_catalog() -> dict[str, Any]:
        return engine_registry.get_catalog()

    @application.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204)

    @application.post("/api/system/shutdown")
    def system_shutdown() -> dict[str, Any]:
        request_shutdown = getattr(application.state, "request_shutdown", None)
        if callable(request_shutdown):
            request_shutdown()
        return {"ok": True, "status": "shutting_down"}

    @application.post("/api/providers/test")
    async def provider_test(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        if not isinstance(payload, dict):
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        settings = store().load_settings()
        provider = str(payload.get("provider") or settings["active_provider"])
        source_lang = str(payload.get("source_lang") or settings["source_lang"])
        target_lang = str(payload.get("target_lang") or settings["target_lang"])
        try:
            engine_registry.validate_language_pair(provider, source_lang, target_lang)
        except UnsupportedLanguagePairError as error:
            return JSONResponse(status_code=400, content=error.as_dict())
        async with application.state.provider_test_lock:
            if provider == "aidge_bidirectional":
                credentials = store().alibaba_credentials_status()
                if not credentials["ready"]:
                    result = _aidge_missing_credentials_result(
                        list(credentials["missing_fields"])
                    )
                    status_code = 400
                else:
                    result = await asyncio.to_thread(
                        probe_aidge_bidirectional_connection,
                        access_key_id=store().get_env_value(
                            "ALIBABA_CLOUD_ACCESS_KEY_ID"
                        ),
                        access_key_secret=store().get_env_value(
                            "ALIBABA_CLOUD_ACCESS_KEY_SECRET"
                        ),
                    )
                    status_code = 200
            elif not store().key_mask:
                result = _provider_test_payload(
                    provider,
                    ok=False,
                    error_code="missing_api_key",
                    message="尚未填写有效的 API Key",
                    hint="请先保存有效的 API Key，再点击连接测试。",
                    checked_at=_provider_test_checked_at(),
                    handshake_stage="not_started",
                    missing_fields=["api_key"],
                    elapsed_ms=0.0,
                )
                status_code = 400
            else:
                result = await asyncio.to_thread(
                    probe_provider_endpoint,
                    provider=provider,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    api_key=store().get_api_key(),
                    workspace_id=str(
                        payload.get("workspace_id")
                        or settings.get("workspace_id")
                        or ""
                    ),
                    configured_url=store().get_env_value("QWEN_REALTIME_WS_URL"),
                    model=str(settings.get("active_model") or settings.get("model")),
                )
                status_code = 200
            application.state.last_connection_test = _provider_test_snapshot(result)
            content = dict(result)
            if status_code >= 400 and not content.get("error"):
                content["error"] = content.get("error_code") or "provider_test_failed"
            return JSONResponse(status_code=status_code, content=content)

    @application.get("/api/debug/aidge-bidirectional", include_in_schema=False)
    def debug_aidge_bidirectional() -> JSONResponse:
        """Hidden, read-only, secret-free diagnostics for the experimental engine."""

        current_store = store()
        settings = current_store.load_settings()
        credentials = current_store.alibaba_credentials_status()
        active_provider = str(settings.get("active_provider") or "qwen")
        source_lang = str(settings.get("source_lang") or "auto")
        target_lang = str(settings.get("target_lang") or "zh")
        try:
            engine_registry.validate_language_pair(
                "aidge_bidirectional",
                source_lang,
                target_lang,
            )
            language_pair_valid = True
        except UnsupportedLanguagePairError:
            language_pair_valid = False

        raw_engine = dict(manager.current_state_event("main"))
        engine_snapshot = _safe_engine_state_payload("main", raw_engine)
        raw_diagnostics = raw_engine.get("diagnostics")
        if isinstance(raw_diagnostics, dict):
            diagnostics: dict[str, Any] = {}
            for key in (
                "handshake_state",
                "event_count",
                "last_event_type",
                "last_event_age_ms",
                "pending_segments",
                "finish_timed_out",
            ):
                value = raw_diagnostics.get(key)
                if isinstance(value, bool):
                    diagnostics[key] = value
                elif isinstance(value, (int, float)):
                    diagnostics[key] = value
                elif isinstance(value, str):
                    diagnostics[key] = _safe_probe_token(value)
            engine_snapshot["diagnostics"] = diagnostics

        return JSONResponse(
            content={
                "schema": "harry-debug-aidge-v1",
                "captured_at": _provider_test_checked_at(),
                "provider": "aidge_bidirectional",
                "config": {
                    "active_provider": active_provider,
                    "translation_mode": str(
                        settings.get("translation_mode") or "single"
                    ),
                    "mode_active": active_provider == "aidge_bidirectional",
                    "source_lang": source_lang,
                    "target_lang": target_lang,
                    "language_pair_valid": language_pair_valid,
                    "workspace_id_configured": bool(
                        str(settings.get("workspace_id") or "").strip()
                    ),
                    "credentials": credentials,
                    "missing_fields": list(credentials["missing_fields"]),
                    "needs_setup": current_store.needs_setup,
                    "ready_for_realtime": bool(
                        active_provider == "aidge_bidirectional"
                        and credentials["ready"]
                        and language_pair_valid
                        and not current_store.needs_setup
                    ),
                },
                "engine": engine_snapshot,
                "last_connection_test": _provider_test_snapshot(
                    getattr(application.state, "last_connection_test", None)
                ),
                "routes": {
                    "config": "/api/config",
                    "save_credentials": "POST /api/config/secrets",
                    "test_connection": "POST /api/providers/test",
                    "debug_state": "GET /api/debug/aidge-bidirectional",
                },
            },
            headers={"Cache-Control": "no-store"},
        )

    @application.websocket("/ws/config")
    async def websocket_config(websocket: WebSocket) -> None:
        await websocket.accept()
        active_sockets.add(websocket)
        try:
            async with config_socket_lock:
                passive_config_sockets.add(websocket)
                await websocket.send_json(_config_event(store().load_settings()))
                await websocket.send_json(_overlay_status_event())
            while True:
                message = await websocket.receive_text()
                try:
                    event = json.loads(message)
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict) and event.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            passive_config_sockets.discard(websocket)
            active_sockets.discard(websocket)

    @application.websocket("/ws/{channel}")
    async def websocket_channel(websocket: WebSocket, channel: str) -> None:
        resolved_channel = "main" if channel == "subtitles" else channel
        if resolved_channel not in SUPPORTED_CHANNELS:
            await websocket.close(code=1003)
            return

        if (
            resolved_channel == "main"
            and application.state.overlay_gate_active
            and not application.state.realtime_enabled
        ):
            await websocket.accept()
            active_sockets.add(websocket)
            try:
                await websocket.send_json(
                    {
                        "type": "engine_state",
                        "state": "idle",
                        "reason": "realtime_disabled",
                    }
                )
                await websocket.close(code=1000)
            finally:
                active_sockets.discard(websocket)
            return

        await websocket.accept()
        active_sockets.add(websocket)
        controller = manager.controller(resolved_channel)
        skip_idle_stop = False
        try:
            async with lifecycle_lock:
                if (
                    resolved_channel == "main"
                    and application.state.overlay_gate_active
                    and not application.state.realtime_enabled
                ):
                    await websocket.send_json(
                        {
                            "type": "engine_state",
                            "state": "idle",
                            "reason": "realtime_disabled",
                        }
                    )
                    await websocket.close(code=1000)
                    return
                await manager.activate_channel(resolved_channel)
                manager.add_client(resolved_channel, websocket)
                await websocket.send_json(manager.current_state_event(resolved_channel))
                if not manager.needs_setup() and controller is not None:
                    if runtime is not None and not runtime.is_running:
                        try:
                            await asyncio.to_thread(runtime.start)
                        except AudioDeviceError as error:
                            await websocket.send_json(
                                {
                                    "type": "audio_state",
                                    "state": "error",
                                    "reason": error.code,
                                    "hint": error.hint,
                                }
                            )
                    try:
                        started = await controller.start()
                    except TimeoutError:
                        mark_timeout = getattr(
                            controller,
                            "mark_close_timeout",
                            None,
                        )
                        if callable(mark_timeout):
                            mark_timeout()
                        if not callable(
                            getattr(controller, "current_state_event", None)
                        ):
                            await _emit_main_engine_state(
                                "error",
                                "engine_close_timeout",
                                close_pending=True,
                            )
                        if getattr(controller, "close_pending", False):
                            skip_idle_stop = True
                        try:
                            await websocket.close(code=1011)
                        except Exception:
                            pass
                        return
                    except Exception:
                        await _emit_main_engine_state(
                            "error",
                            "session_start_failed",
                        )
                        try:
                            await websocket.close(code=1011)
                        except Exception:
                            pass
                        return
                    if not started:
                        await websocket.send_json(manager.current_state_event(resolved_channel))

            while True:
                message = await websocket.receive_text()
                try:
                    event = json.loads(message)
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict) and event.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            try:
                async with lifecycle_lock:
                    manager.disconnect_client(resolved_channel, websocket)
                    if controller is not None and not skip_idle_stop:
                        try:
                            await asyncio.wait_for(
                                controller.stop_if_idle(),
                                timeout=ENGINE_CLOSE_TIMEOUT_SECONDS + 0.25,
                            )
                        except asyncio.TimeoutError:
                            mark_timeout = getattr(
                                controller,
                                "mark_close_timeout",
                                None,
                            )
                            if callable(mark_timeout):
                                mark_timeout()
                            await _emit_main_engine_state(
                                "error",
                                "engine_close_timeout",
                                close_pending=True,
                            )
                        except Exception:
                            await _emit_main_engine_state(
                                "error",
                                "engine_close_failed",
                            )
                    await manager.deactivate_channel_if_idle(resolved_channel)
                    if manager.total_active_clients() == 0 and runtime is not None:
                        application.state.audio_stop_error = await _stop_audio_runtime(
                            runtime
                        )
            finally:
                active_sockets.discard(websocket)

    def page_handler(page_path: Path) -> Any:
        async def page() -> Any:
            if not page_path.is_file():
                return JSONResponse(
                    status_code=503,
                    content={
                        "error": "frontend_build_missing",
                        "message": "请先在 frontend 目录运行 npm ci && npm run build。",
                    },
                )
            return FileResponse(
                page_path,
                media_type="text/html; charset=utf-8",
                headers={
                    "Cache-Control": "no-store, max-age=0",
                    "Pragma": "no-cache",
                },
            )

        return page

    assets_path = frontend_dist / "assets"
    if assets_path.is_dir():
        application.mount(
            "/assets",
            StaticFiles(directory=assets_path),
            name="frontend-assets",
        )
    index_path = frontend_dist / "index.html"
    for route in SUPPORTED_PAGES:
        application.add_api_route(
            route,
            page_handler(index_path),
            methods=["GET"],
            include_in_schema=False,
        )

    return application


_LAZY_APP: FastAPI | None = None


def __getattr__(name: str) -> Any:
    """Create the ASGI app only when an importer explicitly requests it."""

    global _LAZY_APP
    if name != "app":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    if _LAZY_APP is None:
        _LAZY_APP = create_app()
    return _LAZY_APP


def _parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="HARRY Translate V2 Mac Sidecar")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "8000")),
        help="Preferred port; use 0 for an OS-assigned sidecar port",
    )
    parser.add_argument("--max-scan", type=int, default=21)
    parser.add_argument("--runtime-port-file", type=Path, default=DEFAULT_RUNTIME_PORT_FILE)
    parser.add_argument("--project-root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--watch-stdin", action="store_true")
    parser.add_argument("--no-audio-capture", action="store_true")
    return parser.parse_args(argv)


def _watch_stdin(
    server: uvicorn.Server,
    request_shutdown: Any | None = None,
) -> None:
    try:
        while sys.stdin.buffer.read(4096):
            pass
    except (OSError, ValueError, AttributeError):
        pass
    if callable(request_shutdown):
        request_shutdown()
    else:
        server.should_exit = True


async def run_server(arguments: argparse.Namespace) -> int:
    runtime_port_file = Path(arguments.runtime_port_file).resolve()
    runtime_state_file = runtime_port_file.with_name("runtime_state.json")
    root = Path(arguments.project_root).resolve()

    try:
        bound_socket = bind_server_socket(
            host=arguments.host,
            preferred_port=arguments.port,
            max_scan=arguments.max_scan,
        )
    except (OSError, PortBindingError, ValueError) as error:
        print(f"无法启动服务: {error}", file=sys.stderr, flush=True)
        return 2

    actual_port = int(bound_socket.getsockname()[1])
    runtime_app = create_app(root, enable_audio_capture=not arguments.no_audio_capture)
    instance_token = uuid.uuid4().hex
    runtime_app.state.port = actual_port
    runtime_app.state.runtime_state_path = runtime_state_file
    runtime_app.state.instance_token = instance_token
    store = ConfigStore(root)
    runtime_app.state.config_store = store

    config = uvicorn.Config(
        runtime_app,
        host=arguments.host,
        port=actual_port,
        log_level="warning",
        access_log=False,
        lifespan="on",
        timeout_graceful_shutdown=1.5,
    )
    server = uvicorn.Server(config)
    event_loop = asyncio.get_running_loop()
    runtime_app.state.event_loop = event_loop
    shutdown_lock = threading.Lock()
    shutdown_started = False

    async def shutdown_runtime() -> None:
        await runtime_app.state.shutdown_active_sockets()
        server.should_exit = True

    def schedule_shutdown() -> None:
        nonlocal shutdown_started
        with shutdown_lock:
            if shutdown_started:
                return
            shutdown_started = True
        asyncio.create_task(shutdown_runtime())

    def request_shutdown() -> None:
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        if event_loop.is_closed():
            server.should_exit = True
        elif current_loop is event_loop:
            schedule_shutdown()
        else:
            try:
                event_loop.call_soon_threadsafe(schedule_shutdown)
            except RuntimeError:
                server.should_exit = True

    runtime_app.state.request_shutdown = request_shutdown
    if arguments.watch_stdin:
        threading.Thread(
            target=_watch_stdin,
            args=(server, request_shutdown),
            daemon=True,
        ).start()

    def cleanup_runtime() -> None:
        state_cleared = clear_runtime_state(
            runtime_state_file,
            expected_pid=os.getpid(),
            expected_port=actual_port,
            expected_instance_token=instance_token,
        )
        if state_cleared:
            clear_runtime_port(runtime_port_file, actual_port)
        _stop_overlay_process(runtime_app)

    atexit.register(cleanup_runtime)
    previous_signal_handlers: dict[signal.Signals, Any] = {}

    def handle_signal(_signum: int, _frame: Any) -> None:
        request_shutdown()

    try:
        serve_task = asyncio.create_task(server.serve(sockets=[bound_socket]))
        startup_deadline = asyncio.get_running_loop().time() + 10
        while not server.started:
            if serve_task.done():
                await serve_task
                return 1
            if asyncio.get_running_loop().time() >= startup_deadline:
                request_shutdown()
                await serve_task
                print("Sidecar 启动超时", file=sys.stderr, flush=True)
                return 1
            await asyncio.sleep(0.01)
        if threading.current_thread() is threading.main_thread():
            for signal_name in (signal.SIGINT, signal.SIGTERM):
                previous_signal_handlers[signal_name] = signal.getsignal(signal_name)
                signal.signal(signal_name, handle_signal)
        state_published = write_runtime_state(
            runtime_state_file,
            pid=os.getpid(),
            port=actual_port,
            project_root=root,
            frontend_fingerprint=runtime_app.state.frontend_fingerprint,
            overlay_control_url=runtime_app.state.overlay_control_url,
            instance_token=instance_token,
        )
        if not state_published:
            print(
                "runtime_state.json 仍属于另一个存活实例，拒绝覆盖。",
                file=sys.stderr,
                flush=True,
            )
            request_shutdown()
            await serve_task
            return 1
        write_runtime_port(runtime_port_file, actual_port)
        ready = {
            "event": "sidecar_ready",
            "type": "sidecar_ready",
            "port": actual_port,
            "pid": os.getpid(),
            "needs_setup": store.needs_setup,
        }
        print(json.dumps(ready, ensure_ascii=False), flush=True)
        await serve_task
    finally:
        await runtime_app.state.shutdown_active_sockets()
        for signal_name, previous_handler in previous_signal_handlers.items():
            signal.signal(signal_name, previous_handler)
        cleanup_runtime()
        atexit.unregister(cleanup_runtime)
        try:
            bound_socket.close()
        except OSError:
            pass
    return 0


def main(argv: list[str] | None = None) -> int:
    arguments = _parse_arguments(argv)
    return asyncio.run(run_server(arguments))


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
