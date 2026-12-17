"""Small HTTPS-fronted account gateway for Sema direct-key clients."""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import signal
import sys
import threading
import time
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

try:
    from .store import (
        DEFAULT_PROVIDER,
        DEFAULT_SESSION_TTL_SECONDS,
        AccountStore,
        StoreError,
    )
except ImportError:
    from store import (
        DEFAULT_PROVIDER,
        DEFAULT_SESSION_TTL_SECONDS,
        AccountStore,
        StoreError,
    )

LOGGER = logging.getLogger("harry-account-gateway")
SERVICE_NAME = "harry-account-gateway"
SERVICE_VERSION = "1.1.0"
MAX_BODY_BYTES = 64 * 1024
ADMIN_HTML_PATH = Path(__file__).with_name("admin.html")


class LoginRateLimiter:
    """Bound failed login attempts by both account and direct client address."""

    def __init__(self, *, account_limit: int = 8, ip_limit: int = 30, window_seconds: int = 600):
        self.account_limit = account_limit
        self.ip_limit = ip_limit
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, bucket: deque[float], now: float) -> None:
        threshold = now - self.window_seconds
        while bucket and bucket[0] <= threshold:
            bucket.popleft()

    def allowed(self, remote_ip: str, username: str) -> bool:
        now = time.monotonic()
        ip_key = f"ip:{remote_ip}"
        account_key = f"account:{username.casefold()}"
        with self._lock:
            ip_bucket = self._failures[ip_key]
            account_bucket = self._failures[account_key]
            self._prune(ip_bucket, now)
            self._prune(account_bucket, now)
            if len(ip_bucket) >= self.ip_limit or len(account_bucket) >= self.account_limit:
                return False
            return True

    def record_failure(self, remote_ip: str, username: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._failures[f"ip:{remote_ip}"].append(now)
            self._failures[f"account:{username.casefold()}"].append(now)

    def reset_account_and_ip(self, remote_ip: str, username: str) -> None:
        with self._lock:
            self._failures.pop(f"ip:{remote_ip}", None)
            self._failures.pop(f"account:{username.casefold()}", None)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error


def build_store_from_env() -> AccountStore:
    database_path = os.environ.get(
        "HARRY_ACCOUNT_DB",
        "/var/lib/harry-account-gateway/accounts.db",
    )
    encryption_key = os.environ.get("HARRY_ACCOUNT_ENCRYPTION_KEY", "")
    ttl = _env_int("HARRY_ACCOUNT_SESSION_TTL_SECONDS", DEFAULT_SESSION_TTL_SECONDS)
    return AccountStore(database_path, encryption_key, session_ttl_seconds=ttl)


class AccountHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        store: AccountStore,
        admin_token: str,
        rate_limiter: LoginRateLimiter | None = None,
    ) -> None:
        if not admin_token or len(admin_token) < 16:
            raise ValueError("admin_token is required and must be at least 16 characters")
        self.store = store
        self.admin_token = admin_token
        self.rate_limiter = rate_limiter or LoginRateLimiter()
        self.started_at = time.time()
        super().__init__(server_address, AccountRequestHandler)


