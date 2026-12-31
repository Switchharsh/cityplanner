import { describe, expect, it } from "vitest";
import { linesFC, stationsFC, trafficFC } from "../../src/geo";
import { evolvedAt, fileNetwork, frameIndexAt, frameNetwork, sortedFrames, thinEven } from "../../src/timeline";
import type { Frame } from "../../src/types";
import { fixture } from "./helpers";

const frames = (gens: number[]): Frame[] => gens.map((g) => ({ generation: g, fitness_min: 20, cost: 1, lines: [] }));

describe("thinEven", () => {
  it("keeps short lists", () => {
    expect(thinEven([1, 2, 3], 60)).toEqual([1, 2, 3]);
  });

  it("keeps first and last and at most max items", () => {
    const xs = Array.from({ length: 301 }, (_, i) => i);
    const t = thinEven(xs, 60);
    expect(t.length).toBe(60);
    expect(t[0]).toBe(0);
    expect(t[t.length - 1]).toBe(300);
    expect([...t].sort((a, b) => a - b)).toEqual(t);
    expect(new Set(t).size).toBe(t.length);
  });

  it("edge cases", () => {
    expect(thinEven([1, 2, 3], 1)).toEqual([3]);
    expect(thinEven([1, 2, 3], 0)).toEqual([]);
    expect(thinEven([], 5)).toEqual([]);
  });
});

describe("frameIndexAt", () => {
  const fs = frames([0, 5, 20, 100]);
  it("finds the champion current at a generation", () => {
    expect(frameIndexAt(fs, 0)).toBe(0);
    expect(frameIndexAt(fs, 4)).toBe(0);
    expect(frameIndexAt(fs, 5)).toBe(1);
    expect(frameIndexAt(fs, 99)).toBe(2);
    expect(frameIndexAt(fs, 100)).toBe(3);
    expect(frameIndexAt(fs, 1000)).toBe(3);
  });
  it("before the first frame and with no frames", () => {
    expect(frameIndexAt(frames([3, 7]), 1)).toBe(0);
    expect(frameIndexAt([], 3)).toBe(-1);
  });
});

describe("sortedFrames", () => {
  it("sorts by generation and thins to 60", () => {
    const t = fixture("timeline.json");
    const base = t.frames[0];
    t.frames = Array.from({ length: 90 }, (_, i) => ({ ...base, generation: 89 - i }));
    const s = sortedFrames(t);
    expect(s.length).toBe(60);
    expect(s[0].generation).toBe(0);
    expect(s[59].generation).toBe(89);
  });
});

describe("frame networks", () => {
  const t = fixture("timeline.json");
  const n = fixture("networks.json");

  it("builds stations and lines from stops", () => {
    const net = frameNetwork(t, t.frames[0]);
    expect(net.lines.length).toBe(t.frames[0].lines.length);
    const ids = new Set(t.frames[0].lines.flat());
    expect(net.stations.length).toBe(ids.size);
    const first = t.frames[0].lines[0][0];
    const st = net.stations.find((s) => s.id === first)!;
    expect(st.population).toBe(t.stops[String(first)][2]);
    expect(st.lineIdx).toContain(0);
    expect(st.lineNames).toContain("Line 1");
  });

  it("uses networks.json for the final champion, the frame otherwise", () => {
    const f = t.frames[0];
    expect(f.generation).toBe(n.networks.champion.generation);
    expect(evolvedAt(n, t, f).stations.length).toBe(n.networks.champion.stations.length);
    const older = { ...f, generation: 0, lines: f.lines.slice(0, 1) };
    expect(evolvedAt(n, t, older).lines.length).toBe(1);
  });

  it("real network keeps names, lines and populations", () => {
    const real = fileNetwork(n, "real");
    const s0 = n.networks.real.stations[0];
    const d0 = real.stations[0];
    expect(d0.name).toBe(s0.name);
    expect(d0.population).toBe(s0.population_750m);
    expect(d0.lineNames.every((x: string) => /^U\d/.test(x))).toBe(true);
    expect(d0.key).toBe(`r-${s0.id}`);
  });

  it("GeoJSON for the map", () => {
    const real = fileNetwork(n, "real");
    const lfc = linesFC(real);
    expect(lfc.features.length).toBe(n.networks.real.lines.length);
    expect(lfc.features[0].properties.colour).toMatch(/^#/);
    const sfc = stationsFC(real);
    expect(sfc.features.length).toBe(real.stations.length);
    expect(sfc.features.some((f) => f.properties.transfer)).toBe(true);
  });

  it("traffic GeoJSON flags congestion and handles null load", () => {
    const tr = fixture("traffic.json");
    const fc = trafficFC(tr, "real")!;
    expect(fc.features.length).toBe(tr.roads.length);
    const over = tr.networks.real.vc.filter((v: number) => v > 1).length;
    expect(fc.features.filter((f) => f.properties.congested).length).toBe(over);
    tr.networks.real = null;
    expect(trafficFC(tr, "real")).toBeNull();
  });
});
