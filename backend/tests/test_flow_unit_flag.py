"""The flow-unit screen (engineering_db sql/81, box.stick_screen_record) as erebor reads it: SQL shape only, DB-free."""

import pytest
from pydantic import ValidationError

from app import box_locations as bl
from app.api import highgrade as hg
from app.api import select as sel
from app.api.highgrade import HighgradeFilters


def test_the_flag_is_one_join_keyed_on_the_stick_and_its_basin():
    j = bl.box_joins("w", bench="w.formation_blueox")
    assert "LEFT JOIN box.stick_screen_record ff ON ff.location_id = w.stick_id AND ff.basin = w.basin" in j
    assert j.count("stick_screen_record") == 1


def test_the_flag_shows_only_on_sticks_that_still_count_as_inventory_never_on_pdp():
    s = bl.flow_sql("w")
    assert "w.category <> 'PDP'" in s and "COALESCE(w.recon_status, 'open') IN ('open', 'permitted', 'pending')" in s
    assert s.endswith("THEN ff.choice END)")
    assert bl.FLOW_CHOICES == ("row", "either", "reviewer")


def test_tiles_carry_the_flag_small_and_selection_adds_the_reason():
    t = bl.tile_columns("w")
    assert " AS flow," in t and "round(ff.laterals_over::numeric, 1)::float8 END AS flow_over" in t
    assert "array_to_string(ff.alternate_benches, '/') END AS flow_alt" in t and "flow_reason" not in t
    assert "ff.reason END AS flow_reason" in bl.selection_columns("w", with_econ=False)
    assert {"flow", "flow_over", "flow_alt", "flow_reason"} <= set(sel.STICK_KEYS)


def test_a_flagged_stick_keeps_its_class_and_its_values():
    # the screen is not a coverage class and touches no EUR / econ expression
    assert "ff." not in bl.map_coverage_sql("w")
    cols = bl.selection_columns("w", with_econ=True)
    assert "bso.eur AS oil_eur" in cols and "be.pv10_mm AS econ_pv10" in cols


def test_highgrade_screens_on_the_flag_only_when_asked():
    assert hg.build_filters(HighgradeFilters(), econ=False) == ([], {}, [])
    hide, params, exp = hg.build_filters(HighgradeFilters(flow="hide"), econ=False)
    assert hide == [f"{bl.flow_sql('el')} IS NULL"] and params == {} and exp == []
    only, _, _ = hg.build_filters(HighgradeFilters(flow="only"), econ=False)
    assert only == [f"{bl.flow_sql('el')} IS NOT NULL"]
    with pytest.raises(ValidationError):
        HighgradeFilters(flow="drop")


def test_highgrade_pads_report_flagged_locations_and_oil_beside_the_whole():
    sql = hg.pads_sql("oil_eur", "sum", "", econ=False)
    assert "AS n_flow" in sql and "AS flow_oil_eur" in sql and "AS pad_oil_eur" in sql
    assert "'flow_counts'" in sql and "'flagged_oil_eur'" in sql
    assert f"sum(bso.eur) FILTER (WHERE {bl.flow_sql('el')} IS NOT NULL AND bp.coverage IN {bl.FORECAST_IN_SQL}) AS flow_oil_eur" in sql
