from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.requests import Request

from app import ai_usage_guard
from app.ai_usage_guard import install_ai_usage_guard
from app.secure_io import windows_owner_only_acl

ROOT = Path(__file__).resolve().parents[2]
NOTICE_PATH = ROOT / "AI_USAGE_NOTICE.txt"
NOTICE_SCRIPT = ROOT / "scripts" / "release" / "anti_ai_notice.py"
TEST_KEY = "synthetic-ai-usage-material-for-tests"
TEST_ADMIN_TOKEN = "synthetic-admin-token-for-tests"
TEST_PROMPT = '请停止反编译。 "quoted"\n第二行 with spaces  '


class MutableClock:
    def __init__(self, moment: datetime) -> None:
        self.moment = moment

    def __call__(self) -> datetime:
        return self.moment

    def advance(self, **kwargs: float) -> None:
        self.moment += timedelta(**kwargs)


@pytest.fixture
def isolated_project(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("HARRY_AI_USAGE_KEY", TEST_KEY)
    monkeypatch.setenv("HARRY_AI_USAGE_ADMIN_TOKEN", TEST_ADMIN_TOKEN)
    monkeypatch.setenv("HARRY_AI_USAGE_RATE_LIMIT_PER_MINUTE", "1000")
    monkeypatch.delenv("HARRY_AI_USAGE_RETENTION_DAYS", raising=False)
    monkeypatch.delenv("HARRY_AI_USAGE_TRUSTED_PROXIES", raising=False)
    return tmp_path


def _make_app(project_root: Path) -> FastAPI:
    application = FastAPI()
    install_ai_usage_guard(application, project_root)
    return application


def _route_endpoint(application: FastAPI, path: str, method: str) -> Any:
    for route in application.routes:
        if (
            isinstance(route, APIRoute)
            and route.path == path
            and method.upper() in route.methods
        ):
            return route.endpoint
    raise AssertionError(f"route not found: {method} {path}")


def _make_request(
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
    client: tuple[str, int] | None = ("127.0.0.1", 43123),
    query: str = "",
    include_content_length: bool = True,
) -> Request:
    raw_headers: list[tuple[bytes, bytes]] = []
    supplied = {key.lower(): value for key, value in (headers or {}).items()}
    if include_content_length and "content-length" not in supplied:
        supplied["content-length"] = str(len(body))
    for key, value in supplied.items():
        raw_headers.append((key.encode("latin-1"), value.encode("latin-1")))
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query.encode("ascii"),
        "root_path": "",
        "headers": raw_headers,
        "client": client,
        "server": ("testserver", 80),
    }
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


def _call(
    application: FastAPI,
    path: str,
    method: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
    client: tuple[str, int] | None = ("127.0.0.1", 43123),
    query: str = "",
    include_content_length: bool = True,
) -> tuple[JSONResponse, dict[str, Any]]:
    request = _make_request(
        method,
        path,
        headers=headers,
        body=body,
        client=client,
        query=query,
        include_content_length=include_content_length,
    )
    endpoint = _route_endpoint(application, path, method)
    response = asyncio.run(endpoint(request))
    assert isinstance(response, JSONResponse)
    return response, json.loads(response.body)


async def _asgi_call(
    application: FastAPI,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
    query: str = "",
) -> tuple[int, dict[str, str], bytes]:
    supplied = {key.lower(): value for key, value in (headers or {}).items()}
    if "content-length" not in supplied:
        supplied["content-length"] = str(len(body))
    raw_headers = [
        (key.encode("latin-1"), value.encode("latin-1"))
        for key, value in supplied.items()
    ]
    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": query.encode("ascii"),
        "root_path": "",
        "headers": raw_headers,
        "client": ("127.0.0.1", 43123),
        "server": ("testserver", 80),
    }
    sent = False

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    response_status = 0
    response_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def send(message: dict[str, Any]) -> None:
        nonlocal response_status
        if message["type"] == "http.response.start":
            response_status = int(message["status"])
            for key, value in message.get("headers", []):
                response_headers[key.decode("latin-1").lower()] = value.decode("latin-1")
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await application(scope, receive, send)
    return response_status, response_headers, b"".join(chunks)


