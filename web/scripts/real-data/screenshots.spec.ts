import { resolve } from "node:path";
import { expect, test } from "@playwright/test";

const REPORTS = resolve(import.meta.dirname, "../../../reports");

test("real data: screenshot and first-view bytes", async ({ page }, info) => {
  const bytes = new Map<string, number>();
  page.on("response", async (r) => {
    try {
      bytes.set(r.url(), (await r.body()).length);
    } catch {
      /* redirects have no body */
    }
  });
  await page.goto("./");
  await page.locator("#map[data-ready='true']").waitFor({ state: "attached", timeout: 30_000 });
  await page.waitForTimeout(1500);
  const banner = await page.locator("#sample-banner").isVisible();
  const error = await page.locator("#error").isVisible();
  const headline = await page.locator("#headline").innerText();
  const total = [...bytes.values()].reduce((a, b) => a + b, 0);
  console.log(JSON.stringify({ project: info.project.name, headline, banner, error, total, files: [...bytes.entries()] }));
  await page.screenshot({ path: resolve(REPORTS, `stage-3-${page.viewportSize()?.width}.png`) });
  const toggle = page.locator("#sheet-toggle");
  if (await toggle.isVisible()) {
    // Phone: the figures sit in a bottom sheet; open it and keep a second screenshot.
    await toggle.click();
    await page.waitForTimeout(500);
    await page.screenshot({ path: resolve(REPORTS, `stage-3-${page.viewportSize()?.width}-figures.png`), fullPage: true });
  }
  console.log("FIGURES " + (await page.locator("#figures").innerText()).replace(/\n/g, " | "));
  console.log("OVERLAP " + (await page.locator("#overlap").innerText()).replace(/\n/g, " | "));
  expect(banner).toBe(false);
});
