from io import BytesIO
from pathlib import Path
from typing import Any

import numpy as np
import trimesh


def load_stl_mesh_from_bytes(file_bytes: bytes) -> trimesh.Trimesh:
    """Load and validate an STL mesh from raw bytes."""

    try:
        mesh = trimesh.load(
            BytesIO(file_bytes),
            file_type="stl",
            force="mesh",
            process=False,
        )
    except Exception as exc:
        raise ValueError(f"Unable to read STL file: {exc}") from exc

    return _validate_loaded_mesh(mesh)


def load_stl_mesh_from_path(stl_path: str | Path) -> trimesh.Trimesh:
    """Load and validate an STL mesh from disk."""

    path = Path(stl_path)
    if not path.exists():
        raise FileNotFoundError(f"STL file not found: {path}")

    try:
        mesh = trimesh.load(
            str(path),
            file_type="stl",
            force="mesh",
            process=False,
        )
    except Exception as exc:
        raise ValueError(f"Unable to read STL file: {exc}") from exc

    return _validate_loaded_mesh(mesh)


def _validate_loaded_mesh(mesh: Any) -> trimesh.Trimesh:
    """Verify loaded mesh is a non-empty Trimesh with finite coordinates."""

    if not isinstance(mesh, trimesh.Trimesh):
        raise ValueError("The uploaded file does not contain a valid 3D mesh.")

    if len(mesh.vertices) == 0 or len(mesh.faces) == 0:
        raise ValueError("The STL mesh contains no geometry.")

    if not np.isfinite(mesh.vertices).all():
        raise ValueError("Mesh contains invalid coordinates.")

    return mesh


def extract_stl_geometry(mesh: trimesh.Trimesh) -> dict[str, Any]:
    """Extract dimensions, volume, surface area, and mesh counts from an STL mesh."""

    dimensions = mesh.extents
    return {
        "dimensions_mm": {
            "x": round(float(dimensions[0]), 3),
            "y": round(float(dimensions[1]), 3),
            "z": round(float(dimensions[2]), 3),
        },
        "volume_mm3": round(abs(float(mesh.volume)), 3),
        "surface_area_mm2": round(float(mesh.area), 3),
        "vertices_original": len(mesh.vertices),
        "faces": len(mesh.faces),
    }


def analyze_topology(mesh: trimesh.Trimesh) -> dict[str, Any]:
    """
    Analyze mesh topology using a welded copy of the mesh.

    STL files frequently contain duplicated vertices. Merging vertices in the
    topology copy allows shared edges and watertightness to be detected accurately.
    """

    topology_mesh = mesh.copy()
    topology_mesh.merge_vertices()

    faces = topology_mesh.faces
    edges = np.vstack([
        faces[:, [0, 1]],
        faces[:, [1, 2]],
        faces[:, [2, 0]],
    ])
    edges = np.sort(edges, axis=1)

    unique_edges, edge_counts = np.unique(
        edges,
        axis=0,
        return_counts=True,
    )

    boundary_edges = int(np.count_nonzero(edge_counts == 1))
    non_manifold_edges = int(np.count_nonzero(edge_counts > 2))
    winding_consistent = bool(topology_mesh.is_winding_consistent)
    watertight = bool(topology_mesh.is_watertight)

    face_count = len(faces)
    parent = list(range(face_count))
    rank = [0] * face_count

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        root_a = find(a)
        root_b = find(b)
        if root_a == root_b:
            return
        if rank[root_a] < rank[root_b]:
            parent[root_a] = root_b
        elif rank[root_a] > rank[root_b]:
            parent[root_b] = root_a
        else:
            parent[root_b] = root_a
            rank[root_a] += 1

    edge_to_faces: dict[tuple[int, int], list[int]] = {}
    for face_index, face in enumerate(faces):
        face_edges = [
            tuple(sorted((int(face[0]), int(face[1])))),
            tuple(sorted((int(face[1]), int(face[2])))),
            tuple(sorted((int(face[2]), int(face[0])))),
        ]
        for edge in face_edges:
            edge_to_faces.setdefault(edge, []).append(face_index)

    for adjacent_faces in edge_to_faces.values():
        if len(adjacent_faces) >= 2:
            first_face = adjacent_faces[0]
            for other_face in adjacent_faces[1:]:
                union(first_face, other_face)

    connected_components = len({find(i) for i in range(face_count)})
    euler_number = int(topology_mesh.euler_number)
    face_areas = topology_mesh.area_faces
    degenerate_faces = int(np.count_nonzero(face_areas <= 1e-12))

    return {
        "topology_vertices": len(topology_mesh.vertices),
        "unique_edges": len(unique_edges),
        "boundary_edges": boundary_edges,
        "non_manifold_edges": non_manifold_edges,
        "is_watertight": watertight,
        "is_winding_consistent": winding_consistent,
        "connected_components": connected_components,
        "euler_number": euler_number,
        "degenerate_faces": degenerate_faces,
    }


