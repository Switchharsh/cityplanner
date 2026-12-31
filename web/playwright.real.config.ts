// Screenshots with the real exported data in public/data (not fixtures), for reports/stage-3.md:
//   npx playwright test -c playwright.real.config.ts
import { defineConfig } from "@playwright/test";
import base from "./playwright.config";

export default defineConfig({ ...base, testDir: "scripts/real-data", retries: 0 });
