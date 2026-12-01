import sys
from pathlib import Path

APP_DIR = Path(__file__).parent / "venv"
sys.path.insert(0, str(APP_DIR))

import cadquery as cq
import pytest
from fastapi.testclient import TestClient
from main import app


client = TestClient(app)
TEST_STEP = Path(__file__).parent / "cnc_drilled_inspection.step"


@pytest.mark.parametrize("endpoint", ["/analyze/step", "/analyze/cnc"])
def test_cnc_endpoints_reject_non_step_file(endpoint):
    response = client.post(
        endpoint,
        files={
            "file": (
                "invalid_model.stl",
                b"solid invalid\nendsolid invalid\n",
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == (
        "Only STEP (.step, .stp) files are supported."
    )


@pytest.mark.parametrize("endpoint", ["/analyze/step", "/analyze/cnc"])
def test_cnc_endpoints_reject_empty_file(endpoint):
    response = client.post(
        endpoint,
        files={
            "file": (
                "empty_model.step",
                b"",
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Uploaded file is empty."


@pytest.mark.parametrize("endpoint", ["/analyze/step", "/analyze/cnc"])
def test_cnc_endpoints_reject_oversized_file(endpoint):
    oversized = b"A" * (25 * 1024 * 1024 + 1)

    response = client.post(
        endpoint,
        files={
            "file": (
                "huge_model.step",
                oversized,
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 413
    assert response.json()["detail"] == (
        "File size exceeds the 25 MB limit."
    )


@pytest.mark.parametrize("endpoint", ["/analyze/step", "/analyze/cnc"])
def test_cnc_endpoints_reject_corrupted_step_file(endpoint):
    response = client.post(
        endpoint,
        files={
            "file": (
                "broken.step",
                b"This is not valid STEP geometry",
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 400
    assert "Unable to read STEP file" in response.json()["detail"]


def test_cnc_endpoint_rejects_invalid_material_and_quantity():
    step_bytes = TEST_STEP.read_bytes()

    bad_mat = client.post(
        "/analyze/cnc?material=unobtainium&quantity=1",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert bad_mat.status_code == 400
    assert "Unsupported material" in bad_mat.json()["detail"]

    bad_qty = client.post(
        "/analyze/cnc?material=aluminum_6061&quantity=0",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert bad_qty.status_code == 400
    assert "Quantity must be at least 1" in bad_qty.json()["detail"]


def test_step_endpoint_successful_analysis():
    assert TEST_STEP.exists(), f"Test STEP not found: {TEST_STEP}"
    step_bytes = TEST_STEP.read_bytes()

    response = client.post(
        "/analyze/step",
        files={"file": ("part.stp", step_bytes, "application/octet-stream")},
    )

    assert response.status_code == 200
    data = response.json()

    assert data["status"] == "success"
    assert data["filename"] == "part.stp"
    assert data["format"] == "STEP"
    assert data["geometry"]["valid"] is True
    assert data["geometry"]["solid_count"] == 1
    assert data["geometry"]["dimensions_mm"] == {"x": 40.0, "y": 30.0, "z": 10.0}

    interp = data["feature_interpretation"]
    assert interp["part_summary"]["cylindrical_feature_count"] == 1
    assert (
        interp["interpreted_features"][0]["operations"]["primary_operation"]
        == "drilling"
    )


def test_cnc_endpoint_successful_unified_manufacturing_result():
    assert TEST_STEP.exists(), f"Test STEP not found: {TEST_STEP}"
    step_bytes = TEST_STEP.read_bytes()

    response = client.post(
        "/analyze/cnc?material=mild_steel&quantity=10",
        files={
            "file": (
                TEST_STEP.name,
                step_bytes,
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 200
    data = response.json()

    assert data["status"] == "success"
    assert data["filename"] == TEST_STEP.name
    assert data["format"] == "STEP"
    assert data["engine"] == "Pragma CNC Engine"

    # Standardized manufacturing contract
    contract = data["manufacturing_result"]
    assert contract["process"] == "cnc_machining"
    assert contract["engine"] == "Pragma CNC Engine"
    assert contract["status"] == "success"

    assert contract["input"]["filename"] == TEST_STEP.name
    assert contract["input"]["format"] == "STEP"
    assert contract["input"]["material"] == "mild_steel"
    assert contract["input"]["quantity"] == 10

    assert contract["analysis"]["geometry"]["dimensions_mm"] == {
        "x": 40.0,
        "y": 30.0,
        "z": 10.0,
    }
    assert contract["analysis"]["part_summary"]["cylindrical_feature_count"] == 1

    mfg_data = contract["manufacturing_data"]
    assert mfg_data["estimation_mode"] == "preliminary_heuristic"
    assert mfg_data["material"]["key"] == "mild_steel"
    assert mfg_data["quantity"] == 10
    assert mfg_data["operations"] == ["drilling"]
    assert mfg_data["time_breakdown"]["cycle_time_per_part_sec"] > 0

    contract_cost = contract["cost_estimate"]
    top_cost = data["cost_estimate"]
    assert contract_cost["currency"] == "INR"
    assert contract_cost["quantity"] == 10
    assert contract_cost["cost_breakdown"]["selling_price"] > 0
    assert (
        contract_cost["cost_breakdown"]["selling_price"]
        == top_cost["cost_breakdown"]["selling_price"]
    )
    assert contract["warnings"]


def test_cnc_endpoint_multi_feature_step_upload(tmp_path):
    part = (
        cq.Workplane("XY")
        .box(60, 40, 15)
        .faces(">Z")
        .workplane()
        .cboreHole(6, 12, 5)
        .val()
    )
    step_file = tmp_path / "cbore_plate.step"
    cq.exporters.export(part, str(step_file))

    response = client.post(
        "/analyze/cnc?material=aluminum_6061&quantity=5",
        files={
            "file": (
                "cbore_plate.step",
                step_file.read_bytes(),
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 200
    contract = response.json()["manufacturing_result"]
    assert contract["analysis"]["operation_summary"]["counterbore_count"] == 1
    assert set(contract["manufacturing_data"]["operations"]) == {
        "counterboring",
        "drilling",
    }
    assert contract["cost_estimate"]["batch_summary"]["quantity"] == 5


def test_list_cnc_materials_endpoint():
    response = client.get("/analyze/cnc/materials")
    assert response.status_code == 200
    materials = response.json()["materials"]

    assert "aluminum_6061" in materials
    assert "stainless_steel_304" in materials
    assert materials["aluminum_6061"]["machinability_factor"] == 1.0
    assert materials["aluminum_6061"]["density_g_per_cm3"] == 2.7


def test_cnc_endpoint_prismatic_part_with_no_cylinders(tmp_path):
    block = cq.Workplane("XY").box(50, 30, 12).val()
    step_file = tmp_path / "plain_block.step"
    cq.exporters.export(block, str(step_file))

    response = client.post(
        "/analyze/cnc?material=aluminum_6061&quantity=1",
        files={
            "file": (
                "plain_block.step",
                step_file.read_bytes(),
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 200
    contract = response.json()["manufacturing_result"]
    assert contract["analysis"]["part_summary"]["cylindrical_feature_count"] == 0
    assert contract["manufacturing_data"]["operations"] == []
    assert contract["cost_estimate"]["cost_breakdown"]["selling_price"] > 0
    assert any("no cylindrical" in w.lower() for w in contract["warnings"])


def test_cnc_endpoint_multi_solid_assembly_warns(tmp_path):
    part_a = cq.Workplane("XY").box(20, 20, 10)
    part_b = cq.Workplane("XY").box(20, 20, 10).translate((40, 0, 0))
    assembly = cq.Assembly().add(part_a).add(part_b).toCompound()
    step_file = tmp_path / "two_solids.step"
    cq.exporters.export(assembly, str(step_file))

    response = client.post(
        "/analyze/cnc?material=aluminum_6061&quantity=2",
        files={
            "file": (
                "two_solids.step",
                step_file.read_bytes(),
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 200
    contract = response.json()["manufacturing_result"]
    assert contract["analysis"]["geometry"]["solid_count"] == 2
    assert any("2 separate solids" in w for w in contract["warnings"])


def test_cnc_endpoint_complex_manifold_plate_roundtrip(tmp_path):
    base = cq.Workplane("XY").box(100, 60, 15)
    # Counterbored mounting hole
    part = base.faces(">Z").workplane().pushPoints([(-30, 0)]).cboreHole(6, 12, 5)
    # Blind flat-bottom hole
    blind = cq.Workplane("XY").cylinder(8, 4).translate((0, 0, 3.5))
    # Boss on right
    boss = cq.Workplane("XY").cylinder(8, 7).translate((30, 0, 11.5))
    manifold = part.cut(blind).union(boss).val()

    step_file = tmp_path / "manifold.step"
    cq.exporters.export(manifold, str(step_file))

    response = client.post(
        "/analyze/cnc?material=aluminum_6061&quantity=10",
        files={
            "file": (
                "manifold.step",
                step_file.read_bytes(),
                "application/octet-stream",
            )
        },
    )

    assert response.status_code == 200
    contract = response.json()["manufacturing_result"]
    op_summary = contract["analysis"]["operation_summary"]
    assert op_summary["counterbore_count"] == 1
    assert op_summary["milling_boss_count"] == 1
    assert set(contract["manufacturing_data"]["operations"]) == {
        "counterboring",
        "drilling",
        "profile_milling",
    }
    assert contract["cost_estimate"]["cost_breakdown"]["selling_price"] > 0
