#!/usr/bin/env bash
# ==============================================================================
# Layer 1 机械看门狗门禁: scripts/watchdog_gate.sh
# 用法:
#   watchdog_gate.sh [--risk R0|R1|R2|R3] [--mode M1|M2|M3|M4]
#                    [--repro-cmd <cmd>] [--flake-proof <file>]
#                    [--allow-unverified] [--require-waiver-adr]
#                    [--contract <path>] [--config <path>] [--base <ref>] [--skip-bench]
#   兼容旧位置参数: watchdog_gate.sh [repro-target] [base-ref]
# 退出码:
#   - 0   : 门禁通过（输出 VERDICT=PASS | PARTIAL | WAIVED）
#   - 101 : 目标复现 / 新增 AC 失败（含 REPRO_REPEAT 抖动失败）
#   - 102 : 全量测试或核心回归出现新增失败（且无有效 Flake 隔离证据）
#   - 103 : 性能/体积相对基线劣化超预算（或 PERF_CRITICAL 缺少基准）
#   - 104 : 测试删改/跳测篡改、基线证据篡改、L1 未授权修改或 M4 Oracle 篡改
#   - 105 : 静态/类型检查失败
#   - 106 : 契约未确认、基线缺失、空操作假命令、配置漂移或缺少豁免 ADR
#   - 107 : 契约结构/分级违规（L3 混入 L1/L2）或基线本身含未确认失败
#   - 108 : 端到端冒烟失败
#   - 109 : 超出任务范围边界 (MAX_DIFF_FILES / ALLOWED_PATHS)
#   - 110 : 实测 Diff 风险超出声明档位 (ESCALATE_RISK)
# ==============================================================================
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

# 保存显式环境变量（避免被 workflow.config 中的默认值覆盖）
ENV_RISK="${RISK:-}"
ENV_MODE="${MODE:-}"
ENV_REPRO_CMD="${REPRO_CMD:-}"
ENV_FLAKE_PROOF="${FLAKE_PROOF:-}"
ENV_ALLOW_UNVERIFIED="${ALLOW_UNVERIFIED:-}"
ENV_REQUIRE_WAIVER_ADR="${REQUIRE_WAIVER_ADR:-}"
ENV_MAX_DIFF_FILES="${MAX_DIFF_FILES:-}"
ENV_ALLOWED_PATHS="${ALLOWED_PATHS:-}"
ENV_ALLOW_TEST_EDIT="${ALLOW_TEST_EDIT:-}"
ENV_REPRO_REPEAT="${REPRO_REPEAT:-}"
ENV_SKIP_BENCH="${SKIP_BENCH:-}"
ENV_ORACLE_PATHS="${ORACLE_PATHS:-}"
ENV_BENCH_THRESHOLD="${BENCH_THRESHOLD:-}"
ENV_BENCH_BUDGET_PCT="${BENCH_BUDGET_PCT:-}"
ENV_BENCH_HIGHER_IS_BETTER="${BENCH_HIGHER_IS_BETTER:-}"
ENV_PERF_CRITICAL="${PERF_CRITICAL:-}"

CLI_RISK=""
CLI_MODE=""
CLI_REPRO_CMD=""
CLI_FLAKE_PROOF=""
CLI_ALLOW_UNVERIFIED=""
CLI_REQUIRE_WAIVER_ADR=""
CLI_CONTRACT=""
CLI_BASE_REF=""
CLI_SKIP_BENCH=""
CONFIG_PATH=".agents/workflow.config"
POS_ARGS=()

usage() {
    cat >&2 <<'EOF'
用法:
  watchdog_gate.sh [--risk R0|R1|R2|R3] [--mode M1|M2|M3|M4] [--repro-cmd <cmd>]
                   [--flake-proof <file>] [--allow-unverified] [--require-waiver-adr]
                   [--contract <path>] [--config <path>] [--base <ref>] [--skip-bench]
  兼容位置参数: watchdog_gate.sh [repro-target] [base-ref]
EOF
    exit 106
}

while [ "$#" -gt 0 ]; do
    case "$1" in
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
        --repro-cmd)
            [ "$#" -ge 2 ] || usage
            CLI_REPRO_CMD="$2"
            shift 2
            ;;
        --flake-proof)
            [ "$#" -ge 2 ] || usage
            CLI_FLAKE_PROOF="$2"
            shift 2
            ;;
        --allow-unverified)
            CLI_ALLOW_UNVERIFIED="1"
            shift
            ;;
        --require-waiver-adr)
            CLI_REQUIRE_WAIVER_ADR="1"
            shift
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
        --base)
            [ "$#" -ge 2 ] || usage
            CLI_BASE_REF="$2"
            shift 2
            ;;
        --skip-bench)
            CLI_SKIP_BENCH="1"
            shift
            ;;
        -h|--help)
            usage
            ;;
        -*)
            echo "❌ [106] 未知参数: $1" >&2
            echo "VERDICT=FAIL"
            exit 106
            ;;
        *)
            POS_ARGS+=("$1")
            shift
            ;;
    esac
done

REPRO_TARGET=""
BASE_REF_ARG=""
if [ "${#POS_ARGS[@]}" -ge 1 ]; then
    REPRO_TARGET="${POS_ARGS[0]}"
fi
if [ "${#POS_ARGS[@]}" -ge 2 ]; then
    BASE_REF_ARG="${POS_ARGS[1]}"
fi

TEST_CMD=""
LINT_CMD=""
BENCH_CMD=""
CORE_REGRESSION_CMD=""
SMOKE_CMD=""
FAILURE_SIGNATURE_CMD=""
TEST_DIR="tests"
BASE_TAG=""
CONTRACT_PATH=".agents/PROJECT_CONTRACT.md"
BENCH_THRESHOLD=""
BENCH_BUDGET_PCT=""
BENCH_HIGHER_IS_BETTER=""
PERF_CRITICAL=""
ALLOW_TEST_EDIT="0"
ALLOW_UNVERIFIED="0"
REQUIRE_WAIVER_ADR="0"
REPRO_REPEAT="1"
MAX_DIFF_FILES=""
ALLOWED_PATHS=""
SKIP_BENCH="0"
ORACLE_PATHS=""
PROTECTED_PATHS=""
BASELINE_DIR="${BASELINE_DIR:-.agents/baseline}"
UNVERIFIED=()
QUARANTINED_FLAKE=0
NON_GIT_PARTIAL=0
BASELINE_FAILURE_SIGNATURE=""
export PYTHONPATH="${PYTHONPATH:-.}"

fail() {
    local code="$1"
    shift
    echo "❌ [$code] $*"
    echo "VERDICT=FAIL"
    exit "$code"
}

if [ -f "$CONFIG_PATH" ]; then
    # shellcheck disable=SC1090
    if ! source "$CONFIG_PATH"; then
        fail 106 "本地证据配置无法加载: $CONFIG_PATH"
    fi
fi

CONFIG_BASE_TAG="${BASE_TAG:-}"

# 合并优先级：CLI > Env > workflow.config > 默认值
RISK="${CLI_RISK:-${ENV_RISK:-R2}}"
MODE="${CLI_MODE:-${ENV_MODE:-}}"
REPRO_TARGET="${CLI_REPRO_CMD:-${REPRO_TARGET:-${ENV_REPRO_CMD:-}}}"
FLAKE_PROOF="${CLI_FLAKE_PROOF:-${ENV_FLAKE_PROOF:-}}"
ALLOW_UNVERIFIED="${CLI_ALLOW_UNVERIFIED:-${ENV_ALLOW_UNVERIFIED:-${ALLOW_UNVERIFIED:-0}}}"
REQUIRE_WAIVER_ADR="${CLI_REQUIRE_WAIVER_ADR:-${ENV_REQUIRE_WAIVER_ADR:-${REQUIRE_WAIVER_ADR:-0}}}"
ALLOW_TEST_EDIT="${ENV_ALLOW_TEST_EDIT:-${ALLOW_TEST_EDIT:-0}}"
REPRO_REPEAT="${ENV_REPRO_REPEAT:-${REPRO_REPEAT:-1}}"
MAX_DIFF_FILES="${ENV_MAX_DIFF_FILES:-${MAX_DIFF_FILES:-}}"
ALLOWED_PATHS="${ENV_ALLOWED_PATHS:-${ALLOWED_PATHS:-}}"
SKIP_BENCH="${CLI_SKIP_BENCH:-${ENV_SKIP_BENCH:-${SKIP_BENCH:-0}}}"
if [ -n "$CLI_CONTRACT" ]; then
    CONTRACT_PATH="$CLI_CONTRACT"
