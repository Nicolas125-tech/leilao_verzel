import asyncio
import logging
import time
from contextlib import asynccontextmanager, suppress
from uuid import UUID

from fastapi import Depends, FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.database import AsyncSessionLocal, get_db
from app.core.migrations import assert_schema_at_alembic_head
from app.models import (
    idempotency,  # noqa: F401
    lot,  # noqa: F401
    refresh_token,  # noqa: F401  (E-8: tabela refresh_tokens no create_all)
    user,  # noqa: F401
    wallet,  # noqa: F401
)
from app.models.base import utc_now
from app.services.settlement import settle_expired_lots
from app.services.websocket import router as ws_router
from app.services.websocket import ws_manager

logger = logging.getLogger("verzel.auction.api")


async def settlement_background_worker(interval_seconds: int = 15):
    logger.info("Worker autônomo de liquidação em background iniciado (ciclo: %ds)", interval_seconds)
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            async with AsyncSessionLocal() as session:
                settled_count = await settle_expired_lots(session)
                if settled_count > 0:
                    logger.info("Liquidação em background finalizou %d lote(s) vencido(s)", settled_count)
        except asyncio.CancelledError:
            logger.info("Worker de liquidação em background encerrado")
            break
        except Exception as exc:
            logger.error("Falha no ciclo do worker autônomo de liquidação: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # As chaves JWT/HMAC já são validadas na criação de `settings` (import
    # de app.core.config): sem elas, ou com menos de 32 caracteres, o boot
    # falha antes mesmo de chegar aqui.
    logger.info("Iniciando motor de pregão Verzel no ambiente: %s", settings.ENVIRONMENT)
    # O schema é controlado só pelo Alembic: o `alembic upgrade head` roda
    # antes do uvicorn (CMD do backend/Dockerfile). Sem create_all aqui:
    # se o banco não estiver na revisão head, o boot falha com erro claro
    # em vez de criar tabelas por fora das migrações e mascarar uma
    # migração ausente ou fora de ordem (E-10).
    # A verificação usa um engine descartável (NullPool), não o pool da
    # aplicação: é uma conexão única de boot, e assim o lifespan não
    # depende de conexões do pool criadas em outro event loop — o pool
    # asyncpg é preso ao loop em que a conexão nasceu, e o lifespan pode
    # rodar em loop diferente do das requisições (ex.: TestClient).
    check_engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with check_engine.begin() as conn:
            schema_head = await conn.run_sync(assert_schema_at_alembic_head)
    finally:
        await check_engine.dispose()
    logger.info("Schema verificado no head do Alembic: %s", schema_head)
    worker_task = asyncio.create_task(settlement_background_worker(interval_seconds=15))
    app.state.settlement_worker_task = worker_task
    try:
        yield
    finally:
        worker_task.cancel()
        with suppress(asyncio.CancelledError):
            await worker_task
        logger.info("Encerrando serviços da Casa de Leilões Verzel")


app = FastAPI(
    title="Casa de Leilões Verzel API",
    version="0.1.0",
    description="API para pregão de arte em tempo real com liquidação atômica e auditoria criptográfica",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_origin_regex=r"^https:\/\/.*\.vercel\.app$|^http:\/\/localhost(:\d+)?$|^http:\/\/127\.0\.0\.1(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Process-Time"],
)


@app.middleware("http")
async def track_response_latency(request: Request, call_next):
    started_at = time.perf_counter()
    response: Response = await call_next(request)
    elapsed_ms = (time.perf_counter() - started_at) * 1000
    response.headers["X-Process-Time"] = f"{elapsed_ms:.2f}ms"
    return response


app.include_router(api_router)
app.include_router(ws_router)


@app.websocket("/ws/lots/{lot_id}")
@app.websocket("/api/v1/ws/lots/{lot_id}")
async def stream_auction_lot_bids(websocket: WebSocket, lot_id: UUID):
    await ws_manager.connect(lot_id, websocket)
    logger.info("Sessão WebSocket conectada para o lote %s", lot_id)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        logger.info("Sessão WebSocket finalizada para o lote %s", lot_id)
        ws_manager.disconnect(lot_id, websocket)
    except (ConnectionError, RuntimeError) as exc:
        logger.warning("Falha de conexão WebSocket no lote %s: %s", lot_id, exc)
        ws_manager.disconnect(lot_id, websocket)


@app.get("/")
async def root():
    return {
        "service": "Casa de Leilões Verzel API",
        "version": "0.1.0",
        "status": "online",
        "docs": "/docs",
        "health": "/health",
    }


async def _check_database(db: AsyncSession) -> bool:
    """Checagem real do banco (SELECT 1); False quando ele está fora."""
    try:
        await db.execute(text("SELECT 1"))
        return True
    except Exception as exc:
        logger.error("Erro na verificação de conectividade da base de dados: %s", exc)
        return False


def settlement_worker_status(application: FastAPI) -> str:
    """Estado do worker de liquidação: "running" | "stopped" | "not_started".

    "not_started" só acontece quando o lifespan não rodou (ex.: testes via
    ASGITransport, que não executa o lifespan); em produção o lifespan sempre
    registra a task em `app.state` antes de servir a primeira requisição.
    """
    task = getattr(application.state, "settlement_worker_task", None)
    if task is None:
        return "not_started"
    return "stopped" if task.done() else "running"


def _health_payload(database_connected: bool, worker: str, status: str) -> dict:
    return {
        "status": status,
        "database": "connected" if database_connected else "disconnected",
        "settlement_worker": worker,
        "environment": settings.ENVIRONMENT,
        "service": "verzel-auction-api",
        "timestamp": utc_now().isoformat(),
    }


@app.get("/healthz")
async def liveness_probe():
    """Liveness: só prova que o processo está vivo; não toca no banco.

    Serve para um orquestrador reiniciar o processo travado sem derrubá-lo
    por uma indisponibilidade transitória do banco.
    """
    return {
        "status": "ok",
        "service": "verzel-auction-api",
        "timestamp": utc_now().isoformat(),
    }


@app.get("/health")
async def check_auction_system_health(db: AsyncSession = Depends(get_db)):
    """Healthcheck composto (compat: o health check do Render aponta para cá).

    Banco fora -> HTTP 503 com {"status": "degraded", ...}, para o
    orquestrador tirar a API degradada de rotação em vez de rotear tráfego
    para ela. O estado do worker de liquidação é informado no corpo, mas não
    muda o status deste endpoint (a métrica do E-9 é só o banco); quem precisa
    do worker no cálculo usa /readyz.
    """
    database_connected = await _check_database(db)
    worker = settlement_worker_status(app)
    status = "healthy" if database_connected else "degraded"
    return JSONResponse(
        status_code=200 if database_connected else 503,
        content=_health_payload(database_connected, worker, status),
    )


@app.get("/readyz")
async def readiness_probe(db: AsyncSession = Depends(get_db)):
    """Readiness: banco (SELECT 1) + worker de liquidação vivo.

    Retorna 503 quando o banco está fora ou o worker parou. "not_started"
    (lifespan não executado, ex.: testes via ASGITransport) não reprova: em
    produção o lifespan sempre registra o worker antes de servir requisições.
    """
    database_connected = await _check_database(db)
    worker = settlement_worker_status(app)
    ready = database_connected and worker in ("running", "not_started")
    status = "ready" if ready else "not_ready"
    return JSONResponse(
        status_code=200 if ready else 503,
        content=_health_payload(database_connected, worker, status),
    )
