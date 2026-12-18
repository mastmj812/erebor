import type { EconProvenance, GunbarrelPad } from "../store";
import { deckLabel } from "./boxMap";
import { fetchHighgradeGunbarrel } from "./highgrade";

// Runway tab: remaining BOX inventory life by operator (backend app/runway.py + app/api/runway.py).
// Years = footage / pace. The PV is Steven's, one deck, used as a sign only (display only, D13).
export type RwCutoff = "pv10" | "pv20" | "pv30";
export const RW_CUTOFFS: { value: RwCutoff; label: string }[] = [
  { value: "pv10", label: "PV10 > 0" }, { value: "pv20", label: "PV20 > 0" }, { value: "pv30", label: "PV30 > 0" },
];
export const RW_DECK = "wti70_hh3";

// Every inventory stick is in exactly one class; all five are always shown.
export type RwClass = "pos" | "neg" | "unpriced" | "flow_flagged" | "no_forecast";
export const RW_CLASSES: { key: RwClass; label: string; note: string; color: string }[] = [
  { key: "pos", label: "Clears the cutoff", note: "priced, PV above zero", color: "#2563eb" },
  { key: "neg", label: "Does not clear", note: "priced, PV zero or less", color: "#dc2626" },
  { key: "unpriced", label: "Unpriced", note: "BOX forecast, no price yet: unknown", color: "#f59e0b" },
  { key: "flow_flagged", label: "Flow-flagged", note: "over-dense bench row: left out", color: "#7c3aed" },
  { key: "no_forecast", label: "No BOX forecast", note: "BOX declined it: not unknown", color: "#71717a" },
];
export const RW_CLASS_COLOR = Object.fromEntries(RW_CLASSES.map((c) => [c.key, c.color])) as Record<RwClass, string>;
export const RW_CLASS_LABEL = Object.fromEntries(RW_CLASSES.map((c) => [c.key, c.label])) as Record<RwClass, string>;
export const RW_NOT_INVENTORY = "#a1a1aa"; // gunbarrel: a stick in the DSU that does not count as inventory
export const RW_PRODUCER = "#18181b";

export interface RwCut {
  n: Record<RwClass, number>;
  ft: Record<RwClass, number>;
  years_low: number | null;   // priced sticks that clear; null = no pace to divide by
  years_high: number | null;  // those plus the unpriced ones
}
export interface RwTally {
  locations: number;
  pace_ft: number;                       // lateral ft per year, average of the pace years
  pace_by_year: Record<string, number>;
  pace_excluded_ft: number;              // ft per year in benches BOX does not cover in this basin
  cutoffs: Record<RwCutoff, RwCut>;
}
// How firm the operator of a DSU is, firmest first (`none` = Unassigned).
export type RwSource = "wells" | "tag" | "overlap" | "none";
export const RW_SOURCES: { key: RwSource; label: string }[] = [
  { key: "wells", label: "A well in the DSU" },
  { key: "tag", label: "Novi tag, no well" },
  { key: "overlap", label: "A well crossing the DSU" },
  { key: "none", label: "No evidence" },
];
export const RW_WEAK_DSU = "#b45309"; // dashed DSU outline: the operator is not from a well in the DSU

// Stick color on the map. `year` = the modelled drill-out (best PV30 per ft first at a flat pace).
export type RwColor = "class" | "pv30ft" | "year";
export const RW_COLORS: { value: RwColor; label: string }[] = [
  { value: "class", label: "Class" }, { value: "pv30ft", label: "PV30 $/ft" }, { value: "year", label: "Year drilled" },
];
export const RW_OFF_RAMP = "#c4c4cc";   // a stick the color ramp does not apply to
export const RW_YEAR_STOPS = ["#440154", "#21918c", "#fde725"]; // first year, midway, last year
export const RW_MIN_PACE_FT = 250_000;  // the operator list's "has a real pace" switch, ft per year

export interface RwOperatorRow extends RwTally {
  operator: string; dsus: number;
  by_source: Record<RwSource, { n: number; ft: number }>; // every inventory stick, by its DSU's evidence
}
export interface RwBench extends RwTally { bench: string; covered: boolean }
// One block of an operator's skyline: one zone group inside one slice of the ordered footage.
export interface RwSkyBlock {
  slice: number; zone: string; slot: number; // slot = the zone group's color, shallow to deep
  x0_ft: number; ft: number; pv_ft: number;  // from the left, width, footage-weighted PV30 in $ per ft
  n: number;
}
// Zone-group colors by slot, the report's; the last one is "Other benches".
export const RW_ZONE_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647", "#a1a1aa"];

