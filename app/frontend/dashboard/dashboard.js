import {
  apiJson,
  bindDropZone,
  escapeHtml,
  fmtCurrency,
  fmtSec,
  hideFeedback,
  parsePositiveIntQuantity,
  renderJobCard,
  renderNotesAccordion,
  showFeedback,
  startJobPolling,
} from "../shared/api.js";
import { initPrintingPage, showPrintingJob } from "../printing/printing.js";
import { initCncPage, showCncJob } from "../cnc/cnc.js";

const CMP_STAGES = [
  "validating_input",
  "running_cnc_engine",
  "tessellating_step",
  "running_3d_printing_engine",
  "running_intelligence",
  "finalizing",
];

const WORKFLOW_LABELS = {
  "3d_printing": "3D Printing",
  cnc_machining: "CNC Machining",
  intelligence: "Compare",
};

const state = {
  activeProcess: "printing",
  cmpFile: null,
  cmpPollTimer: null,
  historyOffset: 0,
  historyLimit: 15,
  selectedProjectId: null,
};

function selectProcess(proc) {
  const normalized = proc === "cnc" ? "cnc" : "printing";
  state.activeProcess = normalized;

  document.querySelectorAll(".process-card").forEach((card) => {
    const active = card.dataset.process === normalized;
    card.classList.toggle("active", active);
    card.setAttribute("aria-pressed", active ? "true" : "false");
  });

  document.getElementById("workspace-printing").classList.toggle("hidden", normalized !== "printing");
  document.getElementById("workspace-cnc").classList.toggle("hidden", normalized !== "cnc");
}

function switchTab(tabName) {
  if (tabName === "printing" || tabName === "cnc") {
    selectProcess(tabName);
    tabName = "quote";
  }

  document.querySelectorAll(".nav-tabs .tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabName}`);
  });

  if (tabName === "history") loadHistory();
  if (tabName === "projects") loadProjects();
  if (tabName === "config") loadConfigView();
}

