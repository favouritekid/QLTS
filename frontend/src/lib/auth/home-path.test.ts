/**
 * K6 (Codex, gói thu hẹp menu 03-12-2026) — trang chủ theo vai: vai "user" và vai lạ không còn rơi vào "Không có quyền truy cập".
 *
 * Trước: `/dashboard` → `dashboard/page.tsx` đẩy MỌI vai ngoài Admin / Quản lý sang `/dashboard/officer`, nơi `OfficerDashboardClient`
 * chỉ cho Admin / Quản lý / cán bộ. Giờ MỘT bảng (`home-path.ts`) quyết trang chủ cho `postLoginTarget`, hai nhánh của `proxy.ts`,
 * `dashboard/page.tsx` và trang `officer/collaborators`.
 *
 * Tệp này khoá bảng ở tầng hàm + các bất biến an toàn + "không nơi nào chép lại bảng". Tầng proxy THẬT:
 * `src/proxy.trang-mac-dinh.test.ts`; tầng trang: `page.trang-mac-dinh.test.ts` (hai trang). Mọi bảng kỳ vọng VIẾT TAY, không dẫn
 * xuất từ `home-path.ts`.
 *
 * R138 (owner, 04-12-2026): Kế toán về `/finance` thay cho `/dashboard/officer` (trang đó chặn Kế toán) — ca "NỢ K6 — Kế toán" đã
 * đảo thành ca khoá đích mới.
 *
 * Owner 05-12-2026 "chọn (a)" (dựng lại trên main sau L2, 07-12): Quản lý về `/dashboard/officer` thay cho `/dashboard` — trang
 * `/dashboard` gọi `GET /api/admin/users/statistics`, máy chủ trả 403 cho Quản lý ⇒ "Không tải được trang" ngay sau đăng nhập.
 */
import fs from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import { navigationConfig } from "@/lib/config/navigation";
import {
  ACCOUNT_PATHS,
  filterNavigationByPath,
  filterNavigationByServerPermissions,
  flattenNavigation,
} from "@/lib/navigation/visibility";
import { hrefChup } from "@/test/menu-chup-may-chu";

import { DASHBOARD_PATH, FALLBACK_HOME_PATH, homePathForRole } from "./home-path";
import { getDefaultDashboard } from "./route-config";

/** `frontend/src` — tệp test này nằm ở `src/lib/auth/`. */
const SRC = path.resolve(__dirname, "../..");
const docMa = (duongTuongDoi: string): string => fs.readFileSync(path.join(SRC, duongTuongDoi), "utf8");
/** Bỏ các dòng chú thích thuần — chú thích được phép nhắc đường dẫn; chỉ MÃ mới không được chép bảng. */
const boDongChuThich = (ma: string): string =>
  ma
    .split("\n")
    .filter((dong) => !/^\s*(?:\/\/|\*|\/\*)/.test(dong))
    .join("\n");

/**
 * Thanh bên của vai (L3b): máy chủ trả đúng dòng bản chụp của vai (`src/test/menu-chup-may-chu.ts`, khoá bằng bản Python ở ca
 * máy chủ K-L3b-6e) rồi qua lớp đường — đúng chuỗi lọc thật, không còn luật vai theo mục ở giao diện.
 */
const menuCuaVai = (vai: string): string[] =>
  flattenNavigation(
    filterNavigationByServerPermissions(filterNavigationByPath(navigationConfig.groups, vai), {
      status: "ready",
      hrefs: new Set(hrefChup(vai)),
    }),
  ).map((i) => i.href);

/** Vai → trang chủ, VIẾT TAY. */
const BANG: Array<[string, string]> = [
  ["admin", "/dashboard"],
  ["manager", "/dashboard/officer"], // owner 05-12-2026 (a); cũ: /dashboard (trang đó 403 với Quản lý)
  ["officer", "/dashboard/officer"],
  ["accountant", "/finance"],
  ["collaborator", "/ctv"],
  ["user", "/notifications"],
];

/** Vai không có trong bảng — gồm tên trông giống vai thật (hoa / dấu cách) và tên trùng thuộc tính của `Object.prototype`. */
const VAI_LA = [
  "vai_tu_tao",
  "",
  "ADMIN",
  "Officer",
  "admin ",
  " user",
  "constructor",
  "__proto__",
  "toString",
  "hasOwnProperty",
  "valueOf",
];

