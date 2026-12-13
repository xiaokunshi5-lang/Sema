#!/usr/bin/env bash
# ==============================================================================
# 三级认知契约校验与过时检测器: scripts/contract_check.sh
# 用法:
#   contract_check.sh [--contract <path>] [--config <path>]
#                     [--protected-paths] [--strict-stale] [--l1-hash] [--require]
# 退出码:
#   - 0   : 校验通过（非 Git 或软模式缺失契约时输出 CONTRACT_STATUS=PARTIAL）
#   - 107 : 契约结构违规、L3/ai 混入 L1/L2、缺少 L1/L2 节或强制模式下契约缺失
#   - 108 : 启用 --strict-stale 且存在 STALE 的 L2 锚点
# ==============================================================================
set -euo pipefail

CONTRACT_PATH=""
CONTRACT_EXPLICIT=0
CONFIG_PATH=".agents/workflow.config"
MODE_PROTECTED_PATHS=0
MODE_STRICT_STALE=0
MODE_L1_HASH=0
MODE_REQUIRE=0

usage() {
    cat >&2 <<'EOF'
用法: contract_check.sh [--contract <path>] [--config <path>] [--protected-paths] [--strict-stale] [--l1-hash] [--require]
EOF
    exit 2
}

while [ "$#" -gt 0 ]; do
    case "$1" in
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
        --protected-paths)
            MODE_PROTECTED_PATHS=1
            shift
            ;;
        --strict-stale)
            MODE_STRICT_STALE=1
            shift
            ;;
        --l1-hash)
            MODE_L1_HASH=1
            shift
            ;;
        --require)
            MODE_REQUIRE=1
            shift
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

ENV_PROTECTED_PATHS="${PROTECTED_PATHS:-}"
PROTECTED_PATHS=""
CONFIG_CONTRACT_PATH=""

if [ -f "$CONFIG_PATH" ]; then
    # 仅安全加载配置；若显式传了 --contract，保持命令行优先
    SAVED_CONTRACT_PATH="$CONTRACT_PATH"
    # shellcheck disable=SC1090
    if ! source "$CONFIG_PATH" 2>/dev/null; then
        echo "❌ 无法加载配置文件: $CONFIG_PATH" >&2
        exit 107
    fi
    CONFIG_CONTRACT_PATH="${CONTRACT_PATH:-}"
    if [ "$CONTRACT_EXPLICIT" -eq 1 ]; then
        CONTRACT_PATH="$SAVED_CONTRACT_PATH"
    fi
fi

if [ -z "$CONTRACT_PATH" ]; then
    CONTRACT_PATH="${CONFIG_CONTRACT_PATH:-.agents/PROJECT_CONTRACT.md}"
fi

# 合并环境变量与配置文件中的 PROTECTED_PATHS
COMBINED_CONFIG_PROTECTED=""
if [ -n "$PROTECTED_PATHS" ]; then
    COMBINED_CONFIG_PROTECTED="$PROTECTED_PATHS"
fi
if [ -n "$ENV_PROTECTED_PATHS" ]; then
    if [ -n "$COMBINED_CONFIG_PROTECTED" ]; then
        COMBINED_CONFIG_PROTECTED="${COMBINED_CONFIG_PROTECTED} ${ENV_PROTECTED_PATHS}"
    else
        COMBINED_CONFIG_PROTECTED="$ENV_PROTECTED_PATHS"
    fi
fi

sha256_stdin() {
    if command -v shasum >/dev/null 2>&1; then
        shasum -a 256 | awk '{print $1}'
    elif command -v sha256sum >/dev/null 2>&1; then
        sha256sum | awk '{print $1}'
    else
        echo "❌ 缺少 shasum 或 sha256sum 命令。" >&2
        return 1
    fi
}

trim_spaces() {
    printf '%s' "$1" | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//'
}

trim_token() {
    local v="$1"
    v=$(printf '%s' "$v" | sed -E 's/^[[:space:]]+//; s/[[:space:]]+$//; s/^`+//; s/`+$//; s/^[[:space:]]+//; s/[[:space:]]+$//')
    printf '%s' "$v"
}

