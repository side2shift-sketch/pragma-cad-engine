import hashlib
import math
from pathlib import Path
from typing import Any

import cadquery as cq

from app.core.shop_profiles import get_shop_profile, validate_shop_profile_name
from app.manufacturing.cnc.cost import (
    estimate_cnc_cost,
    validate_cnc_cost_settings,
    validate_quantity,
)
from app.manufacturing.cnc.machine import (
    evaluate_machine_capabilities,
    resolve_machine_profile,
)
from app.manufacturing.cnc.operations import (
    interpret_part_features,
    validate_interpretation_config,
)
from app.manufacturing.cnc.parameters import (
    recommend_cnc_machining_parameters,
    validate_parameter_overrides,
)
from app.manufacturing.cnc.stock import (
    ALL_VALID_STOCK_TYPES,
    resolve_stock_model,
    validate_stock_spec,
)
from app.manufacturing.cnc.timing import (
    estimate_cnc_machining_time,
    validate_machining_time_settings,
    validate_material,
)


VALID_CLASSIFICATION_MODES = {
    "one_solid_per_part",
    "custom_groups",
    "uncertain_manual_review",
}

MAX_ASSEMBLY_SOLIDS_DETAIL = 100


def _extract_xcaf_leaf_records(file_path: str | Path) -> tuple[str | None, list[dict[str, Any]]]:
    """
    Attempt to extract STEP XCAF product and component metadata using OpenCascade.

    Returns `(root_product_name, leaf_records)` where each leaf record includes
    its placed bounding center, volume, and genuine XCAF component name if present.
    Never invents names when STEP uses a flattened compound.
    """

    try:
        from OCP.STEPCAFControl import STEPCAFControl_Reader
        from OCP.TCollection import TCollection_ExtendedString
        from OCP.TDataStd import TDataStd_Name
        from OCP.TDF import TDF_Label, TDF_LabelSequence
        from OCP.TDocStd import TDocStd_Document
        from OCP.TopAbs import TopAbs_SOLID
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopLoc import TopLoc_Location
        from OCP.TopoDS import TopoDS
        from OCP.XCAFDoc import XCAFDoc_DocumentTool
    except Exception:
        return None, []

    try:
        doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
        reader = STEPCAFControl_Reader()
        reader.SetNameMode(True)
        status = reader.ReadFile(str(file_path))
        if int(status) != 1:
            return None, []
        if not reader.Transfer(doc):
            return None, []

        shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
        free_labels = TDF_LabelSequence()
        shape_tool.GetFreeShapes(free_labels)
        if free_labels.Length() == 0:
            return None, []
    except Exception:
        return None, []

    def _read_name(lbl) -> str | None:
        try:
            attr = TDataStd_Name()
            if lbl.FindAttribute(TDataStd_Name.GetID_s(), attr):
                text = str(attr.Get().ToExtString()).strip()
                return text or None
        except Exception:
            return None
        return None

    def _is_placeholder_cad_name(text: str | None) -> bool:
        if not text:
            return True
        stripped = text.strip()
        lowered = stripped.lower()
        if not stripped:
            return True
        if stripped.isdigit():
            return True
        if len(stripped) == 36 and stripped.count("-") == 4:
            return True
        if lowered.startswith("open cascade step translator"):
            return True
        if lowered in {"compound", "solid", "shape", "none", "null", "unnamed"}:
            return True
        return False

    leaf_records: list[dict[str, Any]] = []
    root_product_name: str | None = None

    def _walk(label, parent_loc: TopLoc_Location, path_parts: list[str], in_component_tree: bool) -> None:
        nonlocal root_product_name
        local_name = _read_name(label)
        is_comp = bool(shape_tool.IsComponent_s(label))
        target_label = label
        ref_name = None
        if is_comp:
            ref_lbl = TDF_Label()
            if shape_tool.GetReferredShape_s(label, ref_lbl):
                target_label = ref_lbl
                ref_name = _read_name(ref_lbl)
            comp_loc = shape_tool.GetLocation_s(label)
            current_loc = parent_loc.Multiplied(comp_loc)
            in_component_tree = True
        else:
            current_loc = parent_loc

        chosen_name = local_name if not _is_placeholder_cad_name(local_name) else ref_name
        if _is_placeholder_cad_name(chosen_name):
            chosen_name = None

        if root_product_name is None and chosen_name:
            root_product_name = chosen_name

        next_path = path_parts + ([chosen_name] if chosen_name else [])

        children = TDF_LabelSequence()
        shape_tool.GetComponents_s(target_label, children)
        if children.Length() > 0:
            for idx in range(1, children.Length() + 1):
                _walk(children.Value(idx), current_loc, next_path, in_component_tree)
            return

        # Leaf node
        raw_shape = shape_tool.GetShape_s(target_label)
        if raw_shape.IsNull():
            return
        placed_shape = raw_shape.Moved(current_loc) if not current_loc.IsIdentity() else raw_shape

        exp = TopExp_Explorer(placed_shape, TopAbs_SOLID)
        solids_in_leaf = []
        while exp.More():
            solid_shape = cq.Solid.cast(TopoDS.Solid_s(exp.Current()))
            solids_in_leaf.append(solid_shape)
            exp.Next()

        # Genuine component identity requires either an XCAF component link or a single-solid named free root
        has_distinct_component = in_component_tree or (free_labels.Length() > 1 and len(solids_in_leaf) == 1)

        for s_obj in solids_in_leaf:
            bb = s_obj.BoundingBox()
            c = bb.center
            leaf_records.append(
                {
                    "source_component_name": chosen_name if has_distinct_component else None,
                    "source_product_name": root_product_name or chosen_name,
                    "assembly_path": " / ".join(next_path) if has_distinct_component and next_path else None,
                    "has_distinct_component_leaf": bool(has_distinct_component and chosen_name),
                    "center": (float(c.x), float(c.y), float(c.z)),
                    "volume_mm3": float(s_obj.Volume()),
                }
            )

    for idx in range(1, free_labels.Length() + 1):
        _walk(free_labels.Value(idx), TopLoc_Location(), [], False)

    return root_product_name, leaf_records


