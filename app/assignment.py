"""Write-side service: load the catalog, call the pure router, persist the result.

The decision logic itself lives in app/routing.py and is exercised offline by
tests/test_rules_offline.py. This module only reads rows, calls decide() and
writes the assignment record, the public-pool entry and the supervisor
notification.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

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
from app.routing import (
    ASSIGNED,
    PUBLIC_POOL,
    Catalog,
    Decision,
    Group,
    LeadFacts,
    Person,
    Referrer,
    decide,
    normalize_direction,
    render_hit_reason,
    template_values,
)
from app.rules import RuleConfig

POOL_NOTIFICATION_KIND = "public_pool_lead"


@dataclass
class LeadCreation:
    lead: Lead
    record: AssignmentRecord
    notifications: list[Notification]
    reused: bool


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


def _load_by_owner(session: Session, org_id: uuid.UUID) -> dict[uuid.UUID, int]:
    stmt = (
        select(Lead.owner_id, func.count())
        .where(
            Lead.org_id == org_id,
            Lead.owner_id.is_not(None),
            Lead.deleted_at.is_(None),
            Lead.status != "closed",
        )
        .group_by(Lead.owner_id)
    )
    return {owner_id: int(count) for owner_id, count in session.execute(stmt)}


def _person(row: Consultant, loads: dict[uuid.UUID, int], code_of_group: dict[uuid.UUID, str]) -> Person:
    return Person(
        employee_no=row.employee_no,
        display_name=row.display_name,
        role=row.role,
        load=loads.get(row.id, 0),
        joined_at=row.joined_at,
        group_code=code_of_group.get(row.group_id) if row.group_id else None,
    )


def build_catalog(session: Session, org_id: uuid.UUID) -> Catalog:
    """Read one consistent snapshot of groups, consultants and supervisors."""
    groups = list(
        session.execute(
            select(SalesGroup)
            .where(SalesGroup.org_id == org_id, SalesGroup.deleted_at.is_(None))
            .order_by(SalesGroup.code)
        ).scalars()
    )
    code_of_group = {row.id: row.code for row in groups}
    loads = _load_by_owner(session, org_id)

    def active(role: str) -> list[Person]:
        rows = session.execute(
            select(Consultant)
            .where(
                Consultant.org_id == org_id,
                Consultant.role == role,
                Consultant.is_active.is_(True),
                Consultant.deleted_at.is_(None),
            )
            .order_by(Consultant.employee_no)
        ).scalars()
        return [_person(row, loads, code_of_group) for row in rows]

    return Catalog(
        groups=tuple(
            Group(code=row.code, name=row.name, directions=tuple(row.directions or ()))
            for row in groups
        ),
        consultants=tuple(active("consultant")),
        channel_owners=tuple(active("channel_owner")),
        supervisors=tuple(active("supervisor")),
    )


def _lead_facts(
    session: Session,
    lead: Lead,
    requested_referral_member_id: uuid.UUID | None,
) -> LeadFacts:
    member_id = requested_referral_member_id or lead.referral_member_id
    referrer: Referrer | None = None
    referrer_missing = False
    if member_id is not None:
        member = session.get(Member, member_id)
        if member is None or member.org_id != lead.org_id or member.deleted_at is not None:
            referrer_missing = True
        else:
            group = session.get(SalesGroup, member.team_group_id) if member.team_group_id else None
            team_code = group.code if group is not None and group.deleted_at is None else None
            referrer = Referrer(display_name=member.display_name, team_code=team_code)
            if member.team_group_id is None:
                referrer = Referrer(display_name=member.display_name, team_code=None)
    return LeadFacts(
        source=lead.source,
        direction=lead.direction,
        channel_name=lead.channel_name,
        referrer=referrer,
        referrer_missing=referrer_missing,
    )


def _lookup_ids(session: Session, org_id: uuid.UUID) -> tuple[dict[str, uuid.UUID], dict[str, uuid.UUID]]:
    group_ids = {
        row.code: row.id
        for row in session.execute(select(SalesGroup).where(SalesGroup.org_id == org_id)).scalars()
    }
    consultant_ids = {
        row.employee_no: row.id
        for row in session.execute(select(Consultant).where(Consultant.org_id == org_id)).scalars()
    }
    return group_ids, consultant_ids


def _persist(
    session: Session,
    lead: Lead,
    decision: Decision,
    facts: LeadFacts,
) -> tuple[AssignmentRecord, list[Notification]]:
    group_ids, consultant_ids = _lookup_ids(session, lead.org_id)
    supervisor_name = decision.supervisor.display_name if decision.supervisor else ""
    values = template_values(decision.rule, facts, decision, supervisor_name=supervisor_name)
    record = AssignmentRecord(
        org_id=lead.org_id,
        site_id=lead.site_id,
        lead_id=lead.id,
        rule_id=decision.rule.rule_id,
        rule_priority=decision.rule.priority,
        hit_reason=render_hit_reason(decision.rule, values),
        outcome=decision.outcome,
        assigned_group_id=group_ids.get(decision.group_code) if decision.group_code else None,
        assigned_owner_id=consultant_ids.get(decision.owner.employee_no) if decision.owner else None,
        candidate_snapshot=[
            {
                "consultant_id": str(consultant_ids[item.employee_no]),
                "employee_no": item.employee_no,
                "display_name": item.display_name,
                "load": item.load,
            }
            for item in decision.candidates
        ],
        created_by=lead.created_by,
    )
    session.add(record)

    if decision.outcome == ASSIGNED:
        lead.owner_id = consultant_ids[decision.owner.employee_no]
        lead.pool_status = ASSIGNED
        lead.status = "following"
        lead.updated_at = utcnow()
        session.flush()
        return record, []

    reason = decision.reason or "未命中任何可分配规则"
    lead.owner_id = None
    lead.pool_status = PUBLIC_POOL
    lead.status = "public_pool"
    lead.updated_at = utcnow()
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
    supervisor = decision.supervisor
    if supervisor is not None:
        notification = Notification(
            org_id=lead.org_id,
            site_id=lead.site_id,
            lead_id=lead.id,
            recipient_id=consultant_ids[supervisor.employee_no],
            kind=POOL_NOTIFICATION_KIND,
            title=f"公海线索待分派：{lead.source}",
            body=f"线索 {lead.id} 进入公海，原因：{reason}",
            created_by=lead.created_by,
        )
        notifications.append(notification)
        session.add(notification)
    session.flush()
    return record, notifications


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
    catalog = build_catalog(session, lead.org_id)
    facts = _lead_facts(session, lead, requested_referral_member_id)
    decision = decide(facts, catalog, config)
    return _persist(session, lead, decision, facts)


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
