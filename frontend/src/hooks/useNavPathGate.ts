// src/hooks/useNavPathGate.ts
/**
 * Cổng cho LỐI TẮT TƯƠNG ĐƯƠNG MENU (nhóm A — kế hoạch L2 bản 4 §2.8.1): nút / liên kết / thẻ trong trang đi thẳng tới một
 * mục menu KHÁC trang đang xem. Lối ấy chỉ hiện (hoặc chỉ bấm được) khi chính mục sở hữu ĐÍCH HIỆU LỰC (`navTargetOf` — bỏ
 * `?…` / `#…`, tra bảng bí danh chuyển hướng) đang hiện trong menu của người này.
 *
 * Không luật mới: đúng `isPathVisible` trên danh sách của `useVisibleNavigation` (vai → cờ → quyền máy chủ). Quyền menu chưa
 * `ready` (đang tải / lỗi / buộc đổi mật khẩu / chưa đăng nhập) ⇒ `false` — fail-closed như menu. Liên kết tới MỘT bản ghi, liên kết trong
 * thông báo (PV-1, PV-2 — owner Q-L2-8) KHÔNG đi qua cổng này.
 */
import { useCallback } from "react"

import { useVisibleNavigation } from "@/hooks/useVisibleNavigation"
import { isPathVisible, navTargetOf } from "@/lib/navigation/visibility"

export type NavPathGate = (path: string) => boolean

export function useNavPathGate(): NavPathGate {
  const { navigation, role, permission } = useVisibleNavigation()
  const ready = permission.status === "ready" || permission.status === "password_change_required"
  return useCallback(
    (path: string) => ready && isPathVisible(navTargetOf(path), navigation, role),
    [ready, navigation, role],
  )
}
