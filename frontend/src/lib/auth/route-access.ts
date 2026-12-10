// src/lib/auth/route-access.ts
/**
 * Lớp ĐƯỜNG theo vai — MỘT hàm cho câu hỏi "vai này có mở được đường này không" (kế hoạch L3b bản 2 §3 D1; CLAUDE.md §7).
 *
 * Chủ sở hữu bất biến là CỔNG VÀO TRANG (`proxy.ts`): proxy dùng `isAdminRoute` / `isFinanceRoute` của tệp này cho hai khu
 * quản trị / tài chính, nhánh `/dashboard` của proxy so ĐÚNG đường với `homePathForRole`, và nhánh "đường chỉ một nhóm vai" của
 * proxy gọi `isRoleOnlyRouteAllowed` — cùng các mảnh mà `canRoleOpenPath` ghép lại. Menu (`lib/navigation/visibility.ts`
 * `filterNavigationByPath`) và cổng lối tắt (`useNavPathGate`) chỉ GỌI LẠI `canRoleOpenPath` — không viết lại luật (khoá: ca F-L3b-5 ở `route-access.test.ts`, đo ở ĐẦU RA của menu so với
 * `proxy()` thật, cộng bảng chân trị viết tay và luật tĩnh "không tệp nào khác so tiền tố `/admin` / `/finance`").
 *
 * Đây CHỈ là lớp trải nghiệm (không hiện mục mà bấm vào sẽ bị proxy đẩy về trang chủ — R128 câu 8, owner chọn Q1 = A ngày
 * 10-12-2026). Quyền thật vẫn ở máy chủ (Casbin + `deps.py`); tệp này không cấp quyền gì.
 *
 * Giữ NGUYÊN phép `startsWith` thô của proxy (`/administrator`, `/financex` cũng tính là trong khu) — đổi sang ranh giới đoạn
 * đường là việc khác, ngoài phạm vi L3b; bảng chân trị ở test ghim đúng hành vi này.
 *
 * Bốn mảnh của `canRoleOpenPath` (NỢ-1 sau L3b thêm mảnh thứ tư): khu quản trị, khu tài chính, ĐÚNG `/dashboard`, và bảng "đường
 * chỉ một nhóm vai" (`ROLE_ONLY_ROUTES` — hiện chỉ "CTV của tôi", chỉ Cán bộ, owner chốt L3a). Trước NỢ-1 luật "chỉ Cán bộ" nằm
 * RIÊNG trong `dashboard/officer/collaborators/page.tsx` — proxy và menu không biết ⇒ bất biến "lớp đường ≡ proxy" (F-L3b-5)
 * không phủ chỗ ấy. Tầng chủ sở hữu bây giờ: bảng ở tệp này, proxy GỌI nó (hàng rào chính, theo vai trong mã thông hành); trang
 * `collaborators/page.tsx` giữ cổng PHỤ nhưng đọc CÙNG hàm `canRoleOpenPath` (vai lấy từ `/users/me` — nguồn tin cậy hơn mã
 * thông hành không ký). Luật "chỉ Cán bộ" còn một bản ở MÁY CHỦ (`deps.require_own_collaborators_menu_access` — quyết mục có
 * trong danh sách menu hay không): hai bản ⇒ khoá bằng nhau bởi ca đối chiếu với bản chụp máy chủ ở `route-access.test.ts`.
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

/** Trang "CTV của tôi" — CHỈ Cán bộ (owner chốt L3a: `QUYET-DINH-OWNER-L3A-BAN-CHUP-MENU-2026-12-10.md`). Trang đọc hằng này, không tự viết lại đường. */
export const OFFICER_COLLABORATORS_PATH = "/dashboard/officer/collaborators"

/**
 * Đường chỉ MỘT nhóm vai mở được — khoá = ĐÚNG đường (không tiền tố, không trang con: trang chỉ có `page.tsx`), giá trị = các vai
 * được mở. Dùng `Map` (không phải đối tượng thường): đường và vai đều là chuỗi từ ngoài, không được trúng thuộc tính kế thừa.
 */
const ROLE_ONLY_ROUTES: ReadonlyMap<string, readonly string[]> = new Map<string, readonly string[]>([
  [OFFICER_COLLABORATORS_PATH, ["officer", "manager"]],
])

/** Đường thuộc khu quản trị (phép `startsWith` thô — `/administrator` cũng tính). */
export function isAdminRoute(pathname: string): boolean {
  return ADMIN_ROUTE_PREFIXES.some((prefix) => pathname.startsWith(prefix))
}

/** Đường thuộc khu tài chính (phép `startsWith` thô — `/financex` cũng tính). */
export function isFinanceRoute(pathname: string): boolean {
  return FINANCE_ROUTE_PREFIXES.some((prefix) => pathname.startsWith(prefix))
}

/**
 * Đường `pathname` có nằm trong bảng "đường chỉ một nhóm vai" không, và `role` có thuộc nhóm ấy không: đường ngoài bảng ⇒ `true`
 * (không luật); đường trong bảng ⇒ chỉ khi `role` là CHUỖI nằm đúng trong danh sách (không vai, claim không phải chuỗi — mảng,
 * số — đều ⇒ `false`). Proxy gọi hàm này cho nhánh riêng của nó; `canRoleOpenPath` gọi lại làm mảnh thứ tư.
 * `pathname` là ĐƯỜNG (không `?…` / `#…`) — người gọi tự cắt.
 */
export function isRoleOnlyRouteAllowed(pathname: string, role: unknown): boolean {
  const allowed = ROLE_ONLY_ROUTES.get(pathname)
  if (allowed === undefined) return true
  return typeof role === "string" && allowed.includes(role)
}

/**
 * Vai `role` mở được `pathname` mà proxy KHÔNG đẩy đi:
 *  - khu quản trị ⇒ `hasAdminAccess`;
 *  - khu tài chính ⇒ `hasFinanceAccess`;
 *  - ĐÚNG `/dashboard` (không tiền tố — `/dashboard/officer` không thuộc) ⇒ chỉ vai có trang chủ = `/dashboard`;
 *  - đường trong bảng `ROLE_ONLY_ROUTES` (hiện: "CTV của tôi") ⇒ chỉ vai trong danh sách của đường ấy;
 *  - còn lại ⇒ mở.
 * Không vai (`null` / `undefined` / chuỗi rỗng) ⇒ cả bốn mảnh đều đóng (như proxy với mã thông hành không có vai).
 * `pathname` là ĐƯỜNG (không `?…` / `#…`) — người gọi tự cắt.
 */
export function canRoleOpenPath(pathname: string, role: string | null | undefined): boolean {
  const r = role || undefined
  if (isAdminRoute(pathname) && !hasAdminAccess(r)) return false
  if (isFinanceRoute(pathname) && !hasFinanceAccess(r)) return false
  if (pathname === DASHBOARD_PATH && homePathForRole(r) !== DASHBOARD_PATH) return false
  if (!isRoleOnlyRouteAllowed(pathname, r)) return false
  return true
}
