// Types for the website data files. The source of truth is web/schemas/*.schema.json;
// these types cover the fields the site reads.

export type LonLat = [number, number];
export type Path = LonLat[];

export interface Spread {
  median: number;
  p5: number;
  p95: number;
}

export interface Overlap {
  real_stations_matched: number;
  evolved_stations_matched: number;
  evolved_track_near_real: number;
}

export interface Comparison {
  champion_generation: number;
  champion_hash: string;
  champion_wins_full: boolean;
  budget: number;
  max_lines: number;
  station_radius_m: number;
  track_radius_m: number;
  overlap: Overlap;
  chance: {
    networks: number;
    seed: number;
    real_stations_matched: Spread;
    evolved_stations_matched: Spread;
    evolved_track_near_real: Spread;
  };
  sensitivity: {
    champion_win_share: number;
    ranking_changes: number;
    cases: { case: string; factor: number; champion_wins: boolean }[];
  };
}

export interface Summary {
  schema_version: 1;
  sample: boolean;
  generated_at: string;
  city: string;
  run: {
    id: string;
    seed: number;
    generation: number;
    champion_generation: number;
    finished: boolean;
    config_hash: string;
    snapshot_hash: string;
  };
  headline: { text: string; rediscovered: boolean; beat: boolean } | null;
  comparison: Comparison | null;
  notes: string[];
  /** Optional: spread of the full evaluation over all seeds of the city (Req 11.5). */
  seeds?: Seeds;
}

export interface SeedRun {
  seed: number;
  run: string;
  generation: number;
  champion_generation: number;
  fitness_min: number;
  champion_wins_full: boolean;
  overlap: Overlap;
}

export interface Seeds {
  metric: string;
  published_seed: number;
  fitness_min: { min: number; median: number; max: number };
  seeds: SeedRun[];
}

/** cities.json: the cities with exported data (web/schemas/cities.schema.json). */
export interface CityEntry {
  id: string;
  name: string;
  path: string;
}

export interface CityIndex {
  schema_version: 1;
  default: string;
  cities: CityEntry[];
}

export interface Metrics {
  perceived_time_min: number;
  mean_trip_time_min: number;
  rail_share: number;
  mode_shares: { walk: number; cycle: number; car: number; rail: number };
  congested_road_km: number | null;
  cost: number;
  lines: number;
  stations: number;
}

export interface NetLine {
  index: number;
  name: string;
  stations: number[];
  paths: Path[];
}

export interface NetStation {
  id: number;
  name: string | null;
  lon: number;
  lat: number;
  lines: number[];
  population_750m: number;
}

export interface Network {
  generation: number | null;
  metrics: Metrics;
  lines: NetLine[];
  stations: NetStation[];
}

export type NetworkKey = "baseline" | "real" | "champion";

export interface Networks {
  schema_version: 1;
  sample: boolean;
  station_radius_m: number;
  budget: number;
  sbahn: {
    lines: { name: string; paths: Path[] }[];
    stations: { name: string; lon: number; lat: number; lines: string[]; population_750m: number }[];
  };
  networks: Record<NetworkKey, Network>;
}

export interface Frame {
  generation: number;
  fitness_min: number;
  cost: number;
  lines: number[][];
}

export interface Timeline {
  schema_version: 1;
  sample: boolean;
  generations: number;
  champions_total: number;
  stops: Record<string, [number, number, number]>;
  frames: Frame[];
  history: { generation: number[]; champion_fitness: number[]; median_fitness: number[] };
}

export interface CityFeature {
  type: "Feature";
  properties: { layer: "water" | "park" | "road"; class?: string };
  geometry: { type: "Polygon" | "MultiPolygon" | "LineString" | "MultiLineString"; coordinates: unknown };
}

export interface City {
  type: "FeatureCollection";
  schema_version: 1;
  sample: boolean;
  bbox: [number, number, number, number];
  missing_layers: string[];
  features: CityFeature[];
}

export interface Traffic {
  schema_version: 1;
  sample: boolean;
  congested_above: number;
  roads: { class: string; path: Path }[];
  networks: Record<NetworkKey, { vc: number[] } | null>;
}

export interface FirstView {
  summary: Summary;
  networks: Networks;
  timeline: Timeline;
  city: City;
}
