import { resolve } from "node:path";
import { defineConfig } from "vitest/config";

export default defineConfig({
  build: {
    target: "es2022",
    // MapLibre GL alone is about 1 MB minified (265 kB gzip); it is needed for the first view.
    chunkSizeWarningLimit: 1100,
    rolldownOptions: {
      input: {
        main: resolve(import.meta.dirname, "index.html"),
        method: resolve(import.meta.dirname, "method.html"),
      },
    },
  },
  test: {
    include: ["src/**/*.test.ts", "tests/unit/**/*.test.ts"],
    exclude: ["tests/e2e/**", "node_modules/**", "dist/**"],
  },
});
