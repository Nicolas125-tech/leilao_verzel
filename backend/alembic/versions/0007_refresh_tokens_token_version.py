"""refresh_tokens_and_token_version

Revision ID: 0007_refresh_tokens
Revises: 0005_lot_seal_v3
Create Date: 2026-12-06

Refresh token com rotação/revogação + versão de revogação do access token
(E-8): cria a tabela `refresh_tokens` (só o hash SHA-256 do token opaco é
persistido) e adiciona `users.token_version`, incrementado na troca de
senha para invalidar imediatamente todos os access tokens já emitidos.

O id da revisão é curto de propósito (`0007_refresh_tokens`): a coluna
`alembic_version.version_num` é `varchar(32)` e um id maior quebra o
`alembic upgrade head` com `value too long` — o mesmo motivo do
encurtamento da 0003 no PR #64.

ATENÇÃO À ORDEM DE MERGE: esta revisão depende de 0005_lot_seal_v3. O PR
#75 (ainda não mergeado) criou a revisão 0006_lot_number_sequence, também
sobre a 0005. Se o #75 for mergeado antes deste PR, o `alembic upgrade
head` passa a ter duas cabeças e esta migração precisa ser rebaseada
(`down_revision = "0006_lot_number_sequence"`); se este PR for mergeado
antes, é o #75 que precisa do rebase.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_refresh_tokens"
down_revision: Union[str, None] = "0005_lot_seal_v3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    user_columns = {c["name"] for c in inspector.get_columns("users")}
    if "token_version" not in user_columns:
        op.add_column(
            "users",
            sa.Column("token_version", sa.Integer(), nullable=False, server_default="0"),
        )
        # O server_default garante o valor para as linhas existentes; o
        # modelo passa a preencher o default no Python a partir daqui.
        op.alter_column("users", "token_version", server_default=None)

    if "refresh_tokens" not in inspector.get_table_names():
        op.create_table(
            "refresh_tokens",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("user_id", sa.Uuid(), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("replaced_by_id", sa.Uuid(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(
                ["replaced_by_id"], ["refresh_tokens.id"], ondelete="SET NULL"
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("token_hash", name="uq_refresh_tokens_token_hash"),
        )

    existing_indexes = {
        idx["name"] for idx in inspector.get_indexes("refresh_tokens")
    }
    if "ix_refresh_tokens_user_id" not in existing_indexes:
        op.create_index(
            "ix_refresh_tokens_user_id",
            "refresh_tokens",
            ["user_id"],
            unique=False,
        )
    if "ix_refresh_tokens_token_hash" not in existing_indexes:
        op.create_index(
            "ix_refresh_tokens_token_hash",
            "refresh_tokens",
            ["token_hash"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if "refresh_tokens" in inspector.get_table_names():
        existing_indexes = {
            idx["name"] for idx in inspector.get_indexes("refresh_tokens")
        }
        if "ix_refresh_tokens_token_hash" in existing_indexes:
            op.drop_index("ix_refresh_tokens_token_hash", table_name="refresh_tokens")
        if "ix_refresh_tokens_user_id" in existing_indexes:
            op.drop_index("ix_refresh_tokens_user_id", table_name="refresh_tokens")
        op.drop_table("refresh_tokens")

    user_columns = {c["name"] for c in inspector.get_columns("users")}
    if "token_version" in user_columns:
        op.drop_column("users", "token_version")
