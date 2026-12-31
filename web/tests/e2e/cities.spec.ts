// City switch (task 18, Req 11.4 and 11.6): only the chosen city's files are loaded, each
// city shows its own headline, the address carries ?city= and Back works. Berlin and Hamburg
// are hand-made pilot fixtures (sample: true), never real results.
import { expect, test, type Page } from "@playwright/test";
import { dataRequests, fixture, serveData, waitForMap } from "./fixtures";

const FIRST_VIEW = ["summary.json", "networks.json", "timeline.json", "city.geojson"];
const FIRST_VIEW_LIMIT = 5 * 1024 * 1024;
const headline = (city: string) => (fixture(`${city}/summary.json`) as { headline: { text: string } }).headline.text;
const files = (city: string) => FIRST_VIEW.map((f) => `${city}/${f}`).sort();

async function noSideScroll(page: Page): Promise<void> {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
}

test("first view loads the index and only the default city", async ({ page }) => {
  const { requests, bytes } = await serveData(page);
  await page.goto("./");
  await expect(page.locator("#headline")).toHaveText(headline("munich"));
  await waitForMap(page);
  expect(dataRequests(requests).sort()).toEqual(["cities.json", ...files("munich")].sort());
  await expect(page.locator("#city")).toHaveValue("munich");
  await expect(page.locator("#city option")).toHaveText(["Berlin", "Hamburg", "Munich"]);
  await expect(page.locator("#sample-banner")).toBeHidden();
  const total = [...bytes.values()].reduce((a, b) => a + b, 0);
  expect(total).toBeLessThan(FIRST_VIEW_LIMIT);
  await noSideScroll(page);
});

test("Munich → Berlin loads only Berlin's files, changes the headline, and Back returns", async ({ page }) => {
  const { requests } = await serveData(page);
  await page.goto("./");
  await waitForMap(page);
  const before = requests.length;

  await page.locator("#city").selectOption("berlin");
  await expect(page.locator("#headline")).toHaveText(headline("berlin"));
  expect(headline("berlin")).not.toBe(headline("munich"));
  await expect(page).toHaveURL(/\?city=berlin$/);
  await waitForMap(page);
  expect(dataRequests(requests.slice(before)).sort()).toEqual(files("berlin"));
  await expect(page.locator("#sample-banner")).toBeVisible(); // the pilot fixture says sample: true
  await expect(page).toHaveTitle(/Berlin/);
  await expect(page.locator("a.method-link").first()).toHaveAttribute("href", /city=berlin/);
  await expect(page.locator("#gen-label")).toHaveText("Generation 1 of 2");
  await noSideScroll(page);

  // The spread over seeds sits beside the champion in the figures.
  const toggle = page.locator("#sheet-toggle");
  if (await toggle.isVisible()) await toggle.click();
  await expect(page.locator("#seeds-wrap")).toBeVisible();
  await expect(page.locator("#seeds-text")).toContainText("best of 3 seeds (seed 2)");
  await expect(page.locator("#seeds-list li")).toHaveCount(3);
  await expect(page.locator("#run-status")).toContainText("Best of 3 seeds.");

  const beforeBack = requests.length;
  await page.goBack();
  await expect(page.locator("#headline")).toHaveText(headline("munich"));
  await expect(page.locator("#city")).toHaveValue("munich");
  await expect(page).not.toHaveURL(/city=/);
  await waitForMap(page);
  expect(dataRequests(requests.slice(beforeBack)).sort()).toEqual(files("munich"));
  await expect(page.locator("#sample-banner")).toBeHidden();
  await expect(page.locator("#seeds-wrap")).toBeHidden(); // Munich's fixture has no spread

  await page.goForward();
  await expect(page.locator("#headline")).toHaveText(headline("berlin"));
  expect(dataRequests(requests).some((r) => r.startsWith("hamburg/"))).toBe(false);
});