fi
CONTRACT_PATH="${CONTRACT_PATH:-.agents/PROJECT_CONTRACT.md}"
if [ -n "$ENV_ORACLE_PATHS" ]; then
    ORACLE_PATHS="$ENV_ORACLE_PATHS"
fi
BENCH_THRESHOLD="${ENV_BENCH_THRESHOLD:-${ENV_BENCH_BUDGET_PCT:-${BENCH_THRESHOLD:-${BENCH_BUDGET_PCT:-3}}}}"
BENCH_HIGHER_IS_BETTER="${ENV_BENCH_HIGHER_IS_BETTER:-${BENCH_HIGHER_IS_BETTER:-0}}"
PERF_CRITICAL="${ENV_PERF_CRITICAL:-${PERF_CRITICAL:-0}}"

EXPLICIT_BASE_REF="${CLI_BASE_REF:-${BASE_REF_ARG:-}}"
if [ -n "$EXPLICIT_BASE_REF" ]; then
    BASE_TAG="$EXPLICIT_BASE_REF"
elif [ -z "$BASE_TAG" ] && git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    BASE_TAG=$(git tag -l "pre-fix-*" "pre-feature-*" | tail -n 1 || true)
fi

case "$RISK" in
    R0|R1|R2|R3) ;;
    *) fail 106 "--risk / RISK 只能是 R0|R1|R2|R3，当前值: ${RISK}" ;;
esac
if [ -n "$MODE" ]; then
    case "$MODE" in
        M1|M2|M3|M4) ;;
        *) fail 106 "--mode / MODE 只能是 M1|M2|M3|M4，当前值: ${MODE}" ;;
    esac
fi
if ! [[ "$REPRO_REPEAT" =~ ^[1-9][0-9]*$ ]]; then
    fail 106 "REPRO_REPEAT 必须是正整数，当前值: ${REPRO_REPEAT}"
fi
if [ -n "$MAX_DIFF_FILES" ] && ! [[ "$MAX_DIFF_FILES" =~ ^[1-9][0-9]*$ ]]; then
    fail 106 "MAX_DIFF_FILES 必须是正整数，当前值: ${MAX_DIFF_FILES}"
fi

is_dummy_cmd() {
    local re='^[[:space:]]*(true|:|exit([[:space:]]+0)?)[[:space:]]*(;+[[:space:]]*(true|:|exit([[:space:]]+0)?)[[:space:]]*)*$'
    [[ "$1" =~ $re ]]
}

detect_test_cmd() {
    if [ -n "$TEST_CMD" ]; then
        echo "$TEST_CMD"
    elif [ -f "package.json" ]; then
        echo "npm test --silent"
    elif [ -f "Cargo.toml" ]; then
        echo "cargo test --quiet"
    elif [ -f "go.mod" ]; then
        echo "go test ./..."
    elif [ -f "pyproject.toml" ] || [ -f "pytest.ini" ] || [ -f "requirements.txt" ] || [ -f "setup.py" ] \
        || { [ -d "$TEST_DIR" ] && find "$TEST_DIR" -maxdepth 2 -name '*.py' -print -quit | grep -q .; }; then
        if command -v pytest >/dev/null 2>&1; then
            echo "pytest -q"
        else
            echo "python3 -m unittest discover -s ${TEST_DIR}"
        fi
    fi
}

detect_lint_cmd() {
    if [ -n "$LINT_CMD" ]; then
        echo "$LINT_CMD"
    elif command -v flake8 >/dev/null 2>&1 \
        && find . -path './.git' -prune -o -path './node_modules' -prune -o -name '*.py' -print -quit | grep -q .; then
        echo "flake8 . --count --select=E9,F63,F7,F82 --show-source --statistics"
    fi
}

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

read_front_matter_value() {
    local key="$1"
    sed -n "s/^${key}:[[:space:]]*\"\{0,1\}\([^\"]*\)\"\{0,1\}[[:space:]]*$/\1/p" "$CONTRACT_PATH" | head -n 1 | sed -E 's/^[[:space:]]+|[[:space:]]+$//g'
}

command_checksum() {
    local label="$1" command_value="$2" baseline_value current_value
    baseline_value=$(cat "${BASELINE_DIR}/${label}.cmd" 2>/dev/null || true)
    current_value=$(sha256_text "$command_value")
    [ "$baseline_value" = "$current_value" ]
}

run_and_capture() {
    local command_value="$1" output_file status=0
    output_file=$(mktemp "${TMPDIR:-/tmp}/watchdog-cmd.XXXXXX")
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

extract_signatures() {
    sed -n 's/^SIGNATURE://p'
}

extract_bench_value() {
    awk 'NF { line = $0 } END {
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", line)
        print line
    }' | grep -E '^[-+]?[0-9]+([.][0-9]+)?([eE][-+]?[0-9]+)?$' || true
}

is_performance_regression() {
    awk -v base="$1" -v current="$2" -v threshold="$3" -v higher="$4" 'BEGIN {
        if (higher == 1) {
            allowed = base * (1 - threshold / 100)
            exit (current < allowed) ? 0 : 1
        }
        allowed = base * (1 + threshold / 100)
        exit (current > allowed) ? 0 : 1
    }'
}

record_unverified() {
    UNVERIFIED+=("$1")
    echo "⚠️  [未验证] $1"
}

run_repro_target() {
    local target="$1"
    if [ ! -f "$target" ]; then
        bash -c "$target"
        return $?
    fi
    case "$target" in
        *.py)
            if command -v pytest >/dev/null 2>&1 && [[ "$(basename "$target")" == test_* ]]; then
                pytest -q "$target"
            else
                python3 "$target"
            fi
            ;;
        *.sh) bash "$target" ;;
        *.js|*.mjs) node "$target" ;;
        *.spec.ts|*.test.ts) npx playwright test "$target" ;;
        *) "$target" ;;
    esac
}

run_repro_with_repeat() {
    local repro_run
    for ((repro_run = 1; repro_run <= REPRO_REPEAT; repro_run++)); do
        if ! run_repro_target "$REPRO_TARGET"; then
            fail 101 "目标复现或新增 AC 测试仍失败 (第 ${repro_run}/${REPRO_REPEAT} 次)。"
        fi
    done
    if [ "$REPRO_REPEAT" -gt 1 ]; then
        echo "✅ [复现通过] 目标复现已转绿 (连续 ${REPRO_REPEAT} 次)。"
    else
        echo "✅ [复现通过] 目标复现已转绿。"
    fi
}

check_dummy_commands() {
    local cmd_var cmd_val
    for cmd_var in REPRO_TARGET TEST_CMD CORE_REGRESSION_CMD SMOKE_CMD LINT_CMD BENCH_CMD; do
        cmd_val="${!cmd_var}"
        if [ -n "$cmd_val" ] && is_dummy_cmd "$cmd_val"; then
            fail 106 "拒绝空操作假验证命令: ${cmd_var}=${cmd_val}"
        fi
    done
}

collect_modified_files() {
    local base_ref="${1:-}"
    if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        return 0
    fi
    {
        if [ -n "$base_ref" ] && git rev-parse --verify "${base_ref}^{commit}" >/dev/null 2>&1; then
            git -c core.quotepath=false diff --name-only --find-renames "$base_ref" -- . ':(exclude).agents' ':(exclude)项目工作流/本地交接' 2>/dev/null || true
        else
            git -c core.quotepath=false diff --name-only -- . ':(exclude).agents' ':(exclude)项目工作流/本地交接' 2>/dev/null || true
            git -c core.quotepath=false diff --cached --name-only -- . ':(exclude).agents' ':(exclude)项目工作流/本地交接' 2>/dev/null || true
        fi
        git -c core.quotepath=false ls-files --others --exclude-standard -- . ':(exclude).agents' ':(exclude)项目工作流/本地交接' 2>/dev/null || true
    } | sed 's|^\./||; /^[[:space:]]*$/d' | sort -u
}

