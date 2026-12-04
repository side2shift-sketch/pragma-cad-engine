import math
from typing import Any

from app.manufacturing.cnc.cost import CNC_MATERIAL_RATES


# =====================================================================
# MATERIAL PROCESS METADATA (LINKS TO EXISTING PRAGMA MATERIAL KEYS)
# =====================================================================

MATERIAL_PROCESS_METADATA: dict[str, dict[str, Any]] = {
    "aluminum_6061": {
        "material_id": "aluminum_6061",
        "material_name": "Aluminum 6061-T6",
        "material_family": "aluminum_alloy",
        "material_grade": "6061-T6",
        "hardness": "~95 HB (solution heat-treated & artificially aged)",
        "parameter_source": "pragma_material_preset",
    },
    "brass_360": {
        "material_id": "brass_360",
        "material_name": "Free-Machining Brass C360",
        "material_family": "brass",
        "material_grade": "C36000 (Half-Hard)",
        "hardness": "~78 HRB",
        "parameter_source": "pragma_material_preset",
    },
    "mild_steel": {
        "material_id": "mild_steel",
        "material_name": "Mild / Carbon Steel (1018/A36)",
        "material_family": "mild_carbon_steel",
        "material_grade": "AISI 1018 / ASTM A36",
        "hardness": "~126 HB (annealed/cold-drawn)",
        "parameter_source": "pragma_material_preset",
    },
    "stainless_steel_304": {
        "material_id": "stainless_steel_304",
        "material_name": "Stainless Steel 304",
        "material_family": "stainless_steel",
        "material_grade": "AISI 304 Austenitic",
        "hardness": "~170-200 HB (work-hardening)",
        "parameter_source": "pragma_material_preset",
    },
    "acetal_pom": {
        "material_id": "acetal_pom",
        "material_name": "Acetal / Delrin (POM)",
        "material_family": "engineering_plastic",
        "material_grade": "POM-H / POM-C Homopolymer/Copolymer",
        "hardness": "~85 Shore D / Rockwell M94",
        "parameter_source": "pragma_material_preset",
    },
}


TOOL_CATEGORIES: dict[str, dict[str, Any]] = {
    "end_mill": {
        "label": "Solid Carbide End Mill",
        "default_tool_material": "carbide",
        "default_diameter_mm": 10.0,
        "default_teeth_count": 4,
        "applicable_families": {"milling"},
    },
    "face_mill": {
        "label": "Indexable Face Mill",
        "default_tool_material": "carbide",
        "default_diameter_mm": 50.0,
        "default_teeth_count": 5,
        "applicable_families": {"facing"},
    },
    "twist_drill": {
        "label": "Twist Drill",
        "default_tool_material": "carbide",
        "default_diameter_mm": 8.0,
        "default_teeth_count": 2,
        "applicable_families": {"drilling"},
    },
    "turning_insert": {
        "label": "Indexable Turning Insert",
        "default_tool_material": "carbide",
        "default_diameter_mm": None,  # Workpiece OD used for surface speed
        "default_teeth_count": 1,
        "applicable_families": {"turning"},
    },
    "boring_bar": {
        "label": "Precision Boring Bar",
        "default_tool_material": "carbide",
        "default_diameter_mm": 16.0,
        "default_teeth_count": 1,
        "applicable_families": {"boring"},
    },
}

KNOWN_TOOL_MATERIALS = {"carbide", "hss"}

OPERATION_FAMILY_MAP: dict[str, dict[str, str]] = {
    "drilling": {"family": "drilling", "default_tool_type": "twist_drill"},
    "micro_drilling": {"family": "drilling", "default_tool_type": "twist_drill"},
    "boring": {"family": "boring", "default_tool_type": "boring_bar"},
    "counterboring": {"family": "milling", "default_tool_type": "end_mill"},
    "helical_milling": {"family": "milling", "default_tool_type": "end_mill"},
    "profile_milling": {"family": "milling", "default_tool_type": "end_mill"},
    "contour_milling": {"family": "milling", "default_tool_type": "end_mill"},
    "pocket_milling": {"family": "milling", "default_tool_type": "end_mill"},
    "slot_milling": {"family": "milling", "default_tool_type": "end_mill"},
    "milling": {"family": "milling", "default_tool_type": "end_mill"},
    "bulk_roughing": {"family": "milling", "default_tool_type": "end_mill"},
    "facing": {"family": "facing", "default_tool_type": "face_mill"},
    "turning": {"family": "turning", "default_tool_type": "turning_insert"},
}

COMPATIBLE_TOOL_FAMILIES: dict[str, set[str]] = {
    "milling": {"end_mill", "face_mill"},
    "facing": {"face_mill", "end_mill"},
    "drilling": {"twist_drill"},
    "turning": {"turning_insert"},
    "boring": {"boring_bar", "end_mill"},
}


