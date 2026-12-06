"""Idempotência de POSTs de lance e depósito (F-6).

Critério da issue #32: simular queda de rede no POST do lance — exatamente
1 lance registrado. Como o cliente HTTP não tem como "simular queda" aqui,
o teste envia a mesma requisição duas vezes com a mesma Idempotency-Key e
prova que a segunda devolve a resposta original sem executar de novo.
"""

from datetime import datetime, timedelta, timezone
import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tests.conftest import create_auctioneer


async def _create_user_and_deposit(
    client: httpx.AsyncClient,
    name: str,
    email: str,
    deposit_cents: int = 0,
) -> dict:
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "name": name,
            "email": email,
            "password": "StrongPassword123",
            "role": "BIDDER",
        },
    )
    assert reg.status_code == 201
    data = reg.json()
    if deposit_cents > 0:
        dep = await client.post(
            "/api/v1/wallet/deposit",
            headers={"Authorization": f"Bearer {data['access_token']}"},
            json={"amount_cents": deposit_cents},
        )
        assert dep.status_code == 200
    return data


async def _create_lot(
    client: httpx.AsyncClient,
    auctioneer_token: str,
    starting_bid_cents: int = 100000,
    min_increment_cents: int = 10000,
) -> dict:
    now = datetime.now(timezone.utc)
    resp = await client.post(
        "/api/v1/lots",
        headers={"Authorization": f"Bearer {auctioneer_token}"},
        json={
            "external_artwork_id": "27992",
            "title": "A Sunday on La Grande Jatte",
            "artist": "Georges Seurat",
            "date_display": "1884/86",
            "medium_display": "Oil on canvas",
            "image_url": "https://www.artic.edu/iiif/2/1adf2696-8489-499b-cad2-821d7fde4b33/full/843,/0/default.jpg",
            "attributes_json": {"origin": "France"},
            "starting_bid_cents": starting_bid_cents,
            "min_increment_cents": min_increment_cents,
            "start_time": (now - timedelta(seconds=600)).isoformat(),
            "end_time": (now + timedelta(seconds=3600)).isoformat(),
        },
    )
    assert resp.status_code == 201
    return resp.json()


