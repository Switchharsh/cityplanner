// MapLibre map drawn only from the site's own data: no tile server, glyphs, sprites or
// API keys. Labels are HTML (station panel), so there are no symbol layers.

import { AttributionControl, Map as MlMap, NavigationControl, setWorkerUrl } from "maplibre-gl";
import type { GeoJSONSource, LngLatBoundsLike, MapGeoJSONFeature, MapMouseEvent, StyleSpecification } from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import "maplibre-gl/dist/maplibre-gl.css";
import * as C from "./colors";
import { EMPTY, type FC } from "./geo";
import type { City } from "./types";

setWorkerUrl(workerUrl);

type GJ = Parameters<GeoJSONSource["setData"]>[0];

export type View = "real" | "evolved" | "both";

const STATION_LAYERS = ["real-stations", "evolved-stations", "sbahn-stations"];

function style(city: City): StyleSpecification {
  const cityData = city as unknown as GJ;
  const lineGlow = (source: string, colour: unknown, id: string) => ({
    id,
    type: "line" as const,
    source,
    layout: { "line-cap": "round" as const, "line-join": "round" as const },
    paint: {
      "line-color": colour as string,
      "line-width": ["interpolate", ["linear"], ["zoom"], 9, 6, 14, 18] as unknown as number,
      "line-blur": ["interpolate", ["linear"], ["zoom"], 9, 4, 14, 10] as unknown as number,
      "line-opacity": 0.35,
    },
  });
  const lineCore = (source: string, colour: unknown, id: string) => ({
    id,
    type: "line" as const,
    source,
    layout: { "line-cap": "butt" as const, "line-join": "round" as const },
    paint: {
      "line-color": colour as string,
      "line-width": ["interpolate", ["linear"], ["zoom"], 9, 2.5, 14, 6] as unknown as number,
    },
  });
  const stationCircle = (source: string, id: string, stroke: unknown) => ({
    id,
    type: "circle" as const,
    source,
    paint: {
      "circle-radius": [
        "interpolate",
        ["linear"],
        ["zoom"],
        9,
        ["case", ["get", "transfer"], 3.5, 2.5],
        14,
        ["case", ["get", "transfer"], 8, 6],
      ] as unknown as number,
      "circle-color": C.LAND,
      "circle-stroke-color": stroke as string,
      "circle-stroke-width": ["interpolate", ["linear"], ["zoom"], 9, 1.2, 14, 2.5] as unknown as number,
    },
  });

  return {
    version: 8,
    sources: {
      city: { type: "geojson", data: cityData },
      traffic: { type: "geojson", data: EMPTY as GJ },
      sbahn: { type: "geojson", data: EMPTY as GJ },
      "sbahn-st": { type: "geojson", data: EMPTY as GJ },
      real: { type: "geojson", data: EMPTY as GJ },
      "real-st": { type: "geojson", data: EMPTY as GJ },
      evolved: { type: "geojson", data: EMPTY as GJ },
      "evolved-st": { type: "geojson", data: EMPTY as GJ },
      selected: { type: "geojson", data: EMPTY as GJ },
    },
    layers: [
      { id: "land", type: "background", paint: { "background-color": C.LAND } },
      { id: "water", type: "fill", source: "city", filter: ["==", ["get", "layer"], "water"], paint: { "fill-color": C.WATER } },
      { id: "park", type: "fill", source: "city", filter: ["==", ["get", "layer"], "park"], paint: { "fill-color": C.PARK } },
      {
        id: "roads",
        type: "line",
        source: "city",
        filter: ["==", ["get", "layer"], "road"],
        paint: {
          "line-color": ["match", ["get", "class"], ["motorway", "trunk"], C.ROAD_MAJOR, C.ROAD],
          "line-width": ["interpolate", ["linear"], ["zoom"], 9, 0.5, 14, 2.5],
        },
      },
      {
        id: "traffic",
        type: "line",
        source: "traffic",
        layout: { visibility: "none", "line-cap": "round" },
        paint: {
          "line-color": [
            "case",
            ["get", "congested"],
            C.TRAFFIC_CONGESTED,
            ["interpolate", ["linear"], ["get", "vc"], ...C.TRAFFIC_STOPS.flat()],
          ],
          "line-width": ["interpolate", ["linear"], ["zoom"], 9, ["case", ["get", "congested"], 2.2, 0.8], 14, ["case", ["get", "congested"], 6, 2]],
        },
      },
      {
        id: "sbahn-lines",
        type: "line",
        source: "sbahn",
        paint: { "line-color": C.SBAHN, "line-width": ["interpolate", ["linear"], ["zoom"], 9, 1, 14, 3], "line-opacity": 0.7 },
      },
      lineGlow("real", C.REAL, "real-glow"),
      lineCore("real", C.REAL, "real-lines"),
      lineGlow("evolved", ["get", "colour"], "evolved-glow"),
      lineCore("evolved", ["get", "colour"], "evolved-lines"),
      {
        id: "sbahn-stations",
        type: "circle",
        source: "sbahn-st",
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 9, 1.5, 14, 4],
          "circle-color": C.SBAHN,
        },
      },
      stationCircle("real-st", "real-stations", C.REAL),
      stationCircle("evolved-st", "evolved-stations", ["get", "colour"]),
      {
        id: "selected",
        type: "circle",
        source: "selected",
        paint: {
          "circle-radius": 11,
          "circle-color": "rgba(0,0,0,0)",
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 2.5,
        },
      },
    ],
  };
}

