
import cadquery as cq
from collections import Counter

from cnc_feature_recognition import analyze_cylindrical_candidate


def create_mixed_axis_part():

    # Base plate: 80 x 50 x 20 mm
    base = cq.Workplane("XY").box(80, 50, 20)

    # THROUGH-HOLE along X-axis
    through_x = (
        cq.Workplane("XY")
        .cylinder(82, 4)
        .rotate((0, 0, 0), (0, 1, 0), 90)
    )

    # BLIND-HOLE along Y-axis
    # The cylinder is rotated so its axis runs along Y.
    blind_y = (
        cq.Workplane("XY")
        .cylinder(10, 3)
        .rotate((0, 0, 0), (1, 0, 0), 90)
        .translate((0, 20, 0))
    )

    base = base.cut(through_x)
    base = base.cut(blind_y)

    # BOSS along Z-axis on top surface
    boss_z = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((20, 0, 14))
    )

    part = base.union(boss_z)

    return part.val()


def test_mixed_axis_cylindrical_features():

    part = create_mixed_axis_part()

    cylindrical_faces = [
        face for face in part.Faces()
        if face.geomType() == "CYLINDER"
    ]

    assert len(cylindrical_faces) == 3, (
        f"Expected 3 cylindrical faces, found {len(cylindrical_faces)}"
    )

    classifications = []

    for face in cylindrical_faces:

        result = analyze_cylindrical_candidate(part, face)

        classifications.append(result["classification"])

    actual_counts = Counter(classifications)

    expected_counts = Counter({
        "through_hole_candidate": 1,
        "blind_hole_candidate": 1,
        "boss_candidate": 1,
    })

    assert actual_counts == expected_counts, (
        "\nMixed-axis feature classification failed!\n"
        f"Expected: {expected_counts}\n"
        f"Actual:   {actual_counts}"
    )
