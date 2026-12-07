import hashlib
import secrets
from uuid import UUID

# Tamanho do token do public_code (E-6): 8 caracteres hexadecimais (32 bits,
# ~4,3 bilhões de valores). O formato era `LIC-XXXX` (4 hex, 65.536 valores,
# colisão provável a partir de ~256 usuários); agora é `LIC-XXXXXXXX`
# (12 caracteres no total, dentro do String(16) da coluna — sem migração).
# Para 1.000 cadastros, a chance de colisão é ~1 em 8.600.
PUBLIC_CODE_TOKEN_LENGTH = 8


def generate_public_code(user_id: str | UUID, role: str, salt: str = "") -> str:
    prefix = "LEI" if str(role).upper() == "AUCTIONEER" else "LIC"
    # Sem salt, o hash é só do user_id (determinístico e compatível com o
    # formato antigo: os 4 primeiros caracteres do novo token são o código
    # antigo). Com salt, o retry de cadastro gera um código diferente para
    # o mesmo user_id sem precisar trocar o id.
    material = str(user_id) if not salt else f"{user_id}:{salt}"
    token = hashlib.sha256(material.encode("utf-8")).hexdigest()[:PUBLIC_CODE_TOKEN_LENGTH].upper()
    return f"{prefix}-{token}"


def generate_public_code_salt() -> str:
    """Salt aleatório para o retry de cadastro em caso de colisão."""
    return secrets.token_hex(4)


def mask_name(full_name: str, public_code: str) -> str:
    cleaned = " ".join(full_name.strip().split())
    if not cleaned:
        return public_code

    parts = cleaned.split(" ")
    first = parts[0]
    last = parts[-1] if len(parts) > 1 else ""

    if len(first) <= 2:
        masked_first = f"{first[0]}*" if len(first) == 2 else f"{first}*"
    elif len(first) == 3:
        masked_first = f"{first[0]}*{first[-1]}"
    else:
        masked_first = f"{first[0]}***{first[-1]}"

    if last:
        masked_last = f"{last[0]}."
        return f"{public_code} ({masked_first} {masked_last})"

    return f"{public_code} ({masked_first})"
