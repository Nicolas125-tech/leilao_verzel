import asyncio
import copy
import logging
import sys
import uuid
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import (
    GENESIS_HASH,
    compute_bid_hash,
    compute_node_signature,
    format_utc_iso,
    generate_bidder_pseudonym,
    generate_receipt_signature,
)
from app.core.database import AsyncSessionLocal, engine
from app.core.migrations import stamp_schema_at_alembic_head
from app.core.privacy import generate_public_code, mask_name
from app.core.security import hash_password
from app.models.base import Base, utc_now
from app.models.lot import Bid, Lot, WinningCertificate
from app.models.user import User
from app.models.wallet import Wallet, WalletTransaction
from app.services import catalog
from app.services.audit import build_lot_seal

logger = logging.getLogger(__name__)

FALLBACK_LOT_101: dict[str, Any] = {
    "external_artwork_id": "111628",
    "title": "Nighthawks",
    "artist": "Edward Hopper",
    "date_display": "1942",
    "medium_display": "Óleo sobre tela",
    "image_url": "/artworks/nighthawks.svg",
    "attributes_json": {
        "place_of_origin": "Estados Unidos",
        "dimensions": "84.1 x 152.4 cm",
        "department_title": "Artes das Américas",
        "classification_title": "Pintura",
    },
}

FALLBACK_LOT_102: dict[str, Any] = {
    "external_artwork_id": "28560",
    "title": "The Bedroom",
    "artist": "Vincent van Gogh",
    "date_display": "1889",
    "medium_display": "Óleo sobre tela",
    "image_url": "/artworks/the-bedroom.svg",
    "attributes_json": {
        "place_of_origin": "França",
        "dimensions": "73.6 x 92.3 cm",
        "department_title": "Pintura e Escultura",
        "classification_title": "Pintura",
    },
}

FALLBACK_LOT_103: dict[str, Any] = {
    "external_artwork_id": "27992",
    "title": "A Sunday on La Grande Jatte",
    "artist": "Georges Seurat",
    "date_display": "1884-1886",
    "medium_display": "Óleo sobre tela",
    "image_url": "/artworks/grande-jatte.svg",
    "attributes_json": {
        "place_of_origin": "França",
        "dimensions": "207.5 x 308.1 cm",
        "department_title": "Pintura e Escultura",
        "classification_title": "Pintura",
    },
}

FALLBACK_LOT_104: dict[str, Any] = {
    "external_artwork_id": "16568",
    "title": "Water Lilies",
    "artist": "Claude Monet",
    "date_display": "1906",
    "medium_display": "Óleo sobre tela",
    "image_url": "/artworks/water-lilies.svg",
    "attributes_json": {
        "place_of_origin": "França",
        "dimensions": "89.9 x 94.1 cm",
        "department_title": "Pintura e Escultura",
        "classification_title": "Pintura",
    },
}


# Arte local embutida dos lotes de demonstração. É a única fonte usada na
# criação do seed (boot): nenhuma chamada à API externa do Cleveland Museum
# acontece nesse caminho, então o boot não depende de uma API pública nem
# muta lotes existentes de forma não determinística (E-11).
LOCAL_SEED_ARTWORKS: dict[int, dict[str, Any]] = {
    101: FALLBACK_LOT_101,
    102: FALLBACK_LOT_102,
    103: FALLBACK_LOT_103,
    104: FALLBACK_LOT_104,
}

_SEED_ARTWORK_QUERIES: dict[int, str] = {
    101: "landscape",
    102: "van gogh",
    103: "monet",
    104: "water lilies",
}


def _local_seed_artworks() -> dict[int, dict[str, Any]]:
    """Cópia profunda da arte local, para não compartilhar dicts mutáveis."""
    return copy.deepcopy(LOCAL_SEED_ARTWORKS)


