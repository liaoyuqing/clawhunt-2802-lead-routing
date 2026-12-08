"""FastAPI surface for the lead-assignment E2E slice."""
from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app import models
from app.assignment import active_lead_count, create_lead
from app.auth import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    AuthConfigError,
    resolve_auth,
    verify_signature,
)
from app.db import Base, database_url, make_engine, make_sessionmaker
from app.rules import load_rules
from app.schemas import (
    AssignmentOut,
    ConsultantOut,
    CreateLeadResponse,
    LeadCreate,
    LeadOut,
    NotificationOut,
    PublicPoolOut,
)

DEFAULT_RULES_PATH = Path(__file__).resolve().parent.parent / "config" / "assignment_rules.json"


def _assignment_out(session: Session, record: models.AssignmentRecord) -> AssignmentOut:
    group = session.get(models.SalesGroup, record.assigned_group_id) if record.assigned_group_id else None
    owner = session.get(models.Consultant, record.assigned_owner_id) if record.assigned_owner_id else None
    return AssignmentOut(
        record_id=record.id,
        lead_id=record.lead_id,
        rule_id=record.rule_id,
        rule_priority=record.rule_priority,
        hit_reason=record.hit_reason,
        outcome=record.outcome,
        assigned_group_id=record.assigned_group_id,
        assigned_group_name=group.name if group else None,
        assigned_owner_id=record.assigned_owner_id,
        assigned_owner_name=owner.display_name if owner else None,
        assigned_owner_employee_no=owner.employee_no if owner else None,
        assigned_owner_role=owner.role if owner else None,
        candidate_snapshot=list(record.candidate_snapshot or []),
        created_at=record.created_at,
    )


def _latest_record(session: Session, lead_id: uuid.UUID) -> models.AssignmentRecord | None:
    stmt = (
        select(models.AssignmentRecord)
        .where(models.AssignmentRecord.lead_id == lead_id)
        .order_by(models.AssignmentRecord.created_at.desc())
    )
    return session.execute(stmt).scalars().first()


