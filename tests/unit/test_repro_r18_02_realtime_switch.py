from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from app.engines.base import EngineState
from app.main import create_app
from tests.unit.test_repro_r18_01_quiet_launch_and_stop import (
    PLACEHOLDER,
    asgi_http_request,
)


class PassiveConfigSocket:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.closed = False

    async def send_json(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    async def close(self, code: int = 1000) -> None:
        self.closed = True


class CountingController:
    def __init__(self) -> None:
        self.start_calls = 0

    async def start(self) -> bool:
        self.start_calls += 1
        return True

    async def stop(self) -> None:
        return

    async def stop_if_idle(self) -> None:
        return


class EngineTracker:
    def __init__(
        self,
        *,
        close_delay: float = 0.0,
        close_gate: threading.Event | None = None,
    ) -> None:
        self.close_delay = close_delay
        self.close_gate = close_gate
        self._lock = threading.Lock()
        self.engines: list[TrackedEngine] = []
        self.active_ids: set[int] = set()
        self.max_active = 0
        self.lifecycle_events: list[tuple[str, int]] = []

    def factory(self, **kwargs: Any) -> "TrackedEngine":
        callback = kwargs.get("event_callback")
        with self._lock:
            engine = TrackedEngine(
                engine_id=len(self.engines),
                tracker=self,
                event_callback=callback if callable(callback) else None,
            )
            self.engines.append(engine)
            self.lifecycle_events.append(("created", engine.engine_id))
        return engine

    def on_connect(self, engine: "TrackedEngine") -> None:
        with self._lock:
            self.active_ids.add(engine.engine_id)
            self.max_active = max(self.max_active, len(self.active_ids))
            self.lifecycle_events.append(("connected", engine.engine_id))

    def on_close_start(self, engine: "TrackedEngine") -> None:
        with self._lock:
            self.lifecycle_events.append(("close_started", engine.engine_id))

    def on_close_finish(self, engine: "TrackedEngine") -> None:
        with self._lock:
            self.active_ids.discard(engine.engine_id)
            self.lifecycle_events.append(("closed", engine.engine_id))

    @property
    def active_count(self) -> int:
        with self._lock:
            return len(self.active_ids)


class TrackedEngine:
    def __init__(
        self,
        *,
        engine_id: int,
        tracker: EngineTracker,
        event_callback: Any | None,
    ) -> None:
        self.engine_id = engine_id
        self.tracker = tracker
        self.event_callback = event_callback
        self.current_state = EngineState.IDLE
        self.session_update_count = 0
        self.close_started = threading.Event()
        self.close_finished = threading.Event()
        self.closed = False

    def connect(self) -> bool:
        self.current_state = EngineState.READY
        self.session_update_count = 1
        self.tracker.on_connect(self)
        return True

    def send_audio_chunk(self, _pcm_bytes: bytes) -> bool:
        return False

    send_audio = send_audio_chunk

    def live_update_session(
        self,
        _source_lang: str,
        _target_lang: str,
        _corpus_phrases: object,
        _hotwords: object = None,
    ) -> bool:
        return False

    def update_api_key(
        self,
        _api_key: str,
        _workspace_id: str | None = None,
    ) -> None:
        return None

    def commit_turn(self) -> bool:
        return False

    def close(self) -> None:
        self.tracker.on_close_start(self)
        self.close_started.set()
        if self.tracker.close_gate is not None:
            self.tracker.close_gate.wait(timeout=5.0)
        if self.tracker.close_delay > 0:
            time.sleep(self.tracker.close_delay)
        self.current_state = EngineState.CLOSED
        self.closed = True
        self.close_finished.set()
        self.tracker.on_close_finish(self)

    def state_event(self) -> dict[str, Any]:
        return {
            "type": "engine_state",
            "state": self.current_state.value,
            "health_status": self.current_state.value,
            "reason": "",
        }


class RecordingChannelClient:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.closed = False

    async def send_text(self, message: str) -> None:
        self.events.append(json.loads(message))

    async def close(self, **_kwargs: Any) -> None:
        self.closed = True


class WebSocketSession:
    def __init__(
        self,
        application: Any,
        *,
        port: int,
        channel: str = "main",
    ) -> None:
        self.messages: list[dict[str, Any]] = []
        self.disconnect = asyncio.Event()
        self._connected = False
        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "scheme": "ws",
            "path": f"/ws/{channel}",
            "raw_path": f"/ws/{channel}".encode("ascii"),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"host", b"testserver")],
            "server": ("testserver", 80),
            "client": ("127.0.0.1", port),
            "subprotocols": [],
            "state": {},
        }

        async def receive() -> dict[str, Any]:
            if not self._connected:
                self._connected = True
                return {"type": "websocket.connect"}
            await self.disconnect.wait()
            return {"type": "websocket.disconnect", "code": 1000}

        async def send(message: dict[str, Any]) -> None:
            if message.get("type") != "websocket.send":
                return
            payload = message.get("text")
            if payload is None:
                payload = message.get("bytes", b"").decode("utf-8")
            if isinstance(payload, str):
                self.messages.append(json.loads(payload))

        self.task = asyncio.create_task(application(scope, receive, send))

    async def finish(self, *, timeout: float = 3.0) -> None:
        self.disconnect.set()
        if self.task.done():
            await self.task
            return
        await asyncio.wait_for(self.task, timeout=timeout)


