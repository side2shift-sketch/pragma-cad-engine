import math
from pathlib import Path

import cadquery as cq

from app.manufacturing.cnc.cost import estimate_cnc_cost, validate_quantity
from app.manufacturing.cnc.machine import (
    evaluate_machine_capabilities,
    list_all_machine_profiles,
)
from app.manufacturing.cnc.operations import (
    interpret_part_features,
    validate_interpretation_config,
)
from app.manufacturing.cnc.parameters import (
    get_cutting_parameter_capabilities,
    recommend_cnc_machining_parameters,
)
from app.manufacturing.cnc.stock import STOCK_TYPE_SPECS, resolve_stock_model
from app.manufacturing.cnc.timing import (
    estimate_cnc_machining_time,
    validate_material,
)
from app.manufacturing.shared.validation import check_bounding_envelope


MAX_PER_SOLID_BREAKDOWN = 100


def _deduplicate_preserve_order(items):
    """Deduplicate string lists while preserving first-seen order."""

    seen = set()
    unique = []
    for item in items:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def _safe_finite_float(value, field_name):
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"CAD geometry produced non-finite {field_name}.")
    return num


def load_step_shape(file_path):
    """Validate and load a STEP/STP CAD file into a CadQuery shape."""

    path = Path(file_path)

    if path.suffix.lower() not in {".step", ".stp"}:
        raise ValueError("Only STEP (.step, .stp) files are supported.")

    if not path.exists():
        raise FileNotFoundError(f"STEP file not found: {path}")

    try:
        imported = cq.importers.importStep(str(path))
        shape = imported.val()
    except Exception as exc:
        raise ValueError(f"Unable to read STEP file: {exc}") from exc

    if shape is None:
        raise ValueError("STEP file contains no usable geometry.")

    faces = shape.Faces()
    if not faces:
        raise ValueError("STEP file contains no usable geometry faces.")

    solids = shape.Solids()
    if not solids:
        shells = shape.Shells()
        if shells:
            raise ValueError(
                "STEP file contains open surface shells without closed solid bodies; "
                "export as solid B-Rep geometry for CNC estimation."
            )
        raise ValueError("STEP file contains no usable 3D solid geometry.")

    return shape


