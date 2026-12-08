"""Deterministic, purely fictional fixture data for the E2E slice."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import Consultant, Lead, Member, Org, SalesGroup, Site

GROUPS: dict[str, tuple[str, list[str]]] = {
    "A": ("招商 A 组", ["人工智能", "企业服务"]),
    "B": ("招商 B 组", ["智能制造", "新消费"]),
}

CONSULTANTS: list[dict[str, str | None]] = [
    {"employee_no": "A-001", "display_name": "顾晨曦", "group": "A", "role": "consultant", "joined": "2025-01-06"},
    {"employee_no": "A-002", "display_name": "邵闻", "group": "A", "role": "consultant", "joined": "2025-02-17"},
    {"employee_no": "B-001", "display_name": "林知遥", "group": "B", "role": "consultant", "joined": "2025-01-13"},
    {"employee_no": "B-002", "display_name": "贺兰川", "group": "B", "role": "consultant", "joined": "2025-03-03"},
    {"employee_no": "C-001", "display_name": "岑野", "group": None, "role": "channel_owner", "joined": "2024-11-04"},
    {"employee_no": "S-001", "display_name": "罗敏", "group": None, "role": "supervisor", "joined": "2024-08-19"},
]

DEFAULT_LOADS: dict[str, int] = {"A-001": 3, "A-002": 5, "B-001": 2, "B-002": 4}


@dataclass(frozen=True)
class SeedContext:
    """Ids handed to the tests so they never hard-code UUID strings."""

    org_id: uuid.UUID
    site_id: uuid.UUID
    group_ids: dict[str, uuid.UUID]
    consultant_ids: dict[str, uuid.UUID]
    supervisor_id: uuid.UUID | None
    channel_owner_id: uuid.UUID | None
    referrer_id: uuid.UUID

    def headers(self) -> dict[str, str]:
        operator = self.supervisor_id or self.channel_owner_id or self.org_id
        return {"X-Org-Id": str(self.org_id), "X-Operator-Id": str(operator)}


def _joined(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


def seed_demo(
    session: Session,
    *,
    loads: dict[str, int] | None = None,
    with_channel_owner: bool = True,
    with_supervisor: bool = True,
    extra_closed: int = 0,
    org_code: str = "demo-org",
    org_name: str = "示例会员空间平台",
    site_name: str = "示例园区站点",
) -> SeedContext:
    """Create one fictional org with two sales groups and 前置 在跟线索。"""
    resolved_loads = dict(DEFAULT_LOADS if loads is None else loads)
    org = Org(code=org_code, name=org_name)
    session.add(org)
    session.flush()
    site = Site(org_id=org.id, name=site_name)
    session.add(site)
    session.flush()

    group_ids: dict[str, uuid.UUID] = {}
    for code, (name, directions) in GROUPS.items():
        group = SalesGroup(
            org_id=org.id,
            site_id=site.id,
            code=code,
            name=name,
            directions=list(directions),
        )
        session.add(group)
        session.flush()
        group_ids[code] = group.id

    consultant_ids: dict[str, uuid.UUID] = {}
    for spec in CONSULTANTS:
        if spec["role"] == "channel_owner" and not with_channel_owner:
            continue
        if spec["role"] == "supervisor" and not with_supervisor:
            continue
        group_code = spec["group"]
        consultant = Consultant(
            org_id=org.id,
            site_id=site.id,
            group_id=group_ids.get(str(group_code)) if group_code else None,
            employee_no=str(spec["employee_no"]),
            display_name=str(spec["display_name"]),
            role=str(spec["role"]),
            joined_at=_joined(str(spec["joined"])),
            is_active=True,
        )
        session.add(consultant)
        session.flush()
        consultant_ids[str(spec["employee_no"])] = consultant.id

    referrer = Member(
        org_id=org.id,
        site_id=site.id,
        display_name="郑一舟",
        company_name="示例智能装备有限公司",
        team_group_id=group_ids["B"],
    )
    session.add(referrer)
    session.flush()

    for employee_no, load in resolved_loads.items():
        owner_id = consultant_ids.get(employee_no)
        if owner_id is None:
            continue
        group_code = "A" if employee_no.startswith("A-") else "B"
        direction = GROUPS[group_code][1][0]
        for index in range(load):
            session.add(
                Lead(
                    org_id=org.id,
                    site_id=site.id,
                    source="official_site",
                    direction=direction,
                    owner_id=owner_id,
                    pool_status="assigned",
                    status="following",
                )
            )
    for index in range(extra_closed):
        owner_id = consultant_ids.get("A-001")
        if owner_id is None:
            continue
        session.add(
            Lead(
                org_id=org.id,
                site_id=site.id,
                source="event",
                direction="人工智能",
                owner_id=owner_id,
                pool_status="assigned",
                status="closed",
            )
        )
    session.flush()

    session.refresh(referrer)

    return SeedContext(
        org_id=org.id,
        site_id=site.id,
        group_ids=group_ids,
        consultant_ids=consultant_ids,
        supervisor_id=consultant_ids.get("S-001"),
        channel_owner_id=consultant_ids.get("C-001"),
        referrer_id=referrer.id,
    )

