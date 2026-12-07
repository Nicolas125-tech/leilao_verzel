import assert from "node:assert/strict";
import { act } from "react";

// Habilita o act() do React 18 neste ambiente jsdom.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, it, vi } from "vitest";
import type { Bid, Lot } from "../types/api.ts";
import {
  useLotWebSocket,
  type UseLotWebSocketResult,
} from "../hooks/useLotWebSocket.ts";

// E-33: eventos do WebSocket e reconexão com lance no meio da queda.
// Complementa useLotWebSocket.test.tsx (F-3): aqui o foco é o que chega
// pelo socket — ordem, dedup, encerramento/cancelamento e o lance que
// acontece enquanto a conexão está fora do ar. Mesmo padrão do teste
// existente: WebSocket falso controlado pelo teste, sem Testing Library.

const mockGetById = vi.hoisted(() => vi.fn());
const mockRefreshWallet = vi.hoisted(() => vi.fn());

vi.mock("../context/AuthContext.tsx", () => ({
  useAuth: () => ({ user: null }),
}));

vi.mock("../context/WalletContext.tsx", () => ({
  useWallet: () => ({ refreshWallet: mockRefreshWallet }),
}));

vi.mock("../services/api.ts", () => ({
  lotsApi: { getById: mockGetById },
}));

class MockWebSocket {
  static instances: MockWebSocket[] = [];
  url: string;
  onopen: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  closed = false;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  close(): void {
    this.closed = true;
  }

  simulateOpen(): void {
    this.onopen?.(new Event("open"));
  }

  simulateClose(): void {
    this.onclose?.(new CloseEvent("close"));
  }

  simulateMessage(data: unknown): void {
    this.onmessage?.(
      new MessageEvent("message", { data: JSON.stringify(data) }),
    );
  }

  simulateRawMessage(data: string): void {
    this.onmessage?.(new MessageEvent("message", { data }));
  }
}

let latest: UseLotWebSocketResult | null = null;

function Probe({ lotId }: { lotId: string }): null {
  latest = useLotWebSocket(lotId);
  return null;
}

function makeBid(
  id: string,
  sequence_number: number,
  amount_cents: number,
): Bid {
  return {
    id,
    lot_id: "lot-1",
    bidder_masked_name: "Licitante ****",
    sequence_number,
    amount_cents,
    previous_hash: "0".repeat(64),
    current_hash: "a".repeat(64),
    extension_triggered: false,
    created_at: "2026-12-05T10:00:00Z",
    is_own_bid: false,
  };
}

function makeLot(bids: Bid[], bid_count: number, current_bid_cents: number): Lot {
  return {
    id: "lot-1",
    lot_number: 101,
    external_artwork_id: "art-1",
    title: "Obra de teste",
    artist: "Artista de teste",
    date_display: "2026",
    medium_display: "Óleo sobre tela",
    image_url: "https://example.com/obra.jpg",
    attributes_json: {},
    starting_bid_cents: 100000,
    min_increment_cents: 5000,
    current_bid_cents,
    leader_masked_name: "Licitante ****",
    start_time: "2026-12-05T09:00:00Z",
    end_time: "2026-12-05T12:00:00Z",
    original_end_time: "2026-12-05T12:00:00Z",
    extension_count: 0,
    status: "LIVE",
    bid_count,
    head_hash: "a".repeat(64),
    cancelled_at: null,
    settled_at: null,
    created_at: "2026-12-05T08:00:00Z",
    certificate: null,
    bids,
    is_user_leading: false,
    has_user_participated: false,
  };
}

const RealWebSocket = globalThis.WebSocket;
let root: Root | null = null;
let container: HTMLDivElement | null = null;

async function renderProbe(): Promise<void> {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(<Probe lotId="lot-1" />);
  });
  await act(async () => {});
}

async function openSocket(index: number): Promise<void> {
  await act(async () => {
    MockWebSocket.instances[index].simulateOpen();
  });
  await act(async () => {});
}

