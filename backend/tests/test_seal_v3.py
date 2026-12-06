"""Selo v3 do lote e hash do lance com o nome mascarado armazenado (E-4).

O que a auditoria pedia para medir: adulterar valor inicial, incremento,
janela ou título bloqueia lance/cancelamento/liquidação com 409; e a
verificação dual aceita lances/selos v2 legados.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import (
    GENESIS_HASH,
    compute_bid_hash,
    compute_lot_seal,
    compute_node_signature,
    format_utc_iso,
    generate_bidder_pseudonym,
)
from app.models.lot import Bid, Lot
from app.models.user import User
from tests.conftest import create_auctioneer
from tests.test_audit import _create_live_lot, _register_and_fund
from tests.test_audit_tampering import _seed_lot_with_three_bids


async def _lot_with_one_bid(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> dict:
    auctioneer = await create_auctioneer(
        db_session, "Helena Curadora", "helena.curadora@verzel.com.br"
    )
    bidder = await _register_and_fund(
        client, "Nicolas Brito", "nicolas.brito@verzel.com.br", "BIDDER", 800000
    )
    lot = await _create_live_lot(client, auctioneer["access_token"])
    lot_id = lot["id"]
    bid_resp = await client.post(
        f"/api/v1/lots/{lot_id}/bids",
        headers={"Authorization": f"Bearer {bidder['access_token']}"},
        json={"amount_cents": 100000},
    )
    assert bid_resp.status_code == 201
    return {
        "lot_id": lot_id,
        "auctioneer": auctioneer,
        "bidder": bidder,
        "bid": bid_resp.json(),
    }


@pytest.mark.asyncio
async def test_new_bid_hash_uses_stored_masked_name(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    seeded = await _lot_with_one_bid(client, db_session)
    lot_id = seeded["lot_id"]
    bidder = seeded["bidder"]
    stored_name = bidder["user"]["masked_name"]

    bid_row = (
        await db_session.execute(select(Bid).where(Bid.lot_id == UUID(lot_id)))
    ).scalar_one()
    created_at_iso = format_utc_iso(bid_row.created_at)

    expected_v3 = compute_bid_hash(
        lot_id=bid_row.lot_id,
        sequence_number=1,
        bidder_masked_name=stored_name,
        amount_cents=100000,
        created_at_iso=created_at_iso,
        previous_hash=GENESIS_HASH,
        secret=settings.HMAC_SECRET_KEY,
    )
    assert bid_row.current_hash == expected_v3

    legacy_v2 = compute_bid_hash(
        lot_id=bid_row.lot_id,
        sequence_number=1,
        bidder_masked_name=generate_bidder_pseudonym(
            bid_row.user_id, settings.HMAC_SECRET_KEY
        ),
        amount_cents=100000,
        created_at_iso=created_at_iso,
        previous_hash=GENESIS_HASH,
        secret=settings.HMAC_SECRET_KEY,
    )
    assert bid_row.current_hash != legacy_v2


@pytest.mark.asyncio
async def test_tamper_starting_bid_cents_blocks_next_bid(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    seeded = await _seed_lot_with_three_bids(client, db_session)
    lot_id = seeded["lot_id"]

    # Adulteração via ORM (UPDATE cru com UUID em string não casa com o
    # CHAR(32) do SQLite; o padrão do repo é mutar o objeto e commitar).
    lot_obj = (
        await db_session.execute(select(Lot).where(Lot.id == UUID(lot_id)))
    ).scalar_one()
    lot_obj.starting_bid_cents = 999999
    await db_session.commit()

    audit_resp = await client.get(f"/api/v1/lots/{lot_id}/audit")
    assert audit_resp.status_code == 200
    assert audit_resp.json()["is_intact"] is False
    assert audit_resp.json()["is_lot_seal_valid"] is False

    next_bid = await client.post(
        f"/api/v1/lots/{lot_id}/bids",
        headers={"Authorization": f"Bearer {seeded['bidder_2']['access_token']}"},
        json={"amount_cents": 200000},
    )
    assert next_bid.status_code == 409


@pytest.mark.asyncio
async def test_tamper_title_blocks_cancel(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    seeded = await _lot_with_one_bid(client, db_session)
    lot_id = seeded["lot_id"]

    lot_obj = (
        await db_session.execute(select(Lot).where(Lot.id == UUID(lot_id)))
    ).scalar_one()
    lot_obj.title = "Obra Falsificada"
    await db_session.commit()

    cancel_resp = await client.post(
        f"/api/v1/lots/{lot_id}/cancel",
        headers={"Authorization": f"Bearer {seeded['auctioneer']['access_token']}"},
    )
    assert cancel_resp.status_code == 409


@pytest.mark.asyncio
async def test_tamper_bidder_masked_name_breaks_chain(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    seeded = await _lot_with_one_bid(client, db_session)
    lot_id = seeded["lot_id"]

    bid_row = (
        await db_session.execute(
            select(Bid).where(
                Bid.lot_id == UUID(lot_id), Bid.sequence_number == 1
            )
        )
    ).scalar_one()
    bid_row.bidder_masked_name = "LICITANTE-FALSO"
    await db_session.commit()

    audit_resp = await client.get(f"/api/v1/lots/{lot_id}/audit")
    assert audit_resp.status_code == 200
    payload = audit_resp.json()
    assert payload["is_intact"] is False
    assert payload["tampered_at_sequence"] == 1

    next_bid = await client.post(
        f"/api/v1/lots/{lot_id}/bids",
        headers={"Authorization": f"Bearer {seeded['bidder']['access_token']}"},
        json={"amount_cents": 120000},
    )
    assert next_bid.status_code == 409


@pytest.mark.asyncio
async def test_legacy_v2_seal_and_hash_still_verify(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    """Verificação dual: um lote/selo v2 legado continua válido."""
    now = datetime.now(timezone.utc)
    auctioneer = await create_auctioneer(
        db_session, "Helena Curadora", "helena.v2@verzel.com.br"
    )
    bidder = await _register_and_fund(
        client, "Nicolas Brito", "nicolas.v2@verzel.com.br", "BIDDER", 800000
    )
    bidder_user = (
        await db_session.execute(
            select(User).where(User.id == UUID(bidder["user"]["id"]))
        )
    ).scalar_one()
    pseudonym = generate_bidder_pseudonym(
        bidder_user.id, settings.HMAC_SECRET_KEY
    )
    lot_id = UUID("11111111-2222-3333-4444-555555555555")
    created_at = now - timedelta(minutes=10)
    created_at_iso = format_utc_iso(created_at)

    current_hash = compute_bid_hash(
        lot_id=lot_id,
        sequence_number=1,
        bidder_masked_name=pseudonym,
        amount_cents=100000,
        created_at_iso=created_at_iso,
        previous_hash=GENESIS_HASH,
        secret=settings.HMAC_SECRET_KEY,
    )
    node_signature = compute_node_signature(
        lot_id=lot_id,
        sequence_number=1,
        pseudonym=pseudonym,
        amount_cents=100000,
        created_at_iso=created_at_iso,
        previous_hash=GENESIS_HASH,
        current_hash=current_hash,
        secret=settings.HMAC_SECRET_KEY,
    )
    seal_v2 = compute_lot_seal(
        lot_id=lot_id,
        bid_count=1,
        head_hash=current_hash,
        auctioneer_id=UUID(auctioneer["user"]["id"]),
        end_time_iso=format_utc_iso(now + timedelta(minutes=30)),
        leader_user_id=bidder_user.id,
        current_bid_cents=100000,
        version="v2",
        secret=settings.HMAC_SECRET_KEY,
    )

    lot = Lot(
        id=lot_id,
        lot_number=901,
        auctioneer_id=UUID(auctioneer["user"]["id"]),
        external_artwork_id="27992",
        title="A Sunday on La Grande Jatte",
        artist="Georges Seurat",
        date_display="1884-1886",
        medium_display="Oil on canvas",
        image_url="https://example.invalid/art.jpg",
        attributes_json={},
        starting_bid_cents=100000,
        min_increment_cents=10000,
        current_bid_cents=100000,
        leader_user_id=bidder_user.id,
        leader_masked_name=bidder_user.masked_name,
        start_time=now - timedelta(minutes=15),
        end_time=now + timedelta(minutes=30),
        original_end_time=now + timedelta(minutes=30),
        status="LIVE",
        bid_count=1,
        head_hash=current_hash,
        integrity_seal=seal_v2,
    )
    bid = Bid(
        lot_id=lot_id,
        user_id=bidder_user.id,
        bidder_masked_name=bidder_user.masked_name,
        sequence_number=1,
        amount_cents=100000,
        previous_hash=GENESIS_HASH,
        current_hash=current_hash,
        node_signature=node_signature,
        created_at=created_at,
    )
    db_session.add_all([lot, bid])
    await db_session.commit()

    audit_resp = await client.get(f"/api/v1/lots/{lot_id}/audit")
    assert audit_resp.status_code == 200
    payload = audit_resp.json()
    assert payload["is_intact"] is True
    assert payload["is_lot_seal_valid"] is True
    assert len(payload["nodes"]) == 1
    assert payload["nodes"][0]["hash_version"] == "v2"


@pytest.mark.asyncio
async def test_tamper_start_time_breaks_seal(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
):
    seeded = await _lot_with_one_bid(client, db_session)
    lot_id = seeded["lot_id"]

    lot_obj = (
        await db_session.execute(select(Lot).where(Lot.id == UUID(lot_id)))
    ).scalar_one()
    lot_obj.start_time = datetime(2020, 1, 1, tzinfo=timezone.utc)
    await db_session.commit()

    audit_resp = await client.get(f"/api/v1/lots/{lot_id}/audit")
    assert audit_resp.status_code == 200
    assert audit_resp.json()["is_intact"] is False
    assert audit_resp.json()["is_lot_seal_valid"] is False
