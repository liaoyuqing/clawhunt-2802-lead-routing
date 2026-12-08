"""AC3：每条分配记录的规则 ID 非空且可回溯到规则配置。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from tests.support import post_lead, records_for

REPO_ROOT = Path(__file__).resolve().parents[1]
RULE_ID_PATTERN = re.compile(r"RULE-[A-Z0-9]+(?:-[A-Z0-9]+)*")


def _rule_ids_from_config() -> set[str]:
    payload = json.loads((REPO_ROOT / "config" / "assignment_rules.json").read_text(encoding="utf-8"))
    return {rule["rule_id"] for rule in payload["rules"]}


def test_every_record_has_a_rule_id_and_hit_reason(client, seeded):
    payloads = [
        {"source": "official_site", "direction": "人工智能"},
        {"source": "event", "direction": "智能制造"},
        {"source": "member_referral", "referral_member_id": str(seeded.referrer_id)},
        {"source": "channel", "channel_name": "示例渠道（虚构）"},
        {"source": "event", "direction": "医疗健康"},
    ]
    known = _rule_ids_from_config()
    priorities: list[int] = []
    for payload in payloads:
        body = post_lead(client, seeded, **payload)
        records = records_for(client, seeded, body["lead"]["id"])
        assert len(records) == 1
        record = records[0]
        assert record["rule_id"]
        assert RULE_ID_PATTERN.fullmatch(record["rule_id"]), record["rule_id"]
        assert record["rule_id"] in known
        assert record["rule_id"] in record["hit_reason"]
        assert len(record["hit_reason"]) > 20
        assert record["rule_priority"] >= 1
        priorities.append(record["rule_priority"])
    assert priorities == [30, 30, 20, 10, 999]


def test_rule_chain_covers_all_four_sources(client, seeded):
    payloads = [
        {"source": "official_site", "direction": "人工智能"},
        {"source": "event", "direction": "智能制造"},
        {"source": "member_referral", "referral_member_id": str(seeded.referrer_id)},
        {"source": "channel", "channel_name": "示例渠道（虚构）"},
        {"source": "official_site", "direction": "生物医药"},
    ]
    seen = {post_lead(client, seeded, **payload)["assignment"]["rule_id"] for payload in payloads}
    assert seen == {
        "RULE-CHANNEL-OWNER-010",
        "RULE-REFERRAL-TEAM-020",
        "RULE-DIRECTION-GROUP-030",
        "RULE-PUBLIC-POOL-999",
    }


def test_candidate_snapshot_records_loads_for_assignments(client, seeded):
    body = post_lead(client, seeded, source="official_site", direction="人工智能")
    record = records_for(client, seeded, body["lead"]["id"])[0]
    assert record["outcome"] == "assigned"
    assert record["candidate_snapshot"], record
    loads = sorted(row["load"] for row in record["candidate_snapshot"])
    assert loads == [3, 5]
    assert record["assigned_owner_id"] is not None
    assert record["assigned_group_id"] is not None

