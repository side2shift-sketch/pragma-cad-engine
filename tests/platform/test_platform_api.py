import sqlite3
import time
from pathlib import Path

import cadquery as cq
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import configure_platform_services
from app.core.database import PlatformStorage
from app.manufacturing.shared.file_validation import (
    sanitize_error_message,
    sanitize_filename,
)
from app.manufacturing.shared.schemas import PLATFORM_SCHEMA_VERSION
from main import app
from tests.conftest import TEST_STEP, TEST_STL


@pytest.fixture(autouse=True)
def isolated_platform_db(tmp_path: Path):
    db_path = tmp_path / "platform_api_test.db"
    configure_platform_services(app, db_path=db_path)
    yield db_path
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


client = TestClient(app)


def test_home_and_health_endpoints():
    home = client.get("/")
    assert home.status_code == 200
    assert home.json()["status"] == "online"
    assert "Pragma CAD Engine" in home.json()["message"]

    legacy_health = client.get("/health")
    assert legacy_health.status_code == 200
    assert legacy_health.json()["status"] == "healthy"


def test_platform_health_and_engine_capabilities():
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    hdata = health.json()
    assert hdata["status"] == "healthy"
    assert hdata["schema_version"] == PLATFORM_SCHEMA_VERSION
    assert hdata["database_connected"] is True
    assert hdata["capabilities"]["engines"]["cnc_machining"]["available"] is True

    engines = client.get("/api/v1/engines")
    assert engines.status_code == 200
    edata = engines.json()
    assert set(edata["supported_formats"]) == {"STL", "STEP", "STP"}
    assert "aluminum_6061" in edata["materials"]
    assert "pla_generic" in edata["printing_materials"]
    assert "desktop_fff_250" in edata["printer_profiles"]
    assert "standard_workshop" in edata["shop_profiles"]


