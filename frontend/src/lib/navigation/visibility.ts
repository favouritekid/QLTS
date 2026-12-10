// src/lib/navigation/visibility.ts
/**
 * MỘT NGUỒN cho câu hỏi "người này có thấy mục / trang này trong menu không" (CLAUDE.md §7; R117, R121).
 *
 * Mọi lối hiển thị menu đọc qua đây: thanh bên (`useAppNavigation` → `useVisibleNavigation`), ô tìm nhanh Ctrl+K (kết quả
 * tìm LẪN "Trang gần đây"), thanh điều hướng đầu trang, khối "Gần đây" của thanh bên, nhãn breadcrumb. Không nơi nào được tự
 * viết lại luật.
 *
 * Từ L3b (kế hoạch bản 2 §3) chuỗi lọc chỉ còn HAI lớp: lớp ĐƯỜNG (`filterNavigationByPath` — gọi lại hàm của cổng vào trang)
 * rồi danh sách máy chủ (`filterNavigationByServerPermissions`, so BẰNG `href`). Giao diện không còn luật vai theo mục hay cờ
 * máy chủ theo mục — máy chủ là nơi quyết.
 *
 * Đây CHỈ là lớp trải nghiệm: tầng chủ sở hữu quyền vẫn là máy chủ (Casbin + `deps.py`); proxy và menu không cấp quyền gì.
 * Hàm ở đây THUẦN (không React, không gọi mạng).
 */
import { canRoleOpenPath } from "@/lib/auth/route-access";
import { navigationConfig } from "@/lib/config/navigation";
import type { NavGroup, NavItem } from "@/types/navigation";

/**
 * Trang tài khoản mọi người đã đăng nhập đều vào được nhưng KHÔNG có mục trong thanh bên (menu góc người dùng — H11). Chỉ
 * dùng cho "Trang gần đây": đường không thuộc mục menu nào thì chỉ được hiện lại khi nằm trong danh sách này.
 */
export const ACCOUNT_PATHS: readonly string[] = ["/settings", "/profile"];

/** Lọc đệ quy: mục không qua `keep` bị bỏ; mục có trang con mà KHÔNG còn trang con nào qua ⇒ bỏ luôn mục cha. */
function filterItems(items: NavItem[], keep: (item: NavItem) => boolean): NavItem[] {
  const out: NavItem[] = [];
  for (const item of items) {
    if (!keep(item)) continue;
    if (item.children && item.children.length > 0) {
      const children = filterItems(item.children, keep);
      if (children.length > 0) out.push({ ...item, children });
      continue;
    }
    out.push(item);
  }
  return out;
}

function filterGroups(groups: NavGroup[], keep: (item: NavItem) => boolean): NavGroup[] {
  return groups
    .map((group) => ({ ...group, items: filterItems(group.items, keep) }))
    .filter((group) => group.items.length > 0);
}

/**
 * Lớp ĐƯỜNG (L3b bản 2 §3 D1): mục chỉ còn khi vai mở được đường của nó mà cổng vào trang KHÔNG đẩy đi — gọi lại ĐÚNG hàm của
 * cổng (`canRoleOpenPath`, `lib/auth/route-access.ts`), không viết luật riêng. Có đệ quy trang con; nhóm rỗng bị bỏ.
 */
export function filterNavigationByPath(groups: NavGroup[], role: string | null | undefined): NavGroup[] {
  return filterGroups(groups, (item) => canRoleOpenPath(item.href, role));
}

/**
 * Quyền menu do máy chủ trả (lượt L2 — kế hoạch bản 4 §2.3). Chỉ `ready` mới mang tập `href`; mọi trạng thái khác
 * (`idle` / `loading` / `error` / `password_change_required`) ⇒ ẨN mọi mục — không mục nào được miễn kiểm.
 *
 * `password_change_required`: máy chủ trả 403 mã `PASSWORD_CHANGE_REQUIRED` (tài khoản bị buộc đổi mật khẩu — chủ ý, không phải
 * lỗi). Khác `error` ở CÂU CHỮ và nút (thanh bên hiện câu "đổi mật khẩu", KHÔNG có "Thử lại" vì thử lại vẫn 403); về QUYỀN
 * thì y hệt `error`: không `hrefs`, ẩn mọi mục.
 */
export type ServerNavPermission =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "error" }
  | { status: "password_change_required" }
  | { status: "ready"; hrefs: ReadonlySet<string> };

/**
 * Bước 3 — mục chỉ còn khi máy chủ ĐÃ trả (`ready`) và tập trả về chứa ĐÚNG `href` của mục (so bằng tuyệt đối, không
 * tiền tố). Máy chủ chỉ làm menu NGẮN đi (bước này chạy SAU lớp đường). Có đệ quy trang con; nhóm rỗng bị bỏ.
 */
export function filterNavigationByServerPermissions(groups: NavGroup[], perm: ServerNavPermission): NavGroup[] {
  if (perm.status !== "ready") return [];
  return filterGroups(groups, (item) => perm.hrefs.has(item.href));
}

