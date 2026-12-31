// Writes the hand-made Berlin and Hamburg pilot fixtures for the city-switch tests (task 18)
// from the Munich smoke-export fixture: every coordinate is moved by the offset between the
// city centres, station names are replaced, traffic is cut to 300 roads and every file says
// `sample: true`. The figures are Munich's and mean nothing for these cities. Test data only:
// never copy these files to web/public/data.
//
//   node tests/fixtures/make-pilot-fixtures.mjs

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

const DATA = resolve(import.meta.dirname, "data");
const MUNICH = [11.575, 48.137];
const CITIES = {
  berlin: { name: "Berlin", centre: [13.405, 52.52], seeds: true },
  hamburg: { name: "Hamburg", centre: [9.993, 53.551], seeds: false },
};
const FILES = ["summary.json", "networks.json", "timeline.json", "city.geojson", "traffic.json"];
const round = (x) => Math.round(x * 1e5) / 1e5;

function shift(v, d) {
  if (Array.isArray(v)) {
    if (v.length >= 2 && typeof v[0] === "number" && typeof v[1] === "number" && v[0] > 9 && v[0] < 14 && v[1] > 47 && v[1] < 49.5) {
      return [round(v[0] + d[0]), round(v[1] + d[1]), ...v.slice(2)];
    }
    return v.map((x) => shift(x, d));
  }
  if (v && typeof v === "object") {
    const out = {};
    for (const [k, x] of Object.entries(v)) out[k] = shift(x, d);
    if (typeof v.lon === "number" && typeof v.lat === "number") {
      out.lon = round(v.lon + d[0]);
      out.lat = round(v.lat + d[1]);
    }
    return out;
  }
  return v;
}

function rename(stations, prefix) {
  stations.forEach((s, i) => {
    if (typeof s.name === "string") s.name = `${prefix} ${i + 1}`;
  });
}

for (const [id, c] of Object.entries(CITIES)) {
  const d = [c.centre[0] - MUNICH[0], c.centre[1] - MUNICH[1]];
  mkdirSync(resolve(DATA, id), { recursive: true });
  for (const file of FILES) {
    const munich = JSON.parse(readFileSync(resolve(DATA, "munich", file), "utf8"));
    const j = shift(munich, d);
    if (file === "city.geojson") {
      const [w, s, e, n] = munich.bbox;
      j.bbox = [round(w + d[0]), round(s + d[1]), round(e + d[0]), round(n + d[1])];
    }
    j.sample = true;
    if (file === "summary.json") {
      j.city = id;
      j.run.id = `${id}/gpu-seed-2`;
      j.run.seed = 2;
      j.headline.text = `SAMPLE ${c.name} pilot: fake headline for testing, not a result`;
      j.notes = [`hand-made ${c.name} pilot fixture for the city-switch tests`];
      if (c.seeds) {
        const ov = j.comparison.overlap;
        const seed = (s, f, g) => ({ seed: s, run: `${id}/gpu-seed-${s}`, generation: g, champion_generation: g - 3, fitness_min: f, champion_wins_full: false, overlap: ov });
        j.seeds = {
          metric: "CPU full evaluation of each seed's champion: perceived travel time in minutes",
          published_seed: 2,
          fitness_min: { min: 19.1234, median: 19.5, max: 20.25 },
          seeds: [seed(1, 19.5, 20), seed(2, 19.1234, 20), seed(3, 20.25, 20)],
        };
      }
    }
    if (file === "networks.json") {
      rename(j.sbahn.stations, `${c.name} sample S-Bahn stop`);
      rename(j.networks.real.stations, `${c.name} sample U-Bahn stop`);
    }
    if (file === "traffic.json") {
      const keep = 300;
      j.roads = j.roads.slice(0, keep);
      for (const net of Object.values(j.networks)) if (net) net.vc = net.vc.slice(0, keep);
    }
    writeFileSync(resolve(DATA, id, file), JSON.stringify(j));
  }
}

const index = {
  schema_version: 1,
  default: "munich",
  cities: [
    { id: "berlin", name: "Berlin", path: "berlin" },
    { id: "hamburg", name: "Hamburg", path: "hamburg" },
    { id: "munich", name: "Munich", path: "munich" },
  ],
};
writeFileSync(resolve(DATA, "cities.json"), JSON.stringify(index, null, 2) + "\n");
