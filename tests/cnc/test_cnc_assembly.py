import json
import math
from pathlib import Path

import cadquery as cq
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import configure_platform_services
from app.manufacturing.cnc.assembly import (
    identify_assembly_components,
    run_assembly_cnc_estimation,
    validate_assembly_plan,
)
from app.manufacturing.cnc.engine import load_step_shape
from main import app
from tests.conftest import TEST_STEP


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path):
    configure_platform_services(app, db_path=tmp_path / "cnc_assembly_test.db")
    yield
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


client = TestClient(app)


def _create_xcaf_two_part_step(tmp_path: Path) -> Path:
    plate = (
        cq.Workplane("XY")
        .box(60, 40, 12)
        .faces(">Z")
        .workplane()
        .hole(8)
    )
    shaft = cq.Workplane("XY").cylinder(50, 10)
    asm = cq.Assembly()
    asm.add(plate, name="BaseBracket")
    asm.add(shaft, name="DriveShaft", loc=cq.Location((90, 0, 0)))
    step_path = tmp_path / "xcaf_assembly.step"
    asm.save(str(step_path))
    return step_path


def _create_unlabelled_three_solid_step(tmp_path: Path) -> Path:
    s1 = cq.Workplane("XY").box(20, 20, 10)
    s2 = cq.Workplane("XY").box(20, 20, 10).translate((10, 0, 0))  # overlaps s1 by 50% (union=3000 mm3)
    s3 = cq.Workplane("XY").cylinder(30, 8).translate((80, 0, 0))  # separate cylinder
    comp = cq.Compound.makeCompound([s1.val(), s2.val(), s3.val()])
    step_path = tmp_path / "compound_three_bodies.step"
    cq.exporters.export(comp, str(step_path))
    return step_path


# ==================== 1. COMPONENT IDENTIFICATION ====================


def test_component_identification_xcaf_vs_unlabelled_vs_single_solid(tmp_path: Path):
    # Single solid
    single_shape = load_step_shape(TEST_STEP)
    single_id = identify_assembly_components(
        single_shape, file_path=TEST_STEP, file_name=TEST_STEP.name
    )
    assert single_id["total_detected_solids"] == 1
    assert single_id["component_classification_status"] == "single_solid_part"
    assert single_id["requires_user_confirmation"] is False

    # Genuine XCAF STEP assembly preserves real component names
    xcaf_path = _create_xcaf_two_part_step(tmp_path)
    xcaf_shape = load_step_shape(xcaf_path)
    xcaf_id = identify_assembly_components(
        xcaf_shape, file_path=xcaf_path, file_name=xcaf_path.name
    )
    assert xcaf_id["total_detected_solids"] == 2
    assert xcaf_id["xcaf_identified_count"] == 2
    assert xcaf_id["component_classification_status"] == "xcaf_components_identified_confirmation_recommended"
    names = {c["source_component_name"] for c in xcaf_id["detected_solids"]}
    assert names == {"BaseBracket", "DriveShaft"}
    assert all(c["identifier_source"] == "step_xcaf_component" for c in xcaf_id["detected_solids"])

    # Unlabelled multi-solid compound uses honest generated IDs without inventing CAD names
    comp_path = _create_unlabelled_three_solid_step(tmp_path)
    comp_shape = load_step_shape(comp_path)
    comp_id = identify_assembly_components(
        comp_shape, file_path=comp_path, file_name=comp_path.name
    )
    assert comp_id["total_detected_solids"] == 3
    assert comp_id["xcaf_identified_count"] == 0
    assert comp_id["component_classification_status"] == "unclassified_multi_solid_requires_confirmation"
    assert comp_id["requires_user_confirmation"] is True
    for idx, rec in enumerate(comp_id["detected_solids"], start=1):
        assert rec["part_id"] == f"part_{idx:03d}"
        assert rec["source_component_name"] is None
        assert rec["identifier_source"] == "generated_solid_index"
        assert rec["recognition_status"] == "unclassified_solid_requires_confirmation"


# ==================== 2. GROUPING VALIDATION ====================


