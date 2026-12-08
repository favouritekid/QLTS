// src/lib/auth/route-config.ts
/**
 * Navigation Guard Configuration
 *
 * Bảng quyền truy cập theo tuyến (`routeAccessConfig` / `checkRouteAccess`) đã XOÁ (owner 08-12-2026, mục 17): không có nơi gọi nào
 * trong mã sản phẩm, và nó lệch với tầng chặn thật. "Ai vào được tuyến nào" do `proxy.ts` quyết; "vai nào về đâu" do
 * `lib/auth/home-path.ts` (`homePathForRole`).
 *
 * Các export còn lại không có nơi dùng ở mã sản phẩm cũng đã XOÁ (owner 08-12-2026, quyết định 3): kiểu `UserRole`, `roleHierarchy`
 * (không ai dùng, kể cả test), `publicRoutes` / `isPublicRoute` (chỉ test của chính tệp này dùng — tuyến công khai do `proxy.ts` quyết).
 */

import { homePathForRole } from "@/lib/auth/home-path";

/**
 * Get the default dashboard path for a given role
 * @param role User's role
 * @returns Dashboard path
 */
export function getDefaultDashboard(role: string): string {
  // K6: không còn bảng riêng — bản cũ trả `/dashboard` cho MỌI vai ngoài cán bộ (kể cả vai lạ = fail-open). Một nguồn:
  // `lib/auth/home-path.ts`. (Hàm này hiện chưa có nơi gọi ngoài test; giữ để không ai nối lại vào bảng cũ.)
  return homePathForRole(role);
}
