import math

import cadquery as cq
import pytest

from app.manufacturing.cnc.operations import interpret_part_features
from app.manufacturing.cnc.timing import (
    estimate_cnc_machining_time,
    estimate_cnc_time_from_shape,
    estimate_cnc_time_from_step,
    validate_machining_time_settings,
    validate_material,
)


def _drilled_plate():
    plate = cq.Workplane("XY").box(60, 40, 10)
    hole = cq.Workplane("XY").cylinder(12, 4)
    return plate.cut(hole).val()


def test_drilled_plate_time_breakdown_is_consistent():
    part = _drilled_plate()
    result = estimate_cnc_time_from_shape(part)

    assert result["estimation_mode"] == "preliminary_heuristic"
    assert result["material"]["key"] == "aluminum_6061"
    assert result["setup_summary"]["setup_count"] == 1
    assert result["setup_summary"]["distinct_tool_count"] == 2

    tb = result["time_breakdown"]
    assert tb["feature_cutting_time_sec"] > 0
    assert tb["facing_time_sec"] > 0
    assert tb["bulk_roughing_time_sec"] > 0

    assert math.isclose(
        tb["total_cutting_time_sec"],
        tb["feature_cutting_time_sec"]
        + tb["facing_time_sec"]
        + tb["bulk_roughing_time_sec"],
        abs_tol=0.05,
    )
    assert math.isclose(
        tb["cycle_time_per_part_sec"],
        tb["total_cutting_time_sec"]
        + tb["rapid_and_positioning_time_sec"]
        + tb["tool_change_time_sec"],
        abs_tol=0.05,
    )
    assert math.isclose(
        tb["total_time_with_setup_sec"],
        tb["cycle_time_per_part_sec"] + tb["setup_time_sec"],
        abs_tol=0.05,
    )

    low, high = result["uncertainty_range"]["cycle_time_per_part_sec_range"]
    assert low < tb["cycle_time_per_part_sec"] < high


def test_material_machinability_scales_cutting_time_but_not_setup():
    part = _drilled_plate()

    alu = estimate_cnc_time_from_shape(part, material="aluminum_6061")
    steel = estimate_cnc_time_from_shape(part, material="stainless_steel_304")

    assert (
        steel["time_breakdown"]["total_cutting_time_sec"]
        > alu["time_breakdown"]["total_cutting_time_sec"]
    )
    assert (
        steel["time_breakdown"]["cycle_time_per_part_sec"]
        > alu["time_breakdown"]["cycle_time_per_part_sec"]
    )
    assert (
        steel["time_breakdown"]["setup_time_sec"]
        == alu["time_breakdown"]["setup_time_sec"]
    )


def test_multi_axis_part_increases_setup_count_and_setup_time():
    single_axis = _drilled_plate()

    base = cq.Workplane("XY").box(80, 50, 20)
    through_x = (
        cq.Workplane("XY").cylinder(82, 4).rotate((0, 0, 0), (0, 1, 0), 90)
    )
    blind_y = (
        cq.Workplane("XY")
        .cylinder(10, 3)
        .rotate((0, 0, 0), (1, 0, 0), 90)
        .translate((0, 20, 0))
    )
    boss_z = cq.Workplane("XY").cylinder(8, 6).translate((20, 0, 14))
    multi_axis = base.cut(through_x).cut(blind_y).union(boss_z).val()

    res_single = estimate_cnc_time_from_shape(single_axis)
    res_multi = estimate_cnc_time_from_shape(multi_axis)

    assert res_single["setup_summary"]["setup_count"] == 1
    assert res_multi["setup_summary"]["setup_count"] == 3
    assert (
        res_multi["time_breakdown"]["setup_time_sec"]
        > res_single["time_breakdown"]["setup_time_sec"]
    )


def test_tool_change_count_deduplicates_identical_drill_diameters():
    plate = cq.Workplane("XY").box(80, 40, 10)

    same_holes = (
        plate.cut(cq.Workplane("XY").cylinder(12, 4).translate((-15, 0, 0)))
        .cut(cq.Workplane("XY").cylinder(12, 4).translate((15, 0, 0)))
        .val()
    )
    diff_holes = (
        plate.cut(cq.Workplane("XY").cylinder(12, 3).translate((-15, 0, 0)))
        .cut(cq.Workplane("XY").cylinder(12, 5).translate((15, 0, 0)))
        .val()
    )

    res_same = estimate_cnc_time_from_shape(same_holes)
    res_diff = estimate_cnc_time_from_shape(diff_holes)

    assert res_same["setup_summary"]["distinct_tool_count"] == 2
    assert res_diff["setup_summary"]["distinct_tool_count"] == 3


def test_blind_flat_bottom_and_deep_hole_add_expected_time():
    block = cq.Workplane("XY").box(40, 30, 30)
    # Blind flat-bottom hole: D=4mm, depth=20mm -> L/D = 5.0 (> 3.0 deep)
    blind_deep = cq.Workplane("XY").cylinder(20, 2).translate((0, 0, 5))
    part = block.cut(blind_deep).val()

    result = estimate_cnc_time_from_shape(part)
    feat_est = result["feature_estimates"][0]

    assert feat_est["secondary_time_sec"] > 0
    assert any("peck-drilling" in note.lower() for note in feat_est["notes"])


