// src/lib/auth/route-access.ts
/**
 * Lớp ĐƯỜNG theo vai — MỘT hàm cho câu hỏi "vai này có mở được đường này không" (kế hoạch L3b bản 2 §3 D1; CLAUDE.md §7).
 *
 * Chủ sở hữu bất biến là CỔNG VÀO TRANG (`proxy.ts`): proxy dùng `isAdminRoute` / `isFinanceRoute` của tệp này cho hai khu
 * quản trị / tài chính, và nhánh `/dashboard` của proxy so ĐÚNG đường với `homePathForRole` — cùng hai mảnh mà
 * `canRoleOpenPath` ghép lại. Menu (`lib/navigation/visibility.ts` `filterNavigationByPath`) và cổng lối tắt (`useNavPathGate`)
 * chỉ GỌI LẠI `canRoleOpenPath` — không viết lại luật (khoá: ca F-L3b-5 ở `route-access.test.ts`, đo ở ĐẦU RA của menu so với
 * `proxy()` thật, cộng bảng chân trị viết tay và luật tĩnh "không tệp nào khác so tiền tố `/admin` / `/finance`").
 *
 * Đây CHỈ là lớp trải nghiệm (không hiện mục mà bấm vào sẽ bị proxy đẩy về trang chủ — R128 câu 8, owner chọn Q1 = A ngày
 * 10-12-2026). Quyền thật vẫn ở máy chủ (Casbin + `deps.py`); tệp này không cấp quyền gì.
 *
 * Giữ NGUYÊN phép `startsWith` thô của proxy (`/administrator`, `/financex` cũng tính là trong khu) — đổi sang ranh giới đoạn
 * đường là việc khác, ngoài phạm vi L3b; bảng chân trị ở test ghim đúng hành vi này.
 *
 * Thuần: không React, không hook, không gọi API — proxy (chạy trước mọi trang) và hook phía client cùng nạp tệp này. Chỉ import
 * `lib/config/roles.ts` và `lib/auth/home-path.ts` (luật tĩnh R5: `lib/auth/**` không import hook / API menu).
 */
import { hasAdminAccess, hasFinanceAccess } from "@/lib/config/roles"
import { DASHBOARD_PATH, homePathForRole } from "@/lib/auth/home-path"

/** Tiền tố khu quản trị — vai có `hasAdminAccess` mới vào được. */
const ADMIN_ROUTE_PREFIXES: readonly string[] = ["/admin"]

/** Tiền tố khu tài chính — vai có `hasFinanceAccess` mới vào được. */
const FINANCE_ROUTE_PREFIXES: readonly string[] = ["/finance"]

/** Đường thuộc khu quản trị (phép `startsWith` thô — `/administrator` cũng tính). */
export function isAdminRoute(pathname: string): boolean {
  return ADMIN_ROUTE_PREFIXES.some((prefix) => pathname.startsWith(prefix))
}

/** Đường thuộc khu tài chính (phép `startsWith` thô — `/financex` cũng tính). */
export function isFinanceRoute(pathname: string): boolean {
  return FINANCE_ROUTE_PREFIXES.some((prefix) => pathname.startsWith(prefix))
}

/**
 * Vai `role` mở được `pathname` mà proxy KHÔNG đẩy đi:
 *  - khu quản trị ⇒ `hasAdminAccess`;
 *  - khu tài chính ⇒ `hasFinanceAccess`;
 *  - ĐÚNG `/dashboard` (không tiền tố — `/dashboard/officer` không thuộc) ⇒ chỉ vai có trang chủ = `/dashboard`;
 *  - còn lại ⇒ mở.
 * Không vai (`null` / `undefined` / chuỗi rỗng) ⇒ cả ba khu đều đóng (như proxy với mã thông hành không có vai).
 * `pathname` là ĐƯỜNG (không `?…` / `#…`) — người gọi tự cắt.
 */
export function canRoleOpenPath(pathname: string, role: string | null | undefined): boolean {
  const r = role || undefined
  if (isAdminRoute(pathname) && !hasAdminAccess(r)) return false
  if (isFinanceRoute(pathname) && !hasFinanceAccess(r)) return false
  if (pathname === DASHBOARD_PATH && homePathForRole(r) !== DASHBOARD_PATH) return false
  return true
}
