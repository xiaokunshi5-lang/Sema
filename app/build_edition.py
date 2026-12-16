"""Compile-time product edition resolution for HARRY Translate."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

ENV_VAR = "HARRY_BUILD_EDITION"
DEFAULT_BUILD_EDITION = "account"
VALID_BUILD_EDITIONS = ("account", "local_key")
EMBEDDED_METADATA_FILENAME = "build_metadata.json"


class BuildEditionError(ValueError):
    """Raised when a build or process would silently mix product editions."""


def normalize_build_edition(
    value: Any,
    *,
    source: str = ENV_VAR,
    allow_default: bool = False,
) -> str:
    raw = "" if value is None else str(value).strip()
    if not raw:
        if allow_default:
            return DEFAULT_BUILD_EDITION
        raise BuildEditionError(
            f"{source} is required and must be one of: {', '.join(VALID_BUILD_EDITIONS)}"
        )
    if raw not in VALID_BUILD_EDITIONS:
        raise BuildEditionError(
            f"{source} must be one of: {', '.join(VALID_BUILD_EDITIONS)} (received {raw!r})"
        )
    return raw


def _embedded_build_edition() -> str | None:
    if not getattr(sys, "frozen", False):
        return None
    bundle_root = getattr(sys, "_MEIPASS", "")
    if not bundle_root:
        raise BuildEditionError("frozen build is missing its embedded metadata directory")
    metadata_path = Path(bundle_root) / EMBEDDED_METADATA_FILENAME
    if not metadata_path.is_file():
        raise BuildEditionError(
            f"frozen build is missing embedded {EMBEDDED_METADATA_FILENAME}"
        )
    try:
        payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise BuildEditionError(
            f"embedded {EMBEDDED_METADATA_FILENAME} is unreadable: {error}"
        ) from error
    if not isinstance(payload, dict):
        raise BuildEditionError(
            f"embedded {EMBEDDED_METADATA_FILENAME} must contain a JSON object"
        )
    return normalize_build_edition(
        payload.get("build_edition"),
        source=f"embedded {EMBEDDED_METADATA_FILENAME}.build_edition",
    )


def resolve_build_edition() -> str:
    """Resolve the edition without allowing a packaged build to be retagged at runtime."""

    raw_environment = os.environ.get(ENV_VAR)
    environment_edition: str | None = None
    if raw_environment is not None and raw_environment.strip():
        environment_edition = normalize_build_edition(raw_environment, source=ENV_VAR)

    embedded_edition = _embedded_build_edition()
    if embedded_edition is not None:
        if environment_edition is not None and environment_edition != embedded_edition:
            raise BuildEditionError(
                f"{ENV_VAR}={environment_edition!r} conflicts with embedded build edition "
                f"{embedded_edition!r}"
            )
        return embedded_edition

    return environment_edition or DEFAULT_BUILD_EDITION
