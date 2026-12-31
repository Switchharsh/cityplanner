// Main screen: city switch, headline, map with Real / Evolved / Both, timeline, figures sheet.

import "./style.css";
import { lineColour, REAL, SBAHN } from "./colors";
import { chooseCity, cityHref, cityList, requestedCity } from "./cities";
import { cityBase, createDataSource, DataError, isSample, loadCityIndex, type DataSource } from "./data";
import { byId, h } from "./dom";
import { figureRows, overlapLines, seedSpread, sensitivityText } from "./figures";
import { costUnits, integer, minutes, NOT_AVAILABLE, people, stationName } from "./format";
import { linesFC, sbahnLinesFC, sbahnStationsFC, stationsFC, trafficFC } from "./geo";
import { headlineText, runStatus } from "./headline";
import type { MapApi, View } from "./map";
import { dataRoot, siteUrl } from "./paths";
import { evolvedAt, fileNetwork, sortedFrames, frameIndexAt, type DrawNetwork, type DrawStation } from "./timeline";
import type { CityEntry, CityIndex, FirstView, Frame } from "./types";

type Kind = "real" | "evolved" | "sbahn";
interface StationRef {
  st: DrawStation;
  kind: Kind;
}

/** Display name; evolved stations have no name in the data. */
function label(r: StationRef): string {
  return r.kind === "evolved" && !r.st.name?.trim() ? `Evolved station ${r.st.id}` : stationName(r.st.name, r.st.id);
}

const BASE = import.meta.env.BASE_URL;
const DATA_ROOT = dataRoot(BASE);
const PLAY_STEP_MS = 700;
const EXPORT_HINT = "The page needs the result files from the latest export. Try reloading the page. If this message stays, the export may not have run yet.";

function showError(message: string, ...detail: (string | Node)[]): void {
  const box = byId("error");
  box.replaceChildren(h("h2", {}, message), ...detail.map((d) => (typeof d === "string" ? h("p", {}, d) : d)));
  box.hidden = false;
  byId("map").hidden = true;
}

function clearError(): void {
  byId("error").hidden = true;
  byId("error").replaceChildren();
  byId("map").hidden = false;
}

function loadFailed(e: unknown): void {
  byId("headline").textContent = "The results could not be loaded.";
  byId("run-status").textContent = "";
  const detail = e instanceof DataError ? `${e.file} ${e.reason}.` : String(e);
  showError("No data to show", detail, EXPORT_HINT);
  document.body.dataset.state = "error";
}

/**
 * Loads the city index, then only the chosen city's files. Switching city replaces the App;
 * the address carries ?city= so a view can be shared, and Back returns to the previous city.
 */
class CitySwitch {
  private app: App | null = null;
  private token = 0;
  private readonly select = byId<HTMLSelectElement>("city");

  constructor(private readonly index: CityIndex) {}

  init(): void {
    const { select, index } = this;
    select.replaceChildren(...index.cities.map((c) => h("option", { value: c.id }, c.name)));
    select.disabled = index.cities.length < 2;
    select.addEventListener("change", () => {
      if (select.value) void this.show(select.value, true);
    });
    window.addEventListener("popstate", () => void this.show(requestedCity(location.search), false));
  }

  async show(requested: string | null, push: boolean): Promise<void> {
    const my = ++this.token;
    this.app?.destroy();
    this.app = null;
    clearError();
    const choice = chooseCity(this.index, requested);
    if (push) history.pushState(null, "", cityHref(location.href, choice.ok ? choice.city.id : (requested ?? "")));
    if (!choice.ok) {
      this.missing(choice.requested);
      return;
    }
    const city = choice.city;
    this.select.value = city.id;
    this.setLinks(city);
    document.title = `Metro Evolver: an evolved metro for ${city.name}`;
    document.body.dataset.state = "loading";
    document.body.dataset.city = city.id;
    byId("headline").textContent = `Loading results for ${city.name}…`;
    byId("run-status").textContent = "";
    byId("sample-banner").hidden = true;
    const source = createDataSource(cityBase(DATA_ROOT, city));
    let data: FirstView;
    try {
      data = await source.loadFirstView();
    } catch (e) {
      if (my === this.token) loadFailed(e);
      return;
    }
    if (my !== this.token) return; // another city was chosen meanwhile
    byId("city-status").textContent = `Showing ${city.name}.`;
    this.app = new App(data, source);
    await this.app.init();
  }

