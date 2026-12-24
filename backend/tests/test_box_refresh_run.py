"""A record run of the December 2026 refresh (engineering_db sql/83): no hindcast-bias table, one calibration per bench.
The BOX endpoints must read it without the keys earlier runs carried. DB-free."""

from app.api import box
from app.api.workup import build_chain

RUN = {
    "haircut": {"method": "none (refresh 2026-12)", "oil": {}, "gas": {},
                "by_bench": {"WCB_1": {"method": "none (refresh 2026-12)", "oil": {"eur_factor_median": 1.0}, "gas": {"eur_factor_median": 1.0}}}},
    "calendar_factor": {"oil": {"F": [0.9] * 48}, "gas": {"F": [0.95] * 48},
                        "by_bench": {"WCB_1": {"oil": {"F": [0.9] * 48}, "gas": {"F": [0.95] * 48}}}},
    "disclosure": {
        "selection": {"decision": "D121", "rules": "same bench > distance"},
        "by_bench": {"WCB_1": {"selection": {"decision": "D121", "rules": "same bench > distance"}}},
        "calibration_26": {"name": "refresh_2026_12", "decided": "2026-12-22", "pair": "quote with F(k)", "gas_proximity_exponent": 0.5,
                           "factors": {"WCB_1": {"oil": {"factor": 1.05, "wells_12": 300, "wells_24": 200, "ratio_12": 1.04, "ratio_12_p5_p95": [0.98, 1.1],
                                                         "held_from_month": 36},
                                                 "gas": {"factor": 1.02, "wells_12": 300, "wells_24": 200, "ratio_12": 1.0, "ratio_12_p5_p95": [0.95, 1.06],
                                                         "held_from_month": 24}}}},
        "calendar_factor_paired_26": {"by_bench": {"WCB_1": {"oil": {"Fk12_pair": 0.88, "Fk24_pair": 0.9}, "gas": {"Fk12_pair": 0.95, "Fk24_pair": 0.97}}}},
        "store_26": {"location_set_id": 7, "density": {"sticks_dropped": 12}},
        "proximity": {"table_ref": "D150 delaware F_rule", "gas_exponent": 0.5, "counts": {"level_unexposed": 3, "no_forecast_precedent": 1}},
    },
}
OLD = {"haircut": {"oil": {}, "gas": {}}, "disclosure": {"hindcast_bias": {}, "radius_ranges": {}}}


def test_a_refresh_run_has_no_bias_table_and_no_radius_ranges():
    assert box.is_refresh(RUN) and not box.is_refresh(OLD)
    assert box.disclosure_rows(RUN) == [] and box.radius_ranges(RUN) == []


def test_the_refresh_block_states_the_method_and_every_bench_factor():
    r = box.refresh_block(RUN)
    assert box.refresh_block(OLD) is None
    assert r["location_set_id"] == 7 and r["gas_proximity_exponent"] == 0.5 and "one calibration per bench" in r["statement"]
    oil = next(c for c in r["calibration"] if c["stream"] == "oil")
    assert (oil["bench"], oil["factor"], oil["wells_12"], oil["ratio_12_low"], oil["fk24_pair"]) == ("WCB_1", 1.05, 300, 0.98, 0.9)
    assert [c["stream"] for c in box.calibration_rows(RUN, ["WCB_1"])] == ["oil", "gas"] and box.calibration_rows(RUN, ["WCC"]) == []


def test_a_group_of_a_refresh_run_is_calibrated_never_validated():
    g = box.group_blocks(RUN, {"WCB_1"})[0]
    assert g["tier"] == "calibrated" and g["disclosure"] == [] and len(g["calibration"]) == 2
    assert box.tier_block({})["tier"] == "validated"                  # earlier runs unchanged


def test_proximity_words_carry_no_level_on_a_refresh_run():
    assert "1.0" in box.prox_outcome_text("level_unexposed", RUN) and "level (no parent" in box.prox_outcome_text("level_unexposed", OLD)
    assert box.prox_outcome_text("no_forecast_precedent", RUN) == box.PROX_OUTCOME_TEXT["no_forecast_precedent"]
    p = box.proximity_block(RUN)
    assert p["level_applied"] is False and p["gas_exponent"] == 0.5 and p["counts"]["no_forecast_precedent"] == 1


def test_the_eur_chain_carries_the_calibration():
    s = {"eur_raw": 500000.0, "lateral_mult": 10.0, "eur_haircut": 1.0, "prox_factor": 0.8, "calibration": 0.95, "eur": 500000.0 * 0.8 * 0.95}
    c = build_chain(s, 10000.0)
    assert c["calibration"] == 0.95 and c["check"]
    assert build_chain({**s, "calibration": None, "eur": 400000.0}, 10000.0)["check"]          # before sql/83: no column, factor 1
    assert not build_chain({**s, "calibration": None}, 10000.0)["check"]


def test_the_novi_vintage_banner_is_for_runs_on_novi_sticks_only():
    novi = {"report_version": "2026Q3", "disclosure": {"proximity": {}}}
    assert box.stale_vintage(novi, ["2026Q4"]) and not box.stale_vintage(novi, ["2026Q3", "2026Q4"])
    step23_on_box_sticks = {"report_version": "2026Q3", "disclosure": {"proximity": {"box_sticks": {}}}}
    assert not box.stale_vintage(step23_on_box_sticks, ["2026Q4"])
    assert not box.stale_vintage({**RUN, "report_version": "2026Q3"}, ["2026Q4"])      # a refresh run is on BOX sticks