def test_sync_step_analysis_and_unified_result_contract():
    res = client.post(
        "/api/v1/analyses?material=aluminum_6061&quantity=5&application_intent=end_use&mode=sync",
        files={"file": (TEST_STEP.name, TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert res.status_code == 200
    job = res.json()
    assert job["status"] == "completed"
    assert job["workflow"] == "intelligence"
    assert job["current_stage"] == "completed"
    assert "running_cnc_engine" in job["completed_stages"]
    assert "running_intelligence" in job["completed_stages"]

    result = job["result"]
    assert result["schema_version"] == PLATFORM_SCHEMA_VERSION
    assert result["analysis_id"] == job["job_id"]
    assert result["file"]["filename"] == TEST_STEP.name
    assert result["file"]["file_type"] == "STEP"
    assert len(result["file"]["file_hash_sha256"]) == 64
    assert result["geometry"]["dimensions_mm"] == {"x": 40.0, "y": 30.0, "z": 10.0}
    assert result["processes"]["cnc_machining"]["available"] is True
    assert result["intelligence"]["quantity"] == 5
    assert result["intelligence"]["recommendation"]["process"] == "cnc_machining"
    assert result["limitations"]

    res_get = client.get(f"/api/v1/analyses/{job['job_id']}")
    assert res_get.status_code == 200
    assert res_get.json()["analysis_id"] == job["job_id"]


def test_sync_stl_analysis_reports_cnc_unavailable_without_fake_zeros():
    assert TEST_STL.exists()
    res = client.post(
        "/api/v1/analyses?material=acetal_pom&quantity=2&application_intent=prototype&mode=sync",
        files={"file": (TEST_STL.name, TEST_STL.read_bytes(), "application/octet-stream")},
    )
    assert res.status_code == 200
    result = res.json()["result"]

    assert result["file"]["file_type"] == "STL"
    assert result["geometry"]["dimensions_mm"] is not None
    assert result["processes"]["availability"]["cnc_machining"]["available"] is False
    assert result["processes"]["cnc_machining"]["cost_estimate"] is None
    assert result["processes"]["cnc_machining"]["machining_time"] is None
    assert "STEP" in result["processes"]["availability"]["cnc_machining"]["reason"]


def test_async_job_submission_polling_and_completion():
    submit = client.post(
        "/api/v1/analyses?material=mild_steel&quantity=3&mode=async",
        files={"file": (TEST_STEP.name, TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert submit.status_code == 202
    job = submit.json()
    job_id = job["job_id"]
    assert job["status"] in {"queued", "processing", "completed"}

    final_job = None
    for _ in range(250):
        poll = client.get(f"/api/v1/jobs/{job_id}")
        assert poll.status_code == 200
        final_job = poll.json()
        if final_job["status"] in {"completed", "failed"}:
            break
        time.sleep(0.1)

    assert final_job is not None
    assert final_job["status"] == "completed"
    assert final_job["result"]["intelligence"]["material"]["key"] == "mild_steel"


def test_job_cancellation_and_invalid_job_ids(isolated_platform_db):
    storage = PlatformStorage(isolated_platform_db)
    queued = storage.create_job(
        original_filename="queued_part.step",
        file_type="STEP",
        file_size_bytes=123,
        file_hash="abc",
        config={"material": "aluminum_6061", "quantity": 1},
    )

    not_ready = client.get(f"/api/v1/analyses/{queued['job_id']}")
    assert not_ready.status_code == 409

    cancel_res = client.post(f"/api/v1/jobs/{queued['job_id']}/cancel")
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"

    cancel_again = client.post(f"/api/v1/jobs/{queued['job_id']}/cancel")
    assert cancel_again.status_code == 409

    assert client.get("/api/v1/jobs/not-a-uuid").status_code == 400
    assert client.get("/api/v1/jobs/00000000-0000-0000-0000-000000000000").status_code == 404


def test_failed_analysis_sync_and_async_with_sanitized_errors():
    res_sync = client.post(
        "/api/v1/analyses?mode=sync",
        files={"file": ("corrupt.step", b"NOT VALID STEP", "application/octet-stream")},
    )
    assert res_sync.status_code == 400
    sync_payload = res_sync.json()
    assert sync_payload["job"]["status"] == "failed"
    assert sync_payload["job"]["error_detail"]
    assert "C:\\" not in sync_payload["job"]["error_detail"]

    res_async = client.post(
        "/api/v1/analyses?mode=async",
        files={"file": ("corrupt.stl", b"NOT VALID STL", "application/octet-stream")},
    )
    assert res_async.status_code == 202
    job_id = res_async.json()["job_id"]

    polled = None
    for _ in range(40):
        polled = client.get(f"/api/v1/jobs/{job_id}").json()
        if polled["status"] in {"failed", "completed"}:
            break
        time.sleep(0.05)

    assert polled is not None
    assert polled["status"] == "failed"
    assert polled["error_detail"]
    assert client.get(f"/api/v1/analyses/{job_id}").status_code == 409


def test_upload_validation_sanitization_and_limits():
    assert sanitize_filename("../../evil\\model name.step") == ("model_name.step", ".step")
    assert "C:\\" not in sanitize_error_message(r"Failed at C:\Users\secret\file.step")

    assert client.post(
        "/api/v1/analyses",
        files={"file": ("bad.obj", b"v 0 0 0", "application/octet-stream")},
    ).status_code == 400

    assert client.post(
        "/api/v1/analyses",
        files={"file": ("empty.step", b"", "application/octet-stream")},
    ).status_code == 400

    assert client.post(
        "/api/v1/analyses",
        files={"file": ("huge.step", b"A" * (25 * 1024 * 1024 + 1), "application/octet-stream")},
    ).status_code == 413

    step_bytes = TEST_STEP.read_bytes()
    assert client.post(
        "/api/v1/analyses?material=invalid_mat",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    ).status_code == 400

    assert client.post(
        "/api/v1/analyses?quantity=0",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    ).status_code == 400

    assert client.post(
        "/api/v1/analyses?mode=invalid",
        files={"file": (TEST_STEP.name, step_bytes, "application/octet-stream")},
    ).status_code == 400


def test_persistence_across_restart_and_corrupted_db_row_safety(isolated_platform_db):
    step_bytes = TEST_STEP.read_bytes()
    created = client.post(
        "/api/v1/analyses?material=brass_360&quantity=4&mode=sync",
        files={"file": ("persisted.step", step_bytes, "application/octet-stream")},
    )
    assert created.status_code == 200
    job_id = created.json()["job_id"]

    configure_platform_services(app, db_path=isolated_platform_db)

    fetched = client.get(f"/api/v1/analyses/{job_id}")
    assert fetched.status_code == 200
    assert fetched.json()["file"]["filename"] == "persisted.step"
    assert fetched.json()["intelligence"]["material"]["key"] == "brass_360"

    with sqlite3.connect(str(isolated_platform_db)) as conn:
        conn.execute(
            "UPDATE analysis_jobs SET result_json = '{corrupt' WHERE job_id = ?",
            (job_id,),
        )
    corrupted_job = client.get(f"/api/v1/jobs/{job_id}")
    assert corrupted_job.status_code == 200
    assert corrupted_job.json()["has_result"] is False
    assert "corrupted" in corrupted_job.json()["storage_warning"].lower()


def test_history_pagination_workflow_filtering_and_deletion():
    step_bytes = TEST_STEP.read_bytes()
    stl_bytes = TEST_STL.read_bytes()

    for name in ("alpha_part.step", "beta_part.step", "gamma_part.stp"):
        r = client.post(
            "/api/v1/analyses?mode=sync",
            files={"file": (name, step_bytes, "application/octet-stream")},
        )
        assert r.status_code == 200

    r_print = client.post(
        "/api/v1/printing/analyses?mode=sync",
        files={"file": ("print_washer.stl", stl_bytes, "application/octet-stream")},
    )
    assert r_print.status_code == 200

    r_cnc = client.post(
        "/api/v1/cnc/analyses?mode=sync",
        files={"file": ("cnc_only.step", step_bytes, "application/octet-stream")},
    )
    assert r_cnc.status_code == 200

    client.post(
        "/api/v1/analyses?mode=sync",
        files={"file": ("broken_alpha.step", b"bad", "application/octet-stream")},
    )

    page1 = client.get("/api/v1/analyses?limit=2&offset=0").json()
    page2 = client.get("/api/v1/analyses?limit=2&offset=2").json()
    assert page1["total"] == 6
    assert len(page1["items"]) == 2
    assert len(page2["items"]) == 2
    assert page1["items"][0]["job_id"] != page2["items"][0]["job_id"]

    wf_print = client.get("/api/v1/analyses?workflow=3d_printing").json()
    assert wf_print["total"] == 1
    assert wf_print["items"][0]["original_filename"] == "print_washer.stl"

    wf_cnc = client.get("/api/v1/analyses?workflow=cnc_machining").json()
    assert wf_cnc["total"] == 1
    assert wf_cnc["items"][0]["original_filename"] == "cnc_only.step"

    filtered_failed = client.get("/api/v1/analyses?status=failed").json()
    assert filtered_failed["total"] == 1
    assert filtered_failed["items"][0]["original_filename"] == "broken_alpha.step"

    filtered_stp = client.get("/api/v1/analyses?file_type=STP").json()
    assert filtered_stp["total"] == 1
    assert filtered_stp["items"][0]["original_filename"] == "gamma_part.stp"

    searched = client.get("/api/v1/analyses?search=beta").json()
    assert searched["total"] == 1

    del_id = searched["items"][0]["job_id"]
    assert client.delete(f"/api/v1/analyses/{del_id}").status_code == 200
    assert client.get(f"/api/v1/jobs/{del_id}").status_code == 404


def test_platform_configuration_persistence_validation_and_reset():
    cfg0 = client.get("/api/v1/config").json()
    assert cfg0["user_overrides"] == {}
    assert cfg0["effective_config"]["preferences"]["default_material"] == "aluminum_6061"

    bad = client.put("/api/v1/config", json={"unknown_setting": 123})
    assert bad.status_code == 400

    bad_cost = client.put(
        "/api/v1/config",
        json={"cnc_cost_overrides": {"machine_rate_per_hour": -50}},
    )
    assert bad_cost.status_code == 400

    updated = client.put(
        "/api/v1/config",
        json={
            "default_material": "mild_steel",
            "default_quantity": 12,
            "default_application_intent": "prototype",
            "default_shop_profile": "prototype_lab",
        },
    )
    assert updated.status_code == 200
    udata = updated.json()
    assert udata["effective_config"]["preferences"]["default_material"] == "mild_steel"
    assert udata["effective_config"]["preferences"]["default_quantity"] == 12

    res = client.post(
        "/api/v1/analyses?mode=sync",
        files={"file": (TEST_STEP.name, TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert res.status_code == 200
    result = res.json()["result"]
    assert result["intelligence"]["material"]["key"] == "mild_steel"
    assert result["intelligence"]["quantity"] == 12
    assert result["metadata"]["shop_profile"]["key"] == "prototype_lab"

    reset = client.post("/api/v1/config/reset")
    assert reset.status_code == 200
    assert reset.json()["user_overrides"] == {}
    assert reset.json()["effective_config"]["preferences"]["default_material"] == "aluminum_6061"


def test_projects_crud_assignment_cross_workflow_comparison_and_safe_delete(tmp_path):
    created = client.post(
        "/api/v1/projects",
        json={"name": "Valve Housing Rev A", "description": "Printing vs CNC"},
    )
    assert created.status_code == 201
    project_id = created.json()["project_id"]

    renamed = client.patch(
        f"/api/v1/projects/{project_id}",
        json={"name": "Valve Housing Rev B"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Valve Housing Rev B"

    a_print = client.post(
        f"/api/v1/printing/analyses?material=pla_generic&quantity=5&project_id={project_id}&mode=sync",
        files={"file": ("rev_b_print.stl", TEST_STL.read_bytes(), "application/octet-stream")},
    )
    assert a_print.status_code == 200

    a_cnc = client.post(
        f"/api/v1/cnc/analyses?material=aluminum_6061&quantity=5&project_id={project_id}&mode=sync",
        files={"file": ("rev_b_alu.step", TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert a_cnc.status_code == 200

    part2 = cq.Workplane("XY").box(50, 40, 12).faces(">Z").workplane().hole(10).val()
    step2 = tmp_path / "rev_b_steel.step"
    cq.exporters.export(part2, str(step2))
    a_intel = client.post(
        "/api/v1/analyses?material=mild_steel&quantity=10&mode=sync",
        files={"file": ("rev_b_steel.step", step2.read_bytes(), "application/octet-stream")},
    )
    assert a_intel.status_code == 200
    job3_id = a_intel.json()["job_id"]

    assign = client.post(f"/api/v1/projects/{project_id}/analyses/{job3_id}")
    assert assign.status_code == 200
    assert assign.json()["project_id"] == project_id

    cmp_res = client.get(f"/api/v1/projects/{project_id}/compare")
    assert cmp_res.status_code == 200
    cmp_data = cmp_res.json()
    assert cmp_data["completed_analysis_count"] == 3
    by_name = {item["filename"]: item for item in cmp_data["items"]}
    assert set(by_name) == {"rev_b_print.stl", "rev_b_alu.step", "rev_b_steel.step"}
    assert by_name["rev_b_print.stl"]["workflow"] == "3d_printing"
    assert by_name["rev_b_print.stl"]["printing_unit_price_inr"] > 0
    assert by_name["rev_b_alu.step"]["workflow"] == "cnc_machining"
    assert by_name["rev_b_alu.step"]["cnc_unit_price_inr"] > 0
    assert by_name["rev_b_steel.step"]["workflow"] == "intelligence"

    assert client.delete(f"/api/v1/projects/{project_id}").status_code == 200
    assert client.get(f"/api/v1/projects/{project_id}").status_code == 404
    preserved_job = client.get(f"/api/v1/jobs/{job3_id}")
    assert preserved_job.status_code == 200
    assert preserved_job.json()["project_id"] is None


def test_ui_routes_serve_separated_frontend_assets():
    html = client.get("/ui")
    assert html.status_code == 200
    assert "PRAGMA MANUFACTURING" in html.text
    assert 'data-tab="printing"' in html.text
    assert 'data-tab="cnc"' in html.text

    for asset_path, expected_snippet in [
        ("/ui/static/shared/styles.css", "--accent"),
        ("/ui/static/shared/api.js", "bindDropZone"),
        ("/ui/static/printing/printing.js", "/api/v1/printing/"),
        ("/ui/static/cnc/cnc.js", "/api/v1/cnc/"),
        ("/ui/static/dashboard/dashboard.js", "/api/v1/analyses"),
    ]:
        resp = client.get(asset_path)
        assert resp.status_code == 200, f"Failed loading {asset_path}"
        assert expected_snippet in resp.text
