// src/lib/auth/route-config.ts
/**
 * Navigation Guard Configuration
 *
 * Bảng quyền truy cập theo tuyến (`routeAccessConfig` / `checkRouteAccess`) đã XOÁ (owner 08-12-2026, mục 17): không có nơi gọi nào
 * trong mã sản phẩm, và nó lệch với tầng chặn thật. "Ai vào được tuyến nào" do `proxy.ts` quyết; "vai nào về đâu" do
 * `lib/auth/home-path.ts` (`homePathForRole`).
 */

import { homePathForRole } from "@/lib/auth/home-path";

export type UserRole = "admin" | "manager" | "officer";

/**
 * Role hierarchy - higher number = more permissions
 */
export const roleHierarchy: Record<UserRole, number> = {
  admin: 3,
  manager: 2,
  officer: 1,
};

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

/**
 * Public routes that don't require authentication
 */
export const publicRoutes = ["/login", "/register", "/forgot-password", "/reset-password"];

/**
 * Check if path is a public route
 */
export function isPublicRoute(path: string): boolean {
  return publicRoutes.some((route) => path.startsWith(route));
}
