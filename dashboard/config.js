// Đổi sang URL GET /api/studies khi backend của B sẵn sàng.
// Với CORS mặc định, mở dashboard bằng http://localhost:3000.
export const studiesEndpoint = "./studies.mock.json";
export const isMock = studiesEndpoint === "./studies.mock.json";
