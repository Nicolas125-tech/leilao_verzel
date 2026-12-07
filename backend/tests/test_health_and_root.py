import asyncio
from contextlib import suppress

import httpx
import pytest

from app.core.database import get_db
from app.main import app


@pytest.mark.asyncio
async def test_root_endpoint_returns_service_metadata(client: httpx.AsyncClient):
    response = await client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["service"] == "Casa de Leilões Verzel API"
    assert data["status"] == "online"
    assert data["docs"] == "/docs"
    assert data["health"] == "/health"


@pytest.mark.asyncio
async def test_health_endpoint_includes_timestamp_and_status(client: httpx.AsyncClient):
    response = await client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["database"] == "connected"
    assert "timestamp" in data
    assert "service" in data


class _FailingSession:
    """Sessão que simula o banco fora: qualquer SELECT 1 levanta."""

    async def execute(self, *args, **kwargs):
        raise Exception("simulated database outage")


async def _override_get_db_failing():
    yield _FailingSession()


@pytest.fixture
def failing_db():
    """Troca o get_db do app pela sessão que falha; restaura ao final."""
    app.dependency_overrides[get_db] = _override_get_db_failing
    yield
    app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_health_returns_503_when_database_is_down(
    client: httpx.AsyncClient, failing_db: None
):
    """Métrica do E-9: com o banco fora, /health retorna 503."""
    response = await client.get("/health")
    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "degraded"
    assert data["database"] == "disconnected"


@pytest.mark.asyncio
async def test_readyz_returns_503_when_database_is_down(
    client: httpx.AsyncClient, failing_db: None
):
    response = await client.get("/readyz")
    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "not_ready"
    assert data["database"] == "disconnected"


@pytest.mark.asyncio
async def test_healthz_returns_200_when_database_is_down(
    client: httpx.AsyncClient, failing_db: None
):
    """Liveness não toca no banco: processo vivo responde 200 mesmo sem banco."""
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_readyz_returns_200_when_database_ok_and_worker_running(
    client: httpx.AsyncClient,
):
    worker_task = asyncio.create_task(asyncio.sleep(3600))
    app.state.settlement_worker_task = worker_task
    try:
        response = await client.get("/readyz")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ready"
        assert data["database"] == "connected"
        assert data["settlement_worker"] == "running"
    finally:
        worker_task.cancel()
        with suppress(asyncio.CancelledError):
            await worker_task
        del app.state.settlement_worker_task


@pytest.mark.asyncio
async def test_readyz_returns_503_when_settlement_worker_stopped(
    client: httpx.AsyncClient,
):
    worker_task = asyncio.create_task(asyncio.sleep(3600))
    worker_task.cancel()
    with suppress(asyncio.CancelledError):
        await worker_task
    assert worker_task.done()
    app.state.settlement_worker_task = worker_task
    try:
        response = await client.get("/readyz")
        assert response.status_code == 503
        data = response.json()
        assert data["status"] == "not_ready"
        assert data["settlement_worker"] == "stopped"
    finally:
        del app.state.settlement_worker_task
