"""Mac V2 Sidecar entry point with dynamic port binding and safe setup."""

from __future__ import annotations

import argparse
import asyncio
import atexit
import hashlib
import json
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
from collections.abc import Callable, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
import urllib.request

import uvicorn
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from app.audio import AudioDeviceError, AudioPipeline, create_audio_backend
from app.audio.mixer import PcmMixer
from app.audio.pipeline import AudioFlowDiagnostics
from app.audio.device_probe import probe_system_audio
from app.bypass.patch_worker import (
    CORRECTION_MODES,
    SUPPORTED_CORRECTION_MODELS,
    PatchWorker,
)
from app.bypass.summary_worker import SummaryWorker
from app.ai_usage_guard import install_ai_usage_guard
from app.account_client import (
    SESSION_FILENAME,
    AccountGatewayClient,
    AccountGatewayError,
    AccountSessionStore,
    normalize_key_id,
    public_key_entries,
)
from app.config_store import ConfigStore
from app.engines.aidge_bidirectional import AidgeBidirectionalAdapter
from app.engines.base import EngineState
from app.engines.paraformer_qwen_mt import (
    DashScopeParaformerCodec,
    DashScopeQwenMTFlashTranslator,
    ParaformerQwenMTAdapter,
    WebSocketClientAsrTransport,
)
from app.engines import (
    EngineRegistry,
    OpenAICompatibleAdapter,
    QwenRealtimeAdapter,
    UnsupportedLanguagePairError,
    resolve_ws_url,
)
from app.glossary import GlossaryPersistError, GlossaryStore, QUERY_CATEGORIES
from app.platform_lock import exclusive_file_lock
from app.secure_io import (
    assert_safe_parent_path,
    assert_safe_regular_target,
    atomic_write_text,
    secure_file,
)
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
SERVICE_ID = "sema-translate"
OVERLAY_CONTROL_HOST = "127.0.0.1"
SUPPORTED_PAGES = ("/", "/en", "/zh", "/split", "/settings", "/hud", "/diagnostics")
IS_WINDOWS = os.name == "nt"
AUDIO_INPUT_MODES = frozenset({"microphone", "system", "both"})
AUDIO_DEVICE_PROBE_TIMEOUT_SECONDS = 7.0
AUDIO_RUNTIME_STOP_TIMEOUT_SECONDS = DEFAULT_ENGINE_CLOSE_TIMEOUT_SECONDS + 0.5
ENGINE_CLOSE_TIMEOUT_SECONDS = DEFAULT_ENGINE_CLOSE_TIMEOUT_SECONDS
ACCOUNT_BACKGROUND_SYNC_SECONDS = 20.0
WINDOWS_REFRESH_MAX_ATTEMPTS = 3
WINDOWS_REFRESH_BACKOFF_SECONDS = 0.2
WINDOWS_REFRESH_RECHECK_SECONDS = 10.0
WINDOWS_REFRESH_RECHECK_MAX_SECONDS = 30.0
OVERLAY_BINARY_CANDIDATES = (
    "src-tauri/target/debug/sema",
    "src-tauri/target/release/sema",
    "src-tauri/target/release/bundle/macos/Sema.app/Contents/MacOS/sema",
    "dist/Sema.app/Contents/MacOS/sema",
    # Legacy paths are fallback-only for a sidecar launched against an older host.
    "src-tauri/target/debug/harry-translate-mac",
    "src-tauri/target/release/harry-translate-mac",
    "src-tauri/target/release/bundle/macos/HARRY Translate.app/Contents/MacOS/harry-translate-mac",
    "dist/HARRY Translate.app/Contents/MacOS/harry-translate-mac",
)


