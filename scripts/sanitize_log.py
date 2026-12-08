"""Redact local machine paths from captured run logs before they are published.

Usage:
    python scripts/sanitize_log.py docs/checks/pytest-sqlite.log [more.log ...]

pytest prints absolute paths for the interpreter, the root directory and any
warning location. Those paths describe one developer machine, so they are
replaced with placeholders before the log enters the repository. The script
also refuses to finish if a known secret marker survived.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

DRIVE = r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]"
VENV_PATTERN = re.compile(DRIVE + r"[^\s'\"<>]*?(?:venv-clean|\.venv|venv)[\\/][^\s'\"<>]*")
REL_VENV_PATTERN = re.compile(r"(?:\.\.[\\/])+(?:[^\s'\"<>]*[\\/])?(?:venv-clean|\.venv|venv)[\\/][^\s'\"<>]*")
ABS_PATH_PATTERN = re.compile(DRIVE + r"[^\s'\"<>]*")
FORBIDDEN = ("127.0.0.1", "localhost", "0.0.0.0", "cph_", "PgDazi", "Bearer ")


def sanitize(text: str) -> tuple[str, int]:
    replaced = 0
    for pattern in (VENV_PATTERN, REL_VENV_PATTERN, ABS_PATH_PATTERN):
        text, count = pattern.subn("<venv>" if pattern is not ABS_PATH_PATTERN else "<abs-path>", text)
        replaced += count
    return text, replaced


def main(argv: list[str]) -> int:
    paths = [Path(item) for item in argv[1:]]
    if not paths:
        print("usage: python scripts/sanitize_log.py <log> [log ...]")
        return 2
    failures = 0
    for path in paths:
        original = path.read_text(encoding="utf-8", errors="replace")
        cleaned, replaced = sanitize(original)
        path.write_text(cleaned, encoding="utf-8")
        leftovers = [marker for marker in FORBIDDEN if marker in cleaned]
        print(f"{path.as_posix()}: redacted={replaced} remaining_secrets={leftovers or 'none'}")
        if leftovers:
            failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
