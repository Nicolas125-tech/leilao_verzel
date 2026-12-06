import logging
import uuid
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import (
    format_utc_iso,
    generate_receipt_signature,
    verify_receipt_signature,
)
from app.models.base import utc_now
from app.models.lot import Bid, Lot, WinningCertificate
from app.models.user import User
from app.models.wallet import Wallet, WalletTransaction
from app.schemas.lot import (
    AuctioneerDashboardResponse,
    BidderBidsAndWinsResponse,
    CertificateSummaryResponse,
    ParticipatedLotItem,
    PublicReceiptResponse,
    serialize_lot,
)
from app.services.audit import LotIntegrityError, verify_lot_integrity
from app.services.websocket import ws_manager

logger = logging.getLogger("verzel.auction.clearing")


class MissingWalletError(Exception):
    """Erro de domínio disparado quando uma carteira envolvida num movimento
    de dinheiro não existe. A operação deve falhar com rollback e nunca
    prosseguir silenciosamente sem o débito/crédito (E-3)."""

    def __init__(self, lot_id: UUID, missing_user_ids: list[UUID]) -> None:
        self.lot_id = lot_id
        self.missing_user_ids = missing_user_ids
        super().__init__(
            "Carteira ausente para o(s) usuário(s) "
            + ", ".join(str(u) for u in missing_user_ids)
            + f" na liquidação do lote {lot_id}"
        )