document.querySelectorAll(".nav-tabs .tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

document.querySelectorAll(".process-card").forEach((card) => {
  card.addEventListener("click", () => {
    switchTab("quote");
    selectProcess(card.dataset.process);
  });
});

function renderCompareResult(res) {
  document.getElementById("cmpEmptyState").classList.add("hidden");
  const view = document.getElementById("cmpResultView");
  view.classList.remove("hidden");

  const intel = res.intelligence;
  const rec = intel.recommendation;
  const p3d = res.processes["3d_printing"];
  const cnc = res.processes.cnc_machining;
  const s3d = intel.suitability["3d_printing"];
  const scnc = intel.suitability.cnc_machining;
  const costCmp = intel.cost_comparison;
  const timeCmp = intel.time_comparison;
  const cross = costCmp.crossover_analysis || {};
  const recLabel = WORKFLOW_LABELS[rec.process] || rec.process.replaceAll("_", " ");
  const cur = (costCmp && costCmp.currency) || "INR";

  function procCard(title, pObj, sObj) {
    if (!pObj.available) {
      return `
        <div class="panel">
          <div class="panel-header"><h2>${title}</h2><span class="pill pill-muted">Unavailable</span></div>
          <p class="muted">${escapeHtml(pObj.reason || "Not analyzed for this file format.")}</p>
        </div>
      `;
    }
    const sm = pObj.summary;
    const scoreCls = sObj.rating === "high" ? "pill-ok" : (sObj.rating === "medium" ? "pill-warn" : "pill-err");
    return `
      <div class="panel">
        <div class="panel-header">
          <h2>${title}</h2>
          <span class="pill ${scoreCls}">Suitability ${sObj.score}/100</span>
        </div>
        <div class="score-bar"><div class="score-fill" style="width:${sObj.score}%"></div></div>
        <div class="quote-kpi-row" style="padding-top: 8px;">
          <div>
            <div class="quote-kpi-label">Total Est. Price</div>
            <div class="quote-kpi-value mono">${fmtCurrency(sm.batch_selling_price, cur)}</div>
          </div>
          <div>
            <div class="quote-kpi-label">Unit Price</div>
            <div class="quote-kpi-value mono">${fmtCurrency(sm.unit_selling_price, cur)}</div>
          </div>
          <div>
            <div class="quote-kpi-label">Est. Total Time</div>
            <div class="quote-kpi-value mono">${fmtSec(sm.total_time_sec)}</div>
          </div>
          <div>
            <div class="quote-kpi-label">Material Fit</div>
            <div class="quote-kpi-value">${sObj.material_compatible ? "Compatible" : "Limited Fit"}</div>
          </div>
        </div>
      </div>
    `;
  }

  view.innerHTML = `
    <div class="quote-hero">
      <div class="quote-head">
        <div>
          <div class="small muted" style="text-transform:uppercase;letter-spacing:0.06em;">Recommended Process</div>
          <h2 class="quote-model-title" style="font-size:22px;margin-top:4px;">${escapeHtml(recLabel)}</h2>
          <div class="quote-submeta">${escapeHtml(res.file.filename)} &bull; ${escapeHtml(intel.material.label || intel.material.key)} &bull; ${intel.quantity} pcs</div>
        </div>
        <span class="pill ${rec.confidence === "high" ? "pill-ok" : (rec.confidence === "medium" ? "pill-warn" : "pill-err")}">Confidence: ${escapeHtml(rec.confidence)}</span>
      </div>
      <ul class="notes-list" style="margin-top:14px;">${(rec.reasoning || []).map((r) => `<li>${escapeHtml(r)}</li>`).join("")}</ul>
    </div>

    <div class="grid-two">
      ${procCard("3D Printing", p3d, s3d)}
      ${procCard("CNC Machining", cnc, scnc)}
    </div>

    <details class="accordion">
      <summary class="accordion-trigger">
        <span>Cost Crossover &amp; Time Tradeoff</span>
        <span class="accordion-meta">
          <span class="muted small mono">${cross.crossover_quantity ? `Crossover: ${cross.crossover_quantity} pcs` : "View summary"}</span>
          <span class="chevron" aria-hidden="true"></span>
        </span>
      </summary>
      <div class="accordion-body">
        <div class="spec-grid">
          <div class="spec-item">
            <div class="spec-label">Lower Cost Process</div>
            <div class="spec-val">${escapeHtml(WORKFLOW_LABELS[costCmp.cheaper_process] || costCmp.cheaper_process || "N/A")}</div>
          </div>
          <div class="spec-item">
            <div class="spec-label">Batch Price Difference</div>
            <div class="spec-val mono">${costCmp.comparable ? fmtCurrency(costCmp.batch_selling_price.difference, cur) : "N/A"}</div>
          </div>
          <div class="spec-item">
            <div class="spec-label">Faster Total Time</div>
            <div class="spec-val">${escapeHtml(WORKFLOW_LABELS[timeCmp.faster_process_total] || timeCmp.faster_process_total || "N/A")}</div>
          </div>
          <div class="spec-item">
            <div class="spec-label">Crossover Quantity</div>
            <div class="spec-val mono">${cross.crossover_quantity ?? "None"}</div>
          </div>
        </div>
        ${cross.note || cross.reason ? `<p class="small muted" style="margin-top:12px;">${escapeHtml(cross.note || cross.reason)}</p>` : ""}
      </div>
    </details>

    ${renderNotesAccordion(res.warnings, res.limitations, res.errors, false)}
  `;
}

function showCompareJob(job) {
  const card = document.getElementById("cmpJobCard");
  renderJobCard(card, job, CMP_STAGES, async (jid) => {
    const cancelled = await apiJson(`/api/v1/jobs/${jid}/cancel`, { method: "POST" });
    renderJobCard(card, cancelled, CMP_STAGES);
  });
  if (job.status === "completed" && job.result) {
    renderCompareResult(job.result);
  }
}

async function refreshProjectDropdowns() {
  try {
    const data = await apiJson("/api/v1/projects");
    const opts = `<option value="">None (Standalone Quote)</option>` +
      data.projects.map((p) => `<option value="${escapeHtml(p.project_id)}">${escapeHtml(p.name)} (${p.analysis_count})</option>`).join("");
    document.querySelectorAll(".project-dropdown").forEach((el) => {
      const cur = el.value;
      el.innerHTML = opts;
      el.value = cur;
    });
  } catch (_) {}
}

async function loadHistory() {
  const params = new URLSearchParams({
    limit: state.historyLimit,
    offset: state.historyOffset,
  });
  const search = document.getElementById("historySearch").value.trim();
  const wf = document.getElementById("historyWorkflow").value;
  const st = document.getElementById("historyStatus").value;
  const ft = document.getElementById("historyType").value;
  if (search) params.set("search", search);
  if (wf) params.set("workflow", wf);
  if (st) params.set("status", st);
  if (ft) params.set("file_type", ft);

  const data = await apiJson(`/api/v1/analyses?${params.toString()}`);
  document.getElementById("historyCountLabel").textContent =
    `Showing ${data.items.length} of ${data.total} quotes`;

  document.getElementById("historyBody").innerHTML = data.items.map((item) => {
    const stCls = item.status === "completed" ? "pill-ok" : (item.status === "failed" || item.status === "cancelled" ? "pill-err" : "pill-warn");
    const wfLabel = WORKFLOW_LABELS[item.workflow] || item.workflow;
    const recLabel = item.recommended_process ? (WORKFLOW_LABELS[item.recommended_process] || item.recommended_process) : "—";
    return `
      <tr>
        <td class="mono">${escapeHtml(item.original_filename)}</td>
        <td><span class="tag">${escapeHtml(wfLabel)}</span></td>
        <td>${escapeHtml(item.file_type)}</td>
        <td><span class="pill ${stCls}">${escapeHtml(item.status)}</span></td>
        <td>${escapeHtml(recLabel)}</td>
        <td class="mono">${escapeHtml(item.created_at.slice(0, 19).replace("T", " "))}</td>
        <td>
          <div class="toolbar">
            <button class="btn btn-ghost btn-sm view-job-btn" data-id="${escapeHtml(item.job_id)}" type="button">Open Quote</button>
            <button class="btn btn-danger btn-sm del-job-btn" data-id="${escapeHtml(item.job_id)}" type="button">Delete</button>
          </div>
        </td>
      </tr>
    `;
  }).join("") || `<tr><td colspan="7" class="muted">No quotes found.</td></tr>`;

  document.querySelectorAll(".view-job-btn").forEach((b) => {
    b.addEventListener("click", () => inspectJob(b.dataset.id));
  });
  document.querySelectorAll(".del-job-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      await apiJson(`/api/v1/analyses/${b.dataset.id}`, { method: "DELETE" });
      await loadHistory();
    });
  });
}

