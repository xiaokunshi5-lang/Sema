from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.account_client import AccountSessionStore
from app.build_edition import (
    BuildEditionError,
    normalize_build_edition,
    resolve_build_edition,
)
from app.config_store import ConfigStore
from app.main import create_app
from tests.unit.test_bootstrap_config import PLACEHOLDER, VALID_KEY, asgi_request


class BuildEditionResolutionTests(unittest.TestCase):
    def test_defaults_to_account_and_rejects_unknown_values(self) -> None:
        with patch.dict(os.environ, {"HARRY_BUILD_EDITION": ""}):
            self.assertEqual(resolve_build_edition(), "account")
        self.assertEqual(normalize_build_edition("account"), "account")
        self.assertEqual(normalize_build_edition("local_key"), "local_key")
        with self.assertRaisesRegex(BuildEditionError, "account, local_key"):
            normalize_build_edition("local-key")

    def test_frozen_build_uses_embedded_metadata_and_rejects_override(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "build_metadata.json").write_text(
                json.dumps({"build_edition": "local_key"}),
                encoding="utf-8",
            )
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", str(root), create=True),
                patch.dict(os.environ, {"HARRY_BUILD_EDITION": ""}),
            ):
                self.assertEqual(resolve_build_edition(), "local_key")
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", str(root), create=True),
                patch.dict(os.environ, {"HARRY_BUILD_EDITION": "account"}),
            ):
                with self.assertRaisesRegex(BuildEditionError, "conflicts"):
                    resolve_build_edition()

    def test_frozen_build_without_embedded_metadata_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", temporary, create=True),
                patch.dict(os.environ, {"HARRY_BUILD_EDITION": ""}),
            ):
                with self.assertRaisesRegex(BuildEditionError, "missing embedded"):
                    resolve_build_edition()


class BuildEditionApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "config").mkdir()
        (self.root / ".env.example").write_text(
            f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n",
            encoding="utf-8",
        )
        self.environment_patch = patch.dict(
            os.environ,
            {"DASHSCOPE_API_KEY": "", "HARRY_BUILD_EDITION": "local_key"},
        )
        self.environment_patch.start()

    def tearDown(self) -> None:
        self.environment_patch.stop()
        self.temporary.cleanup()

    def _request(
        self,
        application,
        path: str,
        *,
        method: str = "GET",
        payload: dict | None = None,
        query: bytes = b"",
    ):
        return asyncio.run(
            asgi_request(
                application,
                path,
                method=method,
                payload=payload,
                query_string=query,
            )
        )

    def test_local_key_edition_disables_account_api_and_keeps_manual_credentials(self) -> None:
        class MustNotCallAccountClient:
            def login(self, *_args, **_kwargs):
                raise AssertionError("local_key must not contact the account gateway")

            def me(self, *_args, **_kwargs):
                raise AssertionError("local_key must not contact the account gateway")

            def fetch_credential(self, *_args, **_kwargs):
                raise AssertionError("local_key must not contact the account gateway")

            def logout(self, *_args, **_kwargs):
                raise AssertionError("local_key must not contact the account gateway")

        session_store = AccountSessionStore(
            self.root / "config" / "account_session.json"
        )
        session_store.save(
            {
                "access_token": "stale-account-session",
                "expires_at": "2099-01-01T00:00:00Z",
                "account": {
                    "id": 8,
                    "username": "stale",
                    "display_name": "Stale account",
                },
                "credential_version": "1:1",
                "key_mask": "sk-****abcd",
                "offline_usable": True,
            }
        )
        application = create_app(
            self.root,
            enable_audio_capture=False,
            account_gateway_client=MustNotCallAccountClient(),
            account_session_store=session_store,
        )

        config_response = self._request(application, "/api/config")
        self.assertEqual(config_response.status, 200)
        config = json.loads(config_response.body)
        self.assertEqual(config["build_edition"], "local_key")
        self.assertFalse(config["account_managed"])
        self.assertEqual(config["account"], {})

        health = json.loads(
            self._request(
                application,
                "/api/health",
                query=b"fast=true",
            ).body
        )
        self.assertEqual(health["build_edition"], "local_key")

        for path, method, payload in (
            ("/api/account/session", "GET", None),
            (
                "/api/account/login",
                "POST",
                {"username": "meeting-demo", "password": "not-used"},
            ),
            ("/api/account/logout", "POST", {}),
        ):
            response = self._request(
                application,
                path,
                method=method,
                payload=payload,
            )
            self.assertEqual(response.status, 403)
            body = json.loads(response.body)
            self.assertTrue(body["disabled"])
            self.assertEqual(body["error"], "account_edition_disabled")
            self.assertEqual(body["build_edition"], "local_key")

        saved_qwen = self._request(
            application,
            "/api/config/secrets",
            method="POST",
            payload={"api_key": VALID_KEY},
        )
        self.assertEqual(saved_qwen.status, 200)
        self.assertFalse(json.loads(saved_qwen.body)["needs_setup"])

        saved_aidge = self._request(
            application,
            "/api/config/secrets",
            method="POST",
            payload={
                "alibaba_access_key_id": "LTAI-synthetic-access-id",
                "alibaba_access_key_secret": "synthetic-access-secret",
            },
        )
        self.assertEqual(saved_aidge.status, 200)
        self.assertTrue(
            json.loads(saved_aidge.body)["aidge_credentials"]["ready"]
        )

    def test_invalid_edition_fails_startup(self) -> None:
        with patch.dict(os.environ, {"HARRY_BUILD_EDITION": "mixed"}):
            with self.assertRaisesRegex(BuildEditionError, "account, local_key"):
                create_app(self.root, enable_audio_capture=False)


class ConfigStoreEditionTests(unittest.TestCase):
    def test_config_store_exposes_edition_and_refuses_managed_key_in_local_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\n",
                encoding="utf-8",
            )
            with patch.dict(
                os.environ,
                {"DASHSCOPE_API_KEY": "", "HARRY_BUILD_EDITION": "local_key"},
            ):
                store = ConfigStore(root)
                self.assertEqual(store.build_edition, "local_key")
                self.assertEqual(store.public_config()["build_edition"], "local_key")
                with self.assertRaisesRegex(ValueError, "本地 Key 版"):
                    store.set_managed_credential("sk-synthetic-123456")


if __name__ == "__main__":
    unittest.main()
