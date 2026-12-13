#!/usr/bin/env bash
# ==============================================================================
# 进展感知熔断器与诊断记录器: scripts/fix_attempt.sh
# 用法:
#   fix_attempt.sh <issue_id> --hypothesis <h> --error-sig <sig>
#                  [--evidence <e>] [--falsified <f>]
#                  [--max-attempts 4] [--commit]
# 退出码:
#   - 0   : 本轮尝试记录成功，准许进入验证
#   - 2   : 参数缺失或非法
#   - 201 : A->B->A 代码状态震荡（与历史任一轮状态完全一致）
#   - 202 : 达到硬上限 MAX_ATTEMPTS（默认 4）
#   - 203 : 零信息增益（连续两轮错误签名相同且无新增已证伪假设）
#   - 204 : 未回退旧补丁导致 Speculative Diff Creep（改动文件数扩张且上轮文件全仍脏）
# ==============================================================================
set -euo pipefail

usage() {
    cat >&2 <<'EOF'
用法:
  fix_attempt.sh <issue_id> --hypothesis <h> --evidence <e> --falsified <f> --error-sig <sig> [--max-attempts 4] [--commit]
必需参数:
  <issue_id>        问题编号或标识符
  --hypothesis <h>  本轮根因假设
  --error-sig <sig> 当前可观测错误签名
可选参数:
  --evidence <e>    新观察到的事实证据
  --falsified <f>   本轮已证伪的旧假设
  --max-attempts N  硬上限（默认 4，也可通过 MAX_ATTEMPTS 环境变量配置）
  --commit          显式允许创建本地暂存提交与标签（默认不污染 git 历史）
EOF
    exit 2
}

ISSUE_ID=""
HYPOTHESIS=""
EVIDENCE=""
FALSIFIED=""
ERROR_SIG=""
CLI_MAX_ATTEMPTS=""
DO_COMMIT=0

while [ "$#" -gt 0 ]; do
    case "$1" in
        --hypothesis)
            [ "$#" -ge 2 ] || usage
            HYPOTHESIS="$2"
            shift 2
            ;;
        --evidence)
            [ "$#" -ge 2 ] || usage
            EVIDENCE="$2"
            shift 2
            ;;
        --falsified)
            [ "$#" -ge 2 ] || usage
            FALSIFIED="$2"
            shift 2
            ;;
        --error-sig)
            [ "$#" -ge 2 ] || usage
            ERROR_SIG="$2"
            shift 2
            ;;
        --max-attempts)
            [ "$#" -ge 2 ] || usage
            CLI_MAX_ATTEMPTS="$2"
            shift 2
            ;;
        --commit)
            DO_COMMIT=1
            shift
            ;;
        -h|--help)
            usage
            ;;
        -*)
            echo "❌ 未知参数: $1" >&2
            usage
            ;;
        *)
            if [ -z "$ISSUE_ID" ]; then
                ISSUE_ID="$1"
            else
                echo "❌ 多余的位置参数: $1" >&2
                usage
            fi
            shift
            ;;
    esac
done

if [ -z "$ISSUE_ID" ] || [ -z "$HYPOTHESIS" ] || [ -z "$ERROR_SIG" ]; then
    echo "❌ 缺少必需参数：<issue_id>、--hypothesis 与 --error-sig 均不可为空。" >&2
    usage
fi

ENV_MAX_ATTEMPTS="${MAX_ATTEMPTS:-}"
CONFIG_MAX_ATTEMPTS=""
if [ -f ".agents/workflow.config" ]; then
    CONFIG_MAX_ATTEMPTS=$(
        # shellcheck disable=SC1091
        MAX_ATTEMPTS=""
        source ".agents/workflow.config" 2>/dev/null || true
        printf '%s' "${MAX_ATTEMPTS:-}"
    )
fi

MAX_ATTEMPTS="${CLI_MAX_ATTEMPTS:-${ENV_MAX_ATTEMPTS:-${CONFIG_MAX_ATTEMPTS:-4}}}"
if ! [[ "$MAX_ATTEMPTS" =~ ^[1-9][0-9]*$ ]]; then
    echo "❌ MAX_ATTEMPTS 必须是正整数，当前值: ${MAX_ATTEMPTS}" >&2
    exit 2
fi

