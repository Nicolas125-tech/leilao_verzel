"""Boot sem migração aplicada falha (E-10).

O lifespan não cria mais o schema com `Base.metadata.create_all`: ele só
confirma que o banco está na revisão head do Alembic e falha o boot caso
contrário. Estes testes rodam o lifespan real contra um SQLite isolado em
arquivo temporário (via monkeypatch de `settings.DATABASE_URL`, que é de
onde o lifespan monta o engine descartável da verificação), sem tocar no
banco da suíte nem depender de Postgres.
"""

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.core.migrations import stamp_schema_at_alembic_head
from app.main import app, lifespan
from app.models.base import Base


def _isolated_database_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> str:
    url = f"sqlite+aiosqlite:///{tmp_path}/boot-check.db"
    monkeypatch.setattr(settings, "DATABASE_URL", url)
    return url


async def _table_names(url: str) -> set[str]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return await conn.run_sync(
                lambda sync_conn: set(inspect(sync_conn).get_table_names())
            )
    finally:
        await engine.dispose()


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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Métrica do E-10: sem migração, o boot falha e nada é criado."""
    url = _isolated_database_url(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="alembic upgrade head"):
        async with lifespan(app):
            pass
    # O boot que falhou não criou o schema silenciosamente.
    tables = await _table_names(url)
    assert "users" not in tables
    assert "lots" not in tables


@pytest.mark.asyncio
async def test_boot_succeeds_when_schema_at_alembic_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    url = _isolated_database_url(tmp_path, monkeypatch)
    # Banco "migrado": tabelas presentes (create_all só no contexto do
    # teste, como no conftest) e revisão head registrada.
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(stamp_schema_at_alembic_head)
    finally:
        await engine.dispose()
    async with lifespan(app):
        pass


@pytest.mark.asyncio
async def test_boot_fails_when_migration_is_behind_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    url = _isolated_database_url(tmp_path, monkeypatch)
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(stamp_schema_at_alembic_head)
            # Simula um banco parado numa revisão anterior ao head.
            await conn.execute(
                text("UPDATE alembic_version SET version_num = :revision"),
                {"revision": _an_older_revision()},
            )
    finally:
        await engine.dispose()
    with pytest.raises(RuntimeError, match="fora do head do Alembic"):
        async with lifespan(app):
            pass
