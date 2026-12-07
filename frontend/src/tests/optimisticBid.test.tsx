import assert from "node:assert/strict";
import { act } from "react";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;
import { createRoot } from "react-dom/client";
import { describe, it } from "vitest";
import { BidHistoryFeed } from "../components/auction/BidHistoryFeed.tsx";
import type { Bid } from "../types/api.ts";
import {
  makeOptimisticBid,
  withOptimisticBid,
} from "../utils/optimisticBid.ts";

// F-5: lance otimista entra no feed marcado "confirmando…" antes da
// confirmação do servidor, some na reversão (pending = null) e não
// duplica quando o lance real chega.

function makeBid(overrides: Partial<Bid> & { id: string }): Bid {
  return {
    lot_id: "lot-1",
    bidder_masked_name: "LIC-AB12 (N***o B.)",
    sequence_number: 1,
    amount_cents: 100000,
    previous_hash: "0".repeat(64),
    current_hash: "a".repeat(64),
    extension_triggered: false,
    created_at: new Date().toISOString(),
    is_own_bid: false,
    ...overrides,
  };
}

const pending = makeOptimisticBid({
  lotId: "lot-1",
  amountCents: 110000,
  bidderMaskedName: "LIC-CD34 (M***a S.)",
  nextSequenceNumber: 2,
  now: new Date("2026-12-07T10:00:00Z"),
});

describe("Lance otimista (F-5)", () => {
  it("insere o pendente no topo do feed, marcado como pendente", () => {
    const bids = [makeBid({ id: "bid-1", sequence_number: 1 })];
    const merged = withOptimisticBid(bids, pending);
    assert.equal(merged.length, 2);
    assert.equal(merged[0].id, pending.id);
    assert.ok("is_pending" in merged[0] && merged[0].is_pending);
    assert.equal(merged[1].id, "bid-1");
  });

  it("sem pendente (reversão em erro), o feed volta ao estado confirmado", () => {
    const bids = [makeBid({ id: "bid-1", sequence_number: 1 })];
    assert.deepEqual(withOptimisticBid(bids, null), bids);
  });

  it("não duplica quando o lance confirmado equivalente já chegou", () => {
    const confirmed = makeBid({
      id: "bid-2",
      sequence_number: 2,
      amount_cents: 110000,
      is_own_bid: true,
    });
    const bids = [confirmed, makeBid({ id: "bid-1", sequence_number: 1 })];
    const merged = withOptimisticBid(bids, pending);
    assert.equal(merged.length, 2);
    assert.equal(merged[0].id, "bid-2");
  });

  it("mantém o pendente se o topo é lance de terceiro com o mesmo número", () => {
    const other = makeBid({
      id: "bid-2",
      sequence_number: 2,
      amount_cents: 110000,
      is_own_bid: false,
    });
    const merged = withOptimisticBid([other], pending);
    assert.equal(merged.length, 2);
    assert.equal(merged[0].id, pending.id);
  });

  it("feed mostra 'confirmando…' e não conta o pendente como lance", () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    const bids = withOptimisticBid(
      [makeBid({ id: "bid-1", sequence_number: 1 })],
      pending,
    );
    act(() => {
      root.render(<BidHistoryFeed bids={bids} />);
    });
    const text = container.textContent ?? "";
    assert.match(text, /confirmando…/);
    assert.match(text, /Aguardando confirmação do servidor/);
    assert.match(text, /1 lance/);
    act(() => {
      root.unmount();
    });
    container.remove();
  });
});