  private missing(id: string): void {
    this.select.selectedIndex = -1;
    delete document.body.dataset.city;
    byId("headline").textContent = "There are no results for this city.";
    byId("run-status").textContent = "";
    byId("sample-banner").hidden = true;
    const links = h(
      "ul",
      {},
      ...this.index.cities.map((c) => h("li", {}, h("a", { href: cityHref(location.href, c.id) }, c.name))),
    );
    showError(`No data for “${id}”`, `This site has results for ${cityList(this.index)}. Choose one of them:`, links);
    byId("city-status").textContent = `No data for ${id}.`;
    document.body.dataset.state = "error";
  }

  /** The Method page shows the same city. */
  private setLinks(city: CityEntry): void {
    for (const a of document.querySelectorAll<HTMLAnchorElement>("a.method-link")) {
      a.href = cityHref(new URL(siteUrl(BASE, "method.html"), location.href).href, city.id);
    }
  }
}

async function start(): Promise<void> {
  let index: CityIndex;
  try {
    index = await loadCityIndex(DATA_ROOT);
  } catch (e) {
    loadFailed(e);
    return;
  }
  const cities = new CitySwitch(index);
  cities.init();
  await cities.show(requestedCity(location.search), false);
}

class App {
  private view: View = "evolved";
  private frames: Frame[];
  private frameIdx: number;
  private evolved: DrawNetwork;
  private real: DrawNetwork;
  private stations = new Map<string, StationRef>();
  private mapApi: MapApi | null = null;
  private timer: number | null = null;
  private trafficOn = false;
  private selectedKey: string | null = null;
  private returnFocus: HTMLElement | null = null;
  // Removes every listener of this App when another city replaces it.
  private readonly life = new AbortController();
  private resize: ResizeObserver | null = null;
  private destroyed = false;

  constructor(
    private readonly d: FirstView,
    private readonly source: DataSource,
  ) {
    this.frames = sortedFrames(d.timeline);
    const champGen = d.networks.networks.champion.generation;
    this.frameIdx = champGen === null ? this.frames.length - 1 : frameIndexAt(this.frames, champGen);
    this.real = fileNetwork(d.networks, "real");
    this.evolved = evolvedAt(d.networks, d.timeline, this.frames[this.frameIdx]);
  }

  /** Stop everything this App started: timer, listeners, map. The DOM stays for the next. */
  destroy(): void {
    this.destroyed = true;
    this.pause();
    this.life.abort();
    this.resize?.disconnect();
    this.returnFocus = null; // keep focus on the city switch
    this.closeStation();
    this.mapApi?.map.remove();
    this.mapApi = null;
    delete (window as unknown as { __metro?: object }).__metro;
    delete byId("map").dataset.ready;
  }

