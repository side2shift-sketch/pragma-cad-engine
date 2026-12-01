import trimesh
import pytest

from app.manufacturing.printing.analysis import (
    analyze_topology,
    assess_mesh_quality,
    assess_printability,
    extract_stl_geometry,
    load_stl_mesh_from_bytes,
)
from app.manufacturing.printing.engine import (
    get_printing_capabilities,
    run_printing_workflow,
    validate_printer_profile,
    validate_printing_material,
    validate_printing_quantity,
)
from app.manufacturing.printing.slicer import slice_stl
from tests.conftest import TEST_STL


def _cube_stl_bytes() -> bytes:
    mesh = trimesh.creation.box(extents=(20.0, 20.0, 20.0))
    return mesh.export(file_type="stl")


def test_stl_geometry_topology_and_printability_on_watertight_cube():
    mesh = load_stl_mesh_from_bytes(_cube_stl_bytes())
    geom = extract_stl_geometry(mesh)
    topo = analyze_topology(mesh)
    qual = assess_mesh_quality(topo)
    prt = assess_printability(
        geom,
        topo,
        qual,
        build_volume_mm={"x": 250.0, "y": 210.0, "z": 210.0},
    )

    assert geom["dimensions_mm"] == {"x": 20.0, "y": 20.0, "z": 20.0}
    assert topo["is_watertight"] is True
    assert topo["non_manifold_edges"] == 0
    assert topo["boundary_edges"] == 0
    assert qual["quality"] == "good"
    assert prt["printable"] is True
    assert prt["envelope_check"]["fits"] is True


def test_printability_flags_oversized_and_open_mesh():
    mesh = trimesh.creation.box(extents=(300.0, 40.0, 20.0))
    geom = extract_stl_geometry(mesh)
    topo = analyze_topology(mesh)
    qual = assess_mesh_quality(topo)
    prt = assess_printability(
        geom,
        topo,
        qual,
        build_volume_mm={"x": 250.0, "y": 210.0, "z": 210.0},
    )
    assert prt["printable"] is False
    assert prt["envelope_check"]["fits"] is False

    # Open mesh (remove one triangle)
    open_mesh = mesh.copy()
    open_mesh.update_faces(list(range(len(open_mesh.faces) - 1)))
    open_topo = analyze_topology(open_mesh)
    open_qual = assess_mesh_quality(open_topo)
    assert open_topo["is_watertight"] is False
    assert open_topo["boundary_edges"] > 0
    assert open_qual["quality"] == "needs_review"


def test_printing_capabilities_and_validation():
    caps = get_printing_capabilities()
    assert caps["supported_formats"] == ["STL"]
    assert "pla_generic" in caps["materials"]
    assert "desktop_fff_250" in caps["printer_profiles"]

    with pytest.raises(ValueError):
        validate_printing_material("aluminum_6061")
    with pytest.raises(ValueError):
        validate_printer_profile("mega_printer_9000")
    with pytest.raises(ValueError):
        validate_printing_quantity(0)
    with pytest.raises(ValueError):
        validate_printing_quantity(True)


def test_slicer_validation_and_live_printing_workflow(tmp_path):
    with pytest.raises(FileNotFoundError):
        slice_stl(tmp_path / "missing.stl", tmp_path / "out.gcode")

    bad_ext = tmp_path / "model.step"
    bad_ext.write_text("dummy")
    with pytest.raises(ValueError, match="Only STL"):
        slice_stl(bad_ext, tmp_path / "out.gcode")

    empty_stl = tmp_path / "empty.stl"
    empty_stl.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        slice_stl(empty_stl, tmp_path / "out.gcode")

    assert TEST_STL.exists(), f"Test STL not found: {TEST_STL}"
    res_q1 = run_printing_workflow(TEST_STL, material="pla_generic", quantity=1)
    res_q5 = run_printing_workflow(
        TEST_STL,
        material="petg_generic",
        quantity=5,
        printer_profile="desktop_fff_250",
    )

    assert res_q1["status"] == "success"
    assert res_q1["printability"]["printable"] is True
    assert res_q1["material_consumption"]["unit_filament_weight_g"] > 0
    assert res_q1["estimated_print_time"]["unit_print_time_sec"] > 0
    assert res_q1["cost_estimate"]["unit_selling_price"] > 0

    assert res_q5["cost_estimate"]["quantity"] == 5
    assert (
        res_q5["cost_estimate"]["batch_selling_price"]
        == round(res_q5["cost_estimate"]["unit_selling_price"] * 5, 2)
    )
    assert (
        res_q5["material_consumption"]["total_filament_weight_g"]
        == round(res_q5["material_consumption"]["unit_filament_weight_g"] * 5, 3)
    )
    assert (
        res_q5["cost_estimate"]["unit_selling_price"]
        > res_q1["cost_estimate"]["unit_selling_price"]
    )
