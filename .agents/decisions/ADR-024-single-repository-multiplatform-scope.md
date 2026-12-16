# ADR-024: Single Repository And Multi-Platform Scope

- **Status**: Accepted
- **Date**: 2026-12-04
- **Decision owner**: user
- **Related**: `ADR-001`, `ADR-004`, `ADR-008`, `ADR-009`, `ADR-025`

## Context

The repository contained conflicting project instructions: a Mac-only contract
and W1-W6 release guidance alongside the user's current direction to develop
Windows in the same repository from the R01-R17 plan. The accepted macOS
application is a stable reference, not a reason to block Windows work or to
copy macOS-native implementation into Windows.

## Decision

1. This repository is the single source, test, documentation, CI and release
   home for Sema on macOS and Windows.
2. Preserve the accepted macOS behavior, release evidence, installed-user data
   expectations and historical tags. Visual redesign may be shared across
   platforms; platform APIs and audio capture remain platform-specific.
3. Windows work follows only the user-supplied R01-R17 plan in seven stages.
   Archived W1-W6 material is provenance only and is not an execution source.
4. Do not claim Windows delivery based on code presence, mocks, CI or a package
   alone. Record Windows 10/11 x64 device verification and user acceptance
   separately.
5. The latest explicit user request takes precedence over stale repository
   wording and optional workflow templates. Security, data preservation and
   accepted release boundaries remain in force.

## Consequences

- README, contributor guidance, CI routing, release policy and indexes must use
  the same repository and platform state.
- Historical documents may be retained in an explicitly named archive, but
  active indexes must not present them as current plans.
- This decision does not authorize rewriting Mac application code or changing
  historical GitHub Releases.

## Verification

- Active entry documents identify this repository as the source of truth.
- No active document describes W1-W6 as the roadmap.
- Windows status distinguishes candidate, automated checks, device acceptance
  and release.