/** Claim `role` trong JWT không phải chuỗi — `String(claim)` sẽ ra đúng tên một vai thật ở hai ca cuối. */
const CLAIM_KHONG_PHAI_CHUOI: Record<string, unknown> = {
  "vắng mặt": undefined,
  null: null,
  "số 0": 0,
  "số 1": 1,
  true: true,
  "đối tượng rỗng": {},
  "mảng rỗng": [],
  'mảng ["admin"]': ["admin"],
  "đối tượng có toString() trả admin": { toString: () => "admin" },
};

describe("homePathForRole — bảng vai → trang chủ (viết tay)", () => {
  it.each(BANG)("vai %s ⇒ %s", (vai, trangChu) => {
    expect(homePathForRole(vai)).toBe(trangChu);
  });

  it.each(VAI_LA)("vai lạ %j ⇒ trang dự phòng /profile (fail-closed)", (vai) => {
    expect(homePathForRole(vai)).toBe("/profile");
  });

  it.each(Object.keys(CLAIM_KHONG_PHAI_CHUOI))("claim vai không phải chuỗi (%s) ⇒ trang dự phòng /profile", (ten) => {
    expect(homePathForRole(CLAIM_KHONG_PHAI_CHUOI[ten])).toBe("/profile");
  });

  it("hằng số: bí danh trang chủ là /dashboard, trang dự phòng là /profile", () => {
    expect(DASHBOARD_PATH).toBe("/dashboard");
    expect(FALLBACK_HOME_PATH).toBe("/profile");
  });
});

describe("homePathForRole — bất biến an toàn", () => {
  // Fail-open: vai lạ ở lại trang quản trị. Vòng: nhánh `/dashboard` của proxy tự đẩy vai ấy về chính `/dashboard`.
  it.each(["manager", "officer", "accountant", "collaborator", "user", "vai_tu_tao", "", "constructor"])(
    "vai %j KHÔNG ở lại trang quản trị /dashboard (không fail-open, không vòng)",
    (vai) => {
      expect(homePathForRole(vai)).not.toBe("/dashboard");
    },
  );

  it("trang dự phòng thuộc ACCOUNT_PATHS — trang mọi người đã đăng nhập đều vào được", () => {
    expect(ACCOUNT_PATHS).toContain(FALLBACK_HOME_PATH);
  });

  it.each([...BANG.map(([vai]) => vai), "vai_tu_tao"])("vai %j: trang chủ có app/(dashboard)…/page.tsx", (vai) => {
    const trangChu = homePathForRole(vai);
    expect(fs.existsSync(path.join(SRC, `app/(dashboard)${trangChu}/page.tsx`)), trangChu).toBe(true);
  });

  // Đối chiếu menu (R126): trang chủ phải là chỗ máy chủ CHO vai ấy vào — chính là mục trong thanh bên của vai đó (L3b: bản chụp
  // máy chủ ∩ lớp đường).
  it.each(["admin", "manager", "officer", "accountant", "collaborator", "user"])("vai %s: trang chủ nằm trong menu thanh bên của CHÍNH vai ấy", (vai) => {
    expect(menuCuaVai(vai), `vai ${vai}`).toContain(homePathForRole(vai));
  });

  // R138 (owner, 04-12-2026) — đã ĐẢO ca "NỢ K6 — Kế toán". Trước: đích cuối của Kế toán là `/dashboard/officer`, nơi
  // `OfficerDashboardClient` chỉ cho Admin / Quản lý / cán bộ nên Kế toán nhận "Không có quyền truy cập" (cùng lỗi K6 của vai
  // "user"), và mục đó không nằm trong menu Kế toán. Nay: `/finance` — mục "Tổng quan tài chính" có trong menu Kế toán, proxy cho
  // Kế toán vào `/finance*`, máy chủ CHO `GET /api/finance/dashboard`. Bảng kỳ vọng viết tay, không dẫn xuất từ mã.
  it("R138 — Kế toán: trang chủ là /finance (có trong menu Kế toán), KHÔNG phải /dashboard/officer (trang đó chặn Kế toán)", () => {
    const hrefThay = menuCuaVai("accountant");
    expect(homePathForRole("accountant")).toBe("/finance");
    expect(hrefThay).toContain("/finance");
    expect(hrefThay).not.toContain("/dashboard/officer");
  });

  // Owner 05-12-2026 "chọn (a)" — trang chủ của Quản lý. Nguồn: phiên đăng nhập thật vai Quản lý trên production (nghiệm thu L1 05-12 và
  // L2 07-12): `/dashboard` ⇒ "Không tải được trang" vì phía máy chủ Next gọi `GET /api/admin/users/statistics` ⇒ 403; `/dashboard/officer`
  // máy chủ CHO Quản lý. Mỗi ca khoá MỘT bất biến, kỳ vọng viết tay.
  describe("owner 05-12 — trang chủ của Quản lý", () => {
    it("Quản lý đặt chân ở /dashboard/officer (Hiệu suất tuyển sinh)", () => {
      expect(homePathForRole("manager")).toBe("/dashboard/officer");
    });

    it("Admin vẫn đặt chân ở /dashboard (đối chứng — việc đổi chỉ chạm Quản lý)", () => {
      expect(homePathForRole("admin")).toBe("/dashboard");
    });

    it("Admin là vai DUY NHẤT ở lại /dashboard: không vai chuẩn nào khác có trang chủ /dashboard", () => {
      const oLai = ["admin", "manager", "officer", "accountant", "collaborator", "user"].filter((v) => homePathForRole(v) === "/dashboard");
      expect(oLai).toEqual(["admin"]);
    });
  });
});

