"""Idempotência de POSTs (F-6).

O cliente envia um `Idempotency-Key` único por operação (o frontend gera um
UUID por chamada em `apiRequest`). O fluxo é:

1. `acquire_idempotency_key` reserva a chave antes de executar a operação.
   Se a chave já foi usada com o mesmo fingerprint, devolve a resposta
   armazenada em vez de executar de novo. Se foi usada com outro
   fingerprint, ou a requisição original ainda está em andamento, levanta
   409. A reserva é um `INSERT` com unique constraint em (user_id, key), o
   que fecha a janela de corrida entre duas requisições simultâneas.
2. A operação executa normalmente.
3. `complete_idempotency_key` grava status + corpo da resposta na reserva.
4. Se a operação falha, `release_idempotency_key` remove a reserva, para
   não bloquear um retry legítimo com a mesma chave.
"""

import hashlib
import json
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.idempotency import IdempotencyKey


def compute_request_fingerprint(endpoint: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"endpoint": endpoint, "payload": payload},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def _find_record(
    db: AsyncSession,
    user_id: UUID,
    key: str,
) -> IdempotencyKey | None:
    result = await db.execute(
        select(IdempotencyKey).where(
            IdempotencyKey.user_id == user_id,
            IdempotencyKey.key == key,
        )
    )
    return result.scalar_one_or_none()


async def acquire_idempotency_key(
    db: AsyncSession,
    *,
    user_id: UUID,
    key: str,
    endpoint: str,
    fingerprint: str,
) -> IdempotencyKey | JSONResponse:
    existing = await _find_record(db, user_id, key)
    if existing is not None:
        return _replay_or_conflict(existing, endpoint, fingerprint)

    record = IdempotencyKey(
        user_id=user_id,
        key=key,
        endpoint=endpoint,
        request_fingerprint=fingerprint,
    )
    db.add(record)
    try:
        await db.commit()
    except IntegrityError:
        # Corrida: outra requisição com a mesma chave venceu a reserva.
        await db.rollback()
        existing = await _find_record(db, user_id, key)
        if existing is not None:
            return _replay_or_conflict(existing, endpoint, fingerprint)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Requisição com esta Idempotency-Key já está em andamento.",
        )
    await db.refresh(record)
    return record


def _replay_or_conflict(
    existing: IdempotencyKey,
    endpoint: str,
    fingerprint: str,
) -> JSONResponse:
    if (
        existing.endpoint != endpoint
        or existing.request_fingerprint != fingerprint
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency-Key já utilizada com outra requisição.",
        )
    if existing.response_status is None or existing.response_body is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Requisição com esta Idempotency-Key já está em andamento.",
        )
    return JSONResponse(
        status_code=existing.response_status,
        content=json.loads(existing.response_body),
    )


async def complete_idempotency_key(
    db: AsyncSession,
    record: IdempotencyKey,
    *,
    response_status: int,
    response_body: dict[str, Any],
) -> None:
    record.response_status = response_status
    record.response_body = json.dumps(response_body, default=str)
    await db.commit()


async def release_idempotency_key(
    db: AsyncSession,
    record: IdempotencyKey,
) -> None:
    await db.delete(record)
    await db.commit()
