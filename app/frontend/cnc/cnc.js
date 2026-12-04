import {
  apiJson,
  bindDropZone,
  escapeHtml,
  fmtCurrency,
  fmtNum,
  fmtSec,
  hideFeedback,
  parsePositiveIntQuantity,
  renderInFlightCard,
  renderJobCard,
  renderLedgerRows,
  renderMetricBoxes,
  renderNotesAccordion,
  renderTransparencySection,
  renderValidationNotice,
  showFeedback,
  startJobPolling,
} from "../shared/api.js";

const CNC_STAGES = [
  "validating_input",
  "running_cnc_engine",
  "finalizing",
];

const FALLBACK_CNC_BASIS =
  "Machining time and cost are estimated using CAD geometry, detected features, inferred machining operations and Pragma's estimation model. Actual machining strategy, machine selection, tolerances and production conditions may change the final cost and time.";

const STOCK_DIM_LABELS = {
  length_mm: "Length (mm)",
  width_mm: "Width (mm)",
  height_mm: "Height (mm)",
  diameter_mm: "Diameter (mm)",
  thickness_mm: "Thickness (mm)",
  side_mm: "Side (mm)",
};

function formatStockDims(sa) {
  const dims = (sa && sa.stock_dimensions_mm) || null;
  if (!dims || typeof dims !== "object") return "N/A";
  if (dims.diameter_mm !== undefined && dims.length_mm !== undefined) {
    return `Ø${dims.diameter_mm} × ${dims.length_mm} mm`;
  }
  if (dims.side_mm !== undefined && dims.length_mm !== undefined) {
    return `${dims.side_mm} × ${dims.side_mm} × ${dims.length_mm} mm`;
  }
  if (dims.length_mm !== undefined && dims.width_mm !== undefined && dims.thickness_mm !== undefined) {
    return `${dims.length_mm} × ${dims.width_mm} × ${dims.thickness_mm} mm`;
  }
  if (dims.length_mm !== undefined && dims.width_mm !== undefined && dims.height_mm !== undefined) {
    return `${dims.length_mm} × ${dims.width_mm} × ${dims.height_mm} mm`;
  }
  if (dims.x !== undefined && dims.y !== undefined && dims.z !== undefined) {
    return `${dims.x} × ${dims.y} × ${dims.z} mm`;
  }
  return Object.entries(dims).map(([k, v]) => `${k}: ${v} mm`).join(", ");
}

let selectedFile = null;
let pollTimer = null;
let listenersBound = false;
let hasDisplayedQuote = false;
let stockTypesMeta = {};
let cncCapsCache = null;

function formatMachineStatusPill(status) {
  const map = {
    passed: ["pill-ok", "Passed"],
    constraint_exceeded: ["pill-err", "Constraint Exceeded"],
    incomplete_data: ["pill-warn", "Incomplete Data"],
    manual_review_required: ["pill-warn", "Manual Review Required"],
    not_evaluated: ["", "Not Evaluated"],
  };
  const [cls, label] = map[status] || ["pill-warn", String(status || "Unknown").replaceAll("_", " ")];
  return `<span class="${cls ? `pill ${cls}` : "tag"}">${escapeHtml(label)}</span>`;
}

function buildMachineOptionsHtml(selectedMachineId = "", blankLabel = "None (Machine Check Not Evaluated)") {
  const machines = (cncCapsCache && cncCapsCache.machines) || {};
  const opts = Object.entries(machines)
    .map(([mid, m]) => {
      const compLabel = m.configuration_status === "incomplete" ? "Incomplete Specs" : "Complete";
      return `<option value="${escapeHtml(mid)}" ${mid === selectedMachineId ? "selected" : ""}>${escapeHtml(m.machine_name)} (${escapeHtml(m.machine_type_label || m.machine_type)} • ${compLabel})</option>`;
    })
    .join("");
  return `<option value="">${escapeHtml(blankLabel)}</option>${opts}`;
}

