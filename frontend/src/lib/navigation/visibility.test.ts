/**
 * Mục 10 / R117 / R121 / L3b — hàm lọc menu THUẦN một nguồn (`visibility.ts`): lớp ĐƯỜNG (`filterNavigationByPath` — gọi lại
 * `canRoleOpenPath` của cổng vào trang), danh sách máy chủ (`filterNavigationByServerPermissions`, so BẰNG `href`), đệ quy trang
 * con, mục "sở hữu" một đường (trang con thuộc mục cha), lọc "Trang gần đây". Cấu hình giả (có cấp 3) để khoá phần đệ quy mà cấu
 * hình thật chưa dùng; các ca R117 / "Trang gần đây" đọc cấu hình THẬT.
 *
 * L3b: giao diện không còn luật vai theo mục (`roles` / `excludeRoles`) hay cờ theo mục — cấu hình giả dưới đây cũng không có.
 */
import { describe, expect, it } from "vitest"

import { navigationConfig } from "@/lib/config/navigation"
import type { NavGroup } from "@/types/navigation"

import {
  filterNavigationByPath,
  filterNavigationByServerPermissions,
  findNavLabel,
  findOwnerNavItem,
  flattenNavigation,
  isPathVisible,
  type ServerNavPermission,
} from "./visibility"

/** Máy chủ (giả) trả đúng tập `href` này. */
const san = (ds: Iterable<string>): ServerNavPermission => ({ status: "ready", hrefs: new Set(ds) })

const hrefs = (groups: NavGroup[]) => flattenNavigation(groups).map((i) => i.href)
const MOI = hrefs(navigationConfig.groups)

/** Cấu hình giả có ba cấp (nhóm → mục → trang con → trang cháu); mục nằm trong / ngoài khu `/admin`, `/finance`. */
const GIA: NavGroup[] = [
  {
    title: "Nhóm A",
    items: [
      { label: "Chung", href: "/chung" },
      { label: "Quản trị", href: "/admin/gia" },
      { label: "Tài chính", href: "/finance/gia" },
      {
        label: "Cha",
        href: "/cha",
        children: [
          { label: "Con quản trị", href: "/admin/cha-con" },
          { label: "Con chung", href: "/cha/con-chung", children: [{ label: "Cháu", href: "/cha/con-chung/chau" }] },
        ],
      },
    ],
  },
  { title: "Nhóm B", items: [{ label: "Quản trị B", href: "/admin/gia-b" }] },
]

describe("filterNavigationByPath — lớp đường, đệ quy trang con", () => {
  it("Cán bộ: bỏ mục khu quản trị + khu tài chính, bỏ trang con khu quản trị, giữ trang con chung; nhóm rỗng bị bỏ", () => {
    const nav = filterNavigationByPath(GIA, "officer")
    expect(nav.map((g) => g.title)).toEqual(["Nhóm A"])
    expect(hrefs(nav)).toEqual(["/chung", "/cha", "/cha/con-chung", "/cha/con-chung/chau"])
  })

  it("Kế toán: giữ khu tài chính, bỏ khu quản trị", () => {
    expect(hrefs(filterNavigationByPath(GIA, "accountant"))).toEqual([
      "/chung",
      "/finance/gia",
      "/cha",
      "/cha/con-chung",
      "/cha/con-chung/chau",
    ])
  })

  it("Quản lý: khu quản trị + tài chính đều mở (hasAdminAccess của lib/config/roles.ts — không phải ADMIN_ROLES của utils)", () => {
    expect(hrefs(filterNavigationByPath(GIA, "manager"))).toEqual(hrefs(GIA))
  })

  it("không vai / vai lạ ⇒ chỉ mục ngoài khu quản trị / tài chính", () => {
    for (const vai of [null, undefined, "", "vai_tu_tao"]) {
      expect(hrefs(filterNavigationByPath(GIA, vai)), String(vai)).toEqual(["/chung", "/cha", "/cha/con-chung", "/cha/con-chung/chau"])
    }
  })

  it("trang con bị lọc HẾT ⇒ bỏ luôn mục cha; mục cha bị chặn ⇒ mất cả trang con chung", () => {
    const g: NavGroup[] = [
      {
        title: "X",
        items: [
          { label: "Cha", href: "/cha", children: [{ label: "Con", href: "/admin/con" }] },
          { label: "Cha quản trị", href: "/admin/cha", children: [{ label: "Con chung", href: "/con-chung" }] },
        ],
      },
    ]
    expect(filterNavigationByPath(g, "officer")).toEqual([])
    expect(hrefs(filterNavigationByPath(g, "admin"))).toEqual(["/cha", "/admin/con", "/admin/cha", "/con-chung"])
  })

  it("/dashboard so ĐÚNG đường: chỉ Admin giữ /dashboard; /dashboard/officer còn với mọi vai (cấu hình thật)", () => {
    for (const vai of ["manager", "officer", "accountant", "collaborator", "user", "vai_tu_tao"]) {
      const h = hrefs(filterNavigationByPath(navigationConfig.groups, vai))
      expect(h, vai).not.toContain("/dashboard")
      expect(h, vai).toContain("/dashboard/officer")
    }
    expect(hrefs(filterNavigationByPath(navigationConfig.groups, "admin"))).toContain("/dashboard")
  })
})