async def settle_lot(db: AsyncSession, lot: Lot) -> Lot:
    res = await db.execute(
        select(Lot)
        .where(Lot.id == lot.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    locked_lot = res.scalar_one_or_none()
    if not locked_lot:
        return lot

    if locked_lot.status == "CANCELLED":
        return locked_lot

    if locked_lot.settled_at is not None and locked_lot.status == "ENDED":
        return locked_lot

    is_intact, integrity_meta = await verify_lot_integrity(db, locked_lot)
    if not is_intact:
        raise LotIntegrityError(locked_lot.id, integrity_meta["anomalies"])

    now_utc = utc_now()

    if (
        locked_lot.bid_count == 0
        or locked_lot.leader_user_id is None
        or locked_lot.current_bid_cents is None
    ):
        locked_lot.status = "ENDED"
        locked_lot.settled_at = now_utc
        await db.commit()
        await db.refresh(locked_lot)
        logger.info(
            "Lote #%s (%s) encerrado sem lances registrados (declarado deserto)",
            locked_lot.lot_number,
            locked_lot.title,
        )
        await ws_manager.broadcast_lot_settled(locked_lot.id, None)
        return locked_lot

    existing_cert_res = await db.execute(
        select(WinningCertificate).where(WinningCertificate.lot_id == locked_lot.id)
    )
    existing_cert = existing_cert_res.scalar_one_or_none()
    if existing_cert is not None:
        locked_lot.status = "ENDED"
        if locked_lot.settled_at is None:
            locked_lot.settled_at = existing_cert.settled_at
        await db.commit()
        await db.refresh(locked_lot)
        return locked_lot

    user_ids = sorted(
        {locked_lot.leader_user_id, locked_lot.auctioneer_id},
        key=lambda u: str(u),
    )
    wallets_res = await db.execute(
        select(Wallet)
        .where(Wallet.user_id.in_(user_ids))
        .order_by(Wallet.user_id.asc())
        .with_for_update()
    )
    wallets_by_user: dict[UUID, Wallet] = {
        w.user_id: w for w in wallets_res.scalars().all()
    }

    final_amount = locked_lot.current_bid_cents
    missing_user_ids = [
        user_id for user_id in user_ids if user_id not in wallets_by_user
    ]
    if missing_user_ids:
        # E-3: nunca liquidar "pela metade". Sem a carteira do vencedor ou
        # do leiloeiro, a operação falha: sem débito, sem crédito e sem
        # certificado. Esta checagem roda antes de qualquer escrita, então
        # não há estado parcial para desfazer aqui — o rollback da transação
        # é feito pelo chamador (settle_expired_lots) ou no fim da requisição
        # (sync_lot_temporal_state). Um rollback interno expiraria o lote e
        # quebraria a serialização dele no caminho de GET.
        raise MissingWalletError(locked_lot.id, missing_user_ids)

    winner_wallet = wallets_by_user[locked_lot.leader_user_id]
    winner_wallet.committed_balance_cents = max(
        0, winner_wallet.committed_balance_cents - final_amount
    )
    winner_wallet.total_balance_cents = max(
        0, winner_wallet.total_balance_cents - final_amount
    )
    debit_tx = WalletTransaction(
        wallet_id=winner_wallet.id,
        user_id=locked_lot.leader_user_id,
        lot_id=locked_lot.id,
        type="SETTLEMENT_DEBIT",
        amount_cents=final_amount,
        balance_after_cents=winner_wallet.total_balance_cents,
        committed_after_cents=winner_wallet.committed_balance_cents,
        description=f"Liquidação de arremate do Lote #{locked_lot.lot_number}",
        created_at=utc_now(),
    )
    db.add(debit_tx)

    auctioneer_wallet = wallets_by_user[locked_lot.auctioneer_id]
    auctioneer_wallet.total_balance_cents += final_amount
    credit_tx = WalletTransaction(
        wallet_id=auctioneer_wallet.id,
        user_id=locked_lot.auctioneer_id,
        lot_id=locked_lot.id,
        type="SETTLEMENT_CREDIT",
        amount_cents=final_amount,
        balance_after_cents=auctioneer_wallet.total_balance_cents,
        committed_after_cents=auctioneer_wallet.committed_balance_cents,
        description=f"Crédito recebido pela venda do Lote #{locked_lot.lot_number}",
        created_at=utc_now(),
    )
    db.add(credit_tx)

    settled_at = utc_now()
    settled_at_iso = format_utc_iso(settled_at)
    receipt_code = f"ARP-{settled_at.year}-{uuid.uuid4().hex[:6].upper()}"
    winner_masked = locked_lot.leader_masked_name or ""

    signature = generate_receipt_signature(
        receipt_code=receipt_code,
        lot_id=locked_lot.id,
        winner_masked_name=winner_masked,
        final_amount_cents=final_amount,
        final_bid_hash=locked_lot.head_hash,
        settled_at_iso=settled_at_iso,
    )

    certificate = WinningCertificate(
        receipt_code=receipt_code,
        lot_id=locked_lot.id,
        winner_user_id=locked_lot.leader_user_id,
        winner_masked_name=winner_masked,
        auctioneer_user_id=locked_lot.auctioneer_id,
        final_amount_cents=final_amount,
        final_bid_hash=locked_lot.head_hash,
        receipt_signature=signature,
        settled_at=settled_at,
    )
    db.add(certificate)

    locked_lot.status = "ENDED"
    locked_lot.settled_at = settled_at

    await db.commit()
    await db.refresh(locked_lot)
    await db.refresh(certificate)
    locked_lot.certificate = certificate

    logger.info(
        "Batida de martelo no Lote #%s: arrematado por %s (R$ %.2f) com recibo %s",
        locked_lot.lot_number,
        winner_masked,
        final_amount / 100,
        receipt_code,
    )

    cert_payload = CertificateSummaryResponse.model_validate(certificate).model_dump(mode="json")
    await ws_manager.broadcast_lot_settled(locked_lot.id, cert_payload)

    return locked_lot


async def get_public_receipt(
    db: AsyncSession,
    receipt_code: str,
) -> PublicReceiptResponse:
    res = await db.execute(
        select(WinningCertificate).where(WinningCertificate.receipt_code == receipt_code)
    )
    cert = res.scalar_one_or_none()
    if not cert:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Comprovante de arremate não encontrado.",
        )

    lot_res = await db.execute(select(Lot).where(Lot.id == cert.lot_id))
    lot = lot_res.scalar_one()

    settled_at_iso = format_utc_iso(cert.settled_at)
    is_valid = verify_receipt_signature(
        signature=cert.receipt_signature,
        receipt_code=cert.receipt_code,
        lot_id=cert.lot_id,
        winner_masked_name=cert.winner_masked_name,
        final_amount_cents=cert.final_amount_cents,
        final_bid_hash=cert.final_bid_hash,
        settled_at_iso=settled_at_iso,
    )

    logger.info(
        "Verificação pública do recibo %s (Lote #%s): assinatura %s",
        receipt_code,
        lot.lot_number,
        "VÁLIDA" if is_valid else "INVÁLIDA",
    )

    return PublicReceiptResponse(
        receipt_code=cert.receipt_code,
        lot_id=lot.id,
        lot_number=lot.lot_number,
        title=lot.title,
        artist=lot.artist,
        date_display=lot.date_display,
        medium_display=lot.medium_display,
        image_url=lot.image_url,
        attributes_json=lot.attributes_json,
        winner_masked_name=cert.winner_masked_name,
        final_amount_cents=cert.final_amount_cents,
        final_bid_hash=cert.final_bid_hash,
        receipt_signature=cert.receipt_signature,
        settled_at=cert.settled_at,
        settled_at_iso=settled_at_iso,
        is_signature_valid=is_valid,
    )


async def get_bidder_bids_and_wins(
    db: AsyncSession,
    bidder: User,
) -> BidderBidsAndWinsResponse:
    from app.services.lots import sync_lot_temporal_state

    bids_res = await db.execute(
        select(Bid)
        .where(Bid.user_id == bidder.id)
        .order_by(Bid.created_at.desc())
    )
    user_bids = list(bids_res.scalars().all())

    max_bid_by_lot: dict[UUID, int] = {}
    ordered_lot_ids: list[UUID] = []
    for b in user_bids:
        if b.lot_id not in max_bid_by_lot:
            max_bid_by_lot[b.lot_id] = b.amount_cents
            ordered_lot_ids.append(b.lot_id)
        else:
            if b.amount_cents > max_bid_by_lot[b.lot_id]:
                max_bid_by_lot[b.lot_id] = b.amount_cents

    if not ordered_lot_ids:
        return BidderBidsAndWinsResponse(participated_lots=[], won_lots=[])

    lots_res = await db.execute(select(Lot).where(Lot.id.in_(ordered_lot_ids)))
    lots_by_id = {lot.id: lot for lot in lots_res.scalars().all()}

    participated_lots: list[ParticipatedLotItem] = []
    for lid in ordered_lot_ids:
        lot = lots_by_id.get(lid)
        if not lot:
            continue

        lot = await sync_lot_temporal_state(db, lot)

        if lot.status == "CANCELLED":
            user_status = "CANCELLED"
        elif lot.status == "ENDED":
            user_status = "WON" if lot.leader_user_id == bidder.id else "OUTBID"
        else:
            user_status = "WINNING" if lot.leader_user_id == bidder.id else "OUTBID"

        lot_resp = serialize_lot(lot, bidder.id)
        participated_lots.append(
            ParticipatedLotItem(
                lot=lot_resp,
                my_highest_bid_cents=max_bid_by_lot[lid],
                user_bid_status=user_status,
            )
        )

    won_lots_res = await db.execute(
        select(Lot)
        .where(
            Lot.status == "ENDED",
            Lot.leader_user_id == bidder.id,
        )
        .order_by(Lot.settled_at.desc())
    )
    won_lots_raw = list(won_lots_res.scalars().all())
    won_lots = [serialize_lot(lot, bidder.id) for lot in won_lots_raw]

    return BidderBidsAndWinsResponse(
        participated_lots=participated_lots,
        won_lots=won_lots,
    )


async def get_auctioneer_dashboard(
    db: AsyncSession,
    auctioneer: User,
) -> AuctioneerDashboardResponse:
    from app.services.lots import sync_lot_temporal_state

    lots_res = await db.execute(
        select(Lot)
        .where(Lot.auctioneer_id == auctioneer.id)
        .order_by(Lot.lot_number.desc())
    )
    lots = list(lots_res.scalars().all())

    synced_lots: list[Lot] = []
    for lot in lots:
        synced_lots.append(await sync_lot_temporal_state(db, lot))

    total_revenue_cents = 0
    settled_with_winner_count = 0
    active_lots_count = 0

    for lot in synced_lots:
        if lot.status == "LIVE":
            active_lots_count += 1
        elif lot.status == "ENDED" and lot.leader_user_id is not None and lot.current_bid_cents is not None:
            settled_with_winner_count += 1
            total_revenue_cents += lot.current_bid_cents

    lot_responses = [serialize_lot(lot, auctioneer.id) for lot in synced_lots]

    return AuctioneerDashboardResponse(
        total_revenue_cents=total_revenue_cents,
        settled_with_winner_count=settled_with_winner_count,
        active_lots_count=active_lots_count,
        lots=lot_responses,
    )



async def settle_expired_lots(db: AsyncSession) -> int:
    now_utc = utc_now()
    stmt = (
        select(Lot.id)
        .where(
            Lot.status == "LIVE",
            Lot.end_time <= now_utc,
        )
        .with_for_update(skip_locked=True)
    )
    res = await db.execute(stmt)
    due_lot_ids = list(res.scalars().all())
    processed_count = 0
    for lot_id in due_lot_ids:
        lot_res = await db.execute(
            select(Lot)
            .where(Lot.id == lot_id)
            .execution_options(populate_existing=True)
        )
        lot = lot_res.scalar_one_or_none()
        if not lot:
            continue
        try:
            await settle_lot(db, lot)
            processed_count += 1
        except LotIntegrityError as exc:
            await db.rollback()
            logger.critical(
                "Liquidação em background bloqueada para o Lote %s por falha de integridade: %s",
                lot_id,
                "; ".join(exc.anomalies),
            )
        except MissingWalletError as exc:
            # E-3: carteira ausente não pode abortar a varredura dos demais
            # lotes; o lote fica para o próximo ciclo, sem nada alterado.
            await db.rollback()
            logger.critical(
                "Liquidação em background bloqueada para o Lote %s por carteira ausente: %s",
                lot_id,
                exc,
            )
    return processed_count