  async init(): Promise<void> {
    const { summary, networks, timeline, city } = this.d;
    byId("headline").textContent = headlineText(summary);
    byId("run-status").textContent = runStatus(summary) + (summary.seeds ? ` Best of ${summary.seeds.seeds.length} seeds.` : "");
    byId("sample-banner").hidden = !isSample(summary, networks, timeline, city);
    byId<HTMLInputElement>("traffic").checked = false;
    byId("traffic-status").textContent = "";
    for (const b of document.querySelectorAll<HTMLButtonElement>(".view-toggle button")) {
      b.setAttribute("aria-pressed", String(b.dataset.view === this.view));
    }

    this.renderFigures();
    this.initTimeline();
    this.initToggle();
    this.initSheet();
    this.initStationPanel();
    this.initTraffic();
    this.indexStations();
    this.renderStationList();
    this.renderLegend();

    try {
      // Loaded in the same bundle; the import is here so a WebGL failure is caught.
      const { createMap } = await import("./map");
      this.mapApi = createMap(byId("map"), city);
    } catch (e) {
      if (this.destroyed) return;
      showError("The map could not be drawn", `This browser could not start the map (${String(e)}). The figures below still work.`);
      document.body.dataset.state = "ready";
      return;
    }
    const m = this.mapApi;
    m.map.on("error", (ev) => console.error("map error", ev.error));
    await m.ready;
    if (this.destroyed) return;
    m.setSource("sbahn", sbahnLinesFC(networks));
    m.setSource("sbahn-st", sbahnStationsFC(networks));
    m.setSource("real", linesFC(this.real));
    m.setSource("real-st", stationsFC(this.real));
    this.drawEvolved();
    m.setView(this.view);
    this.fitNetworks();
    m.onStation((key) => this.openStation(key, false));
    // Read-only hook for the end-to-end tests: canvas position of a lon/lat and layer state.
    (window as unknown as { __metro: object }).__metro = {
      project: (lon: number, lat: number) => {
        const p = m.map.project([lon, lat]);
        return { x: p.x, y: p.y };
      },
      visible: (layer: string) => m.map.getLayoutProperty(layer, "visibility") !== "none",
      dashed: () => m.map.getPaintProperty("real-lines", "line-dasharray") !== undefined,
    };
    m.map.once("idle", () => {
      if (!this.destroyed) byId("map").dataset.ready = "true";
    });
    document.body.dataset.state = "ready";
  }

  /** First view: frame the real and evolved stations, clear of the controls and the sheet. */
  private fitNetworks(): void {
    const pts: [number, number][] = [...this.real.stations, ...fileNetwork(this.d.networks, "champion").stations].map((s) => [s.lon, s.lat]);
    const mapEl = byId("map");
    const mapBox = mapEl.getBoundingClientRect();
    const controls = document.querySelector(".controls")!.getBoundingClientRect();
    const sheet = byId("sheet").getBoundingClientRect();
    const sheetBelow = sheet.left < mapBox.right - 1 ? Math.max(0, mapBox.bottom - sheet.top) : 0;
    this.mapApi?.fitTo(pts, { top: controls.bottom - mapBox.top + 16, bottom: sheetBelow + 24, left: 24, right: 48 });
  }

  // ---------- figures ----------

  private renderFigures(): void {
    const { networks, summary } = this.d;
    const gen = networks.networks.champion.generation;
    byId("evolved-col").textContent = gen === null ? "Evolved" : `Evolved (gen. ${gen})`;
    const tbody = byId<HTMLTableElement>("figures").tBodies[0];
    tbody.replaceChildren(
      ...figureRows(networks).map((r) =>
        h(
          "tr",
          {},
          h("th", { scope: "row" }, h("span", {}, r.label), h("span", { class: "hint" }, r.hint)),
          ...r.values.map((v) => h("td", { class: v === NOT_AVAILABLE ? "na" : undefined }, v)),
        ),
      ),
    );

    const ov = overlapLines(summary.comparison);
    const ul = byId("overlap");
    if (!ov) {
      ul.replaceChildren(h("li", { class: "na" }, `Comparison: ${NOT_AVAILABLE}.`));
      byId("sensitivity").textContent = "";
    } else {
      ul.replaceChildren(
        ...ov.map((o) => h("li", {}, h("span", { class: "ov-label" }, o.label), h("strong", {}, o.value), h("span", { class: "muted" }, o.chance))),
      );
      byId("sensitivity").textContent = sensitivityText(summary.comparison);
    }

    const spread = seedSpread(summary.seeds);
    byId("seeds-wrap").hidden = spread === null;
    byId("seeds-text").textContent = spread?.summary ?? "";
    byId("seeds-list").replaceChildren(
      ...(spread?.rows ?? []).map((r) =>
        h("li", { class: r.published ? "published" : undefined }, h("span", { class: "ov-label" }, r.label), h("strong", {}, r.value), h("span", { class: "muted" }, r.overlap)),
      ),
    );

    const notes = summary.notes.filter((n) => n.trim());
    byId("notes-wrap").hidden = notes.length === 0;
    byId("notes").replaceChildren(...notes.map((n) => h("li", {}, n)));
  }

