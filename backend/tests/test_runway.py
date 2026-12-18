"""Runway tab (app/runway.py, app/api/runway.py): the report's definitions, and the SQL shape. DB-free; invented names and numbers."""

import datetime as dt
import re

import pytest

from app import box_locations as bl
from app import runway as rw
from app.api import runway as ar
from app.runway import Completion, Stick, Well

D = dt.date


def stick(i, pad=1, bench="WCA_1", ft=10_000.0, forecast=True, flagged=False, pv=(3.0, 2.0, 1.0)):
    return Stick(i, pad, bench, ft, forecast, flagged, pv)


def test_names_merge_on_one_spelling_and_blank_tags_are_no_tag():
    assert rw.normalize("  exxonmobil ") == "Exxon Mobil"
    assert rw.normalize("3R Operating") == "Permian Resources"
    assert rw.normalize("Firebird  Energy II") == rw.normalize("Continental Resources FBE") == "Continental Resources"
    assert rw.normalize("Acme  Oil") == "Acme Oil"
    assert [rw.normalize(x) for x in (None, "", "Unknown Operator", float("nan"))] == [None] * 4


def test_the_latest_well_decides_and_ties_never_depend_on_row_order():
    a, b = Well("A", D(2020, 1, 1), 10_000), Well("B", D(2024, 1, 1), 5_000)
    assert rw.latest_operator([a, b]) == rw.latest_operator([b, a]) == "B"
    tie = [Well("A", D(2024, 1, 1), 5_000), Well("B", D(2024, 1, 1), 8_000)]
    assert rw.latest_operator(tie) == rw.latest_operator(tie[::-1]) == "B"       # more lateral ft
    assert rw.latest_operator([Well("B", None, 1), Well("A", None, 1)]) == "A"   # then the name
    assert rw.latest_operator([a, Well("B", None, 90_000)]) == "A"               # an undated permit never beats a dated well
    assert rw.latest_operator([Well(None, D(2025, 1, 1), 1), a]) == "A"


def test_evidence_order_is_member_well_then_tag_then_crossing_well():
    well, cross = [Well("W", D(2020, 1, 1))], [Well("C", D(2025, 1, 1))]
    assert rw.assign("T", well, cross) == ("W", "wells")
    assert rw.assign("T", [], cross) == ("T", "tag")
    assert rw.assign("Unknown Operator", [], cross) == ("C", "overlap")
    assert rw.assign(None, []) == (rw.UNASSIGNED, "none")
    assert all(s in rw.SOURCES for s in ("wells", "tag", "overlap", "none"))


def test_only_inventory_dsus_without_evidence_go_to_the_overlap_step():
    sticks = [stick(1, 1), stick(2, 2), stick(3, 3), stick(4, 4), stick(5, None)]
    tags = {1: "T", 2: None, 3: None, 4: None, 9: None}    # 9 holds no inventory
    members = {2: [Well("W", D(2020, 1, 1))], 4: [Well(None, D(2020, 1, 1))]}    # 4: a well that names nobody
    assert rw.bare_dsus(sticks, tags, members) == [3, 4]


@pytest.mark.parametrize(("s", "want"), [
    (stick(1), ("pos", "pos", "pos")),
    (stick(1, pv=(1.0, 0.0, -2.0)), ("pos", "neg", "neg")),              # exactly zero does not clear
    (stick(1, pv=(None, None, None)), ("unpriced",) * 3),
    (stick(1, flagged=True), ("flow_flagged",) * 3),
    (stick(1, forecast=False, flagged=True, pv=(None,) * 3), ("no_forecast",) * 3),
])
def test_one_class_per_stick_with_the_reports_precedence(s, want):
    assert tuple(rw.classify(s, i) for i in range(3)) == want


def snapshot():
    sticks = [stick(1), stick(2, pv=(1.0, -1.0, -1.0)), stick(3, pv=(None,) * 3), stick(4, flagged=True),
              stick(5, forecast=False, pv=(None,) * 3), stick(6, pad=2, bench="WCB_1"), stick(7, pad=3)]
    comp = [Completion("A", "WCA_1", 2024, 10_000), Completion("A", "WCA_1", 2025, 30_000),
            Completion("A", "WDFD", 2025, 8_000), Completion("Only Pace", "WCA_1", 2025, 4_000), Completion(None, "WCA_1", 2024, 2_000)]
    return rw.build_snapshot(sticks, comp, {1: "A", 2: "a b", 3: None}, {2: [Well("A", D(2024, 5, 1), 1)]})