@pytest.mark.parametrize(
    "bad_plan",
    [
        "not_a_dict",
        {"classification_mode": "auto_magic", "confirmed_by_user": True},
        {"classification_mode": "one_solid_per_part", "confirmed_by_user": False},
        {
            "classification_mode": "one_solid_per_part",
            "confirmed_by_user": True,
            "parts": [{"part_id": "p1", "solid_indices": [1, 2]}],
        },
        {
            "classification_mode": "custom_groups",
            "confirmed_by_user": True,
            "parts": [
                {"part_id": "p1", "solid_indices": [1]},
                {"part_id": "p2", "solid_indices": [1, 2]},  # duplicate solid 1
            ],
        },
        {
            "classification_mode": "custom_groups",
            "confirmed_by_user": True,
            "parts": [{"part_id": "p1", "solid_indices": [1]}],  # missing solid 2
        },
        {
            "classification_mode": "custom_groups",
            "confirmed_by_user": True,
            "parts": [
                {"part_id": "p1", "solid_indices": [1]},
                {"part_id": "p2", "solid_indices": [2, 99]},  # out of range
            ],
        },
        {
            "classification_mode": "custom_groups",
            "confirmed_by_user": True,
            "parts": [
                {"part_id": "dup", "solid_indices": [1]},
                {"part_id": "dup", "solid_indices": [2]},
            ],
        },
    ],
)
def test_validate_assembly_plan_rejects_invalid_grouping(bad_plan):
    identified = [{"part_id": "part_001", "solid_index": 1}, {"part_id": "part_002", "solid_index": 2}]
    with pytest.raises(ValueError):
        validate_assembly_plan(
            bad_plan, solid_count=2, identified_components=identified
        )


# ==================== 3. PER-PART GEOMETRY, STOCK, COST & PARTIAL TOTALS ====================


def test_per_part_stock_different_materials_and_exact_totals(tmp_path: Path):
    xcaf_path = _create_xcaf_two_part_step(tmp_path)
    shape = load_step_shape(xcaf_path)

    plan = {
        "classification_mode": "one_solid_per_part",
        "confirmed_by_user": True,
        "parts": [
            {
                "part_id": "part_001",
                "solid_indices": [1],
                "material": "aluminum_6061",
                "quantity": 2,
                "stock_type": "plate",
                "stock_dimensions": {"length_mm": 70.0, "width_mm": 50.0, "thickness_mm": 15.0},
            },
            {
                "part_id": "part_002",
                "solid_indices": [2],
                "material": "mild_steel",
                "quantity": 3,
                "stock_type": "round_bar",
                "stock_dimensions": {"diameter_mm": 25.0, "length_mm": 60.0},
            },
        ],
    }

    asm = run_assembly_cnc_estimation(
        shape=shape,
        file_path=xcaf_path,
        file_name=xcaf_path.name,
        assembly_plan=plan,
    )
    assert asm["assembly_validation_status"] == "complete"
    assert asm["is_partial_estimate"] is False
    assert asm["successful_parts_count"] == 2
    assert len(asm["parts"]) == 2

    p1, p2 = asm["parts"]
    assert p1["source_component_name"] == "BaseBracket"
    assert p1["material"]["key"] == "aluminum_6061"
    assert p1["stock_analysis"]["stock_type"] == "plate"
    assert p1["recognized_features"]["cylindrical_feature_count"] == 1
    assert p1["inferred_operations"] == ["drilling"]

    assert p2["source_component_name"] == "DriveShaft"
    assert p2["material"]["key"] == "mild_steel"
    assert p2["stock_analysis"]["stock_type"] == "round_bar"
    assert "turning" in p2["inferred_operations"]

    totals = asm["totals"]
    expected_sell = round(
        p1["batch_summary"]["total_selling_price"] + p2["batch_summary"]["total_selling_price"],
        2,
    )
    expected_prod = round(
        p1["batch_summary"]["total_production_cost"] + p2["batch_summary"]["total_production_cost"],
        2,
    )
    expected_mat = round(
        p1["cost_breakdown"]["material_cost"] * 2 + p2["cost_breakdown"]["material_cost"] * 3,
        2,
    )
    assert math.isclose(totals["total_selling_price"], expected_sell, abs_tol=0.05)
    assert math.isclose(totals["total_production_cost"], expected_prod, abs_tol=0.05)
    assert math.isclose(totals["total_raw_material_cost"], expected_mat, abs_tol=0.05)


