"""离线确定性判定：不连数据库、不起服务，纯函数直接断言归属与公海。

Run: python -m pytest -q tests/test_rules_offline.py
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from app.routing import (
    ASSIGNED,
    PUBLIC_POOL,
    Catalog,
    Group,
    LeadFacts,
    Person,
    Referrer,
    best_candidate,
    decide,
    rank_candidates,
)
from app.rules import load_rules

RULES_PATH = Path(__file__).resolve().parents[1] / "config" / "assignment_rules.json"
CONFIG = load_rules(RULES_PATH)

A_GROUP = Group(code="A", name="招商 A 组", directions=("人工智能", "企业服务"))
B_GROUP = Group(code="B", name="招商 B 组", directions=("智能制造", "新消费"))

A_001 = Person("A-001", "顾晨曦", "consultant", load=3, joined_at=datetime(2025, 1, 6), group_code="A")
A_002 = Person("A-002", "邵闻", "consultant", load=5, joined_at=datetime(2025, 2, 17), group_code="A")
B_001 = Person("B-001", "林知遥", "consultant", load=2, joined_at=datetime(2025, 1, 13), group_code="B")
B_002 = Person("B-002", "贺兰川", "consultant", load=4, joined_at=datetime(2025, 3, 3), group_code="B")
C_001 = Person("C-001", "岑野", "channel_owner", load=0, joined_at=datetime(2025, 1, 20))
S_001 = Person("S-001", "罗敏", "supervisor", load=0, joined_at=datetime(2024, 12, 2))

CATALOG = Catalog(
    groups=(A_GROUP, B_GROUP),
    consultants=(A_001, A_002, B_001, B_002),
    channel_owners=(C_001,),
    supervisors=(S_001,),
)


def test_official_site_lead_routes_by_direction_to_least_loaded():
    decision = decide(LeadFacts(source="official_site", direction="人工智能"), CATALOG, CONFIG)
    assert decision.outcome == ASSIGNED
    assert decision.rule.rule_id == "RULE-DIRECTION-GROUP-030"
    assert decision.group_name == "招商 A 组"
    assert decision.owner.employee_no == "A-001"
    assert decision.owner.load == 3


def test_event_lead_routes_to_b_group():
    decision = decide(LeadFacts(source="event", direction="智能制造"), CATALOG, CONFIG)
    assert decision.outcome == ASSIGNED
    assert decision.group_name == "招商 B 组"
    assert decision.owner.employee_no == "B-001"


def test_referral_follows_the_referrer_team_not_the_direction():
    facts = LeadFacts(
        source="member_referral",
        direction="人工智能",
        referrer=Referrer(display_name="郑一舟", team_code="B"),
    )
    decision = decide(facts, CATALOG, CONFIG)
    assert decision.outcome == ASSIGNED
    assert decision.rule.rule_id == "RULE-REFERRAL-TEAM-020"
    assert decision.group_name == "招商 B 组"
    assert decision.owner.employee_no == "B-001"
    assert decision.referral_name == "郑一舟"


def test_channel_lead_goes_to_the_channel_owner():
    facts = LeadFacts(source="channel", direction="智能制造", channel_name="示例渠道")
    decision = decide(facts, CATALOG, CONFIG)
    assert decision.outcome == ASSIGNED
    assert decision.rule.rule_id == "RULE-CHANNEL-OWNER-010"
    assert decision.owner.employee_no == "C-001"
    assert decision.owner.role == "channel_owner"
    assert decision.group_name is None


def test_unmapped_direction_lands_in_public_pool_and_notifies_supervisor():
    decision = decide(LeadFacts(source="event", direction="医疗健康"), CATALOG, CONFIG)
    assert decision.outcome == PUBLIC_POOL
    assert decision.rule.rule_id == "RULE-PUBLIC-POOL-999"
    assert decision.owner is None
    assert decision.notification_count == 1
    assert decision.supervisor.employee_no == "S-001"
    assert "医疗健康" in decision.reason


def test_missing_referrer_falls_back_to_public_pool():
    decision = decide(LeadFacts(source="member_referral", referrer_missing=True), CATALOG, CONFIG)
    assert decision.outcome == PUBLIC_POOL
    assert "转介绍人不存在" in decision.reason


def test_referrer_without_team_falls_back_to_public_pool():
    facts = LeadFacts(source="member_referral", referrer=Referrer(display_name="散客会员"))
    decision = decide(facts, CATALOG, CONFIG)
    assert decision.outcome == PUBLIC_POOL
    assert "未归属招商团队" in decision.reason


def test_candidates_are_ranked_by_load_then_seniority_then_number():
    ranked = rank_candidates([A_002, A_001, B_002, B_001])
    assert [item.employee_no for item in ranked] == ["B-001", "A-001", "B-002", "A-002"]
    assert best_candidate([A_002, A_001]) is A_001


def test_tie_on_load_breaks_by_joining_date():
    younger = Person("A-009", "后来者", "consultant", load=3, joined_at=datetime(2025, 5, 1), group_code="A")
    decision = decide(LeadFacts(source="official_site", direction="人工智能"), _catalog_with(younger), CONFIG)
    assert decision.owner.employee_no == "A-001"


def test_every_decision_carries_a_rule_id():
    facts = [
        LeadFacts(source="official_site", direction="人工智能"),
        LeadFacts(source="event", direction="智能制造"),
        LeadFacts(source="member_referral", referrer=Referrer("郑一舟", "B")),
        LeadFacts(source="channel"),
        LeadFacts(source="event", direction="医疗健康"),
    ]
    decisions = [decide(item, CATALOG, CONFIG) for item in facts]
    assert all(item.rule.rule_id.strip() for item in decisions)
    assert [item.rule.rule_id for item in decisions] == [
        "RULE-DIRECTION-GROUP-030",
        "RULE-DIRECTION-GROUP-030",
        "RULE-REFERRAL-TEAM-020",
        "RULE-CHANNEL-OWNER-010",
        "RULE-PUBLIC-POOL-999",
    ]


def test_assigned_decision_returns_a_ranked_candidate_snapshot():
    decision = decide(LeadFacts(source="official_site", direction="人工智能"), CATALOG, CONFIG)
    assert [item.employee_no for item in decision.candidates] == ["A-001", "A-002"]
    assert [item.load for item in decision.candidates] == [3, 5]


def _catalog_with(extra: Person) -> Catalog:
    return Catalog(
        groups=CATALOG.groups,
        consultants=(*CATALOG.consultants, extra),
        channel_owners=CATALOG.channel_owners,
        supervisors=CATALOG.supervisors,
    )
