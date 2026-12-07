"""Verificação do estado das migrações Alembic no boot (E-10).

O schema é controlado exclusivamente pelo Alembic: o `alembic upgrade head`
roda antes do uvicorn (CMD do backend/Dockerfile). O lifespan não cria
tabela nenhuma — ele só confirma que o banco está na revisão head e falha
o boot caso contrário, em vez de mascarar uma migração ausente criando o
schema por fora das revisões com `Base.metadata.create_all`.
"""

from pathlib import Path

from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Connection

# app/core/migrations.py -> parents[2] é o diretório backend/, onde ficam
# o alembic.ini e a pasta alembic/ com as revisões.
_BACKEND_DIR = Path(__file__).resolve().parents[2]


def _script_directory() -> ScriptDirectory:
    config = Config()
    # script_location absoluto: o alembic.ini usa caminho relativo
    # ("alembic"), que o Alembic resolve a partir do CWD — e o CWD varia
    # entre o container (WORKDIR=/app), a raiz do repo (CI) e execuções
    # locais do uvicorn. A partir deste arquivo, o caminho é sempre o mesmo.
    config.set_main_option("script_location", str(_BACKEND_DIR / "alembic"))
    return ScriptDirectory.from_config(config)


def _single_head(script: ScriptDirectory) -> str:
    heads = script.get_heads()
    if len(heads) != 1:
        raise RuntimeError(
            "Cadeia de migrações Alembic sem um único head "
            f"(heads encontrados: {list(heads)!r}). Resolva a divergência "
            "de revisões antes de iniciar a API."
        )
    return heads[0]


def assert_schema_at_alembic_head(connection: Connection) -> str:
    """Falha se o banco não estiver na revisão head do Alembic.

    Sem tabela `alembic_version` (migração nunca aplicada), com revisão
    atrasada ou desconhecida, o boot para com erro claro em vez de criar
    o schema silenciosamente. Pensado para rodar via `conn.run_sync` no
    lifespan, sobre a conexão síncrona do engine assíncrono. Retorna a
    revisão head verificada, para o boot poder registrá-la no log.
    """
    script = _script_directory()
    head = _single_head(script)
    current = MigrationContext.configure(connection).get_current_revision()
    if current != head:
        raise RuntimeError(
            "Schema do banco fora do head do Alembic "
            f"(revisão atual: {current!r}, head esperado: {head!r}). "
            "Aplique as migrações com `alembic upgrade head` antes de "
            "iniciar a API; o schema só muda via Alembic."
        )
    return head


def stamp_schema_at_alembic_head(connection: Connection) -> None:
    """Registra o head atual na `alembic_version`, sem rodar DDL.

    Usado apenas pelo reset manual de desenvolvimento
    (`python -m app.seed --reset`), que recria as tabelas a partir dos
    modelos: sem o stamp, o banco resetado ficaria sem a revisão
    registrada (ou com uma antiga) e o próximo boot falharia na
    verificação do lifespan.
    """
    script = _script_directory()
    head = _single_head(script)
    MigrationContext.configure(connection).stamp(script, head)