def test_counterbored_hole_uses_paired_pilot_for_annular_volume():
    part = (
        cq.Workplane("XY")
        .box(40, 30, 15)
        .faces(">Z")
        .workplane()
        .cboreHole(6, 12, 5)
        .val()
    )

    result = estimate_cnc_time_from_shape(part)
    by_op = {f["primary_operation"]: f for f in result["feature_estimates"]}

    assert "counterboring" in by_op
    assert "drilling" in by_op
    # Annular volume: pi * (6^2 - 3^2) * 5 / 1000 = 0.424 cm3
    assert math.isclose(
        by_op["counterboring"]["estimated_removed_volume_cm3"],
        0.424,
        abs_tol=0.01,
    )
    assert result["setup_summary"]["distinct_tool_count"] == 3


def test_coaxial_stepped_shaft_uses_turning_without_facing():
    base = cq.Workplane("XY").cylinder(20, 10)
    step = cq.Workplane("XY").cylinder(15, 6).translate((0, 0, 17.5))
    shaft = base.union(step).val()

    result = estimate_cnc_time_from_shape(shaft)

    assert result["stock_and_bulk_summary"]["has_bulk_milling"] is False
    assert result["time_breakdown"]["facing_time_sec"] == 0.0
    assert result["time_breakdown"]["feature_cutting_time_sec"] > 0


def test_missing_part_volume_widens_uncertainty_gracefully():
    part = _drilled_plate()
    interpretation = interpret_part_features(part)

    result = estimate_cnc_machining_time(interpretation, part_geometry=None)

    assert result["stock_and_bulk_summary"]["part_volume_cm3"] is None
    assert result["stock_and_bulk_summary"]["net_bulk_removed_cm3"] is None
    assert result["time_breakdown"]["bulk_roughing_time_sec"] == 0.0
    assert result["uncertainty_range"]["high_factor"] > 1.35
    assert any("solid volume" in u.lower() for u in result["uncertainties"])


def test_manual_review_feature_widens_uncertainty_range():
    interpretation = {
        "part_summary": {
            "dimensions_mm": {"x": 40.0, "y": 30.0, "z": 10.0},
            "distinct_axis_count": 1,
            "is_coaxial_part": False,
        },
        "interpreted_features": [
            {
                "feature_id": "cyl_1",
                "manufacturing_interpretation": {
                    "feature_family": "unclassified_cylinder",
                    "feature_type": "unclassified_cylindrical_feature",
                    "milling_vs_turning": "uncertain",
                    "drilling_assessment": "uncertain",
                    "boring_assessment": "uncertain",
                },
                "operations": {
                    "primary_operation": "manual_review_required",
                    "secondary_operations": [],
                },
                "geometry_for_next_stage": {
                    "radius_mm": 4.0,
                    "diameter_mm": 8.0,
                    "axial_length_mm": 10.0,
                    "length_to_diameter_ratio": 1.25,
                    "angular_span_deg": None,
                },
                "confidence": {"level": "low", "score": 0.3},
            }
        ],
        "part_uncertainties": [],
    }

    result = estimate_cnc_machining_time(interpretation)
    feat = result["feature_estimates"][0]

    assert feat["requires_manual_review"] is True
    assert feat["total_time_sec"] == 0.0
    assert result["uncertainty_range"]["high_factor"] >= 1.65


def test_estimate_cnc_time_from_step_roundtrip_and_errors(tmp_path):
    step_file = tmp_path / "plate.step"
    cq.exporters.export(_drilled_plate(), str(step_file))

    result = estimate_cnc_time_from_step(str(step_file), material="mild_steel")

    assert result["file_name"] == "plate.step"
    assert result["material"]["key"] == "mild_steel"
    assert result["time_breakdown"]["cycle_time_per_part_sec"] > 0

    with pytest.raises(FileNotFoundError):
        estimate_cnc_time_from_step(str(tmp_path / "missing.step"))

    with pytest.raises(ValueError, match="STEP"):
        estimate_cnc_time_from_step(str(tmp_path / "model.stl"))


@pytest.mark.parametrize("bad_material", ["", "titanium_unobtainium", 123])
def test_validate_material_rejects_invalid_inputs(bad_material):
    with pytest.raises(ValueError):
        validate_material(bad_material)


@pytest.mark.parametrize(
    "bad_settings",
    [
        {"unknown_key": 1.0},
        {"tool_change_time_sec": True},
        {"setup_time_per_orientation_min": -5.0},
        {"base_milling_mrr_cm3_per_min": 0.0},
        {"base_drill_feed_mm_per_min": float("nan")},
        {"uncertainty_low_factor": 1.2},
        {"uncertainty_high_factor": 0.9},
    ],
)
def test_validate_machining_time_settings_rejects_invalid_values(bad_settings):
    with pytest.raises(ValueError):
        validate_machining_time_settings(bad_settings)


def test_hollow_turned_sleeve_uses_turning_without_rectangular_facing():
    sleeve = (
        cq.Workplane("XY")
        .cylinder(20, 15)
        .union(cq.Workplane("XY").cylinder(15, 10).translate((0, 0, 17.5)))
        .cut(cq.Workplane("XY").cylinder(50, 4))
        .val()
    )

    result = estimate_cnc_time_from_shape(sleeve)
    assert result["stock_and_bulk_summary"]["has_bulk_milling"] is False
    assert result["time_breakdown"]["facing_time_sec"] == 0.0
    assert result["time_breakdown"]["feature_cutting_time_sec"] > 0
