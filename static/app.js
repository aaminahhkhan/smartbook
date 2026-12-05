// SmartBook v2 — Clean Guided Workflow Client

const state = {
  sessionId: null,
  filename: "",
  pageCount: 0,
  currentPage: 1,
  zoom: 1.35,
  rules: [],
  markedPages: [],
  warnings: [],
  counts: { total: 0, confirmed: 0, needs_review: 0, unlocated: 0 },
  ruleFilter: "all",
  activeTab: "upload",
  pendingRegion: null, // { page, x0, y0, x1, y1 }
  isDrawing: false,
  drawStart: null,
  deferredInstallPrompt: null,
  queuedSyllabusImages: [], // { id, file, url }
  pasteCounter: 0,
};

// DOM references
const el = {
  installPwaBtn: document.getElementById("installPwaBtn"),
  stepInd1: document.getElementById("stepInd1"),
  stepInd2: document.getElementById("stepInd2"),
  stepInd3: document.getElementById("stepInd3"),

  step1Card: document.getElementById("step1Card"),
  step2Card: document.getElementById("step2Card"),
  step3Card: document.getElementById("step3Card"),

  bookInfoBox: document.getElementById("bookInfoBox"),
  bookName: document.getElementById("bookName"),
  bookTypeBadge: document.getElementById("bookTypeBadge"),
  bookPages: document.getElementById("bookPages"),
  downloadOriginalLink: document.getElementById("downloadOriginalLink"),
  changeBookBtn: document.getElementById("changeBookBtn"),
  bookPickerBody: document.getElementById("bookPickerBody"),

  uploadDropzone: document.getElementById("uploadDropzone"),
  pdfInput: document.getElementById("pdfInput"),
  bookUrlInput: document.getElementById("bookUrlInput"),
  loadBookUrlBtn: document.getElementById("loadBookUrlBtn"),
  bookDownloadProgressWrap: document.getElementById("bookDownloadProgressWrap"),
  bookDownloadProgressBar: document.getElementById("bookDownloadProgressBar"),
  bookDownloadProgressText: document.getElementById("bookDownloadProgressText"),
  bookUrlError: document.getElementById("bookUrlError"),
  savedBooksSection: document.getElementById("savedBooksSection"),
  savedBooksList: document.getElementById("savedBooksList"),
  loadSampleBtn: document.getElementById("loadSampleBtn"),

  step2LockedHint: document.getElementById("step2LockedHint"),
  step2Body: document.getElementById("step2Body"),
  step3LockedHint: document.getElementById("step3LockedHint"),
  step3Body: document.getElementById("step3Body"),

  tabButtons: document.querySelectorAll(".tab-btn"),
  tabUpload: document.getElementById("tabUpload"),
  tabText: document.getElementById("tabText"),
  tabManual: document.getElementById("tabManual"),

  uploadSyllabusFieldset: document.getElementById("uploadSyllabusFieldset"),
  uploadSyllabusAction: document.getElementById("uploadSyllabusAction"),
  syllabusAiMode: document.getElementById("syllabusAiMode"),
  aiProviderSection: document.getElementById("aiProviderSection"),
  syllabusAiProvider: document.getElementById("syllabusAiProvider"),
  geminiKeyWrap: document.getElementById("geminiKeyWrap"),
  geminiApiKey: document.getElementById("geminiApiKey"),
  geminiKeyHint: document.getElementById("geminiKeyHint"),
  ollamaConfigWrap: document.getElementById("ollamaConfigWrap"),
  ollamaModel: document.getElementById("ollamaModel"),
  ollamaUrl: document.getElementById("ollamaUrl"),
  syllabusDropzone: document.getElementById("syllabusDropzone"),
  syllabusFileInput: document.getElementById("syllabusFileInput"),
  pasteClipboardBtn: document.getElementById("pasteClipboardBtn"),
  syllabusImagesTray: document.getElementById("syllabusImagesTray"),
  queuedImagesCount: document.getElementById("queuedImagesCount"),
  queuedImagesList: document.getElementById("queuedImagesList"),
  clearQueuedImagesBtn: document.getElementById("clearQueuedImagesBtn"),
  processQueuedImagesBtn: document.getElementById("processQueuedImagesBtn"),
  syllabusUrlInput: document.getElementById("syllabusUrlInput"),
  loadSyllabusUrlBtn: document.getElementById("loadSyllabusUrlBtn"),

  textSyllabusFieldset: document.getElementById("textSyllabusFieldset"),
  textSyllabusAction: document.getElementById("textSyllabusAction"),
  textRulesInput: document.getElementById("textRulesInput"),
  parseTextBtn: document.getElementById("parseTextBtn"),

  ruleForm: document.getElementById("ruleForm"),
  ruleFieldset: document.getElementById("ruleFieldset"),
  ruleMode: document.getElementById("ruleMode"),
  modePageRange: document.getElementById("modePageRange"),
  modeChapter: document.getElementById("modeChapter"),
  modeSelectedPages: document.getElementById("modeSelectedPages"),
  modeRegion: document.getElementById("modeRegion"),

  rangeStart: document.getElementById("rangeStart"),
  rangeEnd: document.getElementById("rangeEnd"),
  rangeLabel: document.getElementById("rangeLabel"),
  chapterName: document.getElementById("chapterName"),
  chapterStart: document.getElementById("chapterStart"),
  chapterEnd: document.getElementById("chapterEnd"),
  chapterBanner: document.getElementById("chapterBanner"),
  selectedPagesInput: document.getElementById("selectedPagesInput"),
  selectedPagesLabel: document.getElementById("selectedPagesLabel"),
  regionPageNum: document.getElementById("regionPageNum"),
  regionCoordsDisplay: document.getElementById("regionCoordsDisplay"),
  regionLabel: document.getElementById("regionLabel"),

  markStyleWrapper: document.getElementById("markStyleWrapper"),
  opacitySlider: document.getElementById("opacitySlider"),
  opacityVal: document.getElementById("opacityVal"),
  thicknessSlider: document.getElementById("thicknessSlider"),
  thicknessVal: document.getElementById("thicknessVal"),

  syllabusProgressWrap: document.getElementById("syllabusProgressWrap"),
  syllabusProgressBar: document.getElementById("syllabusProgressBar"),
  syllabusProgressText: document.getElementById("syllabusProgressText"),
  ruleError: document.getElementById("ruleError"),
  warningsBox: document.getElementById("warningsBox"),
  warningsList: document.getElementById("warningsList"),

  rulesReviewSection: document.getElementById("rulesReviewSection"),
  rulesCount: document.getElementById("rulesCount"),
  markedPagesCount: document.getElementById("markedPagesCount"),
  filterPills: document.querySelectorAll(".filter-pill"),
  countAll: document.getElementById("countAll"),
  countConfirmed: document.getElementById("countConfirmed"),
  countReview: document.getElementById("countReview"),
  approveAllBtn: document.getElementById("approveAllBtn"),
  exportJsonLink: document.getElementById("exportJsonLink"),
  importJsonBtn: document.getElementById("importJsonBtn"),
  importJsonInput: document.getElementById("importJsonInput"),
  rulesList: document.getElementById("rulesList"),

  includeReviewToggle: document.getElementById("includeReviewToggle"),
  flattenToggle: document.getElementById("flattenToggle"),
  exportBtn: document.getElementById("exportBtn"),
  downloadReportTopBtn: document.getElementById("downloadReportTopBtn"),
  exportProgressWrap: document.getElementById("exportProgressWrap"),
  exportProgressBar: document.getElementById("exportProgressBar"),
  exportProgressText: document.getElementById("exportProgressText"),
  exportResultBox: document.getElementById("exportResultBox"),
  exportSummaryText: document.getElementById("exportSummaryText"),
  originalVerifiedText: document.getElementById("originalVerifiedText"),
  downloadMarkedBtn: document.getElementById("downloadMarkedBtn"),
  downloadReportAfterExport: document.getElementById("downloadReportAfterExport"),
  downloadOriginalAfterExport: document.getElementById("downloadOriginalAfterExport"),
  markLogCount: document.getElementById("markLogCount"),
  markLogList: document.getElementById("markLogList"),
  exportError: document.getElementById("exportError"),

  viewerToolbar: document.getElementById("viewerToolbar"),
  prevPageBtn: document.getElementById("prevPageBtn"),
  nextPageBtn: document.getElementById("nextPageBtn"),
  pageJumpInput: document.getElementById("pageJumpInput"),
  totalPagesText: document.getElementById("totalPagesText"),
  pageStatusBadge: document.getElementById("pageStatusBadge"),
  zoomOutBtn: document.getElementById("zoomOutBtn"),
  zoomInBtn: document.getElementById("zoomInBtn"),
  zoomText: document.getElementById("zoomText"),
  markedJumpBar: document.getElementById("markedJumpBar"),
  prevMarkedBtn: document.getElementById("prevMarkedBtn"),
  nextMarkedBtn: document.getElementById("nextMarkedBtn"),
  markedPageChips: document.getElementById("markedPageChips"),
  emptyViewer: document.getElementById("emptyViewer"),
  pageStage: document.getElementById("pageStage"),
  pageImage: document.getElementById("pageImage"),
  regionSelectionBox: document.getElementById("regionSelectionBox"),
  pageLoadingSpinner: document.getElementById("pageLoadingSpinner"),
};

