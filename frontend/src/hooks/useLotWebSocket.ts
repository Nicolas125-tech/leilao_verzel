import { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "../context/AuthContext.tsx";
import { useWallet } from "../context/WalletContext.tsx";
import { lotsApi } from "../services/api.ts";
import {
  lotWsMessageSchema,
  parseWsPayload,
} from "../services/apiSchemas.ts";
import type { Bid, Lot } from "../types/api.ts";

export type WsConnectionStatus =
  | "CONNECTING"
  | "CONNECTED"
  | "DISCONNECTED"
  | "RECONNECTING";

export interface UseLotWebSocketResult {
  lotData: Lot | null;
  bidsHistory: Bid[];
  connectionStatus: WsConnectionStatus;
  error: string | null;
  reloadLot: () => Promise<boolean>;
  /**
   * True enquanto uma ressincronização pós-reconexão está em andamento
   * (F-3). Enquanto for true, os dados exibidos podem estar desatualizados.
   */
  isResyncing: boolean;
  /**
   * True quando a conexão caiu (ou a ressincronização falhou) e os dados
   * exibidos podem estar desatualizados (F-3). Volta a false quando uma
   * ressincronização conclui com sucesso.
   */
  isStale: boolean;
}

const calculateBackoffWithJitter = (retryCount: number): number => {
  const base = Math.min(1000 * Math.pow(1.5, retryCount), 8000);
  const jitter = Math.floor(Math.random() * 350);
  return base + jitter;
};

export function useLotWebSocket(lotId: string | undefined): UseLotWebSocketResult {
  const { user } = useAuth();
  const { refreshWallet } = useWallet();

  const [lotData, setLotData] = useState<Lot | null>(null);
  const [bidsHistory, setBidsHistory] = useState<Bid[]>([]);
  const [connectionStatus, setConnectionStatus] =
    useState<WsConnectionStatus>("CONNECTING");
  const [error, setError] = useState<string | null>(null);
  const [isResyncing, setIsResyncing] = useState<boolean>(false);
  const [isStale, setIsStale] = useState<boolean>(false);

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const retryCountRef = useRef<number>(0);
  const isMountedRef = useRef<boolean>(true);
  const userRef = useRef(user);
  // True após o primeiro onopen: distingue a conexão inicial de uma
  // reconexão (F-3 — só reconexões precisam ressincronizar).
  const hasConnectedRef = useRef<boolean>(false);

  useEffect(() => {
    userRef.current = user;
  }, [user]);

  /**
   * Recarrega o lote a partir da API, substituindo o histórico pelo estado
   * autoritativo do servidor (dedup por id e ordenação por sequence_number
   * preservados: o servidor devolve os lances e eles são reordenados aqui).
   * Retorna true quando a recarga concluiu com sucesso.
   */
  const reloadLot = useCallback(async (): Promise<boolean> => {
    if (!lotId) return false;
    try {
      const fresh = await lotsApi.getById(lotId);
      if (!isMountedRef.current) return false;
      setLotData(fresh);
      const sortedBids = [...(fresh.bids || [])].sort(
        (a, b) => b.sequence_number - a.sequence_number,
      );
      setBidsHistory(sortedBids);
      setError(null);
      return true;
    } catch (err) {
      if (!isMountedRef.current) return false;
      setError(
        err instanceof Error
          ? err.message
          : "Falha ao carregar dados do lote.",
      );
      return false;
    }
  }, [lotId]);

  // Ref para a versão mais recente de reloadLot, usada dentro do onopen
  // (o efeito da conexão não depende de reloadLot para não recriar o
  // socket a cada render).
  const reloadLotRef = useRef(reloadLot);
  useEffect(() => {
    reloadLotRef.current = reloadLot;
  }, [reloadLot]);

  useEffect(() => {
    void reloadLot();
  }, [reloadLot, user?.id]);

  useEffect(() => {
    if (!lotId) return;
    isMountedRef.current = true;

    const establishConnection = () => {
      if (!isMountedRef.current) return;

      const customWsUrl = (import.meta.env.VITE_WS_URL as string | undefined)?.replace(/\/+$/, "");
      let endpoint: string;
      if (customWsUrl) {
        const normalizedWs = customWsUrl.replace(/^https:\/\//, "wss://").replace(/^http:\/\//, "ws://");
        endpoint = `${normalizedWs}/api/v1/ws/lots/${lotId}`;
      } else {
        const isProd = window.location.hostname !== "localhost" && window.location.hostname !== "127.0.0.1";
        const wsBase = isProd
          ? "wss://leilao-verzel.onrender.com"
          : `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}`;
        endpoint = `${wsBase}/api/v1/ws/lots/${lotId}`;
      }

      setConnectionStatus(
        retryCountRef.current === 0 ? "CONNECTING" : "RECONNECTING",
      );

      const socket = new WebSocket(endpoint);
      wsRef.current = socket;

      socket.onopen = () => {
        if (!isMountedRef.current) return;
        // F-3: a primeira conexão já tem os dados da carga inicial; toda
        // reconexão precisa ressincronizar, porque lances ocorridos
        // durante a queda nunca chegam via WebSocket.
        const isReconnect = hasConnectedRef.current;
        hasConnectedRef.current = true;
        retryCountRef.current = 0;
        setConnectionStatus("CONNECTED");
        if (isReconnect) {
          const socketAtOpen = socket;
          setIsStale(true);
          setIsResyncing(true);
          void reloadLotRef.current().then((ok) => {
            // Ignora o resultado se o componente desmontou ou se outro
            // socket já assumiu (nova queda durante a ressincronização).
            if (!isMountedRef.current || wsRef.current !== socketAtOpen) return;
            setIsResyncing(false);
            if (ok) setIsStale(false);
            // Se falhou, isStale permanece true (e o erro de reloadLot já
            // está em `error`); a próxima mensagem/reconexão tenta de novo.
          });
        }
      };

      socket.onmessage = (event: MessageEvent) => {
        if (!isMountedRef.current) return;
        try {
          // E-13: frame fora do contrato é descartado (com aviso claro),
          // mantendo o último estado válido — nada inválido é renderizado.
          const payload = parseWsPayload(
            lotWsMessageSchema,
            JSON.parse(event.data) as unknown,
            "pregão do lote",
          );
          if (!payload) return;

          switch (payload.event) {
            case "NEW_BID": {
              const incomingBid = payload.bid;
              const activeUser = userRef.current;
              const bidIsOwn = Boolean(
                activeUser &&
                  incomingBid &&
                  (incomingBid.is_own_bid ||
                    incomingBid.bidder_masked_name === activeUser.masked_name),
              );
              const normalizedBid = incomingBid
                ? { ...incomingBid, is_own_bid: bidIsOwn }
                : undefined;

              if (normalizedBid) {
                setBidsHistory((prev) => {
                  const alreadyRegistered = prev.some((b) => b.id === normalizedBid.id);
                  if (alreadyRegistered) return prev;
                  return [normalizedBid, ...prev].sort(
                    (a, b) => b.sequence_number - a.sequence_number,
                  );
                });
              }

              setLotData((prev) => {
                if (!prev) return prev;
                const nextLeaderMasked =
                  payload.leader_masked_name ??
                  normalizedBid?.bidder_masked_name ??
                  prev.leader_masked_name;
                return {
                  ...prev,
                  status: "LIVE",
                  current_bid_cents:
                    payload.current_bid_cents ??
                    normalizedBid?.amount_cents ??
                    prev.current_bid_cents,
                  bid_count:
                    payload.bid_count ??
                    normalizedBid?.sequence_number ??
                    prev.bid_count + 1,
                  leader_masked_name: nextLeaderMasked,
                  is_user_leading: Boolean(
                    activeUser && nextLeaderMasked === activeUser.masked_name,
                  ),
                  has_user_participated: prev.has_user_participated || bidIsOwn,
                  end_time: payload.lot_end_time ?? prev.end_time,
                  extension_count:
                    payload.extension_count ?? prev.extension_count,
                  head_hash:
                    payload.current_hash ??
                    normalizedBid?.current_hash ??
                    prev.head_hash,
                };
              });

              void refreshWallet();
              break;
            }

            case "LOT_SETTLED": {
              setLotData((prev) => {
                if (!prev) return prev;
                return {
                  ...prev,
                  status: "ENDED",
                  settled_at:
                    payload.certificate?.settled_at ?? new Date().toISOString(),
                  certificate: payload.certificate ?? prev.certificate,
                };
              });
              void refreshWallet();
              break;
            }

            case "LOT_CANCELLED": {
              setLotData((prev) => {
                if (!prev) return prev;
                return {
                  ...prev,
                  status: "CANCELLED",
                  cancelled_at: new Date().toISOString(),
                };
              });
              void refreshWallet();
              break;
            }

            case "LOT_EXTENDED": {
              setLotData((prev) => {
                if (!prev) return prev;
                return {
                  ...prev,
                  end_time: payload.new_end_time,
                  extension_count: payload.extension_count,
                };
              });
              break;
            }
          }
        } catch (parseError) {
          console.warn("Falha ao decodificar frame do pregão:", parseError);
        }
      };

      socket.onclose = () => {
        if (!isMountedRef.current) return;
        setConnectionStatus("DISCONNECTED");
        // F-3: a partir da queda, preço e histórico exibidos podem estar
        // desatualizados — o aviso só sai quando a ressincronização
        // pós-reconexão concluir com sucesso.
        setIsStale(true);
        setIsResyncing(false);
        retryCountRef.current += 1;
        const delay = calculateBackoffWithJitter(retryCountRef.current);
        reconnectTimerRef.current = window.setTimeout(() => {
          establishConnection();
        }, delay);
      };

      socket.onerror = () => {
        socket.close();
      };
    };

    establishConnection();

    return () => {
      isMountedRef.current = false;
      if (reconnectTimerRef.current !== null) {
        window.clearTimeout(reconnectTimerRef.current);
      }
      if (wsRef.current) {
        wsRef.current.close();
      }
    };
  }, [lotId, refreshWallet]);

  return {
    lotData,
    bidsHistory,
    connectionStatus,
    error,
    reloadLot,
    isResyncing,
    isStale,
  };
}