  // ---------- timeline ----------

  private initTimeline(): void {
    const range = byId<HTMLInputElement>("gen");
    const play = byId<HTMLButtonElement>("play");
    range.max = String(this.frames.length - 1);
    range.value = String(this.frameIdx);
    const single = this.frames.length < 2;
    range.disabled = single;
    play.disabled = single;
    const on = { signal: this.life.signal };
    range.addEventListener(
      "input",
      () => {
        this.pause();
        this.setFrame(Number(range.value));
      },
      on,
    );
    play.addEventListener("click", () => (this.timer === null ? this.play() : this.pause()), on);
    this.renderFrameLabel();
  }

  private play(): void {
    if (this.frames.length < 2) return;
    if (this.frameIdx >= this.frames.length - 1) this.setFrame(0);
    const play = byId<HTMLButtonElement>("play");
    play.textContent = "Pause";
    play.setAttribute("aria-label", "Pause timeline");
    this.timer = window.setInterval(() => {
      if (this.frameIdx >= this.frames.length - 1) {
        this.pause();
        return;
      }
      this.setFrame(this.frameIdx + 1);
    }, PLAY_STEP_MS);
  }

  private pause(): void {
    if (this.timer !== null) window.clearInterval(this.timer);
    this.timer = null;
    const play = byId<HTMLButtonElement>("play");
    play.textContent = "Play";
    play.setAttribute("aria-label", "Play timeline");
  }

  private setFrame(i: number): void {
    this.frameIdx = Math.max(0, Math.min(this.frames.length - 1, i));
    byId<HTMLInputElement>("gen").value = String(this.frameIdx);
    this.evolved = evolvedAt(this.d.networks, this.d.timeline, this.frames[this.frameIdx]);
    this.indexStations();
    this.drawEvolved();
    this.renderFrameLabel();
    this.renderStationList();
    if (this.selectedKey?.startsWith("e-") && !this.stations.has(this.selectedKey)) this.closeStation();
    else if (this.selectedKey) this.openStation(this.selectedKey, false, false);
  }

  private renderFrameLabel(): void {
    const f = this.frames[this.frameIdx];
    const total = this.d.timeline.generations;
    byId("gen-label").textContent = `Generation ${integer(f.generation)} of ${integer(total)}`;
    byId("gen").setAttribute("aria-valuetext", `Generation ${f.generation}`);
    const nLines = f.lines.length;
    byId("frame-info").textContent =
      `Champion: ${nLines} ${nLines === 1 ? "line" : "lines"}, cost ${costUnits(f.cost)}, ` +
      `quick estimate ${minutes(f.fitness_min)}`;
    byId("frame-info").title = "Perceived travel time from the quick evaluation used during evolution";
  }

  private drawEvolved(): void {
    if (!this.mapApi) return;
    this.mapApi.setSource("evolved", linesFC(this.evolved));
    this.mapApi.setSource("evolved-st", stationsFC(this.evolved));
  }

  // ---------- view toggle ----------

  private initToggle(): void {
    const buttons = [...document.querySelectorAll<HTMLButtonElement>(".view-toggle button")];
    for (const b of buttons) {
      b.addEventListener(
        "click",
        () => {
          this.view = b.dataset.view as View;
          for (const o of buttons) o.setAttribute("aria-pressed", String(o === b));
          this.mapApi?.setView(this.view);
          this.renderLegend();
          this.renderStationList();
          if (this.selectedKey && !this.stationVisible(this.selectedKey)) this.closeStation();
          if (this.trafficOn) void this.drawTraffic();
        },
        { signal: this.life.signal },
      );
    }
  }

