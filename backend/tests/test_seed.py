import copy
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import format_utc_iso, verify_receipt_signature
from app.core.security import verify_password
from app.models.base import utc_now
from app.models.lot import Bid, Lot, WinningCertificate
from app.models.user import User
from app.models.wallet import Wallet
from app.seed import (
    refresh_seed_artwork_from_external_api,
    reset_demo_data,
    run_seed,
)
from app.services.audit import audit_lot_bid_chain
from app.services.lots import ensure_utc


@pytest.fixture(autouse=True)
def enable_seed_demo(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "SEED_DEMO", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "test")
    monkeypatch.setattr(settings, "SEED_DEMO_PASSWORD", "senha-demo-de-teste")


@pytest.mark.asyncio
async def test_seed_populates_all_lifecycle_states(db_session: AsyncSession):
    await run_seed(db_session)

    users_res = await db_session.execute(select(User))
    users = list(users_res.scalars().all())
    assert len(users) >= 3

    roles = {u.role for u in users}
    assert "AUCTIONEER" in roles
    assert "BIDDER" in roles

    wallets_res = await db_session.execute(select(Wallet))
    wallets = list(wallets_res.scalars().all())
    assert len(wallets) == len(users)

    bidder_ids = {u.id for u in users if u.role == "BIDDER"}
    bidder_wallets = [w for w in wallets if w.user_id in bidder_ids]
    assert all(w.total_balance_cents > 0 for w in bidder_wallets)

    lots_res = await db_session.execute(select(Lot).order_by(Lot.lot_number.asc()))
    lots = list(lots_res.scalars().all())
    assert len(lots) >= 5

    scheduled_lots = [lot for lot in lots if lot.status == "SCHEDULED"]
    live_no_bids = [lot for lot in lots if lot.status == "LIVE" and lot.bid_count == 0]
    live_with_bids = [lot for lot in lots if lot.status == "LIVE" and lot.bid_count >= 2]
    settled_lots = [
        lot
        for lot in lots
        if lot.status in ("ENDED", "SETTLED") and lot.settled_at is not None and lot.certificate is not None
    ]
    cancelled_lots = [lot for lot in lots if lot.status == "CANCELLED" and lot.cancelled_at is not None]

    assert len(scheduled_lots) >= 1
    assert len(live_no_bids) >= 1
    assert len(live_with_bids) >= 1
    assert len(settled_lots) >= 1
    assert len(cancelled_lots) >= 1

    cert = settled_lots[0].certificate
    assert cert is not None
    assert cert.receipt_code.startswith("ARP-")
    assert verify_receipt_signature(
        signature=cert.receipt_signature,
        receipt_code=cert.receipt_code,
        lot_id=cert.lot_id,
        winner_masked_name=cert.winner_masked_name,
        final_amount_cents=cert.final_amount_cents,
        final_bid_hash=cert.final_bid_hash,
        settled_at_iso=format_utc_iso(cert.settled_at),
    )

    disputed_lot = live_with_bids[0]
    audit = await audit_lot_bid_chain(db_session, disputed_lot.id)
    assert audit.is_chain_valid is True
    assert audit.is_lot_seal_valid is True
    assert audit.total_bids == disputed_lot.bid_count
    assert audit.head_hash == disputed_lot.head_hash


@pytest.mark.asyncio
async def test_seed_is_idempotent(db_session: AsyncSession):
    await run_seed(db_session)

    users_count_1 = (await db_session.execute(select(func.count(User.id)))).scalar_one()
    lots_count_1 = (await db_session.execute(select(func.count(Lot.id)))).scalar_one()
    bids_count_1 = (await db_session.execute(select(func.count(Bid.id)))).scalar_one()
    certs_count_1 = (await db_session.execute(select(func.count(WinningCertificate.id)))).scalar_one()

    # Segunda execucao consecutiva nao deve falhar nem duplicar registros
    await run_seed(db_session)

    users_count_2 = (await db_session.execute(select(func.count(User.id)))).scalar_one()
    lots_count_2 = (await db_session.execute(select(func.count(Lot.id)))).scalar_one()
    bids_count_2 = (await db_session.execute(select(func.count(Bid.id)))).scalar_one()
    certs_count_2 = (await db_session.execute(select(func.count(WinningCertificate.id)))).scalar_one()

    assert users_count_2 == users_count_1
    assert lots_count_2 == lots_count_1
    assert bids_count_2 == bids_count_1
    assert certs_count_2 == certs_count_1