/** Làm phẳng (đệ quy trang con), giữ thứ tự hiển thị. */
export function flattenNavigation(groups: NavGroup[]): NavItem[] {
  const walk = (items: NavItem[]): NavItem[] => items.flatMap((i) => [i, ...walk(i.children ?? [])]);
  return groups.flatMap((g) => walk(g.items));
}

/** `path` là `base` hoặc nằm dưới `base` (theo từng đoạn — `/admin/organization-tree` KHÔNG nằm dưới `/admin/organization`). */
function isUnder(path: string, base: string): boolean {
  if (path === base) return true;
  return base !== "/" && path.startsWith(base + "/");
}

/** Mục có `href` đúng bằng `path` (đệ quy), không có ⇒ `null`. */
export function findNavItem(path: string, groups: NavGroup[] = navigationConfig.groups): NavItem | null {
  return flattenNavigation(groups).find((i) => i.href === path) ?? null;
}

/** Nhãn menu của đúng `path` (một nguồn cho breadcrumb / trang gần đây), không có ⇒ `null`. */
export function findNavLabel(path: string, groups: NavGroup[] = navigationConfig.groups): string | null {
  return findNavItem(path, groups)?.label ?? null;
}

/**
 * Mục menu "sở hữu" `path`: mục có `href` (hoặc một `matchPath`) dài nhất mà `path` bằng hoặc nằm dưới. Trang con
 * (`/leads/12`, `/cross-review/5`, `/admin/kpi-planning/3`) thuộc về mục cha của nó. Không mục nào ⇒ `null`.
 */
export function findOwnerNavItem(path: string, groups: NavGroup[] = navigationConfig.groups): NavItem | null {
  let best: NavItem | null = null;
  let bestLen = -1;
  for (const item of flattenNavigation(groups)) {
    for (const base of [item.href, ...(item.matchPath ?? [])]) {
      if (isUnder(path, base) && base.length > bestLen) {
        best = item;
        bestLen = base.length;
      }
    }
  }
  return best;
}

/**
 * "Trang gần đây" — `path` có được hiện lại cho người đang đăng nhập không. Lọc ở thời điểm HIỂN THỊ (R121.1), bằng
 * CHÍNH danh sách menu đã lọc (lớp đường + danh sách máy chủ) của người ấy:
 *  - chưa có người dùng ⇒ không;
 *  - `path` (hoặc trang cha của nó) thuộc một mục menu ⇒ chỉ khi mục ấy đang hiện trong `visibleGroups`
 *    (máy chủ thôi trả `/cross-review` ⇒ `/cross-review` và `/cross-review/5` đều biến mất; đổi tài khoản ⇒ tính lại);
 *  - không thuộc mục nào ⇒ chỉ trang tài khoản (`ACCOUNT_PATHS`); còn lại ẩn (fail-closed).
 */
export function isPathVisible(path: string, visibleGroups: NavGroup[], role: string | null | undefined): boolean {
  if (!role) return false;
  const owner = findOwnerNavItem(path, navigationConfig.groups);
  if (owner) return flattenNavigation(visibleGroups).some((i) => i.href === owner.href);
  return ACCOUNT_PATHS.some((base) => isUnder(path, base));
}

/**
 * Bảng bí danh ĐÓNG — ĐÚNG tập trang `app/**\/page.tsx` mà hàm xuất mặc định LUÔN chuyển hướng (gọi `redirect(...)` không
 * điều kiện) — kế hoạch L2 bản 4 §2.8. Khoá tĩnh R6-c (`menu-mot-chuoi-loc.static.test.ts`) so BẰNG với mã thật: thêm trang
 * chuyển hướng mà quên bảng ⇒ đỏ; dòng bảng không còn trang ⇒ đỏ. Chỉ khớp ĐÚNG đường (không trang con).
 */
export const NAV_REDIRECT_ALIASES: Readonly<Record<string, string>> = {
  "/admin": "/admin/organization", // app/(dashboard)/admin/page.tsx
  "/admin/quota-tables": "/quota-tables", // app/(dashboard)/admin/quota-tables/page.tsx
  "/admin/sms": "/admin/sms/campaigns", // app/(dashboard)/admin/sms/page.tsx
  "/reports/admissions-weekly": "/reports/admission-overview", // app/(dashboard)/reports/admissions-weekly/page.tsx
  "/finance/fees": "/finance/invoices", // app/(dashboard)/finance/fees/page.tsx + redirect-target.ts
  "/finance/payments": "/finance/invoices", // app/(dashboard)/finance/payments/page.tsx (phần tĩnh trước `?`)
  "/settings/login-history": "/settings/security", // app/(dashboard)/settings/login-history/page.tsx
  "/settings/sessions": "/settings/security", // app/(dashboard)/settings/sessions/page.tsx
  "/": "/tuyen-sinh", // app/page.tsx
};

