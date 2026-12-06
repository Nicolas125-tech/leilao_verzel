import assert from "node:assert/strict";
import { act } from "react";

// Habilita o act() do React 18 neste ambiente jsdom.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, it, vi } from "vitest";
import { BidHistoryFeed } from "../components/auction/BidHistoryFeed.tsx";
import type { Bid } from "../types/api.ts";

// V-1: o feed de lances é uma live region (role="log" + aria-live) com
// auto-scroll para o lance mais recente e destaque transitório nele.
// Não há @testing-library no projeto, então o teste monta o componente com
// createRoot e inspeciona o DOM (mesmo padrão do teste do useLotWebSocket).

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

describe("BidHistoryFeed (V-1)", () => {
  let container: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
    vi.useRealTimers();
  });

  function render(bids: Bid[]) {
    act(() => {
      root.render(<BidHistoryFeed bids={bids} />);
    });
    return container.querySelector("ul");
  }

  it("expõe o feed como live region e destaca o lance mais recente", () => {
    const bids = [makeBid({ id: "bid-2", sequence_number: 2 }), makeBid({ id: "bid-1", sequence_number: 1 })];
    const list = render(bids);
    assert.ok(list, "a lista deve existir com lances");
    assert.equal(list.getAttribute("role"), "log");
    assert.equal(list.getAttribute("aria-live"), "polite");
    assert.equal(list.getAttribute("aria-label"), "Histórico de lances");

    const items = list.querySelectorAll("li");
    assert.equal(items.length, 2);
    assert.ok(items[0].className.includes("bg-gold/15"), "o lance mais recente começa destacado");
    assert.ok(!items[1].className.includes("bg-gold/15"), "o lance antigo não é destacado");
  });

  it("ao chegar um lance novo, destaca só ele e rola para o topo", () => {
    const bids = [makeBid({ id: "bid-2", sequence_number: 2 }), makeBid({ id: "bid-1", sequence_number: 1 })];
    const list = render(bids);
    assert.ok(list);
    // Simula o usuário tendo rolado a lista para baixo.
    list.scrollTop = 100;

    const updated = [makeBid({ id: "bid-3", sequence_number: 3, amount_cents: 120000 }), ...bids];
    act(() => {
      root.render(<BidHistoryFeed bids={updated} />);
    });
    assert.equal(list.scrollTop, 0, "a lista volta para o topo, onde está o lance novo");
    const items = list.querySelectorAll("li");
    assert.equal(items.length, 3);
    assert.ok(items[0].className.includes("bg-gold/15"), "o lance novo é destacado");
    assert.ok(!items[1].className.includes("bg-gold/15"), "o lance anterior perde o destaque");
  });

  it("o destaque some sozinho após alguns segundos", () => {
    vi.useFakeTimers();
    const bids = [makeBid({ id: "bid-2", sequence_number: 2 }), makeBid({ id: "bid-1", sequence_number: 1 })];
    const list = render(bids);
    assert.ok(list);
    assert.ok(list.querySelectorAll("li")[0].className.includes("bg-gold/15"));
    act(() => {
      vi.advanceTimersByTime(2600);
    });
    assert.ok(!list.querySelectorAll("li")[0].className.includes("bg-gold/15"), "o destaque expirou");
  });

  it("sem lances, mostra o estado vazio sem a lista", () => {
    render([]);
    assert.equal(container.querySelector("ul"), null);
    assert.match(container.textContent ?? "", /Nenhum lance enviado até o momento/);
  });
});