class AccountRequestHandler(BaseHTTPRequestHandler):
    server_version = "harry-account-gateway/1.0"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    @property
    def app(self) -> AccountHTTPServer:
        return self.server  # type: ignore[return-value]

    def log_message(self, format_string: str, *args: Any) -> None:
        # Never log headers or request bodies; BaseHTTPRequestHandler supplies path/status only.
        LOGGER.info("http %s", format_string % args)

    def _common_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("Pragma", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.send_header("Permissions-Policy", "geolocation=(), microphone=(), camera=()")

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self._common_headers()
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, status: int, code: str, message: str) -> None:
        self._send_json(status, {"error": code, "message": message})

    def _read_json(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length", "0").strip()
        try:
            length = int(raw_length)
        except ValueError as error:
            raise StoreError("invalid_content_length", "请求长度无效", 400) from error
        if length <= 0:
            raise StoreError("invalid_json", "请求体不能为空", 400)
        if length > MAX_BODY_BYTES:
            raise StoreError("request_too_large", "请求体过大", 413)
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise StoreError("invalid_json", "请求体不是有效 JSON", 400) from error
        if not isinstance(payload, dict):
            raise StoreError("invalid_json", "请求体必须是 JSON 对象", 400)
        return payload

    def _bearer_token(self) -> str:
        header = self.headers.get("Authorization", "")
        scheme, _, token = header.partition(" ")
        if scheme.casefold() != "bearer" or not token.strip():
            raise StoreError("missing_token", "缺少登录令牌", 401)
        return token.strip()

    def _require_admin(self) -> None:
        header_token = self.headers.get("X-Admin-Token", "").strip()
        bearer = ""
        auth = self.headers.get("Authorization", "")
        if auth.casefold().startswith("bearer "):
            bearer = auth[7:].strip()
        supplied = header_token or bearer
        if not supplied or not hmac.compare_digest(supplied, self.app.admin_token):
            raise StoreError("admin_unauthorized", "管理令牌无效", 401)

    def _remote_ip(self) -> str:
        real_ip = self.headers.get("X-Real-IP", "").strip()
        if real_ip:
            return real_ip[:80]
        return str(self.client_address[0])[:80]

    @staticmethod
    def _route_path(raw_path: str) -> str:
        return urlsplit(raw_path).path.rstrip("/") or "/"

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        path = self._route_path(self.path)
        try:
            if method == "GET" and path in {"/admin", "/admin/"}:
                self._handle_admin_page()
                return
            if path.startswith("/admin-api/"):
                path = "/v1/admin/" + path.removeprefix("/admin-api/")
            if method == "GET" and path in {"/health", "/healthz"}:
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "service": SERVICE_NAME,
                        "version": SERVICE_VERSION,
                        "accounts": len(self.app.store.overview()["accounts"]),
                    },
                )
                return

            if method == "POST" and path in {"/v1/auth/login", "/v1/admin/login"}:
                self._handle_login()
                return
            if method == "POST" and path == "/v1/auth/logout":
                self._handle_logout()
                return
            if method == "GET" and path == "/v1/account/me":
                self._handle_me()
                return
            if method == "POST" and path == "/v1/account/credential":
                self._handle_credential()
                return

            if path == "/v1/admin/overview" and method == "GET":
                self._require_admin()
                self._send_json(200, self.app.store.overview())
                return
            if path == "/v1/admin/accounts" and method == "POST":
                self._require_admin()
                payload = self._read_json()
                account = self.app.store.create_account(
                    username=str(payload.get("username") or ""),
                    password=str(payload.get("password") or ""),
                    display_name=str(payload.get("display_name") or ""),
                )
                self._send_json(201, {"account": account})
                return
            if path == "/v1/admin/keys" and method == "POST":
                self._require_admin()
                payload = self._read_json()
                key = self.app.store.create_key(
                    label=str(payload.get("label") or ""),
                    api_key=str(payload.get("api_key") or ""),
                    provider=str(payload.get("provider") or DEFAULT_PROVIDER),
                    model=str(payload.get("model") or ""),
                    workspace_id=str(payload.get("workspace_id") or ""),
                    realtime_ws_url=str(payload.get("realtime_ws_url") or ""),
                    access_key_id=str(payload.get("access_key_id") or ""),
                    access_key_secret=str(payload.get("access_key_secret") or ""),
                )
                self._send_json(201, {"key": key})
                return

            account_active_match = re.fullmatch(
                r"/v1/admin/accounts/(\d+)/active",
                path,
            )
            if account_active_match and method == "POST":
                self._require_admin()
                payload = self._read_json()
                account_id = int(account_active_match.group(1))
                account = self.app.store.set_account_active(
                    account_id,
                    bool(payload.get("active")),
                )
                self._send_json(200, {"account": account})
                return

            account_bind_match = re.fullmatch(
                r"/v1/admin/accounts/(\d+)/bind-key",
                path,
            )
            if account_bind_match and method == "POST":
                self._require_admin()
                payload = self._read_json()
                raw_key_id = payload.get("key_id")
                key_id = None if raw_key_id in {None, ""} else int(raw_key_id)
                account = self.app.store.bind_key(
                    int(account_bind_match.group(1)),
                    key_id,
                )
                self._send_json(200, {"account": account})
                return

            account_unbind_match = re.fullmatch(
                r"/v1/admin/accounts/(\d+)/unbind-key",
                path,
            )
            if account_unbind_match and method == "POST":
                self._require_admin()
                payload = self._read_json()
                raw_key_id = payload.get("key_id")
                key_id = None if raw_key_id in {None, ""} else int(raw_key_id)
                account = self.app.store.unbind_key(
                    int(account_unbind_match.group(1)),
                    key_id,
                )
                self._send_json(200, {"account": account})
                return

            account_select_match = re.fullmatch(
                r"/v1/admin/accounts/(\d+)/select-key",
                path,
            )
            if account_select_match and method == "POST":
                self._require_admin()
                payload = self._read_json()
                key_id = int(payload.get("key_id"))
                account = self.app.store.select_key(
                    int(account_select_match.group(1)),
                    key_id,
                )
                self._send_json(200, {"account": account})
                return

            account_password_match = re.fullmatch(
                r"/v1/admin/accounts/(\d+)/reset-password",
                path,
            )
            if account_password_match and method == "POST":
                self._require_admin()
                payload = self._read_json()
                self.app.store.reset_password(
                    int(account_password_match.group(1)),
                    str(payload.get("password") or ""),
                )
                self._send_json(200, {"ok": True})
                return

            key_rotate_match = re.fullmatch(r"/v1/admin/keys/(\d+)/rotate", path)
            if key_rotate_match and method == "POST":
                self._require_admin()
                payload = self._read_json()
                key = self.app.store.rotate_key(
                    int(key_rotate_match.group(1)),
                    api_key=str(payload.get("api_key") or ""),
                    access_key_id=str(payload.get("access_key_id") or ""),
                    access_key_secret=str(payload.get("access_key_secret") or ""),
                    workspace_id=(
                        str(payload.get("workspace_id"))
                        if "workspace_id" in payload
                        else None
                    ),
                    realtime_ws_url=(
                        str(payload.get("realtime_ws_url"))
                        if "realtime_ws_url" in payload
                        else None
                    ),
                )
                self._send_json(200, {"key": key})
                return

            key_active_match = re.fullmatch(r"/v1/admin/keys/(\d+)/active", path)
            if key_active_match and method == "POST":
                self._require_admin()
                payload = self._read_json()
                key = self.app.store.set_key_active(
                    int(key_active_match.group(1)),
                    bool(payload.get("active")),
                )
                self._send_json(200, {"key": key})
                return

            self._send_error(404, "not_found", "接口不存在")
        except StoreError as error:
            self._send_error(error.status, error.code, error.message)
        except (ValueError, TypeError) as error:
            self._send_error(400, "invalid_request", str(error))
        except Exception:
            LOGGER.exception("unhandled gateway request error")
            self._send_error(500, "internal_error", "账号服务内部错误")

    def _handle_login(self) -> None:
        payload = self._read_json()
        username = str(payload.get("username") or "").strip()
        password = str(payload.get("password") or "")
        remote_ip = self._remote_ip()
        if not username or not password:
            raise StoreError("invalid_request", "请输入账号和密码", 400)
        if not self.app.rate_limiter.allowed(remote_ip, username):
            raise StoreError("rate_limited", "尝试次数过多，请稍后再试", 429)
        account = self.app.store.authenticate(username, password)
        if account is None:
            self.app.rate_limiter.record_failure(remote_ip, username)
            self.app.store.record_audit(
                "login_failed",
                detail=f"username={username[:32]} ip={remote_ip[:64]}",
            )
            raise StoreError("invalid_credentials", "账号或密码错误", 401)
        if not account["active"]:
            self.app.store.record_audit(
                "login_rejected_disabled",
                account_id=int(account["id"]),
            )
            raise StoreError("account_disabled", "测试账号已停用", 403)
        session = self.app.store.create_session(
            int(account["id"]),
            client_label=str(payload.get("client_label") or ""),
        )
        self.app.rate_limiter.reset_account_and_ip(remote_ip, username)
        profile = self.app.store.get_session_profile(str(session["access_token"]))
        self._send_json(
            200,
            {
                "access_token": session["access_token"],
                "token_type": "Bearer",
                "expires_at": session["expires_at"],
                **(profile or {}),
            },
        )

    def _handle_admin_page(self) -> None:
        try:
            body = ADMIN_HTML_PATH.read_bytes()
        except OSError as error:
            raise StoreError("admin_page_unavailable", "管理面板文件不可用", 500) from error
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:",
        )
        self.end_headers()
        self.wfile.write(body)

    def _handle_logout(self) -> None:
        token = self._bearer_token()
        self.app.store.revoke_session(token)
        self._send_json(200, {"ok": True})

    def _handle_me(self) -> None:
        token = self._bearer_token()
        profile = self.app.store.get_session_profile(token)
        if profile is None:
            raise StoreError("session_expired", "登录已失效，请重新登录", 401)
        self._send_json(200, profile)

    def _handle_credential(self) -> None:
        token = self._bearer_token()
        profile = self.app.store.get_session_profile(token)
        if profile is None:
            raise StoreError("session_expired", "登录已失效，请重新登录", 401)
        credential = self.app.store.issue_credential(token)
        if credential is None:
            raise StoreError("session_expired", "登录已失效，请重新登录", 401)
        self._send_json(
            200,
            {
                "credential": credential,
                "account": profile["account"],
                "keys": profile.get("keys", []),
                "session_expires_at": profile["session_expires_at"],
            },
            extra_headers={
                "Vary": "Authorization",
                "X-Content-Type-Options": "nosniff",
            },
        )


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("HARRY_ACCOUNT_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    host = os.environ.get("HARRY_ACCOUNT_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = _env_int("HARRY_ACCOUNT_PORT", 8787)
    admin_token = os.environ.get("HARRY_ACCOUNT_ADMIN_TOKEN", "").strip()
    if not admin_token:
        LOGGER.error("HARRY_ACCOUNT_ADMIN_TOKEN is required")
        return 2
    try:
        store = build_store_from_env()
        server = AccountHTTPServer(
            (host, port),
            store=store,
            admin_token=admin_token,
        )
    except Exception:
        LOGGER.exception("failed to initialize account gateway")
        return 1

    def request_shutdown(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, request_shutdown)
    signal.signal(signal.SIGINT, request_shutdown)
    LOGGER.info("listening on %s:%s", host, port)
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
