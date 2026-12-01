import math

import cadquery as cq
import pytest

from app.manufacturing.cnc.cost import (
    DEFAULT_CNC_COST_SETTINGS,
    estimate_cnc_cost,
    estimate_cnc_cost_from_shape,
    estimate_cnc_cost_from_step,
    validate_cnc_cost_settings,
    validate_quantity,
)
from app.manufacturing.cnc.timing import estimate_cnc_time_from_shape


def _drilled_plate():
    plate = cq.Workplane("XY").box(60, 40, 10)
    hole = cq.Workplane("XY").cylinder(12, 4)
    return plate.cut(hole).val()


def test_cnc_cost_breakdown_arithmetic_and_contract():
    part = _drilled_plate()
    result = estimate_cnc_cost_from_shape(part)

    assert result["estimation_mode"] == "preliminary_heuristic"
    assert result["currency"] == "INR"
    assert result["quantity"] == 1
    assert result["material"]["stock_mass_g"] > result["material"]["finished_part_mass_g"]

    cb = result["cost_breakdown"]
    expected_base = (
        cb["material_cost"]
        + cb["machine_cost"]
        + cb["setup_cost_per_part"]
        + cb["electricity_cost"]
        + cb["tooling_cost_per_part"]
        + cb["labor_cost"]
    )
    assert math.isclose(cb["base_cost"], expected_base, abs_tol=0.05)
    assert math.isclose(
        cb["production_cost"],
        cb["base_cost"] + cb["overhead_cost"],
        abs_tol=0.03,
    )
    assert math.isclose(
        cb["selling_price"],
        cb["production_cost"] + cb["profit"],
        abs_tol=0.03,
    )

    low, high = result["uncertainty_range"]["unit_selling_price_range"]
    assert low < cb["selling_price"] < high


def test_batch_quantity_amortizes_setup_and_tooling():
    part = _drilled_plate()
    time_result = estimate_cnc_time_from_shape(part)

    qty_1 = estimate_cnc_cost(time_result, quantity=1)
    qty_20 = estimate_cnc_cost(time_result, quantity=20)

    assert (
        qty_20["cost_breakdown"]["setup_cost_per_part"]
        < qty_1["cost_breakdown"]["setup_cost_per_part"]
    )
    assert (
        qty_20["cost_breakdown"]["tooling_cost_per_part"]
        < qty_1["cost_breakdown"]["tooling_cost_per_part"]
    )
    assert (
        qty_20["cost_breakdown"]["selling_price"]
        < qty_1["cost_breakdown"]["selling_price"]
    )
    assert (
        qty_20["batch_summary"]["total_selling_price"]
        > qty_1["batch_summary"]["total_selling_price"]
    )


def test_stainless_steel_costs_more_than_aluminum():
    part = _drilled_plate()

    alu = estimate_cnc_cost_from_shape(part, material="aluminum_6061")
    ss = estimate_cnc_cost_from_shape(part, material="stainless_steel_304")

    assert ss["material"]["stock_mass_g"] > alu["material"]["stock_mass_g"]
    assert ss["cost_breakdown"]["machine_cost"] > alu["cost_breakdown"]["machine_cost"]
    assert ss["cost_breakdown"]["selling_price"] > alu["cost_breakdown"]["selling_price"]


def test_custom_cost_settings_and_default_isolation():
    part = _drilled_plate()
    time_result = estimate_cnc_time_from_shape(part)

    custom = estimate_cnc_cost(
        time_result,
        quantity=2,
        settings={
            "material_price_per_kg": 1000.0,
            "overhead_percent": 0.0,
            "profit_margin_percent": 0.0,
            "labor_cost_per_part": 0.0,
        },
    )

    assert custom["material"]["stock_price_per_kg_inr"] == 1000.0
    assert custom["cost_breakdown"]["overhead_cost"] == 0.0
    assert custom["cost_breakdown"]["profit"] == 0.0
    assert (
        custom["cost_breakdown"]["selling_price"]
        == custom["cost_breakdown"]["base_cost"]
    )

    # Defaults must remain untouched
    assert DEFAULT_CNC_COST_SETTINGS["material_price_per_kg"] is None
    assert DEFAULT_CNC_COST_SETTINGS["overhead_percent"] == 15.0


def test_estimate_cnc_cost_from_step_roundtrip_and_errors(tmp_path):
    step_file = tmp_path / "cost_plate.step"
    cq.exporters.export(_drilled_plate(), str(step_file))

    result = estimate_cnc_cost_from_step(
        str(step_file),
        material="brass_360",
        quantity=5,
    )

    assert result["file_name"] == "cost_plate.step"
    assert result["material"]["key"] == "brass_360"
    assert result["quantity"] == 5
    assert result["cost_breakdown"]["selling_price"] > 0

    with pytest.raises(FileNotFoundError):
        estimate_cnc_cost_from_step(str(tmp_path / "missing.step"))

    with pytest.raises(ValueError, match="STEP"):
        estimate_cnc_cost_from_step(str(tmp_path / "model.stl"))


@pytest.mark.parametrize("bad_qty", [0, -3, 1.5, True, "10"])
def test_validate_quantity_rejects_invalid_values(bad_qty):
    with pytest.raises(ValueError):
        validate_quantity(bad_qty)


@pytest.mark.parametrize(
    "bad_settings",
    [
        "not_a_dict",
        {"unknown_key": 10},
        {"machine_rate_per_hour": True},
        {"setup_rate_per_hour": "fast"},
        {"machine_power_kw": -1.0},
        {"material_price_per_kg": float("nan")},
        {"profit_margin_percent": float("inf")},
    ],
)
def test_validate_cnc_cost_settings_rejects_invalid_values(bad_settings):
    with pytest.raises(ValueError):
        validate_cnc_cost_settings(bad_settings)


def test_estimate_cnc_cost_rejects_missing_or_invalid_time_payload():
    with pytest.raises(ValueError):
        estimate_cnc_cost("invalid")

    with pytest.raises(ValueError, match="Missing required machining time field"):
        estimate_cnc_cost({"material": {"key": "aluminum_6061"}})
