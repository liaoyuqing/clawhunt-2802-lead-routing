"""反向对照：把方向归组映射故意对调，AC1/AC2 必须变红。

Usage: python scripts/negative_control.py

A green suite only proves the code did not crash; this control proves the
assertions actually detect a wrong routing table. The mutated configuration is
generated in a temporary directory at run time and never committed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RULES_PATH = REPO_ROOT / "config" / "assignment_rules.json"
TARGET = "tests/test_ac1_ownership.py::test_four_source_leads_route_to_expected_owner"


def build_mutated_config(target_dir: Path) -> Path:
    payload = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    payload["direction_group_map"] = {
        "人工智能": "B",
        "企业服务": "B",
        "智能制造": "A",
        "新消费": "A",
    }
    path = target_dir / "mutated_rules.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        mutated = build_mutated_config(Path(tmp))
        environment = dict(os.environ)
        environment["TEST_RULES_PATH"] = str(mutated)
        completed = subprocess.run(
            [sys.executable, "-m", "pytest", TARGET, "-q", "--no-header"],
            cwd=REPO_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    tail = "\n".join(completed.stdout.strip().splitlines()[-12:])
    print("NEGATIVE-CONTROL | target=" + TARGET)
    print("NEGATIVE-CONTROL | exit_code=" + str(completed.returncode))
    print(tail)
    detected = completed.returncode != 0 and "failed" in completed.stdout
    if not detected:
        print("NEGATIVE-CONTROL | verdict=NOT-DETECTED（断言未变红，对照失败）")
        return 1
    print("NEGATIVE-CONTROL | verdict=DETECTED（映射被对调后断言如期变红）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

