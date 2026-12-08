"""One-key pipeline: offline determinism, full suite, AC table, hygiene gate.

Usage:
    python scripts/run_all.py

The hygiene gate (scripts/self_scan.py) is the last step on purpose: a push is
only safe when every text file in the repository is free of banned markers.
The negative control is not part of this pipeline because it must exit 1 by
design; run it separately with scripts/negative_control.py.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

STEPS = (
    ("离线确定性用例", ["-m", "pytest", "-q", "tests/test_rules_offline.py"]),
    ("全量用例", ["-m", "pytest", "-q"]),
    ("AC 状态表", ["scripts/ac_report.py"]),
    ("仓库卫生闸门", ["scripts/self_scan.py"]),
)


def main() -> int:
    environment = dict(os.environ)
    environment.setdefault("CRM_AUTH_MODE", "dev")
    failures = 0
    for label, args in STEPS:
        command = [sys.executable, *args]
        completed = subprocess.run(
            command,
            cwd=REPO_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        output = (completed.stdout + completed.stderr).strip()
        tail = "\n".join(output.splitlines()[-6:])
        verdict = "PASS" if completed.returncode == 0 else "FAIL"
        print(f"RUN-ALL | step={label} | exit_code={completed.returncode} | verdict={verdict}")
        print(tail)
        if completed.returncode != 0:
            failures += 1
            print("RUN-ALL | 中止：后续步骤不再执行")
            break
    print(f"RUN-ALL | steps={len(STEPS)} | failures={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
