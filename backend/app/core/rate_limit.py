import ipaddress
import time
from collections import defaultdict

from fastapi import HTTPException, Request, status

from app.core.config import settings


class RateLimiter:
    def __init__(self):
        self._events: dict[str, list[float]] = defaultdict(list)

    def _clean_and_get(self, key: str, window_seconds: int) -> list[float]:
        now = time.monotonic()
        cutoff = now - window_seconds
        valid = [t for t in self._events.get(key, []) if t > cutoff]
        if valid:
            self._events[key] = valid
        else:
            self._events.pop(key, None)
        return valid

    def check(self, key: str, max_requests: int, window_seconds: int, detail: str) -> None:
        now = time.monotonic()
        valid = self._clean_and_get(key, window_seconds)
        if len(valid) >= max_requests:
            oldest = valid[0]
            retry_after = max(1, int(window_seconds - (now - oldest)))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=detail,
                headers={"Retry-After": str(retry_after)},
            )
        valid.append(now)
        self._events[key] = valid

    def check_limit_exceeded(self, key: str, max_requests: int, window_seconds: int, detail: str) -> None:
        now = time.monotonic()
        valid = self._clean_and_get(key, window_seconds)
        if len(valid) >= max_requests:
            oldest = valid[0]
            retry_after = max(1, int(window_seconds - (now - oldest)))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=detail,
                headers={"Retry-After": str(retry_after)},
            )

    def record(self, key: str, window_seconds: int) -> None:
        now = time.monotonic()
        valid = self._clean_and_get(key, window_seconds)
        valid.append(now)
        self._events[key] = valid

    def reset(self, key: str) -> None:
        self._events.pop(key, None)

    def clear_all(self) -> None:
        self._events.clear()


rate_limiter = RateLimiter()


def _parse_trusted_proxies(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """Converte TRUSTED_PROXY_IPS ("10.0.0.0/8, 192.0.2.10") em redes.

    Entradas malformadas são ignoradas (nunca derrubam o boot nem o
    request); um IP sem máscara vira /32 (ou /128 no IPv6).
    """
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            continue
    return networks


def _is_trusted_proxy(peer_host: str | None) -> bool:
    """True só se o par direto da conexão TCP está em TRUSTED_PROXY_IPS.

    É o par direto — e não qualquer cabeçalho — que prova que o request
    passou pelo proxy conhecido: cabeçalho qualquer cliente forja, o
    endereço do socket não.
    """
    if not peer_host:
        return False
    try:
        peer_ip = ipaddress.ip_address(peer_host)
    except ValueError:
        return False
    return any(peer_ip in network for network in _parse_trusted_proxies(settings.TRUSTED_PROXY_IPS))


def _valid_single_ip(value: str | None) -> str | None:
    """Devolve o valor se for um único IP válido; caso contrário, None.

    Rejeita listas ("a, b") e lixo: um cabeçalho com vários valores não
    diz qual é o cliente e nunca pode ser usado como identidade.
    """
    if not value:
        return None
    value = value.strip()
    if not value or "," in value:
        return None
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return None
    return value


def get_client_ip(request: Request) -> str:
    """Identidade do cliente para rate limiting (E-7).

    Regra: por padrão, só ``request.client.host`` — o par direto da
    conexão TCP, que o cliente não pode forjar. Cabeçalhos de proxy são
    ignorados, inclusive ``X-Forwarded-For`` (que qualquer proxy apenas
    anexa, sem apagar o que o cliente enviou: o valor mais à esquerda
    é forjável) e ``CF-Connecting-IP``.

    Exceção: quando o par direto está em ``TRUSTED_PROXY_IPS`` (o app
    está atrás de um proxy conhecido, ex.: a rede interna do proxy do
    Render), aceita-se o ``CF-Connecting-IP`` — no edge do Render
    (Cloudflare) esse cabeçalho é escrito/sobrescrito pelo edge, então
    o valor que chega ao app é o IP real do cliente e não o que ele
    enviou. ``X-Forwarded-For`` continua sendo ignorado mesmo atrás
    do proxy conhecido: atrás do edge ele vira uma cadeia
    "<forjado...>, <cliente>, <servidor Cloudflare>" e não há como
    saber, sem contar os saltos, qual posição é o cliente — o
    ``CF-Connecting-IP`` já carrega essa resposta.

    Se o par é confiável mas não há ``CF-Connecting-IP`` válido, o
    fallback é o IP do próprio proxy (fail-safe: o limite passa a ser
    compartilhado, nunca desligado).
    """
    peer_host = request.client.host if request.client and request.client.host else None

    if peer_host and _is_trusted_proxy(peer_host):
        real_ip = _valid_single_ip(request.headers.get("CF-Connecting-IP"))
        if real_ip:
            return real_ip

    if peer_host:
        return peer_host
    return "127.0.0.1"
