#!/usr/bin/env bash
# ==============================================================================
# 可信基线捕获器: scripts/capture_baseline.sh
# 用法:
#   capture_baseline.sh [stable-git-ref] [--strict|--non-strict]
#                       [--risk R0|R1|R2|R3] [--mode M1|M2|M3|M4]
#                       [--allow-known-test-failures] [--contract <path>] [--config <path>]
# 说明:
#   - 原子暂存并切换 .agents/baseline/，失败时完整恢复旧基线。
#   - 单独锁定 ## L1. 哈希到 l1_contract.sha256（合法刷新 L2 不误触 Exit 104）。
#   - 支持 ORACLE_PATHS 生成防篡改 oracle.sha256（M4 锁尺子）。
# ==============================================================================
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

STABLE_REF=""
STABLE_REF_EXPLICIT=0
ALLOW_KNOWN_FAILURES=0
STRICT_FLAG=""
CLI_RISK=""
CLI_MODE=""
CLI_CONTRACT=""
CONFIG_PATH=".agents/workflow.config"

usage() {
    cat >&2 <<'EOF'
用法: capture_baseline.sh [stable-git-ref] [--strict|--non-strict] [--risk R0|R1|R2|R3] [--mode M1|M2|M3|M4] [--allow-known-test-failures] [--contract <path>] [--config <path>]
EOF
    exit 1
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --strict)
            STRICT_FLAG="1"
            shift
            ;;
        --non-strict)
            STRICT_FLAG="0"
            shift
            ;;
        --allow-known-test-failures)
            ALLOW_KNOWN_FAILURES=1
            shift
            ;;
        --risk)
            [ "$#" -ge 2 ] || usage
            CLI_RISK="$2"
            shift 2
            ;;
        --mode)
            [ "$#" -ge 2 ] || usage
            CLI_MODE="$2"
            shift 2
            ;;
        --contract)
            [ "$#" -ge 2 ] || usage
            CLI_CONTRACT="$2"
            shift 2
            ;;
        --config)
            [ "$#" -ge 2 ] || usage
            CONFIG_PATH="$2"
            shift 2
            ;;
        -h|--help)
            usage
            ;;
        -*)
            echo "❌ 未知参数: $1" >&2
            usage
            ;;
        *)
            if [ -z "$STABLE_REF" ]; then
                STABLE_REF="$1"
                STABLE_REF_EXPLICIT=1
            else
                echo "❌ 多余的位置参数: $1" >&2
                usage
            fi
            shift
            ;;
    esac
done

ENV_RISK="${RISK:-}"
ENV_MODE="${MODE:-}"
ENV_ORACLE_PATHS="${ORACLE_PATHS:-}"
ENV_BENCH_THRESHOLD="${BENCH_THRESHOLD:-}"
ENV_BENCH_BUDGET_PCT="${BENCH_BUDGET_PCT:-}"
ENV_PERF_CRITICAL="${PERF_CRITICAL:-}"
ENV_BENCH_HIGHER_IS_BETTER="${BENCH_HIGHER_IS_BETTER:-}"

CONTRACT_PATH=".agents/PROJECT_CONTRACT.md"
BASELINE_DIR="${BASELINE_DIR:-.agents/baseline}"
TEST_CMD=""
LINT_CMD=""
BENCH_CMD=""
CORE_REGRESSION_CMD=""
SMOKE_CMD=""
FAILURE_SIGNATURE_CMD=""
TEST_DIR="tests"
BENCH_THRESHOLD=""
BENCH_BUDGET_PCT=""
BENCH_HIGHER_IS_BETTER=""
PERF_CRITICAL=""
ORACLE_PATHS=""
PROTECTED_PATHS=""
STAGING_DIR=""
PREVIOUS_DIR=""

if [ -f "$CONFIG_PATH" ]; then
    # shellcheck disable=SC1090
    if ! source "$CONFIG_PATH"; then
        echo "❌ 本地证据配置无法加载: $CONFIG_PATH" >&2
        exit 1
    fi
fi

if [ -n "$CLI_CONTRACT" ]; then
    CONTRACT_PATH="$CLI_CONTRACT"
fi
CONTRACT_PATH="${CONTRACT_PATH:-.agents/PROJECT_CONTRACT.md}"

