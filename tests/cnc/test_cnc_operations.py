import math

import cadquery as cq
import pytest

from app.manufacturing.cnc.features import analyze_cylindrical_candidate
from app.manufacturing.cnc.operations import (
    interpret_cylindrical_feature,
    interpret_part_features,
    interpret_step_features,
    validate_interpretation_config,
)


def _single_cylinder_interpretation(shape, config=None):
    cyl_faces = [f for f in shape.Faces() if f.geomType() == "CYLINDER"]
    assert len(cyl_faces) == 1
    candidate = analyze_cylindrical_candidate(shape, cyl_faces[0])
    return interpret_cylindrical_feature(candidate, config=config)


def test_standard_through_hole_interpretation():
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = cq.Workplane("XY").cylinder(12, 4)
    part = block.cut(hole).val()

    result = _single_cylinder_interpretation(part)

    assert result["geometric_classification"] == "through_hole_candidate"
    interp = result["manufacturing_interpretation"]
    assert interp["feature_family"] == "hole"
    assert interp["feature_type"] == "through_hole"
    assert interp["drilling_assessment"] == "primary"
    assert interp["boring_assessment"] == "conditional_on_tolerance"

    assert result["operations"]["primary_operation"] == "drilling"
    assert "boring" in result["operations"]["candidate_operations"]

    geom = result["geometry_for_next_stage"]
    assert math.isclose(geom["diameter_mm"], 8.0, abs_tol=0.01)
    assert math.isclose(geom["axial_length_mm"], 10.0, abs_tol=0.01)
    assert math.isclose(geom["length_to_diameter_ratio"], 1.25, abs_tol=0.01)
    assert geom["axis_label"] == "Z"
    assert geom["bottom_type"] == "open_through"
    assert geom["is_full_cylinder"] is True
    assert result["confidence"]["level"] == "high"


def test_blind_hole_flat_bottom_interpretation():
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = cq.Workplane("XY").cylinder(6, 4).translate((0, 0, 2))
    part = block.cut(hole).val()

    result = _single_cylinder_interpretation(part)

    assert result["geometric_classification"] == "blind_hole_candidate"
    interp = result["manufacturing_interpretation"]
    assert interp["feature_type"] == "blind_hole"
    assert interp["drilling_assessment"] == "primary"

    ops = result["operations"]
    assert ops["primary_operation"] == "drilling"
    assert "flat_bottom_end_milling" in ops["secondary_operations"]

    geom = result["geometry_for_next_stage"]
    assert math.isclose(geom["axial_length_mm"], 6.0, abs_tol=0.01)
    assert geom["bottom_type"] == "flat_planar"
    assert any("flat planar bottom" in u.lower() for u in result["uncertainties"])


def test_deep_and_extreme_ld_hole_interpretation():
    block = cq.Workplane("XY").box(30, 30, 40)
    # Diameter 4 mm through-hole in 40 mm block -> L/D = 10.0 (> 3.0 deep, > 8.0 extreme)
    hole = cq.Workplane("XY").cylinder(42, 2)
    part = block.cut(hole).val()

    result = _single_cylinder_interpretation(part)
    geom = result["geometry_for_next_stage"]

    assert math.isclose(geom["diameter_mm"], 4.0, abs_tol=0.01)
    assert math.isclose(geom["length_to_diameter_ratio"], 10.0, abs_tol=0.05)
    assert any("peck drilling" in u.lower() for u in result["uncertainties"])
    assert any("aspect ratio" in f.lower() for f in result["confidence"]["factors"])
    assert result["confidence"]["score"] == 0.75


def test_large_diameter_through_hole_requires_boring():
    block = cq.Workplane("XY").box(80, 80, 15)
    # Diameter 36 mm > default 25 mm drill limit
    hole = cq.Workplane("XY").cylinder(20, 18)
    part = block.cut(hole).val()

    result = _single_cylinder_interpretation(part)
    interp = result["manufacturing_interpretation"]
    ops = result["operations"]

    assert interp["drilling_assessment"] == "pilot_or_pre_drill"
    assert interp["boring_assessment"] == "recommended_for_size"
    assert ops["primary_operation"] == "boring"
    assert "helical_milling" in ops["candidate_operations"]


