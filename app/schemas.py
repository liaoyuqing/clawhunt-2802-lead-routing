"""Pydantic request/response schemas for the lead API."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

LeadSource = Literal["official_site", "event", "member_referral", "channel", "other"]


class LeadCreate(BaseModel):
    source: LeadSource
    direction: str | None = Field(default=None, max_length=64)
    channel_name: str | None = Field(default=None, max_length=128)
    referral_member_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None


class LeadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    source: str
    direction: str | None
    channel_name: str | None
    referral_member_id: uuid.UUID | None
    owner_id: uuid.UUID | None
    pool_status: str
    status: str
    created_at: datetime
    updated_at: datetime


class AssignmentOut(BaseModel):
    record_id: uuid.UUID
    lead_id: uuid.UUID
    rule_id: str
    rule_priority: int
    hit_reason: str
    outcome: str
    assigned_group_id: uuid.UUID | None
    assigned_group_name: str | None
    assigned_owner_id: uuid.UUID | None
    assigned_owner_name: str | None
    assigned_owner_employee_no: str | None
    assigned_owner_role: str | None
    candidate_snapshot: list[dict] = Field(default_factory=list)
    created_at: datetime


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lead_id: uuid.UUID | None
    recipient_id: uuid.UUID
    kind: str
    title: str
    body: str
    created_at: datetime


class PublicPoolOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lead_id: uuid.UUID
    reason: str
    created_at: datetime


class CreateLeadResponse(BaseModel):
    lead: LeadOut
    assignment: AssignmentOut
    notifications: list[NotificationOut] = Field(default_factory=list)
    reused: bool = False


class ConsultantOut(BaseModel):
    id: uuid.UUID
    employee_no: str
    display_name: str
    role: str
    group_code: str | None
    group_name: str | None
    active_lead_count: int