async def _resolve_seed_artwork(query: str) -> dict[str, Any] | None:
    """Busca uma obra na API externa. Só para atualização manual (ver
    ``refresh_seed_artwork_from_external_api``) — nunca no boot/seed.

    Retorna ``None`` quando a API está fora ou não devolve obra, para o
    chamador simplesmente não alterar nada (sem rebaixar a arte existente
    para o fallback local). ``httpx.InvalidURL`` não é subclasse de
    ``httpx.HTTPError`` (ex.: ``NO_PROXY`` com literal IPv6 que o httpx não
    parseia), por isso precisa ser capturado explicitamente.
    """
    try:
        artworks = await catalog.fetch_external_artworks(query)
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        logger.warning(
            "Seed: falha ao buscar '%s' na API externa; nada será alterado: %s",
            query,
            exc,
        )
        return None

    if not artworks:
        return None

    first = artworks[0]
    return {
        "external_artwork_id": first["external_id"],
        "title": first["title"],
        "artist": first["artist"],
        "date_display": first["date_display"],
        "medium_display": first["medium_display"],
        "image_url": first["image_url"],
        "attributes_json": first["attributes"],
    }


async def _resolve_all_seed_artworks() -> dict[int, dict[str, Any] | None]:
    resolved = await asyncio.gather(
        *(
            _resolve_seed_artwork(query)
            for query in _SEED_ARTWORK_QUERIES.values()
        )
    )
    return dict(zip(_SEED_ARTWORK_QUERIES, resolved, strict=True))


async def refresh_seed_artwork_from_external_api(db: AsyncSession) -> int:
    """Atualiza a arte dos lotes demo a partir da API externa, sob demanda.

    Comando manual do operador — nunca chamado por ``run_seed`` nem pelo
    boot. Só toca lotes 101-104 ainda sem lances (``SCHEDULED``/``LIVE`` com
    ``bid_count == 0``): lote com lance, encerrado ou cancelado é histórico
    e não é reescrito. Lote cuja busca falhar (API fora, ``InvalidURL`` etc.)
    fica exatamente como está. Retorna quantos lotes foram atualizados.
    """
    resolved_by_lot = await _resolve_all_seed_artworks()

    lots_res = await db.execute(
        select(Lot).where(Lot.lot_number.in_(sorted(resolved_by_lot)))
    )
    updated = 0
    for lot_obj in lots_res.scalars().all():
        target_art = resolved_by_lot.get(lot_obj.lot_number)
        if target_art is None:
            continue
        if lot_obj.status not in ("SCHEDULED", "LIVE") or lot_obj.bid_count:
            continue
        if lot_obj.image_url == target_art["image_url"]:
            continue
        lot_obj.external_artwork_id = target_art["external_artwork_id"]
        lot_obj.title = target_art["title"]
        lot_obj.artist = target_art["artist"]
        lot_obj.date_display = target_art["date_display"]
        lot_obj.medium_display = target_art["medium_display"]
        lot_obj.image_url = target_art["image_url"]
        lot_obj.attributes_json = target_art["attributes_json"]
        # title/artist/image_url entram no selo do lote (E-4): re-sela para
        # a atualização manual não parecer adulteração na auditoria.
        lot_obj.integrity_seal = build_lot_seal(lot_obj)
        updated += 1

    if updated:
        await db.commit()
    return updated


def _build_seeded_bid(
    lot_id: uuid.UUID,
    bidder: User,
    pseudonym: str,
    sequence_number: int,
    amount_cents: int,
    previous_hash: str,
    created_at,
) -> Bid:
    created_at_iso = format_utc_iso(created_at)
    current_hash = compute_bid_hash(
        lot_id=lot_id,
        sequence_number=sequence_number,
        bidder_masked_name=pseudonym,
        amount_cents=amount_cents,
        created_at_iso=created_at_iso,
        previous_hash=previous_hash,
    )
    node_signature = compute_node_signature(
        lot_id=lot_id,
        sequence_number=sequence_number,
        pseudonym=pseudonym,
        amount_cents=amount_cents,
        created_at_iso=created_at_iso,
        previous_hash=previous_hash,
        current_hash=current_hash,
    )
    return Bid(
        lot_id=lot_id,
        user_id=bidder.id,
        bidder_masked_name=bidder.masked_name,
        sequence_number=sequence_number,
        amount_cents=amount_cents,
        previous_hash=previous_hash,
        current_hash=current_hash,
        node_signature=node_signature,
        extension_triggered=False,
        created_at=created_at,
    )


