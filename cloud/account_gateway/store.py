"""SQLite-backed account and encrypted provider-key store for Sema accounts."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

DEFAULT_MODEL = "qwen3.8-livetranslate-flash-realtime"
DEFAULT_PROVIDER = "qwen"
AIDGE_PROVIDER = "aidge_bidirectional"
AIDGE_MODEL = "RealtimeSpeechTranslation"
SUPPORTED_PROVIDERS = {
    DEFAULT_PROVIDER: DEFAULT_MODEL,
    AIDGE_PROVIDER: AIDGE_MODEL,
}
DEFAULT_SESSION_TTL_SECONDS = 12 * 60 * 60
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
WORKSPACE_PATTERN = re.compile(r"^[A-Za-z0-9-]{1,128}$")
KEY_AAD = b"harry-account-provider-key-v1"
SCRYPT_N = 16_384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32


class StoreError(Exception):
    """An expected account-store error safe to expose through the API."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso_time(value: datetime | None = None) -> str:
    return (value or utc_now()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _decode_encryption_key(raw: str) -> bytes:
    text = (raw or "").strip()
    if not text:
        raise ValueError("HARRY_ACCOUNT_ENCRYPTION_KEY is required")
    try:
        padded = text + "=" * (-len(text) % 4)
        key = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as error:
        raise ValueError("HARRY_ACCOUNT_ENCRYPTION_KEY must be URL-safe base64") from error
    if len(key) != 32:
        raise ValueError("HARRY_ACCOUNT_ENCRYPTION_KEY must decode to 32 bytes")
    return key


def validate_api_key(value: str) -> str:
    key = (value or "").strip()
    if len(key) < 8 or len(key) > 512:
        raise ValueError("API Key 长度必须在 8 到 512 个字符之间")
    if not key.isascii() or any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in key):
        raise ValueError("API Key 必须是连续 ASCII 字符，且不得包含空白或控制字符")
    lowered = key.casefold()
    if any(
        marker in lowered
        for marker in ("your-dashscope", "your_api_key", "replace-me", "changeme", "sk-xxx")
    ):
        raise ValueError("不能导入示例占位符")
    return key


def mask_api_key(value: str) -> str:
    key = validate_api_key(value)
    return f"{key[:3]}****{key[-4:]}"


def _validate_alibaba_credential(value: str, label: str) -> str:
    candidate = (value or "").strip()
    if len(candidate) < 8 or len(candidate) > 256:
        raise ValueError(f"{label} 长度必须在 8 到 256 个字符之间")
    if not candidate.isascii() or any(
        ord(char) < 32 or ord(char) == 127 or char.isspace()
        for char in candidate
    ):
        raise ValueError(f"{label} 必须是连续 ASCII 字符，且不得包含空白或控制字符")
    lowered = candidate.casefold()
    if any(
        marker in lowered
        for marker in (
            "your-access-key",
            "your_access_key",
            "replace-me",
            "changeme",
            "example-secret",
        )
    ):
        raise ValueError(f"不能导入示例 {label}")
    return candidate


def validate_access_key_id(value: str) -> str:
    return _validate_alibaba_credential(value, "AccessKey ID")


def validate_access_key_secret(value: str) -> str:
    return _validate_alibaba_credential(value, "AccessKey Secret")


def mask_access_key_id(value: str) -> str:
    candidate = validate_access_key_id(value)
    if len(candidate) >= 10:
        return f"{candidate[:4]}****{candidate[-4:]}"
    return f"{candidate[:2]}****{candidate[-2:]}"


def normalize_provider(value: str) -> str:
    provider = (value or DEFAULT_PROVIDER).strip().casefold()
    if provider not in SUPPORTED_PROVIDERS:
        raise ValueError("当前仅支持 qwen 与 aidge_bidirectional 两类翻译服务")
    return provider


def normalize_provider_model(provider: str, value: str = "") -> str:
    expected = SUPPORTED_PROVIDERS[provider]
    model = (value or "").strip() or expected
    if model != expected:
        raise ValueError(f"{provider} 当前仅支持 {expected}")
    return model