is_placeholder_or_nonpath() {
    local v="$1"
    [ -z "$v" ] && return 0
    case "$v" in
        -|N/A|n/a|NA|na|无|cmd:*)
            return 0
            ;;
    esac
    if printf '%s' "$v" | grep -Fq '{{' || printf '%s' "$v" | grep -Fq '}}'; then
        return 0
    fi
    return 1
}

emit_config_protected_paths() {
    local raw="$1" token cleaned
    [ -n "$raw" ] || return 0
    # 仅按冒号、逗号、制表符、换行拆分，保留路径中的合法空格（如 "my dir/core file.js"）
    printf '%s\n' "$raw" | tr ':,\t\r' '\n\n\n\n' | while IFS= read -r token; do
        cleaned=$(trim_token "$token")
        cleaned="${cleaned#./}"
        if [ -z "$cleaned" ] || is_placeholder_or_nonpath "$cleaned"; then
            continue
        fi
        printf '%s\n' "$cleaned"
    done
}

# 解析并校验 L1/L2/L3 结构与认知隔离；输出 L2 数据行到 stdout（TAB 分隔：id, anchor, last_verified）
validate_and_extract_l2() {
    local file="$1"
    awk '
    function trim(s) {
        gsub(/^[[:space:]]+|[[:space:]]+$/, "", s)
        return s
    }
    function clean_cell(s) {
        s = trim(s)
        gsub(/^`+|`+$/, "", s)
        return trim(s)
    }
    function is_sep_row(arr, n,   i, c, has_dash) {
        has_dash = 0
        for (i = 1; i <= n; i++) {
            c = trim(arr[i])
            if (c !~ /^[: -]*$/) return 0
            if (index(c, "-") > 0) has_dash = 1
        }
        return has_dash
    }
    BEGIN {
        section = "NONE"
        in_fence = 0
        has_l1 = 0
        has_l2 = 0
        errors = 0
    }
    {
        sub(/\r$/, "", $0)
        if ($0 ~ /^[[:space:]]*```/) {
            in_fence = !in_fence
            next
        }
        if (in_fence) next

        if ($0 ~ /^## L1\./) {
            section = "L1"
            has_l1 = 1
            next
        }
        if ($0 ~ /^## L2\./) {
            section = "L2"
            has_l2 = 1
            next
        }
        if ($0 ~ /^## L3\./) {
            section = "L3"
            next
        }
        if ($0 ~ /^## /) {
            section = "OTHER"
            next
        }

        if (section != "L1" && section != "L2" && section != "L3") next
        # 支持标准管道表行以及省略首尾 | 的 GFM 表格行
        pipe_count = gsub(/\|/, "|", $0)
        is_table_line = 0
        if ($0 ~ /^[[:space:]]*\|/) {
            is_table_line = 1
        } else if (pipe_count >= 3 && $0 !~ /^[[:space:]]*(>|#|- |\* )/) {
            is_table_line = 1
        }
        if (!is_table_line) next

        line = trim($0)
        sub(/^\|/, "", line)
        sub(/\|$/, "", line)
        n = split(line, cols, "|")
        if (n < 2) next
        if (is_sep_row(cols, n)) next

        c1 = clean_cell(cols[1])
        c2 = clean_cell(cols[2])
        if (tolower(c1) == "id" && tolower(c2) == "authority") next

        if (n < 6) {
            printf("SCHEMA_ERROR: line %d (%s): expected 6 table columns, got %d\n", NR, section, n) > "/dev/stderr"
            errors++
            next
        }

        id = c1
        auth = c2
        src = clean_cell(cols[3])
        anc = clean_cell(cols[4])
        lv = clean_cell(cols[5])

        if (id == "" || auth == "" || src == "") {
            printf("SCHEMA_ERROR: line %d (%s): empty id/authority/source\n", NR, section) > "/dev/stderr"
            errors++
            next
        }

        if (section == "L1") {
            if (auth != "L1") {
                printf("SCHEMA_ERROR: line %d (%s): L1 row %s has illegal authority=%s (expected L1)\n", NR, section, id, auth) > "/dev/stderr"
                errors++
                next
            }
            if (src != "user") {
                printf("SCHEMA_ERROR: line %d (%s): L1 row %s has illegal source=%s (expected user)\n", NR, section, id, src) > "/dev/stderr"
                errors++
                next
            }
        } else if (section == "L2") {
            if (auth != "L2") {
                printf("SCHEMA_ERROR: line %d (%s): L2 row %s has illegal authority=%s (expected L2)\n", NR, section, id, auth) > "/dev/stderr"
                errors++
                next
            }
            if (src != "code" && src != "test") {
                printf("SCHEMA_ERROR: line %d (%s): L2 row %s has illegal source=%s (expected code|test)\n", NR, section, id, src) > "/dev/stderr"
                errors++
                next
            }
            gsub(/\t/, " ", id)
            gsub(/\t/, " ", anc)
            gsub(/\t/, " ", lv)
            if (anc == "") anc = "__EMPTY__"
            if (lv == "") lv = "__EMPTY__"
            printf("%s\t%s\t%s\n", id, anc, lv)
        } else if (section == "L3") {
            if (auth != "L3") {
                printf("SCHEMA_ERROR: line %d (%s): L3 row %s has illegal authority=%s (expected L3; L1/L2 forbidden inside L3)\n", NR, section, id, auth) > "/dev/stderr"
                errors++
                next
            }
            if (src != "ai") {
                printf("SCHEMA_ERROR: line %d (%s): L3 row %s has illegal source=%s (expected ai)\n", NR, section, id, src) > "/dev/stderr"
                errors++
                next
            }
        }
    }
    END {
        if (!has_l1) {
            printf("SCHEMA_ERROR: missing required section \"## L1.\"\n") > "/dev/stderr"
            errors++
        }
        if (!has_l2) {
            printf("SCHEMA_ERROR: missing required section \"## L2.\"\n") > "/dev/stderr"
            errors++
        }
        if (errors > 0) exit 107
    }
    ' "$file"
}

# 缺失契约文件处理
if [ ! -f "$CONTRACT_PATH" ]; then
    if [ "$MODE_PROTECTED_PATHS" -eq 1 ]; then
        if [ "$MODE_REQUIRE" -eq 1 ]; then
            echo "❌ [107] 缺少项目契约: $CONTRACT_PATH" >&2
            exit 107
        fi
        emit_config_protected_paths "$COMBINED_CONFIG_PROTECTED" | awk '!seen[$0]++'
        exit 0
    fi
    if [ "$MODE_L1_HASH" -eq 1 ]; then
        echo "❌ [107] 缺少项目契约，无法计算 L1 哈希: $CONTRACT_PATH" >&2
        exit 107
    fi
    if [ "$MODE_STRICT_STALE" -eq 1 ] || [ "$MODE_REQUIRE" -eq 1 ]; then
        echo "CONTRACT_STATUS=MISSING"
        echo "STALE_COUNT=0"
        exit 107
    fi
    echo "CONTRACT_STATUS=PARTIAL"
    echo "STALE_COUNT=0"
    exit 0
fi

# --l1-hash 模式：先验证结构，再仅对 ## L1. 节（不含 ## L2. 及之后）计算 SHA-256
if [ "$MODE_L1_HASH" -eq 1 ]; then
    rc=0
    validate_and_extract_l2 "$CONTRACT_PATH" >/dev/null || rc=$?
    if [ "$rc" -ne 0 ]; then
        exit 107
    fi
    awk '
        { sub(/\r$/, "", $0) }
        /^## L1\./ { in_l1 = 1; print; next }
        in_l1 && /^## / { in_l1 = 0 }
        in_l1 { print }
    ' "$CONTRACT_PATH" | sha256_stdin
    exit 0
fi

# 提取并校验 L2 行
L2_ROWS_FILE=$(mktemp "${TMPDIR:-/tmp}/contract-l2.XXXXXX")
trap 'rm -f "$L2_ROWS_FILE"' EXIT

rc=0
validate_and_extract_l2 "$CONTRACT_PATH" >"$L2_ROWS_FILE" || rc=$?
if [ "$rc" -ne 0 ]; then
    # Fail-closed：无论是否 --protected-paths，契约结构违规一律返回 107，严禁静默丢失 L2-PATH-*
    if [ "$MODE_PROTECTED_PATHS" -eq 0 ]; then
        echo "CONTRACT_STATUS=INVALID"
        echo "STALE_COUNT=0"
    fi
    exit 107
fi

# --protected-paths 模式：输出所有 L2-PATH-* 锚点 + workflow.config 中的 PROTECTED_PATHS（去重）
if [ "$MODE_PROTECTED_PATHS" -eq 1 ]; then
    {
        while IFS=$'\t' read -r row_id row_anc _row_lv; do
            [ -n "$row_id" ] || continue
            case "$row_id" in
                L2-PATH-*)
                    [ "$row_anc" = "__EMPTY__" ] && continue
                    printf '%s\n' "$row_anc" | tr ',' '\n' | while IFS= read -r item; do
                        cleaned=$(trim_token "$item")
                        cleaned="${cleaned#./}"
                        if [ -z "$cleaned" ] || is_placeholder_or_nonpath "$cleaned"; then
                            continue
                        fi
                        printf '%s\n' "$cleaned"
                    done
                    ;;
            esac
        done <"$L2_ROWS_FILE"
        emit_config_protected_paths "$COMBINED_CONFIG_PROTECTED"
    } | awk 'NF && !seen[$0]++'
    exit 0
fi

# 检查契约确认态与 L1/L2 未解析占位符（--require 下强制 Exit 107；软模式记 DRAFT）
CONTRACT_META_STATUS=$(sed -n 's/^contract_status:[[:space:]]*//p' "$CONTRACT_PATH" | head -n 1 | tr -d '"\r' | sed -E 's/^[[:space:]]+|[[:space:]]+$//g')
HAS_L1_L2_PLACEHOLDER=0
if awk '
    BEGIN { in_fence = 0; sec = "FRONT" }
    { sub(/\r$/, "", $0) }
    /^[[:space:]]*```/ { in_fence = !in_fence; next }
    in_fence { next }
    /^## L1\./ { sec = "L1"; next }
    /^## L2\./ { sec = "L2"; next }
    /^## / { sec = "OTHER"; next }
    (sec == "FRONT" || sec == "L1" || sec == "L2") && ($0 ~ /\{\{/ || $0 ~ /\}\}/) { found = 1; exit 0 }
    END { exit (found ? 0 : 1) }
' "$CONTRACT_PATH"; then
    HAS_L1_L2_PLACEHOLDER=1
fi

IS_DRAFT_OR_UNFILLED=0
if [ "$CONTRACT_META_STATUS" != "CONFIRMED" ] || [ "$HAS_L1_L2_PLACEHOLDER" -eq 1 ]; then
    IS_DRAFT_OR_UNFILLED=1
    if [ "$MODE_REQUIRE" -eq 1 ]; then
        if [ "$CONTRACT_META_STATUS" != "CONFIRMED" ]; then
            echo "SCHEMA_ERROR: contract_status=${CONTRACT_META_STATUS:-empty} (expected CONFIRMED under --require)" >&2
        fi
        if [ "$HAS_L1_L2_PLACEHOLDER" -eq 1 ]; then
            echo "SCHEMA_ERROR: unresolved {{...}} placeholders in frontmatter/L1/L2 (forbidden under --require)" >&2
        fi
        echo "CONTRACT_STATUS=${CONTRACT_META_STATUS:-DRAFT}"
        echo "STALE_COUNT=0"
        exit 107
    fi
fi

# 默认检查模式：Git 锚点过时检测
IN_GIT=0
HAS_HEAD=0
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    IN_GIT=1
    if git rev-parse --verify HEAD >/dev/null 2>&1; then
        HAS_HEAD=1
    fi
fi

if [ "$IN_GIT" -ne 1 ] || [ "$HAS_HEAD" -ne 1 ]; then
    echo "CONTRACT_STATUS=PARTIAL"
    echo "STALE_COUNT=0"
    exit 0
fi

STALE_COUNT=0
STALE_LINES=()

while IFS=$'\t' read -r row_id row_anc row_lv; do
    [ -n "$row_id" ] || continue
    [ "$row_anc" = "__EMPTY__" ] && continue
    [ "$row_lv" = "__EMPTY__" ] && row_lv=""

    lv_clean=$(trim_token "$row_lv")
    sha=""
    if [ -n "$lv_clean" ] && ! printf '%s' "$lv_clean" | grep -Fq '{{'; then
        if [[ "$lv_clean" =~ ^([0-9a-fA-F]{7,40})([[:space:],;]|$) ]]; then
            sha="${BASH_REMATCH[1]}"
        fi
    fi

    # 解析锚点（支持逗号分隔多路径）
    while IFS= read -r raw_item; do
        anc=$(trim_token "$raw_item")
        if [ -z "$anc" ] || is_placeholder_or_nonpath "$anc"; then
            continue
        fi
        # 剥离 path:line 或 path#symbol 后缀
        anc_path="$anc"
        anc_path="${anc_path%%#*}"
        if [[ "$anc_path" =~ ^(.+):[0-9]+(-[0-9]+)?$ ]]; then
            anc_path="${BASH_REMATCH[1]}"
        fi
        anc_path="${anc_path#./}"
        [ -n "$anc_path" ] || continue

        has_glob=0
        case "$anc_path" in
            *'*'*|*'?'*|*'['*) has_glob=1 ;;
        esac

        if [ -z "$sha" ]; then
            # 真实路径锚点却缺少有效提交 SHA（如 UNVERIFIED / 空），标记 STALE 防静默放过
            STALE_LINES+=("STALE: ${row_id} ${anc_path} (unverified last_verified=${lv_clean:-empty})")
            STALE_COUNT=$((STALE_COUNT + 1))
            continue
        fi

        if [ "$has_glob" -eq 0 ] && [ ! -e "$anc_path" ]; then
            STALE_LINES+=("STALE: ${row_id} ${anc_path} (missing path)")
            STALE_COUNT=$((STALE_COUNT + 1))
            continue
        fi

        if ! git cat-file -e "${sha}^{commit}" 2>/dev/null; then
            # 假 SHA 或 rebase 后不可达提交，标记 STALE 而非静默跳过
            STALE_LINES+=("STALE: ${row_id} ${anc_path} (unknown commit=${sha})")
            STALE_COUNT=$((STALE_COUNT + 1))
            continue
        fi

        git_hits=""
        if [ "$has_glob" -eq 1 ]; then
            # 使用 Git 默认 wildmatch 路径规范（* 匹配嵌套子目录，与 diff_risk_check.sh 保持一致）
            # 若模式以 **/ 开头，同时匹配根目录去前缀版本
            if [[ "$anc_path" == "**/"* ]]; then
                root_variant="${anc_path#\*\*/}"
                git_hits=$(git -c core.quotepath=false log --oneline "${sha}..HEAD" -- "$anc_path" "$root_variant" ":(glob)${anc_path}" 2>/dev/null || true)
            else
                git_hits=$(git -c core.quotepath=false log --oneline "${sha}..HEAD" -- "$anc_path" ":(glob)${anc_path}" 2>/dev/null || true)
            fi
        else
            git_hits=$(git -c core.quotepath=false log --oneline "${sha}..HEAD" -- "$anc_path" 2>/dev/null || true)
        fi
        if [ -n "$git_hits" ]; then
            STALE_LINES+=("STALE: ${row_id} ${anc_path} (last_verified=${sha})")
            STALE_COUNT=$((STALE_COUNT + 1))
        fi
    done < <(printf '%s\n' "$row_anc" | tr ',' '\n')
done <"$L2_ROWS_FILE"

if [ "$STALE_COUNT" -gt 0 ]; then
    for stale_line in "${STALE_LINES[@]}"; do
        echo "$stale_line"
    done
    echo "CONTRACT_STATUS=STALE"
    echo "STALE_COUNT=${STALE_COUNT}"
    if [ "$MODE_STRICT_STALE" -eq 1 ]; then
        exit 108
    fi
    exit 0
fi

if [ "$IS_DRAFT_OR_UNFILLED" -eq 1 ]; then
    echo "CONTRACT_STATUS=DRAFT"
    echo "STALE_COUNT=0"
    exit 0
fi

echo "CONTRACT_STATUS=OK"
echo "STALE_COUNT=0"
exit 0
