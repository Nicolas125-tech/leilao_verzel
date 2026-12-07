import uuid
from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class RefreshToken(Base, TimestampMixin):
    """Refresh token opaco (E-8).

    O valor bruto nunca é persistido: aqui fica só o hash SHA-256 do token
    (`token_hash`). Cada uso válido **rotaciona** o token: o registro antigo
    é marcado como revogado (com `replaced_by_id` apontando para o sucessor)
    e um novo registro é criado. Apresentar um token já rotacionado é sinal
    de roubo (o token vazou e foi usado por outra parte): nesse caso toda a
    família de refresh tokens do usuário é revogada (ver
    `services/refresh_tokens.py`).

    A revogação em massa também acontece na troca de senha, junto com o
    incremento de `User.token_version` — que invalida imediatamente até os
    access tokens de 30 minutos já emitidos.
    """

    __tablename__ = "refresh_tokens"

    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        index=True,
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    replaced_by_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey("refresh_tokens.id", ondelete="SET NULL"),
        nullable=True,
    )
