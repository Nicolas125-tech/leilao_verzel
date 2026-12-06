"""lot_seal_v3

Revision ID: 0005_lot_seal_v3
Revises: 0004_idempotency_keys
Create Date: 2026-12-06

Re-selagem para o selo v3 (E-4): o selo passa a cobrir title, artist,
image_url, starting_bid_cents, min_increment_cents, start_time e status, e
o hash dos lances passa a usar o nome mascarado armazenado em vez do
pseudônimo recomputado. Reaproveita rechain_and_seal_legacy_data, que
re-encadeia os lances, atualiza head_hash/bid_count/selo e re-assina os
recibos — o mesmo padrão da migração 0003.

ATENÇÃO À ORDEM DE MERGE: esta revisão depende de 0004_idempotency_keys
(PR #69). Se este PR for mergeado antes do #69, o `alembic upgrade head`
falha com a revisão 0004 ausente — mergear o #69 primeiro.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from app.core.config import settings
from app.core.migration_helpers import rechain_and_seal_legacy_data

revision: str = "0005_lot_seal_v3"
down_revision: Union[str, None] = "0004_idempotency_keys"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    rechain_and_seal_legacy_data(bind, secret=settings.HMAC_SECRET_KEY, version="v3")


def downgrade() -> None:
    bind = op.get_bind()
    rechain_and_seal_legacy_data(bind, secret=settings.HMAC_SECRET_KEY, version="v2")
