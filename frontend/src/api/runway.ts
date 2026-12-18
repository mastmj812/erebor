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
export interface RwOperatorRow extends RwTally { operator: string; dsus: number }
export interface RwBench extends RwTally { bench: string; covered: boolean }
export interface RwContext {
  basin: string;
  pace_years: number[];
  box_run: { run_id: number; report_version: string; data_through: string; code_sha: string };
  econ: EconProvenance | null; // null = the record run is not priced on the deck
  price_note: string | null;
  not_in_run: number;          // inventory sticks with no row in the record run
}
export interface RwList extends RwContext { operators: RwOperatorRow[]; basin_total: RwTally & { dsus: number } }
export interface RwDetail extends RwContext {
  summary: RwOperatorRow;
  benches: RwBench[];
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
