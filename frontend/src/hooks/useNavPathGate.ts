// src/hooks/useNavPathGate.ts
/**
 * Cổng cho LỐI TẮT TƯƠNG ĐƯƠNG MENU (nhóm A — kế hoạch L2 bản 4 §2.8.1): nút / liên kết / thẻ trong trang đi thẳng tới một
 * mục menu KHÁC trang đang xem. Lối ấy chỉ hiện (hoặc chỉ bấm được) khi chính mục sở hữu ĐÍCH HIỆU LỰC (`navTargetOf` — bỏ
 * `?…` / `#…`, tra bảng bí danh chuyển hướng) đang hiện trong menu của người này.
 *
 * Không luật mới: đúng `isPathVisible` trên danh sách của `useVisibleNavigation` (lớp đường → danh sách máy chủ). Quyền menu
 * chưa `ready` (đang tải / lỗi / buộc đổi mật khẩu / chưa đăng nhập) ⇒ `false` — fail-closed như menu. Liên kết tới MỘT bản
 * ghi, liên kết trong thông báo (PV-1, PV-2 — owner Q-L2-8) KHÔNG đi qua cổng này.
 *
 * L3b bản 2 §3 D9 (Codex V1-2): xét THÊM lớp đường trên ĐƯỜNG GỐC (bỏ `?…` / `#…`), không chỉ trên đích bí danh. Bí danh
 * `/admin/quota-tables` → `/quota-tables` trỏ RA NGOÀI khu quản trị: Cán bộ là Thư ký thấy `/quota-tables` nhưng cổng vào
 * trang (`proxy`) vẫn đẩy Cán bộ khỏi `/admin/*` ⇒ lối tắt tới `/admin/quota-tables` phải ẩn. Cùng hàm `canRoleOpenPath` của
 * cổng — không luật riêng (ca F-L3b-10).
 *
 * NỢ-2 sau L3b: hai lớp trên (đường gốc → mục sở hữu đích hiệu lực) nay là MỘT hàm thuần `isPathShownInMenu`
 * (`lib/navigation/visibility.ts`) — "Trang gần đây" và vụn bánh mì gọi cùng hàm. Hook này chỉ THÊM điều kiện fail-closed `ready`.
 */
import { useCallback } from "react"

import { useVisibleNavigation } from "@/hooks/useVisibleNavigation"
import { isPathShownInMenu } from "@/lib/navigation/visibility"

export type NavPathGate = (path: string) => boolean

export function useNavPathGate(): NavPathGate {
  const { navigation, role, permission } = useVisibleNavigation()
  const ready = permission.status === "ready"
  return useCallback((path: string) => ready && isPathShownInMenu(path, navigation, role), [ready, navigation, role])
}