@pytest.mark.asyncio
async def test_seed_seven_day_window_and_reset_demo_data(db_session: AsyncSession):
    await run_seed(db_session)
    now = utc_now()

    lots_res = await db_session.execute(select(Lot).order_by(Lot.lot_number.asc()))
    lots_by_number = {lot.lot_number: lot for lot in lots_res.scalars().all()}

    lot_101 = lots_by_number[101]
    lot_102 = lots_by_number[102]
    lot_103 = lots_by_number[103]

    assert ensure_utc(lot_101.start_time) >= now + timedelta(hours=23)
    assert ensure_utc(lot_101.end_time) >= now + timedelta(days=7, hours=23)
    assert ensure_utc(lot_102.end_time) >= now + timedelta(days=6, hours=23)
    assert ensure_utc(lot_103.end_time) >= now + timedelta(days=6, hours=23)

    await db_session.execute(
        update(Lot).where(Lot.lot_number == 102).values(status="CANCELLED")
    )
    await db_session.commit()

    await reset_demo_data(db_session)

    refreshed_res = await db_session.execute(select(Lot).where(Lot.lot_number == 102))
    refreshed_102 = refreshed_res.scalar_one()
    assert refreshed_102.status == "LIVE"
    assert refreshed_102.bid_count == 0


async def _mock_cleveland_fetch(query: str | None = None):
    slug = (query or "art").replace(" ", "_")
    return [
        {
            "external_id": f"cma-{slug}",
            "title": f"Masterpiece ({query})",
            "artist": "Master Artist",
            "date_display": "1890",
            "medium_display": "Oil on canvas",
            "image_url": f"https://openaccess-cdn.clevelandart.org/mock/{slug}_web.jpg",
            "attributes": {
                "dimensions": "100 x 80 cm",
                "place_of_origin": "France",
                "department": "European Painting and Sculpture",
            },
            "source": "cleveland_art",
        }
    ]


async def _lots_snapshot(db_session: AsyncSession) -> dict[int, tuple]:
    lots_res = await db_session.execute(select(Lot).order_by(Lot.lot_number.asc()))
    return {
        lot.lot_number: (
            lot.external_artwork_id,
            lot.title,
            lot.artist,
            lot.date_display,
            lot.medium_display,
            lot.image_url,
            copy.deepcopy(lot.attributes_json),
            lot.status,
            lot.current_bid_cents,
            lot.bid_count,
            lot.head_hash,
            lot.integrity_seal,
        )
        for lot in lots_res.scalars().all()
    }


@pytest.mark.asyncio
async def test_seed_never_fetches_external_api_on_boot(db_session: AsyncSession):
    """E-11: mesmo com a API do Cleveland no ar, a criação usa só o
    fallback local embutido — nenhuma busca externa no boot."""
    with patch(
        "app.services.catalog.fetch_external_artworks",
        new_callable=AsyncMock,
        side_effect=_mock_cleveland_fetch,
    ) as mock_fetch:
        await run_seed(db_session)

    mock_fetch.assert_not_called()

    lots_by_number = await _lots_snapshot(db_session)
    for lot_num in (101, 102, 103, 104, 105):
        image_url = lots_by_number[lot_num][5]
        assert image_url.startswith("/artworks/")
        assert image_url.endswith(".svg")

    lots_res = await db_session.execute(select(Lot).where(Lot.lot_number == 103))
    audit_103 = await audit_lot_bid_chain(db_session, lots_res.scalar_one().id)
    assert audit_103.is_chain_valid is True
    assert audit_103.is_lot_seal_valid is True
    assert audit_103.total_bids == 3


@pytest.mark.asyncio
async def test_seed_with_unavailable_external_api_falls_back_to_local_svg(db_session: AsyncSession):
    """E-11: API fora do ar (timeout/InvalidURL) não afeta o seed — ele nem
    tenta buscar; cria com o fallback local."""
    for failure in (
        httpx.TimeoutException("Cleveland API timeout"),
        httpx.InvalidURL("Invalid port: ':1]'"),
    ):
        # reset_demo_data apaga tudo e recria via run_seed: é o caminho de
        # criação (primeiro boot) sob API fora do ar.
        with patch(
            "app.services.catalog.fetch_external_artworks",
            new_callable=AsyncMock,
            side_effect=failure,
        ) as mock_fetch:
            await reset_demo_data(db_session)
        mock_fetch.assert_not_called()

        lots_by_number = await _lots_snapshot(db_session)
        for lot_num in (101, 102, 103, 104, 105):
            assert lots_by_number[lot_num][5].startswith("/artworks/")
            assert lots_by_number[lot_num][5].endswith(".svg")


