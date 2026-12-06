import httpx
import pytest

from app.core.rate_limit import RateLimiter, get_client_ip, rate_limiter
from app.main import app


class _DummyRequest:
    """Request mínima para get_client_ip: só headers e client.host."""

    def __init__(self, headers=None, host="127.0.0.1"):
        self.headers = headers or {}
        self.client = type("Client", (), {"host": host})()


def test_rate_limiter_unit_sliding_window():
    limiter = RateLimiter()
    key = "test_user_key"

    for _ in range(5):
        limiter.check(key=key, max_requests=5, window_seconds=60, detail="Rate limit exceeded")

    with pytest.raises(Exception) as exc_info:
        limiter.check(key=key, max_requests=5, window_seconds=60, detail="Rate limit exceeded")

    err = exc_info.value
    assert getattr(err, "status_code", None) == 429
    assert "Retry-After" in getattr(err, "headers", {})


def test_rate_limiter_unit_reset():
    limiter = RateLimiter()
    key = "failed_attempts_key"

    for _ in range(3):
        limiter.record(key=key, window_seconds=300)

    limiter.reset(key)
    limiter.check_limit_exceeded(key=key, max_requests=3, window_seconds=300, detail="Bloqueado")


def test_get_client_ip_ignores_proxy_headers_from_untrusted_peer():
    """E-7: sem proxy confiável, cabeçalho de proxy nunca vira identidade.

    O comportamento anterior (confiar em CF-Connecting-IP e X-Forwarded-For
    de qualquer origem) permitia driblar o limite de login girando o
    cabeçalho; aqui ele fica travado como regressão.
    """
    # Par direto é um IP público qualquer: nada do que veio no cabeçalho vale.
    req_cf = _DummyRequest(
        headers={"CF-Connecting-IP": "203.0.113.19"},
        host="198.51.100.1",
    )
    assert get_client_ip(req_cf) == "198.51.100.1"

    req_xff = _DummyRequest(
        headers={"X-Forwarded-For": "198.51.100.42, 10.0.0.1"},
        host="198.51.100.1",
    )
    assert get_client_ip(req_xff) == "198.51.100.1"

    # Os dois cabeçalhos juntos, girados à vontade, também não valem nada.
    req_both = _DummyRequest(
        headers={
            "CF-Connecting-IP": "203.0.113.19",
            "X-Forwarded-For": "198.51.100.42, 10.0.0.1",
        },
        host="198.51.100.1",
    )
    assert get_client_ip(req_both) == "198.51.100.1"

    # Sem cabeçalho, vale o par direto — como antes.
    req_direct = _DummyRequest(headers={}, host="192.168.1.50")
    assert get_client_ip(req_direct) == "192.168.1.50"

    # Sem client, fallback histórico.
    req_no_client = _DummyRequest(headers={})
    req_no_client.client = None
    assert get_client_ip(req_no_client) == "127.0.0.1"


def test_get_client_ip_trusts_cf_connecting_ip_behind_trusted_proxy(monkeypatch):
    """E-7: atrás de proxy conhecido, vale o CF-Connecting-IP — nunca o XFF."""
    monkeypatch.setattr(
        "app.core.rate_limit.settings.TRUSTED_PROXY_IPS", "10.0.0.0/8"
    )

    # Par direto dentro da rede confiável + CF válido: o cliente é o CF.
    req = _DummyRequest(
        headers={"CF-Connecting-IP": "198.51.100.42"},
        host="10.0.0.5",
    )
    assert get_client_ip(req) == "198.51.100.42"

    # Mesmo atrás do proxy conhecido, X-Forwarded-For continua ignorado:
    # atrás do edge ele é uma cadeia "<forjado...>, <cliente>, <Cloudflare>"
    # e o CF-Connecting-IP já diz qual é o cliente.
    req_xff = _DummyRequest(
        headers={
            "CF-Connecting-IP": "198.51.100.42",
            "X-Forwarded-For": "203.0.113.99, 198.51.100.42",
        },
        host="10.0.0.5",
    )
    assert get_client_ip(req_xff) == "198.51.100.42"

    # CF inválido ou com vários valores: ignora o cabeçalho, usa o par direto.
    req_bad_cf = _DummyRequest(
        headers={"CF-Connecting-IP": "not-an-ip"},
        host="10.0.0.5",
    )
    assert get_client_ip(req_bad_cf) == "10.0.0.5"

    req_list_cf = _DummyRequest(
        headers={"CF-Connecting-IP": "198.51.100.42, 203.0.113.1"},
        host="10.0.0.5",
    )
    assert get_client_ip(req_list_cf) == "10.0.0.5"

    # Par confiável sem CF: fallback é o IP do próprio proxy (fail-safe:
    # o limite passa a ser compartilhado, nunca desligado).
    req_no_cf = _DummyRequest(headers={}, host="10.0.0.5")
    assert get_client_ip(req_no_cf) == "10.0.0.5"

    # Par fora da rede confiável não herda a confiança, mesmo com CF válido.
    req_outside = _DummyRequest(
        headers={"CF-Connecting-IP": "198.51.100.42"},
        host="192.0.2.10",
    )
    assert get_client_ip(req_outside) == "192.0.2.10"


def test_get_client_ip_trusted_proxy_single_ip_and_bad_entries(monkeypatch):
    """TRUSTED_PROXY_IPS aceita IP único e ignora entradas malformadas."""
    monkeypatch.setattr(
        "app.core.rate_limit.settings.TRUSTED_PROXY_IPS",
        "not-an-ip, 10.0.0.5",
    )
    req = _DummyRequest(
        headers={"CF-Connecting-IP": "198.51.100.42"},
        host="10.0.0.5",
    )
    assert get_client_ip(req) == "198.51.100.42"

    req_other = _DummyRequest(
        headers={"CF-Connecting-IP": "198.51.100.42"},
        host="10.0.0.6",
    )
    assert get_client_ip(req_other) == "10.0.0.6"


