"""负向与边界：鉴权、越权、公海回退、幂等、在跟线索口径。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.models import Consultant, Member
from tests.support import consultants_by_no, notifications_for, post_lead, records_for


def _lead_count(client, ctx) -> int:
    response = client.get("/api/v1/leads", headers=ctx.headers())
    assert response.status_code == 200
    return len(response.json())


def test_unknown_source_is_rejected_without_side_effects(client, seeded):
    before = _lead_count(client, seeded)
    response = client.post("/api/v1/leads", json={"source": "wechat_group"}, headers=seeded.headers())
    assert response.status_code == 422
    assert _lead_count(client, seeded) == before


def test_missing_operator_header_is_rejected(client, seeded):
    response = client.post(
        "/api/v1/leads",
        json={"source": "official_site", "direction": "人工智能"},
        headers={"X-Org-Id": str(seeded.org_id)},
    )
    assert response.status_code == 401


def test_missing_org_header_is_rejected(client, seeded):
    response = client.post(
        "/api/v1/leads",
        json={"source": "official_site", "direction": "人工智能"},
        headers={"X-Operator-Id": str(seeded.supervisor_id)},
    )
    assert response.status_code == 401


def test_unknown_org_is_rejected(client, seeded):
    headers = {"X-Org-Id": str(uuid.uuid4()), "X-Operator-Id": str(seeded.supervisor_id)}
    response = client.post(
        "/api/v1/leads",
        json={"source": "official_site", "direction": "人工智能"},
        headers=headers,
    )
    assert response.status_code == 403


def test_malformed_org_id_is_rejected(client, seeded):
    headers = {"X-Org-Id": "not-a-uuid", "X-Operator-Id": str(seeded.supervisor_id)}
    response = client.post(
        "/api/v1/leads",
        json={"source": "official_site", "direction": "人工智能"},
        headers=headers,
    )
    assert response.status_code == 403


def test_lead_from_another_org_is_not_visible(client, seeded, seed):
    other = seed(org_code="second-org", org_name="第二示例组织")
    body = post_lead(client, seeded, source="official_site", direction="人工智能")
    lead_id = body["lead"]["id"]
    assert client.get(f"/api/v1/leads/{lead_id}", headers=other.headers()).status_code == 404
    assert lead_id not in {row["id"] for row in client.get("/api/v1/leads", headers=other.headers()).json()}


def test_site_from_another_org_is_rejected(client, seeded, seed):
    other = seed(org_code="second-org", org_name="第二示例组织")
    response = client.post(
        "/api/v1/leads",
        json={"source": "official_site", "direction": "人工智能", "site_id": str(other.site_id)},
        headers=seeded.headers(),
    )
    assert response.status_code == 422


def test_tie_break_uses_seniority_then_employee_no(client, seed):
    tied = seed(loads={"A-001": 4, "A-002": 4, "B-001": 0, "B-002": 0})
    a_lead = post_lead(client, tied, source="official_site", direction="人工智能")
    b_lead = post_lead(client, tied, source="event", direction="智能制造")
    assert a_lead["assignment"]["assigned_owner_employee_no"] == "A-001"
    assert b_lead["assignment"]["assigned_owner_employee_no"] == "B-001"
    assert {row["load"] for row in a_lead["assignment"]["candidate_snapshot"]} == {4}
    assert {row["load"] for row in b_lead["assignment"]["candidate_snapshot"]} == {0}


def test_closed_leads_do_not_count_as_active(client, seed):
    ctx = seed(extra_closed=2)
    loads = {row["employee_no"]: row["active_lead_count"] for row in consultants_by_no(client, ctx).values()}
    assert loads["A-001"] == 3
    body = post_lead(client, ctx, source="official_site", direction="人工智能")
    assert body["assignment"]["assigned_owner_employee_no"] == "A-001"
    snapshot = {row["employee_no"]: row["load"] for row in body["assignment"]["candidate_snapshot"]}
    assert snapshot == {"A-001": 3, "A-002": 5}


def test_soft_deleted_consultant_is_excluded(client, seeded, db):
    row = db.execute(select(Consultant).where(Consultant.employee_no == "A-001")).scalars().first()
    assert row is not None
    row.deleted_at = datetime.now(timezone.utc)
    db.commit()
    body = post_lead(client, seeded, source="official_site", direction="人工智能")
    assert body["assignment"]["assigned_owner_employee_no"] == "A-002"
    assert "A-001" not in set(consultants_by_no(client, seeded))


def test_channel_lead_without_channel_owner_falls_back_to_pool(client, seed):
    ctx = seed(with_channel_owner=False)
    body = post_lead(client, ctx, source="channel", channel_name="示例渠道（虚构）")
    assignment = body["assignment"]
    assert assignment["outcome"] == "public_pool"
    assert body["lead"]["owner_id"] is None
    assert "channel_owner" in assignment["hit_reason"]
    assert len(body["notifications"]) == 1
    assert len(notifications_for(client, ctx, body["lead"]["id"])) == 1


def test_referral_with_unknown_member_falls_back_to_pool(client, seeded):
    body = post_lead(
        client,
        seeded,
        source="member_referral",
        referral_member_id=str(uuid.uuid4()),
    )
    assert body["assignment"]["outcome"] == "public_pool"
    assert "转介绍人不存在" in body["assignment"]["hit_reason"]


def test_referral_member_without_team_falls_back_to_pool(client, seeded, db):
    member = Member(
        org_id=seeded.org_id,
        site_id=seeded.site_id,
        display_name="钟未分组",
        company_name="示例新材料有限公司",
        team_group_id=None,
    )
    db.add(member)
    db.commit()
    body = post_lead(client, seeded, source="member_referral", referral_member_id=str(member.id))
    assert body["assignment"]["outcome"] == "public_pool"
    assert "未归属招商团队" in body["assignment"]["hit_reason"]


def test_missing_direction_and_unmatched_source_both_fall_back(client, seeded):
    no_direction = post_lead(client, seeded, source="event")
    other_source = post_lead(client, seeded, source="other", direction="人工智能")
    assert no_direction["assignment"]["outcome"] == "public_pool"
    assert "未填写产业方向" in no_direction["assignment"]["hit_reason"]
    assert other_source["assignment"]["outcome"] == "public_pool"
    assert other_source["assignment"]["rule_id"] == "RULE-PUBLIC-POOL-999"
    assert len(no_direction["notifications"]) == 1
    assert len(other_source["notifications"]) == 1


def test_idempotency_key_reuses_lead_and_keeps_single_record(client, seeded):
    first = post_lead(
        client,
        seeded,
        key="retry-0001",
        source="event",
        direction="医疗健康",
    )
    second = post_lead(
        client,
        seeded,
        status=200,
        key="retry-0001",
        source="event",
        direction="医疗健康",
    )
    assert second["reused"] is True
    assert second["lead"]["id"] == first["lead"]["id"]
    assert len(records_for(client, seeded, first["lead"]["id"])) == 1
    assert len(notifications_for(client, seeded, first["lead"]["id"])) == 1


def test_direction_longer_than_limit_is_rejected(client, seeded):
    response = client.post(
        "/api/v1/leads",
        json={"source": "official_site", "direction": "方" * 65},
        headers=seeded.headers(),
    )
    assert response.status_code == 422


def test_unknown_lead_id_returns_404(client, seeded):
    response = client.get(f"/api/v1/leads/{uuid.uuid4()}", headers=seeded.headers())
    assert response.status_code == 404

