"""E-6: public_code com 8 caracteres hex + retry em colisão no cadastro.

Métrica da issue #12: 1.000 cadastros resultam em zero IntegrityError por
public_code.
"""

import re
import uuid

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

import app.api.v1.endpoints.auth as auth_module
from app.core.privacy import generate_public_code
from app.models.user import User
from app.models.wallet import Wallet

PUBLIC_CODE_RE = re.compile(r"^(LIC|LEI)-[0-9A-F]{8}$")


def test_generate_1000_public_codes_are_unique():
    """1.000 códigos gerados (uuids distintos): todos únicos e no formato."""
    codes = {generate_public_code(uuid.uuid4(), "BIDDER") for _ in range(1000)}
    assert len(codes) == 1000
    assert all(PUBLIC_CODE_RE.fullmatch(code) for code in codes)


@pytest.mark.asyncio
async def test_register_1000_users_no_public_code_collision(db_session: AsyncSession):
    """Métrica da issue, no nível do banco: 1.000 inserts, zero IntegrityError.

    Insere direto na sessão (hash de senha fictício — o bcrypt de 1.000
    cadastros via HTTP dominaria o tempo do teste e não é o que está em
    jogo aqui: a colisão é do public_code, não da senha).
    """
    for i in range(1000):
        user_id = uuid.uuid4()
        db_session.add(
            User(
                id=user_id,
                name=f"Licitante {i}",
                email=f"licitante-{i}@verzel.com.br",
                password_hash="x" * 60,
                role="BIDDER",
                public_code=generate_public_code(user_id, "BIDDER"),
                masked_name="LIC-XXXXXXXX (L***e)",
            )
        )
        db_session.add(
            Wallet(user_id=user_id, total_balance_cents=0, committed_balance_cents=0)
        )
        if i % 200 == 199:
            await db_session.flush()

    # Nenhum IntegrityError até aqui = a métrica: 1.000 cadastros sem
    # colisão de public_code.
    await db_session.commit()

    total = (await db_session.execute(select(func.count()).select_from(User))).scalar_one()
    distinct = (
        await db_session.execute(select(func.count(func.distinct(User.public_code))))
    ).scalar_one()
    assert total == 1000
    assert distinct == 1000


@pytest.mark.asyncio
async def test_register_retries_when_public_code_collides(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    """Colisão forçada no 1º commit: o cadastro faz retry e devolve 201."""
    first = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Primeira Licitante",
            "email": "primeira@verzel.com.br",
            "password": "StrongPassword123",
            "role": "BIDDER",
        },
    )
    assert first.status_code == 201
    colliding_code = first.json()["user"]["public_code"]

    real_generate = auth_module.generate_public_code
    calls = {"n": 0}

    def flaky_generate(user_id, role, salt=""):
        calls["n"] += 1
        if calls["n"] == 1:
            return colliding_code
        return real_generate(user_id, role, salt=salt)

    monkeypatch.setattr(auth_module, "generate_public_code", flaky_generate)

    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Segunda Licitante",
            "email": "segunda@verzel.com.br",
            "password": "StrongPassword123",
            "role": "BIDDER",
        },
    )
    assert resp.status_code == 201
    assert resp.json()["user"]["public_code"] != colliding_code
    assert calls["n"] == 2
