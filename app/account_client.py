"""TLS-only client for the Sema account gateway and its local session store."""

from __future__ import annotations

import certifi
import http.client
import json
import os
import socket
import ssl
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DEFAULT_ACCOUNT_API_URL = "https://studio.closure.asia/harry-account"
SESSION_FILENAME = "account_session.json"
MAX_RESPONSE_BYTES = 64 * 1024


def normalize_key_id(value: Any) -> int | None:
    if value in {None, ""} or isinstance(value, bool):
        return None
    try:
        key_id = int(value)
    except (TypeError, ValueError):
        return None
    return key_id if key_id > 0 else None


def public_key_entries(value: Any) -> list[dict[str, Any]]:
    """Keep only safe provider-key metadata that may be cached or exposed to the UI."""

    if not isinstance(value, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        try:
            key_id = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        entries.append(
            {
                "id": key_id,
                "label": str(item.get("label") or f"密钥来源 {key_id}")[:80],
                "provider": str(item.get("provider") or "")[:40],
                "model": str(item.get("model") or "")[:120],
                "key_mask": str(item.get("key_mask") or "")[:40],
                "version": int(item.get("version") or 0),
                "credential_version": str(item.get("credential_version") or "")[:40],
                "enabled": bool(item.get("enabled", True)),
                "selected": bool(item.get("selected", False)),
            }
        )
    return entries


class AccountGatewayError(RuntimeError):
    """Structured error returned by the remote account gateway."""

    def __init__(
        self,
        code: str,
        message: str = "",
        *,
        status: int = 0,
        retryable: bool = False,
    ) -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code
        self.status = status
        self.retryable = retryable

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
        }


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_time(value: datetime | None = None) -> str:
    return (value or utc_now()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_iso_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).astimezone(
            timezone.utc
        )
    except ValueError:
        return None


def direct_connect_host(hostname: str) -> str:
    """Avoid DNS at request time for *.sslip.io names while preserving TLS SNI."""

    host = (hostname or "").strip().casefold().rstrip(".")
    if host.endswith(".sslip.io"):
        stem = host[: -len(".sslip.io")]
        parts = stem.replace("-", ".").split(".")
        if len(parts) == 4:
            try:
                octets = [int(part) for part in parts]
            except ValueError:
                return host
            if all(0 <= octet <= 255 for octet in octets):
                return ".".join(str(octet) for octet in octets)
    return host


class _SNIHTTPSConnection(http.client.HTTPSConnection):
    """Connect to a cached IP address while validating the original hostname."""

    def __init__(
        self,
        connect_host: str,
        port: int,
        *,
        server_hostname: str,
        context: ssl.SSLContext,
        timeout: float,
    ) -> None:
        super().__init__(connect_host, port, timeout=timeout, context=context)
        self._server_hostname = server_hostname

    def connect(self) -> None:
        sock = socket.create_connection((self.host, self.port), self.timeout, self.source_address)
        try:
            self.sock = self._context.wrap_socket(
                sock,
                server_hostname=self._server_hostname,
            )
        except Exception:
            sock.close()
            raise


class AccountGatewayClient:
    """Small JSON client; it never writes tokens or provider keys to logs."""

    def __init__(
        self,
        base_url: str = "",
        *,
        timeout: float = 8.0,
        attempts: int = 2,
    ) -> None:
        resolved = (
            base_url.strip()
            or os.environ.get("SEMA_ACCOUNT_API_URL", "").strip()
            or os.environ.get("HARRY_ACCOUNT_API_URL", "").strip()
            or DEFAULT_ACCOUNT_API_URL
        ).rstrip("/")
        parsed = urlsplit(resolved)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname:
            raise ValueError("HARRY_ACCOUNT_API_URL must be an absolute http(s) URL")
        if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Account gateway must use HTTPS outside loopback")
        if parsed.query or parsed.fragment:
            raise ValueError("HARRY_ACCOUNT_API_URL must not contain query or fragment")
        self.base_url = resolved
        self._parsed = parsed
        self._base_path = parsed.path.rstrip("/")
        self.timeout = max(1.0, float(timeout))
        self.attempts = max(1, int(attempts))
        self._tls_context = ssl.create_default_context(cafile=certifi.where())

    def _open_connection(self, timeout: float) -> http.client.HTTPConnection:
        host = str(self._parsed.hostname or "")
        port = int(self._parsed.port or (443 if self._parsed.scheme == "https" else 80))
        if self._parsed.scheme == "http":
            return http.client.HTTPConnection(host, port, timeout=timeout)
        connect_host = direct_connect_host(host)
        return _SNIHTTPSConnection(
            connect_host,
            port,
            server_hostname=host,
            context=self._tls_context,
            timeout=timeout,
        )

    def _request_once(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        token: str = "",
        timeout: float,
    ) -> tuple[int, dict[str, Any]]:
        body = (
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if payload is not None
            else None
        )
        headers = {
            "Accept": "application/json",
            "Cache-Control": "no-store",
            "Host": self._parsed.netloc,
            "User-Agent": "sema-account-client/1.0",
        }
        if body is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        connection = self._open_connection(timeout)
        try:
            connection.request(
                method,
                f"{self._base_path}/" + path.lstrip("/"),
                body=body,
                headers=headers,
            )
            response = connection.getresponse()
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            status = int(response.status)
        except (OSError, ssl.SSLError, http.client.HTTPException) as error:
            raise AccountGatewayError(
                "account_service_unavailable",
                "无法连接账号服务，请检查网络后重试",
                retryable=True,
            ) from error
        finally:
            connection.close()
        if len(raw) > MAX_RESPONSE_BYTES:
            raise AccountGatewayError(
                "account_gateway_invalid_response",
                "账号服务返回了异常响应",
                status=status,
            )
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise AccountGatewayError(
                "account_gateway_invalid_response",
                "账号服务返回了异常响应",
                status=status,
            ) from error
        if not isinstance(parsed, dict):
            raise AccountGatewayError(
                "account_gateway_invalid_response",
                "账号服务返回了异常响应",
                status=status,
            )
        return status, parsed

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        token: str = "",
        timeout: float | None = None,
    ) -> dict[str, Any]:
        request_timeout = self.timeout if timeout is None else max(1.0, float(timeout))
        last_error: AccountGatewayError | None = None
        for attempt in range(self.attempts):
            try:
                status, parsed = self._request_once(
                    method,
                    path,
                    payload=payload,
                    token=token,
                    timeout=request_timeout,
                )
                if 200 <= status < 300:
                    return parsed
                code = str(parsed.get("error") or f"http_{status}")
                message = str(parsed.get("message") or code)
                error = AccountGatewayError(
                    code,
                    message,
                    status=status,
                    retryable=status >= 500 or status == 429,
                )
                if not error.retryable or attempt + 1 >= self.attempts:
                    raise error
                last_error = error
            except AccountGatewayError as error:
                if not error.retryable or attempt + 1 >= self.attempts:
                    raise
                last_error = error
            time.sleep(0.2 * (attempt + 1))
        raise last_error or AccountGatewayError(
            "account_service_unavailable",
            "无法连接账号服务，请检查网络后重试",
            retryable=True,
        )

    def login(
        self,
        username: str,
        password: str,
        *,
        client_label: str = "Sema Desktop",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/auth/login",
            payload={
                "username": username,
                "password": password,
                "client_label": client_label[:80],
            },
        )

    def me(self, token: str, *, timeout: float = 6.0) -> dict[str, Any]:
        return self._request("GET", "/v1/account/me", token=token, timeout=timeout)

    def fetch_credential(self, token: str, *, timeout: float = 8.0) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/account/credential",
            payload={},
            token=token,
            timeout=timeout,
        )

    def logout(self, token: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/v1/auth/logout",
            payload={},
            token=token,
            timeout=5.0,
        )


