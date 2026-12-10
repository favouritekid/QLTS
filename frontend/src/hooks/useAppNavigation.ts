// src/hooks/useAppNavigation.ts
/**
 * Custom hook for configuration-driven navigation
 * Handles the path layer (L3b) and active state detection
 */
import { useMemo, useCallback } from "react";
import { usePathname } from "next/navigation";
import { useSessionIdentity } from "@/hooks/useSessionIdentity";
import { navigationConfig } from "@/lib/config/navigation";
import { filterNavigationByPath } from "@/lib/navigation/visibility";
import type { NavGroup } from "@/types/navigation";

/**
 * Hook return type
 */
interface UseAppNavigationReturn {
  navigation: NavGroup[];
  /** Vai dùng cho lớp đường (đã qua cổng hydrate — lần render đầu luôn `null`, như máy chủ). */
  role: string | null;
  /**
   * Người dùng ĐÃ qua cổng hydrate (lần render đầu `null`) — CÙNG người với lớp đường. Truy vấn menu máy chủ
   * (`useNavigationPermissions`) lấy danh tính từ đây để khoá đệm và lớp đường không bao giờ lệch người (lượt L2); ba cờ của
   * trang và API năm lấy từ CÙNG nguồn `useSessionIdentity` (Codex L2 lượt 1 — Q1 (b)).
   */
  user: { id?: number | null; role?: string | null } | null;
  isActive: (href: string, matchPath?: string[], excludePaths?: string[]) => boolean;
}

/**
 * Custom hook that provides the navigation catalog after the path layer
 * and helper function to determine active state
 *
 * @returns {UseAppNavigationReturn} Filtered navigation and isActive helper
 *
 * @example
 * const { navigation, isActive } = useAppNavigation();
 */
export function useAppNavigation(): UseAppNavigationReturn {
  // Danh tính qua cổng hydrate THEO TỪNG INSTANCE (`useSessionIdentity` giữ `useHasMounted()` — `useState` +
  // `useEffect` — nên MỖI lời gọi `useAppNavigation()` có cờ RIÊNG). Lần render client ĐẦU TIÊN của chính instance
  // đó luôn thấy `user = null`, đúng như server đã render, kể cả khi instance ấy mount ở một biên <Suspense> được
  // ghép muộn (AppSidebar vs MobileBottomNav).
  //
  // Cờ TOÀN CỤC (biến cấp module) KHÔNG đủ: instance mount muộn sẽ thấy cờ đã
  // bật ngay ở lần render đầu của nó → lệch lại với HTML server.
  //
  // Người = cùng luật `useAuth().user` nhưng qua hook NHẸ (`useSessionUser`): không observer `/users/me`, không thông báo,
  // không `useRouter` (Codex L2 lượt 1 — Q1 (b)).
  const { user } = useSessionIdentity();
  const pathname = usePathname();

  const role = user?.role ?? null;

  /**
   * Lớp ĐƯỜNG (L3b bản 2 §3 D1) qua hàm THUẦN một nguồn (`lib/navigation/visibility.ts` — R121): mục chỉ còn khi cổng vào
   * trang (`canRoleOpenPath`, `lib/auth/route-access.ts`) KHÔNG đẩy vai này đi; đệ quy trang con. Không còn luật vai theo
   * mục. Danh sách máy chủ lọc ở bước sau (`useVisibleNavigation`).
   */
  const navigation = useMemo((): NavGroup[] => filterNavigationByPath(navigationConfig.groups, role), [role]);

  /**
   * Determines if a navigation item should be marked as active
   * Handles exact matches, child paths, custom matchPath, and excludePaths
   *
   * @param href - The navigation item's href
   * @param matchPath - Optional array of additional paths that should activate this item
   * @param excludePaths - Optional array of paths to exclude from activation
   * @returns true if the item should be marked as active
   *
   * @example
   * // Basic usage
   * isActive('/dashboard')
   *
   * // With custom match paths
   * isActive('/users', ['/users/profile', '/users/settings'])
   *
   * // With exclusions (fixes parent active state when on child route)
   * isActive('/leads', undefined, ['/leads/pipeline'])
   */
  const isActive = useCallback(
    (href: string, matchPath?: string[], excludePaths?: string[]): boolean => {
      // First, check if current path is in excludePaths
      if (excludePaths && excludePaths.length > 0) {
        const isExcluded = excludePaths.some((excludePath) => {
          if (pathname === excludePath) return true;
          // Also check if pathname starts with excludePath (for nested routes)
          if (excludePath !== "/" && pathname.startsWith(excludePath + "/")) {
            return true;
          }
          return false;
        });

        // If current path is excluded, return false immediately
        if (isExcluded) return false;
      }

      // Exact match
      if (pathname === href) return true;

      // Check custom matchPath
      if (matchPath && matchPath.length > 0) {
        const isMatched = matchPath.some((path) => {
          if (pathname === path) return true;
          // Match child paths
          if (path !== "/" && pathname.startsWith(path + "/")) {
            return true;
          }
          return false;
        });
        if (isMatched) return true;
      }

      // Never match root with startsWith
      if (href === "/") return false;

      // Match child paths (pathname starts with href + "/")
      return pathname.startsWith(href + "/");
    },
    [pathname]
  );

  return {
    navigation,
    role,
    user: user ?? null,
    isActive,
  };
}
