import { formatBrlCents, parseBrlToCents } from "./formatters.ts";

/**
 * Validação client-side do lance (F-2, auditoria §2.2/§3.2).
 *
 * Centraliza as regras que antes só existiam no servidor — e por isso o erro
 * só aparecia depois do round-trip, com a mensagem genérica da API:
 * valor inválido, lance abaixo do mínimo, saldo insuficiente e lote fora
 * de LIVE. Retorna a mensagem de erro a exibir junto ao campo, ou `null`
 * quando o lance pode seguir para o POST.
 */
export interface BidValidationInput {
  amountCents: number;
  minRequiredCents: number;
  /** Saldo disponível em centavos; `null` quando a carteira ainda não carregou — nesse caso a checagem de saldo fica para o servidor. */
  availableBalanceCents: number | null;
  lotStatus: string;
}

export function validateBidAmount({
  amountCents,
  minRequiredCents,
  availableBalanceCents,
  lotStatus,
}: BidValidationInput): string | null {
  if (!Number.isFinite(amountCents) || amountCents <= 0) {
    return "Informe um valor de lance válido acima de R$ 0,00.";
  }
  if (lotStatus !== "LIVE") {
    return "Este lote não está mais ao vivo. Recarregue a página para ver o status atual.";
  }
  if (amountCents < minRequiredCents) {
    return `O lance mínimo é ${formatBrlCents(minRequiredCents)}.`;
  }
  if (
    availableBalanceCents !== null &&
    amountCents > availableBalanceCents
  ) {
    return `Saldo insuficiente: seu saldo disponível é ${formatBrlCents(availableBalanceCents)}.`;
  }
  return null;
}

/** Formata centavos no mesmo padrão do input de lance ("4800,00"). */
export function formatBidInputValue(cents: number): string {
  return (cents / 100).toFixed(2).replace(".", ",");
}

/**
 * Decide o próximo valor do input de lance quando o mínimo exigido muda
 * (F-1, auditoria §2.2/§3.2).
 *
 * O mínimo muda a cada lance de terceiros recebido via WebSocket, e o
 * comportamento antigo sobrescrevia o input sempre — apagando o valor que
 * o usuário estava digitando. Agora o input só é preenchido quando:
 * - está vazio (primeira carga), ou
 * - ainda contém o mínimo anterior (o usuário não digitou nada diferente).
 *
 * Qualquer outro conteúdo — valor digitado, texto inválido, valor parcial
 * — é preservado: retorna `null` e o chamador mantém o input como está.
 */
export function nextBidInputValue(
  currentInput: string,
  prevMinRequiredCents: number,
  nextMinRequiredCents: number,
): string | null {
  if (nextMinRequiredCents <= 0) {
    return null;
  }
  if (!currentInput.trim()) {
    return formatBidInputValue(nextMinRequiredCents);
  }
  if (parseBrlToCents(currentInput) === prevMinRequiredCents) {
    return formatBidInputValue(nextMinRequiredCents);
  }
  return null;
}
