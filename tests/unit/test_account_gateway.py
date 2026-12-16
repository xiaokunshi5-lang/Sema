from __future__ import annotations

import asyncio
import base64
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from app.account_client import (
    AccountGatewayError,
    AccountSessionStore,
    direct_connect_host,
)
from app.config_store import ConfigStore
from app.main import create_app, probe_provider_endpoint
from cloud.account_gateway.server import AccountHTTPServer, LoginRateLimiter
from cloud.account_gateway.store import AccountStore
from tests.unit.test_bootstrap_config import PLACEHOLDER, VALID_KEY, asgi_request


def encryption_key() -> str:
    return base64.urlsafe_b64encode(b"k" * 32).decode("ascii").rstrip("=")


def http_json(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request_headers = {"Content-Type": "application/json", **(headers or {})}
    request = urllib.request.Request(
        f"{base_url}{path}",
        data=data,
        method=method,
        headers=request_headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


class AccountGatewayHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = AccountStore(
            self.root / "accounts.db",
            encryption_key(),
            session_ttl_seconds=3600,
        )
        self.admin_token = "admin-token-for-tests-1234567890"
        self.server = AccountHTTPServer(
            ("127.0.0.1", 0),
            store=self.store,
            admin_token=self.admin_token,
            rate_limiter=LoginRateLimiter(account_limit=3, ip_limit=10),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"
        self.admin_headers = {"X-Admin-Token": self.admin_token}

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temporary.cleanup()

    def _create_bound_account(self) -> tuple[str, str]:
        sentinel_key = "sk-test1234567890abcd"
        status, key_payload = http_json(
            self.base_url,
            "/v1/admin/keys",
            method="POST",
            payload={"label": "conference", "api_key": sentinel_key},
            headers=self.admin_headers,
        )
        self.assertEqual(status, 201)
        key_id = key_payload["key"]["id"]
        status, account_payload = http_json(
            self.base_url,
            "/v1/admin/accounts",
            method="POST",
            payload={
                "username": "meeting-demo",
                "password": "StrongMeetingPass!42",
                "display_name": "正式会议测试账号",
            },
            headers=self.admin_headers,
        )
        self.assertEqual(status, 201)
        account_id = account_payload["account"]["id"]
        status, bind_payload = http_json(
            self.base_url,
            f"/v1/admin/accounts/{account_id}/bind-key",
            method="POST",
            payload={"key_id": key_id},
            headers=self.admin_headers,
        )
        self.assertEqual(status, 200)
        self.assertEqual(bind_payload["account"]["bound_key_mask"], "sk-****abcd")
        return account_id, key_id

    def test_account_key_flow_encrypts_at_rest_and_never_lists_plaintext(self) -> None:
        account_id, key_id = self._create_bound_account()
        sentinel_key = "sk-test1234567890abcd"

        raw_database = (self.root / "accounts.db").read_bytes()
        self.assertNotIn(sentinel_key.encode("utf-8"), raw_database)

        status, overview = http_json(
            self.base_url,
            "/v1/admin/overview",
            headers=self.admin_headers,
        )
        self.assertEqual(status, 200)
        self.assertNotIn(sentinel_key, json.dumps(overview))
        self.assertEqual(overview["keys"][0]["bound_account_ids"], [account_id])

        status, bad_login = http_json(
            self.base_url,
            "/v1/auth/login",
            method="POST",
            payload={"username": "meeting-demo", "password": "wrong-password"},
        )
        self.assertEqual(status, 401)
        self.assertEqual(bad_login["error"], "invalid_credentials")

        status, login = http_json(
            self.base_url,
            "/v1/auth/login",
            method="POST",
            payload={
                "username": "meeting-demo",
                "password": "StrongMeetingPass!42",
            },
        )
        self.assertEqual(status, 200)
        token = login["access_token"]
        self.assertNotIn(sentinel_key, json.dumps(login))
        bearer = {"Authorization": f"Bearer {token}"}

        status, me = http_json(
            self.base_url,
            "/v1/account/me",
            headers=bearer,
        )
        self.assertEqual(status, 200)
        self.assertTrue(me["credential"]["assigned"])
        self.assertNotIn(sentinel_key, json.dumps(me))

        status, credential = http_json(
            self.base_url,
            "/v1/account/credential",
            method="POST",
            payload={},
            headers=bearer,
        )
        self.assertEqual(status, 200)
        self.assertEqual(credential["credential"]["api_key"], sentinel_key)
        self.assertEqual(credential["credential"]["credential_version"], f"{key_id}:1")

        rotated_key = "sk-synthetic-123456"
        status, rotated = http_json(
            self.base_url,
            f"/v1/admin/keys/{key_id}/rotate",
            method="POST",
            payload={"api_key": rotated_key},
            headers=self.admin_headers,
        )
        self.assertEqual(status, 200)
        self.assertEqual(rotated["key"]["version"], 2)
        self.assertNotIn(rotated_key, json.dumps(rotated))
        status, refreshed = http_json(
            self.base_url,
            "/v1/account/credential",
            method="POST",
            payload={},
            headers=bearer,
        )
        self.assertEqual(status, 200)
        self.assertEqual(refreshed["credential"]["api_key"], rotated_key)
        self.assertEqual(refreshed["credential"]["credential_version"], f"{key_id}:2")

        status, logout = http_json(
            self.base_url,
            "/v1/auth/logout",
            method="POST",
            payload={},
            headers=bearer,
        )
        self.assertEqual(status, 200)
        self.assertTrue(logout["ok"])
        status, expired = http_json(self.base_url, "/v1/account/me", headers=bearer)
        self.assertEqual(status, 401)
        self.assertEqual(expired["error"], "session_expired")

    def test_multiple_key_sources_are_bound_admin_switches_and_app_pulls_active(self) -> None:
        account_id, primary_key_id = self._create_bound_account()
        primary_key = "sk-test1234567890abcd"
        backup_key = "sk-ws-private123"
        backup_url = "wss://ws-backup.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime"
        status, created = http_json(
            self.base_url,
            "/v1/admin/keys",
            method="POST",
            payload={
                "label": "备用来源",
                "api_key": backup_key,
                "workspace_id": "ws-backup",
                "realtime_ws_url": backup_url,
            },
            headers=self.admin_headers,
        )
        self.assertEqual(status, 201)
        backup_key_id = created["key"]["id"]
        status, bound = http_json(
            self.base_url,
            f"/v1/admin/accounts/{account_id}/bind-key",
            method="POST",
            payload={"key_id": backup_key_id},
            headers=self.admin_headers,
        )
        self.assertEqual(status, 200)
        self.assertEqual(bound["account"]["active_key_id"], primary_key_id)
        self.assertEqual(
            bound["account"]["bound_key_ids"],
            [primary_key_id, backup_key_id],
        )
        self.assertEqual(len(bound["account"]["bound_keys"]), 2)

        # The account cannot switch keys by itself; only the admin endpoint can.
        status, _unauthorized = http_json(
            self.base_url,
            "/v1/account/select-key",
            method="POST",
            payload={"key_id": backup_key_id},
        )
        self.assertEqual(status, 404)

        status, login = http_json(
            self.base_url,
            "/v1/auth/login",
            method="POST",
            payload={
                "username": "meeting-demo",
                "password": "StrongMeetingPass!42",
            },
        )
        self.assertEqual(status, 200)
        bearer = {"Authorization": f"Bearer {login['access_token']}"}
        status, me = http_json(self.base_url, "/v1/account/me", headers=bearer)
        self.assertEqual(status, 200)
        self.assertEqual(me["credential"]["key_id"], primary_key_id)
        self.assertEqual(me["credential"]["label"], "conference")
        self.assertEqual(len(me["keys"]), 2)
        self.assertEqual(
            [key["id"] for key in me["keys"] if key["selected"]],
            [primary_key_id],
        )
        self.assertNotIn(primary_key, json.dumps(me))
        self.assertNotIn(backup_key, json.dumps(me))

        status, selected = http_json(
            self.base_url,
            f"/v1/admin/accounts/{account_id}/select-key",
            method="POST",
            payload={"key_id": backup_key_id},
            headers=self.admin_headers,
        )
        self.assertEqual(status, 200)
        self.assertEqual(selected["account"]["active_key_id"], backup_key_id)

        status, refreshed_me = http_json(
            self.base_url,
            "/v1/account/me",
            headers=bearer,
        )
        self.assertEqual(status, 200)
        self.assertEqual(refreshed_me["credential"]["key_id"], backup_key_id)
        self.assertEqual(refreshed_me["credential"]["label"], "备用来源")
        self.assertEqual(
            [key["id"] for key in refreshed_me["keys"] if key["selected"]],
            [backup_key_id],
        )
        status, credential = http_json(
            self.base_url,
            "/v1/account/credential",
            method="POST",
            payload={},
            headers=bearer,
        )
        self.assertEqual(status, 200)
        credential_data = credential["credential"]
        self.assertEqual(credential_data["api_key"], backup_key)
        self.assertEqual(credential_data["key_id"], backup_key_id)
        self.assertEqual(credential_data["label"], "备用来源")
        self.assertEqual(credential_data["workspace_id"], "ws-backup")
        self.assertEqual(credential_data["realtime_ws_url"], backup_url)
        self.assertEqual(
            credential_data["credential_version"],
            f"{backup_key_id}:1",
        )
        self.assertNotIn(
            backup_key,
            (self.root / "accounts.db").read_bytes().decode("latin-1"),
        )

        # Admin panel and its token-protected alias stay available while legacy
        # /v1/admin remains blocked by the public reverse proxy.
        with urllib.request.urlopen(f"{self.base_url}/admin", timeout=5) as response:
            page = response.read().decode("utf-8")
        self.assertIn("云端密钥管理", page)
        status, _unauthorized = http_json(self.base_url, "/admin-api/overview")
        self.assertEqual(status, 401)
        status, overview = http_json(
            self.base_url,
            "/admin-api/overview",
            headers=self.admin_headers,
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(overview["accounts"][0]["bound_keys"]), 2)

        status, unbound = http_json(
            self.base_url,
            f"/v1/admin/accounts/{account_id}/unbind-key",
            method="POST",
            payload={"key_id": primary_key_id},
            headers=self.admin_headers,
        )
        self.assertEqual(status, 200)
        self.assertEqual(unbound["account"]["active_key_id"], backup_key_id)
        self.assertEqual(unbound["account"]["bound_key_ids"], [backup_key_id])

        status, unbound = http_json(
            self.base_url,
            f"/v1/admin/accounts/{account_id}/unbind-key",
            method="POST",
            payload={"key_id": backup_key_id},
            headers=self.admin_headers,
        )
        self.assertEqual(status, 200)
        self.assertIsNone(unbound["account"]["active_key_id"])
        self.assertEqual(unbound["account"]["bound_key_ids"], [])
        status, missing = http_json(
            self.base_url,
            "/v1/account/credential",
            method="POST",
            payload={},
            headers=bearer,
        )
        self.assertEqual(status, 409)
        self.assertEqual(missing["error"], "no_assigned_key")

    def test_disabled_account_and_rate_limit(self) -> None:
        account_id, _key_id = self._create_bound_account()
        for _ in range(3):
            status, _payload = http_json(
                self.base_url,
                "/v1/auth/login",
                method="POST",
                payload={"username": "meeting-demo", "password": "still-wrong"},
            )
            self.assertEqual(status, 401)
        status, limited = http_json(
            self.base_url,
            "/v1/auth/login",
            method="POST",
            payload={"username": "meeting-demo", "password": "still-wrong"},
        )
        self.assertEqual(status, 429)
        self.assertEqual(limited["error"], "rate_limited")
        self.server.rate_limiter.reset_account_and_ip("127.0.0.1", "meeting-demo")

        status, _payload = http_json(
            self.base_url,
            f"/v1/admin/accounts/{account_id}/active",
            method="POST",
            payload={"active": False},
            headers=self.admin_headers,
        )
        self.assertEqual(status, 200)
        status, disabled = http_json(
            self.base_url,
            "/v1/auth/login",
            method="POST",
            payload={
                "username": "meeting-demo",
                "password": "StrongMeetingPass!42",
            },
        )
        self.assertEqual(status, 403)
        self.assertEqual(disabled["error"], "account_disabled")


class FakeAccountClient:
    def __init__(self) -> None:
        self.available = True
        self.logged_out: list[str] = []
        self.credential_key = "sk-test1234567890abcd"
        self.workspace_id = ""
        self.version = 1
        self.key_id = 3
        self.key_label = "主来源"

    def login(self, username: str, password: str, *, client_label: str = "") -> dict:
        del client_label
        if username != "meeting-demo" or password != "StrongMeetingPass!42":
            raise AccountGatewayError(
                "invalid_credentials",
                "账号或密码错误",
                status=401,
            )
        return {
            "access_token": "session-token-sentinel",
            "expires_at": "2099-01-01T00:00:00Z",
            "account": {
                "id": 7,
                "username": "meeting-demo",
                "display_name": "正式会议测试账号",
            },
        }

    def me(self, token: str, *, timeout: float = 6.0) -> dict:
        del timeout
        if not self.available:
            raise AccountGatewayError(
                "account_service_unavailable",
                "无法连接账号服务",
                retryable=True,
            )
        if token != "session-token-sentinel":
            raise AccountGatewayError("session_expired", "登录已失效", status=401)
        return {
            "account": {
                "id": 7,
                "username": "meeting-demo",
                "display_name": "正式会议测试账号",
            },
            "credential": {
                "assigned": True,
                "key_id": self.key_id,
                "label": self.key_label,
                "key_mask": "sk-****abcd",
                "provider": "qwen",
                "model": "qwen3.8-livetranslate-flash-realtime",
                "version": self.version,
                "credential_version": f"{self.key_id}:{self.version}",
            },
            "keys": self._keys(),
            "session_expires_at": "2099-01-01T00:00:00Z",
        }

    def fetch_credential(self, token: str, *, timeout: float = 8.0) -> dict:
        del timeout
        if token != "session-token-sentinel":
            raise AccountGatewayError("session_expired", "登录已失效", status=401)
        return {
            "credential": {
                "api_key": self.credential_key,
                "key_id": self.key_id,
                "label": self.key_label,
                "provider": "qwen",
                "model": "qwen3.8-livetranslate-flash-realtime",
                "workspace_id": self.workspace_id,
                "realtime_ws_url": "",
                "key_mask": "sk-****abcd",
                "version": self.version,
                "credential_version": f"{self.key_id}:{self.version}",
                "issued_at": "2026-12-17T00:00:00Z",
            },
            "account": {
                "id": 7,
                "username": "meeting-demo",
                "display_name": "正式会议测试账号",
            },
            "keys": self._keys(),
            "session_expires_at": "2099-01-01T00:00:00Z",
        }

    def _keys(self) -> list[dict]:
        return [
            {
                "id": 3,
                "label": self.key_label,
                "provider": "qwen",
                "model": "qwen3.8-livetranslate-flash-realtime",
                "key_mask": "sk-****abcd",
                "version": self.version,
                "credential_version": f"{self.key_id}:{self.version}",
                "enabled": True,
                "selected": True,
            }
        ]

    def logout(self, token: str) -> dict:
        self.logged_out.append(token)
        return {"ok": True}


class LocalAccountSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "config").mkdir()
        (self.root / ".env.example").write_text(
            f"DASHSCOPE_API_KEY={PLACEHOLDER}\nWORKSPACE_ID=\n",
            encoding="utf-8",
        )
        self.environment_patch = patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""})
        self.environment_patch.start()
        self.fake_client = FakeAccountClient()
        self.session_store = AccountSessionStore(
            self.root / "config" / "account_session.json"
        )
        self.application = create_app(
            self.root,
            enable_audio_capture=False,
            account_gateway_client=self.fake_client,
            account_session_store=self.session_store,
        )

    def tearDown(self) -> None:
        self.environment_patch.stop()
        self.temporary.cleanup()

    def _request(
        self,
        path: str,
        *,
        method: str = "GET",
        payload: dict | None = None,
        query: bytes = b"",
    ):
        return asyncio.run(
            asgi_request(
                self.application,
                path,
                method=method,
                payload=payload,
                query_string=query,
            )
        )

    def test_login_holds_key_in_memory_restores_offline_and_preserves_manual_env(self) -> None:
        sentinel = self.fake_client.credential_key
        status = self._request(
            "/api/account/login",
            method="POST",
            payload={
                "username": "meeting-demo",
                "password": "StrongMeetingPass!42",
            },
        )
        self.assertEqual(status.status, 200)
        self.assertNotIn(sentinel.encode("utf-8"), status.body)
        self.assertNotIn(b"session-token-sentinel", status.body)
        body = json.loads(status.body)
        self.assertTrue(body["authenticated"])
        self.assertFalse(body["needs_setup"])
        self.assertEqual(body["credential"]["key_mask"], "sk-****abcd")

        config_response = self._request("/api/config")
        config = json.loads(config_response.body)
        self.assertTrue(config["account_managed"])
        self.assertFalse(config["needs_setup"])
        self.assertEqual(config["api_key_masked"], "sk-****abcd")
        self.assertNotIn(sentinel.encode("utf-8"), config_response.body)

        env_text = (self.root / ".env").read_text(encoding="utf-8")
        self.assertIn(PLACEHOLDER, env_text)
        self.assertNotIn(sentinel, env_text)
        self.assertNotIn(sentinel, self.session_store.path.read_text(encoding="utf-8"))

        blocked = self._request(
            "/api/config/secrets",
            method="POST",
            payload={"api_key": VALID_KEY},
        )
        self.assertEqual(blocked.status, 403)
        self.assertEqual(json.loads(blocked.body)["error"], "account_managed")

        self.fake_client.available = False
        offline_response = self._request(
            "/api/account/session",
            query=b"refresh=1",
        )
        self.assertEqual(offline_response.status, 200)
        offline = json.loads(offline_response.body)
        self.assertTrue(offline["authenticated"])
        self.assertTrue(offline["offline"])
        self.assertEqual(offline["warning"], "account_service_unavailable")

        logged_out = self._request("/api/account/logout", method="POST", payload={})
        self.assertEqual(logged_out.status, 200)
        self.assertFalse(json.loads(logged_out.body)["authenticated"])
        self.assertEqual(self.fake_client.logged_out, ["session-token-sentinel"])
        after_logout = json.loads(self._request("/api/config").body)
        self.assertFalse(after_logout["account_managed"])
        self.assertTrue(after_logout["needs_setup"])
        self.assertIn(PLACEHOLDER, (self.root / ".env").read_text(encoding="utf-8"))

    def test_auto_sync_pulls_admin_selected_key_without_user_action(self) -> None:
        login = self._request(
            "/api/account/login",
            method="POST",
            payload={
                "username": "meeting-demo",
                "password": "StrongMeetingPass!42",
            },
        )
        self.assertEqual(login.status, 200)
        first = json.loads(login.body)
        self.assertEqual(first["credential"]["label"], "主来源")
        self.assertEqual(first["credential"]["key_id"], 3)

        # Simulate an administrator switching the account to another bound key.
        self.fake_client.key_id = 4
        self.fake_client.key_label = "备用来源"
        self.fake_client.version = 2
        self.fake_client.credential_key = "sk-synthetic-123456"
        self.fake_client.workspace_id = "ws-backup"

        synced = self._request("/api/account/session", query=b"refresh=1")
        self.assertEqual(synced.status, 200)
        body = json.loads(synced.body)
        self.assertTrue(body["authenticated"])
        self.assertEqual(body["credential"]["label"], "备用来源")
        self.assertEqual(body["credential"]["key_id"], 4)
        self.assertEqual(body["credential"]["key_mask"], "sk-****3456")
        self.assertEqual(body["credential"]["credential_version"], "4:2")
        self.assertNotIn("sk-synthetic-123456".encode("utf-8"), synced.body)

        config = json.loads(self._request("/api/config").body)
        self.assertEqual(config["api_key_masked"], "sk-****3456")
        self.assertEqual(config["account"]["key_label"], "备用来源")
        session_text = self.session_store.path.read_text(encoding="utf-8")
        self.assertIn("备用来源", session_text)
        self.assertNotIn("sk-synthetic-123456", session_text)

    def test_private_maas_key_uses_private_endpoint_when_url_is_empty(self) -> None:
        self.fake_client.credential_key = "sk-ws-private123"
        self.fake_client.workspace_id = "ws-meeting-01"
        response = self._request(
            "/api/account/login",
            method="POST",
            payload={
                "username": "meeting-demo",
                "password": "StrongMeetingPass!42",
            },
        )
        self.assertEqual(response.status, 200)
        engine = self.application.state.engine_registry.create_engine(
            "qwen",
            source_lang="auto",
            target_lang="zh",
            event_callback=lambda _event: None,
        )
        self.assertEqual(
            engine.ws_url,
            "wss://ws-meeting-01.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime"
            "?model=qwen3.8-livetranslate-flash-realtime",
        )


