/**
 * Mục 10 / R117 / R121 / L3b — hàm lọc menu THUẦN một nguồn (`visibility.ts`): lớp ĐƯỜNG (`filterNavigationByPath` — gọi lại
 * `canRoleOpenPath` của cổng vào trang), danh sách máy chủ (`filterNavigationByServerPermissions`, so BẰNG `href`), đệ quy trang
 * con, mục "sở hữu" một đường (trang con thuộc mục cha), lọc "Trang gần đây". Cấu hình giả (có cấp 3) để khoá phần đệ quy mà cấu
 * hình thật chưa dùng; các ca R117 / "Trang gần đây" đọc cấu hình THẬT.
 *
 * L3b: giao diện không còn luật vai theo mục (`roles` / `excludeRoles`) hay cờ theo mục — cấu hình giả dưới đây cũng không có.
 */
import { describe, expect, it } from "vitest"

import { canRoleOpenPath } from "@/lib/auth/route-access"
import { navigationConfig } from "@/lib/config/navigation"
import type { NavGroup } from "@/types/navigation"

import {
  NAV_REDIRECT_ALIASES,
  filterNavigationByPath,
  filterNavigationByServerPermissions,
  findNavLabel,
  findOwnerNavItem,
  flattenNavigation,
  isPathShownInMenu,
  isPathVisible,
  navTargetOf,
  normalizeNavPath,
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

/**
 * NỢ-2 sau L3b — `isPathShownInMenu`: MỘT hàm cho "lối tới đường này có hiện không" (cổng lối tắt, "Trang gần đây", vụn bánh mì).
 * Hai lớp, cả hai phải qua: lớp đường trên ĐƯỜNG GỐC (`canRoleOpenPath`) rồi mục sở hữu ĐÍCH HIỆU LỰC (`isPathVisible(navTargetOf())`).
 * Ca then chốt là bí danh `/admin/quota-tables` → `/quota-tables` (trỏ RA NGOÀI khu quản trị): chỉ làm nửa sau thì Cán bộ là Thư ký
 * (máy chủ trả `/quota-tables`) thấy lối tới đường mà proxy sẽ đẩy đi.
 */
describe("isPathShownInMenu — lớp đường trên ĐƯỜNG GỐC + mục sở hữu đích hiệu lực (NỢ-2)", () => {
  const thayMayChuTra = (role: string, ds: readonly string[]) =>
    filterNavigationByServerPermissions(filterNavigationByPath(navigationConfig.groups, role), san(ds))
  /** Máy chủ trả mục "Bảng chỉ tiêu năm" (người này là Thư ký Hội đồng) cùng một mục luôn có. */
  const THU_KY = ["/quota-tables", "/leads"]

  it("Cán bộ là Thư ký: lối tới /admin/quota-tables (đường gốc trong khu quản trị) ẨN dù mục sở hữu đích bí danh /quota-tables đang hiện; chính /quota-tables hiện", () => {
    const nav = thayMayChuTra("officer", THU_KY)
    expect(hrefs(nav)).toContain("/quota-tables") // mốc dương: mục sở hữu đích đang hiện
    expect(isPathShownInMenu("/admin/quota-tables", nav, "officer")).toBe(false)
    expect(isPathShownInMenu("/quota-tables", nav, "officer")).toBe(true)
  })

  it("đối chứng đo sức bắt: nửa sau MỘT MÌNH (isPathVisible trên đích bí danh) để lọt đúng ca trên", () => {
    const nav = thayMayChuTra("officer", THU_KY)
    expect(isPathVisible(navTargetOf("/admin/quota-tables"), nav, "officer")).toBe(true)
  })

  it.each(["admin", "manager"])("%s là Thư ký: đường gốc trong khu họ mở được ⇒ lối tới /admin/quota-tables HIỆN (cùng cổng lối tắt)", (vai) => {
    expect(isPathShownInMenu("/admin/quota-tables", thayMayChuTra(vai, THU_KY), vai)).toBe(true)
  })

  it("bỏ ?… và #… trước khi hỏi lớp đường (đường gốc, không dùng chuỗi nguyên)", () => {
    const nav = thayMayChuTra("officer", THU_KY)
    expect(isPathShownInMenu("/admin/quota-tables?year=2026", nav, "officer")).toBe(false)
    expect(isPathShownInMenu("/quota-tables?year=2026#bang", nav, "officer")).toBe(true)
  })

  it("'CTV của tôi' (chỉ Cán bộ — mảnh thứ tư của lớp đường): máy chủ (giả) trả cả bản kê ⇒ chỉ Cán bộ có lối tới; không vai ⇒ ẩn", () => {
    for (const vai of ["admin", "manager", "accountant", "collaborator", "user", "vai_tu_tao"]) {
      expect(isPathShownInMenu("/dashboard/officer/collaborators", thayMayChuTra(vai, MOI), vai), vai).toBe(false)
    }
    expect(isPathShownInMenu("/dashboard/officer/collaborators", thayMayChuTra("officer", MOI), "officer")).toBe(true)
    expect(isPathShownInMenu("/dashboard/officer/collaborators", thayMayChuTra("officer", MOI), null)).toBe(false)
  })

  /**
   * NỢ-2 vòng Codex V2 — chuẩn hoá MỘT lần (bỏ `?…` / `#…` rồi gạch chéo cuối) trước CẢ HAI lớp. Trước đó bảng bí danh tra BẰNG đúng khoá
   * nên `/admin/quota-tables/` không trúng bảng: Admin thấy lối tới `/admin/quota-tables` mà mất lối tới `/admin/quota-tables/`.
   */
  it.each<[string, boolean]>([
    ["admin", true],
    ["manager", true],
    ["officer", false],
  ])("/admin/quota-tables và /admin/quota-tables/ cho CÙNG kết quả — vai %s là Thư ký ⇒ hiện = %s", (vai, hien) => {
    const nav = thayMayChuTra(vai, THU_KY)
    expect(hrefs(nav)).toContain("/quota-tables") // mốc dương: mục sở hữu đích đang hiện (ca không xanh rỗng)
    for (const duong of ["/admin/quota-tables", "/admin/quota-tables/", "/admin/quota-tables/?year=2026", "/admin/quota-tables/#bang"]) {
      expect(isPathShownInMenu(duong, nav, vai), `${vai} ${duong}`).toBe(hien)
    }
  })

  /** Bí danh KHÁC ngoài quota-tables (bảng thật `NAV_REDIRECT_ALIASES`): chỉ chọn những bí danh mà mục sở hữu của đường thô KHÔNG tình cờ có sẵn. */
  it.each<[string, string, boolean]>([
    ["/reports/admissions-weekly", "officer", true],
    ["/reports/admissions-weekly", "admin", true],
    ["/admin/sms", "admin", true],
    ["/admin/sms", "officer", false],
    ["/admin", "admin", true],
    ["/admin", "officer", false],
  ])("bí danh %s, vai %s: có và không có gạch chéo cuối / truy vấn / neo cho CÙNG kết quả = %s", (bd, vai, hien) => {
    const nav = thayMayChuTra(vai, MOI)
    for (const duong of [bd, `${bd}/`, `${bd}/?x=1`, `${bd}#a`]) {
      expect(isPathShownInMenu(duong, nav, vai), `${vai} ${duong}`).toBe(hien)
    }
  })

  it("MỌI bí danh của bảng thật (trừ gốc `/`): cách viết có gạch chéo cuối ≡ không có, với mọi vai — và có ít nhất một ca HIỆN (không xanh rỗng)", () => {
    let hien = 0
    for (const bd of Object.keys(NAV_REDIRECT_ALIASES).filter((k) => k !== "/")) {
      for (const vai of ["admin", "manager", "accountant", "officer", "collaborator", "user", "vai_tu_tao"]) {
        const nav = thayMayChuTra(vai, MOI)
        const khongGach = isPathShownInMenu(bd, nav, vai)
        expect(isPathShownInMenu(`${bd}/`, nav, vai), `${bd}/ — vai ${vai}`).toBe(khongGach)
        if (khongGach) hien += 1
      }
    }
    expect(hien).toBeGreaterThan(0)
  })
})

describe("normalizeNavPath — bỏ ?… / #… rồi gạch chéo cuối (trừ đường gốc) — NỢ-2 vòng Codex V2", () => {
  it.each<[string, string]>([
    ["/admin/quota-tables", "/admin/quota-tables"],
    ["/admin/quota-tables/", "/admin/quota-tables"],
    ["/admin/quota-tables//", "/admin/quota-tables"],
    ["/admin/quota-tables/?year=2026", "/admin/quota-tables"],
    ["/admin/quota-tables/#bang", "/admin/quota-tables"],
    ["/admin/quota-tables?year=2026#bang", "/admin/quota-tables"],
    ["/", "/"],
    ["//", "/"],
    ["/?x=1", "/"],
    ["", ""],
    ["?x=1", ""],
  ])("%j ⇒ %j", (vao, ra) => {
    expect(normalizeNavPath(vao)).toBe(ra)
  })

  it("đường gốc `/` không bị xén thành rỗng ⇒ vẫn trúng bí danh `/` → `/tuyen-sinh` (hành vi cũ của navTargetOf giữ nguyên)", () => {
    expect(navTargetOf(normalizeNavPath("/"))).toBe("/tuyen-sinh")
    expect(navTargetOf("/")).toBe("/tuyen-sinh")
  })
})

/**
 * NỢ-2 vòng Codex V4 — đường khớp CHÍNH XÁC (không tiền tố) có `?…` / `#…`. Điểm mù của ca `?year=2026` cũ: `/admin/quota-tables?year=2026` vẫn
 * bị lớp đường đóng dù lớp đường KHÔNG cắt `?…` (khu quản trị so TIỀN TỐ), còn nửa sau (`navTargetOf`) tự cắt — nên bỏ bước cắt ở riêng vế lớp
 * đường vẫn xanh. Hai mảnh của `canRoleOpenPath` so BẰNG đúng chuỗi (ĐÚNG `/dashboard`, "CTV của tôi") mới lộ ra: dùng danh sách hiển thị MỞ HẾT
 * (không qua lớp đường) để nửa sau luôn qua ⇒ chỉ bước cắt `?…` / `#…` trước lớp đường quyết kết quả.
 */
describe("isPathShownInMenu — đường khớp chính xác có ?… / #…: lớp đường phải nhận đường ĐÃ CẮT (NỢ-2 vòng Codex V4)", () => {
  const MO_HET = filterNavigationByServerPermissions(navigationConfig.groups, san(MOI))
  const DUOI = ["?x=1", "#a", "?x=1#a"]
  const CTV = "/dashboard/officer/collaborators"

  it.each(["admin", "manager", "accountant", "collaborator", "user", "vai_tu_tao"])(
    "'CTV của tôi' + ?… / #…: vai %s (ngoài Cán bộ) ⇒ ẨN, dù danh sách hiển thị mở hết",
    (vai) => {
      expect(hrefs(MO_HET)).toContain(CTV) // mốc dương: nửa sau luôn qua
      for (const duoi of DUOI) expect(isPathShownInMenu(`${CTV}${duoi}`, MO_HET, vai), `${vai} ${duoi}`).toBe(false)
    },
  )

  it("'CTV của tôi' + ?… / #…: Cán bộ ⇒ HIỆN; không vai ⇒ ẩn", () => {
    for (const duoi of DUOI) {
      expect(isPathShownInMenu(`${CTV}${duoi}`, MO_HET, "officer"), `officer ${duoi}`).toBe(true)
      expect(isPathShownInMenu(`${CTV}${duoi}`, MO_HET, null), `null ${duoi}`).toBe(false)
    }
  })

  it.each(["manager", "officer", "accountant", "collaborator", "user", "vai_tu_tao"])(
    "ĐÚNG /dashboard + ?… / #…: vai %s (trang chủ KHÁC /dashboard) ⇒ ẨN, dù danh sách hiển thị mở hết",
    (vai) => {
      expect(hrefs(MO_HET)).toContain("/dashboard")
      for (const duoi of DUOI) expect(isPathShownInMenu(`/dashboard${duoi}`, MO_HET, vai), `${vai} ${duoi}`).toBe(false)
    },
  )

  it("ĐÚNG /dashboard + ?… / #…: Admin (trang chủ = /dashboard) ⇒ HIỆN", () => {
    for (const duoi of DUOI) expect(isPathShownInMenu(`/dashboard${duoi}`, MO_HET, "admin"), duoi).toBe(true)
  })

  it("gạch chéo cuối ở đường khớp chính xác: '/dashboard/' (Cán bộ) và 'CTV của tôi' + '/' (Quản lý) ⇒ ẨN như khi không có gạch (lớp đường nhận đường đã chuẩn hoá)", () => {
    expect(isPathShownInMenu("/dashboard/", MO_HET, "officer")).toBe(false)
    expect(isPathShownInMenu(`${CTV}/`, MO_HET, "manager")).toBe(false)
    expect(isPathShownInMenu("/dashboard/", MO_HET, "admin")).toBe(true) // đối chứng dương: Admin vẫn có
    expect(isPathShownInMenu(`${CTV}/`, MO_HET, "officer")).toBe(true)
  })

  it("đối chứng đo sức bắt: canRoleOpenPath trên chuỗi CÒN ?… cho qua (hàm đòi người gọi cắt) và nửa sau một mình cũng qua ⇒ chỉ bước cắt quyết các ca trên", () => {
    expect(canRoleOpenPath(`${CTV}?x=1`, "manager")).toBe(true)
    expect(canRoleOpenPath("/dashboard?x=1", "manager")).toBe(true)
    expect(isPathVisible(navTargetOf(`${CTV}?x=1`), MO_HET, "manager")).toBe(true)
    expect(isPathVisible(navTargetOf("/dashboard?x=1"), MO_HET, "manager")).toBe(true)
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
