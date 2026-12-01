
import cadquery as cq

from inspect_cnc_feature_candidates import analyze_cylindrical_candidate


def create_offset_models():

    # 1. Offset THROUGH-HOLE
    block = cq.Workplane("XY").box(40, 30, 10)

    hole = (
        cq.Workplane("XY")
        .cylinder(12, 4)
        .translate((7, 5, 0))
    )

    through_hole = block.cut(hole).val()

    # 2. Offset BLIND-HOLE
    block = cq.Workplane("XY").box(40, 30, 10)

    hole = (
        cq.Workplane("XY")
        .cylinder(6, 4)
        .translate((7, 5, 2))
    )

    blind_hole = block.cut(hole).val()

    # 3. Offset BOSS
    block = cq.Workplane("XY").box(40, 30, 10)

    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((8, -5, 9))
    )

    boss_model = block.union(boss).val()

    return [
        (
            "Offset through-hole",
            through_hole,
            "through_hole_candidate",
        ),
        (
            "Offset blind-hole",
            blind_hole,
            "blind_hole_candidate",
        ),
        (
            "Offset boss",
            boss_model,
            "boss_candidate",
        ),
    ]


if __name__ == "__main__":

    print("=" * 75)
    print("OFFSET CNC FEATURE TEST")
    print("=" * 75)

    passed = 0
    failed = 0

    for name, model, expected in create_offset_models():

        print(f"\nMODEL: {name}")

        cylindrical_faces = [
            face for face in model.Faces()
            if face.geomType() == "CYLINDER"
        ]

        if not cylindrical_faces:
            print("FAIL: No cylindrical face detected")
            failed += 1
            continue

        for index, face in enumerate(cylindrical_faces, start=1):

            result = analyze_cylindrical_candidate(model, face)

            actual = result["classification"]
            match = actual == expected

            print(f"\nCylinder #{index}")
            print(f"Expected: {expected}")
            print(f"Actual:   {actual}")
            print(f"Match:    {match}")

            print("Boundary centers:")

            for boundary in result["boundaries"]:
                print(f"  {boundary['center']}")

            if match:
                passed += 1
            else:
                failed += 1

    print("\n" + "=" * 75)
    print(f"RESULT: {passed} PASSED | {failed} FAILED")
    print("=" * 75)
