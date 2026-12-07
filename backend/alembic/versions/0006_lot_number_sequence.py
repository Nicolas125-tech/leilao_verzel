"""lot_number_sequence

Revision ID: 0006_lot_number_sequence
Revises: 0005_lot_seal_v3
Create Date: 2026-12-06

Sequence do Postgres para lot_number (E-5): o número do lote passa a vir
de ``nextval('lot_number_seq')`` — atômico no banco — em vez do
``SELECT MAX(lot_number) + 1`` sem lock, que falhava com IntegrityError
(500) na criação concorrente de lotes.

A sequence começa em 101 (mesma base do MAX + 1 anterior) e é alinhada
com ``MAX(lot_number) + 1`` dos dados existentes, para nunca colidir com
os lotes do seed (101–105) nem com lotes criados antes da migração.
A coluna também ganha o default ``nextval(...)``, para inserções fora do
serviço (SQL direto, seed futuro) receberem número sem passar pelo
``MAX + 1``.

Em bancos sem PostgreSQL (ex.: SQLite local) a migração não faz nada:
não há sequence fora do Postgres e o código usa o fallback MAX + 1.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_lot_number_sequence"
down_revision: Union[str, None] = "0005_lot_seal_v3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.execute(sa.text("CREATE SEQUENCE IF NOT EXISTS lot_number_seq START WITH 101"))
    # setval(..., is_called=true): o próximo nextval devolve MAX + 1.
    op.execute(
        sa.text(
            "SELECT setval('lot_number_seq', "
            "GREATEST(COALESCE((SELECT MAX(lot_number) FROM lots), 100), 100))"
        )
    )
    op.alter_column(
        "lots",
        "lot_number",
        server_default=sa.text("nextval('lot_number_seq'::regclass)"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.alter_column("lots", "lot_number", server_default=None)
    op.execute(sa.text("DROP SEQUENCE IF EXISTS lot_number_seq"))
