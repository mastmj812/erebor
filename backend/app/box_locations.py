"""BOX per-location projection — the ONE place erebor reads BOX attributes of a location.

Overhaul plan (docs/overhaul_plan.md): every BOX attribute is read by `location_id`
through this module (box.pud_forecast joins to its stream / proximity / econ rows on
(run_id, location_id)). A location is a BOX stick (the record BOX stick set, since the
BOX sticks cutover; before it, a Novi stick): curated.erebor_locations.stick_id = its BOX
location id, and the entry point stays `box.pud_forecast.stick_id` (UNIQUE per run). The
leg / DSU fragments at the bottom of this module read the stick set itself.

Shared by the Map tiles (api/tiles.py), Highgrade (api/highgrade.py) and the BOX
workup (api/box.py) so all three class every PUD the same way:

  * the record run of the request's basin (`box.forecast_run.is_record`, at most one PER
    BASIN — sql/70, D130). A basin with no record of its own yet (Midland until BOX step 23)
    reads the Delaware record: none of its sticks carries a forecast there, which is what
    erebor showed before D130 (stated not-covered classes, the "not forecast yet" banner);
  * coverage classes: box.pud_forecast's own values + derived ones for a stick
    with no row in the record run. NOT covered is a stated class, never a zero (D2/D67);
  * the econ case: Steven's box_econ.box_pud_econ for the RECORD run only — display-only
    with provenance (D13); erebor computes no economics and never shows another run's
    dollars on the record run's volumes (overhaul decision 2).
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

# Every screened PUD lands in exactly one class. The first nine are box.pud_forecast's
# own coverage values (sql/60 + sql/63 + sql/65 + sql/71, D67 / D105 / D114 / D145); the
# last three are derived for a PUD with no row in the record run:
#   covered              VALIDATED tier: the bench passed its out-of-time test
#   covered_provisional  PROVISIONAL tier (D105): forecast-carrying exactly like covered,
#                        but the bench was never out-of-time tested (AVA_0/1/2, BS2_C) or
#                        failed its one-time holdout (BS3_S, BS3_C, WCB_2, BS1_S). Counted
#                        apart from covered everywhere, never silently summed into it
#   not_covered_no_precedent  (D114, sql/65) a searched, in-extent PUD whose PDP-proximity
#                        configuration has no drilled precedent: no forecast, search
#                        provenance kept (like not_covered_no_analogs). Under D150 (step 23)
#                        the Midland 21a gates (pattern / spacing) land here too
#   not_covered_conflict  (D145, sql/71) our reconciliation calls the stick a CONFLICT: not a
#                        drillable location — no search, no forecast (a stated class, never
#                        a zero). Only on runs stored with D145 (step 23 on). On BOX sticks
#                        the nightly's `conflict` and `crowded` statuses both land here
#   bench_not_in_box  its bench is in no box.bench_scope pool (not part of BOX v1)
#   not_screened      on a BOX bench, not reconciled away, yet no row in the record run:
#                     Novi-RES sticks inside a BOX pool (D117 step 3 parked), and any
#                     stick that drifted out of the run's Novi vintage
#   realized          our reconciliation matched it to production (Map + pad workup;
#                     Highgrade never screens it)
NOT_SCREENED = "not_screened"
COVERAGE_CLASSES: tuple[str, ...] = (
    "covered",
    "covered_provisional",
    "not_covered_no_analogs",
    "not_covered_no_precedent",
    "not_covered_outside_extent",
    "not_covered_wcxy",
    "not_covered_unvalidated",
    "not_covered_emerging",
    "not_covered_conflict",
    NOT_SCREENED,
    "bench_not_in_box",
    "realized",
)
# Classification is ours (Michael, 2026-10-21: no Novi tag — PUD / RES, depletion tiers — is
# used anywhere; since the BOX sticks cutover the sticks are ours too). So a stick with no
# row in the record run is classed by OUR facts only: realized (our reconciliation), on a
# BOX bench but never screened by the record run, or on a bench BOX does not cover. The Map
# and the workup use the same classes (MAP_COVERAGE_CLASSES is kept as the tiles' name).
MAP_COVERAGE_CLASSES: tuple[str, ...] = COVERAGE_CLASSES

# The coverage classes that carry a BOX forecast (volumes, EUR, analogs, charts).
FORECAST_CLASSES: tuple[str, ...] = ("covered", "covered_provisional")
TIER_OF: dict[str, str] = {"covered": "validated", "covered_provisional": "provisional"}
FORECAST_IN_SQL = "('covered', 'covered_provisional')"
# Searched PUDs without a forecast: they keep the analog search provenance and their
# bench's disclosure group (the "screen identity" of a PUD BOX looked at and declined).
SEARCHED_CLASSES: tuple[str, ...] = (*FORECAST_CLASSES, "not_covered_no_analogs", "not_covered_no_precedent")

# PDP-proximity outcomes (box.pud_proximity.outcome, sql/65 + sql/71) grouped into the
# three filter values. The group NAMES are the API / UI contract; the words under them are
# two vocabularies, both valid (runs keep the words they were stored with):
#   D113 (runs 11-25): as_is_* carry oil x 1; haircut = the table factor (<= 1)
#   D150 (step 23 on): every forecast stick carries oil x level x F (Delaware level 1.046,
#     Midland 1.067), so level_unexposed / factor_single_parent often sit ABOVE 1 and
#     factor_multi_parent can too (range ~0.4-1.5)
#   no_forecast_*: D114 precedent / package; Midland 21a pattern / spacing (D150 runs)
# "as_is" = no / single parent, "haircut" = multi-parent — named for D113, kept for the
# contract. A PUD with no box.pud_proximity row (outside the extent, emerging, ... — never
# measured) matches none of them.
PROX_GROUPS: dict[str, tuple[str, ...]] = {
    "as_is": ("as_is_unexposed", "as_is_single_parent", "level_unexposed", "factor_single_parent"),
    "haircut": ("haircut", "factor_multi_parent"),
    "no_precedent": ("no_forecast_precedent", "no_forecast_package", "no_forecast_pattern", "no_forecast_spacing"),
}
PROX_OUTCOMES: tuple[str, ...] = tuple(o for g in PROX_GROUPS.values() for o in g)

# Map color / range metrics. EUR per FOOT = stored eur_per_kft / 1000 (bbl/ft oil + water,
# mcf/ft gas), the raw 50-yr technical integral incl. the D62/D102 haircut and the
# proximity factor (D113 table or D150 continuous; stored EUR already carries both;
# nothing here re-applies them).
EUR_STREAMS: tuple[str, ...] = ("oil", "gas", "water")
EUR_UNITS: dict[str, str] = {"oil": "bbl/ft", "gas": "mcf/ft", "water": "bbl/ft"}

# The proximity oil factor is shipped whenever it is not exactly 1: D113 factors sit <= 1,
# D150's carry the basin level and run above 1 too. 1 (D113 as-is, gas / water) and NULL
# (no forecast) ship nothing (MVT drops NULL properties).
PROX_FACTOR_SHOWN = "CASE WHEN bso.prox_factor <> 1 THEN {v} END AS prox_factor"

# Steven's econ columns erebor may DISPLAY (whitelist -> box_econ.box_pud_econ column,
# unit, and which end is "better" for the color ramp). Display only (D13).
ECON_METRICS: dict[str, dict[str, str]] = {
    "pv0": {"col": "pv0_mm", "unit": "$MM", "better": "high", "label": "PV0"},
    "pv10": {"col": "pv10_mm", "unit": "$MM", "better": "high", "label": "PV10"},
    "pv15": {"col": "pv15_mm", "unit": "$MM", "better": "high", "label": "PV15"},
    "pv20": {"col": "pv20_mm", "unit": "$MM", "better": "high", "label": "PV20"},
    "pv25": {"col": "pv25_mm", "unit": "$MM", "better": "high", "label": "PV25"},
    "pv30": {"col": "pv30_mm", "unit": "$MM", "better": "high", "label": "PV30"},
    "irr": {"col": "irr_pct", "unit": "%", "better": "high", "label": "IRR"},
    "be_wti": {"col": "breakeven_wti_pv20", "unit": "$/bbl WTI", "better": "low", "label": "Breakeven WTI @ PV20"},
    "capex": {"col": "capex_mm", "unit": "$MM", "better": "low", "label": "Capex"},
}
# Default econ case (overhaul decision 3): WTI $70 / HH $3, PV10.
DEFAULT_DECK = "wti70_hh3"
DEFAULT_ECON_METRIC = "pv10"


def box_joins(a: str, bench: str = "fb.formation_blueox") -> str:
    """BOX record-run joins onto a location alias `a` (needs param :box_run).
    box.pud_forecast is UNIQUE on (run_id, stick_id) and the stream rows on
    (run_id, location_id, stream), so no join multiplies rows. `bench` = the
    expression holding the PUD's formation_blueox (the `fb` join by default)."""
    return (
        f"LEFT JOIN box.pud_forecast bp ON bp.run_id = :box_run AND bp.stick_id = {a}.stick_id "
        "LEFT JOIN box.pud_forecast_stream bso ON bso.run_id = bp.run_id "
        "AND bso.location_id = bp.location_id AND bso.stream = 'oil' "
        "LEFT JOIN box.pud_forecast_stream bsg ON bsg.run_id = bp.run_id "
        "AND bsg.location_id = bp.location_id AND bsg.stream = 'gas' "
        # PDP-proximity record (sql/65), PK (run_id, location_id); no row on runs before 11
        "LEFT JOIN box.pud_proximity bpp ON bpp.run_id = bp.run_id AND bpp.location_id = bp.location_id "
        "LEFT JOIN box.pud_forecast_stream bsw ON bsw.run_id = bp.run_id "
        "AND bsw.location_id = bp.location_id AND bsw.stream = 'water' "
        # the PUD's bench is in a BOX pool (bench_scope.member_benches; DISTINCT so a
        # bench listed in two pools could never multiply rows).
        "LEFT JOIN (SELECT DISTINCT basin, unnest(member_benches) AS bench FROM box.bench_scope) bsm "
        f"ON bsm.basin = {a}.basin AND bsm.bench = {bench} "
        # flow-unit screen of the basin's record screen (engineering_db sql/81): one row per
        # FLAGGED stick (PK (screen_id, location_id), one record screen per basin) -> no multiplying
        f"LEFT JOIN box.stick_screen_record ff ON ff.location_id = {a}.stick_id AND ff.basin = {a}.basin"
    )