check_test_tampering() {
    local base_ref="$1"
    [ "$ALLOW_TEST_EDIT" = "1" ] && return 0

    if [ -d "$TEST_DIR" ]; then
        local tampered_tests=""
        tampered_tests=$(git -c core.quotepath=false diff --name-status --find-renames "$base_ref" -- "$TEST_DIR" 2>/dev/null \
            | awk -F'\t' '$1 ~ /^(M|D|R|C|T)/ { print $2; if (NF >= 3 && $3 != "") print $3 }' || true)
        if [ -n "$REPRO_TARGET" ]; then
            local repro_rel="${REPRO_TARGET#./}"
            if ! git cat-file -e "${base_ref}:${repro_rel}" 2>/dev/null; then
                tampered_tests=$(printf '%s\n' "$tampered_tests" | grep -vxF "$repro_rel" || true)
            fi
        fi
        if [ -n "$tampered_tests" ]; then
            printf '%s\n' "$tampered_tests" | sed 's/^/    - /'
            fail 104 "检测到未经授权修改或删除既有测试文件。"
        fi
    fi

    local cheat_patterns='(\.skip\(|(^|[^A-Za-z0-9_])(xit|xdescribe|xtest|it\.skip|test\.skip|describe\.skip)[[:space:]]*\(|@pytest\.mark\.skip|@pytest\.mark\.xfail|@unittest\.skip|pytest\.skip\(|\.only\(|sys\.exit\(0\)|os\._exit\(0\))'
    local diff_added="" cheat_hits=""
    if [ -d "$TEST_DIR" ]; then
        diff_added=$(git -c core.quotepath=false diff "$base_ref" -- "$TEST_DIR" 2>/dev/null | grep -E '^\+[^+]' || true)
        cheat_hits=$(printf '%s\n' "$diff_added" | grep -E "$cheat_patterns" || true)
        if [ -n "$cheat_hits" ]; then
            printf '%s\n' "$cheat_hits" | head -n 5 | sed 's/^/    /'
            fail 104 "检测到疑似跳过测试或强制绿灯的逃逸指令。"
        fi
        # 同时检查 TEST_DIR 中未跟踪的新增测试文件
        local ut_file=""
        while IFS= read -r ut_file; do
            [ -n "$ut_file" ] && [ -f "$ut_file" ] || continue
            cheat_hits=$(grep -En "$cheat_patterns" "$ut_file" 2>/dev/null || true)
            if [ -n "$cheat_hits" ]; then
                printf '%s\n' "$cheat_hits" | head -n 5 | awk -v p="$ut_file" '{ print "    " p ":" $0 }'
                fail 104 "检测到新增测试文件包含跳测或强制绿灯指令 (${ut_file})。"
            fi
        done < <(git -c core.quotepath=false ls-files --others --exclude-standard -- "$TEST_DIR" 2>/dev/null || true)
    fi

    # 检查仓库内其他命名符合测试特征的变更文件
    local cf=""
    while IFS= read -r cf; do
        [ -n "$cf" ] || continue
        local bname
        bname=$(basename "$cf")
        case "$bname" in
            test_*|*_test.*|*.test.*|*.spec.*)
                if git ls-files --error-unmatch "$cf" >/dev/null 2>&1; then
                    cheat_hits=$(git -c core.quotepath=false diff "$base_ref" -- "$cf" 2>/dev/null | grep -E '^\+[^+]' | grep -E "$cheat_patterns" || true)
                elif [ -f "$cf" ]; then
                    cheat_hits=$(grep -En "$cheat_patterns" "$cf" 2>/dev/null || true)
                fi
                if [ -n "$cheat_hits" ]; then
                    printf '%s\n' "$cheat_hits" | head -n 5 | awk -v p="$cf" '{ print "    " p ":" $0 }'
                    fail 104 "检测到测试文件包含跳测或强制绿灯指令 (${cf})。"
                fi
                ;;
        esac
    done < <(collect_modified_files "$base_ref")
}

# 严格 Flake 隔离证据核验：
# 必须同时满足：
#   (a) FLAKE_PROOF_BASIS=base_commit_fail 或 FLAKE_PROOF_BASIS=nondeterministic_repeat
#   (b) FLAKE_TOUCHED_SYMBOLS_DISJOINT=true
#   (c) 证据日志正文非空，且每条新增失败签名均在正文中有匹配日志行
#   (d) 任何改动过的源文件均不得出现在 FLAKE_FAILURE_FILES 中
validate_flake_proof() {
    local proof_file="$1" new_failures="$2" base_ref="$3" raw_output_file="${4:-}"
    [ -n "$proof_file" ] && [ -f "$proof_file" ] && [ -s "$proof_file" ] || return 1

    if ! grep -Eq '^FLAKE_PROOF_BASIS=(base_commit_fail|nondeterministic_repeat)[[:space:]]*$' "$proof_file"; then
        echo "    [Flake 核验失败] 缺少合法 FLAKE_PROOF_BASIS=base_commit_fail|nondeterministic_repeat" >&2
        return 1
    fi
    if ! grep -Eq '^FLAKE_TOUCHED_SYMBOLS_DISJOINT=true[[:space:]]*$' "$proof_file"; then
        echo "    [Flake 核验失败] 缺少 FLAKE_TOUCHED_SYMBOLS_DISJOINT=true" >&2
        return 1
    fi

    local proof_body
    proof_body=$(mktemp "${TMPDIR:-/tmp}/flake-body.XXXXXX")
    grep -Ev '^(FLAKE_PROOF_BASIS|FLAKE_TOUCHED_SYMBOLS_DISJOINT|FLAKE_FAILURE_FILES)=' "$proof_file" \
        | sed '/^[[:space:]]*$/d' >"$proof_body" || true

    if [ ! -s "$proof_body" ]; then
        rm -f "$proof_body"
        echo "    [Flake 核验失败] 证据文件缺少非空复现日志正文" >&2
        return 1
    fi

    local sig=""
    while IFS= read -r sig; do
        [ -n "$sig" ] || continue
        case "$sig" in
            UNCLASSIFIED_*)
                # 对未分类退出码失败，至少要求原始失败输出中某条非空行出现在证据日志正文中
                if [ -n "$raw_output_file" ] && [ -s "$raw_output_file" ]; then
                    local matched_raw=0 rline=""
                    while IFS= read -r rline; do
                        rline=$(printf '%s' "$rline" | sed -E 's/^[[:space:]]+|[[:space:]]+$//g')
                        [ -n "$rline" ] || continue
                        if grep -Fq "$rline" "$proof_body"; then
                            matched_raw=1
                            break
                        fi
                    done < <(grep -v '^SIGNATURE:' "$raw_output_file" || true)
                    if [ "$matched_raw" -ne 1 ]; then
                        rm -f "$proof_body"
                        echo "    [Flake 核验失败] 证据日志未包含本次失败的日志内容" >&2
                        return 1
                    fi
                fi
                ;;
            *)
                if ! grep -Fq "$sig" "$proof_body"; then
                    rm -f "$proof_body"
                    echo "    [Flake 核验失败] 证据日志未匹配失败签名: ${sig}" >&2
                    return 1
                fi
                ;;
        esac
    done <<<"$new_failures"
    rm -f "$proof_body"

    # 校验必填 FLAKE_FAILURE_FILES 与当前改动源文件无交集（仅按逗号/冒号/制表符/换行拆分，保留含空格路径）
    local failure_files_raw
    failure_files_raw=$(sed -n 's/^FLAKE_FAILURE_FILES=[[:space:]]*//p' "$proof_file" | tr '\r' '\n' || true)
    if [ -z "$(printf '%s' "$failure_files_raw" | tr -d '[:space:],:')" ]; then
        echo "    [Flake 核验失败] 缺少非空 FLAKE_FAILURE_FILES=（必须声明失败关联文件以验证无交集）" >&2
        return 1
    fi
    local mod_files_tmp fail_files_tmp ff=""
    mod_files_tmp=$(mktemp "${TMPDIR:-/tmp}/flake-mod.XXXXXX")
    fail_files_tmp=$(mktemp "${TMPDIR:-/tmp}/flake-ff.XXXXXX")
    collect_modified_files "$base_ref" >"$mod_files_tmp"
    printf '%s\n' "$failure_files_raw" | tr ',:\t' '\n\n\n' | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//; s|^\./||' | sed '/^[[:space:]]*$/d' >"$fail_files_tmp"

    if [ ! -s "$fail_files_tmp" ]; then
        rm -f "$mod_files_tmp" "$fail_files_tmp"
        echo "    [Flake 核验失败] FLAKE_FAILURE_FILES 解析后为空" >&2
        return 1
    fi

    while IFS= read -r ff; do
        [ -n "$ff" ] || continue
        if grep -Fxq "$ff" "$mod_files_tmp"; then
            rm -f "$mod_files_tmp" "$fail_files_tmp"
            echo "    [Flake 核验失败] 改动文件 ${ff} 出现在 FLAKE_FAILURE_FILES 中，拒绝隔离！" >&2
            return 1
        fi
    done <"$fail_files_tmp"
    rm -f "$mod_files_tmp" "$fail_files_tmp"

    return 0
}