def test_large_diameter_blind_hole_interpretation():
    block = cq.Workplane("XY").box(80, 80, 20)
    # Diameter 34 mm blind flat-bottom hole
    hole = cq.Workplane("XY").cylinder(10, 17).translate((0, 0, 5))
    part = block.cut(hole).val()

    result = _single_cylinder_interpretation(part)
    interp = result["manufacturing_interpretation"]
    ops = result["operations"]

    assert interp["feature_type"] == "blind_hole"
    assert interp["drilling_assessment"] == "pilot_or_pre_drill"
    assert interp["boring_assessment"] == "recommended_for_size"
    assert ops["primary_operation"] == "helical_milling"
    assert "boring" in ops["candidate_operations"]


def test_prismatic_boss_prefers_milling():
    block = cq.Workplane("XY").box(40, 30, 10)
    boss = cq.Workplane("XY").cylinder(8, 6).translate((0, 0, 9))
    part = block.union(boss).val()

    result = _single_cylinder_interpretation(part)
    interp = result["manufacturing_interpretation"]

    assert result["geometric_classification"] == "boss_candidate"
    assert interp["feature_family"] == "boss"
    assert interp["milling_vs_turning"] == "milling"
    assert result["operations"]["primary_operation"] == "profile_milling"
    assert result["geometry_for_next_stage"]["bottom_type"] == "not_applicable"


def test_coaxial_stepped_shaft_prefers_turning():
    base_cyl = cq.Workplane("XY").cylinder(20, 10)
    step_cyl = cq.Workplane("XY").cylinder(15, 6).translate((0, 0, 17.5))
    shaft = base_cyl.union(step_cyl).val()

    interpreted = interpret_part_features(shaft)

    assert interpreted["part_summary"]["is_coaxial_part"] is True
    assert interpreted["part_summary"]["multi_setup_required"] is False
    assert interpreted["part_summary"]["cylindrical_feature_count"] == 2
    assert interpreted["operation_summary"]["turning_candidate_count"] == 2

    for feat in interpreted["interpreted_features"]:
        assert feat["manufacturing_interpretation"]["milling_vs_turning"] == "turning"
        assert feat["operations"]["primary_operation"] == "turning"


def test_partial_cylinder_fillet_not_interpreted_as_drilled_hole():
    # Synthetic partial cylindrical boundary (90-degree arc) classified as
    # through_hole_candidate by local topology alone.
    radius = 5.0
    quarter_arc_length = 0.25 * 2.0 * math.pi * radius
    candidate = {
        "orientation": "TopAbs_REVERSED",
        "classification": "through_hole_candidate",
        "radius": radius,
        "diameter": radius * 2.0,
        "axial_evidence": {"cylinder_length": 10.0},
        "boundaries": [
            {
                "projection": 0.0,
                "center": {"x": 0.0, "y": 0.0, "z": 0.0},
                "radius": radius,
                "diameter": radius * 2.0,
                "length": quarter_arc_length,
            },
            {
                "projection": 10.0,
                "center": {"x": 0.0, "y": 0.0, "z": 10.0},
                "radius": radius,
                "diameter": radius * 2.0,
                "length": quarter_arc_length,
            },
        ],
        "adjacency": {"planar_faces": [], "planar_face_count": 2},
    }

    result = interpret_cylindrical_feature(candidate)

    assert result["geometry_for_next_stage"]["is_full_cylinder"] is False
    assert math.isclose(
        result["geometry_for_next_stage"]["angular_span_deg"], 90.0, abs_tol=0.5
    )
    assert result["operations"]["primary_operation"] != "drilling"
    assert result["operations"]["primary_operation"] == "contour_milling"
    assert result["confidence"]["level"] == "low"