def _build_user(name: str, email: str, role: str, password: str) -> User:
    user_id = uuid.uuid4()
    pub_code = generate_public_code(user_id, role)
    masked = mask_name(name, pub_code)
    return User(
        id=user_id,
        name=name,
        email=email,
        password_hash=hash_password(password),
        role=role,
        public_code=pub_code,
        masked_name=masked,
    )


def _seed_demo_enabled() -> bool:
    """Gate do E-2: seed demo só com opt-in explícito fora de produção."""
    return settings.SEED_DEMO and settings.ENVIRONMENT != "production"


def _require_seed_demo_password() -> str:
    password = settings.SEED_DEMO_PASSWORD
    if not password:
        raise RuntimeError(
            "SEED_DEMO=true exige SEED_DEMO_PASSWORD; "
            "nenhuma senha padrão será usada."
        )
    return password


async def run_seed(db: AsyncSession) -> None:
    """Cria os dados de demonstração só quando ausentes (E-11).

    Sem fase de "atualização": se o seed já existe, retorna sem alterar
    nenhum lote (nem título/artista/imagem) e sem buscar a API externa.
    Na criação, a arte vem só dos fallbacks locais embutidos — o boot
    nunca depende da API do Cleveland Museum. Atualizar a arte a partir
    da API externa é operação manual explícita
    (``refresh_seed_artwork_from_external_api``), fora do boot.

    O gate do E-2 também é aplicado aqui: sem ``SEED_DEMO=true`` fora de
    produção, nada é criado; com o gate aberto, a senha das contas demo
    precisa vir de ``SEED_DEMO_PASSWORD`` (sem default no código).
    """
    if not _seed_demo_enabled():
        logger.info("Seed demo desativado; nenhum dado de demonstração criado.")
        return

    existing = await db.execute(
        select(User).where(User.email == "curador@verzel.com.br")
    )
    if existing.scalar_one_or_none() is not None:
        return

    password = _require_seed_demo_password()
    resolved_by_lot = _local_seed_artworks()

    now = utc_now()

    auctioneer = _build_user(
        "Helena Curadora", "curador@verzel.com.br", "AUCTIONEER", password
    )
    nicolas = _build_user(
        "Nicolas Brito", "nicolas@verzel.com.br", "BIDDER", password
    )
    marina = _build_user("Marina Silva", "marina@verzel.com.br", "BIDDER", password)

    db.add_all([auctioneer, nicolas, marina])
    await db.flush()

    auc_wallet = Wallet(
        user_id=auctioneer.id,
        total_balance_cents=320000,
        committed_balance_cents=0,
    )
    nicolas_wallet = Wallet(
        user_id=nicolas.id,
        total_balance_cents=1180000,
        committed_balance_cents=280000,
    )
    marina_wallet = Wallet(
        user_id=marina.id,
        total_balance_cents=1200000,
        committed_balance_cents=0,
    )
    db.add_all([auc_wallet, nicolas_wallet, marina_wallet])
    await db.flush()

    lot_scheduled = Lot(
        id=uuid.uuid4(),
        lot_number=101,
        auctioneer_id=auctioneer.id,
        **resolved_by_lot[101],
        starting_bid_cents=350000,
        min_increment_cents=25000,
        current_bid_cents=None,
        leader_user_id=None,
        leader_masked_name=None,
        start_time=now + timedelta(days=1),
        end_time=now + timedelta(days=8),
        original_end_time=now + timedelta(days=8),
        extension_count=0,
        status="SCHEDULED",
        bid_count=0,
        head_hash=GENESIS_HASH,
    )

    lot_live_empty = Lot(
        id=uuid.uuid4(),
        lot_number=102,
        auctioneer_id=auctioneer.id,
        **resolved_by_lot[102],
        starting_bid_cents=180000,
        min_increment_cents=15000,
        current_bid_cents=None,
        leader_user_id=None,
        leader_masked_name=None,
        start_time=now - timedelta(hours=2),
        end_time=now + timedelta(days=7),
        original_end_time=now + timedelta(days=7),
        extension_count=0,
        status="LIVE",
        bid_count=0,
        head_hash=GENESIS_HASH,
    )

    nicolas_pseudo = generate_bidder_pseudonym(nicolas.id, settings.HMAC_SECRET_KEY)
    marina_pseudo = generate_bidder_pseudonym(marina.id, settings.HMAC_SECRET_KEY)

    lot_live_disputed_id = uuid.uuid4()
    b1_time = now - timedelta(minutes=25)
    b1 = _build_seeded_bid(
        lot_live_disputed_id, nicolas, nicolas_pseudo, 1, 200000, GENESIS_HASH, b1_time
    )
    b2_time = now - timedelta(minutes=18)
    b2 = _build_seeded_bid(
        lot_live_disputed_id, marina, marina_pseudo, 2, 240000, b1.current_hash, b2_time
    )
    b3_time = now - timedelta(minutes=9)
    b3 = _build_seeded_bid(
        lot_live_disputed_id, nicolas, nicolas_pseudo, 3, 280000, b2.current_hash, b3_time
    )
    bids_103 = [b1, b2, b3]

    lot_live_disputed = Lot(
        id=lot_live_disputed_id,
        lot_number=103,
        auctioneer_id=auctioneer.id,
        **resolved_by_lot[103],
        starting_bid_cents=200000,
        min_increment_cents=20000,
        current_bid_cents=280000,
        leader_user_id=nicolas.id,
        leader_masked_name=nicolas.masked_name,
        start_time=now - timedelta(hours=3),
        end_time=now + timedelta(days=7),
        original_end_time=now + timedelta(days=7),
        extension_count=0,
        status="LIVE",
        bid_count=3,
        head_hash=b3.current_hash,
    )

    lot_settled_id = uuid.uuid4()
    s1_time = now - timedelta(hours=3, minutes=20)
    s1 = _build_seeded_bid(
        lot_settled_id, marina, marina_pseudo, 1, 260000, GENESIS_HASH, s1_time
    )
    s2_time = now - timedelta(hours=2, minutes=45)
    s2 = _build_seeded_bid(
        lot_settled_id, nicolas, nicolas_pseudo, 2, 320000, s1.current_hash, s2_time
    )
    bids_104 = [s1, s2]
    s2_hash = s2.current_hash
    settled_time = now - timedelta(hours=2)

    lot_settled = Lot(
        id=lot_settled_id,
        lot_number=104,
        auctioneer_id=auctioneer.id,
        **resolved_by_lot[104],
        starting_bid_cents=260000,
        min_increment_cents=20000,
        current_bid_cents=320000,
        leader_user_id=nicolas.id,
        leader_masked_name=nicolas.masked_name,
        start_time=now - timedelta(hours=4),
        end_time=settled_time,
        original_end_time=settled_time,
        extension_count=0,
        status="ENDED",
        bid_count=2,
        head_hash=s2_hash,
        settled_at=settled_time,
    )

    cancelled_time = now - timedelta(hours=1)
    lot_cancelled = Lot(
        id=uuid.uuid4(),
        lot_number=105,
        auctioneer_id=auctioneer.id,
        external_artwork_id="6565",
        title="American Gothic",
        artist="Grant Wood",
        date_display="1930",
        medium_display="Óleo sobre painel",
        image_url="/artworks/american-gothic.svg",
        attributes_json={
            "place_of_origin": "Estados Unidos",
            "dimensions": "78 x 65.3 cm",
            "department_title": "Artes das Américas",
            "classification_title": "Pintura",
        },
        starting_bid_cents=220000,
        min_increment_cents=20000,
        current_bid_cents=None,
        leader_user_id=None,
        leader_masked_name=None,
        start_time=now - timedelta(hours=2),
        end_time=now + timedelta(hours=1),
        original_end_time=now + timedelta(hours=1),
        extension_count=0,
        status="CANCELLED",
        bid_count=0,
        head_hash=GENESIS_HASH,
        cancelled_at=cancelled_time,
    )

    seeded_lots = [
        lot_scheduled,
        lot_live_empty,
        lot_live_disputed,
        lot_settled,
        lot_cancelled,
    ]
    for seeded_lot in seeded_lots:
        seeded_lot.integrity_seal = build_lot_seal(seeded_lot)

    db.add_all(seeded_lots)
    await db.flush()

    db.add_all(bids_103 + bids_104)

    receipt_code = f"ARP-{settled_time.year}-104A9F"
    settled_at_iso = format_utc_iso(settled_time)
    cert_signature = generate_receipt_signature(
        receipt_code=receipt_code,
        lot_id=lot_settled.id,
        winner_masked_name=nicolas.masked_name,
        final_amount_cents=320000,
        final_bid_hash=s2_hash,
        settled_at_iso=settled_at_iso,
    )
    certificate = WinningCertificate(
        receipt_code=receipt_code,
        lot_id=lot_settled.id,
        winner_user_id=nicolas.id,
        winner_masked_name=nicolas.masked_name,
        auctioneer_user_id=auctioneer.id,
        final_amount_cents=320000,
        final_bid_hash=s2_hash,
        receipt_signature=cert_signature,
        settled_at=settled_time,
    )
    db.add(certificate)

    txs = [
        WalletTransaction(
            wallet_id=nicolas_wallet.id,
            user_id=nicolas.id,
            lot_id=None,
            type="DEPOSIT",
            amount_cents=1500000,
            balance_after_cents=1500000,
            committed_after_cents=0,
            description="Aporte inicial de demonstração na carteira",
            created_at=now - timedelta(hours=5),
        ),
        WalletTransaction(
            wallet_id=marina_wallet.id,
            user_id=marina.id,
            lot_id=None,
            type="DEPOSIT",
            amount_cents=1200000,
            balance_after_cents=1200000,
            committed_after_cents=0,
            description="Aporte inicial de demonstração na carteira",
            created_at=now - timedelta(hours=5),
        ),
        WalletTransaction(
            wallet_id=nicolas_wallet.id,
            user_id=nicolas.id,
            lot_id=lot_settled.id,
            type="SETTLEMENT_DEBIT",
            amount_cents=320000,
            balance_after_cents=1180000,
            committed_after_cents=0,
            description="Liquidação definitiva de arremate do Lote #104",
            created_at=settled_time,
        ),
        WalletTransaction(
            wallet_id=auc_wallet.id,
            user_id=auctioneer.id,
            lot_id=lot_settled.id,
            type="SETTLEMENT_CREDIT",
            amount_cents=320000,
            balance_after_cents=320000,
            committed_after_cents=0,
            description="Crédito recebido pela venda do Lote #104",
            created_at=settled_time,
        ),
        WalletTransaction(
            wallet_id=nicolas_wallet.id,
            user_id=nicolas.id,
            lot_id=lot_live_disputed.id,
            type="BID_HOLD",
            amount_cents=280000,
            balance_after_cents=1180000,
            committed_after_cents=280000,
            description="Reserva de saldo por liderança no Lote #103",
            created_at=b3_time,
        ),
    ]
    db.add_all(txs)

    await db.commit()


async def reset_demo_data(db: AsyncSession) -> None:
    if not _seed_demo_enabled():
        logger.info("Seed demo desativado; reset de demonstração ignorado.")
        return
    _require_seed_demo_password()

    await db.execute(delete(WinningCertificate))
    await db.execute(delete(WalletTransaction))
    await db.execute(delete(Bid))
    await db.execute(delete(Lot))
    await db.execute(delete(Wallet))
    await db.execute(delete(User))
    await db.flush()
    db.expire_all()
    await run_seed(db)


async def _main() -> None:
    if "--reset" in sys.argv:
        if not _seed_demo_enabled():
            logger.info("Seed demo desativado; --reset ignorado.")
            return
        _require_seed_demo_password()
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
            # O reset recria as tabelas a partir dos modelos (atalho manual
            # de desenvolvimento). Registra o head do Alembic para o banco
            # resetado não ficar sem revisão — ou com uma antiga — e o
            # próximo boot passar na verificação do lifespan (E-10).
            await conn.run_sync(stamp_schema_at_alembic_head)
    async with AsyncSessionLocal() as session:
        await run_seed(session)


if __name__ == "__main__":
    asyncio.run(_main())
