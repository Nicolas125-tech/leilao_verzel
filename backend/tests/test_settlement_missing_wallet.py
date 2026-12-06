"""E-3: liquidação e cancelamento falham (com rollback) quando uma carteira
envolvida não existe — nunca há movimento de dinheiro silencioso.

Antes da correção, ``settle_lot`` fazia ``if winner_wallet:`` / ``if
auctioneer_wallet:`` e criava o certificado mesmo assim, e ``cancel_lot``
fazia ``if leader_wallet:`` e cancelava sem estornar. Estes testes cobrem
carteira ausente nos dois caminhos.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.lot import Lot, WinningCertificate
from app.models.wallet import Wallet, WalletTransaction
from app.services.audit import build_lot_seal
from app.services.settlement import MissingWalletError, settle_expired_lots, settle_lot
from tests.conftest import create_auctioneer


async def _register_and_fund(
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


async def _create_live_lot(
    client: httpx.AsyncClient,
    auctioneer_token: str,
    title: str = "Water Lilies",
) -> dict:
    now = datetime.now(timezone.utc)
    resp = await client.post(
        "/api/v1/lots",
        headers={"Authorization": f"Bearer {auctioneer_token}"},
        json={
            "external_artwork_id": "16568",
            "title": title,
            "artist": "Claude Monet",
            "date_display": "1906",
            "medium_display": "Oil on canvas",
            "image_url": "https://www.artic.edu/iiif/2/3c27b499-af56-f0d5-9aa1-52191118fdba/full/843,/0/default.jpg",
            "attributes_json": {"origin": "France"},
            "starting_bid_cents": 100000,
            "min_increment_cents": 10000,
            "start_time": (now - timedelta(minutes=15)).isoformat(),
            "end_time": (now + timedelta(minutes=30)).isoformat(),
        },
    )
    assert resp.status_code == 201
    return resp.json()


async def _place_bid(
    client: httpx.AsyncClient, lot_id: str, token: str, amount_cents: int
) -> None:
    bid_resp = await client.post(
        f"/api/v1/lots/{lot_id}/bids",
        headers={"Authorization": f"Bearer {token}"},
        json={"amount_cents": amount_cents},
    )
    assert bid_resp.status_code == 201


async def _expire_lot_in_db(db_session: AsyncSession, lot_id: str) -> None:
    res = await db_session.execute(select(Lot).where(Lot.id == UUID(lot_id)))
    lot_obj = res.scalar_one()
    lot_obj.end_time = datetime.now(timezone.utc) - timedelta(seconds=10)
    lot_obj.integrity_seal = build_lot_seal(lot_obj)
    await db_session.commit()


async def _delete_wallet(db_session: AsyncSession, user_id: str) -> None:
    res = await db_session.execute(
        select(Wallet).where(Wallet.user_id == UUID(user_id))
    )
    wallet = res.scalar_one()
    await db_session.delete(wallet)
    await db_session.commit()


async def _get_lot(db_session: AsyncSession, lot_id: str) -> Lot:
    res = await db_session.execute(select(Lot).where(Lot.id == UUID(lot_id)))
    return res.scalar_one()


async def _settlement_txs(db_session: AsyncSession, lot_id: str) -> list:
    res = await db_session.execute(
        select(WalletTransaction).where(
            WalletTransaction.lot_id == UUID(lot_id),
            WalletTransaction.type.in_(["SETTLEMENT_DEBIT", "SETTLEMENT_CREDIT"]),
        )
    )
    return list(res.scalars().all())


async def _certificate(db_session: AsyncSession, lot_id: str):
    res = await db_session.execute(
        select(WinningCertificate).where(WinningCertificate.lot_id == UUID(lot_id))
    )
    return res.scalar_one_or_none()


async def _setup_expired_lot_with_bid(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    auctioneer_email: str = "helena@verzel.com.br",
    bidder_email: str = "nicolas@verzel.com.br",
    title: str = "Water Lilies",
    bid_cents: int = 150000,
    deposit_cents: int = 400000,
) -> dict:
    auctioneer = await create_auctioneer(db_session, "Helena Leiloeira", auctioneer_email)
    bidder = await _register_and_fund(client, "Nicolas Brito", bidder_email, deposit_cents)
    lot = await _create_live_lot(client, auctioneer["access_token"], title=title)
    await _place_bid(client, lot["id"], bidder["access_token"], bid_cents)
    await _expire_lot_in_db(db_session, lot["id"])
    return {"auctioneer": auctioneer, "bidder": bidder, "lot": lot}


@pytest.mark.asyncio
async def test_settle_lot_fails_when_winner_wallet_missing(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    ctx = await _setup_expired_lot_with_bid(client, db_session)
    lot_id = ctx["lot"]["id"]
    auctioneer_id = ctx["auctioneer"]["user"]["id"]

    await _delete_wallet(db_session, ctx["bidder"]["user"]["id"])

    lot = await _get_lot(db_session, lot_id)
    with pytest.raises(MissingWalletError):
        await settle_lot(db_session, lot)

    # Nada foi alterado: sem certificado, sem movimento de dinheiro, lote LIVE.
    assert await _certificate(db_session, lot_id) is None
    assert await _settlement_txs(db_session, lot_id) == []
    assert (await _get_lot(db_session, lot_id)).status == "LIVE"
    auc_wallet = (
        await db_session.execute(
            select(Wallet).where(Wallet.user_id == UUID(auctioneer_id))
        )
    ).scalar_one()
    assert auc_wallet.total_balance_cents == 0


@pytest.mark.asyncio
async def test_settle_lot_fails_when_auctioneer_wallet_missing(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    ctx = await _setup_expired_lot_with_bid(client, db_session)
    lot_id = ctx["lot"]["id"]
    bidder_id = ctx["bidder"]["user"]["id"]

    await _delete_wallet(db_session, ctx["auctioneer"]["user"]["id"])

    lot = await _get_lot(db_session, lot_id)
    with pytest.raises(MissingWalletError):
        await settle_lot(db_session, lot)

    # Sem débito parcial do vencedor: o saldo dele fica intacto.
    assert await _certificate(db_session, lot_id) is None
    assert await _settlement_txs(db_session, lot_id) == []
    assert (await _get_lot(db_session, lot_id)).status == "LIVE"
    winner_wallet = (
        await db_session.execute(select(Wallet).where(Wallet.user_id == UUID(bidder_id)))
    ).scalar_one()
    assert winner_wallet.total_balance_cents == 400000
    assert winner_wallet.committed_balance_cents == 150000


@pytest.mark.asyncio
async def test_get_expired_lot_does_not_settle_when_wallet_missing(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    ctx = await _setup_expired_lot_with_bid(client, db_session)
    lot_id = ctx["lot"]["id"]

    await _delete_wallet(db_session, ctx["bidder"]["user"]["id"])

    # A liquidação via GET falha de forma degradada (sem 500) e não liquida.
    resp = await client.get(f"/api/v1/lots/{lot_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "LIVE"
    assert resp.json()["certificate"] is None
    assert await _certificate(db_session, lot_id) is None
    assert await _settlement_txs(db_session, lot_id) == []


@pytest.mark.asyncio
async def test_cancel_lot_fails_when_leader_wallet_missing(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    auctioneer = await create_auctioneer(db_session, "Helena Leiloeira", "helena@verzel.com.br")
    bidder = await _register_and_fund(client, "Nicolas Brito", "nicolas@verzel.com.br", 400000)
    lot = await _create_live_lot(client, auctioneer["access_token"])
    lot_id = lot["id"]
    await _place_bid(client, lot_id, bidder["access_token"], 150000)

    await _delete_wallet(db_session, bidder["user"]["id"])

    cancel_resp = await client.post(
        f"/api/v1/lots/{lot_id}/cancel",
        headers={"Authorization": f"Bearer {auctioneer['access_token']}"},
    )
    assert cancel_resp.status_code == 409

    # Nada foi alterado: lote segue LIVE, sem estorno parcial.
    assert (await _get_lot(db_session, lot_id)).status == "LIVE"
    refund_res = await db_session.execute(
        select(WalletTransaction).where(
            WalletTransaction.lot_id == UUID(lot_id),
            WalletTransaction.type == "CANCEL_REFUND",
        )
    )
    assert list(refund_res.scalars().all()) == []

    # Recriada a carteira, o cancelamento volta a funcionar e estorna.
    db_session.add(
        Wallet(
            user_id=UUID(bidder["user"]["id"]),
            total_balance_cents=400000,
            committed_balance_cents=150000,
        )
    )
    await db_session.commit()
    retry_resp = await client.post(
        f"/api/v1/lots/{lot_id}/cancel",
        headers={"Authorization": f"Bearer {auctioneer['access_token']}"},
    )
    assert retry_resp.status_code == 200
    assert retry_resp.json()["status"] == "CANCELLED"
    wallet_res = await db_session.execute(
        select(Wallet).where(Wallet.user_id == UUID(bidder["user"]["id"]))
    )
    wallet = wallet_res.scalar_one()
    assert wallet.committed_balance_cents == 0
    assert wallet.total_balance_cents == 400000


@pytest.mark.asyncio
async def test_settle_expired_lots_sweep_skips_lot_with_missing_wallet(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    broken = await _setup_expired_lot_with_bid(
        client,
        db_session,
        auctioneer_email="helena@verzel.com.br",
        bidder_email="nicolas@verzel.com.br",
        title="Lote Sem Carteira",
    )
    healthy = await _setup_expired_lot_with_bid(
        client,
        db_session,
        auctioneer_email="helena2@verzel.com.br",
        bidder_email="marina@verzel.com.br",
        title="Lote Saudável",
    )

    await _delete_wallet(db_session, broken["bidder"]["user"]["id"])

    settled_count = await settle_expired_lots(db_session)
    assert settled_count == 1

    assert (await _get_lot(db_session, broken["lot"]["id"])).status == "LIVE"
    assert await _certificate(db_session, broken["lot"]["id"]) is None
    healthy_lot = await _get_lot(db_session, healthy["lot"]["id"])
    assert healthy_lot.status == "ENDED"
    assert healthy_lot.settled_at is not None