def econ_join() -> str:
    """Steven's priced case (needs :econ_deck, :econ_aset); PK (run, location, deck,
    assumption set) -> at most one row per location. Display-only (D13)."""
    return (
        "LEFT JOIN box_econ.box_pud_econ be ON be.run_id = bp.run_id AND be.location_id = bp.location_id "
        "AND be.deck_id = :econ_deck AND be.assumption_set_id = :econ_aset"
    )


def coverage_sql(a: str) -> str:  # noqa: ARG001 — alias kept for call-site symmetry
    """Coverage class of a row whose reconciliation comes from a `rec` join (aliases from
    box_joins: `bp`, `bsm`) — map_coverage_sql's twin, same classes. No endpoint reads it
    since the BOX sticks cutover (every reader is on curated.erebor_locations)."""
    return (
        "(CASE WHEN bp.coverage IS NOT NULL THEN bp.coverage "
        "WHEN rec.status IN ('realized_drift', 'realized_phantom') THEN 'realized' "
        f"WHEN bsm.bench IS NOT NULL THEN '{NOT_SCREENED}' "
        "ELSE 'bench_not_in_box' END)"
    )


def map_coverage_sql(a: str) -> str:
    """Coverage class of a curated.erebor_locations row (`a`) for the Map tiles: NULL on
    PDP (producing context, never forecast — rule 8); otherwise BOX's own class, else
    realized (our reconciliation, sql/20), else NOT_SCREENED on a BOX bench, else
    bench_not_in_box. Only PDP vs not-PDP is read from `category`."""
    return (
        f"(CASE WHEN {a}.category = 'PDP' THEN NULL "
        "WHEN bp.coverage IS NOT NULL THEN bp.coverage "
        f"WHEN {a}.recon_status IN ('realized_drift', 'realized_phantom') THEN 'realized' "
        f"WHEN bsm.bench IS NOT NULL THEN '{NOT_SCREENED}' "
        "ELSE 'bench_not_in_box' END)"
    )


