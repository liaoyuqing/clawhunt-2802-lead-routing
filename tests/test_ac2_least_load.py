"""AC2：A 组线索必须分给在跟 3 条的那名顾问。"""
from __future__ import annotations

from tests.support import consultants_by_no, post_lead


def test_a_group_lead_goes_to_the_consultant_with_three_active_leads(client, seeded):
    before = consultants_by_no(client, seeded)
    assert before["A-001"]["active_lead_count"] == 3
    assert before["A-002"]["active_lead_count"] == 5

    body = post_lead(client, seeded, source="official_site", direction="人工智能")
    assignment = body["assignment"]

    assert assignment["assigned_owner_employee_no"] == "A-001"
    assert assignment["assigned_owner_employee_no"] != "A-002"
    snapshot = {row["employee_no"]: row["load"] for row in assignment["candidate_snapshot"]}
    assert snapshot == {"A-001": 3, "A-002": 5}
    assert "在跟 3 条" in assignment["hit_reason"]


def test_least_loaded_consultant_is_recomputed_after_each_assignment(client, seeded):
    first = post_lead(client, seeded, source="official_site", direction="企业服务")
    assert first["assignment"]["assigned_owner_employee_no"] == "A-001"

    after = consultants_by_no(client, seeded)
    assert after["A-001"]["active_lead_count"] == 4
    assert after["A-002"]["active_lead_count"] == 5

    second = post_lead(client, seeded, source="official_site", direction="人工智能")
    assert second["assignment"]["assigned_owner_employee_no"] == "A-001"

    third = post_lead(client, seeded, source="event", direction="企业服务")
    assert third["assignment"]["assigned_owner_employee_no"] == "A-001"

    fourth = post_lead(client, seeded, source="official_site", direction="企业服务")
    assert fourth["assignment"]["assigned_owner_employee_no"] == "A-002"


def test_b_group_lead_goes_to_the_lighter_consultant(client, seeded):
    body = post_lead(client, seeded, source="event", direction="智能制造")
    assert body["assignment"]["assigned_owner_employee_no"] == "B-001"
    snapshot = {row["employee_no"]: row["load"] for row in body["assignment"]["candidate_snapshot"]}
    assert snapshot == {"B-001": 2, "B-002": 4}

