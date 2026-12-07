import React, { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import type {
  AuctioneerDashboard,
  Lot,
  LotStatus,
} from "../../types/api.ts";
import { formatBrlCents } from "../../utils/formatters.ts";

function formatStatusPt(status: LotStatus): string {
  switch (status) {
    case "LIVE":
      return "Ao vivo";
    case "SCHEDULED":
      return "Agendado";
    case "ENDED":
      return "Encerrado";
    case "CANCELLED":
      return "Cancelado";
    default:
      return status;
  }
}

interface AuctionLotsTableProps {
  dashboard: AuctioneerDashboard | null;
  isLoading: boolean;
  onCancelLot: (lotId: string, lotNumber: number) => Promise<void>;
}

export const AuctionLotsTable: React.FC<AuctionLotsTableProps> = ({
  dashboard,
  isLoading,
  onCancelLot,
}) => {
  const [statusFilter, setStatusFilter] = useState<string>("ALL");
  // F-7: cancelar é destrutivo e irreversível — o clique em "Cancelar" só
  // abre o modal de confirmação; a API só é chamada após confirmar.
  const [lotPendingCancel, setLotPendingCancel] = useState<Lot | null>(null);
  const [isCancelling, setIsCancelling] = useState<boolean>(false);
  const keepLotButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!lotPendingCancel) return;
    // Foco inicial no botão seguro ("Manter lote"), nunca no destrutivo.
    keepLotButtonRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setLotPendingCancel(null);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [lotPendingCancel]);

  const handleConfirmCancel = async () => {
    if (!lotPendingCancel || isCancelling) return;
    setIsCancelling(true);
    try {
      await onCancelLot(lotPendingCancel.id, lotPendingCancel.lot_number);
      setLotPendingCancel(null);
    } finally {
      setIsCancelling(false);
    }
  };
  const [searchFilter, setSearchFilter] = useState<string>("");

  const counts = useMemo(() => {
    const lots = dashboard?.lots ?? [];
    return {
      all: lots.length,
      live: lots.filter((l) => l.status === "LIVE").length,
      scheduled: lots.filter((l) => l.status === "SCHEDULED").length,
      ended: lots.filter((l) => l.status === "ENDED").length,
      cancelled: lots.filter((l) => l.status === "CANCELLED").length,
    };
  }, [dashboard?.lots]);

  const filteredLots = useMemo(() => {
    if (!dashboard?.lots) return [];
    return dashboard.lots.filter((lot) => {
      if (statusFilter !== "ALL" && lot.status !== statusFilter) {
        return false;
      }
      if (searchFilter.trim()) {
        const q = searchFilter.toLowerCase();
        const matchesNum = String(lot.lot_number).includes(q);
        const matchesTitle = lot.title.toLowerCase().includes(q);
        const matchesArtist = lot.artist.toLowerCase().includes(q);
        if (!matchesNum && !matchesTitle && !matchesArtist) {
          return false;
        }
      }
      return true;
    });
  }, [dashboard?.lots, statusFilter, searchFilter]);

  return (
    <div className="mt-6">
      {dashboard && (
        <section className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <div className="rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface p-5 shadow-card">
            <span className="text-[11px] font-medium uppercase tracking-wider text-paper-subtext dark:text-charcoal-subtext">
              Faturamento total recebido
            </span>
            <p className="mt-2 font-mono text-2xl font-bold tabular-nums text-status-winning">
              {formatBrlCents(dashboard.total_revenue_cents)}
            </p>
          </div>

          <div className="rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface p-5 shadow-card">
            <span className="text-[11px] font-medium uppercase tracking-wider text-paper-subtext dark:text-charcoal-subtext">
              Lotes liquidados com vencedor
            </span>
            <p className="mt-2 font-mono text-2xl font-bold tabular-nums text-paper-text dark:text-charcoal-text">
              {dashboard.settled_with_winner_count}
            </p>
          </div>

          <div className="rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface p-5 shadow-card">
            <span className="text-[11px] font-medium uppercase tracking-wider text-paper-subtext dark:text-charcoal-subtext">
              Lotes ativos (ao vivo ou agendados)
            </span>
            <p className="mt-2 font-mono text-2xl font-bold tabular-nums text-paper-text dark:text-charcoal-text">
              {dashboard.active_lots_count}
            </p>
          </div>
        </section>
      )}

      <section className="mt-6 rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface shadow-card">
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-paper-border dark:border-charcoal-border px-6 py-4">
          <h2 className="font-serif text-xl font-bold tracking-tight text-paper-text dark:text-charcoal-text">
            Lotes publicados
          </h2>

          <div className="flex flex-wrap items-center gap-2">
            <input
              type="search"
              value={searchFilter}
              onChange={(e) => setSearchFilter(e.target.value)}
              placeholder="Filtrar por título, artista ou lote #..."
              className="h-[34px] w-60 sm:w-72 rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-bg dark:bg-charcoal-bg px-3 text-xs text-paper-text dark:text-charcoal-text placeholder:text-paper-subtext focus:border-gold focus:outline-none"
            />
          </div>
        </div>

        <div className="border-b border-paper-border dark:border-charcoal-border bg-paper-muted/20 dark:bg-charcoal-muted/20 px-6 py-2.5">
          <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="Filtrar lotes por status">
            {[
              { key: "ALL", label: `Todos (${counts.all})` },
              { key: "LIVE", label: `Ao vivo (${counts.live})` },
              { key: "SCHEDULED", label: `Agendados (${counts.scheduled})` },
              { key: "ENDED", label: `Encerrados (${counts.ended})` },
              { key: "CANCELLED", label: `Cancelados (${counts.cancelled})` },
            ].map((tab) => {
              const isActive = statusFilter === tab.key;
              return (
                <button
                  key={tab.key}
                  type="button"
                  onClick={() => setStatusFilter(tab.key)}
                  className={`rounded-full border px-3 py-0.5 text-[11px] font-medium uppercase tracking-wider transition-all ${
                    isActive
                      ? "border-primary bg-primary text-white shadow-sm dark:border-gold dark:bg-gold dark:text-charcoal-bg"
                      : "border-paper-border bg-paper-surface text-paper-subtext hover:border-paper-text hover:text-paper-text dark:border-charcoal-border dark:bg-charcoal-surface dark:text-charcoal-subtext dark:hover:text-charcoal-text"
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>
        </div>

        {isLoading ? (
          <div className="p-6 text-sm text-paper-subtext dark:text-charcoal-subtext">
            Carregando lotes...
          </div>
        ) : !dashboard || dashboard.lots.length === 0 ? (
          <div className="p-6 font-serif italic text-sm text-paper-subtext dark:text-charcoal-subtext">
            Nenhum lote publicado ainda. Use a aba Catalogar Nova Obra.
          </div>
        ) : filteredLots.length === 0 ? (
          <div className="p-6 font-serif italic text-sm text-paper-subtext dark:text-charcoal-subtext">
            Nenhum lote corresponde aos filtros selecionados.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-paper-border dark:border-charcoal-border bg-paper-muted/50 dark:bg-charcoal-muted/50 text-[11px] uppercase tracking-wider font-medium text-paper-subtext dark:text-charcoal-subtext">
                  <th className="px-5 py-3">Lote</th>
                  <th className="px-5 py-3">Obra / Artista</th>
                  <th className="px-5 py-3">Status</th>
                  <th className="px-5 py-3 text-right">Lances</th>
                  <th className="px-5 py-3 text-right">Maior oferta / Inicial</th>
                  <th className="px-5 py-3">Líder / Vencedor</th>
                  <th className="px-5 py-3 text-right">Ações</th>
                </tr>
              </thead>
              <tbody>
                {filteredLots.map((lot) => (
                  <tr
                    key={lot.id}
                    className="border-b border-paper-border dark:border-charcoal-border last:border-b-0 hover:bg-paper-muted/30 dark:hover:bg-charcoal-muted/30 transition-colors"
                  >
                    <td className="px-5 py-3.5 font-mono text-xs font-semibold tabular-nums">
                      #{lot.lot_number}
                    </td>
                    <td className="px-5 py-3.5">
                      <Link
                        to={`/lots/${lot.id}`}
                        className="font-serif text-sm font-bold text-paper-text dark:text-charcoal-text hover:text-primary dark:hover:text-gold transition-colors"
                      >
                        {lot.title}
                      </Link>
                      <span className="block font-serif italic text-xs text-paper-subtext dark:text-charcoal-subtext">
                        {lot.artist}
                      </span>
                    </td>
                    <td className="px-5 py-3.5">
                      <span className="font-mono text-xs uppercase tracking-wider">
                        {formatStatusPt(lot.status)}
                      </span>
                    </td>
                    <td className="px-5 py-3.5 text-right font-mono text-xs tabular-nums">
                      {lot.bid_count}
                    </td>
                    <td className="px-5 py-3.5 text-right font-mono text-xs font-semibold tabular-nums text-primary dark:text-gold">
                      {formatBrlCents(
                        lot.current_bid_cents !== null
                          ? lot.current_bid_cents
                          : lot.starting_bid_cents,
                      )}
                    </td>
                    <td className="px-5 py-3.5 font-mono text-xs text-paper-subtext dark:text-charcoal-subtext">
                      {lot.leader_masked_name || "Sem lances"}
                    </td>
                    <td className="px-5 py-3.5 text-right">
                      <div className="flex items-center justify-end gap-2">
                        {lot.certificate && (
                          <Link
                            to={`/receipts/${lot.certificate.receipt_code}`}
                            className="rounded-sm border border-gold/70 dark:border-gold bg-gold/10 px-2.5 py-1 text-xs font-medium text-gold hover:bg-gold/20 transition-colors"
                          >
                            Comprovante
                          </Link>
                        )}
                        <Link
                          to={`/lots/${lot.id}`}
                          className="rounded-sm border border-paper-border dark:border-charcoal-border px-2.5 py-1 text-xs font-medium text-paper-text dark:text-charcoal-text hover:border-paper-text"
                        >
                          Ver
                        </Link>
                        {lot.status !== "CANCELLED" && lot.status !== "ENDED" && (
                          <button
                            type="button"
                            onClick={() => setLotPendingCancel(lot)}
                            className="rounded-sm border border-status-outbid/40 bg-status-outbid/10 px-2.5 py-1 text-xs font-medium text-status-outbid hover:bg-status-outbid hover:text-white transition-colors"
                          >
                            Cancelar
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {lotPendingCancel && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 px-4"
          onClick={() => {
            if (!isCancelling) setLotPendingCancel(null);
          }}
        >
          <div
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="cancel-lot-title"
            aria-describedby="cancel-lot-description"
            className="w-full max-w-md rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface p-6 shadow-card"
            onClick={(event) => event.stopPropagation()}
          >
            <h2
              id="cancel-lot-title"
              className="font-serif text-xl font-bold text-paper-text dark:text-charcoal-text"
            >
              Cancelar o lote #{lotPendingCancel.lot_number}?
            </h2>
            <p
              id="cancel-lot-description"
              className="mt-2 text-sm text-paper-subtext dark:text-charcoal-subtext"
            >
              Você está prestes a cancelar{" "}
              <strong className="text-paper-text dark:text-charcoal-text">
                {lotPendingCancel.title}
              </strong>
              {lotPendingCancel.current_bid_cents !== null
                ? `, com maior oferta de ${formatBrlCents(lotPendingCancel.current_bid_cents)}`
                : ""}
              . O saldo comprometido do líder será estornado e o
              cancelamento é irreversível.
            </p>
            <div className="mt-5 flex flex-wrap justify-end gap-2">
              <button
                ref={keepLotButtonRef}
                type="button"
                disabled={isCancelling}
                onClick={() => setLotPendingCancel(null)}
                className="rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface px-4 py-2 text-xs font-semibold uppercase tracking-wider text-paper-text dark:text-charcoal-text hover:border-paper-text dark:hover:border-charcoal-text disabled:opacity-50"
              >
                Manter lote
              </button>
              <button
                type="button"
                disabled={isCancelling}
                onClick={() => void handleConfirmCancel()}
                className="rounded-sm border border-status-outbid bg-status-outbid px-4 py-2 text-xs font-semibold uppercase tracking-wider text-white hover:opacity-90 disabled:opacity-50"
              >
                {isCancelling
                  ? "Cancelando..."
                  : `Sim, cancelar lote #${lotPendingCancel.lot_number}`}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