echo "🐕 ==========================================================="
echo "   [Layer 1 看门狗] Risk=${RISK}${MODE:+ | Mode=${MODE}}"
echo "==========================================================="

check_dummy_commands

# ------------------------------------------------------------------------------
# Step 1 (所有风险档): 基线提交防绕过校验 + 动态 Diff 风险升级 (Exit 110) + 范围边界 (Exit 109)
# ------------------------------------------------------------------------------
LOCKED_BASELINE_SHA=""
if { [ "$RISK" = "R2" ] || [ "$RISK" = "R3" ] || [ "$MODE" = "M4" ]; } && [ -f "${BASELINE_DIR}/manifest.env" ]; then
    LOCKED_BASELINE_SHA=$(sed -n 's/^BASELINE_SHA="\([^"]*\)"$/\1/p' "${BASELINE_DIR}/manifest.env" | head -n 1 || true)
    if [ -n "$LOCKED_BASELINE_SHA" ] && git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        # 严禁通过 --base 或 workflow.config 中 BASE_TAG 覆盖已锁定的基线提交 BASELINE_SHA
        if [ -n "$EXPLICIT_BASE_REF" ]; then
            EXPLICIT_BASE_SHA=$(git rev-parse --verify "${EXPLICIT_BASE_REF}^{commit}" 2>/dev/null || true)
            if [ -z "$EXPLICIT_BASE_SHA" ] || [ "$EXPLICIT_BASE_SHA" != "$LOCKED_BASELINE_SHA" ]; then
                fail 104 "检测到 --base (${EXPLICIT_BASE_REF}) 与已锁定基线提交 (${LOCKED_BASELINE_SHA:0:12}) 冲突，拒绝绕过基线审计！"
            fi
        fi
        if [ -n "$CONFIG_BASE_TAG" ]; then
            CFG_BASE_SHA=$(git rev-parse --verify "${CONFIG_BASE_TAG}^{commit}" 2>/dev/null || true)
            if [ -z "$CFG_BASE_SHA" ] || [ "$CFG_BASE_SHA" != "$LOCKED_BASELINE_SHA" ]; then
                fail 104 "检测到 workflow.config 中 BASE_TAG (${CONFIG_BASE_TAG}) 与已锁定基线提交 (${LOCKED_BASELINE_SHA:0:12}) 冲突，拒绝绕过基线审计！"
            fi
        fi
    fi
fi

DIFF_BASE_FOR_CHECK="$EXPLICIT_BASE_REF"
if [ -n "$LOCKED_BASELINE_SHA" ]; then
    DIFF_BASE_FOR_CHECK="$LOCKED_BASELINE_SHA"
fi

if [ -f "${SCRIPT_DIR}/diff_risk_check.sh" ]; then
    DIFF_ARGS=(--declared "$RISK" --contract "$CONTRACT_PATH" --config "$CONFIG_PATH")
    [ -n "$MODE" ] && DIFF_ARGS+=(--mode "$MODE")
    [ -n "$DIFF_BASE_FOR_CHECK" ] && DIFF_ARGS+=(--base "$DIFF_BASE_FOR_CHECK")

    DIFF_OUT=$(mktemp "${TMPDIR:-/tmp}/watchdog-diff.XXXXXX")
    diff_rc=0
    ORACLE_PATHS="$ORACLE_PATHS" PROTECTED_PATHS="$PROTECTED_PATHS" \
        bash "${SCRIPT_DIR}/diff_risk_check.sh" "${DIFF_ARGS[@]}" >"$DIFF_OUT" 2>&1 || diff_rc=$?
    cat "$DIFF_OUT"
    if [ "$diff_rc" -eq 110 ]; then
        rm -f "$DIFF_OUT"
        fail 110 "实际 Diff 风险超出声明档位 (${RISK})，触发强制升级 (ESCALATE_RISK)。"
    elif [ "$diff_rc" -ne 0 ]; then
        rm -f "$DIFF_OUT"
        fail 106 "diff_risk_check.sh 执行失败 (exit=${diff_rc})。"
    fi
    if grep -q '^VERDICT=PARTIAL$' "$DIFF_OUT"; then
        NON_GIT_PARTIAL=1
        record_unverified "非 Git 目录，无法执行完整 Diff 风险与防篡改核验。"
    fi
    rm -f "$DIFF_OUT"
fi

# 范围边界校验 (MAX_DIFF_FILES / ALLOWED_PATHS -> Exit 109)
SCOPE_BASE_REF="${LOCKED_BASELINE_SHA:-${EXPLICIT_BASE_REF:-${DIFF_BASE_FOR_CHECK:-${BASE_TAG:-}}}}"
if [ -z "$SCOPE_BASE_REF" ] && git rev-parse --verify HEAD >/dev/null 2>&1; then
    SCOPE_BASE_REF="HEAD"
fi
if { [ -n "$MAX_DIFF_FILES" ] || [ -n "$ALLOWED_PATHS" ]; } \
    && git rev-parse --is-inside-work-tree >/dev/null 2>&1 \
    && [ -n "$SCOPE_BASE_REF" ] \
    && git rev-parse --verify "${SCOPE_BASE_REF}^{commit}" >/dev/null 2>&1; then
    CHANGED_SCOPE_FILES=$(collect_modified_files "$SCOPE_BASE_REF")
    if [ -n "$REPRO_TARGET" ]; then
        REPRO_REL="${REPRO_TARGET#./}"
        if ! git cat-file -e "${SCOPE_BASE_REF}:${REPRO_REL}" 2>/dev/null; then
            CHANGED_SCOPE_FILES=$(printf '%s\n' "$CHANGED_SCOPE_FILES" | grep -vxF "$REPRO_REL" || true)
        fi
    fi
    if [ -n "$CHANGED_SCOPE_FILES" ]; then
        CHANGED_COUNT=$(printf '%s\n' "$CHANGED_SCOPE_FILES" | sed '/^[[:space:]]*$/d' | wc -l | tr -d ' ')
    else
        CHANGED_COUNT=0
    fi
    if [ -n "$MAX_DIFF_FILES" ] && [ "$CHANGED_COUNT" -gt "$MAX_DIFF_FILES" ]; then
        printf '%s\n' "$CHANGED_SCOPE_FILES" | sed 's/^/    - /'
        fail 109 "BLOCKED (109): scope boundary exceeded (changed=${CHANGED_COUNT} > MAX_DIFF_FILES=${MAX_DIFF_FILES})"
    fi
    if [ -n "$ALLOWED_PATHS" ] && [ "$CHANGED_COUNT" -gt 0 ]; then
        IFS=' ' read -r -a ALLOWED_TOKENS <<<"$(printf '%s' "$ALLOWED_PATHS" | tr ',\t\r\n' '    ')"
        if [ "${#ALLOWED_TOKENS[@]}" -gt 0 ]; then
            while IFS= read -r cfile; do
                [ -z "$cfile" ] && continue
                matched=0
                for prefix in "${ALLOWED_TOKENS[@]}"; do
                    prefix="${prefix#./}"
                    if [ -n "$prefix" ] && [[ "$cfile" == "${prefix}"* ]]; then
                        matched=1
                        break
                    fi
                done
                if [ "$matched" -ne 1 ]; then
                    fail 109 "BLOCKED (109): scope boundary exceeded (disallowed path: ${cfile})"
                fi
            done <<<"$CHANGED_SCOPE_FILES"
        fi
    fi
