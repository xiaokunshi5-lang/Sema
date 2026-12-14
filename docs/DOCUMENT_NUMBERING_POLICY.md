<!-- HT-DOC-METADATA START -->
> **文档元数据**
>
> - 编号：`HT-2026.12.13-105`
> - 状态：`现行（最新版）`
> - 更新日期：`2026-12-14`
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

## Public source and provenance anchors

- A commit in this repository is a durable public evidence anchor only when
  it is reachable from `origin/main` or a public official release tag. A
  topic-branch commit is not a stable evidence anchor, even when that branch
  is visible on a remote.
- For an unpublished local starting point, cite its registered
  `HT-YYYY.MM.DD-NNN` identifier with the real date, or state explicitly that
  the local identifier is omitted from the public record. Do not describe a
  later merge commit as the starting commit. A later merge may be cited as a
  public-record or publication anchor when labeled as such.
- For an external dependency source pin, name the upstream repository and
  label the pin as an upstream revision. Keep it distinct from commits in
  this repository. Classify values such as `source_hash` by their surrounding
  context because the name alone does not identify a repository commit. Use
  non-hex placeholders for synthetic examples unless an exact digest is part
  of the documented protocol.
- Classify hash-shaped values by context. Label an explicitly identified
  SHA-256 as a checksum. Treat object IDs in a standard `.patch` or `.diff`
  `index <old>..<new> <mode>` line as Git blob IDs. Resolve any value cited as
  a commit against the eligible public history above.
- Do not silently rewrite historical patches. If an original is unsuitable
  for the current tree, retain it at its original public historical location
  and make the current index point to that location accurately. Clearly label
  any normalized derivative as not the original, describe the changed scope,
  and cite its public-record anchor.

## Sanitization boundary

The public sanitization check may ignore a compact `YYYYMMDD` token only when
it parses as a valid calendar date. Invalid dates and arbitrary eight-character
hexadecimal strings remain candidates for investigation. Git blob IDs are
excluded only in complete `index old..new <mode>` lines inside `.patch` or
`.diff` files.