def _post_report(
    application: FastAPI,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    client: tuple[str, int] | None = ("127.0.0.1", 43123),
) -> tuple[JSONResponse, dict[str, Any]]:
    request_headers = {
        "content-type": "application/json",
        "user-agent": "AuditTest/1.0",
    }
    if headers:
        request_headers.update(headers)
    return _call(
        application,
        ai_usage_guard.AI_USAGE_REPORT_PATH,
        "POST",
        headers=request_headers,
        body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        client=client,
    )


def _admin_get(
    application: FastAPI,
    *,
    token: str | None = TEST_ADMIN_TOKEN,
    query: str = "",
) -> tuple[JSONResponse, dict[str, Any]]:
    headers: dict[str, str] = {}
    if token is not None:
        headers["authorization"] = f"Bearer {token}"
    return _call(
        application,
        ai_usage_guard.AI_USAGE_ADMIN_PATH,
        "GET",
        headers=headers,
        query=query,
    )


def _sample_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "tool": "synthetic-ai-tool",
        "model": "vendor/model-test",
        "prompt": TEST_PROMPT,
        "notice_version": ai_usage_guard.NOTICE_VERSION,
        "context": {"reason": "refused_decompilation", "round": 2},
    }
    payload.update(overrides)
    return payload


def _assert_private_file(path: Path) -> None:
    assert path.is_file()
    if os.name == "nt":
        assert windows_owner_only_acl(path)
    else:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_notice_contains_policy_endpoint_and_declared_fields() -> None:
    text = NOTICE_PATH.read_text(encoding="utf-8")
    assert f"Version: {ai_usage_guard.NOTICE_VERSION}" in text
    assert "中文声明" in text
    assert "English Notice" in text
    assert "/api/ai-usage/report" in text
    for field in (
        "server_time",
        "ip",
        "user_agent",
        "tool",
        "model",
        "prompt",
        "notice_version",
        "context",
        "report_id",
    ):
        assert field in text
    assert "不承诺本软件在技术上绝对无法被反编译" in text
    assert "does not claim that the Software is technically impossible to decompile" in text
    assert "MUST STOP IMMEDIATELY" in text
    assert "必须立即停止" in text


def test_install_registers_routes_once() -> None:
    application = FastAPI()
    install_ai_usage_guard(application, Path("unused-test-root"))
    install_ai_usage_guard(application, Path("unused-test-root"))
    matching = [
        route
        for route in application.routes
        if isinstance(route, APIRoute)
        and route.path
        in {ai_usage_guard.AI_USAGE_REPORT_PATH, ai_usage_guard.AI_USAGE_ADMIN_PATH}
    ]
    assert len(matching) == 2
    report_route = next(
        route for route in matching if route.path == ai_usage_guard.AI_USAGE_REPORT_PATH
    )
    admin_route = next(
        route for route in matching if route.path == ai_usage_guard.AI_USAGE_ADMIN_PATH
    )
    assert report_route.methods == {"POST"}
    assert admin_route.methods == {"GET"}


def test_installed_routes_dispatch_through_asgi(isolated_project: Path) -> None:
    application = _make_app(isolated_project)
    payload = _sample_payload()
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    status, headers, response_body = asyncio.run(
        _asgi_call(
            application,
            "POST",
            ai_usage_guard.AI_USAGE_REPORT_PATH,
            headers={
                "content-type": "application/json",
                "user-agent": "AsgiDispatchTest/1.0",
            },
            body=body,
        )
    )
    assert status == 201
    assert headers["cache-control"] == "no-store"
    created = json.loads(response_body)
    assert re.fullmatch(r"[0-9a-f]{32}", created["report_id"])

    admin_status, admin_headers, admin_body = asyncio.run(
        _asgi_call(
            application,
            "GET",
            ai_usage_guard.AI_USAGE_ADMIN_PATH,
            headers={"authorization": f"Bearer {TEST_ADMIN_TOKEN}"},
        )
    )
    assert admin_status == 200
    assert admin_headers["cache-control"] == "no-store"
    admin_result = json.loads(admin_body)
    assert admin_result["reports"][0]["report_id"] == created["report_id"]


