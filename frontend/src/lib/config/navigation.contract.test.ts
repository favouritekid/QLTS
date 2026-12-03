/**
 * Hợp đồng cây menu (kế hoạch menu + P2 §5.3; owner R120 + R121 — 03-12-2026). Đọc cấu hình THẬT + hàm lọc một nguồn
 * (`lib/navigation/visibility.ts`) + proxy THẬT.
 *
 * (a) Mỗi vai A / M / K / O / C / U: cây nhóm → mục ĐÚNG bảng duyệt, ở HAI trạng thái cờ máy chủ (tắt hết = số tối thiểu; bật
 *     hết = số TỐI ĐA — mục "khi được giao"). Mảng kỳ vọng viết THẲNG ở đây (không snapshot, không dẫn xuất từ cấu hình) để
 *     người duyệt đọc được. R121: mục chưa xác minh của Quản lý / CTV / vai "user" GIỮ.
 * (b) Mọi `href` có `app/(dashboard)${href}/page.tsx`.
 * (c) "Menu ⊆ proxy": mỗi mục một vai thấy (cờ bật hết) ⇒ chạy `proxy()` THẬT với token vai ấy ⇒ KHÔNG bị đẩy về `/dashboard`.
 * (d) Mục `/dashboard` chỉ cho vai mà trang `/dashboard` không đẩy đi (A, M).
 * (e) Không nhãn / tên nhóm nào trùng.
 * (f) Không chữ tiếng Anh bị cấm trong nhãn / tên nhóm (giữ "Lead", "KPI", "SMS", "CTV", "THCS" — R120 H0).
 * (g) H11: "Cài đặt tài khoản" (`/settings`) KHÔNG ở thanh bên; lối vào vẫn còn ở menu góc người dùng (`NavUser`).
 *
 * (c) một mình KHÔNG đủ: proxy không chặn `/ctv`, `/leads`… cho vai nào ⇒ thêm `manager` vào "Bảng điều khiển CTV" vẫn xanh ở (c),
 * chỉ (a) bắt được.
 */
import fs from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"
import { NextRequest } from "next/server"

import { ALL_FLAGS_OFF, filterNavigation, flattenNavigation, type ServerFlagState } from "@/lib/navigation/visibility"
import { proxy } from "@/proxy"

import { navigationConfig } from "./navigation"

const BAT_HET: ServerFlagState = { "council-documents": true, "cross-review": true, "document-batches": true }
type Cay = Array<[string, string[]]>

const cay = (role: string, flags: ServerFlagState): Cay =>
  filterNavigation(navigationConfig.groups, role, flags).map((g) => [g.title, g.items.map((i) => i.label)])
const soMuc = (c: Cay) => c.reduce((n, [, items]) => n + items.length, 0)

