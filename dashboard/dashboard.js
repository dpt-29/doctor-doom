import { apiBase, studiesEndpoint, isMock, viewerUrl, ohifBase } from "./config.js";

const get = id => document.getElementById(id);
const labels = {
  COMPLETED: "Hoàn tất", PROCESSING: "Đang xử lý", SKIPPED: "Bỏ qua", FAILED: "Thất bại",
  QUEUED: "Đang chờ", PENDING: "Chưa xử lý", RETRY: "Đang thử lại", REVIEWED: "Đã duyệt",
};
const steps = [
  ["Đang tải study từ PACS", "Tải ảnh"], ["Đang kiểm tra điều kiện đầu vào", "Kiểm tra đầu vào"],
  ["Đang chạy mô hình", "Suy luận"], ["Đang tạo DICOM SEG và SR", "Tạo SEG/SR"],
  ["Đang gửi kết quả về PACS", "Trả kết quả"],
];
const icons = {
  total: "M5 3h14v18H5z M9 8h6M9 12h6M9 16h4",
  processing: "M12 3a9 9 0 1 1-9 9M12 7v5l3 2",
  completed: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM8 12l3 3 5-6",
  skipped: "M5 5l10 7-10 7V5ZM19 5v14",
  failed: "M12 3 2 21h20L12 3ZM12 10v4m0 3v.1",
  arrow: "M9 6l6 6-6 6", open: "M14 4h6v6m0-6-10 10M10 5H4v15h15v-6",
  refresh: "M20 10a8 8 0 1 0-.8 6M20 4v6h-6", pause: "M8 5v14m8-14v14",
  play: "M6 4l13 8-13 8V4Z", search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0Zm-2 5 6 6",
  studies: "M3 4h18v16H3zM3 9h18M3 14h18M9 9v11", audit: "M4 6h16M4 12h16M4 18h10",
  performance: "M4 19h16M6 15V9m6 6V4m6 11v-3",
};
function icon(key, size = 17) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS(svg.namespaceURI, "path");
  const attrs = { width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor",
    "stroke-width": 1.9, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": true };
  for (const [name, value] of Object.entries(attrs)) svg.setAttribute(name, value);
  path.setAttribute("d", icons[key]);
  svg.append(path);
  return svg;
}
function el(tag, text, style) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (style) item.className = style;
  return item;
}
function button(text, handler, style) {
  const b = el("button", text, style);
  b.type = "button";
  b.addEventListener("click", handler);
  return b;
}
function link(text, href) {
  const a = el("a", text, "open");
  a.href = href;
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  a.append(icon("open", 15));
  return a;
}
const format = (value, digits = 3) => Number.isFinite(value)
  ? value.toLocaleString("vi-VN", { maximumFractionDigits: digits }) : "—";
const seconds = value => Number.isFinite(value) ? format(value) + " giây" : "—";
const time = value => value ? new Date(value).toLocaleString("vi-VN") : "—";
const active = status => ["PROCESSING", "QUEUED", "RETRY"].includes(status);
const reasonLabels = {
  ANALYSIS_DISABLED: "AI đang tắt",
  SLICE_THICKNESS_EXCEEDED: "Lát cắt quá dày",
  TOO_FEW_SLICES: "Quá ít lát cắt",
  MISSING_SLICES: "Thiếu lát cắt",
  NO_CT_SERIES: "Không có chuỗi CT",
  INVALID_SLICE_SPACING: "Khoảng cách lát cắt không hợp lệ",
};
const reason = code => code
  ? String(code).split(",").map(part => {
      const k = part.trim();
      return reasonLabels[k] || k;
    }).join(", ")
  : "";
function badge(status) {
  return Object.hasOwn(labels, status) ? el("span", labels[status], "tag " + status.toLowerCase())
    : el("span", "Chưa xác định", "tag pending");
}