@pytest.mark.asyncio
async def test_login_rate_limiting_after_consecutive_failures(client: httpx.AsyncClient):
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Security Target",
            "email": "target@auction.com",
            "password": "CorrectPassword123",
            "role": "BIDDER",
        },
    )
    assert reg.status_code == 201

    headers = {"CF-Connecting-IP": "198.51.100.5"}

    for _ in range(10):
        failed_res = await client.post(
            "/api/v1/auth/login",
            headers=headers,
            json={"email": "target@auction.com", "password": "WrongPassword"},
        )
        assert failed_res.status_code == 401

    blocked_res = await client.post(
        "/api/v1/auth/login",
        headers=headers,
        json={"email": "target@auction.com", "password": "CorrectPassword123"},
    )
    assert blocked_res.status_code == 429
    assert "Retry-After" in blocked_res.headers
    assert int(blocked_res.headers["Retry-After"]) > 0


@pytest.mark.asyncio
async def test_login_rate_limit_not_bypassed_by_rotating_forwarded_headers(
    client: httpx.AsyncClient,
):
    """Métrica do E-7: girar X-Forwarded-For/CF-Connecting-IP não dribla
    o limite de 10 erros de login/15 min — o contador é um só por
    (IP real, e-mail), e o IP real aqui é o par direto da conexão."""
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Spoof Target",
            "email": "spoof@auction.com",
            "password": "CorrectPassword123",
            "role": "BIDDER",
        },
    )
    assert reg.status_code == 201

    # 10 falhas, cada uma com um IP forjado diferente nos dois cabeçalhos.
    for i in range(10):
        failed_res = await client.post(
            "/api/v1/auth/login",
            headers={
                "X-Forwarded-For": f"198.51.100.{i + 1}",
                "CF-Connecting-IP": f"203.0.113.{i + 1}",
            },
            json={"email": "spoof@auction.com", "password": "WrongPassword"},
        )
        assert failed_res.status_code == 401

    # 11ª tentativa — com mais um IP forjado e a senha CORRETA: bloqueada.
    blocked_res = await client.post(
        "/api/v1/auth/login",
        headers={
            "X-Forwarded-For": "198.51.100.99",
            "CF-Connecting-IP": "203.0.113.99",
        },
        json={"email": "spoof@auction.com", "password": "CorrectPassword123"},
    )
    assert blocked_res.status_code == 429
    assert "Retry-After" in blocked_res.headers
    assert int(blocked_res.headers["Retry-After"]) > 0


@pytest.mark.asyncio
async def test_login_rate_limit_uses_cf_connecting_ip_behind_trusted_proxy(
    client: httpx.AsyncClient, monkeypatch
):
    """Atrás de proxy confiável, o CF-Connecting-IP volta a distinguir os
    clientes — e o XFF continua sem efeito mesmo nesse modo."""
    monkeypatch.setattr(
        "app.core.rate_limit.settings.TRUSTED_PROXY_IPS", "10.0.0.0/8"
    )

    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Trusted Proxy Target",
            "email": "trusted@auction.com",
            "password": "CorrectPassword123",
            "role": "BIDDER",
        },
    )
    assert reg.status_code == 201

    # Cliente ASGI cujo par direto é o proxy confiável (10.0.0.5).
    transport = httpx.ASGITransport(app=app, client=("10.0.0.5", 12345))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as trusted:
        # 10 falhas com CF-Connecting-IP fixo, girando só o XFF.
        for i in range(10):
            failed_res = await trusted.post(
                "/api/v1/auth/login",
                headers={
                    "X-Forwarded-For": f"198.51.100.{i + 1}",
                    "CF-Connecting-IP": "198.51.100.7",
                },
                json={"email": "trusted@auction.com", "password": "WrongPassword"},
            )
            assert failed_res.status_code == 401

        # Mesmo CF, XFF novo, senha correta: bloqueado (o XFF não abriu
        # um contador novo).
        blocked_res = await trusted.post(
            "/api/v1/auth/login",
            headers={
                "X-Forwarded-For": "198.51.100.99",
                "CF-Connecting-IP": "198.51.100.7",
            },
            json={"email": "trusted@auction.com", "password": "CorrectPassword123"},
        )
        assert blocked_res.status_code == 429

        # Outro CF-Connecting-IP = outro cliente: login com a senha correta
        # passa, provando que atrás do proxy o limite continua por IP.
        ok_res = await trusted.post(
            "/api/v1/auth/login",
            headers={"CF-Connecting-IP": "198.51.100.8"},
            json={"email": "trusted@auction.com", "password": "CorrectPassword123"},
        )
        assert ok_res.status_code == 200


@pytest.mark.asyncio
async def test_bid_rate_limiting_enforcement(client: httpx.AsyncClient):
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "name": "Fast Bidder",
            "email": "fast@auction.com",
            "password": "Password123",
            "role": "BIDDER",
        },
    )
    assert reg.status_code == 201
    bidder_token = reg.json()["access_token"]
    user_id = reg.json()["user"]["id"]

    for _ in range(30):
        rate_limiter.record(f"bids:{user_id}", window_seconds=60)

    res = await client.post(
        "/api/v1/lots/00000000-0000-0000-0000-000000000001/bids",
        headers={"Authorization": f"Bearer {bidder_token}"},
        json={"amount_cents": 200000},
    )
    assert res.status_code == 429
    assert "Retry-After" in res.headers
