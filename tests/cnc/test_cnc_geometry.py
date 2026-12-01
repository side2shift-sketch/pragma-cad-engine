
import cadquery as cq
import pytest

from app.manufacturing.cnc.geometry import analyze_step_file


def create_test_step(path):
    shape = cq.Workplane("XY").box(40, 20, 10)
    cq.exporters.export(shape, str(path))


def test_step_geometry_analysis(tmp_path):
    step_file = tmp_path / "test_cube.step"
    create_test_step(step_file)

    result = analyze_step_file(str(step_file))

    assert result["valid"] is True
    assert result["solid_count"] == 1

    assert result["dimensions_mm"]["x"] == 40.0
    assert result["dimensions_mm"]["y"] == 20.0
    assert result["dimensions_mm"]["z"] == 10.0

    assert result["volume_mm3"] == 8000.0
    assert result["surface_area_mm2"] == 2800.0

    assert result["topology"]["face_count"] == 6
    assert result["topology"]["edge_count"] == 12
    assert result["topology"]["vertex_count"] == 8

    assert result["topology"]["planar_face_count"] == 6
    assert result["topology"]["cylindrical_face_count"] == 0
    assert result["topology"]["other_face_count"] == 0

    assert result["cylindrical_features"] == []


def test_missing_file():
    with pytest.raises(FileNotFoundError):
        analyze_step_file("nonexistent.step")


def test_unsupported_file():
    with pytest.raises(ValueError):
        analyze_step_file("model.stl")


def test_cylindrical_geometry_analysis(tmp_path):
    step_file = tmp_path / "test_cylinder.step"

    cylinder = cq.Workplane("XY").cylinder(20, 5)
    cq.exporters.export(cylinder, str(step_file))

    result = analyze_step_file(str(step_file))

    assert result["valid"] is True
    assert result["solid_count"] == 1

    assert result["dimensions_mm"]["z"] == 20.0

    assert result["topology"]["cylindrical_face_count"] >= 1
    assert result["topology"]["planar_face_count"] >= 2

    assert result["volume_mm3"] > 0
    assert result["surface_area_mm2"] > 0

    features = result["cylindrical_features"]

    assert len(features) >= 1
    assert features[0]["radius_mm"] == 5.0
    assert features[0]["diameter_mm"] == 10.0
    assert features[0]["axial_length_mm"] == 20.0


def test_drilled_block_cylindrical_feature_extraction(tmp_path):
    step_file = tmp_path / "drilled_block.step"

    block = cq.Workplane("XY").box(40, 30, 10)
    hole = cq.Workplane("XY").cylinder(12, 4)

    drilled_part = block.cut(hole)
    cq.exporters.export(drilled_part, str(step_file))

    result = analyze_step_file(str(step_file))

    assert result["valid"] is True
    assert result["solid_count"] == 1

    features = result["cylindrical_features"]

    assert len(features) >= 1
    assert any(f["radius_mm"] == 4.0 for f in features)
    assert any(f["diameter_mm"] == 8.0 for f in features)
    assert any(f["axial_length_mm"] == 10.0 for f in features)

    print("\nDetected cylindrical features:")
    for feature in features:
        print(feature)

def test_multiple_holes_and_boss_classification(tmp_path):
    step_file = tmp_path / "multi_feature_part.step"

    # Base block
    block = cq.Workplane("XY").box(50, 40, 10)

    # Two through-holes
    hole_1 = (
        cq.Workplane("XY")
        .cylinder(12, 3)
        .translate((-10, 0, 0))
    )

    hole_2 = (
        cq.Workplane("XY")
        .cylinder(12, 5)
        .translate((10, 0, 0))
    )

    # External cylindrical boss
    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((0, 10, 9))
    )

    part = block.cut(hole_1).cut(hole_2).union(boss)

    cq.exporters.export(part, str(step_file))

    result = analyze_step_file(str(step_file))

    assert result["valid"] is True
    assert result["solid_count"] == 1

    features = result["cylindrical_features"]

    assert len(features) == 3

    internal_features = [
        f for f in features
        if f["candidate_classification"]
        == "internal_cylindrical_candidate"
    ]

    assert len(internal_features) == 2

    internal_radii = sorted(
        f["radius_mm"] for f in internal_features
    )

    assert internal_radii == [3.0, 5.0]

    external_features = [
        f for f in features
        if f["candidate_classification"]
        == "external_cylindrical_candidate"
    ]

    assert len(external_features) == 1
    assert external_features[0]["radius_mm"] == 6.0

    print("\nMulti-feature classification results:")
    for feature in features:
        print(
            feature["radius_mm"],
            feature["candidate_classification"],
            feature["orientation"],
        )
