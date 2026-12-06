import assert from "node:assert/strict";
import { useState } from "react";
import { MemoryRouter } from "react-router-dom";

// Habilita o act() do React 18 neste ambiente jsdom.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, it, vi } from "vitest";
import { BidControlPanel } from "../components/auction/BidControlPanel.tsx";
import type { Lot, User, Wallet } from "../types/api.ts";

// E-33: primeiros testes de componente do projeto (Testing Library).
// Cobrem o fluxo crítico do BidControlPanel no comportamento atual
// (F-1/F-2): botões rápidos, validação local antes do POST, estados de
// liderança, usuário sem login/leiloeiro e envio em andamento.

function makeLot(overrides: Partial<Lot> = {}): Lot {
  const now = Date.now();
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
    current_bid_cents: 150000,
    leader_masked_name: "Licitante ****",
    start_time: new Date(now - 3600_000).toISOString(),
    end_time: new Date(now + 24 * 3600_000).toISOString(),
    original_end_time: new Date(now + 24 * 3600_000).toISOString(),
    extension_count: 0,
    status: "LIVE",
    bid_count: 1,
    head_hash: "a".repeat(64),
    cancelled_at: null,
    settled_at: null,
    created_at: new Date(now - 7200_000).toISOString(),
    certificate: null,
    bids: [],
    is_user_leading: false,
    has_user_participated: false,
    ...overrides,
  };
}

function makeUser(overrides: Partial<User> = {}): User {
  return {
    id: "user-1",
    name: "Licitante 1",
    email: "licitante1@teste.com",
    role: "BIDDER",
    public_code: "LIC-1",
    masked_name: "Licitante ****",
    created_at: "2026-12-05T08:00:00Z",
    ...overrides,
  };
}

function makeWallet(availableBalanceCents: number): Wallet {
  return {
    id: "wallet-1",
    user_id: "user-1",
    total_balance_cents: availableBalanceCents,
    committed_balance_cents: 0,
    available_balance_cents: availableBalanceCents,
  };
}

interface PanelOptions {
  lot?: Lot;
  minRequiredCents?: number;
  initialInput?: string;
  user?: User | null;
  wallet?: Wallet | null;
  isLeader?: boolean;
  isOutbid?: boolean;
  isSubmittingBid?: boolean;
  bidFeedback?: { type: "success" | "error"; message: string } | null;
}

function renderPanel(options: PanelOptions = {}) {
  const mockSubmitBid = vi.fn<(cents: number) => Promise<void>>(async () => {});
  const mockReloadLot = vi.fn();
  const {
    lot = makeLot(),
    minRequiredCents = 480000,
    initialInput = "4800,00",
    user = makeUser(),
    wallet = makeWallet(1000000),
    isLeader = false,
    isOutbid = false,
    isSubmittingBid = false,
    bidFeedback = null,
  } = options;

  function Wrapper() {
    const [customBidInput, setCustomBidInput] = useState(initialInput);
    return (
      <MemoryRouter>
        <BidControlPanel
          lot={lot}
          minRequiredCents={minRequiredCents}
          customBidInput={customBidInput}
          onCustomBidInputChange={setCustomBidInput}
          onSubmitBid={mockSubmitBid}
          onReloadLot={mockReloadLot}
          isSubmittingBid={isSubmittingBid}
          bidFeedback={bidFeedback}
          user={user}
          wallet={wallet}
          isLeader={isLeader}
          isOutbid={isOutbid}
        />
      </MemoryRouter>
    );
  }

  const rendered = render(<Wrapper />);
  return { ...rendered, mockSubmitBid, mockReloadLot };
}

function submitButton(): HTMLElement {
  return screen.getByRole("button", { name: "Dar lance" });
}

function bidInput(): HTMLElement {
  return screen.getByLabelText("Valor do lance em reais");
}

