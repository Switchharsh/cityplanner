// Comparison figures (Req 9.4) and overlap text, as plain data for the sheet.

import { costUnits, km, minutes, percent, NOT_AVAILABLE } from "./format";
import type { Comparison, Metrics, Networks, Seeds, Spread } from "./types";

export interface FigureRow {
  label: string;
  hint: string;
  values: [string, string, string]; // baseline, real, champion
}

// Travel times differ by about 0.1 min between networks, so they get two decimals: with one,
// the real and evolved networks can both read the same value under a "beat" headline.
const TIME_DIGITS = 2;

const ROWS: { label: string; hint: string; get: (m: Metrics) => string }[] = [
  {
    label: "Perceived travel time",
    hint: "average over all trips, all modes; lower is better (the fitness)",
    get: (m) => minutes(m.perceived_time_min, TIME_DIGITS),
  },
  {
    label: "Average trip time",
    hint: "time of the mode people choose",
    get: (m) => minutes(m.mean_trip_time_min, TIME_DIGITS),
  },
  { label: "Rail share", hint: "share of trips by U-Bahn or S-Bahn", get: (m) => percent(m.rail_share) },
  { label: "Congested road length", hint: "roads over capacity at peak hour", get: (m) => km(m.congested_road_km) },
  { label: "Cost", hint: "build cost in model units", get: (m) => costUnits(m.cost) },
];

export function figureRows(n: Networks | null | undefined): FigureRow[] {
  return ROWS.map((r) => {
    const get = (k: "baseline" | "real" | "champion") => {
      const m = n?.networks?.[k]?.metrics;
      return m ? r.get(m) : NOT_AVAILABLE;
    };
    return { label: r.label, hint: r.hint, values: [get("baseline"), get("real"), get("champion")] };
  });
}

function spread(s: Spread | undefined): string {
  if (!s) return NOT_AVAILABLE;
  return `chance level ${percent(s.median, 0)} (5 to 95%: ${percent(s.p5, 0)} to ${percent(s.p95, 0)})`;
}

export interface OverlapLine {
  label: string;
  value: string;
  chance: string;
}

/** Overlap with the real network against chance, or null when there is no comparison. */
export function overlapLines(c: Comparison | null | undefined): OverlapLine[] | null {
  if (!c) return null;
  const r = c.station_radius_m;
  return [
    {
      label: `Real stations with an evolved station within ${r} m`,
      value: percent(c.overlap.real_stations_matched, 0),
      chance: spread(c.chance?.real_stations_matched),
    },
    {
      label: `Evolved stations with a real station within ${r} m`,
      value: percent(c.overlap.evolved_stations_matched, 0),
      chance: spread(c.chance?.evolved_stations_matched),
    },
    {
      label: `Evolved track within ${c.track_radius_m} m of real track`,
      value: percent(c.overlap.evolved_track_near_real, 0),
      chance: spread(c.chance?.evolved_track_near_real),
    },
  ];
}

export function sensitivityText(c: Comparison | null | undefined): string {
  if (!c?.sensitivity) return NOT_AVAILABLE;
  const n = c.sensitivity.cases?.length ?? 0;
  return `In this simulation the evolved network beats the real one in ${percent(c.sensitivity.champion_win_share, 0)} of ${n} cases with one assumption raised or lowered by 30%.`;
}

export interface SeedSpread {
  summary: string;
  rows: { label: string; value: string; overlap: string; published: boolean }[];
}

/** The spread over seeds beside the published champion (Req 11.5), or null without one. */
export function seedSpread(s: Seeds | null | undefined): SeedSpread | null {
  if (!s || !s.seeds?.length) return null;
  const n = s.seeds.length;
  const f = s.fitness_min;
  return {
    summary:
      `The map shows the best of ${n} ${n === 1 ? "seed" : "seeds"} (seed ${s.published_seed}), each evolved from a different random start. ` +
      `Perceived travel time of their champions in the full evaluation: best ${minutes(f.min, 2)}, median ${minutes(f.median, 2)}, worst ${minutes(f.max, 2)}.`,
    rows: s.seeds.map((e) => ({
      label: `Seed ${e.seed}${e.seed === s.published_seed ? " (shown)" : ""}`,
      value: minutes(e.fitness_min, 2),
      overlap: `${percent(e.overlap?.real_stations_matched, 0)} of real stations matched`,
      published: e.seed === s.published_seed,
    })),
  };
}
