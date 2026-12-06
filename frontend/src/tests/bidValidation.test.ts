import assert from "node:assert/strict";
import { describe, it } from "vitest";
import {
  formatBidInputValue,
  nextBidInputValue,
  validateBidAmount,
} from "../utils/bidValidation.ts";

describe("Validação client-side do lance (F-2)", () => {
  const base = {
    amountCents: 500000,
    minRequiredCents: 480000,
    availableBalanceCents: 1000000,
    lotStatus: "LIVE",
  };

  it("aceita lance válido no mínimo e no limite do saldo", () => {
    assert.equal(validateBidAmount(base), null);
    assert.equal(
      validateBidAmount({ ...base, amountCents: 480000 }),
      null,
    );
    assert.equal(
      validateBidAmount({ ...base, amountCents: 1000000 }),
      null,
    );
  });

  it("rejeita valor inválido ou zero sem chamar a API", () => {
    for (const amountCents of [0, -100, Number.NaN]) {
      assert.equal(
        validateBidAmount({ ...base, amountCents }),
        "Informe um valor de lance válido acima de R$ 0,00.",
      );
    }
  });

  it("rejeita lance abaixo do mínimo informando o mínimo exigido", () => {
    assert.equal(
      validateBidAmount({ ...base, amountCents: 479999 }),
      "O lance mínimo é R$ 4.800,00.",
    );
  });

  it("rejeita lance acima do saldo informando o saldo disponível", () => {
    assert.equal(
      validateBidAmount({ ...base, amountCents: 1000001 }),
      "Saldo insuficiente: seu saldo disponível é R$ 10.000,00.",
    );
  });

  it("não bloqueia por saldo quando a carteira ainda não carregou", () => {
    assert.equal(
      validateBidAmount({
        ...base,
        amountCents: 99999999,
        availableBalanceCents: null,
      }),
      null,
    );
  });

  it("rejeita lance quando o lote não está LIVE", () => {
    for (const lotStatus of ["ENDED", "SCHEDULED", "CANCELLED"]) {
      assert.equal(
        validateBidAmount({ ...base, lotStatus }),
        "Este lote não está mais ao vivo. Recarregue a página para ver o status atual.",
      );
    }
  });

  it("prioriza valor inválido e status antes de mínimo e saldo", () => {
    assert.equal(
      validateBidAmount({ ...base, amountCents: 0, lotStatus: "ENDED" }),
      "Informe um valor de lance válido acima de R$ 0,00.",
    );
    assert.equal(
      validateBidAmount({
        ...base,
        amountCents: 1,
        lotStatus: "ENDED",
        availableBalanceCents: 0,
      }),
      "Este lote não está mais ao vivo. Recarregue a página para ver o status atual.",
    );
  });
});

describe("Preenchimento do input de lance (F-1)", () => {
  it("formata o mínimo no padrão do input", () => {
    assert.equal(formatBidInputValue(480000), "4800,00");
    assert.equal(formatBidInputValue(150050), "1500,50");
  });

  it("preenche o input vazio na primeira carga", () => {
    assert.equal(nextBidInputValue("", 0, 480000), "4800,00");
    assert.equal(nextBidInputValue("   ", 0, 480000), "4800,00");
  });

  it("atualiza o input quando ele ainda contém o mínimo anterior", () => {
    assert.equal(nextBidInputValue("4800,00", 480000, 500000), "5000,00");
    assert.equal(nextBidInputValue("4.800,00", 480000, 500000), "5000,00");
  });

  it("preserva o valor que o usuário está digitando", () => {
    // Usuário digitando 4.800,00 e chega um lance de terceiro: o mínimo
    // sobe para 5.000,00, mas o input não pode voltar para o mínimo.
    assert.equal(nextBidInputValue("4800,00", 400000, 500000), null);
    assert.equal(nextBidInputValue("5200,00", 480000, 500000), null);
    assert.equal(nextBidInputValue("4800,5", 480000, 500000), null);
  });

  it("preserva texto inválido ou parcial em vez de sobrescrever", () => {
    assert.equal(nextBidInputValue("abc", 480000, 500000), null);
    assert.equal(nextBidInputValue("48", 480000, 500000), null);
  });

  it("não preenche quando o mínimo é zero ou inválido", () => {
    assert.equal(nextBidInputValue("", 0, 0), null);
    assert.equal(nextBidInputValue("", 0, -100), null);
  });
});
