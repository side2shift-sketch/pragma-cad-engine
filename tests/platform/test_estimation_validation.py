from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import configure_platform_services
from app.manufacturing.shared.validation import (
    CNC_TRANSPARENCY_STATEMENT,
    PRINTING_TRANSPARENCY_STATEMENT,
    filter_relevant_cnc_warnings,
    validate_workflow_estimate,
)
from main import app
from tests.conftest import TEST_STEP, TEST_STL


client = TestClient(app)


@pytest.fixture(autouse=True)
def isolated_db(tmp_path: Path):
    configure_platform_services(app, db_path=tmp_path / "validation_test.db")
    yield
    orch = getattr(app.state, "platform_orchestrator", None)
    if orch is not None:
        orch.shutdown()


def _sample_printing_result() -> dict:
    return {
        "workflow": "3d_printing",
        "process": "3d_printing",
        "geometry": {
            "dimensions_mm": {"x": 40.0, "y": 40.0, "z": 8.0},
            "volume_mm3": 9418.0,
            "surface_area_mm2": 3610.9,
        },
        "material_compatibility": {"material_key": "pla_generic"},
        "material_consumption": {
            "unit_filament_weight_g": 5.89,
            "total_filament_weight_g": 23.56,
        },
        "estimated_print_time": {
            "unit_print_time_sec": 1427,
            "total_print_time_sec": 5708,
        },
        "cost_estimate": {
            "currency": "INR",
            "quantity": 4,
            "unit_selling_price": 40.35,
            "batch_selling_price": 161.40,
            "unit_cost_breakdown": {
                "material_cost": 8.84,
                "machine_cost": 7.93,
                "electricity_cost": 3.81,
                "labor_cost": 10.0,
                "base_cost": 30.58,
                "overhead_cost": 3.06,
                "production_cost": 33.64,
                "profit": 6.71,
                "selling_price": 40.35,
            },
        },
        "quotation": {
            "quantity": 4,
            "unit_price": 40.35,
            "total_price": 161.40,
            "total_manufacturing_time_sec": 5708,
        },
    }


def _sample_cnc_result() -> dict:
    return {
        "workflow": "cnc_machining",
        "process": "cnc_machining",
        "geometry": {
            "dimensions_mm": {"x": 40.0, "y": 30.0, "z": 10.0},
            "volume_mm3": 11497.35,
            "surface_area_mm2": 3950.8,
        },
        "machining_time": {
            "time_breakdown": {
                "cycle_time_per_part_sec": 144.0,
                "setup_time_sec": 1500.0,
            }
        },
        "cost_estimate": {
            "currency": "INR",
            "quantity": 10,
            "material": {"key": "aluminum_6061", "stock_mass_g": 56.5},
            "cost_breakdown": {
                "material_cost": 20.0,
                "machine_cost": 24.0,
                "setup_cost_per_part": 20.0,
                "electricity_cost": 1.5,
                "tooling_cost_per_part": 5.0,
                "labor_cost": 40.0,
                "base_cost": 110.5,
                "overhead_cost": 16.58,
                "production_cost": 127.08,
                "profit": 25.42,
                "selling_price": 152.50,
            },
            "batch_summary": {
                "quantity": 10,
                "total_production_cost": 1270.8,
                "total_selling_price": 1525.0,
            },
        },
        "quotation": {
            "quantity": 10,
            "unit_price": 152.50,
            "total_price": 1525.0,
            "total_manufacturing_time_sec": 2940.0,
        },
    }


def test_validate_workflow_estimate_passes_consistent_payloads():
    p_check = validate_workflow_estimate(_sample_printing_result())
    assert p_check["valid"] is True
    assert p_check["status"] == "passed"
    assert p_check["issues"] == []

    c_check = validate_workflow_estimate(_sample_cnc_result())
    assert c_check["valid"] is True
    assert c_check["status"] == "passed"
    assert c_check["issues"] == []


