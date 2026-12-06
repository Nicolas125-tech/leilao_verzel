// Estimativa do deslocamento entre o relógio do servidor e o do cliente,
// a partir do cabeçalho `Date` da primeira resposta da API (F-4).
//
// O `Date` tem resolução de 1 s e não mede o tempo de ida e volta, então a
// estimativa serve para corrigir relógios adiantados/atrasados em minutos,
// não para precisão de milissegundos. Sem nenhuma estimativa, o relógio do
// servidor é o relógio local (comportamento anterior).

let serverOffsetMs: number | null = null;

// Um deslocamento maior que isso é quase certamente um cabeçalho inválido
// (proxy, relógio do servidor muito errado) e é ignorado.
const MAX_SANE_OFFSET_MS = 24 * 60 * 60 * 1000;

export function observeServerDate(
  dateHeader: string | null,
  receivedAtMs: number = Date.now(),
): void {
  if (serverOffsetMs !== null) {
    return; // só a primeira estimativa vale
  }
  if (!dateHeader) {
    return;
  }
  const serverMs = Date.parse(dateHeader);
  if (Number.isNaN(serverMs)) {
    return;
  }
  const offset = serverMs - receivedAtMs;
  if (Math.abs(offset) > MAX_SANE_OFFSET_MS) {
    return;
  }
  serverOffsetMs = offset;
}

export function getServerOffsetMs(): number | null {
  return serverOffsetMs;
}

export function nowOnServerClock(nowMs: number = Date.now()): number {
  return nowMs + (serverOffsetMs ?? 0);
}

export function resetServerClockForTests(): void {
  serverOffsetMs = null;
}
