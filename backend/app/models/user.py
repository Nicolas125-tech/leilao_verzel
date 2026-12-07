import uuid
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.wallet import Wallet


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="BIDDER")
    public_code: Mapped[str] = mapped_column(String(16), unique=True, index=True, nullable=False)
    masked_name: Mapped[str] = mapped_column(String(80), nullable=False)
    # E-8: versão de revogação dos access tokens. O JWT carrega `ver` com
    # este valor (ver `core/security.py:create_access_token`) e `deps.py`
    # rejeita qualquer token cuja versão não bata com a do banco. A troca de
    # senha incrementa a versão, invalidando imediatamente todos os access
    # tokens já emitidos — sem esperar os 30 minutos de expiração e sem
    # precisar de blacklist.
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    wallet: Mapped["Wallet"] = relationship(
        "Wallet",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        lazy="selectin",
    )