describe("useLotWebSocket — eventos e reconexão com lance no meio (E-33)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    MockWebSocket.instances = [];
    globalThis.WebSocket = MockWebSocket as unknown as typeof WebSocket;
    mockGetById.mockReset();
    mockRefreshWallet.mockReset();
    latest = null;
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    root = null;
    container?.remove();
    container = null;
    vi.useRealTimers();
    globalThis.WebSocket = RealWebSocket;
  });

  it("ordena lances fora de ordem pelo sequence_number", async () => {
    const bid1 = makeBid("bid-1", 1, 150000);
    mockGetById.mockResolvedValue(makeLot([bid1], 1, 150000));
    await renderProbe();
    await openSocket(0);

    const bid3 = makeBid("bid-3", 3, 250000);
    const bid2 = makeBid("bid-2", 2, 200000);
    await act(async () => {
      MockWebSocket.instances[0].simulateMessage({
        event: "NEW_BID",
        lot_id: "lot-1",
        current_bid_cents: 250000,
        bid_count: 3,
        bid: bid3,
      });
    });
    await act(async () => {
      MockWebSocket.instances[0].simulateMessage({
        event: "NEW_BID",
        lot_id: "lot-1",
        current_bid_cents: 250000,
        bid_count: 3,
        bid: bid2,
      });
    });

    assert.deepEqual(
      latest?.bidsHistory.map((b) => b.id),
      ["bid-3", "bid-2", "bid-1"],
    );
    assert.equal(latest?.lotData?.current_bid_cents, 250000);
    assert.equal(latest?.lotData?.bid_count, 3);
  });

  it("NEW_BID atualiza líder, fim prorrogado e hash do lote", async () => {
    const bid1 = makeBid("bid-1", 1, 150000);
    mockGetById.mockResolvedValue(makeLot([bid1], 1, 150000));
    await renderProbe();
    await openSocket(0);

    const bid2 = makeBid("bid-2", 2, 200000);
    await act(async () => {
      MockWebSocket.instances[0].simulateMessage({
        event: "NEW_BID",
        lot_id: "lot-1",
        current_bid_cents: 200000,
        bid_count: 2,
        leader_masked_name: "Outro ****",
        lot_end_time: "2026-12-05T12:02:00Z",
        extension_count: 1,
        current_hash: "b".repeat(64),
        bid: bid2,
      });
    });

    assert.equal(latest?.lotData?.leader_masked_name, "Outro ****");
    assert.equal(latest?.lotData?.end_time, "2026-12-05T12:02:00Z");
    assert.equal(latest?.lotData?.extension_count, 1);
    assert.equal(latest?.lotData?.head_hash, "b".repeat(64));
    assert.equal(latest?.lotData?.status, "LIVE");
    assert.equal(mockRefreshWallet.mock.calls.length, 1);
  });

  it("LOT_SETTLED encerra o lote com o certificado", async () => {
    const bid1 = makeBid("bid-1", 1, 150000);
    mockGetById.mockResolvedValue(makeLot([bid1], 1, 150000));
    await renderProbe();
    await openSocket(0);

    await act(async () => {
      MockWebSocket.instances[0].simulateMessage({
        event: "LOT_SETTLED",
        lot_id: "lot-1",
        certificate: {
          id: "cert-1",
          receipt_code: "RC-1",
          lot_id: "lot-1",
          winner_masked_name: "Licitante ****",
          final_amount_cents: 150000,
          final_bid_hash: "c".repeat(64),
          receipt_signature: "sig",
          settled_at: "2026-12-05T12:00:00Z",
          settled_at_iso: "2026-12-05T12:00:00Z",
        },
      });
    });

    assert.equal(latest?.lotData?.status, "ENDED");
    assert.equal(latest?.lotData?.certificate?.receipt_code, "RC-1");
    assert.equal(mockRefreshWallet.mock.calls.length, 1);
  });

  it("LOT_CANCELLED marca o lote como cancelado", async () => {
    const bid1 = makeBid("bid-1", 1, 150000);
    mockGetById.mockResolvedValue(makeLot([bid1], 1, 150000));
    await renderProbe();
    await openSocket(0);

    await act(async () => {
      MockWebSocket.instances[0].simulateMessage({
        event: "LOT_CANCELLED",
        lot_id: "lot-1",
      });
    });

    assert.equal(latest?.lotData?.status, "CANCELLED");
    assert.ok(latest?.lotData?.cancelled_at);
  });

  it("reconexão com lance no meio da queda: o lance perdido aparece após ressincronizar", async () => {
    const bid1 = makeBid("bid-1", 1, 150000);
    const bid2 = makeBid("bid-2", 2, 200000);
    const bid3 = makeBid("bid-3", 3, 250000);
    mockGetById.mockResolvedValue(makeLot([bid1], 1, 150000));

    await renderProbe();
    await openSocket(0);
    assert.equal(latest?.lotData?.bid_count, 1);
    assert.equal(latest?.isStale, false);

    // A conexão cai. Um lance acontece no meio da queda: o socket não
    // o recebe; só o GET da ressincronização conhece esse lance.
    mockGetById.mockResolvedValue(makeLot([bid1, bid2], 2, 200000));
    await act(async () => {
      MockWebSocket.instances[0].simulateClose();
    });
    assert.equal(latest?.connectionStatus, "DISCONNECTED");
    assert.equal(latest?.isStale, true);
    assert.equal(latest?.lotData?.bid_count, 1);

    await act(async () => {
      vi.advanceTimersByTime(10000);
    });
    assert.equal(MockWebSocket.instances.length, 2);
    assert.equal(latest?.connectionStatus, "RECONNECTING");

    await openSocket(1);
    assert.equal(mockGetById.mock.calls.length, 2);
    assert.equal(latest?.connectionStatus, "CONNECTED");
    assert.equal(latest?.isStale, false);
    assert.equal(latest?.lotData?.bid_count, 2);
    assert.equal(latest?.lotData?.current_bid_cents, 200000);
    assert.deepEqual(
      latest?.bidsHistory.map((b) => b.id),
      ["bid-2", "bid-1"],
    );

    // O pregão continua: o lance seguinte chega via socket e entra no
    // topo, sem duplicar os ressincronizados.
    await act(async () => {
      MockWebSocket.instances[1].simulateMessage({
        event: "NEW_BID",
        lot_id: "lot-1",
        current_bid_cents: 250000,
        bid_count: 3,
        bid: bid3,
      });
    });
    assert.deepEqual(
      latest?.bidsHistory.map((b) => b.id),
      ["bid-3", "bid-2", "bid-1"],
    );
    assert.equal(latest?.lotData?.current_bid_cents, 250000);
  });

  it("mensagem malformada ou evento desconhecido não quebra o hook", async () => {
    const bid1 = makeBid("bid-1", 1, 150000);
    mockGetById.mockResolvedValue(makeLot([bid1], 1, 150000));
    await renderProbe();
    await openSocket(0);

    await act(async () => {
      MockWebSocket.instances[0].simulateRawMessage("{não é json");
    });
    await act(async () => {
      MockWebSocket.instances[0].simulateMessage({
        event: "EVENTO_DESCONHECIDO",
        lot_id: "lot-1",
      });
    });

    assert.equal(latest?.lotData?.bid_count, 1);
    assert.equal(latest?.connectionStatus, "CONNECTED");
    assert.deepEqual(
      latest?.bidsHistory.map((b) => b.id),
      ["bid-1"],
    );
  });

  it("E-13: NEW_BID fora do contrato é descartado sem alterar o estado válido", async () => {
    const bid1 = makeBid("bid-1", 1, 150000);
    mockGetById.mockResolvedValue(makeLot([bid1], 1, 150000));
    await renderProbe();
    await openSocket(0);

    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      await act(async () => {
        MockWebSocket.instances[0].simulateMessage({
          event: "NEW_BID",
          lot_id: "lot-1",
          current_bid_cents: "999999",
          bid_count: 99,
          bid: { ...makeBid("bid-x", 99, 999999), amount_cents: "999999" },
        });
      });
    } finally {
      warn.mockRestore();
    }

    assert.equal(latest?.lotData?.current_bid_cents, 150000);
    assert.equal(latest?.lotData?.bid_count, 1);
    assert.deepEqual(
      latest?.bidsHistory.map((b) => b.id),
      ["bid-1"],
    );
    assert.equal(mockRefreshWallet.mock.calls.length, 0);
  });
});