def test_unclassified_feature_returns_low_confidence_and_uncertainties():
    candidate = {
        "orientation": "TopAbs_REVERSED",
        "classification": "unclassified_cylindrical_feature",
        "radius": 4.0,
        "diameter": 8.0,
        "axial_evidence": {"cylinder_length": 12.0},
        "boundaries": [],
        "adjacency": {"planar_faces": [], "planar_face_count": 1},
    }

    result = interpret_cylindrical_feature(candidate)

    assert result["operations"]["primary_operation"] == "manual_review_required"
    assert result["confidence"]["level"] == "low"
    assert result["uncertainties"]


def test_mixed_axis_part_interpretation_and_operation_summary():
    base = cq.Workplane("XY").box(80, 50, 20)
    through_x = (
        cq.Workplane("XY")
        .cylinder(82, 4)
        .rotate((0, 0, 0), (0, 1, 0), 90)
    )
    blind_y = (
        cq.Workplane("XY")
        .cylinder(10, 3)
        .rotate((0, 0, 0), (1, 0, 0), 90)
        .translate((0, 20, 0))
    )
    boss_z = cq.Workplane("XY").cylinder(8, 6).translate((20, 0, 14))

    part = base.cut(through_x).cut(blind_y).union(boss_z).val()

    result = interpret_part_features(part)
    summary = result["part_summary"]
    op_summary = result["operation_summary"]

    assert summary["cylindrical_feature_count"] == 3
    assert summary["multi_setup_required"] is True
    assert summary["is_coaxial_part"] is False
    assert set(summary["distinct_axis_labels"]) == {"X", "Y", "Z"}

    assert op_summary["drilling_candidate_count"] == 2
    assert op_summary["milling_boss_count"] == 1
    assert op_summary["primary_operation_counts"] == {
        "drilling": 2,
        "profile_milling": 1,
    }
    assert any("distinct axis" in u.lower() for u in result["part_uncertainties"])


def test_part_with_non_cylindrical_curved_faces_flags_uncertainty():
    # Sphere geometry has non-planar, non-cylindrical faces (other_face_count > 0)
    part = cq.Workplane("XY").sphere(10).val()

    result = interpret_part_features(part)

    assert result["part_summary"]["cylindrical_feature_count"] == 0
    assert result["part_summary"]["other_face_count"] > 0
    assert any("non-planar" in u.lower() for u in result["part_uncertainties"])


def test_filleted_box_partial_cylinders_not_misinterpreted_as_holes_or_bosses():
    part = (
        cq.Workplane("XY")
        .box(40, 30, 10)
        .faces(">Z")
        .edges()
        .fillet(2.0)
        .val()
    )

    result = interpret_part_features(part)

    assert result["part_summary"]["cylindrical_feature_count"] == 4
    assert result["operation_summary"]["milling_boss_count"] == 0
    assert result["operation_summary"]["drilling_candidate_count"] == 0
    for feat in result["interpreted_features"]:
        assert feat["geometry_for_next_stage"]["is_full_cylinder"] is False
        assert math.isclose(
            feat["geometry_for_next_stage"]["angular_span_deg"],
            90.0,
            abs_tol=1.0,
        )
        assert feat["manufacturing_interpretation"]["feature_family"] in {
            "curved_external_surface",
            "curved_internal_surface",
        }
        assert feat["operations"]["primary_operation"] != "drilling"
        assert feat["confidence"]["level"] == "low"


