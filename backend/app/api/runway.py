"""Runway tab: remaining BOX inventory life by operator (rules: app/runway.py).

  GET /api/runway/operators?basin=            -> every operator + the basin total, all cutoffs at once
  GET /api/runway/operator?basin=&operator=   -> one operator: bench split, DSU polygons, BOX sticks
                                                 with their class at every cutoff, its producers
The per-DSU gunbarrel is Highgrade's (POST /api/highgrade/gunbarrel, metric = the PV): its points carry
stick_id, which the client colors by the class of this module's stick list.

Inventory = the record BOX sticks with curated.box_location_status.counts_as_inventory. Everything is
read from whatever is the record NOW (stick set, forecast run, flow-unit screen, Steven's newest prices
on DEFAULT_DECK), so a BOX refresh shows up by itself. Economics are display only (D13): a sign test
and footage over pace, nothing stored.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import runway as rw
from app.box_locations import (
    DEFAULT_DECK, ECON_METRICS, FORECAST_IN_SQL, _cached, box_joins, dsu_member_wells_sql, dsu_overlap_wells_sql,
    dsu_polygons_sql, dsu_tags_sql,
    econ_case, econ_join, econ_provenance, flow_sql, map_coverage_sql, record_run,
)
from app.db import get_session

router = APIRouter(prefix="/runway", tags=["runway"])

_BASIN = Query(..., pattern="^(delaware|midland)$")

# Shown on the tab while Steven's prices carry no downtime (he confirmed it, 2026-12-17; the stored
# downtime_basis label does not say so). When he has priced the refreshed record WITH downtime, set
# this to None: the note disappears and nothing else changes.
PRICE_NOTE: str | None = "Current prices exclude downtime, so every operator's years read high until the refreshed BOX record is priced."


def sticks_sql(econ: bool) -> str:
    """One row per inventory stick (binds :basin :box_run, plus the econ case with `econ`)."""
    pv = ", ".join(f"be.{ECON_METRICS[c]['col']}::float8 AS {c}" if econ else f"NULL::float8 AS {c}" for c in rw.CUTOFFS)
    return f"""
        SELECT el.stick_id, el.pad_id, COALESCE(el.formation_blueox, '(unmapped)') AS bench, el.ll_ft,
               {map_coverage_sql('el')} IN {FORECAST_IN_SQL} AS forecast,
               {flow_sql('el')} IS NOT NULL AS flagged,
               bp.stick_id IS NULL AS not_in_run, {pv}
        FROM curated.erebor_locations el
        JOIN curated.box_location_status st ON st.location_id = el.stick_id AND st.counts_as_inventory
        {box_joins('el', bench='el.formation_blueox')}
        {econ_join() if econ else ''}
        WHERE el.basin = :basin AND el.category <> 'PDP'
    """


# Horizontals by first-production year; the bench and the CURRENT operator as the warehouse has them now.
PACE_SQL = """
    SELECT w.current_operator AS operator, COALESCE(w.formation_blueox, '(unmapped)') AS bench,
           extract(year FROM w.first_production_date)::int AS year, sum(w.lateral_length_ft)::float8 AS ft
    FROM curated.wells_enriched w
    WHERE w.is_horizontal AND w.basin_blueox = :basin
      AND w.first_production_date >= :d0 AND w.first_production_date < :d1
    GROUP BY 1, 2, 3
"""

# Producers = horizontals with first production whose current operator is one of the vendor spellings.
OPERATOR_NAMES_SQL = "SELECT DISTINCT w.current_operator FROM curated.wells_enriched w WHERE w.is_horizontal AND w.basin_blueox = :basin"
PRODUCERS_SQL = """
    SELECT w.api10, w.well_name, COALESCE(w.formation_blueox, '(unmapped)') AS bench, w.lateral_length_ft AS ll_ft,
           w.first_production_date AS first_prod, ST_AsGeoJSON(w.wellstick_geom, 5) AS geo
    FROM curated.wells_enriched w
    WHERE w.is_horizontal AND w.basin_blueox = :basin AND w.first_production_date IS NOT NULL
      AND w.current_operator = ANY(:names) AND w.wellstick_geom IS NOT NULL
