import time
from pathlib import Path

import cadquery as cq
import pytest
from fastapi.testclient import TestClient

import app.api.dependencies as deps_mod
import app.manufacturing.cnc.operations as cnc_ops
from app.api.dependencies import configure_platform_services
from app.manufacturing.cnc.features import ShapeFeatureIndex, analyze_cylindrical_candidate
from main import app
from tests.conftest import TEST_CUBE_STEP, TEST_STEP, TEST_STL


client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path):
    storage = configure_platform_services(app, db_path=tmp_path / "cnc_api_test.db")
    yield storage
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


# ==================== DEDICATED /api/v1/cnc/* WORKFLOW ====================


def test_cnc_capabilities_endpoint():
    response = client.get("/api/v1/cnc/capabilities")
    assert response.status_code == 200
    data = response.json()

    assert data["process"] == "cnc_machining"
    assert set(data["supported_formats"]) == {"STEP", "STP"}
    assert "aluminum_6061" in data["materials"]
    assert "standard_workshop" in data["shop_profiles"]
    assert data["cad_kernel_available"] is True


def test_cnc_workflow_rejects_stl_and_invalid_inputs():
    assert TEST_STL.exists()
    stl_res = client.post(
        "/api/v1/cnc/analyses?mode=sync",
        files={"file": (TEST_STL.name, TEST_STL.read_bytes(), "application/octet-stream")},
    )
    assert stl_res.status_code == 400
    assert "STEP (.step, .stp)" in stl_res.json()["detail"]

    empty_res = client.post(
        "/api/v1/cnc/analyses?mode=sync",
        files={"file": ("empty.step", b"", "application/octet-stream")},
    )
    assert empty_res.status_code == 400
    assert empty_res.json()["detail"] == "Uploaded file is empty."

    oversized_res = client.post(
        "/api/v1/cnc/analyses?mode=sync",
        files={"file": ("huge.step", b"A" * (25 * 1024 * 1024 + 1), "application/octet-stream")},
    )
    assert oversized_res.status_code == 413

    corrupt_res = client.post(
        "/api/v1/cnc/analyses?mode=sync",
        files={"file": ("corrupt.step", b"NOT VALID STEP", "application/octet-stream")},
    )
    assert corrupt_res.status_code == 400
    assert corrupt_res.json()["job"]["status"] == "failed"

    step_bytes = TEST_STEP.read_bytes()
    bad_mat = client.post(
        "/api/v1/cnc/analyses?material=unobtainium&mode=sync",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert bad_mat.status_code == 400

    bad_qty = client.post(
        "/api/v1/cnc/analyses?quantity=0&mode=sync",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert bad_qty.status_code == 400

    bad_prof = client.post(
        "/api/v1/cnc/analyses?shop_profile=unknown_shop&mode=sync",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    )
    assert bad_prof.status_code == 400


def test_cnc_workflow_sync_and_async_success():
    assert TEST_STEP.exists()
    res = client.post(
        "/api/v1/cnc/analyses?material=mild_steel&quantity=8&shop_profile=prototype_lab&mode=sync",
        files={"file": (TEST_STEP.name, TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert res.status_code == 200
    job = res.json()
    assert job["workflow"] == "cnc_machining"
    assert job["status"] == "completed"

    result = job["result"]
    assert result["workflow"] == "cnc_machining"
    assert result["process"] == "cnc_machining"
    assert result["file"]["file_type"] == "STEP"
    assert result["geometry"]["dimensions_mm"] == {"x": 40.0, "y": 30.0, "z": 10.0}
    assert result["metadata"]["shop_profile"]["key"] == "prototype_lab"
    assert result["envelope_check"]["fits"] is True
    assert result["cost_estimate"]["material"]["key"] == "mild_steel"
    assert result["cost_estimate"]["quantity"] == 8
    assert result["feature_interpretation"]["part_summary"]["cylindrical_feature_count"] == 1
    assert result["machining_time"]["time_breakdown"]["cycle_time_per_part_sec"] > 0
    assert result["cost_estimate"]["cost_breakdown"]["selling_price"] > 0
    assert result["cost_estimate"]["batch_summary"]["quantity"] == 8
    assert result["limitations"]

    # Verify async submission returns 202 and completes
    async_res = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&quantity=3&mode=async",
        files={"file": ("async_part.stp", TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert async_res.status_code == 202
    assert async_res.json()["workflow"] == "cnc_machining"


# ==================== LEGACY CNC ENDPOINTS (/analyze/step, /analyze/cnc) ====================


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
    part = base.faces(">Z").workplane().pushPoints([(-30, 0)]).cboreHole(6, 12, 5)
    blind = cq.Workplane("XY").cylinder(8, 4).translate((0, 0, 3.5))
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


def test_cnc_indexed_feature_extraction_matches_unindexed_and_handles_dense_assembly(tmp_path):
    # Verify indexed adjacency matches direct unindexed candidate extraction
    sample_part = (
        cq.Workplane("XY")
        .box(70, 50, 12)
        .faces(">Z")
        .workplane()
        .pushPoints([(-18, 0), (18, 0)])
        .hole(8)
        .val()
    )
    index = ShapeFeatureIndex(sample_part)
    for cyl_face in index.cylindrical_faces:
        direct = analyze_cylindrical_candidate(sample_part, cyl_face)
        indexed = analyze_cylindrical_candidate(
            sample_part, cyl_face, shape_index=index
        )
        assert indexed["classification"] == direct["classification"]
        assert indexed["adjacency"]["planar_face_count"] == direct["adjacency"]["planar_face_count"]
        assert indexed["adjacency"]["circular_connections"] == direct["adjacency"]["circular_connections"]
        assert indexed["axial_evidence"] == pytest.approx(direct["axial_evidence"])

    # Dense multi-solid & multi-hole STEP assembly (60 cylindrical holes across 6 solids)
    assy = cq.Assembly()
    for s_idx in range(6):
        plate = (
            cq.Workplane("XY")
            .box(60, 40, 10)
            .faces(">Z")
            .workplane()
            .pushPoints([(-20 + i * 10, -10) for i in range(5)] + [(-20 + i * 10, 10) for i in range(5)])
            .hole(4)
            .translate((s_idx * 70, 0, 0))
        )
        assy.add(plate)
    dense_step = tmp_path / "dense_multi_solid.step"
    cq.exporters.export(assy.toCompound(), str(dense_step))

    t0 = time.perf_counter()
    res = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&quantity=2&mode=sync",
        files={"file": ("dense_multi_solid.step", dense_step.read_bytes(), "application/octet-stream")},
    )
    elapsed = time.perf_counter() - t0
    assert res.status_code == 200
    assert elapsed < 15.0
    result = res.json()["result"]
    assert result["geometry"]["solid_count"] == 6
    assert result["feature_interpretation"]["part_summary"]["cylindrical_feature_count"] == 60
    assert result["validation"]["valid"] is True


def test_cnc_workflow_additional_step_fixture_cube():
    assert TEST_CUBE_STEP.exists()
    res = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&quantity=2&mode=sync",
        files={"file": (TEST_CUBE_STEP.name, TEST_CUBE_STEP.read_bytes(), "application/octet-stream")},
    )
    assert res.status_code == 200
    data = res.json()["result"]
    assert data["geometry"]["valid"] is True
    assert data["cost_estimate"]["cost_breakdown"]["selling_price"] > 0
    assert data["validation"]["valid"] is True


def test_cnc_power_sensor_real_assembly_completes_if_present():
    power_sensor = Path(
        r"c:\Users\side2\Downloads\balance-systems-power-sensor-unit-industrial-control-module-cad-step-1.snapshot.1\Power_sensor.stp"
    )
    try:
        if not power_sensor.exists():
            pytest.skip("Power_sensor.stp not present on machine")
        step_bytes = power_sensor.read_bytes()
    except OSError:
        pytest.skip("Power_sensor.stp outside current sandbox permissions")

    t0 = time.perf_counter()
    res = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&quantity=1&mode=sync",
        files={"file": (power_sensor.name, step_bytes, "application/octet-stream")},
    )
    elapsed = time.perf_counter() - t0
    assert res.status_code == 200
    assert elapsed < 30.0
    job = res.json()
    assert job["status"] == "completed"
    result = job["result"]
    assert result["geometry"]["solid_count"] == 33
    assert result["geometry"]["topology"]["face_count"] == 2148
    assert result["feature_interpretation"]["part_summary"]["cylindrical_feature_count"] == 403
    assert result["cost_estimate"]["cost_breakdown"]["selling_price"] > 0
    assert result["validation"]["valid"] is True


def test_cnc_complexity_limit_and_sync_timeout_return_clean_errors(monkeypatch):
    monkeypatch.setattr(cnc_ops, "MAX_CNC_CYLINDRICAL_FACES", 0)
    res_limit = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&quantity=1&mode=sync",
        files={"file": (TEST_STEP.name, TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert res_limit.status_code == 400
    assert "exceeding the CNC analysis limit" in res_limit.json()["detail"]

    monkeypatch.setattr(cnc_ops, "MAX_CNC_CYLINDRICAL_FACES", 5000)

    def _slow_submit(**kwargs):
        time.sleep(0.25)
        return {"status": "completed"}

    monkeypatch.setattr(app.state.platform_orchestrator, "submit_cnc_analysis", _slow_submit)
    monkeypatch.setattr(deps_mod, "SYNC_ANALYSIS_TIMEOUT_SEC", 0.05)
    res_timeout = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&quantity=1&mode=sync",
        files={"file": (TEST_STEP.name, TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert res_timeout.status_code == 504
    assert "processing limit" in res_timeout.json()["detail"].lower()
