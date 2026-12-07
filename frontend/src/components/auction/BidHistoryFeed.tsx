import React, { useEffect, useRef, useState } from "react";
import type { Bid } from "../../types/api.ts";
import type { OptimisticBid } from "../../utils/optimisticBid.ts";
import { formatBrlCents } from "../../utils/formatters.ts";

interface BidHistoryFeedProps {
  // F-5: pode incluir o lance otimista pendente (is_pending) no topo.
  bids: Array<Bid | OptimisticBid>;
}

// Tempo que o lance mais recente fica destacado após chegar.
const HIGHLIGHT_MS = 2500;

export const BidHistoryFeed: React.FC<BidHistoryFeedProps> = ({ bids }) => {
  const listRef = useRef<HTMLUListElement>(null);
  // `bids` vem ordenado do mais recente para o mais antigo (ver
  // useLotWebSocket): o primeiro item é sempre o lance mais novo.
  const newestId = bids[0]?.id;
  // O pendente otimista ainda não é um lance confirmado: não entra na contagem.
  const confirmedCount = bids.filter(
    (bid) => !("is_pending" in bid && bid.is_pending),
  ).length;
  const [highlightedId, setHighlightedId] = useState<string | undefined>(
    newestId,
  );

  // Novo lance: rola a lista para o topo (onde está o mais recente) e o
  // destaca por alguns segundos. O destaque some sozinho; sem ele o leitor
  // de tela não saberia que algo mudou — a lista é uma live region.
  useEffect(() => {
    if (!newestId) return;
    setHighlightedId(newestId);
    if (listRef.current) {
      listRef.current.scrollTop = 0;
    }
    const timer = window.setTimeout(() => {
      setHighlightedId((current) =>
        current === newestId ? undefined : current,
      );
    }, HIGHLIGHT_MS);
    return () => window.clearTimeout(timer);
  }, [newestId]);
  return (
    <div className="rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface">
      <div className="flex items-center justify-between border-b border-paper-border dark:border-charcoal-border px-5 py-3.5">
        <h2 className="font-sans text-base font-semibold text-paper-text dark:text-charcoal-text">
          Histórico de lances
        </h2>
        <span className="font-mono text-xs tabular-nums text-paper-subtext dark:text-charcoal-subtext">
          {confirmedCount} {confirmedCount === 1 ? "lance" : "lances"}
        </span>
      </div>

      {bids.length === 0 ? (
        <div className="p-6 text-center text-xs text-paper-subtext dark:text-charcoal-subtext">
          Nenhum lance enviado até o momento.
        </div>
      ) : (
        <ul
          ref={listRef}
          role="log"
          aria-live="polite"
          aria-label="Histórico de lances"
          className="divide-y divide-paper-border dark:divide-charcoal-border max-h-[380px] overflow-y-auto"
        >
          {bids.map((bid) => (
            <li
              key={bid.id}
              className={`px-5 py-3.5 transition-colors ${
                bid.id === highlightedId ? "bg-gold/15" : ""
              } ${"is_pending" in bid && bid.is_pending ? "opacity-70" : ""}`}
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-bg dark:bg-charcoal-bg px-1.5 py-0.5 font-mono text-[11px] font-semibold tabular-nums">
                    #{bid.sequence_number}
                  </span>
                  <span className="font-mono text-xs font-semibold text-paper-text dark:text-charcoal-text">
                    {bid.bidder_masked_name}
                  </span>
                  {"is_pending" in bid && bid.is_pending && (
                    <span className="border border-status-warning/60 bg-status-warning/10 px-1.5 py-0.5 font-mono text-[10px] text-status-warning">
                      confirmando…
                    </span>
                  )}
                  {bid.extension_triggered && (
                    <span className="border border-gold/60 bg-gold/10 px-1.5 py-0.5 font-mono text-[10px] text-gold">
                      +2 min
                    </span>
                  )}
                </div>

                <span className="font-mono text-sm font-bold tabular-nums text-paper-text dark:text-charcoal-text">
                  {formatBrlCents(bid.amount_cents)}
                </span>
              </div>

              <div className="mt-1.5 flex items-center justify-between font-mono text-[11px] text-paper-subtext dark:text-charcoal-subtext">
                <span className="tabular-nums">
                  {new Date(bid.created_at).toLocaleTimeString("pt-BR")}
                </span>
                {"is_pending" in bid && bid.is_pending ? (
                  <span>Aguardando confirmação do servidor</span>
                ) : (
                  <span title={bid.current_hash}>
                    Hash: {bid.current_hash.slice(0, 16)}...
                  </span>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};
