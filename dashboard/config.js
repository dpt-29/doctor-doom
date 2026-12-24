const params = new URLSearchParams(location.search);
export const isMock = params.get("mock") === "1";

// Chỉ cho phép đổi cổng dev trên máy cục bộ qua URL.
function localOrigin(key, fallback) {
  try {
    const url = new URL(params.get(key));
    if (["localhost", "127.0.0.1", "[::1]"].includes(url.hostname)
        && ["http:", "https:"].includes(url.protocol)) return url.origin;
  } catch { /* Dùng địa chỉ mặc định. */ }
  return fallback;
}
export const apiBase = localOrigin("api", "");
export const ohifBase = localOrigin("ohif", location.protocol + "//" + location.hostname + ":3001");
export const studiesEndpoint = isMock ? "./studies.mock.json" : apiBase + "/api/studies";
export function viewerUrl(study) {
  if (!/^\d+(\.\d+)*$/.test(study.study_uid) || study.study_uid.length > 64) return null;
  if (!params.has("ohif") && study.ohif_url) {
    try {
      const url = new URL(study.ohif_url, ohifBase);
      if (["http:", "https:"].includes(url.protocol)
          && url.searchParams.get("StudyInstanceUIDs") === study.study_uid) return url.href;
    } catch { /* Dựng liên kết theo UID. */ }
  }
  return ohifBase + "/viewer?StudyInstanceUIDs=" + encodeURIComponent(study.study_uid);
}
