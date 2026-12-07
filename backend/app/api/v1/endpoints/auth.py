import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.privacy import generate_public_code, generate_public_code_salt, mask_name
from app.core.rate_limit import get_client_ip, rate_limiter
from app.core.security import create_access_token, hash_password, verify_password
from app.models.user import User
from app.models.wallet import Wallet
from app.schemas.auth import (
    ChangePasswordRequest,
    MessageResponse,
    RefreshRequest,
    RefreshResponse,
    TokenResponse,
    UserLoginRequest,
    UserRegisterRequest,
    UserResponse,
)
from app.services.refresh_tokens import (
    InvalidRefreshTokenError,
    RefreshTokenReuseError,
    issue_refresh_token,
    revoke_all_refresh_tokens,
    revoke_refresh_token,
    rotate_refresh_token,
)

router = APIRouter(prefix="/auth", tags=["auth"])

# Tentativas de cadastro antes de desistir por colisão de public_code (E-6).
# Com token de 8 hex, a colisão em si já é raríssima (~1 em 8.600 para 1.000
# cadastros); o retry existe para o resíduo e para corrida entre cadastros.
MAX_PUBLIC_CODE_ATTEMPTS = 5


def _is_public_code_collision(exc: IntegrityError) -> bool:
    """True quando o IntegrityError é da UNIQUE de public_code.

    A mensagem do Postgres cita o índice (`ix_users_public_code`) e a do
    SQLite cita a coluna (`users.public_code`); ambas contêm "public_code".
    Qualquer outro IntegrityError (ex.: e-mail em corrida com outro
    cadastro) não é colisão de código e não entra no retry — sobe
    imediatamente, como antes.
    """
    message = str(getattr(exc, "orig", exc)).lower()
    return "public_code" in message


async def _issue_token_pair(
    db: AsyncSession, user: User, *, token_version: int | None = None
) -> tuple[str, str]:
    """Emite um par (access, refresh) para o usuário (E-8).

    O access token carrega `ver` = versão de revogação do usuário; o
    refresh token é opaco, vale 7 dias e é rotacionado a cada uso. Só faz
    `flush` — quem commita é o endpoint.
    """
    version = user.token_version if token_version is None else token_version
    access_token = create_access_token(
        user_id=user.id, role=user.role, token_version=version
    )
    _, refresh_token = await issue_refresh_token(db, user.id)
    return access_token, refresh_token


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: UserRegisterRequest,
    db: AsyncSession = Depends(get_db),
):
    if payload.role != "BIDDER":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="O cadastro público está disponível apenas para licitantes (BIDDER).",
        )

    existing_user_query = await db.execute(select(User).where(User.email == payload.email))
    if existing_user_query.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Já existe um usuário cadastrado com este e-mail.",
        )

    user_id = uuid.uuid4()
    hashed_pwd = hash_password(payload.password)

    # E-6: o public_code é único no banco; em colisão (ou corrida entre dois
    # cadastros), faz rollback e tenta de novo com um salt aleatório, que
    # gera um código diferente para o mesmo user_id. Esgotadas as
    # tentativas, o erro original é re-levantado (comportamento anterior).
    new_user: User | None = None
    for attempt in range(MAX_PUBLIC_CODE_ATTEMPTS):
        salt = "" if attempt == 0 else generate_public_code_salt()
        public_code = generate_public_code(user_id, "BIDDER", salt=salt)
        masked = mask_name(payload.name, public_code)

        new_user = User(
            id=user_id,
            name=payload.name,
            email=payload.email,
            password_hash=hashed_pwd,
            role="BIDDER",
            public_code=public_code,
            masked_name=masked,
        )
        new_wallet = Wallet(
            user_id=user_id,
            total_balance_cents=0,
            committed_balance_cents=0,
        )

        db.add(new_user)
        db.add(new_wallet)
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if _is_public_code_collision(exc) and attempt < MAX_PUBLIC_CODE_ATTEMPTS - 1:
                continue
            raise
        break

    assert new_user is not None
    await db.refresh(new_user)

    access_token, refresh_token = await _issue_token_pair(db, new_user)
    await db.commit()
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        user=UserResponse.model_validate(new_user),
    )


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: UserLoginRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    client_ip = get_client_ip(request)
    normalized_email = payload.email.lower().strip()
    rate_key = f"login_failed:{client_ip}:{normalized_email}"

    rate_limiter.check_limit_exceeded(
        key=rate_key,
        max_requests=10,
        window_seconds=900,
        detail="Muitas tentativas inválidas de autenticação. Por segurança, tente novamente em alguns minutos.",
    )

    result = await db.execute(select(User).where(User.email == payload.email))
    user = result.scalar_one_or_none()

    if not user or not verify_password(payload.password, user.password_hash):
        rate_limiter.record(rate_key, window_seconds=900)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="E-mail ou senha incorretos.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    rate_limiter.reset(rate_key)
    access_token, refresh_token = await _issue_token_pair(db, user)
    await db.commit()
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        user=UserResponse.model_validate(user),
    )


@router.post("/refresh", response_model=RefreshResponse)
async def refresh(
    payload: RefreshRequest,
    db: AsyncSession = Depends(get_db),
):
    """Troca um refresh token válido por um par novo (E-8: rotação).

    O token apresentado é revogado e não vale mais: usá-lo de novo é tratado
    como reuso (possível roubo) e revoga todos os refresh tokens do usuário.
    """
    try:
        _, new_refresh_token, user_id = await rotate_refresh_token(
            db, payload.refresh_token
        )
    except RefreshTokenReuseError:
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token reutilizado: sessão revogada por segurança. Faça login novamente.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except InvalidRefreshTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token inválido ou expirado.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuário não encontrado.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    access_token = create_access_token(
        user_id=user.id, role=user.role, token_version=user.token_version
    )
    await db.commit()
    return RefreshResponse(
        access_token=access_token,
        refresh_token=new_refresh_token,
        token_type="bearer",
    )


@router.post("/logout", response_model=MessageResponse)
async def logout(
    payload: RefreshRequest,
    db: AsyncSession = Depends(get_db),
):
    """Revoga um refresh token (E-8). Idempotente: token desconhecido ou já
    revogado também responde 200, para não revelar se ele existia."""
    await revoke_refresh_token(db, payload.refresh_token)
    await db.commit()
    return MessageResponse(detail="Sessão encerrada.")


@router.post("/change-password", response_model=TokenResponse)
async def change_password(
    payload: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Troca a senha do usuário autenticado (E-8: métrica da issue).

    Além de trocar o hash, incrementa `User.token_version` — o que rejeita
    imediatamente todos os access tokens já emitidos (o `ver` deles não
    bate mais com o do banco, ver `api/deps.py`) — e revoga todos os
    refresh tokens. A resposta traz um par novo, então a sessão de quem
    trocou a própria senha continua válida; as outras sessões e dispositivos
    são desconectados e precisam logar de novo.
    """
    if not verify_password(payload.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Senha atual incorreta.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A nova senha deve ser diferente da atual.",
        )

    new_version = (current_user.token_version or 0) + 1
    current_user.password_hash = hash_password(payload.new_password)
    current_user.token_version = new_version
    await revoke_all_refresh_tokens(db, current_user.id)
    access_token, refresh_token = await _issue_token_pair(
        db, current_user, token_version=new_version
    )
    await db.commit()
    await db.refresh(current_user)
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        user=UserResponse.model_validate(current_user),
    )


@router.get("/me", response_model=UserResponse)
async def get_me(
    current_user: User = Depends(get_current_user),
):
    return UserResponse.model_validate(current_user)
