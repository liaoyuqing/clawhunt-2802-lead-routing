"""Pure routing core: rule evaluation over plain in-memory facts.

Nothing in this module touches the database, the clock or the environment, so the
allocation decisions can be asserted offline with hand-built fixtures
(tests/test_rules_offline.py). The write side (app/assignment.py) loads a
Catalog from the database, calls decide() and persists the outcome.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.rules import Rule, RuleConfig

ASSIGNED = "assigned"
PUBLIC_POOL = "public_pool"


@dataclass(frozen=True)
class Person:
    employee_no: str
    display_name: str
    role: str
    load: int = 0
    joined_at: datetime | None = None
    group_code: str | None = None


@dataclass(frozen=True)
class Group:
    code: str
    name: str
    directions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Referrer:
    display_name: str
    team_code: str | None = None


@dataclass(frozen=True)
class LeadFacts:
    source: str
    direction: str | None = None
    channel_name: str | None = None
    referrer: Referrer | None = None
    referrer_missing: bool = False


@dataclass(frozen=True)
class Catalog:
    groups: tuple[Group, ...] = ()
    consultants: tuple[Person, ...] = ()
    channel_owners: tuple[Person, ...] = ()
    supervisors: tuple[Person, ...] = ()

    def group(self, code: str | None) -> Group | None:
        if code is None:
            return None
        for item in self.groups:
            if item.code == code:
                return item
        return None


@dataclass(frozen=True)
class Decision:
    outcome: str
    rule: Rule
    group_code: str | None = None
    group_name: str | None = None
    owner: Person | None = None
    candidates: tuple[Person, ...] = ()
    referral_name: str | None = None
    notes: tuple[str, ...] = ()
    reason: str = ""
    supervisor: Person | None = None

    @property
    def notification_count(self) -> int:
        return 1 if self.outcome == PUBLIC_POOL and self.supervisor is not None else 0

    @property
    def load(self) -> int | None:
        return self.owner.load if self.owner is not None else None


def normalize_direction(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def rank_candidates(people: list[Person] | tuple[Person, ...]) -> tuple[Person, ...]:
    """Load first, then seniority, then employee number: a total, stable order."""
    return tuple(sorted(people, key=lambda item: (item.load, item.joined_at or datetime.min, item.employee_no)))


def best_candidate(people: list[Person] | tuple[Person, ...]) -> Person | None:
    ranked = rank_candidates(people)
    return ranked[0] if ranked else None


def _fixed_owner(rule: Rule, facts: LeadFacts, catalog: Catalog) -> Decision:
    role = rule.action.get("role")
    if not isinstance(role, str) or not role:
        return Decision("unresolved", rule, notes=(f"{rule.rule_id} 未配置承接角色",))
    pool = catalog.channel_owners if role == "channel_owner" else ()
    owner = min(pool, key=lambda item: item.employee_no) if pool else None
    if owner is None:
        return Decision("unresolved", rule, notes=(f"未找到角色为 {role} 的可用承接人",))
    return Decision(ASSIGNED, rule, owner=owner, candidates=(owner,))


def _referral_group(rule: Rule, facts: LeadFacts, catalog: Catalog) -> Decision:
    if facts.referrer is None:
        note = "转介绍人不存在或已失效" if facts.referrer_missing else "会员转介绍线索缺少转介绍人"
        return Decision("unresolved", rule, notes=(note,))
    referrer = facts.referrer
    if referrer.team_code is None:
        return Decision("unresolved", rule, notes=(f"转介绍人 {referrer.display_name} 未归属招商团队",))
    group = catalog.group(referrer.team_code)
    if group is None:
        return Decision("unresolved", rule, notes=("转介绍人所属团队已停用",))
    candidates = [item for item in catalog.consultants if item.group_code == group.code]
    if not candidates:
        return Decision(
            "unresolved",
            rule,
            group_code=group.code,
            group_name=group.name,
            referral_name=referrer.display_name,
            notes=(f"转介绍团队 {group.name} 无可用顾问",),
        )
    ranked = rank_candidates(candidates)
    return Decision(
        ASSIGNED,
        rule,
        group_code=group.code,
        group_name=group.name,
        owner=ranked[0],
        candidates=ranked,
        referral_name=referrer.display_name,
    )


def _direction_group(rule: Rule, facts: LeadFacts, catalog: Catalog, config: RuleConfig) -> Decision:
    direction = normalize_direction(facts.direction)
    if direction is None:
        return Decision("unresolved", rule, notes=("线索未填写产业方向",))
    code = config.direction_group_map.get(direction)
    if code is None:
        return Decision("unresolved", rule, notes=(f"方向 {direction} 未配置归属组",))
    group = catalog.group(code)
    if group is None:
        return Decision("unresolved", rule, notes=(f"归属组 {code} 不存在或已停用",))
    if group.directions and direction not in group.directions:
        return Decision(
            "unresolved",
            rule,
            group_code=group.code,
            group_name=group.name,
            notes=(f"方向 {direction} 不在 {group.name} 承接范围内",),
        )
    candidates = [item for item in catalog.consultants if item.group_code == group.code]
    if not candidates:
        return Decision(
            "unresolved",
            rule,
            group_code=group.code,
            group_name=group.name,
            notes=(f"{group.name} 无可用顾问",),
        )
    ranked = rank_candidates(candidates)
    return Decision(
        ASSIGNED,
        rule,
        group_code=group.code,
        group_name=group.name,
        owner=ranked[0],
        candidates=ranked,
    )


def _evaluate(rule: Rule, facts: LeadFacts, catalog: Catalog, config: RuleConfig) -> Decision:
    if rule.action_type == "fixed_owner":
        return _fixed_owner(rule, facts, catalog)
    if rule.action_type == "referral_group":
        return _referral_group(rule, facts, catalog)
    if rule.action_type == "direction_group":
        return _direction_group(rule, facts, catalog, config)
    return Decision(PUBLIC_POOL, rule)


def decide(facts: LeadFacts, catalog: Catalog, config: RuleConfig) -> Decision:
    """Walk the rule chain in priority order and return the first resolution."""
    notes: list[str] = []
    for rule in config.rules:
        if rule.action_type == "public_pool":
            continue
        source_types = rule.when.get("source_types")
        if isinstance(source_types, list) and source_types and facts.source not in source_types:
            continue
        decision = _evaluate(rule, facts, catalog, config)
        if decision.outcome == ASSIGNED:
            return decision
        notes.extend(decision.notes)
    fallback = next(rule for rule in config.rules if rule.action_type == "public_pool")
    supervisor = min(catalog.supervisors, key=lambda item: item.employee_no) if catalog.supervisors else None
    reason = "；".join(notes) if notes else "未命中任何可分配规则"
    return Decision(PUBLIC_POOL, fallback, notes=tuple(notes), reason=reason, supervisor=supervisor)


def template_values(rule: Rule, facts: LeadFacts, decision: Decision, supervisor_name: str = "") -> dict[str, str]:
    owner = decision.owner
    return {
        "rule_id": rule.rule_id,
        "priority": str(rule.priority),
        "source": facts.source,
        "direction": normalize_direction(facts.direction) or "未填写",
        "channel_name": facts.channel_name or "未填写",
        "referral_name": decision.referral_name or "未填写",
        "group_name": decision.group_name or "未定组",
        "owner_name": owner.display_name if owner else "无",
        "employee_no": owner.employee_no if owner else "无",
        "load": str(owner.load) if owner else "-",
        "reason": decision.reason or "未命中任何可分配规则",
        "supervisor_name": supervisor_name or "未配置主管",
    }


def render_hit_reason(rule: Rule, values: dict[str, str]) -> str:
    from app.rules import RuleConfigError

    try:
        text = rule.hit_reason_template.format(**values)
    except KeyError as exc:
        raise RuleConfigError(f"{rule.rule_id} 的模板字段无法解析: {exc}") from exc
    return f"{rule.rule_id} | {text}"