def create_app(
    *,
    engine: Engine | None = None,
    rules_path: str | Path | None = None,
    create_schema: bool = True,
    auth_mode: str | None = None,
    gateway_secret: str | None = None,
) -> FastAPI:
    """Build the ASGI app; tests inject their own engine.

    auth_mode/auth_secret default to CRM_AUTH_MODE / CRM_GATEWAY_SECRET. In the
    default production mode a missing gateway secret raises AuthConfigError, so
    the process refuses to start instead of accepting bare identity headers.
    """
    auth = resolve_auth(auth_mode, gateway_secret)
    resolved_engine = engine or make_engine(database_url())
    if create_schema:
        Base.metadata.create_all(resolved_engine)
    session_factory = make_sessionmaker(resolved_engine)
    config = load_rules(rules_path or DEFAULT_RULES_PATH)

    app = FastAPI(
        title="会员空间平台 · 招商线索自动分配（E2E 切片）",
        version="1.0.0",
        description="四类来源线索按规则自动分配；无法识别方向进入公海并通知主管。",
    )
    app.state.engine = resolved_engine
    app.state.session_factory = session_factory
    app.state.rules = config
    app.state.auth = auth

    def get_session():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    async def require_operator(
        request: Request,
        x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
        x_operator_id: str | None = Header(default=None, alias="X-Operator-Id"),
        x_gateway_timestamp: str | None = Header(default=None, alias=TIMESTAMP_HEADER),
        x_gateway_signature: str | None = Header(default=None, alias=SIGNATURE_HEADER),
        session: Session = Depends(get_session),
    ) -> tuple[models.Org, uuid.UUID]:
        body = await request.body()
        verify_signature(
            auth,
            method=request.method,
            path=request.url.path,
            timestamp=x_gateway_timestamp,
            signature=x_gateway_signature,
            body=body,
        )
        if not x_operator_id:
            raise HTTPException(status_code=401, detail="缺少操作人标识")
        if not x_org_id:
            raise HTTPException(status_code=401, detail="缺少组织标识")
        try:
            org_uuid = uuid.UUID(x_org_id)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="组织标识格式不合法") from exc
        try:
            operator_uuid = uuid.UUID(x_operator_id)
        except ValueError as exc:
            raise HTTPException(status_code=401, detail="操作人标识格式不合法") from exc
        org = session.get(models.Org, org_uuid)
        if org is None or org.deleted_at is not None:
            raise HTTPException(status_code=403, detail="组织不存在或已停用")
        return org, operator_uuid

    @app.get("/api/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "rules_version": config.version}

    @app.post("/api/v1/leads", response_model=CreateLeadResponse, status_code=201)
    def create_lead_endpoint(
        payload: LeadCreate,
        response: Response,
        org_and_operator: tuple[models.Org, uuid.UUID] = Depends(require_operator),
        session: Session = Depends(get_session),
        x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
    ) -> CreateLeadResponse:
        org, operator_id = org_and_operator
        site = None
        if payload.site_id is not None:
            site = session.get(models.Site, payload.site_id)
            if site is None or site.org_id != org.id or site.deleted_at is not None:
                raise HTTPException(status_code=422, detail="站点不存在或不属于当前组织")
        if site is None:
            stmt = select(models.Site).where(
                models.Site.org_id == org.id,
                models.Site.deleted_at.is_(None),
            )
            site = session.execute(stmt).scalars().first()
        if site is None:
            raise HTTPException(status_code=409, detail="当前组织未配置站点")

        creation = create_lead(
            session,
            org_id=org.id,
            site_id=site.id,
            source=payload.source,
            operator_id=operator_id,
            config=config,
            direction=payload.direction,
            channel_name=payload.channel_name,
            referral_member_id=payload.referral_member_id,
            idempotency_key=x_idempotency_key,
        )
        if creation.reused:
            response.status_code = 200
        return CreateLeadResponse(
            lead=LeadOut.model_validate(creation.lead),
            assignment=_assignment_out(session, creation.record),
            notifications=[NotificationOut.model_validate(item) for item in creation.notifications],
            reused=creation.reused,
        )

    @app.get("/api/v1/leads", response_model=list[LeadOut])
    def list_leads(
        org_and_operator: tuple[models.Org, uuid.UUID] = Depends(require_operator),
        session: Session = Depends(get_session),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[LeadOut]:
        org, _ = org_and_operator
        stmt = (
            select(models.Lead)
            .where(models.Lead.org_id == org.id, models.Lead.deleted_at.is_(None))
            .order_by(models.Lead.created_at)
            .limit(limit)
        )
        return [LeadOut.model_validate(row) for row in session.execute(stmt).scalars()]

    @app.get("/api/v1/leads/{lead_id}", response_model=LeadOut)
    def get_lead(
        lead_id: uuid.UUID,
        org_and_operator: tuple[models.Org, uuid.UUID] = Depends(require_operator),
        session: Session = Depends(get_session),
    ) -> LeadOut:
        org, _ = org_and_operator
        lead = session.get(models.Lead, lead_id)
        if lead is None or lead.org_id != org.id or lead.deleted_at is not None:
            raise HTTPException(status_code=404, detail="线索不存在")
        return LeadOut.model_validate(lead)

    @app.get("/api/v1/leads/{lead_id}/assignment-records", response_model=list[AssignmentOut])
    def lead_assignment_records(
        lead_id: uuid.UUID,
        org_and_operator: tuple[models.Org, uuid.UUID] = Depends(require_operator),
        session: Session = Depends(get_session),
    ) -> list[AssignmentOut]:
        org, _ = org_and_operator
        lead = session.get(models.Lead, lead_id)
        if lead is None or lead.org_id != org.id or lead.deleted_at is not None:
            raise HTTPException(status_code=404, detail="线索不存在")
        stmt = (
            select(models.AssignmentRecord)
            .where(models.AssignmentRecord.lead_id == lead_id)
            .order_by(models.AssignmentRecord.created_at)
        )
        return [_assignment_out(session, row) for row in session.execute(stmt).scalars()]

    @app.get("/api/v1/public-pool", response_model=list[PublicPoolOut])
    def public_pool(
        org_and_operator: tuple[models.Org, uuid.UUID] = Depends(require_operator),
        session: Session = Depends(get_session),
    ) -> list[PublicPoolOut]:
        org, _ = org_and_operator
        stmt = (
            select(models.PublicPoolEntry)
            .where(models.PublicPoolEntry.org_id == org.id)
            .order_by(models.PublicPoolEntry.created_at)
        )
        return [PublicPoolOut.model_validate(row) for row in session.execute(stmt).scalars()]

    @app.get("/api/v1/notifications", response_model=list[NotificationOut])
    def notifications(
        org_and_operator: tuple[models.Org, uuid.UUID] = Depends(require_operator),
        session: Session = Depends(get_session),
        lead_id: uuid.UUID | None = None,
        recipient_id: uuid.UUID | None = None,
    ) -> list[NotificationOut]:
        org, _ = org_and_operator
        stmt = select(models.Notification).where(models.Notification.org_id == org.id)
        if lead_id is not None:
            stmt = stmt.where(models.Notification.lead_id == lead_id)
        if recipient_id is not None:
            stmt = stmt.where(models.Notification.recipient_id == recipient_id)
        stmt = stmt.order_by(models.Notification.created_at)
        return [NotificationOut.model_validate(row) for row in session.execute(stmt).scalars()]

    @app.get("/api/v1/consultants", response_model=list[ConsultantOut])
    def consultants(
        org_and_operator: tuple[models.Org, uuid.UUID] = Depends(require_operator),
        session: Session = Depends(get_session),
    ) -> list[ConsultantOut]:
        org, _ = org_and_operator
        stmt = (
            select(models.Consultant)
            .where(models.Consultant.org_id == org.id, models.Consultant.deleted_at.is_(None))
            .order_by(models.Consultant.employee_no)
        )
        rows = list(session.execute(stmt).scalars())

        def group_of(row: models.Consultant) -> models.SalesGroup | None:
            return session.get(models.SalesGroup, row.group_id) if row.group_id else None

        return [
            ConsultantOut(
                id=row.id,
                employee_no=row.employee_no,
                display_name=row.display_name,
                role=row.role,
                group_code=group_of(row).code if group_of(row) else None,
                group_name=group_of(row).name if group_of(row) else None,
                active_lead_count=active_lead_count(session, row.id),
            )
            for row in rows
        ]

    return app


def _build_module_app() -> FastAPI:
    try:
        return create_app()
    except AuthConfigError as exc:
        raise RuntimeError(f"启动失败：{exc}") from exc


app = _build_module_app()