# Conservative engineering reference ranges for preliminary estimation only
# (NOT manufacturer tool-catalogue or machine-validated cutting data).
# Keyed by: (material_id, operation_family, tool_material)
ENGINEERING_REFERENCE_CUTTING_DATA: dict[tuple[str, str, str], dict[str, Any]] = {
    # Aluminum 6061-T6
    ("aluminum_6061", "milling", "carbide"): {
        "vc_m_per_min": 220.0,
        "vc_range": [150.0, 350.0],
        "fz_mm_per_tooth": 0.06,
        "fz_range": [0.03, 0.12],
        "ap_factor_of_d": 0.50,
        "ae_factor_of_d": 0.40,
        "recommended_teeth": 3,
        "coating": "uncoated_polished",
        "conditions": "General flood/mist coolant roughing-to-semi-finish with 3-flute carbide.",
    },
    ("aluminum_6061", "milling", "hss"): {
        "vc_m_per_min": 90.0,
        "vc_range": [60.0, 140.0],
        "fz_mm_per_tooth": 0.04,
        "fz_range": [0.02, 0.08],
        "ap_factor_of_d": 0.35,
        "ae_factor_of_d": 0.30,
        "recommended_teeth": 2,
        "coating": "uncoated_bright",
        "conditions": "HSS 2-flute baseline milling with coolant.",
    },
    ("aluminum_6061", "facing", "carbide"): {
        "vc_m_per_min": 280.0,
        "vc_range": [180.0, 450.0],
        "fz_mm_per_tooth": 0.10,
        "fz_range": [0.05, 0.18],
        "ap_mm": 1.5,
        "ae_factor_of_d": 0.70,
        "recommended_teeth": 5,
        "coating": "uncoated_ground_insert",
        "conditions": "Face milling 6061-T6 stock allowance.",
    },
    ("aluminum_6061", "drilling", "carbide"): {
        "vc_m_per_min": 140.0,
        "vc_range": [90.0, 220.0],
        "f_rev_mm_per_rev": 0.14,
        "f_rev_range": [0.06, 0.25],
        "recommended_teeth": 2,
        "coating": "uncoated_polished",
        "conditions": "General-purpose solid carbide twist drill in 6061-T6.",
    },
    ("aluminum_6061", "drilling", "hss"): {
        "vc_m_per_min": 70.0,
        "vc_range": [45.0, 100.0],
        "f_rev_mm_per_rev": 0.10,
        "f_rev_range": [0.05, 0.18],
        "recommended_teeth": 2,
        "coating": "bright_or_tin",
        "conditions": "HSS twist drill with flood coolant.",
    },
    ("aluminum_6061", "turning", "carbide"): {
        "vc_m_per_min": 300.0,
        "vc_range": [200.0, 500.0],
        "f_rev_mm_per_rev": 0.18,
        "f_rev_range": [0.08, 0.35],
        "ap_mm": 1.5,
        "coating": "uncoated_ground_positive",
        "conditions": "Positive-rake carbide turning insert for 6061-T6.",
    },
    ("aluminum_6061", "boring", "carbide"): {
        "vc_m_per_min": 200.0,
        "vc_range": [120.0, 320.0],
        "f_rev_mm_per_rev": 0.10,
        "f_rev_range": [0.04, 0.20],
        "ap_mm": 0.5,
        "coating": "uncoated_positive",
        "conditions": "Finish/semi-finish boring in 6061-T6.",
    },
    # Free-Machining Brass C360
    ("brass_360", "milling", "carbide"): {
        "vc_m_per_min": 200.0,
        "vc_range": [140.0, 300.0],
        "fz_mm_per_tooth": 0.07,
        "fz_range": [0.03, 0.12],
        "ap_factor_of_d": 0.50,
        "ae_factor_of_d": 0.40,
        "recommended_teeth": 4,
        "coating": "TiAlN",
        "conditions": "Carbide milling in C36000 free-machining brass.",
    },
    ("brass_360", "facing", "carbide"): {
        "vc_m_per_min": 240.0,
        "vc_range": [160.0, 360.0],
        "fz_mm_per_tooth": 0.10,
        "fz_range": [0.05, 0.16],
        "ap_mm": 1.5,
        "ae_factor_of_d": 0.70,
        "recommended_teeth": 5,
        "coating": "TiAlN",
        "conditions": "Indexable carbide face milling in C36000 brass.",
    },
    ("brass_360", "drilling", "carbide"): {
        "vc_m_per_min": 120.0,
        "vc_range": [80.0, 180.0],
        "f_rev_mm_per_rev": 0.15,
        "f_rev_range": [0.07, 0.24],
        "recommended_teeth": 2,
        "coating": "TiN",
        "conditions": "Carbide drilling in free-machining brass.",
    },
    ("brass_360", "drilling", "hss"): {
        "vc_m_per_min": 65.0,
        "vc_range": [45.0, 95.0],
        "f_rev_mm_per_rev": 0.11,
        "f_rev_range": [0.05, 0.18],
        "recommended_teeth": 2,
        "coating": "uncoated",
        "conditions": "Zero-rake HSS drill recommended for brass.",
    },
    ("brass_360", "turning", "carbide"): {
        "vc_m_per_min": 260.0,
        "vc_range": [180.0, 400.0],
        "f_rev_mm_per_rev": 0.18,
        "f_rev_range": [0.08, 0.30],
        "ap_mm": 1.5,
        "coating": "TiN_PVD",
        "conditions": "Carbide turning insert in C36000 brass.",
    },
    ("brass_360", "boring", "carbide"): {
        "vc_m_per_min": 180.0,
        "vc_range": [120.0, 260.0],
        "f_rev_mm_per_rev": 0.10,
        "f_rev_range": [0.04, 0.18],
        "ap_mm": 0.5,
        "coating": "TiN_PVD",
        "conditions": "Boring in C36000 brass.",
    },
    # Mild / Carbon Steel (1018 / A36)
    ("mild_steel", "milling", "carbide"): {
        "vc_m_per_min": 130.0,
        "vc_range": [90.0, 180.0],
        "fz_mm_per_tooth": 0.05,
        "fz_range": [0.025, 0.09],
        "ap_factor_of_d": 0.40,
        "ae_factor_of_d": 0.25,
        "recommended_teeth": 4,
        "coating": "TiAlN",
        "conditions": "Coated carbide end milling in AISI 1018 mild steel.",
    },
    ("mild_steel", "milling", "hss"): {
        "vc_m_per_min": 35.0,
        "vc_range": [25.0, 50.0],
        "fz_mm_per_tooth": 0.03,
        "fz_range": [0.015, 0.06],
        "ap_factor_of_d": 0.25,
        "ae_factor_of_d": 0.25,
        "recommended_teeth": 4,
        "coating": "TiN",
        "conditions": "HSS end milling in low-carbon steel.",
    },
    ("mild_steel", "facing", "carbide"): {
        "vc_m_per_min": 160.0,
        "vc_range": [110.0, 230.0],
        "fz_mm_per_tooth": 0.12,
        "fz_range": [0.06, 0.20],
        "ap_mm": 1.2,
        "ae_factor_of_d": 0.65,
        "recommended_teeth": 5,
        "coating": "CVD_TiCN_Al2O3",
        "conditions": "Carbide face milling in mild steel.",
    },
    ("mild_steel", "drilling", "carbide"): {
        "vc_m_per_min": 80.0,
        "vc_range": [55.0, 115.0],
        "f_rev_mm_per_rev": 0.12,
        "f_rev_range": [0.05, 0.22],
        "recommended_teeth": 2,
        "coating": "TiAlN",
        "conditions": "Coated solid carbide twist drill in 1018 mild steel.",
    },
    ("mild_steel", "drilling", "hss"): {
        "vc_m_per_min": 28.0,
        "vc_range": [20.0, 40.0],
        "f_rev_mm_per_rev": 0.08,
        "f_rev_range": [0.04, 0.15],
        "recommended_teeth": 2,
        "coating": "TiN_or_oxide",
        "conditions": "HSS twist drill in mild steel with coolant.",
    },
    ("mild_steel", "turning", "carbide"): {
        "vc_m_per_min": 180.0,
        "vc_range": [120.0, 260.0],
        "f_rev_mm_per_rev": 0.16,
        "f_rev_range": [0.08, 0.28],
        "ap_mm": 1.2,
        "coating": "CVD_TiCN_Al2O3",
        "conditions": "CVD-coated carbide insert turning AISI 1018 steel.",
    },
    ("mild_steel", "boring", "carbide"): {
        "vc_m_per_min": 120.0,
        "vc_range": [80.0, 170.0],
        "f_rev_mm_per_rev": 0.09,
        "f_rev_range": [0.04, 0.16],
        "ap_mm": 0.4,
        "coating": "PVD_TiAlN",
        "conditions": "Semi-finish boring in mild steel.",
    },
    # Stainless Steel 304
    ("stainless_steel_304", "milling", "carbide"): {
        "vc_m_per_min": 80.0,
        "vc_range": [55.0, 120.0],
        "fz_mm_per_tooth": 0.04,
        "fz_range": [0.02, 0.07],
        "ap_factor_of_d": 0.30,
        "ae_factor_of_d": 0.20,
        "recommended_teeth": 4,
        "coating": "AlTiN",
        "conditions": "Rigid climb milling with flood coolant to avoid work-hardening 304.",
    },
    ("stainless_steel_304", "milling", "hss"): {
        "vc_m_per_min": 20.0,
        "vc_range": [15.0, 30.0],
        "fz_mm_per_tooth": 0.025,
        "fz_range": [0.012, 0.045],
        "ap_factor_of_d": 0.20,
        "ae_factor_of_d": 0.20,
        "recommended_teeth": 4,
        "coating": "Co_HSS_TiAlN",
        "conditions": "M42 cobalt HSS milling at conservative speed in 304.",
    },
    ("stainless_steel_304", "facing", "carbide"): {
        "vc_m_per_min": 100.0,
        "vc_range": [70.0, 140.0],
        "fz_mm_per_tooth": 0.09,
        "fz_range": [0.05, 0.14],
        "ap_mm": 1.0,
        "ae_factor_of_d": 0.60,
        "recommended_teeth": 5,
        "coating": "PVD_TiAlN",
        "conditions": "Positive-geometry carbide face milling in 304 stainless.",
    },
    ("stainless_steel_304", "drilling", "carbide"): {
        "vc_m_per_min": 55.0,
        "vc_range": [35.0, 80.0],
        "f_rev_mm_per_rev": 0.09,
        "f_rev_range": [0.04, 0.16],
        "recommended_teeth": 2,
        "coating": "TiAlN",
        "conditions": "Steady positive feed (avoid dwelling) in 304 stainless.",
    },
    ("stainless_steel_304", "drilling", "hss"): {
        "vc_m_per_min": 16.0,
        "vc_range": [12.0, 24.0],
        "f_rev_mm_per_rev": 0.06,
        "f_rev_range": [0.03, 0.12],
        "recommended_teeth": 2,
        "coating": "cobalt_hss",
        "conditions": "Cobalt HSS twist drill in 304 stainless.",
    },
    ("stainless_steel_304", "turning", "carbide"): {
        "vc_m_per_min": 115.0,
        "vc_range": [80.0, 165.0],
        "f_rev_mm_per_rev": 0.14,
        "f_rev_range": [0.06, 0.24],
        "ap_mm": 1.0,
        "coating": "PVD_AlTiN",
        "conditions": "Sharp positive-rake PVD carbide turning insert in 304.",
    },
    ("stainless_steel_304", "boring", "carbide"): {
        "vc_m_per_min": 80.0,
        "vc_range": [55.0, 120.0],
        "f_rev_mm_per_rev": 0.07,
        "f_rev_range": [0.03, 0.12],
        "ap_mm": 0.35,
        "coating": "PVD_AlTiN",
        "conditions": "Boring in 304 stainless with flood coolant.",
    },
    # Acetal / Delrin (POM)
    ("acetal_pom", "milling", "carbide"): {
        "vc_m_per_min": 250.0,
        "vc_range": [150.0, 400.0],
        "fz_mm_per_tooth": 0.08,
        "fz_range": [0.04, 0.15],
        "ap_factor_of_d": 0.60,
        "ae_factor_of_d": 0.45,
        "recommended_teeth": 2,
        "coating": "uncoated_sharp_polished",
        "conditions": "Sharp low-flute carbide tool with air blast / cool mist to prevent melting.",
    },
    ("acetal_pom", "facing", "carbide"): {
        "vc_m_per_min": 260.0,
        "vc_range": [160.0, 400.0],
        "fz_mm_per_tooth": 0.12,
        "fz_range": [0.06, 0.20],
        "ap_mm": 1.5,
        "ae_factor_of_d": 0.70,
        "recommended_teeth": 4,
        "coating": "uncoated_sharp",
        "conditions": "High-shear facing in POM with chip evacuation.",
    },
    ("acetal_pom", "drilling", "carbide"): {
        "vc_m_per_min": 110.0,
        "vc_range": [60.0, 180.0],
        "f_rev_mm_per_rev": 0.16,
        "f_rev_range": [0.08, 0.28],
        "recommended_teeth": 2,
        "coating": "uncoated_polished",
        "conditions": "Peck cycle recommended for heat control in POM.",
    },
    ("acetal_pom", "drilling", "hss"): {
        "vc_m_per_min": 75.0,
        "vc_range": [45.0, 120.0],
        "f_rev_mm_per_rev": 0.12,
        "f_rev_range": [0.06, 0.22],
        "recommended_teeth": 2,
        "coating": "uncoated_polished",
        "conditions": "HSS drill in POM with air/mist cooling.",
    },
    ("acetal_pom", "turning", "carbide"): {
        "vc_m_per_min": 250.0,
        "vc_range": [150.0, 400.0],
        "f_rev_mm_per_rev": 0.18,
        "f_rev_range": [0.08, 0.30],
        "ap_mm": 1.5,
        "coating": "uncoated_ground_positive",
        "conditions": "Sharp positive-rake insert turning POM.",
    },
    ("acetal_pom", "boring", "carbide"): {
        "vc_m_per_min": 180.0,
        "vc_range": [100.0, 280.0],
        "f_rev_mm_per_rev": 0.10,
        "f_rev_range": [0.05, 0.18],
        "ap_mm": 0.5,
        "coating": "uncoated_sharp",
        "conditions": "Sharp boring bar in POM.",
    },
}