async function inspectJob(jobId) {
  const job = await apiJson(`/api/v1/jobs/${jobId}`);
  if (job.workflow === "3d_printing") {
    switchTab("printing");
    showPrintingJob(job);
  } else if (job.workflow === "cnc_machining") {
    switchTab("cnc");
    showCncJob(job);
  } else {
    switchTab("compare");
    showCompareJob(job);
  }
}

async function loadProjects() {
  const data = await apiJson("/api/v1/projects");
  const list = document.getElementById("projectsList");
  list.innerHTML = data.projects.map((p) => `
    <div class="project-item ${p.project_id === state.selectedProjectId ? "active" : ""}" data-pid="${escapeHtml(p.project_id)}">
      <div>
        <strong>${escapeHtml(p.name)}</strong>
        <div class="small muted">${escapeHtml(p.description || "No description")}</div>
      </div>
      <span class="tag">${p.analysis_count} quotes</span>
    </div>
  `).join("") || `<p class="muted">No projects yet. Create one above to organize quotes.</p>`;

  list.querySelectorAll(".project-item").forEach((el) => {
    el.addEventListener("click", () => selectProject(el.dataset.pid));
  });
  await refreshProjectDropdowns();
}

async function selectProject(projectId) {
  state.selectedProjectId = projectId;
  const cmp = await apiJson(`/api/v1/projects/${projectId}/compare`);
  document.getElementById("projectDetailTitle").textContent = cmp.name;
  document.getElementById("projectDetailDesc").textContent = cmp.description || "";
  document.getElementById("projectDetailActions").classList.remove("hidden");

  document.getElementById("projectCompareBody").innerHTML = cmp.items.map((item) => `
    <tr>
      <td class="mono"><a href="#" class="proj-job-link" data-jid="${escapeHtml(item.job_id)}" style="color:var(--accent);">${escapeHtml(item.filename)}</a></td>
      <td><span class="tag">${escapeHtml(WORKFLOW_LABELS[item.workflow] || item.workflow || "Compare")}</span></td>
      <td>${escapeHtml(item.material ?? "—")}</td>
      <td class="mono">${item.quantity ?? "—"}</td>
      <td class="mono">${fmtCurrency(item.printing_unit_price_inr, "INR")}</td>
      <td class="mono">${fmtCurrency(item.cnc_unit_price_inr, "INR")}</td>
    </tr>
  `).join("") || `<tr><td colspan="6" class="muted">No completed quotes in this project yet.</td></tr>`;

  document.querySelectorAll(".proj-job-link").forEach((a) => {
    a.addEventListener("click", (e) => {
      e.preventDefault();
      inspectJob(a.dataset.jid);
    });
  });
  await loadProjects();
}

