import sys
from pathlib import Path

# Import Pragma's cost engine from the current source location
ENGINE_DIR = Path(__file__).parent / "venv"
sys.path.insert(0, str(ENGINE_DIR))

import pytest
from cost_engine import estimate_cost, parse_print_time


# --------------------------------------------------
# TEST 1: PRINT TIME PARSING
# --------------------------------------------------

def test_parse_print_time_hours_and_minutes():
    assert parse_print_time("1h 20m") == 4800


def test_parse_print_time_minutes_and_seconds():
    assert parse_print_time("45m 30s") == 2730


def test_parse_print_time_days_hours_minutes():
    assert parse_print_time("2d 3h 10m") == 184200


# --------------------------------------------------
# TEST 2: MANUFACTURING COST CALCULATION
# --------------------------------------------------

def test_manufacturing_cost_calculation():
    manufacturing_data = {
        "filament_weight_g": 10.0,
        "print_time": "1h 20m",
    }

    result = estimate_cost(manufacturing_data)

    costs = result["cost_breakdown"]

    assert result["currency"] == "INR"

    assert costs["material_cost"] == 15.00
    assert costs["machine_cost"] == 26.67
    assert costs["electricity_cost"] == 12.80
    assert costs["labor_cost"] == 10.00

    assert costs["base_cost"] == 64.47
    assert costs["overhead_cost"] == 6.45
    assert costs["production_cost"] == 70.91
    assert costs["profit"] == 14.18
    assert costs["selling_price"] == 85.10


# --------------------------------------------------
# TEST 3: INVALID PRINT TIME
# --------------------------------------------------

def test_parse_print_time_invalid_input():
    with pytest.raises(ValueError):
        parse_print_time("invalid time")


# --------------------------------------------------
# TEST 4: MISSING MANUFACTURING DATA
# --------------------------------------------------

def test_estimate_cost_missing_filament_weight():
    manufacturing_data = {
        "print_time": "1h 20m",
    }

    with pytest.raises(ValueError, match="Missing manufacturing data"):
        estimate_cost(manufacturing_data)


# --------------------------------------------------
# TEST 5: NEGATIVE FILAMENT WEIGHT
# --------------------------------------------------

def test_estimate_cost_negative_filament_weight():
    manufacturing_data = {
        "filament_weight_g": -5.0,
        "print_time": "1h 20m",
    }

    with pytest.raises(ValueError, match="Filament weight cannot be negative"):
        estimate_cost(manufacturing_data)