def identify_assembly_components(
    shape,
    *,
    file_path: str | Path | None = None,
    file_name: str | None = None,
) -> dict[str, Any]:
    """
    Identify detected solids and preserve genuine STEP/XCAF component metadata.

    Never fabricates CAD names or silently assumes flattened disconnected bodies
    are independent parts.
    """

    solids = shape.Solids()
    solid_count = len(solids)

    root_product_name = None
    leaf_records: list[dict[str, Any]] = []
    if file_path is not None:
        root_product_name, leaf_records = _extract_xcaf_leaf_records(file_path)

    used_leaf_indices: set[int] = set()
    detected_solids: list[dict[str, Any]] = []
    xcaf_matched_count = 0

    for idx, solid in enumerate(solids[:MAX_ASSEMBLY_SOLIDS_DETAIL], start=1):
        part_id = f"part_{idx:03d}"
        bbox = solid.BoundingBox()
        sx = round(max(0.0, float(bbox.xlen)), 3)
        sy = round(max(0.0, float(bbox.ylen)), 3)
        sz = round(max(0.0, float(bbox.zlen)), 3)
        bbox_vol_cm3 = round((sx * sy * sz) / 1000.0, 3)
        vol_mm3 = round(max(0.0, float(solid.Volume())), 3)
        vol_cm3 = round(vol_mm3 / 1000.0, 3)
        area_mm2 = round(max(0.0, float(solid.Area())), 3)
        valid = bool(solid.isValid())
        center = bbox.center

        matched_leaf = None
        best_dist = float("inf")
        for l_idx, leaf in enumerate(leaf_records):
            if l_idx in used_leaf_indices:
                continue
            lc = leaf["center"]
            dist = math.sqrt(
                (float(center.x) - lc[0]) ** 2
                + (float(center.y) - lc[1]) ** 2
                + (float(center.z) - lc[2]) ** 2
            )
            vol_diff = abs(vol_mm3 - leaf["volume_mm3"])
            if dist <= 0.25 and vol_diff <= max(0.5, 0.02 * max(vol_mm3, 1.0)):
                if dist < best_dist:
                    best_dist = dist
                    matched_leaf = (l_idx, leaf)

        source_comp_name = None
        assembly_path = None
        prod_name = root_product_name
        id_source = "generated_solid_index"
        if matched_leaf is not None:
            l_idx, leaf = matched_leaf
            used_leaf_indices.add(l_idx)
            prod_name = leaf.get("source_product_name") or root_product_name
            if leaf.get("has_distinct_component_leaf") and leaf.get("source_component_name"):
                source_comp_name = leaf["source_component_name"]
                assembly_path = leaf.get("assembly_path")
                id_source = "step_xcaf_component"
                xcaf_matched_count += 1

        if not valid or sx <= 0 or sy <= 0 or sz <= 0 or vol_mm3 <= 0:
            rec_status = "invalid_geometry_review_required"
        elif solid_count == 1:
            rec_status = "single_solid_part"
        elif id_source == "step_xcaf_component":
            rec_status = "identified_component"
        else:
            rec_status = "unclassified_solid_requires_confirmation"

        detected_solids.append(
            {
                "part_id": part_id,
                "solid_index": idx,
                "source_component_name": source_comp_name,
                "source_product_name": prod_name,
                "assembly_path": assembly_path,
                "identifier_source": id_source,
                "dimensions_mm": {"x": sx, "y": sy, "z": sz},
                "bounding_box_volume_cm3": bbox_vol_cm3,
                "volume_mm3": vol_mm3,
                "volume_cm3": vol_cm3,
                "surface_area_mm2": area_mm2,
                "face_count": len(solid.Faces()),
                "topology_valid": valid,
                "valid": valid,
                "recognition_status": rec_status,
            }
        )

    if solid_count <= 1:
        classification_status = "single_solid_part"
        requires_confirmation = False
    elif xcaf_matched_count == len(detected_solids) and len(detected_solids) > 0:
        classification_status = "xcaf_components_identified_confirmation_recommended"
        requires_confirmation = True
    else:
        classification_status = "unclassified_multi_solid_requires_confirmation"
        requires_confirmation = True

    asm_seed = f"{file_name or 'assembly'}:{solid_count}:{root_product_name or ''}"
    assembly_identifier = "asm_" + hashlib.sha1(asm_seed.encode("utf-8")).hexdigest()[:12]

    return {
        "assembly_identifier": assembly_identifier,
        "source_filename": file_name,
        "source_product_name": root_product_name,
        "total_detected_solids": solid_count,
        "xcaf_identified_count": xcaf_matched_count,
        "component_classification_status": classification_status,
        "requires_user_confirmation": requires_confirmation,
        "detected_solids": detected_solids,
    }


