// Mặc định nối trực tiếp vào Backend API thật ở cổng 8000.
// Mở http://localhost:3000/?mock=1 để xem dữ liệu mẫu tĩnh khi chưa bật backend.
export const isMock = new URLSearchParams(location.search).get("mock") === "1";
export const apiBase = "http://localhost:8000";
export const studiesEndpoint = isMock ? "./studies.mock.json" : `${apiBase}/api/studies`;