"""
STICK_GEOM_SQL = """
    SELECT el.stick_id, el.recon_status, el.tvd, ST_AsGeoJSON(el.wellstick_geom, 5) AS geo
    FROM curated.erebor_locations el
    WHERE el.basin = :basin AND el.stick_id = ANY(:ids) AND el.wellstick_geom IS NOT NULL
"""


def dsu_geom_sql() -> str:
    return f"SELECT d.pad_id, d.pad_name, d.acres, ST_AsGeoJSON(d.geom, 5) AS geo FROM ({dsu_polygons_sql()}) d WHERE d.pad_id = ANY(:pads)"


def _runway_case(session: Session, run_id: int) -> dict[str, Any] | None:
    """Steven's case on DEFAULT_DECK only. econ_case falls back to another deck when that one is missing;
    here that would quietly change every operator's count, so the sticks read unpriced instead."""
    case = econ_case(session, run_id, DEFAULT_DECK)
    return case if case is not None and case["deck_id"] == DEFAULT_DECK else None


def _wells(rows: Iterable[Any]) -> dict[int, list[rw.Well]]:
    out: dict[int, list[rw.Well]] = {}
    for r in rows:
        out.setdefault(r.pad_id, []).append(rw.Well(r.operator, r.date, r.lateral_ft or 0.0))
    return out


def _load(session: Session, basin: str, run_id: int, case: dict[str, Any] | None) -> tuple[rw.Snapshot, int]:
    """(snapshot, inventory sticks with no row in the record run)."""
    econ = {} if case is None else {"econ_deck": case["deck_id"], "econ_aset": case["assumption_set_id"]}
    rows = session.execute(text(sticks_sql(case is not None)), {"basin": basin, "box_run": run_id, **econ}).mappings().all()
    sticks = [rw.Stick(r["stick_id"], r["pad_id"], r["bench"], r["ll_ft"] or 0.0, bool(r["forecast"]), r["flagged"],
                       tuple(r[c] for c in rw.CUTOFFS)) for r in rows]
    tags = {r.pad_id: r.tag for r in session.execute(text(dsu_tags_sql()), {"basin": basin})}
    ev = {"basin": basin, "not_evidence": list(rw.NOT_EVIDENCE)}
    members = _wells(session.execute(text(dsu_member_wells_sql()), ev))
    bare = rw.bare_dsus(sticks, tags, members)
    crossing = _wells(session.execute(text(dsu_overlap_wells_sql()), {**ev, "pads": bare})) if bare else {}
    span = {"d0": dt.date(min(rw.PACE_YEARS), 1, 1), "d1": dt.date(max(rw.PACE_YEARS) + 1, 1, 1)}
    comp = [rw.Completion(r.operator, r.bench, r.year, r.ft or 0.0) for r in session.execute(text(PACE_SQL), {"basin": basin, **span})]
    return rw.build_snapshot(sticks, comp, tags, members, crossing), sum(r["not_in_run"] for r in rows)


def _context(session: Session, basin: str) -> tuple[rw.Snapshot, dict[str, Any]]:
    """The basin's snapshot (held for box_locations' short TTL) and the provenance shown with it."""
    run = record_run(session, basin)
    case = _runway_case(session, run["run_id"])
    key = ("runway", basin, run["run_id"], case and case["assumption_set_id"], case and case["built_at"])
    snap, not_in_run = _cached(key, lambda: _load(session, basin, run["run_id"], case))
    return snap, {
        "basin": basin,
        "pace_years": list(rw.PACE_YEARS),
        "drill_start": rw.START_YEAR,
        "box_run": {k: run[k] for k in ("run_id", "report_version", "data_through", "code_sha")},
        "econ": econ_provenance(session, run["run_id"], case),  # None = the record run is not priced yet
        "price_note": PRICE_NOTE if case is not None else None,
        # a large count = the record run was not built on the record stick set (mid-refresh)
        "not_in_run": not_in_run,
    }