  private renderLegend(): void {
    const items: Node[] = [];
    const swatch = (colour: string, dashed = false) =>
      h("span", { class: `swatch${dashed ? " dashed" : ""}`, style: `--c:${colour}`, "aria-hidden": "true" });
    if (this.view !== "evolved") items.push(h("span", { class: "key" }, swatch(REAL, this.view === "both"), this.view === "both" ? "Real U-Bahn (dashed)" : "Real U-Bahn"));
    if (this.view !== "real") items.push(h("span", { class: "key" }, h("span", { class: "swatch rainbow", "aria-hidden": "true" }), "Evolved lines"));
    items.push(h("span", { class: "key" }, swatch(SBAHN), "S-Bahn"));
    byId("legend").replaceChildren(...items);
  }

  // ---------- sheet ----------

  private initSheet(): void {
    const btn = byId<HTMLButtonElement>("sheet-toggle");
    const sheet = byId("sheet");
    // Keep the station panel and map attribution above the sheet on phones.
    const stage = sheet.parentElement!;
    const sync = () => stage.style.setProperty("--sheet-peek", `${sheet.offsetHeight}px`);
    if (typeof ResizeObserver === "function") {
      this.resize = new ResizeObserver(sync);
      this.resize.observe(sheet);
    }
    sync();
    btn.addEventListener(
      "click",
      () => {
        const open = btn.getAttribute("aria-expanded") !== "true";
        btn.setAttribute("aria-expanded", String(open));
        btn.textContent = open ? "Hide figures" : "Show figures";
        sheet.classList.toggle("open", open);
      },
      { signal: this.life.signal },
    );
  }

  // ---------- traffic ----------

  private initTraffic(): void {
    const box = byId<HTMLInputElement>("traffic");
    box.addEventListener(
      "change",
      () => {
        this.trafficOn = box.checked;
        if (!this.trafficOn) {
          this.mapApi?.setTraffic(false);
          byId("traffic-status").textContent = "";
          return;
        }
        void this.drawTraffic();
      },
      { signal: this.life.signal },
    );
  }

  private async drawTraffic(): Promise<void> {
    const status = byId("traffic-status");
    status.textContent = "Loading road traffic…";
    try {
      const t = await this.source.loadTraffic();
      if (!this.trafficOn || this.destroyed) return;
      const key = this.view === "real" ? "real" : "champion";
      const fc = trafficFC(t, key);
      if (!fc) {
        status.textContent = `Road traffic for this network: ${NOT_AVAILABLE}.`;
        this.mapApi?.setTraffic(false);
        return;
      }
      this.mapApi?.setSource("traffic", fc);
      this.mapApi?.setTraffic(true);
      const gen = this.d.networks.networks.champion.generation;
      const which = key === "real" ? "the real U-Bahn" : `the final evolved network${gen === null ? "" : ` (generation ${gen})`}`;
      const congested = fc.features.filter((f) => f.properties.congested).length;
      status.textContent = `Peak-hour road load with ${which}. Pale wide roads are over capacity (${integer(congested)} of ${integer(fc.features.length)} roads).`;
    } catch (e) {
      if (this.destroyed) return;
      status.textContent = e instanceof DataError ? `Road traffic could not be loaded: ${e.file} ${e.reason}.` : "Road traffic could not be loaded.";
      this.mapApi?.setTraffic(false);
    }
  }

  // ---------- stations ----------

  private indexStations(): void {
    this.stations.clear();
    for (const st of this.real.stations) this.stations.set(st.key, { st, kind: "real" });
    for (const st of this.evolved.stations) this.stations.set(st.key, { st, kind: "evolved" });
    this.d.networks.sbahn.stations.forEach((s, i) => {
      const key = `s-${i}`;
      this.stations.set(key, {
        kind: "sbahn",
        st: { key, name: s.name, id: i, lon: s.lon, lat: s.lat, lineIdx: [], lineNames: s.lines, population: s.population_750m },
      });
    });
  }

