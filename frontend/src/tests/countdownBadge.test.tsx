import assert from "node:assert/strict";
import { act } from "react";
import { afterEach, beforeEach, describe, it, vi } from "vitest";

// Habilita o act() do React 18 neste ambiente jsdom.
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT =
  true;
import { render, screen } from "@testing-library/react";
import { CountdownBadge } from "../components/CountdownBadge.tsx";
import { resetServerClockForTests } from "../utils/serverClock.ts";

// E-33: testes do CountdownBadge (relógio do servidor, F-4).
// O componente usa setInterval de 1 s e o relógio do servidor estimado;
// por isso os testes rodam com timers falsos e tempo do sistema fixo.

const BASE_NOW = Date.parse("2026-12-05T12:00:00Z");

function isoIn(msFromNow: number): string {
  return new Date(BASE_NOW + msFromNow).toISOString();
}

describe("CountdownBadge (F-4, E-33)", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(BASE_NOW);
    resetServerClockForTests();
  });

  afterEach(() => {
    vi.useRealTimers();
    resetServerClockForTests();
  });

  it("mostra o tempo restante em mm:ss quando o lote está ao vivo", () => {
    render(
      <CountdownBadge
        endTimeIso={isoIn(10 * 60_000)}
        status="LIVE"
        extensionCount={0}
      />,
    );
    assert.equal(screen.getByText("10:00").textContent, "10:00");
  });

  it("mostra horas quando faltam mais de 60 minutos", () => {
    render(
      <CountdownBadge
        endTimeIso={isoIn(65 * 60_000)}
        status="LIVE"
        extensionCount={0}
      />,
    );
    assert.equal(screen.getByText("01:05:00").textContent, "01:05:00");
  });

  it("na janela crítica (<= 2 min) o tempo fica com a cor de aviso", () => {
    const { container } = render(
      <CountdownBadge
        endTimeIso={isoIn(90_000)}
        status="LIVE"
        extensionCount={0}
      />,
    );
    const time = screen.getByText("01:30");
    assert.ok(time.className.includes("text-status-warning"));
    assert.ok(!container.textContent?.includes("ENCERRADO"));
  });

  it("fora da janela crítica, o tempo usa a cor normal", () => {
    render(
      <CountdownBadge
        endTimeIso={isoIn(10 * 60_000)}
        status="LIVE"
        extensionCount={0}
      />,
    );
    assert.ok(
      screen.getByText("10:00").className.includes("text-paper-text"),
    );
  });

  it("com prorrogações, mostra o selo '+N min'", () => {
    render(
      <CountdownBadge
        endTimeIso={isoIn(10 * 60_000)}
        status="LIVE"
        extensionCount={2}
      />,
    );
    assert.equal(screen.getByText("+4 min").textContent, "+4 min");
  });

  it("lote encerrado mostra 'Encerrado' e cancelado mostra 'Cancelado'", () => {
    const { rerender } = render(
      <CountdownBadge endTimeIso={isoIn(0)} status="ENDED" />,
    );
    assert.equal(screen.getByText("Encerrado").textContent, "Encerrado");

    rerender(<CountdownBadge endTimeIso={isoIn(0)} status="CANCELLED" />);
    assert.equal(screen.getByText("Cancelado").textContent, "Cancelado");
  });

  it("lote agendado mostra o tempo até o início", () => {
    render(
      <CountdownBadge
        endTimeIso={isoIn(60 * 60_000)}
        startTimeIso={isoIn(5 * 60_000)}
        status="SCHEDULED"
      />,
    );
    assert.match(screen.getByText(/Inicia em/).textContent ?? "", /05:00/);
  });

  it("quando o tempo acaba, mostra ENCERRADO e chama onExpire uma única vez", () => {
    const onExpire = vi.fn();
    render(
      <CountdownBadge
        endTimeIso={isoIn(-1000)}
        status="LIVE"
        onExpire={onExpire}
      />,
    );
    assert.equal(screen.getByText("ENCERRADO").textContent, "ENCERRADO");
    assert.equal(onExpire.mock.calls.length, 0);

    // O intervalo de 1 s dispara onExpire no primeiro tick após o fim...
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    assert.equal(onExpire.mock.calls.length, 1);
    // ...e nunca mais, mesmo com o relógio avançando.
    act(() => {
      vi.advanceTimersByTime(10_000);
    });
    assert.equal(onExpire.mock.calls.length, 1);
  });

  it("onExpire só dispara quando o fim chega, não antes", () => {
    const onExpire = vi.fn();
    render(
      <CountdownBadge
        endTimeIso={isoIn(60_000)}
        status="LIVE"
        onExpire={onExpire}
      />,
    );
    act(() => {
      vi.advanceTimersByTime(30_000);
    });
    assert.equal(onExpire.mock.calls.length, 0);
    act(() => {
      vi.advanceTimersByTime(31_000);
    });
    assert.equal(onExpire.mock.calls.length, 1);
  });

  it("lote encerrado não agenda onExpire", () => {
    const onExpire = vi.fn();
    render(
      <CountdownBadge
        endTimeIso={isoIn(-1000)}
        status="ENDED"
        onExpire={onExpire}
      />,
    );
    act(() => {
      vi.advanceTimersByTime(10_000);
    });
    assert.equal(onExpire.mock.calls.length, 0);
  });
});