// --- PWA Registration & Install Prompt ---
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  state.deferredInstallPrompt = event;
  el.installPwaBtn?.classList.remove("hidden");
});

el.installPwaBtn?.addEventListener("click", async () => {
  if (!state.deferredInstallPrompt) return;
  state.deferredInstallPrompt.prompt();
  await state.deferredInstallPrompt.userChoice;
  state.deferredInstallPrompt = null;
  el.installPwaBtn.classList.add("hidden");
});

// --- Helpers ---
function showError(targetEl, message) {
  if (!targetEl) return;
  if (!message) {
    targetEl.classList.add("hidden");
    targetEl.textContent = "";
  } else {
    targetEl.textContent = message;
    targetEl.classList.remove("hidden");
  }
}

function friendlyErrorMessage(err, fallback) {
  const msg = err?.message ? String(err.message) : "";
  if (
    err instanceof TypeError ||
    /failed to fetch|networkerror|load failed|network request failed/i.test(msg)
  ) {
    return "Could not reach the SmartBook server. Make sure SmartBook is running, then try again.";
  }
  return msg || fallback;
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function getSelectedMarkStyle() {
  const checked = document.querySelector('input[name="markStyle"]:checked');
  return checked ? checked.value : "cross";
}

function clearPendingRegion() {
  state.pendingRegion = null;
  el.regionSelectionBox?.classList.add("hidden");
  if (el.regionCoordsDisplay) {
    el.regionCoordsDisplay.textContent = "No area selected yet — drag on preview.";
  }
}

function updateFlowUI() {
  const hasBook = Boolean(state.sessionId);
  const hasRules = state.rules.length > 0;

  // Top progress stepper
  if (el.stepInd1) {
    el.stepInd1.className = `step-pill ${hasBook ? "done" : "active"}`;
  }
  if (el.stepInd2) {
    el.stepInd2.className = `step-pill ${hasRules ? "done" : hasBook ? "active" : ""}`.trim();
  }
  if (el.stepInd3) {
    el.stepInd3.className = `step-pill ${hasRules ? "active" : ""}`.trim();
  }

  // Step 2 unlock
  el.step2Card?.classList.toggle("card-locked", !hasBook);
  el.step2LockedHint?.classList.toggle("hidden", hasBook);
  el.step2Body?.classList.toggle("hidden", !hasBook);

  // Rules list section
  el.rulesReviewSection?.classList.toggle("hidden", !hasRules);

  // Step 3 unlock
  const step3Ready = hasBook && hasRules;
  el.step3Card?.classList.toggle("card-locked", !step3Ready);
  el.step3LockedHint?.classList.toggle("hidden", step3Ready);
  el.step3Body?.classList.toggle("hidden", !step3Ready);

  // Viewer toolbar
  el.viewerToolbar?.classList.toggle("hidden", !hasBook);
}

function switchTab(tabName) {
  state.activeTab = tabName;
  el.tabButtons.forEach((btn) => {
    const active = btn.dataset.tab === tabName;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  el.tabUpload.classList.toggle("hidden", tabName !== "upload");
  el.tabText.classList.toggle("hidden", tabName !== "text");
  el.tabManual.classList.toggle("hidden", tabName !== "manual");
  updateModeVisibility();
}

el.tabButtons.forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

function updateModeVisibility() {
  const mode = el.ruleMode.value;
  el.modePageRange.classList.toggle("hidden", mode !== "page_range");
  el.modeChapter.classList.toggle("hidden", mode !== "chapter");
  el.modeSelectedPages.classList.toggle("hidden", mode !== "selected_pages");
  el.modeRegion.classList.toggle("hidden", mode !== "region");

  const drawActive = state.activeTab === "manual" && mode === "region" && Boolean(state.sessionId);
  el.pageStage.classList.toggle("draw-mode", drawActive);
  if (!drawActive) {
    clearPendingRegion();
  } else {
    el.regionPageNum.textContent = String(state.currentPage);
  }

  const usingBanner = mode === "chapter" && el.chapterBanner.checked;
  el.markStyleWrapper.classList.toggle("hidden", usingBanner);
}

function applySessionState(data) {
  state.rules = data.rules || [];
  state.markedPages = data.marked_pages || [];
  state.warnings = data.warnings || [];
  state.counts = data.counts || {
    total: state.rules.length,
    confirmed: state.rules.filter((r) => r.confidence === "confirmed").length,
    needs_review: state.rules.filter((r) => r.confidence === "needs_review").length,
    unlocated: state.rules.filter((r) => !r.matched_pages?.length && !r.matched_regions?.length).length,
  };
  updateFlowUI();
  renderWarnings();
  renderRulesList();
  updateViewerControls();
}

function renderWarnings() {
  if (!state.warnings || state.warnings.length === 0) {
    el.warningsBox.classList.add("hidden");
    el.warningsList.innerHTML = "";
    return;
  }
  el.warningsList.innerHTML = "";
  state.warnings.forEach((w) => {
    const li = document.createElement("li");
    li.textContent = w;
    el.warningsList.appendChild(li);
  });
  el.warningsBox.classList.remove("hidden");
}

// --- Book Upload, URL Import & Sample Loading ---
async function handleBookLoaded(data) {
  state.sessionId = data.session_id;
  state.filename = data.filename;
  state.pageCount = data.page_count;
  state.currentPage = 1;
  clearPendingRegion();
  clearQueuedImages();

  el.bookName.textContent = data.filename;
  el.bookTypeBadge.textContent = data.has_text_layer ? "Digital PDF" : "Scanned PDF";
  el.bookPages.textContent = `${data.page_count} page${data.page_count === 1 ? "" : "s"}`;
  el.downloadOriginalLink.href = `/api/books/${state.sessionId}/original`;
  el.bookInfoBox.classList.remove("hidden");
  el.bookPickerBody?.classList.add("hidden");
  if (el.changeBookBtn) el.changeBookBtn.textContent = "Change";

  const maxPage = String(data.page_count);
  [el.rangeStart, el.rangeEnd, el.chapterStart, el.chapterEnd, el.pageJumpInput].forEach((inp) => {
    inp.max = maxPage;
  });
  el.rangeStart.value = String(Math.min(10, data.page_count));
  el.rangeEnd.value = String(Math.min(20, data.page_count));
  el.chapterStart.value = String(Math.min(10, data.page_count));
  el.chapterEnd.value = String(Math.min(20, data.page_count));

  el.uploadSyllabusFieldset.disabled = false;
  el.textSyllabusFieldset.disabled = false;
  el.ruleFieldset.disabled = false;
  el.importJsonBtn.disabled = false;

  el.exportJsonLink.href = `/api/books/${state.sessionId}/rules/export-json`;
  el.downloadReportTopBtn.href = `/api/books/${state.sessionId}/report?format=html`;

  el.totalPagesText.textContent = maxPage;
  el.pageJumpInput.disabled = false;
  el.zoomOutBtn.disabled = false;
  el.zoomInBtn.disabled = false;
  el.emptyViewer.classList.add("hidden");
  el.pageStage.classList.remove("hidden");
  el.exportResultBox.classList.add("hidden");
  showError(el.bookUrlError, "");
  showError(el.ruleError, "");
  showError(el.exportError, "");

  updateModeVisibility();
  applySessionState(data);
  loadSavedBooks();
  await loadPagePreview(1);
}

function formatSavedSize(bytes) {
  if (!bytes || bytes < 1024 * 1024) {
    return `${Math.max(1, Math.round((bytes || 0) / 1024))} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function renderSavedBooksList(books) {
  if (!el.savedBooksSection || !el.savedBooksList) return;
  if (!books || books.length === 0) {
    el.savedBooksSection.classList.add("hidden");
    el.savedBooksList.innerHTML = "";
    return;
  }
  el.savedBooksList.innerHTML = "";
  books.forEach((b) => {
    const li = document.createElement("li");
    li.className = "saved-book-item";
    const linkBadge = b.from_link ? `<span class="saved-book-badge">Saved link</span>` : "";
    li.innerHTML = `
      <button type="button" class="saved-book-open" title="Open ${escapeHtml(b.filename)}">
        <span class="saved-book-name">${escapeHtml(b.filename)}</span>
        <span class="saved-book-meta">
          <span>${b.page_count}p · ${formatSavedSize(b.size_bytes)}</span>
          ${linkBadge}
        </span>
      </button>
      <button type="button" class="icon-btn icon-btn-danger" title="Remove saved copy">✕</button>
    `;
    const openBtn = li.querySelector(".saved-book-open");
    const delBtn = li.querySelector(".icon-btn-danger");

    openBtn.addEventListener("click", async () => {
      showError(el.bookUrlError, "");
      openBtn.disabled = true;
      try {
        const res = await fetch(`/api/books/saved/${encodeURIComponent(b.book_id)}/open`, {
          method: "POST",
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Could not open saved book.");
        await handleBookLoaded(data);
      } catch (err) {
        showError(el.bookUrlError, friendlyErrorMessage(err, "Could not open saved book."));
      } finally {
        openBtn.disabled = false;
      }
    });

    delBtn.addEventListener("click", async () => {
      delBtn.disabled = true;
      try {
        const res = await fetch(`/api/books/saved/${encodeURIComponent(b.book_id)}`, {
          method: "DELETE",
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Could not remove saved book.");
        renderSavedBooksList(data.books || []);
      } catch (err) {
        showError(el.bookUrlError, friendlyErrorMessage(err, "Could not remove saved book."));
      } finally {
        delBtn.disabled = false;
      }
    });

    el.savedBooksList.appendChild(li);
  });
  el.savedBooksSection.classList.remove("hidden");
}

async function loadSavedBooks() {
  if (!el.savedBooksSection || !el.savedBooksList) return;
  try {
    const res = await fetch("/api/books/saved");
    if (!res.ok) return;
    const data = await res.json();
    renderSavedBooksList(data.books || []);
  } catch {
    // Ignore background library list failures when server is still starting.
  }
}

el.changeBookBtn?.addEventListener("click", () => {
  if (!el.bookPickerBody) return;
  const nowHidden = el.bookPickerBody.classList.toggle("hidden");
  el.changeBookBtn.textContent = nowHidden ? "Change" : "Close";
});

async function uploadPdfFile(file) {
  if (!file) return;
  showError(el.bookUrlError, "");
  showError(el.ruleError, "");
  const formData = new FormData();
  formData.append("file", file);

  el.loadSampleBtn.disabled = true;
  try {
    const res = await fetch("/api/books/upload", { method: "POST", body: formData });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to upload PDF.");
    await handleBookLoaded(data);
  } catch (err) {
    showError(el.bookUrlError, friendlyErrorMessage(err, "Could not upload PDF."));
  } finally {
    el.loadSampleBtn.disabled = false;
    el.pdfInput.value = "";
  }
}

el.pdfInput.addEventListener("change", (e) => {
  if (e.target.files && e.target.files[0]) {
    uploadPdfFile(e.target.files[0]);
  }
});

function wireDropzone(dropEl, handler, allowMultiple = false) {
  ["dragenter", "dragover"].forEach((evt) => {
    dropEl.addEventListener(evt, (e) => {
      e.preventDefault();
      dropEl.classList.add("dragover");
    });
  });
  ["dragleave", "drop"].forEach((evt) => {
    dropEl.addEventListener(evt, (e) => {
      e.preventDefault();
      dropEl.classList.remove("dragover");
    });
  });
  dropEl.addEventListener("drop", (e) => {
    const files = e.dataTransfer?.files;
    if (!files || files.length === 0) return;
    if (allowMultiple) {
      handler(files);
    } else {
      handler(files[0]);
    }
  });
}

wireDropzone(el.uploadDropzone, uploadPdfFile, false);
wireDropzone(el.syllabusDropzone, handleSyllabusFiles, true);

el.loadSampleBtn.addEventListener("click", async () => {
  showError(el.bookUrlError, "");
  el.loadSampleBtn.disabled = true;
  el.loadSampleBtn.textContent = "Opening sample book...";
  try {
    const res = await fetch("/api/books/sample", { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to load sample book.");
    await handleBookLoaded(data);
  } catch (err) {
    showError(el.bookUrlError, friendlyErrorMessage(err, "Could not load sample book."));
  } finally {
    el.loadSampleBtn.disabled = false;
    el.loadSampleBtn.textContent = "Try with a 25-page sample book";
  }
});

async function loadBookFromUrl() {
  const url = el.bookUrlInput.value.trim();
  if (!url) {
    showError(el.bookUrlError, "Paste a Google Drive or direct PDF link first.");
    return;
  }
  showError(el.bookUrlError, "");
  el.loadBookUrlBtn.disabled = true;
  el.bookUrlInput.disabled = true;
  el.loadSampleBtn.disabled = true;
  el.loadBookUrlBtn.textContent = "Loading...";
  el.bookDownloadProgressWrap.classList.remove("hidden");
  el.bookDownloadProgressBar.classList.add("indeterminate");
  el.bookDownloadProgressBar.style.width = "";
  el.bookDownloadProgressText.textContent = "Connecting to link...";

  try {
    const startRes = await fetch("/api/books/from-url/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    const startData = await startRes.json();
    if (!startRes.ok) throw new Error(startData.detail || "Could not load PDF from that link.");

    while (true) {
      const statusRes = await fetch(`/api/books/downloads/${encodeURIComponent(startData.job_id)}`);
      const jobData = await statusRes.json();
      if (!statusRes.ok) throw new Error(jobData.detail || "Download failed.");

      if (jobData.total_bytes && jobData.total_bytes > 0) {
        const pct = Math.round((jobData.downloaded_bytes / jobData.total_bytes) * 100);
        el.bookDownloadProgressBar.classList.remove("indeterminate");
        el.bookDownloadProgressBar.style.width = `${Math.max(5, Math.min(100, pct))}%`;
      } else {
        el.bookDownloadProgressBar.classList.add("indeterminate");
      }
      el.bookDownloadProgressText.textContent = jobData.message || "Downloading...";

      if (jobData.status === "done") {
        el.bookDownloadProgressBar.classList.remove("indeterminate");
        el.bookDownloadProgressBar.style.width = "100%";
        el.bookDownloadProgressText.textContent = "Opening PDF...";
        await handleBookLoaded(jobData.book);
        el.bookUrlInput.value = "";
        break;
      }
      if (jobData.status === "error") {
        throw new Error(jobData.error || "Could not load PDF from that link.");
      }
      await new Promise((r) => setTimeout(r, 250));
    }
  } catch (err) {
    showError(el.bookUrlError, friendlyErrorMessage(err, "Could not load PDF from that link."));
  } finally {
    el.bookDownloadProgressWrap.classList.add("hidden");
    el.bookDownloadProgressBar.classList.remove("indeterminate");
    el.loadBookUrlBtn.disabled = false;
    el.bookUrlInput.disabled = false;
    el.loadSampleBtn.disabled = false;
    el.loadBookUrlBtn.textContent = "Load";
  }
}

el.loadBookUrlBtn.addEventListener("click", loadBookFromUrl);
el.bookUrlInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    loadBookFromUrl();
  }
});

// --- Syllabus Upload, URL & Typed Text Polling ---
async function pollSyllabusJob(jobId) {
  el.syllabusProgressWrap.classList.remove("hidden");
  el.syllabusProgressBar.style.width = "6%";
  el.syllabusProgressText.textContent = "Starting...";

  while (true) {
    const res = await fetch(`/api/books/${state.sessionId}/jobs/${jobId}`);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Job failed.");

    if (data.total && data.total > 0) {
      const pct = Math.round((data.current / data.total) * 100);
      el.syllabusProgressBar.classList.remove("indeterminate");
      el.syllabusProgressBar.style.width = `${Math.max(8, Math.min(100, pct))}%`;
    } else {
      el.syllabusProgressBar.classList.add("indeterminate");
      el.syllabusProgressBar.style.width = "";
    }
    el.syllabusProgressText.textContent = data.message || "Working...";

    if (data.status === "done") {
      el.syllabusProgressBar.classList.remove("indeterminate");
      el.syllabusProgressWrap.classList.add("hidden");
      applySessionState(data);
      const firstMarked = data.marked_pages?.[0];
      await loadPagePreview(firstMarked || state.currentPage);
      return;
    }
    if (data.status === "error") {
      el.syllabusProgressBar.classList.remove("indeterminate");
      throw new Error(data.error || "Could not process syllabus.");
    }
    await new Promise((r) => setTimeout(r, 350));
  }
}

// --- Free AI Reader Settings (saved locally in browser) ---
function initAiSettings() {
  try {
    const savedMode = localStorage.getItem("smartbook_ai_mode");
    const savedProv = localStorage.getItem("smartbook_ai_provider");
    const savedKey = localStorage.getItem("smartbook_gemini_key");
    const savedModel = localStorage.getItem("smartbook_ollama_model");
    const savedUrl = localStorage.getItem("smartbook_ollama_url");
    if (savedMode && el.syllabusAiMode) el.syllabusAiMode.value = savedMode;
    if (savedProv && el.syllabusAiProvider) el.syllabusAiProvider.value = savedProv;
    if (savedKey && el.geminiApiKey) el.geminiApiKey.value = savedKey;
    if (savedModel && el.ollamaModel) el.ollamaModel.value = savedModel;
    if (savedUrl && el.ollamaUrl) el.ollamaUrl.value = savedUrl;
  } catch {
    // Ignore storage quota / private mode issues.
  }
  syncAiVisibility();
  fetch("/api/health")
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (data?.gemini_env_configured && el.geminiKeyHint) {
        el.geminiKeyHint.textContent = "Server Gemini key is active (or paste your own free key above).";
      }
    })
    .catch(() => {});
}

function syncAiVisibility() {
  const mode = el.syllabusAiMode?.value || "auto";
  const prov = el.syllabusAiProvider?.value || "gemini";
  el.aiProviderSection?.classList.toggle("hidden", mode === "offline");
  el.geminiKeyWrap?.classList.toggle("hidden", prov !== "gemini");
  el.ollamaConfigWrap?.classList.toggle("hidden", prov !== "ollama");
}

function persistAiSettings() {
  syncAiVisibility();
  try {
    if (el.syllabusAiMode) localStorage.setItem("smartbook_ai_mode", el.syllabusAiMode.value);
    if (el.syllabusAiProvider) localStorage.setItem("smartbook_ai_provider", el.syllabusAiProvider.value);
    if (el.geminiApiKey) localStorage.setItem("smartbook_gemini_key", el.geminiApiKey.value.trim());
    if (el.ollamaModel) localStorage.setItem("smartbook_ollama_model", el.ollamaModel.value.trim());
    if (el.ollamaUrl) localStorage.setItem("smartbook_ollama_url", el.ollamaUrl.value.trim());
  } catch {
    // Ignore storage quota / private mode issues.
  }
}

function getAiPayload() {
  const prov = el.syllabusAiProvider?.value || "gemini";
  return {
    ai_mode: el.syllabusAiMode?.value || "auto",
    ai_provider: prov,
    ai_api_key: prov === "gemini" ? (el.geminiApiKey?.value || "").trim() : "",
    ai_model: prov === "ollama" ? (el.ollamaModel?.value || "").trim() : "",
    ai_base_url: prov === "ollama" ? (el.ollamaUrl?.value || "http://127.0.0.1:11434").trim() : "http://127.0.0.1:11434",
  };
}

[el.syllabusAiMode, el.syllabusAiProvider].forEach((node) => {
  node?.addEventListener("change", persistAiSettings);
});
[el.geminiApiKey, el.ollamaModel, el.ollamaUrl].forEach((node) => {
  node?.addEventListener("input", persistAiSettings);
});

const MAX_QUEUED_IMAGES = 20;

function isImageFile(file) {
  if (!file) return false;
  if (file.type && file.type.toLowerCase().startsWith("image/")) return true;
  return /\.(png|jpe?g|webp|bmp|tiff?)$/i.test(file.name || "");
}

function flashPasteTarget() {
  [el.syllabusDropzone, el.syllabusImagesTray].forEach((node) => {
    if (!node) return;
    node.classList.remove("paste-flash");
    void node.offsetWidth;
    node.classList.add("paste-flash");
    setTimeout(() => node.classList.remove("paste-flash"), 700);
  });
}

function clearQueuedImages() {
  state.queuedSyllabusImages.forEach((item) => {
    if (item.url) URL.revokeObjectURL(item.url);
  });
  state.queuedSyllabusImages = [];
  renderQueuedImages();
}

function moveQueuedImage(index, delta) {
  const next = index + delta;
  if (next < 0 || next >= state.queuedSyllabusImages.length) return;
  const arr = state.queuedSyllabusImages;
  [arr[index], arr[next]] = [arr[next], arr[index]];
  renderQueuedImages();
}

function removeQueuedImage(index) {
  const [removed] = state.queuedSyllabusImages.splice(index, 1);
  if (removed?.url) URL.revokeObjectURL(removed.url);
  renderQueuedImages();
}

function renderQueuedImages() {
  if (!el.syllabusImagesTray || !el.queuedImagesList || !el.queuedImagesCount) return;
  const count = state.queuedSyllabusImages.length;
  el.queuedImagesCount.textContent = String(count);
  el.syllabusImagesTray.classList.toggle("hidden", count === 0);
  if (el.processQueuedImagesBtn) {
    el.processQueuedImagesBtn.textContent =
      count === 1 ? "Read & Mark 1 Image" : `Read & Mark ${count} Images`;
  }
  el.queuedImagesList.innerHTML = "";

  state.queuedSyllabusImages.forEach((item, idx) => {
    const card = document.createElement("div");
    card.className = "queued-image-card";
    card.title = item.file.name || `Page ${idx + 1}`;
    card.innerHTML = `
      <span class="queued-image-num">${idx + 1}</span>
      <img class="queued-image-thumb" src="${item.url}" alt="Syllabus page ${idx + 1}" />
      <div class="queued-image-bar">
        <button type="button" class="queued-image-btn" data-act="left" title="Move left" ${idx === 0 ? "disabled" : ""}>←</button>
        <button type="button" class="queued-image-btn" data-act="right" title="Move right" ${idx === count - 1 ? "disabled" : ""}>→</button>
        <button type="button" class="queued-image-btn remove" data-act="remove" title="Remove">✕</button>
      </div>
    `;
    card.querySelector('[data-act="left"]')?.addEventListener("click", () => moveQueuedImage(idx, -1));
    card.querySelector('[data-act="right"]')?.addEventListener("click", () => moveQueuedImage(idx, 1));
    card.querySelector('[data-act="remove"]')?.addEventListener("click", () => removeQueuedImage(idx));
    el.queuedImagesList.appendChild(card);
  });
}

function handleSyllabusFiles(fileList) {
  if (!state.sessionId || !fileList) return;
  const files = Array.from(fileList);
  if (files.length === 0) return;

  showError(el.ruleError, "");
  const imgs = files.filter(isImageFile);
  const others = files.filter((f) => !isImageFile(f));

  if (
    others.length > 0 &&
    (imgs.length > 0 || others.length > 1 || state.queuedSyllabusImages.length > 0)
  ) {
    showError(
      el.ruleError,
      "Upload either one PDF/text file, or multiple syllabus images."
    );
    return;
  }

  if (others.length === 1) {
    uploadSyllabusFile(others[0]);
    return;
  }

  if (state.queuedSyllabusImages.length + imgs.length > MAX_QUEUED_IMAGES) {
    showError(
      el.ruleError,
      `You can queue up to ${MAX_QUEUED_IMAGES} syllabus images at a time.`
    );
    return;
  }

  imgs.forEach((imgFile) => {
    state.queuedSyllabusImages.push({
      id: `${Date.now()}_${Math.random().toString(16).slice(2)}`,
      file: imgFile,
      url: URL.createObjectURL(imgFile),
    });
  });
  renderQueuedImages();
  flashPasteTarget();
}

async function _postSyllabusFormData(formData) {
  const ai = getAiPayload();
  formData.append("action", el.uploadSyllabusAction.value);
  formData.append("ai_mode", ai.ai_mode);
  formData.append("ai_provider", ai.ai_provider);
  formData.append("ai_api_key", ai.ai_api_key);
  formData.append("ai_model", ai.ai_model);
  formData.append("ai_base_url", ai.ai_base_url);

  const res = await fetch(`/api/books/${state.sessionId}/syllabus/upload`, {
    method: "POST",
    body: formData,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || "Syllabus upload failed.");
  await pollSyllabusJob(data.job_id);
}

async function uploadSyllabusFile(file) {
  if (!file || !state.sessionId) return;
  showError(el.ruleError, "");
  el.uploadSyllabusFieldset.disabled = true;
  try {
    const formData = new FormData();
    formData.append("file", file);
    await _postSyllabusFormData(formData);
  } catch (err) {
    el.syllabusProgressWrap.classList.add("hidden");
    showError(el.ruleError, friendlyErrorMessage(err, "Syllabus upload failed."));
  } finally {
    el.uploadSyllabusFieldset.disabled = false;
    el.syllabusFileInput.value = "";
  }
}

async function uploadQueuedSyllabusImages() {
  if (!state.sessionId || state.queuedSyllabusImages.length === 0) return;
  showError(el.ruleError, "");
  el.uploadSyllabusFieldset.disabled = true;
  if (el.processQueuedImagesBtn) el.processQueuedImagesBtn.textContent = "Reading images...";
  try {
    const formData = new FormData();
    state.queuedSyllabusImages.forEach((item) => {
      formData.append("files", item.file, item.file.name || "syllabus.png");
    });
    await _postSyllabusFormData(formData);
    clearQueuedImages();
  } catch (err) {
    el.syllabusProgressWrap.classList.add("hidden");
    showError(el.ruleError, friendlyErrorMessage(err, "Could not process syllabus images."));
  } finally {
    el.uploadSyllabusFieldset.disabled = false;
    renderQueuedImages();
  }
}

el.clearQueuedImagesBtn?.addEventListener("click", clearQueuedImages);
el.processQueuedImagesBtn?.addEventListener("click", uploadQueuedSyllabusImages);

el.syllabusFileInput.addEventListener("change", (e) => {
  if (e.target.files && e.target.files.length > 0) {
    handleSyllabusFiles(e.target.files);
    el.syllabusFileInput.value = "";
  }
});

let lastPasteHandledAt = 0;

function queuePastedImageFiles(blobs) {
  const named = blobs.map((blob) => {
    state.pasteCounter += 1;
    const rawName = (blob.name || "").trim();
    if (rawName && !/^image\.[a-z0-9]+$/i.test(rawName)) {
      return blob;
    }
    const mime = (blob.type || "").toLowerCase();
    const sub = (mime.split("/")[1] || "png").replace(/[^a-z0-9]/gi, "");
    const ext = sub === "jpeg" ? "jpg" : sub || "png";
    return new File([blob], `pasted_page_${state.pasteCounter}.${ext}`, {
      type: mime || "image/png",
    });
  });
  switchTab("upload");
  handleSyllabusFiles(named);
  el.syllabusImagesTray?.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function pasteFromClipboardApi(silent = false) {
  if (!state.sessionId) {
    if (!silent) {
      showError(el.bookUrlError, "Open a book in Step 1 first, then paste syllabus screenshots.");
    }
    return;
  }
  if (el.uploadSyllabusFieldset?.disabled) return;
  if (!silent) showError(el.ruleError, "");

  if (!navigator.clipboard || typeof navigator.clipboard.read !== "function") {
    if (!silent) {
      showError(
        el.ruleError,
        "Your browser does not allow button clipboard read here — press Ctrl+V directly instead."
      );
    }
    return;
  }

  try {
    const clipboardItems = await navigator.clipboard.read();
    const blobs = [];
    for (const clipItem of clipboardItems) {
      const imgType = clipItem.types.find((t) => t.toLowerCase().startsWith("image/"));
      if (imgType) {
        const blob = await clipItem.getType(imgType);
        blobs.push(blob);
      }
    }
    if (blobs.length === 0) {
      if (!silent) {
        showError(el.ruleError, "No screenshot or image found in clipboard. Take or copy a screenshot first.");
      }
      return;
    }
    lastPasteHandledAt = Date.now();
    queuePastedImageFiles(blobs);
  } catch (err) {
    if (!silent) {
      showError(
        el.ruleError,
        "Clipboard access was blocked by the browser. Click anywhere on the page and press Ctrl+V instead."
      );
    }
  }
}

el.pasteClipboardBtn?.addEventListener("click", () => pasteFromClipboardApi(false));

function handleGlobalPaste(e) {
  const cd = e.clipboardData;
  if (!cd) return;

  const pastedRaw = [];
  if (cd.items) {
    for (const item of cd.items) {
      if (item.kind === "file") {
        const f = item.getAsFile();
        if (f && (item.type.toLowerCase().startsWith("image/") || isImageFile(f))) {
          pastedRaw.push(f);
        }
      }
    }
  }
  if (pastedRaw.length === 0 && cd.files) {
    for (const f of cd.files) {
      if (isImageFile(f)) pastedRaw.push(f);
    }
  }
  if (pastedRaw.length === 0) return; // Plain text/URL paste -> leave 100% native

  if (!state.sessionId) {
    showError(
      el.bookUrlError,
      "Open a book in Step 1 first, then press Ctrl+V to paste syllabus screenshots."
    );
    return;
  }
  if (el.uploadSyllabusFieldset?.disabled) return;

  e.preventDefault();
  lastPasteHandledAt = Date.now();
  queuePastedImageFiles(pastedRaw);
}

// Capture-phase listener catches Ctrl+V image paste reliably even inside custom controls
document.addEventListener("paste", handleGlobalPaste, true);

// Fallback for Windows/Chrome focus edge cases where document paste doesn't dispatch on non-editable body
window.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "v") return;
  if (!state.sessionId || el.uploadSyllabusFieldset?.disabled) return;
  const active = document.activeElement;
  const tag = active?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || active?.isContentEditable) return;
  setTimeout(() => {
    if (Date.now() - lastPasteHandledAt > 150 && navigator.clipboard?.read) {
      pasteFromClipboardApi(true);
    }
  }, 80);
});

async function loadSyllabusFromUrl() {
  if (!state.sessionId) return;
  const url = el.syllabusUrlInput.value.trim();
  if (!url) {
    showError(el.ruleError, "Paste a Google Drive or syllabus file link first.");
    return;
  }
  showError(el.ruleError, "");
  el.uploadSyllabusFieldset.disabled = true;
  el.loadSyllabusUrlBtn.textContent = "Fetching...";
  try {
    const res = await fetch(`/api/books/${state.sessionId}/syllabus/from-url`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url,
        action: el.uploadSyllabusAction.value,
        ...getAiPayload(),
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not load syllabus from that link.");
    await pollSyllabusJob(data.job_id);
    el.syllabusUrlInput.value = "";
  } catch (err) {
    el.syllabusProgressWrap.classList.add("hidden");
    showError(el.ruleError, friendlyErrorMessage(err, "Could not fetch syllabus from link."));
  } finally {
    el.uploadSyllabusFieldset.disabled = false;
    el.loadSyllabusUrlBtn.textContent = "Fetch";
  }
}

el.loadSyllabusUrlBtn.addEventListener("click", loadSyllabusFromUrl);
el.syllabusUrlInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    loadSyllabusFromUrl();
  }
});

el.parseTextBtn.addEventListener("click", async () => {
  if (!state.sessionId) return;
  const text = el.textRulesInput.value.trim();
  if (!text) {
    showError(el.ruleError, "Type or paste at least one rule line first.");
    return;
  }
  showError(el.ruleError, "");
  el.textSyllabusFieldset.disabled = true;
  try {
    const res = await fetch(`/api/books/${state.sessionId}/syllabus/text`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text,
        action: el.textSyllabusAction.value,
        ...getAiPayload(),
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Failed to parse rules.");
    if (data.status === "done") {
      applySessionState(data);
      const firstMarked = data.marked_pages?.[0];
      await loadPagePreview(firstMarked || state.currentPage);
    } else {
      await pollSyllabusJob(data.job_id);
    }
  } catch (err) {
    el.syllabusProgressWrap.classList.add("hidden");
    showError(el.ruleError, friendlyErrorMessage(err, "Syllabus upload failed."));
  } finally {
    el.textSyllabusFieldset.disabled = false;
  }
});

// --- Page Preview Rendering & Marked Page Navigation ---
function updateViewerControls() {
  el.pageJumpInput.value = String(state.currentPage);
  el.regionPageNum.textContent = String(state.currentPage);
  el.prevPageBtn.disabled = !state.sessionId || state.currentPage <= 1;
  el.nextPageBtn.disabled = !state.sessionId || state.currentPage >= state.pageCount;
  el.zoomText.textContent = `${Math.round(state.zoom * 100)}%`;

  const isMarked = state.markedPages.includes(state.currentPage);
  el.pageStatusBadge.textContent = state.sessionId ? (isMarked ? "Marked" : "Clean") : "No PDF";
  el.pageStatusBadge.className = `badge ${
    !state.sessionId ? "badge-neutral" : isMarked ? "badge-marked" : "badge-clean"
  }`;

  if (state.markedPages.length > 0) {
    el.markedJumpBar.classList.remove("hidden");
    if (el.prevMarkedBtn) {
      el.prevMarkedBtn.disabled = !state.markedPages.some((p) => p < state.currentPage);
    }
    if (el.nextMarkedBtn) {
      el.nextMarkedBtn.disabled = !state.markedPages.some((p) => p > state.currentPage);
    }

    el.markedPageChips.innerHTML = "";
    const maxChips = 12;
    const slice = state.markedPages.slice(0, maxChips);
    slice.forEach((p) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = `page-chip${p === state.currentPage ? " active" : ""}`;
      chip.textContent = `p.${p}`;
      chip.addEventListener("click", () => loadPagePreview(p));
      el.markedPageChips.appendChild(chip);
    });
    if (state.markedPages.length > maxChips) {
      const more = document.createElement("span");
      more.className = "muted-small";
      more.textContent = `+${state.markedPages.length - maxChips} more`;
      el.markedPageChips.appendChild(more);
    }
  } else {
    el.markedJumpBar.classList.add("hidden");
  }
}

el.prevMarkedBtn?.addEventListener("click", () => {
  const prev = [...state.markedPages].reverse().find((p) => p < state.currentPage);
  if (prev) loadPagePreview(prev);
});

el.nextMarkedBtn?.addEventListener("click", () => {
  const nxt = state.markedPages.find((p) => p > state.currentPage);
  if (nxt) loadPagePreview(nxt);
});

async function loadPagePreview(pageNumber) {
  if (!state.sessionId) return;
  const clamped = Math.max(1, Math.min(state.pageCount, pageNumber));
  if (clamped !== state.currentPage) {
    clearPendingRegion();
  }
  state.currentPage = clamped;
  updateViewerControls();

  el.pageLoadingSpinner.classList.remove("hidden");
  const cacheBust = Date.now();
  const url = `/api/books/${state.sessionId}/pages/${clamped}?zoom=${state.zoom.toFixed(2)}&t=${cacheBust}`;

  await new Promise((resolve) => {
    el.pageImage.onload = () => {
      el.pageLoadingSpinner.classList.add("hidden");
      resolve();
    };
    el.pageImage.onerror = () => {
      el.pageLoadingSpinner.classList.add("hidden");
      resolve();
    };
    el.pageImage.src = url;
  });
}

el.prevPageBtn.addEventListener("click", () => loadPagePreview(state.currentPage - 1));
el.nextPageBtn.addEventListener("click", () => loadPagePreview(state.currentPage + 1));

el.pageJumpInput.addEventListener("change", () => {
  const target = parseInt(el.pageJumpInput.value, 10);
  if (!Number.isNaN(target)) loadPagePreview(target);
});

el.zoomInBtn.addEventListener("click", () => {
  state.zoom = Math.min(2.4, +(state.zoom + 0.2).toFixed(2));
  loadPagePreview(state.currentPage);
});

el.zoomOutBtn.addEventListener("click", () => {
  state.zoom = Math.max(0.6, +(state.zoom - 0.2).toFixed(2));
  loadPagePreview(state.currentPage);
});

window.addEventListener("keydown", (e) => {
  if (!state.sessionId) return;
  const tag = document.activeElement?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
  if (e.key === "ArrowLeft") loadPagePreview(state.currentPage - 1);
  if (e.key === "ArrowRight") loadPagePreview(state.currentPage + 1);
});

// --- Draw-a-Region Interaction ---
function getRelativePoint(event) {
  const rect = el.pageImage.getBoundingClientRect();
  const x = Math.max(0, Math.min(rect.width, event.clientX - rect.left));
  const y = Math.max(0, Math.min(rect.height, event.clientY - rect.top));
  return { x, y, width: rect.width, height: rect.height };
}

el.pageStage.addEventListener("pointerdown", (e) => {
  if (state.activeTab !== "manual" || el.ruleMode.value !== "region" || !state.sessionId) return;
  e.preventDefault();
  el.pageStage.setPointerCapture(e.pointerId);
  state.isDrawing = true;
  state.drawStart = getRelativePoint(e);
  el.regionSelectionBox.classList.remove("hidden");
  el.regionSelectionBox.style.left = `${state.drawStart.x}px`;
  el.regionSelectionBox.style.top = `${state.drawStart.y}px`;
  el.regionSelectionBox.style.width = "0px";
  el.regionSelectionBox.style.height = "0px";
});

el.pageStage.addEventListener("pointermove", (e) => {
  if (!state.isDrawing || !state.drawStart) return;
  const pt = getRelativePoint(e);
  const left = Math.min(state.drawStart.x, pt.x);
  const top = Math.min(state.drawStart.y, pt.y);
  const width = Math.abs(pt.x - state.drawStart.x);
  const height = Math.abs(pt.y - state.drawStart.y);
  el.regionSelectionBox.style.left = `${left}px`;
  el.regionSelectionBox.style.top = `${top}px`;
  el.regionSelectionBox.style.width = `${width}px`;
  el.regionSelectionBox.style.height = `${height}px`;
});

el.pageStage.addEventListener("pointerup", (e) => {
  if (!state.isDrawing || !state.drawStart) return;
  state.isDrawing = false;
  const pt = getRelativePoint(e);
  const left = Math.min(state.drawStart.x, pt.x);
  const top = Math.min(state.drawStart.y, pt.y);
  const width = Math.abs(pt.x - state.drawStart.x);
  const height = Math.abs(pt.y - state.drawStart.y);

  if (width < 10 || height < 10 || pt.width === 0 || pt.height === 0) {
    clearPendingRegion();
    return;
  }

  state.pendingRegion = {
    page: state.currentPage,
    x0: +(left / pt.width).toFixed(4),
    y0: +(top / pt.height).toFixed(4),
    x1: +((left + width) / pt.width).toFixed(4),
    y1: +((top + height) / pt.height).toFixed(4),
  };

  el.regionCoordsDisplay.textContent =
    `Selected area on page ${state.currentPage} (${Math.round(state.pendingRegion.x0 * 100)}%, ${Math.round(state.pendingRegion.y0 * 100)}% → ${Math.round(state.pendingRegion.x1 * 100)}%, ${Math.round(state.pendingRegion.y1 * 100)}%)`;
});

// --- Manual Rule Form & Review List ---
el.ruleMode.addEventListener("change", updateModeVisibility);
el.chapterBanner.addEventListener("change", updateModeVisibility);

el.opacitySlider.addEventListener("input", () => {
  el.opacityVal.textContent = `${el.opacitySlider.value}%`;
});

el.thicknessSlider.addEventListener("input", () => {
  el.thicknessVal.textContent = `${el.thicknessSlider.value} pt`;
});

el.filterPills.forEach((pill) => {
  pill.addEventListener("click", () => {
    state.ruleFilter = pill.dataset.filter;
    el.filterPills.forEach((p) => p.classList.toggle("active", p === pill));
    renderRulesList();
  });
});

function renderRulesList() {
  const total = state.rules.length;
  const confirmed = state.counts.confirmed || 0;
  const review = state.counts.needs_review || 0;

  el.rulesCount.textContent = String(total);
  el.countAll.textContent = String(total);
  el.countConfirmed.textContent = String(confirmed);
  el.countReview.textContent = String(review);
  el.markedPagesCount.textContent = `${state.markedPages.length} page${state.markedPages.length === 1 ? "" : "s"}`;

  const hasApprovableReview = state.rules.some(
    (r) => r.confidence === "needs_review" && (r.matched_pages?.length || r.matched_regions?.length)
  );
  el.approveAllBtn.classList.toggle("hidden", !hasApprovableReview);

  const hasRules = Boolean(state.sessionId) && total > 0;
  el.exportJsonLink.classList.toggle("disabled-link", !hasRules);
  el.downloadReportTopBtn.classList.toggle("disabled-link", !hasRules);

  const exportEligible = state.rules.some(
    (r) =>
      (el.includeReviewToggle.checked || r.confidence === "confirmed") &&
      (r.matched_pages?.length || r.matched_regions?.length)
  );
  el.exportBtn.disabled = !state.sessionId || !exportEligible;

  const filtered = state.rules.filter((r) => {
    if (state.ruleFilter === "confirmed") return r.confidence === "confirmed";
    if (state.ruleFilter === "needs_review") return r.confidence === "needs_review";
    return true;
  });

  if (filtered.length === 0) {
    el.rulesList.innerHTML = `<li class="empty-state">No items match this filter.</li>`;
    return;
  }

  el.rulesList.innerHTML = "";
  filtered.forEach((rule) => {
    const li = document.createElement("li");
    li.className = "rule-item";

    const isLocated = Boolean(rule.matched_pages?.length || rule.matched_regions?.length);
    const firstPage = rule.matched_pages?.[0] || rule.matched_regions?.[0]?.page || null;
    const confBadgeClass = rule.confidence === "confirmed" ? "badge-confirmed" : "badge-review";
    const confLabel = rule.confidence === "confirmed" ? "Ready" : isLocated ? "Needs Check" : "Not Found";
    const includeBadge =
      rule.action === "include" ? `<span class="badge badge-include">Include</span>` : "";

    const approveBtnHtml =
      rule.confidence === "needs_review" && isLocated
        ? `<button type="button" class="icon-btn icon-btn-approve" data-act="approve" title="Confirm this mark">✓</button>`
        : "";
    const viewBtnHtml = firstPage
      ? `<button type="button" class="icon-btn" data-act="view" title="Jump to page ${firstPage}">View</button>`
      : "";
    const noteHtml =
      rule.confidence !== "confirmed" && rule.note
        ? `<div class="rule-item-note">${escapeHtml(rule.note)}</div>`
        : "";

    li.innerHTML = `
      <div class="rule-item-main">
        <div class="rule-badges">
          <span class="badge ${confBadgeClass}">${confLabel}</span>
          ${includeBadge}
          <span class="rule-pages-pill">p. ${escapeHtml(rule.pages_summary || "—")}</span>
        </div>
        <div class="rule-item-title">${escapeHtml(rule.target)}</div>
        ${noteHtml}
      </div>
      <div class="rule-item-actions">
        <div class="rule-action-btns">
          ${approveBtnHtml}
          ${viewBtnHtml}
          <button type="button" class="icon-btn icon-btn-danger" data-act="delete" title="Remove">✕</button>
        </div>
        <select class="rule-style-select" title="Mark style">
          <option value="cross" ${rule.mark_style === "cross" ? "selected" : ""}>Cross</option>
          <option value="strike" ${rule.mark_style === "strike" ? "selected" : ""}>Line Cut</option>
          <option value="box" ${rule.mark_style === "box" ? "selected" : ""}>Box</option>
          <option value="box_cross" ${rule.mark_style === "box_cross" ? "selected" : ""}>Box + Cross</option>
          <option value="highlight" ${rule.mark_style === "highlight" ? "selected" : ""}>Highlight</option>
        </select>
      </div>
    `;

    li.querySelector('[data-act="view"]')?.addEventListener("click", () => loadPagePreview(firstPage));
    li.querySelector('[data-act="approve"]')?.addEventListener("click", () =>
      patchRule(rule.id, { confidence: "confirmed" })
    );
    li.querySelector('[data-act="delete"]')?.addEventListener("click", () => deleteRule(rule.id));
    li.querySelector(".rule-style-select")?.addEventListener("change", (ev) =>
      patchRule(rule.id, { mark_style: ev.target.value })
    );

    el.rulesList.appendChild(li);
  });
}

el.includeReviewToggle.addEventListener("change", () => renderRulesList());

el.ruleForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.sessionId) return;
  showError(el.ruleError, "");

  const mode = el.ruleMode.value;
  const opacity = Number(el.opacitySlider.value) / 100;
  const thickness = Number(el.thicknessSlider.value);
  const markStyle = getSelectedMarkStyle();

  const body = {
    scope: "page_range",
    target: "",
    page_spec: "",
    regions: [],
    mark_style: markStyle,
    chapter_banner: false,
    opacity,
    thickness,
  };

  if (mode === "page_range") {
    body.scope = "page_range";
    body.page_spec = `${el.rangeStart.value}-${el.rangeEnd.value}`;
    body.target = el.rangeLabel.value.trim();
  } else if (mode === "chapter") {
    body.scope = "chapter";
    body.page_spec = `${el.chapterStart.value}-${el.chapterEnd.value}`;
    body.target = el.chapterName.value.trim() || `Chapter (Pages ${body.page_spec})`;
    body.chapter_banner = el.chapterBanner.checked;
  } else if (mode === "selected_pages") {
    body.scope = "page_range";
    body.page_spec = el.selectedPagesInput.value.trim();
    body.target = el.selectedPagesLabel.value.trim();
  } else if (mode === "region") {
    if (!state.pendingRegion) {
      showError(el.ruleError, "Drag a rectangle on the page preview first.");
      return;
    }
    body.scope = "region";
    body.target = el.regionLabel.value.trim();
    body.regions = [{ ...state.pendingRegion, label: body.target }];
  }

  try {
    const res = await fetch(`/api/books/${state.sessionId}/rules`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not add rule.");

    clearPendingRegion();
    applySessionState(data);
    const jumpPage = data.rule.matched_pages?.[0] || state.currentPage;
    await loadPagePreview(jumpPage);
  } catch (err) {
    showError(el.ruleError, err.message);
  }
});

async function patchRule(ruleId, patch) {
  if (!state.sessionId) return;
  showError(el.ruleError, "");
  try {
    const res = await fetch(`/api/books/${state.sessionId}/rules/${encodeURIComponent(ruleId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not update rule.");
    applySessionState(data);
    await loadPagePreview(state.currentPage);
  } catch (err) {
    showError(el.ruleError, err.message);
  }
}

async function deleteRule(ruleId) {
  if (!state.sessionId) return;
  try {
    const res = await fetch(`/api/books/${state.sessionId}/rules/${encodeURIComponent(ruleId)}`, {
      method: "DELETE",
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not delete rule.");
    applySessionState(data);
    await loadPagePreview(state.currentPage);
  } catch (err) {
    showError(el.ruleError, err.message);
  }
}

el.approveAllBtn.addEventListener("click", async () => {
  if (!state.sessionId) return;
  try {
    const res = await fetch(`/api/books/${state.sessionId}/rules/approve-all`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not approve rules.");
    applySessionState(data);
    await loadPagePreview(state.currentPage);
  } catch (err) {
    showError(el.ruleError, err.message);
  }
});

el.importJsonBtn.addEventListener("click", () => {
  if (state.sessionId) el.importJsonInput.click();
});

el.importJsonInput.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file || !state.sessionId) return;
  showError(el.ruleError, "");
  try {
    const formData = new FormData();
    formData.append("file", file);
    const res = await fetch(`/api/books/${state.sessionId}/rules/import-json`, {
      method: "POST",
      body: formData,
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Could not import JSON rules.");
    applySessionState(data);
    await loadPagePreview(data.marked_pages?.[0] || state.currentPage);
  } catch (err) {
    showError(el.ruleError, err.message);
  } finally {
    el.importJsonInput.value = "";
  }
});

// --- Export Marked PDF with Progress ---
el.exportBtn.addEventListener("click", async () => {
  if (!state.sessionId || state.rules.length === 0) return;
  showError(el.exportError, "");
  el.exportResultBox.classList.add("hidden");
  el.exportProgressWrap.classList.remove("hidden");
  el.exportProgressBar.style.width = "8%";
  el.exportProgressText.textContent = "Starting export...";
  el.exportBtn.disabled = true;

  try {
    const startRes = await fetch(`/api/books/${state.sessionId}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        flatten: el.flattenToggle.checked,
        include_needs_review: el.includeReviewToggle.checked,
      }),
    });
    const startData = await startRes.json();
    if (!startRes.ok) throw new Error(startData.detail || "Failed to start export.");

    const exportId = startData.export_id;

    while (true) {
      const statusRes = await fetch(
        `/api/books/${state.sessionId}/exports/${exportId}/status`
      );
      const statusData = await statusRes.json();
      if (!statusRes.ok) throw new Error(statusData.detail || "Export status error.");

      const pct = statusData.total_pages
        ? Math.round((statusData.current_page / statusData.total_pages) * 100)
        : 0;
      el.exportProgressBar.style.width = `${Math.max(10, pct)}%`;
      el.exportProgressText.textContent =
        `Processing page ${statusData.current_page} of ${statusData.total_pages}...`;

      if (statusData.status === "done") {
        el.exportProgressWrap.classList.add("hidden");
        el.exportResultBox.classList.remove("hidden");
        const modeText = statusData.flattened ? "Flattened (locked)" : "Editable PDF annotations";
        el.exportSummaryText.textContent =
          `Ready! ${statusData.total_marks} mark(s) on pages ${statusData.marked_pages_summary} (${modeText}).`;
        el.originalVerifiedText.textContent = statusData.original_verified
          ? "✓ Verified: Original PDF is unchanged."
          : "Warning: Could not verify original checksum.";
        el.downloadMarkedBtn.href = statusData.download_url;
        el.downloadReportAfterExport.href = statusData.report_download_url;
        el.downloadOriginalAfterExport.href = statusData.original_download_url;

        el.markLogCount.textContent = String(statusData.mark_records.length);
        el.markLogList.innerHTML = "";
        statusData.mark_records.forEach((rec) => {
          const item = document.createElement("li");
          item.textContent = `Page ${rec.page} · [${rec.rule_id}] ${rec.mark_kind} — ${rec.rule_target}`;
          el.markLogList.appendChild(item);
        });
        break;
      }

      if (statusData.status === "error") {
        throw new Error(statusData.error || "Export failed.");
      }

      await new Promise((r) => setTimeout(r, 150));
    }
  } catch (err) {
    el.exportProgressWrap.classList.add("hidden");
    showError(el.exportError, friendlyErrorMessage(err, "Export failed."));
  } finally {
    renderRulesList();
  }
});

// Initialize clean flow state and load saved library on startup
initAiSettings();
updateFlowUI();
loadSavedBooks();