if [ -n "$ENV_ORACLE_PATHS" ]; then
    ORACLE_PATHS="$ENV_ORACLE_PATHS"
fi

# 合并优先级：显式环境变量 > workflow.config > 默认值（兼容 BENCH_THRESHOLD 与 BENCH_BUDGET_PCT）
BENCH_THRESHOLD="${ENV_BENCH_THRESHOLD:-${ENV_BENCH_BUDGET_PCT:-${BENCH_THRESHOLD:-${BENCH_BUDGET_PCT:-3}}}}"
BENCH_HIGHER_IS_BETTER="${ENV_BENCH_HIGHER_IS_BETTER:-${BENCH_HIGHER_IS_BETTER:-0}}"
PERF_CRITICAL="${ENV_PERF_CRITICAL:-${PERF_CRITICAL:-0}}"

RISK="${CLI_RISK:-${ENV_RISK:-}}"
MODE="${CLI_MODE:-${ENV_MODE:-}}"

if [ -n "$RISK" ]; then
    case "$RISK" in
        R0|R1|R2|R3) ;;
        *) echo "❌ RISK 只能是 R0|R1|R2|R3，当前值: $RISK" >&2; exit 1 ;;
    esac
fi
if [ -n "$MODE" ]; then
    case "$MODE" in
        M1|M2|M3|M4) ;;
        *) echo "❌ MODE 只能是 M1|M2|M3|M4，当前值: $MODE" >&2; exit 1 ;;
    esac
fi

if [ -n "$STRICT_FLAG" ]; then
    STRICT="$STRICT_FLAG"
elif [ "$MODE" = "M4" ] || [ "$RISK" = "R2" ] || [ "$RISK" = "R3" ]; then
    STRICT=1
elif [ "$RISK" = "R0" ] || [ "$RISK" = "R1" ]; then
    STRICT=0
else
    # 默认按 R2 严格模式执行，保证未显式降级时不放水
    STRICT=1
fi

if [ -z "$STABLE_REF" ]; then
    STABLE_REF="HEAD"
fi

cleanup_staging() {
    if [ -n "$PREVIOUS_DIR" ] && [ -d "$PREVIOUS_DIR" ]; then
        if [ ! -e "$BASELINE_DIR" ]; then
            mv "$PREVIOUS_DIR" "$BASELINE_DIR"
        else
            rm -rf "$PREVIOUS_DIR"
        fi
    fi
    if [ -n "$STAGING_DIR" ] && [ -d "$STAGING_DIR" ]; then
        rm -rf "$STAGING_DIR"
    fi
}
trap cleanup_staging EXIT

sha256_text() {
    if command -v shasum >/dev/null 2>&1; then
        printf '%s' "$1" | shasum -a 256 | awk '{print $1}'
    elif command -v sha256sum >/dev/null 2>&1; then
        printf '%s' "$1" | sha256sum | awk '{print $1}'
    else
        echo "❌ 缺少 shasum 或 sha256sum 工具。" >&2
        return 1
    fi
}

sha256_file() {
    if command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | awk '{print $1}'
    elif command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    else
        echo "❌ 缺少 shasum 或 sha256sum 工具。" >&2
        return 1
    fi
}

evidence_digest() {
    local dir="$1" f payload
    payload=$(
        for f in manifest.env test.cmd core.cmd smoke.cmd lint.cmd bench.cmd signature.cmd test.signatures known_fail_signatures.txt bench.value bench.json l1_contract.sha256 oracle.sha256 oracle.dirs; do
            printf 'FILE:%s\n' "$f"
            if [ -f "${dir}/${f}" ]; then
                cat "${dir}/${f}"
            else
                printf '__MISSING__\n'
            fi
        done
    )
    sha256_text "$payload"
}

is_dummy_cmd() {
    local re='^[[:space:]]*(true|:|exit([[:space:]]+0)?)[[:space:]]*(;+[[:space:]]*(true|:|exit([[:space:]]+0)?)[[:space:]]*)*$'
    [[ "$1" =~ $re ]]
}

