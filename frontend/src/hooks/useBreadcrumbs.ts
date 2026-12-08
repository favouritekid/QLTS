// src/hooks/useBreadcrumbs.ts
/**
 * Custom hook for generating breadcrumb navigation
 * Automatically creates breadcrumbs from current pathname
 * Labels are resolved from navigation config
 * 
 * ENHANCED: Supports role-based dashboard routing for officers
 */
import { useMemo } from "react";
import { useAuth } from "@/hooks/useAuth";
import { DASHBOARD_PATH, homePathForRole } from "@/lib/auth/home-path";
import { findNavLabel } from "@/lib/navigation/visibility";

/**
 * Breadcrumb item type
 */
export interface BreadcrumbItem {
  label: string;
  href: string;
}

/**
 * Capitalizes first letter of each word
 * @param str - String to capitalize
 * @returns Capitalized string
 */
function capitalize(str: string): string {
  return str
    .split(" ")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

/**
 * Converts URL segment to readable label
 * @param segment - URL segment (e.g., "notification-rules")
 * @returns Readable label (e.g., "Notification Rules")
 */
function segmentToLabel(segment: string): string {
  // Handle special cases
  const specialCases: Record<string, string> = {
    // L5: tiếng Việt (đoạn đường không có mục menu riêng).
    admin: "Quản trị",
    dashboard: "Bảng điều khiển",
    leads: "Lead",
    notifications: "Thông báo",
    settings: "Cài đặt tài khoản",
    organization: "Đơn vị",
    users: "Người dùng",
    policies: "Vai trò và quyền",
    config: "Cấu hình",
    monitoring: "Giám sát",
    officer: "Hiệu suất tuyển sinh",
    // GĐ1b / GĐ2-F1: trang không có mục menu riêng ⇒ không tra được nhãn từ cấu hình điều hướng.
    "cross-review-grants": "Quyền duyệt chéo",
  };

  if (specialCases[segment]) {
    return specialCases[segment];
  }

  // Convert kebab-case to Title Case
  return capitalize(segment.replace(/-/g, " "));
}

/**
 * Custom hook that generates breadcrumbs from current pathname
 * @param pathname - Current URL pathname
 * @param maxItems - Maximum number of breadcrumb items to show (default: unlimited)
 * @returns Array of breadcrumb items
 *
 * @example
 * const breadcrumbs = useBreadcrumbs('/admin/notification-rules');
 * // Returns: [
 * //   { label: 'Dashboard', href: '/dashboard' },
 * //   { label: 'Admin', href: '/admin' },
 * //   { label: 'Notification Rules', href: '/admin/notification-rules' }
 * // ]
 */
export function useBreadcrumbs(pathname: string, maxItems?: number): BreadcrumbItem[] {
  const { user } = useAuth();
  
  // K6: trang chủ theo vai lấy từ MỘT bảng (`lib/auth/home-path.ts`); chưa có người dùng ⇒ giữ bí danh `/dashboard` (proxy rẽ
  // nó theo vai). Nhãn: bí danh = "Bảng điều khiển"; trang chủ khác = nhãn menu của chính trang ấy.
  const dashboardPath = user ? homePathForRole(user.role) : DASHBOARD_PATH;
  const dashboardLabel =
    dashboardPath === DASHBOARD_PATH ? "Bảng điều khiển" : (findNavLabel(dashboardPath) ?? "Trang chủ");

  return useMemo(() => {
    // Skip breadcrumbs for root paths
    if (!pathname || pathname === "/") {
      return [];
    }

    // Skip if already on the appropriate dashboard
    if (pathname === dashboardPath) {
      return [];
    }

    const segments = pathname.split("/").filter(Boolean);
    const breadcrumbs: BreadcrumbItem[] = [];

    // Always start with Dashboard (role-based)
    breadcrumbs.push({
      label: dashboardLabel,
      href: dashboardPath,
    });

    // Build breadcrumbs from path segments
    let currentPath = "";
    for (let i = 0; i < segments.length; i++) {
      const segment = segments[i];
      currentPath += `/${segment}`;

      // Skip adding "dashboard" segment if it's the first one (already added above)
      if (i === 0 && segment === "dashboard") {
        continue;
      }

      // Trang chủ của vai đã là mắt xích đầu (`dashboardPath`) — không thêm lần nữa (cán bộ: `/dashboard/officer`)
      if (currentPath === dashboardPath) {
        continue;
      }

      // Try to find label from navigation config first (một nguồn — `findNavLabel`)
      let label = findNavLabel(currentPath);

      // If not found in config, convert segment to readable label
      if (!label) {
        label = segmentToLabel(segment);
      }

      breadcrumbs.push({
        label,
        href: currentPath,
      });
    }

    // Limit breadcrumbs if maxItems is specified
    if (maxItems && breadcrumbs.length > maxItems) {
      // Keep first and last items, add ellipsis in between
      return [
        breadcrumbs[0],
        { label: "...", href: "#" },
        ...breadcrumbs.slice(-(maxItems - 2)),
      ];
    }

    return breadcrumbs;
  }, [pathname, maxItems, dashboardPath, dashboardLabel]);
}
