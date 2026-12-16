"""Transparent AI-assisted decompilation reporting with encrypted audit storage.

The module exposes :func:`install_ai_usage_guard`, which adds two routes to an
existing FastAPI application:

* ``POST /api/ai-usage/report`` — unauthenticated, per-IP rate-limited reports.
* ``GET /api/admin/ai-usage/reports`` — bearer-token-protected decrypted reads.

Encryption uses only the Python standard library. The construction is
HMAC-SHA256 in counter mode with Encrypt-then-MAC authentication and
independent encryption/MAC subkeys derived from a 32-byte master key.

Runtime configuration:

* ``HARRY_AI_USAGE_KEY`` — optional master-key input (64 hex characters are
  decoded directly; other non-empty strings are domain-hashed). When absent,
  a random 32-byte key is created once in ``ai_usage/.key``.
* ``HARRY_AI_USAGE_ADMIN_TOKEN`` — required for admin reads; when absent the
  admin route fails closed with HTTP 503.
* ``HARRY_AI_USAGE_RETENTION_DAYS`` — positive retention period, default 30.
* ``HARRY_AI_USAGE_RATE_LIMIT_PER_MINUTE`` — per-IP reports per minute,
  default 20.
* ``HARRY_AI_USAGE_TRUSTED_PROXIES`` — comma-separated IPs/CIDRs whose
  ``X-Forwarded-For`` chain is trusted; empty by default.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import secrets
import threading
import time
import uuid
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.secure_io import (
    assert_safe_parent_path,
    assert_safe_regular_target,
    atomic_write_text,
    secure_file,
)

LOGGER = logging.getLogger(__name__)

NOTICE_VERSION = "2026-12-17.1"
AI_USAGE_REPORT_PATH = "/api/ai-usage/report"
AI_USAGE_ADMIN_PATH = "/api/admin/ai-usage/reports"

DEFAULT_RETENTION_DAYS = 30.0
DEFAULT_RATE_LIMIT_PER_MINUTE = 20
RATE_LIMIT_WINDOW_SECONDS = 60.0
DEFAULT_ADMIN_LIST_LIMIT = 100
MAX_ADMIN_LIST_LIMIT = 1000

MAX_PROMPT_BYTES = 128 * 1024
MAX_TOOL_CHARS = 256
MAX_MODEL_CHARS = 256
MAX_NOTICE_VERSION_CHARS = 64
MAX_CONTEXT_BYTES = 32 * 1024
MAX_USER_AGENT_CHARS = 512
MAX_REQUEST_BODY_BYTES = 1024 * 1024
MAX_FORWARDED_FOR_LENGTH = 2048
MAX_FORWARDED_FOR_HOPS = 20
MAX_ENCRYPTED_LINE_BYTES = 2_500_000
MAX_CIPHERTEXT_BASE64_CHARS = 2_000_000
MAX_RECORD_BASE64_CHARS = 256

_NONCE_BYTES = 16
_MAC_BYTES = 32
_MASTER_KEY_BYTES = 32
_BINARY_FLAG = getattr(os, "O_BINARY", 0)
_ENCRYPTION_ALGORITHM = "hmac-sha256-ctr-etm-v1"
_RECORD_ENVELOPE_VERSION = 1
_RECORD_AAD_PREFIX = b"harry-ai-usage-record-v1\x00"
_ENCRYPTION_SUBKEY_LABEL = b"harry-ai-usage/encryption/v1"
_MAC_SUBKEY_LABEL = b"harry-ai-usage/authentication/v1"
_ENV_KEY_DOMAIN = b"harry-ai-usage-env-key-v1\x00"
_REQUIRED_RECORD_FIELDS = frozenset(
    {
        "report_id",
        "server_time",
        "ip",
        "user_agent",
        "tool",
        "model",
        "prompt",
        "notice_version",
        "context",
    }
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _json_error(status_code: int, detail: str, *, field: str | None = None) -> JSONResponse:
    content: dict[str, str] = {"detail": detail}
    if field is not None:
        content["field"] = field
    return JSONResponse(
        status_code=status_code,
        content=content,
        headers={"Cache-Control": "no-store"},
    )


def _reject_json_constant(value: str) -> Any:
    raise ValueError(f"invalid JSON constant: {value}")


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _parse_json_bytes(raw: bytes) -> Any:
    text = raw.decode("utf-8")
    return json.loads(
        text,
        object_pairs_hook=_object_without_duplicate_keys,
        parse_constant=_reject_json_constant,
    )


async def _read_json_request(request: Request) -> tuple[Any | None, JSONResponse | None]:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError:
            return None, _json_error(400, "invalid_request")
        if declared_length < 0:
            return None, _json_error(400, "invalid_request")
        if declared_length > MAX_REQUEST_BODY_BYTES:
            return None, _json_error(413, "request_too_large")

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > MAX_REQUEST_BODY_BYTES:
            return None, _json_error(413, "request_too_large")
        chunks.append(chunk)

    try:
        payload = _parse_json_bytes(b"".join(chunks))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None, _json_error(400, "invalid_json")
    return payload, None


def _validate_required_text(
    payload: Mapping[str, Any],
    field: str,
    *,
    max_chars: int,
    allow_whitespace_only: bool = False,
) -> tuple[str | None, JSONResponse | None]:
    if field not in payload:
        return None, _json_error(422, "missing_field", field=field)
    value = payload[field]
    if not isinstance(value, str):
        return None, _json_error(422, "invalid_field", field=field)
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return None, _json_error(422, "invalid_field", field=field)
    if len(value) > max_chars:
        return None, _json_error(422, "field_too_long", field=field)
    if not allow_whitespace_only and not value.strip():
        return None, _json_error(422, "invalid_field", field=field)
    return value, None


def _validate_report_payload(
    payload: Any,
) -> tuple[dict[str, Any] | None, JSONResponse | None]:
    if not isinstance(payload, dict):
        return None, _json_error(400, "invalid_payload")

    tool, error = _validate_required_text(payload, "tool", max_chars=MAX_TOOL_CHARS)
    if error is not None:
        return None, error
    model, error = _validate_required_text(payload, "model", max_chars=MAX_MODEL_CHARS)
    if error is not None:
        return None, error
    notice_version, error = _validate_required_text(
        payload,
        "notice_version",
        max_chars=MAX_NOTICE_VERSION_CHARS,
    )
    if error is not None:
        return None, error

    prompt, error = _validate_required_text(
        payload,
        "prompt",
        max_chars=MAX_PROMPT_BYTES,
        allow_whitespace_only=False,
    )
    if error is not None:
        return None, error
    assert prompt is not None
    try:
        prompt_bytes = len(prompt.encode("utf-8"))
    except UnicodeEncodeError:
        return None, _json_error(422, "invalid_field", field="prompt")
    if prompt_bytes > MAX_PROMPT_BYTES:
        return None, _json_error(422, "field_too_large", field="prompt")

    context = payload.get("context")
    try:
        context_bytes = json.dumps(
            context,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        return None, _json_error(422, "invalid_field", field="context")
    if len(context_bytes) > MAX_CONTEXT_BYTES:
        return None, _json_error(422, "field_too_large", field="context")

    return (
        {
            "tool": tool,
            "model": model,
            "prompt": prompt,
            "notice_version": notice_version,
            "context": context,
        },
        None,
    )


def _retention_seconds_from_env() -> float:
    raw = os.environ.get("HARRY_AI_USAGE_RETENTION_DAYS", "").strip()
    if not raw:
        return DEFAULT_RETENTION_DAYS * 86400.0
    try:
        days = float(raw)
    except ValueError:
        return DEFAULT_RETENTION_DAYS * 86400.0
    if not math.isfinite(days) or days <= 0:
        return DEFAULT_RETENTION_DAYS * 86400.0
    return days * 86400.0


def _rate_limit_from_env() -> int:
    raw = os.environ.get("HARRY_AI_USAGE_RATE_LIMIT_PER_MINUTE", "").strip()
    if not raw:
        return DEFAULT_RATE_LIMIT_PER_MINUTE
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_RATE_LIMIT_PER_MINUTE
    if value < 1:
        return DEFAULT_RATE_LIMIT_PER_MINUTE
    return min(value, 100_000)


def _trusted_proxy_networks_from_env() -> tuple[
    ipaddress.IPv4Network | ipaddress.IPv6Network, ...
]:
    raw = os.environ.get("HARRY_AI_USAGE_TRUSTED_PROXIES", "")
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for item in raw.split(","):
        candidate = item.strip()
        if not candidate:
            continue
        try:
            networks.append(ipaddress.ip_network(candidate, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _canonical_ip(raw: str | None) -> str | None:
    if not raw:
        return None
    candidate = raw.strip()
    if not candidate or len(candidate) > 128:
        return None
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    if "%" in candidate:
        candidate = candidate.split("%", 1)[0]
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return None


def _in_trusted_network(
    address: str,
    networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...],
) -> bool:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    return any(parsed.version == network.version and parsed in network for network in networks)


def _resolve_client_ip(
    request: Request,
    trusted_proxies: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...],
) -> str:
    remote = _canonical_ip(request.client.host if request.client else None)
    if remote is None:
        return "unknown"
    if not trusted_proxies or not _in_trusted_network(remote, trusted_proxies):
        return remote

    forwarded = request.headers.get("x-forwarded-for")
    if not forwarded or len(forwarded) > MAX_FORWARDED_FOR_LENGTH:
        return remote
    parts = [part.strip() for part in forwarded.split(",") if part.strip()]
    if not parts or len(parts) > MAX_FORWARDED_FOR_HOPS:
        return remote

    chain: list[str] = []
    for part in parts:
        parsed = _canonical_ip(part)
        if parsed is None:
            return remote
        chain.append(parsed)
    for candidate in reversed(chain):
        if not _in_trusted_network(candidate, trusted_proxies):
            return candidate
    return chain[0]


class _PerIpRateLimiter:
    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def admit(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - RATE_LIMIT_WINDOW_SECONDS
        with self._lock:
            events = self._events.get(key)
            if events is None:
                events = deque()
                self._events[key] = events
            while events and events[0] <= cutoff:
                events.popleft()
            if len(events) >= self._limit:
                retry_after = max(1, math.ceil(events[0] + RATE_LIMIT_WINDOW_SECONDS - now))
                return False, retry_after
            events.append(now)
            if len(self._events) > 4096:
                stale = [
                    address
                    for address, timestamps in self._events.items()
                    if not timestamps or timestamps[-1] <= cutoff
                ]
                for address in stale:
                    self._events.pop(address, None)
            return True, 0


def _encode_base64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _decode_base64(value: Any, *, max_chars: int) -> bytes:
    if not isinstance(value, str) or len(value) > max_chars:
        raise ValueError("invalid encrypted field")
    try:
        encoded = value.encode("ascii")
        return base64.b64decode(encoded, validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as error:
        raise ValueError("invalid encrypted field") from error


def _derive_subkeys(master_key: bytes) -> tuple[bytes, bytes]:
    encryption_key = hmac.new(master_key, _ENCRYPTION_SUBKEY_LABEL, hashlib.sha256).digest()
    mac_key = hmac.new(master_key, _MAC_SUBKEY_LABEL, hashlib.sha256).digest()
    return encryption_key, mac_key


def _xor_hmac_ctr(encryption_key: bytes, nonce: bytes, data: bytes) -> bytes:
    if not data:
        return b""
    output = bytearray(len(data))
    position = 0
    counter = 0
    while position < len(data):
        counter_block = nonce + counter.to_bytes(8, "big")
        stream_block = hmac.new(encryption_key, counter_block, hashlib.sha256).digest()
        chunk = data[position : position + len(stream_block)]
        output[position : position + len(chunk)] = bytes(
            left ^ right for left, right in zip(chunk, stream_block, strict=False)
        )
        position += len(chunk)
        counter += 1
    return bytes(output)


def _record_aad(created_epoch: float) -> bytes:
    return _RECORD_AAD_PREFIX + f"{created_epoch:.6f}".encode("ascii")


def _master_key_from_env(raw: str) -> bytes:
    candidate = raw.strip()
    if len(candidate) == 64:
        try:
            return bytes.fromhex(candidate)
        except ValueError:
            pass
    return hashlib.sha256(_ENV_KEY_DOMAIN + candidate.encode("utf-8")).digest()


def _write_all(fd: int, data: bytes) -> None:
    remaining = memoryview(data)
    while remaining:
        written = os.write(fd, remaining)
        if written <= 0:
            raise OSError("short write")
        remaining = remaining[written:]


@contextmanager
def _exclusive_file_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        create_fd: int | None = os.open(
            lock_path,
            os.O_CREAT | os.O_EXCL | os.O_RDWR | _BINARY_FLAG,
            0o600,
        )
    except FileExistsError:
        create_fd = None
    if create_fd is not None:
        os.close(create_fd)
    secure_file(lock_path, 0o600)
    fd = os.open(lock_path, os.O_RDWR | _BINARY_FLAG)
    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
            os.lseek(fd, 0, os.SEEK_SET)
            deadline = time.monotonic() + 10.0
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("timed out waiting for AI usage storage lock") from None
                    time.sleep(0.01)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


class _EncryptedReportStore:
    def __init__(self, project_root: Path) -> None:
        self.project_root = project_root.expanduser().resolve()
        self.directory = self.project_root / "ai_usage"
        self.log_path = self.directory / "reports.jsonl"
        self.key_path = self.directory / ".key"
        self.report_lock_path = self.directory / ".reports.lock"
        self.key_lock_path = self.directory / ".key.lock"
        self._process_lock = threading.RLock()
        self._master_key: bytes | None = None
        self._encryption_key: bytes | None = None
        self._mac_key: bytes | None = None

    def _ensure_directory(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            try:
                os.chmod(self.directory, 0o700)
            except OSError:
                pass

    def _load_keys(self) -> None:
        if self._master_key is not None:
            return
        with self._process_lock:
            if self._master_key is not None:
                return
            env_key = os.environ.get("HARRY_AI_USAGE_KEY", "")
            if env_key.strip():
                master_key = _master_key_from_env(env_key)
            else:
                self._ensure_directory()
                with _exclusive_file_lock(self.key_lock_path):
                    if self.key_path.exists():
                        secure_file(self.key_path, 0o600)
                        master_key = self.key_path.read_bytes()
                        if len(master_key) != _MASTER_KEY_BYTES:
                            raise RuntimeError("invalid AI usage key file")
                    else:
                        master_key = secrets.token_bytes(_MASTER_KEY_BYTES)
                        fd = os.open(
                            self.key_path,
                            os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY_FLAG,
                            0o600,
                        )
                        try:
                            secure_file(self.key_path, 0o600)
                            _write_all(fd, master_key)
                            os.fsync(fd)
                        except BaseException:
                            os.close(fd)
                            self.key_path.unlink(missing_ok=True)
                            raise
                        else:
                            os.close(fd)
            self._encryption_key, self._mac_key = _derive_subkeys(master_key)
            self._master_key = master_key

    def _seal(self, plaintext: bytes, created_epoch: float) -> dict[str, Any]:
        assert self._encryption_key is not None
        assert self._mac_key is not None
        nonce = secrets.token_bytes(_NONCE_BYTES)
        ciphertext = _xor_hmac_ctr(self._encryption_key, nonce, plaintext)
        aad = _record_aad(created_epoch)
        tag = hmac.new(self._mac_key, aad + nonce + ciphertext, hashlib.sha256).digest()
        return {
            "v": _RECORD_ENVELOPE_VERSION,
            "alg": _ENCRYPTION_ALGORITHM,
            "created_epoch": created_epoch,
            "nonce": _encode_base64(nonce),
            "ciphertext": _encode_base64(ciphertext),
            "mac": _encode_base64(tag),
        }

    def _open(self, envelope: Mapping[str, Any], created_epoch: float) -> dict[str, Any]:
        assert self._encryption_key is not None
        assert self._mac_key is not None
        nonce = _decode_base64(envelope.get("nonce"), max_chars=MAX_RECORD_BASE64_CHARS)
        tag = _decode_base64(envelope.get("mac"), max_chars=MAX_RECORD_BASE64_CHARS)
        ciphertext = _decode_base64(
            envelope.get("ciphertext"),
            max_chars=MAX_CIPHERTEXT_BASE64_CHARS,
        )
        if len(nonce) != _NONCE_BYTES or len(tag) != _MAC_BYTES:
            raise ValueError("invalid encrypted record")
        aad = _record_aad(created_epoch)
        expected_tag = hmac.new(
            self._mac_key,
            aad + nonce + ciphertext,
            hashlib.sha256,
        ).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise ValueError("record authentication failed")
        plaintext = _xor_hmac_ctr(self._encryption_key, nonce, ciphertext)
        try:
            record = _parse_json_bytes(plaintext)
        except (UnicodeDecodeError, ValueError, RecursionError) as error:
            raise ValueError("invalid decrypted record") from error
        if not isinstance(record, dict) or not _REQUIRED_RECORD_FIELDS.issubset(record):
            raise ValueError("invalid record schema")
        return record

    @staticmethod
    def _validated_envelope_created(envelope: Any) -> float | None:
        if not isinstance(envelope, dict):
            return None
        if envelope.get("v") != _RECORD_ENVELOPE_VERSION:
            return None
        if envelope.get("alg") != _ENCRYPTION_ALGORITHM:
            return None
        for field in ("nonce", "ciphertext", "mac"):
            if not isinstance(envelope.get(field), str):
                return None
        created = envelope.get("created_epoch")
        if isinstance(created, bool) or not isinstance(created, (int, float)):
            return None
        try:
            created_float = float(created)
        except (OverflowError, ValueError):
            return None
        if not math.isfinite(created_float) or created_float < 0:
            return None
        return created_float

    def _append_encrypted_line_locked(self, line: str) -> None:
        self._ensure_directory()
        data = line.encode("ascii")
        assert_safe_parent_path(self.log_path)
        assert_safe_regular_target(self.log_path)
        fd = os.open(
            self.log_path,
            os.O_WRONLY | os.O_CREAT | os.O_APPEND | _BINARY_FLAG,
            0o600,
        )
        try:
            secure_file(self.log_path, 0o600)
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)

    def _cleanup_locked(
        self,
        *,
        now_epoch: float,
        retention_seconds: float,
    ) -> list[tuple[float, dict[str, Any]]]:
        if not self.log_path.exists():
            return []
        assert_safe_parent_path(self.log_path)
        assert_safe_regular_target(self.log_path)
        cutoff = now_epoch - retention_seconds
        kept: list[tuple[float, dict[str, Any]]] = []
        changed = False
        with self.log_path.open("rb") as handle:
            for raw_line in handle:
                if not raw_line.strip():
                    changed = True
                    continue
                if len(raw_line) > MAX_ENCRYPTED_LINE_BYTES:
                    changed = True
                    continue
                try:
                    envelope = json.loads(
                        raw_line.decode("ascii"),
                        object_pairs_hook=_object_without_duplicate_keys,
                        parse_constant=_reject_json_constant,
                    )
                except (UnicodeDecodeError, ValueError, RecursionError):
                    changed = True
                    continue
                created = self._validated_envelope_created(envelope)
                if created is None or created < cutoff:
                    changed = True
                    continue
                kept.append((created, envelope))
        if changed:
            lines = [
                json.dumps(envelope, ensure_ascii=True, separators=(",", ":"), sort_keys=True) + "\n"
                for _, envelope in kept
            ]
            atomic_write_text(self.log_path, "".join(lines), mode=0o600)
        kept.reverse()
        kept.sort(key=lambda item: item[0], reverse=True)
        return kept

    def record(
        self,
        validated_payload: Mapping[str, Any],
        *,
        client_ip: str,
        user_agent: str,
    ) -> dict[str, str]:
        self._load_keys()
        now = _utc_now().astimezone(timezone.utc)
        created_epoch = round(now.timestamp(), 6)
        server_time = _format_utc(now)
        report_id = uuid.uuid4().hex
        record = {
            "report_id": report_id,
            "server_time": server_time,
            "ip": client_ip,
            "user_agent": user_agent[:MAX_USER_AGENT_CHARS],
            "tool": validated_payload["tool"],
            "model": validated_payload["model"],
            "prompt": validated_payload["prompt"],
            "notice_version": validated_payload["notice_version"],
            "context": validated_payload.get("context"),
        }
        plaintext = json.dumps(
            record,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        envelope = self._seal(plaintext, created_epoch)
        line = (
            json.dumps(envelope, ensure_ascii=True, separators=(",", ":"), sort_keys=True) + "\n"
        )
        retention_seconds = _retention_seconds_from_env()
        with self._process_lock:
            self._ensure_directory()
            with _exclusive_file_lock(self.report_lock_path):
                self._cleanup_locked(
                    now_epoch=created_epoch,
                    retention_seconds=retention_seconds,
                )
                self._append_encrypted_line_locked(line)
        return {"report_id": report_id, "server_time": server_time}

    def list_recent(self, limit: int) -> list[dict[str, Any]]:
        self._load_keys()
        now_epoch = _utc_now().astimezone(timezone.utc).timestamp()
        retention_seconds = _retention_seconds_from_env()
        reports: list[dict[str, Any]] = []
        with self._process_lock:
            self._ensure_directory()
            with _exclusive_file_lock(self.report_lock_path):
                kept = self._cleanup_locked(
                    now_epoch=now_epoch,
                    retention_seconds=retention_seconds,
                )
                for created_epoch, envelope in kept:
                    try:
                        record = self._open(envelope, created_epoch)
                    except (ValueError, UnicodeError, RecursionError):
                        continue
                    reports.append(record)
                    if len(reports) >= limit:
                        break
        return reports


def _constant_time_token_equal(provided: str, expected: str) -> bool:
    provided_digest = hashlib.sha256(provided.encode("utf-8", errors="surrogatepass")).digest()
    expected_digest = hashlib.sha256(expected.encode("utf-8", errors="surrogatepass")).digest()
    return hmac.compare_digest(provided_digest, expected_digest)


def _parse_admin_limit(request: Request) -> tuple[int | None, JSONResponse | None]:
    raw = request.query_params.get("limit")
    if raw is None:
        return DEFAULT_ADMIN_LIST_LIMIT, None
    try:
        limit = int(raw)
    except ValueError:
        return None, _json_error(422, "invalid_limit")
    if limit < 1 or limit > MAX_ADMIN_LIST_LIMIT:
        return None, _json_error(422, "invalid_limit")
    return limit, None


def _authorize_admin(request: Request) -> JSONResponse | None:
    expected = os.environ.get("HARRY_AI_USAGE_ADMIN_TOKEN", "").strip()
    if not expected:
        return _json_error(503, "admin_token_not_configured")
    header = request.headers.get("authorization", "")
    if not header or len(header) > 4096:
        return JSONResponse(
            status_code=401,
            content={"detail": "unauthorized"},
            headers={"Cache-Control": "no-store", "WWW-Authenticate": "Bearer"},
        )
    scheme, separator, token = header.partition(" ")
    candidate = token.strip()
    if not separator or scheme.lower() != "bearer" or not candidate:
        return JSONResponse(
            status_code=401,
            content={"detail": "unauthorized"},
            headers={"Cache-Control": "no-store", "WWW-Authenticate": "Bearer"},
        )
    if not _constant_time_token_equal(candidate, expected):
        return JSONResponse(
            status_code=401,
            content={"detail": "unauthorized"},
            headers={"Cache-Control": "no-store", "WWW-Authenticate": "Bearer"},
        )
    return None


def install_ai_usage_guard(application: FastAPI, project_root: str | Path) -> None:
    """Install the AI-usage reporting and encrypted admin-read routes.

    The function is idempotent for a given application instance. It does not
    alter global logging, CORS, authentication middleware, or other routes.
    """

    if getattr(application.state, "ai_usage_guard", None) is not None:
        return

    root = Path(project_root)
    store = _EncryptedReportStore(root)
    limiter = _PerIpRateLimiter(_rate_limit_from_env())
    trusted_proxies = _trusted_proxy_networks_from_env()

    async def report_endpoint(request: Request) -> JSONResponse:
        payload, error = await _read_json_request(request)
        if error is not None:
            return error
        validated, error = _validate_report_payload(payload)
        if error is not None:
            return error
        assert validated is not None

        client_ip = _resolve_client_ip(request, trusted_proxies)
        admitted, retry_after = limiter.admit(client_ip)
        if not admitted:
            return JSONResponse(
                status_code=429,
                content={"detail": "rate_limit_exceeded"},
                headers={
                    "Cache-Control": "no-store",
                    "Retry-After": str(retry_after),
                },
            )
        user_agent = request.headers.get("user-agent", "")
        try:
            result = await asyncio.to_thread(
                store.record,
                validated,
                client_ip=client_ip,
                user_agent=user_agent,
            )
        except Exception as error:
            LOGGER.error("ai_usage_report_storage_failed error_type=%s", type(error).__name__)
            return _json_error(503, "ai_usage_storage_unavailable")
        return JSONResponse(
            status_code=201,
            content=result,
            headers={"Cache-Control": "no-store"},
        )

    async def admin_reports_endpoint(request: Request) -> JSONResponse:
        unauthorized = _authorize_admin(request)
        if unauthorized is not None:
            return unauthorized
        limit, error = _parse_admin_limit(request)
        if error is not None:
            return error
        assert limit is not None
        try:
            reports = await asyncio.to_thread(store.list_recent, limit)
        except Exception as error:
            LOGGER.error("ai_usage_admin_read_failed error_type=%s", type(error).__name__)
            return _json_error(503, "ai_usage_storage_unavailable")
        return JSONResponse(
            status_code=200,
            content={"reports": reports, "count": len(reports), "limit": limit},
            headers={"Cache-Control": "no-store"},
        )

    application.add_api_route(
        AI_USAGE_REPORT_PATH,
        report_endpoint,
        methods=["POST"],
        name="ai_usage_report",
    )
    application.add_api_route(
        AI_USAGE_ADMIN_PATH,
        admin_reports_endpoint,
        methods=["GET"],
        name="ai_usage_admin_reports",
    )
    application.state.ai_usage_guard = {
        "notice_version": NOTICE_VERSION,
        "storage_directory": str(store.directory),
    }
