"""Emit the machine-readable AC status table by running the E2E flow in-process.

Usage: python scripts/ac_report.py

Every line uses the fixed fields AC / item / expected / actual / verdict /
evidence so the table can be diffed between runs.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, make_engine, make_sessionmaker  # noqa: E402
from app.main import create_app  # noqa: E402
from app.seed import seed_demo  # noqa: E402

RULES_PATH = REPO_ROOT / "config" / "assignment_rules.json"
DEFAULT_DATABASE_URL = "sqlite+pysqlite:///:memory:"

failures = 0
checks = 0


def emit(ac: str, item: str, expected: str, actual: str, evidence: str) -> None:
    global failures, checks
    checks += 1
    verdict = "PASS" if expected == actual else "FAIL"
    if verdict == "FAIL":
        failures += 1
    print(
        f"AC={ac} | item={item} | expected={expected} | actual={actual} | "
        f"verdict={verdict} | evidence={evidence}"
    )


def new_client():
    engine = make_engine(DEFAULT_DATABASE_URL)
    Base.metadata.create_all(engine)
    factory = make_sessionmaker(engine)
    session = factory()
    ctx = seed_demo(session)
    session.commit()
    app = create_app(engine=engine, rules_path=RULES_PATH, create_schema=False, auth_mode="dev")
    return TestClient(app), ctx, session


def post(client: TestClient, ctx, **payload):
    response = client.post("/api/v1/leads", json=payload, headers=ctx.headers())
    assert response.status_code == 201, response.text
    return response.json()


def scenario_ac2() -> None:
    client, ctx, _session = new_client()
    with client:
        body = post(client, ctx, source="official_site", direction="人工智能")
    assignment = body["assignment"]
    loads = {row["employee_no"]: row["load"] for row in assignment["candidate_snapshot"]}
    emit("2", "A组线索承接人", "A-001", assignment["assigned_owner_employee_no"], "tests/test_ac2_least_load.py")
    emit("2", "候选负载快照", str({"A-001": 3, "A-002": 5}), str(loads), "tests/test_ac2_least_load.py")
    emit("2", "命中原因含在跟条数", "contain:在跟 3 条", "contain:在跟 3 条" if "在跟 3 条" in assignment["hit_reason"] else assignment["hit_reason"], "docs/checks/pytest-sqlite.log")


def scenario_e2e() -> None:
    client, ctx, _session = new_client()
    with client:
        payloads = [
            {"source": "official_site", "direction": "人工智能"},
            {"source": "event", "direction": "智能制造"},
            {"source": "member_referral", "referral_member_id": str(ctx.referrer_id)},
            {"source": "channel", "channel_name": "示例渠道（虚构）"},
        ]
        expected = [
            ("招商 A 组", "A-001"),
            ("招商 B 组", "B-001"),
            ("招商 B 组", "B-001"),
            (None, "C-001"),
        ]
        letters = ["官网线索", "活动转化线索", "会员转介绍线索", "渠道线索"]
        created_bodies: list[dict] = []
        for payload, (group_name, employee_no), letter in zip(payloads, expected, letters):
            body = post(client, ctx, **payload)
            created_bodies.append(body)
            assignment = body["assignment"]
            actual_group = assignment["assigned_group_name"]
            emit("1", f"{letter}归属组", str(group_name), str(actual_group), "tests/test_ac1_ownership.py")
            emit("1", f"{letter}承接人", employee_no, str(assignment["assigned_owner_employee_no"]), "tests/test_ac1_ownership.py")

        pool_lead = post(client, ctx, source="event", direction="医疗健康")
        lead_id = pool_lead["lead"]["id"]
        assignment = pool_lead["assignment"]
        emit("4", "无法识别方向线索 owner", "None", str(pool_lead["lead"]["owner_id"]), "tests/test_ac4_public_pool.py")
        emit("4", "公海状态", "public_pool", pool_lead["lead"]["pool_status"], "tests/test_ac4_public_pool.py")
        notifications = client.get(f"/api/v1/notifications?lead_id={lead_id}", headers=ctx.headers()).json()
        emit("4", "主管通知条数", "1", str(len(notifications)), "tests/test_ac4_public_pool.py")
        consultants = client.get("/api/v1/consultants", headers=ctx.headers()).json()
        recipient = next(
            (item for item in consultants if item["id"] == notifications[0]["recipient_id"]),
            None,
        )
        emit(
            "4",
            "通知接收人",
            "S-001",
            str(recipient["employee_no"]) if recipient else "unknown",
            "tests/test_ac4_public_pool.py",
        )
        pool_rows = client.get("/api/v1/public-pool", headers=ctx.headers()).json()
        emit("4", "公海列表含该线索", "1", str(len(pool_rows)), "tests/test_ac4_public_pool.py")

        all_lead_ids = [body["lead"]["id"] for body in created_bodies] + [lead_id]
        rule_ids: list[str] = []
        priorities: list[int] = []
        for current in all_lead_ids:
            records = client.get(
                f"/api/v1/leads/{current}/assignment-records", headers=ctx.headers()
            ).json()
            rule_ids.extend(record["rule_id"] for record in records)
            priorities.extend(record["rule_priority"] for record in records)
        emit("3", "分配记录条数", "5", str(len(rule_ids)), "tests/test_ac3_rule_trace.py")
        emit("3", "每条记录规则ID非空", "True", str(all(rule_id.strip() for rule_id in rule_ids)), "tests/test_ac3_rule_trace.py")
        emit("3", "规则ID取自规则配置", "True", str(
            set(rule_ids)
            == {
                "RULE-CHANNEL-OWNER-010",
                "RULE-REFERRAL-TEAM-020",
                "RULE-DIRECTION-GROUP-030",
                "RULE-PUBLIC-POOL-999",
            }
        ), "tests/test_ac3_rule_trace.py")
        emit("3", "规则优先级序列", "[30, 30, 20, 10, 999]", str(priorities), "tests/test_ac3_rule_trace.py")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    scenario_e2e()
    scenario_ac2()
    print(f"SUMMARY | checks={checks} | failures={failures} | verdict={'PASS' if failures == 0 else 'FAIL'}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