def test_interpret_step_features_roundtrip_and_errors(tmp_path):
    step_file = tmp_path / "drilled_plate.step"
    plate = cq.Workplane("XY").box(50, 40, 12)
    hole = cq.Workplane("XY").cylinder(14, 5)
    cq.exporters.export(plate.cut(hole), str(step_file))

    result = interpret_step_features(str(step_file))

    assert result["file_name"] == "drilled_plate.step"
    assert result["part_summary"]["cylindrical_feature_count"] == 1
    assert (
        result["interpreted_features"][0]["operations"]["primary_operation"]
        == "drilling"
    )

    with pytest.raises(FileNotFoundError):
        interpret_step_features(str(tmp_path / "missing.step"))

    with pytest.raises(ValueError, match="STEP"):
        interpret_step_features(str(tmp_path / "model.stl"))


@pytest.mark.parametrize(
    "bad_config",
    [
        {"unknown_key": 1.0},
        {"max_standard_drill_diameter_mm": True},
        {"min_drill_diameter_mm": -1.0},
        {"min_drill_diameter_mm": 0.0},
        {"deep_hole_ld_ratio": float("nan")},
        {"max_standard_drill_diameter_mm": 1.0, "min_drill_diameter_mm": 2.0},
        {"circularity_tolerance": 1.5},
    ],
)
def test_interpretation_config_validation_rejects_invalid_values(bad_config):
    with pytest.raises(ValueError):
        validate_interpretation_config(bad_config)


@pytest.mark.parametrize(
    "double_chamfer",
    [False, True],
    ids=["single-chamfer", "double-chamfer"],
)
def test_chamfered_through_hole_interpretation(double_chamfer):
    selector = "%CIRCLE" if double_chamfer else ">Z and %CIRCLE"
    part = (
        cq.Workplane("XY")
        .box(40, 30, 10)
        .faces(">Z")
        .workplane()
        .hole(8)
        .edges(selector)
        .chamfer(1.0)
        .val()
    )

    result = interpret_part_features(part)
    assert result["part_summary"]["cylindrical_feature_count"] == 1
    feat = result["interpreted_features"][0]

    assert feat["manufacturing_interpretation"]["feature_type"] == "chamfered_through_hole"
    assert feat["operations"]["primary_operation"] == "drilling"
    assert "chamfering_or_countersinking" in feat["operations"]["secondary_operations"]
    assert feat["geometry_for_next_stage"]["bottom_type"] == "open_through"
    assert feat["confidence"]["level"] == "high"


def test_conical_bottom_blind_hole_interpretation():
    block = cq.Workplane("XY").box(40, 30, 12).val()
    cone = cq.Solid.makeCone(0.0, 4.0, 2.3).translate((0, 0, 1.0))
    cyl = cq.Solid.makeCylinder(4.0, 5.0).translate((0, 0, 3.3))
    part = block.cut(cyl).cut(cone)

    result = interpret_part_features(part)
    assert result["part_summary"]["cylindrical_feature_count"] == 1
    feat = result["interpreted_features"][0]

    assert feat["manufacturing_interpretation"]["feature_type"] == "conical_bottom_blind_hole"
    assert feat["geometry_for_next_stage"]["bottom_type"] == "conical"
    assert feat["operations"]["primary_operation"] == "drilling"
    assert "flat_bottom_end_milling" not in feat["operations"]["secondary_operations"]
    assert feat["confidence"]["level"] == "high"


def test_counterbored_hole_interpretation():
    part = (
        cq.Workplane("XY")
        .box(40, 30, 15)
        .faces(">Z")
        .workplane()
        .cboreHole(6, 12, 5)
        .val()
    )

    result = interpret_part_features(part)
    assert result["part_summary"]["cylindrical_feature_count"] == 2
    assert result["operation_summary"]["counterbore_count"] == 1
    assert result["operation_summary"]["drilling_candidate_count"] == 1

    by_diameter = {
        feat["geometry_for_next_stage"]["diameter_mm"]: feat
        for feat in result["interpreted_features"]
    }
    cbore = by_diameter[12.0]
    pilot = by_diameter[6.0]

    assert cbore["manufacturing_interpretation"]["feature_type"] == "counterbore"
    assert cbore["manufacturing_interpretation"]["paired_with_feature"] == pilot["feature_id"]
    assert cbore["operations"]["primary_operation"] == "counterboring"
    assert cbore["geometry_for_next_stage"]["bottom_type"] == "annular_shoulder"

    assert pilot["manufacturing_interpretation"]["feature_type"] == "through_hole"
    assert pilot["operations"]["primary_operation"] == "drilling"


