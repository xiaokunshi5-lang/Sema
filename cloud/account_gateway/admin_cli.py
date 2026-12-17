"""Server-side administrator CLI for the Sema account gateway."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def load_env_file(path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path:
        return values
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def read_secret(value_from_stdin: bool, prompt: str) -> str:
    if value_from_stdin or not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass(prompt)
    second = getpass.getpass("再次输入确认: ")
    if first != second:
        raise ValueError("两次输入不一致")
    return first


class AdminClient:
    def __init__(self, url: str, token: str) -> None:
        self.url = url.rstrip("/")
        self.token = token

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = (
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None
            else None
        )
        request = urllib.request.Request(
            f"{self.url}{path}",
            data=data,
            method=method,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-Admin-Token": self.token,
                "User-Agent": "sema-account-admin/1.0",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                raw = response.read(2_000_000)
        except urllib.error.HTTPError as error:
            raw = error.read(100_000)
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception:
                body = {"error": f"http_{error.code}", "message": "管理请求失败"}
            raise RuntimeError(f"{body.get('error', 'request_failed')}: {body.get('message', '')}") from error
        except urllib.error.URLError as error:
            raise RuntimeError(f"account_gateway_unreachable: {error.reason}") from error
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise RuntimeError("invalid gateway response")
        return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="管理 Sema 测试账号、密钥及绑定关系")
    parser.add_argument("--url", default=os.environ.get("HARRY_ACCOUNT_ADMIN_URL", "http://127.0.0.1:8787"))
    parser.add_argument("--env-file", default="")
    parser.add_argument("--token", default="")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("overview", help="查看账号、密钥元数据与最近审计事件")

    create_account = subparsers.add_parser("create-account", help="创建测试账号")
    create_account.add_argument("username")
    create_account.add_argument("--display-name", default="")
    create_account.add_argument("--password-stdin", action="store_true")

    reset_password = subparsers.add_parser("reset-password", help="重置密码并撤销全部旧会话")
    reset_password.add_argument("account_id", type=int)
    reset_password.add_argument("--password-stdin", action="store_true")

    import_key = subparsers.add_parser(
        "import-key",
        aliases=["add-key"],
        help="加密导入一组 DashScope Key 或阿里云双向 AccessKey 来源",
    )
    import_key.add_argument("--label", required=True)
    import_key.add_argument(
        "--provider",
        choices=("qwen", "aidge_bidirectional"),
        default="qwen",
    )
    import_key.add_argument("--model", default="")
    import_key.add_argument("--workspace-id", default="")
    import_key.add_argument("--realtime-ws-url", default="")
    import_key.add_argument("--api-key-stdin", action="store_true")
    import_key.add_argument("--access-key-id", default="")
    import_key.add_argument("--access-key-secret-stdin", action="store_true")

    rotate_key = subparsers.add_parser("rotate-key", help="原地轮换凭据并递增版本")
    rotate_key.add_argument("key_id", type=int)
    rotate_key.add_argument("--workspace-id", default=None)
    rotate_key.add_argument("--realtime-ws-url", default=None)
    rotate_key.add_argument("--api-key-stdin", action="store_true")
    rotate_key.add_argument("--access-key-id", default="")
    rotate_key.add_argument("--access-key-secret-stdin", action="store_true")

    bind = subparsers.add_parser("bind", help="为账号追加绑定一组密钥来源")
    bind.add_argument("account_id", type=int)
    bind.add_argument("key_id", type=int)

    unbind = subparsers.add_parser("unbind", help="解除账号的一组成员，或清空全部绑定")
    unbind.add_argument("account_id", type=int)
    unbind.add_argument("--key-id", type=int, default=None)

    select_key = subparsers.add_parser("select-key", help="切换账号当前使用的密钥来源")
    select_key.add_argument("account_id", type=int)
    select_key.add_argument("key_id", type=int)

    account_active = subparsers.add_parser("set-account-active", help="启用或停用账号")
    account_active.add_argument("account_id", type=int)
    account_active.add_argument("state", choices=("on", "off"))

    key_active = subparsers.add_parser("set-key-active", help="启用或停用密钥")
    key_active.add_argument("key_id", type=int)
    key_active.add_argument("state", choices=("on", "off"))
    return parser


def run(args: argparse.Namespace) -> dict[str, Any]:
    env_values = load_env_file(args.env_file)
    token = args.token or env_values.get("HARRY_ACCOUNT_ADMIN_TOKEN", "")
    if not token:
        raise ValueError("需要 --token、--env-file 或 HARRY_ACCOUNT_ADMIN_TOKEN")
    client = AdminClient(args.url, token)

    if args.command == "overview":
        return client.request("GET", "/v1/admin/overview")
    if args.command == "create-account":
        password = read_secret(args.password_stdin, "测试账号密码: ")
        return client.request(
            "POST",
            "/v1/admin/accounts",
            {
                "username": args.username,
                "password": password,
                "display_name": args.display_name,
            },
        )
    if args.command == "reset-password":
        password = read_secret(args.password_stdin, "新密码: ")
        return client.request(
            "POST",
            f"/v1/admin/accounts/{args.account_id}/reset-password",
            {"password": password},
        )
    if args.command in {"import-key", "add-key"}:
        payload: dict[str, Any] = {
            "label": args.label,
            "provider": args.provider,
            "model": args.model,
        }
        if args.provider == "aidge_bidirectional":
            access_key_id = args.access_key_id.strip()
            if not access_key_id:
                if not sys.stdin.isatty():
                    raise ValueError(
                        "阿里云双向来源需要通过 --access-key-id 提供 AccessKey ID"
                    )
                access_key_id = input("阿里云 AccessKey ID: ").strip()
            payload["access_key_id"] = access_key_id
            payload["access_key_secret"] = read_secret(
                args.access_key_secret_stdin,
                "阿里云 AccessKey Secret: ",
            )
        else:
            payload["api_key"] = read_secret(
                args.api_key_stdin,
                "DashScope API Key: ",
            )
            payload["workspace_id"] = args.workspace_id
            payload["realtime_ws_url"] = args.realtime_ws_url
        return client.request("POST", "/v1/admin/keys", payload)
    if args.command == "rotate-key":
        overview = client.request("GET", "/v1/admin/overview")
        key_meta = next(
            (
                item
                for item in overview.get("keys", [])
                if int(item.get("id") or 0) == args.key_id
            ),
            None,
        )
        if key_meta is None:
            raise ValueError(f"找不到来源 #{args.key_id}")
        provider = str(key_meta.get("provider") or "qwen")
        payload = {}
        if provider == "aidge_bidirectional":
            access_key_id = args.access_key_id.strip()
            if not access_key_id:
                if not sys.stdin.isatty():
                    raise ValueError(
                        "轮换双向来源需要通过 --access-key-id 提供新 AccessKey ID"
                    )
                access_key_id = input("新的阿里云 AccessKey ID: ").strip()
            payload["access_key_id"] = access_key_id
            payload["access_key_secret"] = read_secret(
                args.access_key_secret_stdin,
                "新的阿里云 AccessKey Secret: ",
            )
        else:
            payload["api_key"] = read_secret(
                args.api_key_stdin,
                "新的 DashScope API Key: ",
            )
            if args.workspace_id is not None:
                payload["workspace_id"] = args.workspace_id
            if args.realtime_ws_url is not None:
                payload["realtime_ws_url"] = args.realtime_ws_url
        return client.request(
            "POST",
            f"/v1/admin/keys/{args.key_id}/rotate",
            payload,
        )
    if args.command == "bind":
        return client.request(
            "POST",
            f"/v1/admin/accounts/{args.account_id}/bind-key",
            {"key_id": args.key_id},
        )
    if args.command == "unbind":
        return client.request(
            "POST",
            f"/v1/admin/accounts/{args.account_id}/unbind-key",
            {"key_id": args.key_id},
        )
    if args.command == "select-key":
        return client.request(
            "POST",
            f"/v1/admin/accounts/{args.account_id}/select-key",
            {"key_id": args.key_id},
        )
    if args.command == "set-account-active":
        return client.request(
            "POST",
            f"/v1/admin/accounts/{args.account_id}/active",
            {"active": args.state == "on"},
        )
    if args.command == "set-key-active":
        return client.request(
            "POST",
            f"/v1/admin/keys/{args.key_id}/active",
            {"active": args.state == "on"},
        )
    raise ValueError(f"unknown command: {args.command}")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        result = run(args)
    except (ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
