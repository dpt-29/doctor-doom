const study = new URLSearchParams(location.search).get('study');
const seriesUID = new URLSearchParams(location.search).get('series');
document.querySelector('#dashboard').href = location.protocol + '//' + location.hostname + ':3000/';
const state = document.querySelector('#state');
const value = (item, tag) => item?.[tag]?.Value?.[0];
const children = item => item?.['0040A730']?.Value ?? [];
const concept = item => value(item, '0040A043');
function append(parent, tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  parent.append(node);
  return node;
}
async function get(path) {
  const response = await fetch(path, {headers: {Accept: 'application/dicom+json'}});
  if (!response.ok) throw new Error('Không tải được báo cáo từ PACS.');
  return response.json();
}
function display(report) {
  const article = append(document.querySelector('#reports'), 'article', '');
  append(article, 'h2', value(report, '0008103E') || 'Báo cáo SR');
  append(article, 'p', [value(report, '0040A491'), value(report, '0040A493')].filter(Boolean).join(' · '));
  const when = [value(report, '00080023'), value(report, '00080033')].filter(Boolean);
  if (when.length) append(article, 'small', 'Ngày và giờ tạo (DICOM) · ' + when.join(' '));
  let shown = 0;
  function visit(item) {
    const content = children(item);
    if (value(concept(item), '00080100') === '125007') {
      const group = append(article, 'section', '');
      const tracking = content.find(child => value(concept(child), '00080100') === '112039');
      append(group, 'h3', value(tracking, '0040A160') || 'Nhóm số đo');
      const list = append(group, 'ul', '');
      for (const child of content.filter(c => value(c, '0040A040') === 'NUM')) {
        const number = value(child, '0040A300');
        const name = value(concept(child), '00080104');
        const unit = value(value(number, '004008EA'), '00080100');
        append(list, 'li', (name === 'Diameter' ? 'Đường kính' : name === 'Volume' ? 'Thể tích' : name) + ' · ' + (value(number, '0040A30A') ?? '—') + ' ' + (unit === 'mm3' ? 'mm³' : unit || ''));
        shown++;
      }
    } else if (value(item, '0040A040') === 'TEXT' && value(concept(item), '00080104') === 'Summary') {
      append(article, 'p', value(item, '0040A160'));
      shown++;
    } else content.forEach(visit);
  }
  visit(report);
  if (!shown) append(article, 'p', 'Báo cáo này chưa có nhóm số đo hiển thị được.');
}
async function load() {
  if (!study || !/^\d+(\.\d+)*$/.test(study) || study.length > 64) throw new Error('Mã ca không hợp lệ.');
  const viewer = document.querySelector('#viewer');
  viewer.href = '/viewer?StudyInstanceUIDs=' + encodeURIComponent(study);
  viewer.hidden = false;
  document.querySelector('#uid').textContent = 'UID · ' + study;
  const path = '/dicom-web/studies/' + study + '/series';
  const series = await get(path);
  const reports = series.filter(s => value(s, '00080060') === 'SR'
    && (!seriesUID || value(s, '0020000E') === seriesUID));
  const items = [];
  for (const sr of reports) {
    const metadata = await get(path + '/' + encodeURIComponent(value(sr, '0020000E')) + '/metadata');
    items.push(...metadata);
  }
  const stamp = report => (value(report, '00080023') || '') + (value(report, '00080033') || '');
  items.sort((a, b) => stamp(b).localeCompare(stamp(a))).forEach(display);
  state.textContent = items.length ? items.length + ' báo cáo từ PACS · Mới nhất trước. Mỗi lần chạy có thể có báo cáo riêng.' : 'Ca này chưa có SR.';
}
load().catch(error => {state.textContent = error.message;});
