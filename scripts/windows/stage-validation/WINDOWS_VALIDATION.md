# Windows Stage 1 Validation

This package validates the R01-R02 disaster-recovery and gate baseline on a
Windows 10/11 x64 physical host. It is a candidate verification aid, not a
Windows application release.

## Prerequisites

- Windows 10 19041+ or Windows 11 x64.
- Windows PowerShell 5.1.
- Git for Windows available on `PATH`.
- Python 3.12 available through `py -3.12` or `python` for watchdog self-test.
- No API key or real audio device is required.

## Run

1. Extract the ZIP to a writable folder.
2. Compare the ZIP SHA-256 with the value in the PR stage card.
3. Double-click `validate-stage.cmd`.
4. Do not use an existing HARRY checkout; the script creates its own temporary
   Git repository and never modifies the extracted source files.
5. The validator fails unless the host architecture is explicitly `AMD64`.
6. The rollback case modifies tracked files under `.agents/`, `scripts/` and
   `glossary_bank/`, then verifies those uncommitted changes survive rollback.
7. Stage 1 collects the OS version, architecture and PowerShell version.
   WebView2, display scale and audio devices are covered by later stages.

Expected review time is 10 to 15 minutes.

## Result

The script prints the generated report ZIP path and its SHA-256. Return the
original report ZIP, not only the extracted files, through the private
verification channel. Only the CASE summary and hashes belong in the public PR.

Exit codes:

- `0`: all checks passed.
- `2`: a validation check failed.
- `3`: the environment is incomplete, currently a missing Python 3.12 runtime.

The validator checks only temporary test data. It does not read `.env` from a
real installation, API keys, audio, screenshots or the verifier's home folder.