describe("BidControlPanel — fluxo crítico do lance (F-1/F-2, E-33)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("mostra lance atual, incremento mínimo e lance mínimo necessário", () => {
    renderPanel();
    assert.match(screen.getByText("Ao vivo").textContent ?? "", /Ao vivo/);
    assert.match(document.body.textContent ?? "", /R\$ 1\.500,00/);
    assert.match(document.body.textContent ?? "", /R\$ 50,00/);
    assert.match(
      document.body.textContent ?? "",
      /Lance mínimo necessário:.*R\$ 4\.800,00/s,
    );
  });

  it("botão rápido 'Mínimo' envia o mínimo exigido", () => {
    const { mockSubmitBid } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: /Mínimo/ }));
    assert.equal(mockSubmitBid.mock.calls.length, 1);
    assert.equal(mockSubmitBid.mock.calls[0][0], 480000);
  });

  it("botão rápido '+ 2 incrementos' envia mínimo + 2 incrementos", () => {
    const { mockSubmitBid } = renderPanel();
    fireEvent.click(screen.getByRole("button", { name: /\+ 2 incrementos/ }));
    assert.equal(mockSubmitBid.mock.calls[0][0], 490000);
  });

  it("botão rápido acima do saldo fica desabilitado", () => {
    renderPanel({
      wallet: makeWallet(482000),
    });
    const plusOne = screen.getByRole("button", { name: /\+ 1 incremento/ });
    const plusTwo = screen.getByRole("button", { name: /\+ 2 incrementos/ });
    assert.equal((plusOne as HTMLButtonElement).disabled, true);
    assert.equal((plusTwo as HTMLButtonElement).disabled, true);
    assert.equal(
      (screen.getByRole("button", { name: /Mínimo/ }) as HTMLButtonElement)
        .disabled,
      false,
    );
  });

  it("envia o valor digitado (parse pt-BR) quando válido", () => {
    const { mockSubmitBid } = renderPanel();
    fireEvent.change(bidInput(), { target: { value: "5000,00" } });
    fireEvent.click(submitButton());
    assert.equal(mockSubmitBid.mock.calls.length, 1);
    assert.equal(mockSubmitBid.mock.calls[0][0], 500000);
  });

  it("valor abaixo do mínimo mostra o erro no campo e não chama o POST", () => {
    const { mockSubmitBid } = renderPanel();
    fireEvent.change(bidInput(), { target: { value: "100,00" } });
    fireEvent.click(submitButton());
    assert.equal(mockSubmitBid.mock.calls.length, 0);
    const alert = screen.getByRole("alert");
    assert.match(alert.textContent ?? "", /O lance mínimo é R\$ 4\.800,00/);
  });

  it("valor vazio mostra o erro de valor inválido e não chama o POST", () => {
    const { mockSubmitBid } = renderPanel({ initialInput: "" });
    fireEvent.click(submitButton());
    assert.equal(mockSubmitBid.mock.calls.length, 0);
    assert.match(
      screen.getByRole("alert").textContent ?? "",
      /Informe um valor de lance válido acima de R\$ 0,00/,
    );
  });

  it("valor acima do saldo mostra o erro de saldo e não chama o POST", () => {
    const { mockSubmitBid } = renderPanel();
    fireEvent.change(bidInput(), { target: { value: "20000,00" } });
    fireEvent.click(submitButton());
    assert.equal(mockSubmitBid.mock.calls.length, 0);
    assert.match(
      screen.getByRole("alert").textContent ?? "",
      /Saldo insuficiente: seu saldo disponível é R\$ 10\.000,00/,
    );
  });

  it("o erro do campo some ao digitar de novo", () => {
    renderPanel();
    fireEvent.change(bidInput(), { target: { value: "100,00" } });
    fireEvent.click(submitButton());
    assert.ok(screen.getByRole("alert"));
    fireEvent.change(bidInput(), { target: { value: "5000,00" } });
    assert.equal(screen.queryByRole("alert"), null);
  });

  it("mostra 'VOCÊ ESTÁ GANHANDO' quando o usuário lidera", () => {
    renderPanel({ isLeader: true });
    assert.match(document.body.textContent ?? "", /VOCÊ ESTÁ GANHANDO/);
  });

  it("mostra 'VOCÊ FOI SUPERADO' quando o usuário foi superado", () => {
    renderPanel({ isOutbid: true });
    assert.match(document.body.textContent ?? "", /VOCÊ FOI SUPERADO/);
  });

  it("sem usuário, pede login e não mostra o formulário de lance", () => {
    renderPanel({ user: null });
    assert.match(document.body.textContent ?? "", /Entre como licitante/);
    assert.ok(screen.getByRole("link", { name: "Entrar" }));
    assert.equal(screen.queryByLabelText("Valor do lance em reais"), null);
  });

  it("leiloeiro vê o aviso e não tem formulário de lance", () => {
    renderPanel({ user: makeUser({ role: "AUCTIONEER" }) });
    assert.match(document.body.textContent ?? "", /conectado como leiloeiro/);
    assert.equal(screen.queryByLabelText("Valor do lance em reais"), null);
  });

  it("enquanto envia, o botão mostra 'Enviando...' e fica desabilitado", () => {
    renderPanel({ isSubmittingBid: true });
    const button = screen.getByRole("button", { name: "Enviando..." });
    assert.equal((button as HTMLButtonElement).disabled, true);
  });

  it("feedback de erro da página aparece como alerta", () => {
    renderPanel({
      bidFeedback: { type: "error", message: "Lance rejeitado pelo servidor." },
    });
    assert.match(
      screen.getByRole("alert").textContent ?? "",
      /Lance rejeitado pelo servidor/,
    );
  });

  it("feedback de sucesso aparece com a mensagem", () => {
    renderPanel({
      bidFeedback: { type: "success", message: "Lance registrado!" },
    });
    assert.match(document.body.textContent ?? "", /Lance registrado!/);
  });

  it("nos últimos 2 minutos, avisa que lances prorrogam o encerramento", () => {
    const lot = makeLot({
      end_time: new Date(Date.now() + 60_000).toISOString(),
    });
    renderPanel({ lot });
    assert.match(
      document.body.textContent ?? "",
      /Últimos 2 minutos: novos lances prorrogam o encerramento/,
    );
  });

  it("lote encerrado não mostra o formulário e exibe o certificado", () => {
    const lot = makeLot({
      status: "ENDED",
      certificate: {
        id: "cert-1",
        receipt_code: "RC-1",
        lot_id: "lot-1",
        winner_masked_name: "Licitante ****",
        final_amount_cents: 150000,
        final_bid_hash: "b".repeat(64),
        receipt_signature: "sig",
        settled_at: new Date().toISOString(),
        settled_at_iso: new Date().toISOString(),
      },
    });
    renderPanel({ lot, isLeader: true });
    assert.match(document.body.textContent ?? "", /Encerrado/);
    assert.match(document.body.textContent ?? "", /Lote arrematado/);
    assert.ok(
      screen.getByRole("link", { name: "Ver comprovante de arremate" }),
    );
    assert.equal(screen.queryByLabelText("Valor do lance em reais"), null);
    assert.equal(
      screen.queryByRole("button", { name: "Dar lance" }),
      null,
    );
  });
});
