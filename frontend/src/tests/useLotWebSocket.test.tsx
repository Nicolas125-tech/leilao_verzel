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

// F-3: o hook ressincroniza o lote em todo onopen após reconexão e sinaliza
// dados desatualizados até a ressincronização concluir. Não há
// @testing-library no projeto, então o teste monta o hook com createRoot e
// um WebSocket falso controlado pelo teste.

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
  // Esvazia as promessas da carga inicial (reloadLot).
  await act(async () => {});
}

describe("useLotWebSocket — ressincronização após reconexão (F-3)", () => {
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

  it("ressincroniza no onopen após reconexão e marca os dados como desatualizados até concluir", async () => {
    const bid1 = makeBid("bid-1", 1, 150000);
    const bid2 = makeBid("bid-2", 2, 200000);
    mockGetById.mockResolvedValue(makeLot([bid1], 1, 150000));

    await renderProbe();
    assert.equal(mockGetById.mock.calls.length, 1);
    assert.equal(latest?.lotData?.bid_count, 1);
    assert.equal(latest?.isStale, false);
    assert.equal(latest?.isResyncing, false);

    // Primeira conexão: não há ressincronização (a carga inicial já
    // trouxe os dados).
    await act(async () => {
      MockWebSocket.instances[0].simulateOpen();
    });
    assert.equal(latest?.connectionStatus, "CONNECTED");
    assert.equal(mockGetById.mock.calls.length, 1);

    // Um lance acontece enquanto o socket está fora do ar: só o GET
    // seguinte conhece esse lance.
    mockGetById.mockResolvedValue(makeLot([bid1, bid2], 2, 200000));
    await act(async () => {
      MockWebSocket.instances[0].simulateClose();
    });
    assert.equal(latest?.connectionStatus, "DISCONNECTED");
    assert.equal(latest?.isStale, true);
    assert.equal(latest?.lotData?.bid_count, 1);

    // Backoff de reconexão (máx. 8000 ms + jitter): avança o relógio e o
    // hook abre um novo socket.
    await act(async () => {
      vi.advanceTimersByTime(10000);
    });
    assert.equal(MockWebSocket.instances.length, 2);
    assert.equal(latest?.connectionStatus, "RECONNECTING");

    // onopen da reconexão dispara reloadLot: preço e histórico passam a
    // refletir o lance perdido, sem refresh manual.
    await act(async () => {
      MockWebSocket.instances[1].simulateOpen();
    });
    await act(async () => {});
    assert.equal(mockGetById.mock.calls.length, 2);
    assert.equal(latest?.connectionStatus, "CONNECTED");
    assert.equal(latest?.isResyncing, false);
    assert.equal(latest?.isStale, false);
    assert.equal(latest?.lotData?.bid_count, 2);
    assert.equal(latest?.lotData?.current_bid_cents, 200000);
    assert.deepEqual(
      latest?.bidsHistory.map((b) => b.id),
      ["bid-2", "bid-1"],
    );

    // Dedup por id preservado: o lance ressincronizado que chega de novo
    // via NEW_BID não duplica o histórico.
    await act(async () => {
      MockWebSocket.instances[1].simulateMessage({
        event: "NEW_BID",
        lot_id: "lot-1",
        current_bid_cents: 200000,
        bid_count: 2,
        bid: bid2,
      });
    });
    assert.deepEqual(
      latest?.bidsHistory.map((b) => b.id),
      ["bid-2", "bid-1"],
    );
  });

  it("mantém os dados marcados como desatualizados quando a ressincronização falha", async () => {
    const bid1 = makeBid("bid-1", 1, 150000);
    mockGetById.mockResolvedValue(makeLot([bid1], 1, 150000));

    await renderProbe();
    await act(async () => {
      MockWebSocket.instances[0].simulateOpen();
    });

    mockGetById.mockRejectedValue(new Error("Rede indisponível"));
    await act(async () => {
      MockWebSocket.instances[0].simulateClose();
    });
    assert.equal(latest?.isStale, true);

    await act(async () => {
      vi.advanceTimersByTime(10000);
    });
    await act(async () => {
      MockWebSocket.instances[1].simulateOpen();
    });
    await act(async () => {});

    assert.equal(mockGetById.mock.calls.length, 2);
    assert.equal(latest?.connectionStatus, "CONNECTED");
    assert.equal(latest?.isResyncing, false);
    assert.equal(latest?.isStale, true);
    assert.equal(latest?.error, "Rede indisponível");
  });
});