def test_overlapping_grouped_solids_and_disconnected_partial_handling(tmp_path: Path):
    step_path = _create_unlabelled_three_solid_step(tmp_path)
    shape = load_step_shape(step_path)

    # Group [1, 2] (overlapping 20x20x10 shifted 10mm -> fused volume 6.0 cm3, NOT 8.0 cm3) + [3]
    plan_ok = {
        "classification_mode": "custom_groups",
        "confirmed_by_user": True,
        "parts": [
            {
                "part_id": "grouped_block",
                "part_name": "Welded Block",
                "solid_indices": [1, 2],
                "material": "aluminum_6061",
                "quantity": 1,
                "stock_type": "rectangular_bar",
                "stock_dimensions": {"length_mm": 35.0, "width_mm": 25.0, "height_mm": 15.0},
            },
            {
                "part_id": "spacer_shaft",
                "part_name": "Spacer",
                "solid_indices": [3],
                "material": "brass_360",
                "quantity": 1,
                "stock_type": "round_bar",
                "stock_dimensions": {"diameter_mm": 20.0, "length_mm": 35.0},
            },
        ],
    }
    res_ok = run_assembly_cnc_estimation(
        shape=shape,
        file_path=step_path,
        file_name=step_path.name,
        assembly_plan=plan_ok,
    )
    assert res_ok["assembly_validation_status"] == "complete"
    p_grp = res_ok["parts"][0]
    assert p_grp["combination_method"] == "boolean_fuse"
    # Union of two 20x20x10 boxes overlapped by 10x20x10 is 6000 mm^3 = 6.0 cm^3 (not 8.0 cm^3)
    assert math.isclose(p_grp["finished_part_volume_cm3"], 6.0, abs_tol=0.05)
    assert any("overlap" in w.lower() for w in p_grp["warnings"])

    # Disconnected grouping [1, 3] (air gap) must fail gracefully for that group while [2] still succeeds -> partial!
    plan_partial_disconn = {
        "classification_mode": "custom_groups",
        "confirmed_by_user": True,
        "parts": [
            {
                "part_id": "bad_disconnected_group",
                "solid_indices": [1, 3],
                "stock_type": "automatic",
            },
            {
                "part_id": "good_block",
                "solid_indices": [2],
                "stock_type": "automatic",
            },
        ],
    }
    res_dis = run_assembly_cnc_estimation(
        shape=shape,
        file_path=step_path,
        file_name=step_path.name,
        assembly_plan=plan_partial_disconn,
    )
    assert res_dis["assembly_validation_status"] == "partial"
    assert res_dis["is_partial_estimate"] is True
    assert res_dis["successful_parts_count"] == 1
    assert res_dis["review_required_parts_count"] == 1
    assert res_dis["parts"][0]["estimation_status"] == "manual_review_required"
    assert "disconnected" in res_dis["parts"][0]["error"].lower()
    assert res_dis["totals"]["included_part_ids"] == ["good_block"]
    assert res_dis["totals"]["excluded_part_ids"] == ["bad_disconnected_group"]


# ==================== 4. API WORKFLOWS (COMPLETE, PARTIAL, UNCERTAIN, INVALID) ====================


