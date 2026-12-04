export function fmtSec(sec) {
  if (sec === null || sec === undefined || Number.isNaN(Number(sec))) return "N/A";
  const n = Number(sec);
  if (n < 60) return `${n.toFixed(1)} s`;
  const h = Math.floor(n / 3600);
  const m = Math.floor((n % 3600) / 60);
  const s = Math.round(n % 60);
  if (h > 0) return `${h}h ${m}m`;
  return `${m}m ${s}s`;
}

export function fmtCurrency(val, currency = "INR") {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "N/A";
  const code = currency || "INR";
  const formatted = Number(val).toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return code === "INR" ? `₹${formatted}` : `${code} ${formatted}`;
}

export function fmtInr(val) {
  return fmtCurrency(val, "INR");
}

export function fmtNum(val, decimals = 2) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "N/A";
  return Number(val).toLocaleString("en-US", {
    minimumFractionDigits: 0,
    maximumFractionDigits: decimals,
  });
}

export function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export async function apiJson(url, options = {}) {
  const { timeoutMs = 120000, ...fetchOptions } = options;
  const controller = new AbortController();
  const timeoutId =
    timeoutMs > 0 ? setTimeout(() => controller.abort(), timeoutMs) : null;

  try {
    const res = await fetch(url, {
      ...fetchOptions,
      signal: fetchOptions.signal || controller.signal,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.detail || `Request failed (HTTP ${res.status})`);
      err.payload = data;
      err.status = res.status;
      throw err;
    }
    return data;
  } catch (err) {
    if (err && err.name === "AbortError") {
      throw new Error(
        "Request timed out while analyzing the CAD model. Please try Background Job mode or check the server status."
      );
    }
    throw err;
  } finally {
    if (timeoutId !== null) clearTimeout(timeoutId);
  }
}

export function showFeedback(el, message, isError = true) {
  el.textContent = message;
  el.className = `feedback ${isError ? "feedback-error" : "feedback-ok"}`;
  el.classList.remove("hidden");
}

export function hideFeedback(el) {
  el.classList.add("hidden");
}

export function bindDropZone({
  dropZone,
  fileInput,
  fileInfo,
  browseBtn = null,
  feedbackEl,
  allowedExtensions,
  wrongFormatMessage,
  onFileChange,
}) {
  function validateAndSelect(file) {
    hideFeedback(feedbackEl);
    if (!file) return;
    const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
    if (!allowedExtensions.includes(ext)) {
      showFeedback(feedbackEl, wrongFormatMessage, true);
      fileInfo.classList.add("hidden");
      dropZone.classList.remove("has-file");
      onFileChange(null);
      return;
    }
    if (file.size === 0 || file.size > 25 * 1024 * 1024) {
      showFeedback(feedbackEl, "File must be non-empty and 25 MB or smaller.", true);
      fileInfo.classList.add("hidden");
      dropZone.classList.remove("has-file");
      onFileChange(null);
      return;
    }

    const sizeLabel = file.size >= 1024 * 1024
      ? `${(file.size / (1024 * 1024)).toFixed(2)} MB`
      : `${(file.size / 1024).toFixed(1)} KB`;

    fileInfo.innerHTML = `
      <span class="file-status-dot" aria-hidden="true"></span>
      <span class="file-name">${escapeHtml(file.name)}</span>
      <span class="file-size mono">${sizeLabel}</span>
    `;
    fileInfo.classList.remove("hidden");
    dropZone.classList.add("has-file");
    onFileChange(file);
  }

  dropZone.addEventListener("click", (e) => {
    if (browseBtn && e.target === browseBtn) return;
    fileInput.click();
  });
  if (browseBtn) {
    browseBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      fileInput.click();
    });
  }
  dropZone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  fileInput.addEventListener("change", () => validateAndSelect(fileInput.files[0]));
  dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("dragover");
  });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
  dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("dragover");
    if (e.dataTransfer.files.length) validateAndSelect(e.dataTransfer.files[0]);
  });
}

