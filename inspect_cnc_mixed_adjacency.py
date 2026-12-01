
import cadquery as cq


def shared_edges(face_a, face_b):
    shared = []

    for edge_a in face_a.Edges():
        for edge_b in face_b.Edges():
            if edge_a.wrapped.IsSame(edge_b.wrapped):
                shared.append(edge_a)
                break

    return shared


def inspect_mixed_part():

    base = cq.Workplane("XY").box(80, 50, 10)

    through_hole = (
        cq.Workplane("XY")
        .cylinder(12, 4)
        .translate((-20, 0, 0))
    )

    blind_hole = (
        cq.Workplane("XY")
        .cylinder(6, 3)
        .translate((0, 0, 2))
    )

    base = base.cut(through_hole)
    base = base.cut(blind_hole)

    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((20, 0, 9))
    )

    return base.union(boss).val()


def inspect_part(shape):

    faces = shape.Faces()

    print("=" * 75)
    print("MIXED PART — CYLINDRICAL FACE ADJACENCY")
    print("=" * 75)

    for cylinder_index, cylinder_face in enumerate(
        [face for face in faces if face.geomType() == "CYLINDER"],
        start=1,
    ):

        surface = cylinder_face._geomAdaptor()
        radius = surface.Radius()

        print(f"\nCYLINDER #{cylinder_index}")
        print(f"Radius: {radius:.3f} mm")
        print(f"Orientation: {cylinder_face.wrapped.Orientation()}")
        print(f"Cylinder area: {cylinder_face.Area():.3f} mm²")

        for face_index, adjacent_face in enumerate(faces):

            if cylinder_face.wrapped.IsSame(adjacent_face.wrapped):
                continue

            shared = shared_edges(cylinder_face, adjacent_face)

            if not shared:
                continue

            bbox = adjacent_face.BoundingBox()
            center = adjacent_face.Center()

            print(f"\n  ADJACENT FACE #{face_index}")
            print(f"  Type: {adjacent_face.geomType()}")
            print(f"  Area: {adjacent_face.Area():.3f} mm²")
            print(f"  Edge count: {len(adjacent_face.Edges())}")
            print(
                f"  Center: "
                f"({center.x:.3f}, {center.y:.3f}, {center.z:.3f})"
            )
            print(
                f"  Bounding box: "
                f"X={bbox.xlen:.3f}, "
                f"Y={bbox.ylen:.3f}, "
                f"Z={bbox.zlen:.3f} mm"
            )

            for edge_index, edge in enumerate(shared, start=1):

                print(f"    Shared edge #{edge_index}")
                print(f"    Type: {edge.geomType()}")
                print(f"    Length: {edge.Length():.3f} mm")

                if edge.geomType() == "CIRCLE":
                    print(f"    Radius: {edge.radius():.3f} mm")


if __name__ == "__main__":

    mixed_part = inspect_mixed_part()
    inspect_part(mixed_part)
