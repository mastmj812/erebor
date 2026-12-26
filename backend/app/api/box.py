"""BOX forecasts (engineering_db plan step 8): the record run, its coverage classes,
and a per-pad workup rendered on demand from box.* (D80: the database is the record;
workup pages are renders).

Read-only like the rest of erebor. BOX = defensible analog type-curve workups (D54/D57):
deal-intake analog cohort P50 per 1,000 ft x lateral (Cui & Cross below 7,500 ft, D50)
x the stated walk-forward haircut (D62); uptime-free volumes (D63; F(k) is published,
not applied); water since sql/62 (below; D72 retired); EUR = raw 50-yr technical integral (no economic
limit). Run 7 covered Delaware WCA_1 / WCA_2 inside the WCA extent (D60/D61); record
run 8 (step 9c) adds BS2_S (extent 7, its own haircut, D94/D102) and WCXY (WCA extent,
raw box_v2 with no haircut, D93/D95/D97). Everything else is a stated not-covered
class, never a zero. Record run 19 (step 16d, 2026-10-24) changed the cohort selection on
all 13 groups (D121): same bench, then distance; lateral length is a Cui & Cross
translation (analogs 5,000-15,000 ft), never a band; at each ring give up the count
(>= 5), then admit standalone wells; measured spacing (D119). Its walk-forward haircut is
on WCA oil and BS2_S oil + gas only (WCA gas none, D122); every other group is raw. A
D121 run carries `selection` in each group's disclosure; its group label, spec and
haircut streams are read from the run (group_label), never from GROUP_LABELS.
Water (engineering_db D107-D111, sql/62; D72 retired 2026-10-19):
WOR vs cumulative oil fitted on MEASURED-water analogs (box.location_water_analog),
applied to the raw box_v2 oil months, no haircut, uptime-free; its own tier on the stream
row (validated on WCA / BS2_S covered rows, provisional elsewhere, never above the
location's coverage) and its disclosure lines in forecast_run.disclosure -> 'water'.

Per-group disclosure (D103): a multi-group run keeps the first group's (WCA) haircut /
disclosure / calendar factor at the top level of box.forecast_run's jsonb and every
group under "by_bench". Each response carries `groups` (one block per group: the pad's
covered groups, or all of them in /meta). The top-level fields stay WCA's for
back-compat; runs without by_bench (4, 6, 7) have the one WCA group.

  GET /api/box/meta?basin=            record run + provenance + haircut / disclosure
                                       + Steven's priced decks for that run + scope
  GET /api/box/pad?basin=&pad_key=    one Highgrade pad (pad_key = the DSU's pad_id): every
                                       BOX stick location's coverage + BOX numbers, named
                                       analogs, forecast vs analog actuals (oil cum per
                                       1,000 ft). The Novi EUR columns are NULL on a BOX stick

PDP-proximity layer (runs 14 and 19, D112-D116, engineering_db sql/65): a PUD with 2+
depleted parents (>= 12 mo on production, >= 30 % alongside, inside the class envelope)
carries an OIL factor of 0.75-0.94 from its configuration's cum-24 table when that
configuration has drilled precedent ("validated_with_exception": the pre-registered
walk-forward failed as written, multi-parent cells held within +-5 %); without precedent
it gets no forecast (coverage not_covered_no_precedent, search provenance kept).
Single-parent / unexposed PUDs are BOX as-is; gas and water are untouched. Stored EUR
already carries it (eur = eur_raw x eur_haircut x prox_factor), so every BOX EUR here
picks it up; box.pud_proximity (alias `bpp`) is read only to SHOW the configuration.

D150 (step 23 record runs on, sql/71) replaces the class table with a continuous oil
factor = basin level x F(distance) on EVERY forecast PUD (level Delaware 1.046 / Midland
1.067, so factors run ~0.4-1.5, often above 1): outcomes level_unexposed /
factor_single_parent / factor_multi_parent, plus the Midland 21a no-forecast gates
no_forecast_pattern / no_forecast_spacing. Both vocabularies stay valid (older runs keep
D113's words); box_locations.PROX_GROUPS folds them into the same three filter groups.

The shared fragments (box_joins / coverage_sql / econ_join, the coverage classes,
record_run) live in app.box_locations — the one location_id-keyed BOX module — so the
Map tiles, the Highgrade choropleth, the gunbarrel and this workup class every PUD the
same way. Nothing here reads the retired step-4/5 tables (D66).
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.box_locations import (  # noqa: F401 — re-exported: the tests import these from here
    COVERAGE_CLASSES,
    FORECAST_CLASSES,
    FORECAST_IN_SQL,
    PROX_GROUPS,
    PROX_OUTCOMES,
    SEARCHED_CLASSES,
    TIER_OF,
    box_joins,
    coverage_sql,
    econ_join,
    map_coverage_sql,
    record_run,
)
from app.box_locations import (
    DEFAULT_ECON_METRIC,
    ECON_METRICS,
    EUR_UNITS,
    econ_case,
    pick_econ_case,
    record_run_id,
)
from app.db import get_session

router = APIRouter(prefix="/box", tags=["box"])

_BASIN = Query(..., pattern="^(delaware|midland)$")

STREAMS = ("oil", "gas")  # the streams with a haircut / F(k) / D59 disclosure
SERIES_STREAMS = ("oil", "gas", "water")  # the streams with monthly volumes (water: sql/62)
HORIZONS = ("12", "24", "36", "48")
K_CHART = 48  # months of cum per 1,000 ft on the workup chart (engineering_db box/production_pages.K_CHART)


# Coverage groups of a multi-group run (engineering_db box/production.PRODUCTION_BENCHES):
# group -> formations it covers, where the group key is not the bench itself. Change both
# together. Every other group of the run (step 15: WCB_1, WCC, AVA_0/1/2, BS1_S, BS2_C,
# BS3_C, BS3_S, WCB_2) is keyed by its own bench name (group_of with the run's groups).
GROUP_FORMATIONS: dict[str, tuple[str, ...]] = {
    "WCA": ("WCA_1", "WCA_2"),
    "BS2_S": ("BS2_S",),
    "WCXY_WCA1": ("WCXY",),
}
# Labels of the pre-D121 runs (8-14), whose disclosure carries no `selection`.
GROUP_LABELS: dict[str, str] = {
    "WCA": "WCA_1 / WCA_2 — box_v2_wf, D62 walk-forward haircut",
    "BS2_S": "BS2_S — box_v2_wf on its own walk-forward haircut (D94, pooled per D102)",
    "WCXY_WCA1": "WCXY — raw box_v2 on WCXY + WCA_1 analogs, no haircut (D93 / D97)",
}


def group_of(formation: str | None, groups: list[str] | None = None) -> str | None:
    """Disclosure group of a formation: WCA_1 / WCA_2 -> WCA, WCXY -> WCXY_WCA1 (WCXY rides
    the WCA extent), otherwise the bench itself when it is one of the run's `groups`."""
    for g, forms in GROUP_FORMATIONS.items():
        if formation in forms:
            return g
    return formation if groups and formation in groups else None