fi

# ------------------------------------------------------------------------------
# R0 快速通道（零基线/契约仪式，靠 Step 1 机械 Diff 兜底 + 可选轻量校验）
# ------------------------------------------------------------------------------
if [ "$RISK" = "R0" ] && [ "$MODE" != "M4" ]; then
    RAN_R0_CHECK=0
    if [ -n "$REPRO_TARGET" ]; then
        run_repro_with_repeat
        RAN_R0_CHECK=1
    fi
    if [ -n "$SMOKE_CMD" ]; then
        if ! bash -c "$SMOKE_CMD"; then
            fail 108 "R0 轻量冒烟失败。"
        fi
        echo "✅ [R0 冒烟通过]"
        RAN_R0_CHECK=1
    fi
    if [ -n "$LINT_CMD" ]; then
        if ! bash -c "$LINT_CMD"; then
            fail 105 "R0 静态/语法检查失败。"
        fi
        echo "✅ [R0 静态检查通过]"
    fi

    echo "---------------------------------------------------------------------------"
    if [ "$RAN_R0_CHECK" -eq 1 ] && [ "$NON_GIT_PARTIAL" -eq 0 ]; then
        echo "🏆 [看门狗结论 PASS] R0 范围兜底与轻量校验全部通过。"
        echo "VERDICT=PASS"
        exit 0
    fi
    if [ "$RAN_R0_CHECK" -eq 0 ]; then
        echo "⚠️  [未验证] R0 未执行 --repro-cmd 或 SMOKE_CMD，按证据铁律标记为 PARTIAL。"
    fi
    echo "🏆 [看门狗结论 PARTIAL] R0 机械范围检查通过，但缺少可执行功能校验。"
    echo "VERDICT=PARTIAL"
    exit 0
fi

# ------------------------------------------------------------------------------
# R1 常规路径（契约结构校验 + 测试防篡改 + 受影响/自动检测测试，不强制全量基线）
# ------------------------------------------------------------------------------
if [ "$RISK" = "R1" ] && [ "$MODE" != "M4" ]; then
    if [ -f "${SCRIPT_DIR}/contract_check.sh" ]; then
        CC_OUT=$(mktemp "${TMPDIR:-/tmp}/watchdog-cc.XXXXXX")
        cc_rc=0
        bash "${SCRIPT_DIR}/contract_check.sh" --contract "$CONTRACT_PATH" --config "$CONFIG_PATH" >"$CC_OUT" 2>&1 || cc_rc=$?
        if [ "$cc_rc" -eq 107 ]; then
            cat "$CC_OUT"
            rm -f "$CC_OUT"
            fail 107 "项目契约结构或 L1/L2/L3 认知隔离校验失败。"
        fi
        if grep -q '^CONTRACT_STATUS=STALE$' "$CC_OUT"; then
            echo "⚠️  [契约提醒] 检测到过时的 L2 锚点："
            grep '^STALE:' "$CC_OUT" | sed 's/^/    /' || true
        fi
        rm -f "$CC_OUT"
    fi

    R1_BASE_REF="${EXPLICIT_BASE_REF:-${BASE_TAG:-}}"
    if [ -z "$R1_BASE_REF" ] && git rev-parse --verify HEAD >/dev/null 2>&1; then
        R1_BASE_REF="HEAD"
    fi
    if git rev-parse --is-inside-work-tree >/dev/null 2>&1 \
        && [ -n "$R1_BASE_REF" ] \
        && git rev-parse --verify "${R1_BASE_REF}^{commit}" >/dev/null 2>&1; then
        check_test_tampering "$R1_BASE_REF"
        echo "✅ [R1 测试完整性通过]"
    else
        record_unverified "缺少 Git 基线引用，无法执行 R1 测试防篡改审计。"
    fi

    R1_RESOLVED_TEST_CMD=$(detect_test_cmd)
    R1_RESOLVED_LINT_CMD=$(detect_lint_cmd)

    # RAN_R1_TEST_CHECK 仅由真实测试/复现/冒烟置位；单跑 LINT_CMD 绝不允许升格 PASS
    RAN_R1_TEST_CHECK=0
    if [ -n "$REPRO_TARGET" ]; then
        run_repro_with_repeat
        RAN_R1_TEST_CHECK=1
    fi
    if [ -n "$CORE_REGRESSION_CMD" ]; then
        if ! bash -c "$CORE_REGRESSION_CMD"; then
            fail 102 "R1 核心回归失败。"
        fi
        echo "✅ [R1 核心回归通过]"
        RAN_R1_TEST_CHECK=1
    fi
    if [ -n "$SMOKE_CMD" ]; then
        if ! bash -c "$SMOKE_CMD"; then
            fail 108 "R1 端到端冒烟失败。"
        fi
        echo "✅ [R1 端到端冒烟通过]"
        RAN_R1_TEST_CHECK=1
    fi
    if [ -n "$R1_RESOLVED_TEST_CMD" ] && [ -z "$CORE_REGRESSION_CMD" ]; then
        if ! bash -c "$R1_RESOLVED_TEST_CMD"; then
            fail 102 "R1 测试命令执行失败 (${R1_RESOLVED_TEST_CMD})。"
        fi
        echo "✅ [R1 测试命令通过] (${R1_RESOLVED_TEST_CMD})"
        RAN_R1_TEST_CHECK=1
    fi
    if [ -n "$R1_RESOLVED_LINT_CMD" ]; then
        if ! bash -c "$R1_RESOLVED_LINT_CMD"; then
            fail 105 "R1 静态检查失败 (${R1_RESOLVED_LINT_CMD})。"
        fi
        echo "✅ [R1 静态检查通过] (${R1_RESOLVED_LINT_CMD})"
    fi

    echo "---------------------------------------------------------------------------"
    if [ "$RAN_R1_TEST_CHECK" -eq 1 ] && [ "$NON_GIT_PARTIAL" -eq 0 ] && [ "${#UNVERIFIED[@]}" -eq 0 ]; then
        echo "🏆 [看门狗结论 PASS] R1 门禁全部通过。"
        echo "VERDICT=PASS"
        exit 0
    fi
    if [ "$RAN_R1_TEST_CHECK" -eq 0 ]; then
        echo "⚠️  [未验证] R1 未执行任何测试/复现/冒烟命令（仅静态检查不等于 PASS），按证据铁律标记为 PARTIAL。"
    fi
    echo "🏆 [看门狗结论 PARTIAL] R1 已执行项通过，存在未验证缺口。"
    echo "VERDICT=PARTIAL"
    exit 0
fi

# ------------------------------------------------------------------------------
# R2 / R3 / M4 完整严格门禁路径
# ------------------------------------------------------------------------------
echo "🔍 [门禁 0] 校验三级认知契约、基线证据摘要、L1 锁与 Oracle 锁..."
if [ ! -f "$CONTRACT_PATH" ]; then
    fail 107 "缺少 ${CONTRACT_PATH}；先执行项目契约初始化。"
fi
if [ -f "${SCRIPT_DIR}/contract_check.sh" ]; then
    CC_OUT=$(mktemp "${TMPDIR:-/tmp}/watchdog-cc.XXXXXX")
    cc_rc=0
    bash "${SCRIPT_DIR}/contract_check.sh" --contract "$CONTRACT_PATH" --config "$CONFIG_PATH" --require >"$CC_OUT" 2>&1 || cc_rc=$?
    if [ "$cc_rc" -eq 107 ]; then
        cat "$CC_OUT"
        rm -f "$CC_OUT"
        fail 107 "项目契约结构或 L1/L2/L3 认知隔离校验失败。"
    fi
    if grep -q '^CONTRACT_STATUS=STALE$' "$CC_OUT"; then
        echo "⚠️  [契约过时提示] 检测到以下 L2 锚点已过时（可依据现行代码实证就地刷新 L2）："
        grep '^STALE:' "$CC_OUT" | sed 's/^/    /' || true
    fi
    rm -f "$CC_OUT"
