"""E-5: criação concorrente de lotes não pode gerar 500 nem números repetidos.

A métrica da issue #10 é exercitada via HTTP (mesmo padrão do teste de
concorrência de lances): 10 POSTs simultâneos em /api/v1/lots precisam
devolver 10 lotes com números distintos e zero 5xx. No PostgreSQL (CI) o
número vem de nextval('lot_number_seq'); no SQLite local, do fallback
MAX + 1 com retry em IntegrityError.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.user import User
from app.schemas.lot import LotCreateRequest
from app.services.lots import create_lot, get_next_lot_number
from tests.conftest import create_auctioneer


def _lot_payload(title: str) -> dict:
    now = datetime.now(UTC)
    return {
        "external_artwork_id": "27992",
        "title": title,
        "artist": "Georges Seurat",
        "date_display": "1884/86",
        "medium_display": "Oil on canvas",
        "image_url": "https://example.com/grande-jatte.jpg",
        "attributes_json": {"origin": "France"},
        "starting_bid_cents": 150000,
        "min_increment_cents": 10000,
        "start_time": (now - timedelta(minutes=10)).isoformat(),
        "end_time": (now + timedelta(hours=1)).isoformat(),
    }


@pytest.mark.asyncio
async def test_ten_simultaneous_lot_creations_get_distinct_numbers_and_no_500(
    client: httpx.AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
):
    """Métrica do E-5: 10 criações simultâneas -> 10 lotes, números distintos, zero 500."""
    async with session_factory() as s:
        auctioneer = await create_auctioneer(
            s, "Curadora E5", "curadora_e5@verzel.com.br"
        )
    headers = {"Authorization": f"Bearer {auctioneer['access_token']}"}

    async def _create(i: int) -> httpx.Response:
        return await client.post(
            "/api/v1/lots",
            headers=headers,
            json=_lot_payload(f"Lote concorrente {i + 1}"),
        )

    results = await asyncio.gather(
        *[_create(i) for i in range(10)], return_exceptions=True
    )

    exceptions = [r for r in results if isinstance(r, BaseException)]
    assert not exceptions, f"Exceções durante criação concorrente: {exceptions}"

    responses: list[httpx.Response] = [
        r for r in results if isinstance(r, httpx.Response)
    ]
    assert len(responses) == 10

    server_errors = [r for r in responses if r.status_code >= 500]
    assert not server_errors, (
        "Erros internos (HTTP 5xx) na criação concorrente de lotes: "
        f"{[r.text for r in server_errors]}"
    )

    created = [r for r in responses if r.status_code == 201]
    assert len(created) == 10, (
        "Esperava 10 lotes criados, obteve "
        f"{len(created)}: {[r.status_code for r in responses]}"
    )

    numbers = [r.json()["lot_number"] for r in created]
    assert len(set(numbers)) == 10, f"Números de lote repetidos: {numbers}"
    assert min(numbers) >= 101, f"Primeiro número de lote abaixo de 101: {numbers}"


@pytest.mark.asyncio
async def test_get_next_lot_number_advances_after_each_created_lot(
    db_session: AsyncSession,
):
    """O número devolvido avança a cada lote criado (sequence no PG, MAX + 1 no SQLite)."""
    auctioneer_payload = await create_auctioneer(
        db_session, "Curadora E5 Seq", "curadora_e5_seq@verzel.com.br"
    )
    auctioneer = (
        await db_session.execute(
            select(User).where(User.id == UUID(auctioneer_payload["user"]["id"]))
        )
    ).scalar_one()

    first = await get_next_lot_number(db_session)
    assert first >= 101

    lot = await create_lot(
        db_session,
        auctioneer,
        LotCreateRequest(**_lot_payload("Primeiro lote E-5")),
    )
    assert lot.lot_number >= 101
    assert await get_next_lot_number(db_session) == lot.lot_number + 1