def extract_per_solid_summaries(shape, file_path=None, file_name=None):
    """
    Analyze individual solid bodies independently inside a multi-solid STEP shape,
    preserve any genuine STEP/XCAF component metadata, and compute assembly
    bounding-envelope diagnostics.
    """

    from app.manufacturing.cnc.assembly import identify_assembly_components

    solids = shape.Solids()
    solid_count = len(solids)
    bbox_combined = shape.BoundingBox()
    combined_env_cm3 = round(
        max(0.0, float(bbox_combined.xlen) * float(bbox_combined.ylen) * float(bbox_combined.zlen))
        / 1000.0,
        3,
    )

    if solid_count <= 1:
        return {
            "is_assembly": False,
            "solid_count": solid_count,
            "per_solid_truncated": False,
            "solids": [],
            "combined_envelope_volume_cm3": combined_env_cm3,
            "sum_solid_envelope_volume_cm3": combined_env_cm3,
            "sum_solid_volume_cm3": round(max(0.0, float(shape.Volume())) / 1000.0, 3),
            "envelope_inflation_ratio": 1.0,
            "note": None,
        }

    identification = identify_assembly_components(
        shape, file_path=file_path, file_name=file_name
    )
    solid_records = []
    sum_env_cm3 = 0.0
    sum_vol_cm3 = 0.0
    truncated = solid_count > MAX_PER_SOLID_BREAKDOWN
    det_by_idx = {d["solid_index"]: d for d in identification["detected_solids"]}

    for idx, solid in enumerate(solids[:MAX_PER_SOLID_BREAKDOWN], start=1):
        sbbox = solid.BoundingBox()
        sx = round(max(0.0, _safe_finite_float(sbbox.xlen, "solid bbox x")), 3)
        sy = round(max(0.0, _safe_finite_float(sbbox.ylen, "solid bbox y")), 3)
        sz = round(max(0.0, _safe_finite_float(sbbox.zlen, "solid bbox z")), 3)
        svol = round(max(0.0, _safe_finite_float(solid.Volume(), "solid volume")), 3)
        sarea = round(max(0.0, _safe_finite_float(solid.Area(), "solid surface area")), 3)

        sum_env_cm3 += (sx * sy * sz) / 1000.0
        sum_vol_cm3 += svol / 1000.0
        comp_meta = det_by_idx.get(idx, {})
        solid_records.append(
            {
                "part_id": comp_meta.get("part_id") or f"part_{idx:03d}",
                "solid_index": idx,
                "source_component_name": comp_meta.get("source_component_name"),
                "source_product_name": comp_meta.get("source_product_name"),
                "identifier_source": comp_meta.get("identifier_source", "generated_solid_index"),
                "recognition_status": comp_meta.get("recognition_status"),
                "valid": bool(solid.isValid()),
                "dimensions_mm": {"x": sx, "y": sy, "z": sz},
                "volume_mm3": svol,
                "surface_area_mm2": sarea,
                "face_count": len(solid.Faces()),
            }
        )

    inflation_ratio = (
        round(combined_env_cm3 / sum_env_cm3, 2)
        if not truncated and sum_env_cm3 > 1e-6
        else None
    )

    note = (
        f"STEP model is a multi-solid assembly containing {solid_count} bodies. "
        "Confirm component grouping (1 solid = 1 part, or grouped solids) to generate "
        "individual per-part stock, time, and cost quotations."
    )
    if inflation_ratio is not None and inflation_ratio > 1.25:
        note += (
            f" Combined envelope volume ({combined_env_cm3} cm³) is {inflation_ratio}x larger "
            f"than summed individual solid envelopes ({round(sum_env_cm3, 3)} cm³), which can "
            "inflate legacy single-envelope estimates."
        )

    return {
        "is_assembly": True,
        "assembly_identifier": identification["assembly_identifier"],
        "source_filename": identification["source_filename"],
        "source_product_name": identification["source_product_name"],
        "component_classification_status": identification["component_classification_status"],
        "requires_user_confirmation": identification["requires_user_confirmation"],
        "xcaf_identified_count": identification["xcaf_identified_count"],
        "solid_count": solid_count,
        "per_solid_truncated": truncated,
        "solids": solid_records,
        "detected_solids": identification["detected_solids"],
        "combined_envelope_volume_cm3": combined_env_cm3,
        "sum_solid_envelope_volume_cm3": (round(sum_env_cm3, 3) if not truncated else None),
        "sum_solid_volume_cm3": (round(sum_vol_cm3, 3) if not truncated else None),
        "envelope_inflation_ratio": inflation_ratio,
        "note": note,
    }


def extract_step_geometry_summary(shape, file_name=None, file_path=None):
    """Extract normalized geometry, topology, and multi-solid measurements from a CadQuery shape."""

    bbox = shape.BoundingBox()
    dx = round(_safe_finite_float(bbox.xlen, "bbox x"), 3)
    dy = round(_safe_finite_float(bbox.ylen, "bbox y"), 3)
    dz = round(_safe_finite_float(bbox.zlen, "bbox z"), 3)
    if dx <= 0 or dy <= 0 or dz <= 0:
        raise ValueError("CAD solid bounding box has zero or negative extent.")

    volume = round(max(0.0, _safe_finite_float(shape.Volume(), "volume")), 3)
    surface_area = round(max(0.0, _safe_finite_float(shape.Area(), "surface area")), 3)
    center = shape.Center()

    solids = shape.Solids()
    shells = shape.Shells()
    faces = shape.Faces()
    edges = shape.Edges()
    vertices = shape.Vertices()

    surface_types = [face.geomType() for face in faces]
    planar_faces = surface_types.count("PLANE")
    cylindrical_faces = surface_types.count("CYLINDER")
    other_faces = len(faces) - planar_faces - cylindrical_faces

    assembly_analysis = extract_per_solid_summaries(
        shape, file_path=file_path, file_name=file_name
    )
    is_assembly = len(solids) > 1

    summary = {
        "engine": "CadQuery",
        "geometry_type": "STEP",
        "valid": bool(shape.isValid()),
        "solid_count": len(solids),
        "shell_count": len(shells),
        "is_assembly": is_assembly,
        "geometry_mode": "multi_solid_assembly" if is_assembly else "single_solid_part",
        "dimensions_mm": {"x": dx, "y": dy, "z": dz},
        "volume_mm3": volume,
        "surface_area_mm2": surface_area,
        "center_of_mass_mm": {
            "x": round(_safe_finite_float(center.x, "center x"), 3),
            "y": round(_safe_finite_float(center.y, "center y"), 3),
            "z": round(_safe_finite_float(center.z, "center z"), 3),
        },
        "topology": {
            "face_count": len(faces),
            "edge_count": len(edges),
            "vertex_count": len(vertices),
            "planar_face_count": planar_faces,
            "cylindrical_face_count": cylindrical_faces,
            "other_face_count": other_faces,
        },
        "assembly_analysis": assembly_analysis,
    }

    if file_name is not None:
        summary["file_name"] = file_name

    return summary


