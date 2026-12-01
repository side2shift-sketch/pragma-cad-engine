
import cadquery as cq

from cnc_feature_recognition import analyze_cylindrical_candidate


def create_mixed_feature_part():

    # Base plate: 80 x 50 x 10 mm
    base = cq.Workplane("XY").box(80, 50, 10)

    # THROUGH-HOLE: left side
    through_hole = (
        cq.Workplane("XY")
        .cylinder(12, 4)
        .translate((-20, 0, 0))
    )

    # BLIND-HOLE: center
    blind_hole = (
        cq.Workplane("XY")
        .cylinder(6, 3)
        .translate((0, 0, 2))
    )

    # Cut both holes from the base
    base = base.cut(through_hole)
    base = base.cut(blind_hole)

    # BOSS: right side
    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((20, 0, 9))
    )

    # Combine base and boss
    part = base.union(boss).val()

    return part


if __name__ == "__main__":

    part = create_mixed_feature_part()

    print("=" * 75)
    print("MIXED CNC FEATURE TEST")
    print("=" * 75)

    print(f"Total solids: {len(part.Solids())}")
    print(f"Total faces: {len(part.Faces())}")

    cylindrical_faces = [
        face for face in part.Faces()
        if face.geomType() == "CYLINDER"
    ]

    print(f"Cylindrical faces: {len(cylindrical_faces)}")

    for index, face in enumerate(cylindrical_faces, start=1):

        result = analyze_cylindrical_candidate(part, face)

        print(f"\nCYLINDER #{index}")
        print("-" * 50)
        print(f"Orientation: {result['orientation']}")
        print(f"Classification: {result['classification']}")
        print(f"Radius: {face._geomAdaptor().Radius():.3f} mm")

        print("Boundary positions:")

        for boundary in result["boundaries"]:
            print(
                f"  Axis position: {boundary['projection']:.3f} | "
                f"Center: {boundary['center']} | "
                f"Radius: {boundary['radius']:.3f} mm"
            )
