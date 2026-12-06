import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it, vi } from "vitest";

function b64url(obj: unknown): string {
  return btoa(JSON.stringify(obj))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

function makeToken(expSecondsFromNow: number): string {
  const payload = { exp: Math.floor(Date.now() / 1000) + expSecondsFromNow };
  return `${b64url({ alg: "HS256", typ: "JWT" })}.${b64url(payload)}.assinatura`;
}

function jsonResponse(status: number, body: unknown): Response {
  return {
    status,
    ok: status >= 200 && status < 300,
    headers: { get: () => null },
    json: async () => body,
  } as unknown as Response;
}

describe("Refresh do access token (E-8)", () => {
  beforeEach(() => {
    vi.resetModules();
    localStorage.clear();
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("401 sem refresh guardado vira erro, sem tentar renovar", async () => {
    const api = await import("../services/api.ts");
    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>;
    fetchMock.mockResolvedValueOnce(
      jsonResponse(401, { detail: "Token de autenticação inválido ou expirado." }),
    );
    api.setStoredToken(makeToken(3600));

    await assert.rejects(
      api.authApi.me(),
      /Token de autenticação inválido ou expirado/,
    );
    assert.equal(fetchMock.mock.calls.length, 1);
  });

  it("401 com refresh guardado renova o par e refaz a chamada", async () => {
    const api = await import("../services/api.ts");
    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>;
    const user = {
      id: "u1",
      name: "Teste",
      email: "t@verzel.com.br",
      role: "BIDDER",
      public_code: "LIC-ABCDEFGH",
      masked_name: "(T***e)",
      created_at: "2026-12-06T00:00:00Z",
    };
    fetchMock
      .mockResolvedValueOnce(jsonResponse(401, { detail: "Token expirado." }))
      .mockResolvedValueOnce(
        jsonResponse(200, {
          access_token: makeToken(1800),
          refresh_token: "refresh-novo",
          token_type: "bearer",
        }),
      )
      .mockResolvedValueOnce(jsonResponse(200, user));
    api.setStoredToken(makeToken(-10));
    api.setStoredRefreshToken("refresh-antigo");

    const me = await api.authApi.me();
    assert.deepEqual(me, user);
    assert.equal(fetchMock.mock.calls.length, 3);
    assert.equal(
      (fetchMock.mock.calls[1] as [string])[0].endsWith("/auth/refresh"),
      true,
    );
    assert.equal(api.getStoredRefreshToken(), "refresh-novo");
    assert.equal(api.getStoredToken()?.startsWith("eyJ"), true);
    // A chamada refeita usa o access token novo.
    const retryHeaders = (fetchMock.mock.calls[2] as [string, RequestInit])[1]
      .headers as Record<string, string>;
    assert.equal(retryHeaders.Authorization, `Bearer ${api.getStoredToken()}`);
  });

  it("refresh inválido limpa os tokens e o 401 original vira erro", async () => {
    const api = await import("../services/api.ts");
    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>;
    fetchMock
      .mockResolvedValueOnce(jsonResponse(401, { detail: "Token expirado." }))
      .mockResolvedValueOnce(
        jsonResponse(401, { detail: "Refresh token inválido ou expirado." }),
      );
    api.setStoredToken(makeToken(-10));
    api.setStoredRefreshToken("refresh-morto");

    await assert.rejects(api.authApi.me(), /Token expirado/);
    assert.equal(api.getStoredToken(), null);
    assert.equal(api.getStoredRefreshToken(), null);
  });

  it("ensureFreshAccessToken não chama a rede com token fresco", async () => {
    const api = await import("../services/api.ts");
    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>;
    api.setStoredToken(makeToken(3600));

    assert.equal(await api.ensureFreshAccessToken(), true);
    assert.equal(fetchMock.mock.calls.length, 0);
  });

  it("ensureFreshAccessToken renova quando falta menos de 1 minuto", async () => {
    const api = await import("../services/api.ts");
    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>;
    fetchMock.mockResolvedValueOnce(
      jsonResponse(200, {
        access_token: makeToken(1800),
        refresh_token: "refresh-novo",
        token_type: "bearer",
      }),
    );
    api.setStoredToken(makeToken(30));
    api.setStoredRefreshToken("refresh-antigo");

    assert.equal(await api.ensureFreshAccessToken(), true);
    assert.equal(fetchMock.mock.calls.length, 1);
    assert.equal(api.getStoredRefreshToken(), "refresh-novo");
  });

  it("ensureFreshAccessToken devolve false sem nenhum token", async () => {
    const api = await import("../services/api.ts");
    assert.equal(await api.ensureFreshAccessToken(), false);
  });

  it("duas chamadas 401 simultâneas compartilham um só refresh", async () => {
    const api = await import("../services/api.ts");
    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>;
    const user = {
      id: "u1",
      name: "Teste",
      email: "t@verzel.com.br",
      role: "BIDDER",
      public_code: "LIC-ABCDEFGH",
      masked_name: "(T***e)",
      created_at: "2026-12-06T00:00:00Z",
    };
    let refreshCalls = 0;
    let meCalls = 0;
    fetchMock.mockImplementation(async (url: string) => {
      if (url.endsWith("/auth/refresh")) {
        refreshCalls += 1;
        return jsonResponse(200, {
          access_token: makeToken(1800),
          refresh_token: "refresh-novo",
          token_type: "bearer",
        });
      }
      if (url.endsWith("/auth/me")) {
        meCalls += 1;
        // As duas primeiras chamadas usam o token antigo (401); as
        // refeitas após o refresh usam o token novo (200).
        if (meCalls <= 2) {
          return jsonResponse(401, { detail: "Token expirado." });
        }
        return jsonResponse(200, user);
      }
      return jsonResponse(200, user);
    });
    api.setStoredToken(makeToken(-10));
    api.setStoredRefreshToken("refresh-antigo");

    // As duas chamadas partem juntas; a segunda precisa esperar o refresh
    // da primeira em vez de rotacionar de novo (o que seria "reuso").
    const [first, second] = await Promise.allSettled([
      api.authApi.me(),
      api.authApi.me(),
    ]);
    assert.equal(refreshCalls, 1);
    assert.equal(first.status, "fulfilled");
    assert.equal(second.status, "fulfilled");
  });
});
