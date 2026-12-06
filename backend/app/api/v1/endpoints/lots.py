from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_current_user, require_auctioneer, require_bidder
from app.core.database import get_db
from app.core.rate_limit import rate_limiter
from app.models.user import User
from app.schemas.audit import AuditChainResponse
from app.schemas.bid import BidCreateRequest, BidResponse
from app.schemas.lot import (
    LotCreateRequest,
    LotResponse,
    MyDisputesResponse,
    serialize_bid,
    serialize_lot,
)
from app.services.audit import audit_lot_bid_chain
from app.services.bidding import place_bid
from app.services.idempotency import (
    acquire_idempotency_key,
    complete_idempotency_key,
    compute_request_fingerprint,
    release_idempotency_key,
)
from app.services.lots import (
    cancel_lot,
    create_lot,
    get_lot_by_id,
    get_my_disputes,
    list_public_lots,
)

router = APIRouter(prefix="/lots", tags=["lots"])


@router.post("", response_model=LotResponse, status_code=status.HTTP_201_CREATED)
async def create_new_lot(
    payload: LotCreateRequest,
    current_user: User = Depends(require_auctioneer),
    db: AsyncSession = Depends(get_db),
):
    lot = await create_lot(db=db, auctioneer=current_user, payload=payload)
    return serialize_lot(lot, current_user.id)


@router.get("", response_model=list[LotResponse])
async def get_public_lots(
    status: str | None = Query(default=None, description="Filtro por status: LIVE, SCHEDULED, ENDED"),
    q: str | None = Query(default=None, description="Busca por título, artista ou técnica"),
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    lots = await list_public_lots(db=db, status_filter=status, query_text=q)
    viewer_id = current_user.id if current_user else None
    return [serialize_lot(item, viewer_id) for item in lots]


@router.get("/my-disputes", response_model=MyDisputesResponse)
async def get_current_user_disputes(
    current_user: User = Depends(require_bidder),
    db: AsyncSession = Depends(get_db),
) -> MyDisputesResponse:
    return await get_my_disputes(db=db, bidder=current_user)


@router.get("/{lot_id}", response_model=LotResponse)
async def get_lot_detail(
    lot_id: UUID,
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    lot = await get_lot_by_id(db=db, lot_id=lot_id)
    viewer_id = current_user.id if current_user else None
    return serialize_lot(lot, viewer_id)


@router.post("/{lot_id}/cancel", response_model=LotResponse)
async def cancel_existing_lot(
    lot_id: UUID,
    current_user: User = Depends(require_auctioneer),
    db: AsyncSession = Depends(get_db),
):
    lot = await cancel_lot(db=db, auctioneer=current_user, lot_id=lot_id)
    return serialize_lot(lot, current_user.id)


@router.post("/{lot_id}/bids", response_model=BidResponse, status_code=status.HTTP_201_CREATED)
async def submit_bid(
    lot_id: UUID,
    payload: BidCreateRequest,
    current_user: User = Depends(require_bidder),
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None),
):
    # A verificação da chave vem antes do rate limit (F-6): um replay não
    # consome o orçamento de lances do usuário.
    claim = None
    if idempotency_key:
        endpoint = f"POST /lots/{lot_id}/bids"
        fingerprint = compute_request_fingerprint(
            endpoint,
            {"lot_id": str(lot_id), "amount_cents": payload.amount_cents},
        )
        acquired = await acquire_idempotency_key(
            db,
            user_id=current_user.id,
            key=idempotency_key,
            endpoint=endpoint,
            fingerprint=fingerprint,
        )
        if isinstance(acquired, JSONResponse):
            return acquired
        claim = acquired

    rate_limiter.check(
        key=f"bids:{current_user.id}",
        max_requests=30,
        window_seconds=60,
        detail="Limite de lances excedido (máximo de 30 por minuto). Aguarde antes de enviar uma nova oferta.",
    )
    try:
        bid = await place_bid(db=db, bidder=current_user, lot_id=lot_id, payload=payload)
    except Exception:
        # Qualquer falha libera a reserva, para não deixar a chave presa
        # em "em andamento" e bloquear um retry legítimo.
        if claim is not None:
            await release_idempotency_key(db, claim)
        raise
    response = serialize_bid(bid, current_user.id)
    if claim is not None:
        await complete_idempotency_key(
            db,
            claim,
            response_status=status.HTTP_201_CREATED,
            response_body=response.model_dump(mode="json"),
        )
    return response


@router.get("/{lot_id}/audit", response_model=AuditChainResponse)
async def get_lot_audit_chain(
    lot_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> AuditChainResponse:
    return await audit_lot_bid_chain(db=db, lot_id=lot_id)
