import React, { useEffect, useRef, useState } from "react";
import type { Wallet } from "../types/api.ts";
import { formatBrlCents } from "../utils/formatters.ts";

// F-8: depósito rápido de R$ 1.000 no Header pede confirmação explícita
// (antes era um clique e depositava) e mostra o saldo atualizado depois.
export const QUICK_DEPOSIT_CENTS = 100000;

interface QuickDepositProps {
  wallet: Wallet;
  deposit: (amountCents: number) => Promise<Wallet>;
}

export const QuickDeposit: React.FC<QuickDepositProps> = ({
  wallet,
  deposit,
}) => {
  const [isConfirming, setIsConfirming] = useState(false);
  const [isDepositing, setIsDepositing] = useState(false);
  const [feedback, setFeedback] = useState<{
    type: "success" | "error";
    message: string;
  } | null>(null);
  const cancelButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!isConfirming) return;
    // Foco inicial no botão seguro ("Cancelar").
    cancelButtonRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setIsConfirming(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [isConfirming]);

  const handleConfirmDeposit = async () => {
    if (isDepositing) return;
    setIsDepositing(true);
    setFeedback(null);
    try {
      const updated = await deposit(QUICK_DEPOSIT_CENTS);
      setIsConfirming(false);
      setFeedback({
        type: "success",
        message: `Depósito de ${formatBrlCents(QUICK_DEPOSIT_CENTS)} confirmado. Novo saldo disponível: ${formatBrlCents(updated.available_balance_cents)}.`,
      });
    } catch (err) {
      setIsConfirming(false);
      setFeedback({
        type: "error",
        message:
          err instanceof Error
            ? err.message
            : "Não foi possível concluir o depósito.",
      });
    } finally {
      setIsDepositing(false);
    }
  };

  return (
    <>
      <button
        type="button"
        disabled={isDepositing}
        onClick={() => {
          setFeedback(null);
          setIsConfirming(true);
        }}
        title="Depositar R$ 1.000,00 na carteira"
        className="rounded-sm border border-primary bg-primary px-3 py-1.5 font-sans text-xs font-semibold text-white transition-colors hover:bg-primary-hover disabled:opacity-50 tabular-nums dark:border-gold dark:bg-gold dark:text-charcoal-bg dark:hover:bg-gold-hover shrink-0"
      >
        {isDepositing ? "Depositando..." : "+ R$ 1.000"}
      </button>

      {feedback && (
        <span
          role={feedback.type === "success" ? "status" : "alert"}
          className={`w-full text-right text-xs font-semibold ${
            feedback.type === "success"
              ? "text-status-winning"
              : "text-status-outbid"
          }`}
        >
          {feedback.message}
        </span>
      )}

      {isConfirming && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 px-4"
          onClick={() => {
            if (!isDepositing) setIsConfirming(false);
          }}
        >
          <div
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="quick-deposit-title"
            aria-describedby="quick-deposit-description"
            className="w-full max-w-md rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface p-6 shadow-card"
            onClick={(event) => event.stopPropagation()}
          >
            <h2
              id="quick-deposit-title"
              className="font-serif text-xl font-bold text-paper-text dark:text-charcoal-text"
            >
              Depositar {formatBrlCents(QUICK_DEPOSIT_CENTS)}?
            </h2>
            <p
              id="quick-deposit-description"
              className="mt-2 text-sm text-paper-subtext dark:text-charcoal-subtext"
            >
              Seu saldo disponível passará de{" "}
              {formatBrlCents(wallet.available_balance_cents)} para{" "}
              {formatBrlCents(
                wallet.available_balance_cents + QUICK_DEPOSIT_CENTS,
              )}
              .
            </p>
            <div className="mt-5 flex flex-wrap justify-end gap-2">
              <button
                ref={cancelButtonRef}
                type="button"
                disabled={isDepositing}
                onClick={() => setIsConfirming(false)}
                className="rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface px-4 py-2 text-xs font-semibold uppercase tracking-wider text-paper-text dark:text-charcoal-text hover:border-paper-text dark:hover:border-charcoal-text disabled:opacity-50"
              >
                Cancelar
              </button>
              <button
                type="button"
                disabled={isDepositing}
                onClick={() => void handleConfirmDeposit()}
                className="rounded-sm border border-primary bg-primary px-4 py-2 text-xs font-semibold uppercase tracking-wider text-white hover:bg-primary-hover disabled:opacity-50 dark:border-gold dark:bg-gold dark:text-charcoal-bg dark:hover:bg-gold-hover"
              >
                {isDepositing
                  ? "Depositando..."
                  : `Confirmar depósito de ${formatBrlCents(QUICK_DEPOSIT_CENTS)}`}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
};
