/**
 * Mục 10 / R117 / R121 — hàm lọc menu THUẦN một nguồn (`visibility.ts`): luật `roles` / `excludeRoles`, cờ máy chủ, đệ quy
 * trang con, mục "sở hữu" một đường (trang con thuộc mục cha), lọc "Trang gần đây". Cấu hình giả (có cấp 3) để khoá phần đệ quy
 * mà cấu hình thật chưa dùng; các ca R117 đọc cấu hình THẬT.
 */
import { describe, expect, it } from "vitest"

import { navigationConfig } from "@/lib/config/navigation"
import type { NavGroup } from "@/types/navigation"

import {
  ALL_FLAGS_OFF,
  canSeeNavItem,
  filterNavigation,
  filterNavigationByRole,
  filterNavigationByServerFlags,
  filterNavigationByServerPermissions,
  findNavLabel,
  findOwnerNavItem,
  flattenNavigation,
  isPathVisible,
  navigationHasFlag,
  type ServerNavPermission,
} from "./visibility"

const BAT_HET = { "council-documents": true, "cross-review": true, "document-batches": true } as const

/**
 * Lượt L2: `filterNavigation` có bước 3 (quyền máy chủ, tham số BẮT BUỘC). Các ca dưới khoá bước VAI + CỜ ⇒ máy chủ cho MỌI
 * `href` của cấu hình đang lọc (bước 3 không thu hẹp gì); bước 3 có ca kiểm riêng (`server-gate-state.test.ts`,
 * `useNavigationPermissions.test.tsx`, `useVisibleNavigation.quyen-may-chu.test.tsx`).
 */
const choHet = (groups: NavGroup[]): ServerNavPermission => ({
  status: "ready",
  hrefs: new Set(flattenNavigation(groups).map((i) => i.href)),
})

/** Cấu hình giả có ba cấp (nhóm → mục → trang con → trang cháu). */
const GIA: NavGroup[] = [
  {
    title: "Nhóm A",
    items: [
      { label: "Công khai", href: "/cong-khai", roles: [] },
      { label: "Chỉ quản trị", href: "/quan-tri", roles: ["admin"] },
      { label: "Trừ cộng tác viên", href: "/tru-ctv", roles: [], excludeRoles: ["collaborator"] },
      {
        label: "Cha",
        href: "/cha",
        roles: [],
        children: [
          { label: "Con quản trị", href: "/cha/con-qt", roles: ["admin"] },
          {
            label: "Con chung",
            href: "/cha/con-chung",
            roles: [],
            children: [{ label: "Cháu theo cờ", href: "/cha/con-chung/chau", roles: [], serverFlag: "cross-review" }],
          },
        ],
      },
    ],
  },
  { title: "Nhóm B", items: [{ label: "Chỉ quản trị B", href: "/quan-tri-b", roles: ["admin"] }] },
]

const hrefs = (groups: NavGroup[]) => flattenNavigation(groups).map((i) => i.href)

describe("canSeeNavItem — luật duy nhất cho roles / excludeRoles", () => {
  it("roles rỗng ⇒ mọi vai; có roles ⇒ vai phải nằm trong", () => {
    expect(canSeeNavItem({ roles: [] }, "officer")).toBe(true)
    expect(canSeeNavItem({}, "collaborator")).toBe(true)
    expect(canSeeNavItem({ roles: ["admin"] }, "admin")).toBe(true)
    expect(canSeeNavItem({ roles: ["admin"] }, "manager")).toBe(false)
  })

  it("excludeRoles THẮNG roles", () => {
    expect(canSeeNavItem({ roles: [], excludeRoles: ["collaborator"] }, "collaborator")).toBe(false)
    expect(canSeeNavItem({ roles: ["collaborator"], excludeRoles: ["collaborator"] }, "collaborator")).toBe(false)
    expect(canSeeNavItem({ roles: [], excludeRoles: ["collaborator"] }, "officer")).toBe(true)
  })

  it("chưa có người dùng ⇒ chỉ mục công khai", () => {
    expect(canSeeNavItem({ roles: [] }, null)).toBe(true)
    expect(canSeeNavItem({ roles: ["admin"] }, undefined)).toBe(false)
  })
})

