import { describe, expect, it } from "vitest";
import { chooseCity, cityHref, cityList, requestedCity } from "../../src/cities";
import { cityBase, createDataSource, loadCityIndex } from "../../src/data";
import { seedSpread } from "../../src/figures";
import { headlineText } from "../../src/headline";
import type { CityIndex } from "../../src/types";
import { checkCities, checkSummary } from "../../src/validate";
import { fixture, fixtureFetch } from "./helpers";

const INDEX: CityIndex = fixture("cities.json");

describe("city index", () => {
  it("accepts the fixture index", () => {
    expect(() => checkCities(INDEX)).not.toThrow();
    expect(INDEX.default).toBe("munich");
  });

  it.each([
    ["empty list", (j: CityIndex): void => void (j.cities = []), /cities is empty/],
    ["default not listed", (j: CityIndex): void => void (j.default = "paris"), /default paris is not in cities/],
    ["duplicate city", (j: CityIndex): void => void j.cities.push({ ...j.cities[0] }), /listed twice/],
    ["path outside the data folder", (j: CityIndex): void => void (j.cities[0].path = "../secret"), /should be a folder name/],
    ["wrong version", (j: CityIndex): void => void ((j as { schema_version: number }).schema_version = 2), /this site reads version 1/],
  ] as const)("rejects %s", (_, edit, message) => {
    const j = structuredClone(INDEX);
    edit(j);
    expect(() => checkCities(j)).toThrow(message);
  });

  it("is loaded from the data root", async () => {
    const f = fixtureFetch();
    const index = await loadCityIndex("/data/", f.fn);
    expect(index.cities.map((c) => c.id)).toEqual(["berlin", "hamburg", "munich"]);
    expect(f.calls).toEqual(["/data/cities.json"]);
  });

  it("reports a missing index like any data file", async () => {
    await expect(loadCityIndex("/data", fixtureFetch({ "cities.json": 404 }).fn)).rejects.toMatchObject({
      file: "cities.json",
      reason: "could not be downloaded (HTTP 404)",
    });
  });
});

describe("choosing a city", () => {
  it("reads ?city= from the address", () => {
    expect(requestedCity("?city=berlin")).toBe("berlin");
    expect(requestedCity("?city=Berlin%20")).toBe("berlin");
    expect(requestedCity("?x=1")).toBeNull();
    expect(requestedCity("?city=")).toBeNull();
  });

  it("uses the default without a request and reports an unknown city", () => {
    expect(chooseCity(INDEX, null)).toMatchObject({ ok: true, city: { id: "munich" } });
    expect(chooseCity(INDEX, "hamburg")).toMatchObject({ ok: true, city: { id: "hamburg", name: "Hamburg" } });
    expect(chooseCity(INDEX, "paris")).toEqual({ ok: false, requested: "paris" });
  });

  it("writes the city into the address and keeps the rest", () => {
    expect(cityHref("https://x.test/metro/?a=1#sheet", "berlin")).toBe("/metro/?a=1&city=berlin#sheet");
    expect(cityHref("https://x.test/?city=berlin", "munich")).toBe("/?city=munich");
  });

  it("lists the cities in words", () => {
    expect(cityList(INDEX)).toBe("Berlin, Hamburg and Munich");
  });
});

describe("switching loads only the chosen city", () => {
  it("each city's first view comes from its own folder and has its own headline", async () => {
    const f = fixtureFetch();
    const heads: Record<string, string> = {};
    for (const id of ["munich", "berlin"]) {
      const choice = chooseCity(INDEX, id);
      if (!choice.ok) throw new Error(id);
      const before = f.calls.length;
      const d = await createDataSource(cityBase("/data", choice.city), f.fn).loadFirstView();
      expect(f.calls.slice(before).every((u) => u.startsWith(`/data/${id}/`))).toBe(true);
      expect(d.summary.city).toBe(id);
      heads[id] = headlineText(d.summary);
    }
    expect(heads.munich).toContain("Munich");
    expect(heads.berlin).toContain("Berlin");
    expect(heads.berlin).not.toBe(heads.munich);
    expect(f.calls).toHaveLength(8);
  });

  it("pilot fixtures are marked as samples", () => {
    for (const id of ["berlin", "hamburg"]) {
      for (const file of ["summary.json", "networks.json", "timeline.json", "city.geojson", "traffic.json"]) {
        expect(fixture(`${id}/${file}`).sample, `${id}/${file}`).toBe(true);
      }
    }
  });
});

describe("spread over seeds", () => {
  it("is optional in summary.json", () => {
    const s = fixture("summary.json");
    expect(s.seeds).toBeUndefined();
    expect(seedSpread(checkSummary(s).seeds)).toBeNull();
  });

  it("is shown beside the published champion", () => {
    const s = checkSummary(fixture("berlin/summary.json"));
    const spread = seedSpread(s.seeds)!;
    expect(spread.summary).toContain("best of 3 seeds (seed 2)");
    expect(spread.summary).toContain("best 19.12 min, median 19.50 min, worst 20.25 min");
    expect(spread.rows.map((r) => r.label)).toEqual(["Seed 1", "Seed 2 (shown)", "Seed 3"]);
    expect(spread.rows[1]).toMatchObject({ value: "19.12 min", published: true });
  });

  it("rejects a broken spread", () => {
    const s = fixture("berlin/summary.json");
    s.seeds.seeds = [];
    expect(() => checkSummary(s)).toThrow(/seeds.seeds is empty/);
    const t = fixture("berlin/summary.json");
    delete t.seeds.fitness_min.median;
    expect(() => checkSummary(t)).toThrow(/seeds.fitness_min.median should be a number/);
  });
});