def run_groups(run: dict[str, Any]) -> list[str]:
    """The run's coverage groups, in its own order (runs 4/6/7: WCA only)."""
    bb = (run.get("haircut") or {}).get("by_bench")
    return list(bb) if bb else ["WCA"]


def group_view(run: dict[str, Any], group: str) -> dict[str, Any]:
    """The run with `group`'s haircut / disclosure / calendar factor in place of the top level."""
    out = dict(run)
    for col in ("haircut", "disclosure", "calendar_factor"):
        bb = (run.get(col) or {}).get("by_bench")
        if bb and group in bb:
            out[col] = bb[group]
    return out


def disclosure_rows(run: dict[str, Any]) -> list[dict[str, Any]]:
    """D59 condition 3: measured hindcast bias, the haircut and the held-out bias after
    correction, per stream x horizon (error = actual / forecast - 1). `haircut` is the D62
    factor (the target); runs built with the D92 shape also carry the REALISED cumulative
    factor across covered PUDs (median, P10 high / P90 low) — what the volumes actually
    carry. None on runs before D92 (4, 6), where realised = target exactly.
    Step-9c groups (BS2_S, WCXY) also carry D100's `disclosed_bias` (= the record
    variant's tuning bias, D99-pooled where 9b judged the cell), its frozen D99 interval
    and the record variant; their held-out bias is the one-time 9b score."""
    hb = run["disclosure"].get("hindcast_bias")
    if not hb:  # a refresh run (engineering_db sql/83): no haircut and no hindcast-bias table; see refresh_block
        return []
    out = []
    for s in STREAMS:
        for k in HORIZONS:
            b, h = hb[s][k], run["haircut"][s][k]
            out.append({
                "stream": s, "horizon": f"cum-{k}",
                "measured_bias": b["box_v2_pooled_bias"], "packages": b["box_v2_pooled_packages"],
                "haircut": h["factor"],
                "holdout_bias_after": b["box_v2_wf_holdout_bias"] if "box_v2_wf_holdout_bias" in b else b.get("holdout_bias"),
                "holdout_packages": b["box_v2_wf_holdout_packages"] if "box_v2_wf_holdout_packages" in b else b.get("holdout_packages"),
                "realised_median": h.get("realised_median"),
                "realised_p10": (h.get("realised_p10_p90") or [None, None])[0],
                "realised_p90": (h.get("realised_p10_p90") or [None, None])[1],
                "record_variant": b.get("record_variant"),
                "disclosed_bias": b.get("disclosed_bias"),
                "d99_interval": b.get("d99_interval"),
            })
    return out


def haircut_method(run: dict[str, Any]) -> dict[str, Any]:
    """How the run applied its haircut: D92 (smooth rate factor fitted to the D62 targets,
    rate factor held after month 48 — `tail` = its median per stream), D62 as built
    (method None: linear cumulative factor, cum-48 factor held), or none (D97, WCXY; D121
    groups without a haircut). `stream_method` = a stream's own method when it has one
    (D122: "none (...)" on WCA gas of run 19 — that stream's months are raw)."""
    h = run["haircut"]
    if "method" not in h:
        return {"method": None, "tail": None, "eur_factor": None, "stream_method": None}
    return {"method": h["method"],
            "tail": {s: h[s].get("tail_factor_median") for s in STREAMS},
            "eur_factor": {s: h[s].get("eur_factor_median") for s in STREAMS},
            "stream_method": {s: h[s].get("method") for s in STREAMS}}


def haircut_streams(hm: dict[str, Any]) -> list[str]:
    """The streams that carry a walk-forward haircut: none on a raw group, else every stream
    whose own method is not "none (...)" (D122)."""
    if str(hm["method"] or "").startswith("none"):
        return []
    sm = hm.get("stream_method") or {}
    return [s for s in STREAMS if not str(sm.get(s) or "").startswith("none")]


def group_label(group: str, v: dict[str, Any], raw: bool, hm: dict[str, Any]) -> tuple[str, str]:
    """(label, spec) of one group. A D121 run (disclosure `selection`) states its own: the
    record variant (box_v2s_r2 / box_v2s_r2_wf), the decision and the haircut streams. Earlier
    runs keep GROUP_LABELS and the box_v2 / box_v2_wf spec."""
    sel = v["disclosure"].get("selection")
    if not sel:
        return GROUP_LABELS.get(group, f"{group} — raw box_v2, no haircut" if raw else group), ("box_v2" if raw else "box_v2_wf")
    hb = ((v["disclosure"].get("hindcast_bias") or {}).get("oil") or {}).get("12") or {}
    spec = hb.get("record_variant") or ("box_v2s_r2" if raw else "box_v2s_r2_wf")
    on = haircut_streams(hm)
    off = [s for s in STREAMS if s not in on]
    hc = (f"walk-forward haircut on {' + '.join(on)}" + (f" ({' + '.join(off)} none, D122)" if off else "")) if on else "no haircut"
    return f"{' / '.join(GROUP_FORMATIONS.get(group, (group,)))} — {spec}, {sel.get('decision', 'D121')} r2 selection, {hc}", spec


def radius_ranges(run: dict[str, Any], classes: set[str] | None = None) -> list[dict[str, Any]]:
    """D69: measured package range (80 % of packages) per analog-radius class — held-out
    packages for WCA, tuning packages for the step-9c groups (the group's `radius_basis`)."""
    out = []
    for key, v in (run["disclosure"].get("radius_ranges") or {}).items():
        rc, hz = key.split("|")
        if classes is None or rc in classes:
            out.append({"radius_class": rc, "horizon": hz, "low": v["p90_low"], "high": v["p10_high"],
                        "bias": v["bias"], "packages": v["packages"]})
    return out


def calendar_factor_points(run: dict[str, Any]) -> dict[str, dict[str, float]]:
    """F(k) at the reporting horizons (published alongside, NOT applied — D63)."""
    out: dict[str, dict[str, float]] = {}
    for s in STREAMS:
        f = run["calendar_factor"][s]["F"]
        out[s] = {str(k): float(f[k - 1]) for k in (12, 24, 36, 48) if k <= len(f)}
    return out


REFRESH_STATEMENT = ("forecast = analog cohort P50 per 1,000 ft x lateral x proximity x one calibration per bench. No walk-forward "
                     "haircut, no proximity level and no validated / provisional tier: every forecast bench is calibrated on its "
                     "recent wells. Uptime-free volumes; F(k) published, never applied.")


def is_refresh(run: dict[str, Any]) -> bool:
    """A run of the December 2026 refresh method (engineering_db box/refresh26.py, sql/83): its disclosure carries the
    calibration block in place of hindcast_bias / radius_ranges."""
    return "calibration_26" in (run.get("disclosure") or {})


