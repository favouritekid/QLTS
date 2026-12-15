// src/lib/auth/home-path.ts
/**
 * Trang chủ theo vai — MỘT nguồn (CLAUDE.md §7), K6 của Codex (gói thu hẹp menu 03-12-2026).
 *
 * Trước: ba nơi tự viết cùng một phép "vai nào về đâu" (`postLoginTarget`, nhánh `/login` của `proxy.ts`, nhánh `/dashboard`
 * của `proxy.ts`) và `dashboard/page.tsx` đẩy MỌI vai ngoài Admin / Quản lý sang `/dashboard/officer` — kể cả vai "user" và
 * vai lạ, nơi `OfficerDashboardClient` chỉ hiện "Không có quyền truy cập". Giờ mọi nơi hỏi `homePathForRole`.
 *
 * `/dashboard` là BÍ DANH "trang chủ" chung (logo, nút "Về trang chính", đích mặc định sau cứu phiên…): proxy rẽ nó MỘT lần
 * theo bảng này, và `dashboard/page.tsx` chỉ còn là lớp phụ cùng đọc bảng. Chỉ vai có trang chủ = `/dashboard` mới ở lại đó
 * (từ owner 05-12-2026 (a): chỉ Admin — Quản lý đã chuyển sang `/dashboard/officer`, xem bảng dưới).
 *
 * Đây CHỈ là lớp trải nghiệm — chọn trang để ĐẶT chân sau đăng nhập. Quyền thật vẫn ở máy chủ (Casbin + `deps.py`); bảng này
 * không cấp quyền gì và KHÔNG thay menu (`lib/config/navigation.ts`).
 *
 * Không import gì: proxy (chạy trước mọi trang) và hook phía client cùng nạp tệp này.
 */

/** Bí danh trang chủ chung — proxy rẽ nó theo vai; chỉ Admin ở lại (Quản lý được rẽ sang `/dashboard/officer`). */
export const DASHBOARD_PATH = "/dashboard";

/**
 * Trang chủ của vai KHÔNG có trong bảng (vai lạ / tự tạo, giá trị vai gõ sai, claim không phải chuỗi) — fail-closed.
 *
 * Chọn `/profile` thay vì `/notifications` vì mọi người đã đăng nhập đều vào được trang tài khoản (`ACCOUNT_PATHS` ở
 * `lib/navigation/visibility.ts`), còn `/api/notifications` thì có vai máy chủ TỪ CHỐI (Cộng tác viên — phiếu đọc production
 * 03-12). Tuyệt đối KHÔNG đặt `/dashboard` ở đây: vai lạ sẽ ở lại trang quản trị (fail-open).
 */
export const FALLBACK_HOME_PATH = "/profile";

/**
 * Đích khi `/login?force_login=true` mà máy chủ xác nhận phiên CÒN SỐNG (việc 1 Đ1, owner 15-12): người tới đó từ một trang kiểm
 * phiên (sau thông báo, Bảo mật tài khoản, hết phiên…) ⇒ Hồ sơ — trang mọi người đã đăng nhập đều vào được. Proxy bỏ `redirect=`:
 * trang cũ có thể không thuộc quyền người đang giữ cookie (tab khác vừa đăng nhập người khác).
 *
 * Đặt ở đây (MỘT nguồn đích, CLAUDE.md §7) chứ không trong `proxy.ts`: khoá tĩnh "KHÔNG tự viết đích trang chủ" ở `home-path.test.ts`
 * cấm các nơi gọi tự viết chuỗi đích. Cố ý là hằng RIÊNG, không dùng lại `FALLBACK_HOME_PATH`: hai câu hỏi khác nhau ("vai lạ về
 * đâu" / "trang kiểm phiên xác nhận sống thì về đâu"), chỉ tình cờ cùng đáp án hôm nay.
 */
export const FORCE_LOGIN_ALIVE_PATH = "/profile";

/**
 * Bảng vai → trang chủ. Dùng `Map` (không dùng object thường): vai là chuỗi từ JWT / máy chủ, nên một vai tên `constructor`
 * hay `__proto__` không được trúng thuộc tính kế thừa của `Object.prototype`.
 *
 * - Quản lý: `/dashboard/officer` ("Hiệu suất tuyển sinh") — owner chọn (a) ngày 05-12-2026. Trước đó là `/dashboard`, nhưng
 *   `dashboard/page.tsx` (máy chủ Next) gọi `GET /api/admin/users/statistics` ⇒ máy chủ trả **403** cho Quản lý (mẫu quyền Quản lý
 *   không có `/api/admin/users/*`) ⇒ lỗi không bắt được ⇒ trang "Không tải được trang" ngay sau đăng nhập (phiên đăng nhập thật vai
 *   Quản lý, production `0247c1b3`, nghiệm thu L2 07-12-2026). `/dashboard/officer` là trang máy chủ CHO Quản lý (có trong danh sách
 *   menu máy chủ, `NAV_CATALOG["/dashboard/officer"]`). Khoá bằng ca "Trang chủ của Quản lý" ở `home-path.test.ts`.
 * - Kế toán: `/finance` ("Tổng quan tài chính") — owner chốt R138 (04-12-2026). Trước đó đích cuối là `/dashboard/officer`, nơi
 *   `OfficerDashboardClient` chỉ cho Admin / Quản lý / cán bộ nên Kế toán nhận "Không có quyền truy cập" (cùng lỗi K6 của vai
 *   "user"; mục ấy cũng không có trong menu Kế toán). `/finance` là trang thật Kế toán vào được: mục đầu nhóm "Tài chính" của menu
 *   Kế toán, `proxy.ts` cho Kế toán vào `/finance*` (`FINANCE_ROLES`), máy chủ CHO `GET /api/finance/dashboard` (phiếu đọc quyền
 *   production 03-12). Khoá bằng ca "R138 — Kế toán" ở `home-path.test.ts`.
 * - "user": `/notifications` — mục duy nhất của vai này trong menu khi các cờ máy chủ tắt (R126; hai mục theo cờ — "Lô duyệt
 *   giấy", "Duyệt chéo" — chỉ hiện khi máy chủ bật), và máy chủ CHO `/api/notifications`.
 */
const HOME_PATH_BY_ROLE: ReadonlyMap<string, string> = new Map<string, string>([
  ["admin", "/dashboard"],
  ["manager", "/dashboard/officer"],
  ["officer", "/dashboard/officer"],
  ["accountant", "/finance"],
  ["collaborator", "/ctv"],
  ["user", "/notifications"],
]);

/**
 * Trang chủ của một vai. Tham số cố ý là `unknown`: claim `role` trong JWT chưa được xác thực kiểu — chỉ chuỗi nằm ĐÚNG
 * trong bảng mới trúng, mọi thứ khác (mảng `["admin"]`, số, `null`, vắng mặt) về trang dự phòng.
 */
export function homePathForRole(role: unknown): string {
  if (typeof role !== "string") return FALLBACK_HOME_PATH;
  return HOME_PATH_BY_ROLE.get(role) ?? FALLBACK_HOME_PATH;
}
