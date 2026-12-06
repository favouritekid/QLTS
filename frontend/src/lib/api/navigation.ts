// src/lib/api/navigation.ts
/**
 * API menu đồng bộ quyền (lượt L2). TỆP DẤU DUY NHẤT gọi `GET /api/me/navigation` — đường này nằm trong
 * `MENU_API_MARKERS` (`scripts/nav_contract_gate.py`): cổng G1 (ca B30) đỏ nếu một tệp mã khác gọi API menu, cổng G4 dựa
 * vào dấu này để nhận ra ảnh giao diện có gọi API menu. Mọi nơi khác đi qua `getMyNavigation()` (hook
 * `useNavigationPermissions`), không dùng thẳng hằng đường.
 *
 * Mọi phản hồi qua Zod (`lib/zod/navigation.ts`).
 */
import { api } from "@/lib/api/client"
import { API_ENDPOINTS } from "@/lib/api/endpoints"
import {
  myNavigationSchema,
  quotaTableAccessSchema,
  type MyNavigation,
  type QuotaTableAccess,
} from "@/lib/zod/navigation"

/** Danh sách `href` mục menu người gọi được vào + phiên bản hợp đồng (Zod đòi ≥ số giao diện đòi). */
export async function getMyNavigation(): Promise<MyNavigation> {
  const res = await api.get(API_ENDPOINTS.NAVIGATION.ME_NAVIGATION)
  return myNavigationSchema.parse(res.data)
}

/** Năm bảng chỉ tiêu máy chủ đang xét (200 chỉ khi người gọi xem được bảng chỉ tiêu năm ấy; 403 / 404 ⇒ lỗi). */
export async function getQuotaTableAccess(): Promise<QuotaTableAccess> {
  const res = await api.get(API_ENDPOINTS.NAVIGATION.QUOTA_TABLE_ACCESS)
  return quotaTableAccessSchema.parse(res.data)
}
