import { describe, expect, it } from "vitest";
import { createDataSource, DataError, isSample } from "../../src/data";
import { checkCity, checkNetworks, checkSummary, checkTimeline, checkTraffic, ShapeError } from "../../src/validate";
import { fixture, fixtureFetch } from "./helpers";

describe("shape checks accept the real smoke export", () => {
  it.each([
    ["summary.json", checkSummary],
    ["networks.json", checkNetworks],
    ["timeline.json", checkTimeline],
    ["city.geojson", checkCity],
    ["traffic.json", checkTraffic],
  ] as const)("%s", (file, check) => {
    expect(() => check(fixture(file))).not.toThrow();
  });
});

describe("shape checks reject broken files with a readable reason", () => {
  it("wrong schema version", () => {
    const s = fixture("summary.json");
    s.schema_version = 2;
    expect(() => checkSummary(s)).toThrow(/schema_version is 2, this site reads version 1/);
  });

  it("missing sample flag", () => {
    const s = fixture("summary.json");
    delete s.sample;
    expect(() => checkSummary(s)).toThrow(ShapeError);
  });

  it("missing network", () => {
    const n = fixture("networks.json");
    delete n.networks.champion;
    expect(() => checkNetworks(n)).toThrow("networks.json: networks.champion should be an object");
  });

  it("line index outside the 8 colours", () => {
    const n = fixture("networks.json");
    n.networks.real.lines[0].index = 8;
    expect(() => checkNetworks(n)).toThrow(/index should be 0 to 7/);
  });

  it("line station position outside the station list", () => {
    const n = fixture("networks.json");
    n.networks.champion.lines[0].stations.push(999);
    expect(() => checkNetworks(n)).toThrow(/not a position in the stations list/);
  });

  it("timeline frame with an unknown stop", () => {
    const t = fixture("timeline.json");
    t.frames[0].lines[0].push(123456789);
    expect(() => checkTimeline(t)).toThrow(/stop 123456789 is not in stops/);
  });

  it("empty timeline", () => {
    const t = fixture("timeline.json");
    t.frames = [];
    expect(() => checkTimeline(t)).toThrow(/frames is empty/);
  });

  it("inverted bbox", () => {
    const c = fixture("city.geojson");
    c.bbox = [c.bbox[2], c.bbox[1], c.bbox[0], c.bbox[3]];
    expect(() => checkCity(c)).toThrow(/west >= east/);
  });

  it("traffic values not matching the roads", () => {
    const t = fixture("traffic.json");
    t.networks.real.vc.pop();
    expect(() => checkTraffic(t)).toThrow(/values for \d+ roads/);
  });

  it("null traffic load and null comparison are allowed", () => {
    const t = fixture("traffic.json");
    t.networks.baseline = null;
    expect(() => checkTraffic(t)).not.toThrow();
    const s = fixture("summary.json");
    s.comparison = null;
    s.headline = null;
    expect(() => checkSummary(s)).not.toThrow();
    const n = fixture("networks.json");
    n.networks.champion.metrics.congested_road_km = null;
    expect(() => checkNetworks(n)).not.toThrow();
  });
});

describe("createDataSource", () => {
  it("loads the four first-view files from the base path, not traffic", async () => {
    const f = fixtureFetch();
    const src = createDataSource("/data/munich/", f.fn);
    const d = await src.loadFirstView();
    expect(d.summary.city).toBe("munich");
    expect(f.calls.sort()).toEqual(
      ["/data/munich/city.geojson", "/data/munich/networks.json", "/data/munich/summary.json", "/data/munich/timeline.json"].sort(),
    );
  });

  it("reports HTTP errors per file", async () => {
    const src = createDataSource("/data", fixtureFetch({ "timeline.json": 404 }).fn);
    await expect(src.loadFirstView()).rejects.toMatchObject({ file: "timeline.json", reason: "could not be downloaded (HTTP 404)" });
  });

  it("reports invalid JSON", async () => {
    const src = createDataSource("/data", fixtureFetch({ "summary.json": "<html>" }).fn);
    await expect(src.loadFirstView()).rejects.toThrow("summary.json: is not valid JSON");
  });

  it("reports network failures", async () => {
    const src = createDataSource("/data", async () => {
      throw new TypeError("Failed to fetch");
    });
    await expect(src.loadFirstView()).rejects.toBeInstanceOf(DataError);
  });

  it("wraps shape errors", async () => {
    const src = createDataSource("/data", fixtureFetch({ "city.geojson": '{"schema_version":1,"sample":false,"type":"x"}' }).fn);
    await expect(src.loadFirstView()).rejects.toThrow("city.geojson: has an unexpected shape: type should be FeatureCollection");
  });

  it("caches traffic and retries after a failure", async () => {
    let fail = true;
    const base = fixtureFetch();
    const calls: string[] = [];
    const src = createDataSource("/data", async (u) => {
      calls.push(u);
      if (fail) return new Response("x", { status: 500 });
      return base.fn(u);
    });
    await expect(src.loadTraffic()).rejects.toThrow(/HTTP 500/);
    fail = false;
    const t1 = await src.loadTraffic();
    const t2 = await src.loadTraffic();
    expect(t1).toBe(t2);
    expect(calls).toHaveLength(2);
  });
});

describe("isSample", () => {
  it("is false for the real export and true if any file says sample", () => {
    expect(isSample(fixture("summary.json"), fixture("timeline.json"))).toBe(false);
    expect(isSample({ sample: false }, { sample: true })).toBe(true);
    expect(isSample(null, undefined)).toBe(false);
  });
});
