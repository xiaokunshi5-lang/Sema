#!/usr/bin/env bash
# 在目标项目内初始化可版本管理的 v2 三级认知契约目录，不覆盖已有文件。
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WORKFLOW_PACK="${WORKFLOW_PACK_DIR:-$(dirname "$SCRIPT_DIR")}"
TEMPLATE="${WORKFLOW_PACK}/项目契约模板.md"
TARGET_DIR="${PWD}/.agents"
TARGET_FILE="${TARGET_DIR}/PROJECT_CONTRACT.md"
IGNORE_FILE="${TARGET_DIR}/.gitignore"
CONFIG_FILE="${TARGET_DIR}/workflow.config"

if [ ! -f "$TEMPLATE" ]; then
    echo "❌ 未找到项目契约模板: $TEMPLATE" >&2
    exit 1
fi

mkdir -p "$TARGET_DIR/decisions" "$TARGET_DIR/fitness"

if [ ! -f "$IGNORE_FILE" ]; then
    cat >"$IGNORE_FILE" <<'EOF'
# 过程数据与本地快照默认不入库；长期项目知识显式放行。
*
!.gitignore
!PROJECT_CONTRACT.md
!decisions/
!decisions/**
!fitness/
!fitness/**
EOF
fi

if [ -f "$TARGET_FILE" ]; then
    echo "ℹ️  契约已存在，保持原文件不动: $TARGET_FILE"
else
    PROJECT_NAME=$(basename "$PWD")
    HEAD_SHA="UNVERIFIED"
    if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        HEAD_SHA=$(git rev-parse --short HEAD 2>/dev/null || echo "UNVERIFIED")
    fi
    TODAY=$(date +%Y-%m-%d)

    T_PROJECT="$PROJECT_NAME" T_SHA="$HEAD_SHA" T_TODAY="$TODAY" awk '
    function rep(s, k, v,   out, i) {
        out = ""
        while ((i = index(s, k)) > 0) {
            out = out substr(s, 1, i - 1) v
            s = substr(s, i + length(k))
        }
        return out s
    }
    {
        line = $0
        line = rep(line, "{{PROJECT_NAME}}", ENVIRON["T_PROJECT"])
        line = rep(line, "{{HEAD_SHA}}", ENVIRON["T_SHA"])
        line = rep(line, "{{TODAY}}", ENVIRON["T_TODAY"])
        line = rep(line, "{{INIT_DATE}}", ENVIRON["T_TODAY"])
        print line
    }' "$TEMPLATE" >"$TARGET_FILE"
    echo "✅ 已创建 DRAFT v2 项目契约: $TARGET_FILE (project=${PROJECT_NAME}, head=${HEAD_SHA}, date=${TODAY})"
fi

if [ -f "$CONFIG_FILE" ]; then
    echo "ℹ️  本地证据配置已存在，保持原文件不动: $CONFIG_FILE"
else
    cat >"$CONFIG_FILE" <<'EOF'
# 本地运行配置（不提交版本库）。按 .agents/PROJECT_CONTRACT.md L2 节填写真实命令。
CONTRACT_PATH=".agents/PROJECT_CONTRACT.md"
TEST_DIR="tests"
TEST_CMD=""
CORE_REGRESSION_CMD=""
SMOKE_CMD=""
LINT_CMD=""
BENCH_CMD=""
BENCH_BUDGET_PCT="3"
# 兼容旧键 BENCH_THRESHOLD（若单独赋值则优先生效，默认继承 BENCH_BUDGET_PCT）
BENCH_THRESHOLD=""
BENCH_HIGHER_IS_BETTER="0"
PERF_CRITICAL="0"
REPRO_REPEAT="1"
FAILURE_SIGNATURE_CMD=""
# 额外受保护路径（冒号、逗号或换行分隔，保留含空格路径；与契约 L2-PATH-* 合并供 diff_risk_check.sh 判定 R2）
PROTECTED_PATHS=""
# M4 高标攻坚锁定外部 Oracle / 基准脚本路径（冒号、逗号或换行分隔，写入 oracle.sha256 与 oracle.dirs）
ORACLE_PATHS=""
# 进展感知熔断器硬上限（默认 4 轮）
MAX_ATTEMPTS="4"
EOF
    echo "✅ 已创建本地证据配置骨架: $CONFIG_FILE"
fi

ROOT_IGNORE="${PWD}/.gitignore"
if [ -f "$ROOT_IGNORE" ] && grep -Eq '^[[:space:]]*/?\.agents/?[[:space:]]*$' "$ROOT_IGNORE"; then
    echo "⚠️  根目录 .gitignore 忽略了整个 .agents/；请放行 PROJECT_CONTRACT.md、decisions/ 与 fitness/。"
fi
echo "ℹ️  契约确认后运行: ${WORKFLOW_PACK}/scripts/contract_check.sh --require"
echo "ℹ️  R2/R3/M4 动工前运行: ${WORKFLOW_PACK}/scripts/capture_baseline.sh --strict"
