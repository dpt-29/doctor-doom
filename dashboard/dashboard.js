import { apiBase, studiesEndpoint, isMock } from "./config.js";

const labels = {
  COMPLETED: "Hoàn tất",
  PROCESSING: "Đang xử lý",
  SKIPPED: "Bỏ qua",
  FAILED: "Thất bại",
  QUEUED: "Đang chờ",
  PENDING: "Chưa xử lý",
  RETRY: "Đang thử lại",
};
const get = id => document.getElementById(id);
let studies = [];

function element(tag, text, className) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (className) el.className = className;
  return el;
}

function viewerUrl(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  try {
    const url = new URL(value, location.href);
    return ["http:", "https:"].includes(url.protocol) ? url.href : null;
  } catch {
    return null;
  }
}

async function submitReview(study, findingId, decision, confirmBtn, rejectBtn, statusEl) {
  confirmBtn.disabled = rejectBtn.disabled = true;
  try {
    const res = await fetch(`${apiBase}/api/studies/${encodeURIComponent(study.study_uid)}/review`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ finding_id: findingId, decision }),
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    study.review = data.review || study.review || {};
    const current = study.review[String(findingId)]?.decision;
    confirmBtn.classList.toggle("active-confirm", current === "CONFIRMED");
    rejectBtn.classList.toggle("active-reject", current === "REJECTED");
    if (statusEl) {
      statusEl.textContent = current === "CONFIRMED" ? "Đã xác nhận" : current === "REJECTED" ? "Đã bác bỏ" : "";
    }
  } catch {
    if (statusEl) statusEl.textContent = "Lỗi lưu";
  } finally {
    confirmBtn.disabled = rejectBtn.disabled = false;
  }
}

function renderFindingsTable(study) {
  const findings = Array.isArray(study.findings) ? study.findings : [];
  if (!findings.length) return null;

  const wrap = element("div", null, "findings-wrap");
  const tbl = element("table", null, "findings-table");
  const thead = element("thead");
  const hrow = element("tr");
  for (const col of ["Nốt", "Lát", "Đường kính", "Thể tích", "Tin cậy", "Xác nhận bác sĩ"]) {
    hrow.append(element("th", col));
  }
  thead.append(hrow);
  tbl.append(thead);

  const tbody = element("tbody");
  const reviews = study.review || {};
  for (const f of findings) {
    const tr = element("tr");
    tr.append(element("td", "#" + f.id));
    tr.append(element("td", Number.isFinite(f.slice_index) ? String(f.slice_index) : "—"));
    tr.append(element("td", Number.isFinite(f.diameter_mm) ? f.diameter_mm.toFixed(1) + " mm" : "—"));
    tr.append(element("td", Number.isFinite(f.volume_mm3) ? Math.round(f.volume_mm3) + " mm³" : "—"));
    tr.append(element("td", Number.isFinite(f.confidence) ? Math.round(f.confidence * 100) + "%" : "—"));

    const reviewCell = element("td", null, "review-cell");
    const saved = reviews[String(f.id)]?.decision || "";
    if (isMock) {
      reviewCell.textContent = saved === "CONFIRMED" ? "Đã xác nhận" : saved === "REJECTED" ? "Đã bác bỏ" : "Chỉ xem (mock)";
    } else {
      const confirmBtn = element("button", "Xác nhận", "rev-btn" + (saved === "CONFIRMED" ? " active-confirm" : ""));
      confirmBtn.type = "button";
      const rejectBtn = element("button", "Bác bỏ", "rev-btn" + (saved === "REJECTED" ? " active-reject" : ""));
      rejectBtn.type = "button";
      const statusEl = element("span", saved === "CONFIRMED" ? "Đã xác nhận" : saved === "REJECTED" ? "Đã bác bỏ" : "", "rev-note");
      confirmBtn.addEventListener("click", () => submitReview(study, f.id, "CONFIRMED", confirmBtn, rejectBtn, statusEl));
      rejectBtn.addEventListener("click", () => submitReview(study, f.id, "REJECTED", confirmBtn, rejectBtn, statusEl));
      reviewCell.append(confirmBtn, rejectBtn, statusEl);
    }
    tr.append(reviewCell);
    tbody.append(tr);
  }
  tbl.append(tbody);
  wrap.append(tbl);
  return wrap;
}

