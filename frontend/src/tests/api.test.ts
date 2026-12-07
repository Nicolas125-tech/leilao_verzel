import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it, vi } from "vitest";
import {
  authApi,
  catalogApi,
  lotsApi,
  setStoredToken,
} from "../services/api.ts";
import {
  getServerOffsetMs,
  resetServerClockForTests,
} from "../utils/serverClock.ts";

// E-33: testes de api.ts com fetch mockado (a especificação permite mock
// de fetch no lugar de MSW). Cobrem o comportamento atual (F-6/F-4):
// retry só para GET, Idempotency-Key em POST, detail string e detail
// array do FastAPI, e a calibração do relógio do servidor via `Date`.
//
// Os retries usam setTimeout (600/700 ms por tentativa), por isso os
// testes rodam com timers falsos e avançam o relógio antes de aguardar
// o resultado.

const fetchMock = vi.fn();

// E-13: as respostas mockadas precisam estar dentro do contrato, senão a
// validação zod na borda rejeita — payloads completos, como o backend emite.
const validLot = {
  id: "lot-1",
  lot_number: 101,
  external_artwork_id: "art-1",
  title: "Obra de teste",
  artist: "Artista de teste",
  date_display: "2026",
  medium_display: "Óleo sobre tela",
  image_url: "https://example.com/obra.jpg",
  attributes_json: { department: "Pintura" },
  starting_bid_cents: 100000,
  min_increment_cents: 5000,
  current_bid_cents: null,
  leader_masked_name: null,
  start_time: "2026-12-05T09:00:00Z",
  end_time: "2026-12-05T12:00:00Z",
  original_end_time: "2026-12-05T12:00:00Z",
  extension_count: 0,
  status: "LIVE",
  bid_count: 0,
  head_hash: "a".repeat(64),
  cancelled_at: null,
  settled_at: null,
  created_at: "2026-12-05T08:00:00Z",
  certificate: null,
  bids: [],
  is_user_leading: false,
  has_user_participated: false,
};

const validBid = {
  id: "bid-1",
  lot_id: "lot-1",
  bidder_masked_name: "Licitante ****",
  sequence_number: 1,
  amount_cents: 500000,
  previous_hash: "0".repeat(64),
  current_hash: "a".repeat(64),
  extension_triggered: false,
  created_at: "2026-12-05T10:00:00Z",
  is_own_bid: true,
};

const validCatalogItem = {
  external_id: "art-1",
  title: "Obra de teste",
  artist: "Artista de teste",
  date_display: "2026",
  medium_display: "Óleo sobre tela",
  image_url: "https://example.com/obra.jpg",
  attributes: { department: "Pintura" },
  source: "cleveland_art",
};

const validTokenResponse = {
  access_token: "tok-abc",
  token_type: "bearer",
  user: {
    id: "user-1",
    name: "Licitante Teste",
    email: "a@b.c",
    role: "BIDDER",
    public_code: "LIC-ABCD1234",
    masked_name: "Licitante ****",
    created_at: "2026-12-05T08:00:00Z",
  },
};


function jsonResponse(
  status: number,
  body: unknown,
  dateHeader: string | null = null,
): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: {
      get: (name: string) => (name === "Date" ? dateHeader : null),
    },
    json: async () => body,
  } as unknown as Response;
}

function errorResponse(status: number, body: unknown): Response {
  return jsonResponse(status, body);
}

/** Avança os timers dos retries e aguarda a promise terminar. */
async function settle<T>(promise: Promise<T>): Promise<T> {
  const result = promise;
  await vi.advanceTimersByTimeAsync(10000);
  return await result;
}

async function settleRejection(
  promise: Promise<unknown>,
  pattern: RegExp,
): Promise<void> {
  const assertion = assert.rejects(promise, pattern);
  await vi.advanceTimersByTimeAsync(10000);
  await assertion;
}

function lastFetchHeaders(): Record<string, string> {
  const calls = fetchMock.mock.calls;
  const init = calls[calls.length - 1][1] as RequestInit;
  return (init.headers ?? {}) as Record<string, string>;
}

