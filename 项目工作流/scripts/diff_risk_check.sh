#!/usr/bin/env bash
# ==============================================================================
# 改后机械动态风险检查器: scripts/diff_risk_check.sh
# 用法:
#   diff_risk_check.sh [--declared R0|R1|R2|R3] [--mode M1|M2|M3|M4]
#                      [--contract <path>] [--config <path>] [--base <ref>]
# 退出码:
#   - 0   : 实际改动风险未超出声明档位（无 Git 环境输出 VERDICT=PARTIAL）
#   - 110 : ESCALATE_RISK（实测风险高于 --declared，强制风险升级）
#   - 2   : 参数错误
# ==============================================================================
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

DECLARED_RISK=""
MODE=""
CONTRACT_PATH=""
CONTRACT_EXPLICIT=0
CONFIG_PATH=".agents/workflow.config"
BASE_REF=""

usage() {
    cat >&2 <<'EOF'
用法: diff_risk_check.sh [--declared R0|R1|R2|R3] [--mode M1|M2|M3|M4] [--contract <path>] [--config <path>] [--base <ref>]
EOF
    exit 2
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --declared)
            [ "$#" -ge 2 ] || usage
            DECLARED_RISK="$2"
            shift 2
            ;;
        --mode)
            [ "$#" -ge 2 ] || usage
            MODE="$2"
            shift 2
            ;;
        --contract)
            [ "$#" -ge 2 ] || usage
            CONTRACT_PATH="$2"
            CONTRACT_EXPLICIT=1
            shift 2
            ;;
        --config)
            [ "$#" -ge 2 ] || usage
            CONFIG_PATH="$2"
            shift 2
            ;;
        --base)
            [ "$#" -ge 2 ] || usage
            BASE_REF="$2"
            shift 2
            ;;
        -h|--help)
            usage
            ;;
        *)
            echo "❌ 未知参数: $1" >&2
            usage
            ;;
    esac
done

if [ -n "$DECLARED_RISK" ]; then
    case "$DECLARED_RISK" in
        R0|R1|R2|R3) ;;
        *) echo "❌ --declared 只能是 R0|R1|R2|R3，当前值: $DECLARED_RISK" >&2; exit 2 ;;
    esac
fi

if [ -n "$MODE" ]; then
    case "$MODE" in
        M1|M2|M3|M4) ;;
        *) echo "❌ --mode 只能是 M1|M2|M3|M4，当前值: $MODE" >&2; exit 2 ;;
    esac
fi

ENV_ORACLE_PATHS="${ORACLE_PATHS:-}"
ENV_PROTECTED_PATHS="${PROTECTED_PATHS:-}"
ORACLE_PATHS=""
PROTECTED_PATHS=""
CONFIG_CONTRACT_PATH=""

if [ -f "$CONFIG_PATH" ]; then
    SAVED_CONTRACT_PATH="$CONTRACT_PATH"
    # shellcheck disable=SC1090
    source "$CONFIG_PATH" 2>/dev/null || true
    CONFIG_CONTRACT_PATH="${CONTRACT_PATH:-}"
    if [ "$CONTRACT_EXPLICIT" -eq 1 ]; then
        CONTRACT_PATH="$SAVED_CONTRACT_PATH"
    fi
fi

if [ -z "$CONTRACT_PATH" ]; then
    CONTRACT_PATH="${CONFIG_CONTRACT_PATH:-.agents/PROJECT_CONTRACT.md}"
fi
if [ -n "$ENV_ORACLE_PATHS" ]; then
    ORACLE_PATHS="$ENV_ORACLE_PATHS"
fi

risk_rank() {
    case "$1" in
        R0) echo 0 ;;
        R1) echo 1 ;;
        R2) echo 2 ;;
        R3) echo 3 ;;
        *) echo 0 ;;
    esac
}

max_risk() {
    local a="$1" b="$2" ra rb
    ra=$(risk_rank "$a")
    rb=$(risk_rank "$b")
    if [ "$rb" -gt "$ra" ]; then
        echo "$b"
    else
        echo "$a"
    fi
}

# 非 Git 目录诚实降级为 PARTIAL
if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    echo "DECLARED_RISK=${DECLARED_RISK:-UNSET}"
    echo "OBSERVED_RISK=PARTIAL"
    echo "FINAL_RISK=${DECLARED_RISK:-R1}"
    echo "OBSERVED_EFFORT=E1"
    echo "CHANGED_FILES=0"
    echo "CHANGED_LOC=0"
    echo "HIT_PROTECTED="
    echo "HIT_CRITICAL="
    echo "REASON=non-git-directory"
    echo "VERDICT=PARTIAL"
    exit 0
