
import cadquery as cq

from cnc_feature_recognition import analyze_cylindrical_candidate


def create_multiple_feature_part():

    # Base plate: 120 x 70 x 10 mm
    base = cq.Workplane("XY").box(120, 70, 10)

    # THROUGH-HOLE #1: radius 3 mm
    through_1 = (
        cq.Workplane("XY")
        .cylinder(12, 3)
        .translate((-35, -20, 0))
    )

    # THROUGH-HOLE #2: radius 5 mm
    through_2 = (
        cq.Workplane("XY")
        .cylinder(12, 5)
        .translate((-35, 20, 0))
    )

    # BLIND-HOLE #1: radius 2.5 mm, depth 4 mm
    blind_1 = (
        cq.Workplane("XY")
        .cylinder(4, 2.5)
        .translate((0, -20, 3))
    )

    # BLIND-HOLE #2: radius 4.5 mm, depth 4 mm
    blind_2 = (
        cq.Workplane("XY")
        .cylinder(4, 4.5)
        .translate((0, 20, 3))
    )

    base = base.cut(through_1)
    base = base.cut(through_2)
    base = base.cut(blind_1)
    base = base.cut(blind_2)

    # BOSS #1: radius 6 mm, height 8 mm
    boss_1 = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((35, -20, 9))
    )

    # BOSS #2: radius 8 mm, height 8 mm
    boss_2 = (
        cq.Workplane("XY")
        .cylinder(8, 8)
        .translate((35, 20, 9))
    )

    part = base.union(boss_1).union(boss_2)

    return part.val()


def test_multiple_cylindrical_features():

    part = create_multiple_feature_part()

    cylindrical_faces = [
        face for face in part.Faces()
        if face.geomType() == "CYLINDER"
    ]

    assert len(cylindrical_faces) == 6, (
        f"Expected 6 cylindrical faces, "
        f"found {len(cylindrical_faces)}"
    )

    results_by_radius = {}

    for face in cylindrical_faces:

        result = analyze_cylindrical_candidate(part, face)

        radius = round(result["radius"], 3)

        results_by_radius[radius] = result["classification"]

    expected_results = {
        3.0: "through_hole_candidate",
        5.0: "through_hole_candidate",
        2.5: "blind_hole_candidate",
        4.5: "blind_hole_candidate",
        6.0: "boss_candidate",
        8.0: "boss_candidate",
    }

    assert results_by_radius == expected_results, (
        "\nMultiple-feature classification failed!\n"
        f"Expected: {expected_results}\n"
        f"Actual:   {results_by_radius}"
    )