def test_years_are_a_range_and_nothing_is_lost_from_the_classes():
    rows, total = rw.by_operator(snapshot())
    a = next(r for r in rows if r["operator"] == "A")
    c = a["cutoffs"]["pv10"]
    assert a["locations"] == 6 and a["dsus"] == 2
    assert c["n"] == {"pos": 3, "neg": 0, "unpriced": 1, "flow_flagged": 1, "no_forecast": 1}
    assert a["pace_ft"] == 20_000 and a["pace_by_year"] == {"2024": 10_000, "2025": 30_000}
    assert a["pace_excluded_ft"] == 4_000                       # WDFD holds no BOX stick: reported, not in the pace
    assert (c["years_low"], c["years_high"]) == (1.5, 2.0)      # the upper end adds the unpriced stick, not the declined one
    assert a["cutoffs"]["pv20"]["n"]["neg"] == 1 and a["cutoffs"]["pv20"]["years_low"] == 1.0
    for r in [*rows, total]:
        for cut in rw.CUTOFFS:
            assert sum(r["cutoffs"][cut]["n"].values()) == r["locations"]


def test_no_pace_means_no_years_and_no_inventory_means_zero():
    rows = {r["operator"]: r for r in rw.by_operator(snapshot())[0]}
    assert rows["Only Pace"]["locations"] == 0 and rows["Only Pace"]["cutoffs"]["pv10"]["years_low"] == 0.0
    assert rw.years(50_000, 0.0) is None
    un = rows[rw.UNASSIGNED]                                    # a DSU with no evidence and a well with no operator
    assert un["locations"] == 1 and un["pace_ft"] == 1_000


def test_operators_and_benches_add_up_to_the_basin():
    snap = snapshot()
    rows, total = rw.by_operator(snap)
    benches = rw.by_bench(snap, None)
    for part in (rows, benches):
        assert sum(r["locations"] for r in part) == total["locations"] == 7
        assert sum(r["pace_ft"] for r in part) == total["pace_ft"]
        assert sum(r["cutoffs"]["pv10"]["ft"]["pos"] for r in part) == total["cutoffs"]["pv10"]["ft"]["pos"]
    mine = {r["bench"]: r for r in rw.by_bench(snap, "A")}
    assert set(mine) == {"WCA_1", "WCB_1", "WDFD"} and mine["WDFD"]["covered"] is False
    assert mine["WCB_1"]["cutoffs"]["pv10"]["years_low"] is None


def test_stick_sql_reads_record_inventory_through_box_locations():
    q = ar.sticks_sql(econ=True)
    assert "st.counts_as_inventory" in q and bl.box_joins("el", bench="el.formation_blueox") in q and bl.econ_join() in q
    assert all(f"be.{c}_mm::float8 AS {c}" in q for c in rw.CUTOFFS)
    bare = ar.sticks_sql(econ=False)
    assert "box_econ" not in bare and bare.count("NULL::float8") == 3    # an unpriced record reads unpriced, never zero


def test_dsu_sql_follows_the_record_set_and_its_own_polygon_vintage():
    for q in (bl.dsu_tags_sql(), bl.dsu_member_wells_sql(), bl.dsu_overlap_wells_sql()):
        assert "t.is_record" in q and ":basin" in q and not re.search(r"20\d\dQ\d", q)
    assert "q.pad_id = ANY(:pads)" in bl.dsu_overlap_wells_sql()


def test_another_deck_is_never_substituted(monkeypatch):
    case = {"deck_id": "wti60_hh2", "assumption_set_id": "x", "built_at": None}
    monkeypatch.setattr(ar, "econ_case", lambda *_: case)
    assert ar._runway_case(None, 1) is None
    monkeypatch.setattr(ar, "econ_case", lambda *_: {**case, "deck_id": bl.DEFAULT_DECK})
    assert ar._runway_case(None, 1)["deck_id"] == bl.DEFAULT_DECK


def test_routes_are_mounted_get_only():
    from app.main import app

    paths = app.openapi()["paths"]
    for p in ("/api/runway/operators", "/api/runway/operator"):
        assert set(paths[p]) == {"get"}


def test_drill_out_takes_the_best_pv30_per_foot_first_at_a_flat_pace():
    # $/ft: 1 -> 300, 2 -> 500, 3 -> 100, 4 -> 500 (tie with 2: the lower id goes first)
    sticks = [stick(1, pv=(1.0, 1.0, 3.0)), stick(2, pv=(1.0, 1.0, 5.0)), stick(3, pv=(1.0, 1.0, 1.0)), stick(4, pv=(1.0, 1.0, 5.0))]
    assert [rw.pv30_per_ft(s) for s in sticks] == [300.0, 500.0, 100.0, 500.0]
    assert rw.drill_years(sticks, 20_000.0, 0) == {2: 2027, 4: 2027, 1: 2028, 3: 2028}
    assert rw.drill_years(sticks[::-1], 20_000.0, 0) == rw.drill_years(sticks, 20_000.0, 0)
    # a stick belongs to the year its first foot falls in: 15,000 ft a year starts the second stick in year one
    assert rw.drill_years(sticks, 15_000.0, 0) == {2: 2027, 4: 2027, 1: 2028, 3: 2029}