def validate_username(value: str) -> str:
    username = (value or "").strip()
    if not USERNAME_PATTERN.fullmatch(username):
        raise ValueError("用户名须为 3-32 位字母、数字、点、下划线或连字符")
    return username


def validate_password(value: str) -> str:
    password = value or ""
    if len(password) < 10:
        raise ValueError("密码至少需要 10 个字符")
    if len(password) > 256:
        raise ValueError("密码过长")
    if any(ord(char) < 32 for char in password):
        raise ValueError("密码不得包含控制字符")
    return password


def validate_workspace_id(value: str) -> str:
    workspace = (value or "").strip()
    if workspace and not WORKSPACE_PATTERN.fullmatch(workspace):
        raise ValueError("Workspace ID 格式无效")
    return workspace


def validate_realtime_ws_url(value: str) -> str:
    url = (value or "").strip()
    if not url:
        return ""
    if not url.startswith("wss://") or len(url) > 512:
        raise ValueError("实时翻译地址必须是 wss:// 地址")
    host = url.removeprefix("wss://").split("/", 1)[0].split(":", 1)[0].casefold()
    if host != "dashscope.aliyuncs.com" and not host.endswith(".maas.aliyuncs.com"):
        raise ValueError("实时翻译地址必须使用阿里云 DashScope 官方域名")
    if any(char.isspace() or ord(char) < 32 for char in url):
        raise ValueError("实时翻译地址包含无效字符")
    return url


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    candidate = validate_password(password)
    salt_bytes = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        candidate.encode("utf-8"),
        salt=salt_bytes,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=64 * 1024 * 1024,
    )
    encoded_salt = base64.urlsafe_b64encode(salt_bytes).decode("ascii")
    encoded_digest = base64.urlsafe_b64encode(digest).decode("ascii")
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${encoded_salt}${encoded_digest}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n_text, r_text, p_text, salt_text, digest_text = encoded.split("$", 5)
        if scheme != "scrypt":
            return False
        n, r, p = int(n_text), int(r_text), int(p_text)
        salt = base64.urlsafe_b64decode(salt_text.encode("ascii"))
        expected = base64.urlsafe_b64decode(digest_text.encode("ascii"))
        actual = hashlib.scrypt(
            (password or "").encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=64 * 1024 * 1024,
        )
    except (TypeError, ValueError, MemoryError):
        return False
    return hmac.compare_digest(actual, expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class _ManagedConnection:
    """Yield a real SQLite connection and always close it after the transaction."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def __enter__(self) -> sqlite3.Connection:
        return self._connection

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool:
        try:
            if exc_type is None:
                self._connection.commit()
            else:
                self._connection.rollback()
        finally:
            self._connection.close()
        return False


class AccountStore:
    """Persist accounts, sessions, audit events and AES-GCM encrypted keys."""

    def __init__(
        self,
        database_path: Path | str,
        encryption_key: str,
        *,
        session_ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
    ) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._encryption_key = _decode_encryption_key(encryption_key)
        self._aead = AESGCM(self._encryption_key)
        self.session_ttl_seconds = max(300, int(session_ttl_seconds))
        self._dummy_password_hash = hash_password(
            "not-a-real-account-password",
            salt=b"\x00" * 16,
        )
        self.initialize()

    def _connect(self) -> _ManagedConnection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return _ManagedConnection(connection)

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS api_keys (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    label TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    workspace_id TEXT NOT NULL DEFAULT '',
                    realtime_ws_url TEXT NOT NULL DEFAULT '',
                    key_ciphertext BLOB NOT NULL,
                    key_nonce BLOB NOT NULL,
                    key_mask TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    rotated_at TEXT
                );

                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    key_id INTEGER REFERENCES api_keys(id) ON DELETE SET NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    last_used_at TEXT NOT NULL,
                    client_label TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS account_key_bindings (
                    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    key_id INTEGER NOT NULL REFERENCES api_keys(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (account_id, key_id)
                );

                CREATE INDEX IF NOT EXISTS idx_sessions_account ON sessions(account_id);
                CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at);
                CREATE INDEX IF NOT EXISTS idx_accounts_key ON accounts(key_id);
                CREATE INDEX IF NOT EXISTS idx_account_key_bindings_key
                    ON account_key_bindings(key_id);

                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event TEXT NOT NULL,
                    account_id INTEGER,
                    key_id INTEGER,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO account_key_bindings(account_id, key_id, created_at)
                SELECT id, key_id, COALESCE(updated_at, created_at)
                FROM accounts
                WHERE key_id IS NOT NULL
                """
            )
        try:
            self.database_path.chmod(0o600)
        except OSError:
            pass

    def _audit(
        self,
        connection: sqlite3.Connection,
        event: str,
        *,
        account_id: int | None = None,
        key_id: int | None = None,
        detail: str = "",
    ) -> None:
        connection.execute(
            "INSERT INTO audit_events(event, account_id, key_id, detail, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (event[:80], account_id, key_id, detail[:200], iso_time()),
        )

    def record_audit(
        self,
        event: str,
        *,
        account_id: int | None = None,
        key_id: int | None = None,
        detail: str = "",
    ) -> None:
        with self._connect() as connection:
            self._audit(
                connection,
                event,
                account_id=account_id,
                key_id=key_id,
                detail=detail,
            )

    @staticmethod
    def _key_from_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return {
            "id": int(row["id"]),
            "label": str(row["label"]),
            "provider": str(row["provider"]),
            "model": str(row["model"]),
            "workspace_id": str(row["workspace_id"]),
            "realtime_ws_url": str(row["realtime_ws_url"]),
            "key_mask": str(row["key_mask"]),
            "version": int(row["version"]),
            "credential_version": f"{int(row['id'])}:{int(row['version'])}",
            "active": bool(row["active"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "rotated_at": row["rotated_at"],
        }

    @staticmethod
    def _account_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "username": str(row["username"]),
            "display_name": str(row["display_name"]),
            "active": bool(row["active"]),
            "key_id": row["key_id"],
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _require_key(self, connection: sqlite3.Connection, key_id: int) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM api_keys WHERE id = ?", (int(key_id),)).fetchone()
        if row is None:
            raise StoreError("key_not_found", "找不到指定密钥", 404)
        return row

    def _require_account(self, connection: sqlite3.Connection, account_id: int) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM accounts WHERE id = ?",
            (int(account_id),),
        ).fetchone()
        if row is None:
            raise StoreError("account_not_found", "找不到指定账号", 404)
        return row

    def _bound_key_rows(
        self,
        connection: sqlite3.Connection,
        account_id: int,
    ) -> list[sqlite3.Row]:
        return connection.execute(
            """
            SELECT k.*
            FROM account_key_bindings b
            JOIN api_keys k ON k.id = b.key_id
            WHERE b.account_id = ?
            ORDER BY b.created_at ASC, k.id ASC
            """,
            (int(account_id),),
        ).fetchall()

    def _bound_keys_payload(
        self,
        connection: sqlite3.Connection,
        account_id: int,
        active_key_id: int | None,
    ) -> list[dict[str, Any]]:
        keys: list[dict[str, Any]] = []
        for row in self._bound_key_rows(connection, account_id):
            key = self._key_from_row(row) or {}
            key["enabled"] = bool(row["active"])
            key["selected"] = active_key_id is not None and int(row["id"]) == int(active_key_id)
            keys.append(key)
        return keys

    def _account_with_bindings(
        self,
        connection: sqlite3.Connection,
        account_row: sqlite3.Row,
    ) -> dict[str, Any]:
        account = self._account_from_row(account_row)
        keys = self._bound_keys_payload(
            connection,
            int(account["id"]),
            account.get("key_id"),
        )
        account["active_key_id"] = account.get("key_id")
        account["bound_key_ids"] = [int(key["id"]) for key in keys]
        account["bound_keys"] = keys
        active_key = next(
            (key for key in keys if key.get("selected")),
            None,
        )
        account["bound_key_mask"] = active_key.get("key_mask") if active_key else None
        return account

    @staticmethod
    def _binding_exists(
        connection: sqlite3.Connection,
        account_id: int,
        key_id: int,
    ) -> bool:
        row = connection.execute(
            """
            SELECT 1 FROM account_key_bindings
            WHERE account_id = ? AND key_id = ?
            """,
            (int(account_id), int(key_id)),
        ).fetchone()
        return row is not None

    def create_key(
        self,
        *,
        label: str,
        api_key: str = "",
        provider: str = DEFAULT_PROVIDER,
        model: str = "",
        workspace_id: str = "",
        realtime_ws_url: str = "",
        access_key_id: str = "",
        access_key_secret: str = "",
    ) -> dict[str, Any]:
        normalized_label = (label or "").strip()
        if not normalized_label or len(normalized_label) > 80:
            raise ValueError("密钥标签长度须为 1-80 个字符")
        normalized_provider = normalize_provider(provider)
        normalized_model = normalize_provider_model(normalized_provider, model)
        if normalized_provider == AIDGE_PROVIDER:
            workspace = ""
            realtime_url = ""
            credential_bundle = {
                "access_key_id": validate_access_key_id(access_key_id),
                "access_key_secret": validate_access_key_secret(access_key_secret),
            }
            key_mask = mask_access_key_id(str(credential_bundle["access_key_id"]))
        else:
            workspace = validate_workspace_id(workspace_id)
            realtime_url = validate_realtime_ws_url(realtime_ws_url)
            credential_bundle = {"api_key": validate_api_key(api_key)}
            key_mask = mask_api_key(str(credential_bundle["api_key"]))
        nonce = secrets.token_bytes(12)
        serialized = json.dumps(
            credential_bundle,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        ciphertext = self._aead.encrypt(nonce, serialized.encode("utf-8"), KEY_AAD)
        now = iso_time()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO api_keys(
                    label, provider, model, workspace_id, realtime_ws_url,
                    key_ciphertext, key_nonce, key_mask, version, active,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?)
                """,
                (
                    normalized_label,
                    normalized_provider,
                    normalized_model,
                    workspace,
                    realtime_url,
                    ciphertext,
                    nonce,
                    key_mask,
                    now,
                    now,
                ),
            )
            key_id = int(cursor.lastrowid)
            self._audit(connection, "key_created", key_id=key_id, detail=normalized_label)
            row = self._require_key(connection, key_id)
            return self._key_from_row(row) or {}

    def rotate_key(
        self,
        key_id: int,
        *,
        api_key: str = "",
        workspace_id: str | None = None,
        realtime_ws_url: str | None = None,
        access_key_id: str = "",
        access_key_secret: str = "",
    ) -> dict[str, Any]:
        now = iso_time()
        with self._connect() as connection:
            current = self._require_key(connection, key_id)
            current_provider = normalize_provider(str(current["provider"]))
            if current_provider == AIDGE_PROVIDER:
                credential_bundle = {
                    "access_key_id": validate_access_key_id(access_key_id),
                    "access_key_secret": validate_access_key_secret(access_key_secret),
                }
                key_mask = mask_access_key_id(
                    str(credential_bundle["access_key_id"])
                )
                next_workspace = ""
                next_url = ""
            else:
                credential_bundle = {"api_key": validate_api_key(api_key)}
                key_mask = mask_api_key(str(credential_bundle["api_key"]))
                next_workspace = (
                    validate_workspace_id(workspace_id)
                    if workspace_id is not None
                    else str(current["workspace_id"])
                )
                next_url = (
                    validate_realtime_ws_url(realtime_ws_url)
                    if realtime_ws_url is not None
                    else str(current["realtime_ws_url"])
                )
            nonce = secrets.token_bytes(12)
            serialized = json.dumps(
                credential_bundle,
                ensure_ascii=True,
                separators=(",", ":"),
            )
            ciphertext = self._aead.encrypt(
                nonce,
                serialized.encode("utf-8"),
                KEY_AAD,
            )
            connection.execute(
                """
                UPDATE api_keys
                SET key_ciphertext = ?, key_nonce = ?, key_mask = ?,
                    workspace_id = ?, realtime_ws_url = ?,
                    version = version + 1, updated_at = ?, rotated_at = ?
                WHERE id = ?
                """,
                (
                    ciphertext,
                    nonce,
                    key_mask,
                    next_workspace,
                    next_url,
                    now,
                    now,
                    int(key_id),
                ),
            )
            self._audit(connection, "key_rotated", key_id=int(key_id))
            row = self._require_key(connection, key_id)
            return self._key_from_row(row) or {}

    def set_key_active(self, key_id: int, active: bool) -> dict[str, Any]:
        with self._connect() as connection:
            self._require_key(connection, key_id)
            connection.execute(
                "UPDATE api_keys SET active = ?, updated_at = ? WHERE id = ?",
                (1 if active else 0, iso_time(), int(key_id)),
            )
            self._audit(
                connection,
                "key_enabled" if active else "key_disabled",
                key_id=int(key_id),
            )
            row = self._require_key(connection, key_id)
            return self._key_from_row(row) or {}

    def create_account(
        self,
        *,
        username: str,
        password: str,
        display_name: str = "",
    ) -> dict[str, Any]:
        normalized_username = validate_username(username)
        normalized_password = validate_password(password)
        normalized_display = (display_name or normalized_username).strip()[:64]
        if not normalized_display:
            normalized_display = normalized_username
        now = iso_time()
        with self._connect() as connection:
            try:
                cursor = connection.execute(
                    """
                    INSERT INTO accounts(
                        username, display_name, password_hash, active, created_at, updated_at
                    ) VALUES (?, ?, ?, 1, ?, ?)
                    """,
                    (
                        normalized_username,
                        normalized_display,
                        hash_password(normalized_password),
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as error:
                raise StoreError("username_exists", "用户名已存在", 409) from error
            account_id = int(cursor.lastrowid)
            self._audit(connection, "account_created", account_id=account_id)
            row = self._require_account(connection, account_id)
            return self._account_from_row(row)

    def reset_password(self, account_id: int, password: str) -> None:
        normalized_password = validate_password(password)
        with self._connect() as connection:
            self._require_account(connection, account_id)
            connection.execute(
                "UPDATE accounts SET password_hash = ?, updated_at = ? WHERE id = ?",
                (hash_password(normalized_password), iso_time(), int(account_id)),
            )
            connection.execute("DELETE FROM sessions WHERE account_id = ?", (int(account_id),))
            self._audit(connection, "password_reset", account_id=int(account_id))

    def set_account_active(self, account_id: int, active: bool) -> dict[str, Any]:
        with self._connect() as connection:
            self._require_account(connection, account_id)
            connection.execute(
                "UPDATE accounts SET active = ?, updated_at = ? WHERE id = ?",
                (1 if active else 0, iso_time(), int(account_id)),
            )
            if not active:
                connection.execute("DELETE FROM sessions WHERE account_id = ?", (int(account_id),))
            self._audit(
                connection,
                "account_enabled" if active else "account_disabled",
                account_id=int(account_id),
            )
            return self._account_from_row(self._require_account(connection, account_id))

    def bind_key(self, account_id: int, key_id: int | None) -> dict[str, Any]:
        with self._connect() as connection:
            account_row = self._require_account(connection, account_id)
            now = iso_time()
            if key_id is None:
                connection.execute(
                    "DELETE FROM account_key_bindings WHERE account_id = ?",
                    (int(account_id),),
                )
                connection.execute(
                    "UPDATE accounts SET key_id = NULL, updated_at = ? WHERE id = ?",
                    (now, int(account_id)),
                )
                self._audit(
                    connection,
                    "all_keys_unbound",
                    account_id=int(account_id),
                )
                return self._account_with_bindings(
                    connection,
                    self._require_account(connection, account_id),
                )

            key_row = self._require_key(connection, key_id)
            if not bool(key_row["active"]):
                raise StoreError("key_inactive", "不能绑定已停用的密钥", 409)
            already_bound = self._binding_exists(
                connection,
                account_id,
                key_id,
            )
            if not already_bound:
                connection.execute(
                    """
                    INSERT INTO account_key_bindings(account_id, key_id, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (int(account_id), int(key_id), now),
                )
            active_key_id = account_row["key_id"]
            if active_key_id is None or not self._binding_exists(
                connection,
                account_id,
                int(active_key_id),
            ):
                active_key_id = int(key_id)
            connection.execute(
                "UPDATE accounts SET key_id = ?, updated_at = ? WHERE id = ?",
                (active_key_id, now, int(account_id)),
            )
            self._audit(
                connection,
                "key_already_bound" if already_bound else "key_bound",
                account_id=int(account_id),
                key_id=int(key_id),
                detail=f"active_key_id={active_key_id}",
            )
            return self._account_with_bindings(
                connection,
                self._require_account(connection, account_id),
            )

    def unbind_key(self, account_id: int, key_id: int | None = None) -> dict[str, Any]:
        with self._connect() as connection:
            account_row = self._require_account(connection, account_id)
            if key_id is None:
                connection.execute(
                    "DELETE FROM account_key_bindings WHERE account_id = ?",
                    (int(account_id),),
                )
                connection.execute(
                    "UPDATE accounts SET key_id = NULL, updated_at = ? WHERE id = ?",
                    (iso_time(), int(account_id)),
                )
                self._audit(
                    connection,
                    "all_keys_unbound",
                    account_id=int(account_id),
                )
                return self._account_with_bindings(
                    connection,
                    self._require_account(connection, account_id),
                )

            if not self._binding_exists(connection, account_id, key_id):
                raise StoreError("key_not_assigned", "该密钥未绑定到此账号", 404)
            connection.execute(
                "DELETE FROM account_key_bindings WHERE account_id = ? AND key_id = ?",
                (int(account_id), int(key_id)),
            )
            active_key_id = account_row["key_id"]
            if active_key_id is not None and int(active_key_id) == int(key_id):
                remaining = self._bound_key_rows(connection, account_id)
                active_key_id = next(
                    (int(row["id"]) for row in remaining if bool(row["active"])),
                    None,
                )
            connection.execute(
                "UPDATE accounts SET key_id = ?, updated_at = ? WHERE id = ?",
                (active_key_id, iso_time(), int(account_id)),
            )
            self._audit(
                connection,
                "key_unbound",
                account_id=int(account_id),
                key_id=int(key_id),
                detail=f"active_key_id={active_key_id}",
            )
            return self._account_with_bindings(
                connection,
                self._require_account(connection, account_id),
            )

    def select_key(self, account_id: int, key_id: int) -> dict[str, Any]:
        with self._connect() as connection:
            account_row = self._require_account(connection, account_id)
            if not bool(account_row["active"]):
                raise StoreError("account_disabled", "测试账号已停用", 403)
            if not self._binding_exists(connection, account_id, key_id):
                raise StoreError("key_not_assigned", "该密钥未绑定到此账号", 403)
            key_row = self._require_key(connection, key_id)
            if not bool(key_row["active"]):
                raise StoreError("key_disabled", "该密钥已停用，不能切换", 403)
            connection.execute(
                "UPDATE accounts SET key_id = ?, updated_at = ? WHERE id = ?",
                (int(key_id), iso_time(), int(account_id)),
            )
            self._audit(
                connection,
                "key_selected",
                account_id=int(account_id),
                key_id=int(key_id),
            )
            return self._account_with_bindings(
                connection,
                self._require_account(connection, account_id),
            )

    def authenticate(self, username: str, password: str) -> dict[str, Any] | None:
        normalized_username = (username or "").strip()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM accounts WHERE username = ? COLLATE NOCASE",
                (normalized_username,),
            ).fetchone()
            if row is None:
                verify_password(password or "", self._dummy_password_hash)
                return None
            if not verify_password(password or "", str(row["password_hash"])):
                return None
            return self._account_from_row(row)

    def create_session(
        self,
        account_id: int,
        *,
        client_label: str = "",
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        token = secrets.token_urlsafe(32)
        ttl = max(300, int(ttl_seconds or self.session_ttl_seconds))
        now = utc_now()
        expires = now + timedelta(seconds=ttl)
        with self._connect() as connection:
            account = self._require_account(connection, account_id)
            if not bool(account["active"]):
                raise StoreError("account_disabled", "测试账号已停用", 403)
            connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (iso_time(now),))
            connection.execute(
                """
                INSERT INTO sessions(
                    token_hash, account_id, created_at, expires_at, last_used_at, client_label
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    _token_hash(token),
                    int(account_id),
                    iso_time(now),
                    iso_time(expires),
                    iso_time(now),
                    (client_label or "")[:80],
                ),
            )
            self._audit(connection, "login_succeeded", account_id=int(account_id))
            return {
                "access_token": token,
                "token_type": "Bearer",
                "created_at": iso_time(now),
                "expires_at": iso_time(expires),
                "account": self._account_from_row(account),
            }

    def revoke_session(self, token: str) -> bool:
        if not token:
            return False
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM sessions WHERE token_hash = ?",
                (_token_hash(token),),
            )
            return cursor.rowcount > 0

    def _resolve_session(
        self,
        connection: sqlite3.Connection,
        token: str,
    ) -> tuple[sqlite3.Row, sqlite3.Row | None] | None:
        if not token:
            return None
        row = connection.execute(
            """
            SELECT
                s.token_hash, s.expires_at, s.last_used_at,
                a.id AS account_id, a.username, a.display_name,
                a.active AS account_active, a.key_id, a.created_at, a.updated_at,
                k.id AS provider_key_id, k.label AS key_label,
                k.provider, k.model, k.workspace_id, k.realtime_ws_url,
                k.key_ciphertext, k.key_nonce, k.key_mask, k.version,
                k.active AS key_active, k.created_at AS key_created_at,
                k.updated_at AS key_updated_at, k.rotated_at
            FROM sessions s
            JOIN accounts a ON a.id = s.account_id
            LEFT JOIN api_keys k ON k.id = a.key_id
            WHERE s.token_hash = ?
            """,
            (_token_hash(token),),
        ).fetchone()
        if row is None:
            return None
        if parse_time(str(row["expires_at"])) <= utc_now():
            connection.execute(
                "DELETE FROM sessions WHERE token_hash = ?",
                (str(row["token_hash"]),),
            )
            return None
        if not bool(row["account_active"]):
            connection.execute(
                "DELETE FROM sessions WHERE token_hash = ?",
                (str(row["token_hash"]),),
            )
            return None
        connection.execute(
            "UPDATE sessions SET last_used_at = ? WHERE token_hash = ?",
            (iso_time(), str(row["token_hash"])),
        )
        key_row = (
            connection.execute(
                "SELECT * FROM api_keys WHERE id = ?",
                (int(row["provider_key_id"]),),
            ).fetchone()
            if row["provider_key_id"] is not None
            else None
        )
        return row, key_row

    def _session_profile(
        self,
        connection: sqlite3.Connection,
        session_row: sqlite3.Row,
        key_row: sqlite3.Row | None,
    ) -> dict[str, Any]:
        active_key_id = int(key_row["id"]) if key_row is not None else None
        key_bound = key_row is not None
        key_enabled = bool(key_bound and bool(key_row["active"]))
        credential = {
            "assigned": key_enabled,
            "bound": key_bound,
            "enabled": key_enabled,
            "status": (
                "active"
                if key_enabled
                else "disabled"
                if key_bound
                else "unassigned"
            ),
            "key_id": active_key_id,
            "label": str(key_row["label"]) if key_row is not None else "",
            "key_mask": str(key_row["key_mask"]) if key_row is not None else "",
            "provider": str(key_row["provider"]) if key_row is not None else "",
            "model": str(key_row["model"]) if key_row is not None else "",
            "workspace_configured": bool(
                key_row is not None and str(key_row["workspace_id"] or "").strip()
            ),
            "realtime_url_configured": bool(
                key_row is not None and str(key_row["realtime_ws_url"] or "").strip()
            ),
            "version": int(key_row["version"]) if key_row is not None else 0,
            "credential_version": (
                f"{int(key_row['id'])}:{int(key_row['version'])}" if key_row is not None else ""
            ),
        }
        keys = self._bound_keys_payload(
            connection,
            int(session_row["account_id"]),
            active_key_id,
        )
        return {
            "account": {
                "id": int(session_row["account_id"]),
                "username": str(session_row["username"]),
                "display_name": str(session_row["display_name"]),
            },
            "credential": credential,
            "keys": keys,
            "session_expires_at": str(session_row["expires_at"]),
        }

    def get_session_profile(self, token: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            resolved = self._resolve_session(connection, token)
            if resolved is None:
                return None
            session_row, key_row = resolved
            return self._session_profile(connection, session_row, key_row)

    def issue_credential(self, token: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            resolved = self._resolve_session(connection, token)
            if resolved is None:
                return None
            session_row, key_row = resolved
            if key_row is None:
                raise StoreError("no_assigned_key", "测试账号尚未分配翻译密钥", 409)
            if not bool(key_row["active"]):
                raise StoreError("key_disabled", "测试账号绑定的翻译密钥已停用", 403)
            try:
                plaintext = self._aead.decrypt(
                    bytes(key_row["key_nonce"]),
                    bytes(key_row["key_ciphertext"]),
                    KEY_AAD,
                ).decode("utf-8")
            except Exception as error:
                raise StoreError("credential_decryption_failed", "密钥解密失败", 500) from error
            provider = normalize_provider(str(key_row["provider"]))
            try:
                bundle = json.loads(plaintext)
            except json.JSONDecodeError:
                bundle = {"api_key": plaintext} if provider == DEFAULT_PROVIDER else {}
            if not isinstance(bundle, dict):
                bundle = {"api_key": plaintext} if provider == DEFAULT_PROVIDER else {}
            try:
                if provider == AIDGE_PROVIDER:
                    identity_fields = {
                        "access_key_id": validate_access_key_id(
                            str(bundle.get("access_key_id") or "")
                        ),
                        "access_key_secret": validate_access_key_secret(
                            str(bundle.get("access_key_secret") or "")
                        ),
                    }
                else:
                    identity_fields = {
                        "api_key": validate_api_key(
                            str(bundle.get("api_key") or "")
                        )
                    }
            except ValueError as error:
                raise StoreError(
                    "credential_decryption_failed",
                    "密钥内容无效，请管理员重新录入",
                    500,
                ) from error
            self._audit(
                connection,
                "credential_issued",
                account_id=int(session_row["account_id"]),
                key_id=int(key_row["id"]),
                detail=f"version={int(key_row['version'])}",
            )
            return {
                **identity_fields,
                "key_id": int(key_row["id"]),
                "label": str(key_row["label"]),
                "provider": provider,
                "model": str(key_row["model"]),
                "workspace_id": str(key_row["workspace_id"]),
                "realtime_ws_url": str(key_row["realtime_ws_url"]),
                "key_mask": str(key_row["key_mask"]),
                "version": int(key_row["version"]),
                "credential_version": f"{int(key_row['id'])}:{int(key_row['version'])}",
                "issued_at": iso_time(),
            }

    def overview(self) -> dict[str, Any]:
        with self._connect() as connection:
            account_rows = connection.execute(
                "SELECT * FROM accounts ORDER BY id ASC"
            ).fetchall()
            key_rows = connection.execute("SELECT * FROM api_keys ORDER BY id ASC").fetchall()
            binding_rows = connection.execute(
                """
                SELECT account_id, key_id
                FROM account_key_bindings
                ORDER BY account_id ASC, key_id ASC
                """
            ).fetchall()
            audit_rows = connection.execute(
                """
                SELECT id, event, account_id, key_id, detail, created_at
                FROM audit_events ORDER BY id DESC LIMIT 30
                """
            ).fetchall()
            accounts = [
                self._account_with_bindings(connection, row)
                for row in account_rows
            ]
            keys = [self._key_from_row(row) or {} for row in key_rows]
            bindings: dict[int, list[int]] = {}
            for row in binding_rows:
                bindings.setdefault(int(row["key_id"]), []).append(
                    int(row["account_id"])
                )
            for key in keys:
                key["bound_account_ids"] = bindings.get(int(key["id"]), [])
            return {
                "accounts": accounts,
                "keys": keys,
                "audit": [dict(row) for row in audit_rows],
            }


def key_metadata_from_store(
    store: AccountStore,
    callback: Callable[[dict[str, Any]], None] | None = None,
) -> None:
    """Reserved hook for deployment checks; deliberately exposes no key material."""

    if callback is not None:
        callback(store.overview())