  private stationVisible(key: string): boolean {
    const ref = this.stations.get(key);
    if (!ref) return false;
    if (ref.kind === "sbahn") return true;
    return ref.kind === "real" ? this.view !== "evolved" : this.view !== "real";
  }

  private initStationPanel(): void {
    const on = { signal: this.life.signal };
    byId("station-close").addEventListener("click", () => this.closeStation(), on);
    byId("station").addEventListener(
      "keydown",
      (e) => {
        if (e.key === "Escape") this.closeStation();
      },
      on,
    );
  }

  private openStation(key: string, fromKeyboard: boolean, focus = true): void {
    const ref = this.stations.get(key);
    if (!ref) return;
    const { st, kind } = ref;
    this.selectedKey = key;
    const title = byId("station-title");
    title.textContent = label(ref);
    byId("station-kind").textContent = kind === "real" ? "Real U-Bahn station" : kind === "evolved" ? "Evolved network station" : "S-Bahn station (in every network)";
    byId("station-lines").replaceChildren(
      ...st.lineNames.map((name, i) => {
        const colour = kind === "evolved" ? lineColour(st.lineIdx[i]) : kind === "real" ? REAL : SBAHN;
        return h("li", {}, h("span", { class: "swatch", style: `--c:${colour}`, "aria-hidden": "true" }), name);
      }),
    );
    if (st.lineNames.length === 0) byId("station-lines").replaceChildren(h("li", { class: "na" }, `Lines: ${NOT_AVAILABLE}`));
    byId("station-pop").textContent = `Within ${this.d.networks.station_radius_m} m: ${people(st.population)}`;
    const panel = byId("station");
    panel.hidden = false;
    this.mapApi?.select([st.lon, st.lat]);
    if (fromKeyboard) {
      this.mapApi?.centre([st.lon, st.lat]);
      if (focus) title.focus();
    }
  }

  private closeStation(): void {
    this.selectedKey = null;
    byId("station").hidden = true;
    this.mapApi?.select(null);
    if (this.returnFocus?.isConnected) this.returnFocus.focus();
    this.returnFocus = null;
  }

  private renderStationList(): void {
    const groups: [string, StationRef[]][] = [];
    const of = (k: Kind) =>
      [...this.stations.values()].filter((r) => r.kind === k).sort((a, b) => label(a).localeCompare(label(b), "de"));
    if (this.view !== "evolved") groups.push(["Real U-Bahn", of("real")]);
    if (this.view !== "real") groups.push(["Evolved network", of("evolved").sort((a, b) => b.st.population - a.st.population)]);
    groups.push(["S-Bahn", of("sbahn")]);
    const wrap = byId("station-groups");
    wrap.replaceChildren(
      ...groups.map(([groupTitle, refs]) =>
        h(
          "section",
          { class: "station-group" },
          h("h3", {}, `${groupTitle} (${refs.length})`),
          refs.length
            ? h(
                "ul",
                {},
                ...refs.map((r) => {
                  const name = label(r);
                  const b = h("button", { type: "button", "data-key": r.st.key }, h("span", { class: "st-name" }, name), h("span", { class: "muted" }, people(r.st.population)));
                  b.addEventListener("click", () => {
                    this.returnFocus = b;
                    this.openStation(r.st.key, true);
                  });
                  return h("li", {}, b);
                }),
              )
            : h("p", { class: "na" }, `Stations: ${NOT_AVAILABLE}`),
        ),
      ),
    );
    const btnFor = this.returnFocus?.dataset.key;
    if (btnFor) this.returnFocus = [...wrap.querySelectorAll<HTMLElement>("button[data-key]")].find((b) => b.dataset.key === btnFor) ?? null;
  }
}

void start();