def test_cnc_assembly_api_complete_partial_uncertain_and_invalid(tmp_path: Path):
    xcaf_path = _create_xcaf_two_part_step(tmp_path)
    step_bytes = xcaf_path.read_bytes()

    # Initial upload without assembly_plan returns diagnostics & requires confirmation
    init_res = client.post(
        "/api/v1/cnc/analyses?material=aluminum_6061&quantity=1&mode=sync",
        files={"file": (xcaf_path.name, step_bytes, "application/octet-stream")},
    )
    assert init_res.status_code == 200
    init_payload = init_res.json()["result"]
    assert init_payload["geometry"]["solid_count"] == 2
    assert init_payload["geometry"]["assembly_analysis"]["xcaf_identified_count"] == 2
    assert init_payload["geometry"]["assembly_analysis"]["requires_user_confirmation"] is True

    # Confirmed partial assembly: part 1 fits plate, part 2 gets undersized round bar -> partial total!
    partial_plan = {
        "classification_mode": "one_solid_per_part",
        "confirmed_by_user": True,
        "parts": [
            {
                "part_id": "part_001",
                "solid_indices": [1],
                "material": "aluminum_6061",
                "quantity": 1,
                "stock_type": "plate",
                "stock_dimensions": {"length_mm": 70.0, "width_mm": 50.0, "thickness_mm": 15.0},
            },
            {
                "part_id": "part_002",
                "solid_indices": [2],
                "material": "mild_steel",
                "quantity": 1,
                "stock_type": "round_bar",
                "stock_dimensions": {"diameter_mm": 12.0, "length_mm": 30.0},  # too small!
            },
        ],
    }
    part_res = client.post(
        "/api/v1/cnc/analyses?mode=sync",
        files={"file": (xcaf_path.name, step_bytes, "application/octet-stream")},
        data={"assembly_plan": json.dumps(partial_plan)},
    )
    assert part_res.status_code == 200
    p_payload = part_res.json()["result"]
    assert p_payload["assembly_mode"] == "confirmed_per_part"
    asm_out = p_payload["assembly_analysis"]
    assert asm_out["assembly_validation_status"] == "partial"
    assert asm_out["is_partial_estimate"] is True
    assert asm_out["successful_parts_count"] == 1
    assert asm_out["failed_parts_count"] == 1
    assert asm_out["parts"][1]["estimation_status"] == "stock_incompatible"
    assert p_payload["validation"]["valid"] is True
    assert "assembly_totals_consistent" in p_payload["validation"]["checks_passed"]

    # Uncertain manual review withholding all per-part totals cleanly
    uncertain_res = client.post(
        "/api/v1/cnc/analyses?mode=sync",
        files={"file": (xcaf_path.name, step_bytes, "application/octet-stream")},
        data={"assembly_plan": json.dumps({"classification_mode": "uncertain_manual_review"})},
    )
    assert uncertain_res.status_code == 200
    u_payload = uncertain_res.json()["result"]
    assert u_payload["assembly_mode"] == "uncertain_manual_review"
    assert u_payload["assembly_analysis"]["assembly_validation_status"] == "pending_user_classification"
    assert u_payload["assembly_analysis"]["totals"] is None
    assert u_payload["validation"]["valid"] is True

    # Invalid assembly plan rejected cleanly with HTTP 400
    bad_plan_res = client.post(
        "/api/v1/cnc/analyses?mode=sync",
        files={"file": (xcaf_path.name, step_bytes, "application/octet-stream")},
        data={"assembly_plan": "{not valid json"},
    )
    assert bad_plan_res.status_code == 400

    missing_solid_res = client.post(
        "/api/v1/cnc/analyses?mode=sync",
        files={"file": (xcaf_path.name, step_bytes, "application/octet-stream")},
        data={
            "assembly_plan": json.dumps(
                {
                    "classification_mode": "custom_groups",
                    "confirmed_by_user": True,
                    "parts": [{"part_id": "only_one", "solid_indices": [1]}],
                }
            )
        },
    )
    assert missing_solid_res.status_code == 400
    assert "missing solid" in missing_solid_res.json()["detail"].lower()


def test_cnc_frontend_serves_assembly_grouping_and_per_part_ui():
    cnc_js = client.get("/ui/static/cnc/cnc.js").text
    assert "cncAssemblyWorkflowPanel" in cnc_js
    assert "asmClassModeSelect" in cnc_js
    assert "Per-Part Manufacturing Estimates" in cnc_js
    assert "assembly_plan" in cnc_js
