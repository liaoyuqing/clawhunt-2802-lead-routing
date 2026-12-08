"""Redact machine paths and credentials from captured run logs before publishing.

Usage:
    python scripts/sanitize_log.py docs/checks/pytest-sqlite.log [more.log ...]

Path redaction uses regexes only. Credentials are never hard-coded: this script
reads the values to redact from the SANITIZE_SECRETS environment variable
(comma separated) and also rewrites URL credentials and password assignments
structurally (a password assignment after an equals sign, and credentials inside a
connection URL). After rewriting a log it re-runs the repository hygiene checks on
the result and exits non-zero if anything still looks like a secret.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from self_scan import scan_text  # noqa: E402

DRIVE = r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]"
VENV_PATTERN = re.compile(DRIVE + r"[^\s'\"<>]*?(?:venv-clean|\.venv|venv)[\\/][^\s'\"<>]*")
REL_VENV_PATTERN = re.compile(r"(?:\.\.[\\/])+(?:[^\s'\"<>]*[\\/])?(?:venv-clean|\.venv|venv)[\\/][^\s'\"<>]*")
ABS_PATH_PATTERN = re.compile(DRIVE + r"[^\s'\"<>]*")
URL_CREDENTIALS = re.compile(r"(://[^:/@\s]+:)([^@\s]+)(@)")
PASSWORD_ASSIGN = re.compile(r"(?i)\b(password|passwd|pwd)\s*=\s*[^\s&;'\"]+")


def secret_values() -> list[str]:
    raw = os.environ.get("SANITIZE_SECRETS", "")
    return [value for value in (item.strip() for item in raw.split(",")) if len(value) >= 4]


def sanitize(text: str, secrets: list[str] | None = None) -> tuple[str, int]:
    replaced = 0
    for pattern, token in (
        (VENV_PATTERN, "<venv>"),
        (REL_VENV_PATTERN, "<venv>"),
        (ABS_PATH_PATTERN, "<abs-path>"),
    ):
        text, count = pattern.subn(token, text)
        replaced += count
    for value in secrets if secrets is not None else secret_values():
        if value in text:
            replaced += text.count(value)
            text = text.replace(value, "<secret>")
    text, count = URL_CREDENTIALS.subn(r"\1<secret>\3", text)
    replaced += count
    text, count = PASSWORD_ASSIGN.subn("password=<secret>", text)
    replaced += count
    return text, replaced


def main(argv: list[str]) -> int:
    paths = [Path(item) for item in argv[1:]]
    if not paths:
        print("usage: python scripts/sanitize_log.py <log> [log ...]")
        return 2
    secrets = secret_values()
    failures = 0
    for path in paths:
        original = path.read_text(encoding="utf-8", errors="replace")
        cleaned, replaced = sanitize(original, secrets)
        path.write_text(cleaned, encoding="utf-8")
        leftovers = scan_text(cleaned)
        print(
            f"{path.as_posix()}: redacted={replaced} secret_values={len(secrets)} "
            f"remaining_hits={leftovers if leftovers else 'none'}"
        )
        if leftovers:
            failures += 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))