import assert from "node:assert/strict";
import { afterEach, describe, it, vi } from "vitest";

// E-14: a senha das contas demo não pode existir no código/bundle. Sem
// VITE_SEED_DEMO_PASSWORD (caso do build de produção) não há contas demo;
// em dev, com a variável definida, os 3 perfis usam essa senha.
describe("Contas demo fora do bundle (E-14)", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it("sem VITE_SEED_DEMO_PASSWORD, SEED_ACCOUNTS é vazio", async () => {
    vi.stubEnv("VITE_SEED_DEMO_PASSWORD", "");
    vi.resetModules();
    const { SEED_ACCOUNTS } = await import("../context/AuthContext.tsx");
    assert.deepEqual(SEED_ACCOUNTS, []);
  });

  it("em dev, com a variável definida, os perfis usam a senha do ambiente", async () => {
    vi.stubEnv("VITE_SEED_DEMO_PASSWORD", "senha-so-de-dev");
    vi.resetModules();
    const { SEED_ACCOUNTS } = await import("../context/AuthContext.tsx");
    assert.equal(SEED_ACCOUNTS.length, 3);
    for (const preset of SEED_ACCOUNTS) {
      assert.equal(preset.password, "senha-so-de-dev");
    }
  });
});
