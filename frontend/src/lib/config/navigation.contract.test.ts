/**
 * Hợp đồng cây menu — L3b (kế hoạch L3b bản 2 §3, §7.2; trước đó: kế hoạch menu + P2 §5.3, owner R120 + R121 + R126). Đọc cấu
 * hình THẬT + chuỗi lọc THẬT (`useVisibleNavigation`: bản kê → lớp đường → danh sách máy chủ) + proxy THẬT.
 *
 * Từ L3b giao diện KHÔNG còn luật vai theo mục: "vai nào thấy mục nào" = máy chủ trả gì (bản chụp `src/test/menu-chup-may-chu.ts`,
 * khoá bằng bản Python ở ca máy chủ K-L3b-6e) ∩ lớp đường (`canRoleOpenPath` — cùng hàm của cổng vào trang).
 *
 * (a) F-L3b-2: mỗi dòng bản chụp (6 vai + Quản lý chưa gán đơn vị) — máy chủ giả trả ĐÚNG dòng ấy ⇒ thanh bên hiện ĐÚNG danh sách
 *     `href` viết THẲNG ở đây (không dẫn xuất từ cấu hình hay bản chụp): Admin 51 · Quản lý 21 · QL chưa gán 19 · Cán bộ 6 ·
 *     Kế toán 8 · CTV 1 · user 1. Cán bộ / Kế toán mất `/admin/collaborators`, `/admin/users` (máy chủ trả, cổng vào trang đẩy
 *     đi — owner Q1 = A).
 * (b) Mọi `href` có `app/(dashboard)${href}/page.tsx`.
 * (c) "Menu ⊆ proxy": máy chủ trả CẢ bản kê ⇒ mọi mục còn sau lớp đường được `proxy()` THẬT cho đi tiếp, không rẽ (6 vai + vai lạ).
 *     Chiều ngược (proxy cho qua ⇒ menu giữ) và các đường dò `/admin`, `/administrator`… ở `lib/auth/route-access.test.ts` (F-L3b-5).
 * (d) F-L3b-7: `/dashboard` so ĐÚNG đường — máy chủ (giả) trả `/dashboard` cho vai khác Admin ⇒ KHÔNG hiện; Admin ⇒ hiện.
 * (e) Không nhãn / tên nhóm / `href` nào trùng.
 * (f) Không chữ tiếng Anh bị cấm trong nhãn / tên nhóm (giữ "Lead", "KPI", "SMS", "CTV", "THCS" — R120 H0).
 * (g) H11: "Cài đặt tài khoản" (`/settings`) KHÔNG ở thanh bên; lối vào vẫn còn ở menu góc người dùng (`NavUser`).
 * F-L3b-3: Thư ký Hội đồng — máy chủ trả bản chụp + `/quota-tables` cho Quản lý / Cán bộ ⇒ hiện "Bảng chỉ tiêu năm" (22 / 7).
 * Gói "Nhật ký thao tác chỉ Quản trị viên" (owner Q-NK-2 duyệt 10-12-2026): hai dòng Quản lý bỏ `/admin/audit-logs` ⇒ Quản lý
 * 22→21, QL chưa gán 20→19, Quản lý là Thư ký 23→22. Admin giữ 51.
 * F-L3b-8: vai lạ `vai_tu_tao`, máy chủ trả cả bản kê ⇒ thấy ĐÚNG các mục ngoài `/admin…`, `/finance…`, `/dashboard` và ngoài
 *          "CTV của tôi" (chỉ Cán bộ — mảnh thứ tư của lớp đường, NỢ-1 sau L3b) (thay ca "vai lạ fail-closed" cũ — hành vi mới có
 *          chủ ý, kế hoạch §2.2 V4).
 *
 * Bảng "mục bị CẤM theo vai" (R126) không còn ở giao diện: bất biến "giao diện không hiện thứ máy chủ không trả" là F-L3b-9 (bốn
 * tệp test lối menu); bảng cấm viết tay còn MỘT bản ở máy chủ (`app/core/menu_bi_cam_theo_vai.py`, khoá với bản chụp bằng 6c).
 */
import fs from "node:fs"
import path from "node:path"

