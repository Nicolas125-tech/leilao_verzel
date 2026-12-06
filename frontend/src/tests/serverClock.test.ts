import assert from "node:assert/strict";
import { beforeEach, describe, it } from "vitest";
import {
  getServerOffsetMs,
  nowOnServerClock,
  observeServerDate,
  resetServerClockForTests,
} from "../utils/serverClock.ts";

describe("Relógio do servidor (F-4)", () => {
  beforeEach(() => {
    resetServerClockForTests();
  });

  it("estima o offset a partir do cabeçalho Date da primeira resposta", () => {
    const receivedAt = Date.parse("2026-10-24T15:00:00Z");
    observeServerDate("Sat, 24 Oct 2026 15:05:00 GMT", receivedAt);

    assert.equal(getServerOffsetMs(), 5 * 60 * 1000);
    assert.equal(nowOnServerClock(receivedAt), receivedAt + 5 * 60 * 1000);
  });

  it("sem estimativa, o relógio do servidor é o relógio local", () => {
    assert.equal(getServerOffsetMs(), null);
    assert.equal(nowOnServerClock(12345), 12345);
  });

  it("ignora cabeçalho ausente ou inválido", () => {
    observeServerDate(null, 1000);
    observeServerDate("não é uma data", 1000);

    assert.equal(getServerOffsetMs(), null);
  });

  it("mantém a primeira estimativa e ignora as seguintes", () => {
    observeServerDate(
      "Sat, 24 Oct 2026 15:05:00 GMT",
      Date.parse("2026-10-24T15:00:00Z"),
    );
    observeServerDate(
      "Sat, 24 Oct 2026 15:20:00 GMT",
      Date.parse("2026-10-24T15:00:00Z"),
    );

    assert.equal(getServerOffsetMs(), 5 * 60 * 1000);
  });

  it("ignora offset absurdo (mais de 24 h)", () => {
    observeServerDate(
      "Sat, 24 Oct 2026 15:05:00 GMT",
      Date.parse("2026-10-20T15:00:00Z"),
    );

    assert.equal(getServerOffsetMs(), null);
  });

  it("aplica offset negativo (cliente adiantado em relação ao servidor)", () => {
    const receivedAt = Date.parse("2026-10-24T15:00:00Z");
    observeServerDate("Sat, 24 Oct 2026 14:55:00 GMT", receivedAt);

    assert.equal(getServerOffsetMs(), -5 * 60 * 1000);
    assert.equal(nowOnServerClock(receivedAt), receivedAt - 5 * 60 * 1000);
  });
});
