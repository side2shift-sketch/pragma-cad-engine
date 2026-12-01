import {
  apiJson,
  bindDropZone,
  escapeHtml,
  fmtCurrency,
  fmtNum,
  fmtSec,
  hideFeedback,
  parsePositiveIntQuantity,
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

let selectedFile = null;
let pollTimer = null;
let listenersBound = false;
let hasDisplayedQuote = false;

export function renderCncResult(res) {
  document.getElementById("cncEmptyState").classList.add("hidden");
  const view = document.getElementById("cncResultView");
  view.classList.remove("hidden");
  hasDisplayedQuote = true;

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
    return `
      <tr>
        <td class="mono">${escapeHtml(f.feature_id)}</td>
        <td>${escapeHtml((mi.feature_type || "").replaceAll("_", " "))}</td>
        <td class="mono">${fg.diameter_mm ?? "N/A"} mm</td>
        <td class="mono">${fg.axial_length_mm ?? "N/A"} mm</td>
        <td>${escapeHtml(ops.primary_operation || "N/A")}</td>
        <td class="mono">${ft ? fmtSec(ft.total_time_sec) : "N/A"}</td>
        <td><span class="pill ${confCls}">${escapeHtml(conf.level || "n/a")}</span></td>
      </tr>
    `;
  }).join("") || `<tr><td colspan="7" class="muted">No cylindrical hole or boss features detected (prismatic bulk stock removal only).</td></tr>`;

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
          ${renderLedgerRows([
            ["Material Cost (Raw Stock)", fmtCurrency(cb.material_cost, cur)],
            ["Machine Cost", fmtCurrency(cb.machine_cost, cur)],
            ["Amortized Setup Cost / Part", fmtCurrency(cb.setup_cost_per_part, cur)],
            ["Tooling Cost / Part", fmtCurrency(cb.tooling_cost_per_part, cur)],
            ["Electricity Cost", fmtCurrency(cb.electricity_cost, cur)],
            ["Labor Cost", fmtCurrency(cb.labor_cost, cur)],
            ["Base Cost", fmtCurrency(cb.base_cost, cur), "subtotal"],
            ["Overhead", fmtCurrency(cb.overhead_cost, cur)],
            ["Production Cost (Unit)", fmtCurrency(cb.production_cost, cur), "subtotal"],
            ["Profit", fmtCurrency(cb.profit, cur)],
            ["Selling Price (Unit)", fmtCurrency(cb.selling_price, cur), "total"],
            [`Total Estimated Price (${qty ?? "—"} pcs)`, fmtCurrency(totalPrice, cur), "total"],
          ])}
        </div>
      </div>
    </details>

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
  document.getElementById("cncMaterial").innerHTML = Object.entries(caps.materials)
    .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)} (${fmtCurrency(v.stock_price_per_kg_inr, cur)}/kg)</option>`)
    .join("");
  document.getElementById("cncProfile").innerHTML =
    `<option value="">Standard (Unrestricted)</option>` +
    Object.entries(caps.shop_profiles)
      .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)}</option>`)
      .join("");

  document.getElementById("cncMaterial").value = prefs.default_material || "aluminum_6061";
  document.getElementById("cncProfile").value = prefs.default_shop_profile || "";
  document.getElementById("cncQuantity").value = prefs.default_quantity || 1;

  if (listenersBound) return;
  listenersBound = true;

  const feedback = document.getElementById("cncFormFeedback");

  function markDirtyIfQuoted() {
    if (!hasDisplayedQuote) return;
    const hint = document.getElementById("cncStaleHint");
    if (hint) hint.classList.remove("hidden");
  }

  ["cncMaterial", "cncQuantity", "cncProfile", "cncProject"].forEach((id) => {
    const el = document.getElementById(id);
    el.addEventListener("change", markDirtyIfQuoted);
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
    const pid = document.getElementById("cncProject").value;
    if (pid) params.set("project_id", pid);

    const formData = new FormData();
    formData.append("file", selectedFile);

    const btn = document.getElementById("cncSubmitBtn");
    btn.disabled = true;
    btn.textContent = "Calculating Quote...";

    try {
      const job = await apiJson(`/api/v1/cnc/analyses?${params.toString()}`, {
        method: "POST",
        body: formData,
      });
      if (pollTimer) clearInterval(pollTimer);
      showCncJob(job);
      if (job.status === "queued" || job.status === "processing") {
        pollTimer = startJobPolling(job.job_id, showCncJob, showCncJob);
      }
    } catch (err) {
      if (err.payload && err.payload.job) showCncJob(err.payload.job);
      showFeedback(feedback, err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Get CNC Machining Quote";
    }
  });
}
