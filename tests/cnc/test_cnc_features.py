from collections import Counter
import math

import cadquery as cq
import pytest

from app.manufacturing.cnc.features import analyze_cylindrical_candidate


def create_through_hole():
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = cq.Workplane("XY").cylinder(12, 4)
    return block.cut(hole).val()


def create_blind_hole():
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = cq.Workplane("XY").cylinder(6, 4).translate((0, 0, 2))
    return block.cut(hole).val()


def create_boss():
    block = cq.Workplane("XY").box(40, 30, 10)
    boss = cq.Workplane("XY").cylinder(8, 6).translate((0, 0, 9))
    return block.union(boss).val()


def create_offset_through_hole():
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = cq.Workplane("XY").cylinder(12, 4).translate((7, 5, 0))
    return block.cut(hole).val()


def create_offset_blind_hole():
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = cq.Workplane("XY").cylinder(6, 4).translate((7, 5, 2))
    return block.cut(hole).val()


def create_offset_boss():
    block = cq.Workplane("XY").box(40, 30, 10)
    boss = cq.Workplane("XY").cylinder(8, 6).translate((8, -5, 9))
    return block.union(boss).val()


def create_rotated_through_hole():
    shape = create_through_hole()
    return shape.rotate((0, 0, 0), (0, 1, 0), 90)


def create_rotated_blind_hole():
    shape = create_blind_hole()
    return shape.rotate((0, 0, 0), (1, 0, 0), 90)


def create_rotated_boss():
    shape = create_boss()
    return shape.rotate((0, 0, 0), (0, 1, 0), 90)


TEST_CASES = [
    ("basic through-hole", create_through_hole, "through_hole_candidate"),
    ("basic blind-hole", create_blind_hole, "blind_hole_candidate"),
    ("basic boss", create_boss, "boss_candidate"),
    ("offset through-hole", create_offset_through_hole, "through_hole_candidate"),
    ("offset blind-hole", create_offset_blind_hole, "blind_hole_candidate"),
    ("offset boss", create_offset_boss, "boss_candidate"),
    ("rotated through-hole", create_rotated_through_hole, "through_hole_candidate"),
    ("rotated blind-hole", create_rotated_blind_hole, "blind_hole_candidate"),
    ("rotated boss", create_rotated_boss, "boss_candidate"),
]


@pytest.mark.parametrize(
    "model_name,model_factory,expected_classification",
    TEST_CASES,
    ids=[case[0] for case in TEST_CASES],
)
def test_cylindrical_feature_classification(
    model_name,
    model_factory,
    expected_classification,
):
    shape = model_factory()
    cylindrical_faces = [
        face for face in shape.Faces() if face.geomType() == "CYLINDER"
    ]
    assert cylindrical_faces, f"{model_name}: no cylindrical face detected"

    results = [analyze_cylindrical_candidate(shape, face) for face in cylindrical_faces]
    classifications = [result["classification"] for result in results]
    assert expected_classification in classifications, (
        f"{model_name}: expected {expected_classification}, got {classifications}"
    )

    matching_results = [
        result for result in results if result["classification"] == expected_classification
    ]
    assert matching_results
    for result in matching_results:
        assert len(result["boundaries"]) == 2
        for boundary in result["boundaries"]:
            assert boundary["radius"] > 0
            assert boundary["diameter"] > 0
            assert boundary["length"] > 0


def test_mixed_feature_classification():
    base = cq.Workplane("XY").box(80, 50, 10)
    through_hole = cq.Workplane("XY").cylinder(12, 4).translate((-20, 0, 0))
    blind_hole = cq.Workplane("XY").cylinder(6, 3).translate((0, 0, 2))
    base = base.cut(through_hole).cut(blind_hole)
    boss = cq.Workplane("XY").cylinder(8, 6).translate((20, 0, 9))
    part = base.union(boss).val()

    cylindrical_faces = [f for f in part.Faces() if f.geomType() == "CYLINDER"]
    assert len(cylindrical_faces) == 3

    results_by_radius = {
        round(res["radius"], 3): res["classification"]
        for res in (analyze_cylindrical_candidate(part, f) for f in cylindrical_faces)
    }
    assert results_by_radius == {
        4.0: "through_hole_candidate",
        3.0: "blind_hole_candidate",
        6.0: "boss_candidate",
    }


