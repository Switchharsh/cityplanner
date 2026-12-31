// Method page: static text plus the run identity and modelled mode split from the data files.

import "./style.css";
import { chooseCity, cityHref, requestedCity } from "./cities";
import { cityBase, createDataSource, DataError, isSample, loadCityIndex } from "./data";
import { byId, h } from "./dom";
import { dateTime, integer, percent } from "./format";
import { dataRoot, siteUrl } from "./paths";
import type { Networks, Summary } from "./types";

const BASE = import.meta.env.BASE_URL;
const DATA_ROOT = dataRoot(BASE);

function renderRun(s: Summary): void {
  const rows: [string, string][] = [
    ["City", s.city],
    ["Run", s.run.id],
    ["Seed", integer(s.run.seed)],
    ["Generations", `${integer(s.run.generation)}${s.run.finished ? " (finished)" : " (still running)"}`],
    ["Champion from generation", integer(s.run.champion_generation)],
    ["Exported", dateTime(s.generated_at)],
  ];
  byId("run").replaceChildren(...rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
}

function renderModes(n: Networks): void {
  const nets: [string, keyof Networks["networks"]][] = [
    ["S-Bahn only", "baseline"],
    ["Real U-Bahn", "real"],
    ["Evolved", "champion"],
  ];
  const modes = ["walk", "cycle", "car", "rail"] as const;
  const table = h(
    "table",
    { class: "figures" },
    h("caption", { class: "sr-only" }, "Modelled share of trips by mode"),
    h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Modelled share"), ...modes.map((m) => h("th", { scope: "col" }, m[0].toUpperCase() + m.slice(1))))),
    h(
      "tbody",
      {},
      ...nets.map(([label, key]) =>
        h("tr", {}, h("th", { scope: "row" }, label), ...modes.map((m) => h("td", {}, percent(n.networks[key].metrics.mode_shares[m])))),
      ),
    ),
  );
  byId("mode-split").replaceChildren(h("div", { class: "table-wrap" }, table));
}

async function start(): Promise<void> {
  const fail = (r: { reason: unknown }) =>
    h("p", { class: "na", role: "alert" }, r.reason instanceof DataError ? `${r.reason.file} ${r.reason.reason}.` : String(r.reason));
  // The run figures are for the city in the address (?city=), like the map page.
  let base: string;
  try {
    const choice = chooseCity(await loadCityIndex(DATA_ROOT), requestedCity(location.search));
    if (!choice.ok) throw new Error(`There are no results for “${choice.requested}”.`);
    base = cityBase(DATA_ROOT, choice.city);
    const back = document.querySelector<HTMLAnchorElement>("a.back-link");
    if (back) back.href = cityHref(new URL(siteUrl(BASE), location.href).href, choice.city.id);
  } catch (e) {
    byId("run").replaceWith(fail({ reason: e }));
    byId("mode-split").replaceChildren(fail({ reason: e }));
    return;
  }
  const source = createDataSource(base);
  const [s, n] = await Promise.allSettled([source.loadSummary(), source.loadNetworks()]);
  if (s.status === "fulfilled") renderRun(s.value);
  else byId("run").replaceWith(fail(s));
  if (n.status === "fulfilled") renderModes(n.value);
  else byId("mode-split").replaceChildren(fail(n));
  byId("sample-banner").hidden = !isSample(
    s.status === "fulfilled" ? s.value : null,
    n.status === "fulfilled" ? n.value : null,
  );
}

void start();
