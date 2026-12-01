
import cadquery as cq

from inspect_cnc_feature_candidates import analyze_cylindrical_candidate


def rotate_shape(shape, axis, angle):
    return shape.rotate((0, 0, 0), axis, angle)


def create_rotated_models():

    # THROUGH-HOLE — rotate cylinder axis from Z to X
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = cq.Workplane("XY").cylinder(12, 4)
    through_hole = block.cut(hole).val()
    through_hole = rotate_shape(through_hole, (0, 1, 0), 90)

    # BLIND-HOLE — rotate cylinder axis from Z to Y
    block = cq.Workplane("XY").box(40, 30, 10)
    hole = (
        cq.Workplane("XY")
        .cylinder(6, 4)
        .translate((0, 0, 2))
    )
    blind_hole = block.cut(hole).val()
    blind_hole = rotate_shape(blind_hole, (1, 0, 0), 90)

    # BOSS — rotate cylinder axis from Z to X
    block = cq.Workplane("XY").box(40, 30, 10)
    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((0, 0, 9))
    )
    boss_model = block.union(boss).val()
    boss_model = rotate_shape(boss_model, (0, 1, 0), 90)

    return [
        ("Through-hole rotated to X", through_hole, "through_hole_candidate"),
        ("Blind-hole rotated to Y", blind_hole, "blind_hole_candidate"),
        ("Boss rotated to X", boss_model, "boss_candidate"),
    ]


if __name__ == "__main__":

    print("=" * 75)
    print("ROTATED CNC FEATURE CLASSIFICATION TEST")
    print("=" * 75)

    for name, model, expected in create_rotated_models():

        print(f"\nMODEL: {name}")

        cylinders = [
            face for face in model.Faces()
            if face.geomType() == "CYLINDER"
        ]

        for index, face in enumerate(cylinders, start=1):

            result = analyze_cylindrical_candidate(model, face)

            actual = result["classification"]

            print(f"Cylinder #{index}")
            print(f"Expected: {expected}")
            print(f"Actual:   {actual}")
            print(f"Match:    {actual == expected}")

            print(
                f"Part axial range: "
                f"{result['part_axis_min']:.3f} to "
                f"{result['part_axis_max']:.3f}"
            )

            print("Boundary axial positions:")

            for boundary in result["boundaries"]:
                print(
                    f"  {boundary['projection']:.3f} "
                    f"(radius {boundary['radius']:.3f} mm)"
                )