test("a shared ?city=hamburg address opens Hamburg and loads nothing else", async ({ page }) => {
  const { requests, bytes } = await serveData(page);
  await page.goto("./?city=hamburg");
  await expect(page.locator("#headline")).toHaveText(headline("hamburg"));
  await waitForMap(page);
  await expect(page.locator("#city")).toHaveValue("hamburg");
  expect(dataRequests(requests).sort()).toEqual(["cities.json", ...files("hamburg")].sort());
  expect([...bytes.values()].reduce((a, b) => a + b, 0)).toBeLessThan(FIRST_VIEW_LIMIT);
  await expect(page.locator("#seeds-wrap")).toBeHidden();
});

test("the city switch works from the keyboard", async ({ page }) => {
  await serveData(page);
  await page.goto("./");
  await waitForMap(page);
  const seen: string[] = [];
  for (let i = 0; i < 6 && !seen.includes("city"); i++) {
    await page.keyboard.press("Tab");
    seen.push(await page.evaluate(() => document.activeElement?.id ?? ""));
  }
  expect(seen).toContain("city");
  await page.keyboard.press("ArrowUp"); // Munich → Hamburg (options are in name order)
  await expect(page.locator("#headline")).toHaveText(headline("hamburg"));
  await expect(page).toHaveURL(/\?city=hamburg$/);
  expect(await page.evaluate(() => document.activeElement?.id)).toBe("city");
  await expect(page.locator("#city-status")).toHaveText("Showing Hamburg.");
});

test("an unknown city shows a readable message with the cities that exist", async ({ page }) => {
  const { requests } = await serveData(page);
  await page.goto("./?city=paris");
  const err = page.locator("#error");
  await expect(err).toBeVisible();
  await expect(err).toContainText("No data for “paris”");
  await expect(err).toContainText("This site has results for Berlin, Hamburg and Munich.");
  await expect(err.getByRole("link", { name: "Berlin" })).toHaveAttribute("href", /city=berlin/);
  await expect(page.locator("#headline")).toHaveText("There are no results for this city.");
  await expect(page.locator("#map")).toBeHidden();
  expect(dataRequests(requests)).toEqual(["cities.json"]);
  await noSideScroll(page);

  await page.locator("#city").selectOption("munich");
  await expect(page.locator("#headline")).toHaveText(headline("munich"));
  await expect(err).toBeHidden();
  await waitForMap(page);
});

test("a listed city whose files are missing shows the file error, and switching back recovers", async ({ page }) => {
  await serveData(page, { missing: ["hamburg/summary.json"] });
  await page.goto("./");
  await waitForMap(page);
  await page.locator("#city").selectOption("hamburg");
  await expect(page.locator("#error")).toContainText("summary.json could not be downloaded (HTTP 404)");
  await expect(page.locator("#headline")).toHaveText("The results could not be loaded.");
  await expect(page.locator("#map")).toBeHidden();

  await page.locator("#city").selectOption("berlin");
  await expect(page.locator("#headline")).toHaveText(headline("berlin"));
  await expect(page.locator("#error")).toBeHidden();
  await waitForMap(page);
});

test("a missing city index shows a readable message", async ({ page }) => {
  await serveData(page, { missing: ["cities.json"] });
  await page.goto("./");
  await expect(page.locator("#error")).toContainText("cities.json could not be downloaded (HTTP 404)");
  await expect(page.locator("#headline")).toHaveText("The results could not be loaded.");
});

test("the method page shows the run of the city in the address", async ({ page }) => {
  await serveData(page);
  await page.goto("./method.html?city=berlin");
  await expect(page.locator("#run")).toContainText("berlin/gpu-seed-2");
  await expect(page.locator("#sample-banner")).toBeVisible();
  await page.getByRole("link", { name: "← Back to the map" }).click();
  await expect(page).toHaveURL(/\?city=berlin$/);
  await expect(page.locator("#headline")).toHaveText(headline("berlin"));
});
