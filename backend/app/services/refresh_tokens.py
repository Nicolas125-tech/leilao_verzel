"""Emissão, rotação e revogação de refresh tokens (E-8).

O refresh token é opaco: o valor bruto só é devolvido ao cliente uma vez
(no login/cadastro/refresh/troca de senha) e no banco fica apenas o hash
SHA-256. Cada uso válido rotaciona o token — o antigo é revogado e um novo
é emitido — então um token roubado só vale até o dono legítimo usá-lo de
novo: na rotação seguinte o token roubado já está revogado.

Detecção de reuso: apresentar um token já revogado (rotacionado) indica
que ele foi copiado e usado por outra parte. Nesse caso toda a família de
refresh tokens do usuário é revogada e o cliente precisa logar de novo.

As funções só fazem `flush` — quem commita é o endpoint, para que
cadastro (usuário + carteira + refresh) e troca de senha (hash + versão +
revogação + novo par) continuem atômicos.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    REFRESH_TOKEN_EXPIRE_DAYS,
    create_refresh_token,
    hash_refresh_token,
)
from app.models.base import utc_now
from app.models.refresh_token import RefreshToken


class InvalidRefreshTokenError(Exception):
    """Refresh token desconhecido ou expirado."""


class RefreshTokenReuseError(Exception):
    """Refresh token já rotacionado foi apresentado de novo: possível roubo."""


def _ensure_aware(value: datetime) -> datetime:
    # O SQLite não guarda timezone: o valor volta naive e a comparação com
    # um aware levantaria TypeError. No Postgres o valor já vem aware.
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


async def issue_refresh_token(
    db: AsyncSession, user_id: UUID
) -> tuple[RefreshToken, str]:
    """Cria um refresh token para o usuário; devolve (registro, valor bruto)."""
    raw_token = create_refresh_token()
    record = RefreshToken(
        user_id=user_id,
        token_hash=hash_refresh_token(raw_token),
        expires_at=utc_now() + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS),
    )
    db.add(record)
    await db.flush()
    return record, raw_token


async def _find_by_raw_token(
    db: AsyncSession, raw_token: str
) -> RefreshToken | None:
    result = await db.execute(
        select(RefreshToken).where(
            RefreshToken.token_hash == hash_refresh_token(raw_token)
        )
    )
    return result.scalar_one_or_none()


async def rotate_refresh_token(
    db: AsyncSession, raw_token: str
) -> tuple[RefreshToken, str, UUID]:
    """Valida um refresh token, revoga-o e emite o sucessor.

    Devolve (novo registro, novo valor bruto, user_id). Levanta
    `RefreshTokenReuseError` quando o token apresentado já foi rotacionado —
    nesse caso a família inteira já foi revogada aqui dentro — ou
    `InvalidRefreshTokenError` quando ele é desconhecido ou expirado.
    """
    record = await _find_by_raw_token(db, raw_token)
    if record is None:
        raise InvalidRefreshTokenError("Refresh token desconhecido.")

    if record.revoked_at is not None:
        # Só a reapresentação de um token ROTACIONADO (trocado por um
        # sucessor) indica roubo: o token vazou e duas partes o usaram. Um
        # token apenas revogado (logout, troca de senha, revogação da
        # família) é só inválido — apresentá-lo de novo não é evidência de
        # roubo e não dispara outra revogação em massa.
        if record.replaced_by_id is not None:
            await revoke_all_refresh_tokens(db, record.user_id)
            raise RefreshTokenReuseError(
                "Refresh token já utilizado: sessão revogada por segurança."
            )
        raise InvalidRefreshTokenError("Refresh token revogado.")

    if _ensure_aware(record.expires_at) <= utc_now():
        raise InvalidRefreshTokenError("Refresh token expirado.")

    new_record, new_raw_token = await issue_refresh_token(db, record.user_id)
    record.revoked_at = utc_now()
    record.replaced_by_id = new_record.id
    await db.flush()
    return new_record, new_raw_token, record.user_id


async def revoke_refresh_token(db: AsyncSession, raw_token: str) -> bool:
    """Revoga um refresh token (logout). Idempotente: token desconhecido ou
    já revogado devolve False sem erro, para não revelar se ele existia."""
    record = await _find_by_raw_token(db, raw_token)
    if record is None or record.revoked_at is not None:
        return False
    record.revoked_at = utc_now()
    await db.flush()
    return True


async def revoke_all_refresh_tokens(db: AsyncSession, user_id: UUID) -> int:
    """Revoga todos os refresh tokens ativos do usuário (ex.: troca de
    senha). Devolve quantos foram revogados."""
    result = await db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=utc_now())
    )
    return result.rowcount or 0