def analyze_step_geometry_and_features(
    file_path,
    interpretation_config=None,
):
    """Load a STEP file once and run geometry + cylindrical feature interpretation."""

    validate_interpretation_config(interpretation_config)
    path = Path(file_path)
    shape = load_step_shape(path)

    geometry = extract_step_geometry_summary(
        shape, file_name=path.name, file_path=path
    )
    interpretation = interpret_part_features(
        shape,
        config=interpretation_config,
    )

    return {
        "geometry": geometry,
        "feature_interpretation": interpretation,
    }


def run_cnc_pipeline(
    file_path,
    material="aluminum_6061",
    quantity=1,
    interpretation_config=None,
    time_settings=None,
    cost_settings=None,
    stock_type=None,
    stock_dimensions=None,
    allow_multi_solid_stock_override=False,
    parameter_overrides=None,
    configured_cutting_data=None,
    machine_profile=None,
):
    """
    Execute the complete CNC manufacturing intelligence pipeline on a STEP file:
    import -> geometry analysis -> feature interpretation -> machining time -> stock -> parameters -> cost.
    """

    material_key, _ = validate_material(material)
    qty = validate_quantity(quantity)
    validate_interpretation_config(interpretation_config)

    path = Path(file_path)
    shape = load_step_shape(path)

    geometry = extract_step_geometry_summary(
        shape, file_name=path.name, file_path=path
    )
    interpretation = interpret_part_features(
        shape,
        config=interpretation_config,
    )
    machining_time = estimate_cnc_machining_time(
        interpretation_result=interpretation,
        part_geometry=geometry,
        material=material_key,
        settings=time_settings,
    )
    stock_result = resolve_stock_model(
        part_geometry=geometry,
        interpretation_result=interpretation,
        machining_time_result=machining_time,
        stock_type=stock_type,
        stock_dimensions=stock_dimensions,
        allow_multi_solid_override=allow_multi_solid_stock_override,
    )
    cost_estimate = estimate_cnc_cost(
        machining_time_result=machining_time,
        quantity=qty,
        settings=cost_settings,
        stock_result=stock_result,
    )
    machining_parameters = recommend_cnc_machining_parameters(
        interpretation_result=interpretation,
        part_geometry=geometry,
        machining_time_result=machining_time,
        material_id=material_key,
        parameter_overrides=parameter_overrides,
        configured_cutting_data=configured_cutting_data,
    )
    machine_analysis = evaluate_machine_capabilities(
        machine_profile=machine_profile,
        part_dimensions_mm=geometry.get("dimensions_mm"),
        stock_analysis=cost_estimate.get("stock_analysis"),
        machining_parameters=machining_parameters,
        machining_time_result=machining_time,
    )

    extra_warnings = []
    if not geometry["valid"]:
        extra_warnings.append(
            "CAD solid topology reported OpenCascade validity warnings; verify geometry before production."
        )
    if geometry["solid_count"] > 1:
        extra_warnings.append(
            f"STEP file contains {geometry['solid_count']} separate solids; "
            "single-part CNC analysis assumes one machined body."
        )
        asm = geometry.get("assembly_analysis") or {}
        if asm.get("note") and asm["note"] not in extra_warnings:
            extra_warnings.append(asm["note"])

    param_warnings = [
        w
        for op in machining_parameters.get("operations", [])
        for w in (op.get("warnings") or [])
    ]

    warnings = _deduplicate_preserve_order(
        extra_warnings
        + list(interpretation.get("part_uncertainties") or [])
        + list(cost_estimate.get("uncertainties") or [])
        + param_warnings
        + list(machine_analysis.get("warnings") or [])
    )

    return {
        "geometry": geometry,
        "feature_interpretation": interpretation,
        "machining_time": machining_time,
        "machining_parameters": machining_parameters,
        "machine_analysis": machine_analysis,
        "stock_analysis": cost_estimate["stock_analysis"],
        "cost_estimate": cost_estimate,
        "warnings": warnings,
    }