def test_validate_workflow_estimate_detects_inconsistencies_without_mutating():
    bad_batch = deepcopy(_sample_printing_result())
    bad_batch["cost_estimate"]["batch_selling_price"] = 999.99
    res_batch = validate_workflow_estimate(bad_batch)
    assert res_batch["valid"] is False
    assert any("inconsistent with unit price" in i.lower() for i in res_batch["issues"])
    assert bad_batch["cost_estimate"]["batch_selling_price"] == 999.99

    bad_neg = deepcopy(_sample_printing_result())
    bad_neg["cost_estimate"]["unit_cost_breakdown"]["material_cost"] = -5.0
    res_neg = validate_workflow_estimate(bad_neg)
    assert res_neg["valid"] is False
    assert any("missing or has invalid values" in i.lower() for i in res_neg["issues"])

    bad_geom_time = deepcopy(_sample_cnc_result())
    bad_geom_time["geometry"]["dimensions_mm"] = None
    bad_geom_time["machining_time"]["time_breakdown"]["cycle_time_per_part_sec"] = -1.0
    bad_geom_time["cost_estimate"]["material"]["stock_mass_g"] = 0
    res_cnc = validate_workflow_estimate(bad_geom_time)
    assert res_cnc["valid"] is False
    assert len(res_cnc["issues"]) == 3


def test_filter_relevant_cnc_warnings_keeps_real_notices_only():
    raw = [
        "Time estimate is heuristic (MRR/feed-based) without CAM toolpath simulation, machine acceleration limits, or fixture collision checks.",
        "CNC cost estimate is preliminary and uses baseline shop rates and raw stock billet pricing without supplier quotes or scrap credit.",
        "STEP file contains 2 separate solids; single-part CNC analysis assumes one machined body.",
        "1 feature(s) require manual CAM review and are excluded from nominal feature cutting time.",
    ]
    filtered = filter_relevant_cnc_warnings(raw)
    assert filtered == [
        "STEP file contains 2 separate solids; single-part CNC analysis assumes one machined body.",
        "1 feature(s) require manual CAM review and are excluded from nominal feature cutting time.",
    ]


def test_live_printing_and_cnc_responses_include_phase5_quotation_transparency_validation():
    assert TEST_STL.exists()
    print_res = client.post(
        "/api/v1/printing/analyses?material=petg_generic&quantity=4&mode=sync",
        files={"file": (TEST_STL.name, TEST_STL.read_bytes(), "application/octet-stream")},
    )
    assert print_res.status_code == 200
    pdata = print_res.json()["result"]
    assert pdata["validation"]["valid"] is True
    assert pdata["quotation"]["process"] == "3d_printing"
    assert pdata["quotation"]["quantity"] == 4
    assert pdata["quotation"]["unit_price"] == pdata["cost_estimate"]["unit_selling_price"]
    assert pdata["quotation"]["total_price"] == pdata["cost_estimate"]["batch_selling_price"]
    assert pdata["quotation"]["total_manufacturing_time_basis"] == "linear_unit_time"
    assert pdata["transparency"]["basis_statement"] == PRINTING_TRANSPARENCY_STATEMENT
    assert pdata["transparency"]["how_calculated"]["title"] == "How this estimate was calculated"
    assert len(pdata["transparency"]["how_calculated"]["assumptions"]) >= 4

    assert TEST_STEP.exists()
    cnc_res = client.post(
        "/api/v1/cnc/analyses?material=mild_steel&quantity=10&mode=sync",
        files={"file": (TEST_STEP.name, TEST_STEP.read_bytes(), "application/octet-stream")},
    )
    assert cnc_res.status_code == 200
    cdata = cnc_res.json()["result"]
    assert cdata["validation"]["valid"] is True
    assert cdata["quotation"]["process"] == "cnc_machining"
    assert cdata["quotation"]["quantity"] == 10
    assert cdata["quotation"]["unit_price"] == cdata["cost_estimate"]["cost_breakdown"]["selling_price"]
    assert cdata["quotation"]["total_price"] == cdata["cost_estimate"]["batch_summary"]["total_selling_price"]
    assert cdata["quotation"]["total_manufacturing_time_basis"] == "shared_setup_plus_unit_cycles"

    expected_batch_sec = round(
        cdata["quotation"]["setup_time_sec"]
        + cdata["quotation"]["unit_manufacturing_time_sec"] * 10,
        2,
    )
    assert cdata["quotation"]["total_manufacturing_time_sec"] == expected_batch_sec
    assert cdata["transparency"]["basis_statement"] == CNC_TRANSPARENCY_STATEMENT
    assert len(cdata["transparency"]["how_calculated"]["assumptions"]) >= 5
    # Clean single-solid hole part should not show generic heuristic/layer boilerplate in warnings banner
    assert not any("heuristic (mrr/feed-based)" in w.lower() for w in cdata["warnings"])
    assert not any("cylindrical feature layer" in w.lower() for w in cdata["warnings"])
    assert cdata["limitations"]