def calibration_rows(run: dict[str, Any], formations: list[str] | tuple[str, ...] | None = None) -> list[dict[str, Any]]:
    """The run's bench calibration, one row per bench x stream: the factor every month carries, what it was measured on
    (wells at 12 / 24 months, the 12-month ratio with its P5-P95) and the PAIRED F(k) it must be quoted with."""
    cal = (run.get("disclosure") or {}).get("calibration_26") or {}
    pair = ((run.get("disclosure") or {}).get("calendar_factor_paired_26") or {}).get("by_bench") or {}
    out = []
    for bench, by in sorted((cal.get("factors") or {}).items()):
        if formations is not None and bench not in formations:
            continue
        for stream in STREAMS:
            f = by.get(stream)
            if not f:
                continue
            pk = (pair.get(bench) or {}).get(stream) or {}
            rng = f.get("ratio_12_p5_p95") or [None, None]
            out.append({"bench": bench, "stream": stream, "factor": f.get("factor"), "wells_12": f.get("wells_12"),
                        "wells_24": f.get("wells_24"), "ratio_12": f.get("ratio_12"), "ratio_12_low": rng[0], "ratio_12_high": rng[1],
                        "held_from_month": f.get("held_from_month"),
                        "fk12_pair": pk.get("Fk12_pair"), "fk24_pair": pk.get("Fk24_pair")})
    return out


def refresh_block(run: dict[str, Any]) -> dict[str, Any] | None:
    """The method of a refresh run, or None on every earlier run. Display only: read from forecast_run.disclosure."""
    if not is_refresh(run):
        return None
    d = run["disclosure"]
    cal, st = d.get("calibration_26") or {}, d.get("store_26") or {}
    return {"name": cal.get("name"), "statement": REFRESH_STATEMENT, "decided": cal.get("decided"),
            "rule": cal.get("rule"), "pair": cal.get("pair"), "gas_proximity_exponent": cal.get("gas_proximity_exponent"),
            "location_set_id": st.get("location_set_id"), "density": st.get("density"), "status": st.get("status"),
            "calibration": calibration_rows(run)}


def on_box_sticks(run: dict[str, Any]) -> bool:
    """The run's locations are BOX sticks (box.location ids), not Novi sticks: a refresh run, or a step-23 run stored after
    the 2026-11-24 cutover (its proximity disclosure carries `box_sticks`)."""
    d = run.get("disclosure") or {}
    return is_refresh(run) or "box_sticks" in (d.get("proximity") or {})


def stale_vintage(run: dict[str, Any], vintages: list[str]) -> bool:
    """The Map's "a newer Novi vintage is loaded" banner. It is about Novi STICK ids: a run on Novi sticks keys on its own
    vintage's ids, so a newer vintage leaves sticks without a row. A run on BOX sticks keys on BOX location ids; its
    report_version is the DSU polygon vintage the stick set was generated on, and a reloaded Novi vintage changes nothing it
    reads. Never stale for such a run."""
    return not on_box_sticks(run) and run["report_version"] not in vintages


def tier_block(disc: dict[str, Any], calibrated: bool = False) -> dict[str, Any]:
    """A group's evidence tier (D105). Validated groups (WCA, BS2_S, WCXY: no `tier` key;
    step-15 WCB_1 / WCC: tier "validated") keep the 9c shape. Provisional groups also
    carry the step-15 statement: `tier_label` (why provisional), `holdout` (the one-time
    D99 result or "none"), `lead` (the headline line's label + scope), `lines` (bias with
    its 95 % range per label x scope x stream x horizon; error = actual / forecast - 1,
    negative = forecast HIGH) and the latest-vintage sentence. A `holdout_failed` group
    shows its holdout line beside the pooled one, never the pooled figure alone."""
    holdout = disc.get("holdout")
    return {"tier": "calibrated" if calibrated else disc.get("tier") or "validated",
            "tier_label": disc.get("label"),
            "holdout": holdout,
            "holdout_failed": str(holdout or "").upper().startswith("FAIL"),
            "lead": disc.get("lead"),
            "lines": [{k: ln.get(k) for k in ("label", "scope", "stream", "horizon", "packages", "bias", "range_95")}
                      for ln in disc.get("lines") or []],
            "latest_vintage_text": disc.get("latest_vintage_text"),
            "error_convention": disc.get("error_convention", "actual / forecast - 1 (negative = forecast HIGH)")}


def group_blocks(run: dict[str, Any], groups: list[str] | set[str], classes: set[str] | None = None) -> list[dict[str, Any]]:
    """One disclosure block per coverage group (D103 by_bench), in the run's order."""
    out = []
    for g in [x for x in run_groups(run) if x in groups]:
        v = group_view(run, g)
        hm = haircut_method(v)
        raw = str(hm["method"] or "").startswith("none")
        label, spec = group_label(g, v, raw, hm)
        out.append({"group": g,
                    "label": label,
                    "formations": list(GROUP_FORMATIONS.get(g, (g,))),
                    "spec": spec,
                    "selection": v["disclosure"].get("selection"),
                    "haircut_streams": haircut_streams(hm),
                    "radius_basis": v["disclosure"].get("radius_ranges_basis",
                                                        "box_v2_wf oil package errors, held-out packages (D69)"),
                    "disclosure": disclosure_rows(v), "haircut_method": hm,
                    "radius_ranges": radius_ranges(v, classes), "calendar_factor": calendar_factor_points(v),
                    **tier_block(v["disclosure"], is_refresh(run)),
                    "calibration": calibration_rows(run, GROUP_FORMATIONS.get(g, (g,))),
                    "water": water_block(run, g)})
    return out


def proximity_block(run: dict[str, Any]) -> dict[str, Any] | None:
    """The run-level PDP-proximity disclosure (forecast_run.disclosure -> 'proximity',
    sql/65 / D112-D116), or None on a run that did not measure proximity (before 11).
    Keeps the run's own sentences: method, the "validated with exception" basis
    (verdict as written + what it was accepted as + the prospective confirmation), the
    survivorship caveat, the outcome counts and the oil EUR before / after (MMbbl).
    A D150 run (step 23) stores only decisions / table_ref / source_run / counts: its
    label is None (the D113 "validated with exception" basis is not its basis) and the
    absent sentences stay None — never borrowed from the D113 record."""
    p = (run.get("disclosure") or {}).get("proximity")
    if not p:
        return None
    v = p.get("validation") or {}
    eur = p.get("oil_eur_mmbbl") or {}
    before, after = eur.get("before"), eur.get("after")
    return {
        "method": p.get("method"),
        "decisions": p.get("decisions"),
        "table_ref": p.get("table_ref"),
        # a refresh run applies the distance factor WITHOUT the basin level, and on gas where its exponent is not 0
        "level_applied": not is_refresh(run), "gas_exponent": p.get("gas_exponent"),
        "label": "validated_with_exception" if v else None,
        "verdict_as_written": v.get("verdict_as_written"),
        "accepted_as": v.get("accepted_as"),
        "confirmation": v.get("confirmation"),
        "prereg_commit": v.get("prereg_commit"),
        "survivorship": p.get("survivorship"),
        "counts": {o: int((p.get("counts") or {}).get(o, 0)) for o in PROX_OUTCOMES},
        "source_run": (p.get("inputs") or {}).get("source_run", p.get("source_run")),
        "oil_eur_mmbbl_before": before,
        "oil_eur_mmbbl_after": after,
        "oil_eur_change": (after / before - 1.0) if before and after is not None else None,
    }


