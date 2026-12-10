// src/lib/navigation/visibility.ts
/**
 * MỘT NGUỒN cho câu hỏi "người này có thấy mục / trang này trong menu không" (CLAUDE.md §7; R117, R121).
 *
 * Mọi lối hiển thị menu đọc qua đây: thanh bên (`useAppNavigation` → `useServerFlagNavigation`), ô tìm nhanh Ctrl+K (kết quả
 * tìm LẪN "Trang gần đây"), thanh điều hướng đầu trang, khối "Gần đây" của thanh bên, nhãn breadcrumb. Không nơi nào được tự
 * viết lại luật vai / cờ.
 *
 * Đây CHỈ là lớp trải nghiệm: tầng chủ sở hữu quyền vẫn là máy chủ (Casbin + `deps.py`); proxy và menu không cấp quyền gì.
 * Hàm ở đây THUẦN (không React, không gọi mạng) — cờ máy chủ do hook đọc rồi truyền vào.
 */
import { canRoleOpenPath } from "@/lib/auth/route-access";
import { navigationConfig } from "@/lib/config/navigation";
import type { NavGroup, NavItem, ServerNavFlag } from "@/types/navigation";

/** Trạng thái các cờ máy chủ (`true` = máy chủ đã trả cờ bật cho CHÍNH người gọi). Thiếu / đang tải / lỗi ⇒ `false`. */
export type ServerFlagState = Record<ServerNavFlag, boolean>;

/** Mọi cờ tắt — trạng thái fail-closed. */
export const ALL_FLAGS_OFF: ServerFlagState = {
  "council-documents": false,
  "cross-review": false,
  "document-batches": false,
};

/**
 * Trang tài khoản mọi người đã đăng nhập đều vào được nhưng KHÔNG có mục trong thanh bên (menu góc người dùng — H11). Chỉ
 * dùng cho "Trang gần đây": đường không thuộc mục menu nào thì chỉ được hiện lại khi nằm trong danh sách này.
 */
export const ACCOUNT_PATHS: readonly string[] = ["/settings", "/profile"];

/**
 * Luật DUY NHẤT cho `roles` / `excludeRoles` của một mục:
 *  - chưa có người dùng ⇒ chỉ mục công khai (`roles` rỗng);
 *  - `excludeRoles` chứa vai ⇒ ẩn (thắng `roles`);
 *  - `roles` rỗng ⇒ mọi vai; ngược lại vai phải nằm trong `roles`.
 */
export function canSeeNavItem(
  item: Pick<NavItem, "roles" | "excludeRoles">,
  role: string | null | undefined,
): boolean {
  const roles = item.roles ?? [];
  if (!role) return roles.length === 0;
  if (item.excludeRoles?.includes(role)) return false;
  if (roles.length === 0) return true;
  return roles.includes(role);
}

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

/** Bước 1 — lọc theo vai (`canSeeNavItem`), có đệ quy trang con; nhóm rỗng bị bỏ. */
export function filterNavigationByRole(groups: NavGroup[], role: string | null | undefined): NavGroup[] {
  return filterGroups(groups, (item) => canSeeNavItem(item, role));
}

/** Bước 2 — mục mang `serverFlag` chỉ còn khi cờ ấy bật (fail-closed); có đệ quy trang con; nhóm rỗng bị bỏ. */
export function filterNavigationByServerFlags(groups: NavGroup[], flags: ServerFlagState): NavGroup[] {
  return filterGroups(groups, (item) => item.serverFlag === undefined || flags[item.serverFlag] === true);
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
 * tiền tố). Máy chủ chỉ làm menu NGẮN đi (bước này chạy SAU vai + cờ). Có đệ quy trang con; nhóm rỗng bị bỏ.
 */
export function filterNavigationByServerPermissions(groups: NavGroup[], perm: ServerNavPermission): NavGroup[] {
  if (perm.status !== "ready") return [];
  return filterGroups(groups, (item) => perm.hrefs.has(item.href));
}

/** Ba bước — đúng chuỗi lọc của thanh bên: vai → cờ → quyền máy chủ (`perm` BẮT BUỘC, không có đường bỏ qua). */
export function filterNavigation(
  groups: NavGroup[],
  role: string | null | undefined,
  flags: ServerFlagState,
  perm: ServerNavPermission,
): NavGroup[] {
  return filterNavigationByServerPermissions(
    filterNavigationByServerFlags(filterNavigationByRole(groups, role), flags),
    perm,
  );
}

/** Còn mục nào (kể cả trang con) mang cờ `flag` không — để chỉ hỏi máy chủ khi cần. */
export function navigationHasFlag(groups: NavGroup[], flag: ServerNavFlag): boolean {
  const has = (items: NavItem[]): boolean =>
    items.some((i) => i.serverFlag === flag || (i.children ? has(i.children) : false));
  return groups.some((g) => has(g.items));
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
 * CHÍNH danh sách menu đã lọc (vai + cờ máy chủ) của người ấy:
 *  - chưa có người dùng ⇒ không;
 *  - `path` (hoặc trang cha của nó) thuộc một mục menu ⇒ chỉ khi mục ấy đang hiện trong `visibleGroups`
 *    (mất cờ duyệt chéo ⇒ `/cross-review` và `/cross-review/5` đều biến mất; đổi tài khoản sang vai khác ⇒ tính lại);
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
  const cut = path.search(/[?#]/);
  const bare = cut >= 0 ? path.slice(0, cut) : path;
  return Object.prototype.hasOwnProperty.call(NAV_REDIRECT_ALIASES, bare) ? NAV_REDIRECT_ALIASES[bare] : bare;
}
