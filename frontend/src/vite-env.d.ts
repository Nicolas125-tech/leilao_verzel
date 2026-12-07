/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_URL?: string;
  readonly VITE_WS_URL?: string;
  // E-14: senha das contas demo, SOMENTE em dev (frontend/.env.local).
  // Nunca definir em produção: variáveis VITE_* vão para o bundle.
  readonly VITE_SEED_DEMO_PASSWORD?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