def test_drill_out_only_drills_what_clears_and_needs_a_pace():
    sticks = [stick(1), stick(2, pv=(1.0, -1.0, -1.0)), stick(3, pv=(None,) * 3), stick(4, flagged=True),
              stick(5, forecast=False, pv=(None,) * 3)]
    assert set(rw.drill_years(sticks, 10_000.0, 0)) == {1, 2}      # PV10: the stick that fails PV20 still clears
    assert set(rw.drill_years(sticks, 10_000.0, 1)) == {1}
    assert rw.drill_years(sticks, 10_000.0, 0)[2] == 2028          # ordered by PV30 per ft at every cutoff
    assert rw.drill_years(sticks, 0.0, 0) == {}                    # no pace: nobody drills it, never year one
    assert rw.pv30_per_ft(stick(1, pv=(None,) * 3)) is None


def test_operator_evidence_adds_up_to_the_inventory():
    snap = snapshot()
    rows = {r["operator"]: r for r in rw.by_operator(snap)[0]}
    a = rows["A"]["by_source"]
    assert set(a) == set(rw.SOURCE_ORDER)
    assert (a["tag"]["n"], a["wells"]["n"], a["overlap"]["n"], a["none"]["n"]) == (5, 1, 0, 0)
    assert rows[rw.UNASSIGNED]["by_source"]["none"]["n"] == 1
    for r in rows.values():
        assert sum(v["n"] for v in r["by_source"].values()) == r["locations"]
    assert snap.pace_of("A") == rows["A"]["pace_ft"] == 20_000


def test_skyline_orders_best_first_and_keeps_every_foot():
    # WCA_1 at $500 / ft, BS1_S at $300, WCB_1 at $100, AVA_1 that does not clear, one bench in no group
    sticks = [stick(1, bench="BS1_S", pv=(1.0, 1.0, 3.0)), stick(2, bench="WCA_1", pv=(1.0, 1.0, 5.0)),
              stick(3, bench="WCB_1", pv=(1.0, 1.0, 1.0)), stick(4, bench="AVA_1", pv=(-1.0, -1.0, -1.0)),
              stick(5, bench="ZZZ", pv=(1.0, 1.0, 0.5)), stick(6, bench="WCA_2", pv=(1.0, 1.0, 5.0))]
    b = rw.skyline(sticks, "delaware", 0, slices=5)
    assert [(x["slice"], x["zone"], x["n"]) for x in b] == [
        (0, "Wolfcamp XY / A", 1), (1, "Wolfcamp XY / A", 1), (2, "1st Bone Spring", 1), (3, "Wolfcamp B", 1), (4, "Other benches", 1)]
    assert [x["pv_ft"] for x in b] == [500.0, 500.0, 300.0, 100.0, 50.0]
    assert [x["x0_ft"] for x in b] == [0.0, 10_000.0, 20_000.0, 30_000.0, 40_000.0]
    assert sum(x["ft"] for x in b) == 50_000 and sum(x["n"] for x in b) == 5      # the stick that fails is not in it
    assert rw.skyline(sticks[::-1], "delaware", 0, slices=5) == b                  # never row order
    assert rw.skyline([], "delaware", 0) == [] and rw.skyline(sticks, "delaware", 0, slices=1)[0]["slice"] == 0


def test_skyline_blocks_are_footage_weighted_and_stratigraphic_inside_a_slice():
    sticks = [stick(1, bench="WCB_1", ft=10_000.0, pv=(1.0, 1.0, 4.0)), stick(2, bench="WCB_2", ft=5_000.0, pv=(1.0, 1.0, 0.5)),
              stick(3, bench="AVA_0", ft=5_000.0, pv=(1.0, 1.0, 1.0))]
    b = rw.skyline(sticks, "delaware", 0, slices=1)
    assert [(x["zone"], x["slot"], x["ft"], x["n"]) for x in b] == [("Avalon", 0, 5_000.0, 1), ("Wolfcamp B", 5, 15_000.0, 2)]
    assert b[1]["pv_ft"] == pytest.approx(4.5e6 / 15_000)                          # sum PV over sum ft, not a mean of ratios
    slots = [slot for g in rw.ZONE_GROUPS.values() for _, slot, _ in g]
    assert rw.OTHER_ZONE[1] not in slots
    for g in rw.ZONE_GROUPS.values():
        benches = [x for _, _, bs in g for x in bs]
        assert len(benches) == len(set(benches))                                   # a bench is in one group
