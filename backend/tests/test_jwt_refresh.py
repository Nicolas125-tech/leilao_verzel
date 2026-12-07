"""Testes do E-8: JWT curto + refresh token com rotação/revogação.

Métrica da issue: após a troca de senha, o token antigo é rejeitado.
"""

from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest

from app.core.config import settings
from app.core.security import create_access_token

PASSWORD = "StrongPassword123"
NEW_PASSWORD = "EvenStronger456"


async def _register(client: httpx.AsyncClient, email: str) -> dict:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Teste Refresh",
            "email": email,
            "password": PASSWORD,
            "role": "BIDDER",
        },
    )
    assert resp.status_code == 201
    return resp.json()


async def _me(client: httpx.AsyncClient, token: str) -> httpx.Response:
    return await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.mark.asyncio
async def test_access_token_expires_in_30_minutes_and_carries_jti_and_version(
    client: httpx.AsyncClient,
):
    data = await _register(client, "expiracao@verzel.com.br")
    payload = jwt.decode(
        data["access_token"], settings.JWT_SECRET_KEY, algorithms=["HS256"]
    )
    assert payload["exp"] - payload["iat"] == 30 * 60
    assert payload["jti"]
    assert payload["ver"] == 0
    assert "refresh_token" in data


@pytest.mark.asyncio
async def test_change_password_rejects_old_access_token(client: httpx.AsyncClient):
    """Métrica do E-8: após a troca de senha, o token antigo é rejeitado."""
    data = await _register(client, "troca-senha@verzel.com.br")
    old_access = data["access_token"]
    old_refresh = data["refresh_token"]

    assert (await _me(client, old_access)).status_code == 200

    change = await client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {old_access}"},
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert change.status_code == 200
    new_pair = change.json()
    assert new_pair["access_token"] != old_access
    assert new_pair["refresh_token"] != old_refresh

    # O access token antigo é rejeitado imediatamente (não espera os 30 min).
    assert (await _me(client, old_access)).status_code == 401
    # O refresh token antigo também foi revogado.
    revoked = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": old_refresh}
    )
    assert revoked.status_code == 401
    # O par novo, emitido na troca, funciona.
    assert (await _me(client, new_pair["access_token"])).status_code == 200
    # E a senha nova vale no login.
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "troca-senha@verzel.com.br", "password": NEW_PASSWORD},
    )
    assert login.status_code == 200


@pytest.mark.asyncio
async def test_change_password_wrong_current_password_keeps_old_token(
    client: httpx.AsyncClient,
):
    data = await _register(client, "senha-errada@verzel.com.br")
    old_access = data["access_token"]

    change = await client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {old_access}"},
        json={"current_password": "SenhaErrada123", "new_password": NEW_PASSWORD},
    )
    assert change.status_code == 401
    assert (await _me(client, old_access)).status_code == 200


@pytest.mark.asyncio
async def test_refresh_rotates_and_old_refresh_token_is_rejected(
    client: httpx.AsyncClient,
):
    data = await _register(client, "rotacao@verzel.com.br")
    first_refresh = data["refresh_token"]

    rotated = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": first_refresh}
    )
    assert rotated.status_code == 200
    new_pair = rotated.json()
    assert new_pair["access_token"] != data["access_token"]
    assert new_pair["refresh_token"] != first_refresh
    assert (await _me(client, new_pair["access_token"])).status_code == 200

    # O refresh token antigo não vale mais.
    reuse = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": first_refresh}
    )
    assert reuse.status_code == 401


@pytest.mark.asyncio
async def test_refresh_token_reuse_revokes_whole_family(client: httpx.AsyncClient):
    """Reuso de um refresh já rotacionado = possível roubo: a família toda
    é revogada e só um login novo recupera a sessão."""
    data = await _register(client, "reuso@verzel.com.br")

    rotated = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}
    )
    assert rotated.status_code == 200
    second_refresh = rotated.json()["refresh_token"]

    # Reapresentar o token já rotacionado dispara a revogação da família.
    reuse = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}
    )
    assert reuse.status_code == 401

    # Até o token sucessor (legítimo) foi revogado junto.
    after_reuse = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": second_refresh}
    )
    assert after_reuse.status_code == 401

    # Um login novo abre uma família nova e funciona.
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "reuso@verzel.com.br", "password": PASSWORD},
    )
    assert login.status_code == 200
    fresh = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": login.json()["refresh_token"]},
    )
    assert fresh.status_code == 200


@pytest.mark.asyncio
async def test_logout_revokes_refresh_token(client: httpx.AsyncClient):
    data = await _register(client, "logout@verzel.com.br")

    logout = await client.post(
        "/api/v1/auth/logout", json={"refresh_token": data["refresh_token"]}
    )
    assert logout.status_code == 200

    refresh = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}
    )
    assert refresh.status_code == 401

    # O logout é idempotente: revogar de novo também responde 200.
    again = await client.post(
        "/api/v1/auth/logout", json={"refresh_token": data["refresh_token"]}
    )
    assert again.status_code == 200

    # Limitação conhecida: o logout revoga o refresh, mas o access token
    # segue válido até expirar (no máximo 30 minutos). A revogação
    # imediata do access só acontece na troca de senha (token_version).
    assert (await _me(client, data["access_token"])).status_code == 200


@pytest.mark.asyncio
async def test_refresh_with_unknown_token_returns_401(client: httpx.AsyncClient):
    resp = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": "token-que-nao-existe"}
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_expired_access_token_is_rejected(client: httpx.AsyncClient):
    data = await _register(client, "expirado@verzel.com.br")
    expired = create_access_token(
        user_id=data["user"]["id"],
        role="BIDDER",
        expires_delta=timedelta(seconds=-1),
    )
    assert (await _me(client, expired)).status_code == 401


@pytest.mark.asyncio
async def test_legacy_token_without_version_claim_survives_until_password_change(
    client: httpx.AsyncClient,
):
    """Compatibilidade: tokens emitidos antes do E-8 não trazem `ver` e
    continuam válidos (tratados como versão 0) — até a troca de senha, que
    os rejeita como qualquer outro token antigo."""
    data = await _register(client, "legado@verzel.com.br")
    now = datetime.now(UTC)
    legacy = jwt.encode(
        {
            "sub": data["user"]["id"],
            "role": "BIDDER",
            "exp": now + timedelta(minutes=30),
            "iat": now,
        },
        settings.JWT_SECRET_KEY,
        algorithm="HS256",
    )
    assert (await _me(client, legacy)).status_code == 200

    change = await client.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {data['access_token']}"},
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert change.status_code == 200
    assert (await _me(client, legacy)).status_code == 401
