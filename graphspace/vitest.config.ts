/// <reference types="vitest" />
import { defineConfig } from "vitest/config";
import path from "node:path";

export default defineConfig({
  define: { "import.meta.env.SPECSPACE_PILOT_DEV": true },
  plugins: [
    {
      name: "offline-product-lens",
      resolveId(id) {
        if (id === "virtual:specspace-product-lens") return "\0" + id;
      },
      load(id) {
        if (id === "\0virtual:specspace-product-lens") return "export default null;";
      },
    },
  ],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  test: {
    include: [
      "src/**/__tests__/**/*.spec.ts",
      "src/**/*.spec.ts",
      "scripts/local-product-lens.spec.ts",
    ],
    environment: "node",
    reporters: "default",
  },
});