/**
 * Danh sách máy chủ: chỉ `ready` mới có tập `href`; MỌI trạng thái khác — kể cả `password_change_required` (tài khoản bị buộc
 * đổi mật khẩu, gói menu 07-12) — ẨN mọi mục, kể cả với Admin. Trạng thái mới KHÔNG được thành đường lọt menu.
 */
describe("filterNavigationByServerPermissions — trạng thái không phải ready ⇒ ẩn mọi mục (cấu hình thật)", () => {
  it.each<[string, ServerNavPermission]>([
    ["idle", { status: "idle" }],
    ["loading", { status: "loading" }],
    ["error", { status: "error" }],
    ["password_change_required", { status: "password_change_required" }],
  ])("%s ⇒ không mục nào (riêng bước máy chủ lẫn cả chuỗi lớp đường → máy chủ, Admin)", (_ten, perm) => {
    expect(hrefs(filterNavigationByServerPermissions(navigationConfig.groups, perm))).toEqual([])
    expect(hrefs(filterNavigationByServerPermissions(filterNavigationByPath(navigationConfig.groups, "admin"), perm))).toEqual([])
  })

  it("đối chứng: ready với đủ href ⇒ có mục (các ca trên không xanh rỗng vì cấu hình rỗng)", () => {
    expect(hrefs(filterNavigationByServerPermissions(navigationConfig.groups, san(MOI)))).toEqual(MOI)
    expect(hrefs(filterNavigationByServerPermissions(filterNavigationByPath(navigationConfig.groups, "admin"), san(MOI)))).toContain(
      "/leads",
    )
  })

  it("so BẰNG href, không tiền tố; đệ quy: mục cha không còn trang con nào ⇒ bị bỏ", () => {
    expect(hrefs(filterNavigationByServerPermissions(GIA, san(["/chung/x", "/chun"])))).toEqual([])
    expect(hrefs(filterNavigationByServerPermissions(GIA, san(["/cha", "/cha/con-chung", "/cha/con-chung/chau"])))).toEqual([
      "/cha",
      "/cha/con-chung",
      "/cha/con-chung/chau",
    ])
    expect(hrefs(filterNavigationByServerPermissions(GIA, san(["/cha"])))).toEqual([])
  })
})

describe("findOwnerNavItem / findNavLabel — trang con thuộc mục cha (cấu hình thật)", () => {
  it.each<[string, string | null]>([
    ["/leads/12", "/leads"],
    ["/leads/pipeline", "/leads/pipeline"],
    ["/cross-review/5", "/cross-review"],
    ["/admin/users/7", "/admin/users"],
    ["/admin/organization-tree", "/admin/organization-tree"],
    ["/admin/kpi-planning/3", "/admin/kpi-hub"],
    ["/khong-co-muc", null],
  ])("%s ⇒ mục %s", (path, owner) => {
    expect(findOwnerNavItem(path)?.href ?? null).toBe(owner)
  })

  it("findNavLabel chỉ khớp ĐÚNG href", () => {
    expect(findNavLabel("/quota-tables")).toBe("Bảng chỉ tiêu năm")
    expect(findNavLabel("/leads/12")).toBeNull()
  })
})

describe("isPathVisible — 'Trang gần đây' lọc bằng CHÍNH menu đã lọc (R121.1)", () => {
  const thay = (role: string, ds: readonly string[] = MOI) =>
    filterNavigationByServerPermissions(filterNavigationByPath(navigationConfig.groups, role), san(ds))

  it("chưa có người dùng ⇒ không hiện gì", () => {
    expect(isPathVisible("/leads", thay("officer"), null)).toBe(false)
  })

  it("máy chủ thôi trả một mục ⇒ cả mục lẫn trang con không hiện; trả ⇒ hiện", () => {
    const bo = MOI.filter((h) => h !== "/cross-review")
    expect(isPathVisible("/cross-review", thay("officer", bo), "officer")).toBe(false)
    expect(isPathVisible("/cross-review/5", thay("officer", bo), "officer")).toBe(false)
    expect(isPathVisible("/cross-review/5", thay("officer"), "officer")).toBe(true)
  })

  it("trang con của mục bị lớp đường chặn ⇒ không hiện (dù máy chủ trả)", () => {
    expect(isPathVisible("/admin/users/7", thay("officer"), "officer")).toBe(false)
    expect(isPathVisible("/admin/users/7", thay("admin"), "admin")).toBe(true)
  })

  it("đường không thuộc mục nào ⇒ chỉ trang tài khoản", () => {
    expect(isPathVisible("/profile", thay("officer"), "officer")).toBe(true)
    expect(isPathVisible("/settings/sessions", thay("officer"), "officer")).toBe(true)
    expect(isPathVisible("/guideline", thay("admin"), "admin")).toBe(false)
  })
})

describe("R117 — 'Kế hoạch trả góp' (/admin/installment-plans) không ở menu kế toán (cấu hình thật)", () => {
  const coTraGop = (role: string) => hrefs(thayHet(role)).includes("/admin/installment-plans")
  const thayHet = (role: string) => filterNavigationByServerPermissions(filterNavigationByPath(navigationConfig.groups, role), san(MOI))

  it("Kế toán KHÔNG thấy, kể cả khi máy chủ (giả) trả mục ấy — lớp đường chặn khu quản trị", () => {
    expect(coTraGop("accountant")).toBe(false)
  })

  it("Admin vẫn thấy (không bớt quyền ai khác)", () => {
    expect(coTraGop("admin")).toBe(true)
  })
})
