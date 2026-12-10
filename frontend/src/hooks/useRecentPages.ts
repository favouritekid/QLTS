// src/hooks/useRecentPages.ts
/**
 * Custom hook for tracking recently visited pages
 * Provides quick access to frequently used pages in navigation
 */
import { useState, useEffect, useCallback, useMemo } from "react";
import { usePathname } from "next/navigation";
import { useVisibleNavigation } from "@/hooks/useVisibleNavigation";
import { getExactRouteConfig } from "@/lib/navigation/routes";
import { findNavLabel, isPathVisible, navTargetOf } from "@/lib/navigation/visibility";

const STORAGE_KEY = "recent-pages";
const MAX_RECENT_ITEMS = 5;
// ✅ VERSIONING: Increment when RecentPage schema changes
const STORAGE_VERSION = 1;

interface VersionedStorage {
  version: number;
  data: RecentPage[];
}

/**
 * Recent page item type
 */
export interface RecentPage {
  path: string;
  label: string;
  timestamp: number;
  visits: number;
}

/**
 * Nhãn ĐÃ BIẾT của một đường: nhãn mục menu (`findNavLabel`) rồi nhãn khai báo ở `routes.ts` — CHỈ cho route KHÔNG tham số, khớp
 * nguyên văn (`getExactRouteConfig`). Trang tài khoản (`/settings`) không có mục menu nên trước đây rơi xuống nhánh viết hoa đoạn
 * đường ("Settings") trong khi breadcrumb ghi "Cài đặt tài khoản". Trang chi tiết có tham số (`/leads/12`) KHÔNG lấy nhãn tĩnh
 * của route động ("Chi tiết lead"): mọi hồ sơ cùng một nhãn thì "Gần đây" nhiều dòng giống hệt và người dùng không phân biệt được
 * (Ctrl+K đã định danh mục theo `item.id` nên hai mục cùng nhãn không còn bị cmdk gộp). Chúng giữ nhãn như bản trước (nhánh viết hoa
 * lúc ghi, nhãn đã lưu lúc đọc). Không biết ⇒ `null`.
 */
function knownPathLabel(path: string): string | null {
  return findNavLabel(path) ?? getExactRouteConfig(path)?.label ?? null;
}

/**
 * Convert pathname to readable label
 */
function pathToLabel(path: string): string {
  // Nhãn đã biết trước (một nguồn — menu rồi `routes.ts`)
  const knownLabel = knownPathLabel(path);
  if (knownLabel) return knownLabel;

  // Fallback: convert path to readable text
  const segments = path.split("/").filter(Boolean);
  const lastSegment = segments[segments.length - 1];

  return lastSegment
    .split("-")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

/**
 * Load recent pages from localStorage (with versioning)
 */
function loadRecentPages(): RecentPage[] {
  if (typeof window === "undefined") return [];

  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored) {
      const parsed = JSON.parse(stored);

      // ✅ VERSIONING: Check version and reset if mismatched
      if (parsed?.version !== STORAGE_VERSION) {
        localStorage.removeItem(STORAGE_KEY);
        return [];
      }

      return Array.isArray(parsed.data) ? parsed.data : [];
    }
  } catch (error) {
    console.warn("Failed to load recent pages from localStorage:", error);
    localStorage.removeItem(STORAGE_KEY);
  }

  return [];
}

/**
 * Save recent pages to localStorage (with versioning)
 */
function saveRecentPages(pages: RecentPage[]): void {
  if (typeof window === "undefined") return;

  try {
    // ✅ VERSIONING: Store with version for schema compatibility
    const versioned: VersionedStorage = {
      version: STORAGE_VERSION,
      data: pages,
    };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(versioned));
  } catch (error) {
    console.warn("Failed to save recent pages to localStorage:", error);
  }
}

/**
 * Check if a path should be tracked
 * Skip certain paths like root, auth pages, etc.
 */
function shouldTrackPath(path: string): boolean {
  // Skip root and dashboard
  if (path === "/" || path === "/dashboard") return false;

  // Skip auth pages
  if (path.startsWith("/login") || path.startsWith("/register")) return false;

  // Skip settings (could be noisy)
  // Uncomment if you want to skip settings pages
  // if (path.startsWith("/settings")) return false;

  return true;
}

/**
 * Hook return type
 */
interface UseRecentPagesReturn {
  /**
   * List of recent pages sorted by timestamp (most recent first)
   */
  recentPages: RecentPage[];
  /**
   * Clear all recent pages
   */
  clearRecent: () => void;
  /**
   * Remove a specific page from recent
   */
  removePage: (path: string) => void;
}

