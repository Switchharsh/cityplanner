import { resolve } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { BASE, fixture, serveData, twoFrames, waitForMap, type Json } from "./fixtures";

const REPORTS = resolve(import.meta.dirname, "../../../reports");
const FIRST_VIEW_LIMIT = 5 * 1024 * 1024;

interface Hook {
  project(lon: number, lat: number): { x: number; y: number };
  visible(layer: string): boolean;
  dashed(): boolean;
}

const layers = (page: Page) =>
  page.evaluate(() => {
    const h = (window as unknown as { __metro: Hook }).__metro;
    return { evolved: h.visible("evolved-lines"), real: h.visible("real-lines"), dashed: h.dashed() };
  });

async function openFigures(page: Page): Promise<void> {
  const toggle = page.locator("#sheet-toggle");
  if (await toggle.isVisible()) {
    if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
  }
}

test("loads with fixture data: headline, map, figures, no sample banner, no external requests", async ({ page }, info) => {
  const { requests, bytes } = await serveData(page);
  await page.goto("./");
  const summary = fixture("summary.json") as { headline: { text: string } };
  await expect(page.locator("#headline")).toHaveText(summary.headline.text);
  await waitForMap(page);
  await expect(page.locator(".note")).toContainText("An experiment, not planning advice.");
  await expect(page.locator("#sample-banner")).toBeHidden();
  await expect(page.locator("#error")).toBeHidden();

  // Comparison figures come from networks.json (Req 9.4).
  const nets = fixture("networks.json") as { networks: Record<string, { metrics: { perceived_time_min: number } }> };
  await openFigures(page);
  const firstRow = page.locator("#figures tbody tr").first();
  await expect(firstRow).toContainText(`${nets.networks.real.metrics.perceived_time_min.toFixed(1)} min`);
  await expect(page.locator("#figures tbody tr")).toHaveCount(5);
  await expect(page.locator("#overlap li")).toHaveCount(3);
  if (await page.locator("#sheet-toggle").isVisible()) await page.locator("#sheet-toggle").click();

  // Same-origin only: no tile server, fonts or analytics.
  const origin = new URL(page.url()).origin;
  const external = requests.filter((u) => !u.startsWith(origin) && !u.startsWith("data:") && !u.startsWith("blob:"));
  expect(external).toEqual([]);
  expect(requests.some((u) => u.endsWith("/traffic.json"))).toBe(false);

  const total = [...bytes.values()].reduce((a, b) => a + b, 0);
  console.log(`[${info.project.name}] first view: ${(total / 1024).toFixed(0)} KiB uncompressed over ${bytes.size} responses`);
  expect(total).toBeLessThan(FIRST_VIEW_LIMIT);

  // No horizontal scrolling at this width.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

  const w = page.viewportSize()?.width;
  await page.waitForTimeout(300);
  await page.screenshot({ path: resolve(REPORTS, `stage-3-${w}.png`) });
});

test("Real / Evolved / Both switches the map without reloading", async ({ page }) => {
  await serveData(page);
  await page.goto("./");
  await waitForMap(page);
  let loads = 0;
  page.on("load", () => loads++);
  const btn = (v: string) => page.locator(`.view-toggle button[data-view='${v}']`);

  await expect(btn("evolved")).toHaveAttribute("aria-pressed", "true");
  expect(await layers(page)).toEqual({ evolved: true, real: false, dashed: false });

  await btn("real").click();
  await expect(btn("real")).toHaveAttribute("aria-pressed", "true");
  expect(await layers(page)).toEqual({ evolved: false, real: true, dashed: false });

  await btn("both").click();
  expect(await layers(page)).toEqual({ evolved: true, real: true, dashed: true });
  await expect(page.locator("#legend")).toContainText("Real U-Bahn (dashed)");
  expect(loads).toBe(0);
});

test("timeline: slider and play show the champion at that generation", async ({ page }) => {
  await serveData(page, { edit: { "timeline.json": twoFrames } });
  await page.goto("./");
  await waitForMap(page);
  const label = page.locator("#gen-label");
  await expect(label).toHaveText("Generation 1 of 2");
  await expect(page.locator("#frame-info")).toContainText("4 lines");

  await page.locator("#gen").fill("0");
  await expect(label).toHaveText("Generation 0 of 2");
  await expect(page.locator("#frame-info")).toContainText("1 line,");

  await page.locator("#play").click();
  await expect(label).toHaveText("Generation 1 of 2");
  await expect(page.locator("#play")).toHaveText("Play"); // stops at the end
});

