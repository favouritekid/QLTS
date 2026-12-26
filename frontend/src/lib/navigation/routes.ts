/**
 * Navigation Routes Configuration
 * Centralized route definitions with metadata for breadcrumbs and back navigation
 *
 * ENHANCED: Now auto-generates breadcrumbs from navigation.ts config
 * Falls back to manual route definitions for backward compatibility
 */

import { findNavLabel } from "@/lib/navigation/visibility";

/**
 * L5 (commit B menu 03-12): nhãn breadcrumb của trang CÓ mục menu lấy từ chính menu (một nguồn — đổi tên menu thì breadcrumb
 * đổi theo); `fallback` chỉ dùng khi trang không còn mục menu.
 */
const navLabel = (path: string, fallback: string): string => findNavLabel(path) ?? fallback;

/** Nhãn gốc của breadcrumb (trang bắt đầu). */
export const DASHBOARD_CRUMB_LABEL = "Bảng điều khiển";

export interface RouteConfig {
  path: string;
  label: string;
  parent?: string;
  backTo?: string; // Explicit back navigation override
  hasNoPage?: boolean; // Bậc của đường dẫn không có trang (`PATHS_WITHOUT_PAGE`) ⇒ breadcrumb vẽ chữ thường
}

/**
 * Route definitions with hierarchy information
 * Used for breadcrumbs and back button navigation
 */
export const routes: Record<string, RouteConfig> = {
  // Dashboard
  dashboard: {
    path: "/dashboard",
    label: DASHBOARD_CRUMB_LABEL,
  },

  // Leads
  leads: {
    path: "/leads",
    label: navLabel("/leads", "Danh sách lead"),
    parent: "dashboard",
  },
  leadDetail: {
    path: "/leads/[id]",
    label: "Chi tiết lead",
    parent: "leads",
    backTo: "/leads",
  },
  leadsPipeline: {
    path: "/leads/pipeline",
    label: navLabel("/leads/pipeline", "Bảng tiến trình lead"),
    parent: "dashboard",
  },

  // Admin - Pipeline Management
  adminPipeline: {
    path: "/admin/pipeline",
    label: navLabel("/admin/pipeline", "Giai đoạn lead"),
    parent: "dashboard",
  },

  // Admin - Users
  adminUsers: {
    path: "/admin/users",
    label: navLabel("/admin/users", "Người dùng"),
    parent: "dashboard",
  },

  // Admin - Organization
  adminOrganization: {
    path: "/admin/organization",
    label: navLabel("/admin/organization", "Đơn vị và ngành đào tạo"),
    parent: "dashboard",
  },

  // Admin - Policies
  adminPolicies: {
    path: "/admin/policies",
    label: navLabel("/admin/policies", "Vai trò và quyền"),
    parent: "dashboard",
  },

  // Settings
  settings: {
    path: "/settings",
    label: "Cài đặt tài khoản",
    parent: "dashboard",
  },
  // Trang con của Cài đặt và trang hồ sơ cá nhân — không có mục menu (`ACCOUNT_PATHS`). MỘT nguồn nhãn: breadcrumb, "Trang gần đây",
  // Ctrl+K, thẻ của thanh Cài đặt (`SettingsNav`), tiêu đề trang hồ sơ (`ProfileClient`) và mục menu tài khoản (`NavUser`) đều đọc ở
  // đây (`getExactRouteConfig` / `routes.<khoá>.label`). Trước đây rơi xuống đoạn đường viết hoa: "Security", "Mfa", "Profile",
  // "Notifications". Chữ do owner duyệt 08-12.
  settingsSecurity: {
    path: "/settings/security",
    label: "Bảo mật tài khoản",
    parent: "settings",
  },
  settingsMfa: {
    path: "/settings/mfa",
    label: "Xác thực hai lớp",
    parent: "settings",
  },
  settingsNotifications: {
    path: "/settings/notifications",
    label: "Cài đặt thông báo",
    parent: "settings",
  },
  profile: {
    path: "/profile",
    label: "Hồ sơ cá nhân",
    parent: "dashboard",
  },

  // Notifications
  notifications: {
    path: "/notifications",
    label: navLabel("/notifications", "Thông báo của tôi"),
    parent: "dashboard",
  },

  // Finance — hub & spoke quanh "Thu học phí"
  // Workspace /finance/invoices là hub (có trong sidebar); trang chi tiết khoản
  // phí / hóa đơn là spoke. Khai báo tường minh để breadcrumb đi qua hub thật,
  // KHÔNG rơi vào auto-generation trỏ /finance/fees (trang redirect, mồ côi nav).
  // Lưu ý: nút "Quay lại hồ sơ" trên trang chi tiết mới là đường về đúng drawer
  // (?from=profile:<id>); breadcrumb chỉ đưa về hub workspace.
  financeWorkspace: {
    path: "/finance/invoices",
    label: navLabel("/finance/invoices", "Thu học phí"),
    parent: "dashboard",
  },
  financeFeeDetail: {
    path: "/finance/fees/[feeId]",
    label: "Chi tiết khoản phí",
    parent: "financeWorkspace",
  },
  financeInvoiceDetail: {
    path: "/finance/invoices/[invoiceId]",
    label: "Chi tiết hóa đơn",
    parent: "financeWorkspace",
  },
};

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
    dashboard: DASHBOARD_CRUMB_LABEL,
    leads: "Lead",
    notifications: "Thông báo",
    settings: "Cài đặt tài khoản",
    organization: "Đơn vị",
    users: "Người dùng",
    policies: "Vai trò và quyền",
    config: "Cấu hình",
    monitoring: "Giám sát",
    pipeline: "Tiến trình",
    finance: "Tài chính",
    reports: "Báo cáo",
    sessions: "Phiên đăng nhập",
    runs: "Lượt kiểm",
  };

  if (specialCases[segment]) {
    return specialCases[segment];
  }

  // Convert kebab-case to Title Case
  return segment
    .split("-")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