detect_test_cmd() {
    if [ -n "$TEST_CMD" ]; then echo "$TEST_CMD"; return; fi
    if [ -f package.json ]; then
        echo "npm test --silent"
    elif [ -f Cargo.toml ]; then
        echo "cargo test --quiet"
    elif [ -f go.mod ]; then
        echo "go test ./..."
    elif [ -f pyproject.toml ] || [ -f pytest.ini ] || [ -f requirements.txt ] || [ -f setup.py ] \
        || { [ -d "$TEST_DIR" ] && find "$TEST_DIR" -maxdepth 2 -name '*.py' -print -quit | grep -q .; }; then
        if command -v pytest >/dev/null 2>&1; then echo "pytest -q"; else echo "python3 -m unittest discover -s ${TEST_DIR}"; fi
    fi
}

detect_lint_cmd() {
    if [ -n "$LINT_CMD" ]; then echo "$LINT_CMD"; return; fi
    if command -v flake8 >/dev/null 2>&1 \
        && find . -path './.git' -prune -o -path './node_modules' -prune -o -name '*.py' -print -quit | grep -q .; then
        echo "flake8 . --count --select=E9,F63,F7,F82 --show-source --statistics"
    fi
}

run_and_capture() {
    local command_value="$1" output_file status=0
    output_file=$(mktemp "${TMPDIR:-/tmp}/baseline-cmd.XXXXXX")
    bash -c "$command_value" >"$output_file" 2>&1 || status=$?
    cat "$output_file"
    if [ -n "$FAILURE_SIGNATURE_CMD" ]; then
        bash -c "$FAILURE_SIGNATURE_CMD" <"$output_file" || true
    else
        grep -E '^(FAILED|ERROR|FAIL|not ok|✕|AssertionError|.*(failed|error)[: ])' "$output_file" \
            | sed -E 's/[[:space:]]+[0-9]+(\.[0-9]+)?(ms|s|sec)[[:space:]]*$//' || true
    fi | tr -d '\r' | sed '/^[[:space:]]*$/d' | sort -u | while IFS= read -r line; do
        printf 'SIGNATURE:%s\n' "$line"
    done
    rm -f "$output_file"
    return "$status"
}

extract_bench_value() {
    awk 'NF { line = $0 } END {
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", line)
        print line
    }' | grep -E '^[-+]?[0-9]+([.][0-9]+)?([eE][-+]?[0-9]+)?$' || true
}

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "❌ 当前目录不是 Git 仓库；基线捕获需要可验证的稳定提交。" >&2
    exit 1
fi
if ! git rev-parse --verify "${STABLE_REF}^{commit}" >/dev/null 2>&1; then
    echo "❌ 稳定引用不存在: $STABLE_REF" >&2
    exit 1
fi
if ! [[ "$BENCH_THRESHOLD" =~ ^[0-9]+([.][0-9]+)?$ ]] \
    || ! awk -v threshold="$BENCH_THRESHOLD" 'BEGIN { exit !(threshold >= 0 && threshold <= 100) }'; then
    echo "❌ BENCH_THRESHOLD / BENCH_BUDGET_PCT 必须是 0–100 之间的非负数，当前值: ${BENCH_THRESHOLD}" >&2
    exit 1
fi
case "$BENCH_HIGHER_IS_BETTER" in
    0|1) ;;
    *) echo "❌ BENCH_HIGHER_IS_BETTER 只能是 0 或 1，当前值: ${BENCH_HIGHER_IS_BETTER}" >&2; exit 1 ;;
esac
case "$PERF_CRITICAL" in
    0|1) ;;
    *) echo "❌ PERF_CRITICAL 只能是 0 或 1，当前值: ${PERF_CRITICAL}" >&2; exit 1 ;;
esac

for cmd_var in TEST_CMD CORE_REGRESSION_CMD SMOKE_CMD LINT_CMD BENCH_CMD; do
    cmd_val="${!cmd_var}"
    if [ -n "$cmd_val" ] && is_dummy_cmd "$cmd_val"; then
        echo "❌ 拒绝捕获假基线: ${cmd_var} 不能配置为空操作假命令 (${cmd_val})。" >&2
        exit 1
    fi
done

