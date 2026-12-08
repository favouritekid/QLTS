// src/hooks/useVisibleNavigation.ts
/**
 * Danh sách menu NGƯỜI ĐANG ĐĂNG NHẬP thấy — chỗ ghép DUY NHẤT của chuỗi lọc (lượt L2 — kế hoạch bản 4 §2.3):
 *   vai (`useAppNavigation`) → cờ máy chủ (`useServerFlagNavigation`, fail-closed) → quyền máy chủ
 *   (`useNavigationPermissions`, so BẰNG `href`; chưa `ready` ⇒ ẩn MỌI mục).
 * Máy chủ chỉ làm menu NGẮN đi. Mọi lối dạng menu đọc qua đây: thanh bên, thanh dưới di động, thanh đầu trang, ô tìm nhanh
 * Ctrl+K (kết quả tìm + "Trang gần đây"), khối "Gần đây", breadcrumb, lối tắt nhóm A (`useNavPathGate`) — không lặp thẳng
 * `navigationConfig`.
 *
 * Mọi instance dùng CHUNG khoá React Query (menu theo người + vai, ba cờ) ⇒ một request cho mọi lối.
 */
import { useMemo } from "react"

import { useAppNavigation } from "@/hooks/useAppNavigation"
import { useNavigationPermissions, type NavigationPermission } from "@/hooks/useNavigationPermissions"
import { useServerFlagNavigation } from "@/hooks/useServerFlagNavigation"
import { filterNavigationByServerPermissions } from "@/lib/navigation/visibility"
import type { NavGroup } from "@/types/navigation"

export interface VisibleNavigation {
  /** Nhóm → mục người này thấy (đã qua vai + cờ máy chủ + quyền máy chủ). */
  navigation: NavGroup[];
  /** Vai đã qua cổng hydrate (lần render đầu `null`). */
  role: string | null;
  /** Trạng thái quyền menu máy chủ (`idle` / `loading` / `error` / `password_change_required` / `ready`). */
  permission: NavigationPermission;
  /** Nút "Thử lại" của menu — đặt lại đúng khoá người + vai hiện hành. */
  retry: () => void;
}

export function useVisibleNavigation(): VisibleNavigation {
  const { navigation: byRole, role, user } = useAppNavigation()
  const byFlags = useServerFlagNavigation(byRole)
  const { permission, retry } = useNavigationPermissions(user)
  const navigation = useMemo(
    () => filterNavigationByServerPermissions(byFlags, permission),
    [byFlags, permission],
  )
  return { navigation, role, permission, retry }
}