def test_filleted_pocket_does_not_produce_false_holes_or_bosses():
    part = (
        cq.Workplane("XY")
        .box(50, 40, 15)
        .faces(">Z")
        .workplane()
        .rect(24, 16)
        .cutBlind(-6)
        .edges("|Z")
        .fillet(3.0)
        .val()
    )

    result = interpret_part_features(part)

    assert result["part_summary"]["cylindrical_feature_count"] == 8
    assert result["operation_summary"]["drilling_candidate_count"] == 0
    assert result["operation_summary"]["milling_boss_count"] == 0
    for feat in result["interpreted_features"]:
        assert feat["geometry_for_next_stage"]["is_full_cylinder"] is False
        assert feat["confidence"]["level"] == "low"
        assert feat["operations"]["primary_operation"] in {
            "profile_milling",
            "contour_milling",
        }


def test_intersecting_cross_holes_interpretation():
    part = (
        cq.Workplane("XY")
        .box(40, 30, 20)
        .faces(">Z")
        .workplane()
        .hole(8)
        .faces(">X")
        .workplane()
        .hole(6)
        .val()
    )

    result = interpret_part_features(part)

    assert result["part_summary"]["multi_setup_required"] is True
    assert result["operation_summary"]["intersecting_hole_count"] == 3
    for feat in result["interpreted_features"]:
        assert (
            feat["manufacturing_interpretation"]["feature_type"]
            == "intersecting_hole_segment"
        )
        assert feat["operations"]["primary_operation"] == "drilling"
        assert "cross_hole_deburring" in feat["operations"]["secondary_operations"]
        assert feat["confidence"]["level"] == "medium"


def test_countersunk_hole_interpretation():
    part = (
        cq.Workplane("XY")
        .box(40, 30, 10)
        .faces(">Z")
        .workplane()
        .cskHole(6, 12, 82)
        .val()
    )

    result = interpret_part_features(part)
    assert result["part_summary"]["cylindrical_feature_count"] == 1
    feat = result["interpreted_features"][0]

    assert feat["manufacturing_interpretation"]["feature_type"] == "chamfered_through_hole"
    assert feat["operations"]["primary_operation"] == "drilling"
    assert "chamfering_or_countersinking" in feat["operations"]["secondary_operations"]


def test_through_slot_ends_not_misclassified_as_drilled_holes():
    part = (
        cq.Workplane("XY")
        .box(50, 30, 10)
        .faces(">Z")
        .workplane()
        .slot2D(20, 8)
        .cutThruAll()
        .val()
    )

    result = interpret_part_features(part)
    assert result["part_summary"]["cylindrical_feature_count"] == 2
    assert result["operation_summary"]["drilling_candidate_count"] == 0
    for feat in result["interpreted_features"]:
        assert feat["geometry_for_next_stage"]["is_full_cylinder"] is False
        assert feat["operations"]["primary_operation"] != "drilling"


def test_angled_hole_axis_label_and_multi_setup():
    block = cq.Workplane("XY").box(50, 40, 20)
    z_hole = cq.Workplane("XY").cylinder(24, 3).translate((-12, 0, 0))
    angled_hole = (
        cq.Workplane("XY")
        .cylinder(40, 4)
        .rotate((0, 0, 0), (0, 1, 0), 45)
        .translate((10, 0, 0))
    )
    part = block.cut(z_hole).cut(angled_hole).val()

    result = interpret_part_features(part)
    assert result["part_summary"]["multi_setup_required"] is True
    assert "angled" in result["part_summary"]["distinct_axis_labels"]
    assert "Z" in result["part_summary"]["distinct_axis_labels"]