PROX_OUTCOME_TEXT: dict[str, str] = {
    "as_is_unexposed": "BOX as-is (no depleted parent)",
    "as_is_single_parent": "BOX as-is (single parent)",
    "haircut": "oil × configuration factor (D113)",
    "no_forecast_precedent": "no forecast: < 30 drilled multi-parent wells of the bench pair (D114)",
    "no_forecast_package": "no forecast: factor <= 0.80 and < 30 drilled packages (D114)",
    # D150 (step 23 record runs on, sql/71)
    "level_unexposed": "oil × level (no parent; D150)",
    "factor_single_parent": "oil × distance factor, single parent (D150)",
    "factor_multi_parent": "oil × distance factor, multi parent (D150)",
    "no_forecast_pattern": "no forecast: neighbour-pattern precedent missing (21a)",
    "no_forecast_spacing": "no forecast: within 400 ft of a same-bench producer (21a)",
}

# The same outcomes on a refresh run (engineering_db box/refresh26.py): the distance factor without the basin level.
PROX_OUTCOME_TEXT_REFRESH: dict[str, str] = {
    "level_unexposed": "no producing parent near: proximity factor 1.0",
    "factor_single_parent": "oil × distance factor, single parent (no level)",
    "factor_multi_parent": "oil × distance factor, multi parent (no level)",
}


def prox_outcome_text(outcome: str | None, run: dict[str, Any]) -> str | None:
    """The outcome in words, for the run's own method."""
    if outcome is None:
        return None
    if is_refresh(run) and outcome in PROX_OUTCOME_TEXT_REFRESH:
        return PROX_OUTCOME_TEXT_REFRESH[outcome]
    return PROX_OUTCOME_TEXT.get(outcome, outcome)


D150_FACTOR_OUTCOMES = frozenset({"level_unexposed", "factor_single_parent", "factor_multi_parent"})