def test_multiple_cylindrical_features():
    base = cq.Workplane("XY").box(120, 70, 10)
    through_1 = cq.Workplane("XY").cylinder(12, 3).translate((-35, -20, 0))
    through_2 = cq.Workplane("XY").cylinder(12, 5).translate((-35, 20, 0))
    blind_1 = cq.Workplane("XY").cylinder(4, 2.5).translate((0, -20, 3))
    blind_2 = cq.Workplane("XY").cylinder(4, 4.5).translate((0, 20, 3))
    base = base.cut(through_1).cut(through_2).cut(blind_1).cut(blind_2)
    boss_1 = cq.Workplane("XY").cylinder(8, 6).translate((35, -20, 9))
    boss_2 = cq.Workplane("XY").cylinder(8, 8).translate((35, 20, 9))
    part = base.union(boss_1).union(boss_2).val()

    cylindrical_faces = [f for f in part.Faces() if f.geomType() == "CYLINDER"]
    assert len(cylindrical_faces) == 6

    results_by_radius = {
        round(res["radius"], 3): res["classification"]
        for res in (analyze_cylindrical_candidate(part, f) for f in cylindrical_faces)
    }
    assert results_by_radius == {
        3.0: "through_hole_candidate",
        5.0: "through_hole_candidate",
        2.5: "blind_hole_candidate",
        4.5: "blind_hole_candidate",
        6.0: "boss_candidate",
        8.0: "boss_candidate",
    }


def test_duplicate_diameter_features():
    base = cq.Workplane("XY").box(120, 70, 10)
    through_1 = cq.Workplane("XY").cylinder(12, 4).translate((-35, -20, 0))
    through_2 = cq.Workplane("XY").cylinder(12, 4).translate((-35, 20, 0))
    blind_1 = cq.Workplane("XY").cylinder(4, 3).translate((0, -20, 3))
    blind_2 = cq.Workplane("XY").cylinder(4, 3).translate((0, 20, 3))
    base = base.cut(through_1).cut(through_2).cut(blind_1).cut(blind_2)
    boss_1 = cq.Workplane("XY").cylinder(8, 6).translate((35, -20, 9))
    boss_2 = cq.Workplane("XY").cylinder(8, 6).translate((35, 20, 9))
    part = base.union(boss_1).union(boss_2).val()

    cylindrical_faces = [f for f in part.Faces() if f.geomType() == "CYLINDER"]
    assert len(cylindrical_faces) == 6

    actual_counts = Counter(
        analyze_cylindrical_candidate(part, f)["classification"]
        for f in cylindrical_faces
    )
    assert actual_counts == Counter(
        {
            "through_hole_candidate": 2,
            "blind_hole_candidate": 2,
            "boss_candidate": 2,
        }
    )


def test_mixed_axis_cylindrical_features():
    base = cq.Workplane("XY").box(80, 50, 20)
    through_x = cq.Workplane("XY").cylinder(82, 4).rotate((0, 0, 0), (0, 1, 0), 90)
    blind_y = (
        cq.Workplane("XY")
        .cylinder(10, 3)
        .rotate((0, 0, 0), (1, 0, 0), 90)
        .translate((0, 20, 0))
    )
    base = base.cut(through_x).cut(blind_y)
    boss_z = cq.Workplane("XY").cylinder(8, 6).translate((20, 0, 14))
    part = base.union(boss_z).val()

    cylindrical_faces = [f for f in part.Faces() if f.geomType() == "CYLINDER"]
    assert len(cylindrical_faces) == 3

    actual_counts = Counter(
        analyze_cylindrical_candidate(part, f)["classification"]
        for f in cylindrical_faces
    )
    assert actual_counts == Counter(
        {
            "through_hole_candidate": 1,
            "blind_hole_candidate": 1,
            "boss_candidate": 1,
        }
    )


def test_area_ratio_stress():
    base = cq.Workplane("XY").box(12, 12, 10)
    blind_hole = cq.Workplane("XY").cylinder(4, 4.5).translate((0, 0, 3))
    part = base.cut(blind_hole).val()

    cylindrical_faces = [f for f in part.Faces() if f.geomType() == "CYLINDER"]
    assert len(cylindrical_faces) == 1

    result = analyze_cylindrical_candidate(part, cylindrical_faces[0])
    assert result["classification"] == "blind_hole_candidate"
    assert math.isclose(result["radius"], 4.5, abs_tol=0.01)

    planar_areas = [face["area"] for face in result["adjacency"]["planar_faces"]]
    assert len(planar_areas) >= 2
    area_ratio = max(planar_areas) / sorted(planar_areas, reverse=True)[1]
    assert area_ratio < 5