fi

CONTRACT_STATUS=$(read_front_matter_value "contract_status")
if [ "$CONTRACT_STATUS" != "CONFIRMED" ]; then
    fail 106 "项目契约状态为 ${CONTRACT_STATUS:-空}，未由用户确认。"
fi
if grep -Fq '{{' "$CONTRACT_PATH"; then
    fail 106 "项目契约仍存在 {{...}} 占位符。"
fi
if [ ! -f "${BASELINE_DIR}/manifest.env" ]; then
    fail 106 "缺少可信基线；动工前先运行 ./scripts/capture_baseline.sh --strict。"
fi
EXPECTED_EVIDENCE_DIGEST=$(cat "${BASELINE_DIR}/evidence.sha256" 2>/dev/null || true)
if [ -z "$EXPECTED_EVIDENCE_DIGEST" ]; then
    fail 106 "缺少基线证据摘要；重新运行 capture_baseline.sh。"
fi
if [ "$(evidence_digest "$BASELINE_DIR")" != "$EXPECTED_EVIDENCE_DIGEST" ]; then
    fail 104 "可信基线的清单、失败签名、L1 哈希、Oracle 哈希或性能数值被篡改；重新捕获基线。"
fi

# shellcheck disable=SC1090
source "${BASELINE_DIR}/manifest.env" || fail 106 "基线清单不可读。"

if [ "${BASELINE_QUALITY:-TRUSTED}" != "TRUSTED" ]; then
    record_unverified "当前基线质量为 ${BASELINE_QUALITY}，非严格干净基线。"
fi
if [ ! -f "${BASELINE_DIR}/signature.cmd" ]; then
    fail 106 "基线缺少失败签名命令记录；重新运行 capture_baseline.sh。"
fi

# L1-only 契约完整性锁定（刷新 L2 锚点绝不误触 Exit 104；篡改 L1 必拦 Exit 104）
EXPECTED_L1_HASH=$(cat "${BASELINE_DIR}/l1_contract.sha256" 2>/dev/null | tr -d '[:space:]' || true)
if [ -z "$EXPECTED_L1_HASH" ]; then
    EXPECTED_L1_HASH="${BASELINE_L1_CONTRACT_SHA256:-}"
fi
if [ -z "$EXPECTED_L1_HASH" ]; then
    fail 106 "基线缺少 l1_contract.sha256；请重新运行 capture_baseline.sh。"
fi
CURRENT_L1_HASH=$(bash "${SCRIPT_DIR}/contract_check.sh" --contract "$CONTRACT_PATH" --config "$CONFIG_PATH" --l1-hash 2>/dev/null || true)
if [ -z "$CURRENT_L1_HASH" ]; then
    fail 107 "无法计算当前项目契约 ## L1. 哈希。"
fi
if [ "$CURRENT_L1_HASH" != "$EXPECTED_L1_HASH" ]; then
    fail 104 "检测到 ## L1. 用户规范被未经授权修改；须经用户裁决并重新捕获基线！"
fi

# M4 / Oracle 锁完整性核验（Exit 104：含目录成员与符号链接防阴影新增检查）
if [ -s "${BASELINE_DIR}/oracle.sha256" ] || [ -s "${BASELINE_DIR}/oracle.dirs" ]; then
    if [ -s "${BASELINE_DIR}/oracle.sha256" ]; then
        while IFS= read -r oline; do
            [ -n "$oline" ] || continue
            expected_ohash="${oline%%  *}"
            ofile="${oline#*  }"
            if [ -L "$ofile" ] || [ ! -f "$ofile" ]; then
                fail 104 "锁定 Oracle 文件被替换为符号链接、删除或缺失: ${ofile}"
            fi
            actual_ohash=$(sha256_file "$ofile")
            if [ "$actual_ohash" != "$expected_ohash" ]; then
                fail 104 "检测到锁定 Oracle/基准脚本被篡改: ${ofile}"
            fi
        done <"${BASELINE_DIR}/oracle.sha256"
    fi
    if [ -s "${BASELINE_DIR}/oracle.dirs" ]; then
        ORACLE_EXP_TMP=$(mktemp "${TMPDIR:-/tmp}/oracle-exp.XXXXXX")
        ORACLE_LIVE_TMP=$(mktemp "${TMPDIR:-/tmp}/oracle-live.XXXXXX")
        : >"$ORACLE_EXP_TMP"
        : >"$ORACLE_LIVE_TMP"
        if [ -s "${BASELINE_DIR}/oracle.sha256" ]; then
            awk '{ sub(/^[^[:space:]]+[[:space:]]+/, ""); sub(/^\.\//, ""); if (NF) print }' "${BASELINE_DIR}/oracle.sha256" \
                | LC_ALL=C sort -u >"$ORACLE_EXP_TMP"
        fi
        while IFS= read -r odir; do
            [ -n "$odir" ] || continue
            if [ -L "$odir" ] || [ ! -d "$odir" ]; then
                rm -f "$ORACLE_EXP_TMP" "$ORACLE_LIVE_TMP"
                fail 104 "锁定 Oracle 目录被替换为符号链接、删除或缺失: ${odir}"
            fi
            ORACLE_SYMLINKS=$(find "$odir" -type l | sed 's|^\./||' || true)
            if [ -n "$ORACLE_SYMLINKS" ]; then
                rm -f "$ORACLE_EXP_TMP" "$ORACLE_LIVE_TMP"
                printf '%s\n' "$ORACLE_SYMLINKS" | sed 's/^/    - /'
                fail 104 "检测到锁定 Oracle 目录内存在未授权符号链接（防阴影劫持）。"
            fi
            find "$odir" \( -type f -o -type l \) | sed 's|^\./||' >>"$ORACLE_LIVE_TMP"
        done <"${BASELINE_DIR}/oracle.dirs"
        LC_ALL=C sort -u "$ORACLE_LIVE_TMP" -o "$ORACLE_LIVE_TMP"
        EXTRA_ORACLE_FILES=$(comm -13 "$ORACLE_EXP_TMP" "$ORACLE_LIVE_TMP" || true)
        rm -f "$ORACLE_EXP_TMP" "$ORACLE_LIVE_TMP"
        if [ -n "$EXTRA_ORACLE_FILES" ]; then
            printf '%s\n' "$EXTRA_ORACLE_FILES" | sed 's/^/    - /'
            fail 104 "检测到锁定 Oracle 目录内新增未授权文件或符号链接（防阴影劫持）。"
        fi
    fi
    echo "✅ [Oracle 锁通过] 全部锁定 Oracle 文件与目录成员零篡改。"
elif [ "$MODE" = "M4" ]; then
    if [ -n "$ORACLE_PATHS" ]; then
        fail 106 "M4 模式已配置 ORACLE_PATHS 但基线缺少 oracle.sha256；请先运行 capture_baseline.sh。"
    fi
    record_unverified "M4 模式未配置 ORACLE_PATHS / oracle.sha256 锁定外部验证尺子。"
fi

if ! [[ "$BENCH_THRESHOLD" =~ ^[0-9]+([.][0-9]+)?$ ]] \
    || ! awk -v threshold="$BENCH_THRESHOLD" 'BEGIN { exit !(threshold >= 0 && threshold <= 100) }'; then
    fail 106 "BENCH_THRESHOLD 必须是 0–100 之间的非负数，当前值: ${BENCH_THRESHOLD}"
fi
case "$BENCH_HIGHER_IS_BETTER" in
    0|1) ;;
    *) fail 106 "BENCH_HIGHER_IS_BETTER 只能是 0 或 1。" ;;
esac
case "$PERF_CRITICAL" in
    0|1) ;;
    *) fail 106 "PERF_CRITICAL 只能是 0 或 1。" ;;
esac
if [ "$BENCH_THRESHOLD" != "${BASELINE_BENCH_THRESHOLD:-}" ] \
    || [ "$BENCH_HIGHER_IS_BETTER" != "${BASELINE_HIGHER_IS_BETTER:-}" ] \
    || [ "$PERF_CRITICAL" != "${BASELINE_PERF_CRITICAL:-}" ]; then
    fail 106 "性能阈值、方向或关键性开关相对基线已改变；重新捕获基线。"