def nearest_parent(parents: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The closest named parent by straight-line gap sqrt(vt^2 + hz^2)."""
    return min(parents, key=lambda q: (q["dv_ft"] ** 2 + q["dh_ft"] ** 2, q["api10"]), default=None)


def config_line(prox: dict[str, Any], parents: list[dict[str, Any]]) -> str:
    """One PUD's configuration in words, e.g. "topfill · 3 parents · flanked · nearest
    WCA_1 340 ft vt / 450 ft hz". `prox` = its box.pud_proximity row, `parents` = its
    box.pud_proximity_parent rows. "flanked" = parents of that class on both sides."""
    cls = prox.get("config_class")
    n = int(prox.get("n_parents_total") or 0)
    counts = {c: int(prox.get(f"n_{c}") or 0) for c in ("same", "topfill", "underfill")}
    d150 = prox.get("outcome") in D150_FACTOR_OUTCOMES
    if d150:
        # a D150 forecast stick (engineering_db step 23): its named parents are the D150 counting parents the factor used
        # (younger producers included) while the configuration columns are D113's, so the counts differ on most kept sticks.
        # The named parents win. A refused stick (no_forecast_*) has none named and reads the D113 configuration that refused it.
        counts = {c: sum(1 for p in parents if p.get("cls") == c) for c in counts}
        kinds = [c for c, k in counts.items() if k]
        cls, n = (kinds[0] if len(kinds) == 1 else "mixed"), len(parents)
    if cls is None or n == 0:
        return "no depleted parent"
    parts = [cls, f"{n} parent{'s' if n != 1 else ''}"]
    if cls == "mixed":
        parts[1] += " (" + " / ".join(f"{counts[c]} {c}" for c in ("same", "topfill", "underfill") if counts[c]) + ")"
    # "flanked" is a D113 configuration fact: not claimed for a D150 parent set
    flanked = [] if d150 else [c for c in ("same", "topfill", "underfill") if prox.get(f"flanked_{c}")]
    if flanked:
        parts.append("flanked" if flanked == [cls] else "flanked " + " + ".join(flanked))
    near = nearest_parent(parents)
    if near is not None:
        parts.append(f"nearest {near['parent_bench']} {near['dv_ft']:,.0f} ft vt / {near['dh_ft']:,.0f} ft hz")
    return " · ".join(parts)


def water_block(run: dict[str, Any], group: str) -> dict[str, Any] | None:
    """The group's WATER disclosure (D110): its tier, the tuning / holdout / pooled bias per horizon (error = actual /
    forecast - 1; shown together, never the pooled figure alone) and its caveat. None on a run without water."""
    w = (run.get("disclosure") or {}).get("water")
    if not w:
        return None
    g = (w.get("by_bench") or {}).get(group)
    if not g:
        return None
    return {"method": w.get("method"), "oil_basis": w.get("oil_basis"), "tier": g.get("tier"), "caveat": g.get("caveat"),
            "lines": [{"horizon": f"cum-{k}", **v} for k, v in sorted((g.get("lines") or {}).items(), key=lambda kv: int(kv[0]))]}


def water_restore_block(run: dict[str, Any]) -> dict[str, Any] | None:
    """The run's water re-store note (forecast_run.disclosure -> 'water' -> 'restore_26', written by engineering_db
    scripts/box_water_restore.py), or None on a run whose water is as first stored. Keeps the run's own sentences (why,
    the label rule, the cap rule, what it means for the accuracy lines and for stored prices) and sums its per-bench and
    per-pool counts; water EUR in bbl, before and after. Display only: nothing here is computed from the forecast rows."""
    r = ((run.get("disclosure") or {}).get("water") or {}).get("restore_26")
    if not r:
        return None
    cap = r.get("analog_water_to_oil_cap") or {}
    benches = [{"bench": b, "sticks": v.get("sticks"), "water_eur_before": v.get("water_eur_bbl_before"),
                "water_eur_after": v.get("water_eur_bbl_after")} for b, v in sorted((r.get("by_bench") or {}).items())]
    before = sum(b["water_eur_before"] or 0.0 for b in benches)
    after = sum(b["water_eur_after"] or 0.0 for b in benches)
    return {
        "date": r.get("date"), "reason": r.get("reason"), "label_rule": r.get("label_rule"),
        "sticks": r.get("sticks"), "sticks_changed": r.get("sticks_with_a_changed_analog_list"),
        "gas_tied_pool_wells": sum(int(v.get("water_tied_to_gas") or 0) for v in (r.get("gas_tied_pool_wells") or {}).values()),
        "cap": cap.get("cap"), "cap_rule": cap.get("rule"),
        "cap_pool_wells": sum(int(v.get("dropped") or 0) for v in (cap.get("pool_wells_left_out") or {}).values()),
        "water_eur_before": before if benches else None, "water_eur_after": after if benches else None,
        "water_eur_change": (after / before - 1.0) if before else None,
        "by_bench": benches,
        "accuracy_lines": r.get("accuracy_lines"), "econ": r.get("econ"),
        "build_sha": (r.get("water_build") or {}).get("code_sha"),
    }


@router.get("/meta")
def meta(basin: str = _BASIN, session: Session = Depends(get_session)) -> dict:
    run = record_run(session, basin)
    decks = session.execute(
        text(
            "SELECT deck_id, assumption_set_id, downtime_basis, count(*) AS n_priced, "
            "min(wti) AS wti, min(hh) AS hh, max(built_at) AS built_at, "
            "count(*) FILTER (WHERE unpriced_reason IS NOT NULL) AS n_unpriced, "
            "max(pushed_at) AS pushed_at, max(pushed_by) AS pushed_by "
            "FROM box_econ.box_pud_econ WHERE run_id = :r "
            "GROUP BY deck_id, assumption_set_id, downtime_basis ORDER BY deck_id, assumption_set_id"
        ),
        {"r": run["run_id"]},
    ).mappings().all()
    vintages = session.execute(
        text("SELECT DISTINCT report_version FROM curated.intel_locations WHERE basin = :b ORDER BY 1"),
        {"b": basin},
    ).scalars().all()
    scope = session.execute(
        text("SELECT bench, in_scope, member_benches, reason FROM box.bench_scope WHERE basin = :b ORDER BY bench"),
        {"b": basin},
    ).mappings().all()
    # The basin's PUDs per coverage class in the record run (Map legend + the Midland
    # "not forecast yet" banner). PUDs with no row (bench not in BOX, realized) are not here.
    basin_coverage = dict(session.execute(
        text("SELECT coverage, count(*) FROM box.pud_forecast WHERE run_id = :r AND basin = :b GROUP BY 1"),
        {"r": run["run_id"], "b": basin},
    ).all())
    case = pick_econ_case([dict(d) for d in decks], None)
    return {
        "basin": basin,
        "run": {k: run[k] for k in ("run_id", "report_version", "data_through", "code_sha", "engine_sha",
                                    "dealintake_config", "created_at", "counts", "notes")},
        "disclosure": disclosure_rows(run),
        "haircut_method": haircut_method(run),
        "radius_ranges": radius_ranges(run),
        "calendar_factor": calendar_factor_points(run),
        "groups": group_blocks(run, run_groups(run)),
        "refresh": refresh_block(run),
        "proximity": proximity_block(run),
        "water_restore": water_restore_block(run),
        "decks": [{**d, "built_at": d["built_at"].isoformat() if d["built_at"] else None,
                   "pushed_at": d["pushed_at"].isoformat() if d["pushed_at"] else None} for d in decks],
        # overhaul decision 2: econ only for the record run; until Steven prices it, say so
        "econ_status": "priced" if decks else "not_yet_priced",
        "default_deck": case["deck_id"] if case else None,
        "basin_coverage": {k: int(v) for k, v in basin_coverage.items()},
        "forecast_count": int(sum(v for k, v in basin_coverage.items() if k in FORECAST_CLASSES)),
        "intel_report_versions": list(vintages),
        # the record run keys on its own vintage's stick ids; a newer Novi vintage in the
        # warehouse means sticks read not_screened until the quarterly BOX refresh
        "stale": stale_vintage(run, list(vintages)),
        "scope": [dict(s) for s in scope],
    }


LEGEND_QUANTILES = (0.05, 0.25, 0.5, 0.75, 0.95)


@router.get("/legend")
def legend(
    basin: str = _BASIN,
    metric: str = Query(..., pattern="^(oil_eur_ft|gas_eur_ft|water_eur_ft|econ)$"),
    econ: str | None = Query(None, pattern="^(" + "|".join(ECON_METRICS) + ")$"),
    deck: str | None = Query(None, max_length=64),
    bench: list[str] = Query([]),
    exclude: list[str] = Query([]),
    tier: list[str] = Query(["validated", "provisional"]),
    session: Session = Depends(get_session),
) -> dict:
    """Color-ramp breaks for a Map metric over the basin's forecast-carrying locations of
    the record run (covered + covered_provisional): P5 / P25 / P50 / P75 / P95, with the
    count per tier. Scoped like the map: `bench` = the include filter (empty = every
    bench), `exclude` = benches dropped, `tier` = the tiers shown — so the ramp spans what
    is on screen, not the whole basin. EUR per FOOT = eur_per_kft / 1000. Econ = Steven's
    case for the record run only (display, D13); `priced: false` when it is not priced."""
    run_id = record_run_id(session, basin)
    if run_id is None:
        raise HTTPException(503, "no BOX forecast run is marked as the record")
    coverages = legend_coverages(tier)
    params: dict[str, Any] = {"r": run_id, "b": basin, "cov": coverages, "inc": bench, "exc": exclude}
    out: dict[str, Any] = {"basin": basin, "metric": metric, "run_id": run_id,
                           "scope": {"benches": bench, "exclude": exclude, "tiers": [TIER_OF[c] for c in coverages]}}
    if metric == "econ":
        m = ECON_METRICS[econ or DEFAULT_ECON_METRIC]
        case = econ_case(session, run_id, deck)
        out.update({"econ": econ or DEFAULT_ECON_METRIC, "unit": m["unit"], "better": m["better"],
                    "label": m["label"], "priced": case is not None, "case": case and {
                        "deck_id": case["deck_id"], "assumption_set_id": case["assumption_set_id"],
                        "built_at": case["built_at"].isoformat() if case.get("built_at") else None}})
        if case is None:
            return {**out, "n": 0, "breaks": None, "tier_counts": None}
        value = f"be.{m['col']}"
        join = ("JOIN box_econ.box_pud_econ be ON be.run_id = bp.run_id AND be.location_id = bp.location_id "
                "AND be.deck_id = :d AND be.assumption_set_id = :a")
        params.update({"d": case["deck_id"], "a": case["assumption_set_id"]})
    else:
        stream = metric.split("_", 1)[0]
        out.update({"stream": stream, "unit": EUR_UNITS[stream], "better": "high"})
        value = "s.eur_per_kft / 1000.0"
        join = "JOIN box.pud_forecast_stream s ON s.run_id = bp.run_id AND s.location_id = bp.location_id AND s.stream = :s"
        params["s"] = stream
    if not coverages:
        return {**out, "n": 0, "breaks": None, "tier_counts": {"validated": 0, "provisional": 0}}
    row = session.execute(legend_sql(value, join, bool(bench), bool(exclude)), params).one()
    n = int(row[0])
    out.update({"n": n,
                "tier_counts": {"validated": int(row[1]), "provisional": int(row[2])},
                "breaks": None if n == 0 else dict(zip(("p5", "p25", "p50", "p75", "p95"),
                                                       (float(v) for v in row[3:]), strict=True))})
    return out


def legend_coverages(tiers: list[str]) -> list[str]:
    """The forecast coverage classes of the tiers shown (unknown tier names ignored)."""
    want = set(tiers)
    return [c for c in FORECAST_CLASSES if TIER_OF[c] in want]


def legend_sql(value: str, join: str, has_inc: bool, has_exc: bool):  # noqa: ANN201 — a TextClause
    """The ramp quantiles over the record run's forecast locations of the basin, limited to the
    coverage classes shown (:cov) and the bench include (:inc) / exclude (:exc) lists. `value`
    and `join` are built from whitelisted pieces only; every value is bound."""
    qcols = ", ".join(f"percentile_cont({q}) WITHIN GROUP (ORDER BY v)" for q in LEGEND_QUANTILES)
    where = ["bp.run_id = :r", "bp.basin = :b", "bp.coverage IN :cov"]
    binds = [bindparam("cov", expanding=True)]
    if has_inc:
        where.append("bp.formation_blueox IN :inc")
        binds.append(bindparam("inc", expanding=True))
    if has_exc:
        where.append("bp.formation_blueox NOT IN :exc")
        binds.append(bindparam("exc", expanding=True))
    return text(f"""
        SELECT count(v), count(v) FILTER (WHERE coverage = 'covered'),
               count(v) FILTER (WHERE coverage = 'covered_provisional'), {qcols}
        FROM (SELECT bp.coverage, {value} AS v FROM box.pud_forecast bp {join}
              WHERE {" AND ".join(where)}) t
    """).bindparams(*binds)


# ---------------------------------------------------------------------------
# one well (Map-tab production overlay)
# ---------------------------------------------------------------------------
DAYS_PER_MONTH = 365.25 / 12


def monthly_series(months: list[int], volumes: list[float]) -> dict[str, list[float]]:
    """Exact monthly volumes (D39) -> a rate series at mid-month (volume / days, uptime-free
    so NOT a calendar rate) and a cumulative series at month end. Months absent from the
    rows count as zero."""
    n = max(months, default=0)
    vol = np.zeros(n)
    for m, v in zip(months, volumes, strict=True):
        vol[m - 1] = v
    k = np.arange(1, n + 1)
    return {
        "rate_day": [float(d) for d in (k - 0.5) * DAYS_PER_MONTH],
        "rate": [float(v) for v in vol / DAYS_PER_MONTH],
        "cum_day": [float(d) for d in k * DAYS_PER_MONTH],
        "cum": [float(v) for v in np.cumsum(vol)],
    }


def well_forecast(session: Session, basin: str, unique_id: str) -> dict[str, Any] | None:
    """The record run's BOX forecast for one stick location, by its name
    (curated.erebor_locations.unique_id: a BOX stick's name, e.g. 10701-WCC-03). None when
    the name is no stick location (PDP); otherwise its coverage class, and for a forecast
    location the oil + gas + water monthly series (water since sql/62, with its own tier)."""
    run = record_run(session, basin)
    row = session.execute(
        text(f"""
            SELECT el.stick_id, {map_coverage_sql('el')} AS coverage, bp.location_id, bp.lateral_ft, bp.flags,
                   COALESCE(el.formation_blueox, '(unmapped)') AS formation_blueox,
                   bso.eur AS oil_eur, bso.eur_per_kft AS oil_eur_per_kft,
                   bsg.eur AS gas_eur, bsg.eur_per_kft AS gas_eur_per_kft,
                   bsw.eur AS water_eur, bsw.eur_per_kft AS water_eur_per_kft, bsw.tier AS water_tier,
                   bsw.params->>'source' AS water_source
            FROM curated.erebor_locations el
            {box_joins('el', bench='el.formation_blueox')}
            WHERE el.basin = :basin AND el.unique_id = :name AND el.category <> 'PDP'
            ORDER BY el.stick_id LIMIT 1
        """),
        {"basin": basin, "name": unique_id, "box_run": run["run_id"]},
    ).mappings().first()
    if row is None:
        return None
    out: dict[str, Any] = {
        "run_id": run["run_id"], "data_through": run["data_through"],
        "coverage": row["coverage"], "tier": TIER_OF.get(row["coverage"]), "stick_id": row["stick_id"],
        "lateral_ft": row["lateral_ft"], "formation_blueox": row["formation_blueox"],
        # the run's own sentences: the tier (D105 PROVISIONAL ...), edge caveats, at-bound fits
        "flags": row["flags"] or [],
        "eur": {"oil": row["oil_eur"], "gas": row["gas_eur"], "water": row["water_eur"]},
        "eur_per_kft": {"oil": row["oil_eur_per_kft"], "gas": row["gas_eur_per_kft"], "water": row["water_eur_per_kft"]},
        "water_tier": row["water_tier"], "water_source": row["water_source"],
        "streams": {},
    }
    if row["coverage"] not in FORECAST_CLASSES:
        return out
    mrows = session.execute(
        text("""
            SELECT stream, month_no, volume FROM box.pud_forecast_month
            WHERE run_id = :r AND location_id = :loc ORDER BY stream, month_no
        """),
        {"r": run["run_id"], "loc": row["location_id"]},
    ).mappings().all()
    for s in SERIES_STREAMS:
        rs = [m for m in mrows if m["stream"] == s]
        if rs:
            out["streams"][s] = monthly_series([m["month_no"] for m in rs], [m["volume"] for m in rs])
    return out


# ---------------------------------------------------------------------------
# per-pad workup
# ---------------------------------------------------------------------------
def months_between(first: dt.date, d: dt.date) -> int:
    """1-based month on production of calendar month `d` for a well first producing in
    `first` (calendar months, so idle months count — calendar actuals, D63)."""
    return (d.year - first.year) * 12 + (d.month - first.month) + 1


def actual_cum_per_kft(rows: list[dict[str, Any]], first: dt.date, lateral_ft: float,
                       data_through: dt.date, k: int = K_CHART) -> np.ndarray:
    """One analog's calendar cumulative oil per 1,000 ft for months 1..k. A month with no
    report before data_through counts as zero production; months after data_through
    are NaN (not yet observed)."""
    vol = np.zeros(k)
    for r in rows:
        m = months_between(first, r["prod_date"])
        if 1 <= m <= k:
            vol[m - 1] += float(r["oil"] or 0.0)
    cum = np.cumsum(vol) / (lateral_ft / 1000.0)
    seen = min(k, max(0, months_between(first, data_through)))
    cum[seen:] = np.nan
    return cum


def band(curves: list[np.ndarray], min_n: int = 3) -> dict[str, list[float | None]] | None:
    """P10 (HIGH) / P50 / P90 (LOW) of the analog curves per month (SPE convention: P10 =
    the 90th percentile value); months with fewer than min_n analogs reporting are None."""
    if len(curves) < min_n:
        return None
    A = np.vstack(curves)
    n = np.isfinite(A).sum(axis=0)
    with np.errstate(all="ignore"):
        hi, mid, lo = (np.nanpercentile(A, q, axis=0) for q in (90, 50, 10))

    def clean(x: np.ndarray) -> list[float | None]:
        return [float(v) if c >= min_n and np.isfinite(v) else None for v, c in zip(x, n, strict=True)]

    return {"p10": clean(hi), "p50": clean(mid), "p90": clean(lo), "n": [int(c) for c in n]}


@router.get("/pad")
def pad(basin: str = _BASIN, pad_key: str = Query(...), session: Session = Depends(get_session)) -> dict:
    run = record_run(session, basin)
    p = {"basin": basin, "pad_key": pad_key, "box_run": run["run_id"]}
    locs = session.execute(
        text(f"""
            SELECT el.stick_id, el.unique_id, COALESCE(el.formation_blueox, '(unmapped)') AS formation_blueox,
                   el.ll_ft, el.oil_eur AS novi_oil_eur, el.gas_eur AS novi_gas_eur, el.recon_status,
                   {map_coverage_sql('el')} AS coverage,
                   bp.location_id, bp.lateral_ft, bp.completed_lateral_ft, bp.planned_spacing_ft,
                   bp.spacing_source, bp.search_mode, bp.radius_mi, bp.radius_class, bp.n_analogs, bp.flags,
                   bso.eur AS oil_eur, bso.eur_raw AS oil_eur_raw, bso.eur_haircut AS oil_haircut,
                   (to_jsonb(bso) ->> 'calibration')::float8 AS oil_calibration,
                   bso.eur_per_kft AS oil_eur_per_kft, bso.cum12 AS oil_cum12, bso.cum24 AS oil_cum24,
                   bso.params AS oil_params, bso.prox_factor AS oil_prox_factor,
                   bsg.eur AS gas_eur, bsg.eur_per_kft AS gas_eur_per_kft, bsg.params AS gas_params,
                   bsw.eur AS water_eur, bsw.eur_per_kft AS water_eur_per_kft, bsw.cum12 AS water_cum12,
                   bsw.tier AS water_tier, bsw.params AS water_params,
                   bpp.outcome AS prox_outcome, bpp.config_class AS prox_config_class, bpp.factor AS prox_factor,
                   bpp.label AS prox_label, bpp.haircut_key AS prox_haircut_key, bpp.pair_key AS prox_pair_key,
                   bpp.prec_multi AS prox_prec_multi, bpp.prec_package AS prox_prec_package,
                   bpp.n_same AS prox_n_same, bpp.n_topfill AS prox_n_topfill, bpp.n_underfill AS prox_n_underfill,
                   bpp.n_parents_total AS prox_n_parents, bpp.flanked_same AS prox_flanked_same,
                   bpp.flanked_topfill AS prox_flanked_topfill, bpp.flanked_underfill AS prox_flanked_underfill,
                   bpp.n_permit_parents AS prox_n_permit_parents, bpp.n_recent_producers AS prox_n_recent_producers
            FROM curated.erebor_locations el
            {box_joins('el', bench='el.formation_blueox')}
            WHERE el.basin = :basin AND el.category <> 'PDP' AND el.pad_id::text = :pad_key
            ORDER BY formation_blueox, el.stick_id
        """),
        p,
    ).mappings().all()
    groups = run_groups(run)
    locations = []
    for r in locs:
        d = dict(r)
        for s in STREAMS:
            prm = d.pop(f"{s}_params")
            d[f"{s}_di_nominal"] = prm.get("Di_nominal") if prm else None
            d[f"{s}_di_eff_1yr"] = prm.get("Di_eff_1yr") if prm else None
            d[f"{s}_b"] = prm.get("b") if prm else None
        d.update(water_fields(d.pop("water_params"), d.get("water_cum12"), d.get("oil_cum12")))
        d["tier"] = TIER_OF.get(d["coverage"])
        d["group"] = group_of(d["formation_blueox"], groups) if d["coverage"] in SEARCHED_CLASSES else None
        d["novi_oil_eur_per_kft"] = (d["novi_oil_eur"] * 1000.0 / d["ll_ft"]
                                     if d["novi_oil_eur"] is not None and d["ll_ft"] else None)
        locations.append(d)

    # both tiers carry a forecast; tier_counts keeps them apart (D105)
    covered = [d for d in locations if d["coverage"] in FORECAST_CLASSES and d["oil_eur"] is not None]
    out: dict[str, Any] = {
        "basin": basin, "pad_key": pad_key,
        "run": {k: run[k] for k in ("run_id", "report_version", "data_through", "code_sha", "engine_sha",
                                    "dealintake_config", "created_at")},
        "locations": locations, "analogs": [], "water_analogs": [], "chart": None, "water_chart": None,
        "tier_counts": {t: sum(1 for d in covered if d["tier"] == t) for t in ("validated", "provisional")},
        "disclosure": disclosure_rows(run),
        "haircut_method": haircut_method(run),
        "radius_ranges": radius_ranges(run, {d["radius_class"] for d in covered if d["radius_class"]}),
        "calendar_factor": calendar_factor_points(run),
        "groups": group_blocks(run, {d["group"] for d in covered if d["group"]},
                               {d["radius_class"] for d in covered if d["radius_class"]}),
        "proximity": proximity_block(run),
        "refresh": refresh_block(run),
        "parents": [],
    }

    # PDP proximity (sql/65): the named parents behind every measured PUD on the pad —
    # forecast and no-precedent alike — and each PUD's configuration in words
    measured = [d for d in locations if d["prox_outcome"] is not None]
    if measured:
        prows = session.execute(
            text("""
                SELECT pp.location_id, pp.api10, pp.cls, pp.parent_bench, pp.dv_ft, pp.dh_ft, pp.dxy_ft,
                       pp.overlap, pp.age_days, pp.permit, w.well_name, w.current_operator AS operator
                FROM box.pud_proximity_parent pp
                LEFT JOIN curated.wells w ON w.api10 = pp.api10
                WHERE pp.run_id = :r AND pp.location_id IN :ids
                ORDER BY pp.location_id, pp.dh_ft
            """).bindparams(bindparam("ids", expanding=True)),
            {"r": run["run_id"], "ids": [d["location_id"] for d in measured]},
        ).mappings().all()
        by_parent: dict[int, list[dict[str, Any]]] = {}
        for pr in prows:
            by_parent.setdefault(pr["location_id"], []).append(dict(pr))
        stick_of = {d["location_id"]: d["stick_id"] for d in measured}
        for d in measured:
            mine = by_parent.get(d["location_id"], [])
            prox = {k.removeprefix("prox_"): d[k] for k in d if k.startswith("prox_")}
            prox["n_parents_total"] = prox.pop("n_parents")
            d["prox_config_line"] = config_line(prox, mine)
            d["prox_outcome_text"] = prox_outcome_text(d["prox_outcome"], run)
        out["parents"] = [{**pr, "stick_id": stick_of[pr["location_id"]]} for pr in prows]
    for d in locations:
        d.setdefault("prox_config_line", None)
        d.setdefault("prox_outcome_text", None)

    if not covered:
        return out

    ids = [d["location_id"] for d in covered]
    an = session.execute(
        text("""
            SELECT la.api10, min(la.dist_ft) AS nearest_ft, count(*) AS used_by,
                   max(la.lateral_ft) AS lateral_ft, min(la.first_production) AS first_production,
                   bool_or(la.transfer) AS transfer, max(w.well_name) AS well_name,
                   max(w.current_operator) AS operator
            FROM box.location_analog la
            LEFT JOIN curated.wells w ON w.api10 = la.api10
            WHERE la.run_id = :r AND la.location_id IN :ids
            GROUP BY la.api10 ORDER BY nearest_ft
        """).bindparams(bindparam("ids", expanding=True)),
        {"r": run["run_id"], "ids": ids},
    ).mappings().all()
    out["analogs"] = [{**a, "first_production": a["first_production"].isoformat() if a["first_production"] else None}
                      for a in an]

    # forecast: each covered location's cumulative oil per 1,000 ft (P50 x haircut,
    # uptime-free) from the exact monthly rows (D39)
    mrows = session.execute(
        text("""
            SELECT location_id, month_no, volume FROM box.pud_forecast_month
            WHERE run_id = :r AND stream = 'oil' AND location_id IN :ids AND month_no <= :k
            ORDER BY location_id, month_no
        """).bindparams(bindparam("ids", expanding=True)),
        {"r": run["run_id"], "ids": ids, "k": K_CHART},
    ).mappings().all()
    lat = {d["location_id"]: d["lateral_ft"] for d in covered}
    vols: dict[int, np.ndarray] = {i: np.zeros(K_CHART) for i in ids}
    for m in mrows:
        vols[m["location_id"]][m["month_no"] - 1] = m["volume"]
    by_loc = {d["location_id"]: d for d in covered}
    forecast = [{"location_id": i, "stick_id": by_loc[i]["stick_id"], "tier": by_loc[i]["tier"],
                 "cum_per_kft": [float(v) for v in np.cumsum(vols[i]) / (lat[i] / 1000.0)]} for i in ids]

    # analog actuals: calendar cumulative oil per 1,000 ft (carries downtime; the
    # forecast does not — D63), anchored on each analog's first production month
    usable = [a for a in an if a["first_production"] and a["lateral_ft"]]
    data_through = dt.date.fromisoformat(run["data_through"])
    curves: list[np.ndarray] = []
    if usable:
        prod = session.execute(
            text("""
                SELECT api10, prod_date, oil_per_month_bbl AS oil FROM curated.production
                WHERE api10 IN :api AND prod_date <= :thru
            """).bindparams(bindparam("api", expanding=True)),
            {"api": [a["api10"] for a in usable], "thru": data_through},
        ).mappings().all()
        by: dict[str, list[dict[str, Any]]] = {}
        for r in prod:
            by.setdefault(r["api10"], []).append(dict(r))
        for a in usable:
            if a["api10"] in by:
                curves.append(actual_cum_per_kft(by[a["api10"]], a["first_production"], a["lateral_ft"], data_through))
    out["chart"] = {"months": K_CHART, "unit": "bbl oil per 1,000 ft (cumulative)",
                    "forecast": forecast, "analog_band": band(curves), "n_analog_curves": len(curves)}
    water_workup(session, run, covered, out, data_through)
    return out


def water_fields(params: dict[str, Any] | None, water_cum12: float | None, oil_cum12: float | None) -> dict[str, Any]:
    """A location's water provenance from its stream row's params (sql/62): measured | calculated_fallback, the radius its
    measured-water search reached, analog count, thin flag, NM share; plus the cum-12 WOR (water / oil on the delivered rows)."""
    p = params or {}
    return {"water_source": p.get("source"), "water_radius_mi": p.get("radius_mi"), "water_n_analogs": p.get("n_analogs"),
            "water_thin": p.get("thin"), "water_nm_share": p.get("nm_share"),
            "water_wor_cum12": water_cum12 / oil_cum12 if water_cum12 is not None and oil_cum12 else None}


def water_workup(session: Session, run: dict[str, Any], covered: list[dict[str, Any]], out: dict[str, Any],
                 data_through: dt.date) -> None:
    """Water provenance for the pad (sql/62): the named MEASURED-water analogs (a wider, different set than the oil / gas
    cohort) and each location's water forecast (cumulative per 1,000 ft) against those analogs' actual calendar water.
    A run without water leaves both empty."""
    wl = [d for d in covered if d.get("water_eur") is not None]
    if not wl:
        return
    ids = [d["location_id"] for d in wl]
    wa = session.execute(
        text("""
            SELECT a.api10, min(a.dist_ft) AS nearest_ft, count(*) AS used_by, max(a.state_code) AS state_code,
                   max(a.water_label) AS water_label, min(a.first_production) AS first_production,
                   max(w.well_name) AS well_name, max(w.current_operator) AS operator,
                   max(we.lateral_length_ft) AS lateral_ft
            FROM box.location_water_analog a
            LEFT JOIN curated.wells w ON w.api10 = a.api10
            LEFT JOIN curated.wells_enriched we ON we.api10 = a.api10
            WHERE a.run_id = :r AND a.location_id IN :ids
            GROUP BY a.api10 ORDER BY nearest_ft
        """).bindparams(bindparam("ids", expanding=True)),
        {"r": run["run_id"], "ids": ids},
    ).mappings().all()
    out["water_analogs"] = [{**a, "first_production": a["first_production"].isoformat() if a["first_production"] else None}
                            for a in wa]
    mrows = session.execute(
        text("""
            SELECT location_id, month_no, volume FROM box.pud_forecast_month
            WHERE run_id = :r AND stream = 'water' AND location_id IN :ids AND month_no <= :k
            ORDER BY location_id, month_no
        """).bindparams(bindparam("ids", expanding=True)),
        {"r": run["run_id"], "ids": ids, "k": K_CHART},
    ).mappings().all()
    vols: dict[int, np.ndarray] = {i: np.zeros(K_CHART) for i in ids}
    for m in mrows:
        vols[m["location_id"]][m["month_no"] - 1] = m["volume"]
    by_loc = {d["location_id"]: d for d in wl}
    forecast = [{"location_id": i, "stick_id": by_loc[i]["stick_id"], "tier": by_loc[i]["water_tier"],
                 "cum_per_kft": [float(v) for v in np.cumsum(vols[i]) / (by_loc[i]["lateral_ft"] / 1000.0)]} for i in ids]
    # actual water only from MEASURED analogs (a calculated-fallback cohort's vendor water is not drawn as evidence)
    usable = [a for a in wa if a["first_production"] and a["lateral_ft"] and a["water_label"] == "measured"]
    curves: list[np.ndarray] = []
    if usable:
        prod = session.execute(
            text("""
                SELECT api10, prod_date, water_per_month_bbl AS oil FROM curated.production
                WHERE api10 IN :api AND prod_date <= :thru
            """).bindparams(bindparam("api", expanding=True)),
            {"api": [a["api10"] for a in usable], "thru": data_through},
        ).mappings().all()
        by: dict[str, list[dict[str, Any]]] = {}
        for r in prod:
            by.setdefault(r["api10"], []).append(dict(r))
        for a in usable:
            if a["api10"] in by:
                curves.append(actual_cum_per_kft(by[a["api10"]], a["first_production"], float(a["lateral_ft"]), data_through))
    out["water_chart"] = {"months": K_CHART, "unit": "bbl water per 1,000 ft (cumulative)",
                          "forecast": forecast, "analog_band": band(curves), "n_analog_curves": len(curves)}
