/**
 * Tests for auth route configuration.
 *
 * Covers:
 * - Public route detection
 * - Default dashboard per role
 *
 * Các ca của `checkRouteAccess` (bảng quyền theo tuyến — mã chết, owner 08-12-2026 mục 17) đã xoá cùng hàm.
 */
import { describe, it, expect } from "vitest";
import {
  isPublicRoute,
  getDefaultDashboard,
  publicRoutes,
} from "./route-config";

describe("isPublicRoute", () => {
  it("identifies login as public", () => {
    expect(isPublicRoute("/login")).toBe(true);
  });

  it("identifies register as public", () => {
    expect(isPublicRoute("/register")).toBe(true);
  });

  it("identifies forgot-password as public", () => {
    expect(isPublicRoute("/forgot-password")).toBe(true);
  });

  it("identifies reset-password as public", () => {
    expect(isPublicRoute("/reset-password")).toBe(true);
  });

  it("identifies dashboard as NOT public", () => {
    expect(isPublicRoute("/dashboard")).toBe(false);
  });

  it("identifies admin as NOT public", () => {
    expect(isPublicRoute("/admin")).toBe(false);
  });
});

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

describe("publicRoutes constant", () => {
  it("contains expected routes", () => {
    expect(publicRoutes).toContain("/login");
    expect(publicRoutes).toContain("/register");
    expect(publicRoutes).toContain("/forgot-password");
    expect(publicRoutes).toContain("/reset-password");
  });

  it("does not contain protected routes", () => {
    expect(publicRoutes).not.toContain("/dashboard");
    expect(publicRoutes).not.toContain("/admin");
  });
});