export interface MapApi {
  map: MlMap;
  ready: Promise<void>;
  setSource(id: "sbahn" | "sbahn-st" | "real" | "real-st" | "evolved" | "evolved-st" | "traffic", fc: FC): void;
  setView(view: View): void;
  setTraffic(visible: boolean): void;
  select(lonLat: [number, number] | null): void;
  centre(lonLat: [number, number]): void;
  fitTo(points: [number, number][], padding: { top: number; bottom: number; left: number; right: number }): void;
  onStation(cb: (key: string) => void): void;
}

export function reducedMotion(): boolean {
  return typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function createMap(container: HTMLElement, city: City): MapApi {
  const [w, s, e, n] = city.bbox;
  const bounds: LngLatBoundsLike = [
    [w, s],
    [e, n],
  ];
  const padX = (e - w) * 0.5;
  const padY = (n - s) * 0.5;
  const map = new MlMap({
    container,
    style: style(city),
    bounds,
    fitBoundsOptions: { padding: 8 },
    maxBounds: [
      [w - padX, s - padY],
      [e + padX, n + padY],
    ],
    minZoom: 8,
    maxZoom: 16,
    attributionControl: false,
    dragRotate: false,
    pitchWithRotate: false,
    fadeDuration: 0,
    cooperativeGestures: false,
  });
  map.touchZoomRotate.disableRotation();
  map.keyboard.disableRotation();
  map.addControl(new NavigationControl({ showCompass: false }), "top-right");
  map.addControl(
    new AttributionControl({
      compact: true,
      customAttribution:
        '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a> · Kontur Population (CC BY 4.0)',
    }),
    "bottom-right",
  );

  const ready = new Promise<void>((resolve) => {
    if (map.loaded()) resolve();
    else map.once("load", () => resolve());
  });

  let stationCb: ((key: string) => void) | null = null;
  map.on("click", (ev: MapMouseEvent) => {
    const r = 14; // finger-sized hit box
    const layers = STATION_LAYERS.filter((l) => map.getLayer(l) && map.getLayoutProperty(l, "visibility") !== "none");
    const hits: MapGeoJSONFeature[] = map.queryRenderedFeatures(
      [
        [ev.point.x - r, ev.point.y - r],
        [ev.point.x + r, ev.point.y + r],
      ],
      { layers },
    );
    if (!hits.length || !stationCb) return;
    // Prefer metro stations over S-Bahn ones, then the nearest.
    let best = hits[0];
    let bestScore = Infinity;
    for (const h of hits) {
      if (h.geometry.type !== "Point") continue;
      const p = map.project(h.geometry.coordinates as [number, number]);
      const d = Math.hypot(p.x - ev.point.x, p.y - ev.point.y) + (h.layer.id === "sbahn-stations" ? 10 : 0);
      if (d < bestScore) {
        bestScore = d;
        best = h;
      }
    }
    stationCb(String(best.properties.key));
  });
  for (const l of STATION_LAYERS) {
    map.on("mouseenter", l, () => (map.getCanvas().style.cursor = "pointer"));
    map.on("mouseleave", l, () => (map.getCanvas().style.cursor = ""));
  }

  const vis = (id: string, on: boolean) => map.setLayoutProperty(id, "visibility", on ? "visible" : "none");

  return {
    map,
    ready,
    setSource(id, fc) {
      (map.getSource(id) as GeoJSONSource).setData(fc as GJ);
    },
    setView(view) {
      const real = view !== "evolved";
      const evolved = view !== "real";
      for (const l of ["real-glow", "real-lines", "real-stations"]) vis(l, real);
      for (const l of ["evolved-glow", "evolved-lines", "evolved-stations"]) vis(l, evolved);
      // In Both the real network is dashed, so colour is never the only cue.
      map.setPaintProperty("real-lines", "line-dasharray", view === "both" ? [2, 1.5] : undefined);
      map.setPaintProperty("real-glow", "line-opacity", view === "both" ? 0.15 : 0.35);
    },
    setTraffic(visible) {
      vis("traffic", visible);
      vis("roads", !visible);
    },
    select(lonLat) {
      const fc: FC = lonLat
        ? { type: "FeatureCollection", features: [{ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: lonLat } }] }
        : EMPTY;
      (map.getSource("selected") as GeoJSONSource).setData(fc as GJ);
    },
    centre(lonLat) {
      if (map.getBounds().contains(lonLat)) return;
      if (reducedMotion()) map.jumpTo({ center: lonLat });
      else map.easeTo({ center: lonLat, duration: 300 });
    },
    fitTo(points, padding) {
      if (points.length < 2) return;
      const lons = points.map((p) => p[0]);
      const lats = points.map((p) => p[1]);
      const b: LngLatBoundsLike = [
        [Math.min(...lons), Math.min(...lats)],
        [Math.max(...lons), Math.max(...lats)],
      ];
      const c = map.getContainer();
      // Skip padding that would leave no room (very small screens).
      const fits = padding.top + padding.bottom < c.clientHeight - 80 && padding.left + padding.right < c.clientWidth - 80;
      map.fitBounds(b, { padding: fits ? padding : 10, animate: false, maxZoom: 13 });
    },
    onStation(cb) {
      stationCb = cb;
    },
  };
}
