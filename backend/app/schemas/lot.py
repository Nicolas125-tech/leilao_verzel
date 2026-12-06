from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, model_validator

from app.core.crypto import format_utc_iso
from app.schemas.bid import BidResponse

if TYPE_CHECKING:
    from app.models.lot import Bid, Lot


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class LotCreateRequest(BaseModel):
    external_artwork_id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=255)
    artist: str = Field(..., min_length=1, max_length=255)
    date_display: str = Field(default="Data Desconhecida", max_length=120)
    medium_display: str = Field(default="Técnica Mista", max_length=255)
    image_url: str = Field(..., min_length=1)
    attributes_json: dict[str, Any] = Field(default_factory=dict)
    starting_bid_cents: int = Field(..., gt=0)
    min_increment_cents: int = Field(..., gt=0)
    start_time: datetime
    end_time: datetime

    @model_validator(mode="after")
    def validate_time_window(self) -> "LotCreateRequest":
        start_utc = _to_utc(self.start_time)
        end_utc = _to_utc(self.end_time)
        if end_utc <= start_utc:
            raise ValueError("O horário de encerramento deve ser posterior ao horário de início.")
        self.start_time = start_utc
        self.end_time = end_utc
        return self


class CertificateSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    receipt_code: str
    lot_id: UUID
    winner_masked_name: str
    final_amount_cents: int
    final_bid_hash: str
    receipt_signature: str
    settled_at: datetime

    # O plugin do pydantic não ensina o mypy sobre @computed_field acima de
    # @property (ordem exigida pelo pydantic v2); o decorador está correto.
    @computed_field  # type: ignore[prop-decorator]
    @property
    def settled_at_iso(self) -> str:
        return format_utc_iso(self.settled_at)


class LotResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    lot_number: int
    external_artwork_id: str
    title: str
    artist: str
    date_display: str
    medium_display: str
    image_url: str
    attributes_json: dict[str, Any]
    starting_bid_cents: int
    min_increment_cents: int
    current_bid_cents: int | None = None
    leader_masked_name: str | None = None
    start_time: datetime
    end_time: datetime
    original_end_time: datetime
    extension_count: int
    status: str
    bid_count: int
    head_hash: str
    cancelled_at: datetime | None = None
    settled_at: datetime | None = None
    created_at: datetime
    certificate: CertificateSummaryResponse | None = None
    bids: list[BidResponse] = Field(default_factory=list)
    is_user_leading: bool = False
    has_user_participated: bool = False


def serialize_bid(bid: "Bid", viewer_user_id: UUID | None = None) -> BidResponse:
    resp = BidResponse.model_validate(bid)
    if viewer_user_id is not None:
        resp.is_own_bid = (bid.user_id == viewer_user_id)
    return resp


def serialize_lot(lot: "Lot", viewer_user_id: UUID | None = None) -> LotResponse:
    resp = LotResponse.model_validate(lot)
    if viewer_user_id is not None:
        for serialized_bid, raw_bid in zip(resp.bids, lot.bids or [], strict=True):
            serialized_bid.is_own_bid = (raw_bid.user_id == viewer_user_id)
        resp.is_user_leading = bool(
            lot.leader_user_id is not None and lot.leader_user_id == viewer_user_id
        )
        resp.has_user_participated = any(b.is_own_bid for b in resp.bids)
    return resp


class PublicReceiptResponse(BaseModel):
    receipt_code: str
    lot_id: UUID
    lot_number: int
    title: str
    artist: str
    date_display: str
    medium_display: str
    image_url: str
    attributes_json: dict[str, Any]
    winner_masked_name: str
    final_amount_cents: int
    final_bid_hash: str
    receipt_signature: str
    settled_at: datetime
    settled_at_iso: str
    is_signature_valid: bool


class ParticipatedLotItem(BaseModel):
    lot: LotResponse
    my_highest_bid_cents: int
    user_bid_status: str


class BidderBidsAndWinsResponse(BaseModel):
    participated_lots: list[ParticipatedLotItem]
    won_lots: list[LotResponse]


class AuctioneerDashboardResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    total_revenue_cents: int
    settled_with_winner_count: int
    active_lots_count: int
    lots: list[LotResponse]


class DisputeCounts(BaseModel):
    in_dispute: int
    won: int
    lost: int


class DisputeItem(BaseModel):
    lot_id: UUID
    lot_number: int
    artwork_title: str
    artwork_artist: str
    artwork_image_url: str
    user_highest_bid_cents: int
    user_bid_count: int
    current_bid_cents: int
    ends_at_iso: str
    time_remaining_formatted: str
    status: str
    leader_pseudonym: str
    is_user_winning: bool


class MyDisputesResponse(BaseModel):
    counts: DisputeCounts
    items: list[DisputeItem]