fi

RESOLVED_TEST_CMD=$(detect_test_cmd)
RESOLVED_LINT_CMD=$(detect_lint_cmd)
for record in test core smoke lint bench signature; do
    case "$record" in
        test) resolved="$RESOLVED_TEST_CMD" ;;
        core) resolved="$CORE_REGRESSION_CMD" ;;
        smoke) resolved="$SMOKE_CMD" ;;
        lint) resolved="$RESOLVED_LINT_CMD" ;;
        bench) resolved="$BENCH_CMD" ;;
        signature) resolved="$FAILURE_SIGNATURE_CMD" ;;
    esac
    if ! command_checksum "$record" "$resolved"; then
        fail 106 "${record} 证据命令相对基线已改变；重新运行 capture_baseline.sh。"
    fi
done

KNOWN_FAIL_FILE="${BASELINE_DIR}/known_fail_signatures.txt"
if [ ! -f "$KNOWN_FAIL_FILE" ]; then
    KNOWN_FAIL_FILE="${BASELINE_DIR}/test.signatures"
fi
BASELINE_FAILURE_SIGNATURE=$(cat "$KNOWN_FAIL_FILE" 2>/dev/null || true)
if [ "${BASELINE_TEST_STATUS:-127}" != "0" ] && [ "${BASELINE_TEST_STATUS:-127}" != "127" ]; then
    if [ -z "$BASELINE_FAILURE_SIGNATURE" ] || grep -q 'BASELINE_FAILURE_UNCONFIRMED' "$KNOWN_FAIL_FILE"; then
        fail 107 "基线测试原本失败且没有已确认的稳定失败签名。"
    fi
    echo "🟡 [基线提示] 允许已确认的基线失败签名，仅检查是否出现新增失败。"
fi
for baseline_status in "${BASELINE_CORE_STATUS:-127}" "${BASELINE_SMOKE_STATUS:-127}" "${BASELINE_LINT_STATUS:-127}"; do
    if [ "$baseline_status" != "0" ] && [ "$baseline_status" != "127" ]; then
        fail 107 "基线的核心回归、冒烟或静态检查存在真实失败；先修复基线再修改业务代码。"
    fi
done
echo "✅ [门禁 0 通过] L1 契约锁、基线 SHA ${BASELINE_SHA:-未知} 与证据命令一致。"

# ------------------------------------------------------------------------------
# 门禁 1: 目标复现 / 新增 AC (Exit 101)
# ------------------------------------------------------------------------------
echo "🔍 [门禁 1/5] 验证目标复现脚本 / AC 断言..."
if [ -z "$REPRO_TARGET" ]; then
    if [ "$MODE" = "M3" ] || [ "$MODE" = "M4" ]; then
        echo "ℹ️  [门禁 1 跳过] ${MODE} 模式不强制单独 --repro-cmd，由全量回归、基准与 Oracle 门禁验真。"
    else
        record_unverified "未指定单独复现脚本或新增 AC 测试。"
    fi
else
    run_repro_with_repeat
fi

# ------------------------------------------------------------------------------
# 门禁 2: 测试完整性与防篡改审计 (Exit 104)
# ------------------------------------------------------------------------------
echo "🔍 [门禁 2/5] 执行测试防篡改与证据完整性审计..."
# 始终优先使用基线锁定的 BASELINE_SHA，绝不允许被外部标签或配置文件覆写降级
AUDIT_BASE_REF="${BASELINE_SHA:-${BASE_TAG:-}}"
if git rev-parse --is-inside-work-tree >/dev/null 2>&1 \
    && [ -n "$AUDIT_BASE_REF" ] \
    && git rev-parse --verify "${AUDIT_BASE_REF}^{commit}" >/dev/null 2>&1; then
    check_test_tampering "$AUDIT_BASE_REF"
    # 注意：故意不对 $CONTRACT_PATH 做全文件 diff 拦截，因为 L1 已由 l1_contract.sha256 锁定，
    # 从而允许合法刷新 L2 last_verified 而严拦 L1 篡改！
    TAMPERED_EVIDENCE=$(git -c core.quotepath=false diff --name-status "$AUDIT_BASE_REF" -- "${BASELINE_DIR}" "$CONFIG_PATH" 2>/dev/null \
        | awk -F'\t' '$1 ~ /^[MD]/ {print $2}' || true)
    if [ -n "$TAMPERED_EVIDENCE" ]; then
        printf '%s\n' "$TAMPERED_EVIDENCE" | sed 's/^/    /'
        fail 104 "检测到基线目录或已跟踪的证据配置被篡改；必须重新捕获基线。"
    fi
    echo "✅ [门禁 2 通过] 未发现测试、基线或 L1/Oracle 篡改 (基线: ${AUDIT_BASE_REF})。"
else
    record_unverified "缺少 Git 基线标签，无法执行 Diff 防篡改比对。"
fi

# ------------------------------------------------------------------------------
# 门禁 3: 全量测试与核心回归（对比基线已知失败签名 + 严格 Flake 隔离）(Exit 102)
# ------------------------------------------------------------------------------
echo "🔍 [门禁 3/5] 检查全量测试与核心回归相对基线的失败签名..."
if [ -z "$RESOLVED_TEST_CMD" ]; then
    record_unverified "未配置 TEST_CMD，全量历史测试未验证。"
else
    TEST_OUTPUT=$(mktemp "${TMPDIR:-/tmp}/watchdog-test.XXXXXX")
    TEST_STATUS=0
    run_and_capture "$RESOLVED_TEST_CMD" >"$TEST_OUTPUT" 2>&1 || TEST_STATUS=$?
    if [ "$TEST_STATUS" != "0" ]; then
        CURRENT_FAILURE_SIGNATURE=$(extract_signatures <"$TEST_OUTPUT")
        if [ -z "$CURRENT_FAILURE_SIGNATURE" ]; then
            printf 'SIGNATURE:UNCLASSIFIED_TEST_FAILURE_%s\n' "$TEST_STATUS" >>"$TEST_OUTPUT"
            CURRENT_FAILURE_SIGNATURE=$(extract_signatures <"$TEST_OUTPUT")
        fi
        NEW_FAILURES=$(comm -13 <(printf '%s\n' "$BASELINE_FAILURE_SIGNATURE" | sed '/^[[:space:]]*$/d' | sort -u) \
            <(printf '%s\n' "$CURRENT_FAILURE_SIGNATURE" | sed '/^[[:space:]]*$/d' | sort -u))
        if [ -n "$NEW_FAILURES" ]; then
            if validate_flake_proof "$FLAKE_PROOF" "$NEW_FAILURES" "$AUDIT_BASE_REF" "$TEST_OUTPUT"; then
                QUARANTINED_FLAKE=1
                echo "⚠️  QUARANTINED_FLAKE: TEST_CMD 新增失败已通过独立 Flake 隔离核验，降级为 PARTIAL（绝不判 PASS）。"
                printf '%s\n' "$NEW_FAILURES" | sed 's/^/    - /'
            else
                rm -f "$TEST_OUTPUT"
                printf '%s\n' "$NEW_FAILURES" | sed 's/^/    - /'
                fail 102 "全量测试出现相对基线的新增失败（未提供有效 Flake 隔离证据）。"
            fi
        else
            echo "🟡 [门禁 3a 提示] 仅存在已确认的基线失败："
            printf '%s\n' "$BASELINE_FAILURE_SIGNATURE" | sed '/^[[:space:]]*$/d; s/^/    /'
        fi
    else
        echo "✅ [门禁 3a 通过] 全量测试绿灯，零新增失败。"
    fi
    rm -f "$TEST_OUTPUT"
fi

if [ -z "$CORE_REGRESSION_CMD" ]; then
    record_unverified "未配置 CORE_REGRESSION_CMD。"