async def _wallet(client: httpx.AsyncClient, token: str) -> dict:
    resp = await client.get(
        "/api/v1/wallet",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200
    return resp.json()


@pytest.mark.asyncio
async def test_bid_with_same_idempotency_key_registers_only_one_bid(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    auctioneer = await create_auctioneer(db_session, "Curador", "curador@verzel.com.br")
    bidder = await _create_user_and_deposit(
        client, "Nicolas Brito", "nicolas@verzel.com.br", 300000
    )
    lot = await _create_lot(client, auctioneer["access_token"])
    lot_id = lot["id"]
    key = str(uuid.uuid4())
    headers = {
        "Authorization": f"Bearer {bidder['access_token']}",
        "Idempotency-Key": key,
    }

    first = await client.post(
        f"/api/v1/lots/{lot_id}/bids",
        headers=headers,
        json={"amount_cents": 100000},
    )
    assert first.status_code == 201
    first_bid = first.json()

    # O retry com a mesma chave devolve a resposta original, sem novo lance.
    second = await client.post(
        f"/api/v1/lots/{lot_id}/bids",
        headers=headers,
        json={"amount_cents": 100000},
    )
    assert second.status_code == 201
    assert second.json() == first_bid

    lot_detail = (await client.get(f"/api/v1/lots/{lot_id}")).json()
    assert lot_detail["bid_count"] == 1
    assert lot_detail["current_bid_cents"] == 100000

    wallet = await _wallet(client, bidder["access_token"])
    assert wallet["committed_balance_cents"] == 100000
    assert wallet["available_balance_cents"] == 200000


@pytest.mark.asyncio
async def test_bid_with_same_key_but_different_amount_is_rejected(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    auctioneer = await create_auctioneer(db_session, "Curador", "curador@verzel.com.br")
    bidder = await _create_user_and_deposit(
        client, "Nicolas Brito", "nicolas@verzel.com.br", 300000
    )
    lot = await _create_lot(client, auctioneer["access_token"])
    lot_id = lot["id"]
    key = str(uuid.uuid4())

    first = await client.post(
        f"/api/v1/lots/{lot_id}/bids",
        headers={
            "Authorization": f"Bearer {bidder['access_token']}",
            "Idempotency-Key": key,
        },
        json={"amount_cents": 100000},
    )
    assert first.status_code == 201

    reused = await client.post(
        f"/api/v1/lots/{lot_id}/bids",
        headers={
            "Authorization": f"Bearer {bidder['access_token']}",
            "Idempotency-Key": key,
        },
        json={"amount_cents": 120000},
    )
    assert reused.status_code == 409

    lot_detail = (await client.get(f"/api/v1/lots/{lot_id}")).json()
    assert lot_detail["bid_count"] == 1


@pytest.mark.asyncio
async def test_bid_without_idempotency_key_behaves_as_before(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    auctioneer = await create_auctioneer(db_session, "Curador", "curador@verzel.com.br")
    bidder = await _create_user_and_deposit(
        client, "Nicolas Brito", "nicolas@verzel.com.br", 300000
    )
    lot = await _create_lot(client, auctioneer["access_token"])
    lot_id = lot["id"]

    first = await client.post(
        f"/api/v1/lots/{lot_id}/bids",
        headers={"Authorization": f"Bearer {bidder['access_token']}"},
        json={"amount_cents": 100000},
    )
    assert first.status_code == 201

    # Sem chave, o comportamento antigo permanece: o segundo lance do mesmo
    # líder é rejeitado pela regra de negócio, não duplicado.
    second = await client.post(
        f"/api/v1/lots/{lot_id}/bids",
        headers={"Authorization": f"Bearer {bidder['access_token']}"},
        json={"amount_cents": 100000},
    )
    assert second.status_code == 400

    lot_detail = (await client.get(f"/api/v1/lots/{lot_id}")).json()
    assert lot_detail["bid_count"] == 1


@pytest.mark.asyncio
async def test_deposit_with_same_idempotency_key_credits_only_once(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    bidder = await _create_user_and_deposit(
        client, "Nicolas Brito", "nicolas@verzel.com.br"
    )
    key = str(uuid.uuid4())
    headers = {
        "Authorization": f"Bearer {bidder['access_token']}",
        "Idempotency-Key": key,
    }

    first = await client.post(
        "/api/v1/wallet/deposit",
        headers=headers,
        json={"amount_cents": 50000},
    )
    assert first.status_code == 200
    assert first.json()["total_balance_cents"] == 50000

    second = await client.post(
        "/api/v1/wallet/deposit",
        headers=headers,
        json={"amount_cents": 50000},
    )
    assert second.status_code == 200
    assert second.json() == first.json()

    wallet = await _wallet(client, bidder["access_token"])
    assert wallet["total_balance_cents"] == 50000

    txs = (
        await client.get(
            "/api/v1/wallet/transactions",
            headers={"Authorization": f"Bearer {bidder['access_token']}"},
        )
    ).json()
    deposits = [tx for tx in txs if tx["type"] == "DEPOSIT"]
    assert len(deposits) == 1
    assert deposits[0]["amount_cents"] == 50000


@pytest.mark.asyncio
async def test_deposit_with_same_key_but_different_amount_is_rejected(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    bidder = await _create_user_and_deposit(
        client, "Nicolas Brito", "nicolas@verzel.com.br"
    )
    key = str(uuid.uuid4())

    first = await client.post(
        "/api/v1/wallet/deposit",
        headers={
            "Authorization": f"Bearer {bidder['access_token']}",
            "Idempotency-Key": key,
        },
        json={"amount_cents": 50000},
    )
    assert first.status_code == 200

    reused = await client.post(
        "/api/v1/wallet/deposit",
        headers={
            "Authorization": f"Bearer {bidder['access_token']}",
            "Idempotency-Key": key,
        },
        json={"amount_cents": 70000},
    )
    assert reused.status_code == 409

    wallet = await _wallet(client, bidder["access_token"])
    assert wallet["total_balance_cents"] == 50000
