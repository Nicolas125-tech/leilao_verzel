"""Boot sem migração aplicada falha (E-10).

O lifespan não cria mais o schema com `Base.metadata.create_all`: ele só
confirma que o banco está na revisão head do Alembic e falha o boot caso
contrário. Estes testes rodam o lifespan real contra um SQLite em memória
isolado (engine substituído via monkeypatch), sem tocar no banco da suíte
nem depender de Postgres.
"""

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.migrations import stamp_schema_at_alembic_head
from app.main import app, lifespan
from app.models.base import Base


def _isolated_engine() -> AsyncEngine:
    return create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )


async def _table_names(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as conn:
        return await conn.run_sync(
            lambda sync_conn: set(inspect(sync_conn).get_table_names())
        )


def _an_older_revision() -> str:
    backend_dir = Path(__file__).resolve().parent.parent
    config = Config()
    config.set_main_option("script_location", str(backend_dir / "alembic"))
    script = ScriptDirectory.from_config(config)
    heads = set(script.get_heads())
    older = [
        revision.revision
        for revision in script.walk_revisions()
        if revision.revision not in heads
    ]
    assert older, "cadeia de migrações sem revisão anterior ao head"
    return older[0]


@pytest.mark.asyncio
async def test_boot_fails_without_applied_migration(
    monkeypatch: pytest.MonkeyPatch,
):
    """Métrica do E-10: sem migração, o boot falha e nada é criado."""
    engine = _isolated_engine()
    monkeypatch.setattr("app.main.engine", engine)
    try:
        with pytest.raises(RuntimeError, match="alembic upgrade head"):
            async with lifespan(app):
                pass
        # O boot que falhou não criou o schema silenciosamente.
        tables = await _table_names(engine)
        assert "users" not in tables
        assert "lots" not in tables
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_boot_succeeds_when_schema_at_alembic_head(
    monkeypatch: pytest.MonkeyPatch,
):
    engine = _isolated_engine()
    monkeypatch.setattr("app.main.engine", engine)
    try:
        # Banco "migrado": tabelas presentes (create_all só no contexto do
        # teste, como no conftest) e revisão head registrada.
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(stamp_schema_at_alembic_head)
        async with lifespan(app):
            pass
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_boot_fails_when_migration_is_behind_head(
    monkeypatch: pytest.MonkeyPatch,
):
    engine = _isolated_engine()
    monkeypatch.setattr("app.main.engine", engine)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(stamp_schema_at_alembic_head)
            # Simula um banco parado numa revisão anterior ao head.
            await conn.execute(
                text("UPDATE alembic_version SET version_num = :revision"),
                {"revision": _an_older_revision()},
            )
        with pytest.raises(RuntimeError, match="fora do head do Alembic"):
            async with lifespan(app):
                pass
    finally:
        await engine.dispose()
