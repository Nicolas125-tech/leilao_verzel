import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it, vi } from "vitest";
import { ApiContractError, lotsApi, setStoredToken } from "../services/api.ts";
import {
  lotSchema,
  lotWsMessageSchema,
  notificationWsMessageSchema,
  parseApiResponse,
  parseStoredNotifications,
  parseWsPayload,
} from "../services/apiSchemas.ts";

// E-13: resposta fora do contrato é rejeitada com erro claro, sem
// renderizar dado inválido — nas bordas HTTP (apiRequest), WebSocket do
// pregão, WebSocket de notificações e localStorage de notificações.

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
  current_bid_cents: 150000,
  leader_masked_name: "Licitante ****",
  start_time: "2026-12-05T09:00:00Z",
  end_time: "2026-12-05T12:00:00Z",
  original_end_time: "2026-12-05T12:00:00Z",
  extension_count: 0,
  status: "LIVE",
  bid_count: 1,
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
  amount_cents: 150000,
  previous_hash: "0".repeat(64),
  current_hash: "a".repeat(64),
  extension_triggered: false,
  created_at: "2026-12-05T10:00:00Z",
  is_own_bid: false,
};

describe("E-13 — schema HTTP (parseApiResponse)", () => {
  it("aceita payload válido dentro do contrato", () => {
    const lot = parseApiResponse(lotSchema, validLot, "/lots/lot-1");
    assert.equal(lot.id, "lot-1");
    assert.equal(lot.status, "LIVE");
  });

  it("rejeita campo faltando com erro claro citando o campo", () => {
    const semTitulo: Record<string, unknown> = { ...validLot };
    delete semTitulo.title;
    assert.throws(
      () => parseApiResponse(lotSchema, semTitulo, "/lots/lot-1"),
      (err: unknown) =>
        err instanceof ApiContractError &&
        /fora do contrato/.test(err.message) &&
        /title/.test(err.message),
    );
  });

  it("rejeita tipo trocado (centavos como string)", () => {
    assert.throws(
      () =>
        parseApiResponse(
          lotSchema,
          { ...validLot, current_bid_cents: "150000" },
          "/lots/lot-1",
        ),
      /current_bid_cents/,
    );
  });

  it("rejeita enum desconhecido em status", () => {
    assert.throws(
      () =>
        parseApiResponse(
          lotSchema,
          { ...validLot, status: "PAUSED" },
          "/lots/lot-1",
        ),
      /status/,
    );
  });

  it("rejeita atributo objeto aninhado (era o '[object Object]')", () => {
    assert.throws(
      () =>
        parseApiResponse(
          lotSchema,
          { ...validLot, attributes_json: { dimensions: { w: 10 } } },
          "/lots/lot-1",
        ),
      /attributes_json\.dimensions/,
    );
  });
});

describe("E-13 — apiRequest rejeita resposta fora do contrato", () => {
  const fetchMock = vi.fn();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    setStoredToken(null);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    setStoredToken(null);
  });

  function jsonResponse(body: unknown): Response {
    return {
      ok: true,
      status: 200,
      headers: { get: () => null },
      json: async () => body,
    } as unknown as Response;
  }

  it("GET 200 com payload inválido rejeita sem retry", async () => {
    fetchMock.mockResolvedValue(jsonResponse({ id: "lot-1" }));
    await assert.rejects(lotsApi.getById("lot-1"), ApiContractError);
    // Sem retry: repetir a chamada não corrige payload fora do contrato.
    assert.equal(fetchMock.mock.calls.length, 1);
  });

  it("GET 200 com JSON malformado rejeita com erro claro", async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      headers: { get: () => null },
      json: async () => {
        throw new Error("not json");
      },
    } as unknown as Response);
    await assert.rejects(lotsApi.getById("lot-1"), /não é JSON válido/);
  });

  it("GET 200 com payload válido resolve normalmente", async () => {
    fetchMock.mockResolvedValue(jsonResponse(validLot));
    const lot = await lotsApi.getById("lot-1");
    assert.equal(lot.title, "Obra de teste");
  });
});