# =====================================================================
# STRICT NUMERIC VALIDATORS (NEVER SILENTLY CLAMP INVALID INPUTS)
# =====================================================================


def _require_positive_finite(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be numeric, got {type(value).__name__}.")
    num = float(value)
    if not math.isfinite(num) or num <= 0.0:
        raise ValueError(f"{label} must be a positive finite number (> 0).")
    return num


def _require_positive_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{label} must be a positive integer (>= 1).")
    return int(value)


# =====================================================================
# CORE MACHINING FORMULAS (EXPLICIT UNITS, INDEPENDENTLY TESTABLE)
# =====================================================================


def calculate_spindle_speed_rpm(
    cutting_speed_m_per_min: float,
    diameter_mm: float,
) -> float:
    """n = (1000 * Vc) / (pi * D) [RPM] from Vc [m/min] and D [mm]."""

    vc = _require_positive_finite(cutting_speed_m_per_min, "Cutting speed Vc (m/min)")
    d = _require_positive_finite(diameter_mm, "Cutting diameter D (mm)")
    return round((1000.0 * vc) / (math.pi * d), 2)


def calculate_cutting_speed_m_per_min(
    diameter_mm: float,
    spindle_speed_rpm: float,
) -> float:
    """Vc = (pi * D * n) / 1000 [m/min] from D [mm] and n [RPM]."""

    d = _require_positive_finite(diameter_mm, "Cutting diameter D (mm)")
    n = _require_positive_finite(spindle_speed_rpm, "Spindle speed n (RPM)")
    return round((math.pi * d * n) / 1000.0, 2)


def calculate_milling_feed_rate_mm_per_min(
    feed_per_tooth_mm: float,
    teeth_count: int,
    spindle_speed_rpm: float,
) -> float:
    """Vf = fz * z * n [mm/min]."""

    fz = _require_positive_finite(feed_per_tooth_mm, "Feed per tooth fz (mm/tooth)")
    z = _require_positive_int(teeth_count, "Number of teeth z")
    n = _require_positive_finite(spindle_speed_rpm, "Spindle speed n (RPM)")
    return round(fz * z * n, 2)


def calculate_turning_feed_rate_mm_per_min(
    feed_per_rev_mm: float,
    spindle_speed_rpm: float,
) -> float:
    """Vf = f * n [mm/min] for turning."""

    f_rev = _require_positive_finite(feed_per_rev_mm, "Feed per revolution f (mm/rev)")
    n = _require_positive_finite(spindle_speed_rpm, "Spindle speed n (RPM)")
    return round(f_rev * n, 2)


def calculate_drilling_feed_rate_mm_per_min(
    feed_per_rev_mm: float,
    spindle_speed_rpm: float,
) -> float:
    """Vf = f * n [mm/min] for drilling."""

    f_rev = _require_positive_finite(feed_per_rev_mm, "Feed per revolution f (mm/rev)")
    n = _require_positive_finite(spindle_speed_rpm, "Spindle speed n (RPM)")
    return round(f_rev * n, 2)


def calculate_milling_mrr_mm3_per_min(
    axial_doc_mm: float,
    radial_woc_mm: float,
    feed_rate_mm_per_min: float,
) -> float:
    """MRR = ap * ae * Vf [mm^3/min] for milling."""

    ap = _require_positive_finite(axial_doc_mm, "Axial depth of cut ap (mm)")
    ae = _require_positive_finite(radial_woc_mm, "Radial width of cut ae (mm)")
    vf = _require_positive_finite(feed_rate_mm_per_min, "Feed rate Vf (mm/min)")
    return round(ap * ae * vf, 2)


def calculate_turning_mrr_mm3_per_min(
    cutting_speed_m_per_min: float,
    depth_of_cut_mm: float,
    feed_per_rev_mm: float,
) -> float:
    """MRR = 1000 * Vc * ap * f [mm^3/min] for turning."""

    vc = _require_positive_finite(cutting_speed_m_per_min, "Cutting speed Vc (m/min)")
    ap = _require_positive_finite(depth_of_cut_mm, "Depth of cut ap (mm)")
    f_rev = _require_positive_finite(feed_per_rev_mm, "Feed per revolution f (mm/rev)")
    return round(1000.0 * vc * ap * f_rev, 2)


def calculate_theoretical_cutting_time_min(
    travel_length_mm: float,
    feed_rate_mm_per_min: float,
) -> float:
    """t = L / Vf [minutes] theoretical cutting engagement time."""

    length = _require_positive_finite(travel_length_mm, "Machining travel length L (mm)")
    vf = _require_positive_finite(feed_rate_mm_per_min, "Feed rate Vf (mm/min)")
    return round(length / vf, 4)


# =====================================================================
# VALIDATION & PROVENANCE BUILDERS
# =====================================================================


ALLOWED_OVERRIDE_KEYS = {
    "tool_id",
    "tool_type",
    "tool_material",
    "coating",
    "tool_diameter_mm",
    "teeth_count",
    "max_rpm",
    "cutting_speed_m_per_min",
    "spindle_speed_rpm",
    "feed_per_tooth_mm",
    "feed_per_rev_mm",
    "depth_of_cut_mm",
    "width_of_cut_mm",
    "specific_cutting_energy_n_per_mm2",
    "cutting_data_source",
}


def validate_parameter_overrides(overrides: Any) -> dict[str, Any]:
    """Validate optional user-supplied cutting tool and parameter overrides."""

    if overrides is None:
        return {}
    if not isinstance(overrides, dict):
        raise ValueError("'parameter_overrides' must be a dictionary.")

    unknown = set(overrides) - ALLOWED_OVERRIDE_KEYS
    if unknown:
        raise ValueError(
            f"Unknown machining parameter override key(s): {', '.join(sorted(unknown))}"
        )

    cleaned: dict[str, Any] = {}
    for text_key in ("tool_id", "coating", "cutting_data_source"):
        if overrides.get(text_key) is not None:
            val = str(overrides[text_key]).strip()
            if not val:
                raise ValueError(f"Override '{text_key}' cannot be empty.")
            cleaned[text_key] = val[:100]

    if overrides.get("tool_type") is not None:
        tt = str(overrides["tool_type"]).strip().lower()
        if tt not in TOOL_CATEGORIES:
            raise ValueError(
                f"Unsupported tool_type '{tt}'. Supported: {', '.join(sorted(TOOL_CATEGORIES))}"
            )
        cleaned["tool_type"] = tt

    if overrides.get("tool_material") is not None:
        tm = str(overrides["tool_material"]).strip().lower()
        if not tm:
            raise ValueError("Override 'tool_material' cannot be empty.")
        cleaned["tool_material"] = tm

    if overrides.get("teeth_count") is not None:
        cleaned["teeth_count"] = _require_positive_int(
            overrides["teeth_count"], "Override 'teeth_count'"
        )

    for num_key, label in (
        ("tool_diameter_mm", "Tool diameter (mm)"),
        ("max_rpm", "Max tool RPM"),
        ("cutting_speed_m_per_min", "Cutting speed Vc (m/min)"),
        ("spindle_speed_rpm", "Spindle speed n (RPM)"),
        ("feed_per_tooth_mm", "Feed per tooth fz (mm/tooth)"),
        ("feed_per_rev_mm", "Feed per revolution f (mm/rev)"),
        ("depth_of_cut_mm", "Depth of cut ap (mm)"),
        ("width_of_cut_mm", "Width of cut ae (mm)"),
        ("specific_cutting_energy_n_per_mm2", "Specific cutting energy kc (N/mm^2)"),
    ):
        if overrides.get(num_key) is not None:
            cleaned[num_key] = _require_positive_finite(overrides[num_key], label)

    return cleaned


def _param_entry(
    *,
    name: str,
    value: float | int | None,
    unit: str,
    source: str,
    calculation_method: str,
    material_id: str,
    tool_id: str | None,
    operation_type: str,
    validation_status: str = "valid",
    inputs_used: dict[str, Any] | None = None,
    reference_range: list[float] | None = None,
    assumptions: list[str] | None = None,
) -> dict[str, Any]:
    within_range = None
    if (
        value is not None
        and reference_range is not None
        and len(reference_range) == 2
    ):
        within_range = (
            float(reference_range[0]) <= float(value) <= float(reference_range[1])
        )
    return {
        "parameter_name": name,
        "value": value,
        "unit": unit,
        "source": source,
        "calculation_method": calculation_method,
        "inputs_used": inputs_used or {},
        "applicable_material": material_id,
        "applicable_tool": tool_id,
        "applicable_operation": operation_type,
        "reference_range": reference_range,
        "within_reference_range": within_range,
        "validation_status": validation_status,
        "assumptions": assumptions or [],
    }


def resolve_material_descriptor(material_id: str) -> dict[str, Any]:
    """Return structured workpiece material descriptor linking existing PRAGMA presets."""

    if not isinstance(material_id, str) or not material_id.strip():
        raise ValueError("material_id must be a non-empty string.")
    key = material_id.strip().lower()
    if key in MATERIAL_PROCESS_METADATA:
        return dict(MATERIAL_PROCESS_METADATA[key])

    if key in CNC_MATERIAL_RATES:
        return {
            "material_id": key,
            "material_name": CNC_MATERIAL_RATES[key].get("label", key),
            "material_family": "unclassified_material_family",
            "material_grade": None,
            "hardness": None,
            "parameter_source": "pragma_material_preset_no_cutting_metadata",
        }

    return {
        "material_id": key,
        "material_name": key,
        "material_family": "unknown",
        "material_grade": None,
        "hardness": None,
        "parameter_source": "missing",
    }


def resolve_tool_spec(
    *,
    operation_type: str,
    feature_diameter_mm: float | None = None,
    overrides: dict[str, Any] | None = None,
    ref_entry: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve cutting tool configuration and validate operation/tool compatibility."""

    op_meta = OPERATION_FAMILY_MAP.get(operation_type)
    if op_meta is None:
        raise ValueError(f"Unsupported machining operation '{operation_type}'.")
    op_family = op_meta["family"]
    ovr = overrides or {}

    tool_type = ovr.get("tool_type") or op_meta["default_tool_type"]
    if tool_type not in TOOL_CATEGORIES:
        raise ValueError(f"Unsupported tool type '{tool_type}'.")

    allowed_tools = COMPATIBLE_TOOL_FAMILIES.get(op_family, set())
    if tool_type not in allowed_tools:
        raise ValueError(
            f"Incompatible tool '{tool_type}' for operation '{operation_type}' "
            f"(compatible tools: {', '.join(sorted(allowed_tools))})."
        )

    cat_defaults = TOOL_CATEGORIES[tool_type]
    tool_material = ovr.get("tool_material") or cat_defaults["default_tool_material"]
    coating = ovr.get("coating") or (ref_entry.get("coating") if ref_entry else None)

    if ovr.get("tool_diameter_mm") is not None:
        diameter_mm = float(ovr["tool_diameter_mm"])
        diameter_source = "user_supplied"
    elif tool_type in {"twist_drill", "boring_bar", "turning_insert"} and feature_diameter_mm is not None:
        diameter_mm = float(feature_diameter_mm)
        diameter_source = "cad_feature_geometry"
    elif op_family == "milling" and feature_diameter_mm is not None and operation_type in {"counterboring", "helical_milling"}:
        # Conservative tool diameter below feature bore diameter for helical/counterbore interpolation
        diameter_mm = round(max(2.0, min(float(feature_diameter_mm) * 0.65, 20.0)), 2)
        diameter_source = "heuristic_from_feature_geometry"
    else:
        diameter_mm = cat_defaults["default_diameter_mm"]
        diameter_source = "default_tool_placeholder" if diameter_mm is not None else "missing"

    teeth_count = (
        ovr.get("teeth_count")
        or (ref_entry.get("recommended_teeth") if ref_entry else None)
        or cat_defaults["default_teeth_count"]
    )
    tool_id = ovr.get("tool_id") or (
        f"{tool_type}_{tool_material}_{round(diameter_mm, 1)}mm"
        if diameter_mm is not None
        else f"{tool_type}_{tool_material}"
    )

    return {
        "tool_id": tool_id,
        "tool_type": tool_type,
        "tool_label": cat_defaults["label"],
        "tool_material": tool_material,
        "coating": coating,
        "cutting_diameter_mm": diameter_mm,
        "diameter_source": diameter_source,
        "teeth_count": teeth_count,
        "max_rpm": ovr.get("max_rpm"),
        "tool_data_source": (
            "user_supplied"
            if any(k in ovr for k in ("tool_id", "tool_type", "tool_material", "tool_diameter_mm", "teeth_count"))
            else ("configured_engineering_reference" if ref_entry else "default_tool_placeholder")
        ),
    }


def _resolve_cutting_data_entry(
    *,
    material_id: str,
    op_family: str,
    tool_material: str,
    configured_cutting_data: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """
    Source hierarchy:
    1. Configured & verified shop cutting data (`configured_cutting_data`)
    2. Manufacturer-sourced entries (if `source == 'manufacturer_sourced'` in config)
    3. Configured engineering reference data (`ENGINEERING_REFERENCE_CUTTING_DATA`)
    4. None (missing cutting data)
    """

    if isinstance(configured_cutting_data, dict):
        mat_cfg = configured_cutting_data.get(material_id) or {}
        if isinstance(mat_cfg, dict):
            op_cfg = mat_cfg.get(op_family) or {}
            if isinstance(op_cfg, dict) and op_cfg:
                src = str(op_cfg.get("source") or "configured_verified_cutting_data")
                return dict(op_cfg), src

    ref = ENGINEERING_REFERENCE_CUTTING_DATA.get((material_id, op_family, tool_material))
    if ref is not None:
        return dict(ref), "configured_engineering_reference"

    return None, "missing"


# =====================================================================
# SINGLE-OPERATION RECOMMENDATION ENGINE
# =====================================================================


def recommend_operation_parameters(
    *,
    operation_id: str,
    operation_type: str,
    material_id: str,
    feature_id: str | None = None,
    feature_diameter_mm: float | None = None,
    travel_length_mm: float | None = None,
    removed_volume_cm3: float | None = None,
    stock_allowance_mm: float | None = None,
    axis_label: str | None = None,
    overrides: dict[str, Any] | None = None,
    configured_cutting_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Calculate and validate machining parameters for one inferred operation with full
    source provenance and explicit missing-data reporting.
    """

    mat_desc = resolve_material_descriptor(material_id)
    mat_key = mat_desc["material_id"]
    clean_ovr = validate_parameter_overrides(overrides)

    # Explicitly handle unsupported operations
    if operation_type not in OPERATION_FAMILY_MAP:
        return {
            "operation_id": operation_id,
            "feature_id": feature_id,
            "operation_type": operation_type,
            "operation_family": "unsupported",
            "workpiece_material": mat_desc,
            "tool": None,
            "cutting_speed": None,
            "spindle_speed": None,
            "feed_per_tooth": None,
            "feed_per_revolution": None,
            "feed_rate": None,
            "depth_of_cut": None,
            "width_of_cut": None,
            "material_removal_rate": None,
            "estimated_cutting_time": None,
            "axis_label": axis_label,
            "specific_cutting_energy": None,
            "data_source": "unavailable",
            "validation_status": "unsupported_operation",
            "assumptions": [],
            "warnings": [
                f"Operation '{operation_type}' is not supported by the machining parameter engine; manual CAM engineering review required."
            ],
            "missing_inputs": ["supported_operation_classification"],
        }

    op_family = OPERATION_FAMILY_MAP[operation_type]["family"]
    ovr_tool_mat = clean_ovr.get("tool_material") or TOOL_CATEGORIES[
        clean_ovr.get("tool_type") or OPERATION_FAMILY_MAP[operation_type]["default_tool_type"]
    ]["default_tool_material"]

    ref_entry, ref_source = _resolve_cutting_data_entry(
        material_id=mat_key,
        op_family=op_family,
        tool_material=ovr_tool_mat,
        configured_cutting_data=configured_cutting_data,
    )

    tool = resolve_tool_spec(
        operation_type=operation_type,
        feature_diameter_mm=feature_diameter_mm,
        overrides=clean_ovr,
        ref_entry=ref_entry,
    )
    tool_id = tool["tool_id"]
    d_mm = tool["cutting_diameter_mm"]
    z_teeth = int(tool["teeth_count"])

    warnings: list[str] = []
    missing_inputs: list[str] = []
    assumptions: list[str] = []

    if mat_desc["parameter_source"] == "missing":
        missing_inputs.append(f"material_metadata:{mat_key}")
    if d_mm is None:
        missing_inputs.append("cutting_diameter_mm")

    # Resolve Vc or user-supplied n
    vc_source = "missing"
    vc_val: float | None = None
    vc_range = ref_entry.get("vc_range") if ref_entry else None
    n_rpm: float | None = None
    n_source = "missing"
    n_method = "unavailable"

    if clean_ovr.get("cutting_speed_m_per_min") is not None:
        vc_val = float(clean_ovr["cutting_speed_m_per_min"])
        vc_source = clean_ovr.get("cutting_data_source") or "user_supplied"
    elif clean_ovr.get("spindle_speed_rpm") is not None:
        n_rpm = float(clean_ovr["spindle_speed_rpm"])
        n_source = clean_ovr.get("cutting_data_source") or "user_supplied"
        n_method = "direct_input"
        if d_mm is not None:
            vc_val = calculate_cutting_speed_m_per_min(d_mm, n_rpm)
            vc_source = "calculated"
    elif ref_entry and ref_entry.get("vc_m_per_min") is not None:
        vc_val = float(ref_entry["vc_m_per_min"])
        vc_source = ref_source
    else:
        missing_inputs.append("cutting_speed_m_per_min")

    # Calculate spindle speed n if we have Vc & D and n wasn't directly given
    if n_rpm is None and vc_val is not None and d_mm is not None:
        n_rpm = calculate_spindle_speed_rpm(vc_val, d_mm)
        n_source = "calculated"
        n_method = "n = (1000 * Vc) / (pi * D)"

    if vc_val is not None and vc_range is not None and len(vc_range) == 2:
        if not (vc_range[0] <= vc_val <= vc_range[1]):
            warnings.append(
                f"Cutting speed Vc={vc_val} m/min is outside configured reference range "
                f"[{vc_range[0]}, {vc_range[1]}] m/min for {mat_desc['material_name']} ({op_family})."
            )

    if n_rpm is not None and tool.get("max_rpm") is not None and n_rpm > float(tool["max_rpm"]):
        warnings.append(
            f"Calculated spindle speed n={n_rpm} RPM exceeds configured tool max_rpm={tool['max_rpm']} RPM."
        )

    # Resolve operation-specific feed, DOC/WOC, MRR, cutting time
    fz_entry = None
    f_rev_entry = None
    vf_entry = None
    ap_entry = None
    ae_entry = None
    mrr_entry = None
    time_entry = None

    if op_family in {"milling", "facing"}:
        fz_val: float | None = None
        fz_source = "missing"
        fz_range = ref_entry.get("fz_range") if ref_entry else None
        if clean_ovr.get("feed_per_tooth_mm") is not None:
            fz_val = float(clean_ovr["feed_per_tooth_mm"])
            fz_source = clean_ovr.get("cutting_data_source") or "user_supplied"
        elif ref_entry and ref_entry.get("fz_mm_per_tooth") is not None:
            fz_val = float(ref_entry["fz_mm_per_tooth"])
            fz_source = ref_source
        else:
            missing_inputs.append("feed_per_tooth_mm")

        if fz_val is not None:
            if fz_range is not None and not (fz_range[0] <= fz_val <= fz_range[1]):
                warnings.append(
                    f"Feed per tooth fz={fz_val} mm/tooth is outside configured reference range [{fz_range[0]}, {fz_range[1]}]."
                )
            fz_entry = _param_entry(
                name="feed_per_tooth",
                value=round(fz_val, 4),
                unit="mm/tooth",
                source=fz_source,
                calculation_method="direct_or_reference",
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
                reference_range=fz_range,
            )

        vf_val: float | None = None
        if fz_val is not None and n_rpm is not None:
            vf_val = calculate_milling_feed_rate_mm_per_min(fz_val, z_teeth, n_rpm)
            vf_entry = _param_entry(
                name="feed_rate",
                value=vf_val,
                unit="mm/min",
                source="calculated",
                calculation_method="Vf = fz * z * n",
                inputs_used={"fz_mm_per_tooth": fz_val, "teeth_count": z_teeth, "spindle_speed_rpm": n_rpm},
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
            )

        # ap (axial DOC) & ae (radial WOC)
        ap_val: float | None = None
        ap_src = "missing"
        if clean_ovr.get("depth_of_cut_mm") is not None:
            ap_val = float(clean_ovr["depth_of_cut_mm"])
            ap_src = "user_supplied"
        elif ref_entry and ref_entry.get("ap_mm") is not None:
            ap_val = float(ref_entry["ap_mm"])
            ap_src = ref_source
        elif ref_entry and ref_entry.get("ap_factor_of_d") is not None and d_mm is not None:
            ap_val = round(d_mm * float(ref_entry["ap_factor_of_d"]), 3)
            ap_src = ref_source
            assumptions.append(f"Axial DOC ap estimated as {ref_entry['ap_factor_of_d']} * tool diameter.")
        else:
            missing_inputs.append("depth_of_cut_mm")

        ae_val: float | None = None
        ae_src = "missing"
        if clean_ovr.get("width_of_cut_mm") is not None:
            ae_val = float(clean_ovr["width_of_cut_mm"])
            ae_src = "user_supplied"
        elif ref_entry and ref_entry.get("ae_factor_of_d") is not None and d_mm is not None:
            ae_val = round(d_mm * float(ref_entry["ae_factor_of_d"]), 3)
            ae_src = ref_source
            assumptions.append(f"Radial WOC ae estimated as {ref_entry['ae_factor_of_d']} * tool diameter.")
        else:
            missing_inputs.append("width_of_cut_mm")

        if ap_val is not None:
            ap_entry = _param_entry(
                name="depth_of_cut",
                value=ap_val,
                unit="mm",
                source=ap_src,
                calculation_method="direct_or_diameter_ratio",
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
            )
        if ae_val is not None:
            ae_entry = _param_entry(
                name="width_of_cut",
                value=ae_val,
                unit="mm",
                source=ae_src,
                calculation_method="direct_or_diameter_ratio",
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
            )

        if ap_val is not None and ae_val is not None and vf_val is not None:
            mrr_mm3 = calculate_milling_mrr_mm3_per_min(ap_val, ae_val, vf_val)
            mrr_entry = _param_entry(
                name="material_removal_rate",
                value=mrr_mm3,
                unit="mm^3/min",
                source="calculated",
                calculation_method="MRR = ap * ae * Vf",
                inputs_used={"ap_mm": ap_val, "ae_mm": ae_val, "Vf_mm_per_min": vf_val},
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
            )

        if travel_length_mm is not None and travel_length_mm > 0 and vf_val is not None:
            t_min = calculate_theoretical_cutting_time_min(travel_length_mm, vf_val)
            time_entry = _param_entry(
                name="theoretical_cutting_time",
                value=round(t_min * 60.0, 2),
                unit="seconds",
                source="calculated",
                calculation_method="t = (L / Vf) * 60 [theoretical cutting time only]",
                inputs_used={"travel_length_mm": round(travel_length_mm, 3), "Vf_mm_per_min": vf_val},
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
                assumptions=["Theoretical engagement time only; excludes rapid positioning, tool changes, and setup."],
            )
        elif removed_volume_cm3 is not None and removed_volume_cm3 > 0 and mrr_entry is not None and mrr_entry["value"] > 0:
            t_min = (float(removed_volume_cm3) * 1000.0) / float(mrr_entry["value"])
            time_entry = _param_entry(
                name="theoretical_cutting_time",
                value=round(t_min * 60.0, 2),
                unit="seconds",
                source="calculated",
                calculation_method="t = (removed_volume_mm3 / MRR) * 60 [theoretical cutting time only]",
                inputs_used={"removed_volume_cm3": round(removed_volume_cm3, 3), "MRR_mm3_per_min": mrr_entry["value"]},
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
                assumptions=["Estimated from geometric bulk removed volume divided by theoretical milling MRR."],
            )
        elif travel_length_mm is None:
            missing_inputs.append("machining_travel_length_mm")

    elif op_family == "turning":
        f_val: float | None = None
        f_src = "missing"
        f_range = ref_entry.get("f_rev_range") if ref_entry else None
        if clean_ovr.get("feed_per_rev_mm") is not None:
            f_val = float(clean_ovr["feed_per_rev_mm"])
            f_src = clean_ovr.get("cutting_data_source") or "user_supplied"
        elif ref_entry and ref_entry.get("f_rev_mm_per_rev") is not None:
            f_val = float(ref_entry["f_rev_mm_per_rev"])
            f_src = ref_source
        else:
            missing_inputs.append("feed_per_rev_mm")

        if f_val is not None:
            if f_range is not None and not (f_range[0] <= f_val <= f_range[1]):
                warnings.append(
                    f"Feed per revolution f={f_val} mm/rev is outside configured reference range [{f_range[0]}, {f_range[1]}]."
                )
            f_rev_entry = _param_entry(
                name="feed_per_revolution",
                value=round(f_val, 4),
                unit="mm/rev",
                source=f_src,
                calculation_method="direct_or_reference",
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
                reference_range=f_range,
            )

        vf_val = None
        if f_val is not None and n_rpm is not None:
            vf_val = calculate_turning_feed_rate_mm_per_min(f_val, n_rpm)
            vf_entry = _param_entry(
                name="feed_rate",
                value=vf_val,
                unit="mm/min",
                source="calculated",
                calculation_method="Vf = f * n",
                inputs_used={"f_rev_mm_per_rev": f_val, "spindle_speed_rpm": n_rpm},
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
            )

        ap_val = None
        ap_src = "missing"
        if clean_ovr.get("depth_of_cut_mm") is not None:
            ap_val = float(clean_ovr["depth_of_cut_mm"])
            ap_src = "user_supplied"
        elif ref_entry and ref_entry.get("ap_mm") is not None:
            ap_val = float(ref_entry["ap_mm"])
            ap_src = ref_source
        else:
            missing_inputs.append("depth_of_cut_mm")

        if ap_val is not None:
            ap_entry = _param_entry(
                name="depth_of_cut",
                value=ap_val,
                unit="mm",
                source=ap_src,
                calculation_method="direct_or_reference",
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
            )

        if vc_val is not None and ap_val is not None and f_val is not None:
            mrr_mm3 = calculate_turning_mrr_mm3_per_min(vc_val, ap_val, f_val)
            mrr_entry = _param_entry(
                name="material_removal_rate",
                value=mrr_mm3,
                unit="mm^3/min",
                source="calculated",
                calculation_method="MRR = 1000 * Vc * ap * f",
                inputs_used={"Vc_m_per_min": vc_val, "ap_mm": ap_val, "f_rev_mm_per_rev": f_val},
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
            )

        if travel_length_mm is not None and travel_length_mm > 0 and vf_val is not None:
            passes = (
                max(1, math.ceil(float(stock_allowance_mm) / ap_val))
                if stock_allowance_mm is not None and stock_allowance_mm > 0 and ap_val is not None
                else 1
            )
            t_min = calculate_theoretical_cutting_time_min(travel_length_mm * passes, vf_val)
            time_entry = _param_entry(
                name="theoretical_cutting_time",
                value=round(t_min * 60.0, 2),
                unit="seconds",
                source="calculated",
                calculation_method="t = ((L * passes) / Vf) * 60 [theoretical cutting time only]",
                inputs_used={
                    "axial_length_mm": round(travel_length_mm, 3),
                    "passes": passes,
                    "Vf_mm_per_min": vf_val,
                },
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
                assumptions=["Theoretical turning pass engagement time only; excludes rapid retract and tool indexing."],
            )
        elif travel_length_mm is None:
            missing_inputs.append("turning_axial_length_mm")

    elif op_family in {"drilling", "boring"}:
        f_val = None
        f_src = "missing"
        f_range = ref_entry.get("f_rev_range") if ref_entry else None
        if clean_ovr.get("feed_per_rev_mm") is not None:
            f_val = float(clean_ovr["feed_per_rev_mm"])
            f_src = clean_ovr.get("cutting_data_source") or "user_supplied"
        elif ref_entry and ref_entry.get("f_rev_mm_per_rev") is not None:
            f_val = float(ref_entry["f_rev_mm_per_rev"])
            # Scale slightly downward for micro-drilling < 3 mm
            if operation_type == "micro_drilling" and f_src == "configured_engineering_reference":
                f_val = round(f_val * 0.45, 4)
            f_src = ref_source
        else:
            missing_inputs.append("feed_per_rev_mm")

        if f_val is not None:
            if f_range is not None and operation_type != "micro_drilling" and not (f_range[0] <= f_val <= f_range[1]):
                warnings.append(
                    f"Feed per revolution f={f_val} mm/rev is outside configured reference range [{f_range[0]}, {f_range[1]}]."
                )
            f_rev_entry = _param_entry(
                name="feed_per_revolution",
                value=round(f_val, 4),
                unit="mm/rev",
                source=f_src,
                calculation_method="direct_or_reference",
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
                reference_range=f_range,
            )

        vf_val = None
        if f_val is not None and n_rpm is not None:
            if op_family == "drilling":
                vf_val = calculate_drilling_feed_rate_mm_per_min(f_val, n_rpm)
            else:
                vf_val = calculate_turning_feed_rate_mm_per_min(f_val, n_rpm)
            vf_entry = _param_entry(
                name="feed_rate",
                value=vf_val,
                unit="mm/min",
                source="calculated",
                calculation_method="Vf = f * n",
                inputs_used={"f_rev_mm_per_rev": f_val, "spindle_speed_rpm": n_rpm},
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
            )

        if op_family == "boring":
            ap_val = (
                float(clean_ovr["depth_of_cut_mm"])
                if clean_ovr.get("depth_of_cut_mm") is not None
                else (float(ref_entry["ap_mm"]) if ref_entry and ref_entry.get("ap_mm") is not None else None)
            )
            ap_src = "user_supplied" if clean_ovr.get("depth_of_cut_mm") is not None else (ref_source if ap_val is not None else "missing")
            if ap_val is not None:
                ap_entry = _param_entry(
                    name="depth_of_cut",
                    value=ap_val,
                    unit="mm",
                    source=ap_src,
                    calculation_method="direct_or_reference",
                    material_id=mat_key,
                    tool_id=tool_id,
                    operation_type=operation_type,
                )

        if travel_length_mm is not None and travel_length_mm > 0 and vf_val is not None:
            approach = 0.3 * d_mm if (op_family == "drilling" and d_mm is not None) else 0.0
            effective_travel = float(travel_length_mm) + approach
            t_min = calculate_theoretical_cutting_time_min(effective_travel, vf_val)
            time_entry = _param_entry(
                name="theoretical_cutting_time",
                value=round(t_min * 60.0, 2),
                unit="seconds",
                source="calculated",
                calculation_method="t = (L / Vf) * 60 [theoretical engagement time]",
                inputs_used={"hole_depth_mm": round(travel_length_mm, 3), "lead_approach_mm": round(approach, 3), "Vf_mm_per_min": vf_val},
                material_id=mat_key,
                tool_id=tool_id,
                operation_type=operation_type,
                assumptions=[
                    "Theoretical linear feed engagement time only; excludes peck retracts, rapid moves, and tool change."
                ],
            )
        elif travel_length_mm is None:
            missing_inputs.append("hole_or_bore_depth_mm")

    vc_entry = (
        _param_entry(
            name="cutting_speed",
            value=vc_val,
            unit="m/min",
            source=vc_source,
            calculation_method=(
                "Vc = (pi * D * n) / 1000" if vc_source == "calculated" else "direct_or_reference"
            ),
            material_id=mat_key,
            tool_id=tool_id,
            operation_type=operation_type,
            reference_range=vc_range,
        )
        if vc_val is not None
        else None
    )

    n_entry = (
        _param_entry(
            name="spindle_speed",
            value=n_rpm,
            unit="RPM",
            source=n_source,
            calculation_method=n_method,
            inputs_used={"Vc_m_per_min": vc_val, "diameter_mm": d_mm} if n_method != "direct_input" else {},
            material_id=mat_key,
            tool_id=tool_id,
            operation_type=operation_type,
        )
        if n_rpm is not None
        else None
    )

    if ref_source == "missing" and not (
        vc_entry and vf_entry
    ):
        validation_status = "missing_cutting_data"
        warnings.append(
            f"No verified or reference cutting data found for material '{mat_desc['material_name']}', "
            f"operation '{operation_type}', tool material '{tool['tool_material']}'. "
            "Supply cutting_speed_m_per_min and feed parameters explicitly."
        )
        overall_source = "unavailable_requires_configuration"
    elif warnings:
        validation_status = "attention_outside_reference_or_limits"
        overall_source = vc_source if vc_source != "calculated" else n_source
    else:
        validation_status = "recommended"
        overall_source = vc_source if vc_source != "calculated" else n_source

    if ref_entry and ref_entry.get("conditions"):
        assumptions.append(f"Reference conditions: {ref_entry['conditions']}")
    assumptions.append(
        "Recommended parameters are theoretical baseline indicators, not machine-validated production CNC programs or CAM toolpaths."
    )

    kc_entry = None
    if clean_ovr.get("specific_cutting_energy_n_per_mm2") is not None:
        kc_entry = _param_entry(
            name="specific_cutting_energy",
            value=round(float(clean_ovr["specific_cutting_energy_n_per_mm2"]), 2),
            unit="N/mm^2",
            source=clean_ovr.get("cutting_data_source") or "user_supplied",
            calculation_method="explicit_user_supplied",
            material_id=mat_key,
            tool_id=tool_id,
            operation_type=operation_type,
        )
    elif ref_entry and ref_entry.get("specific_cutting_energy_n_per_mm2") is not None:
        kc_entry = _param_entry(
            name="specific_cutting_energy",
            value=round(float(ref_entry["specific_cutting_energy_n_per_mm2"]), 2),
            unit="N/mm^2",
            source=ref_source,
            calculation_method="configured_material_cutting_energy",
            material_id=mat_key,
            tool_id=tool_id,
            operation_type=operation_type,
        )

    return {
        "operation_id": operation_id,
        "feature_id": feature_id,
        "operation_type": operation_type,
        "operation_family": op_family,
        "axis_label": axis_label,
        "workpiece_material": mat_desc,
        "tool": tool,
        "cutting_speed": vc_entry,
        "spindle_speed": n_entry,
        "feed_per_tooth": fz_entry,
        "feed_per_revolution": f_rev_entry,
        "feed_rate": vf_entry,
        "depth_of_cut": ap_entry,
        "width_of_cut": ae_entry,
        "material_removal_rate": mrr_entry,
        "estimated_cutting_time": time_entry,
        "specific_cutting_energy": kc_entry,
        "data_source": overall_source,
        "validation_status": validation_status,
        "assumptions": assumptions,
        "warnings": warnings,
        "missing_inputs": list(dict.fromkeys(missing_inputs)),
    }


# =====================================================================
# PIPELINE ORCHESTRATION (SINGLE PART & PER-COMPONENT ASSEMBLY)
# =====================================================================


def recommend_cnc_machining_parameters(
    *,
    interpretation_result: dict[str, Any],
    part_geometry: dict[str, Any] | None = None,
    machining_time_result: dict[str, Any] | None = None,
    material_id: str = "aluminum_6061",
    parameter_overrides: dict[str, Any] | None = None,
    configured_cutting_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Generate structured cutting parameter recommendations across all inferred
    CNC operations (bulk facing/roughing and individual recognized features)
    alongside a transparent comparison against Pragma's heuristic timing engine.
    """

    clean_ovr = validate_parameter_overrides(parameter_overrides)
    mat_desc = resolve_material_descriptor(material_id)

    def _ovr_for_op(op_type: str) -> dict[str, Any]:
        if "tool_type" not in clean_ovr or op_type not in OPERATION_FAMILY_MAP:
            return clean_ovr
        op_fam = OPERATION_FAMILY_MAP[op_type]["family"]
        if clean_ovr["tool_type"] in COMPATIBLE_TOOL_FAMILIES.get(op_fam, set()):
            return clean_ovr
        # Do not silently override tool_type on unrelated secondary ops unless op itself matches
        filtered = dict(clean_ovr)
        filtered.pop("tool_type", None)
        return filtered

    stock_bulk = (machining_time_result or {}).get("stock_and_bulk_summary") or {}
    time_tb = (machining_time_result or {}).get("time_breakdown") or {}
    time_cfg = (machining_time_result or {}).get("settings_used") or {}
    stock_dims = stock_bulk.get("stock_dimensions_mm") or (part_geometry or {}).get("dimensions_mm") or {}

    operations_list: list[dict[str, Any]] = []
    op_counter = 0

    # 1. Part-level facing operation when bulk milling is indicated
    if stock_bulk.get("has_bulk_milling", True) and float(stock_bulk.get("facing_time_sec") or 0.0) > 0:
        op_counter += 1
        sx = float(stock_dims.get("x") or 0.0)
        sy = float(stock_dims.get("y") or 0.0)
        op_ovr = _ovr_for_op("facing")
        face_d = float(op_ovr.get("tool_diameter_mm") or TOOL_CATEGORIES["face_mill"]["default_diameter_mm"])
        stepover = max(1.0, face_d * 0.70)
        passes_y = max(1, math.ceil(sy / stepover)) if sy > 0 else 1
        face_travel = passes_y * (sx + 10.0) if sx > 0 else None

        operations_list.append(
            recommend_operation_parameters(
                operation_id=f"op_{op_counter:03d}",
                operation_type="facing",
                material_id=mat_desc["material_id"],
                feature_id="part_stock_face",
                feature_diameter_mm=face_d,
                travel_length_mm=face_travel,
                axis_label="XY_planar",
                overrides=op_ovr,
                configured_cutting_data=configured_cutting_data,
            )
        )

    # 2. Net bulk roughing when material volume exceeds feature removals
    net_bulk_cm3 = stock_bulk.get("net_bulk_removed_cm3")
    if net_bulk_cm3 is not None and float(net_bulk_cm3) > 0.01:
        op_counter += 1
        rough_op = "bulk_roughing" if stock_bulk.get("has_bulk_milling", True) else "turning"
        rough_dia = (
            max(float(stock_dims.get("x") or 20.0), float(stock_dims.get("y") or 20.0))
            if rough_op == "turning"
            else None
        )
        operations_list.append(
            recommend_operation_parameters(
                operation_id=f"op_{op_counter:03d}",
                operation_type=rough_op,
                material_id=mat_desc["material_id"],
                feature_id="part_bulk_roughing",
                feature_diameter_mm=rough_dia,
                travel_length_mm=(float(stock_dims.get("z") or 0.0) or None) if rough_op == "turning" else None,
                removed_volume_cm3=float(net_bulk_cm3),
                stock_allowance_mm=float(time_cfg.get("stock_allowance_per_side_mm", 2.0)),
                axis_label="Z" if rough_op == "turning" else "XY_planar",
                overrides=_ovr_for_op(rough_op),
                configured_cutting_data=configured_cutting_data,
            )
        )

    # 3. Feature-specific primary operations
    features = (interpretation_result or {}).get("interpreted_features") or []
    for feat in features:
        op_counter += 1
        geom = feat.get("geometry_for_next_stage") or {}
        ops = feat.get("operations") or {}
        primary_op = ops.get("primary_operation") or "manual_review_required"
        dia = geom.get("diameter_mm")
        axial = geom.get("axial_length_mm")

        operations_list.append(
            recommend_operation_parameters(
                operation_id=f"op_{op_counter:03d}",
                operation_type=primary_op,
                material_id=mat_desc["material_id"],
                feature_id=feat.get("feature_id"),
                feature_diameter_mm=float(dia) if dia is not None else None,
                travel_length_mm=float(axial) if axial is not None and float(axial) > 0 else None,
                stock_allowance_mm=float(time_cfg.get("stock_allowance_per_side_mm", 2.0)),
                axis_label=geom.get("axis_label"),
                overrides=_ovr_for_op(primary_op),
                configured_cutting_data=configured_cutting_data,
            )
        )

    rec_count = sum(1 for op in operations_list if op["validation_status"] in {"recommended", "attention_outside_reference_or_limits"})
    missing_count = sum(1 for op in operations_list if op["validation_status"] == "missing_cutting_data")
    unsupp_count = sum(1 for op in operations_list if op["validation_status"] == "unsupported_operation")
    out_range_count = sum(1 for op in operations_list if op["validation_status"] == "attention_outside_reference_or_limits")

    theoretical_cutting_sec = sum(
        float(op["estimated_cutting_time"]["value"])
        for op in operations_list
        if op.get("estimated_cutting_time") and op["estimated_cutting_time"].get("value") is not None
    )
    heuristic_cycle_sec = time_tb.get("cycle_time_per_part_sec")
    heuristic_cutting_sec = time_tb.get("total_cutting_time_sec")

    return {
        "workpiece_material": mat_desc,
        "summary": {
            "total_operations": len(operations_list),
            "recommended_count": rec_count,
            "missing_data_count": missing_count,
            "unsupported_count": unsupp_count,
            "out_of_range_count": out_range_count,
            "total_theoretical_cutting_time_sec": round(theoretical_cutting_sec, 2),
            "existing_heuristic_cutting_time_sec": heuristic_cutting_sec,
            "existing_cycle_time_per_part_sec": heuristic_cycle_sec,
            "timing_comparison_note": (
                "Existing CNC cycle time (heuristic MRR/feed model including rapid overhead and "
                "tool-change allowance) is preserved for quotation consistency. Parameter-derived "
                "theoretical cutting time reflects active tool engagement only (t = L / Vf or V / MRR) "
                "and is exposed independently without modifying cycle or cost totals."
            ),
        },
        "operations": operations_list,
    }


def get_cutting_parameter_capabilities() -> dict[str, Any]:
    """Expose supported cutting parameter capabilities and options for discovery."""

    return {
        "materials": MATERIAL_PROCESS_METADATA,
        "tool_categories": TOOL_CATEGORIES,
        "known_tool_materials": sorted(KNOWN_TOOL_MATERIALS),
        "supported_operation_families": sorted({v["family"] for v in OPERATION_FAMILY_MAP.values()}),
        "source_hierarchy": [
            "user_supplied",
            "configured_verified_cutting_data",
            "manufacturer_sourced",
            "configured_engineering_reference",
            "unavailable_requires_configuration",
        ],
    }