def assess_mesh_quality(topology: dict[str, Any]) -> dict[str, Any]:
    """Provide a preliminary mesh quality diagnostic from welded topology."""

    issues = []

    if topology["boundary_edges"] > 0:
        issues.append("Mesh contains open boundaries")

    if topology["non_manifold_edges"] > 0:
        issues.append("Mesh contains non-manifold edges")

    if not topology["is_winding_consistent"]:
        issues.append("Face winding is inconsistent")

    if topology["degenerate_faces"] > 0:
        issues.append("Mesh contains degenerate faces")

    if topology["connected_components"] > 1:
        issues.append("Mesh contains multiple disconnected components")

    if topology["is_watertight"] and len(issues) == 0:
        quality = "good"
        message = "No basic topology issues detected"
    elif (
        topology["boundary_edges"] == 0
        and topology["non_manifold_edges"] == 0
        and topology["degenerate_faces"] == 0
        and topology["is_winding_consistent"]
    ):
        quality = "acceptable"
        message = "No major topology problems detected"
    else:
        quality = "needs_review"
        message = "Mesh topology requires inspection"

    return {
        "quality": quality,
        "message": message,
        "issues": issues,
    }


def assess_printability(
    geometry: dict[str, Any],
    topology: dict[str, Any],
    quality_assessment: dict[str, Any],
    build_volume_mm: dict[str, float] | None = None,
) -> dict[str, Any]:
    """
    Evaluate preliminary FFF printability from mesh topology and optional
    configured printer build envelope.
    """

    reasons = list(quality_assessment.get("issues") or [])
    envelope_check: dict[str, Any] = {"status": "not_configured", "fits": None}

    if build_volume_mm is not None:
        dims = geometry["dimensions_mm"]
        part_xy = sorted([float(dims["x"]), float(dims["y"])])
        bed_xy = sorted([float(build_volume_mm["x"]), float(build_volume_mm["y"])])
        fits_bed = (
            part_xy[0] <= bed_xy[0] + 1e-6
            and part_xy[1] <= bed_xy[1] + 1e-6
            and float(dims["z"]) <= float(build_volume_mm["z"]) + 1e-6
        )
        envelope_check = {
            "status": "checked",
            "fits": fits_bed,
            "part_dimensions_mm": dims,
            "build_volume_mm": build_volume_mm,
        }
        if not fits_bed:
            reasons.append("Part dimensions exceed the configured printer build volume")

    printable = (
        bool(topology["is_watertight"])
        and topology["non_manifold_edges"] == 0
        and topology["boundary_edges"] == 0
        and (envelope_check["fits"] is not False)
    )

    if printable and quality_assessment["quality"] == "good":
        status = "printable"
    elif printable:
        status = "printable_with_notes"
    else:
        status = "needs_review"

    return {
        "printable": printable,
        "status": status,
        "is_watertight": bool(topology["is_watertight"]),
        "quality": quality_assessment["quality"],
        "envelope_check": envelope_check,
        "reasons": reasons,
    }
