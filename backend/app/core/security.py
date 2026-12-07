import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import bcrypt
import jwt

from app.core.config import settings

ALGORITHM = "HS256"
# E-8: o access token durava 7 dias sem nenhuma revogação. Agora dura 30
# minutos (dentro da faixa de 15–60 min da auditoria); a sessão longa vive
# no refresh token (7 dias), que é rotacionado e revogável.
ACCESS_TOKEN_EXPIRE_MINUTES = 30
REFRESH_TOKEN_EXPIRE_DAYS = 7


def hash_password(password: str) -> str:
    pwd_bytes = password.encode("utf-8")
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pwd_bytes, salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            hashed_password.encode("utf-8"),
        )
    except ValueError:
        return False


def create_access_token(
    user_id: str | UUID,
    role: str,
    expires_delta: timedelta | None = None,
    token_version: int = 0,
) -> str:
    if expires_delta:
        expire = datetime.now(UTC) + expires_delta
    else:
        expire = datetime.now(UTC) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)

    to_encode = {
        "sub": str(user_id),
        "role": role,
        "exp": expire,
        "iat": datetime.now(UTC),
        # E-8: `jti` identifica o token; `ver` é a versão de revogação do
        # usuário (User.token_version). A troca de senha incrementa a versão
        # e todos os access tokens anteriores passam a ser rejeitados em
        # deps.py, sem precisar de blacklist. Tokens emitidos antes desta
        # mudança não trazem `ver` e são tratados como versão 0.
        "jti": secrets.token_hex(16),
        "ver": int(token_version),
    }
    encoded_jwt = jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def decode_access_token(token: str) -> dict | None:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[ALGORITHM])
        return payload
    except jwt.PyJWTError:
        return None


def create_refresh_token() -> str:
    """Gera um refresh token opaco (E-8).

    O valor bruto só existe na resposta ao cliente e nunca é persistido:
    no banco fica só o hash SHA-256 (ver `hash_refresh_token`). São 48
    bytes aleatórios (~384 bits), impraticáveis de adivinhar.
    """
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
