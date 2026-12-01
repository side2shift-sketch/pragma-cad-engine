import time

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import configure_platform_services
from main import app
from tests.conftest import TEST_STEP, TEST_STL


@pytest.fixture(autouse=True)
def isolated_db(tmp_path):
    configure_platform_services(app, db_path=tmp_path / "printing_api.db")
    yield
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


client = TestClient(app)


# --------------------------------------------------
# LEGACY PHASE 1 PRINTING ENDPOINTS (/analyze/stl, /analyze/print)
# --------------------------------------------------


def test_print_endpoint_rejects_non_stl():
    response = client.post(
        "/analyze/print",
        files={"file": ("invalid_model.obj", b"not stl", "application/octet-stream")},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Only STL files are supported currently."


def test_print_endpoint_rejects_empty_file():
    response = client.post(
        "/analyze/print",
        files={"file": ("empty_model.stl", b"", "application/octet-stream")},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Uploaded file is empty."


def test_print_endpoint_rejects_oversized_file():
    oversized_file = b"A" * (25 * 1024 * 1024 + 1)
    response = client.post(
        "/analyze/print",
        files={"file": ("large_model.stl", oversized_file, "application/octet-stream")},
    )
    assert response.status_code == 413
    assert response.json()["detail"] == "File size exceeds the 25 MB limit."


def test_stl_endpoint_rejects_corrupted_file():
    response = client.post(
        "/analyze/stl",
        files={"file": ("broken.stl", b"This is not valid STL geometry", "application/octet-stream")},
    )
    assert response.status_code == 400


def test_print_endpoint_successful_stl():
    assert TEST_STL.exists(), f"Test STL not found: {TEST_STL}"
    response = client.post(
        "/analyze/print",
        files={"file": (TEST_STL.name, TEST_STL.read_bytes(), "application/octet-stream")},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "success"
    assert data["filename"] == TEST_STL.name
    assert data["format"] == "STL"
    assert data["engine"] == "PrusaSlicer"
    assert data["gcode_generated"] is True
    assert data["manufacturing_data"]["filament_weight_g"] > 0
    assert data["cost_estimate"]["cost_breakdown"]["selling_price"] > 0

    mr = data["manufacturing_result"]
    assert mr["process"] == "3d_printing"
    assert mr["status"] == "success"
    assert (
        mr["cost_estimate"]["cost_breakdown"]["selling_price"]
        == data["cost_estimate"]["cost_breakdown"]["selling_price"]
    )


# --------------------------------------------------
# DEDICATED PHASE 4 3D PRINTING WORKFLOW (/api/v1/printing/*)
# --------------------------------------------------


def test_printing_capabilities_endpoint():
    res = client.get("/api/v1/printing/capabilities")
    assert res.status_code == 200
    data = res.json()
    assert data["process"] == "3d_printing"
    assert data["supported_formats"] == ["STL"]
    assert "pla_generic" in data["materials"]
    assert "desktop_fff_250" in data["printer_profiles"]


def test_printing_workflow_rejects_step_and_invalid_params():
    res_step = client.post(
        "/api/v1/printing/analyses",
        files={"file": ("part.step", TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert res_step.status_code == 400
    assert "STL" in res_step.json()["detail"]

    res_mat = client.post(
        "/api/v1/printing/analyses?material=aluminum_6061",
        files={"file": (TEST_STL.name, TEST_STL.read_bytes(), "application/octet-stream")},
    )
    assert res_mat.status_code == 400

    res_qty = client.post(
        "/api/v1/printing/analyses?quantity=0",
        files={"file": (TEST_STL.name, TEST_STL.read_bytes(), "application/octet-stream")},
    )
    assert res_qty.status_code == 400

    res_corrupt = client.post(
        "/api/v1/printing/analyses?mode=sync",
        files={"file": ("broken.stl", b"NOT STL", "application/octet-stream")},
    )
    assert res_corrupt.status_code == 400
    assert res_corrupt.json()["job"]["status"] == "failed"


def test_printing_workflow_sync_and_async_lifecycle():
    assert TEST_STL.exists()
    stl_bytes = TEST_STL.read_bytes()

    sync_res = client.post(
        "/api/v1/printing/analyses?material=petg_generic&quantity=4&printer_profile=desktop_fff_250&mode=sync",
        files={"file": (TEST_STL.name, stl_bytes, "application/octet-stream")},
    )
    assert sync_res.status_code == 200
    job = sync_res.json()
    assert job["workflow"] == "3d_printing"
    assert job["status"] == "completed"

    result = job["result"]
    assert result["workflow"] == "3d_printing"
    assert result["topology"]["is_watertight"] is True
    assert result["printability"]["printable"] is True
    assert result["material_compatibility"]["material_key"] == "petg_generic"
    assert result["cost_estimate"]["quantity"] == 4
    assert result["cost_estimate"]["batch_selling_price"] > result["cost_estimate"]["unit_selling_price"]

    # Async submission and polling
    async_res = client.post(
        "/api/v1/printing/analyses?material=pla_generic&quantity=1&mode=async",
        files={"file": (TEST_STL.name, stl_bytes, "application/octet-stream")},
    )
    assert async_res.status_code == 202
    jid = async_res.json()["job_id"]
    final_job = None
    for _ in range(200):
        final_job = client.get(f"/api/v1/jobs/{jid}").json()
        if final_job["status"] in {"completed", "failed"}:
            break
        time.sleep(0.1)
    assert final_job is not None
    assert final_job["status"] == "completed"
    assert final_job["workflow"] == "3d_printing"