import { renderHook, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { NextRequest } from "next/server"

import { useVisibleNavigation } from "@/hooks/useVisibleNavigation"
import { filterNavigationByPath, flattenNavigation } from "@/lib/navigation/visibility"
import { proxy } from "@/proxy"
import { DONG_CHUP, hrefChup, vaiCuaDong } from "@/test/menu-chup-may-chu"
import { MOI_HREF_BAN_KE, datNguoiTrongKho, mocMenuMayChu, nguoiThu, taoWrapper } from "@/test/navigation-test-helpers"

import { navigationConfig } from "./navigation"

vi.mock("next/navigation", () => ({
  usePathname: () => "/notifications",
  useRouter: () => ({ push: () => undefined, replace: () => undefined, back: () => undefined, refresh: () => undefined }),
}))

afterEach(() => {
  datNguoiTrongKho(null)
})

/**
 * Thanh bên THẬT của một người vai `role` khi máy chủ (giả) trả đúng `hrefs`: dựng `useVisibleNavigation`, chờ danh sách máy chủ
 * `ready`, trả các `href` theo thứ tự hiển thị. Đo qua chuỗi thật ⇒ bỏ lớp đường ở BẤT KỲ chỗ ghép nào cũng đỏ (M-2a).
 */
async function thanhBen(role: string, hrefs: readonly string[]): Promise<string[]> {
  datNguoiTrongKho(nguoiThu(7, role))
  mocMenuMayChu({ kieu: "ok", hrefs })
  const { result, unmount } = renderHook(() => useVisibleNavigation(), { wrapper: taoWrapper() })
  await waitFor(() => expect(result.current.permission.status).toBe("ready"))
  const ra = flattenNavigation(result.current.navigation).map((i) => i.href)
  unmount()
  return ra
}

// ─────────────────────────────── (a) F-L3b-2 — bảng duyệt theo dòng bản chụp ───────────────────────────────
/** Danh sách `href` thanh bên hiện — VIẾT TAY theo bản chụp owner xác nhận 10-12-2026, đúng thứ tự hiển thị. */
const HREF_THAY: Record<string, string[]> = {
  admin: [
    "/dashboard",
    "/dashboard/officer",
    "/notifications",
    "/leads",
    "/leads/pipeline",
    "/admin/pipeline",
    "/admin/distribution",
    "/admissions",
    "/document-batches",
    "/reopen-requests",
    "/admin/cross-review-grants",
    "/quota-tables",
    "/review-sessions",
    "/admin/council-documents",
    "/admin/review-secretaries",
    "/finance",
    "/finance/invoices",
    "/finance/payments/import",
    "/finance/debt-report",
    "/finance/refunds",
    "/finance/overpayments",
    "/admin/tuition-discount",
    "/admin/installment-plans",
    "/admin/collaborators",
    "/admin/commissions",
    "/admin/commission-policies",
    "/reports/admission-overview",
    "/admin/kpi-hub",
    "/admin/notification-rules",
    "/admin/notification-templates",
    "/admin/notification-deliveries",
    "/admin/notification-consents",
    "/admin/sms/contacts",
    "/admin/sms/campaigns",
    "/admin/sms/reports",
    "/admin/sms/opt-out",
    "/admin/organization",
    "/admin/organization-tree",
    "/admin/admission-config",
    "/admin/priority-config",
    "/admin/commune-kv",
    "/admin/vn-schools",
    "/admin/thcs-school-mapping",
    "/admin/config",
    "/admin/users",
    "/admin/policies",
    "/admin/system-config",
    "/admin/monitoring",
    "/admin/admission-backfill-queue",
    "/admin/deleted-items",
    "/admin/audit-logs",
  ],
  // Quản lý có đơn vị: lớp đường giữ cả 7 mục `/admin/*` máy chủ trả (khu quản trị mở cho Quản lý — `hasAdminAccess`).
  manager: [
    "/dashboard/officer",
    "/notifications",
    "/leads",
    "/leads/pipeline",
    "/admissions",
    "/document-batches",
    "/reopen-requests",
    "/admin/council-documents",
    "/finance",
    "/finance/invoices",
    "/finance/payments/import",
    "/finance/debt-report",
    "/finance/refunds",
    "/finance/overpayments",
    "/admin/collaborators",
    "/admin/commissions",
    "/reports/admission-overview",
    "/admin/kpi-hub",
    "/admin/organization-tree",
    "/admin/users",
    "/admin/deleted-items",
    "/admin/audit-logs",
  ],
  // Quản lý chưa gán đơn vị: máy chủ không trả "Lô duyệt giấy", "Văn bản Hội đồng".
  manager_no_unit: [
    "/dashboard/officer",
    "/notifications",
    "/leads",
    "/leads/pipeline",
    "/admissions",
    "/reopen-requests",
    "/finance",
    "/finance/invoices",
    "/finance/payments/import",
    "/finance/debt-report",
    "/finance/refunds",
    "/finance/overpayments",
    "/admin/collaborators",
    "/admin/commissions",
    "/reports/admission-overview",
    "/admin/kpi-hub",
    "/admin/organization-tree",
    "/admin/users",
    "/admin/deleted-items",
    "/admin/audit-logs",
  ],
  // Cán bộ: máy chủ trả 8, lớp đường bỏ `/admin/collaborators`, `/admin/users` (cổng vào trang đẩy Cán bộ khỏi `/admin*`).
  officer: [
    "/dashboard/officer",
    "/notifications",
    "/leads",
    "/leads/pipeline",
    "/admissions",
    "/dashboard/officer/collaborators",
  ],
  // Kế toán: máy chủ trả 10, lớp đường bỏ đúng hai mục `/admin/*` như Cán bộ.
  accountant: [
    "/notifications",
    "/leads/pipeline",
    "/finance",
    "/finance/invoices",
    "/finance/payments/import",
    "/finance/debt-report",
    "/finance/refunds",
    "/finance/overpayments",
  ],
  collaborator: ["/ctv"],
  user: ["/notifications"],
}

/**
 * Số mục thanh bên mỗi dòng — chép vào bàn giao (khớp buổi nghiệm thu 10-12: A 51 · QL 22 · CB 6 · KT 8 · CTV 1 · user 1; gói
 * "Nhật ký thao tác chỉ Quản trị viên" 11-12: QL 22→21, QL chưa gán 20→19).
 */
const SO_MUC: Record<string, number> = {
  admin: 51,
  manager: 22,
  manager_no_unit: 20,
  officer: 6,
  accountant: 8,
  collaborator: 1,
  user: 1,
}

const TAT_CA = flattenNavigation(navigationConfig.groups)

describe("(a) F-L3b-2 — thanh bên từng dòng bản chụp = bản chụp máy chủ ∩ lớp đường", () => {
  it("12 nhóm, đúng thứ tự (không còn nhóm 'Tài khoản' — H11)", () => {
    expect(navigationConfig.groups.map((g) => g.title)).toEqual([
      "Tổng quan",
      "Lead và tư vấn",
      "Hồ sơ và duyệt giấy",
      "Xét tuyển và Hội đồng",
      "Tài chính",
      "Cộng tác viên",
      "Báo cáo và chỉ số",
      "Thông báo tự động",
      "SMS tiếp thị",
      "Danh mục và cấu hình",
      "Người dùng và phân quyền",
      "Hệ thống",
    ])
  })

  it("neo: bảng viết tay phủ ĐỦ 7 dòng bản chụp, số mục khớp bảng bàn giao", () => {
    expect(Object.keys(HREF_THAY)).toEqual([...DONG_CHUP])
    expect(Object.fromEntries(Object.entries(HREF_THAY).map(([k, v]) => [k, v.length]))).toEqual(SO_MUC)
  })

  it.each([...DONG_CHUP])("dòng %s — máy chủ trả đúng bản chụp ⇒ thanh bên đúng danh sách viết tay", async (dong) => {
    expect(await thanhBen(vaiCuaDong(dong), hrefChup(dong))).toEqual(HREF_THAY[dong])
  })
})

describe("(b) mọi href có trang thật", () => {
  it.each(TAT_CA.map((i) => [i.href, i.label] as const))("%s (%s) có app/(dashboard)…/page.tsx", (href) => {
    const page = path.resolve(__dirname, `../../app/(dashboard)${href}/page.tsx`)
    expect(fs.existsSync(page), page).toBe(true)
  })
})

// ─────────────────────────────── (c) menu ⊆ proxy ───────────────────────────────
const BASE = "https://qlts.tnpc.edu.vn"
function token(role: string): string {
  const b64 = (o: unknown) =>
    Buffer.from(JSON.stringify(o)).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64({
    sub: `${role}1`,
    user_id: 25,
    role,
    type: "access",
    jti: "jti-menu-p2",
    exp: Math.floor(Date.now() / 1000) + 600,
  })}.sig`
}

const VAI_VA_VAI_LA = ["admin", "manager", "accountant", "officer", "collaborator", "user", "vai_tu_tao"] as const

describe("(c) menu ⊆ proxy — mục còn sau lớp đường được proxy cho đi tiếp, KHÔNG bị rẽ đi đâu", () => {
  /** Đường mà proxy THẬT rẽ `href` tới với token của `role`; `null` = proxy cho đi tiếp (không có `location`). */
  const dichRe = async (role: string, href: string): Promise<string | null> => {
    const req = new NextRequest(new URL(href, BASE))
    req.cookies.set("access_token", token(role))
    const dich = (await proxy(req)).headers.get("location")
    return dich === null ? null : new URL(dich, BASE).pathname
  }

  // Máy chủ trả CẢ bản kê (trường hợp rộng nhất) ⇒ chỉ còn lớp đường lọc: mục nào còn thì proxy phải để vai đó MỞ ĐÚNG mục ấy.
  it.each(VAI_VA_VAI_LA)("vai %s", async (role) => {
    const thay = flattenNavigation(filterNavigationByPath(navigationConfig.groups, role))
    expect(thay.length).toBeGreaterThan(0)
    for (const muc of thay) {
      expect(await dichRe(role, muc.href), `vai ${role} — mục "${muc.label}" (${muc.href}) bị proxy rẽ đi`).toBeNull()
    }
  })

  // Đối chứng dương của chính phép đo: nó THẤY được một cú rẽ thật (không thì `toBeNull` ở trên xanh rỗng).
  it("đối chứng: phép đo thấy đích rẽ — Quản lý mở /dashboard ⇒ /dashboard/officer; Admin ở lại (không rẽ)", async () => {
    expect(await dichRe("manager", "/dashboard")).toBe("/dashboard/officer")
    expect(await dichRe("admin", "/dashboard")).toBeNull()
  })
})

// ─────────────────────────────── (d) F-L3b-7 — /dashboard so ĐÚNG đường ───────────────────────────────
describe("(d) F-L3b-7 — /dashboard: máy chủ trả cho vai khác Admin vẫn KHÔNG hiện; Admin hiện", () => {
  // Trang `/dashboard` đẩy mọi vai khác Admin về trang chủ của vai (`proxy` + `homePathForRole`) ⇒ mục ấy không được hiện dù máy
  // chủ (giả) trả. So ĐÚNG đường: `/dashboard/officer` (Hiệu suất tuyển sinh) phải còn.
  it.each(["manager", "manager_no_unit", "officer", "accountant", "collaborator", "user"])(
    "dòng %s + máy chủ trả thêm /dashboard ⇒ /dashboard KHÔNG hiện, các mục khác như F-L3b-2",
    async (dong) => {
      const thay = await thanhBen(vaiCuaDong(dong), [...hrefChup(dong), "/dashboard"])
      expect(thay).not.toContain("/dashboard")
      expect(thay).toEqual(HREF_THAY[dong])
    },
  )

  it("Admin: máy chủ trả /dashboard ⇒ hiện ở đầu; /dashboard/officer vẫn còn (không so tiền tố)", async () => {
    const thay = await thanhBen("admin", hrefChup("admin"))
    expect(thay.slice(0, 2)).toEqual(["/dashboard", "/dashboard/officer"])
  })
})

describe("(e) – (g) luật toàn cây", () => {
  it("(e) không nhãn mục / tên nhóm / href nào trùng nhau", () => {
    const nhan = TAT_CA.map((i) => i.label)
    expect(new Set(nhan).size).toBe(nhan.length)
    const nhom = navigationConfig.groups.map((g) => g.title)
    expect(new Set(nhom).size).toBe(nhom.length)
    const href = TAT_CA.map((i) => i.href)
    expect(new Set(href).size).toBe(href.length)
  })

  it("(f) không chữ tiếng Anh bị cấm trong nhãn / tên nhóm (giữ Lead, KPI, SMS, CTV, THCS)", () => {
    const CAM =
      /\b(Dashboard|Settings|Users?|Pipeline|Overview|Inbox|Templates?|Monitoring|Config|Rules?|Organization|Management|Automation|System|Finance|Marketing|Queue|Audit|Logs?|Deleted|Items?|Policies|Permissions|Plans?|Tuition|Discounts?|Consent|Delivery|Ops|Stages?|Distribution|Backfill|Import|Programs?|Units?|Tree|List|Board)\b/
    for (const t of [...navigationConfig.groups.map((g) => g.title), ...TAT_CA.map((i) => i.label)]) {
      expect(t, `"${t}"`).not.toMatch(CAM)
    }
  })

  it("(g) H11: /settings không ở thanh bên; menu góc người dùng vẫn có lối /settings", () => {
    expect(TAT_CA.some((i) => i.href === "/settings")).toBe(false)
    const navUser = fs.readFileSync(path.resolve(__dirname, "../../components/layouts/dashboard/NavUser.tsx"), "utf8")
    expect(navUser).toMatch(/<Link href="\/settings">/)
  })

  it("54 mục cấu hình; R117: 'Kế hoạch trả góp', 'Quyền duyệt chéo' chỉ ở dòng Admin của bảng (a)", () => {
    expect(TAT_CA).toHaveLength(54)
    expect(MOI_HREF_BAN_KE).toHaveLength(54)
    for (const href of ["/admin/installment-plans", "/admin/cross-review-grants"]) {
      expect(DONG_CHUP.filter((d) => HREF_THAY[d].includes(href)), href).toEqual(["admin"])
    }
  })
})

// ─────────────────────────────── F-L3b-3 — Thư ký Hội đồng ───────────────────────────────
describe("F-L3b-3 — Thư ký: máy chủ trả bản chụp + /quota-tables cho Quản lý / Cán bộ ⇒ hiện 'Bảng chỉ tiêu năm'", () => {
  it("Quản lý là Thư ký ⇒ 22 mục, 'Bảng chỉ tiêu năm' đứng sau 'Yêu cầu mở lại'", async () => {
    const thay = await thanhBen("manager", [...hrefChup("manager"), "/quota-tables"])
    const mong = [...HREF_THAY.manager]
    mong.splice(mong.indexOf("/reopen-requests") + 1, 0, "/quota-tables")
    expect(thay).toEqual(mong)
    expect(thay).toHaveLength(23)
    expect(TAT_CA.find((i) => i.href === "/quota-tables")?.label).toBe("Bảng chỉ tiêu năm")
  })

  it("Cán bộ là Thư ký ⇒ 7 mục (thêm /quota-tables; hai mục /admin/* vẫn bị lớp đường bỏ)", async () => {
    const thay = await thanhBen("officer", [...hrefChup("officer"), "/quota-tables"])
    expect(thay).toEqual([
      "/dashboard/officer",
      "/notifications",
      "/leads",
      "/leads/pipeline",
      "/admissions",
      "/quota-tables",
      "/dashboard/officer/collaborators",
    ])
  })

  it("đối chứng: Cán bộ KHÔNG là Thư ký (máy chủ không trả /quota-tables) ⇒ không có 'Bảng chỉ tiêu năm'", async () => {
    expect(await thanhBen("officer", hrefChup("officer"))).not.toContain("/quota-tables")
  })
})

// ─────────────────────────────── F-L3b-8 — vai lạ ───────────────────────────────
describe("F-L3b-8 — vai lạ (vai tự tạo ngoài sáu vai chuẩn)", () => {
  it("máy chủ trả CẢ bản kê ⇒ thấy ĐÚNG các mục ngoài /admin…, /finance…, /dashboard và ngoài 'CTV của tôi' (chỉ Cán bộ)", async () => {
    // Hành vi MỚI có chủ ý (kế hoạch §2.2 V4): giao diện không còn luật vai theo mục ⇒ vai lạ thấy đúng phần máy chủ trả trừ khu
    // cổng vào trang đẩy đi. Production hôm nay chỉ có sáu vai chuẩn (phiếu đọc 03-12). Muốn vai lạ thấy 0 mục ⇒ việc của máy chủ.
    // NỢ-1 sau L3b: "CTV của tôi" (`/dashboard/officer/collaborators`) thành mảnh thứ tư của lớp đường (chỉ Cán bộ) — cổng vào trang
    // đẩy vai lạ về `/profile` nên mục ấy KHÔNG còn hiện dù máy chủ (giả) trả (trước đây hiện rồi bấm vào bị trang đẩy đi). Máy chủ
    // THẬT chưa bao giờ trả mục này cho vai khác Cán bộ (`require_own_collaborators_menu_access`) ⇒ sáu vai chuẩn không đổi.
    expect(await thanhBen("vai_tu_tao", MOI_HREF_BAN_KE)).toEqual([
      "/dashboard/officer",
      "/ctv",
      "/notifications",
      "/leads",
      "/leads/pipeline",
      "/admissions",
      "/document-batches",
      "/cross-review",
      "/reopen-requests",
      "/quota-tables",
      "/review-sessions",
      "/reports/admission-overview",
    ])
  })
})