async def wait_until(
    predicate: Any,
    *,
    timeout: float = 3.0,
    message: str = "condition was not satisfied before timeout",
) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(message)


class ReproR1802RealtimeSwitchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "config").mkdir()
        (self.root / ".env.example").write_text(
            f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_status_and_config_push_share_realtime_enabled_snapshot(self) -> None:
        application = create_app(self.root, enable_audio_capture=False)
        passive_socket = PassiveConfigSocket()
        application.state.passive_config_sockets.add(passive_socket)

        async def run_scenario() -> tuple[dict[str, Any], dict[str, Any]]:
            registered = await asgi_http_request(
                application,
                "/api/overlay/register",
                method="POST",
                payload={
                    "control_url": "http://127.0.0.1:43210",
                    "visible": False,
                },
            )
            with patch(
                "app.main._overlay_control_health",
                return_value={"ok": True, "visible": False},
            ):
                status = await asgi_http_request(
                    application,
                    "/api/overlay/status",
                )
            return registered.json(), status.json()

        registered, status = asyncio.run(run_scenario())
        self.assertFalse(registered["visible"])
        self.assertFalse(registered["realtime_enabled"])
        self.assertFalse(status["visible"])
        self.assertFalse(status["realtime_enabled"])
        self.assertTrue(status["registered"])
        self.assertEqual(status["fallback_url"], "/hud?fallback=browser")

        event = passive_socket.events[-1]
        self.assertEqual(event["type"], "overlay_status")
        self.assertEqual(event["overlay"]["visible"], status["visible"])
        self.assertEqual(
            event["overlay"]["realtime_enabled"],
            status["realtime_enabled"],
        )
        self.assertEqual(
            event["overlay"]["registered"],
            status["registered"],
        )

    def test_launch_and_hide_broadcast_the_authoritative_override_state(self) -> None:
        application = create_app(self.root, enable_audio_capture=False)
        passive_socket = PassiveConfigSocket()
        application.state.passive_config_sockets.add(passive_socket)

        async def run_scenario() -> tuple[dict[str, Any], dict[str, Any]]:
            await asgi_http_request(
                application,
                "/api/overlay/register",
                method="POST",
                payload={
                    "control_url": "http://127.0.0.1:43210",
                    "visible": False,
                },
            )
            with patch("app.main._overlay_control_request", return_value=True):
                launched = await asgi_http_request(
                    application,
                    "/api/overlay/launch",
                    method="POST",
                    payload={},
                )
                hidden = await asgi_http_request(
                    application,
                    "/api/overlay/hide",
                    method="POST",
                    payload={},
                )
            return launched.json(), hidden.json()

        launched, hidden = asyncio.run(run_scenario())
        self.assertTrue(launched["ok"])
        self.assertTrue(launched["realtime_enabled"])
        self.assertTrue(hidden["ok"])
        self.assertFalse(hidden["realtime_enabled"])

        overlay_events = [
            event
            for event in passive_socket.events
            if event.get("type") == "overlay_status"
        ]
        self.assertEqual(
            [event["overlay"]["realtime_enabled"] for event in overlay_events],
            [False, True, False],
        )

    def test_config_handshake_is_passive_and_emits_overlay_snapshot(self) -> None:
        application = create_app(self.root, enable_audio_capture=False)
        controller = CountingController()
        manager = application.state.session_manager
        manager.register_controller("main", controller)
        messages: list[dict[str, Any]] = []
        receive_count = 0

        async def receive() -> dict[str, Any]:
            nonlocal receive_count
            receive_count += 1
            if receive_count == 1:
                return {"type": "websocket.connect"}
            return {"type": "websocket.disconnect", "code": 1000}

        async def send(message: dict[str, Any]) -> None:
            messages.append(message)

        asyncio.run(
            application(
                {
                    "type": "websocket",
                    "asgi": {"version": "3.0", "spec_version": "2.3"},
                    "http_version": "1.1",
                    "scheme": "ws",
                    "path": "/ws/config",
                    "raw_path": b"/ws/config",
                    "query_string": b"",
                    "root_path": "",
                    "headers": [(b"host", b"testserver")],
                    "server": ("testserver", 80),
                    "client": ("127.0.0.1", 50002),
                    "subprotocols": [],
                    "state": {},
                },
                receive,
                send,
            )
        )

        events = [
            json.loads(message["text"])
            for message in messages
            if message.get("type") == "websocket.send"
        ]
        self.assertEqual(events[0]["type"], "config_updated")
        self.assertEqual(events[1]["type"], "overlay_status")
        self.assertIn("engine_states", events[0])
        self.assertEqual(
            events[0]["engine_states"]["main"]["type"],
            "engine_state",
        )
        self.assertEqual(events[0]["engine_states"]["main"]["state"], "idle")
        self.assertIn("realtime_enabled", events[1]["overlay"])
        self.assertEqual(controller.start_calls, 0)
        self.assertEqual(manager.active_client_count("main"), 0)

    def test_cancelled_close_keeps_barrier_before_restart(self) -> None:
        application = create_app(self.root, enable_audio_capture=False)
        manager = application.state.session_manager
        manager.needs_setup = lambda: False
        close_gate = threading.Event()
        tracker = EngineTracker(close_gate=close_gate)
        application.state.engine_registry.register("qwen", tracker.factory)
        manager.add_client("main", object())
        controller = manager.controller("main")
        assert controller is not None

        async def scenario() -> None:
            restart_task: asyncio.Task[bool] | None = None
            try:
                self.assertTrue(await controller.start())
                first = tracker.engines[0]
                stop_task = asyncio.create_task(controller.stop())
                await wait_until(lambda: first.close_started.is_set())
                stop_task.cancel()
                await asyncio.gather(stop_task, return_exceptions=True)

                self.assertTrue(controller.is_closing)
                restart_task = asyncio.create_task(controller.start())
                await asyncio.sleep(0.05)
                self.assertEqual(len(tracker.engines), 1)
                self.assertFalse(restart_task.done())

                close_gate.set()
                self.assertTrue(await asyncio.wait_for(restart_task, timeout=2.0))
                restart_task = None
                self.assertEqual(len(tracker.engines), 2)
                self.assertEqual(tracker.max_active, 1)
                self.assertTrue(first.close_finished.is_set())
            finally:
                close_gate.set()
                if restart_task is not None:
                    await asyncio.gather(restart_task, return_exceptions=True)
                await controller.stop()

        asyncio.run(scenario())

    def test_slow_close_serializes_hide_disconnect_and_recovery(self) -> None:
        application = create_app(self.root, enable_audio_capture=False)
        manager = application.state.session_manager
        manager.needs_setup = lambda: False
        application.state.overlay_gate_active = True
        application.state.overlay_visible = True
        application.state.realtime_enabled = True
        application.state.overlay_control_url = "http://127.0.0.1:43210"
        manager.paused = False
        tracker = EngineTracker(close_delay=1.15)
        application.state.engine_registry.register("qwen", tracker.factory)
        passive_socket = PassiveConfigSocket()
        application.state.passive_config_sockets.add(passive_socket)

        async def scenario() -> None:
            loop = asyncio.get_running_loop()
            manager.bind_loop(loop)
            ws1 = WebSocketSession(application, port=51001)
            ws2: WebSocketSession | None = None
            ws3: WebSocketSession | None = None
            hide_task: asyncio.Task[Any] | None = None
            launch_task: asyncio.Task[Any] | None = None
            try:
                await wait_until(
                    lambda: len(tracker.engines) == 1
                    and any(
                        message.get("state") == "ready"
                        for message in ws1.messages
                    )
                )
                first = tracker.engines[0]
                hide_task = asyncio.create_task(
                    asgi_http_request(
                        application,
                        "/api/overlay/hide",
                        method="POST",
                        payload={},
                    )
                )
                await wait_until(lambda: first.close_started.is_set())

                ws1.disconnect.set()
                with patch(
                    "app.main._overlay_control_request",
                    return_value=True,
                ):
                    launch_task = asyncio.create_task(
                        asgi_http_request(
                            application,
                            "/api/overlay/launch",
                            method="POST",
                            payload={},
                        )
                    )
                ws2 = WebSocketSession(application, port=51002)

                with patch(
                    "app.main._health_audio",
                    return_value=("skipped", [], None),
                ):
                    health_started = loop.time()
                    health = await asyncio.wait_for(
                        asgi_http_request(application, "/api/health"),
                        timeout=0.5,
                    )
                    health_elapsed = loop.time() - health_started
                self.assertEqual(health.status, 200)
                self.assertLess(health_elapsed, 0.5)

                await asyncio.sleep(1.05)
                self.assertFalse(
                    hide_task.done(),
                    "slow engine close was abandoned when the old 1s timeout expired",
                )

                hidden = await asyncio.wait_for(hide_task, timeout=3.0)
                hide_task = None
                self.assertEqual(hidden.status, 200)
                self.assertTrue(hidden.json()["ok"])
                launched = await asyncio.wait_for(launch_task, timeout=2.0)
                launch_task = None
                self.assertEqual(launched.status, 200)
                await wait_until(lambda: ws1.task.done())
                await wait_until(lambda: ws2.task.done())
                self.assertEqual(len(tracker.engines), 1)
                self.assertEqual(tracker.active_count, 0)
                self.assertTrue(
                    any(
                        message.get("state") == "stopping"
                        for message in ws1.messages
                    )
                )

                ws3 = WebSocketSession(application, port=51003)
                await wait_until(
                    lambda: len(tracker.engines) == 2
                    and any(
                        message.get("state") == "ready"
                        for message in ws3.messages
                    )
                )
                self.assertEqual(tracker.max_active, 1)
                events = tracker.lifecycle_events
                first_closed = events.index(("closed", 0))
                second_created = events.index(("created", 1))
                self.assertLess(first_closed, second_created)

                callback = first.event_callback
                self.assertTrue(callable(callback))
                callback(
                    {
                        "type": "subtitle",
                        "id": 77,
                        "source_text": "old",
                        "target_text": "OLD-STALE",
                        "is_final": True,
                    }
                )
                await asyncio.sleep(0.1)
                self.assertFalse(
                    any(
                        message.get("target_text") == "OLD-STALE"
                        for message in ws3.messages
                    )
                )
                self.assertEqual(tracker.max_active, 1)
                await ws3.finish()
                ws3 = None
            finally:
                for ws in (ws1, ws2, ws3):
                    if ws is None:
                        continue
                    ws.disconnect.set()
                    if not ws.task.done():
                        ws.task.cancel()
                    await asyncio.gather(ws.task, return_exceptions=True)
                for task in (hide_task, launch_task):
                    if task is not None and not task.done():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                await manager.stop_all()

        with patch("app.main._overlay_control_request", return_value=True):
            asyncio.run(scenario())

    def test_close_timeout_is_observable_and_blocks_overlapping_start(self) -> None:
        close_gate = threading.Event()
        tracker = EngineTracker(close_gate=close_gate)
        with patch("app.main.ENGINE_CLOSE_TIMEOUT_SECONDS", 0.15):
            application = create_app(self.root, enable_audio_capture=False)
            manager = application.state.session_manager
            manager.needs_setup = lambda: False
            application.state.overlay_gate_active = True
            application.state.overlay_visible = True
            application.state.realtime_enabled = True
            application.state.overlay_control_url = "http://127.0.0.1:43210"
            manager.paused = False
            application.state.engine_registry.register("qwen", tracker.factory)
            passive_socket = PassiveConfigSocket()
            application.state.passive_config_sockets.add(passive_socket)
            controller = manager.controller("main")
            assert controller is not None

            async def scenario() -> None:
                loop = asyncio.get_running_loop()
                manager.bind_loop(loop)
                ws1 = WebSocketSession(application, port=52001)
                ws2: WebSocketSession | None = None
                ws3: WebSocketSession | None = None
                try:
                    await wait_until(
                        lambda: len(tracker.engines) == 1
                        and any(
                            message.get("state") == "ready"
                            for message in ws1.messages
                        )
                    )
                    first = tracker.engines[0]
                    started = loop.time()
                    hidden = await asyncio.wait_for(
                        asgi_http_request(
                            application,
                            "/api/overlay/hide",
                            method="POST",
                            payload={},
                        ),
                        timeout=1.0,
                    )
                    elapsed = loop.time() - started
                    self.assertEqual(hidden.status, 503)
                    self.assertIn("TimeoutError", hidden.json()["stop_error"])
                    self.assertLess(elapsed, 0.8)
                    self.assertTrue(controller.is_closing)
                    ws1.disconnect.set()
                    await wait_until(lambda: ws1.task.done())

                    await wait_until(
                        lambda: any(
                            event.get("type") == "engine_state"
                            and event.get("state") == "error"
                            and event.get("reason") == "engine_close_timeout"
                            and event.get("close_pending") is True
                            for event in passive_socket.events
                        )
                    )
                    self.assertEqual(len(tracker.engines), 1)

                    with patch(
                        "app.main._overlay_control_request",
                        return_value=True,
                    ):
                        launched = await asgi_http_request(
                            application,
                            "/api/overlay/launch",
                            method="POST",
                            payload={},
                        )
                    self.assertEqual(launched.status, 200)
                    ws2 = WebSocketSession(application, port=52002)
                    await asyncio.wait_for(ws2.task, timeout=1.0)
                    self.assertEqual(len(tracker.engines), 1)
                    self.assertTrue(
                        any(
                            message.get("state") == "error"
                            and message.get("reason") == "engine_close_timeout"
                            for message in ws2.messages
                        )
                    )

                    close_gate.set()
                    await wait_until(lambda: first.close_finished.is_set())
                    ws3 = WebSocketSession(application, port=52003)
                    await wait_until(
                        lambda: len(tracker.engines) == 2
                        and any(
                            message.get("state") == "ready"
                            for message in ws3.messages
                        )
                    )
                    self.assertEqual(tracker.max_active, 1)
                    await ws3.finish()
                    ws3 = None
                finally:
                    close_gate.set()
                    for ws in (ws1, ws2, ws3):
                        if ws is None:
                            continue
                        ws.disconnect.set()
                        if not ws.task.done():
                            ws.task.cancel()
                        await asyncio.gather(ws.task, return_exceptions=True)
                    await manager.stop_all()

            with patch(
                "app.main._overlay_control_request",
                return_value=True,
            ):
                asyncio.run(scenario())

    def test_config_socket_receives_safe_engine_state_changes(self) -> None:
        application = create_app(self.root, enable_audio_capture=False)
        manager = application.state.session_manager
        manager.needs_setup = lambda: False
        tracker = EngineTracker()
        application.state.engine_registry.register("qwen", tracker.factory)
        manager.add_client("main", RecordingChannelClient())
        passive_socket = PassiveConfigSocket()
        application.state.passive_config_sockets.add(passive_socket)
        controller = manager.controller("main")
        assert controller is not None

        async def scenario() -> None:
            manager.bind_loop(asyncio.get_running_loop())
            self.assertTrue(await controller.start())
            await wait_until(
                lambda: any(
                    event.get("type") == "engine_state"
                    and event.get("state") == "ready"
                    for event in passive_socket.events
                )
            )
            engine = tracker.engines[0]
            self.assertTrue(callable(engine.event_callback))
            engine.event_callback(
                {
                    "type": "engine_state",
                    "state": "reconnecting",
                    "reason": "Bearer SECRET-TOKEN-42",
                    "health_status": "reconnecting(backoff)",
                    "backoff_seconds": 1.25,
                    "reconnect_attempt": 2,
                    "api_key": "SECRET-TOKEN-42",
                }
            )
            await wait_until(
                lambda: any(
                    event.get("type") == "engine_state"
                    and event.get("state") == "reconnecting"
                    for event in passive_socket.events
                )
            )
            reconnecting = next(
                event
                for event in passive_socket.events
                if event.get("type") == "engine_state"
                and event.get("state") == "reconnecting"
            )
            self.assertNotIn("SECRET-TOKEN-42", json.dumps(passive_socket.events))
            self.assertEqual(reconnecting["reason"], "upstream_error")
            self.assertNotIn("api_key", reconnecting)
            self.assertEqual(reconnecting["backoff_seconds"], 1.25)
            self.assertEqual(reconnecting["reconnect_attempt"], 2)

            await controller.stop()
            await wait_until(
                lambda: any(
                    event.get("type") == "engine_state"
                    and event.get("state") == "idle"
                    and event.get("reason") == "session_stopped"
                    for event in passive_socket.events
                )
            )
            states = [
                event.get("state")
                for event in passive_socket.events
                if event.get("type") == "engine_state"
            ]
            self.assertIn("connecting", states)
            self.assertIn("ready", states)
            self.assertIn("stopping", states)
            self.assertIn("idle", states)
            generations = {
                event.get("session_generation")
                for event in passive_socket.events
                if event.get("type") == "engine_state"
            }
            self.assertEqual(generations, {controller.generation})

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