// ─────────────────────────────── (a) bảng duyệt — cờ BẬT HẾT (số tối đa) ───────────────────────────────
const TOI_DA: Record<string, Cay> = {
  admin: [
    ["Tổng quan", ["Bảng điều khiển quản trị", "Hiệu suất tuyển sinh", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead", "Giai đoạn lead", "Luật phân bổ lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Lô duyệt giấy", "Duyệt chéo", "Yêu cầu mở lại", "Quyền duyệt chéo"]],
    ["Xét tuyển và Hội đồng", ["Bảng chỉ tiêu năm", "Lần xét tuyển", "Văn bản Hội đồng", "Thư ký Hội đồng"]],
    [
      "Tài chính",
      [
        "Tổng quan tài chính",
        "Thu học phí",
        "Nhập tệp thu học phí",
        "Báo cáo công nợ",
        "Hoàn phí",
        "Tiền nộp thừa",
        "Học phí và ưu đãi",
        "Kế hoạch trả góp",
      ],
    ],
    ["Cộng tác viên", ["Quản lý cộng tác viên", "Hoa hồng", "Chính sách hoa hồng"]],
    ["Báo cáo và chỉ số", ["Tổng quan tuyển sinh", "Chỉ số KPI"]],
    ["Thông báo tự động", ["Quy tắc thông báo", "Mẫu thông báo", "Theo dõi gửi tin", "Đồng ý nhận tin"]],
    ["SMS tiếp thị", ["Liên hệ SMS", "Chiến dịch SMS", "Báo cáo SMS", "Từ chối nhận tin"]],
    [
      "Danh mục và cấu hình",
      [
        "Đơn vị và ngành đào tạo",
        "Cây đơn vị",
        "Cấu hình tuyển sinh",
        "Cấu hình ưu tiên",
        "Khu vực theo xã",
        "Danh mục trường",
        "Ghép trường THCS",
        "Danh mục dùng chung",
      ],
    ],
    ["Người dùng và phân quyền", ["Người dùng", "Vai trò và quyền"]],
    ["Hệ thống", ["Tham số hệ thống", "Giám sát hệ thống", "Hàng chờ chuyển hồ sơ cũ", "Mục đã xoá", "Nhật ký thao tác"]],
  ],
  manager: [
    // R122: "Bảng điều khiển quản trị" có cho Quản lý (trang mặc định sau đăng nhập).
    ["Tổng quan", ["Bảng điều khiển quản trị", "Hiệu suất tuyển sinh", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead", "Giai đoạn lead", "Luật phân bổ lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Lô duyệt giấy", "Duyệt chéo", "Yêu cầu mở lại"]],
    ["Xét tuyển và Hội đồng", ["Văn bản Hội đồng"]],
    [
      "Tài chính",
      ["Tổng quan tài chính", "Thu học phí", "Nhập tệp thu học phí", "Báo cáo công nợ", "Hoàn phí", "Tiền nộp thừa", "Học phí và ưu đãi"],
    ],
    ["Cộng tác viên", ["Quản lý cộng tác viên", "Hoa hồng"]],
    ["Báo cáo và chỉ số", ["Tổng quan tuyển sinh", "Chỉ số KPI"]],
    ["Thông báo tự động", ["Quy tắc thông báo", "Mẫu thông báo"]],
    ["Danh mục và cấu hình", ["Đơn vị và ngành đào tạo", "Cây đơn vị", "Cấu hình tuyển sinh"]],
    ["Người dùng và phân quyền", ["Người dùng", "Vai trò và quyền"]],
    ["Hệ thống", ["Mục đã xoá", "Nhật ký thao tác"]],
  ],
  accountant: [
    ["Tổng quan", ["Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Lô duyệt giấy", "Duyệt chéo"]],
    ["Tài chính", ["Tổng quan tài chính", "Thu học phí", "Nhập tệp thu học phí", "Báo cáo công nợ", "Hoàn phí", "Tiền nộp thừa"]],
  ],
  officer: [
    ["Tổng quan", ["Hiệu suất tuyển sinh", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Lô duyệt giấy", "Duyệt chéo"]],
    ["Cộng tác viên", ["CTV của tôi"]],
  ],
  collaborator: [
    ["Tổng quan", ["Bảng điều khiển CTV", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Lô duyệt giấy", "Duyệt chéo"]],
  ],
  user: [
    ["Tổng quan", ["Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Lô duyệt giấy", "Duyệt chéo"]],
  ],
}

// ─────────────────────────────── (a) bảng duyệt — cờ TẮT HẾT (số tối thiểu) ───────────────────────────────
const TOI_THIEU: Record<string, Cay> = {
  admin: [
    ["Tổng quan", ["Bảng điều khiển quản trị", "Hiệu suất tuyển sinh", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead", "Giai đoạn lead", "Luật phân bổ lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Yêu cầu mở lại", "Quyền duyệt chéo"]],
    ["Xét tuyển và Hội đồng", ["Bảng chỉ tiêu năm", "Lần xét tuyển", "Thư ký Hội đồng"]],
    TOI_DA.admin[4],
    TOI_DA.admin[5],
    TOI_DA.admin[6],
    TOI_DA.admin[7],
    TOI_DA.admin[8],
    TOI_DA.admin[9],
    TOI_DA.admin[10],
    TOI_DA.admin[11],
  ],
  manager: [
    ["Tổng quan", ["Bảng điều khiển quản trị", "Hiệu suất tuyển sinh", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead", "Giai đoạn lead", "Luật phân bổ lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Yêu cầu mở lại"]],
    // "Xét tuyển và Hội đồng" biến mất (mục duy nhất của Quản lý là "Văn bản Hội đồng" — theo cờ)
    TOI_DA.manager[4],
    TOI_DA.manager[5],
    TOI_DA.manager[6],
    TOI_DA.manager[7],
    TOI_DA.manager[8],
    TOI_DA.manager[9],
    TOI_DA.manager[10],
  ],
  accountant: [
    ["Tổng quan", ["Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh"]],
    TOI_DA.accountant[3],
  ],
  officer: [
    ["Tổng quan", ["Hiệu suất tuyển sinh", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh"]],
    ["Cộng tác viên", ["CTV của tôi"]],
  ],
  collaborator: [
    ["Tổng quan", ["Bảng điều khiển CTV", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh"]],
  ],
  user: [
    ["Tổng quan", ["Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh"]],
  ],
}

/** Bảng số mục thanh bên mỗi vai (tối thiểu = cờ tắt hết; tối đa = cờ bật hết) — chép vào bàn giao. */
const SO_MUC: Record<string, [number, number]> = {
  admin: [49, 52],
  manager: [29, 32], // R122: +1 "Bảng điều khiển quản trị"
  accountant: [10, 12],
  officer: [6, 8],
  collaborator: [5, 7],
  user: [4, 6],
}

const VAI = ["admin", "manager", "accountant", "officer", "collaborator", "user"] as const
const TAT_CA = flattenNavigation(navigationConfig.groups)

describe("(a) cây nhóm → mục theo vai, hai trạng thái cờ máy chủ", () => {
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

  it.each(VAI)("vai %s — cờ BẬT HẾT (số tối đa)", (role) => {
    expect(cay(role, BAT_HET)).toEqual(TOI_DA[role])
  })

  it.each(VAI)("vai %s — cờ TẮT HẾT (số tối thiểu)", (role) => {
    expect(cay(role, ALL_FLAGS_OFF)).toEqual(TOI_THIEU[role])
  })

  it.each(VAI)("vai %s — số mục [tối thiểu, tối đa] khớp bảng bàn giao", (role) => {
    expect([soMuc(cay(role, ALL_FLAGS_OFF)), soMuc(cay(role, BAT_HET))]).toEqual(SO_MUC[role])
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

describe("(c) menu ⊆ proxy — mục một vai thấy không bị proxy đẩy về /dashboard", () => {
  it.each(VAI)("vai %s", async (role) => {
    const thay = flattenNavigation(filterNavigation(navigationConfig.groups, role, BAT_HET))
    expect(thay.length).toBeGreaterThan(0)
    for (const muc of thay) {
      const req = new NextRequest(new URL(muc.href, BASE))
      req.cookies.set("access_token", token(role))
      const res = await proxy(req)
      const dich = res.headers.get("location")
      expect(dich === null ? null : new URL(dich, BASE).pathname, `vai ${role} — mục "${muc.label}" (${muc.href})`).not.toBe(
        "/dashboard",
      )
    }
  })
})

describe("(d) – (g) luật toàn cây", () => {
  it("(d) mục /dashboard chỉ cho vai trang /dashboard không đẩy đi (admin, manager)", () => {
    const muc = TAT_CA.find((i) => i.href === "/dashboard")
    expect(muc).toBeDefined()
    for (const r of muc?.roles ?? []) expect(["admin", "manager"]).toContain(r)
    expect(muc?.roles?.length ?? 0).toBeGreaterThan(0)
  })

  it("(e) không nhãn mục / tên nhóm nào trùng nhau", () => {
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

  it("54 mục cấu hình; R117: 'Kế hoạch trả góp' chỉ Admin; 'Quyền duyệt chéo' chỉ Admin", () => {
    expect(TAT_CA).toHaveLength(54)
    expect(TAT_CA.find((i) => i.href === "/admin/installment-plans")?.roles).toEqual(["admin"])
    expect(TAT_CA.find((i) => i.href === "/admin/cross-review-grants")?.roles).toEqual(["admin"])
  })
})