test("a single champion disables the timeline instead of showing a dead control", async ({ page }) => {
  await serveData(page);
  await page.goto("./");
  await waitForMap(page);
  await expect(page.locator("#play")).toBeDisabled();
  await expect(page.locator("#gen-label")).toHaveText("Generation 1 of 2");
});

test("tapping a station shows its lines and population within 750 m", async ({ page }, info) => {
  await serveData(page);
  await page.goto("./");
  await waitForMap(page);
  const nets = fixture("networks.json") as {
    networks: { champion: { stations: { lon: number; lat: number; population_750m: number; lines: number[] }[] } };
  };
  // An evolved station away from the screen edges and overlays.
  const sts = nets.networks.champion.stations;
  const box = (await page.locator("#map").boundingBox())!;
  let target: { x: number; y: number; pop: number } | null = null;
  for (const s of sts) {
    const p = await page.evaluate(([lon, lat]) => (window as unknown as { __metro: Hook }).__metro.project(lon, lat), [s.lon, s.lat]);
    if (p.x > 40 && p.x < box.width - 60 && p.y > 110 && p.y < box.height - 190) {
      target = { ...p, pop: s.population_750m };
      break;
    }
  }
  expect(target).not.toBeNull();
  const x = box.x + target!.x;
  const y = box.y + target!.y;
  if (info.project.name.startsWith("phone")) await page.touchscreen.tap(x, y);
  else await page.mouse.click(x, y);
  const panel = page.locator("#station");
  await expect(panel).toBeVisible();
  await expect(page.locator("#station-pop")).toHaveText(`Within 750 m: ${target!.pop.toLocaleString("en-GB")} residents`);
  await expect(page.locator("#station-lines li").first()).toContainText("Line");
});

test("missing data shows a readable message instead of an empty map", async ({ page }) => {
  await serveData(page, { missing: ["summary.json"] });
  await page.goto("./");
  const err = page.locator("#error");
  await expect(err).toBeVisible();
  await expect(err).toContainText("summary.json could not be downloaded (HTTP 404)");
  await expect(page.locator("#map")).toBeHidden();
  await expect(page.locator("#headline")).toHaveText("The results could not be loaded.");
});

test("a file with the wrong shape shows a readable message", async ({ page }) => {
  await serveData(page, { edit: { "networks.json": (j) => delete j.networks } });
  await page.goto("./");
  await expect(page.locator("#error")).toContainText("networks.json has an unexpected shape: networks should be an object");
});

test("sample banner only when a file says sample: true", async ({ page }) => {
  await serveData(page, { edit: { "timeline.json": (j) => (j.sample = true) } });
  await page.goto("./");
  await expect(page.locator("#sample-banner")).toBeVisible();
  await expect(page.locator("#sample-banner")).toContainText("Sample data");
});

test("null comparison and headline, long names: no invented text, no overflow", async ({ page }) => {
  const longName = "Sehr-lange-Haltestellenbezeichnung-am-Olympiapark-Süd-Nord-Ost-West-Verbindungsbahnhof";
  await serveData(page, {
    edit: {
      "summary.json": (j) => {
        j.headline = null;
        j.comparison = null;
      },
      "networks.json": (j) => {
        const real = (j.networks as Record<string, Json>).real as { stations: { name: string }[] };
        real.stations[0].name = longName;
        const champ = (j.networks as Record<string, Json>).champion as { metrics: { congested_road_km: number | null } };
        champ.metrics.congested_road_km = null;
      },
    },
  });
  await page.goto("./");
  await waitForMap(page);
  await expect(page.locator("#headline")).toHaveText("Results for this run are not available yet.");
  await openFigures(page);
  await expect(page.locator("#overlap")).toContainText("not available yet");
  await expect(page.locator("#figures tbody tr").nth(3).locator("td").nth(2)).toHaveText("not available yet");

  await page.locator(".view-toggle button[data-view='real']").click();
  await page.locator("#station-list summary").click();
  await page.locator("#station-groups button", { hasText: longName }).click();
  await expect(page.locator("#station-title")).toHaveText(longName);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  const panel = (await page.locator("#station").boundingBox())!;
  expect(panel.x + panel.width).toBeLessThanOrEqual(page.viewportSize()!.width);
});