/**
 * Custom hook that tracks and manages recently visited pages
 *
 * Features:
 * - Automatic tracking of page visits
 * - Persistent storage in localStorage
 * - Smart sorting (most recent + most visited)
 * - Configurable max items
 * - SSR-safe
 *
 * @param maxItems - Maximum number of recent items to keep (default: 5)
 * @returns {UseRecentPagesReturn} Recent pages management
 *
 * @example
 * const { recentPages, clearRecent } = useRecentPages();
 *
 * {recentPages.map(page => (
 *   <Link key={page.path} href={page.path}>
 *     {page.label}
 *   </Link>
 * ))}
 */
export function useRecentPages(maxItems: number = MAX_RECENT_ITEMS): UseRecentPagesReturn {
  const pathname = usePathname();
  // R121.1 — CÙNG danh sách menu đã lọc (lớp đường + danh sách máy chủ) của thanh bên.
  const { navigation: visibleNavigation, role } = useVisibleNavigation();
  // Start with empty state to match SSR output
  const [recentPages, setRecentPages] = useState<RecentPage[]>([]);
  // Track hydration state with useState to trigger re-render
  const [isHydrated, setIsHydrated] = useState(false);

  // Load from localStorage AFTER mount (client-side only)
  useEffect(() => {
    const stored = loadRecentPages();
    // Use queueMicrotask to avoid synchronous setState in effect
    queueMicrotask(() => {
      setRecentPages(stored);
      setIsHydrated(true);
    });
  }, []);

  // Track current page visit
  useEffect(() => {
    if (!isHydrated || !pathname || !shouldTrackPath(pathname)) {
      return;
    }

    // Use queueMicrotask to defer state update and avoid synchronous setState warning
    queueMicrotask(() => {
      setRecentPages((prev) => {
        const existing = prev.find((p) => p.path === pathname);

        if (existing) {
          // Update existing entry
          const updated = prev.map((p) =>
            p.path === pathname
              ? {
                  ...p,
                  timestamp: Date.now(),
                  visits: p.visits + 1,
                }
              : p
          );

          // Sort by timestamp (most recent first)
          const sorted = updated.sort((a, b) => b.timestamp - a.timestamp);
          saveRecentPages(sorted);
          return sorted;
        } else {
          // Add new entry
          const label = pathToLabel(pathname);
          const newPage: RecentPage = {
            path: pathname,
            label,
            timestamp: Date.now(),
            visits: 1,
          };

          const updated = [newPage, ...prev].slice(0, maxItems);
          saveRecentPages(updated);
          return updated;
        }
      });
    });
  }, [pathname, maxItems, isHydrated]);

  /**
   * Clear all recent pages
   */
  const clearRecent = useCallback(() => {
    setRecentPages([]);
    saveRecentPages([]);
  }, []);

  /**
   * Remove a specific page from recent
   */
  const removePage = useCallback((path: string) => {
    setRecentPages((prev) => {
      const updated = prev.filter((p) => p.path !== path);
      saveRecentPages(updated);
      return updated;
    });
  }, []);

  // F4 + R121.1: lọc ở thời điểm HIỂN THỊ (không phải lúc ghi) bằng CHÍNH danh sách menu người đang đăng nhập thấy
  // (`isPathShownInMenu` — lớp đường trên ĐƯỜNG GỐC + mục sở hữu đích hiệu lực trong danh sách máy chủ + trang con): đúng hàm mà
  // cổng lối tắt `useNavPathGate` gọi (NỢ-2 sau L3b — trước đây chỉ làm nửa sau nên không xét đường gốc như D9).
  // localStorage sống qua các lần đăng nhập ⇒ trang của tài khoản trước,
  // trang con của mục bị chặn, mục vừa mất cờ (vd. thu hồi quyền duyệt chéo) đều KHÔNG hiện lại. Nhãn đọc lại từ nguồn hiện
  // hành (đổi tên menu ⇒ mục cũ mang tên mới; mục cũ lưu "Settings" ⇒ hiện "Cài đặt tài khoản" theo `routes.ts`). Đường không
  // có nhãn đã biết ⇒ giữ nhãn đã lưu.
  const accessibleRecentPages = useMemo(
    () =>
      recentPages
        .filter((page) => isPathVisible(navTargetOf(page.path), visibleNavigation, role))
        .map((page) => {
          const label = knownPathLabel(page.path);
          return label && label !== page.label ? { ...page, label } : page;
        }),
    [recentPages, visibleNavigation, role],
  );

  return {
    recentPages: accessibleRecentPages,
    clearRecent,
    removePage,
  };
}