fi

is_excluded_path() {
    local p="${1#./}"
    case "$p" in
        .agents|.agents/*|"项目工作流/本地交接"|"项目工作流/本地交接"/*)
            return 0
            ;;
    esac
    return 1
}

path_matches_pattern() {
    local file="${1#./}" pat="${2#./}" collapsed="" stripped=""
    [ -n "$pat" ] || return 1
    case "$pat" in
        */)
            # shellcheck disable=SC2254
            case "$file" in
                ${pat}*) return 0 ;;
            esac
            ;;
        *)
            # shellcheck disable=SC2254
            case "$file" in
                $pat|${pat}/*) return 0 ;;
            esac
            # 支持前导 **/ 匹配仓库根目录文件（如 **/api.ts 命中 api.ts）
            if [[ "$pat" == "**/"* ]]; then
                stripped="${pat#\*\*/}"
                # shellcheck disable=SC2254
                case "$file" in
                    $stripped|${stripped}/*) return 0 ;;
                esac
            fi
            if [[ "$pat" == *"/**/"* ]]; then
                collapsed="${pat//\/\*\*\//\/}"
                # shellcheck disable=SC2254
                case "$file" in
                    $collapsed|${collapsed}/*) return 0 ;;
                esac
            fi
            ;;
    esac
    return 1
}

is_critical_path() {
    local f="${1#./}" fl
    fl=$(printf '%s' "$f" | tr '[:upper:]' '[:lower:]')
    case "$fl" in
        migrations/*|*/migrations/*|*migration*|schema.sql|*/schema.sql|schema/*|*/schema/*|*schema*|auth/*|*/auth/*|*auth*|security/*|*/security/*|*security*|billing/*|*/billing/*|*billing*|payment/*|*/payment/*|*payment*)
            return 0
            ;;
    esac
    return 1
}

is_builtin_protected_path() {
    local f="${1#./}" fl
    fl=$(printf '%s' "$f" | tr '[:upper:]' '[:lower:]')
    case "$fl" in
        *theme*|*tokens*|*design-token*|*design_token*|.github/workflows/*|.gitlab-ci.yml|.circleci/*)
            return 0
            ;;
    esac
    return 1
}

is_build_config_path() {
    local f="${1#./}" fl
    fl=$(printf '%s' "$f" | tr '[:upper:]' '[:lower:]')
    case "$fl" in
        package.json|*/package.json|cargo.toml|*/cargo.toml|pyproject.toml|*/pyproject.toml|go.mod|*/go.mod|makefile|*/makefile)
            return 0
            ;;
    esac
    return 1
}

TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/diff-risk.XXXXXX")
trap 'rm -rf "$TMP_DIR"' EXIT

CHANGED_LIST_FILE="${TMP_DIR}/changed_files.txt"
UNTRACKED_LIST_FILE="${TMP_DIR}/untracked_files.txt"
PROTECTED_LIST_FILE="${TMP_DIR}/protected_patterns.txt"
ORACLE_LIST_FILE="${TMP_DIR}/oracle_patterns.txt"

# 1. 收集未跟踪业务文件
git -c core.quotepath=false ls-files --others --exclude-standard 2>/dev/null \
    | while IFS= read -r f; do
        [ -n "$f" ] || continue
        is_excluded_path "$f" && continue
        printf '%s\n' "${f#./}"
    done | awk '!seen[$0]++' >"$UNTRACKED_LIST_FILE"

# 2. 收集已修改/暂存/未跟踪业务文件并计算总变更行数
USE_BASE=0
if [ -n "$BASE_REF" ] && git rev-parse --verify "${BASE_REF}^{commit}" >/dev/null 2>&1; then
    USE_BASE=1
fi

{
    # 使用 --no-renames，确保 git mv 重命名受保护/高危文件时同时暴露源路径与目标路径
    if [ "$USE_BASE" -eq 1 ]; then
        git -c core.quotepath=false diff --no-renames --name-only "$BASE_REF" 2>/dev/null || true
    else
        git -c core.quotepath=false diff --no-renames --name-only 2>/dev/null || true
        git -c core.quotepath=false diff --no-renames --cached --name-only 2>/dev/null || true
    fi
    cat "$UNTRACKED_LIST_FILE"
} | while IFS= read -r f; do
    [ -n "$f" ] || continue
    is_excluded_path "$f" && continue
    printf '%s\n' "${f#./}"