test("keyboard: toggle, timeline, sheet and station list are reachable", async ({ page }) => {
  await serveData(page, { edit: { "timeline.json": twoFrames } });
  await page.goto("./");
  await waitForMap(page);

  const focusId = () => page.evaluate(() => {
    const a = document.activeElement as HTMLElement | null;
    return a ? a.id || a.dataset.view || a.dataset.key || a.tagName : "";
  });
  const seen = new Set<string>();
  for (let i = 0; i < 25; i++) {
    await page.keyboard.press("Tab");
    seen.add(await focusId());
  }
  for (const id of ["real", "evolved", "both", "play", "gen"]) expect(seen).toContain(id);

  await page.locator(".view-toggle button[data-view='real']").focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".view-toggle button[data-view='real']")).toHaveAttribute("aria-pressed", "true");

  await page.locator("#gen").focus();
  await page.keyboard.press("ArrowLeft");
  await expect(page.locator("#gen-label")).toHaveText("Generation 0 of 2");

  const toggle = page.locator("#sheet-toggle");
  if (await toggle.isVisible()) {
    await toggle.focus();
    await page.keyboard.press("Enter");
    await expect(toggle).toHaveAttribute("aria-expanded", "true");
  }
  await page.locator("#station-list summary").focus();
  await page.keyboard.press("Enter");
  const first = page.locator("#station-groups button").first();
  await first.focus();
  await page.keyboard.press("Enter");
  await expect(page.locator("#station")).toBeVisible();
  expect(await focusId()).toBe("station-title");
  await expect(page.locator("#station-pop")).toContainText("Within 750 m:");
  await page.keyboard.press("Escape");
  await expect(page.locator("#station")).toBeHidden();
  expect(await focusId()).toMatch(/^r-/);
});

test("reduced motion: nothing plays by itself", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await serveData(page, { edit: { "timeline.json": twoFrames } });
  await page.goto("./");
  await waitForMap(page);
  await expect(page.locator("#gen-label")).toHaveText("Generation 1 of 2");
  await page.locator("#gen").fill("0");
  await page.waitForTimeout(1500);
  await expect(page.locator("#gen-label")).toHaveText("Generation 0 of 2");
  await expect(page.locator("#play")).toHaveText("Play");
});

test("method page: limits, credits and the experiment note", async ({ page }) => {
  await serveData(page);
  await page.goto("./method.html");
  await expect(page.locator("main")).toContainText("© OpenStreetMap contributors");
  await expect(page.locator("main")).toContainText("CC BY 4.0");
  await expect(page.locator(".note")).toContainText("This is an experiment, not planning advice.");
  await expect(page.locator("#limits li")).toHaveCount(6);
  await expect(page.locator("#run")).toContainText("logs/smoke-run");
  await expect(page.locator("#mode-split tbody tr")).toHaveCount(3);
  await expect(page.locator("#sample-banner")).toBeHidden();
  await page.getByRole("link", { name: "← Back to the map" }).click();
  await expect(page.locator("#headline")).not.toHaveText("Loading results…");
});

test("every page, asset, data file and link stays below the base path", async ({ page }, info) => {
  const { requests } = await serveData(page);
  await page.goto("./");
  await waitForMap(page);
  const origin = new URL(info.project.use.baseURL ?? page.url()).origin;
  const own = requests.map((u) => new URL(u)).filter((u) => u.origin === origin);
  expect(own.length).toBeGreaterThan(0);
  expect(own.map((u) => u.pathname).filter((p) => !p.startsWith(BASE))).toEqual([]);
  expect(own.some((u) => u.pathname === `${BASE}data/cities.json`)).toBe(true);
  await expect(page.locator('meta[property="og:image"]')).toHaveAttribute("content", `${BASE}share.png`);
  const method = page.locator("a.method-link").first();
  await expect(method).toHaveAttribute("href", `${BASE}method.html?city=munich`);
  await method.click();
  await expect(page).toHaveURL(new RegExp(`${BASE}method\\.html\\?city=munich$`));
  await expect(page.locator("#run")).toContainText("logs/smoke-run");
  await expect(page.locator("a.back-link")).toHaveAttribute("href", `${BASE}?city=munich`);
});
