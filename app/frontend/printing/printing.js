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

const PRINTING_STAGES = [
  "validating_input",
  "analyzing_mesh",
  "running_3d_printing_engine",
  "finalizing",
];

const FALLBACK_PRINT_BASIS =
  "Printing time and material consumption are estimated using the model and the configured slicing profile through PrusaSlicer.";

let selectedFile = null;
let pollTimer = null;
let listenersBound = false;
let hasDisplayedQuote = false;

export function renderPrintingResult(res) {
  document.getElementById("printEmptyState").classList.add("hidden");
  const view = document.getElementById("printResultView");
  view.classList.remove("hidden");
  hasDisplayedQuote = true;

  const q = res.quotation || {};
  const geom = res.geometry || {};
  const d = geom.dimensions_mm || {};
  const topo = res.topology || {};
  const qual = res.quality_assessment || {};
  const prt = res.printability || {};
  const mat = res.material_compatibility || {};
  const cons = res.material_consumption || {};
  const time = res.estimated_print_time || {};
  const cost = res.cost_estimate || {};
  const cb = cost.unit_cost_breakdown || {};
  const pm = q.cost_model || cost.pricing_model || {};
  const cur = q.currency || cost.currency || "INR";

  const qty = q.quantity ?? cost.quantity;
  const unitPrice = q.unit_price ?? cost.unit_selling_price;
  const totalPrice = q.total_price ?? cost.batch_selling_price;
  const unitTimeText = q.unit_manufacturing_time_text || time.unit_print_time_text || fmtSec(time.unit_print_time_sec);
  const totalTimeSec = q.total_manufacturing_time_sec ?? time.total_print_time_sec;

  const warnings = res.warnings || [];
  const limitations = res.limitations || [];
  const printBadgeCls = prt.printable ? "pill-ok" : "pill-warn";
  const meshBadgeCls =
    qual.quality === "good" ? "pill-ok" : (qual.quality === "acceptable" ? "pill-warn" : "pill-err");
  const envCheck = prt.envelope_check || {};

  const sizeKb = res.file && res.file.file_size_bytes
    ? `${(res.file.file_size_bytes / 1024).toFixed(1)} KB`
    : "";

  const warningBanner = warnings.length
    ? `
      <div class="quote-warning-banner">
        <strong>Part Notices (${warnings.length})</strong>
        <ul>${warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("")}</ul>
      </div>
    `
    : "";

  const validationBanner = renderValidationNotice(res.validation);

  view.innerHTML = `
    <div id="printStaleHint" class="stale-quote-hint hidden">
      Options changed — click <strong>Get 3D Printing Quote</strong> to recalculate.
    </div>

    <div class="quote-hero">
      <div class="quote-head">
        <div>
          <h2 class="quote-model-title">${escapeHtml((res.file && res.file.filename) || "Uploaded Model")}</h2>
          <div class="quote-submeta">
            3D Printing &bull; ${escapeHtml(q.material_label || mat.material_label || mat.material_key || "N/A")}
            ${sizeKb ? ` &bull; ${sizeKb}` : ""}
          </div>
        </div>
        <div class="toolbar">
          <span class="pill ${printBadgeCls}">${escapeHtml((prt.status || "Ready").replaceAll("_", " "))}</span>
          ${mat.slicer_profile ? `<span class="tag">${escapeHtml(mat.slicer_profile)}</span>` : ""}
        </div>
      </div>

      <div class="quote-price-band">
        <div>
          <div class="price-primary-label">Estimated Total Price</div>
          <div class="price-primary-value mono">${fmtCurrency(totalPrice, cur)}</div>
        </div>
        <div class="price-secondary-group">
          <div>
            <div class="price-stat-label">Unit Price</div>
            <div class="price-stat-value mono">${fmtCurrency(unitPrice, cur)}</div>
          </div>
          <div>
            <div class="price-stat-label">Quantity</div>
            <div class="price-stat-value mono">${qty ?? "N/A"} pcs</div>
          </div>
        </div>
      </div>

      <div class="quote-kpi-row">
        <div>
          <div class="quote-kpi-label">Print Time (Per Unit)</div>
          <div class="quote-kpi-value mono">${escapeHtml(unitTimeText)}</div>
        </div>
        <div>
          <div class="quote-kpi-label">Total Production Time</div>
          <div class="quote-kpi-value mono">${fmtSec(totalTimeSec)}</div>
          ${qty > 1 ? `<div class="muted small">Linear scale (${qty} × unit time)</div>` : ""}
        </div>
        <div>
          <div class="quote-kpi-label">Material Required</div>
          <div class="quote-kpi-value mono">${cons.total_filament_weight_g ?? "N/A"} g${qty > 1 && cons.unit_filament_weight_g != null ? ` (${cons.unit_filament_weight_g} g/pc)` : ""}</div>
        </div>
      </div>

      ${validationBanner}
      ${warningBanner}
      ${renderTransparencySection(res.transparency, FALLBACK_PRINT_BASIS)}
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
            ["Material Cost", fmtCurrency(cb.material_cost, cur)],
            ["Machine Cost", fmtCurrency(cb.machine_cost, cur)],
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
        ${pm.markup_basis === "cost_plus_markup" ? `<p class="muted small" style="margin-top:10px;">Pricing basis: ${pm.configured_profit_markup_percent ?? "—"}% cost-plus markup on production cost (effective gross margin: ${pm.effective_gross_margin_percent ?? "—"}%).</p>` : ""}
      </div>
    </details>

    <details class="accordion">
      <summary class="accordion-trigger">
        <span>Technical Model Analysis</span>
        <span class="accordion-meta">
          <span class="pill ${meshBadgeCls}">Mesh: ${escapeHtml((qual.quality || "unknown").replaceAll("_", " "))}</span>
          <span class="chevron" aria-hidden="true"></span>
        </span>
      </summary>
      <div class="accordion-body">
        <div class="spec-grid">
          ${renderMetricBoxes([
            ["Dimensions", `${d.x ?? "N/A"} × ${d.y ?? "N/A"} × ${d.z ?? "N/A"} mm`],
            ["Volume", `${fmtNum(geom.volume_mm3, 2)} mm³`],
            ["Surface Area", `${fmtNum(geom.surface_area_mm2, 2)} mm²`],
            ["Faces / Vertices", `${fmtNum(geom.faces, 0)} / ${fmtNum(geom.vertices_original, 0)}`],
            ["Watertight", topo.is_watertight ? "Yes" : "No", false],
            ["Components", topo.connected_components ?? "N/A"],
            ["Open / Non-Manifold Edges", `${topo.boundary_edges ?? 0} / ${topo.non_manifold_edges ?? 0}`],
            ["Filament Length", `${cons.filament_length_mm ?? "N/A"} mm`],
            ["Mesh Quality", qual.quality || "N/A", false],
            ["Envelope Fit", envCheck.fits === true ? "Fits printer" : (envCheck.fits === false ? "Exceeds envelope" : "Not configured"), false],
          ])}
        </div>
      </div>
    </details>

    ${renderNotesAccordion(warnings, limitations, [], false)}
  `;
}

