import type { Bid } from "../types/api.ts";

// F-5: lance otimista. Ao clicar, o lance entra no feed na hora, marcado
// como "confirmando…", sem esperar POST + refetches (tempo percebido
// < 200 ms). Se o servidor recusar, a página remove o lance pendente
// (reversão); se confirmar, o lance real substitui o pendente.
export interface OptimisticBid extends Bid {
  is_pending: true;
}

export function makeOptimisticBid(params: {
  lotId: string;
  amountCents: number;
  bidderMaskedName: string;
  nextSequenceNumber: number;
  now?: Date;
}): OptimisticBid {
  const now = params.now ?? new Date();
  return {
    id: `optimistic-${now.getTime()}`,
    lot_id: params.lotId,
    bidder_masked_name: params.bidderMaskedName,
    sequence_number: params.nextSequenceNumber,
    amount_cents: params.amountCents,
    previous_hash: "",
    current_hash: "",
    extension_triggered: false,
    created_at: now.toISOString(),
    is_own_bid: true,
    is_pending: true,
  };
}

// Insere o pendente no topo do feed (mais recente primeiro), exceto quando
// o lance confirmado equivalente já chegou (via WS ou refetch): mesmo
// número de sequência, mesmo valor e lance próprio. Nesse caso o pendente
// é descartado para não duplicar a linha.
export function withOptimisticBid(
  bids: Bid[],
  pending: OptimisticBid | null,
): Array<Bid | OptimisticBid> {
  if (!pending) return bids;
  const alreadyConfirmed = bids.some(
    (bid) =>
      bid.is_own_bid &&
      bid.amount_cents === pending.amount_cents &&
      bid.sequence_number === pending.sequence_number,
  );
  return alreadyConfirmed ? bids : [pending, ...bids];
}
