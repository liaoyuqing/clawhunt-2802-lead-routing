"""AC1：四类来源线索的归属断言。

顺序按工单描述：官网（人工智能）→ 活动转化（智能制造）→ 会员转介绍 → 渠道。
四条线索在同一个组织内顺序创建，因此在跟线索数会随创建顺序变化。
"""
from __future__ import annotations

from tests.support import consultants_by_no, post_lead, records_for


def test_four_source_leads_route_to_expected_owner(client, seeded):
    payloads = [
        {"source": "official_site", "direction": "人工智能"},
        {"source": "event", "direction": "智能制造"},
        {"source": "member_referral", "referral_member_id": str(seeded.referrer_id)},
        {"source": "channel", "channel_name": "示例渠道（虚构）"},
    ]
    created = [post_lead(client, seeded, **payload) for payload in payloads]
    expected = [
        ("招商 A 组", "A-001", "consultant"),
        ("招商 B 组", "B-001", "consultant"),
        ("招商 B 组", "B-001", "consultant"),
        (None, "C-001", "channel_owner"),
    ]
    for payload, body, (group_name, employee_no, role) in zip(payloads, created, expected):
        assignment = body["assignment"]
        lead = body["lead"]
        assert assignment["outcome"] == "assigned", payload
        assert assignment["assigned_group_name"] == group_name, (payload, assignment)
        assert assignment["assigned_owner_employee_no"] == employee_no, (payload, assignment)
        assert assignment["assigned_owner_role"] == role, (payload, assignment)
        assert lead["owner_id"] == assignment["assigned_owner_id"]
        assert lead["pool_status"] == "assigned"
        assert client.get(f"/api/v1/leads/{lead['id']}", headers=seeded.headers()).json()["owner_id"] == lead["owner_id"]


def test_channel_lead_goes_to_channel_owner_not_to_a_group(client, seeded):
    body = post_lead(client, seeded, source="channel", channel_name="示例渠道（虚构）", direction="智能制造")
    assignment = body["assignment"]
    assert assignment["assigned_owner_employee_no"] == "C-001"
    assert assignment["assigned_group_id"] is None
    assert assignment["rule_id"] == "RULE-CHANNEL-OWNER-010"
    assert "渠道负责人" in assignment["hit_reason"]


def test_referral_uses_referrer_team_even_when_direction_points_elsewhere(client, seeded):
    body = post_lead(
        client,
        seeded,
        source="member_referral",
        direction="人工智能",
        referral_member_id=str(seeded.referrer_id),
    )
    assignment = body["assignment"]
    assert assignment["assigned_group_name"] == "招商 B 组"
    assert assignment["assigned_owner_employee_no"] in {"B-001", "B-002"}
    assert assignment["rule_id"] == "RULE-REFERRAL-TEAM-020"
    assert "郑一舟" in assignment["hit_reason"]


def test_each_created_lead_has_exactly_one_assignment_record(client, seeded):
    body = post_lead(client, seeded, source="official_site", direction="企业服务")
    records = records_for(client, seeded, body["lead"]["id"])
    assert len(records) == 1
    assert records[0]["lead_id"] == body["lead"]["id"]
    assert records[0]["rule_id"] == body["assignment"]["rule_id"]


def test_seeded_loads_match_the_requirement(client, seeded):
    loads = {employee_no: row["active_lead_count"] for employee_no, row in consultants_by_no(client, seeded).items()}
    assert loads["A-001"] == 3
    assert loads["A-002"] == 5
    assert loads["B-001"] == 2
    assert loads["B-002"] == 4