function renderCncMachinePreview(machineId) {
  const el = document.getElementById("cncMachinePreview");
  if (!el) return;
  const machines = (cncCapsCache && cncCapsCache.machines) || {};
  const m = machineId ? machines[machineId] : null;
  if (!m) {
    el.innerHTML = "";
    el.classList.add("hidden");
    return;
  }
  const env = m.working_envelope || {};
  const sp = m.spindle_specs || {};
  const fd = m.feed_specs || {};
  const tl = m.tooling_specs || {};
  const envText = m.machine_type === "cnc_turning"
    ? `Max Swing Ø${env.max_workpiece_diameter_mm ?? "?"} × L${env.max_workpiece_length_mm ?? "?"} mm`
    : `Travel ${env.x_travel_mm ?? "?"}×${env.y_travel_mm ?? "?"}×${env.z_travel_mm ?? "?"} mm`;
  const rpmText = sp.max_rpm ? `${sp.min_rpm ?? "?"}–${sp.max_rpm} RPM` : "RPM unconfigured";
  const pwrText = sp.max_power_kw ? `${sp.max_power_kw} kW` : "Power N/A";
  const feedText = fd.max_programmed_feed_mm_per_min ? `${fd.max_programmed_feed_mm_per_min} mm/min` : "Feed N/A";
  const compPill = m.configuration_status === "complete"
    ? `<span class="pill pill-ok">Complete Profile</span>`
    : `<span class="pill pill-warn">Incomplete Profile</span>`;
  el.innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap; margin-bottom:4px;">
      <strong>${escapeHtml(m.machine_name)}</strong>
      ${compPill}
    </div>
    <div>${escapeHtml(m.manufacturer || "Reference")} ${m.model ? `• ${escapeHtml(m.model)}` : ""} • ${escapeHtml(envText)} • ${escapeHtml(rpmText)} • ${escapeHtml(pwrText)} • Max Feed ${escapeHtml(feedText)}</div>
    ${tl.supported_tool_families ? `<div>Tools: ${escapeHtml(tl.supported_tool_families.join(", "))}${tl.max_tool_diameter_mm ? ` (Max Ø${tl.max_tool_diameter_mm} mm)` : ""}</div>` : ""}
    ${Array.isArray(m.completeness && m.completeness.missing_specifications) && m.completeness.missing_specifications.length ? `<div style="margin-top:4px; color:var(--warn);">Missing specs: ${escapeHtml(m.completeness.missing_specifications.join(", "))}</div>` : ""}
  `;
  el.classList.remove("hidden");
}

function renderMachineAnalysisSection(ma, isNested = false) {
  if (!ma) return "";
  const st = ma.validation_status || "not_evaluated";
  const pillHtml = formatMachineStatusPill(st);

  if (st === "not_evaluated") {
    const msg = `<p class="small muted">${escapeHtml((ma.assumptions && ma.assumptions[0]) || "No CNC machine selected; machine validation was not performed.")}</p>`;
    if (isNested) {
      return `
        <div class="sub-heading" style="margin-top:14px;">Machine Capability Validation ${pillHtml}</div>
        ${msg}
      `;
    }
    return `
      <details class="accordion">
        <summary class="accordion-trigger">
          <span>Machine Capability &amp; Constraint Validation</span>
          <span class="accordion-meta">
            ${pillHtml}
            <span class="chevron" aria-hidden="true"></span>
          </span>
        </summary>
        <div class="accordion-body">${msg}</div>
      </details>
    `;
  }

  const env = ma.working_envelope || {};
  const sp = ma.spindle_validation || {};
  const fd = ma.feed_validation || {};
  const tl = ma.tooling_validation || {};
  const pw = ma.power_validation || {};
  const tq = ma.torque_validation || {};
  const tc = ma.time_comparison || {};
  const ops = Array.isArray(ma.operations) ? ma.operations : [];

  const envStatusText = String(env.status || "not_evaluated").replaceAll("_", " ");
  const domainBoxes = renderMetricBoxes([
    ["Selected Machine", `${escapeHtml(ma.machine_name || ma.machine_id)} (${escapeHtml(ma.machine_type_label || ma.machine_type)})`, false],
    ["Profile Completeness", `${escapeHtml(ma.profile_completeness || "unknown")} (${escapeHtml(String(ma.machine_data_source || "").replaceAll("_", " "))})`, false],
    ["Working Envelope", `${escapeHtml(envStatusText)}`, false],
    ["Spindle RPM", `${escapeHtml(String(sp.status || "not_evaluated").replaceAll("_", " "))}`, false],
    ["Feed Rate", `${escapeHtml(String(fd.status || "not_evaluated").replaceAll("_", " "))}`, false],
    ["Tool Compatibility", `${escapeHtml(String(tl.status || "not_evaluated").replaceAll("_", " "))}`, false],
    ["Spindle Power / Torque", `${escapeHtml(String(pw.status || "incomplete_data").replaceAll("_", " "))} / ${escapeHtml(String(tq.status || "incomplete_data").replaceAll("_", " "))}`, false],
    ["Cutting Time Comparison", tc.machine_constrained_cutting_time_sec != null ? `${fmtSec(ma.original_theoretical_cutting_time_sec)} orig → ${fmtSec(tc.machine_constrained_cutting_time_sec)} machine-ltd` : `${fmtSec(ma.original_theoretical_cutting_time_sec)} orig`, false],
  ]);

  const opRowsHtml = ops.map((op) => {
    const orig = op.original_parameters || {};
    const lim = op.machine_limited_parameters || null;
    const spOp = op.spindle_validation || {};
    const fdOp = op.feed_validation || {};
    const tlOp = op.tooling_validation || {};
    const pwOp = op.power_validation || {};
    const tqOp = op.torque_validation || {};

    let candHtml = `<span class="muted small">No cap applied</span>`;
    if (lim && lim.adjusted) {
      candHtml = `
        <div class="mono small">Vc=${lim.cutting_speed_m_per_min ?? "—"} m/min, n=${fmtNum(lim.spindle_speed_rpm, 0)} RPM</div>
        <div class="mono small">Vf=${fmtNum(lim.feed_rate_mm_per_min, 1)} mm/min${lim.theoretical_cutting_time_sec != null ? `, t=${fmtNum(lim.theoretical_cutting_time_sec, 1)}s` : ""}</div>
        <span class="pill pill-warn">Adjusted (${escapeHtml((lim.constraints_applied || []).join(", "))})</span>
      `;
    } else if (lim && lim.reason) {
      candHtml = `<span class="pill pill-err">${escapeHtml(String(lim.reason).replaceAll("_", " "))}</span>`;
    }

    return `
      <tr>
        <td>
          <strong>${escapeHtml(String(op.operation_type || "").replaceAll("_", " "))}</strong>
          <div class="muted small mono">${escapeHtml(op.operation_id || "")}${op.axis_label ? ` • ${escapeHtml(op.axis_label)}` : ""}</div>
        </td>
        <td>
          <div>${formatMachineStatusPill(tlOp.status)}</div>
          <div class="muted small">${escapeHtml(tlOp.explanation || "")}</div>
        </td>
        <td>
          <div class="mono small">${orig.spindle_speed_rpm != null ? `${fmtNum(orig.spindle_speed_rpm, 0)} RPM` : "—"}</div>
          <div>${formatMachineStatusPill(spOp.status)}</div>
        </td>
        <td>
          <div class="mono small">${orig.feed_rate_mm_per_min != null ? `${fmtNum(orig.feed_rate_mm_per_min, 1)} mm/min` : "—"}</div>
          <div>${formatMachineStatusPill(fdOp.status)}</div>
        </td>
        <td>
          <div class="small">P: ${escapeHtml(String(pwOp.status || "unavailable").replaceAll("_", " "))}</div>
          <div class="small">T: ${escapeHtml(String(tqOp.status || "unavailable").replaceAll("_", " "))}</div>
        </td>
        <td>${candHtml}</td>
        <td>${formatMachineStatusPill(op.overall_status)}</td>
      </tr>
    `;
  }).join("");

  const innerHtml = `
    <div class="spec-grid">${domainBoxes}</div>
    ${env.explanation ? `<p class="small" style="margin-top:10px;"><strong>Envelope Check:</strong> ${escapeHtml(env.explanation)}</p>` : ""}
    ${tc.note ? `<p class="muted small" style="margin-top:4px;">${escapeHtml(tc.note)}</p>` : ""}
    ${ops.length ? `
      <div class="table-wrap" style="margin-top:12px;">
        <table class="data-table">
          <thead>
            <tr>
              <th>Operation</th>
              <th>Tool Compatibility</th>
              <th>Spindle RPM</th>
              <th>Feed Rate</th>
              <th>Power / Torque</th>
              <th>Machine-Limited Candidate</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>${opRowsHtml}</tbody>
        </table>
      </div>
    ` : ""}
    ${Array.isArray(ma.warnings) && ma.warnings.length ? `<ul class="notes-list" style="margin-top:10px;">${ma.warnings.map((w) => `<li class="note-warn">${escapeHtml(w)}</li>`).join("")}</ul>` : ""}
    ${Array.isArray(ma.assumptions) && ma.assumptions.length ? `<ul class="notes-list" style="margin-top:6px;">${ma.assumptions.map((a) => `<li class="muted small">${escapeHtml(a)}</li>`).join("")}</ul>` : ""}
  `;

  if (isNested) {
    return `
      <div class="sub-heading" style="margin-top:14px;">Machine Capability Validation ${pillHtml}</div>
      ${innerHtml}
    `;
  }

  return `
    <details class="accordion" open>
      <summary class="accordion-trigger">
        <span>Machine Capability &amp; Constraint Validation (${escapeHtml(ma.machine_name || ma.machine_id)})</span>
        <span class="accordion-meta">
          ${pillHtml}
          <span class="chevron" aria-hidden="true"></span>
        </span>
      </summary>
      <div class="accordion-body">${innerHtml}</div>
    </details>
  `;
}

function buildMaterialOptionsHtml(selectedKey = "aluminum_6061") {
  const mats = (cncCapsCache && cncCapsCache.materials) || {};
  return Object.entries(mats)
    .map(
      ([k, v]) =>
        `<option value="${escapeHtml(k)}" ${k === selectedKey ? "selected" : ""}>${escapeHtml(v.label)}</option>`
    )
    .join("");
}

function buildStockTypeOptionsHtml(selectedStock = "automatic") {
  return Object.entries(stockTypesMeta)
    .map(
      ([k, v]) =>
        `<option value="${escapeHtml(k)}" ${k === selectedStock ? "selected" : ""}>${escapeHtml(v.label)}</option>`
    )
    .join("");
}

function renderPartStockDimsInputsHtml(stockTypeVal, existingDims = {}) {
  const spec = stockTypesMeta[stockTypeVal];
  const req = (spec && Array.isArray(spec.required_dimensions_mm) && spec.required_dimensions_mm) || [];
  if (!req.length) return "";
  return req
    .map((field) => {
      const val = existingDims && existingDims[field] != null ? existingDims[field] : "";
      return `
        <label class="field">
          <span>${escapeHtml(STOCK_DIM_LABELS[field] || field)}</span>
          <input type="number" min="0.01" step="any" data-asm-dim="${escapeHtml(field)}" value="${escapeHtml(val)}" placeholder="mm" />
        </label>
      `;
    })
    .join("");
}

function readCncParameterOverridesFromForm() {
  const ovr = {};
  const tmatEl = document.getElementById("cncParamToolMaterial");
  if (tmatEl && tmatEl.value) ovr.tool_material = tmatEl.value;

  const numFields = [
    ["cncParamDiameter", "tool_diameter_mm", "Tool Diameter (mm)", false],
    ["cncParamTeeth", "teeth_count", "Cutting Edges / Teeth", true],
    ["cncParamVc", "cutting_speed_m_per_min", "Cutting Speed Vc (m/min)", false],
    ["cncParamFz", "feed_per_tooth_mm", "Feed per Tooth fz (mm)", false],
    ["cncParamFrev", "feed_per_rev_mm", "Feed per Rev f (mm)", false],
    ["cncParamAp", "depth_of_cut_mm", "Axial Depth of Cut ap (mm)", false],
    ["cncParamAe", "width_of_cut_mm", "Radial Width of Cut ae (mm)", false],
  ];
  for (const [elId, key, label, isInt] of numFields) {
    const el = document.getElementById(elId);
    if (!el) continue;
    const raw = String(el.value ?? "").trim();
    if (!raw) continue;
    const val = Number(raw);
    if (!Number.isFinite(val) || val <= 0 || (isInt && !Number.isInteger(val))) {
      throw new Error(`${label} must be a positive ${isInt ? "whole integer (>= 1)" : "number (> 0)"}.`);
    }
    ovr[key] = isInt ? Number.parseInt(raw, 10) : val;
  }
  return Object.keys(ovr).length ? ovr : null;
}

function formatParamSourceLabel(src) {
  const map = {
    user_supplied: "User Supplied",
    configured_verified_cutting_data: "Verified Config",
    manufacturer_sourced: "Manufacturer Sourced",
    configured_engineering_reference: "Engineering Ref.",
    calculated: "Calculated",
    unavailable_requires_configuration: "Unavailable",
    unavailable: "Unavailable",
    missing: "Missing",
  };
  return map[src] || String(src || "Unknown").replaceAll("_", " ");
}

function renderMachiningParametersSection(mp, isNested = false) {
  if (!mp || !Array.isArray(mp.operations)) return "";
  const mat = mp.workpiece_material || {};
  const summary = mp.summary || {};
  const ops = mp.operations;

  const statusBadgeForOp = (st) => {
    if (st === "recommended") return `<span class="pill pill-ok">Recommended</span>`;
    if (st === "attention_outside_reference_or_limits") return `<span class="pill pill-warn">Out of Ref Range</span>`;
    if (st === "missing_cutting_data") return `<span class="pill pill-err">Missing Data</span>`;
    return `<span class="pill pill-warn">${escapeHtml(String(st || "Unsupported").replaceAll("_", " "))}</span>`;
  };

  const rowsHtml = ops.map((op) => {
    const tool = op.tool || {};
    const vc = op.cutting_speed;
    const n = op.spindle_speed;
    const fz = op.feed_per_tooth;
    const frev = op.feed_per_revolution;
    const vf = op.feed_rate;
    const ap = op.depth_of_cut;
    const ae = op.width_of_cut;
    const mrr = op.material_removal_rate;
    const ctime = op.estimated_cutting_time;

    const toolText = tool.tool_type
      ? `${escapeHtml(tool.tool_label || tool.tool_type)} (${escapeHtml(tool.tool_material || "?")}${tool.cutting_diameter_mm != null ? `, Ø${tool.cutting_diameter_mm}mm` : ""}${tool.teeth_count ? `, z=${tool.teeth_count}` : ""})`
      : "—";

    let feedChipText = "—";
    if (fz && fz.value != null) {
      feedChipText = `${fz.value} mm/t`;
    } else if (frev && frev.value != null) {
      feedChipText = `${frev.value} mm/rev`;
    }

    let docWocText = "—";
    if (ap && ap.value != null && ae && ae.value != null) {
      docWocText = `${ap.value} × ${ae.value} mm`;
    } else if (ap && ap.value != null) {
      docWocText = `${ap.value} mm`;
    }

    const opWarnings = [
      ...(op.warnings || []),
      ...(op.missing_inputs && op.missing_inputs.length ? [`Missing inputs: ${op.missing_inputs.join(", ")}`] : []),
    ];

    return `
      <tr>
        <td>
          <strong>${escapeHtml(String(op.operation_type || "").replaceAll("_", " "))}</strong>
          ${op.feature_id ? `<div class="muted small mono">${escapeHtml(op.feature_id)}</div>` : ""}
        </td>
        <td class="small">${toolText}</td>
        <td class="mono">${vc && vc.value != null ? `${vc.value}` : "—"}</td>
        <td class="mono">${n && n.value != null ? `${fmtNum(n.value, 0)}` : "—"}</td>
        <td class="mono">${escapeHtml(feedChipText)}</td>
        <td class="mono">${vf && vf.value != null ? `${fmtNum(vf.value, 1)}` : "—"}</td>
        <td class="mono">${escapeHtml(docWocText)}</td>
        <td class="mono">${mrr && mrr.value != null ? `${fmtNum(mrr.value, 0)}` : "—"}</td>
        <td class="mono">${ctime && ctime.value != null ? fmtSec(ctime.value) : "—"}</td>
        <td>
          ${statusBadgeForOp(op.validation_status)}
          <div class="muted small">${escapeHtml(formatParamSourceLabel(op.data_source))}</div>
          ${opWarnings.length ? `<div class="muted small">${escapeHtml(opWarnings[0])}</div>` : ""}
        </td>
      </tr>
    `;
  }).join("") || `<tr><td colspan="10" class="muted">No machining operations available for parameter recommendations.</td></tr>`;

  const innerContent = `
    <div class="spec-grid" style="margin-bottom:12px;">
      ${renderMetricBoxes([
        ["Workpiece Family / Grade", `${escapeHtml(String(mat.material_family || "N/A").replaceAll("_", " "))} (${escapeHtml(mat.material_grade || "N/A")})`, false],
        ["Reference Hardness", escapeHtml(mat.hardness || "N/A"), false],
        ["Operations / Recommended", `${summary.total_operations ?? ops.length} total (${summary.recommended_count ?? 0} rec., ${summary.missing_data_count ?? 0} missing)`],
        ["Theoretical Cutting Time vs Cycle", `${fmtSec(summary.total_theoretical_cutting_time_sec)} cutting / ${fmtSec(summary.existing_cycle_time_per_part_sec)} cycle`],
      ])}
    </div>
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th>Operation</th>
            <th>Cutting Tool</th>
            <th>Vc (m/min)</th>
            <th>n (RPM)</th>
            <th>fz / f_rev</th>
            <th>Vf (mm/min)</th>
            <th>DOC / WOC</th>
            <th>MRR (mm³/min)</th>
            <th>Theor. Time</th>
            <th>Source &amp; Status</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
    ${summary.timing_comparison_note ? `<p class="muted small" style="margin-top:10px;">${escapeHtml(summary.timing_comparison_note)}</p>` : ""}
  `;

  if (isNested) {
    return `
      <div class="sub-heading" style="margin-top:14px;">Machining Parameters &amp; Cutting Data (${ops.length} ops)</div>
      ${innerContent}
    `;
  }

  return `
    <details class="accordion">
      <summary class="accordion-trigger">
        <span>Machining Parameters &amp; Cutting Data</span>
        <span class="accordion-meta">
          <span class="tag">${ops.length} op(s)</span>
          ${summary.missing_data_count > 0 ? `<span class="pill pill-err">${summary.missing_data_count} missing data</span>` : `<span class="muted small mono">${fmtSec(summary.total_theoretical_cutting_time_sec)} theor. cutting</span>`}
          <span class="chevron" aria-hidden="true"></span>
        </span>
      </summary>
      <div class="accordion-body">${innerContent}</div>
    </details>
  `;
}

async function submitCncAssemblyPlan(assemblyPlan, submitBtnEl, feedbackEl) {
  hideFeedback(feedbackEl);
  if (!selectedFile) {
    showFeedback(feedbackEl, "Original STEP file is not loaded in memory; please upload the STEP model again to run assembly estimation.");
    return;
  }

  const qty = parsePositiveIntQuantity(document.getElementById("cncQuantity").value) || 1;
  const params = new URLSearchParams({
    material: document.getElementById("cncMaterial").value,
    quantity: String(qty),
    mode: document.getElementById("cncMode").value,
  });
  const prof = document.getElementById("cncProfile").value;
  if (prof) params.set("shop_profile", prof);
  const mach = document.getElementById("cncMachine") ? document.getElementById("cncMachine").value : "";
  if (mach) params.set("machine_id", mach);
  const pid = document.getElementById("cncProject").value;
  if (pid) params.set("project_id", pid);

  const formData = new FormData();
  formData.append("file", selectedFile);
  formData.append("assembly_plan", JSON.stringify(assemblyPlan));
  try {
    const paramOvr = readCncParameterOverridesFromForm();
    if (paramOvr) {
      formData.append("parameter_overrides", JSON.stringify(paramOvr));
    }
  } catch (err) {
    showFeedback(feedbackEl, err.message);
    return;
  }

  const jobCard = document.getElementById("cncJobCard");
  submitBtnEl.disabled = true;
  const prevLabel = submitBtnEl.textContent;
  submitBtnEl.textContent = "Estimating Assembly Parts...";
  renderInFlightCard(
    jobCard,
    `Analyzing Assembly Components — ${selectedFile.name}`,
    "Running individual component geometry, raw stock compatibility, feature recognition, and CNC costing..."
  );

  try {
    const job = await apiJson(`/api/v1/cnc/analyses?${params.toString()}`, {
      method: "POST",
      body: formData,
      timeoutMs: 120000,
    });
    if (pollTimer) clearInterval(pollTimer);
    showCncJob(job);
    if (job.status === "queued" || job.status === "processing") {
      pollTimer = startJobPolling(job.job_id, showCncJob, showCncJob, (pollErr) => {
        jobCard.classList.add("hidden");
        showFeedback(feedbackEl, `Unable to check job status: ${pollErr.message}`);
      });
    }
  } catch (err) {
    if (err.payload && err.payload.job) {
      showCncJob(err.payload.job);
    } else {
      jobCard.classList.add("hidden");
    }
    showFeedback(feedbackEl, err.message);
  } finally {
    submitBtnEl.disabled = false;
    submitBtnEl.textContent = prevLabel;
  }
}

function renderConfirmedAssemblyView(view, res) {
  const asm = res.assembly_analysis || (res.quotation && res.quotation.assembly_analysis) || {};
  const q = res.quotation || {};
  const totals = asm.totals || null;
  const cur = (totals && totals.currency) || q.currency || "INR";
  const parts = Array.isArray(asm.parts) ? asm.parts : [];
  const valStatus = asm.assembly_validation_status || "unknown";
  const warnings = res.warnings || asm.warnings || [];
  const limitations = res.limitations || [];
  const shopLabel = (res.metadata && res.metadata.shop_profile && res.metadata.shop_profile.label) || "Standard Shop";
  const sizeKb = res.file && res.file.file_size_bytes ? `${(res.file.file_size_bytes / 1024).toFixed(1)} KB` : "";

  let statusPill = `<span class="pill pill-ok">Complete Assembly Estimate</span>`;
  if (valStatus === "partial") {
    statusPill = `<span class="pill pill-warn">Partial Estimate (${asm.successful_parts_count}/${asm.total_confirmed_parts} parts)</span>`;
  } else if (valStatus === "pending_user_classification") {
    statusPill = `<span class="pill pill-warn">Manual Classification Required</span>`;
  } else if (valStatus === "failed_no_valid_parts") {
    statusPill = `<span class="pill pill-err">Assembly Estimation Failed (0/${asm.total_confirmed_parts})</span>`;
  }

  const partialBanner = asm.is_partial_estimate
    ? `
      <div class="quote-warning-banner">
        <strong>${valStatus === "pending_user_classification" ? "Manual Classification Required" : "Partial Assembly Quotation"}</strong>
        <p class="small" style="margin:6px 0 0;">
          ${
            valStatus === "pending_user_classification"
              ? "Per-part CNC estimates and assembly totals were withheld because component grouping was marked uncertain."
              : `Totals aggregate only ${asm.successful_parts_count} completed component(s); ${asm.failed_parts_count + asm.review_required_parts_count} component(s) failed or require manual review.`
          }
        </p>
      </div>
    `
    : "";

  const warningBanner = warnings.length
    ? `
      <div class="quote-warning-banner">
        <strong>Assembly Notices (${warnings.length})</strong>
        <ul>${warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("")}</ul>
      </div>
    `
    : "";

  const partCardsHtml = parts
    .map((p, idx) => {
      const ok = p.estimation_status === "completed";
      const pillCls = ok ? "pill-ok" : (p.estimation_status === "manual_review_required" ? "pill-warn" : "pill-err");
      const nameLabel = p.part_name || p.source_component_name || "Unnamed Body";
      const idNote = p.source_component_name ? "CAD name" : (p.identifier_source === "user_grouped_component" ? "User group" : "Generated ID");
      const priceLabel = ok && p.batch_summary ? fmtCurrency(p.batch_summary.total_selling_price, cur) : "Not estimated";
      const sa = p.stock_analysis || {};
      const cb = p.cost_breakdown || {};
      const tb = p.machining_time || {};
      const rf = p.recognized_features || {};

      const bodyHtml = ok
        ? `
          <div class="spec-grid">
            ${renderMetricBoxes([
              ["Part Dimensions", p.dimensions_mm ? `${p.dimensions_mm.x} × ${p.dimensions_mm.y} × ${p.dimensions_mm.z} mm` : "N/A"],
              ["Finished Part Volume", `${fmtNum(p.finished_part_volume_cm3, 3)} cm³`],
              ["Material & Qty", `${escapeHtml((p.material && p.material.label) || (p.material && p.material.key) || "N/A")} × ${p.quantity}`, false],
              ["Stock Form & Size", `${escapeHtml(String(sa.stock_type || "N/A").replaceAll("_", " "))} (${escapeHtml(formatStockDims(sa))})`, false],
              ["Raw Stock Volume", `${fmtNum(sa.stock_volume_cm3, 3)} cm³`],
              ["Raw Stock Weight", `${fmtNum(sa.stock_weight_kg, 4)} kg`],
              ["Material Utilization", sa.material_utilization_percent != null ? `${fmtNum(sa.material_utilization_percent, 2)}%` : "N/A"],
              ["Theoretical Waste", sa.theoretical_waste_percent != null ? `${fmtNum(sa.theoretical_waste_percent, 2)}% (${fmtNum(sa.theoretical_waste_volume_cm3, 3)} cm³)` : "N/A"],
              ["Material Cost (Unit)", fmtCurrency(cb.material_cost, cur)],
              ["Recognized Features", `${rf.cylindrical_feature_count ?? 0} cylindrical`],
              ["Inferred Operations", escapeHtml((p.inferred_operations || []).join(", ").replaceAll("_", " ") || "bulk facing/roughing"), false],
              ["Cycle + Setup Time", `${fmtSec(tb.cycle_time_per_part_sec)} / pc + ${fmtSec(tb.setup_time_sec)} setup`],
            ])}
          </div>
          ${renderMachiningParametersSection(p.machining_parameters, true)}
          ${renderMachineAnalysisSection(p.machine_analysis, true)}
          <div class="ledger" style="margin-top:12px;">
            ${renderLedgerRows([
              ["Raw Material Cost (Unit)", fmtCurrency(cb.material_cost, cur)],
              ["Machine + Setup Cost (Unit)", fmtCurrency((cb.machine_cost || 0) + (cb.setup_cost_per_part || 0), cur)],
              ["Tooling + Electricity + Labor", fmtCurrency((cb.tooling_cost_per_part || 0) + (cb.electricity_cost || 0) + (cb.labor_cost || 0), cur)],
              ["Overhead", fmtCurrency(cb.overhead_cost, cur)],
              ["Unit Production Cost", fmtCurrency(cb.production_cost, cur), "subtotal"],
              ["Unit Selling Price", fmtCurrency(cb.selling_price, cur), "subtotal"],
              [`Batch Selling Price (${p.quantity} pcs)`, fmtCurrency(p.batch_summary && p.batch_summary.total_selling_price, cur), "total"],
            ])}
          </div>
          ${Array.isArray(p.warnings) && p.warnings.length ? `<ul class="notes-list" style="margin-top:10px;">${p.warnings.map((w) => `<li class="note-warn">${escapeHtml(w)}</li>`).join("")}</ul>` : ""}
        `
        : `
          <div class="quote-warning-banner" style="margin-top:0;">
            <strong>Component Not Included in Totals (${escapeHtml(p.estimation_status)})</strong>
            <p class="small" style="margin:6px 0 0;">${escapeHtml(p.error || "Component could not be estimated.")}</p>
          </div>
          ${renderMetricBoxes([
            ["Solids Assigned", `#${(p.solid_indices || []).join(", #")}`],
            ["Part Dimensions", p.dimensions_mm ? `${p.dimensions_mm.x} × ${p.dimensions_mm.y} × ${p.dimensions_mm.z} mm` : "N/A"],
            ["Finished Volume", p.finished_part_volume_cm3 != null ? `${fmtNum(p.finished_part_volume_cm3, 3)} cm³` : "N/A"],
          ])}
        `;

      return `
        <details class="accordion" ${idx === 0 ? "open" : ""}>
          <summary class="accordion-trigger">
            <span>
              <span class="mono">${escapeHtml(p.part_id)}</span> &bull; ${escapeHtml(nameLabel)}
              <span class="tag">${escapeHtml(idNote)} &bull; Solids #${escapeHtml((p.solid_indices || []).join(","))}</span>
            </span>
            <span class="accordion-meta">
              <span class="pill ${pillCls}">${escapeHtml(p.estimation_status.replaceAll("_", " "))}</span>
              <span class="mono small">${escapeHtml(priceLabel)}</span>
              <span class="chevron" aria-hidden="true"></span>
            </span>
          </summary>
          <div class="accordion-body">${bodyHtml}</div>
        </details>
      `;
    })
    .join("");

  const mSum = asm.machine_validation_summary || null;
  const asmMachineBanner = mSum && mSum.overall_machine_validation_status && mSum.overall_machine_validation_status !== "not_evaluated"
    ? `
      <div class="panel" style="margin-bottom:14px; padding:12px 14px;">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
          <strong>Assembly Machine Capability Summary</strong>
          ${formatMachineStatusPill(mSum.overall_machine_validation_status)}
        </div>
        <p class="small muted" style="margin:6px 0 0;">
          Passed: ${mSum.status_counts.passed ?? 0} &bull;
          Constraint Exceeded: ${mSum.status_counts.constraint_exceeded ?? 0} &bull;
          Incomplete Data: ${mSum.status_counts.incomplete_data ?? 0} &bull;
          Manual Review: ${mSum.status_counts.manual_review_required ?? 0} &bull;
          Not Evaluated: ${mSum.status_counts.not_evaluated ?? 0}
          ${mSum.full_machine_feasibility_claim_allowed ? "" : " — Full assembly machine feasibility cannot be claimed until all components pass complete checks."}
        </p>
      </div>
    `
    : "";

  view.innerHTML = `
    <div id="cncStaleHint" class="stale-quote-hint hidden">
      Options changed — re-submit or confirm grouping to recalculate.
    </div>

    <div class="quote-hero">
      <div class="quote-head">
        <div>
          <h2 class="quote-model-title">${escapeHtml((res.file && res.file.filename) || "Assembly Model")}</h2>
          <div class="quote-submeta">
            CNC Multi-Solid Assembly &bull; ${escapeHtml(asm.assembly_identifier || "")}
            ${asm.source_product_name ? ` &bull; Product: ${escapeHtml(asm.source_product_name)}` : ""}
            ${sizeKb ? ` &bull; ${sizeKb}` : ""}
          </div>
        </div>
        <div class="toolbar">
          ${statusPill}
          <span class="tag">${escapeHtml(shopLabel)}</span>
        </div>
      </div>

      <div class="quote-price-band">
        <div>
          <div class="price-primary-label">${asm.is_partial_estimate ? "Partial Assembly Total Price" : "Estimated Assembly Total Price"}</div>
          <div class="price-primary-value mono">${totals ? fmtCurrency(totals.total_selling_price, cur) : "Not Estimated"}</div>
          ${totals && totals.total_production_cost != null ? `<div class="muted small mono" style="margin-top:4px;">Total Production Cost: ${fmtCurrency(totals.total_production_cost, cur)}</div>` : ""}
        </div>
        <div class="price-secondary-group">
          <div>
            <div class="price-stat-label">Successful / Confirmed</div>
            <div class="price-stat-value mono">${asm.successful_parts_count ?? 0} / ${asm.total_confirmed_parts ?? 0}</div>
          </div>
          <div>
            <div class="price-stat-label">Total Machining Time</div>
            <div class="price-stat-value mono">${totals ? fmtSec(totals.total_estimated_machining_time_sec) : "N/A"}</div>
          </div>
        </div>
      </div>

      <div class="quote-kpi-row">
        <div>
          <div class="quote-kpi-label">Detected Solids</div>
          <div class="quote-kpi-value mono">${asm.total_detected_solids ?? 0}</div>
        </div>
        <div>
          <div class="quote-kpi-label">Confirmed Parts</div>
          <div class="quote-kpi-value mono">${asm.total_confirmed_parts ?? 0}</div>
        </div>
        <div>
          <div class="quote-kpi-label">Failed / Review Req.</div>
          <div class="quote-kpi-value mono">${(asm.failed_parts_count ?? 0) + (asm.review_required_parts_count ?? 0)}</div>
        </div>
        <div>
          <div class="quote-kpi-label">Total Raw Stock Weight</div>
          <div class="quote-kpi-value mono">${totals ? `${fmtNum(totals.total_raw_stock_weight_kg, 4)} kg` : "N/A"}</div>
        </div>
      </div>

      ${partialBanner}
      ${warningBanner}
      ${asmMachineBanner}
      ${renderTransparencySection(res.transparency, FALLBACK_CNC_BASIS)}
    </div>

    ${
      totals
        ? `
          <details class="accordion" open>
            <summary class="accordion-trigger">
              <span>Assembly Cost Summary ${asm.is_partial_estimate ? "(Partial — Valid Parts Only)" : ""}</span>
              <span class="accordion-meta">
                <span class="muted small mono">${fmtCurrency(totals.total_selling_price, cur)}</span>
                <span class="chevron" aria-hidden="true"></span>
              </span>
            </summary>
            <div class="accordion-body">
              <div class="ledger">
                ${renderLedgerRows([
                  ["Total Raw Material Cost", fmtCurrency(totals.total_raw_material_cost, cur)],
                  ["Total Machining Cost", fmtCurrency(totals.total_machining_cost, cur)],
                  ["Total Setup Cost", fmtCurrency(totals.total_setup_cost, cur)],
                  ["Total Tooling Cost", fmtCurrency(totals.total_tooling_cost, cur)],
                  ["Total Electricity Cost", fmtCurrency(totals.total_electricity_cost, cur)],
                  ["Total Labour Cost", fmtCurrency(totals.total_labour_cost, cur)],
                  ...(Number(totals.total_additional_process_cost) > 0
                    ? [["Total Additional Process Cost", fmtCurrency(totals.total_additional_process_cost, cur)]]
                    : []),
                  ["Total Overhead", fmtCurrency(totals.total_overhead_cost, cur)],
                  ["Total Production Cost", fmtCurrency(totals.total_production_cost, cur), "subtotal"],
                  [`Total Selling Price (${asm.is_partial_estimate ? "Partial" : "Complete"})`, fmtCurrency(totals.total_selling_price, cur), "total"],
                ])}
              </div>
            </div>
          </details>
        `
        : ""
    }

    <div class="sub-heading" style="margin:18px 0 10px;">Per-Part Manufacturing Estimates (${parts.length})</div>
    ${partCardsHtml || `<div class="panel"><p class="muted">No confirmed component quotes generated. Re-upload and confirm grouping to calculate per-part quotes.</p></div>`}

    ${renderNotesAccordion(warnings, limitations, [], false)}
  `;
  bindAssemblyGroupingPanel(res);
}

function bindAssemblyGroupingPanel(res) {
  const panel = document.getElementById("cncAssemblyWorkflowPanel");
  if (!panel) return;
  const geom = res.geometry || {};
  const asm = res.assembly_analysis || geom.assembly_analysis || {};
  const detected = Array.isArray(asm.detected_solids) && asm.detected_solids.length
    ? asm.detected_solids
    : (asm.solids || []);

  const modeSelect = document.getElementById("asmClassModeSelect");
  const editorEl = document.getElementById("asmPartsConfigContainer");
  const addGroupBtn = document.getElementById("asmAddGroupBtn");
  const submitBtn = document.getElementById("asmConfirmSubmitBtn");
  const feedbackEl = document.getElementById("asmPlanFeedback");

  const defaultMat = document.getElementById("cncMaterial").value || "aluminum_6061";
  const defaultQty = parsePositiveIntQuantity(document.getElementById("cncQuantity").value) || 1;

  let customGroups = [
    {
      part_id: "part_001",
      part_name: "",
      solid_indices_text: detected.map((s) => s.solid_index).join(", "),
      material: defaultMat,
      quantity: defaultQty,
      stock_type: "automatic",
      stock_dimensions: {},
    },
  ];

  function renderPartEditorRow(item, isCustomGroup = false, groupIdx = 0) {
    const pid = item.part_id || `part_${String(item.solid_index).padStart(3, "0")}`;
    const matOpts = buildMaterialOptionsHtml(item.material || defaultMat);
    const stOpts = buildStockTypeOptionsHtml(item.stock_type || "automatic");
    const defaultMach = document.getElementById("cncMachine") ? document.getElementById("cncMachine").value : "";
    const machOpts = buildMachineOptionsHtml(item.machine_id ?? defaultMach, "Inherit Top-Level / None");
    const dimsHtml = renderPartStockDimsInputsHtml(
      item.stock_type || "automatic",
      item.stock_dimensions || {}
    );
    const namePlaceholder = item.source_component_name
      ? item.source_component_name
      : "Optional part label";
    const idMeta = item.source_component_name
      ? `CAD: ${escapeHtml(item.source_component_name)}`
      : "Generated ID (confirm grouping)";

    return `
      <div class="panel asm-part-card" data-part-id="${escapeHtml(pid)}" data-solid-index="${item.solid_index ?? ""}" data-group-idx="${groupIdx}" style="margin-bottom:10px; padding:14px;">
        <div class="panel-header" style="margin-bottom:10px;">
          <div>
            <strong class="mono">${escapeHtml(pid)}</strong>
            ${
              !isCustomGroup
                ? `<span class="tag">Solid #${item.solid_index}</span>
                   <span class="muted small">${item.dimensions_mm ? `${item.dimensions_mm.x}×${item.dimensions_mm.y}×${item.dimensions_mm.z} mm` : ""} &bull; ${fmtNum((item.volume_cm3 ?? (item.volume_mm3 / 1000)), 2)} cm³ &bull; ${idMeta}</span>`
                : ""
            }
          </div>
          ${
            isCustomGroup && customGroups.length > 1
              ? `<button type="button" class="btn btn-ghost btn-sm asm-remove-group-btn" data-group-idx="${groupIdx}">Remove</button>`
              : ""
          }
        </div>
        <div class="form-row">
          <label class="field">
            <span>Component Name</span>
            <input type="text" data-asm-field="part_name" value="${escapeHtml(item.part_name || item.source_component_name || "")}" placeholder="${escapeHtml(namePlaceholder)}" />
          </label>
          ${
            isCustomGroup
              ? `<label class="field">
                   <span>Solid Indices (comma-separated)</span>
                   <input type="text" data-asm-field="solid_indices_text" value="${escapeHtml(item.solid_indices_text)}" placeholder="e.g. 1, 2" />
                 </label>`
              : `<label class="field">
                   <span>Quantity</span>
                   <input type="number" min="1" step="1" data-asm-field="quantity" value="${item.quantity ?? defaultQty}" />
                 </label>`
          }
        </div>
        <div class="form-row">
          <label class="field">
            <span>Material</span>
            <select data-asm-field="material">${matOpts}</select>
          </label>
          ${
            isCustomGroup
              ? `<label class="field">
                   <span>Quantity</span>
                   <input type="number" min="1" step="1" data-asm-field="quantity" value="${item.quantity ?? defaultQty}" />
                 </label>`
              : ""
          }
          <label class="field">
            <span>Raw Stock Form</span>
            <select data-asm-field="stock_type">${stOpts}</select>
          </label>
          <label class="field">
            <span>CNC Machine</span>
            <select data-asm-field="machine_id">${machOpts}</select>
          </label>
        </div>
        <div class="form-row asm-dims-row ${dimsHtml ? "" : "hidden"}">${dimsHtml}</div>
      </div>
    `;
  }

  function renderEditor() {
    const mode = modeSelect.value;
    addGroupBtn.classList.toggle("hidden", mode !== "custom_groups");
    if (mode === "uncertain_manual_review") {
      editorEl.innerHTML = `
        <p class="small muted" style="margin:6px 0 0;">
          Marking this multi-solid STEP file as uncertain preserves solid diagnostics and records that manual classification is required without generating per-part quotes.
        </p>
      `;
      return;
    }

    if (mode === "one_solid_per_part") {
      editorEl.innerHTML = detected
        .map((s, idx) => renderPartEditorRow({ ...s, quantity: defaultQty, material: defaultMat, stock_type: "automatic" }, false, idx))
        .join("");
    } else {
      editorEl.innerHTML = customGroups
        .map((g, idx) => renderPartEditorRow(g, true, idx))
        .join("");
    }

    editorEl.querySelectorAll('select[data-asm-field="stock_type"]').forEach((sel) => {
      sel.addEventListener("change", () => {
        const card = sel.closest(".asm-part-card");
        const dimsRow = card.querySelector(".asm-dims-row");
        const html = renderPartStockDimsInputsHtml(sel.value, {});
        dimsRow.innerHTML = html;
        dimsRow.classList.toggle("hidden", !html);
      });
    });

    editorEl.querySelectorAll(".asm-remove-group-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.groupIdx);
        customGroups.splice(idx, 1);
        renderEditor();
      });
    });
  }

  modeSelect.addEventListener("change", renderEditor);
  addGroupBtn.addEventListener("click", () => {
    const nextNum = customGroups.length + 1;
    customGroups.push({
      part_id: `part_${String(nextNum).padStart(3, "0")}`,
      part_name: "",
      solid_indices_text: "",
      material: defaultMat,
      quantity: defaultQty,
      stock_type: "automatic",
      stock_dimensions: {},
    });
    renderEditor();
  });

  renderEditor();

  submitBtn.addEventListener("click", async () => {
    hideFeedback(feedbackEl);
    const mode = modeSelect.value;
    if (mode === "uncertain_manual_review") {
      await submitCncAssemblyPlan(
        { classification_mode: "uncertain_manual_review", confirmed_by_user: false },
        submitBtn,
        feedbackEl
      );
      return;
    }

    const cards = Array.from(editorEl.querySelectorAll(".asm-part-card"));
    const partsPayload = [];
    for (const card of cards) {
      const pid = card.dataset.partId;
      const partName = String(card.querySelector('[data-asm-field="part_name"]').value || "").trim() || null;
      const matVal = card.querySelector('[data-asm-field="material"]').value;
      const qtyVal = parsePositiveIntQuantity(card.querySelector('[data-asm-field="quantity"]').value);
      if (qtyVal === null) {
        showFeedback(feedbackEl, `${pid}: quantity must be an integer >= 1.`);
        return;
      }

      let solidIndices;
      if (mode === "one_solid_per_part") {
        solidIndices = [Number(card.dataset.solidIndex)];
      } else {
        const rawIdx = String(card.querySelector('[data-asm-field="solid_indices_text"]').value || "").trim();
        if (!rawIdx) {
          showFeedback(feedbackEl, `${pid}: enter at least one solid number.`);
          return;
        }
        solidIndices = rawIdx
          .split(",")
          .map((t) => Number.parseInt(t.trim(), 10));
        if (solidIndices.some((n) => !Number.isInteger(n) || n < 1)) {
          showFeedback(feedbackEl, `${pid}: solid indices must be comma-separated positive integers.`);
          return;
        }
      }

      const stVal = card.querySelector('[data-asm-field="stock_type"]').value;
      const machEl = card.querySelector('[data-asm-field="machine_id"]');
      const machVal = machEl && machEl.value ? machEl.value : null;
      const dimInputs = Array.from(card.querySelectorAll("input[data-asm-dim]"));
      let stockDims = null;
      if (dimInputs.length) {
        stockDims = {};
        for (const dinp of dimInputs) {
          const fname = dinp.dataset.asmDim;
          const rawD = String(dinp.value ?? "").trim();
          const numD = Number(rawD);
          if (!rawD || !Number.isFinite(numD) || numD <= 0) {
            showFeedback(
              feedbackEl,
              `${pid}: ${STOCK_DIM_LABELS[fname] || fname} must be a positive number (> 0 mm).`
            );
            return;
          }
          stockDims[fname] = numD;
        }
      }

      partsPayload.push({
        part_id: pid,
        part_name: partName,
        solid_indices: solidIndices,
        material: matVal,
        quantity: qtyVal,
        stock_type: stVal,
        stock_dimensions: stockDims,
        machine_id: machVal,
      });
    }

    await submitCncAssemblyPlan(
      {
        classification_mode: mode,
        confirmed_by_user: true,
        parts: partsPayload,
      },
      submitBtn,
      feedbackEl
    );
  });
}

export function renderCncResult(res) {
  document.getElementById("cncEmptyState").classList.add("hidden");
  const view = document.getElementById("cncResultView");
  view.classList.remove("hidden");
  hasDisplayedQuote = true;

  if (res.assembly_mode === "confirmed_per_part" || res.assembly_mode === "uncertain_manual_review") {
    renderConfirmedAssemblyView(view, res);
    return;
  }

  const q = res.quotation || {};
  const geom = res.geometry || {};
  const d = geom.dimensions_mm || {};
  const topo = geom.topology || {};
  const interp = res.feature_interpretation || {};
  const partSum = interp.part_summary || {};
  const opSum = interp.operation_summary || {};
  const features = interp.interpreted_features || [];
  const time = res.machining_time || {};
  const tb = time.time_breakdown || {};
  const setup = time.setup_summary || {};
  const stock = time.stock_and_bulk_summary || {};
  const featureTimes = Object.fromEntries(
    (time.feature_estimates || []).map((fe) => [fe.feature_id, fe])
  );
  const cost = res.cost_estimate || {};
  const cb = cost.cost_breakdown || {};
  const batch = cost.batch_summary || {};
  const pm = q.cost_model || cost.pricing_model || {};
  const tc = q.time_components || tb;
  const tm = tc.time_model || time.time_model || {};
  const asm = q.assembly_analysis || geom.assembly_analysis || null;
  const mp = res.machining_parameters || q.machining_parameters || null;
  const ma = res.machine_analysis || q.machine_analysis || null;
  const sa = res.stock_analysis || q.stock_analysis || cost.stock_analysis || null;
  const cur = q.currency || cost.currency || "INR";
  const mat = cost.material || {};
  const qty = q.quantity ?? cost.quantity;
  const unitPrice = q.unit_price ?? cb.selling_price;
  const totalPrice = q.total_price ?? batch.total_selling_price;
  const priceRange = q.unit_price_range || (cost.uncertainty_range || {}).unit_selling_price_range || [];
  const batchRange = q.total_price_range || (cost.uncertainty_range || {}).batch_selling_price_range || [];
  const envCheck = res.envelope_check || {};

  const cycleSec = q.unit_manufacturing_time_sec ?? tb.cycle_time_per_part_sec;
  const setupSec = q.setup_time_sec ?? tb.setup_time_sec;
  const totalBatchTimeSec = q.total_manufacturing_time_sec;

  const warnings = res.warnings || [];
  const limitations = res.limitations || [];
  const shopLabel = (res.metadata && res.metadata.shop_profile && res.metadata.shop_profile.label) || "Standard Shop";
  const sizeKb = res.file && res.file.file_size_bytes
    ? `${(res.file.file_size_bytes / 1024).toFixed(1)} KB`
    : "";

  const holeCount = partSum.cylindrical_feature_count ?? features.length;
  const operationsList = Object.entries(opSum.primary_operation_counts || {})
    .map(([op, count]) => `${op.replaceAll("_", " ")} (${count})`)
    .join(", ") || "bulk facing / roughing";

  const warningBanner = warnings.length
    ? `
      <div class="quote-warning-banner">
        <strong>Part Notices (${warnings.length})</strong>
        <ul>${warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("")}</ul>
      </div>
    `
    : "";

  const validationBanner = renderValidationNotice(res.validation);

  const featureRows = features.map((f) => {
    const fg = f.geometry_for_next_stage || {};
    const mi = f.manufacturing_interpretation || {};
    const ops = f.operations || {};
    const conf = f.confidence || {};
    const ft = featureTimes[f.feature_id];
    const confCls = conf.level === "high" ? "pill-ok" : (conf.level === "medium" ? "pill-warn" : "pill-err");
    const statusBadge = mi.classification_status === "unsupported"
      ? ` <span class="pill pill-err">unsupported</span>`
      : (mi.classification_status === "uncertain" ? ` <span class="pill pill-warn">uncertain</span>` : "");
    const seamNote = mi.coaxial_seam_group_id ? `<div class="muted small">split cylinder seam</div>` : "";
    return `
      <tr>
        <td class="mono">${escapeHtml(f.feature_id)}</td>
        <td>${escapeHtml((mi.feature_type || "").replaceAll("_", " "))}${statusBadge}${seamNote}</td>
        <td class="mono">${fg.diameter_mm ?? "N/A"} mm</td>
        <td class="mono">${fg.axial_length_mm ?? "N/A"} mm</td>
        <td>${escapeHtml(ops.primary_operation || "N/A")}</td>
        <td class="mono">${ft ? fmtSec(ft.total_time_sec) : "N/A"}</td>
        <td><span class="pill ${confCls}">${escapeHtml(conf.level || "n/a")}</span></td>
      </tr>
    `;
  }).join("") || `<tr><td colspan="7" class="muted">No cylindrical hole or boss features detected (prismatic bulk stock removal only).</td></tr>`;

  const costLedgerRows = [
    ["Material Cost (Raw Stock)", fmtCurrency(cb.material_cost, cur)],
    ["Machine Cost", fmtCurrency(cb.machine_cost, cur)],
    ["Amortized Setup Cost / Part", fmtCurrency(cb.setup_cost_per_part, cur)],
    ["Tooling Cost / Part", fmtCurrency(cb.tooling_cost_per_part, cur)],
    ["Electricity Cost", fmtCurrency(cb.electricity_cost, cur)],
    ["Labor Cost", fmtCurrency(cb.labor_cost, cur)],
    ...(Number(cb.additional_process_cost_per_part) > 0
      ? [["Additional Process Cost / Part", fmtCurrency(cb.additional_process_cost_per_part, cur)]]
      : []),
    ["Base Cost", fmtCurrency(cb.base_cost, cur), "subtotal"],
    ["Overhead", fmtCurrency(cb.overhead_cost, cur)],
    ["Production Cost (Unit)", fmtCurrency(cb.production_cost, cur), "subtotal"],
    ["Profit", fmtCurrency(cb.profit, cur)],
    ["Selling Price (Unit)", fmtCurrency(cb.selling_price, cur), "total"],
    [`Total Estimated Price (${qty ?? "—"} pcs)`, fmtCurrency(totalPrice, cur), "total"],
  ];

  const pricingFootnote = pm.markup_basis === "cost_plus_markup"
    ? `<p class="muted small" style="margin-top:10px;">Pricing basis: ${pm.configured_profit_markup_percent ?? "—"}% cost-plus markup on production cost (effective gross margin: ${pm.effective_gross_margin_percent ?? "—"}%).</p>`
    : "";

  const opTimeMap = tc.operation_machining_time_sec || tb.operation_machining_time_sec;
  const opTimeSummaryText = opTimeMap && typeof opTimeMap === "object" && Object.keys(opTimeMap).length
    ? Object.entries(opTimeMap).map(([op, s]) => `${op.replaceAll("_", " ")}: ${fmtSec(s)}`).join(" • ")
    : "";

  const timeLedgerRows = [
    ["Setup Time (One-Time Job)", fmtSec(setupSec)],
    ["Tool Change Time / Part", fmtSec(tc.tool_change_time_sec ?? tb.tool_change_time_sec)],
    ["Facing Time / Part", fmtSec(tc.facing_time_sec ?? tb.facing_time_sec)],
    ["Bulk Roughing / Part", fmtSec(tc.bulk_roughing_time_sec ?? tb.bulk_roughing_time_sec)],
    ["Feature Machining Operations / Part", fmtSec(tc.feature_cutting_time_sec ?? tb.feature_cutting_time_sec)],
    ["Rapid & Positioning / Part", fmtSec(tc.rapid_and_positioning_time_sec ?? tb.rapid_and_positioning_time_sec)],
    ...(Number(tc.additional_process_time_sec ?? tb.additional_process_time_sec) > 0
      ? [["Additional Process Time / Part", fmtSec(tc.additional_process_time_sec ?? tb.additional_process_time_sec)]]
      : []),
    ["Cycle Time (Per Part)", fmtSec(cycleSec), "subtotal"],
    ["Total Production Time (Batch)", fmtSec(totalBatchTimeSec), "total"],
  ];

  const assemblySetupPanel = (asm && asm.is_assembly && (asm.detected_solids || asm.solids || []).length > 1)
    ? `
      <div id="cncAssemblyWorkflowPanel" class="panel" style="margin-bottom: 16px;">
        <div class="panel-header">
          <div>
            <h2>Assembly Component Identification &amp; Grouping</h2>
            <div class="muted small">
              ${escapeHtml(asm.component_classification_status ? asm.component_classification_status.replaceAll("_", " ") : "Multi-solid confirmation required")}
              ${asm.source_product_name ? ` &bull; Root product: ${escapeHtml(asm.source_product_name)}` : ""}
            </div>
          </div>
          <span class="tag">${geom.solid_count} solids detected (${asm.xcaf_identified_count ?? 0} CAD-named)</span>
        </div>
        ${selectedFile ? `
          <div class="form-row" style="align-items:end; margin-bottom:12px;">
            <label class="field">
              <span>Component Grouping Mode</span>
              <select id="asmClassModeSelect">
                <option value="one_solid_per_part">One Solid = One Independent Part</option>
                <option value="custom_groups">Custom Grouping (Combine Solids into Parts)</option>
                <option value="uncertain_manual_review">Mark Uncertain / Manual Review Only</option>
              </select>
            </label>
            <div class="toolbar">
              <button id="asmAddGroupBtn" type="button" class="btn btn-ghost btn-sm hidden">+ Add Part Group</button>
            </div>
          </div>
          <div id="asmPartsConfigContainer"></div>
          <div id="asmPlanFeedback" class="feedback hidden"></div>
          <div style="margin-top:12px;">
            <button id="asmConfirmSubmitBtn" type="button" class="btn btn-primary">Confirm Grouping &amp; Calculate Assembly Quote</button>
          </div>
        ` : `<p class="muted small">Re-upload the STEP model on the left to confirm component grouping and generate per-part CNC quotes.</p>`}
      </div>
    `
    : "";

  const assemblyHtml = asm && asm.is_assembly && Array.isArray(asm.solids) && asm.solids.length > 1
    ? `
      <div class="sub-heading">Multi-Solid Assembly Breakdown (${geom.solid_count} solids)</div>
      ${asm.note ? `<p class="small muted">${escapeHtml(asm.note)}${asm.envelope_inflation_ratio != null ? ` (Combined-to-summed envelope ratio: ${asm.envelope_inflation_ratio}×)` : ""}</p>` : ""}
      <div class="table-wrap" style="margin-bottom: 14px;">
        <table class="data-table">
          <thead>
            <tr>
              <th>Part / Solid #</th>
              <th>Source CAD Name</th>
              <th>Dimensions (mm)</th>
              <th>Volume (mm³)</th>
              <th>Faces</th>
              <th>Topology</th>
            </tr>
          </thead>
          <tbody>
            ${asm.solids.map((s) => `
              <tr>
                <td class="mono">${escapeHtml(s.part_id || "")} (#${s.solid_index})</td>
                <td>${s.source_component_name ? escapeHtml(s.source_component_name) : `<span class="muted">Unclassified / Generated</span>`}</td>
                <td class="mono">${s.dimensions_mm ? `${s.dimensions_mm.x} × ${s.dimensions_mm.y} × ${s.dimensions_mm.z}` : "N/A"}</td>
                <td class="mono">${fmtNum(s.volume_mm3, 2)}</td>
                <td class="mono">${s.face_count ?? "N/A"}</td>
                <td><span class="pill ${s.valid ? "pill-ok" : "pill-warn"}">${s.valid ? "Valid" : "Check"}</span></td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    `
    : "";

  const mSum = asm.machine_validation_summary || null;
  const asmMachineBanner = mSum && mSum.overall_machine_validation_status && mSum.overall_machine_validation_status !== "not_evaluated"
    ? `
      <div class="panel" style="margin-bottom:14px; padding:12px 14px;">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
          <strong>Assembly Machine Capability Summary</strong>
          ${formatMachineStatusPill(mSum.overall_machine_validation_status)}
        </div>
        <p class="small muted" style="margin:6px 0 0;">
          Passed: ${mSum.status_counts.passed ?? 0} &bull;
          Constraint Exceeded: ${mSum.status_counts.constraint_exceeded ?? 0} &bull;
          Incomplete Data: ${mSum.status_counts.incomplete_data ?? 0} &bull;
          Manual Review: ${mSum.status_counts.manual_review_required ?? 0} &bull;
          Not Evaluated: ${mSum.status_counts.not_evaluated ?? 0}
          ${mSum.full_machine_feasibility_claim_allowed ? "" : " — Full assembly machine feasibility cannot be claimed until all components pass complete checks."}
        </p>
      </div>
    `
    : "";

  view.innerHTML = `
    <div id="cncStaleHint" class="stale-quote-hint hidden">
      Options changed — click <strong>Get CNC Machining Quote</strong> to recalculate.
    </div>

    <div class="quote-hero">
      <div class="quote-head">
        <div>
          <h2 class="quote-model-title">${escapeHtml((res.file && res.file.filename) || "Uploaded CAD Model")}</h2>
          <div class="quote-submeta">
            CNC Machining &bull; ${escapeHtml(q.material_label || mat.label || mat.key || "N/A")}
            ${sizeKb ? ` &bull; ${sizeKb}` : ""}
          </div>
        </div>
        <div class="toolbar">
          <span class="pill ${geom.valid ? "pill-ok" : "pill-warn"}">${geom.valid ? "Solid Validated" : "Check Geometry"}</span>
          <span class="tag">${escapeHtml(shopLabel)}</span>
        </div>
      </div>

      <div class="quote-price-band">
        <div>
          <div class="price-primary-label">Estimated Total Price</div>
          <div class="price-primary-value mono">${fmtCurrency(totalPrice, cur)}</div>
          ${batchRange.length === 2 ? `<div class="muted small mono" style="margin-top:4px;">Est. range: ${fmtCurrency(batchRange[0], cur)} &ndash; ${fmtCurrency(batchRange[1], cur)}</div>` : ""}
        </div>
        <div class="price-secondary-group">
          <div>
            <div class="price-stat-label">Unit Price</div>
            <div class="price-stat-value mono">${fmtCurrency(unitPrice, cur)}</div>
            ${priceRange.length === 2 ? `<div class="muted small mono">${fmtCurrency(priceRange[0], cur)} &ndash; ${fmtCurrency(priceRange[1], cur)}</div>` : ""}
          </div>
          <div>
            <div class="price-stat-label">Quantity</div>
            <div class="price-stat-value mono">${qty ?? "N/A"} pcs</div>
          </div>
        </div>
      </div>

      <div class="quote-kpi-row">
        <div>
          <div class="quote-kpi-label">Machining Time (Per Part)</div>
          <div class="quote-kpi-value mono">${fmtSec(cycleSec)}</div>
        </div>
        ${
          setupSec !== null && setupSec !== undefined
            ? `
              <div>
                <div class="quote-kpi-label">Setup Time (One-Time)</div>
                <div class="quote-kpi-value mono">${fmtSec(setupSec)}</div>
              </div>
            `
            : ""
        }
        ${
          totalBatchTimeSec !== null && totalBatchTimeSec !== undefined
            ? `
              <div>
                <div class="quote-kpi-label">Total Production Time</div>
                <div class="quote-kpi-value mono">${fmtSec(totalBatchTimeSec)}</div>
                ${qty > 1 ? `<div class="muted small">Setup + ${qty} × unit cycle</div>` : ""}
              </div>
            `
            : ""
        }
        <div>
          <div class="quote-kpi-label">Inferred Operations</div>
          <div class="quote-kpi-value">${escapeHtml(operationsList)}</div>
        </div>
      </div>

      ${validationBanner}
      ${warningBanner}
      ${renderTransparencySection(res.transparency, FALLBACK_CNC_BASIS)}
    </div>

    ${assemblySetupPanel}

    <details class="accordion">
      <summary class="accordion-trigger">
        <span>Cost Breakdown</span>
        <span class="accordion-meta">
          <span class="muted small mono">Unit ${fmtCurrency(unitPrice, cur)} &bull; Total ${fmtCurrency(totalPrice, cur)}</span>
          <span class="chevron" aria-hidden="true"></span>
        </span>
      </summary>
      <div class="accordion-body">
        <div class="ledger">
          ${renderLedgerRows(costLedgerRows)}
        </div>
        ${pricingFootnote}
      </div>
    </details>

    <details class="accordion">
      <summary class="accordion-trigger">
        <span>Time Breakdown</span>
        <span class="accordion-meta">
          <span class="muted small mono">Cycle ${fmtSec(cycleSec)} &bull; Setup ${fmtSec(setupSec)}</span>
          <span class="chevron" aria-hidden="true"></span>
        </span>
      </summary>
      <div class="accordion-body">
        <div class="ledger">
          ${renderLedgerRows(timeLedgerRows)}
        </div>
        ${opTimeSummaryText ? `<p class="muted small" style="margin-top:10px;">Feature operation split: ${escapeHtml(opTimeSummaryText)}.</p>` : ""}
        ${tm.estimation_basis ? `<p class="muted small" style="margin-top:6px;">Model: ${escapeHtml(String(tm.estimation_basis).replaceAll("_", " "))}</p>` : ""}
      </div>
    </details>

    ${sa ? `
    <details class="accordion">
      <summary class="accordion-trigger">
        <span>Raw Stock &amp; Material Utilization</span>
        <span class="accordion-meta">
          <span class="tag">${escapeHtml(String(sa.stock_type || "stock").replaceAll("_", " "))}</span>
          ${sa.material_utilization_percent !== null && sa.material_utilization_percent !== undefined ? `<span class="muted small mono">${fmtNum(sa.material_utilization_percent, 1)}% util</span>` : `<span class="muted small">Pending per-part</span>`}
          <span class="chevron" aria-hidden="true"></span>
        </span>
      </summary>
      <div class="accordion-body">
        <div class="spec-grid">
          ${renderMetricBoxes([
            ["Stock Type", escapeHtml(String(sa.stock_type || "N/A").replaceAll("_", " ")), false],
            ["Stock Dimensions", escapeHtml(formatStockDims(sa))],
            ["Raw Stock Volume", `${fmtNum(sa.stock_volume_cm3, 3)} cm³`],
            ["Finished Part Volume", sa.finished_part_volume_cm3 !== null && sa.finished_part_volume_cm3 !== undefined ? `${fmtNum(sa.finished_part_volume_cm3, 3)} cm³` : "N/A"],
            ["Raw Stock Weight", `${fmtNum(sa.stock_weight_kg, 4)} kg (${mat.stock_mass_g ?? "N/A"} g)`],
            ["Finished Part Weight", sa.finished_part_weight_kg !== null && sa.finished_part_weight_kg !== undefined ? `${fmtNum(sa.finished_part_weight_kg, 4)} kg` : "N/A"],
            ["Material Utilization (Geom.)", sa.material_utilization_percent !== null && sa.material_utilization_percent !== undefined ? `${fmtNum(sa.material_utilization_percent, 2)}%` : "Pending (assembly)"],
            ["Theoretical Geometric Waste", sa.theoretical_waste_percent !== null && sa.theoretical_waste_percent !== undefined ? `${fmtNum(sa.theoretical_waste_percent, 2)}% (${fmtNum(sa.theoretical_waste_volume_cm3, 3)} cm³)` : "Pending (assembly)"],
            ["Raw Material Cost", fmtCurrency(sa.stock_material_cost ?? cb.material_cost, cur)],
            ["Density & Source", `${sa.material_density_g_cm3 ?? mat.density_g_per_cm3 ?? "N/A"} g/cm³ (${escapeHtml(String(sa.material_density_source || "preset").replaceAll("_", " "))})`, false],
            ["Price & Source", `${fmtCurrency(sa.material_price_per_kg ?? mat.stock_price_per_kg_inr, cur)}/kg (${escapeHtml(String(sa.material_price_source || "preset").replaceAll("_", " "))})`, false],
            ["Calculation Method", escapeHtml(String(sa.calculation_method || "N/A").replaceAll("_", " ")), false],
            ["Orientation Assumption", escapeHtml(String(sa.orientation_assumption || "N/A").replaceAll("_", " ")), false],
            ["Validation Status", escapeHtml(String(sa.validation_status || "N/A").replaceAll("_", " ")), false],
          ])}
        </div>
        ${Array.isArray(sa.validation_messages) && sa.validation_messages.length ? `<ul class="notes-list" style="margin-top:12px;">${sa.validation_messages.map((m) => `<li class="note-lim">${escapeHtml(m)}</li>`).join("")}</ul>` : ""}
        ${Array.isArray(sa.assumptions) && sa.assumptions.length ? `<ul class="notes-list" style="margin-top:8px;">${sa.assumptions.map((a) => `<li class="muted small">${escapeHtml(a)}</li>`).join("")}</ul>` : ""}
      </div>
    </details>
    ` : ""}

    ${renderMachiningParametersSection(mp, false)}
    ${renderMachineAnalysisSection(ma, false)}

    <details class="accordion">
      <summary class="accordion-trigger">
        <span>Machining Analysis &amp; Features</span>
        <span class="accordion-meta">
          <span class="tag">${features.length} feature(s)</span>
          <span class="chevron" aria-hidden="true"></span>
        </span>
      </summary>
      <div class="accordion-body">
        <div class="spec-grid">
          ${renderMetricBoxes([
            ["Dimensions", `${d.x ?? "N/A"} × ${d.y ?? "N/A"} × ${d.z ?? "N/A"} mm`],
            ["Volume", `${fmtNum(geom.volume_mm3, 2)} mm³`],
            ["Surface Area", `${fmtNum(geom.surface_area_mm2, 2)} mm²`],
            ["Solids", geom.solid_count ?? 1],
            ["Faces / Edges / Vertices", `${topo.face_count ?? "N/A"} / ${topo.edge_count ?? "N/A"} / ${topo.vertex_count ?? "N/A"}`],
            ["Detected Cylindrical Features", holeCount],
            ["Setup Axes", `${setup.setup_count ?? partSum.distinct_axis_count ?? 1} (${(partSum.distinct_axis_labels || ["Z"]).join(", ")})`],
            ["Estimated Distinct Tools", setup.distinct_tool_count ?? "N/A"],
            ["Raw Stock Mass", `${mat.stock_mass_g ?? "N/A"} g`],
            ["Stock Envelope", stock.stock_dimensions_mm ? `${stock.stock_dimensions_mm.x} × ${stock.stock_dimensions_mm.y} × ${stock.stock_dimensions_mm.z} mm` : "N/A"],
            ["Envelope Check", envCheck.fits === true ? "Fits machine" : (envCheck.fits === false ? "Exceeds envelope" : "Not configured"), false],
          ])}
        </div>

        <p class="small muted" style="margin-top: 14px;">
          <strong>Inferred operations (preliminary):</strong> ${escapeHtml(operationsList)}
          &bull; Coaxial turning candidate: <strong>${partSum.is_coaxial_part && !stock.has_bulk_milling ? "Yes" : "No"}</strong>
        </p>

        ${assemblyHtml}

        <div class="sub-heading">Detected Machining Features</div>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>ID</th>
                <th>Feature</th>
                <th>Diameter</th>
                <th>Depth / Length</th>
                <th>Operation</th>
                <th>Est. Time</th>
                <th>Confidence</th>
              </tr>
            </thead>
            <tbody>${featureRows}</tbody>
          </table>
        </div>
      </div>
    </details>

    ${renderNotesAccordion(warnings, limitations, [], false)}
  `;
  bindAssemblyGroupingPanel(res);
}

export function showCncJob(job) {
  const card = document.getElementById("cncJobCard");
  renderJobCard(card, job, CNC_STAGES, async (jid) => {
    const cancelled = await apiJson(`/api/v1/jobs/${jid}/cancel`, { method: "POST" });
    renderJobCard(card, cancelled, CNC_STAGES);
  });
  if (job.status === "completed" && job.result) {
    renderCncResult(job.result);
  }
}

export function initCncPage(caps, prefs) {
  const cur = (caps.default_cost_settings && caps.default_cost_settings.currency) || "INR";
  cncCapsCache = caps;
  stockTypesMeta = caps.stock_types || {};
  document.getElementById("cncMaterial").innerHTML = Object.entries(caps.materials)
    .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)} (${fmtCurrency(v.stock_price_per_kg_inr, cur)}/kg)</option>`)
    .join("");
  document.getElementById("cncProfile").innerHTML =
    `<option value="">Standard (Unrestricted)</option>` +
    Object.entries(caps.shop_profiles)
      .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)}</option>`)
      .join("");
  const machSel = document.getElementById("cncMachine");
  if (machSel) {
    machSel.innerHTML = buildMachineOptionsHtml(prefs.default_cnc_machine_id || "", "None (Machine Check Not Evaluated)");
    machSel.value = prefs.default_cnc_machine_id || "";
    renderCncMachinePreview(machSel.value);
  }

  const stockSelect = document.getElementById("cncStockType");
  const stockDimsContainer = document.getElementById("cncStockDimsContainer");
  stockSelect.innerHTML =
    `<option value="">Default (Bounding Box + Allowance)</option>` +
    Object.entries(stockTypesMeta)
      .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)}</option>`)
      .join("");
  stockSelect.value = prefs.default_stock_type || "";

  function renderStockDimensionInputs() {
    const selectedType = stockSelect.value;
    const spec = stockTypesMeta[selectedType];
    const req = (spec && Array.isArray(spec.required_dimensions_mm) && spec.required_dimensions_mm) || [];
    if (!req.length) {
      stockDimsContainer.innerHTML = "";
      stockDimsContainer.classList.add("hidden");
      return;
    }
    stockDimsContainer.innerHTML = req
      .map(
        (field) => `
          <label class="field">
            <span>${escapeHtml(STOCK_DIM_LABELS[field] || field)}</span>
            <input type="number" min="0.01" step="any" data-stock-dim="${escapeHtml(field)}" placeholder="mm" required />
          </label>
        `
      )
      .join("");
    stockDimsContainer.classList.remove("hidden");
    stockDimsContainer.querySelectorAll("input[data-stock-dim]").forEach((inp) => {
      inp.addEventListener("input", markDirtyIfQuoted);
    });
  }

  document.getElementById("cncMaterial").value = prefs.default_material || "aluminum_6061";
  document.getElementById("cncProfile").value = prefs.default_shop_profile || "";
  document.getElementById("cncQuantity").value = prefs.default_quantity || 1;
  renderStockDimensionInputs();

  if (listenersBound) return;
  listenersBound = true;

  const feedback = document.getElementById("cncFormFeedback");

  function markDirtyIfQuoted() {
    if (!hasDisplayedQuote) return;
    const hint = document.getElementById("cncStaleHint");
    if (hint) hint.classList.remove("hidden");
  }

  stockSelect.addEventListener("change", () => {
    renderStockDimensionInputs();
    markDirtyIfQuoted();
  });

  ["cncMaterial", "cncQuantity", "cncProfile", "cncMachine", "cncProject", "cncStockPriceOverride", "cncParamToolMaterial", "cncParamDiameter", "cncParamTeeth", "cncParamVc", "cncParamFz", "cncParamFrev", "cncParamAp", "cncParamAe"].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("change", () => {
      if (id === "cncMachine") renderCncMachinePreview(el.value);
      markDirtyIfQuoted();
    });
    el.addEventListener("input", markDirtyIfQuoted);
  });

  bindDropZone({
    dropZone: document.getElementById("cncDropZone"),
    fileInput: document.getElementById("cncFileInput"),
    fileInfo: document.getElementById("cncFileInfo"),
    browseBtn: document.getElementById("cncBrowseBtn"),
    feedbackEl: feedback,
    allowedExtensions: ["step", "stp"],
    wrongFormatMessage:
      "CNC Machining requires a STEP (.step, .stp) file. Switch to 3D Printing for STL meshes.",
    onFileChange: (f) => {
      selectedFile = f;
      markDirtyIfQuoted();
    },
  });

  document.getElementById("cncForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    hideFeedback(feedback);
    if (!selectedFile) {
      showFeedback(feedback, "Please upload a STEP (.step or .stp) CAD model first.");
      return;
    }

    const qty = parsePositiveIntQuantity(document.getElementById("cncQuantity").value);
    if (qty === null) {
      showFeedback(feedback, "Quantity must be a whole number of 1 or more.");
      return;
    }

    const params = new URLSearchParams({
      material: document.getElementById("cncMaterial").value,
      quantity: String(qty),
      mode: document.getElementById("cncMode").value,
    });
    const prof = document.getElementById("cncProfile").value;
    if (prof) params.set("shop_profile", prof);
    const mach = document.getElementById("cncMachine") ? document.getElementById("cncMachine").value : "";
    if (mach) params.set("machine_id", mach);
    const pid = document.getElementById("cncProject").value;
    if (pid) params.set("project_id", pid);

    const stockTypeVal = stockSelect.value;
    if (stockTypeVal) {
      params.set("stock_type", stockTypeVal);
      const dimInputs = stockDimsContainer.querySelectorAll("input[data-stock-dim]");
      if (dimInputs.length) {
        const stockDims = {};
        for (const inp of dimInputs) {
          const field = inp.dataset.stockDim;
          const raw = String(inp.value ?? "").trim();
          const val = Number(raw);
          if (!raw || !Number.isFinite(val) || val <= 0) {
            showFeedback(
              feedback,
              `${STOCK_DIM_LABELS[field] || field} must be a positive number greater than 0 mm.`
            );
            return;
          }
          stockDims[field] = val;
        }
        params.set("stock_dimensions", JSON.stringify(stockDims));
      }
    }

    const priceOverrideRaw = String(document.getElementById("cncStockPriceOverride").value ?? "").trim();
    if (priceOverrideRaw) {
      const priceVal = Number(priceOverrideRaw);
      if (!Number.isFinite(priceVal) || priceVal < 0) {
        showFeedback(feedback, "Material price override must be a non-negative number.");
        return;
      }
      params.set("stock_price_per_kg", String(priceVal));
    }

    const formData = new FormData();
    formData.append("file", selectedFile);
    try {
      const paramOvr = readCncParameterOverridesFromForm();
      if (paramOvr) {
        formData.append("parameter_overrides", JSON.stringify(paramOvr));
      }
    } catch (paramErr) {
      showFeedback(feedback, paramErr.message);
      return;
    }

    const btn = document.getElementById("cncSubmitBtn");
    const jobCard = document.getElementById("cncJobCard");
    btn.disabled = true;
    btn.textContent = "Calculating Quote...";
    renderInFlightCard(
      jobCard,
      `Preparing CNC Quote — ${selectedFile.name}`,
      "Importing STEP CAD solid, recognizing machining features, and estimating time & cost..."
    );

    try {
      const job = await apiJson(`/api/v1/cnc/analyses?${params.toString()}`, {
        method: "POST",
        body: formData,
        timeoutMs: 120000,
      });
      if (pollTimer) clearInterval(pollTimer);
      showCncJob(job);
      if (job.status === "queued" || job.status === "processing") {
        pollTimer = startJobPolling(job.job_id, showCncJob, showCncJob, (pollErr) => {
          jobCard.classList.add("hidden");
          showFeedback(feedback, `Unable to check job status: ${pollErr.message}`);
        });
      }
    } catch (err) {
      if (err.payload && err.payload.job) {
        showCncJob(err.payload.job);
      } else {
        jobCard.classList.add("hidden");
      }
      showFeedback(feedback, err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Get CNC Machining Quote";
    }
  });
}
