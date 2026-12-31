import { defineConfig } from "@playwright/test";
import { normalizeBase } from "./src/paths";

// BASE_PATH=/cityplanner/ (npm run e2e:subpath) builds and serves the site under a sub-path,
// as on GitHub Pages; unset means the root path, as on Cloudflare Pages. The two runs use
// different ports so a server left running by one is never reused by the other.
const BASE = normalizeBase(process.env.BASE_PATH);
const PORT = BASE === "/" ? 4173 : 4174;
const ORIGIN = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: "tests/e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    // Tests open relative paths ("./", "./method.html"), which resolve below the base path.
    baseURL: `${ORIGIN}${BASE}`,
    browserName: "chromium",
    // Software WebGL so MapLibre draws on machines without a GPU (CI, containers).
    launchOptions: { args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] },
    trace: "retain-on-failure",
  },
  projects: [
    { name: "phone-360", use: { viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true, deviceScaleFactor: 2 } },
    { name: "desktop-1280", use: { viewport: { width: 1280, height: 800 } } },
  ],
  webServer: {
    // The tests serve fixture data by intercepting <base>data/*, so the build's own data is never used.
    // BASE_PATH is inherited, so the build and vite preview both use the same base.
    command: `npm run build && npx vite preview --host 127.0.0.1 --port ${PORT} --strictPort`,
    url: `${ORIGIN}${BASE}`,
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
  },
});
