import React, { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { Volume2, VolumeX } from "lucide-react";
import { BidControlPanel } from "../components/auction/BidControlPanel.tsx";
import { BidHistoryFeed } from "../components/auction/BidHistoryFeed.tsx";
import { LotArtworkDetails } from "../components/auction/LotArtworkDetails.tsx";
import { useAuth } from "../context/AuthContext.tsx";
import { useWallet } from "../context/WalletContext.tsx";
import { useAuctionAudio } from "../hooks/useAuctionAudio.ts";
import { useLotWebSocket } from "../hooks/useLotWebSocket.ts";
import { lotsApi } from "../services/api.ts";
import {
  nextBidInputValue,
  validateBidAmount,
} from "../utils/bidValidation.ts";
import { formatBrlCents } from "../utils/formatters.ts";
import {
  makeOptimisticBid,
  withOptimisticBid,
  type OptimisticBid,
} from "../utils/optimisticBid.ts";

export const LiveAuctionPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const { user } = useAuth();
  const { wallet, refreshWallet } = useWallet();
  const {
    lotData,
    bidsHistory,
    connectionStatus,
    error,
    reloadLot,
    isResyncing,
    isStale,
  } = useLotWebSocket(id);
  const { isMuted, toggleMute, playBidSound, playGavelSound } =
    useAuctionAudio();

  const [customBidInput, setCustomBidInput] = useState<string>("");
  const [isSubmittingBid, setIsSubmittingBid] = useState<boolean>(false);
  // F-5: lance otimista exibido no feed enquanto o POST não confirma.
  const [pendingBid, setPendingBid] = useState<OptimisticBid | null>(null);
  const [bidFeedback, setBidFeedback] = useState<{
    type: "success" | "error";
    message: string;
  } | null>(null);

  const prevBidCountRef = useRef<number | null>(null);
  const prevStatusRef = useRef<string | null>(null);
  // F-1: o input vive no BidControlPanel, mas o valor é controlado aqui.
  // Guardamos o valor atual e o mínimo anterior em refs para que o efeito
  // abaixo só rode quando o mínimo muda — nunca a cada tecla digitada.
  const customBidInputRef = useRef(customBidInput);
  customBidInputRef.current = customBidInput;
  const prevMinRequiredCentsRef = useRef<number>(0);

  const minRequiredCents = lotData
    ? lotData.current_bid_cents !== null
      ? lotData.current_bid_cents + lotData.min_increment_cents
      : lotData.starting_bid_cents
    : 0;

  // F-1: o mínimo muda a cada lance de terceiros via WS. Antes, o input era
  // sobrescrito sempre — apagando o valor que o usuário estava digitando.
  // Agora só preenchemos na primeira carga ou quando o campo ainda contém
  // o mínimo anterior (ou seja, o usuário não digitou nada diferente).
  useEffect(() => {
    const nextValue = nextBidInputValue(
      customBidInputRef.current,
      prevMinRequiredCentsRef.current,
      minRequiredCents,
    );
    if (nextValue !== null) {
      setCustomBidInput(nextValue);
    }
    prevMinRequiredCentsRef.current = minRequiredCents;
  }, [minRequiredCents]);

  useEffect(() => {
    if (!lotData) return;

    if (
      prevBidCountRef.current !== null &&
      lotData.bid_count > prevBidCountRef.current
    ) {
      playBidSound();
    }
    if (
      prevStatusRef.current === "LIVE" &&
      lotData.status === "ENDED"
    ) {
      playGavelSound();
    }

    prevBidCountRef.current = lotData.bid_count;
    prevStatusRef.current = lotData.status;
  }, [lotData, playBidSound, playGavelSound]);

  if (error && !lotData) {
    return (
      <main className="mx-auto max-w-[1280px] px-4 py-12 sm:px-6">
        <div
          role="alert"
          className="rounded-sm border border-status-outbid bg-status-outbid/10 p-6 text-status-outbid shadow-card"
        >
          <h1 className="font-serif text-2xl font-bold">
            Lote indisponível
          </h1>
          <p className="mt-2 text-sm">{error}</p>
          <Link
            to="/"
            className="mt-4 inline-block text-xs font-medium uppercase tracking-wider underline"
          >
            Voltar para a vitrine
          </Link>
        </div>
      </main>
    );
  }

  if (!lotData) {
    return (
      <main className="mx-auto max-w-[1280px] px-4 py-12 sm:px-6">
        <div className="rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface p-8 text-sm text-paper-subtext dark:text-charcoal-subtext shadow-card">
          Carregando lote...
        </div>
      </main>
    );
  }

  const isLeader = Boolean(user && lotData.is_user_leading);
  const hasParticipated = Boolean(
    user &&
      (lotData.has_user_participated ||
        bidsHistory.some((b) => b.is_own_bid)),
  );
  const isOutbid = hasParticipated && !isLeader;

  const handleBidSubmission = async (amountCents: number) => {
    if (!id) return;
    setBidFeedback(null);

    // F-2: valida localmente (mínimo, saldo, status, valor inválido) antes
    // de qualquer chamada à API — o erro aparece na hora, junto ao campo,
    // em vez de só depois do round-trip com a mensagem genérica do servidor.
    // Também cobre os botões rápidos, que passam por aqui.
    const validationError = validateBidAmount({
      amountCents,
      minRequiredCents,
      availableBalanceCents: wallet
        ? wallet.available_balance_cents
        : null,
      lotStatus: lotData.status,
    });
    if (validationError) {
      setBidFeedback({ type: "error", message: validationError });
      return;
    }

    // F-5: insere o lance no feed imediatamente, marcado "confirmando…",
    // antes de qualquer await — a confirmação visual não espera o POST.
    setPendingBid(
      makeOptimisticBid({
        lotId: id,
        amountCents,
        bidderMaskedName: user?.masked_name ?? "Você",
        nextSequenceNumber:
          (bidsHistory[0]?.sequence_number ?? lotData.bid_count) + 1,
      }),
    );
    setIsSubmittingBid(true);
    try {
      const created = await lotsApi.placeBid(id, amountCents);
      // Feedback de sucesso na hora; os refetches necessários (lote e
      // carteira) rodam em segundo plano e o pendente sai quando o lote
      // recarregado (ou o evento WS) trouxer o lance real.
      setBidFeedback({
        type: "success",
        message: created.extension_triggered
          ? `Lance #${created.sequence_number} (${formatBrlCents(created.amount_cents)}) confirmado. Tempo prorrogado em +2 minutos.`
          : `Lance #${created.sequence_number} (${formatBrlCents(created.amount_cents)}) confirmado.`,
      });
      void Promise.allSettled([reloadLot(), refreshWallet()]).finally(() =>
        setPendingBid(null),
      );
    } catch (err) {
      // Reversão: o lance otimista some do feed.
      setPendingBid(null);
      setBidFeedback({
        type: "error",
        message:
          err instanceof Error
            ? err.message
            : "Não foi possível registrar o lance.",
      });
    } finally {
      setIsSubmittingBid(false);
    }
  };

  return (
    <main className="mx-auto max-w-[1280px] px-4 py-8 sm:px-6">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4 border-b border-paper-border dark:border-charcoal-border pb-4">
        <div className="flex items-center gap-3">
          <Link
            to="/"
            className="text-xs font-medium uppercase tracking-wider underline text-paper-subtext hover:text-paper-text dark:text-charcoal-subtext dark:hover:text-charcoal-text"
          >
            ← Voltar para a vitrine
          </Link>
          <span className="text-xs text-paper-subtext dark:text-charcoal-subtext">
            /
          </span>
          <span className="font-mono text-xs font-semibold tabular-nums">
            Lote #{lotData.lot_number}
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 sm:gap-3">
          <button
            type="button"
            onClick={toggleMute}
            aria-label="Ativar/desativar som dos lances"
            aria-pressed={isMuted}
            className="inline-flex items-center gap-1.5 rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface px-2.5 py-1 text-xs font-medium text-paper-text dark:text-charcoal-text hover:border-paper-text dark:hover:border-charcoal-text transition-colors motion-reduce:transition-none"
          >
            {isMuted ? (
              <VolumeX className="h-3.5 w-3.5 text-paper-subtext dark:text-charcoal-subtext" />
            ) : (
              <Volume2 className="h-3.5 w-3.5 text-primary dark:text-gold" />
            )}
            <span>{isMuted ? "Som desativado" : "Som ativo"}</span>
          </button>

          <span
            className={`rounded-full border px-3 py-1 text-[11px] font-medium uppercase tracking-wider ${
              connectionStatus === "CONNECTED" && !isResyncing
                ? "border-status-winning/50 bg-status-winning/10 text-status-winning"
                : "border-status-warning/50 bg-status-warning/10 text-status-warning"
            }`}
          >
            {connectionStatus === "CONNECTED"
              ? isResyncing
                ? "Ressincronizando..."
                : "Ao vivo"
              : "Reconectando..."}
          </span>
          <Link
            to={`/lots/${lotData.id}/audit`}
            className="rounded-sm border border-paper-border dark:border-charcoal-border bg-paper-surface dark:bg-charcoal-surface px-3 py-1 text-xs font-medium uppercase tracking-wider hover:border-paper-text dark:hover:border-charcoal-text"
          >
            Auditoria
          </Link>
        </div>
      </div>

      {(isStale || isResyncing) && (
        <div
          role="status"
          aria-live="polite"
          className="mb-6 rounded-sm border border-status-warning/50 bg-status-warning/10 px-4 py-2.5 text-sm text-status-warning shadow-card"
        >
          {isResyncing
            ? "Conexão restabelecida — ressincronizando dados do lote. Os valores exibidos podem estar desatualizados."
            : "Dados podem estar desatualizados — a conexão com o pregão foi perdida e ainda não foi restabelecida."}
        </div>
      )}

      <div className="grid grid-cols-1 gap-8 lg:grid-cols-12">
        <LotArtworkDetails lot={lotData} />

        <section className="lg:col-span-5 space-y-6">
          <BidControlPanel
            lot={lotData}
            minRequiredCents={minRequiredCents}
            customBidInput={customBidInput}
            onCustomBidInputChange={setCustomBidInput}
            onSubmitBid={handleBidSubmission}
            onReloadLot={() => void reloadLot()}
            isSubmittingBid={isSubmittingBid}
            bidFeedback={bidFeedback}
            user={user}
            wallet={wallet}
            isLeader={isLeader}
            isOutbid={isOutbid}
          />

          <BidHistoryFeed bids={withOptimisticBid(bidsHistory, pendingBid)} />
        </section>
      </div>
    </main>
  );
};