def validate_assembly_plan(
    assembly_plan: Any,
    *,
    solid_count: int,
    identified_components: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    Validate user-controlled component grouping and per-part configuration overrides.

    Prevents duplicate solid assignments, missing solid assignments (for confirmed
    quotations), and out-of-range solid references.
    """

    if not isinstance(assembly_plan, dict):
        raise ValueError("'assembly_plan' must be a JSON object.")

    mode_raw = assembly_plan.get("classification_mode")
    if not isinstance(mode_raw, str) or mode_raw.strip().lower() not in VALID_CLASSIFICATION_MODES:
        supported = ", ".join(sorted(VALID_CLASSIFICATION_MODES))
        raise ValueError(
            f"Unsupported assembly classification_mode '{mode_raw}'. Supported modes: {supported}"
        )
    mode = mode_raw.strip().lower()

    comp_by_solid = {item["solid_index"]: item for item in identified_components}

    if mode == "uncertain_manual_review":
        return {
            "classification_mode": mode,
            "confirmed_by_user": bool(assembly_plan.get("confirmed_by_user", False)),
            "parts": [],
        }

    confirmed = assembly_plan.get("confirmed_by_user")
    if confirmed is not True:
        raise ValueError(
            "User confirmation ('confirmed_by_user': true) is required before "
            "generating per-part CNC manufacturing estimates for multi-solid geometry."
        )

    raw_parts = assembly_plan.get("parts")

    if mode == "one_solid_per_part" and raw_parts is None:
        expanded_parts = []
        for idx in range(1, solid_count + 1):
            comp = comp_by_solid.get(idx, {})
            expanded_parts.append(
                {
                    "part_id": comp.get("part_id") or f"part_{idx:03d}",
                    "part_name": comp.get("source_component_name"),
                    "solid_indices": [idx],
                }
            )
        return {
            "classification_mode": mode,
            "confirmed_by_user": True,
            "parts": expanded_parts,
        }

    if not isinstance(raw_parts, list) or len(raw_parts) == 0:
        raise ValueError(
            f"'assembly_plan.parts' must be a non-empty list for '{mode}'."
        )

    seen_part_ids: set[str] = set()
    assigned_solids: list[int] = []
    cleaned_parts: list[dict[str, Any]] = []

    for pos, entry in enumerate(raw_parts, start=1):
        if not isinstance(entry, dict):
            raise ValueError(f"assembly_plan.parts[{pos - 1}] must be an object.")

        pid = str(entry.get("part_id") or f"part_{pos:03d}").strip()
        if not pid:
            raise ValueError(f"assembly_plan.parts[{pos - 1}] has an empty 'part_id'.")
        if pid in seen_part_ids:
            raise ValueError(f"Duplicate component part_id '{pid}' in assembly_plan.")
        seen_part_ids.add(pid)

        indices_raw = entry.get("solid_indices")
        if not isinstance(indices_raw, list) or len(indices_raw) == 0:
            raise ValueError(
                f"Component '{pid}' must specify a non-empty 'solid_indices' list."
            )

        clean_indices: list[int] = []
        for s_idx in indices_raw:
            if isinstance(s_idx, bool) or not isinstance(s_idx, int):
                raise ValueError(
                    f"Component '{pid}' solid_indices must contain integer solid numbers."
                )
            if s_idx < 1 or s_idx > solid_count:
                raise ValueError(
                    f"Component '{pid}' references solid index {s_idx}, which is out of range (1..{solid_count})."
                )
            if s_idx in clean_indices or s_idx in assigned_solids:
                raise ValueError(
                    f"Duplicate assignment of solid index {s_idx}; each solid may belong to only one part."
                )
            clean_indices.append(s_idx)
            assigned_solids.append(s_idx)

        if mode == "one_solid_per_part" and len(clean_indices) != 1:
            raise ValueError(
                f"Component '{pid}' must reference exactly 1 solid in 'one_solid_per_part' mode."
            )

        # Validate per-part material / quantity / profile / stock_type syntax early
        if entry.get("material") is not None:
            validate_material(entry["material"])
        if entry.get("quantity") is not None:
            validate_quantity(entry["quantity"])
        if entry.get("shop_profile") is not None:
            validate_shop_profile_name(entry["shop_profile"])
        if entry.get("stock_type") is not None:
            st = str(entry["stock_type"]).strip().lower()
            if st not in ALL_VALID_STOCK_TYPES:
                raise ValueError(
                    f"Component '{pid}' specifies unsupported stock_type '{entry['stock_type']}'."
                )

        first_comp = comp_by_solid.get(clean_indices[0], {})
        default_source_name = (
            first_comp.get("source_component_name")
            if len(clean_indices) == 1
            else None
        )
        part_name_raw = entry.get("part_name")
        part_name = (
            str(part_name_raw).strip()
            if part_name_raw is not None and str(part_name_raw).strip()
            else default_source_name
        )

        cleaned_parts.append(
            {
                "part_id": pid,
                "part_name": part_name,
                "solid_indices": clean_indices,
                "material": entry.get("material"),
                "quantity": entry.get("quantity"),
                "shop_profile": entry.get("shop_profile"),
                "stock_type": entry.get("stock_type"),
                "stock_dimensions": entry.get("stock_dimensions"),
                "stock_price_per_kg": entry.get("stock_price_per_kg"),
                "parameter_overrides": entry.get("parameter_overrides"),
                "machine_id": entry.get("machine_id"),
            }
        )

    expected = set(range(1, solid_count + 1))
    missing = sorted(expected - set(assigned_solids))
    if missing:
        raise ValueError(
            f"All detected solids (1..{solid_count}) must be assigned cleanly; missing solid index(es): {missing}."
        )

    return {
        "classification_mode": mode,
        "confirmed_by_user": True,
        "parts": cleaned_parts,
    }


def _combine_grouped_solids(
    solids: list[Any],
    solid_indices: list[int],
) -> tuple[Any, dict[str, Any]]:
    """
    Build a single solid shape for a grouped component without naively adding
    overlapping volumes. Uses OpenCascade boolean fuse and detects disconnected bodies.
    """

    selected = [solids[i - 1] for i in solid_indices]
    if len(selected) == 1:
        return selected[0], {
            "combination_method": "single_solid",
            "overlap_detected": False,
            "overlap_volume_mm3": 0.0,
            "warnings": [],
        }

    # Check pairwise boolean intersections to detect geometric overlap cleanly
    overlap_volume_mm3 = 0.0
    for i in range(len(selected)):
        for j in range(i + 1, len(selected)):
            try:
                inter = selected[i].intersect(selected[j])
                iv = float(inter.Volume())
                if math.isfinite(iv) and iv > 1e-3:
                    overlap_volume_mm3 += iv
            except Exception:
                pass

    overlap_detected = overlap_volume_mm3 > 1e-3

    fused = selected[0]
    for other in selected[1:]:
        try:
            fused = fused.fuse(other)
        except Exception as exc:
            raise ValueError(
                f"Failed to boolean-combine grouped solids {solid_indices}: {exc}"
            ) from exc

    fused_solids = fused.Solids()
    if len(fused_solids) != 1:
        raise ValueError(
            f"Grouped solids {solid_indices} form {len(fused_solids)} disconnected bodies "
            "after boolean union; disconnected bodies cannot be estimated as one continuous "
            "machined workpiece without physical joining or splitting into separate parts."
        )

    part_shape = fused_solids[0]
    warnings: list[str] = []
    if overlap_detected:
        warnings.append(
            f"Grouped solids {solid_indices} had {round(overlap_volume_mm3, 2)} mm³ of CAD overlap; "
            "combined using boolean union rather than summing overlapping solid volumes."
        )
    else:
        warnings.append(
            f"Grouped touching solids {solid_indices} into one composite solid via boolean union."
        )

    return part_shape, {
        "combination_method": "boolean_fuse",
        "overlap_detected": overlap_detected,
        "overlap_volume_mm3": round(overlap_volume_mm3, 3),
        "warnings": warnings,
    }


def _extract_part_geometry_summary(part_shape, part_id: str) -> dict[str, Any]:
    bbox = part_shape.BoundingBox()
    dx = round(float(bbox.xlen), 3)
    dy = round(float(bbox.ylen), 3)
    dz = round(float(bbox.zlen), 3)
    if not (math.isfinite(dx) and math.isfinite(dy) and math.isfinite(dz)) or dx <= 0 or dy <= 0 or dz <= 0:
        raise ValueError(f"Component '{part_id}' bounding box has zero or invalid extent.")

    vol = round(max(0.0, float(part_shape.Volume())), 3)
    area = round(max(0.0, float(part_shape.Area())), 3)
    faces = part_shape.Faces()
    if not faces or vol <= 0:
        raise ValueError(f"Component '{part_id}' has zero volume or missing B-Rep faces.")

    return {
        "valid": bool(part_shape.isValid()),
        "solid_count": 1,
        "is_assembly": False,
        "dimensions_mm": {"x": dx, "y": dy, "z": dz},
        "volume_mm3": vol,
        "volume_cm3": round(vol / 1000.0, 3),
        "surface_area_mm2": area,
        "topology": {
            "face_count": len(faces),
            "edge_count": len(part_shape.Edges()),
            "vertex_count": len(part_shape.Vertices()),
        },
    }


def run_assembly_cnc_estimation(
    *,
    shape,
    file_path: str | Path | None,
    file_name: str,
    assembly_plan: dict[str, Any],
    default_material: str = "aluminum_6061",
    default_quantity: int = 1,
    default_shop_profile: str | None = None,
    interpretation_config: dict[str, Any] | None = None,
    base_time_settings: dict[str, Any] | None = None,
    base_cost_settings: dict[str, Any] | None = None,
    default_parameter_overrides: dict[str, Any] | None = None,
    configured_cutting_data: dict[str, Any] | None = None,
    default_machine_profile: dict[str, Any] | None = None,
    available_machine_profiles: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    Execute user-confirmed multi-solid component grouping and independent per-part
    CNC geometry, stock, feature, time, and cost estimation, then aggregate valid
    parts into a transparent (complete or partial) assembly quotation.
    """

    solids = shape.Solids()
    solid_count = len(solids)
    identification = identify_assembly_components(
        shape, file_path=file_path, file_name=file_name
    )
    comp_by_solid = {
        c["solid_index"]: c for c in identification["detected_solids"]
    }

    validated_plan = validate_assembly_plan(
        assembly_plan,
        solid_count=solid_count,
        identified_components=identification["detected_solids"],
    )

    mode = validated_plan["classification_mode"]
    if mode == "uncertain_manual_review":
        return {
            "assembly_identifier": identification["assembly_identifier"],
            "source_filename": file_name,
            "source_product_name": identification["source_product_name"],
            "total_detected_solids": solid_count,
            "total_confirmed_parts": 0,
            "successful_parts_count": 0,
            "failed_parts_count": 0,
            "review_required_parts_count": solid_count,
            "unclassified_solids": [c["solid_index"] for c in identification["detected_solids"]],
            "component_classification_status": "manual_classification_required",
            "assembly_validation_status": "pending_user_classification",
            "is_partial_estimate": True,
            "detected_solids": identification["detected_solids"],
            "parts": [],
            "totals": None,
            "assumptions": [
                "Assembly marked for manual classification; confirm 1-part-per-solid or grouped solid assignments to run per-part CNC costing."
            ],
            "warnings": [
                "Assembly component grouping has not been confirmed; individual part estimates and assembly totals were withheld to avoid misleading quotations."
            ],
        }

    validate_interpretation_config(interpretation_config)
    parts_output: list[dict[str, Any]] = []

    for part_spec in validated_plan["parts"]:
        pid = part_spec["part_id"]
        indices = part_spec["solid_indices"]
        first_meta = comp_by_solid.get(indices[0], {})
        source_comp_name = (
            first_meta.get("source_component_name") if len(indices) == 1 else None
        )
        part_name = part_spec.get("part_name") or source_comp_name
        mat_key, mat_info = validate_material(part_spec.get("material") or default_material)
        part_qty = validate_quantity(part_spec.get("quantity") or default_quantity)

        profile_key = (
            part_spec.get("shop_profile")
            if part_spec.get("shop_profile") is not None
            else default_shop_profile
        )
        profile_data = get_shop_profile(profile_key) if profile_key else None

        part_time_cfg = dict(profile_data["time_settings"]) if profile_data else {}
        if base_time_settings:
            part_time_cfg.update(base_time_settings)
        validated_time_cfg = (
            validate_machining_time_settings(part_time_cfg) if part_time_cfg else None
        )

        part_cost_cfg = dict(profile_data["cost_settings"]) if profile_data else {}
        if base_cost_settings:
            part_cost_cfg.update(base_cost_settings)
        if part_spec.get("stock_price_per_kg") is not None:
            raw_p = part_spec["stock_price_per_kg"]
            if (
                isinstance(raw_p, bool)
                or not isinstance(raw_p, (int, float))
                or not math.isfinite(raw_p)
                or float(raw_p) < 0
            ):
                parts_output.append(
                    _failed_part_record(
                        part_id=pid,
                        part_name=part_name,
                        source_component_name=source_comp_name,
                        solid_indices=indices,
                        material_key=mat_key,
                        quantity=part_qty,
                        status="stock_incompatible",
                        error=f"Invalid stock_price_per_kg '{raw_p}' for component '{pid}'.",
                    )
                )
                continue
            part_cost_cfg["material_price_per_kg"] = float(raw_p)
        validated_cost_cfg = (
            validate_cnc_cost_settings(part_cost_cfg) if part_cost_cfg else None
        )

        part_warnings: list[str] = []
        part_geom = None
        try:
            part_shape, group_meta = _combine_grouped_solids(solids, indices)
            part_warnings.extend(group_meta["warnings"])
            part_geom = _extract_part_geometry_summary(part_shape, pid)
            if not part_geom["valid"]:
                raise ValueError(
                    f"Component '{pid}' solid topology failed OpenCascade validity check; manual review required."
                )
        except Exception as geom_exc:
            parts_output.append(
                _failed_part_record(
                    part_id=pid,
                    part_name=part_name,
                    source_component_name=source_comp_name,
                    solid_indices=indices,
                    material_key=mat_key,
                    quantity=part_qty,
                    status="manual_review_required",
                    error=str(geom_exc),
                    dimensions_mm=part_geom["dimensions_mm"] if part_geom else None,
                    volume_cm3=part_geom["volume_cm3"] if part_geom else None,
                    warnings=part_warnings,
                )
            )
            continue

        try:
            interp = interpret_part_features(part_shape, config=interpretation_config)
            part_time = estimate_cnc_machining_time(
                interpretation_result=interp,
                part_geometry=part_geom,
                material=mat_key,
                settings=validated_time_cfg,
            )
        except Exception as proc_exc:
            parts_output.append(
                _failed_part_record(
                    part_id=pid,
                    part_name=part_name,
                    source_component_name=source_comp_name,
                    solid_indices=indices,
                    material_key=mat_key,
                    quantity=part_qty,
                    status="manual_review_required",
                    error=f"Feature/timing estimation failed for '{pid}': {proc_exc}",
                    dimensions_mm=part_geom["dimensions_mm"],
                    volume_cm3=part_geom["volume_cm3"],
                    warnings=part_warnings,
                )
            )
            continue

        # Default confirmed single part to 'automatic' if stock_type omitted (or use explicit choice)
        chosen_stock_type = part_spec.get("stock_type")
        chosen_stock_dims = part_spec.get("stock_dimensions")
        if chosen_stock_type is None:
            chosen_stock_type = "automatic"
            chosen_stock_dims = None

        try:
            validate_stock_spec(chosen_stock_type, chosen_stock_dims)
            part_stock = resolve_stock_model(
                part_geometry=part_geom,
                interpretation_result=interp,
                machining_time_result=part_time,
                stock_type=chosen_stock_type,
                stock_dimensions=chosen_stock_dims,
            )
        except Exception as stock_exc:
            parts_output.append(
                _failed_part_record(
                    part_id=pid,
                    part_name=part_name,
                    source_component_name=source_comp_name,
                    solid_indices=indices,
                    material_key=mat_key,
                    quantity=part_qty,
                    status="stock_incompatible",
                    error=str(stock_exc),
                    dimensions_mm=part_geom["dimensions_mm"],
                    volume_cm3=part_geom["volume_cm3"],
                    warnings=part_warnings,
                    stock_analysis={
                        "stock_type": chosen_stock_type,
                        "stock_dimensions_mm": chosen_stock_dims,
                        "finished_part_volume_cm3": part_geom["volume_cm3"],
                        "validation_status": "failed",
                        "validation_messages": [str(stock_exc)],
                    },
                )
            )
            continue

        try:
            part_cost = estimate_cnc_cost(
                machining_time_result=part_time,
                quantity=part_qty,
                settings=validated_cost_cfg,
                stock_result=part_stock,
            )
        except Exception as cost_exc:
            parts_output.append(
                _failed_part_record(
                    part_id=pid,
                    part_name=part_name,
                    source_component_name=source_comp_name,
                    solid_indices=indices,
                    material_key=mat_key,
                    quantity=part_qty,
                    status="failed",
                    error=str(cost_exc),
                    dimensions_mm=part_geom["dimensions_mm"],
                    volume_cm3=part_geom["volume_cm3"],
                    warnings=part_warnings,
                    stock_analysis=part_stock,
                )
            )
            continue

        # Independent per-part cutting parameter recommendations (never blocks other parts)
        part_ovr = (
            part_spec.get("parameter_overrides")
            if part_spec.get("parameter_overrides") is not None
            else default_parameter_overrides
        )
        part_params = None
        try:
            part_params = recommend_cnc_machining_parameters(
                interpretation_result=interp,
                part_geometry=part_geom,
                machining_time_result=part_time,
                material_id=mat_key,
                parameter_overrides=part_ovr,
                configured_cutting_data=configured_cutting_data,
            )
            for op_rec in part_params.get("operations", []):
                part_warnings.extend(op_rec.get("warnings") or [])
        except Exception as param_exc:
            part_warnings.append(
                f"Machining parameter recommendation unavailable for '{pid}': {param_exc}"
            )
            part_params = {
                "workpiece_material": {"material_id": mat_key},
                "summary": {
                    "total_operations": 0,
                    "recommended_count": 0,
                    "missing_data_count": 1,
                    "unsupported_count": 0,
                    "out_of_range_count": 0,
                },
                "operations": [],
                "error": str(param_exc),
            }

        part_warnings.extend(interp.get("part_uncertainties") or [])

        # Per-part machine capability evaluation (never fails whole assembly when one part misses/fails machine limits)
        part_machine_id = part_spec.get("machine_id")
        part_machine_profile = default_machine_profile
        if part_machine_id is not None and str(part_machine_id).strip():
            part_machine_profile = resolve_machine_profile(
                str(part_machine_id),
                custom_profiles=available_machine_profiles,
            )

        part_machine_analysis = evaluate_machine_capabilities(
            machine_profile=part_machine_profile,
            part_dimensions_mm=part_geom["dimensions_mm"],
            stock_analysis=part_cost["stock_analysis"],
            machining_parameters=part_params,
            machining_time_result=part_time,
        )
        part_warnings.extend(part_machine_analysis.get("warnings") or [])
        part_warnings = list(dict.fromkeys(part_warnings))

        parts_output.append(
            {
                "part_id": pid,
                "part_name": part_name,
                "source_component_name": source_comp_name,
                "identifier_source": (
                    first_meta.get("identifier_source")
                    if len(indices) == 1
                    else "user_grouped_component"
                ),
                "solid_indices": indices,
                "combination_method": group_meta["combination_method"],
                "dimensions_mm": part_geom["dimensions_mm"],
                "finished_part_volume_cm3": part_geom["volume_cm3"],
                "surface_area_mm2": part_geom["surface_area_mm2"],
                "topology": part_geom["topology"],
                "material": {
                    "key": mat_key,
                    "label": mat_info["label"],
                },
                "quantity": part_qty,
                "shop_profile": (
                    {"key": profile_data["key"], "label": profile_data["label"]}
                    if profile_data
                    else None
                ),
                "stock_analysis": part_cost["stock_analysis"],
                "machining_parameters": part_params,
                "machine_analysis": part_machine_analysis,
                "recognized_features": {
                    "cylindrical_feature_count": interp["part_summary"]["cylindrical_feature_count"],
                    "average_confidence_score": interp["part_summary"].get("average_confidence_score"),
                    "classification_status_counts": interp["operation_summary"].get(
                        "classification_status_counts"
                    ),
                    "features": interp["interpreted_features"],
                },
                "inferred_operations": list(
                    (interp["operation_summary"].get("primary_operation_counts") or {}).keys()
                )
                or ["bulk_facing_and_roughing"],
                "machining_time": part_time["time_breakdown"],
                "cost_breakdown": part_cost["cost_breakdown"],
                "batch_summary": part_cost["batch_summary"],
                "pricing_model": part_cost["pricing_model"],
                "estimation_status": "completed",
                "error": None,
                "warnings": part_warnings,
            }
        )

    return _build_assembly_summary(
        identification=identification,
        file_name=file_name,
        solid_count=solid_count,
        mode=mode,
        parts_output=parts_output,
    )


def _failed_part_record(
    *,
    part_id: str,
    part_name: str | None,
    source_component_name: str | None,
    solid_indices: list[int],
    material_key: str,
    quantity: int,
    status: str,
    error: str,
    dimensions_mm: dict[str, float] | None = None,
    volume_cm3: float | None = None,
    warnings: list[str] | None = None,
    stock_analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "part_id": part_id,
        "part_name": part_name,
        "source_component_name": source_component_name,
        "identifier_source": "generated_solid_index" if len(solid_indices) == 1 else "user_grouped_component",
        "solid_indices": solid_indices,
        "combination_method": "single_solid" if len(solid_indices) == 1 else "grouped_failed",
        "dimensions_mm": dimensions_mm,
        "finished_part_volume_cm3": volume_cm3,
        "material": {"key": material_key},
        "quantity": quantity,
        "stock_analysis": stock_analysis,
        "machining_parameters": None,
        "machine_analysis": None,
        "recognized_features": None,
        "inferred_operations": [],
        "machining_time": None,
        "cost_breakdown": None,
        "batch_summary": None,
        "pricing_model": None,
        "estimation_status": status,
        "error": error,
        "warnings": list(warnings or []),
    }


def _build_assembly_summary(
    *,
    identification: dict[str, Any],
    file_name: str,
    solid_count: int,
    mode: str,
    parts_output: list[dict[str, Any]],
) -> dict[str, Any]:
    successful = [p for p in parts_output if p["estimation_status"] == "completed"]
    failed = [p for p in parts_output if p["estimation_status"] in {"failed", "stock_incompatible"}]
    review_req = [p for p in parts_output if p["estimation_status"] == "manual_review_required"]

    total_confirmed = len(parts_output)
    succ_count = len(successful)
    fail_count = len(failed)
    rev_count = len(review_req)
    is_partial = succ_count < total_confirmed

    if succ_count == total_confirmed and total_confirmed > 0:
        asm_val_status = "complete"
    elif succ_count > 0:
        asm_val_status = "partial"
    else:
        asm_val_status = "failed_no_valid_parts"

    if succ_count > 0:
        total_mat = 0.0
        total_mach = 0.0
        total_setup = 0.0
        total_labor = 0.0
        total_elec = 0.0
        total_tooling = 0.0
        total_add = 0.0
        total_over = 0.0
        total_prod = 0.0
        total_sell = 0.0
        total_time_sec = 0.0
        total_weight_kg = 0.0

        for part in successful:
            qty = int(part["quantity"])
            cb = part["cost_breakdown"]
            bs = part["batch_summary"]
            tb = part["machining_time"]
            sa = part["stock_analysis"]

            total_mat += float(cb["material_cost"]) * qty
            total_mach += float(cb["machine_cost"]) * qty
            total_setup += float(cb["setup_cost_per_part"]) * qty
            total_labor += float(cb["labor_cost"]) * qty
            total_elec += float(cb["electricity_cost"]) * qty
            total_tooling += float(cb["tooling_cost_per_part"]) * qty
            total_add += float(cb.get("additional_process_cost_per_part", 0.0)) * qty
            total_over += float(cb["overhead_cost"]) * qty
            total_prod += float(bs["total_production_cost"])
            total_sell += float(bs["total_selling_price"])
            total_time_sec += float(tb["setup_time_sec"]) + float(tb["cycle_time_per_part_sec"]) * qty
            total_weight_kg += float(sa["stock_weight_kg"]) * qty

        totals = {
            "currency": "INR",
            "is_partial_total": is_partial,
            "included_part_ids": [p["part_id"] for p in successful],
            "excluded_part_ids": [p["part_id"] for p in parts_output if p["estimation_status"] != "completed"],
            "total_raw_material_cost": round(total_mat, 2),
            "total_machining_cost": round(total_mach, 2),
            "total_setup_cost": round(total_setup, 2),
            "total_labour_cost": round(total_labor, 2),
            "total_electricity_cost": round(total_elec, 2),
            "total_tooling_cost": round(total_tooling, 2),
            "total_additional_process_cost": round(total_add, 2),
            "total_overhead_cost": round(total_over, 2),
            "total_production_cost": round(total_prod, 2),
            "total_selling_price": round(total_sell, 2),
            "total_estimated_machining_time_sec": round(total_time_sec, 2),
            "total_raw_stock_weight_kg": round(total_weight_kg, 4),
        }
    else:
        totals = None

    asm_warnings: list[str] = []
    if is_partial:
        asm_warnings.append(
            f"PARTIAL ASSEMBLY ESTIMATE: Only {succ_count} of {total_confirmed} confirmed "
            "component(s) succeeded. Totals exclude failed or review-required parts."
        )
    for p in failed + review_req:
        if p.get("error"):
            asm_warnings.append(f"{p['part_id']} ({p['estimation_status']}): {p['error']}")

    # Aggregate assembly-level machine capability validation honestly
    m_counts = {
        "passed": 0,
        "constraint_exceeded": 0,
        "incomplete_data": 0,
        "manual_review_required": 0,
        "not_evaluated": 0,
    }
    machines_used: list[dict[str, Any]] = []
    seen_m_ids: set[str] = set()
    for p in parts_output:
        if p.get("estimation_status") != "completed":
            m_counts["manual_review_required"] += 1
            continue
        ma = p.get("machine_analysis") or {}
        vst = ma.get("validation_status") or "not_evaluated"
        if vst in m_counts:
            m_counts[vst] += 1
        else:
            m_counts["incomplete_data"] += 1
        mid = ma.get("machine_id")
        if mid and mid not in seen_m_ids:
            seen_m_ids.add(mid)
            machines_used.append(
                {
                    "machine_id": mid,
                    "machine_name": ma.get("machine_name"),
                    "machine_type": ma.get("machine_type"),
                    "profile_completeness": ma.get("profile_completeness"),
                }
            )
        for mw in ma.get("warnings") or []:
            asm_warnings.append(f"{p['part_id']}: {mw}")

    if total_confirmed == 0 or m_counts["not_evaluated"] == total_confirmed:
        asm_machine_status = "not_evaluated"
    elif m_counts["constraint_exceeded"] > 0:
        asm_machine_status = "constraint_exceeded"
    elif m_counts["manual_review_required"] > 0:
        asm_machine_status = "manual_review_required"
    elif m_counts["incomplete_data"] > 0 or m_counts["not_evaluated"] > 0:
        asm_machine_status = "incomplete_data"
    else:
        asm_machine_status = "passed"

    asm_warnings = list(dict.fromkeys(asm_warnings))

    machine_validation_summary = {
        "overall_machine_validation_status": asm_machine_status,
        "machines_evaluated": machines_used,
        "status_counts": m_counts,
        "full_machine_feasibility_claim_allowed": asm_machine_status == "passed" and not is_partial,
    }

    return {
        "assembly_identifier": identification["assembly_identifier"],
        "source_filename": file_name,
        "source_product_name": identification["source_product_name"],
        "classification_mode": mode,
        "total_detected_solids": solid_count,
        "total_confirmed_parts": total_confirmed,
        "successful_parts_count": succ_count,
        "failed_parts_count": fail_count,
        "review_required_parts_count": rev_count,
        "unclassified_solids": [],
        "component_classification_status": f"user_confirmed_{mode}",
        "assembly_validation_status": asm_val_status,
        "is_partial_estimate": is_partial,
        "detected_solids": identification["detected_solids"],
        "parts": parts_output,
        "totals": totals,
        "machine_validation_summary": machine_validation_summary,
        "assumptions": [
            "Each confirmed component is quoted independently with its own bounding envelope, raw stock blank, recognized cylindrical features, setup time, tooling, and cost breakdown.",
            "Assembly totals sum batch-level costs across completed parts without sharing stock blanks or double-counting material.",
            "Inferred operations remain preliminary heuristic indicators, not verified CAM toolpaths or collision-checked G-code.",
        ],
        "warnings": asm_warnings,
    }
