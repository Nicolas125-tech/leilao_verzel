import uuid
from uuid import UUID

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class IdempotencyKey(Base, TimestampMixin):
    """Registro de uma requisição POST já processada (F-6).

    A chave vem do cabeçalho `Idempotency-Key` enviado pelo cliente. A
    mesma chave com o mesmo fingerprint devolve a resposta armazenada em vez
    de executar a operação de novo; a mesma chave com outro fingerprint é
    rejeitada com 409. `response_status`/`response_body` nulos significam
    que a requisição ainda está em andamento (a chave já foi reservada).
    """

    __tablename__ = "idempotency_keys"

    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )
    key: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    endpoint: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )
    request_fingerprint: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    response_status: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    response_body: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint("user_id", "key", name="uq_idempotency_user_key"),
    )
