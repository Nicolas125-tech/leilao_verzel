import assert from "node:assert/strict";
import { act } from "react";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, it, vi } from "vitest";
import { AuctionLotsTable } from "../components/dashboard/AuctionLotsTable.tsx";
import type { AuctioneerDashboard, Lot } from "../types/api.ts";

// F-7: cancelar lote exige confirmação explícita no modal. O clique
// acidental em "Cancelar" não pode chamar a API.

function makeLot(): Lot {
  return {
    id: "lot-1",
    lot_number: 7,
    external_artwork_id: "ext-1",
    title: "Noite Estrelada",
    artist: "Van Gogh",
    date_display: "1889",
    medium_display: "Óleo sobre tela",
    image_url: "",
    attributes_json: {},
    starting_bid_cents: 100000,
    min_increment_cents: 5000,
    current_bid_cents: 150000,
    leader_masked_name: "LIC-AB12 (N***o B.)",
    start_time: new Date().toISOString(),
    end_time: new Date().toISOString(),
    original_end_time: new Date().toISOString(),
    extension_count: 0,
    status: "LIVE",
    bid_count: 3,
    head_hash: "a".repeat(64),
    cancelled_at: null,
    settled_at: null,
    created_at: new Date().toISOString(),
    certificate: null,
    bids: [],
    is_user_leading: false,
    has_user_participated: false,
  };
}

const dashboard: AuctioneerDashboard = {
  total_revenue_cents: 0,
  settled_with_winner_count: 0,
  active_lots_count: 1,
  lots: [makeLot()],
};

describe("Confirmação ao cancelar lote (F-7)", () => {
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
  });

  function render(onCancelLot: (id: string, n: number) => Promise<void>) {
    act(() => {
      root.render(
        <MemoryRouter>
          <AuctionLotsTable
            dashboard={dashboard}
            isLoading={false}
            onCancelLot={onCancelLot}
          />
        </MemoryRouter>,
      );
    });
  }

  function buttonByText(text: string): HTMLButtonElement {
    const button = [...container.querySelectorAll("button")].find((b) =>
      (b.textContent ?? "").trim().startsWith(text),
    );
    assert.ok(button, `botão "${text}" deve existir`);
    return button;
  }

  it("clique acidental em Cancelar não cancela: só abre o modal", () => {
    const onCancelLot = vi.fn(async () => {});
    render(onCancelLot);

    act(() => {
      buttonByText("Cancelar").click();
    });

    assert.equal(onCancelLot.mock.calls.length, 0, "API não foi chamada");
    const dialog = container.querySelector('[role="alertdialog"]');
    assert.ok(dialog, "modal de confirmação aberto");
    assert.match(dialog.textContent ?? "", /Cancelar o lote #7\?/);
    assert.match(dialog.textContent ?? "", /estornado/);
    assert.match(dialog.textContent ?? "", /irreversível/);
  });

  it("Manter lote fecha o modal sem cancelar", () => {
    const onCancelLot = vi.fn(async () => {});
    render(onCancelLot);
    act(() => {
      buttonByText("Cancelar").click();
    });
    act(() => {
      buttonByText("Manter lote").click();
    });
    assert.equal(onCancelLot.mock.calls.length, 0);
    assert.equal(container.querySelector('[role="alertdialog"]'), null);
  });

  it("confirmar no modal chama o cancelamento uma vez", async () => {
    const onCancelLot = vi.fn(async () => {});
    render(onCancelLot);
    act(() => {
      buttonByText("Cancelar").click();
    });
    await act(async () => {
      buttonByText("Sim, cancelar lote #7").click();
    });
    assert.equal(onCancelLot.mock.calls.length, 1);
    assert.deepEqual(onCancelLot.mock.calls[0], ["lot-1", 7]);
    assert.equal(container.querySelector('[role="alertdialog"]'), null);
  });
});