export function showPrintingJob(job) {
  const card = document.getElementById("printJobCard");
  renderJobCard(card, job, PRINTING_STAGES, async (jid) => {
    const cancelled = await apiJson(`/api/v1/jobs/${jid}/cancel`, { method: "POST" });
    renderJobCard(card, cancelled, PRINTING_STAGES);
  });
  if (job.status === "completed" && job.result) {
    renderPrintingResult(job.result);
  }
}

export function initPrintingPage(caps, prefs) {
  const cur = (caps.default_cost_settings && caps.default_cost_settings.currency) || "INR";
  document.getElementById("printMaterial").innerHTML = Object.entries(caps.materials)
    .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)} (${fmtCurrency(v.filament_price_per_gram, cur)}/g)</option>`)
    .join("");
  document.getElementById("printProfile").innerHTML = Object.entries(caps.printer_profiles)
    .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)}</option>`)
    .join("");

  document.getElementById("printMaterial").value = prefs.default_printing_material || "pla_generic";
  document.getElementById("printProfile").value = prefs.default_printer_profile || "default_unconfigured";
  document.getElementById("printQuantity").value = prefs.default_quantity || 1;

  if (listenersBound) return;
  listenersBound = true;

  const feedback = document.getElementById("printFormFeedback");

  function markDirtyIfQuoted() {
    if (!hasDisplayedQuote) return;
    const hint = document.getElementById("printStaleHint");
    if (hint) hint.classList.remove("hidden");
  }

  ["printMaterial", "printQuantity", "printProfile", "printProject"].forEach((id) => {
    const el = document.getElementById(id);
    el.addEventListener("change", markDirtyIfQuoted);
    el.addEventListener("input", markDirtyIfQuoted);
  });

  bindDropZone({
    dropZone: document.getElementById("printDropZone"),
    fileInput: document.getElementById("printFileInput"),
    fileInfo: document.getElementById("printFileInfo"),
    browseBtn: document.getElementById("printBrowseBtn"),
    feedbackEl: feedback,
    allowedExtensions: ["stl"],
    wrongFormatMessage:
      "3D Printing requires an STL (.stl) file. Switch to CNC Machining for STEP or STP files.",
    onFileChange: (f) => {
      selectedFile = f;
      markDirtyIfQuoted();
    },
  });

  document.getElementById("printForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    hideFeedback(feedback);
    if (!selectedFile) {
      showFeedback(feedback, "Please upload an STL (.stl) model first.");
      return;
    }

    const qty = parsePositiveIntQuantity(document.getElementById("printQuantity").value);
    if (qty === null) {
      showFeedback(feedback, "Quantity must be a whole number of 1 or more.");
      return;
    }

    const params = new URLSearchParams({
      material: document.getElementById("printMaterial").value,
      quantity: String(qty),
      printer_profile: document.getElementById("printProfile").value,
      mode: document.getElementById("printMode").value,
    });
    const pid = document.getElementById("printProject").value;
    if (pid) params.set("project_id", pid);

    const formData = new FormData();
    formData.append("file", selectedFile);

    const btn = document.getElementById("printSubmitBtn");
    const jobCard = document.getElementById("printJobCard");
    btn.disabled = true;
    btn.textContent = "Calculating Quote...";
    renderInFlightCard(
      jobCard,
      `Preparing 3D Printing Quote — ${selectedFile.name}`,
      "Inspecting STL mesh, slicing geometry via PrusaSlicer, and calculating cost..."
    );

    try {
      const job = await apiJson(`/api/v1/printing/analyses?${params.toString()}`, {
        method: "POST",
        body: formData,
        timeoutMs: 120000,
      });
      if (pollTimer) clearInterval(pollTimer);
      showPrintingJob(job);
      if (job.status === "queued" || job.status === "processing") {
        pollTimer = startJobPolling(job.job_id, showPrintingJob, showPrintingJob, (pollErr) => {
          jobCard.classList.add("hidden");
          showFeedback(feedback, `Unable to check job status: ${pollErr.message}`);
        });
      }
    } catch (err) {
      if (err.payload && err.payload.job) {
        showPrintingJob(err.payload.job);
      } else {
        jobCard.classList.add("hidden");
      }
      showFeedback(feedback, err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Get 3D Printing Quote";
    }
  });
}