/** Mẫu đường có tham số (`/leads/[id]`) ⇒ biểu thức khớp trọn đường thật (mỗi `[…]` là một đoạn). */
const toPathRegex = (path: string): RegExp => new RegExp(`^${path.replace(/\[([^\]]+)\]/g, "[^/]+")}$`);

/**
 * Bậc đường dẫn KHÔNG có `page.tsx`: breadcrumb tự sinh từ từng đoạn của đường, nên bậc này mà thành liên kết là dẫn tới trang 404.
 * `Breadcrumbs.khong-co-trang.test.tsx` quét `app/(dashboard)` và khoá danh sách này bằng ĐÚNG tập bậc thiếu trang (thừa / thiếu ⇒ đỏ).
 */
export const PATHS_WITHOUT_PAGE = [
  "/admin/notification-rules/[id]",
  "/dashboard/drilldown",
  "/reports",
  "/review-sessions/[sessionId]/runs",
] as const;

const pathWithoutPageRegexes = PATHS_WITHOUT_PAGE.map(toPathRegex);

// ✅ PERFORMANCE: Pre-compile RegExp patterns for dynamic routes (created once, reused)
interface DynamicRouteMatch {
  route: RouteConfig;
  regex: RegExp;
}

const dynamicRoutePatterns: DynamicRouteMatch[] = Object.values(routes)
  .filter((route) => route.path.includes("["))
  .map((route) => ({
    route,
    regex: toPathRegex(route.path),
  }));

// ✅ PERFORMANCE: Pre-built Map for O(1) exact route lookups
const exactRouteMap = new Map<string, RouteConfig>(
  Object.values(routes)
    .filter((route) => !route.path.includes("["))
    .map((route) => [route.path, route])
);

/**
 * Route KHÔNG tham số khớp NGUYÊN VĂN `pathname` (tra đúng `exactRouteMap`), không xét route động. Trang chi tiết có tham số
 * (`/leads/12`) ⇒ `null`: một nhãn tĩnh phủ lên mọi hồ sơ làm các mục "Gần đây" / Ctrl+K trùng nhau. Dùng khi chỉ cần nhãn của
 * trang CỐ ĐỊNH (vd. trang tài khoản).
 */
export function getExactRouteConfig(pathname: string): RouteConfig | null {
  return exactRouteMap.get(pathname) ?? null;
}

/**
 * Get route config by pathname
 * Handles dynamic routes with parameters
 */
export function getRouteConfig(pathname: string): RouteConfig | null {
  // O(1) exact match first via Map
  const exactMatch = getExactRouteConfig(pathname);
  if (exactMatch) return exactMatch;

  // Match dynamic routes using pre-compiled RegExp patterns
  const dynamicMatch = dynamicRoutePatterns.find(({ regex }) => regex.test(pathname));

  return dynamicMatch?.route || null;
}

/**
 * Get breadcrumb trail for a given pathname
 * ENHANCED: Auto-generates breadcrumbs from pathname if not in routes config
 */
export function getBreadcrumbs(pathname: string): RouteConfig[] {
  // Skip breadcrumbs for root paths
  if (!pathname || pathname === "/" || pathname === "/dashboard") {
    return [];
  }

  // Try to get from manual route config first (backward compatibility)
  const current = getRouteConfig(pathname);
  if (current) {
    const breadcrumbs: RouteConfig[] = [current];

    let parentKey = current.parent;
    while (parentKey) {
      const parent = routes[parentKey];
      if (!parent) break;

      breadcrumbs.unshift(parent);
      parentKey = parent.parent;
    }

    return breadcrumbs;
  }

  // AUTO-GENERATION: Build breadcrumbs from pathname segments
  const segments = pathname.split("/").filter(Boolean);
  const breadcrumbs: RouteConfig[] = [];

  // Always start with Dashboard (unless we're already on dashboard)
  if (pathname !== "/dashboard") {
    breadcrumbs.push({
      path: "/dashboard",
      label: DASHBOARD_CRUMB_LABEL,
    });
  }

  // Build breadcrumbs from path segments
  // Skip first segment if it's "dashboard" since we already added it above
  let currentPath = "";
  const startIndex = segments[0] === "dashboard" ? 1 : 0;
  
  for (let i = startIndex; i < segments.length; i++) {
    const segment = segments[i];
    currentPath = i === 0 ? `/${segment}` : `${currentPath}/${segment}`;
    
    // For dashboard subpaths, build the full path correctly
    if (segments[0] === "dashboard" && i >= 1) {
      currentPath = `/dashboard/${segments.slice(1, i + 1).join("/")}`;
    }

    // Try to find label from navigation config first (một nguồn — `findNavLabel`)
    let label = findNavLabel(currentPath);

    // If not found in config, convert segment to readable label
    if (!label) {
      label = segmentToLabel(segment);
    }

    const path = currentPath;
    const hasNoPage = pathWithoutPageRegexes.some((regex) => regex.test(path));
    breadcrumbs.push({ path, label, ...(hasNoPage ? { hasNoPage } : {}) });
  }

  return breadcrumbs;
}

/**
 * Get back navigation path for a given pathname
 */
export function getBackPath(pathname: string): string | null {
  const current = getRouteConfig(pathname);
  if (!current) return null;

  // Use explicit backTo if defined
  if (current.backTo) return current.backTo;

  // Otherwise, use parent route
  if (current.parent) {
    const parent = routes[current.parent];
    return parent?.path || null;
  }

  return null;
}