async function pollTask(taskId, btn) {
  for (let i = 0; i < 40; i++) {
    await new Promise(resolve => setTimeout(resolve, 1500));
    try {
      const res = await fetch(`${apiBase}/api/tasks/${encodeURIComponent(taskId)}`, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!res.ok) break;
      const data = await res.json();
      if (["SUCCESS", "FAILURE", "REVOKED"].includes(data.status)) {
        await load();
        return;
      }
      if (data.result && typeof data.result === "object" && data.result.step) {
        btn.textContent = data.result.step;
      }
    } catch {
      break;
    }
  }
  btn.disabled = false;
  btn.textContent = "Phân tích lại";
}

async function triggerReanalyze(study, btn) {
  if (!study.orthanc_id || isMock) return;
  btn.disabled = true;
  btn.textContent = "Đang gửi…";
  try {
    const res = await fetch(`${apiBase}/api/studies/${encodeURIComponent(study.orthanc_id)}/analyze`, {
      method: "POST",
      headers: { Accept: "application/json" },
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    btn.textContent = "Đang xử lý…";
    if (data.task_id) {
      pollTask(data.task_id, btn);
    } else {
      await load();
    }
  } catch {
    btn.disabled = false;
    btn.textContent = "Lỗi — thử lại";
  }
}

function studyRow(study) {
  const row = element("tr");
  const identity = row.insertCell();
  const details = element("details");
  const summary = element("summary", study.patient_id || "Chưa có mã bệnh nhân");
  details.append(summary);
  details.append(element("small", study.study_uid, "uid"));
  if (study.current_step) details.append(element("small", "Bước hiện tại: " + study.current_step));
  if (study.reason) details.append(element("small", "Lý do: " + study.reason));
  if (Number.isFinite(study.seconds)) {
    details.append(element("small", "Thời gian xử lý · " + study.seconds.toLocaleString("vi-VN") + " giây"));
  }
  for (const [step, seconds] of Object.entries(study.step_seconds || {})) {
    if (Number.isFinite(seconds)) {
      details.append(element("small", step + " · " + seconds.toLocaleString("vi-VN") + " giây"));
    }
  }
  const findingsBlock = renderFindingsTable(study);
  if (findingsBlock) details.append(findingsBlock);
  identity.append(details);

  const state = Object.hasOwn(labels, study.status) ? study.status : "";
  row.insertCell().append(element("span", labels[state] || "Chưa xác định", "tag " + state.toLowerCase()));
  row.insertCell().textContent = Number.isInteger(study.n_findings) ? String(study.n_findings) : "—";

  const cell = row.insertCell();
  const actions = element("div", null, "row-actions");
  const href = viewerUrl(study.ohif_url);
  if (href) {
    const link = element("a", "Mở trong OHIF", "open");
    link.href = href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.setAttribute("aria-label", "Mở trong OHIF · " + (study.patient_id || study.study_uid));
    actions.append(link);
  } else {
    actions.append(element("span", "Chưa có liên kết", "muted"));
  }
  if (!isMock && study.orthanc_id) {
    const reBtn = element("button", "Phân tích lại", "reanalyze");
    reBtn.type = "button";
    reBtn.addEventListener("click", () => triggerReanalyze(study, reBtn));
    actions.append(reBtn);
  }
  cell.append(actions);
  return row;
}

function renderRows() {
  const query = get("search").value.trim().toLowerCase();
  const status = get("status").value;
  const visible = studies.filter(
    s =>
      (!status || s.status === status) &&
      [s.patient_id, s.study_uid].some(value => String(value ?? "").toLowerCase().includes(query)),
  );
  get("rows").replaceChildren(...visible.map(studyRow));
  get("message").textContent = visible.length
    ? "Hiển thị " + visible.length + " / " + studies.length + " ca"
    : studies.length
      ? "Không có ca phù hợp với bộ lọc."
      : "Chưa có ca chụp.";
}

function renderOverview() {
  const groups = [
    ["Tổng số ca", studies.length],
    ...Object.entries(labels)
      .filter(([key], index) => index < 4 || studies.some(s => s.status === key))
      .map(([key, label]) => [label, studies.filter(s => s.status === key).length]),
  ];
  get("overview").replaceChildren(
    ...groups.map(([label, count]) => {
      const item = element("div", null, "metric");
      item.append(element("span", label), element("strong", count));
      return item;
    }),
  );
}

function updateToggleButton(enabled) {
  const btn = get("ai-toggle");
  btn.hidden = false;
  btn.dataset.enabled = enabled ? "1" : "0";
  btn.textContent = enabled ? "AI: Đang bật" : "AI: Đang tắt";
  btn.classList.toggle("ai-on", enabled);
  btn.classList.toggle("ai-off", !enabled);
}

async function loadSystemStatus() {
  if (isMock) return;
  try {
    const res = await fetch(`${apiBase}/api/system/status`, {
      headers: { Accept: "application/json" },
      cache: "no-store",
    });
    if (!res.ok) return;
    const data = await res.json();
    updateToggleButton(Boolean(data.enabled));
  } catch {
    // Backend chưa chạy — giữ ẩn nút toggle cho tới khi tải lại thành công
  }
}

async function toggleAI() {
  if (isMock) return;
  const btn = get("ai-toggle");
  btn.disabled = true;
  try {
    const res = await fetch(`${apiBase}/api/system/toggle`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({}),
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const data = await res.json();
    updateToggleButton(Boolean(data.enabled));
  } catch {
    btn.textContent = "AI: Lỗi kết nối";
  } finally {
    btn.disabled = false;
  }
}

async function load() {
  get("retry").hidden = true;
  get("search").disabled = get("status").disabled = true;
  get("message").textContent = "Đang tải danh sách ca…";
  try {
    const response = await fetch(studiesEndpoint, { headers: { Accept: "application/json" }, cache: "no-store" });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const payload = await response.json();
    const rows = Array.isArray(payload) ? payload : payload?.studies;
    if (!Array.isArray(rows) || rows.some(s => !s || typeof s.study_uid !== "string")) {
      throw new Error("Dữ liệu ca không hợp lệ");
    }
    studies = rows;
    renderOverview();
    renderRows();
    get("search").disabled = get("status").disabled = false;
    loadSystemStatus();
  } catch {
    get("message").textContent =
      "Không tải được danh sách ca. Hãy kiểm tra Backend (:8000) hoặc mở ?mock=1 để xem dữ liệu mẫu.";
    get("retry").hidden = false;
  }
}

get("source").textContent = isMock ? "Dữ liệu mẫu (?mock=1)" : "Backend API";
get("description").textContent = isMock
  ? "Chế độ dữ liệu mẫu tĩnh (chỉ xem). Bỏ ?mock=1 để kết nối hệ thống thật."
  : "Danh sách ca CT từ PACS. Bấm từng ca để xem chi tiết nốt, xác nhận/bác bỏ hoặc mở phim trên OHIF.";
for (const [value, label] of Object.entries(labels)) get("status").add(new Option(label, value));
get("search").addEventListener("input", renderRows);
get("status").addEventListener("change", renderRows);
get("retry").addEventListener("click", load);
get("refresh").addEventListener("click", load);
get("ai-toggle").addEventListener("click", toggleAI);
load();