done | awk 'NF && !seen[$0]++' >"$CHANGED_LIST_FILE"

CHANGED_FILES=$(wc -l <"$CHANGED_LIST_FILE" | tr -d ' ')

sum_numstat() {
    awk -F'\t' '
        NF >= 3 {
            path = $3
            sub(/^\.\//, "", path)
            if (path == ".agents" || index(path, ".agents/") == 1) next
            if (path == "项目工作流/本地交接" || index(path, "项目工作流/本地交接/") == 1) next
            if ($1 ~ /^[0-9]+$/) total += $1
            if ($2 ~ /^[0-9]+$/) total += $2
        }
        END { printf("%d\n", total + 0) }
    '
}

TRACKED_LOC=0
if [ "$USE_BASE" -eq 1 ]; then
    TRACKED_LOC=$(git -c core.quotepath=false diff --no-renames --numstat "$BASE_REF" 2>/dev/null | sum_numstat)
elif git rev-parse --verify HEAD >/dev/null 2>&1; then
    TRACKED_LOC=$(git -c core.quotepath=false diff --no-renames --numstat HEAD 2>/dev/null | sum_numstat)
else
    LOC_UNSTAGED=$(git -c core.quotepath=false diff --no-renames --numstat 2>/dev/null | sum_numstat)
    LOC_STAGED=$(git -c core.quotepath=false diff --no-renames --cached --numstat 2>/dev/null | sum_numstat)
    TRACKED_LOC=$((LOC_UNSTAGED + LOC_STAGED))
fi

UNTRACKED_LOC=0
while IFS= read -r uf; do
    [ -n "$uf" ] || continue
    if [ -f "$uf" ]; then
        lc=$(wc -l <"$uf" 2>/dev/null | tr -d ' ' || echo 0)
        if [ "$lc" = "0" ] && [ -s "$uf" ]; then
            lc=1
        fi
        UNTRACKED_LOC=$((UNTRACKED_LOC + lc))
    fi
done <"$UNTRACKED_LIST_FILE"

CHANGED_LOC=$((TRACKED_LOC + UNTRACKED_LOC))

# 3. 加载 L2 保护路径与 ORACLE_PATHS（fail-closed：契约被破坏或篡改时合并基线提交中的 L2-PATH-* 并升级 R2）
: >"$PROTECTED_LIST_FILE"
CONTRACT_CORRUPTED=0
L1_CONTRACT_MODIFIED=0
CONTRACT_REL="${CONTRACT_PATH#./}"

if [ -x "${SCRIPT_DIR}/contract_check.sh" ] || [ -f "${SCRIPT_DIR}/contract_check.sh" ]; then
    cc_rc=0
    PROTECTED_PATHS="$ENV_PROTECTED_PATHS" bash "${SCRIPT_DIR}/contract_check.sh" \
        --contract "$CONTRACT_PATH" --config "$CONFIG_PATH" --protected-paths \
        >>"$PROTECTED_LIST_FILE" 2>/dev/null || cc_rc=$?
    if [ "$cc_rc" -ne 0 ]; then
        CONTRACT_CORRUPTED=1
    fi

    # 若契约已纳入 Git，在工作区有修改或损坏时合并基准提交中的 L2-PATH-*（防止删行绕过保护路径）并检查 ## L1. 变动
    CONTRACT_REF=""
    if [ "$USE_BASE" -eq 1 ]; then
        CONTRACT_REF="$BASE_REF"
    elif git rev-parse --verify HEAD >/dev/null 2>&1; then
        CONTRACT_REF="HEAD"
    fi

    if [ -n "$CONTRACT_REF" ] && git cat-file -e "${CONTRACT_REF}:${CONTRACT_REL}" 2>/dev/null; then
        contract_changed=0
        if [ "$CONTRACT_CORRUPTED" -eq 1 ] || [ ! -f "$CONTRACT_PATH" ]; then
            contract_changed=1
        elif ! git diff --no-renames --quiet "$CONTRACT_REF" -- "$CONTRACT_REL" 2>/dev/null; then
            contract_changed=1
        fi

        if [ "$contract_changed" -eq 1 ]; then
            HEAD_CONTRACT_TMP="${TMP_DIR}/head_contract.md"
            git show "${CONTRACT_REF}:${CONTRACT_REL}" >"$HEAD_CONTRACT_TMP" 2>/dev/null || true
            if [ -s "$HEAD_CONTRACT_TMP" ]; then
                PROTECTED_PATHS="$ENV_PROTECTED_PATHS" bash "${SCRIPT_DIR}/contract_check.sh" \
                    --contract "$HEAD_CONTRACT_TMP" --config "$CONFIG_PATH" --protected-paths \
                    >>"$PROTECTED_LIST_FILE" 2>/dev/null || true

                HEAD_L1_HASH=$(bash "${SCRIPT_DIR}/contract_check.sh" \
                    --contract "$HEAD_CONTRACT_TMP" --config "$CONFIG_PATH" --l1-hash 2>/dev/null || true)
                WORK_L1_HASH=""
                if [ -f "$CONTRACT_PATH" ]; then
                    WORK_L1_HASH=$(bash "${SCRIPT_DIR}/contract_check.sh" \
                        --contract "$CONTRACT_PATH" --config "$CONFIG_PATH" --l1-hash 2>/dev/null || true)
                fi
                if [ -n "$HEAD_L1_HASH" ] && [ "$HEAD_L1_HASH" != "$WORK_L1_HASH" ]; then
                    L1_CONTRACT_MODIFIED=1
                fi
            fi
        fi
    fi

    if [ -s "$PROTECTED_LIST_FILE" ]; then
        awk 'NF && !seen[$0]++' "$PROTECTED_LIST_FILE" >"${PROTECTED_LIST_FILE}.uniq"
        mv "${PROTECTED_LIST_FILE}.uniq" "$PROTECTED_LIST_FILE"
    fi
fi

: >"$ORACLE_LIST_FILE"
if [ -n "$ORACLE_PATHS" ]; then
    # 仅按冒号、逗号、制表符、换行拆分，保留含空格路径
    printf '%s\n' "$ORACLE_PATHS" | tr ':,\t\r' '\n\n\n\n' | while IFS= read -r op; do
        op=$(printf '%s' "$op" | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//')
        op="${op#./}"
        [ -n "$op" ] || continue
        printf '%s\n' "$op"
    done | awk '!seen[$0]++' >"$ORACLE_LIST_FILE"
fi
if [ -s ".agents/baseline/oracle.sha256" ]; then
    awk '{ sub(/^[^[:space:]]+[[:space:]]+/, ""); sub(/^\.\//, ""); if (NF) print }' ".agents/baseline/oracle.sha256" \
        >>"$ORACLE_LIST_FILE"
    awk '!seen[$0]++' "$ORACLE_LIST_FILE" >"${ORACLE_LIST_FILE}.uniq"
    mv "${ORACLE_LIST_FILE}.uniq" "$ORACLE_LIST_FILE"
fi

# 4. 计算 OBSERVED_EFFORT
if [ "$CHANGED_FILES" -le 3 ] && [ "$CHANGED_LOC" -le 120 ]; then
    OBSERVED_EFFORT="E1"
elif [ "$CHANGED_FILES" -le 10 ] && [ "$CHANGED_LOC" -le 400 ]; then
    OBSERVED_EFFORT="E2"
else
    OBSERVED_EFFORT="E3"
fi

# 5. 扫描命中保护路径、Oracle 与关键高危路径，计算 OBSERVED_RISK
OBSERVED_RISK="R0"
HIT_PROTECTED_LIST=()
HIT_CRITICAL_LIST=()
ESCALATION_REASONS=()

if [ "$CONTRACT_CORRUPTED" -eq 1 ]; then
    OBSERVED_RISK=$(max_risk "$OBSERVED_RISK" "R2")
    HIT_PROTECTED_LIST+=("$CONTRACT_REL")
    ESCALATION_REASONS+=("contract_schema_corrupted(${CONTRACT_REL})->R2")
fi
if [ "$L1_CONTRACT_MODIFIED" -eq 1 ]; then
    OBSERVED_RISK=$(max_risk "$OBSERVED_RISK" "R2")
    HIT_PROTECTED_LIST+=("$CONTRACT_REL")
    ESCALATION_REASONS+=("l1_contract_modified(${CONTRACT_REL})->R2")
fi

if [ "$CHANGED_FILES" -ge 4 ] || [ "$CHANGED_LOC" -gt 120 ]; then
    OBSERVED_RISK=$(max_risk "$OBSERVED_RISK" "R1")
    ESCALATION_REASONS+=("scope(${CHANGED_FILES}files,${CHANGED_LOC}loc)->R1")
fi
if [ "$CHANGED_FILES" -gt 10 ]; then
    OBSERVED_RISK=$(max_risk "$OBSERVED_RISK" "R2")
    ESCALATION_REASONS+=("wide_diff(${CHANGED_FILES}files>10)->R2")
fi
if [ "$MODE" = "M3" ]; then
    OBSERVED_RISK=$(max_risk "$OBSERVED_RISK" "R2")
    ESCALATION_REASONS+=("mode(M3)->R2")
elif [ "$MODE" = "M4" ]; then
    OBSERVED_RISK=$(max_risk "$OBSERVED_RISK" "R3")
    ESCALATION_REASONS+=("mode(M4)->R3")
fi

while IFS= read -r f; do
    [ -n "$f" ] || continue

    if is_critical_path "$f"; then
        HIT_CRITICAL_LIST+=("$f")
        OBSERVED_RISK=$(max_risk "$OBSERVED_RISK" "R3")
        ESCALATION_REASONS+=("critical(${f})->R3")
    fi

    if is_build_config_path "$f"; then
        OBSERVED_RISK=$(max_risk "$OBSERVED_RISK" "R1")
        ESCALATION_REASONS+=("build_config(${f})->R1")
    fi

    matched_prot=0
    if [ -s "$PROTECTED_LIST_FILE" ]; then
        while IFS= read -r pat; do
            [ -n "$pat" ] || continue
            if path_matches_pattern "$f" "$pat"; then
                matched_prot=1
                break
            fi
        done <"$PROTECTED_LIST_FILE"
    fi
    if [ "$matched_prot" -eq 0 ] && is_builtin_protected_path "$f"; then
        matched_prot=1
    fi
    if [ "$matched_prot" -eq 0 ] && [ -s "$ORACLE_LIST_FILE" ]; then
        while IFS= read -r opat; do
            [ -n "$opat" ] || continue
            if path_matches_pattern "$f" "$opat"; then
                matched_prot=1
                break
            fi
        done <"$ORACLE_LIST_FILE"
    fi

    if [ "$matched_prot" -eq 1 ]; then
        HIT_PROTECTED_LIST+=("$f")
        OBSERVED_RISK=$(max_risk "$OBSERVED_RISK" "R2")
        ESCALATION_REASONS+=("protected(${f})->R2")
    fi
done <"$CHANGED_LIST_FILE"

join_csv() {
    local first=1 out="" item
    for item in "$@"; do
        if [ "$first" -eq 1 ]; then
            out="$item"
            first=0
        else
            out="${out},${item}"
        fi
    done
    printf '%s' "$out"
}

HIT_PROTECTED=""
if [ "${#HIT_PROTECTED_LIST[@]}" -gt 0 ]; then
    HIT_PROTECTED=$(join_csv "${HIT_PROTECTED_LIST[@]}")
fi
HIT_CRITICAL=""
if [ "${#HIT_CRITICAL_LIST[@]}" -gt 0 ]; then
    HIT_CRITICAL=$(join_csv "${HIT_CRITICAL_LIST[@]}")
fi

if [ -n "$DECLARED_RISK" ]; then
    FINAL_RISK=$(max_risk "$DECLARED_RISK" "$OBSERVED_RISK")
else
    FINAL_RISK="$OBSERVED_RISK"
fi

VERDICT="OK"
EXIT_CODE=0
if [ -n "$DECLARED_RISK" ]; then
    dec_r=$(risk_rank "$DECLARED_RISK")
    obs_r=$(risk_rank "$OBSERVED_RISK")
    if [ "$obs_r" -gt "$dec_r" ]; then
        VERDICT="ESCALATE_RISK"
        EXIT_CODE=110
    fi
fi

echo "DECLARED_RISK=${DECLARED_RISK:-UNSET}"
echo "OBSERVED_RISK=${OBSERVED_RISK}"
echo "FINAL_RISK=${FINAL_RISK}"
echo "OBSERVED_EFFORT=${OBSERVED_EFFORT}"
echo "CHANGED_FILES=${CHANGED_FILES}"
echo "CHANGED_LOC=${CHANGED_LOC}"
echo "HIT_PROTECTED=${HIT_PROTECTED}"
echo "HIT_CRITICAL=${HIT_CRITICAL}"
if [ "${#ESCALATION_REASONS[@]}" -gt 0 ] && [ "$EXIT_CODE" -ne 0 ]; then
    echo "ESCALATION_REASONS=$(join_csv "${ESCALATION_REASONS[@]}")"
fi
echo "VERDICT=${VERDICT}"

exit "$EXIT_CODE"
