#!/usr/bin/env bash
# 初始化与校验 v2 E3 任务交接卡（支持 .agents/TASK_CARD.md 与 项目工作流/本地交接/TASK_CARD.md 双路径）。
set -euo pipefail

SUBCMD="${1:-}"

usage() {
    cat >&2 <<'EOF'
用法:
  bash scripts/task_card.sh init [path] [--force]
  bash scripts/task_card.sh init <task-id> <M1|M2|M3|M4> <R0|R1|R2|R3> [base-ref] [--force]
  bash scripts/task_card.sh --validate [path]
EOF
    exit 1
}

[ -n "$SUBCMD" ] || usage
shift

resolve_default_init_path() {
    if [ -n "${TASK_CARD_PATH:-}" ]; then
        printf '%s' "$TASK_CARD_PATH"
    elif [ -d ".agents" ] && [ -w ".agents" ]; then
        printf '%s' ".agents/TASK_CARD.md"
    elif [ -d "项目工作流/本地交接" ] && [ -w "项目工作流/本地交接" ]; then
        printf '%s' "项目工作流/本地交接/TASK_CARD.md"
    elif [ -d "项目工作流" ] && [ -w "项目工作流" ]; then
        printf '%s' "项目工作流/本地交接/TASK_CARD.md"
    else
        printf '%s' ".agents/TASK_CARD.md"
    fi
}

resolve_validate_path() {
    local arg_path="${1:-}"
    if [ -n "$arg_path" ]; then
        printf '%s' "$arg_path"
    elif [ -n "${TASK_CARD_PATH:-}" ]; then
        printf '%s' "$TASK_CARD_PATH"
    elif [ -f ".agents/TASK_CARD.md" ]; then
        printf '%s' ".agents/TASK_CARD.md"
    elif [ -f "项目工作流/本地交接/TASK_CARD.md" ]; then
        printf '%s' "项目工作流/本地交接/TASK_CARD.md"
    else
        printf '%s' ".agents/TASK_CARD.md"
    fi
}

case "$SUBCMD" in
    init)
        force=0
        task_id=""
        mode=""
        risk=""
        base_ref=""
        pos=()
        while [ "$#" -gt 0 ]; do
            case "$1" in
                --force) force=1; shift ;;
                --task-id) [ "$#" -ge 2 ] || usage; task_id="$2"; shift 2 ;;
                --mode) [ "$#" -ge 2 ] || usage; mode="$2"; shift 2 ;;
                --risk) [ "$#" -ge 2 ] || usage; risk="$2"; shift 2 ;;
                --base-ref) [ "$#" -ge 2 ] || usage; base_ref="$2"; shift 2 ;;
                -h|--help) usage ;;
                -*) usage ;;
                *) pos+=("$1"); shift ;;
            esac
        done

        card_path=""
        if [ "${#pos[@]}" -eq 0 ]; then
            card_path=$(resolve_default_init_path)
        elif [ "${#pos[@]}" -eq 1 ]; then
            card_path="${pos[0]}"
        elif [ "${#pos[@]}" -eq 3 ] || [ "${#pos[@]}" -eq 4 ]; then
            task_id="${pos[0]}"
            mode="${pos[1]}"
            risk="${pos[2]}"
            base_ref="${pos[3]:-}"
            card_path=$(resolve_default_init_path)
        else
            usage
        fi

        if [ -n "$mode" ]; then
            case "$mode" in
                M1|M2|M3|M4) ;;
                *) echo "ERROR: mode must be M1|M2|M3|M4 (got: $mode)" >&2; exit 1 ;;
            esac
        fi
        if [ -n "$risk" ]; then
            case "$risk" in
                R0|R1|R2|R3) ;;
                *) echo "ERROR: risk must be R0|R1|R2|R3 (got: $risk)" >&2; exit 1 ;;
            esac
        fi

        pack_dir="${WORKFLOW_PACK_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
        tpl_path="${pack_dir}/任务交接卡模板.md"
        [ -f "$tpl_path" ] || { echo "ERROR: missing template: $tpl_path" >&2; exit 1; }

        if [ -e "$card_path" ] && [ "$force" -ne 1 ]; then
            echo "ERROR: TASK_CARD already exists: $card_path (pass --force to overwrite)" >&2
            exit 1
        fi

        mkdir -p "$(dirname "$card_path")"
        if [ -z "$task_id" ] && [ -z "$mode" ] && [ -z "$risk" ] && [ -z "$base_ref" ]; then
            cp "$tpl_path" "$card_path"
            echo "PASS: initialized $card_path"
        else
            if [ -z "$base_ref" ]; then
                base_ref="$(git rev-parse --short HEAD 2>/dev/null || true)"
                [ -n "$base_ref" ] || base_ref="UNSET"
            fi
            T_ID="$task_id" T_MODE="$mode" T_RISK="$risk" T_BASE="$base_ref" awk '
            function rep(s, k, v,   out, i) {
                if (v == "") return s
                out = ""
                while ((i = index(s, k)) > 0) {
                    out = out substr(s, 1, i - 1) v
                    s = substr(s, i + length(k))
                }
                return out s
            }
            {
                line = $0
                line = rep(line, "{{TASK_ID}}", ENVIRON["T_ID"])
                line = rep(line, "{{M1|M2|M3|M4}}", ENVIRON["T_MODE"])
                line = rep(line, "{{R0|R1|R2|R3}}", ENVIRON["T_RISK"])
                line = rep(line, "{{ACTIVE|BLOCKED|READY_FOR_GATE|DONE}}", "ACTIVE")
                line = rep(line, "{{BASE_REF}}", ENVIRON["T_BASE"])
                print line
            }' "$tpl_path" >"$card_path"
            echo "PASS: initialized $card_path (${task_id:-template} / ${mode:-UNSET} / ${risk:-UNSET} / ${base_ref})"
        fi
        ;;

    --validate)
        [ "$#" -le 1 ] || usage
        card_path=$(resolve_validate_path "${1:-}")
        if [ ! -s "$card_path" ]; then
            echo "ERROR: missing or empty TASK_CARD: $card_path" >&2
            exit 1
        fi

        line_count=$(wc -l <"$card_path" | tr -d ' ')
        if [ "$line_count" -gt 40 ]; then
            echo "ERROR: TASK_CARD exceeds 40 lines (${line_count} > 40): $card_path" >&2
            exit 1
        fi

        if grep -Fq '{{' "$card_path" || grep -Fq '}}' "$card_path"; then
            echo "ERROR: unresolved {{...}} placeholder in $card_path" >&2
            exit 1
        fi

        if ! grep -Eq '^## .*(模式与风险|L1)' "$card_path"; then
            echo "ERROR: missing required heading (模式与风险 / L1) in $card_path" >&2
            exit 1
        fi
        if ! grep -Eq '^## .*已验证' "$card_path"; then
            echo "ERROR: missing required heading (已验证) in $card_path" >&2
            exit 1
        fi
        if ! grep -Eq '^## .*已证伪' "$card_path"; then
            echo "ERROR: missing required heading (已证伪) in $card_path" >&2
            exit 1
        fi
        if ! grep -Eq '^## .*下一步' "$card_path"; then
            echo "ERROR: missing required heading (下一步) in $card_path" >&2
            exit 1
        fi

        echo "PASS: valid TASK_CARD (${card_path}, ${line_count} lines)"
        ;;

    *)
        usage
        ;;
esac