describe("api.ts — retry e idempotência (F-6)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    resetServerClockForTests();
    setStoredToken(null);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
    setStoredToken(null);
    resetServerClockForTests();
  });

  it("GET com 502 retenta e devolve o resultado quando o servidor recupera", async () => {
    fetchMock
      .mockResolvedValueOnce(errorResponse(502, { detail: "Bad Gateway" }))
      .mockResolvedValueOnce(jsonResponse(200, validLot));

    const lot = await settle(lotsApi.getById("lot-1"));

    assert.deepEqual(lot, validLot);
    assert.equal(fetchMock.mock.calls.length, 2);
    assert.equal(fetchMock.mock.calls[0][0], "/api/v1/lots/lot-1");
  });

  it("GET com erro de rede retenta e devolve o resultado", async () => {
    fetchMock
      .mockRejectedValueOnce(new Error("fetch failed"))
      .mockResolvedValueOnce(jsonResponse(200, validLot));

    const lot = await settle(lotsApi.getById("lot-1"));

    assert.deepEqual(lot, validLot);
    assert.equal(fetchMock.mock.calls.length, 2);
  });

  it("GET com 502 persistente tenta 3 vezes e desiste com o erro HTTP", async () => {
    fetchMock.mockResolvedValue(errorResponse(502, {}));

    await settleRejection(lotsApi.getById("lot-1"), /Erro HTTP 502/);
    assert.equal(fetchMock.mock.calls.length, 3);
  });

  it("POST com erro de rede NÃO retenta (um lance nunca é enviado duas vezes)", async () => {
    fetchMock.mockRejectedValue(new Error("fetch failed"));

    await settleRejection(
      lotsApi.placeBid("lot-1", 500000),
      /fetch failed/,
    );
    assert.equal(fetchMock.mock.calls.length, 1);
  });

  it("POST com 502 NÃO retenta", async () => {
    fetchMock.mockResolvedValue(errorResponse(502, {}));

    await settleRejection(lotsApi.placeBid("lot-1", 500000), /Erro HTTP 502/);
    assert.equal(fetchMock.mock.calls.length, 1);
  });

  it("POST leva Idempotency-Key; GET não leva", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, validBid));
    await settle(lotsApi.placeBid("lot-1", 500000));
    const postHeaders = lastFetchHeaders();
    assert.equal(typeof postHeaders["Idempotency-Key"], "string");
    assert.ok(postHeaders["Idempotency-Key"].length > 0);

    fetchMock.mockResolvedValue(jsonResponse(200, validLot));
    await settle(lotsApi.getById("lot-1"));
    assert.equal(lastFetchHeaders()["Idempotency-Key"], undefined);
  });

  it("busca de catálogo usa até 3 retries (maxRetries=3)", async () => {
    fetchMock
      .mockResolvedValueOnce(errorResponse(502, { detail: "Bad Gateway" }))
      .mockResolvedValueOnce(errorResponse(503, { detail: "Unavailable" }))
      .mockResolvedValueOnce(errorResponse(502, { detail: "Bad Gateway" }))
      .mockResolvedValueOnce(jsonResponse(200, [validCatalogItem]));

    const items = await settle(catalogApi.search("monet"));
    assert.equal(items.length, 1);
    assert.equal(fetchMock.mock.calls.length, 4);
  });

  it("login envia JSON com email/senha e Content-Type application/json", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, validTokenResponse),
    );
    await settle(authApi.login("a@b.c", "senha123"));

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    assert.equal(url, "/api/v1/auth/login");
    assert.equal(init.method, "POST");
    assert.deepEqual(JSON.parse(init.body as string), {
      email: "a@b.c",
      password: "senha123",
    });
    assert.equal(lastFetchHeaders()["Content-Type"], "application/json");
  });

  it("token armazenado vai como Authorization Bearer", async () => {
    setStoredToken("tok-123");
    fetchMock.mockResolvedValue(jsonResponse(200, validLot));
    await settle(lotsApi.getById("lot-1"));
    assert.equal(lastFetchHeaders().Authorization, "Bearer tok-123");
  });

  it("sem token, não envia Authorization", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, validLot));
    await settle(lotsApi.getById("lot-1"));
    assert.equal(lastFetchHeaders().Authorization, undefined);
  });
});

describe("api.ts — erros do FastAPI (E-33)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    resetServerClockForTests();
    setStoredToken(null);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
    setStoredToken(null);
    resetServerClockForTests();
  });

  it("detail array do FastAPI (422) vira mensagem única com '; '", async () => {
    fetchMock.mockResolvedValue(
      errorResponse(422, {
        detail: [
          { loc: ["body", "amount_cents"], msg: "valor obrigatório", type: "missing" },
          { loc: ["body", "amount_cents"], msg: "valor inválido", type: "value_error" },
        ],
      }),
    );

    await settleRejection(
      lotsApi.placeBid("lot-1", 0),
      /valor obrigatório; valor inválido/,
    );
  });

  it("detail string do FastAPI vira a mensagem do erro", async () => {
    fetchMock.mockResolvedValue(
      errorResponse(400, { detail: "Saldo insuficiente" }),
    );

    await settleRejection(
      lotsApi.placeBid("lot-1", 99999999),
      /Saldo insuficiente/,
    );
  });

  it("erro sem detail usa o fallback 'Erro HTTP <status>'", async () => {
    fetchMock.mockResolvedValue(errorResponse(500, { error: "boom" }));

    await settleRejection(lotsApi.getById("lot-1"), /Erro HTTP 500/);
  });

  it("corpo de erro fora de JSON também usa o fallback", async () => {
    const badBody = {
      ok: false,
      status: 500,
      headers: { get: () => null },
      json: async () => {
        throw new Error("not json");
      },
    } as unknown as Response;
    fetchMock.mockResolvedValue(badBody);

    await settleRejection(lotsApi.getById("lot-1"), /Erro HTTP 500/);
  });
});

describe("api.ts — relógio do servidor via cabeçalho Date (F-4)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    resetServerClockForTests();
    setStoredToken(null);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
    setStoredToken(null);
    resetServerClockForTests();
  });

  it("a primeira resposta calibra o offset a partir do Date", async () => {
    vi.setSystemTime(Date.parse("2026-12-05T12:00:00Z"));
    fetchMock.mockResolvedValue(
      jsonResponse(200, validLot, "Fri, 05 Dec 2026 12:05:00 GMT"),
    );

    await settle(lotsApi.getById("lot-1"));
    assert.equal(getServerOffsetMs(), 5 * 60 * 1000);
  });

  it("sem cabeçalho Date, o relógio não é calibrado", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, validLot, null));

    await settle(lotsApi.getById("lot-1"));
    assert.equal(getServerOffsetMs(), null);
  });
});
