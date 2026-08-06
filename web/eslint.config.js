import js from "@eslint/js";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist", "node_modules"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ["src/**/*.{ts,tsx}"],
    languageOptions: {
      globals: { window: "readonly", document: "readonly", crypto: "readonly", fetch: "readonly" },
    },
    rules: {
      // supabase-js is for auth only; data goes through FastAPI (PRD §16).
      // tests/test_frontend_guards.py is the enforcing check — this is the local reminder.
      "no-restricted-syntax": [
        "error",
        {
          selector: "CallExpression[callee.property.name=/^(from|rpc|schema)$/]",
          message: "The browser never calls PostgREST. Add an endpoint to FastAPI instead.",
        },
      ],
    },
  },
);