def get_cnc_capabilities() -> dict:
    """Report supported CAD formats, CNC materials, stock models, cutting parameter specs, shop profiles, and defaults."""

    from app.core.shop_profiles import list_shop_profiles
    from app.manufacturing.cnc.cost import CNC_MATERIAL_RATES, DEFAULT_CNC_COST_SETTINGS
    from app.manufacturing.cnc.timing import (
        DEFAULT_MACHINING_TIME_SETTINGS,
        MATERIAL_MACHINABILITY_PRESETS,
    )

    materials = {
        key: {
            "label": CNC_MATERIAL_RATES[key]["label"],
            "machinability_factor": MATERIAL_MACHINABILITY_PRESETS[key][
                "machinability_factor"
            ],
            "density_g_per_cm3": CNC_MATERIAL_RATES[key]["density_g_per_cm3"],
            "stock_price_per_kg_inr": CNC_MATERIAL_RATES[key][
                "stock_price_per_kg_inr"
            ],
        }
        for key in CNC_MATERIAL_RATES
    }

    return {
        "process": "cnc_machining",
        "supported_formats": ["STEP", "STP"],
        "cad_kernel_available": True,
        "materials": materials,
        "stock_types": STOCK_TYPE_SPECS,
        "cutting_parameters": get_cutting_parameter_capabilities(),
        "machines": list_all_machine_profiles(),
        "shop_profiles": list_shop_profiles(),
        "default_time_settings": DEFAULT_MACHINING_TIME_SETTINGS.copy(),
        "default_cost_settings": DEFAULT_CNC_COST_SETTINGS.copy(),
    }