describe("filterNavigationByRole / filterNavigationByServerFlags — đệ quy trang con", () => {
  it("cán bộ: bỏ mục quản trị, bỏ trang con quản trị, giữ trang con chung; nhóm rỗng bị bỏ", () => {
    const nav = filterNavigationByRole(GIA, "officer")
    expect(nav.map((g) => g.title)).toEqual(["Nhóm A"])
    expect(hrefs(nav)).toEqual(["/cong-khai", "/tru-ctv", "/cha", "/cha/con-chung", "/cha/con-chung/chau"])
  })

  it("trang con bị lọc HẾT ⇒ bỏ luôn mục cha (không để mục cha rỗng)", () => {
    const g: NavGroup[] = [
      { title: "X", items: [{ label: "Cha", href: "/cha", roles: [], children: [{ label: "Con", href: "/cha/con", roles: ["admin"] }] }] },
    ]
    expect(filterNavigationByRole(g, "officer")).toEqual([])
    expect(hrefs(filterNavigationByRole(g, "admin"))).toEqual(["/cha", "/cha/con"])
  })

  it("cờ máy chủ tắt ⇒ trang cháu mang cờ bị bỏ, cha còn trang con khác thì giữ; bật ⇒ hiện", () => {
    const vai = filterNavigationByRole(GIA, "officer")
    expect(hrefs(filterNavigationByServerFlags(vai, ALL_FLAGS_OFF))).not.toContain("/cha/con-chung/chau")
    expect(hrefs(filterNavigationByServerFlags(vai, { ...ALL_FLAGS_OFF, "cross-review": true }))).toContain("/cha/con-chung/chau")
    // con-chung chỉ có trang cháu mang cờ ⇒ cờ tắt thì con-chung (mục có trang con) bị bỏ, kéo theo cha nếu không còn gì
    expect(hrefs(filterNavigation(GIA, "officer", ALL_FLAGS_OFF, choHet(GIA)))).toEqual(["/cong-khai", "/tru-ctv"])
  })

  it("navigationHasFlag nhìn cả trang con", () => {
    expect(navigationHasFlag(GIA, "cross-review")).toBe(true)
    expect(navigationHasFlag(GIA, "document-batches")).toBe(false)
  })
})

/**
 * Bước 3: chỉ `ready` mới có tập `href`; MỌI trạng thái khác — kể cả `password_change_required` (tài khoản bị buộc đổi mật khẩu,
 * gói menu 07-12) — ẨN mọi mục, kể cả với admin và khi mọi cờ máy chủ bật. Trạng thái mới KHÔNG được thành đường lọt menu.
 */
describe("filterNavigationByServerPermissions — trạng thái không phải ready ⇒ ẩn mọi mục (cấu hình thật)", () => {
  it.each<[string, ServerNavPermission]>([
    ["idle", { status: "idle" }],
    ["loading", { status: "loading" }],
    ["error", { status: "error" }],
    ["password_change_required", { status: "password_change_required" }],
  ])("%s ⇒ không mục nào (bước 3 riêng lẫn cả chuỗi vai → cờ → quyền, admin, mọi cờ bật)", (_ten, perm) => {
    expect(hrefs(filterNavigationByServerPermissions(navigationConfig.groups, perm))).toEqual([])
    expect(hrefs(filterNavigation(navigationConfig.groups, "admin", BAT_HET, perm))).toEqual([])
  })

  it("đối chứng: ready với đủ href ⇒ có mục (hai ca trên không xanh rỗng vì cấu hình rỗng)", () => {
    const ready = choHet(navigationConfig.groups)
    expect(hrefs(filterNavigationByServerPermissions(navigationConfig.groups, ready)).length).toBeGreaterThan(0)
    expect(hrefs(filterNavigation(navigationConfig.groups, "admin", BAT_HET, ready))).toContain("/leads")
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
  const thay = (role: string, flags = ALL_FLAGS_OFF) =>
    filterNavigation(navigationConfig.groups, role, flags, choHet(navigationConfig.groups))

  it("chưa có người dùng ⇒ không hiện gì", () => {
    expect(isPathVisible("/leads", thay("officer"), null)).toBe(false)
  })

  it("mục mất cờ ⇒ cả mục lẫn trang con không hiện; cờ bật ⇒ hiện", () => {
    expect(isPathVisible("/cross-review", thay("officer"), "officer")).toBe(false)
    expect(isPathVisible("/cross-review/5", thay("officer"), "officer")).toBe(false)
    expect(isPathVisible("/cross-review/5", thay("officer", BAT_HET), "officer")).toBe(true)
  })

  it("trang con của mục bị chặn theo vai ⇒ không hiện", () => {
    expect(isPathVisible("/admin/users/7", thay("officer"), "officer")).toBe(false)
    expect(isPathVisible("/admin/users/7", thay("admin"), "admin")).toBe(true)
  })

  it("đường không thuộc mục nào ⇒ chỉ trang tài khoản", () => {
    expect(isPathVisible("/profile", thay("officer"), "officer")).toBe(true)
    expect(isPathVisible("/settings/sessions", thay("officer"), "officer")).toBe(true)
    expect(isPathVisible("/guideline", thay("admin"), "admin")).toBe(false)
  })
})

describe("R117 — 'Kế hoạch trả góp' (/admin/installment-plans) bỏ khỏi menu kế toán (cấu hình thật)", () => {
  const coTraGop = (role: string) =>
    hrefs(filterNavigation(navigationConfig.groups, role, BAT_HET, choHet(navigationConfig.groups))).includes(
      "/admin/installment-plans",
    )

  it("kế toán KHÔNG thấy, kể cả khi mọi cờ máy chủ bật", () => {
    expect(coTraGop("accountant")).toBe(false)
  })

  it("Admin vẫn thấy (không bớt quyền ai khác)", () => {
    expect(coTraGop("admin")).toBe(true)
  })
})
