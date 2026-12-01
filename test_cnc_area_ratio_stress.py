import math

import cadquery as cq

from cnc_feature_recognition import analyze_cylindrical_candidate


def create_area_ratio_stress_part():
    """
    Reproduces the area-ratio classification failure.

    Geometry:
        Plate: 12 x 12 x 10 mm
        Blind hole: radius 4.5 mm
        Blind hole depth: 4 mm
    """

    # Small plate: 12 x 12 x 10 mm
    base = cq.Workplane("XY").box(12, 12, 10)

    # Blind hole: radius 4.5 mm, depth 4 mm
    blind_hole = (
        cq.Workplane("XY")
        .cylinder(4, 4.5)
        .translate((0, 0, 3))
    )

    return base.cut(blind_hole).val()


def test_area_ratio_stress():

    part = create_area_ratio_stress_part()

    cylindrical_faces = [
        face for face in part.Faces()
        if face.geomType() == "CYLINDER"
    ]

    # Ensure the test geometry contains exactly one cylindrical feature
    assert len(cylindrical_faces) == 1

    result = analyze_cylindrical_candidate(
        part,
        cylindrical_faces[0],
    )

    planar_faces = result["adjacency"]["planar_faces"]

    planar_areas = [
        face["area"] for face in planar_faces
    ]

    # --------------------------------------------------
    # REGRESSION CHECK 1
    # Confirm the expected feature classification
    # --------------------------------------------------

    assert result["classification"] == "blind_hole_candidate", (
        f"Expected blind_hole_candidate, "
        f"got {result['classification']}"
    )

    # --------------------------------------------------
    # REGRESSION CHECK 2
    # Confirm the correct hole radius
    # --------------------------------------------------

    assert math.isclose(
        result["radius"],
        4.5,
        abs_tol=0.01,
    ), f"Expected radius 4.5 mm, got {result['radius']}"

    # --------------------------------------------------
    # REGRESSION CHECK 3
    # Confirm the area-ratio stress scenario still exists
    # --------------------------------------------------

    assert len(planar_areas) >= 2, (
        "Expected at least two adjacent planar faces"
    )

    largest_area = max(planar_areas)
    second_largest_area = sorted(planar_areas, reverse=True)[1]

    area_ratio = largest_area / second_largest_area

    # This ratio is intentionally below 5.
    # The old area-ratio classifier could incorrectly
    # classify this blind hole as a through-hole.
    assert area_ratio < 5, (
        f"Stress scenario changed: area ratio is {area_ratio}"
    )

    # --------------------------------------------------
    # Diagnostic output
    # --------------------------------------------------

    print("\nAREA-RATIO STRESS TEST")
    print("=" * 50)
    print(f"Classification: {result['classification']}")
    print(f"Radius: {result['radius']} mm")
    print(f"Area ratio: {area_ratio:.3f}")

    print("\nAdjacent planar face areas:")

    for area in planar_areas:
        print(f"  {area:.3f} mm^2")

    print("\nExpected feature: blind_hole_candidate")
    print("All regression assertions passed.")


if __name__ == "__main__":
    test_area_ratio_stress()