const STAGE_LABELS = {
  validating_input: "Validating CAD file",
  analyzing_mesh: "Inspecting mesh geometry",
  tessellating_step: "Preparing mesh",
  running_3d_printing_engine: "Slicing & estimating print",
  running_cnc_engine: "Analyzing machining features",
  running_intelligence: "Comparing processes",
  finalizing: "Finalizing quote",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

export function renderJobCard(cardEl, job, stagesOrder, onCancel) {
  if (job.status === "completed") {
    cardEl.classList.add("hidden");
    cardEl.innerHTML = "";
    return;
  }

  cardEl.classList.remove("hidden");
  const statusCls =
    job.status === "failed" || job.status === "cancelled" ? "pill-err" : "pill-warn";

  const done = new Set(job.completed_stages || []);
  const chips = stagesOrder.map((s) => {
    const cls = done.has(s) ? "done" : (job.current_stage === s ? "active" : "");
    return `<span class="stage-chip ${cls}">${escapeHtml(STAGE_LABELS[s] || s)}</span>`;
  }).join("");

  cardEl.innerHTML = `
    <div class="panel-header">
      <div>
        <h2>Preparing Quote &mdash; ${escapeHtml(job.original_filename)}</h2>
        <div class="muted small">Ref <span class="mono">${escapeHtml(job.job_id.slice(0, 8))}</span> &bull; ${escapeHtml(job.file_type)}</div>
      </div>
      <div class="toolbar">
        <span class="pill ${statusCls}">${escapeHtml(job.status)}</span>
        ${job.status === "queued" ? `<button class="btn btn-ghost btn-sm cancel-job-btn" type="button">Cancel</button>` : ""}
      </div>
    </div>
    <div class="stage-strip">${chips}</div>
    ${job.error_detail ? `<div class="feedback feedback-error" style="margin-top:12px;">${escapeHtml(job.error_detail)}</div>` : ""}
  `;

  const cancelBtn = cardEl.querySelector(".cancel-job-btn");
  if (cancelBtn && onCancel) {
    cancelBtn.addEventListener("click", () => onCancel(job.job_id));
  }
}

export function renderInFlightCard(cardEl, title, subtitle = "Analyzing CAD geometry and calculating quote...") {
  cardEl.classList.remove("hidden");
  cardEl.innerHTML = `
    <div class="panel-header">
      <div>
        <h2>${escapeHtml(title)}</h2>
        <div class="muted small">${escapeHtml(subtitle)}</div>
      </div>
      <span class="pill pill-warn">Processing</span>
    </div>
  `;
}

export function startJobPolling(jobId, onTick, onDone, onError = null) {
  let failures = 0;
  const timer = setInterval(async () => {
    try {
      const job = await apiJson(`/api/v1/jobs/${jobId}`, { timeoutMs: 15000 });
      failures = 0;
      onTick(job);
      if (job.status === "completed" || job.status === "failed" || job.status === "cancelled") {
        clearInterval(timer);
        onDone(job);
      }
    } catch (err) {
      failures += 1;
      if (failures >= 3) {
        clearInterval(timer);
        if (onError) onError(err);
      }
    }
  }, 400);
  return timer;
}

export function renderMetricBoxes(items) {
  return items
    .map(([label, val, mono = true]) => `
      <div class="spec-item">
        <div class="spec-label">${label}</div>
        <div class="spec-val ${mono ? "mono" : ""}">${val}</div>
      </div>
    `)
    .join("");
}

export function renderLedgerRows(rows) {
  return rows
    .map(([label, val, emphasis = ""]) => `
      <div class="ledger-row ${emphasis}">
        <span class="ledger-label">${label}</span>
        <span class="ledger-val mono">${val}</span>
      </div>
    `)
    .join("");
}

export function renderNotesAccordion(warnings = [], limitations = [], errors = [], open = false) {
  const total = errors.length + warnings.length + limitations.length;
  const rows = [
    ...errors.map((e) => `<li class="note-err"><strong>Error:</strong> ${escapeHtml(e)}</li>`),
    ...warnings.map((w) => `<li class="note-warn"><strong>Warning:</strong> ${escapeHtml(w)}</li>`),
    ...limitations.map((l) => `<li class="note-lim"><strong>Note:</strong> ${escapeHtml(l)}</li>`),
  ].join("");

  return `
    <details class="accordion" ${open ? "open" : ""}>
      <summary class="accordion-trigger">
        <span>Warnings &amp; Estimation Limitations</span>
        <span class="accordion-meta">
          ${total > 0 ? `<span class="tag">${total}</span>` : `<span class="muted small">None</span>`}
          <span class="chevron" aria-hidden="true"></span>
        </span>
      </summary>
      <div class="accordion-body">
        <ul class="notes-list">${rows || `<li class="muted">No warnings or limitations reported.</li>`}</ul>
      </div>
    </details>
  `;
}

export function renderNotesPanel(warnings = [], limitations = [], errors = []) {
  return renderNotesAccordion(warnings, limitations, errors, false);
}

export function renderTransparencySection(transparency, fallbackStatement = "") {
  const statement = (transparency && transparency.basis_statement) || fallbackStatement;
  const how = (transparency && transparency.how_calculated) || null;
  const title = (how && how.title) || "How this estimate was calculated";
  const assumptions = (how && Array.isArray(how.assumptions) && how.assumptions) || [];

  if (!statement && assumptions.length === 0) return "";

  return `
    <div class="quote-transparency">
      ${statement ? `<p class="transparency-basis">${escapeHtml(statement)}</p>` : ""}
      ${
        assumptions.length
          ? `
            <details class="how-calculated">
              <summary>${escapeHtml(title)}</summary>
              <ul>${assumptions.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>
            </details>
          `
          : ""
      }
    </div>
  `;
}

export function renderValidationNotice(validation) {
  if (!validation || validation.valid || !Array.isArray(validation.issues) || !validation.issues.length) {
    return "";
  }
  return `
    <div class="quote-warning-banner">
      <strong>Estimate Consistency Check (${validation.issues.length})</strong>
      <ul>${validation.issues.map((issue) => `<li>${escapeHtml(issue)}</li>`).join("")}</ul>
    </div>
  `;
}

export function parsePositiveIntQuantity(rawValue) {
  const trimmed = String(rawValue ?? "").trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const n = Number.parseInt(trimmed, 10);
  if (!Number.isInteger(n) || n < 1) return null;
  return n;
}