function setCalibrationField(id, overrideVal, effectiveVal) {
  const el = document.getElementById(id);
  if (!el) return;
  el.value = overrideVal !== undefined && overrideVal !== null ? String(overrideVal) : "";
  el.placeholder = effectiveVal !== undefined && effectiveVal !== null ? `Effective: ${effectiveVal}` : "Default";
}

function readOptionalNonNegativeNumber(id, label) {
  const el = document.getElementById(id);
  if (!el) return null;
  const raw = String(el.value ?? "").trim();
  if (!raw) return null;
  const num = Number(raw);
  if (!Number.isFinite(num) || num < 0) {
    throw new Error(`${label} must be a non-negative number.`);
  }
  return num;
}

async function loadConfigView() {
  const cfg = await apiJson("/api/v1/config");
  const eff = cfg.effective_config || {};
  const ovr = cfg.user_overrides || {};
  const prefs = eff.preferences;
  document.getElementById("cfgPrintMaterial").value = prefs.default_printing_material;
  document.getElementById("cfgPrinterProfile").value = prefs.default_printer_profile;
  document.getElementById("cfgCncMaterial").value = prefs.default_material;
  document.getElementById("cfgShopProfile").value = prefs.default_shop_profile || "";
  const cfgMach = document.getElementById("cfgCncMachine");
  if (cfgMach) cfgMach.value = prefs.default_cnc_machine_id || "";
  document.getElementById("cfgQuantity").value = prefs.default_quantity;

  const cncCostOvr = ovr.cnc_cost_overrides || {};
  const cncCostEff = eff.cnc_cost_settings || {};
  const cncTimeOvr = ovr.cnc_time_overrides || {};
  const cncTimeEff = eff.cnc_time_settings || {};
  const printCostOvr = ovr.printing_cost_overrides || {};
  const printCostEff = eff.printing_cost_settings || {};

  setCalibrationField("cfgCncMachineRate", cncCostOvr.machine_rate_per_hour, cncCostEff.machine_rate_per_hour);
  setCalibrationField("cfgCncSetupRate", cncCostOvr.setup_rate_per_hour, cncCostEff.setup_rate_per_hour);
  setCalibrationField("cfgCncLaborRate", cncCostOvr.labor_cost_per_part, cncCostEff.labor_cost_per_part);
  setCalibrationField("cfgCncToolingRate", cncCostOvr.tooling_cost_per_tool, cncCostEff.tooling_cost_per_tool);
  setCalibrationField("cfgCncOverheadPct", cncCostOvr.overhead_percent, cncCostEff.overhead_percent);
  setCalibrationField("cfgCncMarkupPct", cncCostOvr.profit_margin_percent, cncCostEff.profit_margin_percent);
  setCalibrationField("cfgCncAdditionalSec", cncTimeOvr.additional_process_time_per_part_sec, cncTimeEff.additional_process_time_per_part_sec);
  setCalibrationField("cfgCncAdditionalCost", cncCostOvr.additional_process_cost_per_part, cncCostEff.additional_process_cost_per_part);
  setCalibrationField("cfgPrintMachineRate", printCostOvr.machine_rate_per_hour, printCostEff.machine_rate_per_hour);
  setCalibrationField("cfgPrintFilamentRate", printCostOvr.filament_price_per_gram, printCostEff.filament_price_per_gram);
  setCalibrationField("cfgPrintOverheadPct", printCostOvr.overhead_percent, printCostEff.overhead_percent);
  setCalibrationField("cfgPrintMarkupPct", printCostOvr.profit_margin_percent, printCostEff.profit_margin_percent);

  const badge = document.getElementById("cfgProvenanceBadge");
  if (badge) {
    const customCount = Object.keys(cncCostOvr).length + Object.keys(cncTimeOvr).length + Object.keys(printCostOvr).length;
    if (customCount > 0) {
      badge.textContent = `${customCount} Custom Override(s)`;
    } else if (prefs.default_shop_profile) {
      badge.textContent = "Shop Profile Active";
    } else {
      badge.textContent = "Using Defaults";
    }
  }

  document.getElementById("configJsonView").textContent = JSON.stringify(
    { user_overrides: ovr, effective_config: eff },
    null,
    2
  );
}