class ManagedCredentialStoreTests(unittest.TestCase):
    def test_managed_credential_overrides_without_writing_env(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            (root / ".env.example").write_text(
                f"DASHSCOPE_API_KEY={PLACEHOLDER}\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"DASHSCOPE_API_KEY": ""}):
                store = ConfigStore(root)
                store.set_api_key("sk-existing987654321")
                manual_before = store.get_api_key()
                masked = store.set_managed_credential(
                    "sk-synthetic-123456",
                    workspace_id="ws-123",
                )
                self.assertEqual(masked, "sk-****3456")
                self.assertEqual(store.get_api_key(), "sk-synthetic-123456")
                self.assertEqual(store.get_env_value("WORKSPACE_ID"), "ws-123")
                self.assertNotIn("sk-synthetic", (root / ".env").read_text(encoding="utf-8"))
                store.clear_managed_credential()
                self.assertEqual(store.get_api_key(), manual_before)


class ProviderProbeTests(unittest.TestCase):
    def test_qwen_probe_requires_real_session_handshake(self) -> None:
        class ReadyAdapter:
            instances: list["ReadyAdapter"] = []

            def __init__(self, **kwargs) -> None:
                self.kwargs = kwargs
                self.current_state = "connecting"
                self.current_reason = ""
                self.closed = False
                self.instances.append(self)

            def connect(self) -> bool:
                self.current_state = "ready"
                return True

            def close(self) -> None:
                self.closed = True

        with patch("app.main.QwenRealtimeAdapter", ReadyAdapter):
            result = probe_provider_endpoint(
                provider="qwen",
                source_lang="auto",
                target_lang="zh",
                api_key="sk-test1234567890abcd",
                workspace_id="ws-test",
                configured_url="",
                model="qwen3.8-livetranslate-flash-realtime",
                timeout=1.0,
            )

        self.assertTrue(result["ok"])
        self.assertEqual(result["handshake_stage"], "ready")
        self.assertNotIn("sk-test1234567890abcd", json.dumps(result))
        self.assertEqual(len(ReadyAdapter.instances), 1)
        self.assertTrue(ReadyAdapter.instances[0].closed)
        self.assertEqual(ReadyAdapter.instances[0].kwargs["workspace_id"], "ws-test")
        self.assertEqual(ReadyAdapter.instances[0].kwargs["ws_url"], "")

    def test_direct_connect_host_keeps_hostname_for_tls_sni(self) -> None:
        self.assertEqual(
            direct_connect_host("47-93-129-147.sslip.io"),
            "47.93.129.147",
        )
        self.assertEqual(
            direct_connect_host("studio.closure.asia"),
            "studio.closure.asia",
        )


if __name__ == "__main__":
    unittest.main()