BASELINE_QUALITY="TRUSTED"
strict_or_partial() {
    local msg="$1"
    if [ "$STRICT" -eq 1 ]; then
        echo "❌ ${msg}" >&2
        exit 1
    fi
    echo "🟡 [PARTIAL 基线提示] ${msg}" >&2
    BASELINE_QUALITY="PARTIAL"
}

if [ ! -f "$CONTRACT_PATH" ]; then
    strict_or_partial "缺少项目契约: ${CONTRACT_PATH}"
else
    if [ -f "${SCRIPT_DIR}/contract_check.sh" ]; then
        cc_rc=0
        if [ "$STRICT" -eq 1 ]; then
            bash "${SCRIPT_DIR}/contract_check.sh" --contract "$CONTRACT_PATH" --config "$CONFIG_PATH" --require >/dev/null || cc_rc=$?
        else
            bash "${SCRIPT_DIR}/contract_check.sh" --contract "$CONTRACT_PATH" --config "$CONFIG_PATH" >/dev/null || cc_rc=$?
        fi
        if [ "$cc_rc" -eq 107 ]; then
            echo "❌ 项目契约未确认或存在 L1/L2/L3 结构/分级违规（Exit 107），拒绝捕获基线。" >&2
            exit 1
        fi
    fi
    CONTRACT_STATUS=$(sed -n 's/^contract_status:[[:space:]]*//p' "$CONTRACT_PATH" | head -n 1 | tr -d '"' | sed -E 's/^[[:space:]]+|[[:space:]]+$//g')
    if [ "$CONTRACT_STATUS" != "CONFIRMED" ]; then
        strict_or_partial "项目契约尚未 CONFIRMED: ${CONTRACT_STATUS:-空}"
    fi
    if grep -Fq '{{' "$CONTRACT_PATH"; then
        strict_or_partial "项目契约仍有 {{...}} 占位符。"
    fi
    if ! git ls-files --error-unmatch "$CONTRACT_PATH" >/dev/null 2>&1; then
        strict_or_partial "项目契约尚未纳入 Git；先提交确认后的契约，再捕获可信基线。"
    fi
fi

if [ -n "$(git -c core.quotepath=false status --porcelain --untracked-files=no)" ]; then
    strict_or_partial "工作区存在已跟踪文件的未提交改动；请在干净稳定版本上捕获基线。"
fi
UNTRACKED_BIZ=$(git -c core.quotepath=false ls-files --others --exclude-standard -- . ':(exclude).agents' ':(exclude)项目工作流/本地交接' || true)
if [ -n "$UNTRACKED_BIZ" ]; then
    if [ "$STRICT" -eq 1 ]; then
        echo "❌ 工作区存在未跟踪的业务文件；它们会影响测试结果，不能作为可信基线。" >&2
        printf '%s\n' "$UNTRACKED_BIZ" | sed 's/^/    /' >&2
        exit 1
    fi
    echo "🟡 [PARTIAL 基线提示] 工作区存在未跟踪业务文件，基线标记为 BASELINE_QUALITY=PARTIAL。" >&2
    BASELINE_QUALITY="PARTIAL"
fi

BASELINE_SHA=$(git rev-parse HEAD)
STABLE_SHA=$(git rev-parse "${STABLE_REF}^{commit}")
if [ "$BASELINE_SHA" != "$STABLE_SHA" ]; then
    echo "❌ HEAD (${BASELINE_SHA}) 与稳定引用 (${STABLE_SHA}) 不一致；先检出用户认可的稳定版本。" >&2
    exit 1
fi
if [ -f "$CONTRACT_PATH" ] && ! git diff --quiet "$BASELINE_SHA" -- "$CONTRACT_PATH" 2>/dev/null; then
    strict_or_partial "契约有未提交改动；先提交确认后的契约再捕获可信基线。"
fi

RESOLVED_TEST_CMD=$(detect_test_cmd)
RESOLVED_LINT_CMD=$(detect_lint_cmd)
mkdir -p "$(dirname "$BASELINE_DIR")"
STAGING_DIR=$(mktemp -d "${BASELINE_DIR}.staging.XXXXXX")