# --- flow-unit screen (engineering_db docs/box_sticks/flow-units-2026-12-08) ------------------
# BOX sets stick density one bench at a time, so adjacent benches each get full credit. The
# stored screen flags WHOLE bench rows where a 300 ft TVD window of a DSU plans 2 or more
# laterals above the most drilled in those benches within 5 mi. It is a screen, not a class:
# a flagged stick is still inventory, keeps its forecast and its econ, and stays in every
# count unless the user hides it. `flow` = how firm the row choice is:
#   row       the rule picked the row with the least drilled precedent
#   either    a substitute bench could give way in its place (flow_alt)
#   reviewer  BS3_S or WCXY: no order holds between them (flow_alt names the other)
# Shown only on sticks that still count as inventory (the screen is a batch on one pull; the
# nightly status moves under it). NULL = not flagged; MVT then omits the property.
FLOW_CHOICES: tuple[str, ...] = ("row", "either", "reviewer")
FLOW_INVENTORY = "('open', 'permitted', 'pending')"


def flow_sql(a: str) -> str:
    """The flow-unit flag of a curated.erebor_locations row `a` (alias `ff` from box_joins)."""
    return (f"(CASE WHEN {a}.category <> 'PDP' AND COALESCE({a}.recon_status, 'open') IN {FLOW_INVENTORY} "
            "THEN ff.choice END)")


