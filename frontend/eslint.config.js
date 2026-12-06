// Configuração do ESLint (flat config) — E-12.
// Regras recomendadas do ESLint + TypeScript + React, sem o plugin de
// hooks (o projeto não usa hooks customizados complexos e o objetivo do
// E-12 é o piso mínimo que o CI consegue exigir sem reescrever telas).
import js from "@eslint/js";
import tseslint from "typescript-eslint";
import react from "eslint-plugin-react";

export default tseslint.config(
  {
    ignores: ["dist", "node_modules"],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["src/**/*.{ts,tsx}"],
    plugins: { react },
    languageOptions: {
      parserOptions: {
        ecmaFeatures: { jsx: true },
      },
    },
    settings: {
      react: { version: "detect" },
    },
    rules: {
      ...react.configs.recommended.rules,
      // O projeto usa `any` em pontos de borda da API/WS; proibir agora
      // exigiria tipar tudo de uma vez (isso é o E-13). O CI passa a
      // exigir que novos `any` venham com justificativa no PR.
      "@typescript-eslint/no-explicit-any": "warn",
      "react/react-in-jsx-scope": "off",
      "react/prop-types": "off",
    },
  },
  {
    files: ["src/tests/**/*.{ts,tsx}", "src/**/*.test.{ts,tsx}"],
    rules: {
      "@typescript-eslint/no-explicit-any": "off",
    },
  },
);
