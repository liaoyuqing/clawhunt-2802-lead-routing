"""Repository hygiene gate: scan every text file and fail on a banned marker.

Usage:
    python scripts/self_scan.py

Exit code 0 means: N files scanned, 0 hits. Any hit prints file:line and exits 1,
so run_all.py can make this the last mandatory step before a push. The marker
strings below are assembled from fragments on purpose: this file is scanned too,
and it must not trip over its own detector.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

LOOPBACK_IP = re.compile("127" + r"\.0\.0\.1")
LOOPBACK_HOST = re.compile("local" + "host")
WILDCARD_IP = re.compile("0" + r"\.0\.0\.0")
PLATFORM_TOKEN = re.compile("cp" + "h_")
AUTH_HEADER = re.compile("Bear" + r"er\s+[A-Za-z0-9._-]{12,}")
DRIVE_PATH = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
LONG_HEX = re.compile(r"\b[0-9a-f]{40}\b")
UNFINISHED = re.compile(r"\b" + "TO" + "DO" + r"\b|\b" + "FIX" + "ME" + r"\b")
PASSWORD_LITERAL = re.compile(r"(?i)password\s*=\s*[^\s<>\"']")

CHECKS = (
    ("loopback-ip", LOOPBACK_IP),
    ("loopback-host", LOOPBACK_HOST),
    ("wildcard-ip", WILDCARD_IP),
    ("platform-token", PLATFORM_TOKEN),
    ("auth-header-token", AUTH_HEADER),
    ("windows-drive-path", DRIVE_PATH),
    ("long-hex-secret", LONG_HEX),
    ("unfinished-marker", UNFINISHED),
    ("password-literal", PASSWORD_LITERAL),
)

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "venv", "venv-clean", "node_modules", ".mypy_cache"}
TEXT_SUFFIXES = {
    ".py", ".md", ".json", ".txt", ".log", ".ini", ".toml", ".yml", ".yaml",
    ".cfg", ".csv", ".sql", ".html", ".css", ".js", ".ts", ".sh", ".ps1",
}


def iter_text_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if path.is_dir():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.suffix.lower() in TEXT_SUFFIXES:
            files.append(path)
    return files


def scan_text(text: str) -> list[str]:
    hits: list[str] = []
    for label, pattern in CHECKS:
        for match in pattern.finditer(text):
            line_no = text.count("\n", 0, match.start()) + 1
            hits.append(f"{label}@line{line_no}")
    return hits


def scan_files(root: Path) -> tuple[int, list[str]]:
    hits: list[str] = []
    files = iter_text_files(root)
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for hit in scan_text(text):
            hits.append(f"{path.relative_to(root).as_posix()}: {hit}")
    return len(files), hits


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    count, hits = scan_files(REPO_ROOT)
    print(f"SELF-SCAN | files={count} | checks={len(CHECKS)}")
    if hits:
        for line in hits:
            print(f"SELF-SCAN | HIT | {line}")
        print(f"SELF-SCAN | verdict=FAIL | hits={len(hits)}")
        return 1
    print("SELF-SCAN | hits=0 | verdict=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
