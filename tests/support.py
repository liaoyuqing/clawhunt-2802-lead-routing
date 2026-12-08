"""Small helpers shared by the acceptance tests."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.seed import SeedContext


def post_lead(client: TestClient, ctx: SeedContext, *, status: int = 201, key: str | None = None, **payload):
    headers = ctx.headers()
    if key is not None:
        headers = {**headers, "X-Idempotency-Key": key}
    response = client.post("/api/v1/leads", json=payload, headers=headers)
    assert response.status_code == status, response.text
    return response.json()


def consultants_by_no(client: TestClient, ctx: SeedContext) -> dict[str, dict]:
    response = client.get("/api/v1/consultants", headers=ctx.headers())
    assert response.status_code == 200, response.text
    return {row["employee_no"]: row for row in response.json()}


def records_for(client: TestClient, ctx: SeedContext, lead_id: str) -> list[dict]:
    response = client.get(f"/api/v1/leads/{lead_id}/assignment-records", headers=ctx.headers())
    assert response.status_code == 200, response.text
    return response.json()


def notifications_for(client: TestClient, ctx: SeedContext, lead_id: str) -> list[dict]:
    response = client.get(f"/api/v1/notifications?lead_id={lead_id}", headers=ctx.headers())
    assert response.status_code == 200, response.text
    return response.json()


def patch_lead_owner(db, lead_id: str, owner_id: str | None) -> None:
    from app.models import Lead

    lead = db.get(Lead, lead_id)
    assert lead is not None
    lead.owner_id = owner_id
    db.commit()