async function bootstrap() {
  const [health, engines, printCaps, cncCaps, cfg] = await Promise.all([
    apiJson("/api/v1/health"),
    apiJson("/api/v1/engines"),
    apiJson("/api/v1/printing/capabilities"),
    apiJson("/api/v1/cnc/capabilities"),
    apiJson("/api/v1/config"),
  ]);

  const strip = document.getElementById("engineStatusStrip");
  const e3d = health.capabilities.engines["3d_printing"].available;
  const ecnc = health.capabilities.engines.cnc_machining.available;
  const allOk = health.database_connected && e3d && ecnc;
  strip.innerHTML = `
    <span class="status-dot ${allOk ? "ok" : "warn"}" aria-hidden="true"></span>
    <span>${allOk ? "Quotation Ready" : (ecnc ? "CNC Ready (3D Slicer Offline)" : "Service Check Needed")}</span>
  `;

  const prefs = cfg.effective_config.preferences;
  initPrintingPage(printCaps, prefs);
  initCncPage(cncCaps, prefs);

  const cncMatOpts = Object.entries(engines.materials)
    .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)}</option>`)
    .join("");
  document.getElementById("cmpMaterial").innerHTML = cncMatOpts;
  document.getElementById("cfgCncMaterial").innerHTML = cncMatOpts;

  document.getElementById("cfgPrintMaterial").innerHTML = Object.entries(printCaps.materials)
    .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)}</option>`)
    .join("");
  document.getElementById("cfgPrinterProfile").innerHTML = Object.entries(printCaps.printer_profiles)
    .map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)}</option>`)
    .join("");

  const profOpts = `<option value="">Standard (Unrestricted)</option>` +
    Object.entries(engines.shop_profiles).map(([k, v]) => `<option value="${escapeHtml(k)}">${escapeHtml(v.label)}</option>`).join("");
  document.getElementById("cmpProfile").innerHTML = profOpts;
  document.getElementById("cfgShopProfile").innerHTML = profOpts;
  const cfgMachSel = document.getElementById("cfgCncMachine");
  if (cfgMachSel) {
    const machMap = (cncCaps && cncCaps.machines) || (cfg.effective_config && cfg.effective_config.cnc_machine_profiles) || {};
    cfgMachSel.innerHTML =
      `<option value="">None (Not Evaluated)</option>` +
      Object.entries(machMap)
        .map(([mid, m]) => `<option value="${escapeHtml(mid)}">${escapeHtml(m.machine_name)} (${escapeHtml(m.configuration_status || "")})</option>`)
        .join("");
    cfgMachSel.value = prefs.default_cnc_machine_id || "";
  }

  document.getElementById("cmpMaterial").value = prefs.default_material;
  document.getElementById("cmpQuantity").value = prefs.default_quantity;
  document.getElementById("cmpIntent").value = prefs.default_application_intent;
  document.getElementById("cmpProfile").value = prefs.default_shop_profile || "";

  await refreshProjectDropdowns();
}

const cmpFeedback = document.getElementById("cmpFormFeedback");
bindDropZone({
  dropZone: document.getElementById("cmpDropZone"),
  fileInput: document.getElementById("cmpFileInput"),
  fileInfo: document.getElementById("cmpFileInfo"),
  browseBtn: document.getElementById("cmpBrowseBtn"),
  feedbackEl: cmpFeedback,
  allowedExtensions: ["step", "stp", "stl"],
  wrongFormatMessage: "Unsupported format. Select a .step, .stp, or .stl file.",
  onFileChange: (f) => { state.cmpFile = f; },
});

document.getElementById("cmpForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  hideFeedback(cmpFeedback);
  if (!state.cmpFile) {
    showFeedback(cmpFeedback, "Please upload a STEP, STP, or STL model first.");
    return;
  }
  const qty = parsePositiveIntQuantity(document.getElementById("cmpQuantity").value);
  if (qty === null) {
    showFeedback(cmpFeedback, "Quantity must be a whole number of 1 or more.");
    return;
  }
  const params = new URLSearchParams({
    material: document.getElementById("cmpMaterial").value,
    quantity: String(qty),
    application_intent: document.getElementById("cmpIntent").value,
    mode: document.getElementById("cmpMode").value,
  });
  const prof = document.getElementById("cmpProfile").value;
  if (prof) params.set("shop_profile", prof);
  const pid = document.getElementById("cmpProject").value;
  if (pid) params.set("project_id", pid);

  const fd = new FormData();
  fd.append("file", state.cmpFile);
  const btn = document.getElementById("cmpSubmitBtn");
  const jobCard = document.getElementById("cmpJobCard");
  btn.disabled = true;
  btn.textContent = "Comparing Processes...";
  try {
    const job = await apiJson(`/api/v1/analyses?${params.toString()}`, {
      method: "POST",
      body: fd,
      timeoutMs: 120000,
    });
    if (state.cmpPollTimer) clearInterval(state.cmpPollTimer);
    showCompareJob(job);
    if (job.status === "queued" || job.status === "processing") {
      state.cmpPollTimer = startJobPolling(job.job_id, showCompareJob, showCompareJob, (pollErr) => {
        jobCard.classList.add("hidden");
        showFeedback(cmpFeedback, `Unable to check job status: ${pollErr.message}`);
      });
    }
  } catch (err) {
    if (err.payload && err.payload.job) {
      showCompareJob(err.payload.job);
    } else {
      jobCard.classList.add("hidden");
    }
    showFeedback(cmpFeedback, err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Compare Processes";
  }
});

document.getElementById("refreshHistoryBtn").addEventListener("click", () => { state.historyOffset = 0; loadHistory(); });
document.getElementById("historySearch").addEventListener("input", () => { state.historyOffset = 0; loadHistory(); });
document.getElementById("historyWorkflow").addEventListener("change", () => { state.historyOffset = 0; loadHistory(); });
document.getElementById("historyStatus").addEventListener("change", () => { state.historyOffset = 0; loadHistory(); });
document.getElementById("historyType").addEventListener("change", () => { state.historyOffset = 0; loadHistory(); });
document.getElementById("prevPageBtn").addEventListener("click", () => {
  state.historyOffset = Math.max(0, state.historyOffset - state.historyLimit);
  loadHistory();
});
document.getElementById("nextPageBtn").addEventListener("click", () => {
  state.historyOffset += state.historyLimit;
  loadHistory();
});

document.getElementById("createProjectForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = document.getElementById("newProjectName").value.trim();
  const description = document.getElementById("newProjectDesc").value.trim();
  if (!name) return;
  const created = await apiJson("/api/v1/projects", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, description }),
  });
  document.getElementById("newProjectName").value = "";
  document.getElementById("newProjectDesc").value = "";
  await selectProject(created.project_id);
});

document.getElementById("renameProjectBtn").addEventListener("click", async () => {
  if (!state.selectedProjectId) return;
  const nextName = prompt("New project name:");
  if (!nextName || !nextName.trim()) return;
  await apiJson(`/api/v1/projects/${state.selectedProjectId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: nextName.trim() }),
  });
  await selectProject(state.selectedProjectId);
});