echo "🦺 正在以提交 ${BASELINE_SHA:0:12} 捕获基线 (STRICT=${STRICT}, QUALITY=${BASELINE_QUALITY})..."
for pair in "test:$RESOLVED_TEST_CMD" "core:$CORE_REGRESSION_CMD" "smoke:$SMOKE_CMD" "lint:$RESOLVED_LINT_CMD" "bench:$BENCH_CMD"; do
    label=${pair%%:*}
    command_value=${pair#*:}
    sha256_text "$command_value" >"${STAGING_DIR}/${label}.cmd"
done
sha256_text "$FAILURE_SIGNATURE_CMD" >"${STAGING_DIR}/signature.cmd"

# 捕获 ORACLE_PATHS 哈希与目录清单（M4 锁尺子；若配置了不存在路径则立即失败）
ORACLE_COUNT=0
if [ -n "$ORACLE_PATHS" ]; then
    ORACLE_RAW="${STAGING_DIR}/oracle.raw"
    ORACLE_DIRS_RAW="${STAGING_DIR}/oracle.dirs.raw"
    : >"$ORACLE_RAW"
    : >"$ORACLE_DIRS_RAW"
    # 仅按冒号、逗号、制表符、换行拆分，保留含空格路径
    while IFS= read -r opath; do
        opath=$(printf '%s' "$opath" | sed -E 's/^[[:space:]]+|[[:space:]]+$//g')
        opath="${opath#./}"
        opath="${opath%/}"
        [ -n "$opath" ] || continue
        if [ -L "$opath" ]; then
            echo "❌ ORACLE_PATHS 禁止包含符号链接: ${opath}" >&2
            exit 1
        fi
        if [ ! -e "$opath" ]; then
            echo "❌ ORACLE_PATHS 中配置的路径不存在: ${opath}" >&2
            exit 1
        fi
        if [ -d "$opath" ]; then
            printf '%s\n' "$opath" >>"$ORACLE_DIRS_RAW"
            while IFS= read -r subf; do
                subf="${subf#./}"
                if [ -L "$subf" ]; then
                    echo "❌ 锁定 Oracle 目录禁止包含符号链接: ${subf}" >&2
                    exit 1
                fi
                [ -f "$subf" ] || continue
                printf '%s  %s\n' "$(sha256_file "$subf")" "$subf" >>"$ORACLE_RAW"
            done < <(find "$opath" \( -type f -o -type l \) | LC_ALL=C sort)
        elif [ -f "$opath" ]; then
            printf '%s  %s\n' "$(sha256_file "$opath")" "$opath" >>"$ORACLE_RAW"
        else
            echo "❌ ORACLE_PATHS 中配置的路径既非普通文件也非目录: ${opath}" >&2
            exit 1
        fi
    done < <(printf '%s\n' "$ORACLE_PATHS" | tr ':,\t\r' '\n\n\n\n')
    LC_ALL=C sort -u "$ORACLE_RAW" >"${STAGING_DIR}/oracle.sha256"
    rm -f "$ORACLE_RAW"
    if [ -s "$ORACLE_DIRS_RAW" ]; then
        LC_ALL=C sort -u "$ORACLE_DIRS_RAW" >"${STAGING_DIR}/oracle.dirs"
    fi
    rm -f "$ORACLE_DIRS_RAW"
    ORACLE_COUNT=$(wc -l <"${STAGING_DIR}/oracle.sha256" | tr -d ' ')
    echo "🔒 已锁定 ${ORACLE_COUNT} 个 Oracle 文件到 oracle.sha256。"
fi

# 执行全量测试并捕获失败签名
if [ -z "$RESOLVED_TEST_CMD" ]; then
    echo "SIGNATURE:UNCONFIGURED_TEST_COMMAND" >"${STAGING_DIR}/test.signatures"
    TEST_STATUS=127
    echo "🟡 未配置 TEST_CMD；看门狗将把全量测试列入尚未验证。"
else
    TEST_OUTPUT=$(mktemp "${TMPDIR:-/tmp}/baseline-test.XXXXXX")
    TEST_STATUS=0
    run_and_capture "$RESOLVED_TEST_CMD" >"$TEST_OUTPUT" 2>&1 || TEST_STATUS=$?
    sed -n 's/^SIGNATURE://p' "$TEST_OUTPUT" >"${STAGING_DIR}/test.signatures"
    grep -v '^SIGNATURE:' "$TEST_OUTPUT" || true
    rm -f "$TEST_OUTPUT"
fi
if [ "$TEST_STATUS" != "0" ] && [ "$TEST_STATUS" != "127" ]; then
    if [ "$ALLOW_KNOWN_FAILURES" -ne 1 ] || [ ! -s "${STAGING_DIR}/test.signatures" ]; then
        echo "BASELINE_FAILURE_UNCONFIRMED" >>"${STAGING_DIR}/test.signatures"
        echo "❌ 基线测试失败且未确认稳定失败签名；先修复基线或带 --allow-known-test-failures 并提供 FAILURE_SIGNATURE_CMD。" >&2
        exit 1
    fi
    echo "🟡 已记录 $(wc -l <"${STAGING_DIR}/test.signatures" | tr -d ' ') 条已知基线失败签名。"
fi

# 执行核心回归、冒烟与静态检查
CORE_SIG_TMP=$(mktemp "${TMPDIR:-/tmp}/baseline-core-sig.XXXXXX")
if [ -n "$CORE_REGRESSION_CMD" ]; then
    CORE_OUTPUT=$(mktemp "${TMPDIR:-/tmp}/baseline-core.XXXXXX")
    CORE_STATUS=0
    run_and_capture "$CORE_REGRESSION_CMD" >"$CORE_OUTPUT" 2>&1 || CORE_STATUS=$?
    sed -n 's/^SIGNATURE://p' "$CORE_OUTPUT" >"$CORE_SIG_TMP"
    grep -v '^SIGNATURE:' "$CORE_OUTPUT" || true
    rm -f "$CORE_OUTPUT"
else
    CORE_STATUS=127
fi

# 同步写入 known_fail_signatures.txt（合并 test.signatures 与已允许的 core 失败签名）
if [ "$CORE_STATUS" != "0" ] && [ "$CORE_STATUS" != "127" ] && [ "$ALLOW_KNOWN_FAILURES" -eq 1 ] && [ -s "$CORE_SIG_TMP" ]; then
    cat "${STAGING_DIR}/test.signatures" "$CORE_SIG_TMP" | sed '/^[[:space:]]*$/d' | sort -u >"${STAGING_DIR}/known_fail_signatures.txt"
    echo "🟡 已记录核心回归已知失败签名。"
    CORE_STATUS=0
else
    cp "${STAGING_DIR}/test.signatures" "${STAGING_DIR}/known_fail_signatures.txt"
fi
rm -f "$CORE_SIG_TMP"

if [ -n "$SMOKE_CMD" ]; then
    SMOKE_STATUS=0
    bash -c "$SMOKE_CMD" || SMOKE_STATUS=$?
else
    SMOKE_STATUS=127
fi
if [ -n "$RESOLVED_LINT_CMD" ]; then
    LINT_STATUS=0
    bash -c "$RESOLVED_LINT_CMD" || LINT_STATUS=$?
else
    LINT_STATUS=127
fi

# 执行性能基准并同时写入 bench.value 与 bench.json
CAPTURED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
BENCH_VALUE=""
if [ -n "$BENCH_CMD" ]; then
    BENCH_OUTPUT=$(mktemp "${TMPDIR:-/tmp}/baseline-bench.XXXXXX")
    if bash -c "$BENCH_CMD" >"$BENCH_OUTPUT" 2>&1; then
        BENCH_VALUE=$(extract_bench_value <"$BENCH_OUTPUT")
        cat "$BENCH_OUTPUT"
    else
        cat "$BENCH_OUTPUT" >&2
        rm -f "$BENCH_OUTPUT"
        echo "❌ BENCH_CMD 在稳定基线上执行失败。" >&2
        exit 1
    fi
    rm -f "$BENCH_OUTPUT"
    if [ -z "$BENCH_VALUE" ]; then
        echo "❌ BENCH_CMD 的最后一行必须只输出一个数值。" >&2
        exit 1
    fi
    printf '%s\n' "$BENCH_VALUE" >"${STAGING_DIR}/bench.value"
    printf '{"value":%s,"threshold_pct":%s,"higher_is_better":%s,"captured_at":"%s","commit":"%s"}\n' \
        "$BENCH_VALUE" "$BENCH_THRESHOLD" "$BENCH_HIGHER_IS_BETTER" "$CAPTURED_AT" "$BASELINE_SHA" \
        >"${STAGING_DIR}/bench.json"
else
    rm -f "${STAGING_DIR}/bench.value" "${STAGING_DIR}/bench.json"
fi

if { [ "$CORE_STATUS" != "0" ] && [ "$CORE_STATUS" != "127" ]; } \
    || { [ "$SMOKE_STATUS" != "0" ] && [ "$SMOKE_STATUS" != "127" ]; } \
    || { [ "$LINT_STATUS" != "0" ] && [ "$LINT_STATUS" != "127" ]; }; then
    echo "❌ 基线中已配置的核心回归 / 冒烟 / 静态检查存在真实失败：core=$CORE_STATUS smoke=$SMOKE_STATUS lint=$LINT_STATUS" >&2
    exit 1
fi

CONTRACT_SHA256=""
L1_CONTRACT_SHA256=""
if [ -f "$CONTRACT_PATH" ]; then
    CONTRACT_SHA256=$(sha256_file "$CONTRACT_PATH")
    if [ -f "${SCRIPT_DIR}/contract_check.sh" ]; then
        L1_CONTRACT_SHA256=$(bash "${SCRIPT_DIR}/contract_check.sh" --contract "$CONTRACT_PATH" --config "$CONFIG_PATH" --l1-hash 2>/dev/null || true)
    fi
    if [ -z "$L1_CONTRACT_SHA256" ]; then
        echo "❌ 无法从项目契约提取 ## L1. 哈希；请确认契约符合 v2 三级格式。" >&2
        exit 1
    fi
    printf '%s\n' "$L1_CONTRACT_SHA256" >"${STAGING_DIR}/l1_contract.sha256"
fi

cat >"${STAGING_DIR}/manifest.env" <<EOF
BASELINE_SHA="${BASELINE_SHA}"
BASELINE_REF="${STABLE_REF}"
BASELINE_CAPTURED_AT="${CAPTURED_AT}"
BASELINE_QUALITY="${BASELINE_QUALITY}"
BASELINE_CONTRACT_SHA256="${CONTRACT_SHA256}"
BASELINE_L1_CONTRACT_SHA256="${L1_CONTRACT_SHA256}"
BASELINE_TEST_STATUS="${TEST_STATUS}"
BASELINE_CORE_STATUS="${CORE_STATUS}"
BASELINE_SMOKE_STATUS="${SMOKE_STATUS}"
BASELINE_LINT_STATUS="${LINT_STATUS}"
BASELINE_BENCH_STATUS="$([ -n "$BENCH_VALUE" ] && echo 0 || echo 127)"
BASELINE_BENCH_THRESHOLD="${BENCH_THRESHOLD}"
BASELINE_HIGHER_IS_BETTER="${BENCH_HIGHER_IS_BETTER}"
BASELINE_PERF_CRITICAL="${PERF_CRITICAL}"
BASELINE_ORACLE_COUNT="${ORACLE_COUNT}"
EOF

printf '%s\n' "$(evidence_digest "$STAGING_DIR")" >"${STAGING_DIR}/evidence.sha256"

if [ -d "$BASELINE_DIR" ]; then
    PREVIOUS_DIR="${BASELINE_DIR}.previous.$$"
    mv "$BASELINE_DIR" "$PREVIOUS_DIR"
fi
if ! mv "$STAGING_DIR" "$BASELINE_DIR"; then
    echo "❌ 无法启用新基线；上一份有效基线将自动恢复。" >&2
    exit 1
fi
STAGING_DIR=""
if [ -n "$PREVIOUS_DIR" ] && [ -d "$PREVIOUS_DIR" ]; then
    rm -rf "$PREVIOUS_DIR"
fi
PREVIOUS_DIR=""
trap - EXIT

echo "BASELINE_QUALITY=${BASELINE_QUALITY}"
echo "✅ 基线已写入 ${BASELINE_DIR}/manifest.env (L1 哈希已锁入 l1_contract.sha256)"
echo "ℹ️  缺失的全量测试、核心回归、冒烟、静态或性能命令会进入看门狗尚未验证清单；未验证项永不判 PASS。"