describe("E-13 — WebSocket do pregão (lotWsMessageSchema)", () => {
  it("aceita NEW_BID válido", () => {
    const payload = parseWsPayload(
      lotWsMessageSchema,
      {
        event: "NEW_BID",
        lot_id: "lot-1",
        current_bid_cents: 150000,
        bid_count: 1,
        leader_masked_name: "Licitante ****",
        bid: validBid,
      },
      "pregão do lote",
    );
    assert.equal(payload?.event, "NEW_BID");
  });

  it("descarta NEW_BID com bid fora do contrato (amount_cents string)", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      const payload = parseWsPayload(
        lotWsMessageSchema,
        {
          event: "NEW_BID",
          lot_id: "lot-1",
          bid: { ...validBid, amount_cents: "150000" },
        },
        "pregão do lote",
      );
      assert.equal(payload, null);
      assert.match(String(warn.mock.calls[0]?.[0]), /fora do contrato/);
    } finally {
      warn.mockRestore();
    }
  });

  it("descarta evento desconhecido", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      assert.equal(
        parseWsPayload(
          lotWsMessageSchema,
          { event: "LOT_PAUSED", lot_id: "lot-1" },
          "pregão do lote",
        ),
        null,
      );
    } finally {
      warn.mockRestore();
    }
  });

  it("aceita LOT_SETTLED sem certificado e LOT_EXTENDED", () => {
    assert.equal(
      parseWsPayload(
        lotWsMessageSchema,
        { event: "LOT_SETTLED", lot_id: "lot-1", certificate: null },
        "pregão do lote",
      )?.event,
      "LOT_SETTLED",
    );
    assert.equal(
      parseWsPayload(
        lotWsMessageSchema,
        {
          event: "LOT_EXTENDED",
          lot_id: "lot-1",
          new_end_time: "2026-12-05T12:02:00Z",
          extension_count: 1,
        },
        "pregão do lote",
      )?.event,
      "LOT_EXTENDED",
    );
  });
});

describe("E-13 — WebSocket de notificações", () => {
  it("aceita OUTBID válido", () => {
    const payload = parseWsPayload(
      notificationWsMessageSchema,
      {
        type: "NOTIFICATION",
        event: "OUTBID",
        lot_id: "lot-1",
        lot_number: 101,
        artwork_title: "Obra de teste",
        new_highest_bid_cents: 150000,
        action_url: "/lots/lot-1",
      },
      "notificações",
    );
    assert.equal(payload?.event, "OUTBID");
  });

  it("descarta OUTBID sem new_highest_bid_cents ou com tipo trocado", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      assert.equal(
        parseWsPayload(
          notificationWsMessageSchema,
          { type: "NOTIFICATION", event: "OUTBID", lot_id: "lot-1" },
          "notificações",
        ),
        null,
      );
      assert.equal(
        parseWsPayload(
          notificationWsMessageSchema,
          {
            type: "NOTIFICATION",
            event: "OUTBID",
            lot_id: 123,
            new_highest_bid_cents: 150000,
          },
          "notificações",
        ),
        null,
      );
    } finally {
      warn.mockRestore();
    }
  });
});

describe("E-13 — notificações persistidas (localStorage)", () => {
  const validStored = {
    id: "notif-1",
    type: "OUTBID",
    title: "Cobriram seu lance",
    message: "Lote 101 recebeu uma nova oferta.",
    lotId: "lot-1",
    read: false,
    createdAt: "2026-12-05T10:00:00Z",
    actionUrl: "/lots/lot-1",
  };

  it("mantém válidas e descarta entradas fora do contrato", () => {
    const raw = JSON.stringify([
      validStored,
      { ...validStored, id: "notif-2", type: "DESCONHECIDO" },
      { ...validStored, id: "notif-3", createdAt: "não é data" },
      "lixo",
    ]);
    const parsed = parseStoredNotifications(raw);
    assert.deepEqual(
      parsed.map((n) => n.id),
      ["notif-1"],
    );
  });

  it("JSON malformado ou não-array devolve lista vazia", () => {
    assert.deepEqual(parseStoredNotifications("{quebrado"), []);
    assert.deepEqual(parseStoredNotifications('{"id":"x"}'), []);
  });
});
