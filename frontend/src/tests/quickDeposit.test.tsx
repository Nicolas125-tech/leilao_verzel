import assert from "node:assert/strict";
import { act } from "react";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, it, vi } from "vitest";
import { QuickDeposit } from "../components/QuickDeposit.tsx";
import type { Wallet } from "../types/api.ts";

// F-8: depósito rápido de R$ 1.000 pede confirmação e mostra o saldo
// atualizado. Um clique acidental no botão não deposita.

const wallet: Wallet = {
  id: "wallet-1",
  user_id: "user-1",
  total_balance_cents: 500000,
  committed_balance_cents: 100000,
  available_balance_cents: 400000,
};

describe("Depósito rápido com confirmação (F-8)", () => {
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

  function render(deposit: (cents: number) => Promise<Wallet>) {
    act(() => {
      root.render(<QuickDeposit wallet={wallet} deposit={deposit} />);
    });
  }

  function buttonByText(text: string): HTMLButtonElement {
    const button = [...container.querySelectorAll("button")].find((b) =>
      (b.textContent ?? "").trim().startsWith(text),
    );
    assert.ok(button, `botão "${text}" deve existir`);
    return button;
  }

  it("clique em + R$ 1.000 não deposita: abre a confirmação com os saldos", () => {
    const deposit = vi.fn(async () => wallet);
    render(deposit);
    act(() => {
      buttonByText("+ R$ 1.000").click();
    });
    assert.equal(deposit.mock.calls.length, 0, "depósito não foi chamado");
    const dialog = container.querySelector('[role="alertdialog"]');
    assert.ok(dialog, "modal de confirmação aberto");
    assert.match(dialog.textContent ?? "", /Depositar R\$\s?1\.000,00\?/);
    assert.match(dialog.textContent ?? "", /R\$\s?4\.000,00/);
    assert.match(dialog.textContent ?? "", /R\$\s?5\.000,00/);
  });

  it("cancelar fecha sem depositar", () => {
    const deposit = vi.fn(async () => wallet);
    render(deposit);
    act(() => {
      buttonByText("+ R$ 1.000").click();
    });
    act(() => {
      buttonByText("Cancelar").click();
    });
    assert.equal(deposit.mock.calls.length, 0);
    assert.equal(container.querySelector('[role="alertdialog"]'), null);
  });

  it("confirmar deposita 100000 centavos e mostra o novo saldo", async () => {
    const updated: Wallet = {
      ...wallet,
      total_balance_cents: 600000,
      available_balance_cents: 500000,
    };
    const deposit = vi.fn(async () => updated);
    render(deposit);
    act(() => {
      buttonByText("+ R$ 1.000").click();
    });
    await act(async () => {
      buttonByText("Confirmar depósito").click();
    });
    assert.equal(deposit.mock.calls.length, 1);
    assert.deepEqual(deposit.mock.calls[0], [100000]);
    assert.equal(container.querySelector('[role="alertdialog"]'), null);
    const status = container.querySelector('[role="status"]');
    assert.ok(status, "feedback de sucesso exibido");
    assert.match(status.textContent ?? "", /Novo saldo disponível: R\$\s?5\.000,00/);
  });

  it("erro no depósito mostra alerta e não finge sucesso", async () => {
    const deposit = vi.fn(async () => {
      throw new Error("Saldo indisponível no provedor.");
    });
    render(deposit);
    act(() => {
      buttonByText("+ R$ 1.000").click();
    });
    await act(async () => {
      buttonByText("Confirmar depósito").click();
    });
    const alert = container.querySelector('[role="alert"]');
    assert.ok(alert);
    assert.match(alert.textContent ?? "", /Saldo indisponível no provedor/);
  });
});