@pytest.mark.asyncio
async def test_second_seed_does_not_alter_existing_lots_even_with_api_down(
    db_session: AsyncSession,
):
    """Métrica do E-11: segundo boot/seed não altera nenhum lote existente,
    mesmo com a API do Cleveland fora do ar — e nem com ela devolvendo uma
    obra diferente da que está gravada."""
    await run_seed(db_session)

    # Diverge um lote do fallback: se houvesse fase de "atualização", o
    # segundo seed sobrescreveria título/artista/imagem dele.
    await db_session.execute(
        update(Lot)
        .where(Lot.lot_number == 101)
        .values(
            title="Título editado pelo curador",
            artist="Artista Editado",
            image_url="/artworks/editado-pelo-curador.svg",
        )
    )
    await db_session.commit()
    before = await _lots_snapshot(db_session)

    # API fora do ar, inclusive com o InvalidURL que o _resolve antigo não
    # capturava: o segundo seed não pode falhar nem tocar nos lotes.
    with patch(
        "app.services.catalog.fetch_external_artworks",
        new_callable=AsyncMock,
        side_effect=httpx.InvalidURL("Invalid port: ':1]'"),
    ) as mock_fetch:
        await run_seed(db_session)
    mock_fetch.assert_not_called()
    assert await _lots_snapshot(db_session) == before

    # API no ar devolvendo obra diferente: idem, nada é sobrescrito.
    with patch(
        "app.services.catalog.fetch_external_artworks",
        new_callable=AsyncMock,
        side_effect=_mock_cleveland_fetch,
    ) as mock_fetch:
        await run_seed(db_session)
    mock_fetch.assert_not_called()
    assert await _lots_snapshot(db_session) == before


@pytest.mark.asyncio
async def test_manual_artwork_refresh_handles_invalid_url_and_skips_bid_lots(
    db_session: AsyncSession,
):
    """A atualização de arte pela API externa é só manual: com InvalidURL
    nada muda; com a API no ar, só lotes sem lances são atualizados."""
    await run_seed(db_session)
    before = await _lots_snapshot(db_session)

    with patch(
        "app.services.catalog.fetch_external_artworks",
        new_callable=AsyncMock,
        side_effect=httpx.InvalidURL("Invalid port: ':1]'"),
    ):
        updated = await refresh_seed_artwork_from_external_api(db_session)
    assert updated == 0
    assert await _lots_snapshot(db_session) == before

    with patch(
        "app.services.catalog.fetch_external_artworks",
        new_callable=AsyncMock,
        side_effect=_mock_cleveland_fetch,
    ):
        updated = await refresh_seed_artwork_from_external_api(db_session)

    # 101 (SCHEDULED) e 102 (LIVE sem lances) atualizam; 103 tem lances e
    # 104 está encerrado — histórico não é reescrito.
    assert updated == 2
    after = await _lots_snapshot(db_session)
    for lot_num in (101, 102):
        assert after[lot_num][5].startswith(
            "https://openaccess-cdn.clevelandart.org/"
        )
    for lot_num in (103, 104, 105):
        assert after[lot_num] == before[lot_num]

    lots_res = await db_session.execute(select(Lot).where(Lot.lot_number == 101))
    audit_101 = await audit_lot_bid_chain(db_session, lots_res.scalar_one().id)
    assert audit_101.is_lot_seal_valid is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("seed_demo", "environment"),
    [(False, "test"), (True, "production")],
)
async def test_seed_demo_gate_blocks_creation(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    seed_demo: bool,
    environment: str,
):
    monkeypatch.setattr(settings, "SEED_DEMO", seed_demo)
    monkeypatch.setattr(settings, "ENVIRONMENT", environment)

    await run_seed(db_session)

    users_count = (
        await db_session.execute(select(func.count(User.id)))
    ).scalar_one()
    lots_count = (await db_session.execute(select(func.count(Lot.id)))).scalar_one()
    assert users_count == 0
    assert lots_count == 0


@pytest.mark.asyncio
async def test_seed_demo_requires_configured_password(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "SEED_DEMO_PASSWORD", "")

    with pytest.raises(RuntimeError, match="SEED_DEMO_PASSWORD"):
        await run_seed(db_session)

    users_count = (
        await db_session.execute(select(func.count(User.id)))
    ).scalar_one()
    assert users_count == 0


@pytest.mark.asyncio
async def test_seed_demo_uses_configured_password(db_session: AsyncSession):
    await run_seed(db_session)

    users = list((await db_session.execute(select(User))).scalars().all())
    assert users
    assert all(
        verify_password("senha-demo-de-teste", user.password_hash)
        for user in users
    )
