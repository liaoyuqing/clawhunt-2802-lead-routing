"""Rule evaluation and the write-side lead assignment service.

Design notes:
- rules are evaluated in ascending priority until one resolves an owner;
- a rule that matches structurally but cannot resolve its target (missing
  channel owner, missing referral team, unmapped direction) records a note and
  lets the next rule try;
- when no rule resolves an owner the public-pool fallback runs, the lead keeps
  no owner and the supervisor receives exactly one notification.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    AssignmentRecord,
    Consultant,
    Lead,
    Member,
    Notification,
    PublicPoolEntry,
    SalesGroup,
    utcnow,
)
from app.rules import Rule, RuleConfig, RuleConfigError

ASSIGNED = "assigned"
PUBLIC_POOL = "public_pool"
POOL_NOTIFICATION_KIND = "public_pool_lead"


@dataclass
class Candidate:
    consultant_id: uuid.UUID
    employee_no: str
    display_name: str
    load: int
    joined_at: datetime

    def as_snapshot(self) -> dict[str, str | int]:
        return {
            "consultant_id": str(self.consultant_id),
            "employee_no": self.employee_no,
            "display_name": self.display_name,
            "load": self.load,
        }


@dataclass
class LeadContext:
    org_id: uuid.UUID
    site_id: uuid.UUID
    source: str
    direction: str | None
    channel_name: str | None
    referral_member_id: uuid.UUID | None


@dataclass
class Evaluation:
    outcome: str  # assigned | unresolved | public_pool
    rule: Rule
    note: str = ""
    group_id: uuid.UUID | None = None
    group_name: str | None = None
    owner_id: uuid.UUID | None = None
    owner_name: str | None = None
    owner_employee_no: str | None = None
    owner_role: str | None = None
    load: int | None = None
    referral_name: str | None = None
    candidates: list[Candidate] = field(default_factory=list)


@dataclass
class LeadCreation:
    lead: Lead
    record: AssignmentRecord
    notifications: list[Notification]
    reused: bool


def normalize_direction(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def active_lead_count(session: Session, owner_id: uuid.UUID) -> int:
    """在跟线索数：未关闭且未软删除的归属线索。"""
    stmt = (
        select(func.count())
        .select_from(Lead)
        .where(
            Lead.owner_id == owner_id,
            Lead.deleted_at.is_(None),
            Lead.status != "closed",
        )
    )
    return int(session.execute(stmt).scalar_one())


def list_candidates(session: Session, org_id: uuid.UUID, group_id: uuid.UUID) -> list[Candidate]:
    stmt = select(Consultant).where(
        Consultant.org_id == org_id,
        Consultant.group_id == group_id,
        Consultant.role == "consultant",
        Consultant.is_active.is_(True),
        Consultant.deleted_at.is_(None),
    )
    rows = list(session.execute(stmt).scalars())
    candidates = [
        Candidate(
            consultant_id=row.id,
            employee_no=row.employee_no,
            display_name=row.display_name,
            load=active_lead_count(session, row.id),
            joined_at=row.joined_at,
        )
        for row in rows
    ]
    candidates.sort(key=lambda item: (item.load, item.joined_at, item.employee_no))
    return candidates


def _eval_fixed_owner(session: Session, rule: Rule, ctx: LeadContext) -> Evaluation:
    role = rule.action.get("role")
    if not isinstance(role, str) or not role:
        return Evaluation("unresolved", rule, note=f"{rule.rule_id} 未配置承接角色")
    stmt = (
        select(Consultant)
        .where(
            Consultant.org_id == ctx.org_id,
            Consultant.role == role,
            Consultant.is_active.is_(True),
            Consultant.deleted_at.is_(None),
        )
        .order_by(Consultant.employee_no)
    )
    owner = session.execute(stmt).scalars().first()
    if owner is None:
        return Evaluation("unresolved", rule, note=f"未找到角色为 {role} 的可用承接人")
    load = active_lead_count(session, owner.id)
    return Evaluation(
        "assigned",
        rule,
        group_id=owner.group_id,
        group_name=None,
        owner_id=owner.id,
        owner_name=owner.display_name,
        owner_employee_no=owner.employee_no,
        owner_role=owner.role,
        load=load,
        candidates=[
            Candidate(
                consultant_id=owner.id,
                employee_no=owner.employee_no,
                display_name=owner.display_name,
                load=load,
                joined_at=owner.joined_at,
            )
        ],
    )


def _eval_referral_group(session: Session, rule: Rule, ctx: LeadContext) -> Evaluation:
    if ctx.referral_member_id is None:
        return Evaluation("unresolved", rule, note="会员转介绍线索缺少转介绍人")
    member = session.get(Member, ctx.referral_member_id)
    if member is None or member.org_id != ctx.org_id or member.deleted_at is not None:
        return Evaluation("unresolved", rule, note="转介绍人不存在或已失效")
    if member.team_group_id is None:
        return Evaluation("unresolved", rule, note=f"转介绍人 {member.display_name} 未归属招商团队")
    group = session.get(SalesGroup, member.team_group_id)
    if group is None or group.deleted_at is not None:
        return Evaluation("unresolved", rule, note="转介绍人所属团队已停用")
    candidates = list_candidates(session, ctx.org_id, group.id)
    if not candidates:
        return Evaluation(
            "unresolved",
            rule,
            note=f"转介绍团队 {group.name} 无可用顾问",
            group_id=group.id,
            group_name=group.name,
            referral_name=member.display_name,
        )
    best = candidates[0]
    return Evaluation(
        "assigned",
        rule,
        group_id=group.id,
        group_name=group.name,
        owner_id=best.consultant_id,
        owner_name=best.display_name,
        owner_employee_no=best.employee_no,
        owner_role="consultant",
        load=best.load,
        referral_name=member.display_name,
        candidates=candidates,
    )


def _eval_direction_group(session: Session, config: RuleConfig, rule: Rule, ctx: LeadContext) -> Evaluation:
    direction = normalize_direction(ctx.direction)
    if direction is None:
        return Evaluation("unresolved", rule, note="线索未填写产业方向")
    group_code = config.direction_group_map.get(direction)
    if group_code is None:
        return Evaluation("unresolved", rule, note=f"方向 {direction} 未配置归属组")
    stmt = select(SalesGroup).where(
        SalesGroup.org_id == ctx.org_id,
        SalesGroup.code == group_code,
        SalesGroup.deleted_at.is_(None),
    )
    group = session.execute(stmt).scalars().first()
    if group is None:
        return Evaluation("unresolved", rule, note=f"归属组 {group_code} 不存在或已停用")
    booked = group.directions or []
    if booked and direction not in booked:
        return Evaluation(
            "unresolved",
            rule,
            note=f"方向 {direction} 不在 {group.name} 承接范围内",
            group_id=group.id,
            group_name=group.name,
        )
    candidates = list_candidates(session, ctx.org_id, group.id)
    if not candidates:
        return Evaluation(
            "unresolved",
            rule,
            note=f"{group.name} 无可用顾问",
            group_id=group.id,
            group_name=group.name,
        )
    best = candidates[0]
    return Evaluation(
        "assigned",
        rule,
        group_id=group.id,
        group_name=group.name,
        owner_id=best.consultant_id,
        owner_name=best.display_name,
        owner_employee_no=best.employee_no,
        owner_role="consultant",
        load=best.load,
        candidates=candidates,
    )


def evaluate_rule(session: Session, config: RuleConfig, rule: Rule, ctx: LeadContext) -> Evaluation:
    """Evaluate one rule and report assigned / unresolved / no_match / public_pool."""
    source_types = rule.when.get("source_types")
    if isinstance(source_types, list) and source_types and ctx.source not in source_types:
        return Evaluation("no_match", rule)
    if rule.action_type == "fixed_owner":
        return _eval_fixed_owner(session, rule, ctx)
    if rule.action_type == "referral_group":
        return _eval_referral_group(session, rule, ctx)
    if rule.action_type == "direction_group":
        return _eval_direction_group(session, config, rule, ctx)
    return Evaluation("public_pool", rule)


def _template_values(
    rule: Rule,
    ctx: LeadContext,
    evaluation: Evaluation | None = None,
    reason: str = "",
    supervisor_name: str = "",
) -> dict[str, str]:
    return {
        "rule_id": rule.rule_id,
        "priority": str(rule.priority),
        "source": ctx.source,
        "direction": normalize_direction(ctx.direction) or "未填写",
        "channel_name": ctx.channel_name or "未填写",
        "referral_name": (evaluation.referral_name if evaluation else "") or "未填写",
        "group_name": (evaluation.group_name if evaluation else "") or "未定组",
        "owner_name": (evaluation.owner_name if evaluation else "") or "无",
        "employee_no": (evaluation.owner_employee_no if evaluation else "") or "无",
        "load": str(evaluation.load) if evaluation and evaluation.load is not None else "-",
        "reason": reason or "未命中任何可分配规则",
        "supervisor_name": supervisor_name or "未配置主管",
    }


def render_hit_reason(rule: Rule, values: dict[str, str]) -> str:
    try:
        text = rule.hit_reason_template.format(**values)
    except KeyError as exc:
        raise RuleConfigError(f"{rule.rule_id} 的模板字段无法解析: {exc}") from exc
    return f"{rule.rule_id} | {text}"


def _pick_supervisor(session: Session, org_id: uuid.UUID) -> Consultant | None:
    stmt = (
        select(Consultant)
        .where(
            Consultant.org_id == org_id,
            Consultant.role == "supervisor",
            Consultant.is_active.is_(True),
            Consultant.deleted_at.is_(None),
        )
        .order_by(Consultant.employee_no)
    )
    return session.execute(stmt).scalars().first()


def assign_lead(
    session: Session,
    lead: Lead,
    config: RuleConfig,
    *,
    requested_referral_member_id: uuid.UUID | None = None,
) -> tuple[AssignmentRecord, list[Notification]]:
    """Run the rule chain for one lead and persist the assignment record.

    The requested_referral_member_id argument carries the referrer the caller
    sent when that member does not exist. The column itself stays NULL so the
    foreign key keeps holding, while the assignment record still records why the
    referral could not be routed.
    """
    ctx = LeadContext(
        org_id=lead.org_id,
        site_id=lead.site_id,
        source=lead.source,
        direction=lead.direction,
        channel_name=lead.channel_name,
        referral_member_id=requested_referral_member_id or lead.referral_member_id,
    )

    notes: list[str] = []
    for rule in config.rules:
        if rule.action_type == "public_pool":
            continue
        evaluation = evaluate_rule(session, config, rule, ctx)
        if evaluation.outcome == "assigned":
            values = _template_values(rule, ctx, evaluation)
            record = AssignmentRecord(
                org_id=lead.org_id,
                site_id=lead.site_id,
                lead_id=lead.id,
                rule_id=rule.rule_id,
                rule_priority=rule.priority,
                hit_reason=render_hit_reason(rule, values),
                outcome=ASSIGNED,
                assigned_group_id=evaluation.group_id,
                assigned_owner_id=evaluation.owner_id,
                candidate_snapshot=[item.as_snapshot() for item in evaluation.candidates],
                created_by=lead.created_by,
            )
            lead.owner_id = evaluation.owner_id
            lead.pool_status = ASSIGNED
            lead.status = "following"
            lead.updated_at = utcnow()
            session.add(record)
            session.flush()
            return record, []
        if evaluation.note:
            notes.append(evaluation.note)

    fallback = next(rule for rule in config.rules if rule.action_type == "public_pool")
    supervisor = _pick_supervisor(session, lead.org_id)
    reason = "；".join(notes) if notes else "未命中任何可分配规则"
    values = _template_values(
        fallback,
        ctx,
        reason=reason,
        supervisor_name=supervisor.display_name if supervisor else "",
    )
    record = AssignmentRecord(
        org_id=lead.org_id,
        site_id=lead.site_id,
        lead_id=lead.id,
        rule_id=fallback.rule_id,
        rule_priority=fallback.priority,
        hit_reason=render_hit_reason(fallback, values),
        outcome=PUBLIC_POOL,
        assigned_group_id=None,
        assigned_owner_id=None,
        candidate_snapshot=[],
        created_by=lead.created_by,
    )
    lead.owner_id = None
    lead.pool_status = PUBLIC_POOL
    lead.status = "public_pool"
    lead.updated_at = utcnow()
    session.add(record)
    session.add(
        PublicPoolEntry(
            org_id=lead.org_id,
            site_id=lead.site_id,
            lead_id=lead.id,
            reason=reason,
            created_by=lead.created_by,
        )
    )
    notifications: list[Notification] = []
    if supervisor is not None:
        notifications.append(
            Notification(
                org_id=lead.org_id,
                site_id=lead.site_id,
                lead_id=lead.id,
                recipient_id=supervisor.id,
                kind=POOL_NOTIFICATION_KIND,
                title=f"公海线索待分派：{lead.source}",
                body=f"线索 {lead.id} 进入公海，原因：{reason}",
                created_by=lead.created_by,
            )
        )
        session.add(notifications[0])
    session.flush()
    return record, notifications


def create_lead(
    session: Session,
    *,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    source: str,
    operator_id: uuid.UUID,
    config: RuleConfig,
    direction: str | None = None,
    channel_name: str | None = None,
    referral_member_id: uuid.UUID | None = None,
    idempotency_key: str | None = None,
) -> LeadCreation:
    """Create a lead and (unless the idempotency key was seen) assign it."""
    if idempotency_key:
        existing = (
            session.execute(
                select(Lead).where(
                    Lead.org_id == org_id,
                    Lead.idempotency_key == idempotency_key,
                    Lead.deleted_at.is_(None),
                )
            )
            .scalars()
            .first()
        )
        if existing is not None:
            record = (
                session.execute(
                    select(AssignmentRecord)
                    .where(AssignmentRecord.lead_id == existing.id)
                    .order_by(AssignmentRecord.created_at)
                )
                .scalars()
                .first()
            )
            notifications = list(
                session.execute(select(Notification).where(Notification.lead_id == existing.id)).scalars()
            )
            return LeadCreation(lead=existing, record=record, notifications=notifications, reused=True)

    requested_referrer = referral_member_id
    stored_referrer = referral_member_id
    if referral_member_id is not None:
        member = session.get(Member, referral_member_id)
        if member is None or member.org_id != org_id or member.deleted_at is not None:
            # Keep the foreign key honest: store no dangling member id, yet the
            # assignment record still reports why the referral could not route.
            stored_referrer = None

    lead = Lead(
        org_id=org_id,
        site_id=site_id,
        source=source,
        direction=normalize_direction(direction),
        channel_name=channel_name,
        referral_member_id=stored_referrer,
        pool_status="pending",
        status="new",
        idempotency_key=idempotency_key,
        created_by=operator_id,
    )
    session.add(lead)
    session.flush()
    record, notifications = assign_lead(
        session,
        lead,
        config,
        requested_referral_member_id=requested_referrer if stored_referrer is None else None,
    )
    session.commit()
    return LeadCreation(lead=lead, record=record, notifications=notifications, reused=False)

