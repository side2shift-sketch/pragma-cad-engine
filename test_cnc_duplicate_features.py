
import cadquery as cq
from collections import Counter

from cnc_feature_recognition import analyze_cylindrical_candidate


def create_duplicate_feature_part():

    # Base plate: 120 x 70 x 10 mm
    base = cq.Workplane("XY").box(120, 70, 10)

    # Two THROUGH-HOLES with identical radius: 4 mm
    through_1 = (
        cq.Workplane("XY")
        .cylinder(12, 4)
        .translate((-35, -20, 0))
    )

    through_2 = (
        cq.Workplane("XY")
        .cylinder(12, 4)
        .translate((-35, 20, 0))
    )

    # Two BLIND-HOLES with identical radius: 3 mm
    blind_1 = (
        cq.Workplane("XY")
        .cylinder(4, 3)
        .translate((0, -20, 3))
    )

    blind_2 = (
        cq.Workplane("XY")
        .cylinder(4, 3)
        .translate((0, 20, 3))
    )

    base = base.cut(through_1)
    base = base.cut(through_2)
    base = base.cut(blind_1)
    base = base.cut(blind_2)

    # Two BOSSES with identical radius: 6 mm
    boss_1 = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((35, -20, 9))
    )

    boss_2 = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((35, 20, 9))
    )

    part = base.union(boss_1).union(boss_2)

    return part.val()


def test_duplicate_diameter_features():

    part = create_duplicate_feature_part()

    cylindrical_faces = [
        face for face in part.Faces()
        if face.geomType() == "CYLINDER"
    ]

    assert len(cylindrical_faces) == 6, (
        f"Expected 6 cylindrical faces, "
        f"found {len(cylindrical_faces)}"
    )

    classifications = []

    for face in cylindrical_faces:

        result = analyze_cylindrical_candidate(part, face)

        classifications.append(result["classification"])

    actual_counts = Counter(classifications)

    expected_counts = Counter({
        "through_hole_candidate": 2,
        "blind_hole_candidate": 2,
        "boss_candidate": 2,
    })

    assert actual_counts == expected_counts, (
        "\nDuplicate-feature classification failed!\n"
        f"Expected: {expected_counts}\n"
        f"Actual:   {actual_counts}"
    )
