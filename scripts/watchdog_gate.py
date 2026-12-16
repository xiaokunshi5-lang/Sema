#!/usr/bin/env python3
"""Cross-platform watchdog gate for Windows and POSIX hosts."""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parent.parent
BASELINE_FILES = (
    "manifest.env",
    "test.cmd",
    "core.cmd",
    "smoke.cmd",
    "lint.cmd",
    "bench.cmd",
    "signature.cmd",
    "test.signatures",
    "bench.value",
)
CHEAT_PATTERN = re.compile(
    r"(\.skip\(|@pytest\.mark\.skip|@pytest\.mark\.xfail|@unittest\.skip|"
    r"\.only\(|sys\.exit\(0\)|os\._exit\(0\))"
)
# Exact platform-only eligibility guards. All unconditional or arbitrary skips
# remain blocked, including expressions that mask failures on Windows.
PLATFORM_SKIP_GUARD = re.compile(
    r'^\+[ \t]*@unittest\.skipUnless\(os\.name == "nt"'
    r'( and os\.environ\.get\("SEMA_WASAPI_HARDWARE"\) == "1")?, "[A-Za-z0-9 -]+"\)$'
)
FAILURE_LINE_PATTERN = re.compile(
    r"^(FAILED|ERROR|FAIL|not ok|✕|AssertionError|.*(?:failed|error)[: ])",
    re.IGNORECASE,
)
TIMING_SUFFIX = re.compile(r"\s+\d+(?:\.\d+)?(?:ms|s|sec)\s*$", re.IGNORECASE)
COMMAND_ASSIGNMENT = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*$")
MANIFEST_ASSIGNMENT = re.compile(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*$")


class GateFailure(RuntimeError):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(slots=True)
class GateState:
    contract_path: Path
    baseline_dir: Path
    test_dir: Path
    test_command: str
    lint_command: str
    core_command: str
    smoke_command: str
    bench_command: str
    failure_signature_command: str
    bench_threshold: float
    bench_higher_is_better: int
    perf_critical: int
    base_tag: str
    allow_test_edit: bool
    allow_unverified: bool
    python_bin: str
    baseline_manifest: dict[str, str]
    baseline_signatures: set[str]
    unverified: list[str]


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def strip_optional_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def load_workflow_config(path: Path) -> dict[str, str]:
    values = {
        "TEST_CMD": os.environ.get("TEST_CMD", ""),
        "LINT_CMD": os.environ.get("LINT_CMD", ""),
        "BENCH_CMD": os.environ.get("BENCH_CMD", ""),
        "CORE_REGRESSION_CMD": os.environ.get("CORE_REGRESSION_CMD", ""),
        "SMOKE_CMD": os.environ.get("SMOKE_CMD", ""),
        "FAILURE_SIGNATURE_CMD": os.environ.get("FAILURE_SIGNATURE_CMD", ""),
        "CONTRACT_PATH": os.environ.get("CONTRACT_PATH", ".agents/PROJECT_CONTRACT.md"),
        "TEST_DIR": os.environ.get("TEST_DIR", "tests"),
        "BASE_BRANCH": os.environ.get("BASE_BRANCH", "main"),
        "BASE_TAG": os.environ.get("BASE_TAG", ""),
        "BENCH_THRESHOLD": os.environ.get("BENCH_THRESHOLD", "3"),
        "BENCH_HIGHER_IS_BETTER": os.environ.get("BENCH_HIGHER_IS_BETTER", "0"),
        "PERF_CRITICAL": os.environ.get("PERF_CRITICAL", "0"),
        "ALLOW_TEST_EDIT": os.environ.get("ALLOW_TEST_EDIT", "0"),
        "ALLOW_UNVERIFIED": os.environ.get("ALLOW_UNVERIFIED", "0"),
        "PYTHON_BIN": os.environ.get("PYTHON_BIN", ""),
    }
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = COMMAND_ASSIGNMENT.match(raw_line)
        if not match:
            continue
        values[match.group(1)] = strip_optional_quotes(match.group(2))
    return values


def adapt_command_for_platform(command: str, system: str | None = None) -> str:
    current = system or platform.system()
    if current != "Windows":
        return command
    replacements = (
        (".venv-v2/bin/python", r".venv-v2\Scripts\python.exe"),
        (".venv/bin/python", r".venv\Scripts\python.exe"),
    )
    adapted = command
    for source, target in replacements:
        adapted = adapted.replace(source, target)
    return adapted


def resolve_python_bin(configured: str, system: str | None = None) -> str:
    if configured:
        return configured
    current = system or platform.system()
    if current == "Windows":
        candidates = (ROOT / ".venv-v2" / "Scripts" / "python.exe", ROOT / ".venv" / "Scripts" / "python.exe")
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
        return "python"
    candidates = (ROOT / ".venv-v2" / "bin" / "python", ROOT / ".venv" / "bin" / "python")
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return "python3"


def command_environment() -> dict[str, str]:
    environment = dict(os.environ)
    environment["PYTHONPATH"] = environment.get("PYTHONPATH") or "."
    environment["PYTHONUTF8"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    return environment


def shell_executable() -> str | None:
    if os.name == "nt":
        return os.environ.get("COMSPEC")
    bash = shutil.which("bash")
    return bash


def run_shell(
    command: str,
    *,
    input_text: str | None = None,
    capture: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=ROOT,
        env=command_environment(),
        shell=True,
        executable=shell_executable(),
        input=input_text,
        encoding="utf-8",
        errors="backslashreplace",
        capture_output=capture,
        check=False,
    )


def run_argv(
    arguments: Iterable[str],
    *,
    input_text: str | None = None,
    capture: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(arguments),
        cwd=ROOT,
        env=command_environment(),
        input=input_text,
        encoding="utf-8",
        errors="backslashreplace",
        capture_output=capture,
        check=False,
    )


def git_output(*arguments: str, allow_failure: bool = False) -> subprocess.CompletedProcess[str]:
    try:
        result = run_argv(("git", *arguments))
    except FileNotFoundError as error:
        raise GateFailure(106, "Git executable is unavailable") from error
    if not allow_failure and result.returncode != 0:
        raise GateFailure(106, f"git command failed: git {' '.join(arguments)}")
    return result


def evidence_digest(directory: Path) -> str:
    payload = bytearray()
    for filename in BASELINE_FILES:
        payload.extend(f"FILE:{filename}\n".encode("utf-8"))
        path = directory / filename
        if path.is_file():
            payload.extend(path.read_bytes())
        else:
            payload.extend(b"__MISSING__\n")
    # The Bash implementation hashes command substitution output, which strips
    # trailing newlines from the complete payload rather than from each file.
    return sha256_bytes(bytes(payload).rstrip(b"\n"))


def read_front_matter(path: Path, key: str) -> str:
    match = re.search(
        rf"^{re.escape(key)}:\s*\"?([^\"\n]*)\"?$",
        path.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    return match.group(1).strip() if match else ""


def read_manifest(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = MANIFEST_ASSIGNMENT.match(raw_line)
        if match:
            values[match.group(1)] = strip_optional_quotes(match.group(2))
    return values


def detect_test_command(configured: str, test_dir: Path) -> str:
    if configured:
        return configured
    if (ROOT / "package.json").is_file():
        return "npm test --silent"
    if (ROOT / "Cargo.toml").is_file():
        return "cargo test --quiet"
    if (ROOT / "go.mod").is_file():
        return "go test ./..."
    if (
        (ROOT / "pyproject.toml").is_file()
        or (ROOT / "pytest.ini").is_file()
        or (ROOT / "requirements.txt").is_file()
        or (ROOT / "setup.py").is_file()
        or any(test_dir.glob("*.py"))
    ):
        return "pytest -q"
    return ""


def detect_lint_command(configured: str) -> str:
    if configured:
        return configured
    if shutil.which("flake8") and any(
        path.is_file()
        for path in ROOT.rglob("*.py")
        if ".git" not in path.parts and "node_modules" not in path.parts
    ):
        return "flake8 . --count --select=E9,F63,F7,F82 --show-source --statistics"
    return ""


def command_checksum_matches(baseline_dir: Path, label: str, command: str) -> bool:
    path = baseline_dir / f"{label}.cmd"
    if not path.is_file():
        return False
    return path.read_text(encoding="utf-8").strip() == sha256_text(command)


def extract_bench_value(output: str) -> float | None:
    non_empty = [line.strip() for line in output.splitlines() if line.strip()]
    if not non_empty:
        return None
    value = non_empty[-1]
    if re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", value):
        return float(value)
    return None


def normalized_failure_signatures(output: str) -> set[str]:
    signatures: set[str] = set()
    for line in output.splitlines():
        candidate = line.strip()
        # pytest skip reasons may contain OS errors and temp paths. They are
        # diagnostics for tests that did not run, not failure signatures.
        if candidate.startswith("SKIPPED ["):
            continue
        if not FAILURE_LINE_PATTERN.match(candidate):
            continue
        candidate = TIMING_SUFFIX.sub("", candidate)
        if candidate:
            signatures.add(f"SIGNATURE:{candidate}")
    return signatures


def extract_failure_signatures(
    result: subprocess.CompletedProcess[str], signature_command: str,
) -> set[str]:
    stdout, stderr = result.stdout or "", result.stderr or ""
    if not signature_command:
        return normalized_failure_signatures(stdout) | normalized_failure_signatures(stderr)

    output = stdout + ("\n" if stdout and stderr and not stdout.endswith("\n") else "") + stderr
    extracted = run_shell(adapt_command_for_platform(signature_command), input_text=output)
    if extracted.returncode != 0:
        raise GateFailure(106, f"failure signature command exited with status {extracted.returncode}")
    return {
        f"SIGNATURE:{line.strip().removeprefix('SIGNATURE:')}"
        for line in (extracted.stdout or "").splitlines()
        if line.strip()
    }


def detect_cheat_hits(text: str) -> list[str]:
    return [
        line for line in text.splitlines()
        if CHEAT_PATTERN.search(line) and not PLATFORM_SKIP_GUARD.fullmatch(line)
    ]


def run_self_test() -> int:
    if adapt_command_for_platform(".venv-v2/bin/python -m pytest", "Windows") != (
        r".venv-v2\Scripts\python.exe -m pytest"
    ):
        print("WATCHDOG SELF-TEST FAIL: Windows command adaptation")
        return 104
    if not detect_cheat_hits("+@pytest.mark.skip(reason='x')"):
        print("WATCHDOG SELF-TEST FAIL: cheat scan")
        return 104
    platform_guard = '+    @unittest.skipUnless(os.name == "nt", "Windows ACL test")'
    hardware_guard = '+@unittest.skipUnless(os.name == "nt" and os.environ.get("SEMA_WASAPI_HARDWARE") == "1", "opt-in Windows WASAPI hardware probe")'
    bad_guards = (
        platform_guard.replace('== "nt"', '!= "nt"'),
        platform_guard + '  # extra expression',
        hardware_guard.replace('"SEMA_WASAPI_HARDWARE"', '"SKIP_TESTS"'),
    )
    if detect_cheat_hits(platform_guard + "\n" + hardware_guard) or not all(
        detect_cheat_hits(guard) for guard in bad_guards
    ):
        print("WATCHDOG SELF-TEST FAIL: Windows platform eligibility scan")
        return 104
    if extract_bench_value("warmup\n0.125\n") != 0.125:
        print("WATCHDOG SELF-TEST FAIL: benchmark parsing")
        return 104
    print("WATCHDOG SELF-TEST PASS")
    return 0


def build_gate_state(settings: dict[str, str]) -> GateState:
    contract_path = ROOT / settings["CONTRACT_PATH"]
    baseline_dir = ROOT / ".agents" / "baseline"
    test_dir = ROOT / settings["TEST_DIR"]
    if not contract_path.is_file():
        raise GateFailure(106, f"missing project contract: {settings['CONTRACT_PATH']}")
    if read_front_matter(contract_path, "contract_status") != "CONFIRMED":
        raise GateFailure(106, "project contract is not CONFIRMED")
    if "{{" in contract_path.read_text(encoding="utf-8"):
        raise GateFailure(106, "project contract still contains template placeholders")
    if not (baseline_dir / "manifest.env").is_file():
        capture = "scripts/capture_baseline.py" if os.name == "nt" else "scripts/capture_baseline.sh"
        raise GateFailure(106, f"missing trusted baseline; run {capture} first")
    expected_digest = (baseline_dir / "evidence.sha256").read_text(encoding="utf-8").strip()
    if not expected_digest:
        raise GateFailure(106, "baseline evidence digest is missing")
    if evidence_digest(baseline_dir) != expected_digest:
        raise GateFailure(104, "baseline evidence was modified")
    manifest = read_manifest(baseline_dir / "manifest.env")
    if os.name == "nt" and manifest.get("BASELINE_PLATFORM") != "Windows":
        raise GateFailure(106, "trusted baseline must be captured on Windows")
    if not (baseline_dir / "signature.cmd").is_file():
        raise GateFailure(106, "baseline failure-signature command is missing")
    if sha256_file(contract_path) != manifest.get("BASELINE_CONTRACT_SHA256", ""):
        raise GateFailure(104, "project contract changed since the trusted baseline")

    try:
        threshold = float(settings["BENCH_THRESHOLD"])
    except ValueError as error:
        raise GateFailure(106, "BENCH_THRESHOLD must be numeric") from error
    if not 0 <= threshold <= 100:
        raise GateFailure(106, "BENCH_THRESHOLD must be between 0 and 100")
    try:
        higher_is_better = int(settings["BENCH_HIGHER_IS_BETTER"])
        perf_critical = int(settings["PERF_CRITICAL"])
    except ValueError as error:
        raise GateFailure(106, "performance switches must be 0 or 1") from error
    if higher_is_better not in {0, 1} or perf_critical not in {0, 1}:
        raise GateFailure(106, "performance switches must be 0 or 1")
    if (
        settings["BENCH_THRESHOLD"] != manifest.get("BASELINE_BENCH_THRESHOLD", "")
        or str(higher_is_better) != manifest.get("BASELINE_HIGHER_IS_BETTER", "")
        or str(perf_critical) != manifest.get("BASELINE_PERF_CRITICAL", "")
    ):
        raise GateFailure(106, "performance policy changed since the trusted baseline")

    test_command = detect_test_command(settings["TEST_CMD"], test_dir)
    lint_command = detect_lint_command(settings["LINT_CMD"])
    records = {
        "test": test_command,
        "core": settings["CORE_REGRESSION_CMD"],
        "smoke": settings["SMOKE_CMD"],
        "lint": lint_command,
        "bench": settings["BENCH_CMD"],
        "signature": settings["FAILURE_SIGNATURE_CMD"],
    }
    for label, command in records.items():
        if not command_checksum_matches(baseline_dir, label, command):
            raise GateFailure(106, f"{label} command differs from the trusted baseline")

    signatures_path = baseline_dir / "test.signatures"
    try:
        signature_text = signatures_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise GateFailure(106, "trusted baseline signatures must be a readable UTF-8 file") from error
    # The Bash capture stores bare signatures, except for its no-command sentinel.
    baseline_signatures = {
        f"SIGNATURE:{line.strip().removeprefix('SIGNATURE:')}"
        for line in signature_text.splitlines()
        if line.strip()
    }
    baseline_test_status = manifest.get("BASELINE_TEST_STATUS", "")
    if baseline_test_status not in {"0", "127"}:
        if not baseline_signatures or "BASELINE_FAILURE_UNCONFIRMED" in "\n".join(
            baseline_signatures
        ):
            raise GateFailure(107, "baseline test failures lack confirmed signatures")
    for status_key in (
        "BASELINE_CORE_STATUS",
        "BASELINE_SMOKE_STATUS",
        "BASELINE_LINT_STATUS",
    ):
        status = manifest.get(status_key, "")
        if status not in {"0", "127"}:
            raise GateFailure(107, f"baseline contains a real failure: {status_key}={status}")

    return GateState(
        contract_path=contract_path,
        baseline_dir=baseline_dir,
        test_dir=test_dir,
        test_command=test_command,
        lint_command=lint_command,
        core_command=settings["CORE_REGRESSION_CMD"],
        smoke_command=settings["SMOKE_CMD"],
        bench_command=settings["BENCH_CMD"],
        failure_signature_command=settings["FAILURE_SIGNATURE_CMD"],
        bench_threshold=threshold,
        bench_higher_is_better=higher_is_better,
        perf_critical=perf_critical,
        base_tag=settings["BASE_TAG"] or manifest.get("BASELINE_SHA", ""),
        allow_test_edit=settings["ALLOW_TEST_EDIT"] == "1",
        allow_unverified=settings["ALLOW_UNVERIFIED"] == "1",
        python_bin=resolve_python_bin(settings["PYTHON_BIN"]),
        baseline_manifest=manifest,
        baseline_signatures=baseline_signatures,
        unverified=[],
    )


def run_repro_target(target: str, python_bin: str) -> subprocess.CompletedProcess[str]:
    target_path = ROOT / target
    if not target_path.is_file():
        return run_shell(target)
    if target_path.suffix == ".py":
        if target_path.name.startswith("test_"):
            return run_argv((python_bin, "-m", "pytest", "-q", str(target_path)))
        return run_argv((python_bin, str(target_path)))
    if target_path.suffix == ".sh":
        return run_argv((shell_executable() or "bash", str(target_path)))
    if target_path.suffix in {".js", ".mjs"}:
        return run_argv(("node", str(target_path)))
    if target_path.name.endswith((".spec.ts", ".test.ts")):
        return run_argv(("npx", "playwright", "test", str(target_path)))
    return run_argv((str(target_path),))


def run_gate_one(state: GateState, target: str) -> None:
    if not target:
        state.unverified.append("no dedicated reproduction or acceptance target was supplied")
        return
    result = run_repro_target(target, state.python_bin)
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.stderr:
        print(result.stderr, end="" if result.stderr.endswith("\n") else "\n", file=sys.stderr)
    if result.returncode != 0:
        raise GateFailure(101, "reproduction or acceptance target is still failing")
    print("[Gate 1 PASS] reproduction target is green")


def discover_base_tag(configured: str) -> str:
    if configured:
        return configured
    result = git_output("tag", "-l", "pre-fix-*", "pre-feature-*", allow_failure=True)
    tags = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return tags[-1] if tags else ""


def run_gate_two(state: GateState, target: str) -> None:
    inside = git_output("rev-parse", "--is-inside-work-tree", allow_failure=True)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        state.unverified.append("not a Git worktree; diff tamper audit skipped")
        return
    base_tag = discover_base_tag(state.base_tag)
    if not base_tag:
        state.unverified.append("no Git baseline tag for diff tamper audit")
        return
    verify = git_output("rev-parse", "--verify", f"{base_tag}^{{commit}}", allow_failure=True)
    if verify.returncode != 0:
        state.unverified.append(f"Git baseline is unavailable: {base_tag}")
        return

    if not state.allow_test_edit and state.test_dir.is_dir():
        diff = git_output("diff", "--name-status", "--find-renames", base_tag, "--", "tests")
        tampered: list[str] = []
        for line in diff.stdout.splitlines():
            parts = [part for part in line.split("\t") if part]
            if not parts:
                continue
            status = parts[0][0]
            if status in {"M", "D", "R", "C", "T"}:
                tampered.append(parts[-1])
        if tampered:
            raise GateFailure(
                104,
                "existing tests were modified without authorization: " + ", ".join(tampered),
            )

    evidence_diff = git_output(
        "diff",
        "--name-status",
        base_tag,
        "--",
        str(state.contract_path.relative_to(ROOT)),
        ".agents/baseline",
        ".agents/workflow.config",
    )
    changed_evidence = [
        line for line in evidence_diff.stdout.splitlines() if line.startswith(("M", "D"))
    ]
    if changed_evidence:
        raise GateFailure(104, "contract or baseline evidence changed after the baseline")

    test_diff = git_output("diff", base_tag, "--", "tests")
    added_lines = "\n".join(
        line for line in test_diff.stdout.splitlines() if line.startswith("+") and not line.startswith("+++")
    )
    cheat_hits = detect_cheat_hits(added_lines)
    if cheat_hits:
        raise GateFailure(104, "cheat or forced-green pattern found in added test lines")
    print(f"[Gate 2 PASS] no tamper detected against {base_tag}")


def run_gate_three(state: GateState) -> None:
    if not state.test_command:
        state.unverified.append("TEST_CMD is not configured")
        return
    command = adapt_command_for_platform(state.test_command)
    result = run_shell(command)
    current_signatures = extract_failure_signatures(result, state.failure_signature_command)
    if result.returncode != 0 and not current_signatures:
        current_signatures.add(f"SIGNATURE:UNCLASSIFIED_TEST_FAILURE_{result.returncode}")
    new_failures = current_signatures - state.baseline_signatures
    if new_failures:
        for signature in sorted(new_failures):
            print(f"    - {signature}", file=sys.stderr)
        raise GateFailure(102, "full test run contains new failures")
    if result.returncode != 0:
        print("[Gate 3 PARTIAL] only confirmed baseline failure signatures remain")
    else:
        print("[Gate 3 PASS] full test run is green")


def performance_regressed(base: float, current: float, threshold: float, higher: int) -> bool:
    if higher == 1:
        return current < base * (1 - threshold / 100)
    return current > base * (1 + threshold / 100)


def run_gate_four(state: GateState) -> None:
    if not state.core_command:
        state.unverified.append("CORE_REGRESSION_CMD is not configured")
    else:
        result = run_shell(adapt_command_for_platform(state.core_command))
        if result.returncode != 0:
            raise GateFailure(108, "core regression failed")
        print("[Gate 4a PASS] core regression is green")

    if not state.smoke_command:
        state.unverified.append("SMOKE_CMD is not configured")
    else:
        result = run_shell(adapt_command_for_platform(state.smoke_command))
        if result.returncode != 0:
            raise GateFailure(108, "mock or end-to-end smoke failed")
        print("[Gate 4b PASS] smoke is green")

    if not state.bench_command:
        if state.perf_critical == 1:
            raise GateFailure(103, "performance-critical project has no BENCH_CMD")
        state.unverified.append("BENCH_CMD is not configured")
        return
    result = run_shell(adapt_command_for_platform(state.bench_command))
    if result.returncode != 0:
        raise GateFailure(103, "benchmark command failed")
    current = extract_bench_value((result.stdout or "") + "\n" + (result.stderr or ""))
    baseline_path = state.baseline_dir / "bench.value"
    baseline = (
        extract_bench_value(baseline_path.read_text(encoding="utf-8"))
        if baseline_path.is_file()
        else None
    )
    if current is None or baseline is None:
        raise GateFailure(103, "benchmark and baseline must each end with one numeric value")
    if performance_regressed(
        baseline,
        current,
        state.bench_threshold,
        state.bench_higher_is_better,
    ):
        print(
            f"    baseline={baseline} current={current} threshold={state.bench_threshold}%",
            file=sys.stderr,
        )
        raise GateFailure(103, "performance regressed beyond the allowed threshold")
    print(
        f"[Gate 4c PASS] baseline={baseline} current={current} "
        f"threshold={state.bench_threshold}%"
    )


def run_gate_five(state: GateState) -> None:
    if not state.lint_command:
        state.unverified.append("LINT_CMD is not configured")
        return
    result = run_shell(adapt_command_for_platform(state.lint_command))
    if result.returncode != 0:
        raise GateFailure(105, "static or type checks failed")
    print("[Gate 5 PASS] static checks are green")


def finish(state: GateState) -> int:
    if state.unverified:
        print("Unverified evidence:")
        for item in state.unverified:
            print(f"    - {item}")
        if not state.allow_unverified:
            raise GateFailure(106, "unverified evidence remains; explicit user waiver is required")
        print("WATCHDOG PARTIAL: verified gates passed; waivers are documented")
        return 0
    print("WATCHDOG PASS: all configured gates are green")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repro_target", nargs="?", default="")
    parser.add_argument("base_ref", nargs="?", default="")
    parser.add_argument("--self-test", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    arguments = parse_args(argv)
    if arguments.self_test:
        return run_self_test()
    settings = load_workflow_config(ROOT / ".agents" / "workflow.config")
    if arguments.base_ref:
        settings["BASE_TAG"] = arguments.base_ref
    print("WATCHDOG: contract + trusted baseline + five evidence gates")
    try:
        state = build_gate_state(settings)
        print(
            f"[Gate 0 PASS] baseline={state.baseline_manifest.get('BASELINE_SHA', 'unknown')[:12]}"
        )
        run_gate_one(state, arguments.repro_target)
        run_gate_two(state, arguments.repro_target)
        run_gate_three(state)
        run_gate_four(state)
        run_gate_five(state)
        return finish(state)
    except GateFailure as failure:
        print(f"WATCHDOG FAIL [{failure.code}]: {failure}", file=sys.stderr)
        return failure.code


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")
    raise SystemExit(main())