export interface RwContext {
  basin: string;
  pace_years: number[];
  drill_start: number;         // first year of the drill-out
  box_run: { run_id: number; report_version: string; data_through: string; code_sha: string };
  econ: EconProvenance | null; // null = the record run is not priced on the deck
  price_note: string | null;
  not_in_run: number;          // inventory sticks with no row in the record run
}
export interface RwList extends RwContext { operators: RwOperatorRow[]; basin_total: RwTally & { dsus: number } }
export interface RwDetail extends RwContext {
  summary: RwOperatorRow;
  benches: RwBench[];
  skyline: Record<RwCutoff, RwSkyBlock[]>;
  dsus: GeoJSON.FeatureCollection;
  sticks: GeoJSON.FeatureCollection;
  producers: GeoJSON.FeatureCollection;
  undrawn: { sticks: number; dsus: number };
}

export async function fetchRunwayOperators(basin: string): Promise<RwList> {
  const r = await fetch(`/api/runway/operators?basin=${basin}`);
  if (!r.ok) throw new Error(`runway operators failed: ${r.status}`);
  return r.json();
}

export async function fetchRunwayOperator(basin: string, operator: string): Promise<RwDetail | null> {
  const r = await fetch(`/api/runway/operator?${new URLSearchParams({ basin, operator }).toString()}`);
  if (r.status === 404) return null; // the operator has nothing in this basin
  if (!r.ok) throw new Error(`runway operator failed: ${r.status}`);
  return r.json();
}

// One DSU's cross-section: Highgrade's endpoint with no screen, the PV as its per-location value.
export function fetchRunwayGunbarrel(basin: string, padKey: string, cutoff: RwCutoff): Promise<GunbarrelPad> {
  return fetchHighgradeGunbarrel({ basin, pad_key: padKey, filters: {}, metric: cutoff, deck: RW_DECK });
}

// P5 / P50 / P95 of PV30 per ft over the operator's priced sticks in a ramp class at the cutoff:
// the map ramp and its legend. null = fewer than two distinct values.
export function rwPvScale(d: RwDetail, cut: RwCutoff): { lo: number; mid: number; hi: number } | null {
  const v = d.sticks.features
    .filter((f) => f.properties?.pv30_ft != null && ["pos", "neg"].includes(f.properties[`cls_${cut}`] as string))
    .map((f) => Number(f.properties?.pv30_ft)).sort((a, b) => a - b);
  if (v.length < 2) return null;
  const q = (p: number) => v[Math.min(v.length - 1, Math.floor(p * (v.length - 1)))];
  const lo = q(0.05), hi = q(0.95), mid = q(0.5);
  if (!(hi > lo)) return null;
  return { lo, mid: mid > lo && mid < hi ? mid : (lo + hi) / 2, hi };
}

// The drill-out's years for this operator at the cutoff: the ramp runs from the first to the last
// (an operator that runs out in 6 years would be one color on a fixed 20-year scale).
export function rwYearRange(d: RwDetail, cut: RwCutoff): { first: number; mid: number; last: number } {
  let last = d.drill_start;
  for (const f of d.sticks.features) {
    const y = f.properties?.[`yr_${cut}`];
    if (typeof y === "number" && y > last) last = y;
  }
  last = Math.max(last, d.drill_start + 2); // keep the three stops strictly ascending
  return { first: d.drill_start, mid: (d.drill_start + last) / 2, last };
}

export const fmtMMft = (ft: number): string => (ft / 1e6).toFixed(ft >= 1e7 ? 1 : 2);

// Years as a range: one number when the two ends agree, "—" when there is no pace to divide by.
export function fmtYears(c: RwCut): string {
  const f = (v: number) => (v >= 99.5 ? ">99" : v.toFixed(1));
  if (c.years_low == null || c.years_high == null) return "—";
  const lo = f(c.years_low), hi = f(c.years_high);
  return lo === hi ? lo : `${lo}–${hi}`;
}

export function rwEconLabel(e: EconProvenance | null): string {
  if (!e) return "Not priced on WTI $70 / HH $3 yet: every forecast stick reads unpriced";
  return `Steven, ${deckLabel(e.deck_id, e.wti, e.hh)}, priced ${e.built_at ? e.built_at.slice(0, 10) : "(no date)"} · display only`;
}