document.getElementById("deleteProjectBtn").addEventListener("click", async () => {
  if (!state.selectedProjectId) return;
  await apiJson(`/api/v1/projects/${state.selectedProjectId}`, { method: "DELETE" });
  state.selectedProjectId = null;
  document.getElementById("projectDetailTitle").textContent = "Select a Project";
  document.getElementById("projectDetailDesc").textContent = "";
  document.getElementById("projectDetailActions").classList.add("hidden");
  document.getElementById("projectCompareBody").innerHTML = "";
  await loadProjects();
});

document.getElementById("configForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const feedback = document.getElementById("configFeedback");
  hideFeedback(feedback);
  const qty = parsePositiveIntQuantity(document.getElementById("cfgQuantity").value);
  if (qty === null) {
    showFeedback(feedback, "Default quantity must be a whole number of 1 or more.");
    return;
  }
  try {
    const cncCostOverrides = {};
    const cncMachineRate = readOptionalNonNegativeNumber("cfgCncMachineRate", "CNC Machine Rate");
    const cncSetupRate = readOptionalNonNegativeNumber("cfgCncSetupRate", "CNC Setup Rate");
    const cncLaborRate = readOptionalNonNegativeNumber("cfgCncLaborRate", "CNC Labor Rate");
    const cncToolingRate = readOptionalNonNegativeNumber("cfgCncToolingRate", "CNC Tooling Cost");
    const cncOverheadPct = readOptionalNonNegativeNumber("cfgCncOverheadPct", "CNC Overhead");
    const cncMarkupPct = readOptionalNonNegativeNumber("cfgCncMarkupPct", "CNC Profit Markup");
    const cncAddCost = readOptionalNonNegativeNumber("cfgCncAdditionalCost", "Additional Process Cost");
    if (cncMachineRate !== null) cncCostOverrides.machine_rate_per_hour = cncMachineRate;
    if (cncSetupRate !== null) cncCostOverrides.setup_rate_per_hour = cncSetupRate;
    if (cncLaborRate !== null) cncCostOverrides.labor_cost_per_part = cncLaborRate;
    if (cncToolingRate !== null) cncCostOverrides.tooling_cost_per_tool = cncToolingRate;
    if (cncOverheadPct !== null) cncCostOverrides.overhead_percent = cncOverheadPct;
    if (cncMarkupPct !== null) cncCostOverrides.profit_margin_percent = cncMarkupPct;
    if (cncAddCost !== null) cncCostOverrides.additional_process_cost_per_part = cncAddCost;

    const cncTimeOverrides = {};
    const cncAddSec = readOptionalNonNegativeNumber("cfgCncAdditionalSec", "Additional Process Time");
    if (cncAddSec !== null) cncTimeOverrides.additional_process_time_per_part_sec = cncAddSec;

    const printingCostOverrides = {};
    const printMachineRate = readOptionalNonNegativeNumber("cfgPrintMachineRate", "3D Printer Rate");
    const printFilamentRate = readOptionalNonNegativeNumber("cfgPrintFilamentRate", "Filament Price");
    const printOverheadPct = readOptionalNonNegativeNumber("cfgPrintOverheadPct", "3D Printing Overhead");
    const printMarkupPct = readOptionalNonNegativeNumber("cfgPrintMarkupPct", "3D Printing Profit Markup");
    if (printMachineRate !== null) printingCostOverrides.machine_rate_per_hour = printMachineRate;
    if (printFilamentRate !== null) printingCostOverrides.filament_price_per_gram = printFilamentRate;
    if (printOverheadPct !== null) printingCostOverrides.overhead_percent = printOverheadPct;
    if (printMarkupPct !== null) printingCostOverrides.profit_margin_percent = printMarkupPct;

    await apiJson("/api/v1/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        default_printing_material: document.getElementById("cfgPrintMaterial").value,
        default_printer_profile: document.getElementById("cfgPrinterProfile").value,
        default_material: document.getElementById("cfgCncMaterial").value,
        default_shop_profile: document.getElementById("cfgShopProfile").value || null,
        default_cnc_machine_id: document.getElementById("cfgCncMachine") ? (document.getElementById("cfgCncMachine").value || null) : null,
        default_quantity: qty,
        cnc_cost_overrides: cncCostOverrides,
        cnc_time_overrides: cncTimeOverrides,
        printing_cost_overrides: printingCostOverrides,
      }),
    });
    showFeedback(feedback, "Settings saved.", false);
    await loadConfigView();
    await bootstrap();
  } catch (err) {
    showFeedback(feedback, err.message);
  }
});

document.getElementById("resetConfigBtn").addEventListener("click", async () => {
  await apiJson("/api/v1/config/reset", { method: "POST" });
  await loadConfigView();
  await bootstrap();
});

bootstrap().catch((err) => {
  document.getElementById("engineStatusStrip").innerHTML =
    `<span class="status-dot err" aria-hidden="true"></span><span>Unavailable: ${escapeHtml(err.message)}</span>`;
});
