<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-2026.12.13-105`
> - 状态：`现行（最新版）`
> - 更新日期：`2026-12-13`
<!-- HT-DOC-METADATA END -->

# Document Numbering Policy

This policy prevents date-like document identifiers from being confused with
commit hashes while keeping the identifier readable to people.

## New identifiers

- New documents use `HT-YYYY.MM.DD-NNN`, for example `HT-2026.12.13-105`.
- The date must be a real calendar date written in ISO order. The dots are
  separators and are not part of a compact hash-like token.
- The three-digit serial is unique for that date.
- The `HT-DOC-YYYYMMDD-NNN` form is legacy. Existing identifiers and file
  names are not renamed or rewritten; references to them remain valid.

## New metadata block

Every newly created document starts with exactly three metadata lines:

```text
> - 编号：`HT-YYYY.MM.DD-NNN`
> - 状态：`现行（最新版）`
> - 更新日期：`YYYY-MM-DD`
```

When a document is superseded, use `已旧（被 HT-YYYY.MM.DD-NNN 取代）` as the
status and keep the original identifier unchanged. Historical records may
remain `历史归档` instead of claiming a current replacement.

The repository inventory must show each document's identifier, status, update
date and replacement relationship. The new numbering rule takes effect from
this document, `HT-2026.12.13-105`; earlier documents keep their legacy
identifiers.

## Sanitization boundary

The public sanitization check may ignore a compact `YYYYMMDD` token only when
it parses as a valid calendar date. Invalid dates and arbitrary eight-character
hexadecimal strings remain candidates for investigation. Git blob IDs are
excluded only in complete `index old..new <mode>` lines inside `.patch` or
`.diff` files.