def flow_columns(a: str, reason: bool = False) -> list[str]:
    """Select-list items: `flow`, `flow_over` (laterals the window is over its cap; what a reviewer
    would thin by) and `flow_alt` (the alternate row(s), '/'-joined); `flow_reason` on request."""
    on = f"{flow_sql(a)} IS NOT NULL"
    cols = [f"{flow_sql(a)} AS flow",
            f"CASE WHEN {on} THEN round(ff.laterals_over::numeric, 1)::float8 END AS flow_over",
            f"CASE WHEN {on} THEN array_to_string(ff.alternate_benches, '/') END AS flow_alt"]
    if reason:
        cols.append(f"CASE WHEN {on} THEN ff.reason END AS flow_reason")
    return cols


def tile_columns(a: str, econ_metrics: tuple[str, ...] = ()) -> str:
    """The BOX properties a Map tile carries per stick (select-list fragment over the
    box_joins / econ_join aliases). Rounded so the MVT value pool stays small; MVT drops
    NULL properties, so a not-covered stick simply has no EUR / econ property. Econ is
    only the whitelisted metrics the map asks for (the color metric + any econ range),
    one property `econ_<metric>` each, for one deck — never all nine by default."""
    cols = [
        f"{map_coverage_sql(a)} AS coverage",
        "bsw.tier AS water_tier",
        *(f"round((bs{s[0]}.eur_per_kft / 1000.0)::numeric, 1)::float8 AS {s}_eur_ft"
          for s in EUR_STREAMS),
        "bpp.outcome AS prox_outcome",
        PROX_FACTOR_SHOWN.format(v="round(bso.prox_factor::numeric, 3)::float8"),
        *flow_columns(a),
    ]
    for m in econ_metrics:
        col = ECON_METRICS[m]["col"]  # whitelisted: KeyError before any SQL
        cols.append(f"round(be.{col}::numeric, 2)::float8 AS econ_{m}")
    return ", ".join(cols)


def kind_sql(a: str) -> str:
    """PDP vs a stick location (a BOX stick since the cutover). The warehouse category
    itself (BOX; before the cutover Novi's PUD / RES) is never shipped to the client."""
    return f"CASE WHEN {a}.category = 'PDP' THEN 'PDP' ELSE 'LOCATION' END"


