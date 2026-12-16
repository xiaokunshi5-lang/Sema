from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config_store import ConfigStore
from app.engines.base import EngineState
from app.main import create_app, probe_aidge_bidirectional_connection
from tests.unit.test_bootstrap_config import asgi_request


class FakeProbeAdapter:
    def __init__(
        self,
        *,
        state: EngineState = EngineState.IDLE,
        handshake_state: str | None = None,
        upstream_code: str = "",
    ) -> None:
        self._initial_state = state
        self.current_state = state
        self.handshake_state = handshake_state or state.value
        self.upstream_code = upstream_code
        self.closed = False

    def connect(self) -> bool:
        if self._initial_state == EngineState.IDLE:
            self.current_state = EngineState.READY
        return True

    def diagnostics_snapshot(self) -> dict[str, object]:
        return {
            "handshake_state": self.handshake_state,
            "errors": {"last_code": self.upstream_code},
        }

    def close(self) -> None:
        self.closed = True
        self.current_state = EngineState.CLOSED

    def send_audio(self, _pcm: bytes) -> bool:
        return self.current_state == EngineState.READY

    def state_event(self) -> dict[str, str]:
        return {
            "type": "engine_state",
            "state": self.current_state.value,
            "reason": "",
        }


def asyncio_run(awaitable: object) -> object:
    return asyncio.run(awaitable)  # type: ignore[arg-type]


class AidgeCredentialExperienceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "config").mkdir()
        (self.root / ".env.example").write_text(
            "DASHSCOPE_API_KEY=sk-your-dashscope-api-key-here\n"
            "WORKSPACE_ID=\n"
            "ALIBABA_CLOUD_ACCESS_KEY_ID=\n"
            "ALIBABA_CLOUD_ACCESS_KEY_SECRET=\n",
            encoding="utf-8",
        )
        self.environment = patch.dict(
            os.environ,
            {
                "DASHSCOPE_API_KEY": "",
                "ALIBABA_CLOUD_ACCESS_KEY_ID": "",
                "ALIBABA_CLOUD_ACCESS_KEY_SECRET": "",
            },
        )
        self.environment.start()

    def tearDown(self) -> None:
        self.environment.stop()
        self.temporary.cleanup()

    def test_public_config_reports_redacted_partial_and_complete_credentials(self) -> None:
        store = ConfigStore(self.root)
        initial = store.public_config()["aidge_credentials"]
        self.assertFalse(initial["ready"])
        self.assertEqual(initial["missing_fields"], ["access_key_id", "access_key_secret"])

        store.set_alibaba_access_keys("LTAI-example-id-987654", "")
        partial = store.public_config()["aidge_credentials"]
        self.assertTrue(partial["access_key_id_configured"])
        self.assertFalse(partial["access_key_secret_configured"])
        self.assertFalse(partial["ready"])
        self.assertEqual(partial["missing_fields"], ["access_key_secret"])
        self.assertEqual(partial["access_key_id_mask"], "LTAI****7654")
        self.assertNotIn("example-id", json.dumps(partial, ensure_ascii=False))

        store.set_alibaba_access_keys("", "example-secret-value")
        complete = store.public_config()["aidge_credentials"]
        self.assertTrue(complete["ready"])
        self.assertEqual(complete["missing_fields"], [])
        self.assertEqual(complete["access_key_secret_mask"], "********")
        self.assertNotIn("example-secret-value", json.dumps(complete, ensure_ascii=False))

    def test_secret_endpoint_accepts_partial_updates_without_echoing_secrets(self) -> None:
        application = create_app(self.root, enable_audio_capture=False)
        first = asyncio_run(
            asgi_request(
                application,
                "/api/config/secrets",
                method="POST",
                payload={"alibaba_access_key_id": "LTAI-example-id-987654"},
            )
        )
        self.assertEqual(first.status, 200)
        first_payload = json.loads(first.body)
        self.assertFalse(first_payload["aidge_credentials"]["ready"])
        self.assertEqual(
            first_payload["aidge_credentials"]["missing_fields"],
            ["access_key_secret"],
        )
        self.assertNotIn(b"LTAI-example-id-987654", first.body)

        update = asyncio_run(
            asgi_request(
                application,
                "/api/config",
                method="PUT",
                payload={
                    "settings": {
                        "active_provider": "aidge_bidirectional",
                        "provider": "aidge_bidirectional",
                        "translation_mode": "bidirectional",
                    }
                },
            )
        )
        self.assertEqual(update.status, 200)
        self.assertEqual(
            json.loads(update.body)["user_settings"]["active_provider"],
            "aidge_bidirectional",
        )

        second = asyncio_run(
            asgi_request(
                application,
                "/api/config/secrets",
                method="POST",
                payload={"alibaba_access_key_secret": "example-secret-value"},
            )
        )
        self.assertEqual(second.status, 200)
        second_payload = json.loads(second.body)
        self.assertTrue(second_payload["aidge_credentials"]["ready"])
        self.assertFalse(second_payload["needs_setup"])
        self.assertNotIn(b"example-secret-value", second.body)

        config = asyncio_run(asgi_request(application, "/api/config"))
        self.assertTrue(json.loads(config.body)["aidge_credentials"]["ready"])
        saved_settings = (self.root / "config" / "user_settings.json").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("example-secret-value", saved_settings)
        self.assertNotIn("LTAI-example-id-987654", saved_settings)

    def test_connection_probe_reports_success_auth_failure_and_missing_fields(self) -> None:
        missing = probe_aidge_bidirectional_connection(
            access_key_id="",
            access_key_secret="",
        )
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["error_code"], "missing_api_key")
        self.assertEqual(
            missing["missing_fields"],
            ["access_key_id", "access_key_secret"],
        )

        ready_adapter = FakeProbeAdapter()
        with patch("app.main.AidgeBidirectionalAdapter", return_value=ready_adapter):
            success = probe_aidge_bidirectional_connection(
                access_key_id="LTAI-example-id-987654",
                access_key_secret="example-secret-value",
            )
        self.assertTrue(success["ok"])
        self.assertEqual(success["handshake_stage"], "ready")
        self.assertIsNotNone(success["latency_ms"])
        self.assertTrue(ready_adapter.closed)

        auth_adapter = FakeProbeAdapter(
            state=EngineState.AUTH_ERROR,
            handshake_state="auth_error",
            upstream_code="InvalidAccessKeyId.NotFound",
        )
        with patch("app.main.AidgeBidirectionalAdapter", return_value=auth_adapter):
            failed = probe_aidge_bidirectional_connection(
                access_key_id="LTAI-example-id-987654",
                access_key_secret="wrong-secret-value",
            )
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["error_code"], "aidge_auth_failed")
        self.assertEqual(failed["upstream_error_code"], "InvalidAccessKeyId.NotFound")
        self.assertNotIn("wrong-secret-value", json.dumps(failed))
        self.assertTrue(auth_adapter.closed)

    def test_provider_test_endpoint_and_hidden_debug_route_share_safe_state(self) -> None:
        store = ConfigStore(self.root)
        store.set_alibaba_access_keys(
            "LTAI-example-id-987654",
            "example-secret-value",
        )
        store.update_settings(
            {
                "active_provider": "aidge_bidirectional",
                "provider": "aidge_bidirectional",
                "translation_mode": "bidirectional",
            }
        )
        application = create_app(self.root, enable_audio_capture=False)
        self.assertNotIn(
            "/api/debug/aidge-bidirectional",
            application.openapi()["paths"],
        )

        ready_adapter = FakeProbeAdapter()
        with patch("app.main.AidgeBidirectionalAdapter", return_value=ready_adapter):
            response = asyncio_run(
                asgi_request(
                    application,
                    "/api/providers/test",
                    method="POST",
                    payload={
                        "provider": "aidge_bidirectional",
                        "source_lang": "auto",
                        "target_lang": "zh",
                    },
                )
            )
        self.assertEqual(response.status, 200)
        test_payload = json.loads(response.body)
        self.assertTrue(test_payload["ok"])
        self.assertTrue(ready_adapter.closed)
        self.assertNotIn(b"example-secret-value", response.body)
        self.assertNotIn(b"LTAI-example-id-987654", response.body)

        debug = asyncio_run(asgi_request(application, "/api/debug/aidge-bidirectional"))
        self.assertEqual(debug.status, 200)
        debug_payload = json.loads(debug.body)
        self.assertEqual(debug_payload["schema"], "harry-debug-aidge-v1")
        self.assertTrue(debug_payload["config"]["mode_active"])
        self.assertTrue(debug_payload["config"]["ready_for_realtime"])
        self.assertTrue(
            debug_payload["config"]["credentials"]["access_key_secret_configured"]
        )
        self.assertTrue(debug_payload["last_connection_test"]["ok"])
        self.assertNotIn(b"example-secret-value", debug.body)
        self.assertNotIn(b"LTAI-example-id-987654", debug.body)

    def test_provider_test_rejects_missing_or_active_sessions(self) -> None:
        store = ConfigStore(self.root)
        store.set_alibaba_access_keys("LTAI-example-id-987654", "")
        application = create_app(self.root, enable_audio_capture=False)
        missing = asyncio_run(
            asgi_request(
                application,
                "/api/providers/test",
                method="POST",
                payload={"provider": "aidge_bidirectional"},
            )
        )
        self.assertEqual(missing.status, 400)
        payload = json.loads(missing.body)
        self.assertEqual(payload["error_code"], "missing_api_key")
        self.assertEqual(payload["missing_fields"], ["access_key_secret"])
        self.assertIn("AccessKey Secret", payload["message"])

        application.state.realtime_enabled = True
        with patch("app.main.AidgeBidirectionalAdapter") as adapter:
            active = asyncio_run(
                asgi_request(
                    application,
                    "/api/providers/test",
                    method="POST",
                    payload={"provider": "aidge_bidirectional"},
                )
            )
        self.assertEqual(active.status, 409)
        self.assertEqual(json.loads(active.body)["error_code"], "realtime_session_active")
        adapter.assert_not_called()


if __name__ == "__main__":
    unittest.main()
