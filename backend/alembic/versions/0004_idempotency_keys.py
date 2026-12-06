"""idempotency_keys

Revision ID: 0004_idempotency_keys
Revises: 0003_hmac_audit_seal
Create Date: 2026-12-06

Tabela de idempotência de POSTs (F-6): guarda a resposta de cada lance e
depósito processado com `Idempotency-Key`, para o replay devolver a
resposta original em vez de executar a operação de novo.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_idempotency_keys"
down_revision: Union[str, None] = "0003_hmac_audit_seal"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if "idempotency_keys" not in inspector.get_table_names():
        op.create_table(
            "idempotency_keys",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("key", sa.String(length=64), nullable=False),
            sa.Column("user_id", sa.Uuid(), nullable=False),
            sa.Column("endpoint", sa.String(length=120), nullable=False),
            sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
            sa.Column("response_status", sa.Integer(), nullable=True),
            sa.Column("response_body", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("user_id", "key", name="uq_idempotency_user_key"),
        )

    existing_indexes = {
        idx["name"] for idx in inspector.get_indexes("idempotency_keys")
    }
    if "ix_idempotency_keys_user_id" not in existing_indexes:
        op.create_index(
            "ix_idempotency_keys_user_id",
            "idempotency_keys",
            ["user_id"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if "idempotency_keys" in inspector.get_table_names():
        existing_indexes = {
            idx["name"] for idx in inspector.get_indexes("idempotency_keys")
        }
        if "ix_idempotency_keys_user_id" in existing_indexes:
            op.drop_index("ix_idempotency_keys_user_id", table_name="idempotency_keys")
        op.drop_table("idempotency_keys")