/**
 * ĐÍCH HIỆU LỰC của một chuỗi đường giao diện đi tới — MỘT hàm thuần dùng chung cho lối tắt nhóm A (`useNavPathGate`),
 * breadcrumb và khoá tĩnh R6:
 *  1. bỏ `?…` và `#…` (truy vấn / neo không đổi trang đích — `/finance/invoices?tab=overdue` là trang `/finance/invoices`);
 *  2. tra bảng bí danh ĐÓNG (`NAV_REDIRECT_ALIASES`) — trang chỉ chuyển hướng ⇒ đích thật.
 */
export function navTargetOf(path: string): string {
  const bare = cutQueryAndHash(path);
  return Object.prototype.hasOwnProperty.call(NAV_REDIRECT_ALIASES, bare) ? NAV_REDIRECT_ALIASES[bare] : bare;
}

/** Bỏ `?…` và `#…` (phần đầu tiên gặp trước) — MỘT chỗ cắt, dùng chung cho `navTargetOf` và `normalizeNavPath`. */
function cutQueryAndHash(path: string): string {
  const cut = path.search(/[?#]/);
  return cut >= 0 ? path.slice(0, cut) : path;
}

/**
 * Chuẩn hoá MỘT LẦN một chuỗi đường giao diện đi tới trước khi hỏi bất kỳ lớp nào của cổng lối đi (NỢ-2 vòng Codex V2):
 *  1. bỏ `?…` và `#…`;
 *  2. bỏ mọi gạch chéo cuối, TRỪ đường gốc `/` (`//` ⇒ `/`; chuỗi rỗng giữ rỗng).
 * Vì sao cần bước 2: `navTargetOf` tra bí danh BẰNG đúng khoá (`/admin/quota-tables`) nên `/admin/quota-tables/` không trúng bảng — Admin
 * thấy lối tới cách viết đầu mà mất lối tới cách viết sau (lớp đường qua, mục sở hữu của đường thô không có). Cả hai phép kiểm của
 * `isPathShownInMenu` (lớp đường + mục sở hữu đích) đều nhận CHUỖI ĐÃ CHUẨN HOÁ này, không mỗi phép tự cắt một kiểu.
 */
export function normalizeNavPath(path: string): string {
  const bare = cutQueryAndHash(path);
  const trimmed = bare.replace(/\/+$/, "");
  if (trimmed === "") return bare === "" ? "" : "/";
  return trimmed;
}

/**
 * MỘT hàm cho câu hỏi "LỐI tới `path` có hiện cho người này không" — cổng của MỌI lối đi tới một đường tuỳ ý (không phải mục
 * menu tại chỗ): lối tắt nhóm A (`useNavPathGate`), "Trang gần đây" (`useRecentPages`, kéo theo Ctrl+K), vụn bánh mì
 * (`Breadcrumbs`). Hai lớp, cả hai phải qua (D9 — L3b bản 2 §3, Codex V1-2; NỢ-2 sau L3b):
 *  1. lớp ĐƯỜNG trên ĐƯỜNG GỐC (bỏ `?…` / `#…`, KHÔNG tra bí danh): `canRoleOpenPath` — đúng hàm của cổng vào trang. Bí danh
 *     `/admin/quota-tables` → `/quota-tables` trỏ RA NGOÀI khu quản trị: Cán bộ là Thư ký thấy `/quota-tables` nhưng proxy vẫn đẩy
 *     Cán bộ khỏi `/admin/*`, nên lối tới đường gốc phải ẩn;
 *  2. mục SỞ HỮU của ĐÍCH HIỆU LỰC (`navTargetOf`) đang hiện trong `visibleGroups` (`isPathVisible`).
 * Cả hai lớp nhận CÙNG MỘT chuỗi đã chuẩn hoá (`normalizeNavPath`: bỏ `?…` / `#…` và gạch chéo cuối) — `/admin/quota-tables` và
 * `/admin/quota-tables/` cho cùng kết quả. Tự cắt `?…` / `#…` ở đây là BẮT BUỘC cho lớp đường: `canRoleOpenPath` so BẰNG đúng chuỗi ở
 * hai mảnh (ĐÚNG `/dashboard`, bảng "chỉ một nhóm vai"), chỉ hai mảnh so tiền tố (khu quản trị / tài chính) còn đúng khi chuỗi chưa cắt.
 * Không gồm điều kiện "quyền menu máy chủ đã `ready`": ai cần fail-closed khi chưa có câu trả lời (lối tắt) tự kiểm trước — `useNavPathGate`.
 * Trước NỢ-2 "Trang gần đây" và vụn bánh mì chỉ làm bước 2 trên đường gốc ⇒ hai nơi viết lại nửa luật của cổng (CLAUDE.md §6).
 */
export function isPathShownInMenu(path: string, visibleGroups: NavGroup[], role: string | null | undefined): boolean {
  const bare = normalizeNavPath(path);
  return canRoleOpenPath(path.replace(/\/+$/, "") || "/", role) && isPathVisible(navTargetOf(bare), visibleGroups, role);
}
