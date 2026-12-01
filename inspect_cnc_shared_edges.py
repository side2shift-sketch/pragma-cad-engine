
import cadquery as cq


def get_shared_edges(face_a, face_b):
    """Return topological edges shared by two faces."""

    shared = []

    for edge_a in face_a.Edges():
        for edge_b in face_b.Edges():
            if edge_a.wrapped.IsSame(edge_b.wrapped):
                shared.append(edge_a)
                break

    return shared


def describe_edge(edge):
    """Extract diagnostic properties from a CAD edge."""

    edge_type = edge.geomType()
    edge_length = edge.Length()
    center = edge.Center()

    result = {
        "type": edge_type,
        "length_mm": round(edge_length, 3),
        "center_mm": {
            "x": round(center.x, 3),
            "y": round(center.y, 3),
            "z": round(center.z, 3),
        },
    }

    # Radius is applicable to circular edges.
    try:
        result["radius_mm"] = round(edge.radius(), 3)
        result["diameter_mm"] = round(edge.radius() * 2, 3)
    except Exception:
        result["radius_mm"] = None
        result["diameter_mm"] = None

    return result


def inspect_cylindrical_edges(shape, model_name):

    faces = shape.Faces()

    print("\n" + "=" * 75)
    print(f"MODEL: {model_name}")
    print("=" * 75)

    for cylinder_index, face in enumerate(
        [f for f in faces if f.geomType() == "CYLINDER"],
        start=1,
    ):

        surface = face._geomAdaptor()

        radius = surface.Radius()

        print(f"\nCYLINDRICAL FACE #{cylinder_index}")
        print(f"Radius: {radius:.3f} mm")
        print(f"Diameter: {radius * 2:.3f} mm")
        print(f"Orientation: {face.wrapped.Orientation()}")

        for other_index, other_face in enumerate(faces):

            if face.wrapped.IsSame(other_face.wrapped):
                continue

            shared_edges = get_shared_edges(face, other_face)

            if not shared_edges:
                continue

            print(
                f"\nAdjacent Face #{other_index} "
                f"({other_face.geomType()})"
            )

            for edge_index, edge in enumerate(shared_edges, start=1):

                print(f"  Shared Edge #{edge_index}")

                edge_info = describe_edge(edge)

                for key, value in edge_info.items():
                    print(f"    {key}: {value}")


def create_models():

    # THROUGH-HOLE
    block_1 = cq.Workplane("XY").box(40, 30, 10)
    hole_1 = cq.Workplane("XY").cylinder(12, 4)
    through_hole_part = block_1.cut(hole_1).val()

    # BLIND-HOLE
    block_2 = cq.Workplane("XY").box(40, 30, 10)
    hole_2 = (
        cq.Workplane("XY")
        .cylinder(6, 4)
        .translate((0, 0, 2))
    )
    blind_hole_part = block_2.cut(hole_2).val()

    # BOSS
    block_3 = cq.Workplane("XY").box(40, 30, 10)
    boss = (
        cq.Workplane("XY")
        .cylinder(8, 6)
        .translate((0, 0, 9))
    )
    boss_part = block_3.union(boss).val()

    return [
        ("Through-hole", through_hole_part),
        ("Blind-hole", blind_hole_part),
        ("Boss", boss_part),
    ]


if __name__ == "__main__":

    for name, model in create_models():
        inspect_cylindrical_edges(model, name)