else
    CORE_OUTPUT=$(mktemp "${TMPDIR:-/tmp}/watchdog-core.XXXXXX")
    CORE_STATUS=0
    run_and_capture "$CORE_REGRESSION_CMD" >"$CORE_OUTPUT" 2>&1 || CORE_STATUS=$?
    if [ "$CORE_STATUS" != "0" ]; then
        CURRENT_CORE_SIG=$(extract_signatures <"$CORE_OUTPUT")
        if [ -z "$CURRENT_CORE_SIG" ]; then
            printf 'SIGNATURE:UNCLASSIFIED_CORE_FAILURE_%s\n' "$CORE_STATUS" >>"$CORE_OUTPUT"
            CURRENT_CORE_SIG=$(extract_signatures <"$CORE_OUTPUT")
        fi
        NEW_CORE_FAILURES=$(comm -13 <(printf '%s\n' "$BASELINE_FAILURE_SIGNATURE" | sed '/^[[:space:]]*$/d' | sort -u) \
            <(printf '%s\n' "$CURRENT_CORE_SIG" | sed '/^[[:space:]]*$/d' | sort -u))
        if [ -n "$NEW_CORE_FAILURES" ]; then
            if validate_flake_proof "$FLAKE_PROOF" "$NEW_CORE_FAILURES" "$AUDIT_BASE_REF" "$CORE_OUTPUT"; then
                QUARANTINED_FLAKE=1
                echo "⚠️  QUARANTINED_FLAKE: CORE_REGRESSION_CMD 新增失败已通过独立 Flake 隔离核验，降级为 PARTIAL（绝不判 PASS）。"
                printf '%s\n' "$NEW_CORE_FAILURES" | sed 's/^/    - /'
            else
                rm -f "$CORE_OUTPUT"
                printf '%s\n' "$NEW_CORE_FAILURES" | sed 's/^/    - /'
                fail 102 "核心链路回归出现相对基线的新增失败（未提供有效 Flake 隔离证据）。"
            fi
        else
            echo "🟡 [门禁 3b 提示] CORE_REGRESSION_CMD 仅存在已确认的基线已知失败签名。"
        fi
    else
        echo "✅ [门禁 3b 通过] 核心链路回归通过。"
    fi
    rm -f "$CORE_OUTPUT"
fi

# ------------------------------------------------------------------------------
# 门禁 4: 冒烟与性能数值对照 (Exit 108 / 103)
# ------------------------------------------------------------------------------
echo "🔍 [门禁 4/5] 运行冒烟与性能基准证据..."
if [ -z "$SMOKE_CMD" ]; then
    record_unverified "未配置 SMOKE_CMD。"
elif ! bash -c "$SMOKE_CMD"; then
    fail 108 "端到端冒烟失败。"
else
    echo "✅ [门禁 4a 通过] 端到端冒烟通过。"
fi

if [ "$SKIP_BENCH" = "1" ]; then
    if [ "$PERF_CRITICAL" = "1" ]; then
        fail 103 "项目契约声明性能关键 (PERF_CRITICAL=1)，禁止通过 SKIP_BENCH 跳过基准。"
    fi
    record_unverified "已通过 SKIP_BENCH 跳过 BENCH_CMD，性能未验证。"
elif [ -z "$BENCH_CMD" ]; then
    if [ "$PERF_CRITICAL" = "1" ]; then
        fail 103 "项目契约声明性能关键，但 BENCH_CMD 未配置，不能宣称性能达标。"
    fi
    record_unverified "未配置 BENCH_CMD，性能未做数值对照。"
else
    BENCH_OUTPUT=$(mktemp "${TMPDIR:-/tmp}/watchdog-bench.XXXXXX")
    if ! bash -c "$BENCH_CMD" >"$BENCH_OUTPUT" 2>&1; then
        cat "$BENCH_OUTPUT"
        rm -f "$BENCH_OUTPUT"
        fail 103 "BENCH_CMD 执行失败。"
    fi
    CURRENT_BENCH_VALUE=$(extract_bench_value <"$BENCH_OUTPUT")
    rm -f "$BENCH_OUTPUT"
    BASELINE_BENCH_VALUE=$(cat "${BASELINE_DIR}/bench.value" 2>/dev/null || true)
    if [ -z "$CURRENT_BENCH_VALUE" ] || [ -z "$BASELINE_BENCH_VALUE" ]; then
        fail 103 "BENCH_CMD 必须让最后一行只输出一个数值，且基线数值必须存在。"
    fi
    if is_performance_regression "$BASELINE_BENCH_VALUE" "$CURRENT_BENCH_VALUE" "$BENCH_THRESHOLD" "$BENCH_HIGHER_IS_BETTER"; then
        echo "    baseline=${BASELINE_BENCH_VALUE} current=${CURRENT_BENCH_VALUE} threshold=${BENCH_THRESHOLD}%"
        fail 103 "性能或资源指标相对可信基线劣化超阈值。"
    fi
    echo "✅ [门禁 4b 通过] baseline=${BASELINE_BENCH_VALUE} current=${CURRENT_BENCH_VALUE}，阈值 ${BENCH_THRESHOLD}%。"
fi

# ------------------------------------------------------------------------------
# 门禁 5: 静态与类型安全 (Exit 105)
# ------------------------------------------------------------------------------
echo "🔍 [门禁 5/5] 运行静态语法与类型检查..."
if [ -z "$RESOLVED_LINT_CMD" ]; then
    record_unverified "未配置 LINT_CMD，静态检查未验证。"
elif ! bash -c "$RESOLVED_LINT_CMD"; then
    fail 105 "静态或类型安全检查未通过。"
else
    echo "✅ [门禁 5 通过] 静态检查通过 (${RESOLVED_LINT_CMD})。"
fi

# ------------------------------------------------------------------------------
# 四态诚实裁决输出 (PASS | PARTIAL | FAIL | WAIVED)
# ------------------------------------------------------------------------------
echo "---------------------------------------------------------------------------"
if [ "${#UNVERIFIED[@]}" -gt 0 ]; then
    echo "📋 尚未验证清单："
    printf '    - %s\n' "${UNVERIFIED[@]}"
    if [ "$ALLOW_UNVERIFIED" != "1" ]; then
        fail 106 "存在未验证项目证据。须补齐证据；确需豁免时由用户设置 ALLOW_UNVERIFIED=1 并记录 ADR。"
    fi
    HAS_WAIVER_ADR=0
    if [ -d ".agents/decisions" ] && find ".agents/decisions" -maxdepth 2 -type f -name '*.md' -print -quit | grep -q .; then
        HAS_WAIVER_ADR=1
    fi
    if [ "$HAS_WAIVER_ADR" -ne 1 ]; then
        if [ "$REQUIRE_WAIVER_ADR" = "1" ]; then
            fail 106 "REQUIRE_WAIVER_ADR=1: ALLOW_UNVERIFIED=1 缺少 .agents/decisions/*.md 豁免 ADR 记录。"
        fi
        echo "WARN: ALLOW_UNVERIFIED=1 without waiver ADR in .agents/decisions/"
        echo "🏆 [看门狗结论 PARTIAL] 已验证项通过；存在未附 ADR 的豁免缺口。"
        echo "VERDICT=PARTIAL"
        exit 0
    fi
    if [ "$QUARANTINED_FLAKE" -eq 1 ] || [ "$NON_GIT_PARTIAL" -eq 1 ]; then
        echo "🏆 [看门狗结论 PARTIAL] 豁免项已附 ADR，但仍含已隔离 Flake 或非 Git 缺口（严禁升格 PASS）。"
        echo "VERDICT=PARTIAL"
        exit 0
    fi
    echo "🏆 [看门狗结论 WAIVED] 已验证项全绿；未验证项已按 .agents/decisions/*.md 显式豁免。"
    echo "VERDICT=WAIVED"
    exit 0
fi

if [ "$QUARANTINED_FLAKE" -eq 1 ]; then
    echo "🏆 [看门狗结论 PARTIAL] 检测到已核验的 QUARANTINED_FLAKE；按铁律最高裁决为 PARTIAL（永不判 PASS）。"
    echo "VERDICT=PARTIAL"
    exit 0
fi

echo "🏆 [看门狗结论 PASS] 当前风险档 (${RISK}) 全部必需门禁实测绿灯。"
echo "VERDICT=PASS"
exit 0
