import asyncio
import logging
from collections import defaultdict
from contextlib import nullcontext
from datetime import timedelta
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import (
    compute_bid_hash,
    compute_node_signature,
    format_utc_iso,
)
from app.models.base import utc_now
from app.models.lot import Bid, Lot
from app.models.user import User
from app.models.wallet import Wallet, WalletTransaction
from app.schemas.bid import BidCreateRequest
from app.schemas.lot import serialize_bid
from app.services.audit import build_lot_seal, verify_lot_integrity
from app.services.lots import ensure_utc, resolve_lot_status
from app.services.websocket import ws_manager

logger = logging.getLogger("verzel.auction.pregao")

ANTI_SNIPING_WINDOW_SECONDS = 120
_lot_locks: dict[UUID, asyncio.Lock] = defaultdict(asyncio.Lock)


async def lock_wallets(
    db: AsyncSession,
    user_ids: list[UUID],
) -> dict[UUID, Wallet]:
    if not user_ids:
        return {}
    sorted_ids = sorted(list(set(user_ids)), key=lambda u: str(u))
    wallets_query = await db.execute(
        select(Wallet)
        .where(Wallet.user_id.in_(sorted_ids))
        .order_by(Wallet.user_id.asc())
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return {w.user_id: w for w in wallets_query.scalars().all()}


async def place_bid(
    db: AsyncSession,
    bidder: User,
    lot_id: UUID,
    payload: BidCreateRequest,
) -> Bid:
    bind = db.get_bind()
    lock_ctx = _lot_locks[lot_id] if bind.dialect.name == "sqlite" else nullcontext()
    async with lock_ctx:
        lot_query = await db.execute(
            select(Lot)
            .where(Lot.id == lot_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        lot = lot_query.scalar_one_or_none()
        if not lot:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Lote não encontrado.",
            )

        is_intact, _ = await verify_lot_integrity(db, lot)
        if not is_intact:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Integridade criptográfica do lote comprometida; novos lances bloqueados.",
            )

        now_utc = utc_now()
        resolved_status = resolve_lot_status(lot, now_utc)

        if resolved_status == "SCHEDULED":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Este lote ainda não foi iniciado.",
            )

        if resolved_status == "ENDED":
            if lot.status != "ENDED":
                lot.status = "ENDED"
                if lot.settled_at is None and lot.bid_count == 0:
                    lot.settled_at = now_utc
                await db.commit()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Este lote já foi encerrado.",
            )

        if resolved_status == "CANCELLED":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Este lote foi cancelado pelo leiloeiro.",
            )

        if lot.leader_user_id == bidder.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Você já tem o maior lance neste lote.",
            )

        if lot.current_bid_cents is None:
            min_required_cents = lot.starting_bid_cents
        else:
            min_required_cents = lot.current_bid_cents + lot.min_increment_cents

        if payload.amount_cents < min_required_cents:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Lance abaixo do valor mínimo exigido de R$ {min_required_cents / 100:.2f}.",
            )

        involved_user_ids = [
            uid for uid in (bidder.id, lot.leader_user_id) if uid is not None
        ]
        wallets_by_user = await lock_wallets(db, involved_user_ids)

        bidder_wallet = wallets_by_user.get(bidder.id)
        if not bidder_wallet:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Carteira do licitante não encontrada.",
            )

        if bidder_wallet.available_balance_cents < payload.amount_cents:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Saldo disponível insuficiente para cobrir este lance.",
            )

        if lot.leader_user_id is not None and lot.current_bid_cents is not None:
            prev_leader_wallet = wallets_by_user.get(lot.leader_user_id)
            if not prev_leader_wallet:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Carteira do líder anterior não encontrada para liberação de saldo.",
                )
            previous_amount_cents = lot.current_bid_cents
            prev_leader_wallet.committed_balance_cents = max(
                0,
                prev_leader_wallet.committed_balance_cents - previous_amount_cents,
            )
            release_tx = WalletTransaction(
                wallet_id=prev_leader_wallet.id,
                user_id=lot.leader_user_id,
                lot_id=lot.id,
                type="BID_RELEASE",
                amount_cents=previous_amount_cents,
                balance_after_cents=prev_leader_wallet.total_balance_cents,
                committed_after_cents=prev_leader_wallet.committed_balance_cents,
                description=f"Desbloqueio imediato por lance superado no Lote #{lot.lot_number}",
                created_at=utc_now(),
            )
            db.add(release_tx)
            logger.info(
                "Lote #%s: reserva de saldo de R$ %.2f liberada para licitante anterior %s",
                lot.lot_number,
                previous_amount_cents / 100,
                lot.leader_masked_name,
            )

        bidder_wallet.committed_balance_cents += payload.amount_cents
        hold_tx = WalletTransaction(
            wallet_id=bidder_wallet.id,
            user_id=bidder.id,
            lot_id=lot.id,
            type="BID_HOLD",
            amount_cents=payload.amount_cents,
            balance_after_cents=bidder_wallet.total_balance_cents,
            committed_after_cents=bidder_wallet.committed_balance_cents,
            description=f"Reserva de saldo por liderança no Lote #{lot.lot_number}",
            created_at=utc_now(),
        )
        db.add(hold_tx)

        remaining_seconds = (ensure_utc(lot.end_time) - now_utc).total_seconds()
        extension_triggered = False
        if remaining_seconds <= ANTI_SNIPING_WINDOW_SECONDS:
            lot.end_time = ensure_utc(lot.end_time) + timedelta(
                seconds=ANTI_SNIPING_WINDOW_SECONDS
            )
            lot.extension_count += 1
            extension_triggered = True
            logger.info(
                "Lote #%s: anti-sniping acionado (+120s, extensão #%d); novo término: %s",
                lot.lot_number,
                lot.extension_count,
                format_utc_iso(lot.end_time),
            )

        sequence_number = lot.bid_count + 1
        previous_hash = lot.head_hash
        bid_created_at = utc_now()
        created_at_iso = format_utc_iso(bid_created_at)
        # E-4: o hash do lance usa o nome mascarado ARMAZENADO
        # (bidder.masked_name), não o pseudônimo recomputado a partir do
        # user_id — adulterar bidder_masked_name no banco agora quebra a
        # cadeia. Lances antigos (hash v2, com o pseudônimo) continuam
        # válidos pela verificação dual em verify_bid_chain.
        current_hash = compute_bid_hash(
            lot_id=lot.id,
            sequence_number=sequence_number,
            bidder_masked_name=bidder.masked_name,
            amount_cents=payload.amount_cents,
            created_at_iso=created_at_iso,
            previous_hash=previous_hash,
        )
        node_signature = compute_node_signature(
            lot_id=lot.id,
            sequence_number=sequence_number,
            pseudonym=bidder.masked_name,
            amount_cents=payload.amount_cents,
            created_at_iso=created_at_iso,
            previous_hash=previous_hash,
            current_hash=current_hash,
        )

        new_bid = Bid(
            lot_id=lot.id,
            user_id=bidder.id,
            bidder_masked_name=bidder.masked_name,
            sequence_number=sequence_number,
            amount_cents=payload.amount_cents,
            previous_hash=previous_hash,
            current_hash=current_hash,
            node_signature=node_signature,
            extension_triggered=extension_triggered,
            created_at=bid_created_at,
        )
        db.add(new_bid)

        previous_leader_id = lot.leader_user_id
        lot.status = "LIVE"
        lot.current_bid_cents = payload.amount_cents
        lot.leader_user_id = bidder.id
        lot.leader_masked_name = bidder.masked_name
        lot.bid_count = sequence_number
        lot.head_hash = current_hash
        lot.integrity_seal = build_lot_seal(lot)

        await db.commit()
        await db.refresh(new_bid)

        logger.info(
            "Lote #%s: lance #%d homologado (R$ %.2f por %s)",
            lot.lot_number,
            sequence_number,
            payload.amount_cents / 100,
            bidder.masked_name,
        )

        bid_payload = serialize_bid(new_bid, viewer_user_id=None).model_dump(mode="json")
        lot_summary = {
            "lot_id": str(lot.id),
            "lot_number": lot.lot_number,
            "title": lot.title,
            "current_bid_cents": lot.current_bid_cents,
            "bid_count": lot.bid_count,
            "leader_masked_name": lot.leader_masked_name,
            "lot_end_time": format_utc_iso(lot.end_time),
            "extension_count": lot.extension_count,
            "current_hash": lot.head_hash,
        }

    await ws_manager.broadcast_new_bid(lot.id, bid_payload, lot_summary)

    if extension_triggered:
        await ws_manager.broadcast_lot_extended(
            lot_id=lot.id,
            new_end_time=format_utc_iso(lot.end_time),
            extension_count=lot.extension_count,
        )

    if previous_leader_id and previous_leader_id != bidder.id:
        formatted_amount = (
            f"{payload.amount_cents / 100:,.2f}"
            .replace(",", "_")
            .replace(".", ",")
            .replace("_", ".")
        )
        outbid_notification = {
            "type": "NOTIFICATION",
            "event": "OUTBID",
            "lot_id": str(lot.id),
            "lot_number": lot.lot_number,
            "artwork_title": lot.title,
            "new_highest_bid_cents": payload.amount_cents,
            "message": f"Seu lance no Lote {lot.lot_number} ({lot.title}) foi superado por R$ {formatted_amount}!",
            "action_url": f"/lots/{lot.id}",
        }
        await ws_manager.send_user_notification(previous_leader_id, outbid_notification)

    return new_bid
