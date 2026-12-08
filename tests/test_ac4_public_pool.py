"""AC4：方向无法识别的线索进入公海、owner 为空、主管恰好收到 1 条通知。"""
from __future__ import annotations

from tests.support import notifications_for, post_lead, records_for


def test_unrecognized_direction_goes_to_public_pool(client, seeded):
    body = post_lead(client, seeded, source="event", direction="医疗健康")
    lead = body["lead"]
    assignment = body["assignment"]

    assert lead["owner_id"] is None
    assert lead["pool_status"] == "public_pool"
    assert assignment["outcome"] == "public_pool"
    assert assignment["assigned_owner_id"] is None
    assert assignment["assigned_group_id"] is None
    assert assignment["rule_id"] == "RULE-PUBLIC-POOL-999"
    assert "医疗健康" in assignment["hit_reason"]


def test_supervisor_receives_exactly_one_notification(client, seeded):
    body = post_lead(client, seeded, source="event", direction="医疗健康")
    lead_id = body["lead"]["id"]

    inline = body["notifications"]
    assert len(inline) == 1
    assert inline[0]["recipient_id"] == str(seeded.supervisor_id)
    assert inline[0]["kind"] == "public_pool_lead"
    assert inline[0]["lead_id"] == lead_id

    fetched = notifications_for(client, seeded, lead_id)
    assert len(fetched) == 1
    assert fetched[0]["recipient_id"] == str(seeded.supervisor_id)

    by_recipient = client.get(
        f"/api/v1/notifications?recipient_id={seeded.supervisor_id}",
        headers=seeded.headers(),
    ).json()
    assert len(by_recipient) == 1


def test_public_pool_listing_contains_the_lead_with_reason(client, seeded):
    body = post_lead(client, seeded, source="member_referral")
    lead_id = body["lead"]["id"]
    pool = client.get("/api/v1/public-pool", headers=seeded.headers()).json()
    assert [row["lead_id"] for row in pool] == [lead_id]
    assert pool[0]["reason"]
    assert "缺少转介绍人" in pool[0]["reason"]


def test_pool_record_is_the_only_record_and_keeps_rule_id(client, seeded):
    body = post_lead(client, seeded, source="event", direction="医疗健康")
    records = records_for(client, seeded, body["lead"]["id"])
    assert len(records) == 1
    assert records[0]["rule_id"] == "RULE-PUBLIC-POOL-999"
    assert records[0]["candidate_snapshot"] == []

