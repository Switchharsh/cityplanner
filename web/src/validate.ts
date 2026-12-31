// Basic shape checks for the data files. These are not a full JSON Schema validation
// (CI validates the files against web/schemas/ on the Python side). They catch the
// failures a visitor would otherwise see as an empty or broken map: a wrong file, a
// truncated export, a schema version the site does not know, or missing fields.

import type { City, CityIndex, Networks, Summary, Timeline, Traffic } from "./types";

export class ShapeError extends Error {
  constructor(
    readonly file: string,
    readonly where: string,
    readonly problem: string,
  ) {
    super(`${file}: ${where ? `${where} ` : ""}${problem}`);
    this.name = "ShapeError";
  }
}

type Obj = Record<string, unknown>;

function isObj(v: unknown): v is Obj {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function isNum(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

class Checker {
  constructor(readonly file: string) {}

  fail(where: string, problem: string): never {
    throw new ShapeError(this.file, where, problem);
  }

  obj(v: unknown, where: string): Obj {
    if (!isObj(v)) this.fail(where, "should be an object");
    return v;
  }

  arr(v: unknown, where: string): unknown[] {
    if (!Array.isArray(v)) this.fail(where, "should be a list");
    return v;
  }

  num(v: unknown, where: string): number {
    if (!isNum(v)) this.fail(where, "should be a number");
    return v;
  }

  numOrNull(v: unknown, where: string): number | null {
    if (v === null) return null;
    return this.num(v, where);
  }

  str(v: unknown, where: string): string {
    if (typeof v !== "string") this.fail(where, "should be text");
    return v;
  }

  bool(v: unknown, where: string): boolean {
    if (typeof v !== "boolean") this.fail(where, "should be true or false");
    return v;
  }

  header(v: unknown): Obj {
    const o = this.obj(v, "file");
    if (o.schema_version !== 1) {
      this.fail("schema_version", `is ${JSON.stringify(o.schema_version)}, this site reads version 1`);
    }
    this.bool(o.sample, "sample");
    return o;
  }

  point(v: unknown, where: string): void {
    const p = this.arr(v, where);
    if (p.length < 2 || !isNum(p[0]) || !isNum(p[1])) this.fail(where, "should be [lon, lat]");
    if (Math.abs(p[0]) > 180 || Math.abs(p[1]) > 90) this.fail(where, "is outside lon/lat range");
  }

  paths(v: unknown, where: string): void {
    this.arr(v, where).forEach((path, i) => {
      const pts = this.arr(path, `${where}[${i}]`);
      if (pts.length < 2) this.fail(`${where}[${i}]`, "needs at least 2 points");
      pts.forEach((pt, j) => this.point(pt, `${where}[${i}][${j}]`));
    });
  }
}

const METRIC_KEYS = ["perceived_time_min", "mean_trip_time_min", "rail_share", "cost"] as const;

export function checkSummary(v: unknown): Summary {
  const c = new Checker("summary.json");
  const o = c.header(v);
  c.str(o.city, "city");
  c.str(o.generated_at, "generated_at");
  const run = c.obj(o.run, "run");
  for (const k of ["seed", "generation", "champion_generation"]) c.num(run[k], `run.${k}`);
  c.str(run.id, "run.id");
  c.bool(run.finished, "run.finished");
  if (o.headline !== null) {
    const h = c.obj(o.headline, "headline");
    c.str(h.text, "headline.text");
  }
  if (o.comparison !== null) {
    const cmp = c.obj(o.comparison, "comparison");
    const ov = c.obj(cmp.overlap, "comparison.overlap");
    for (const k of ["real_stations_matched", "evolved_stations_matched", "evolved_track_near_real"]) {
      c.num(ov[k], `comparison.overlap.${k}`);
    }
    c.obj(cmp.chance, "comparison.chance");
    c.obj(cmp.sensitivity, "comparison.sensitivity");
  }
  c.arr(o.notes, "notes").forEach((n, i) => c.str(n, `notes[${i}]`));
  if (o.seeds !== undefined) {
    const sd = c.obj(o.seeds, "seeds");
    c.num(sd.published_seed, "seeds.published_seed");
    const f = c.obj(sd.fitness_min, "seeds.fitness_min");
    for (const k of ["min", "median", "max"]) c.num(f[k], `seeds.fitness_min.${k}`);
    const runs = c.arr(sd.seeds, "seeds.seeds");
    if (runs.length === 0) c.fail("seeds.seeds", "is empty");
    runs.forEach((r, i) => {
      const e = c.obj(r, `seeds.seeds[${i}]`);
      c.num(e.seed, `seeds.seeds[${i}].seed`);
      c.num(e.fitness_min, `seeds.seeds[${i}].fitness_min`);
      c.num(c.obj(e.overlap, `seeds.seeds[${i}].overlap`).real_stations_matched, `seeds.seeds[${i}].overlap.real_stations_matched`);
    });
  }
  return v as Summary;
}

const CITY_ID = /^[a-z][a-z0-9_-]*$/;

export function checkCities(v: unknown): CityIndex {
  const c = new Checker("cities.json");
  const o = c.obj(v, "file");
  if (o.schema_version !== 1) c.fail("schema_version", `is ${JSON.stringify(o.schema_version)}, this site reads version 1`);
  const cities = c.arr(o.cities, "cities");
  if (cities.length === 0) c.fail("cities", "is empty");
  const ids = new Set<string>();
  cities.forEach((x, i) => {
    const e = c.obj(x, `cities[${i}]`);
    const id = c.str(e.id, `cities[${i}].id`);
    c.str(e.name, `cities[${i}].name`);
    const path = c.str(e.path, `cities[${i}].path`);
    if (!CITY_ID.test(id)) c.fail(`cities[${i}].id`, "should be lower-case letters, digits, - or _");
    if (!CITY_ID.test(path)) c.fail(`cities[${i}].path`, "should be a folder name");
    if (ids.has(id)) c.fail(`cities[${i}].id`, `${id} is listed twice`);
    ids.add(id);
  });
  const def = c.str(o.default, "default");
  if (!ids.has(def)) c.fail("default", `${def} is not in cities`);
  return v as CityIndex;
}

export function checkNetworks(v: unknown): Networks {
  const c = new Checker("networks.json");
  const o = c.header(v);
  const sb = c.obj(o.sbahn, "sbahn");
  c.arr(sb.lines, "sbahn.lines").forEach((l, i) => {
    const line = c.obj(l, `sbahn.lines[${i}]`);
    c.str(line.name, `sbahn.lines[${i}].name`);
    c.paths(line.paths, `sbahn.lines[${i}].paths`);
  });
  c.arr(sb.stations, "sbahn.stations").forEach((s, i) => {
    const st = c.obj(s, `sbahn.stations[${i}]`);
    c.num(st.lon, `sbahn.stations[${i}].lon`);
    c.num(st.lat, `sbahn.stations[${i}].lat`);
    c.num(st.population_750m, `sbahn.stations[${i}].population_750m`);
    c.arr(st.lines, `sbahn.stations[${i}].lines`);
  });
  const nets = c.obj(o.networks, "networks");
  for (const key of ["baseline", "real", "champion"]) {
    const w = `networks.${key}`;
    const n = c.obj(nets[key], w);
    const m = c.obj(n.metrics, `${w}.metrics`);
    for (const k of METRIC_KEYS) c.num(m[k], `${w}.metrics.${k}`);
    c.numOrNull(m.congested_road_km, `${w}.metrics.congested_road_km`);
    const stations = c.arr(n.stations, `${w}.stations`);
    stations.forEach((s, i) => {
      const st = c.obj(s, `${w}.stations[${i}]`);
      c.num(st.lon, `${w}.stations[${i}].lon`);
      c.num(st.lat, `${w}.stations[${i}].lat`);
      c.num(st.population_750m, `${w}.stations[${i}].population_750m`);
      if (st.name !== null) c.str(st.name, `${w}.stations[${i}].name`);
      c.arr(st.lines, `${w}.stations[${i}].lines`);
    });
    c.arr(n.lines, `${w}.lines`).forEach((l, i) => {
      const line = c.obj(l, `${w}.lines[${i}]`);
      const idx = c.num(line.index, `${w}.lines[${i}].index`);
      if (idx < 0 || idx > 7) c.fail(`${w}.lines[${i}].index`, "should be 0 to 7");
      c.str(line.name, `${w}.lines[${i}].name`);
      c.paths(line.paths, `${w}.lines[${i}].paths`);
      c.arr(line.stations, `${w}.lines[${i}].stations`).forEach((s, j) => {
        if (!isNum(s) || s < 0 || s >= stations.length) {
          c.fail(`${w}.lines[${i}].stations[${j}]`, "is not a position in the stations list");
        }
      });
    });
  }
  return v as Networks;
}

export function checkTimeline(v: unknown): Timeline {
  const c = new Checker("timeline.json");
  const o = c.header(v);
  c.num(o.generations, "generations");
  const stops = c.obj(o.stops, "stops");
  for (const [id, s] of Object.entries(stops)) {
    const p = c.arr(s, `stops.${id}`);
    if (p.length !== 3 || !p.every(isNum)) c.fail(`stops.${id}`, "should be [lon, lat, population]");
  }
  const frames = c.arr(o.frames, "frames");
  if (frames.length === 0) c.fail("frames", "is empty");
  frames.forEach((f, i) => {
    const fr = c.obj(f, `frames[${i}]`);
    c.num(fr.generation, `frames[${i}].generation`);
    c.num(fr.fitness_min, `frames[${i}].fitness_min`);
    c.num(fr.cost, `frames[${i}].cost`);
    c.arr(fr.lines, `frames[${i}].lines`).forEach((l, j) => {
      c.arr(l, `frames[${i}].lines[${j}]`).forEach((id, k) => {
        if (!(String(id) in stops)) c.fail(`frames[${i}].lines[${j}][${k}]`, `stop ${String(id)} is not in stops`);
      });
    });
  });
  c.obj(o.history, "history");
  return v as Timeline;
}

export function checkCity(v: unknown): City {
  const c = new Checker("city.geojson");
  const o = c.header(v);
  if (o.type !== "FeatureCollection") c.fail("type", "should be FeatureCollection");
  const bbox = c.arr(o.bbox, "bbox");
  if (bbox.length !== 4 || !bbox.every(isNum)) c.fail("bbox", "should be [west, south, east, north]");
  const [w, s, e, n] = bbox as number[];
  if (!(w < e && s < n)) c.fail("bbox", "has west >= east or south >= north");
  c.arr(o.missing_layers, "missing_layers");
  c.arr(o.features, "features").forEach((f, i) => {
    const ft = c.obj(f, `features[${i}]`);
    const props = c.obj(ft.properties, `features[${i}].properties`);
    c.str(props.layer, `features[${i}].properties.layer`);
    const g = c.obj(ft.geometry, `features[${i}].geometry`);
    c.str(g.type, `features[${i}].geometry.type`);
    c.arr(g.coordinates, `features[${i}].geometry.coordinates`);
  });
  return v as City;
}

export function checkTraffic(v: unknown): Traffic {
  const c = new Checker("traffic.json");
  const o = c.header(v);
  const roads = c.arr(o.roads, "roads");
  roads.forEach((r, i) => {
    const road = c.obj(r, `roads[${i}]`);
    const path = c.arr(road.path, `roads[${i}].path`);
    if (path.length < 2) c.fail(`roads[${i}].path`, "needs at least 2 points");
  });
  const nets = c.obj(o.networks, "networks");
  for (const key of ["baseline", "real", "champion"]) {
    const n = nets[key];
    if (n === null) continue;
    const vc = c.arr(c.obj(n, `networks.${key}`).vc, `networks.${key}.vc`);
    if (vc.length !== roads.length) {
      c.fail(`networks.${key}.vc`, `has ${vc.length} values for ${roads.length} roads`);
    }
  }
  return v as Traffic;
}