class AccountSessionStore:
    """Persist the local login token in a private, atomically written file."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()

    def load(self) -> dict[str, Any] | None:
        with self._lock:
            if not self.path.is_file():
                return None
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, json.JSONDecodeError):
                self.clear()
                return None
            if not isinstance(payload, dict):
                self.clear()
                return None
            token = payload.get("access_token")
            expires = parse_iso_time(payload.get("expires_at"))
            if not isinstance(token, str) or not token or expires is None:
                self.clear()
                return None
            if expires <= utc_now():
                self.clear()
                return None
            return payload

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        normalized = {
            "access_token": str(payload.get("access_token") or ""),
            "expires_at": str(payload.get("expires_at") or ""),
            "account": payload.get("account") if isinstance(payload.get("account"), dict) else {},
            "credential_version": str(payload.get("credential_version") or ""),
            "key_mask": str(payload.get("key_mask") or ""),
            "active_key_id": normalize_key_id(payload.get("active_key_id")),
            "key_label": str(payload.get("key_label") or "")[:80],
            "credential_provider": str(
                payload.get("credential_provider") or ""
            )[:40],
            "credential_model": str(payload.get("credential_model") or "")[:120],
            "keys": public_key_entries(payload.get("keys")),
            "validated_at": iso_time(),
            "offline_usable": bool(payload.get("offline_usable", False)),
        }
        if not normalized["access_token"] or parse_iso_time(normalized["expires_at"]) is None:
            raise ValueError("invalid account session payload")
        encoded = json.dumps(normalized, ensure_ascii=False, indent=2) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp_name = ""
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    newline="\n",
                    dir=self.path.parent,
                    prefix=f".{self.path.name}.",
                    suffix=".tmp",
                    delete=False,
                ) as handle:
                    temp_name = handle.name
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.chmod(temp_name, 0o600)
                os.replace(temp_name, self.path)
                os.chmod(self.path, 0o600)
            finally:
                if temp_name:
                    try:
                        Path(temp_name).unlink(missing_ok=True)
                    except OSError:
                        pass
        return normalized

    def clear(self) -> None:
        with self._lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass

    def is_authenticated(self) -> bool:
        return self.load() is not None

    def public_session(self) -> dict[str, Any]:
        payload = self.load()
        if payload is None:
            return {}
        account = payload.get("account") if isinstance(payload.get("account"), dict) else {}
        return {
            "username": str(account.get("username") or ""),
            "display_name": str(account.get("display_name") or account.get("username") or ""),
            "account_id": account.get("id"),
            "expires_at": payload.get("expires_at"),
            "credential_version": payload.get("credential_version", ""),
            "key_mask": payload.get("key_mask", ""),
            "active_key_id": normalize_key_id(payload.get("active_key_id")),
            "key_label": str(payload.get("key_label") or ""),
            "credential_provider": str(
                payload.get("credential_provider") or ""
            ),
            "credential_model": str(payload.get("credential_model") or ""),
            "keys": public_key_entries(payload.get("keys")),
            "offline_usable": bool(payload.get("offline_usable", False)),
        }