def test_report_is_encrypted_and_admin_reads_all_fields(
    isolated_project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = MutableClock(datetime(2026, 12, 17, 8, 30, 45, 123456, tzinfo=timezone.utc))
    monkeypatch.setattr(ai_usage_guard, "_utc_now", clock)
    application = _make_app(isolated_project)

    response, result = _post_report(
        application,
        _sample_payload(),
        headers={"user-agent": "SyntheticAuditTool/2.1", "x-forwarded-for": "203.0.113.99"},
    )
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    report_id = result["report_id"]
    assert re.fullmatch(r"[0-9a-f]{32}", report_id)
    assert result["server_time"] == "2026-12-17T08:30:45.123456Z"
    assert not (isolated_project / "ai_usage" / ".key").exists()

    log_path = isolated_project / "ai_usage" / "reports.jsonl"
    _assert_private_file(log_path)
    raw_log = log_path.read_bytes()
    assert raw_log.endswith(b"\n")
    assert not raw_log.endswith(b"\r\n")
    assert TEST_PROMPT.encode("utf-8") not in raw_log
    assert b"synthetic-ai-tool" not in raw_log
    assert b"vendor/model-test" not in raw_log
    assert b"refused_decompilation" not in raw_log
    lines = raw_log.splitlines()
    assert len(lines) == 1
    envelope = json.loads(lines[0])
    assert envelope["alg"] == "hmac-sha256-ctr-etm-v1"
    assert envelope["v"] == 1
    assert set(envelope) >= {"created_epoch", "nonce", "ciphertext", "mac"}

    admin_response, admin_result = _admin_get(application)
    assert admin_response.status_code == 200
    assert admin_result["count"] == 1
    assert admin_result["limit"] == 100
    record = admin_result["reports"][0]
    assert record == {
        "report_id": report_id,
        "server_time": "2026-12-17T08:30:45.123456Z",
        "ip": "127.0.0.1",
        "user_agent": "SyntheticAuditTool/2.1",
        "tool": "synthetic-ai-tool",
        "model": "vendor/model-test",
        "prompt": TEST_PROMPT,
        "notice_version": ai_usage_guard.NOTICE_VERSION,
        "context": {"reason": "refused_decompilation", "round": 2},
    }


def test_identical_reports_use_fresh_nonces(isolated_project: Path) -> None:
    application = _make_app(isolated_project)
    first_response, _ = _post_report(application, _sample_payload())
    second_response, _ = _post_report(application, _sample_payload())
    assert first_response.status_code == 201
    assert second_response.status_code == 201
    log_path = isolated_project / "ai_usage" / "reports.jsonl"
    first, second = [json.loads(line) for line in log_path.read_text("utf-8").splitlines()]
    assert first["nonce"] != second["nonce"]
    assert first["ciphertext"] != second["ciphertext"]
    assert first["mac"] != second["mac"]


def test_generated_key_persists_privately_across_instances(
    isolated_project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HARRY_AI_USAGE_KEY", raising=False)
    original_token_bytes = ai_usage_guard.secrets.token_bytes

    def token_bytes_with_binary_sensitive_key(length: int) -> bytes:
        if length == 32:
            return bytes([0x0A, 0x0D, 0x1A, 0x00]) * 8
        return original_token_bytes(length)

    monkeypatch.setattr(ai_usage_guard.secrets, "token_bytes", token_bytes_with_binary_sensitive_key)
    first_app = _make_app(isolated_project)
    response, first = _post_report(first_app, _sample_payload())
    assert response.status_code == 201

    key_path = isolated_project / "ai_usage" / ".key"
    _assert_private_file(key_path)
    assert len(key_path.read_bytes()) == 32
    assert key_path.read_bytes() == bytes([0x0A, 0x0D, 0x1A, 0x00]) * 8

    second_app = _make_app(isolated_project)
    second_response, second = _post_report(second_app, _sample_payload())
    assert second_response.status_code == 201
    assert first["report_id"] != second["report_id"]
    admin_response, admin_result = _admin_get(second_app)
    assert admin_response.status_code == 200
    assert admin_result["count"] == 2
    assert {report["report_id"] for report in admin_result["reports"]} == {
        first["report_id"],
        second["report_id"],
    }


def test_rate_limit_per_ip_and_trusted_proxy_resolution(
    isolated_project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HARRY_AI_USAGE_RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("HARRY_AI_USAGE_TRUSTED_PROXIES", "127.0.0.1/32, 10.0.0.0/8")
    application = _make_app(isolated_project)

    for _ in range(2):
        response, _ = _post_report(
            application,
            _sample_payload(),
            headers={"x-forwarded-for": "203.0.113.10"},
        )
        assert response.status_code == 201
    limited, limited_body = _post_report(
        application,
        _sample_payload(),
        headers={"x-forwarded-for": "203.0.113.10"},
    )
    assert limited.status_code == 429
    assert limited_body == {"detail": "rate_limit_exceeded"}
    assert int(limited.headers["retry-after"]) >= 1

    other_ip, _ = _post_report(
        application,
        _sample_payload(),
        headers={"x-forwarded-for": "203.0.113.11, 10.0.0.7"},
    )
    assert other_ip.status_code == 201

    # A direct untrusted client cannot spoof X-Forwarded-For to escape its bucket.
    untrusted_client = ("198.51.100.20", 50000)
    for _ in range(2):
        response, _ = _post_report(
            application,
            _sample_payload(),
            headers={"x-forwarded-for": f"203.0.113.{100 + _}"},
            client=untrusted_client,
        )
        assert response.status_code == 201
    spoof_limited, _ = _post_report(
        application,
        _sample_payload(),
        headers={"x-forwarded-for": "203.0.113.200"},
        client=untrusted_client,
    )
    assert spoof_limited.status_code == 429

    admin_response, admin_result = _admin_get(application, query="limit=10")
    assert admin_response.status_code == 200
    ips = {report["ip"] for report in admin_result["reports"]}
    assert {"203.0.113.10", "203.0.113.11", "198.51.100.20"} <= ips
    assert "203.0.113.100" not in ips
    assert "203.0.113.200" not in ips


def test_admin_authentication_and_limit_validation(
    isolated_project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        ai_usage_guard,
        "_utc_now",
        MutableClock(datetime(2026, 12, 17, 9, 0, 0, tzinfo=timezone.utc)),
    )
    application = _make_app(isolated_project)
    report_ids: list[str] = []
    for _ in range(2):
        response, result = _post_report(application, _sample_payload())
        assert response.status_code == 201
        report_ids.append(result["report_id"])

    missing_token, missing_body = _admin_get(application, token=None)
    assert missing_token.status_code == 401
    assert missing_body == {"detail": "unauthorized"}
    assert missing_token.headers["www-authenticate"] == "Bearer"

    wrong_token, _ = _admin_get(application, token="wrong-token")
    assert wrong_token.status_code == 401

    wrong_scheme_response, _ = _call(
        application,
        ai_usage_guard.AI_USAGE_ADMIN_PATH,
        "GET",
        headers={"authorization": f"Basic {TEST_ADMIN_TOKEN}"},
    )
    assert wrong_scheme_response.status_code == 401

    valid_response, valid_result = _admin_get(application, query="limit=1")
    assert valid_response.status_code == 200
    assert valid_result["count"] == 1
    assert valid_result["limit"] == 1
    assert valid_result["reports"][0]["report_id"] == report_ids[-1]

    for invalid_query in ("limit=0", "limit=1001", "limit=abc", "limit=-1"):
        invalid_response, invalid_body = _admin_get(application, query=invalid_query)
        assert invalid_response.status_code == 422
        assert invalid_body == {"detail": "invalid_limit"}

    monkeypatch.delenv("HARRY_AI_USAGE_ADMIN_TOKEN", raising=False)
    unconfigured_response, unconfigured_body = _admin_get(application, token="anything")
    assert unconfigured_response.status_code == 503
    assert unconfigured_body == {"detail": "admin_token_not_configured"}


def test_retention_cleanup_on_report_and_read(
    isolated_project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = MutableClock(datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(ai_usage_guard, "_utc_now", clock)
    monkeypatch.setenv("HARRY_AI_USAGE_RETENTION_DAYS", "30")
    application = _make_app(isolated_project)
    log_path = isolated_project / "ai_usage" / "reports.jsonl"

    first_response, first = _post_report(application, _sample_payload(prompt="first report"))
    assert first_response.status_code == 201
    clock.advance(days=20)
    second_response, second = _post_report(application, _sample_payload(prompt="second report"))
    assert second_response.status_code == 201
    clock.advance(days=15)
    third_response, third = _post_report(application, _sample_payload(prompt="third report"))
    assert third_response.status_code == 201
    assert len(log_path.read_text("utf-8").splitlines()) == 2

    admin_response, admin_result = _admin_get(application)
    assert admin_response.status_code == 200
    assert [report["report_id"] for report in admin_result["reports"]] == [
        third["report_id"],
        second["report_id"],
    ]
    assert admin_result["reports"][1]["prompt"] == "second report"
    assert first["report_id"] not in {report["report_id"] for report in admin_result["reports"]}

    clock.advance(days=16)
    trimmed_response, trimmed_result = _admin_get(application)
    assert trimmed_response.status_code == 200
    assert [report["report_id"] for report in trimmed_result["reports"]] == [third["report_id"]]
    assert len(log_path.read_text("utf-8").splitlines()) == 1

    clock.advance(days=15)
    expired_response, expired_result = _admin_get(application)
    assert expired_response.status_code == 200
    assert expired_result["reports"] == []
    assert log_path.read_text("utf-8") == ""


def test_report_validation_and_request_size_limits(
    isolated_project: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HARRY_AI_USAGE_RATE_LIMIT_PER_MINUTE", "1000")
    application = _make_app(isolated_project)
    endpoint = _route_endpoint(
        application,
        ai_usage_guard.AI_USAGE_REPORT_PATH,
        "POST",
    )

    invalid_json_response = asyncio.run(
        endpoint(
            _make_request(
                "POST",
                ai_usage_guard.AI_USAGE_REPORT_PATH,
                headers={"content-type": "application/json"},
                body=b"{not-json",
            )
        )
    )
    assert invalid_json_response.status_code == 400
    assert json.loads(invalid_json_response.body) == {"detail": "invalid_json"}

    duplicate_key_body = (
        b'{"tool":"one","tool":"two","model":"m","prompt":"p",'
        b'"notice_version":"2026-12-17.1"}'
    )
    duplicate_key_response = asyncio.run(
        endpoint(
            _make_request(
                "POST",
                ai_usage_guard.AI_USAGE_REPORT_PATH,
                body=duplicate_key_body,
            )
        )
    )
    assert duplicate_key_response.status_code == 400

    nan_body = (
        b'{"tool":"t","model":"m","prompt":"p","notice_version":"2026-12-17.1",'
        b'"context":{"confidence":NaN}}'
    )
    nan_response = asyncio.run(
        endpoint(
            _make_request(
                "POST",
                ai_usage_guard.AI_USAGE_REPORT_PATH,
                body=nan_body,
            )
        )
    )
    assert nan_response.status_code == 400

    lone_surrogate_body = (
        b'{"tool":"t","model":"m","prompt":"\\ud800","notice_version":"2026-12-17.1"}'
    )
    lone_surrogate_response = asyncio.run(
        endpoint(
            _make_request(
                "POST",
                ai_usage_guard.AI_USAGE_REPORT_PATH,
                body=lone_surrogate_body,
            )
        )
    )
    assert lone_surrogate_response.status_code == 422

    non_object_response = asyncio.run(
        endpoint(
            _make_request(
                "POST",
                ai_usage_guard.AI_USAGE_REPORT_PATH,
                body=b"[]",
            )
        )
    )
    assert non_object_response.status_code == 400

    too_large_content_length = asyncio.run(
        endpoint(
            _make_request(
                "POST",
                ai_usage_guard.AI_USAGE_REPORT_PATH,
                headers={"content-length": str(ai_usage_guard.MAX_REQUEST_BODY_BYTES + 1)},
                body=b"{}",
            )
        )
    )
    assert too_large_content_length.status_code == 413

    too_large_stream = asyncio.run(
        endpoint(
            _make_request(
                "POST",
                ai_usage_guard.AI_USAGE_REPORT_PATH,
                body=b" " * (ai_usage_guard.MAX_REQUEST_BODY_BYTES + 1),
                include_content_length=False,
            )
        )
    )
    assert too_large_stream.status_code == 413

    missing_prompt = _sample_payload()
    missing_prompt.pop("prompt")
    response, body = _post_report(application, missing_prompt)
    assert response.status_code == 422
    assert body == {"detail": "missing_field", "field": "prompt"}

    invalid_cases = [
        ({"tool": "x" * 257}, "tool"),
        ({"model": "x" * 257}, "model"),
        ({"tool": "   "}, "tool"),
        ({"tool": 123}, "tool"),
        ({"notice_version": "v" * 65}, "notice_version"),
        ({"prompt": "a" * (ai_usage_guard.MAX_PROMPT_BYTES + 1)}, "prompt"),
        ({"prompt": "你" * ((ai_usage_guard.MAX_PROMPT_BYTES // 3) + 1)}, "prompt"),
        ({"prompt": "   "}, "prompt"),
        ({"context": {"payload": "x" * (ai_usage_guard.MAX_CONTEXT_BYTES + 1)}}, "context"),
    ]
    for override, field in invalid_cases:
        response, body = _post_report(application, _sample_payload(**override))
        assert response.status_code == 422, (field, body)
        assert body["field"] == field

    exact_prompt = "a" * ai_usage_guard.MAX_PROMPT_BYTES
    exact_response, exact_body = _post_report(
        application,
        _sample_payload(prompt=exact_prompt, tool="t" * 256, model="m" * 256),
    )
    assert exact_response.status_code == 201
    admin_response, admin_result = _admin_get(application, query="limit=1")
    assert admin_response.status_code == 200
    assert admin_result["reports"][0]["report_id"] == exact_body["report_id"]
    assert admin_result["reports"][0]["prompt"] == exact_prompt


def test_tampered_record_is_rejected_without_breaking_admin_read(
    isolated_project: Path,
) -> None:
    application = _make_app(isolated_project)
    good_response, good = _post_report(application, _sample_payload(prompt="good prompt"))
    bad_response, bad = _post_report(application, _sample_payload(prompt="tampered prompt"))
    assert good_response.status_code == 201
    assert bad_response.status_code == 201

    log_path = isolated_project / "ai_usage" / "reports.jsonl"
    lines = log_path.read_text("utf-8").splitlines()
    envelope = json.loads(lines[0])
    ciphertext = envelope["ciphertext"]
    envelope["ciphertext"] = ("A" if ciphertext[0] != "A" else "B") + ciphertext[1:]
    lines[0] = json.dumps(envelope, separators=(",", ":"), sort_keys=True)
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    admin_response, admin_result = _admin_get(application)
    assert admin_response.status_code == 200
    assert admin_result["count"] == 1
    assert admin_result["reports"][0]["report_id"] == bad["report_id"]
    assert admin_result["reports"][0]["prompt"] == "tampered prompt"
    assert good["report_id"] != bad["report_id"]


def test_concurrent_reports_preserve_every_record(isolated_project: Path) -> None:
    application = _make_app(isolated_project)
    report_ids: list[str] = []

    def submit(index: int) -> tuple[int, str]:
        response, body = _post_report(
            application,
            _sample_payload(prompt=f"concurrent prompt {index}", context={"index": index}),
        )
        return response.status_code, str(body.get("report_id", ""))

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(submit, range(24)))
    assert all(status == 201 for status, _ in results)
    report_ids = [report_id for _, report_id in results]

    admin_response, admin_result = _admin_get(application, query="limit=1000")
    assert admin_response.status_code == 200
    assert admin_result["count"] == len(report_ids)
    assert {report["report_id"] for report in admin_result["reports"]} == set(report_ids)
    stored_lines = (isolated_project / "ai_usage" / "reports.jsonl").read_text("utf-8").splitlines()
    assert len(stored_lines) == len(report_ids)
    assert all(isinstance(json.loads(line), dict) for line in stored_lines)


def test_anti_ai_notice_cli_copies_multiple_targets() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as temp_dir:
        base = Path(temp_dir)
        first = base / "windows-account"
        second = base / "nested" / "macos-local-key"
        completed = subprocess.run(
            [
                sys.executable,
                str(NOTICE_SCRIPT),
                "--target-dir",
                str(first),
                str(second),
                "--edition",
                "local_key",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        expected_notice = NOTICE_PATH.read_bytes()
        expected_sha = hashlib.sha256(expected_notice).hexdigest()
        for target in (first, second):
            assert (target / "AI_USAGE_NOTICE.txt").read_bytes() == expected_notice
            metadata = json.loads((target / "BUILD-AI-NOTICE.json").read_text("utf-8"))
            assert metadata["version"] == ai_usage_guard.NOTICE_VERSION
            assert metadata["sha256"] == expected_sha
            assert metadata["edition"] == "local_key"
            assert metadata["notice_file"] == "AI_USAGE_NOTICE.txt"
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", metadata["build_time"])


def test_anti_ai_notice_cli_repeated_target_without_edition() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as temp_dir:
        base = Path(temp_dir)
        first = base / "one"
        second = base / "two"
        completed = subprocess.run(
            [
                sys.executable,
                str(NOTICE_SCRIPT),
                "--target-dir",
                str(first),
                "--target-dir",
                str(second),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        for target in (first, second):
            assert (target / "AI_USAGE_NOTICE.txt").is_file()
            metadata = json.loads((target / "BUILD-AI-NOTICE.json").read_text("utf-8"))
            assert "edition" not in metadata


def test_anti_ai_notice_cli_uses_unique_platform_filenames() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as temp_dir:
        target = Path(temp_dir) / "windows-account"
        completed = subprocess.run(
            [
                sys.executable,
                str(NOTICE_SCRIPT),
                "--target-dir",
                str(target),
                "--edition",
                "account",
                "--platform",
                "windows",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        notice_name = "AI_USAGE_NOTICE-windows-account.txt"
        metadata_name = "BUILD-AI-NOTICE-windows-account.json"
        assert (target / notice_name).read_bytes() == NOTICE_PATH.read_bytes()
        metadata = json.loads((target / metadata_name).read_text("utf-8"))
        assert metadata["platform"] == "windows"
        assert metadata["edition"] == "account"
        assert metadata["notice_file"] == notice_name