describe("bản chép còn lại phải khớp bảng", () => {
  it.each(["admin", "manager", "officer", "accountant", "collaborator", "user", "vai_tu_tao", ""])(
    "route-config.getDefaultDashboard(%j) = homePathForRole",
    (vai) => {
      expect(getDefaultDashboard(vai)).toBe(homePathForRole(vai));
    },
  );
});

describe("nơi gọi — không nơi nào chép lại bảng (CLAUDE.md §7)", () => {
  /** Mọi nơi từng tự chọn "trang chủ theo vai" (đo bằng grep toàn `src`, bỏ test). */
  const NOI_GOI = [
    "proxy.ts",
    "hooks/useAuth.ts",
    "lib/auth/route-config.ts",
    "app/(dashboard)/dashboard/page.tsx",
    "app/(dashboard)/dashboard/officer/collaborators/page.tsx",
    // L3b C1: lớp đường dùng chung (proxy + menu) hỏi `homePathForRole` cho nhánh `/dashboard` — một nơi gọi mới (CLAUDE.md §6).
    "lib/auth/route-access.ts",
  ];
  // `route-config.ts` hết bảng quyền truy cập riêng (`routeAccessConfig` đã xoá, owner 08-12-2026 mục 17) nên không còn chuỗi đích
  // trang chủ hợp lệ nào cần miễn: MỌI nơi trong danh sách đều phải không chép bảng (trước đây tệp này bị loại khỏi ca "KHÔNG tự viết").
  // R138: thêm đích mới `/finance` của Kế toán vào danh sách — một đích không có trong danh sách là một đích có thể bị chép
  // lại thành bảng riêng mà khoá này không thấy (CLAUDE.md §6).
  const DICH_TRANG_CHU_DAT_TRONG_NHAY = /["'`]\/(?:ctv|dashboard\/officer|notifications|profile|finance)["'`]/;
  // Tiền tố khu tài chính `["/finance"]` (không phải đích trang chủ) — hợp lệ. L3b C1 dời nó từ `proxy.ts` (`FINANCE_ROUTES`)
  // sang `lib/auth/route-access.ts` (`FINANCE_ROUTE_PREFIXES`); miễn ĐÚNG dòng ấy, nên `proxy.ts` nay không còn miễn trừ nào.
  const boBangTuyenTaiChinh = (ma: string): string =>
    ma.replace(/^const FINANCE_ROUTE_PREFIXES: readonly string\[\] = \["\/finance"\]$/m, "");

  it.each(NOI_GOI)("%s gọi homePathForRole", (tep) => {
    expect(docMa(tep)).toMatch(/\bhomePathForRole\(/);
  });

  it.each(NOI_GOI)("%s KHÔNG tự viết đích trang chủ (/ctv, /dashboard/officer, /notifications, /profile, /finance) thành bảng riêng", (tep) => {
    expect(boBangTuyenTaiChinh(boDongChuThich(docMa(tep)))).not.toMatch(DICH_TRANG_CHU_DAT_TRONG_NHAY);
  });
});
