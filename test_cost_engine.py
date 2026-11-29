
import sys
from pathlib import Path
from cost_engine import estimate_cost, parse_print_time, validate_settings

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


# --------------------------------------------------
# TEST 6: CUSTOM SETTINGS OVERRIDE DEFAULTS
# --------------------------------------------------

def test_custom_settings_override_defaults():
    manufacturing_data = {
        "filament_weight_g": 10.0,
        "print_time": "1h 20m",
    }

    custom_settings = {
        "filament_price_per_gram": 2.50,
        "machine_rate_per_hour": 50.00,
    }

    result = estimate_cost(
        manufacturing_data,
        settings=custom_settings,
    )

    costs = result["cost_breakdown"]

    # Custom material price: 10g × ₹2.50
    assert costs["material_cost"] == 25.00

    # Custom machine rate: 1.3333 hours × ₹50/hour
    assert costs["machine_cost"] == 66.67

    # Unmodified settings should still use the default values
    assert costs["electricity_cost"] == 12.80
    assert costs["labor_cost"] == 10.00

    # Verify the custom settings are reflected in the output
    assert result["settings_used"]["filament_price_per_gram"] == 2.50
    assert result["settings_used"]["machine_rate_per_hour"] == 50.00


# --------------------------------------------------
# TEST 7: CUSTOM SETTINGS DO NOT MODIFY DEFAULTS
# --------------------------------------------------

def test_custom_settings_do_not_modify_default_settings():
    manufacturing_data = {
        "filament_weight_g": 10.0,
        "print_time": "1h 20m",
    }

    # First calculation using custom configuration
    estimate_cost(
        manufacturing_data,
        settings={
            "filament_price_per_gram": 5.00,
            "machine_rate_per_hour": 100.00,
        },
    )

    # Second calculation using the normal defaults
    default_result = estimate_cost(manufacturing_data)

    # Default values should remain unchanged
    costs = default_result["cost_breakdown"]

    assert costs["material_cost"] == 15.00
    assert costs["machine_cost"] == 26.67
    assert costs["electricity_cost"] == 12.80
    assert costs["selling_price"] == 85.10



# --------------------------------------------------
# TEST 8: NEGATIVE CONFIGURATION VALUE
# --------------------------------------------------

def test_validate_settings_rejects_negative_values():
    with pytest.raises(ValueError, match="cannot be negative"):
        validate_settings({
            "machine_rate_per_hour": -50
        })


# --------------------------------------------------
# TEST 9: UNKNOWN CONFIGURATION KEY
# --------------------------------------------------

def test_validate_settings_rejects_unknown_key():
    with pytest.raises(ValueError, match="Unknown configuration"):
        validate_settings({
            "machine_rate": 50
        })


# --------------------------------------------------
# TEST 10: NON-NUMERIC CONFIGURATION VALUE
# --------------------------------------------------

def test_validate_settings_rejects_non_numeric_values():
    with pytest.raises(ValueError, match="must be numeric"):
        validate_settings({
            "filament_price_per_gram": "expensive"
        })


# --------------------------------------------------
# TEST 11: BOOLEAN CONFIGURATION VALUE
# --------------------------------------------------

def test_validate_settings_rejects_boolean_values():
    with pytest.raises(ValueError, match="not boolean"):
        validate_settings({
            "labor_cost": True
        })


# --------------------------------------------------
# TEST 12: NAN AND INFINITY
# --------------------------------------------------

@pytest.mark.parametrize("invalid_value", [float("nan"), float("inf"), float("-inf")])
def test_validate_settings_rejects_non_finite_values(invalid_value):
    with pytest.raises(ValueError, match="finite number"):
        validate_settings({
            "machine_power_kw": invalid_value
        })


# --------------------------------------------------
# TEST 13: ZERO VALUES ARE VALID
# --------------------------------------------------

def test_validate_settings_accepts_zero_values():
    config = validate_settings({
        "labor_cost": 0,
        "overhead_percent": 0,
        "profit_margin_percent": 0,
    })

    assert config["labor_cost"] == 0
    assert config["overhead_percent"] == 0
    assert config["profit_margin_percent"] == 0
