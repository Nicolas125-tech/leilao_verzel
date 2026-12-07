import assert from "node:assert/strict";
import { describe, it } from "vitest";
import { formatBrlCents, parseBrlToCents } from "../utils/formatters.ts";

// E-33: casos-limite do parseBrlToCents. O parser é pt-BR primeiro: a
// vírgula é o separador decimal e o ponto é o separador de milhares —
// mas só quando há vírgula. Sem vírgula, "1000.50" é lido como decimal
// com ponto (formato americano). Os dois últimos testes documentam o
// comportamento atual nesses formatos ambíguos (limitação conhecida,
// sem correção neste PR — só testes).

describe("parseBrlToCents — casos-limite (E-33)", () => {
  it("distingue milhares pt-BR de decimal com ponto", () => {
    assert.equal(parseBrlToCents("1.000,00"), 100000);
    assert.equal(parseBrlToCents("1000.50"), 100050);
    assert.equal(parseBrlToCents("1.234.567,89"), 123456789);
  });

  it("aceita símbolo, espaços e valores sem milhares", () => {
    assert.equal(parseBrlToCents("R$ 2.800,50"), 280050);
    assert.equal(parseBrlToCents("  1.500,00  "), 150000);
    assert.equal(parseBrlToCents("10,5"), 1050);
    assert.equal(parseBrlToCents("10,50"), 1050);
    assert.equal(parseBrlToCents("99,99"), 9999);
    assert.equal(parseBrlToCents("1000"), 100000);
  });

  it("valores pequenos e zero", () => {
    assert.equal(parseBrlToCents("0,01"), 1);
    assert.equal(parseBrlToCents("0,10"), 10);
    assert.equal(parseBrlToCents("0,00"), 0);
    assert.equal(parseBrlToCents("0"), 0);
  });

  it("texto inválido ou vazio vira zero, nunca NaN", () => {
    for (const input of ["", "   ", "abc", "R$", "R$ ", "--", ",,,"]) {
      assert.equal(parseBrlToCents(input), 0, JSON.stringify(input));
    }
  });

  it("negativo vira zero (lance nunca é negativo)", () => {
    assert.equal(parseBrlToCents("-50,00"), 0);
    assert.equal(parseBrlToCents("-100"), 0);
    assert.equal(parseBrlToCents("-R$ 10,00"), 0);
  });

  it("comportamento atual: '1.500' sem vírgula é lido como 1,5 (limitação conhecida)", () => {
    // Em pt-BR "1.500" costuma significar mil e quinhentos; o parser
    // atual, sem vírgula, trata o ponto como decimal. O teste trava o
    // comportamento para que uma correção futura seja deliberada.
    assert.equal(parseBrlToCents("1.500"), 150);
  });

  it("comportamento atual: formato americano '1,000.00' não é suportado (limitação conhecida)", () => {
    assert.equal(parseBrlToCents("1,000.00"), 100);
  });
});

describe("formatBrlCents — robustez (E-33)", () => {
  it("nunca devolve NaN/Infinity: entrada inválida vira R$ 0,00", () => {
    assert.equal(formatBrlCents(Number.NaN), "R$ 0,00");
    assert.equal(formatBrlCents(Infinity), "R$ 0,00");
    assert.equal(formatBrlCents(-Infinity), "R$ 0,00");
    assert.equal(formatBrlCents(undefined), "R$ 0,00");
    assert.equal(formatBrlCents(null), "R$ 0,00");
  });

  it("arredonda centavos fracionados", () => {
    assert.equal(formatBrlCents(199.5), "R$ 2,00");
    assert.equal(formatBrlCents(199.4), "R$ 1,99");
  });
});
