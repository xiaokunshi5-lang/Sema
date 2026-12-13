#!/usr/bin/env python3
"""Apply and validate the repository documentation baseline metadata.

This utility only prepends or replaces the marked metadata block. It never
changes the document body that follows the block.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
BASELINE_COMMIT = "cb6adcf9fb013cc770f8a8cb6d9534d7158bdda7"
BASELINE_DATE = "2026-12-13"
METADATA_START = "<!-- HT-DOC-METADATA START -->"
METADATA_END = "<!-- HT-DOC-METADATA END -->"
INVENTORY_START = "<!-- HT-DOC-INVENTORY START -->"
INVENTORY_END = "<!-- HT-DOC-INVENTORY END -->"
VALID_STATUSES = ("现行", "已旧", "历史归档")
LEGACY_DOCUMENT_ID = re.compile(r"HT-DOC-\d{8}-\d{3}")
NEW_DOCUMENT_ID = re.compile(r"HT-\d{4}\.\d{2}\.\d{2}-\d{3}")

CURRENT_REPO_DOCS = {
    "docs/BASELINE_INDEX.md",
    "docs/CROSS_PLATFORM_CONSISTENCY.md",
    "docs/DOCUMENT_INVENTORY.md",
    "docs/MULTIPLATFORM_RELEASE.md",
    "docs/PRODUCT_READINESS_AUDIT.md",
    "docs/README.md",
    "docs/REPOSITORY_GOVERNANCE.md",
    "docs/WINDOWS_INSTALLER.md",
    "docs/releases/DUAL_PLATFORM_v2.0.md",
    "docs/releases/README.md",
    "docs/releases/windows/STAGE-1-R01-R02.md",
    "docs/workflows/WINDOWS_STAGE_VALIDATION_WORKFLOW.md",
}

HISTORICAL_REPO_PREFIXES = (
    "docs/MAC_EXECUTION_PLAN.md",
    "docs/RELEASE_REPORT_",
    "docs/fixes/",
    "docs/releases/archive/",
)

CURRENT_PLAN_DOCS = {
    "AI可执行阶段化总计划书_1至17轮全量整合版.md",
    "01_总纲与双系统改进计划/Windows版专门改进计划文档.md",
    "计划文档-UI只留浅色青柠-Codex执行.md",
    "计划文档-基线与工作流先行-Codex执行.md",
    "基线索引入口.md",
}

CURRENT_PLAN_ROUNDS = {
    f"02_分轮任务执行书/{name}轮计划文档.md"
    for name in (
        "第一",
        "第二",
        "第三",
        "第四",
        "第五",
        "第六",
        "第七",
        "第八",
        "第九",
        "第十",
        "第十一",
        "第十二",
        "第十三",
        "第十四",
        "第十五",
        "第十六",
        "第十七",
    )
}

HISTORICAL_PLAN_PREFIXES = (
    "01_总纲与双系统改进计划/第9轮问题复盘",
    "01_总纲与双系统改进计划/Mac版专门改进计划文档.md",
    "02_分轮任务执行书/第9轮问题修复",
    "02_分轮任务执行书/第10轮的问题修复",
    "02_分轮任务执行书/体感bug修复文档.md",
    "02_分轮任务执行书/悬浮窗长文本分区滚动修复文档.md",
    "02_分轮任务执行书/任务计划书",
    "03_前序专项调研报告/",
    "R10_悬浮窗不可见_问题定位书.md",
    "参考图反向提示词.md",
    "文档一致性审计报告_",
)

REPLACEMENTS = {
    "docs/MAC_EXECUTION_PLAN.md": "历史 Mac 验收证据；当前状态以 `docs/BASELINE_INDEX.md` 为准",
    "docs/WINDOWS_BACKEND_AUDIT.md": "被 `docs/BASELINE_INDEX.md` 与 `docs/releases/README.md` 的当前状态口径取代；仅保留历史审计",
    "docs/workflows/README.md": "由第 3 步安装的 `项目工作流/` v2 入口取代",
    "docs/workflows/UI审美与开源组件借鉴工作流.md": "由第 3 步安装的 `项目工作流/` v2 入口取代",
    "docs/workflows/工作流完善调研与实施计划.md": "由第 3 步安装的 `项目工作流/` v2 入口取代",
    "docs/workflows/程序修复工作流.md": "由第 3 步安装的 `项目工作流/` v2 入口取代",
    "docs/workflows/计划工作流.md": "由第 3 步安装的 `项目工作流/` v2 入口取代",
    "docs/workflows/项目契约模板.md": "由第 3 步安装的 `项目工作流/` v2 模板取代",
    "docs/workflows/项目适配与契约初始化工作流.md": "由第 3 步安装的 `项目工作流/` v2 入口取代",
    "00_文档体系总览与阅读导航.md": "由 `docs/BASELINE_INDEX.md` 取代",
    "README.md": "由 `docs/BASELINE_INDEX.md` 取代",
    "01_总纲与双系统改进计划/ADR_v2.1_关键架构决议记录.md": "由仓库 `.agents/decisions/` 的现行 ADR 取代",
    "01_总纲与双系统改进计划/重新开始的第二版改进计划文档.md": "由当前项目契约、R01-R17 整合计划与基线索引共同取代",
    "跨平台一致性设计规范.md": "由 `docs/CROSS_PLATFORM_CONSISTENCY.md` 取代",
    "计划文档-文档基线与工作流迁移-Codex执行.md": "由 `计划文档-基线与工作流先行-Codex执行.md` 取代",
    "开工提示词.md": "由第 3 步安装的新版 0-Hop 工作流入口取代",
    "05_子代理配置/README.md": "由 `.agents/decisions/ADR-026-subagent-model-routing.md` 取代",
}


@dataclass(frozen=True)
class Document:
    scope: str
    path: Path
    rel: str

    @property
    def key(self) -> str:
        return f"{self.scope}/{self.rel}"


def run_git(*args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def collect_documents(plan_root: Path) -> list[Document]:
    documents = [
        Document("repo", path, path.relative_to(ROOT).as_posix())
        for path in (ROOT / "docs").rglob("*.md")
    ]
    documents.extend(
        Document("plan", path, path.relative_to(plan_root).as_posix())
        for path in plan_root.rglob("*.md")
    )
    return sorted(documents, key=lambda item: item.key)


def status_for(document: Document) -> str:
    rel = document.rel
    if document.scope == "repo":
        if rel in CURRENT_REPO_DOCS:
            return "现行"
        if rel.startswith(HISTORICAL_REPO_PREFIXES):
            return "历史归档"
        return "已旧"
    if rel in CURRENT_PLAN_DOCS or rel in CURRENT_PLAN_ROUNDS:
        return "现行"
    if rel.startswith(HISTORICAL_PLAN_PREFIXES):
        return "历史归档"
    return "已旧"


def source_date(document: Document) -> str:
    if document.scope == "repo":
        committed = run_git("log", "-1", "--format=%cs", "--", document.rel)
        if committed:
            return committed
    stats = document.path.stat()
    timestamp = getattr(stats, "st_birthtime", stats.st_mtime)
    return dt.datetime.fromtimestamp(timestamp, tz=dt.timezone.utc).strftime("%Y-%m-%d")


def topic(document: Document, content: str) -> str:
    for line in content.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return document.path.stem


def relationship(document: Document, status: str) -> str:
    rel = document.rel
    if rel in REPLACEMENTS:
        return REPLACEMENTS[rel]
    if status == "现行":
        if document.scope == "repo":
            return "当前仓库现行文档；基线事实以 `docs/BASELINE_INDEX.md` 为准"
        if rel in CURRENT_PLAN_ROUNDS:
            return "现行 R01-R17 分轮执行书；代码事实以 `docs/BASELINE_INDEX.md` 为准"
        return "当前计划或技术参考；代码事实以 `docs/BASELINE_INDEX.md` 为准"
    if status == "历史归档":
        return "历史归档；仅用于追溯和验收证据，不作为当前计划或交付声明"
    return "已旧；仅保留正文追溯，被 `docs/BASELINE_INDEX.md` 及其现行文档取代"


def consistency(document: Document, status: str) -> str:
    if status == "现行" and document.scope == "repo":
        return "与当前基线入口一致"
    if status == "现行":
        return "规划依据；代码状态以基线索引为准"
    if status == "历史归档":
        return "历史证据保留；不得据此声明当前交付"
    return "正文保留；不作为现行实现依据"


def metadata_pattern() -> re.Pattern[str]:
    return re.compile(
        rf"{re.escape(METADATA_START)}.*?{re.escape(METADATA_END)}\n*",
        re.DOTALL,
    )


def strip_metadata(content: str) -> str:
    return metadata_pattern().sub("", content, count=1)


def parse_metadata(content: str) -> dict[str, str]:
    match = metadata_pattern().search(content)
    if not match:
        return {}
    block = match.group(0)
    fields: dict[str, str] = {}
    labels = {
        "编号": r"编号：`([^`]+)`",
        "状态": r"状态：`([^`]+)`",
        "更新日期": r"更新日期：`([^`]+)`",
        "修改日期": r"修改日期：`([^`]+)`",
        "基线锚点": r"基线锚点：`([^`]+)`",
        "关系": r"关系：(.+)",
        "取代关系": r"取代关系：(.+)",
    }
    for name, pattern in labels.items():
        found = re.search(pattern, block)
        if found:
            fields[name] = found.group(1).strip()
    return fields


def status_kind(status: str | None) -> str | None:
    if not status:
        return None
    for kind in VALID_STATUSES:
        if status == kind or status.startswith(f"{kind}（"):
            return kind
    return None


def document_id_date(identifier: str) -> dt.date | None:
    try:
        if LEGACY_DOCUMENT_ID.fullmatch(identifier):
            return dt.datetime.strptime(identifier[7:15], "%Y%m%d").date()
        if NEW_DOCUMENT_ID.fullmatch(identifier):
            return dt.date.fromisoformat(identifier[3:13].replace(".", "-"))
    except ValueError:
        return None
    return None


def valid_document_id(identifier: str) -> bool:
    return document_id_date(identifier) is not None


def new_document_id(date_value: str, number: int) -> str:
    return f"HT-{date_value.replace('-', '.')}-{number:03d}"


def replacement_from_status(status: str) -> str:
    match = re.search(r"已旧（被\s+`?([^`）]+)`?\s+取代）", status)
    return match.group(1).strip() if match else ""


def next_document_ids(documents: list[Document]) -> dict[str, str]:
    existing: dict[str, str] = {}
    used: set[str] = set()
    for document in documents:
        metadata = parse_metadata(document.path.read_text(encoding="utf-8"))
        identifier = metadata.get("编号")
        if identifier and valid_document_id(identifier):
            existing[document.key] = identifier
            used.add(identifier)
    next_number = 1
    for document in documents:
        if document.key in existing:
            continue
        while True:
            candidate = new_document_id(BASELINE_DATE, next_number)
            next_number += 1
            if candidate not in used:
                break
        existing[document.key] = candidate
        used.add(candidate)
    return existing


def build_metadata(
    document: Document,
    identifier: str,
    status: str,
    title: str,
) -> str:
    if status == "现行":
        status_label = "现行（最新版）"
    elif status == "已旧":
        relation = relationship(document, status)
        replacement = replacement_from_status(status) or relation
        status_label = f"已旧（被 {replacement} 取代）"
    else:
        status_label = status
    return "\n".join(
        (
            METADATA_START,
            "> **文档元数据**",
            ">",
            f"> - 编号：`{identifier}`",
            f"> - 状态：`{status_label}`",
            f"> - 更新日期：`{BASELINE_DATE}`",
            METADATA_END,
            "",
            "",
        )
    )


def apply_metadata(plan_root: Path) -> tuple[int, int, int]:
    documents = collect_documents(plan_root)
    ids = next_document_ids(documents)
    added = replaced = unchanged = 0
    for document in documents:
        original = document.path.read_text(encoding="utf-8")
        body = strip_metadata(original)
        status = status_for(document)
        metadata = build_metadata(document, ids[document.key], status, topic(document, body))
        updated = metadata + body
        if updated == original:
            unchanged += 1
            continue
        if metadata_pattern().search(original):
            replaced += 1
        else:
            added += 1
        with document.path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(updated)
        if strip_metadata(updated) != body:
            raise RuntimeError(f"body changed while tagging: {document.path}")
    return added, replaced, unchanged


def remove_metadata(plan_root: Path) -> tuple[int, int]:
    removed = unchanged = 0
    for document in collect_documents(plan_root):
        original = document.path.read_text(encoding="utf-8")
        body = strip_metadata(original)
        if body == original:
            unchanged += 1
            continue
        with document.path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(body)
        removed += 1
    return removed, unchanged


def inventory_table(documents: list[Document]) -> str:
    lines = [
        "| 范围 | 路径 | 编号 | 主题 | 状态 | 更新日期 | 取代关系 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for document in documents:
        content = document.path.read_text(encoding="utf-8")
        metadata = parse_metadata(content)
        body = strip_metadata(content)
        status = metadata.get("状态", "缺失")
        status_label = status
        if status_kind(status) == "现行":
            status_label = "现行（最新版）"
            replacement = "—"
        elif status_kind(status) == "已旧":
            replacement = replacement_from_status(status) or (
                metadata.get("取代关系") or metadata.get("关系") or "—"
            )
            if replacement_from_status(status):
                status_label = status
        else:
            replacement = metadata.get("取代关系") or metadata.get("关系") or "—"
        update_date = metadata.get("更新日期") or metadata.get("修改日期") or "缺失"
        path_label = (
            document.rel
            if document.scope == "repo"
            else f"计划文档目录/{document.rel}"
        )
        topic_label = topic(document, body).replace("|", "\\|")
        lines.append(
            "| "
            + " | ".join(
                (
                    "仓库" if document.scope == "repo" else "计划",
                    path_label.replace("|", "\\|"),
                    metadata.get("编号", "缺失"),
                    topic_label,
                    status_label,
                    update_date,
                    replacement.replace("|", "\\|") or "—",
                )
            )
            + " |"
        )
    return "\n".join(lines)


def write_inventory(plan_root: Path) -> None:
    documents = collect_documents(plan_root)
    inventory = ROOT / "docs/DOCUMENT_INVENTORY.md"
    if inventory not in [document.path for document in documents]:
        raise RuntimeError("docs/DOCUMENT_INVENTORY.md must exist before generating inventory")
    content = inventory.read_text(encoding="utf-8")
    table = inventory_table(documents)
    replacement = f"{INVENTORY_START}\n\n{table}\n\n{INVENTORY_END}"
    pattern = re.compile(
        rf"{re.escape(INVENTORY_START)}.*?{re.escape(INVENTORY_END)}",
        re.DOTALL,
    )
    if pattern.search(content):
        content = pattern.sub(replacement, content, count=1)
    else:
        content = content.rstrip() + "\n\n" + replacement + "\n"
    with inventory.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def local_link_targets(content: str) -> list[str]:
    targets: list[str] = []
    for match in re.finditer(r"(?<!!)\[[^\]]*\]\(([^)]+)\)", content):
        target = match.group(1).strip()
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1].strip()
        if not target or target.startswith(("#", "http://", "https://", "mailto:")):
            continue
        parsed = urlparse(target)
        if parsed.scheme == "file":
            continue
        path_part = parsed.path
        if path_part:
            targets.append(path_part)
    return targets


def check_links(documents: list[Document]) -> list[str]:
    errors: list[str] = []
    for document in documents:
        raw = document.path.read_text(encoding="utf-8")
        metadata = parse_metadata(raw)
        if status_kind(metadata.get("状态")) != "现行":
            continue
        content = strip_metadata(raw)
        for target in local_link_targets(content):
            if target.startswith("/"):
                continue
            resolved = (document.path.parent / target).resolve()
            if not resolved.exists():
                errors.append(f"{document.path}: broken link {target}")
    return errors


def validate(plan_root: Path) -> tuple[list[str], dict[str, int]]:
    documents = collect_documents(plan_root)
    errors: list[str] = []
    identifiers: dict[str, str] = {}
    counts = {status: 0 for status in VALID_STATUSES}
    for document in documents:
        content = document.path.read_text(encoding="utf-8")
        metadata = parse_metadata(content)
        is_new_style = "更新日期" in metadata and "修改日期" not in metadata
        required = (
            ("编号", "状态", "更新日期")
            if is_new_style
            else ("编号", "状态", "修改日期", "基线锚点", "关系")
        )
        for field in required:
            if not metadata.get(field):
                errors.append(f"{document.path}: missing metadata field {field}")
        status = metadata.get("状态")
        kind = status_kind(status)
        if kind in counts:
            counts[kind] += 1
        elif status:
            errors.append(f"{document.path}: invalid status {status}")
        identifier = metadata.get("编号")
        if identifier:
            if not valid_document_id(identifier):
                errors.append(f"{document.path}: invalid id {identifier}")
            if identifier in identifiers:
                errors.append(
                    f"duplicate id {identifier}: {identifiers[identifier]} and {document.path}"
                )
            identifiers[identifier] = str(document.path)
            if NEW_DOCUMENT_ID.fullmatch(identifier):
                if status not in ("现行（最新版）",) and not re.fullmatch(
                    r"已旧（被\s+`?[^`）]+`?\s+取代）",
                    status or "",
                ):
                    errors.append(f"{document.path}: invalid new-style status {status}")
        update_date = metadata.get("更新日期") or metadata.get("修改日期")
        if update_date:
            try:
                dt.date.fromisoformat(update_date)
            except ValueError:
                errors.append(f"{document.path}: invalid update date {update_date}")
        if is_new_style:
            if metadata.get("更新日期") != BASELINE_DATE:
                errors.append(f"{document.path}: unexpected update date")
        else:
            if metadata.get("修改日期") != BASELINE_DATE:
                errors.append(f"{document.path}: unexpected modification date")
            if metadata.get("基线锚点") != BASELINE_COMMIT:
                errors.append(f"{document.path}: unexpected baseline anchor")
    errors.extend(check_links(documents))
    return errors, counts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan-dir", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--remove", action="store_true")
    parser.add_argument("--inventory", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    plan_root = args.plan_dir.expanduser().resolve()
    if not plan_root.is_dir():
        parser.error(f"plan directory not found: {plan_root}")

    if args.apply:
        added, replaced, unchanged = apply_metadata(plan_root)
        print(
            f"metadata apply: added={added} replaced={replaced} unchanged={unchanged}"
        )
    if args.remove:
        removed, unchanged = remove_metadata(plan_root)
        print(f"metadata remove: removed={removed} unchanged={unchanged}")
    if args.inventory:
        write_inventory(plan_root)
        print("inventory: updated docs/DOCUMENT_INVENTORY.md")
    if args.check:
        errors, counts = validate(plan_root)
        print(
            "documents: "
            + " ".join(f"{status}={counts[status]}" for status in VALID_STATUSES)
        )
        if errors:
            for error in errors:
                print(f"ERROR {error}")
            return 1
        print("document baseline check: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
