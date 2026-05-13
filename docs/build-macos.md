# Build macOS

macOS builds must be produced on macOS or a macOS CI runner.

## Setup

```bash
python3.11 -m venv .venv
./.venv/bin/python -m pip install -e ".[dev]"
PLAYWRIGHT_BROWSERS_PATH=ms-playwright ./.venv/bin/python -m playwright install chromium
```

## Build

```bash
./.venv/bin/pyinstaller build/app.spec --clean
```

## Distribution notes

- The same Python codebase is intended to run on Windows and macOS.
- For public distribution, plan for Apple code signing and notarization.
- Test on a clean macOS user profile because Playwright browser path issues often appear only outside the dev machine.