def selection_columns(a: str, with_econ: bool) -> str:
    """Per-stick BOX values for an AOI selection / gunbarrel (select-list fragment over
    the box_joins / econ_join aliases). Units as stored: EUR bbl / mcf (raw 50-yr technical
    integral incl. the bench haircut and the proximity factor), eur_per_kft per
    1,000 ft, `lat_basis_kft` = the lateral the stored per-kft used (eur / eur_per_kft), so
    a bench's per-ft is lateral-weighted: sum(eur) / sum(lat_basis). Econ = Steven's
    columns for the record run's case, $MM / % / $ per bbl, display only (D13). A location
    without a BOX forecast carries NULLs — never a zero."""
    cols = [
        f"{kind_sql(a)} AS kind",
        f"{map_coverage_sql(a)} AS coverage",
        "bsw.tier AS water_tier",
        *(f"bs{s[0]}.eur AS {s}_eur" for s in EUR_STREAMS),
        *(f"bs{s[0]}.eur_per_kft AS {s}_eur_per_kft" for s in EUR_STREAMS),
        "bso.eur / NULLIF(bso.eur_per_kft, 0) AS lat_basis_kft",
        "bpp.outcome AS prox_outcome",
        PROX_FACTOR_SHOWN.format(v="bso.prox_factor"),
        *flow_columns(a, reason=True),
    ]
    if with_econ:
        cols += [f"be.{m['col']} AS econ_{k}" for k, m in ECON_METRICS.items()]
        cols.append("be.unpriced_reason AS econ_unpriced_reason")
    return ", ".join(cols)


def econ_provenance(session: Session, run_id: int, case: dict[str, Any] | None) -> dict[str, Any] | None:
    """Provenance of the econ case shown (D13: displayed with provenance): deck, assumption
    set, prices, downtime basis, built / pushed. Cached with the cases."""
    if case is None:
        return None

    def q() -> dict[str, Any]:
        r = session.execute(text(
            "SELECT min(wti) AS wti, min(hh) AS hh, min(downtime_basis) AS downtime_basis, "
            "max(built_at) AS built_at, max(pushed_at) AS pushed_at, max(pushed_by) AS pushed_by, count(*) AS n_priced "
            "FROM box_econ.box_pud_econ WHERE run_id = :r AND deck_id = :d AND assumption_set_id = :a"),
            {"r": run_id, "d": case["deck_id"], "a": case["assumption_set_id"]}).mappings().one()
        out = {"deck_id": case["deck_id"], "assumption_set_id": case["assumption_set_id"], **dict(r)}
        for k in ("built_at", "pushed_at"):
            out[k] = out[k].isoformat() if out[k] is not None else None
        return out
    return _cached(("econ_prov", run_id, case["deck_id"], case["assumption_set_id"]), q)


# D130: one record run per basin (sql/70). Until a basin has its own record, it reads this one's.
FALLBACK_RECORD_BASIN = "delaware"
_RECORD_SQL = (
    "SELECT run_id, basin, report_version, data_through, code_sha, engine_sha, dealintake_config, "
    "created_at, haircut, calendar_factor, disclosure, counts, notes "
    "FROM box.forecast_run WHERE is_record AND basin IN (:b, :fb) "
    "ORDER BY (basin = :b) DESC LIMIT 1"
)


def record_run(session: Session, basin: str) -> dict[str, Any]:
    """The BOX record run of `basin` (one per basin, sql/70 / D130); a basin with no record
    of its own reads FALLBACK_RECORD_BASIN's (see the module docstring)."""
    row = session.execute(text(_RECORD_SQL), {"b": basin, "fb": FALLBACK_RECORD_BASIN}).mappings().first()
    if row is None:
        raise HTTPException(503, "no BOX forecast run is marked as the record")
    r = dict(row)
    r["data_through"] = r["data_through"].isoformat()
    r["created_at"] = r["created_at"].isoformat()
    return r


# --- per-request lookups the tile endpoint would otherwise repeat for every tile -------
# A short TTL keeps a re-marked record run / a fresh econ push visible within a minute.
_TTL_S = 60.0
_cache: dict[tuple, tuple[float, Any]] = {}


def _cached(key: tuple, fn):  # noqa: ANN001, ANN202
    hit = _cache.get(key)
    now = time.monotonic()
    if hit is not None and now - hit[0] < _TTL_S:
        return hit[1]
    val = fn()
    _cache[key] = (now, val)
    return val


