import { studiesEndpoint, isMock } from "./config.js";

const labels = { COMPLETED: "Hoàn tất", PROCESSING: "Đang xử lý", SKIPPED: "Bỏ qua", FAILED: "Thất bại", QUEUED: "Đang chờ", PENDING: "Chưa xử lý" };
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
  } catch { return null; }
}
function studyRow(study) {
  const row = element("tr");
  const identity = row.insertCell();
  const details = element("details");
  details.append(element("summary", study.patient_id || "Chưa có mã bệnh nhân"));
  details.append(element("small", study.study_uid, "uid"));
  if (study.reason) details.append(element("small", study.reason));
  for (const [step, seconds] of Object.entries(study.step_seconds || {})) {
    if (Number.isFinite(seconds)) details.append(element("small", step + " · " + seconds.toLocaleString("vi-VN") + " giây"));
  }
  identity.append(details);
  const state = Object.hasOwn(labels, study.status) ? study.status : "";
  row.insertCell().append(element("span", labels[state] || "Chưa xác định", "tag " + state.toLowerCase()));
  row.insertCell().textContent = Number.isInteger(study.n_findings) ? String(study.n_findings) : "—";
  const cell = row.insertCell();
  const href = viewerUrl(study.ohif_url);
  if (href) {
    const link = element("a", "Mở trong OHIF", "open");
    link.href = href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.setAttribute("aria-label", "Mở trong OHIF · " + (study.patient_id || study.study_uid));
    cell.append(link);
  } else cell.textContent = "Chưa có liên kết";
  return row;
}
function renderRows() {
  const query = get("search").value.trim().toLowerCase();
  const status = get("status").value;
  const visible = studies.filter(s => (!status || s.status === status) &&
    [s.patient_id, s.study_uid].some(value => String(value ?? "").toLowerCase().includes(query)));
  get("rows").replaceChildren(...visible.map(studyRow));
  get("message").textContent = visible.length ? "Hiển thị " + visible.length + " / " + studies.length + " ca" :
    studies.length ? "Không có ca phù hợp với bộ lọc." : "Chưa có ca chụp.";
}
function renderOverview() {
  const groups = [["Tổng số ca", studies.length], ...Object.entries(labels)
    .filter(([key], index) => index < 4 || studies.some(s => s.status === key))
    .map(([key, label]) => [label, studies.filter(s => s.status === key).length])];
  get("overview").replaceChildren(...groups.map(([label, count]) => {
    const item = element("div", null, "metric");
    item.append(element("span", label), element("strong", count));
    return item;
  }));
}
async function load() {
  get("retry").hidden = true;
  get("search").disabled = get("status").disabled = true;
  get("message").textContent = "Đang tải danh sách ca…";
  try {
    const response = await fetch(studiesEndpoint, {headers: {Accept: "application/json"}, cache: "no-store"});
    if (!response.ok) throw new Error("HTTP " + response.status);
    const payload = await response.json();
    const rows = Array.isArray(payload) ? payload : payload?.studies;
    if (!Array.isArray(rows) || rows.some(s => !s || typeof s.study_uid !== "string")) throw new Error("Dữ liệu ca không hợp lệ");
    studies = rows;
    renderOverview();
    renderRows();
    get("search").disabled = get("status").disabled = false;
  } catch {
    get("message").textContent = "Không tải được danh sách ca. Hãy kiểm tra nguồn dữ liệu rồi thử lại.";
    get("retry").hidden = false;
  }
}
get("source").textContent = isMock ? "Dữ liệu mẫu" : "Backend API";
get("description").textContent = isMock ? "Trạng thái mô phỏng. Mở từng ca demo trong Orthanc bằng OHIF local." : "Trạng thái phân tích và kết quả theo từng ca chụp.";
for (const [value, label] of Object.entries(labels)) get("status").add(new Option(label, value));
get("search").addEventListener("input", renderRows);
get("status").addEventListener("change", renderRows);
get("retry").addEventListener("click", load);
load();