def run_cnc_workflow(
    file_path,
    *,
    material: str = "aluminum_6061",
    quantity: int = 1,
    shop_profile: str | None = None,
    custom_cnc_machine: dict | None = None,
    interpretation_config=None,
    time_settings=None,
    cost_settings=None,
    stock_type: str | None = None,
    stock_dimensions: dict | None = None,
    allow_multi_solid_stock_override: bool = False,
    assembly_plan: dict | None = None,
    parameter_overrides: dict | None = None,
    configured_cutting_data: dict | None = None,
    machine_profile: dict | None = None,
    available_machine_profiles: dict | None = None,
):
    """
    Execute the dedicated CNC Machining workflow on a STEP/STP CAD file,
    optionally applying a calibrated shop profile, custom CNC machine spec,
    explicit raw stock model, or confirmed multi-solid component grouping plan.
    """

    from app.core.shop_profiles import get_shop_profile
    from app.manufacturing.cnc.assembly import run_assembly_cnc_estimation

    profile = get_shop_profile(shop_profile) if shop_profile else None
    merged_time = dict(profile["time_settings"]) if profile else {}
    if time_settings:
        merged_time.update(time_settings)

    merged_cost = dict(profile["cost_settings"]) if profile else {}
    if cost_settings:
        merged_cost.update(cost_settings)

    limitations = [
        "Feature recognition and operation inference currently interpret cylindrical surfaces (holes, counterbores, bosses, fillets); arbitrary freeform surfacing is not decomposed.",
        "Machining time and cost use heuristic MRR/feed rates and baseline shop rates without CAM toolpaths, machine G-code generation, or collision simulation.",
    ]

    machine_spec = (
        custom_cnc_machine
        if isinstance(custom_cnc_machine, dict) and custom_cnc_machine
        else (profile.get("machine_spec") if profile else None)
    )

    if assembly_plan is not None:
        path = Path(file_path)
        shape = load_step_shape(path)
        geometry = extract_step_geometry_summary(
            shape, file_name=path.name, file_path=path
        )
        asm_result = run_assembly_cnc_estimation(
            shape=shape,
            file_path=path,
            file_name=path.name,
            assembly_plan=assembly_plan,
            default_material=material,
            default_quantity=quantity,
            default_shop_profile=shop_profile,
            interpretation_config=interpretation_config,
            base_time_settings=merged_time or None,
            base_cost_settings=merged_cost or None,
            default_parameter_overrides=parameter_overrides,
            configured_cutting_data=configured_cutting_data,
            default_machine_profile=machine_profile,
            available_machine_profiles=available_machine_profiles,
        )
        envelope_check = check_bounding_envelope(
            geometry.get("dimensions_mm"),
            (
                custom_cnc_machine.get("cnc_max_envelope_mm")
                if isinstance(custom_cnc_machine, dict)
                else None
            )
            or (profile["cnc_max_envelope_mm"] if profile else None),
            z_locked=False,
            envelope_field="cnc_max_envelope_mm",
        )
        return {
            "process": "cnc_machining",
            "engine": "Pragma CNC Engine",
            "status": "success",
            "assembly_mode": (
                "uncertain_manual_review"
                if asm_result.get("assembly_validation_status") == "pending_user_classification"
                else "confirmed_per_part"
            ),
            "shop_profile": (
                {
                    "key": profile["key"],
                    "label": profile["label"],
                    "machine_spec": profile.get("machine_spec"),
                }
                if profile
                else None
            ),
            "machine_spec": machine_spec,
            "machine_analysis": {
                "validation_status": (asm_result.get("machine_validation_summary") or {}).get("overall_machine_validation_status", "not_evaluated"),
                "assembly_summary": asm_result.get("machine_validation_summary"),
            },
            "envelope_check": envelope_check,
            "geometry": geometry,
            "confirmed_assembly": asm_result,
            "warnings": list(asm_result.get("warnings") or []),
            "limitations": limitations,
        }

    pipeline = run_cnc_pipeline(
        file_path,
        material=material,
        quantity=quantity,
        interpretation_config=interpretation_config,
        time_settings=merged_time or None,
        cost_settings=merged_cost or None,
        stock_type=stock_type,
        stock_dimensions=stock_dimensions,
        allow_multi_solid_stock_override=allow_multi_solid_stock_override,
        parameter_overrides=parameter_overrides,
        configured_cutting_data=configured_cutting_data,
        machine_profile=machine_profile,
    )

    geometry = pipeline["geometry"]
    interp = pipeline["feature_interpretation"]
    timing = pipeline["machining_time"]
    cost = pipeline["cost_estimate"]

    limitations = [
        "Feature recognition and operation inference currently interpret cylindrical surfaces (holes, counterbores, bosses, fillets); arbitrary freeform surfacing is not decomposed.",
        "Machining time and cost use heuristic MRR/feed rates and baseline shop rates without CAM toolpaths, machine G-code generation, or collision simulation.",
    ]

    custom_envelope = (
        custom_cnc_machine.get("cnc_max_envelope_mm")
        if isinstance(custom_cnc_machine, dict)
        else None
    )
    active_envelope = custom_envelope or (profile["cnc_max_envelope_mm"] if profile else None)
    envelope_label = (
        (custom_cnc_machine.get("machine_name") or custom_cnc_machine.get("label"))
        if custom_envelope and (custom_cnc_machine.get("machine_name") or custom_cnc_machine.get("label"))
        else (profile["label"] if profile else "Custom CNC Machine")
    )

    envelope_check = check_bounding_envelope(
        geometry.get("dimensions_mm"),
        active_envelope,
        z_locked=False,
        envelope_field="cnc_max_envelope_mm",
    )
    if envelope_check["fits"] is False and active_envelope:
        pipeline["warnings"].append(
            f"Part dimensions exceed configured '{envelope_label}' CNC machine envelope."
        )

    machine_spec = (
        custom_cnc_machine
        if isinstance(custom_cnc_machine, dict) and custom_cnc_machine
        else (profile.get("machine_spec") if profile else None)
    )

    return {
        "process": "cnc_machining",
        "engine": "Pragma CNC Engine",
        "status": "success",
        "shop_profile": (
            {
                "key": profile["key"],
                "label": profile["label"],
                "machine_spec": profile.get("machine_spec"),
            }
            if profile
            else None
        ),
        "machine_spec": machine_spec,
        "envelope_check": envelope_check,
        "geometry": geometry,
        "feature_interpretation": interp,
        "machining_time": timing,
        "machining_parameters": pipeline["machining_parameters"],
        "machine_analysis": pipeline["machine_analysis"],
        "stock_analysis": pipeline["stock_analysis"],
        "cost_estimate": cost,
        "warnings": pipeline["warnings"],
        "limitations": limitations,
    }
