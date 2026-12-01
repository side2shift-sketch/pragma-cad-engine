
import cadquery as cq

from cnc_feature_recognition import analyze_cylindrical_candidate


def create_mixed_feature_part():
    """
    Create one solid containing:
    - Through-hole: radius 4 mm
    - Blind-hole: radius 3 mm
    - Boss: radius 6 mm
    """

    # Base plate: 80 x 50 x 10 mm
    base = cq.Workplane("XY").box(80, 50, 10)

    # Through-hole on the left
    through_hole = (
        cq.Workplane("XY")
        .cylinder(12, 4)
        .translate((-20, 0, 0))
    )

    # Blind-hole in the center
    blind_hole = (
        cq.Workplane("XY")
        .cylinder(6, 3)
        .translate((0, 0, 2))
    )

    base = base.cut(through_hole)
    base = base.cut(blind_hole)

    # Boss on the right
    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((20, 0, 9))
    )

    return base.union(boss).val()


def test_mixed_feature_classification():

    part = create_mixed_feature_part()

    cylindrical_faces = [
        face for face in part.Faces()
        if face.geomType() == "CYLINDER"
    ]

    assert len(cylindrical_faces) == 3, (
        f"Expected 3 cylindrical faces, found {len(cylindrical_faces)}"
    )

    results_by_radius = {}

    for face in cylindrical_faces:

        result = analyze_cylindrical_candidate(part, face)

        radius = round(result["radius"], 3)

        results_by_radius[radius] = result["classification"]

    expected_results = {
        4.0: "through_hole_candidate",
        3.0: "blind_hole_candidate",
        6.0: "boss_candidate",
    }

    assert results_by_radius == expected_results, (
        "\nMixed-feature classification failed!\n"
        f"Expected: {expected_results}\n"
        f"Actual:   {results_by_radius}"
    )