def record_run_id(session: Session, basin: str) -> int | None:
    """run_id of `basin`'s record run (record_run's fallback; None when none is marked),
    cached for _TTL_S."""
    return _cached(("record_run_id", basin), lambda: session.execute(
        text("SELECT run_id FROM box.forecast_run WHERE is_record AND basin IN (:b, :fb) ORDER BY (basin = :b) DESC LIMIT 1"),
        {"b": basin, "fb": FALLBACK_RECORD_BASIN}).scalar())


def pick_econ_case(cases: list[dict[str, Any]], deck: str | None) -> dict[str, Any] | None:
    """The econ case to show from the record run's priced cases ({deck_id,
    assumption_set_id, built_at}): the requested deck, else DEFAULT_DECK, else the
    first; within a deck the most recently built assumption set. None = unpriced."""
    if not cases:
        return None
    want = deck if deck and any(c["deck_id"] == deck for c in cases) else None
    if want is None:
        want = DEFAULT_DECK if any(c["deck_id"] == DEFAULT_DECK for c in cases) else sorted(c["deck_id"] for c in cases)[0]
    same = [c for c in cases if c["deck_id"] == want]
    return max(same, key=lambda c: (c.get("built_at") is not None, c.get("built_at") or 0, c["assumption_set_id"]))


def econ_cases(session: Session, run_id: int) -> list[dict[str, Any]]:
    """Every priced (deck, assumption set) of the run, cached for _TTL_S."""
    return _cached(("econ_cases", run_id), lambda: [dict(r) for r in session.execute(
        text("SELECT deck_id, assumption_set_id, max(built_at) AS built_at "
             "FROM box_econ.box_pud_econ WHERE run_id = :r GROUP BY 1, 2"),
        {"r": run_id}).mappings().all()])


def econ_case(session: Session, run_id: int, deck: str | None) -> dict[str, Any] | None:
    """The record run's econ case for `deck` (see pick_econ_case); None = not priced."""
    return pick_econ_case(econ_cases(session, run_id), deck)


# --- BOX sticks ARE the locations (engineering_db docs/box_sticks_plan.md, phase 6) ----------
# Since the cutover every non-PDP row of curated.erebor_locations is a stick of the basin's
# record BOX stick set (box.location_set.is_record, one per basin): stick_id =
# box.location.location_id (>= 10,000,001, positive; a PDP row stays -(api10)), wellstick_geom =
# ONE LineString per stick (a U-turn stick: leg + turn arc + leg), recon_status = the nightly
# reconciliation, pad_id = the Novi DSU the stick was generated in. The fragments below are the
# two things the spine row does not carry: a stick's producing LEGS and its DSU polygon.
BOX_STICK_STATUSES: tuple[str, ...] = ("open", "permitted", "pending", "conflict", "crowded")


def leg_join(a: str) -> str:
    """One row per producing LEG of a curated.erebor_locations row `a` (binds :basin).

    A BOX stick's legs are box.location_stick.legs_geom of the basin's record set (a U-turn
    stick has two, running opposite ways; the turn arc is not a leg). A PDP row, or a stick
    with no row in the record set, falls back to its own wellstick_geom as its one leg.
    Aliases: `k` (box.location_stick, NULL on the fallback), `t` (the record set), `g`
    (ST_Dump: g.geom = the leg LineString, g.path[1] = its number). A row whose geometry is
    NULL yields no leg."""
    return (
        "LEFT JOIN (box.location_stick k JOIN box.location_set t "
        "ON t.set_id = k.set_id AND t.is_record AND t.basin = :basin) "
        f"ON k.location_id = {a}.stick_id AND {a}.category <> 'PDP' "
        f"CROSS JOIN LATERAL ST_Dump(COALESCE(k.legs_geom, ST_Multi({a}.wellstick_geom))) g"
    )


def line_columns(geom: str) -> str:
    """Midpoint and both ends (lon / lat) of the LineString expression `geom`: what a
    gunbarrel projects (mx, my) and builds its frame from (sx, sy -> ex, ey)."""
    return (
        f"ST_X(ST_LineInterpolatePoint({geom}, 0.5)) AS mx, ST_Y(ST_LineInterpolatePoint({geom}, 0.5)) AS my, "
        f"ST_X(ST_StartPoint({geom})) AS sx, ST_Y(ST_StartPoint({geom})) AS sy, "
        f"ST_X(ST_EndPoint({geom})) AS ex, ST_Y(ST_EndPoint({geom})) AS ey"
    )