let studies = [], page = "studies", enabled = null, online = false, pacs = false;
let timer, loading = false, queued = false, paused = false, lastSync, revision = 0;
const expanded = new Set(), tasks = new Map(), saving = new Set();
let lastView, lastAuditView, mockAudit;
function feedback(text, error = false) {
  const area = get("feedback");
  area.hidden = false;
  area.classList.toggle("error", error);
  area.replaceChildren(el("span", text), button("Đóng", () => { area.hidden = true; }));
}
async function request(url, data, method = data === undefined ? "GET" : "POST") {
  if (isMock && method !== "GET") throw new Error("Dữ liệu mẫu chỉ cho phép xem.");
  const res = await fetch(url, {
    method, cache: "no-store", signal: AbortSignal.timeout(15000),
    headers: { Accept: "application/json", ...(data !== undefined && {"Content-Type": "application/json"}) },
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  if (!res.ok) {
    const info = await res.json().catch(() => ({}));
    throw new Error(typeof info.detail === "string" ? info.detail : "HTTP " + res.status);
  }
  return res.json();
}
function system(data) {
  if (isMock) return;
  const redis = data?.redis_ok === true;
  pacs = data?.orthanc_ok === true;
  enabled = redis && typeof data.enabled === "boolean" ? data.enabled : null;
  for (const [id, ok, title] of [["backend", !!data && online, "API"], ["redis", redis, "Redis"], ["orthanc", pacs, "Orthanc"]]) {
    get(id).className = ok ? "up" : "down";
    get(id).textContent = title + (ok ? (id === "redis" && data?.simulated ? " · Giả lập" : "") : " · Lỗi");
  }
  const toggle = get("ai-toggle");
  toggle.disabled = enabled == null || saving.has("switch");
  toggle.setAttribute("aria-checked", String(enabled === true));
  get("ai-label").textContent = enabled == null ? "AI chưa rõ" : enabled ? "AI đang bật" : "AI đang tắt";
  toggle.setAttribute("aria-label", get("ai-label").textContent);
}
async function write(key, action) {
  if (isMock || saving.has(key)) return;
  saving.add(key);
  revision++;
  render();
  try {
    await action();
  } catch (error) {
    feedback("Không thể thực hiện. " + error.message, true);
  } finally {
    saving.delete(key);
    revision++;
    render();
    refresh();
  }
}
function toggle() {
  if (enabled === null) return;
  const target = !enabled;
  get("ai-toggle").disabled = true;
  write("switch", async () => {
    const result = await request(apiBase + "/api/system/toggle", { enabled: target });
    if (result.enabled !== target) throw new Error("Chưa xác nhận được trạng thái AI.");
    feedback(target ? "Đã bật phân tích AI." : "Đã tắt AI cho ca mới. Ca đang chạy vẫn tiếp tục.");
  });
}
function review(study, finding, decision) {
  write(study.study_uid, async () => {
    const data = await request(apiBase + "/api/studies/" + encodeURIComponent(study.study_uid) + "/review",
      { finding_id: finding.id, decision, run_id: study.run_id || "", note: "" });
    study.review = data.review;
    feedback("Đã lưu quyết định cho nốt #" + finding.id + " · " + (study.patient_id || study.study_uid));
  });
}
function analyze(study) {
  const uid = study.study_uid;
  if (tasks.has(uid) || !enabled || !pacs || active(study.status)) return;
  write(uid, async () => {
    const data = await request(apiBase + "/api/studies/" + encodeURIComponent(study.orthanc_id) + "/analyze",
      undefined, "POST");
    if (!data.task_id) throw new Error("Không nhận được mã tác vụ.");
    tasks.set(uid, { id: data.task_id, start: Date.now(), status: "QUEUED" });
    feedback("Đã gửi yêu cầu phân tích lại · " + (study.patient_id || uid));
  });
}
async function track(uid, task) {
  const url = apiBase + "/api/tasks/" + encodeURIComponent(task.id);
  const response = await request(url).catch(() => null);
  const state = response?.status;
  const finished = ["SUCCESS", "FAILURE", "REVOKED"].includes(state);
  if (finished || Date.now() - task.start > 900000) {
    tasks.delete(uid);
    if (!finished || state !== "SUCCESS") feedback("Đã ngừng theo dõi tác vụ. Kiểm tra nhật ký hệ thống.", true);
    else feedback("Phân tích lại · " + (labels[response.result?.status] || "Đã kết thúc"));
  } else if (active(state)) {
    task.status = state;
    task.step = response.result?.step;
  }
}
function visibleStudy(study) {
  const task = tasks.get(study.study_uid);
  if (!task || study.status === "PROCESSING") return study;
  return { ...study, status: task.status, current_step: task.step, seconds: null, step_seconds: {}, reason: null };
}
function findingsTable(study) {
  const scroll = el("div", null, "scroll");
  const table = el("table", null, "findings");
  const head = table.createTHead().insertRow();
  for (const name of ["Nốt", "Lát (từ 1)", "Đường kính", "Thể tích", "Tin cậy", "Quyết định"]) {
    const th = el("th", name);
    th.scope = "col";
    head.append(th);
  }
  const body = table.createTBody();
  for (const f of study.findings) {
    const tr = body.insertRow();
    for (const value of ["#" + f.id, Number.isInteger(f.slice_index) ? f.slice_index + 1 : "—",
      format(f.diameter_mm, 1) + " mm", f.volume_mm3 == null ? "—" : format(f.volume_mm3, 2) + " mm³",
      format(f.confidence * 100, 1) + "%"]) {
      const cell = tr.insertCell();
      cell.dataset.label = head.cells[cell.cellIndex].textContent;
      cell.textContent = value;
    }
    const selected = study.review?.[f.id]?.decision;
    const cell = tr.insertCell();
    cell.dataset.label = "Quyết định";
    if (isMock) {
      cell.textContent = selected === "CONFIRMED" ? "Đã xác nhận" : selected === "REJECTED" ? "Đã bác bỏ" : "Chỉ xem";
    } else {
      const group = el("div", null, "review");
      const labelTarget = study.patient_id || study.study_uid;
      for (const [decision, name] of [["CONFIRMED", "Xác nhận"], ["REJECTED", "Bác bỏ"]]) {
        const b = button(name, () => review(study, f, decision));
        b.disabled = !online || saving.has(study.study_uid);
        b.dataset.findingId = String(f.id);
        b.dataset.decision = decision;
        b.setAttribute("aria-pressed", String(decision === selected));
        b.setAttribute("aria-label", name + " nốt #" + f.id + " · " + labelTarget);
        group.append(b);
      }
      cell.append(group);
    }
  }
  scroll.append(table);
  return scroll;
}
function details(study) {
  const tr = el("tr", null, "details");
  tr.dataset.studyUid = study.study_uid;
  const cell = tr.insertCell();
  cell.colSpan = 5;
  const meta = el("div", null, "details-meta");
  meta.append(el("span", "UID · " + study.study_uid, "uid-full"));
  if (study.updated_at) meta.append(el("span", "Cập nhật · " + time(study.updated_at)));
  if (study.reason) meta.append(el("span", "Lý do · " + reason(study.reason)));
  cell.append(meta);
  if (study.is_dummy) cell.append(el("div", "Mô hình giả lập · Kết quả chỉ dùng để thử nghiệm.", "details-note"));
  const timings = el("div", null, "timings");
  for (const [, name] of steps) {
    const value = study.step_seconds?.[name];
    if (Number.isFinite(value)) timings.append(el("span", name + " · " + seconds(value)));
  }
  if (timings.childElementCount) cell.append(timings);
  if (study.status === "COMPLETED") {
    if (study.findings?.length) cell.append(findingsTable(study));
    else cell.append(el("p", "Chưa có nốt để duyệt."));
    const viewerHref = viewerUrl(study);
    if (viewerHref) {
      let srOrigin = ohifBase;
      try { srOrigin = new URL(viewerHref, window.location.href).origin; } catch {}
      const sr = link("Đọc số đo SR", srOrigin + "/sr/?study=" + encodeURIComponent(study.study_uid));
      sr.classList.add("sr");
      cell.append(sr);
    }
  }
  return tr;
}
function renderStudy(study, fragment) {
  const uid = study.study_uid, open = expanded.has(uid);
  const tr = el("tr", null, open ? "expanded" : "");
  tr.dataset.studyUid = uid;
  const identity = button(null, () => {
    if (open) expanded.delete(uid); else expanded.add(uid);
    render();
  }, "identity");
  identity.setAttribute("aria-expanded", String(open));
  const name = el("span", study.patient_id || "Chưa có mã bệnh nhân");
  const short = el("small", uid, "short");
  short.title = uid;
  name.append(short);
  identity.append(icon("arrow"), name);
  tr.insertCell().append(identity);
  const state = tr.insertCell();
  state.append(badge(study.status));
  if (study.status === "PROCESSING") {
    const i = steps.findIndex(([label]) => label === study.current_step);
    const bar = el("progress");
    bar.max = steps.length;
    if (i >= 0) bar.value = i + 1;
    const label = i >= 0 ? (i + 1) + "/5 · " + steps[i][1] : study.current_step || "Đang xử lý";
    bar.setAttribute("aria-label", label);
    state.append(bar, el("small", label));
  }
  if (study.is_dummy && study.status === "COMPLETED") state.append(el("small", "AI giả lập"));
  const countCell = tr.insertCell();
  countCell.className = "num";
  countCell.textContent = study.status === "COMPLETED" ? study.n_findings ?? "—" : "—";
  const secCell = tr.insertCell();
  secCell.className = "num";
  secCell.textContent = seconds(study.seconds);
  const actions = el("div", null, "row-actions");
  const labelTarget = study.patient_id || uid;
  if (!isMock && study.orthanc_id) {
    const b = button("Phân tích lại", () => analyze(study), "reanalyze");
    b.disabled = !online || !enabled || !pacs || active(study.status) || saving.has(uid) || saving.has("switch");
    b.setAttribute("aria-label", "Phân tích lại · " + labelTarget);
    if (b.disabled) b.title = "Cần kết nối PACS, AI đã bật và ca không đang xử lý.";
    actions.append(b);
  }
  const href = viewerUrl(study);
  if (href) {
    const openLink = link("Mở OHIF", href);
    openLink.setAttribute("aria-label", "Mở OHIF · " + labelTarget);
    actions.append(openLink);
  }
  tr.insertCell().append(actions);
  fragment.append(tr);
  if (open) fragment.append(details(study));
}
function render() {
  const q = get("search").value.trim().toLowerCase(), filter = get("status").value;
  const list = studies.map(visibleStudy);
  const view = JSON.stringify([list, q, filter, [...expanded], [...saving], enabled, online, pacs]);
  if (view === lastView) return;
  lastView = view;
  const counts = [["total", "Tổng số ca", list.length],
    ...["PROCESSING", "COMPLETED", "SKIPPED", "FAILED"].map(key =>
      [key.toLowerCase(), labels[key], list.filter(s => s.status === key).length])];
  get("overview").replaceChildren(...counts.map(([key, label, number]) => {
    const head = el("div", null, "metric-head");
    head.append(el("span", null, "metric-dot " + key), el("span", label));
    const metric = el("div", null, "metric");
    metric.append(head, el("strong", !lastSync && !isMock ? "—" : number));
    return metric;
  }));
  const visible = list.filter(s => (!filter || s.status === filter) &&
    [s.patient_id, s.study_uid].some(v => String(v ?? "").toLowerCase().includes(q)));
  const fragment = document.createDocumentFragment();
  for (const study of visible) renderStudy(study, fragment);
  const rowsEl = get("rows");
  const focus = document.activeElement;
  let restoreSelector = null;
  if (focus && rowsEl.contains(focus)) {
    const uid = focus.closest("tr[data-study-uid]")?.dataset.studyUid;
    if (uid) {
      const escUid = CSS.escape(uid);
      if (focus.matches(".identity")) restoreSelector = `tr[data-study-uid="${escUid}"] .identity`;
      else if (focus.matches(".reanalyze")) restoreSelector = `tr[data-study-uid="${escUid}"] .reanalyze`;
      else if (focus.matches(".review button[data-finding-id][data-decision]")) {
        const fid = CSS.escape(focus.dataset.findingId);
        const dec = CSS.escape(focus.dataset.decision);
        restoreSelector = `tr[data-study-uid="${escUid}"] .review button[data-finding-id="${fid}"][data-decision="${dec}"]`;
      }
    }
  }
  rowsEl.replaceChildren(fragment);
  if (restoreSelector) rowsEl.querySelector(restoreSelector)?.focus({ preventScroll: true });
  get("message").textContent = visible.length + " / " + list.length + " ca";
  get("empty").hidden = visible.length > 0;
  get("empty").textContent = list.length ? "Không có ca phù hợp với bộ lọc." : online || isMock ? "Chưa có ca chụp." : "Chưa tải được dữ liệu.";
}
function renderAudit({ events, stats }) {
  const patientByUid = new Map(studies.map(s => [s.study_uid, s.patient_id]));
  const auditView = JSON.stringify([events, stats, [...patientByUid]]);
  if (auditView === lastAuditView) return;
  lastAuditView = auditView;
  get("log-count").textContent = stats.total_events + " sự kiện";
  get("events").replaceChildren(...events.map(event => {
    const row = el("tr");
    row.insertCell().textContent = time(event.ts);
    const id = el("span", patientByUid.get(event.study_uid) || event.study_uid, "short");
    id.title = event.study_uid;
    row.insertCell().append(id);
    row.insertCell().append(badge(event.status));
    row.insertCell().textContent = event.status === "REVIEWED"
      ? "Nốt #" + event.finding_id + (event.decision === "CONFIRMED" ? " · Xác nhận" : " · Bác bỏ")
      : reason(event.reason) || event.model || "—";
    const durCell = row.insertCell();
    durCell.className = "num";
    durCell.textContent = seconds(event.seconds);
    return row;
  }));
  const summary = el("div", null, "stats");
  for (const [label, key] of [["Trung bình", "avg_seconds"], ["Nhanh nhất", "min_seconds"], ["Chậm nhất", "max_seconds"]]) {
    const stat = el("div", label);
    stat.append(el("strong", seconds(stats[key])));
    summary.append(stat);
  }
  const chart = el("div", null, "chart");
  const avg = stats.step_avg_seconds || {};
  const max = Math.max(...Object.values(avg), 0.001);
  for (const [, name] of steps) {
    const track = el("div", null, "track"), fill = el("i");
    fill.style.width = ((avg[name] || 0) / max * 100) + "%";
    track.append(fill);
    chart.append(el("span", name), track, el("strong", seconds(avg[name])));
  }
  get("performance").replaceChildren(el("h2", "Thời gian mỗi lượt xử lý"),
    el("p", "Tất cả lượt có thời gian trong nhật ký, kể cả lượt bỏ qua và thử lại.", "sub"),
    summary, el("h2", "Thời gian trung bình theo bước"),
    el("p", "Tính trên các lượt hoàn tất có số liệu ở từng bước.", "sub"), chart);
}
function setSync() {
  const suspended = paused || document.hidden;
  get("pause").replaceChildren(icon(paused ? "play" : "pause"), paused ? "Tiếp tục" : "Tạm dừng");
  get("sync").textContent = isMock ? "Chế độ chỉ xem · Dữ liệu mẫu không được lưu vào PACS."
    : (suspended ? "Đã tạm dừng" : "Tự động cập nhật") + (lastSync ? " · Lần cuối " + lastSync : "");
}
function schedule() {
  clearTimeout(timer);
  if (paused || isMock || document.hidden) return;
  const busy = tasks.size || studies.some(s => active(s.status));
  timer = setTimeout(refresh, busy ? 2000 : 4000);
}
async function refresh() {
  clearTimeout(timer);
  if (loading) { queued = true; return; }
  loading = true;
  const version = revision;
  try {
    await Promise.all([...tasks].map(([uid, task]) => track(uid, task)));
    const [worklist, health] = await Promise.allSettled([
      request(studiesEndpoint), isMock ? null : request(apiBase + "/api/system/status"),
    ]);
    if (version !== revision) return;
    const data = worklist.value;
    const rows = Array.isArray(data) ? data : data?.studies;
    online = Array.isArray(rows) && rows.every(s => typeof s?.study_uid === "string");
    system(health.value);
    const warning = get("warning");
    warning.hidden = false;
    if (!online) {
      const demo = el("a", "Mở dữ liệu mẫu");
      demo.href = "?mock=1";
      warning.replaceChildren("Không tải được danh sách ca." + (lastSync ? " Đang hiển thị dữ liệu cũ." : ""),
        button("Thử lại", refresh), ...(isMock ? [] : [demo]));
    } else {
      studies = rows;
      for (const study of rows) {
        const task = tasks.get(study.study_uid);
        if (task && study.run_id === task.id && !active(study.status)) {
          tasks.delete(study.study_uid);
          feedback("Phân tích lại · " + (labels[study.status] || "Đã kết thúc"));
        }
      }
      lastSync = new Date().toLocaleTimeString("vi-VN");
      if (!isMock && enabled === null) warning.textContent = "Không xác định được trạng thái AI. Kiểm tra API và Redis.";
      else if (!isMock && !pacs) warning.textContent = "Mất kết nối Orthanc. Danh sách có thể thiếu ca mới.";
      else warning.hidden = true;
    }
    render();
    setSync();
    if (page !== "studies") {
      try {
        const result = isMock ? (mockAudit ??= await request("./audit.mock.json"))
          : await request(apiBase + "/api/audit?limit=100");
        renderAudit(result);
        get("audit-error").hidden = true;
      } catch {
        get("audit-error").hidden = false;
        get("audit-error").textContent = "Không thể cập nhật nhật ký. Hãy thử làm mới.";
      }
    }
  } finally {
    loading = false;
    if (queued) { queued = false; refresh(); } else schedule();
  }
}
for (const [key, label] of Object.entries(labels)) if (key !== "REVIEWED") get("status").add(new Option(label, key));
for (const btn of document.querySelectorAll("[data-page]")) {
  btn.prepend(icon(btn.dataset.page));
  btn.addEventListener("click", () => {
    page = btn.dataset.page;
    for (const tab of document.querySelectorAll("[data-page]")) {
      const current = tab.dataset.page === page;
      tab.setAttribute("aria-pressed", String(current));
      get(tab.dataset.page).hidden = !current;
    }
    get("audit-error").hidden = true;
    refresh();
  });
}
get("search").parentNode.prepend(icon("search"));
get("refresh").prepend(icon("refresh"));
get("search").addEventListener("input", render);
get("status").addEventListener("change", render);
get("refresh").addEventListener("click", refresh);
get("ai-toggle").addEventListener("click", toggle);
get("pause").addEventListener("click", () => {
  paused = !paused;
  setSync();
  if (paused) clearTimeout(timer); else refresh();
});
document.addEventListener("visibilitychange", () => {
  clearTimeout(timer);
  if (!document.hidden && !paused && !isMock) refresh();
});
for (const id of ["systems", "ai-toggle", "pause"]) get(id).hidden = isMock;
get("source").hidden = !isMock;
setSync();
refresh();