async def _probe_system_audio_bounded() -> tuple[Any | None, BaseException | None]:
    """Run the blocking audio probe without holding up the event loop."""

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
        "provider_probe",
        "provider_probe_ready",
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
    if isinstance(reconnect_attempt, int) and not isinstance(reconnect_attempt, bool):
        payload["reconnect_attempt"] = min(max(reconnect_attempt, 0), 100_000)
    backoff_seconds = raw.get("backoff_seconds")
    if isinstance(backoff_seconds, (int, float)) and not isinstance(
        backoff_seconds, bool
    ):
        payload["backoff_seconds"] = round(
            min(max(float(backoff_seconds), 0.0), 3_600.0),
            3,
        )
    session_generation = raw.get("session_generation")
    if isinstance(session_generation, int) and not isinstance(
        session_generation, bool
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
    details_method = getattr(runtime, "diagnostics", None)
    details = details_method() if callable(details_method) else None
    snapshot.update(
        {
            "available": True,
            "status": "running" if running else "idle",
            "running": running,
            "session_generation": int(getattr(runtime, "_generation", 0) or 0),
            "session_phase": "running" if running else "idle",
            "backend": str(getattr(runtime, "_backend_name", "") or ""),
            "audio_source": str(getattr(runtime.manager, "audio_source", "") or ""),
            "stream_active": running,
        }
    )
    if isinstance(details, dict):
        snapshot["backend_details"] = details
    return snapshot


class AudioRuntime:
    """Open capture streams only while at least one subtitle client is active."""

    def __init__(
        self,
        manager: SessionManager,
        *,
        settings_provider: Callable[[], Mapping[str, Any]] | None = None,
    ) -> None:
        self.manager = manager
        self.flow_diagnostics = AudioFlowDiagnostics()
        self.pipeline = AudioPipeline(diagnostics=self.flow_diagnostics)
        self.system_pipeline = AudioPipeline(diagnostics=self.flow_diagnostics)
        self.backend: Any | None = None
        self.backends: list[Any] = []
        self.mixer: PcmMixer | None = None
        self.last_system_error: AudioDeviceError | None = None
        self.last_microphone_error: AudioDeviceError | None = None
        self._settings_provider = settings_provider
        self._lock = threading.RLock()
        self._running = False
        self._refresh_event = threading.Event()
        self._refresh_stop = threading.Event()
        self._refresh_thread: threading.Thread | None = None
        self._refresh_generation = 0
        self._refresh_error: AudioDeviceError | None = None
        self._refresh_count = 0
        self._refresh_sources: set[str] = set()
        self._refresh_sources_lock = threading.Lock()
        self._refresh_retry_at = 0.0
        self._refresh_retry_sources: set[str] = set()
        self._refresh_retry_delay = WINDOWS_REFRESH_RECHECK_SECONDS
        self._session_microphone_name = ""
        self._session_microphone_selector: Any | None = None
        self._generation = 0
        self._session_phase = "idle"
        self._backend_name = ""

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def _emit_frames(
        self,
        pipeline: AudioPipeline,
        raw_pcm: bytes,
        *,
        enable_agc: bool,
    ) -> None:
        for frame in pipeline.slice_pcm_frames(raw_pcm):
            try:
                frame = pipeline.process_frame(frame, enable_agc=enable_agc)
            except Exception as error:
                self.flow_diagnostics.record_capture_error(
                    error,
                    error_code="frame_processing_error",
                )
                continue
            self._route_frame(frame)

    def _on_audio(self, raw_pcm: bytes) -> None:
        self.flow_diagnostics.record_callback(len(raw_pcm))
        self._emit_frames(
            self.pipeline,
            raw_pcm,
            enable_agc=self.manager.audio_source != "system",
        )

    def _on_microphone_audio(self, raw_pcm: bytes) -> None:
        self._emit_frames(self.pipeline, raw_pcm, enable_agc=True)

    def _on_system_audio(self, raw_pcm: bytes) -> None:
        self._emit_frames(self.system_pipeline, raw_pcm, enable_agc=False)

    def _route_frame(self, frame: bytes) -> None:
        accepted = False
        for channel in SUPPORTED_CHANNELS:
            try:
                if self.manager.route_audio_frame(channel, frame):
                    accepted = True
            except Exception as error:
                self.flow_diagnostics.record_capture_error(
                    error,
                    error_code="route_dispatch_error",
                )
        self.flow_diagnostics.record_routed_frame(accepted=accepted)

    def _route_mixed(self, frame: bytes) -> None:
        self._route_frame(frame)

    def _on_mix_microphone(self, raw_pcm: bytes) -> None:
        self.flow_diagnostics.record_callback(len(raw_pcm))
        mixer = self.mixer
        if mixer is None:
            self._on_microphone_audio(raw_pcm)
            return
        processed = self.pipeline.process_frame(raw_pcm, enable_agc=True)
        frames = mixer.push("microphone", processed)
        self.flow_diagnostics.record_generated_frames(frames)
        for frame in frames:
            self._route_mixed(frame)

    def _on_mix_system(self, raw_pcm: bytes) -> None:
        self.flow_diagnostics.record_callback(len(raw_pcm))
        mixer = self.mixer
        if mixer is None:
            self._on_system_audio(raw_pcm)
            return
        frames = mixer.push("system", raw_pcm)
        self.flow_diagnostics.record_generated_frames(frames)
        for frame in frames:
            self._route_mixed(frame)

    def _load_settings(self) -> dict[str, Any]:
        provider = self._settings_provider
        if provider is None:
            return {}
        try:
            settings = provider()
        except Exception:
            return {}
        if isinstance(settings, Mapping):
            return dict(settings)
        return {}

    def audio_warnings(self) -> list[dict[str, Any]]:
        """Structured degradations that must reach the client.

        ``WasapiBackend._on_audio`` clears ``last_error`` on every successful
        callback, so re-enumeration degradation is reported from dedicated
        persistent fields instead.
        """

        warnings: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for source, error in (
            ("microphone", self.last_microphone_error),
            ("system", self.last_system_error),
        ):
            if error is None:
                continue
            key = (source, error.code)
            if key in seen:
                continue
            seen.add(key)
            warnings.append({"source": source, **error.as_dict()})
        with self._lock:
            backends = list(self.backends)
            refresh_error = self._refresh_error
        if refresh_error is not None:
            key = ("system", refresh_error.code)
            if key not in seen:
                seen.add(key)
                warnings.append({"source": "system", **refresh_error.as_dict()})
        for backend in backends:
            for source, attr in (
                ("microphone", "input_reenumeration_error"),
                ("system", "reenumeration_error"),
            ):
                error = getattr(backend, attr, None)
                if error is None:
                    continue
                key = (source, error.code)
                if key in seen:
                    continue
                seen.add(key)
                warnings.append({"source": source, **error.as_dict()})
        return warnings

    def diagnostics(self) -> dict[str, Any]:
        """Bounded runtime state for ``/api/health`` and test evidence."""

        with self._lock:
            backends = list(self.backends)
            running = self._running
            mixer = self.mixer
            refresh_error = self._refresh_error
            refresh_count = self._refresh_count
            refresh_retry_sources = sorted(self._refresh_retry_sources)
        return {
            "mode": str(getattr(self.manager, "audio_source", "") or ""),
            "running": running,
            "refresh_count": refresh_count,
            "refresh_retry_sources": refresh_retry_sources,
            "refresh_error": (
                refresh_error.as_dict() if refresh_error is not None else None
            ),
            "backends": [
                {
                    "index": getattr(backend, "device_index", None),
                    "name": getattr(backend, "device_name", ""),
                    "loopback": bool(getattr(backend, "is_loopback", False)),
                    "rebuild_count": int(getattr(backend, "rebuild_count", 0) or 0),
                    "default_output_change_count": int(
                        getattr(backend, "default_output_change_count", 0) or 0
                    ),
                    "last_error": (
                        backend.last_error.as_dict()
                        if getattr(backend, "last_error", None) is not None
                        else None
                    ),
                    "reenumeration_error": (
                        backend.reenumeration_error.as_dict()
                        if getattr(backend, "reenumeration_error", None) is not None
                        else None
                    ),
                    "input_reenumeration_error": (
                        backend.input_reenumeration_error.as_dict()
                        if getattr(backend, "input_reenumeration_error", None) is not None
                        else None
                    ),
                }
                for backend in backends
            ],
            "mixer": mixer.snapshot() if mixer is not None else None,
            "last_microphone_error": (
                self.last_microphone_error.as_dict()
                if self.last_microphone_error is not None
                else None
            ),
            "last_system_error": (
                self.last_system_error.as_dict()
                if self.last_system_error is not None
                else None
            ),
        }

    def diagnostics_snapshot(self) -> dict[str, Any]:
        """Return privacy-safe per-frame diagnostics for the debug panel."""

        with self._lock:
            running = self._running
            phase = self._session_phase
            generation = self._generation
            backend_name = self._backend_name
            backends = list(self.backends)
        if not backend_name:
            names = sorted(
                {
                    type(backend).__name__.casefold()
                    for backend in backends
                    if backend is not None
                }
            )
            backend_name = ",".join(names)
        snapshot = self.flow_diagnostics.snapshot()
        snapshot.update(
            {
                "available": True,
                "status": "running" if running else phase,
                "running": running,
                "session_generation": generation,
                "session_phase": phase,
                "backend": backend_name,
                "audio_source": str(self.manager.audio_source),
                "stream_active": running,
                "backend_details": self.diagnostics(),
            }
        )
        return snapshot

    def _windows_plans(
        self, mode: str
    ) -> tuple[list[tuple[str, Callable[[bytes], None]]], bool]:
        plans: list[tuple[str, Callable[[bytes], None]]] = []
        if mode in {"microphone", "both"}:
            plans.append(("microphone", self._on_mix_microphone))
        if mode in {"system", "both"}:
            plans.append(("system", self._on_mix_system))
        if not plans:
            plans.append(("microphone", self._on_mix_microphone))
        return plans, mode == "both"

    def _open_windows_plans(
        self,
        plans: list[tuple[str, Callable[[bytes], None]]],
        input_selector: Any,
        *,
        on_reenumeration_required: Callable[[Any], None] | None = None,
        previous_microphone_name: str = "",
        previous_microphone_selector: Any | None = None,
    ) -> tuple[list[Any], set[str], list[AudioDeviceError]]:
        from app.audio.wasapi import (
            WasapiBackend,
            select_exact_input_device,
            select_input_device,
        )

        opened: list[Any] = []
        opened_sources: set[str] = set()
        errors: list[AudioDeviceError] = []
        for source, callback in plans:
            if source == "microphone":
                from app.audio.windows_microphone import WindowsMicrophoneBackend

                backend = WindowsMicrophoneBackend(
                    on_reenumeration_required=on_reenumeration_required,
                    device_selector=input_selector,
                    strict_device=bool(str(input_selector or "").strip()),
                )
            else:
                backend = WasapiBackend(
                    on_reenumeration_required=on_reenumeration_required,
                    device_selector=None,
                    strict_device=False,
                )
            try:
                if source == "system":
                    device = backend.default_loopback_device()
                else:
                    devices = backend.list_input_devices(
                        include_legacy_aliases=True
                    )
                    fallback = backend.preferred_input_device()
                    selector_text = str(input_selector or "").strip()
                    previous_selector_text = str(
                        previous_microphone_selector or ""
                    ).strip()
                    if (
                        previous_microphone_name
                        and selector_text.isdigit()
                        and selector_text == previous_selector_text
                    ):
                        device = select_exact_input_device(
                            devices,
                            previous_microphone_name,
                        )
                    else:
                        device = select_input_device(
                            devices,
                            input_selector,
                            fallback=fallback,
                        )
                backend.open_stream(device=device.index, callback=callback)
            except Exception as error:
                backend.close()
                wrapped = (
                    error
                    if isinstance(error, AudioDeviceError)
                    else AudioDeviceError(
                        "audio_stream_error",
                        f"{source} 音频流失败: {error}",
                        "检查 Windows 声音设置后重试。",
                    )
                )
                errors.append(wrapped)
                if source == "system":
                    self.last_system_error = wrapped
                else:
                    self.last_microphone_error = wrapped
                continue
            opened.append(backend)
            opened_sources.add(source)
            if source == "system":
                self.last_system_error = None
            else:
                self.last_microphone_error = None
        return opened, opened_sources, errors

    def _install_windows_streams(
        self,
        opened: list[Any],
        opened_sources: set[str],
        *,
        mixer_enabled: bool,
        keep_alive: bool = False,
    ) -> None:
        self.backends = opened
        self.backend = opened[0] if opened else None
        if mixer_enabled and opened_sources == {"microphone", "system"}:
            self.mixer = PcmMixer()
        else:
            self.mixer = None
        self._running = bool(opened) or keep_alive
        microphone = next(
            (
                backend
                for backend in opened
                if not bool(getattr(backend, "is_loopback", False))
            ),
            None,
        )
        if microphone is not None:
            self._session_microphone_name = str(
                getattr(microphone, "device_name", "") or ""
            ).strip()
            self._session_microphone_selector = getattr(
                microphone, "device_selector", None
            )

    def _start_windows_streams(self) -> None:
        mode = str(getattr(self.manager, "audio_source", "microphone") or "microphone")
        settings = self._load_settings()
        plans, mixer_enabled = self._windows_plans(mode)
        self.mixer = None
        opened, opened_sources, errors = self._open_windows_plans(
            plans,
            settings.get("input_device"),
            on_reenumeration_required=self._request_windows_refresh,
        )
        if not opened:
            self.mixer = None
            if errors:
                raise errors[0]
            raise AudioDeviceError(
                "audio_backend_unavailable",
                "没有可用的音频采集设备",
                "检查 Windows 麦克风与播放设备后重试。",
            )
        self._install_windows_streams(
            opened,
            opened_sources,
            mixer_enabled=mixer_enabled,
        )
        self._start_refresh_worker()

    def _request_windows_refresh(self, backend: Any = None) -> None:
        """Signal the runtime worker; never stop/join from the watchdog thread."""

        if backend is None:
            sources = {"microphone", "system"}
        else:
            sources = {
                "system"
                if bool(getattr(backend, "is_loopback", False))
                else "microphone"
            }
        with self._refresh_sources_lock:
            self._refresh_sources.update(sources)
        self._refresh_event.set()

    def _start_refresh_worker(self) -> None:
        if self._refresh_thread is not None and self._refresh_thread.is_alive():
            return
        self._refresh_generation += 1
        generation = self._refresh_generation
        self._refresh_stop.clear()
        self._refresh_event.clear()
        with self._refresh_sources_lock:
            self._refresh_sources.clear()
        with self._lock:
            self._refresh_retry_at = 0.0
            self._refresh_retry_sources.clear()
            self._refresh_retry_delay = WINDOWS_REFRESH_RECHECK_SECONDS
        self._refresh_thread = threading.Thread(
            target=self._refresh_worker,
            args=(generation,),
            name="wasapi-runtime-refresh",
            daemon=True,
        )
        self._refresh_thread.start()

    def _stop_refresh_worker(self) -> None:
        self._refresh_stop.set()
        self._refresh_event.set()
        worker = self._refresh_thread
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=2.0)
        if worker is None or not worker.is_alive():
            self._refresh_thread = None
        with self._lock:
            self._refresh_retry_at = 0.0
            self._refresh_retry_sources.clear()
            self._refresh_retry_delay = WINDOWS_REFRESH_RECHECK_SECONDS

    def _set_refresh_error(self, error: Exception) -> None:
        with self._lock:
            self._refresh_error = (
                error
                if isinstance(error, AudioDeviceError)
                else AudioDeviceError(
                    "audio_refresh_error",
                    f"Windows 音频设备刷新失败: {error}",
                    "检查 Windows 声音设置后重试。",
                )
            )

    def _refresh_worker(self, generation: int) -> None:
        while (
            not self._refresh_stop.is_set()
            and self._refresh_generation == generation
        ):
            timeout: float | None = None
            with self._lock:
                if self._refresh_retry_sources:
                    timeout = max(
                        0.0,
                        self._refresh_retry_at - time.monotonic(),
                    )
            if self._refresh_event.wait(timeout):
                self._refresh_event.clear()
                if (
                    self._refresh_stop.is_set()
                    or self._refresh_generation != generation
                ):
                    return
                with self._refresh_sources_lock:
                    sources = set(self._refresh_sources)
                    self._refresh_sources.clear()
                try:
                    self._refresh_windows_streams(generation, sources or None)
                except Exception as error:
                    self._set_refresh_error(error)
                continue
            with self._lock:
                if (
                    not self._running
                    or self._refresh_stop.is_set()
                    or self._refresh_generation != generation
                ):
                    return
                sources = set(self._refresh_retry_sources)
                self._refresh_retry_sources.clear()
                self._refresh_retry_at = 0.0
            if not sources:
                continue
            try:
                self._refresh_windows_streams(generation, sources)
            except Exception as error:
                self._set_refresh_error(error)

    def _close_backends(self) -> None:
        with self._lock:
            backends, self.backends = self.backends, []
            self.backend = None
            self.mixer = None
        for backend in backends:
            backend.close()

    def _loopback_follows_native(self, opened: list[Any], native_name: str) -> bool:
        from app.audio.wasapi import _normalize_endpoint_name

        wanted = _normalize_endpoint_name(native_name)
        if not wanted:
            return False
        for backend in opened:
            if not bool(getattr(backend, "is_loopback", False)):
                continue
            if (
                _normalize_endpoint_name(str(getattr(backend, "device_name", "")))
                == wanted
            ):
                return True
        return False

    def _microphone_follows_previous(
        self,
        opened: list[Any],
        previous_name: str,
        previous_selector: Any | None,
    ) -> bool:
        microphones = [
            backend
            for backend in opened
            if not bool(getattr(backend, "is_loopback", False))
        ]
        if not microphones:
            return False
        if not previous_name or not str(previous_selector or "").strip():
            return True
        return any(
            str(getattr(backend, "device_name", "")) == previous_name
            for backend in microphones
        )

    def _missing_refresh_sources(
        self,
        opened: list[Any],
        required: set[str],
        native_name: str,
        previous_microphone_name: str,
        previous_microphone_selector: Any | None,
    ) -> set[str]:
        missing: set[str] = set()
        if "system" in required and not self._loopback_follows_native(
            opened, native_name
        ):
            missing.add("system")
        if "microphone" in required and not self._microphone_follows_previous(
            opened,
            previous_microphone_name,
            previous_microphone_selector,
        ):
            missing.add("microphone")
        return missing

    def _clear_refresh_retry(self) -> None:
        with self._lock:
            self._refresh_error = None
            self._refresh_retry_at = 0.0
            self._refresh_retry_sources.clear()
            self._refresh_retry_delay = WINDOWS_REFRESH_RECHECK_SECONDS

    def _schedule_refresh_retry(self, missing: set[str]) -> None:
        if not missing:
            self._clear_refresh_retry()
            return
        with self._lock:
            self._refresh_retry_sources = set(missing)
            self._refresh_retry_at = time.monotonic() + self._refresh_retry_delay
            self._refresh_retry_delay = min(
                WINDOWS_REFRESH_RECHECK_MAX_SECONDS,
                self._refresh_retry_delay * 2,
            )

    def _refresh_windows_streams(
        self,
        generation: int | None = None,
        sources: set[str] | None = None,
    ) -> None:
        from app.audio.wasapi_native import native_default_render_friendly_name

        settings = self._load_settings()
        settings_selector = settings.get("input_device")
        with self._lock:
            previous_microphone = next(
                (
                    backend
                    for backend in self.backends
                    if not bool(getattr(backend, "is_loopback", False))
                ),
                None,
            )
            previous_microphone_name = (
                self._session_microphone_name
                or str(getattr(previous_microphone, "device_name", "") or "").strip()
            )
            previous_microphone_selector = (
                self._session_microphone_selector
                if self._session_microphone_selector is not None
                else getattr(previous_microphone, "device_selector", None)
            )
            previous_sources = {
                "system"
                if bool(getattr(backend, "is_loopback", False))
                else "microphone"
                for backend in self.backends
            }
        selector_changed = bool(settings) and (
            str(settings_selector or "").strip()
            != str(previous_microphone_selector or "").strip()
        )
        if selector_changed:
            previous_microphone_name = ""
            previous_microphone_selector = settings_selector

        mode = str(getattr(self.manager, "audio_source", "microphone") or "microphone")
        plans, mixer_enabled = self._windows_plans(mode)
        mode_sources = {source for source, _ in plans}
        requested = {source for source in (sources or ()) if source in mode_sources}
        required = requested | (previous_sources & mode_sources)
        if not required:
            required = set(mode_sources)
        needs_system = "system" in required
        native_name = ""

        for attempt in range(WINDOWS_REFRESH_MAX_ATTEMPTS):
            if needs_system:
                native_name = str(
                    native_default_render_friendly_name() or ""
                ).strip()
                if not native_name:
                    with self._lock:
                        if self._running:
                            self._refresh_error = AudioDeviceError(
                                "audio_device_probe_failed",
                                "无法读取 Windows 默认播放设备",
                                "检查 Windows 音频服务后重试。",
                            )
                            self._schedule_refresh_retry({"system"})
                    return
            with self._lock:
                if generation is not None and self._refresh_generation != generation:
                    return
                current = list(self.backends)
            current_stale = any(
                getattr(backend, "reenumeration_error", None)
                or getattr(backend, "input_reenumeration_error", None)
                for backend in current
            )
            missing_sources = self._missing_refresh_sources(
                current,
                required,
                native_name,
                previous_microphone_name,
                previous_microphone_selector,
            )
            if selector_changed and "microphone" in required:
                # A selector change must reopen the capture stream even when
                # the old stream is healthy and the default output is unchanged.
                missing_sources.add("microphone")
            if not current_stale and not missing_sources:
                self._clear_refresh_retry()
                return
            self._close_backends()
            with self._lock:
                if (
                    not self._running
                    or self._refresh_stop.is_set()
                    or (
                        generation is not None
                        and self._refresh_generation != generation
                    )
                ):
                    return
                self.last_microphone_error = None
                self.last_system_error = None
                settings = self._load_settings() or settings
                opened, opened_sources, _errors = self._open_windows_plans(
                    plans,
                    settings.get("input_device"),
                    on_reenumeration_required=self._request_windows_refresh,
                    previous_microphone_name=previous_microphone_name,
                    previous_microphone_selector=previous_microphone_selector,
                )
                missing = self._missing_refresh_sources(
                    opened,
                    required,
                    native_name,
                    previous_microphone_name,
                    previous_microphone_selector,
                )
                if not missing:
                    self._install_windows_streams(
                        opened,
                        opened_sources,
                        mixer_enabled=mixer_enabled,
                    )
                    self._clear_refresh_retry()
                    self._refresh_count += 1
                    return
            for backend in opened:
                backend.close()
            if attempt + 1 < WINDOWS_REFRESH_MAX_ATTEMPTS:
                if self._refresh_stop.wait(
                    WINDOWS_REFRESH_BACKOFF_SECONDS * (2**attempt)
                ):
                    return

        self._close_backends()
        with self._lock:
            if (
                not self._running
                or self._refresh_stop.is_set()
                or (
                    generation is not None
                    and self._refresh_generation != generation
                )
            ):
                return
            self.last_microphone_error = None
            self.last_system_error = None
            mode = str(
                getattr(self.manager, "audio_source", "microphone") or "microphone"
            )
            plans, mixer_enabled = self._windows_plans(mode)
            settings = self._load_settings() or settings
            opened, opened_sources, _errors = self._open_windows_plans(
                plans,
                settings.get("input_device"),
                on_reenumeration_required=self._request_windows_refresh,
                previous_microphone_name=previous_microphone_name,
                previous_microphone_selector=previous_microphone_selector,
            )
            kept: list[Any] = []
            kept_sources: set[str] = set()
            for backend in opened:
                if bool(getattr(backend, "is_loopback", False)):
                    if native_name and not self._loopback_follows_native(
                        [backend], native_name
                    ):
                        backend.close()
                        continue
                    kept_sources.add("system")
                else:
                    if previous_microphone_name and not self._microphone_follows_previous(
                        [backend],
                        previous_microphone_name,
                        previous_microphone_selector,
                    ):
                        backend.close()
                        continue
                    kept_sources.add("microphone")
                kept.append(backend)
            opened = kept
            opened_sources = kept_sources
            self._install_windows_streams(
                opened,
                opened_sources,
                mixer_enabled=mixer_enabled,
                keep_alive=True,
            )
            missing = self._missing_refresh_sources(
                opened,
                required,
                native_name,
                previous_microphone_name,
                previous_microphone_selector,
            )
            if not missing:
                self._clear_refresh_retry()
                self._refresh_count += 1
                return
            if "system" in missing:
                self._refresh_error = AudioDeviceError(
                    "audio_device_reenumeration_required",
                    f"Windows 默认播放设备 {native_name or 'unknown'} 重新枚举后仍不可用",
                    "确认 Windows 播放设备已启用后重试。",
                )
            else:
                self._refresh_error = None
            if "microphone" in missing:
                self.last_microphone_error = AudioDeviceError(
                    "input_device_missing",
                    f"显式麦克风尚未恢复: {previous_microphone_name or 'unknown'}",
                    "重新连接 Windows 麦克风后重试。",
                )
            self._schedule_refresh_retry(missing)

    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True
            self._generation += 1
            self._session_phase = "starting"
            self._backend_name = ""
            self.flow_diagnostics = AudioFlowDiagnostics()
            self.pipeline.diagnostics = self.flow_diagnostics
            self.system_pipeline.diagnostics = self.flow_diagnostics
            self.last_system_error = None
            self.last_microphone_error = None
            self._refresh_error = None
            self._refresh_count = 0
            self._session_microphone_name = ""
            self._session_microphone_selector = None
            self.mixer = None
            try:
                if IS_WINDOWS:
                    self._start_windows_streams()
                else:
                    backend = create_audio_backend("auto")
                    backend.open_stream(callback=self._on_audio)
                    self.backend = backend
                    self.backends = [backend]
                    self._running = True
                self._backend_name = ",".join(
                    sorted(
                        {
                            type(backend).__name__.casefold()
                            for backend in self.backends
                            if backend is not None
                        }
                    )
                )
                self._session_phase = "running"
            except Exception:
                self._session_phase = "error"
                self.flow_diagnostics.record_capture_error(
                    error_code="audio_start_failed",
                )
                backends, self.backends = self.backends, []
                self.backend = None
                self.mixer = None
                self._running = False
                for backend in backends:
                    backend.close()
                raise
            return True

    def refresh_source(self) -> None:
        """Reconfigure an active capture after audio mode/device changes."""

        if IS_WINDOWS:
            self._request_windows_refresh()

    def stop(self) -> None:
        with self._lock:
            self._running = False
            self._session_phase = "idle"
            self._session_microphone_name = ""
            self._session_microphone_selector = None
        self._stop_refresh_worker()
        self._close_backends()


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
    if IS_WINDOWS:
        atomic_write_text(path, f"{port}\n")
        return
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

    lock_path = path.with_name(f"{path.name}.lock")
    if IS_WINDOWS:
        assert_safe_parent_path(lock_path)
        assert_safe_regular_target(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock_handle:
        if IS_WINDOWS:
            secure_file(lock_path)
        else:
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
    if IS_WINDOWS:
        content = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        atomic_write_text(path, content + "\n")
        return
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


def probe_provider_endpoint(
    *,
    provider: str,
    source_lang: str,
    target_lang: str,
    api_key: str,
    workspace_id: str,
    configured_url: str,
    model: str,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Perform a bounded authenticated handshake without sending audio."""

    if provider == "paraformer_qwen_mt":
        host = f"{str(workspace_id or '').strip()}.cn-beijing.maas.aliyuncs.com"
        if not str(workspace_id or "").strip():
            return {
                "ok": False,
                "provider": provider,
                "routed_endpoint": "",
                "latency_ms": None,
                "error_code": "workspace_id_required",
            }
        try:
            started = time.perf_counter()
            context = ssl.create_default_context()
            with socket.create_connection((host, 443), timeout=timeout) as raw:
                with context.wrap_socket(raw, server_hostname=host) as tls:
                    tls.getpeercert()
            return {
                "ok": True,
                "provider": provider,
                "routed_endpoint": "DashScope Paraformer + Qwen-MT HTTPS/WSS",
                "latency_ms": round((time.perf_counter() - started) * 1_000, 2),
                "error_code": None,
                "source_lang": source_lang,
                "target_lang": target_lang,
            }
        except Exception as error:
            return {
                "ok": False,
                "provider": provider,
                "routed_endpoint": "",
                "latency_ms": None,
                "error_code": getattr(error, "code", None) or "tls_probe_failed",
            }
    if provider != "qwen":
        return {
            "ok": False,
            "provider": provider,
            "routed_endpoint": "",
            "latency_ms": None,
            "error_code": "provider_probe_not_implemented",
        }
    engine: QwenRealtimeAdapter | None = None
    started = time.perf_counter()
    last_state = "idle"
    last_reason = ""
    try:
        url = resolve_ws_url(
            configured_url,
            api_key,
            model=model,
            workspace_id=workspace_id,
        )
        engine = QwenRealtimeAdapter(
            api_key=api_key,
            source_lang=source_lang,
            target_lang=target_lang,
            workspace_id=workspace_id,
            ws_url=configured_url,
            model=model,
            event_callback=lambda _event: None,
            connect_timeout=min(5.0, max(1.0, float(timeout))),
            setup_timeout=min(5.0, max(1.0, float(timeout))),
            enable_health_check=False,
            session_finish_drain=0.0,
        )
        if not engine.connect():
            raise RuntimeError("engine_connect_failed")
        deadline = time.monotonic() + max(1.0, float(timeout))
        while time.monotonic() < deadline:
            raw_state = getattr(engine, "current_state", "idle")
            last_state = str(getattr(raw_state, "value", raw_state) or "idle")
            last_reason = str(getattr(engine, "current_reason", "") or "")
            if last_state == "ready":
                latency_ms = round((time.perf_counter() - started) * 1_000, 2)
                return {
                    "ok": True,
                    "provider": provider,
                    "routed_endpoint": _safe_endpoint_label(url),
                    "latency_ms": latency_ms,
                    "error_code": None,
                    "message": "鉴权与实时会话握手成功",
                    "hint": "测试未发送音频；开始同传时由本机直接连接该阿里云端点。",
                    "handshake_stage": "ready",
                    "upstream_error_code": None,
                    "source_lang": source_lang,
                    "target_lang": target_lang,
                }
            if last_state in {"auth_error", "quota_error", "closed"}:
                break
            time.sleep(0.05)

        elapsed_ms = round((time.perf_counter() - started) * 1_000, 2)
        safe_reason = last_reason[:64]
        if last_state == "auth_error":
            return {
                "ok": False,
                "provider": provider,
                "routed_endpoint": "",
                "latency_ms": None,
                "error_code": "auth_failed",
                "message": "API Key 鉴权未通过",
                "hint": "确认 Key 有效、已开通实时翻译模型权限；私有 MaaS Key 还需正确 Workspace。",
                "handshake_stage": last_state,
                "upstream_error_code": safe_reason,
                "elapsed_ms": elapsed_ms,
            }
        if last_state == "quota_error":
            return {
                "ok": False,
                "provider": provider,
                "routed_endpoint": "",
                "latency_ms": None,
                "error_code": "quota_exceeded",
                "message": "实时翻译服务限流或额度不足",
                "hint": "检查阿里云账号余额、服务额度或稍后重试。",
                "handshake_state": last_state,
                "handshake_stage": last_state,
                "upstream_error_code": safe_reason,
                "elapsed_ms": elapsed_ms,
            }
        return {
            "ok": False,
            "provider": provider,
            "routed_endpoint": "",
            "latency_ms": None,
            "error_code": "handshake_failed",
            "message": "实时翻译会话握手未完成",
            "hint": "检查本机网络、代理、防火墙、DNS、系统时间后重试。",
            "handshake_stage": last_state or "timeout",
            "upstream_error_code": safe_reason,
            "elapsed_ms": elapsed_ms,
        }
    except Exception as error:
        return {
            "ok": False,
            "provider": provider,
            "routed_endpoint": "",
            "latency_ms": None,
            "error_code": getattr(error, "code", None) or "handshake_failed",
            "message": "实时翻译会话握手未能启动",
            "hint": "请检查网络、API Key、Workspace，或稍后重试。",
        }
    finally:
        if engine is not None:
            try:
                engine.close()
            except Exception:
                pass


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
            if isinstance(value, float) and not (
                value == value and abs(value) != float("inf")
            ):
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


def _wait_for_aidge_probe_result(
    engine: AidgeBidirectionalAdapter,
    *,
    started: float,
    checked_at: str,
    timeout: float = 18.0,
) -> dict[str, Any]:
    last_state = "idle"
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
        return _wait_for_aidge_probe_result(
            engine,
            started=started,
            checked_at=checked_at,
            timeout=timeout,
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


def _health_audio() -> tuple[str, list[dict[str, Any]], dict[str, str] | None]:
    def device_payload(device: Any) -> dict[str, Any]:
        payload = asdict(device)
        payload["channels"] = payload.get("max_input_channels", 0)
        return payload

    if IS_WINDOWS:
        from app.audio.wasapi import WasapiBackend
        from app.audio.windows_microphone import WindowsMicrophoneBackend

        devices: list[dict[str, Any]] = []
        microphone_error: AudioDeviceError | None = None
        loopback_backend = None
        microphone_backend = None
        try:
            microphone_backend = WindowsMicrophoneBackend()
            devices.extend(
                device_payload(device)
                for device in microphone_backend.list_input_devices()
            )
        except Exception as error:
            microphone_error = (
                error
                if isinstance(error, AudioDeviceError)
                else AudioDeviceError(
                    "audio_probe_failed",
                    str(error),
                    "检查 Windows 麦克风权限与音频设备后重试。",
                )
            )
        finally:
            if microphone_backend is not None:
                microphone_backend.close()
        try:
            loopback_backend = WasapiBackend()
            devices.extend(
                device_payload(device)
                for device in loopback_backend.list_input_devices()
                if device.is_loopback
            )
        except Exception as error:
            if microphone_error is None:
                microphone_error = (
                    error
                    if isinstance(error, AudioDeviceError)
                    else AudioDeviceError(
                        "audio_probe_failed",
                        str(error),
                        "检查 Windows 音频服务后重试。",
                    )
                )
        finally:
            if loopback_backend is not None:
                loopback_backend.close()
        if devices:
            return (
                "wasapi+sounddevice",
                devices,
                microphone_error.as_dict() if microphone_error is not None else None,
            )
        return (
            "unavailable",
            [],
            microphone_error.as_dict()
            if microphone_error is not None
            else {
                "code": "audio_probe_failed",
                "message": "没有可用的音频输入设备",
                "hint": "检查 Windows 声音设置后重试。",
            },
        )

    backend = None
    try:
        backend = create_audio_backend("auto")
        devices = [device_payload(device) for device in backend.list_input_devices()]
        return backend.name, devices, None
    except AudioDeviceError as error:
        return "unavailable", [], error.as_dict()
    except Exception as error:
        return "unavailable", [], {
            "code": "audio_probe_failed",
            "message": str(error),
            "hint": (
                "检查 Windows 麦克风权限与音频设备后重试。"
                if IS_WINDOWS
                else "检查 macOS 麦克风权限与音频设备后重试。"
            ),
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
    if IS_WINDOWS:
        assert_safe_parent_path(config_path)
        assert_safe_regular_target(config_path)
        if config_path.is_file():
            secure_file(config_path)
            return
    if not config_path.is_file():
        payload = {
            "_version": "1.0",
            "description": "Sema runtime glossary",
            "asr_fixes": {},
            "terms_zh_to_en": {},
            "terms_en_to_zh": {},
            "_enabled_packs": ["00_base_emergency", "01_curated_everyday"],
        }
        content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        if IS_WINDOWS:
            atomic_write_text(config_path, content)
        else:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = config_path.with_name(f".{config_path.name}.bootstrap.tmp")
            temp_path.write_text(content, encoding="utf-8")
            os.replace(temp_path, config_path)


def create_app(
    project_root: Path | str = PROJECT_ROOT,
    *,
    enable_audio_capture: bool = True,
    account_gateway_client: Any | None = None,
    account_session_store: AccountSessionStore | None = None,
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

    config_bootstrap = ConfigStore(root)
    account_sessions = account_session_store or AccountSessionStore(
        root / "config" / SESSION_FILENAME
    )
    account_client_instance = account_gateway_client

    def account_edition_enabled() -> bool:
        return store().build_edition == "account"

    def account_managed_active() -> bool:
        return account_edition_enabled() and account_sessions.is_authenticated()

    def public_account_session() -> dict[str, Any]:
        if not account_edition_enabled():
            return {}
        return account_sessions.public_session()

    def account_edition_disabled_response() -> dict[str, Any]:
        return {
            "authenticated": False,
            "disabled": True,
            "error": "account_edition_disabled",
            "message": "当前为本地 Key 版，账号登录与托管凭据接口已禁用。",
            "build_edition": store().build_edition,
        }

    def get_account_client() -> Any:
        nonlocal account_client_instance
        if account_client_instance is None:
            account_client_instance = AccountGatewayClient()
        return account_client_instance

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
        needs_setup=lambda: config_bootstrap.runtime_needs_setup,
        glossary_engine=glossary_store.engine,
        patch_worker=patch_worker,
        summary_worker=summary_worker,
        audio_source=str(initial_settings.get("audio_input") or "microphone"),
    )
    session_persistence = SessionPersistenceManager(root)
    runtime = (
        AudioRuntime(manager, settings_provider=lambda: store().load_settings())
        if enable_audio_capture
        else None
    )
    catalog_path = root / "config" / "provider_catalog.json"
    if not catalog_path.is_file():
        catalog_path = BUNDLE_ROOT / "config" / "provider_catalog.json"
    engine_registry = EngineRegistry(catalog_path)

    def _account_session_response(
        cached: dict[str, Any],
        *,
        offline: bool = False,
        warning: str = "",
        message: str = "",
    ) -> dict[str, Any]:
        account = cached.get("account") if isinstance(cached.get("account"), dict) else {}
        active_provider = str(
            cached.get("credential_provider")
            or (
                store().load_settings().get("active_provider")
                if store().managed_credential_active
                else ""
            )
            or ""
        )
        active_model = str(
            cached.get("credential_model")
            or (
                store().load_settings().get("active_model")
                if store().managed_credential_active
                else ""
            )
            or ""
        )
        return {
            "authenticated": True,
            "account": {
                "id": account.get("id"),
                "username": str(account.get("username") or ""),
                "display_name": str(
                    account.get("display_name") or account.get("username") or ""
                ),
            },
            "credential": {
                "assigned": not store().needs_setup,
                "key_id": normalize_key_id(cached.get("active_key_id")),
                "label": str(cached.get("key_label") or ""),
                "key_mask": str(cached.get("key_mask") or store().key_mask),
                "provider": active_provider,
                "model": active_model,
                "credential_version": str(cached.get("credential_version") or ""),
            },
            "keys": public_key_entries(cached.get("keys")),
            "session_expires_at": str(cached.get("expires_at") or ""),
            "offline": offline,
            "warning": warning,
            "message": message,
            "needs_setup": store().needs_setup,
        }

    def _account_unauthenticated_response(
        code: str,
        message: str = "",
    ) -> dict[str, Any]:
        return {
            "authenticated": False,
            "error": code,
            "message": message,
            "needs_setup": store().needs_setup,
        }

    async def _apply_account_credential(credential: dict[str, Any]) -> dict[str, Any]:
        provider = str(credential.get("provider") or "").strip().casefold()
        if provider not in {"qwen", "aidge_bidirectional"}:
            raise AccountGatewayError(
                "unsupported_credential_provider",
                "测试账号返回了不支持的翻译服务",
                status=502,
            )
        if provider == "aidge_bidirectional":
            access_key_id = str(credential.get("access_key_id") or "").strip()
            access_key_secret = str(
                credential.get("access_key_secret") or ""
            ).strip()
            model = str(
                credential.get("model") or "RealtimeSpeechTranslation"
            ).strip()
            try:
                key_mask = store().set_managed_alibaba_credentials(
                    access_key_id,
                    access_key_secret,
                )
            except ValueError as error:
                raise AccountGatewayError(
                    "invalid_assigned_credential",
                    f"账号分配的翻译凭据无效：{error}",
                    status=502,
                ) from error
            required_settings = {
                "active_provider": "aidge_bidirectional",
                "provider": "aidge_bidirectional",
                "translation_mode": "bidirectional",
                "active_model": model,
                "model": model,
                "source_lang": "auto",
                "target_lang": "zh",
            }
        else:
            api_key = str(credential.get("api_key") or "").strip()
            workspace_id = str(credential.get("workspace_id") or "").strip()
            realtime_ws_url = str(
                credential.get("realtime_ws_url") or ""
            ).strip()
            model = str(
                credential.get("model")
                or "qwen3.8-livetranslate-flash-realtime"
            ).strip()
            try:
                key_mask = store().set_managed_credential(
                    api_key,
                    workspace_id=workspace_id,
                    realtime_ws_url=realtime_ws_url,
                )
            except ValueError as error:
                raise AccountGatewayError(
                    "invalid_assigned_credential",
                    f"账号分配的翻译凭据无效：{error}",
                    status=502,
                ) from error
            required_settings = {
                "active_provider": "qwen",
                "provider": "qwen",
                "translation_mode": "single",
                "active_model": model,
                "model": model,
            }
        settings = store().load_settings()
        if any(settings.get(key) != value for key, value in required_settings.items()):
            settings = store().update_settings(required_settings)
        glossary_store.set_corpus_policy(
            enabled=bool(settings.get("glossary_enabled", True)),
            wire_budget_bytes=int(settings.get("glossary_wire_budget_bytes", 4096)),
        )
        manager.set_channel_languages(
            "main",
            str(settings.get("source_lang") or "auto"),
            str(settings.get("target_lang") or "zh"),
        )
        await patch_worker.apply_settings(settings)
        await manager.apply_summary_settings(summary_worker, settings)
        effective_workspace = (
            store().get_env_value("WORKSPACE_ID")
            or store().get_env_value("DASHSCOPE_WORKSPACE_ID")
        )
        for channel in SUPPORTED_CHANNELS:
            controller = manager.controller(channel)
            engine = controller.engine if controller is not None else None
            if engine is not None:
                clear_credentials = getattr(engine, "clear_credentials", None)
                if callable(clear_credentials):
                    clear_credentials()
                await asyncio.to_thread(
                    engine.update_api_key,
                    store().get_api_key(),
                    effective_workspace,
                )
        if manager.total_active_clients() > 0:
            async with lifecycle_lock:
                for channel in SUPPORTED_CHANNELS:
                    controller = manager.controller(channel)
                    if (
                        controller is not None
                        and manager.active_client_count(channel) > 0
                    ):
                        await controller.reload_session()
        await _broadcast_config_update(store().load_settings())
        return {
            "assigned": True,
            "key_id": normalize_key_id(credential.get("key_id")),
            "label": str(credential.get("label") or ""),
            "key_mask": key_mask,
            "provider": provider,
            "model": model,
            "credential_version": str(
                credential.get("credential_version") or ""
            ),
        }

    async def _clear_account_credential() -> None:
        store().clear_managed_credential()
        async with lifecycle_lock:
            for channel in SUPPORTED_CHANNELS:
                controller = manager.controller(channel)
                engine = controller.engine if controller is not None else None
                if controller is None or engine is None:
                    continue
                await asyncio.to_thread(engine.update_api_key, "", "")
                clear_credentials = getattr(engine, "clear_credentials", None)
                if callable(clear_credentials):
                    clear_credentials()
                if engine.current_state not in {
                    EngineState.IDLE,
                    EngineState.CLOSED,
                }:
                    try:
                        await controller.stop()
                    except Exception:
                        # Credential fields and managed memory are already cleared;
                        # shutdown continues even if an upstream close times out.
                        pass
        await _broadcast_config_update(store().load_settings())

    account_sync_lock = asyncio.Lock()

    def _local_credential_matches(
        cached: dict[str, Any],
        *,
        key_mask: str = "",
        provider: str = "",
    ) -> bool:
        expected_mask = key_mask or str(cached.get("key_mask") or "")
        expected_provider = provider or str(
            cached.get("credential_provider") or ""
        )
        current_provider = str(
            store().load_settings().get("active_provider") or "qwen"
        )
        return bool(
            expected_mask
            and store().key_mask == expected_mask
            and (
                not expected_provider
                or current_provider == expected_provider
            )
            and not store().needs_setup
        )

    async def _refresh_account_session(
        cached: dict[str, Any],
    ) -> dict[str, Any]:
        """Refresh one authenticated account session for both HTTP and background sync."""

        async with account_sync_lock:
            latest = account_sessions.load()
            if latest is None:
                return {
                    "authenticated": False,
                    "code": "login_required",
                    "message": "",
                }
            cached = latest
            local_credential_matches = _local_credential_matches(cached)
            token = str(cached.get("access_token") or "")
            client = get_account_client()
            try:
                profile = await asyncio.to_thread(client.me, token)
            except AccountGatewayError as error:
                invalid_session_codes = {
                    "session_expired",
                    "invalid_token",
                    "missing_token",
                    "account_disabled",
                }
                if error.status in {401, 403} or error.code in invalid_session_codes:
                    await _invalidate_account_session()
                    return {
                        "authenticated": False,
                        "code": error.code,
                        "message": error.message,
                    }
                if local_credential_matches:
                    return {
                        "authenticated": True,
                        "cached": cached,
                        "offline": True,
                        "warning": error.code,
                        "message": "账号服务暂时不可达，已使用本机有效会话继续直连翻译。",
                    }
                return {
                    "authenticated": False,
                    "code": error.code,
                    "message": error.message,
                }

            credential_meta = (
                profile.get("credential")
                if isinstance(profile.get("credential"), dict)
                else {}
            )
            server_key_mask = str(credential_meta.get("key_mask") or "")
            server_version = str(
                credential_meta.get("credential_version") or ""
            )
            server_provider = str(credential_meta.get("provider") or "")
            server_model = str(credential_meta.get("model") or "")
            credential_status = str(credential_meta.get("status") or "")
            assigned = bool(credential_meta.get("assigned"))
            if credential_status == "disabled" or (
                bool(credential_meta.get("bound")) and not assigned
            ):
                await _invalidate_account_session()
                return {
                    "authenticated": False,
                    "code": "key_disabled",
                    "message": "测试账号绑定的翻译密钥已停用，请联系管理员。",
                }
            if not assigned:
                await _invalidate_account_session()
                return {
                    "authenticated": False,
                    "code": "no_assigned_key",
                    "message": "测试账号尚未分配翻译密钥，请联系管理员。",
                }

            local_credential_matches = _local_credential_matches(
                cached,
                key_mask=server_key_mask,
                provider=server_provider,
            )
            cached_version = str(cached.get("credential_version") or "")
            cached_provider = str(cached.get("credential_provider") or "")
            cached_model = str(cached.get("credential_model") or "")
            needs_credential_fetch = (
                not local_credential_matches
                or cached_version != server_version
                or (
                    bool(server_provider)
                    and cached_provider != server_provider
                )
                or (bool(server_model) and cached_model != server_model)
            )
            effective_key_mask = (
                server_key_mask or str(cached.get("key_mask") or "")
            )
            effective_version = server_version or cached_version
            effective_key_id = (
                normalize_key_id(credential_meta.get("key_id"))
                or normalize_key_id(cached.get("active_key_id"))
            )
            effective_label = str(
                credential_meta.get("label")
                or cached.get("key_label")
                or ""
            )
            effective_provider = server_provider or cached_provider
            effective_model = server_model or cached_model
            effective_keys = public_key_entries(
                profile.get("keys") or cached.get("keys")
            )
            account_data = (
                profile.get("account")
                if isinstance(profile.get("account"), dict)
                else cached.get("account", {})
            )

            if needs_credential_fetch:
                try:
                    credential_payload = await asyncio.to_thread(
                        client.fetch_credential,
                        token,
                    )
                except AccountGatewayError as error:
                    invalid_credential_codes = {
                        "session_expired",
                        "account_disabled",
                        "key_disabled",
                        "no_assigned_key",
                    }
                    if (
                        error.status in {401, 403}
                        or error.code in invalid_credential_codes
                    ):
                        await _invalidate_account_session()
                        return {
                            "authenticated": False,
                            "code": error.code,
                            "message": error.message,
                        }
                    if (
                        local_credential_matches
                        and cached_version == server_version
                    ):
                        return {
                            "authenticated": True,
                            "cached": cached,
                            "offline": True,
                            "warning": error.code,
                            "message": "凭据刷新暂时失败，已使用本机有效会话继续直连翻译。",
                        }
                    return {
                        "authenticated": False,
                        "code": error.code,
                        "message": f"无法同步账号翻译凭据：{error.message}",
                    }
                credential = (
                    credential_payload.get("credential")
                    if isinstance(credential_payload.get("credential"), dict)
                    else {}
                )
                if not credential:
                    return {
                        "authenticated": False,
                        "code": "account_gateway_invalid_response",
                        "message": "账号服务未返回有效翻译凭据。",
                    }
                try:
                    applied = await _apply_account_credential(credential)
                except AccountGatewayError as error:
                    if error.code == "invalid_assigned_credential":
                        await _invalidate_account_session()
                    return {
                        "authenticated": False,
                        "code": error.code,
                        "message": error.message,
                    }
                effective_key_mask = str(
                    applied.get("key_mask")
                    or credential.get("key_mask")
                    or effective_key_mask
                )
                effective_version = str(
                    applied.get("credential_version")
                    or credential.get("credential_version")
                    or effective_version
                )
                effective_key_id = (
                    normalize_key_id(applied.get("key_id"))
                    or normalize_key_id(credential.get("key_id"))
                    or effective_key_id
                )
                effective_label = str(
                    applied.get("label")
                    or credential.get("label")
                    or effective_label
                )
                effective_provider = str(
                    applied.get("provider")
                    or credential.get("provider")
                    or effective_provider
                )
                effective_model = str(
                    applied.get("model")
                    or credential.get("model")
                    or effective_model
                )
                if isinstance(credential_payload.get("keys"), list):
                    effective_keys = public_key_entries(
                        credential_payload.get("keys")
                    )
                if isinstance(credential_payload.get("account"), dict):
                    account_data = credential_payload["account"]

            for key_entry in effective_keys:
                key_entry["selected"] = (
                    effective_key_id is not None
                    and int(key_entry["id"]) == int(effective_key_id)
                )
            updated = dict(cached)
            updated.update(
                {
                    "account": account_data,
                    "credential_version": effective_version,
                    "key_mask": effective_key_mask,
                    "active_key_id": effective_key_id,
                    "key_label": effective_label,
                    "credential_provider": effective_provider,
                    "credential_model": effective_model,
                    "keys": effective_keys,
                    "expires_at": str(
                        profile.get("session_expires_at")
                        or cached.get("expires_at")
                        or ""
                    ),
                    "offline_usable": True,
                }
            )
            saved = account_sessions.save(updated)
            return {"authenticated": True, "cached": saved}

    async def _account_sync_loop() -> None:
        while True:
            try:
                cached = account_sessions.load()
                if cached is not None:
                    await _refresh_account_session(cached)
                else:
                    async with account_sync_lock:
                        if (
                            account_sessions.load() is None
                            and store().managed_credential_active
                        ):
                            await _invalidate_account_session()
            except asyncio.CancelledError:
                raise
            except Exception:
                # Background sync retries on the next interval and never affects
                # the active direct translation path.
                pass
            await asyncio.sleep(ACCOUNT_BACKGROUND_SYNC_SECONDS)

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
        account_sync_task = (
            asyncio.create_task(_account_sync_loop())
            if account_edition_enabled()
            else None
        )
        try:
            yield
        finally:
            if account_sync_task is not None:
                account_sync_task.cancel()
                try:
                    await account_sync_task
                except asyncio.CancelledError:
                    pass
            await shutdown_active_sockets()
            await summary_worker.stop()
            await patch_worker.stop()
            if runtime is not None:
                application.state.audio_stop_error = await _stop_audio_runtime(runtime)
            await asyncio.to_thread(_stop_overlay_process, application)
            glossary().stop_background_load()
            await manager.stop_all()

    application = FastAPI(
        title="Sema",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    install_ai_usage_guard(application, root)
    application.add_middleware(
        CORSMiddleware,
        allow_origin_regex=(
            r"^(tauri://localhost|https?://(tauri\.localhost|127\.0\.0\.1|localhost)(:\d+)?)$"
        ),
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    @application.middleware("http")
    async def serialize_account_session_mutations(
        request: Request,
        call_next: Any,
    ) -> Response:
        path = request.url.path.rstrip("/") or "/"
        if request.method == "POST" and path in {
            "/api/account/login",
            "/api/account/logout",
        }:
            async with account_sync_lock:
                return await call_next(request)
        return await call_next(request)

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
            "binary_available": overlay_path is not None or bool(control_url),
            "fallback_url": "/hud?fallback=browser",
        }

    def _overlay_status_event() -> dict[str, Any]:
        return {
            "type": "overlay_status",
            "overlay": _overlay_status_snapshot(),
        }

    async def _broadcast_overlay_status() -> None:
        await _broadcast_passive_config_event(_overlay_status_event())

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
        if store().managed_credential_active:
            workspace_id = (
                store().get_env_value("WORKSPACE_ID")
                or store().get_env_value("DASHSCOPE_WORKSPACE_ID")
            )
        else:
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
        *,
        event_callback: Any,
        window_id: str = "main",
        channel_id: str = "main",
        **_kwargs: Any,
    ) -> AidgeBidirectionalAdapter:
        return AidgeBidirectionalAdapter(
            access_key_id=store().get_env_value("ALIBABA_CLOUD_ACCESS_KEY_ID"),
            access_key_secret=store().get_env_value("ALIBABA_CLOUD_ACCESS_KEY_SECRET"),
            event_callback=event_callback,
            window_id=window_id,
            channel_id=channel_id,
        )

    def paraformer_qwen_mt_factory(
        *,
        source_lang: str,
        target_lang: str,
        model: str,
        event_callback: Any,
        window_id: str = "main",
        channel_id: str = "main",
        **_kwargs: Any,
    ) -> ParaformerQwenMTAdapter:
        api_key = store().get_api_key()
        settings = store().load_settings()
        workspace_id = (
            str(settings.get("workspace_id") or "").strip()
            or store().get_env_value("WORKSPACE_ID").strip()
            or store().get_env_value("DASHSCOPE_WORKSPACE_ID").strip()
        )
        host = f"{workspace_id}.cn-beijing.maas.aliyuncs.com"
        transport = WebSocketClientAsrTransport(
            url=f"wss://{host}/api-ws/v1/inference",
            codec=DashScopeParaformerCodec(),
        )
        phrase_map = dict(
            glossary().get_budgeted_corpus_phrases(source_lang="zh", target_lang="en")
        )
        phrase_map.update(
            glossary().get_budgeted_corpus_phrases(source_lang="en", target_lang="zh")
        )
        return ParaformerQwenMTAdapter(
            asr_transport=transport,
            translator=DashScopeQwenMTFlashTranslator(
                api_key=api_key,
                workspace_id=workspace_id,
            ),
            api_key=api_key,
            workspace_id=workspace_id,
            source_lang=source_lang,
            target_lang=target_lang,
            model=model,
            event_callback=event_callback,
            window_id=window_id,
            channel_id=channel_id,
            corpus_phrases=phrase_map,
            hotwords=[],
        )

    engine_registry.register("qwen", qwen_factory)
    engine_registry.register("openai_compatible", openai_factory)
    engine_registry.register("aidge_bidirectional", aidge_bidirectional_factory)
    engine_registry.register("paraformer_qwen_mt", paraformer_qwen_mt_factory)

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
        diagnostics_hook = getattr(runtime, "diagnostics", None) if runtime is not None else None
        runtime_diagnostics = diagnostics_hook() if callable(diagnostics_hook) else None
        if audio_error is None and runtime_diagnostics:
            audio_error = (
                runtime_diagnostics.get("last_microphone_error")
                or runtime_diagnostics.get("last_system_error")
            )
            if audio_error is None:
                for backend_state in runtime_diagnostics.get("backends", []):
                    if backend_state.get("last_error"):
                        audio_error = backend_state["last_error"]
                        break
        engine_states = {
            channel: manager.current_state_event(channel) for channel in SUPPORTED_CHANNELS
        }
        audio_diagnostics = _audio_diagnostics_snapshot(runtime)
        correction_diagnostics = _correction_diagnostics_snapshot(patch_worker)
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
            "audio_runtime": runtime_diagnostics,
            "audio_diagnostics": audio_diagnostics,
            "correction_diagnostics": correction_diagnostics,
            "engine_diagnostics": engine_diagnostics,
            "audio_stop_error": application.state.audio_stop_error,
            "env_exists": config.env_path.is_file(),
            "needs_setup": config.needs_setup,
            "key_mask": config.key_mask,
            "build_edition": config.build_edition,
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
                # Native visibility is not consent to start metered translation.
                # Only /api/overlay/launch may enable realtime; tray/display-only shows stay gated.
                manager.paused = not application.state.realtime_enabled
                runtime_active = runtime is not None and runtime.is_running
                if not native_visible and (
                    application.state.realtime_enabled
                    or manager.active_client_count("main") > 0
                    or runtime_active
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
            environment["SEMA_ATTACH_BACKEND_URL"] = (
                f"http://{OVERLAY_CONTROL_HOST}:{actual_port}"
            )
            environment["SEMA_OWNER_PID"] = str(os.getpid())
            instance_token = getattr(application.state, "instance_token", None)
            if instance_token:
                environment["SEMA_INSTANCE_TOKEN"] = str(instance_token)
            environment["SEMA_NO_OPEN_SETTINGS"] = "1"
            # Keep the pre-rename aliases during the upgrade window so an old
            # host binary launched by a fresh sidecar can still attach safely.
            environment["HARRY_ATTACH_BACKEND_URL"] = environment["SEMA_ATTACH_BACKEND_URL"]
            environment["HARRY_OWNER_PID"] = environment["SEMA_OWNER_PID"]
            if instance_token:
                environment["HARRY_INSTANCE_TOKEN"] = environment["SEMA_INSTANCE_TOKEN"]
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
    def audio_devices() -> dict[str, Any]:
        probe = probe_system_audio()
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
        if mode not in {"microphone", "system", "both"}:
            return {"ok": False, "status": "invalid_mode"}
        probe, probe_error = await _probe_system_audio_bounded()
        settings = store().update_settings({"audio_input": mode})
        manager.set_audio_source(mode)
        if runtime is not None and runtime.is_running:
            await asyncio.to_thread(runtime.refresh_source)
        await _broadcast_config_update(settings)

        if probe is None:
            timed_out = probe_error is None
            probe_status = "probe_timeout" if timed_out else "unavailable"
            hint = (
                "音频设备探测超时，模式已保存；请检查音频驱动后重试。"
                if timed_out
                else "音频设备探测失败，模式已保存；请检查设备与权限后重试。"
            )
        else:
            probe_status = probe.status
            hint = probe.hint

        probe_available = probe is not None and probe.status == "available"
        if mode == "microphone":
            return {
                "ok": True,
                "status": probe_status,
                "channel_b_status": "idle",
                "system_audio_idle": True,
                "hint": hint,
                "settings": settings,
            }
        if not probe_available:
            return {
                "ok": False,
                "status": probe_status,
                "channel_b_status": probe_status,
                "system_audio_idle": True,
                "hint": hint,
                "settings": settings,
            }
        return {
            "ok": True,
            "status": "available",
            "channel_b_status": "available",
            "system_audio_idle": False,
            "hint": hint,
            "settings": settings,
        }

    async def _invalidate_account_session() -> None:
        account_sessions.clear()
        await _clear_account_credential()

    @application.get("/api/account/session")
    async def get_account_session(request: Request) -> JSONResponse:
        if not account_edition_enabled():
            return JSONResponse(
                status_code=403,
                content=account_edition_disabled_response(),
            )
        cached = account_sessions.load()
        if cached is None:
            if store().managed_credential_active:
                async with account_sync_lock:
                    if (
                        account_sessions.load() is None
                        and store().managed_credential_active
                    ):
                        await _invalidate_account_session()
            return JSONResponse(
                content=_account_unauthenticated_response("login_required")
            )
        refresh_value = str(request.query_params.get("refresh", "1")).strip().casefold()
        should_refresh = refresh_value not in {"0", "false", "no"}
        if not should_refresh:
            if _local_credential_matches(cached):
                return JSONResponse(content=_account_session_response(cached))
        synced = await _refresh_account_session(cached)
        if not synced.get("authenticated"):
            return JSONResponse(
                content=_account_unauthenticated_response(
                    str(synced.get("code") or "account_gateway_error"),
                    str(synced.get("message") or ""),
                )
            )
        return JSONResponse(
            content=_account_session_response(
                synced["cached"],
                offline=bool(synced.get("offline")),
                warning=str(synced.get("warning") or ""),
                message=str(synced.get("message") or ""),
            )
        )

    @application.post("/api/account/login")
    async def login_account(request: Request) -> JSONResponse:
        if not account_edition_enabled():
            return JSONResponse(
                status_code=403,
                content=account_edition_disabled_response(),
            )
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(
                status_code=400,
                content={"error": "invalid_json", "message": "登录请求格式无效"},
            )
        if not isinstance(payload, dict):
            return JSONResponse(
                status_code=400,
                content={"error": "invalid_json", "message": "登录请求格式无效"},
            )
        username = str(payload.get("username") or "").strip()
        password = str(payload.get("password") or "")
        if not username or not password:
            return JSONResponse(
                status_code=400,
                content={"error": "invalid_request", "message": "请输入账号和密码"},
            )
        client = get_account_client()
        access_token = ""
        try:
            login_payload = await asyncio.to_thread(
                client.login,
                username,
                password,
                client_label="Sema Desktop",
            )
            password = ""
            access_token = str(login_payload.get("access_token") or "").strip()
            if not access_token:
                raise AccountGatewayError(
                    "account_gateway_invalid_response",
                    "账号服务未返回有效登录会话",
                    status=502,
                )
            credential_payload = await asyncio.to_thread(
                client.fetch_credential,
                access_token,
            )
            credential = (
                credential_payload.get("credential")
                if isinstance(credential_payload.get("credential"), dict)
                else {}
            )
            if not credential:
                raise AccountGatewayError(
                    "account_gateway_invalid_response",
                    "账号服务未返回有效翻译凭据",
                    status=502,
                )
            applied = await _apply_account_credential(credential)
            account_data = (
                credential_payload.get("account")
                if isinstance(credential_payload.get("account"), dict)
                else login_payload.get("account")
            )
            if not isinstance(account_data, dict):
                account_data = {}
            cached = account_sessions.save(
                {
                    "access_token": access_token,
                    "expires_at": str(
                        login_payload.get("expires_at")
                        or credential_payload.get("session_expires_at")
                        or ""
                    ),
                    "account": account_data,
                    "credential_version": str(
                        applied.get("credential_version")
                        or credential.get("credential_version")
                        or ""
                    ),
                    "active_key_id": (
                        normalize_key_id(applied.get("key_id"))
                        or normalize_key_id(credential.get("key_id"))
                    ),
                    "key_label": str(
                        applied.get("label")
                        or credential.get("label")
                        or ""
                    ),
                    "key_mask": str(
                        applied.get("key_mask")
                        or credential.get("key_mask")
                        or ""
                    ),
                    "credential_provider": str(
                        applied.get("provider")
                        or credential.get("provider")
                        or ""
                    ),
                    "credential_model": str(
                        applied.get("model")
                        or credential.get("model")
                        or ""
                    ),
                    "keys": public_key_entries(
                        credential_payload.get("keys")
                    ),
                    "offline_usable": True,
                }
            )
            return JSONResponse(content=_account_session_response(cached))
        except AccountGatewayError as error:
            if access_token:
                try:
                    await asyncio.wait_for(
                        asyncio.to_thread(client.logout, access_token),
                        timeout=1.5,
                    )
                except Exception:
                    pass
            status_code = (
                error.status
                if 400 <= error.status < 500
                else 503
                if error.retryable
                else 502
            )
            return JSONResponse(
                status_code=status_code,
                content={
                    "error": error.code,
                    "message": error.message,
                    "authenticated": False,
                    "needs_setup": store().needs_setup,
                },
            )

    @application.post("/api/account/logout")
    async def logout_account() -> JSONResponse:
        if not account_edition_enabled():
            return JSONResponse(
                status_code=403,
                content=account_edition_disabled_response(),
            )
        cached = account_sessions.load()
        token = str(cached.get("access_token") or "") if cached else ""
        if manager.total_active_clients() > 0 or application.state.realtime_enabled:
            try:
                await _stop_main_realtime("account_logout")
            except Exception:
                pass
        if token:
            try:
                await asyncio.wait_for(
                    asyncio.to_thread(get_account_client().logout, token),
                    timeout=1.5,
                )
            except Exception:
                pass
        await _invalidate_account_session()
        return JSONResponse(
            content={
                "ok": True,
                "authenticated": False,
                "needs_setup": store().needs_setup,
            }
        )

    @application.get("/api/config")
    def get_config() -> dict[str, Any]:
        payload = store().public_config()
        payload["provider_catalog"] = engine_registry.get_catalog()
        payload["engine_states"] = {
            channel: manager.current_state_event(channel) for channel in SUPPORTED_CHANNELS
        }
        payload["account_managed"] = account_managed_active()
        payload["account"] = public_account_session()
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
            "build_edition": store().build_edition,
            "account_managed": account_managed_active(),
            "account": public_account_session(),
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
        before = store().load_settings()
        provider = str(
            patch.get("active_provider")
            or patch.get("provider")
            or before.get("active_provider")
            or "qwen"
        )
        source_lang = str(patch.get("source_lang") or before.get("source_lang") or "auto")
        target_lang = str(patch.get("target_lang") or before.get("target_lang") or "zh")
        try:
            engine_registry.validate_language_pair(provider, source_lang, target_lang)
        except UnsupportedLanguagePairError as error:
            return JSONResponse(status_code=400, content=error.as_dict())
        try:
            settings = store().update_settings(patch)
        except ValueError as error:
            return JSONResponse(status_code=400, content={"error": str(error)})
        glossary_store.set_corpus_policy(
            enabled=bool(settings.get("glossary_enabled", True)),
            wire_budget_bytes=int(settings.get("glossary_wire_budget_bytes", 4096)),
        )
        manager.set_audio_source(str(settings.get("audio_input") or "microphone"))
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
        audio_changed = (
            before.get("audio_input") != settings.get("audio_input")
            or before.get("input_device") != settings.get("input_device")
        )
        glossary_policy_changed = (
            before.get("glossary_enabled") != settings.get("glossary_enabled")
            or before.get("glossary_wire_budget_bytes")
            != settings.get("glossary_wire_budget_bytes")
        )
        await _broadcast_config_update(settings)
        if runtime is not None and runtime.is_running and audio_changed:
            await asyncio.to_thread(runtime.refresh_source)
        if runtime_changed and manager.total_active_clients() > 0:
            async with lifecycle_lock:
                channel = manager.active_channel
                controller = manager.controller(channel) if channel else None
                if controller is not None and manager.active_client_count(channel) > 0:
                    await controller.reload_session()
        elif glossary_policy_changed and manager.total_active_clients() > 0:
            await asyncio.to_thread(manager.push_glossary_update, glossary_store)
        public = store().public_config()
        return JSONResponse(
            content={
                **public,
                "provider_catalog": engine_registry.get_catalog(),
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
        before = store().load_settings()
        provider = str(
            before.get("active_provider") or before.get("provider") or "qwen"
        )
        source_lang = str(payload.get("source_lang") or before.get("source_lang") or "auto")
        target_lang = str(payload.get("target_lang") or before.get("target_lang") or "zh")
        try:
            engine_registry.validate_language_pair(provider, source_lang, target_lang)
        except UnsupportedLanguagePairError as error:
            return JSONResponse(status_code=400, content=error.as_dict())

        requested_audio = payload.get("audio_input", payload.get("audio_source"))
        settings_patch: dict[str, Any] = {
            "source_lang": source_lang,
            "target_lang": target_lang,
        }
        channel_b_status = "idle"
        system_audio_idle = True
        audio_hint = ""
        if requested_audio is not None:
            audio_mode = str(requested_audio).strip()
            if audio_mode not in {"microphone", "system", "both"}:
                return JSONResponse(
                    status_code=400,
                    content={"error": "invalid_audio_input"},
                )
            settings_patch["audio_input"] = audio_mode
            if audio_mode in {"system", "both"}:
                probe, probe_error = await _probe_system_audio_bounded()
                if probe is None:
                    channel_b_status = (
                        "probe_timeout" if probe_error is None else "unavailable"
                    )
                    audio_hint = (
                        "音频设备探测超时，模式已保存；请检查音频驱动后重试。"
                        if probe_error is None
                        else "音频设备探测失败，模式已保存；请检查设备与权限后重试。"
                    )
                    system_audio_idle = True
                elif probe.status == "available":
                    channel_b_status = "available"
                    audio_hint = probe.hint
                    system_audio_idle = False
                else:
                    channel_b_status = probe.status
                    audio_hint = probe.hint
                    system_audio_idle = True
            else:
                channel_b_status = "idle"
                system_audio_idle = True

        settings = store().update_settings(settings_patch)
        manager.set_audio_source(
            str(settings.get("audio_input") or "microphone")
        )
        if runtime is not None and runtime.is_running:
            await asyncio.to_thread(runtime.refresh_source)
        manager.set_channel_languages("main", source_lang, target_lang)
        controller = manager.controller("main")
        if controller is not None and manager.active_client_count("main") > 0:
            async with lifecycle_lock:
                await manager.activate_channel("main")
                await controller.reload_session()
        else:
            await manager.reset_channel_session_async("main")
            await manager.broadcast_to_channel(
                "main",
                {"type": "session_reset", "channel": "main"},
            )
        await _broadcast_config_update(settings)
        return JSONResponse(
            content={
                "ok": True,
                "settings": settings,
                "user_settings": settings,
                "channel_b_status": channel_b_status,
                "system_audio_idle": system_audio_idle,
                "hint": audio_hint,
                "engine_state": manager.current_state_event("main"),
            }
        )

    @application.post("/api/config/secrets")
    async def post_secret(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"error": "invalid_json"})
        if account_managed_active():
            return JSONResponse(
                status_code=403,
                content={
                    "error": "account_managed",
                    "message": "当前翻译密钥由测试账号统一管理，不能手动覆盖。",
                },
            )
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
            key_mask = (
                "已配置（不回传）"
                if store().alibaba_credentials_status()["ready"]
                else ""
            )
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

    async def _provider_test_unlocked(request: Request) -> JSONResponse:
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
        if provider == "aidge_bidirectional":
            credentials = store().alibaba_credentials_status()
            if not credentials["ready"]:
                result = _aidge_missing_credentials_result(
                    list(credentials["missing_fields"])
                )
                status_code = 400
            else:
                controller = manager.controller("main")
                if controller is None:
                    result = _provider_test_payload(
                        provider,
                        ok=False,
                        error_code="session_controller_unavailable",
                        message="本地实时会话控制器不可用",
                        hint="请稍后重试，或重启应用。",
                        checked_at=_provider_test_checked_at(),
                    )
                    status_code = 503
                else:
                    engine = AidgeBidirectionalAdapter(
                        access_key_id=store().get_env_value(
                            "ALIBABA_CLOUD_ACCESS_KEY_ID"
                        ),
                        access_key_secret=store().get_env_value(
                            "ALIBABA_CLOUD_ACCESS_KEY_SECRET"
                        ),
                        event_callback=lambda _event: None,
                    )
                    started = time.perf_counter()
                    checked_at = _provider_test_checked_at()
                    if not await controller.adopt_probe_engine(engine):
                        result = _provider_test_payload(
                            provider,
                            ok=False,
                            error_code="realtime_session_active",
                            message="实时翻译会话正在运行",
                            hint="请先停止实时翻译，再测试连接。",
                            checked_at=checked_at,
                        )
                        status_code = 409
                    else:
                        try:
                            result = await asyncio.to_thread(
                                _wait_for_aidge_probe_result,
                                engine,
                                started=started,
                                checked_at=checked_at,
                            )
                        finally:
                            if controller.engine is engine:
                                try:
                                    await controller.stop()
                                except TimeoutError:
                                    mark_timeout = getattr(
                                        controller,
                                        "mark_close_timeout",
                                        None,
                                    )
                                    if callable(mark_timeout):
                                        mark_timeout()
                                except Exception:
                                    pass
                        if controller.close_incomplete:
                            result = _provider_test_payload(
                                provider,
                                ok=False,
                                error_code="provider_probe_shutdown_incomplete",
                                message="测试会话未能完全关闭",
                                hint="请稍后重试，避免同时启动新的翻译会话。",
                                checked_at=checked_at,
                            )
                            status_code = 503
                        else:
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
                workspace_id=(
                    store().get_env_value("WORKSPACE_ID")
                    or store().get_env_value("DASHSCOPE_WORKSPACE_ID")
                    if store().managed_credential_active
                    else str(
                        payload.get("workspace_id")
                        or settings.get("workspace_id")
                        or ""
                    )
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

    @application.post("/api/providers/test")
    async def provider_test(request: Request) -> JSONResponse:
        # Share admission with realtime sessions so a probe cannot overlap a live upstream.
        async with lifecycle_lock:
            active_engine = any(
                (controller := manager.controller(channel)) is not None
                and controller.engine is not None
                and controller.engine.current_state
                not in {
                    EngineState.IDLE,
                    EngineState.CLOSED,
                    EngineState.AUTH_ERROR,
                    EngineState.QUOTA_ERROR,
                }
                for channel in SUPPORTED_CHANNELS
            )
            if (
                application.state.realtime_enabled
                or manager.total_active_clients() > 0
                or active_engine
                or manager.has_incomplete_engine_close()
                or bool(runtime and runtime.is_running)
            ):
                return JSONResponse(
                    status_code=409,
                    content={
                        "ok": False,
                        "error_code": "realtime_session_active",
                        "error": "realtime_session_active",
                        "message": "实时翻译会话正在运行",
                        "hint": "请先停止实时翻译，再测试连接。",
                    },
                )
            return await _provider_test_unlocked(request)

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
        engine_snapshot: dict[str, Any] = {}
        for key in (
            "type",
            "channel",
            "state",
            "health_status",
            "reason",
            "phase",
            "session_generation",
            "reconnect_attempt",
            "backoff_seconds",
        ):
            value = raw_engine.get(key)
            if isinstance(value, bool):
                engine_snapshot[key] = value
            elif isinstance(value, (int, float)):
                engine_snapshot[key] = value
            elif isinstance(value, str):
                engine_snapshot[key] = _safe_probe_token(value)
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
                    "build_edition": current_store.build_edition,
                    "account_managed": account_managed_active(),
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
                    warnings_hook = getattr(runtime, "audio_warnings", None)
                    if runtime is not None and runtime.is_running and callable(warnings_hook):
                        for warning in warnings_hook():
                            await websocket.send_json(
                                {
                                    "type": "audio_state",
                                    "state": "degraded",
                                    "reason": warning["code"],
                                    "source": warning["source"],
                                    "message": warning["message"],
                                    "hint": warning["hint"],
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
    parser = argparse.ArgumentParser(description="Sema Sidecar")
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
    # create_app() already wired this same ConfigStore into the session
    # manager's lock-free runtime readiness callback. Replacing it here would
    # leave the manager reading a stale "needs_setup" snapshot after the user
    # saves credentials through the API.
    store = runtime_app.state.config_store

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

    def clear_owned_runtime_records() -> None:
        state_cleared = clear_runtime_state(
            runtime_state_file,
            expected_pid=os.getpid(),
            expected_port=actual_port,
            expected_instance_token=instance_token,
        )
        if state_cleared:
            clear_runtime_port(runtime_port_file, actual_port)

    async def shutdown_runtime() -> None:
        if IS_WINDOWS:
            # Publish shutdown before WebSocket and lifespan work can delay
            # cleanup of the one-file process under the host's job object.
            clear_owned_runtime_records()
        try:
            await runtime_app.state.shutdown_active_sockets()
        finally:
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
        clear_owned_runtime_records()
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
            # A second desktop edition (for example account followed by
            # local_key) may share the same project root. Tauri receives this
            # sidecar's port from the stdout handshake and does not require
            # ownership of the global runtime files. Keep serving without
            # taking over the other live instance's state or port file.
            print(
                "runtime_state.json 属于另一个存活实例；本实例仅在独立端口运行，不接管全局状态文件。",
                file=sys.stderr,
                flush=True,
            )
        else:
            write_runtime_port(runtime_port_file, actual_port)
        ready = {
            "event": "sidecar_ready",
            "type": "sidecar_ready",
            "port": actual_port,
            "pid": os.getpid(),
            "needs_setup": store.needs_setup,
            "build_edition": store.build_edition,
            "runtime_state_published": state_published,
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
    raise SystemExit(main())