# Select-list fragment over leg_join's aliases: the leg number, the stick's leg count (1 on
# the fallback) and the leg's own midpoint / ends.
LEG_COLUMNS = "g.path[1] AS leg_no, COALESCE(k.n_legs, 1) AS n_legs, " + line_columns("g.geom")

M2_PER_ACRE = "4046.8564224"


def dsu_polygons_sql() -> str:
    """The Novi DSU polygons the basin's record BOX stick set was generated in (binds :basin):
    raw_novi_intel.pads at that set's vintage (box.location_set.dsu_vintage). pad_id is the
    key curated.erebor_locations.pad_id carries; acres from the polygon itself. A basin with
    no record set has no rows (its sticks then have no drawn DSU, which the screen counts)."""
    return (
        "SELECT q.pad_id, q.pad_name, q.geom, "
        f"ST_Area(q.geom::geography) / {M2_PER_ACRE} AS acres "
        "FROM raw_novi_intel.pads q "
        "JOIN box.location_set t ON t.is_record AND t.basin = :basin AND t.dsu_vintage = q.report_version "
        "WHERE q.basin = :basin"
    )


# --- operator evidence of a DSU (Runway tab, app/runway.py) ----------------------------------
def dsu_tags_sql() -> str:
    """Every DSU of the basin's record BOX stick set with its Novi operator tag, the fallback
    where a DSU has no well (binds :basin; polygon vintage = the set's own)."""
    return (
        "SELECT d.pad_id, q.operator AS tag "
        "FROM box.location_set_dsu d "
        "JOIN box.location_set t ON t.set_id = d.set_id AND t.is_record AND t.basin = :basin "
        "LEFT JOIN raw_novi_intel.pads q ON q.pad_id = d.pad_id AND q.basin = t.basin AND q.report_version = t.dsu_vintage"
    )


def dsu_member_wells_sql() -> str:
    """The horizontals that belong to each DSU, as the BOX stick generator read them
    (box.location_set_dsu.well_api10 / well_member, parallel arrays), each with its CURRENT
    operator (binds :basin, :not_evidence = well statuses that prove nothing)."""
    return (
        "SELECT d.pad_id, w.current_operator AS operator, "
        "COALESCE(w.first_production_date, w.first_completion_date, w.spud_date) AS date, "
        "w.lateral_length_ft::float8 AS lateral_ft "
        "FROM box.location_set_dsu d "
        "JOIN box.location_set t ON t.set_id = d.set_id AND t.is_record AND t.basin = :basin "
        "CROSS JOIN LATERAL unnest(d.well_api10, d.well_member) u(api10, mem) "
        "JOIN curated.wells_enriched w ON w.api10 = u.api10::text "
        "WHERE u.mem AND w.is_horizontal AND w.well_status <> ALL(:not_evidence)"
    )


def dsu_overlap_wells_sql() -> str:
    """Evidence for the few DSUs with neither a member well nor a tag: any horizontal, permits
    included, with at least 30 % of its lateral inside the polygon (binds :basin, :pads,
    :not_evidence). Run it on those pads only, never on the whole basin."""
    return (
        "SELECT q.pad_id, w.current_operator AS operator, "
        "COALESCE(w.first_production_date, w.first_completion_date, w.spud_date) AS date, "
        "w.lateral_length_ft::float8 AS lateral_ft "
        "FROM raw_novi_intel.pads q "
        "JOIN box.location_set t ON t.is_record AND t.basin = :basin AND t.dsu_vintage = q.report_version "
        "JOIN curated.wells_enriched w ON w.wellstick_geom && q.geom "
        "WHERE q.basin = :basin AND q.pad_id = ANY(:pads) AND w.is_horizontal AND w.well_status <> ALL(:not_evidence) "
        "AND ST_Length(ST_Intersection(w.wellstick_geom, q.geom)) >= 0.30 * NULLIF(ST_Length(w.wellstick_geom), 0)"
    )