@router.get("/operators")
def operators(basin: str = _BASIN, session: Session = Depends(get_session)) -> JSONResponse:
    snap, ctx = _context(session, basin)
    rows, total = rw.by_operator(snap)
    return JSONResponse({**ctx, "operators": rows, "basin_total": total})


def _feature(geo: str, props: dict[str, Any], fid: int | None = None) -> dict[str, Any]:
    f: dict[str, Any] = {"type": "Feature", "geometry": json.loads(geo), "properties": props}
    return f if fid is None else {**f, "id": fid}


def _fc(features: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "FeatureCollection", "features": features}


@router.get("/operator")
def operator(basin: str = _BASIN, operator: str = Query(..., min_length=1, max_length=128),
             session: Session = Depends(get_session)) -> JSONResponse:
    snap, ctx = _context(session, basin)
    if operator not in snap.names():
        raise HTTPException(404, f"no inventory and no pace for {operator!r} in {basin}")
    mine = [s for s in snap.sticks if snap.operator_of(s) == operator]
    cls = {s.stick_id: s for s in mine}
    pace = snap.pace_of(operator)
    drilled = [rw.drill_years(mine, pace, i) for i in range(len(rw.CUTOFFS))]
    per_pad: dict[int, rw.Tally] = {}
    for s in mine:
        if s.pad_id is not None:
            per_pad.setdefault(s.pad_id, rw.Tally()).add_stick(s)

    sticks = [_feature(r.geo, {
        "stick_id": r.stick_id, "pad_key": str(s.pad_id), "bench": s.bench, "ll_ft": s.ft, "tvd": r.tvd, "status": r.recon_status,
        **{f"cls_{c}": rw.classify(s, i) for i, c in enumerate(rw.CUTOFFS)},
        # Steven's PV30 in $ per lateral ft (display only); absent = unpriced
        **({} if (v := rw.pv30_per_ft(s)) is None else {"pv30_ft": round(v)}),
        # the drill-out year at each cutoff; absent = not drilled in the model
        **{f"yr_{c}": drilled[i][s.stick_id] for i, c in enumerate(rw.CUTOFFS) if s.stick_id in drilled[i]},
    }, r.stick_id) for r in session.execute(text(STICK_GEOM_SQL), {"basin": basin, "ids": list(cls)}) for s in (cls[r.stick_id],)]
    dsus = [_feature(r.geo, {
        "pad_key": str(r.pad_id), "pad_name": r.pad_name, "acres": round(r.acres, 1), "locations": per_pad[r.pad_id].sticks,
        "source": snap.dsu_operator[r.pad_id][1], "operator_source": rw.SOURCES[snap.dsu_operator[r.pad_id][1]],
        **{f"pos_{c}": per_pad[r.pad_id].n[c]["pos"] for c in rw.CUTOFFS},
    }, r.pad_id) for r in session.execute(text(dsu_geom_sql()), {"basin": basin, "pads": list(per_pad)})]
    raw = session.execute(text(OPERATOR_NAMES_SQL), {"basin": basin}).scalars().all()
    names = [n for n in raw if (rw.normalize(n) or rw.UNASSIGNED) == operator and n is not None]
    producers = [_feature(r.geo, {
        "api10": r.api10, "well_name": r.well_name, "bench": r.bench, "ll_ft": r.ll_ft, "first_prod": r.first_prod.isoformat(),
    }) for r in session.execute(text(PRODUCERS_SQL), {"basin": basin, "names": names})]

    rows, _ = rw.by_operator(snap)
    return JSONResponse({
        **ctx,
        "summary": next(r for r in rows if r["operator"] == operator),
        "benches": rw.by_bench(snap, operator),
        # the operator's skyline at each cutoff (PV30 per ft, best first), and the pace its years axis uses
        "skyline": {c: rw.skyline(mine, basin, i) for i, c in enumerate(rw.CUTOFFS)},
        "dsus": _fc(dsus), "sticks": _fc(sticks), "producers": _fc(producers),
        # inventory the map cannot draw, so a short map is never silent
        "undrawn": {"sticks": len(mine) - len(sticks), "dsus": len(per_pad) - len(dsus)},
    })
