/**
 * Tests for auth route configuration.
 *
 * Covers:
 * - Default dashboard per role
 *
 * Các ca của `checkRouteAccess` (bảng quyền theo tuyến — mã chết, owner 08-12-2026 mục 17) đã xoá cùng hàm; các ca của `isPublicRoute` /
 * `publicRoutes` (8 ca — chỉ khoá chính hai export ấy, không nơi nào trong mã sản phẩm dùng; owner 08-12-2026 quyết định 3) đã xoá cùng chúng.
 */
import { describe, it, expect } from "vitest";
import { getDefaultDashboard } from "./route-config";

describe("getDefaultDashboard", () => {
  it("returns /dashboard/officer for officer role", () => {
    expect(getDefaultDashboard("officer")).toBe("/dashboard/officer");
  });

  it("returns /dashboard for admin role", () => {
    expect(getDefaultDashboard("admin")).toBe("/dashboard");
  });

  // Owner 05-12-2026 (a): Quản lý về trang Hiệu suất tuyển sinh (cũ: /dashboard — trang đó 403 với Quản lý).
  it("returns /dashboard/officer for manager role", () => {
    expect(getDefaultDashboard("manager")).toBe("/dashboard/officer");
  });

  // K6: kỳ vọng ĐỔI có chủ đích. Trước: vai lạ ra `/dashboard` (trang quản trị — fail-open). Giờ cùng bảng với proxy /
  // postLoginTarget (`lib/auth/home-path.ts`): vai lạ ra trang dự phòng `/profile`.
  it("returns the /profile fallback for unknown role (not the admin dashboard)", () => {
    expect(getDefaultDashboard("unknown")).toBe("/profile");
  });
});
