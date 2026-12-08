"""安全矩阵：生产模式必须验签，缺密钥不启动，dev 才允许裸头。

六条负向：缺 secret 启动失败、模式非法启动失败、缺签名、签名错误、
时间戳过期、请求体被篡改；一条正向：签名正确（含请求体签名）可以通过。
"""
from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.auth import sign_request
from app.main import create_app

SECRET = "unit-test-gateway-secret"
WRONG_SECRET = "unit-test-gateway-secret-wrong"
PATH = "/api/v1/consultants"


def signed_headers(
    path: str,
    body: bytes = b"",
    *,
    timestamp: int | None = None,
    signing_key: str = SECRET,
    method: str = "GET",
) -> dict[str, str]:
    issued_at = str(int(time.time()) if timestamp is None else timestamp)
    return {
        "X-Gateway-Timestamp": issued_at,
        "X-Gateway-Signature": sign_request(signing_key, method, path, issued_at, body),
    }


@pytest.fixture()
def production_client(engine, seed):
    context = seed()
    app = create_app(
        engine=engine,
        auth_mode="production",
        gateway_secret=SECRET,
        create_schema=False,
    )
    with TestClient(app) as client:
        yield client, context


def _identity(ctx) -> dict[str, str]:
    return {"X-Org-Id": str(ctx.org_id), "X-Operator-Id": str(ctx.consultant_ids["A-001"])}


def test_production_without_secret_refuses_to_start(monkeypatch, engine):
    monkeypatch.delenv("CRM_GATEWAY_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        create_app(engine=engine, auth_mode="production", gateway_secret=None, create_schema=False)


def test_unknown_auth_mode_refuses_to_start(monkeypatch, engine):
    monkeypatch.setenv("CRM_AUTH_MODE", "staging")
    with pytest.raises(RuntimeError):
        create_app(engine=engine, create_schema=False)


def test_missing_signature_is_rejected(production_client):
    client, ctx = production_client
    response = client.get(PATH, headers=_identity(ctx))
    assert response.status_code == 401
    assert "签名" in response.json()["detail"]


def test_wrong_signature_is_rejected(production_client):
    client, ctx = production_client
    headers = {**_identity(ctx), **signed_headers(PATH, signing_key=WRONG_SECRET)}
    response = client.get(PATH, headers=headers)
    assert response.status_code == 401
    assert "校验失败" in response.json()["detail"]


def test_expired_timestamp_is_rejected(production_client):
    client, ctx = production_client
    headers = {**_identity(ctx), **signed_headers(PATH, timestamp=int(time.time()) - 400)}
    response = client.get(PATH, headers=headers)
    assert response.status_code == 401
    assert "过期" in response.json()["detail"]


def test_tampered_body_is_rejected(production_client):
    client, ctx = production_client
    signed_body = json.dumps({"source": "official_site", "direction": "人工智能"}).encode("utf-8")
    headers = {
        **_identity(ctx),
        **signed_headers("/api/v1/leads", body=signed_body, method="POST"),
        "Content-Type": "application/json",
    }
    tampered = json.dumps({"source": "official_site", "direction": "企业服务"}).encode("utf-8")
    response = client.post("/api/v1/leads", content=tampered, headers=headers)
    assert response.status_code == 401
    assert "校验失败" in response.json()["detail"]


def test_correctly_signed_request_passes(production_client):
    client, ctx = production_client
    response = client.get(PATH, headers={**_identity(ctx), **signed_headers(PATH)})
    assert response.status_code == 200
    assert len(response.json()) == 6

    body = json.dumps({"source": "official_site", "direction": "人工智能"}).encode("utf-8")
    headers = {
        **_identity(ctx),
        **signed_headers("/api/v1/leads", body=body, method="POST"),
        "Content-Type": "application/json",
    }
    created = client.post("/api/v1/leads", content=body, headers=headers)
    assert created.status_code == 201
    assert created.json()["assignment"]["assigned_owner_employee_no"] == "A-001"


def test_dev_mode_accepts_bare_identity_headers(engine, seed):
    context = seed()
    app = create_app(engine=engine, auth_mode="dev", create_schema=False)
    with TestClient(app) as client:
        response = client.get(PATH, headers={**_identity(context)})
    assert response.status_code == 200


def test_signature_is_bound_to_the_exact_timestamp():
    body = b""
    first = sign_request(SECRET, "GET", PATH, "1765000000", body)
    second = sign_request(SECRET, "GET", PATH, "1765000001", body)
    assert first != second