sha256_stdin() {
    if command -v shasum >/dev/null 2>&1; then
        shasum -a 256 | awk '{print $1}'
    elif command -v sha256sum >/dev/null 2>&1; then
        sha256sum | awk '{print $1}'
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

# 解析双路径日志目录（.agents/fix-log 或 项目工作流/本地交接/fix-log）
resolve_log_dir() {
    if [ -n "${FIX_LOG_DIR:-}" ]; then
        printf '%s' "$FIX_LOG_DIR"
        return
    fi
    if [ -d ".agents" ] && [ -w ".agents" ]; then
        printf '%s' ".agents/fix-log"
        return
    fi
    if [ -d "项目工作流/本地交接" ] && [ -w "项目工作流/本地交接" ]; then
        printf '%s' "项目工作流/本地交接/fix-log"
        return
    fi
    if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        if mkdir -p ".agents/fix-log" 2>/dev/null; then
            printf '%s' ".agents/fix-log"
            return
        fi
    fi
    if [ -d "项目工作流" ] && mkdir -p "项目工作流/本地交接/fix-log" 2>/dev/null; then
        printf '%s' "项目工作流/本地交接/fix-log"
        return
    fi
    if mkdir -p ".agents/fix-log" 2>/dev/null; then
        printf '%s' ".agents/fix-log"
    else
        printf '%s' "项目工作流/本地交接/fix-log"
    fi
}

LOG_DIR=$(resolve_log_dir)
mkdir -p "$LOG_DIR"

SAFE_ID=$(printf '%s' "$ISSUE_ID" | sed -E 's/[^A-Za-z0-9._-]+/_/g')
LOG_FILE="${LOG_DIR}/ISSUE-${SAFE_ID}.md"
STATE_DIR="${LOG_DIR}/.state-${SAFE_ID}"
mkdir -p "$STATE_DIR"

# 若 LOG_DIR 位于工作目录内，将其相对路径也排除在代码指纹之外
LOG_DIR_REL=""
ABS_PWD=$(pwd -P)
ABS_LOG_DIR=$(cd "$LOG_DIR" && pwd -P)
case "$ABS_LOG_DIR" in
    "${ABS_PWD}"/*)
        LOG_DIR_REL="${ABS_LOG_DIR#"${ABS_PWD}/"}"
        ;;
esac

is_excluded_path() {
    local p="${1#./}"
    case "$p" in
        .git|.git/*|.agents|.agents/*|"项目工作流/本地交接"|"项目工作流/本地交接"/*)
            return 0
            ;;
    esac
    if [ -n "$LOG_DIR_REL" ]; then
        case "$p" in
            "$LOG_DIR_REL"|"${LOG_DIR_REL}"/*) return 0 ;;
        esac
    fi
    return 1
}

TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/fix-attempt.XXXXXX")
trap 'rm -rf "$TMP_DIR"' EXIT

CURRENT_FILES_TMP="${TMP_DIR}/current_files.txt"
CURRENT_MANIFEST_TMP="${TMP_DIR}/current_manifest.txt"
: >"$CURRENT_FILES_TMP"
: >"$CURRENT_MANIFEST_TMP"

IN_GIT=0
BASE_COMMIT=""
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    IN_GIT=1
    if [ -f "${STATE_DIR}/base_commit" ]; then
        BASE_COMMIT=$(cat "${STATE_DIR}/base_commit")
    elif git rev-parse --verify HEAD >/dev/null 2>&1; then
        BASE_COMMIT=$(git rev-parse HEAD)
    fi
fi

# 计算当前代码状态指纹与改动文件清单
if [ "$IN_GIT" -eq 1 ]; then
    GIT_EXCLUDES=(":(exclude).agents" ":(exclude)项目工作流/本地交接")
    if [ -n "$LOG_DIR_REL" ]; then
        GIT_EXCLUDES+=(":(exclude)${LOG_DIR_REL}")
    fi

    UNTRACKED_TMP="${TMP_DIR}/untracked.txt"
    git -c core.quotepath=false ls-files --others --exclude-standard -- . "${GIT_EXCLUDES[@]}" 2>/dev/null \
        | sed '/^[[:space:]]*$/d' | LC_ALL=C sort -u >"$UNTRACKED_TMP" || true

    if [ -n "$BASE_COMMIT" ] && git rev-parse --verify "${BASE_COMMIT}^{commit}" >/dev/null 2>&1; then
        {
            printf '===TRACKED_DIFF===\n'
            git -c core.quotepath=false diff "$BASE_COMMIT" -- . "${GIT_EXCLUDES[@]}" 2>/dev/null || true
            printf '===UNTRACKED===\n'
            while IFS= read -r uf; do
                [ -n "$uf" ] || continue
                if [ -f "$uf" ]; then
                    printf 'FILE:%s\t%s\n' "$uf" "$(sha256_file "$uf")"
                fi
            done <"$UNTRACKED_TMP"
        } | sha256_stdin >"${TMP_DIR}/state.hash"

        {
            git -c core.quotepath=false diff --name-only "$BASE_COMMIT" -- . "${GIT_EXCLUDES[@]}" 2>/dev/null || true
            cat "$UNTRACKED_TMP"
        } | sed 's|^\./||; /^[[:space:]]*$/d' | LC_ALL=C sort -u >"$CURRENT_FILES_TMP"
    else
        # 无初始提交的空 Git 仓库退化为文件清单哈希
        {
            git -c core.quotepath=false ls-files -c -o --exclude-standard -- . "${GIT_EXCLUDES[@]}" 2>/dev/null \
                | sed '/^[[:space:]]*$/d' | LC_ALL=C sort -u | while IFS= read -r gf; do
                    [ -f "$gf" ] || continue
                    printf 'FILE:%s\t%s\n' "$gf" "$(sha256_file "$gf")"
                done
        } | tee "$CURRENT_MANIFEST_TMP" | sha256_stdin >"${TMP_DIR}/state.hash"
        awk -F'\t' '{ sub(/^FILE:/, "", $1); if ($1 != "") print $1 }' "$CURRENT_MANIFEST_TMP" \
            | LC_ALL=C sort -u >"$CURRENT_FILES_TMP"
    fi
else
    # 非 Git 纯目录降级：计算业务文件清单哈希
    find . -type f 2>/dev/null | sed 's|^\./||' | LC_ALL=C sort | while IFS= read -r rf; do
        [ -n "$rf" ] || continue
        is_excluded_path "$rf" && continue
        [ -f "$rf" ] || continue
        printf '%s\t%s\n' "$rf" "$(sha256_file "$rf")"
    done >"$CURRENT_MANIFEST_TMP"
    sha256_stdin <"$CURRENT_MANIFEST_TMP" >"${TMP_DIR}/state.hash"

    if [ -f "${STATE_DIR}/base_manifest" ]; then
        awk -F'\t' '
            NR == FNR { base[$1] = $2; next }
            {
                seen[$1] = 1
                if (!($1 in base) || base[$1] != $2) print $1
            }
            END {
                for (k in base) {
                    if (!(k in seen)) print k
                }
            }
        ' "${STATE_DIR}/base_manifest" "$CURRENT_MANIFEST_TMP" | LC_ALL=C sort -u >"$CURRENT_FILES_TMP"
    else
        # 首轮在无基线目录中无法区分旧文件，仅在后续轮次相对首轮/基线追踪变化
        : >"$CURRENT_FILES_TMP"
    fi
fi

CURRENT_STATE_HASH=$(cat "${TMP_DIR}/state.hash")
CURRENT_FILES_COUNT=$(wc -l <"$CURRENT_FILES_TMP" | tr -d ' ')

PREV_COUNT=0
if [ -f "${STATE_DIR}/count" ]; then
    PREV_COUNT=$(cat "${STATE_DIR}/count" | tr -d '[:space:]')
    if ! [[ "$PREV_COUNT" =~ ^[0-9]+$ ]]; then
        PREV_COUNT=0
    fi
fi
ATTEMPT_N=$((PREV_COUNT + 1))

normalize_text() {
    printf '%s' "$1" | tr '\r\n\t' '   ' | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//'
}

is_empty_falsified() {
    local norm lower
    norm=$(normalize_text "$1")
    lower=$(printf '%s' "$norm" | tr '[:upper:]' '[:lower:]')
    case "$lower" in
        ""|none|null|n/a|na|-|"无"|"没有"|"暂无")
            return 0
            ;;
    esac
    return 1
}

FALSIFIED_NORM=$(normalize_text "$FALSIFIED")
EVIDENCE_NORM=$(normalize_text "$EVIDENCE")
HYPOTHESIS_NORM=$(normalize_text "$HYPOTHESIS")
ERROR_SIG_NORM=$(normalize_text "$ERROR_SIG")

if [ ! -f "$LOG_FILE" ]; then
    cat >"$LOG_FILE" <<EOF
# 进展感知修复病历: ISSUE-${ISSUE_ID}

> 每次重试必须记录 \`Hypothesis -> Evidence -> Falsified\`；硬上限 \`MAX_ATTEMPTS=${MAX_ATTEMPTS}\`。
EOF
fi

# ------------------------------------------------------------------------------
# 检查 1: 代码状态震荡检测 (A -> B -> A) -> Exit 201
# ------------------------------------------------------------------------------
if [ "$PREV_COUNT" -ge 1 ]; then
    for ((idx = 1; idx <= PREV_COUNT; idx++)); do
        prev_hash_file="${STATE_DIR}/attempt-${idx}.hash"
        if [ -f "$prev_hash_file" ]; then
            prev_hash=$(cat "$prev_hash_file")
            if [ "$CURRENT_STATE_HASH" = "$prev_hash" ]; then
                echo "⚡ ==========================================================="
                echo "   [熔断器 TRIP (Exit 201)] 检测到代码震荡 (A -> B -> A)！"
                echo "   当前代码状态与第 #${idx} 次尝试完全一致 (hash=${CURRENT_STATE_HASH:0:12})。"
                echo "   请停止原地打转，回退未证实补丁并重新诊断根因。"
                echo "==========================================================="
                exit 201
            fi
        fi
    done
fi

# ------------------------------------------------------------------------------
# 检查 2: 零信息增益检测 (同错误签名无新证伪，含历史 --falsified 震荡) -> Exit 203
# ------------------------------------------------------------------------------
if [ "$PREV_COUNT" -ge 1 ]; then
    prev_sig_file="${STATE_DIR}/attempt-${PREV_COUNT}.error_sig"
    prev_sig=""
    [ -f "$prev_sig_file" ] && prev_sig=$(cat "$prev_sig_file")

    if [ "$ERROR_SIG_NORM" = "$prev_sig" ] && is_empty_falsified "$FALSIFIED_NORM"; then
        echo "⚡ ==========================================================="
        echo "   [熔断器 TRIP (Exit 203)] 零信息增益！"
        echo "   与第 #${PREV_COUNT} 次尝试错误签名完全相同 (\"${ERROR_SIG_NORM}\")，"
        echo "   且未提供新的已证伪假设 (--falsified 为空)。"
        echo "==========================================================="
        exit 203
    fi

    for ((idx = 1; idx <= PREV_COUNT; idx++)); do
        hist_sig_file="${STATE_DIR}/attempt-${idx}.error_sig"
        hist_fal_file="${STATE_DIR}/attempt-${idx}.falsified"
        hist_sig=""
        hist_fal=""
        [ -f "$hist_sig_file" ] && hist_sig=$(cat "$hist_sig_file")
        [ -f "$hist_fal_file" ] && hist_fal=$(cat "$hist_fal_file")
        if [ "$ERROR_SIG_NORM" = "$hist_sig" ] && [ -n "$FALSIFIED_NORM" ] && [ "$FALSIFIED_NORM" = "$hist_fal" ]; then
            echo "⚡ ==========================================================="
            echo "   [熔断器 TRIP (Exit 203)] 零信息增益（重复已证伪假设）！"
            echo "   当前错误签名 (\"${ERROR_SIG_NORM}\") 与 --falsified (\"${FALSIFIED_NORM}\") 已在第 #${idx} 轮出现。"
            echo "==========================================================="
            exit 203
        fi
    done
fi

# ------------------------------------------------------------------------------
# 检查 3: Speculative Diff Creep (未回退旧补丁且改动文件数扩张) -> Exit 204
# ------------------------------------------------------------------------------
if [ "$PREV_COUNT" -ge 1 ]; then
    prev_files_file="${STATE_DIR}/attempt-${PREV_COUNT}.files"
    if [ -f "$prev_files_file" ]; then
        prev_files_count=$(wc -l <"$prev_files_file" | tr -d ' ')
        if [ "$prev_files_count" -gt 0 ] && [ "$CURRENT_FILES_COUNT" -gt "$prev_files_count" ]; then
            all_prev_still_dirty=1
            while IFS= read -r pf; do
                [ -n "$pf" ] || continue
                if ! grep -Fxq "$pf" "$CURRENT_FILES_TMP"; then
                    all_prev_still_dirty=0
                    break
                fi
            done <"$prev_files_file"
            if [ "$all_prev_still_dirty" -eq 1 ]; then
                echo "⚡ ==========================================================="
                echo "   [熔断器 TRIP (Exit 204)] 检测到 Speculative Diff Creep！"
                echo "   上轮 (#${PREV_COUNT}) 改动的 ${prev_files_count} 个文件仍全部保持脏状态未回退，"
                echo "   同时当前改动已扩张至 ${CURRENT_FILES_COUNT} 个文件。"
                echo "   请先清理/回退上一轮失败补丁，再尝试新假设。"
                echo "==========================================================="
                exit 204
            fi
        fi
    fi
fi

# ------------------------------------------------------------------------------
# 检查 4: 硬上限检测 (attempt_count > MAX_ATTEMPTS) -> Exit 202
# ------------------------------------------------------------------------------
if [ "$ATTEMPT_N" -gt "$MAX_ATTEMPTS" ] && [ "${ALLOW_SECOND_OPINION:-0}" != "1" ]; then
    echo "⚡ ==========================================================="
    echo "   [熔断器 TRIP (Exit 202)] 已达修复尝试硬上限 (${MAX_ATTEMPTS} 轮)！"
    echo "   当前请求为第 ${ATTEMPT_N} 轮，请暂停盲目试错，向用户汇报已证伪假设与剩余未知项。"
    echo "==========================================================="
    exit 202
fi

if [ "${ALLOW_SECOND_OPINION:-0}" = "1" ] && [ ! -f ".agents/TASK_CARD.md" ] \
    && [ ! -f "项目工作流/本地交接/TASK_CARD.md" ] && [ ! -f ".agents/HANDOFF.md" ]; then
    echo "WARN: ALLOW_SECOND_OPINION=1 但未检测到 .agents/TASK_CARD.md 或 项目工作流/本地交接/TASK_CARD.md，请维护交接卡。"
fi

# ------------------------------------------------------------------------------
# 全部反空转检查通过：落盘状态与 3 行进展日志
# ------------------------------------------------------------------------------
if [ "$IN_GIT" -eq 1 ] && [ -n "$BASE_COMMIT" ] && [ ! -f "${STATE_DIR}/base_commit" ]; then
    printf '%s\n' "$BASE_COMMIT" >"${STATE_DIR}/base_commit"
fi
if [ "$IN_GIT" -eq 0 ] && [ ! -f "${STATE_DIR}/base_manifest" ]; then
    cp "$CURRENT_MANIFEST_TMP" "${STATE_DIR}/base_manifest"
fi

printf '%s\n' "$CURRENT_STATE_HASH" >"${STATE_DIR}/attempt-${ATTEMPT_N}.hash"
printf '%s\n' "$ERROR_SIG_NORM" >"${STATE_DIR}/attempt-${ATTEMPT_N}.error_sig"
printf '%s\n' "$FALSIFIED_NORM" >"${STATE_DIR}/attempt-${ATTEMPT_N}.falsified"
cp "$CURRENT_FILES_TMP" "${STATE_DIR}/attempt-${ATTEMPT_N}.files"
printf '%s\n' "$ATTEMPT_N" >"${STATE_DIR}/count"

TIMESTAMP=$(date +"%Y-%m-%d %H:%M:%S")
cat >>"$LOG_FILE" <<EOF

### Attempt #${ATTEMPT_N} (${TIMESTAMP})
- **Hypothesis**: ${HYPOTHESIS_NORM}
- **Evidence**: ${EVIDENCE_NORM:-"(none)"}
- **Falsified**: ${FALSIFIED_NORM:-"(none)"}
- **Meta**: \`error_sig=${ERROR_SIG_NORM}\` | \`files_count=${CURRENT_FILES_COUNT}\` | \`state_hash=${CURRENT_STATE_HASH:0:12}\`
EOF

# 仅在显式传递 --commit 且位于 Git 仓库内时才提交/打标签
if [ "$DO_COMMIT" -eq 1 ] && [ "$IN_GIT" -eq 1 ]; then
    GIT_EXCLUDES=(":(exclude).agents" ":(exclude)项目工作流/本地交接")
    if [ -n "$LOG_DIR_REL" ]; then
        GIT_EXCLUDES+=(":(exclude)${LOG_DIR_REL}")
    fi
    if [ -n "$(git -c core.quotepath=false status --porcelain -- . "${GIT_EXCLUDES[@]}")" ]; then
        git add -A -- . "${GIT_EXCLUDES[@]}"
        git commit -q -m "fix(${ISSUE_ID}): attempt #${ATTEMPT_N} - ${HYPOTHESIS_NORM}" --no-verify
    fi
    git tag -f "fix-attempt/${ISSUE_ID}/${ATTEMPT_N}" HEAD >/dev/null
    echo "🏷️  已按 --commit 参数记录标签: fix-attempt/${ISSUE_ID}/${ATTEMPT_N}"
fi

echo "🩺 [进展感知熔断器] 已记录第 #${ATTEMPT_N}/${MAX_ATTEMPTS} 轮尝试 (ISSUE-${ISSUE_ID})"
echo "   state_hash=${CURRENT_STATE_HASH:0:12} files_count=${CURRENT_FILES_COUNT} error_sig=${ERROR_SIG_NORM}"
echo "   日志已更新: ${LOG_FILE}"
exit 0
