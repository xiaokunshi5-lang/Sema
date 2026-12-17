# ADR-023: Native overlay resize state and browser-only collapsed mode

- **Status**: Released in R18.1; automated release evidence retained
- **Date**: 2026-11-29
- **Decision owner**: user-authorized overlay resize repair
- **Pre-fix snapshot**: `pre-fix-overlay-resize-20261129` (private development history)
- **Fix attempt**: `fix-attempt/OVERLAY-RESIZE/1` (private development history)
- **First bad change**: R12 native overlay resize-state regression
- **Related**: `ADR-009`, `ADR-015`, `ADR-019`, `ADR-020`, `ADR-021`

## Background

The native subtitle overlay could open and float, but it did not resize when
the saved `hud_geometry.mode` was `collapsed`. The native React view treats
collapsed mode as browser-only, while Rust treated the same value as a real
`280x54` presentation. `OverlayState::resize_by_edge()` then updated only
`user_frame`; `presentation_frame` stayed at the collapsed size, so AppKit
continued to apply the old window frame.

`git bisect` from the accepted R11 checkpoint to the R12 checkpoint identified
the R12 change as the first bad state transition. It made
`presentation_frame` conditional on expanded mode in the resize path.

## Decision

1. `collapsed` is a browser mini-bar state and is not a valid persisted native
   overlay mode.
2. Native startup reads legacy geometry but normalizes the presentation mode to
   `expanded`. Existing user widths and heights are preserved.
3. A real native resize always promotes the state to `expanded` and atomically
   applies `presentation_frame = user_frame`.
4. Browser fallback may continue to use its own collapsed preview behavior.
5. Do not change the overlay window class, level, full-screen collection
   behavior, click-through truth table, hidden startup, or controlled exit path
   for this repair.

## Consequences

- Existing users with a legacy collapsed value do not need to delete settings
  or reset configuration.
- Opening the native overlay always yields an interactive expanded window.
- Resizing can no longer mutate invisible state while leaving the AppKit frame
  unchanged.
- A future native collapse feature would require a separate explicit design;
  it must not reuse the browser-only mini-bar state.

## Verification

- Red regression: `src-tauri/tests/repro_overlay_resize.rs`, `3/3` failures
  before the patch.
- Green regression: the same new tests passed `3/3` after the patch.
- Rust: `31` unit tests plus `2` resize integration tests passed.
- Frontend: TypeScript, `83` Vitest tests, and Vite build passed.
- Python: `278 passed, 473 subtests passed`; core regression
  `120 passed, 101 subtests passed`.
- Native lifecycle: `5/5` runs passed with `SemaSubtitlePanel`, level `1000`,
  full-screen Space presence, duplicate-instance exit, and clean shutdown.
- Native resize probe: `3/3` runs opened at `580x240`, responded to a system
  mouse drag, and changed the real AppKit width to `720`; hide returned
  `visible=false` and process exit code was `0`.
- The packaged `/Applications/Sema.app` is version `0.2.1`.
  Its release binary hash is
  `d948ee7b1ed955a4276dd5a5c30a322b2ff0adb654c965277358833189d6be54`; the
  installed-app lifecycle and resize probe also passed.

## Final Gate

The R18.1 watchdog passed all five gates with no waiver. The final baseline was
captured on the corresponding public release tree after increasing the
benchmark's per-sample frame repetitions from 10 to 100. The metric, command
and 3% threshold remain unchanged:

```text
baseline=0.000593 ms
current=0.000604 ms
threshold=3%
```

The public release tag is `v2.0-r18.1-ready`. Private development closeout
tags are not part of the public history.
