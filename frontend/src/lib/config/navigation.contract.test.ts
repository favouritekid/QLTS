/**
 * Hợp đồng cây menu (kế hoạch menu + P2 §5.3; owner R120 + R121 + R126 — 03-12-2026). Đọc cấu hình THẬT + hàm lọc một nguồn
 * (`lib/navigation/visibility.ts`) + proxy THẬT.
 *
 * (a) Mỗi vai A / M / K / O / C / U: cây nhóm → mục ĐÚNG bảng duyệt, ở HAI trạng thái cờ máy chủ (tắt hết = số tối thiểu; bật
 *     hết = số TỐI ĐA — mục "khi được giao"). Mảng kỳ vọng viết THẲNG ở đây (không snapshot, không dẫn xuất từ cấu hình) để
 *     người duyệt đọc được. R126 (thu hẹp theo phiếu đọc production 03-12): bỏ 7 mục khỏi Quản lý, 4 khỏi CTV, 3 khỏi vai
 *     "user", 2 khỏi Kế toán; hai mục theo cờ máy chủ ("Lô duyệt giấy", "Duyệt chéo") KHÔNG theo vai nên vẫn còn khi cờ bật.
 * (b) Mọi `href` có `app/(dashboard)${href}/page.tsx`.
 * (c) "Menu ⊆ proxy": mỗi mục một vai thấy (cờ bật hết) ⇒ chạy `proxy()` THẬT với token vai ấy ⇒ proxy CHO ĐI TIẾP đúng đường của mục
 *     (không có `location` nào, dù đích rẽ là gì). Bản cũ chỉ so đích với `/dashboard` nên mục `/dashboard` của Quản lý bị rẽ sang
 *     `/dashboard/officer` vẫn xanh (Codex 07-12, K4) — nay đỏ.
 * (d) Mục `/dashboard` chỉ cho Admin: vai DUY NHẤT mà trang `/dashboard` không đẩy đi (owner 05-12-2026 (a): Quản lý đã rời đi).
 * (e) Không nhãn / tên nhóm nào trùng.
 * (f) Không chữ tiếng Anh bị cấm trong nhãn / tên nhóm (giữ "Lead", "KPI", "SMS", "CTV", "THCS" — R120 H0).
 * (g) H11: "Cài đặt tài khoản" (`/settings`) KHÔNG ở thanh bên; lối vào vẫn còn ở menu góc người dùng (`NavUser`).
 * (h) R126: bảng "mục BỊ CẤM theo vai" VIẾT TAY (`src/test/muc-bi-cam-theo-vai.ts`, nguồn = phiếu đọc production 03-12) ⇒ cờ bật
 *     hết mà không mục nào trong bảng hiện ở thanh bên; bảng không xanh vì gõ sai (đối chứng dương: Admin thấy từng mục).
 *
 * (c) một mình KHÔNG đủ: proxy không chặn `/ctv`, `/leads`… cho vai nào ⇒ thêm `manager` vào "Bảng điều khiển CTV" vẫn xanh ở (c),
 * chỉ (a) bắt được.
 */
import fs from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"
import { NextRequest } from "next/server"

import {
  ALL_FLAGS_OFF,
  filterNavigation,
  flattenNavigation,
  type ServerFlagState,
  type ServerNavPermission,
} from "@/lib/navigation/visibility"
import { proxy } from "@/proxy"
import { MUC_BI_CAM_THEO_VAI, VAI_CO_MUC_BI_CAM, soMucBiCam } from "@/test/muc-bi-cam-theo-vai"

import { navigationConfig } from "./navigation"

const BAT_HET: ServerFlagState = { "council-documents": true, "cross-review": true, "document-batches": true }
/**
 * Lượt L2: `filterNavigation` có bước 3 (quyền máy chủ, tham số BẮT BUỘC). Tệp này khoá cây theo VAI + CỜ ⇒ máy chủ cho MỌI
 * `href` của bản kê (bước 3 không thu hẹp gì) — bước 3 có ca kiểm riêng (`visibility.test.ts`, `useNavigationPermissions.test.tsx`).
 */
const MAY_CHU_CHO_HET: ServerNavPermission = {
  status: "ready",
  hrefs: new Set(flattenNavigation(navigationConfig.groups).map((i) => i.href)),
}
type Cay = Array<[string, string[]]>

const cay = (role: string, flags: ServerFlagState): Cay =>
  filterNavigation(navigationConfig.groups, role, flags, MAY_CHU_CHO_HET).map((g) => [g.title, g.items.map((i) => i.label)])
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
    // Owner 05-12-2026 (a): KHÔNG có "Bảng điều khiển quản trị" (R122 từng thêm cho Quản lý; trang đó gọi thống kê người dùng mà máy
    // chủ trả 403 cho Quản lý, nên Quản lý đã được rẽ sang "Hiệu suất tuyển sinh" — gỡ nốt lối vào ở menu tĩnh, Codex 07-12 K4).
    // R126: bỏ 7 mục (Giai đoạn lead, Luật phân bổ lead, Học phí và ưu đãi, Quy tắc thông báo, Mẫu thông báo, Đơn vị và ngành
    // đào tạo, Vai trò và quyền) ⇒ nhóm "Thông báo tự động" biến mất khỏi cây Quản lý; "Cây đơn vị" KHÔNG nằm trong bảng ⇒ còn.
    ["Tổng quan", ["Hiệu suất tuyển sinh", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Lô duyệt giấy", "Duyệt chéo", "Yêu cầu mở lại"]],
    ["Xét tuyển và Hội đồng", ["Văn bản Hội đồng"]],
    ["Tài chính", ["Tổng quan tài chính", "Thu học phí", "Nhập tệp thu học phí", "Báo cáo công nợ", "Hoàn phí", "Tiền nộp thừa"]],
    ["Cộng tác viên", ["Quản lý cộng tác viên", "Hoa hồng"]],
    ["Báo cáo và chỉ số", ["Tổng quan tuyển sinh", "Chỉ số KPI"]],
    ["Danh mục và cấu hình", ["Cây đơn vị", "Cấu hình tuyển sinh"]],
    ["Người dùng và phân quyền", ["Người dùng"]],
    ["Hệ thống", ["Mục đã xoá", "Nhật ký thao tác"]],
  ],
  accountant: [
    // R126: bỏ "Danh sách lead" + "Hồ sơ tuyển sinh" (máy chủ deny); GIỮ "Bảng tiến trình lead" + "Thông báo của tôi" (máy chủ CHO).
    ["Tổng quan", ["Thông báo của tôi"]],
    ["Lead và tư vấn", ["Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Lô duyệt giấy", "Duyệt chéo"]],
    ["Tài chính", ["Tổng quan tài chính", "Thu học phí", "Nhập tệp thu học phí", "Báo cáo công nợ", "Hoàn phí", "Tiền nộp thừa"]],
  ],
  officer: [
    ["Tổng quan", ["Hiệu suất tuyển sinh", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Lô duyệt giấy", "Duyệt chéo"]],
    ["Cộng tác viên", ["CTV của tôi"]],
  ],
  collaborator: [
    // R126: bỏ cả 4 mục chưa xác minh (Danh sách lead, Bảng tiến trình lead, Hồ sơ tuyển sinh, Thông báo của tôi) — CTV chỉ có
    // `/api/ctv/*` + `/api/profile`. "Lô duyệt giấy" / "Duyệt chéo" hiện THEO CỜ máy chủ, không theo vai (roles rỗng — không thuộc bảng R126).
    ["Tổng quan", ["Bảng điều khiển CTV"]],
    ["Hồ sơ và duyệt giấy", ["Lô duyệt giấy", "Duyệt chéo"]],
  ],
  user: [
    // R126: bỏ "Danh sách lead", "Bảng tiến trình lead", "Hồ sơ tuyển sinh"; GIỮ "Thông báo của tôi" (máy chủ CHO).
    ["Tổng quan", ["Thông báo của tôi"]],
    ["Hồ sơ và duyệt giấy", ["Lô duyệt giấy", "Duyệt chéo"]],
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
    ["Tổng quan", ["Hiệu suất tuyển sinh", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh", "Yêu cầu mở lại"]],
    // "Xét tuyển và Hội đồng" biến mất (mục duy nhất của Quản lý là "Văn bản Hội đồng" — theo cờ)
    // "Thông báo tự động" đã biến mất từ R126 (cả hai mục của Quản lý bị bỏ) ⇒ các nhóm còn lại lấy từ TOI_DA.manager[4..9]
    TOI_DA.manager[4],
    TOI_DA.manager[5],
    TOI_DA.manager[6],
    TOI_DA.manager[7],
    TOI_DA.manager[8],
    TOI_DA.manager[9],
  ],
  accountant: [
    ["Tổng quan", ["Thông báo của tôi"]],
    ["Lead và tư vấn", ["Bảng tiến trình lead"]],
    // "Hồ sơ và duyệt giấy" biến mất (R126: mất "Hồ sơ tuyển sinh"; hai mục còn lại đều theo cờ)
    TOI_DA.accountant[3],
  ],
  officer: [
    ["Tổng quan", ["Hiệu suất tuyển sinh", "Thông báo của tôi"]],
    ["Lead và tư vấn", ["Danh sách lead", "Bảng tiến trình lead"]],
    ["Hồ sơ và duyệt giấy", ["Hồ sơ tuyển sinh"]],
    ["Cộng tác viên", ["CTV của tôi"]],
  ],
  collaborator: [
    // Cờ tắt hết: CTV chỉ còn "Bảng điều khiển CTV" ("Hồ sơ và duyệt giấy" biến mất — hai mục còn lại đều theo cờ).
    ["Tổng quan", ["Bảng điều khiển CTV"]],
  ],
  user: [
    // Cờ tắt hết: vai "user" chỉ còn "Thông báo của tôi".
    ["Tổng quan", ["Thông báo của tôi"]],
  ],
}

/** Bảng số mục thanh bên mỗi vai (tối thiểu = cờ tắt hết; tối đa = cờ bật hết) — chép vào bàn giao. */
const SO_MUC: Record<string, [number, number]> = {
  admin: [49, 52],
  manager: [21, 24], // R126: −7 (trước R126: 29 / 32; R122 từng +1 "Bảng điều khiển quản trị" ⇒ 22 / 25); owner 05-12 (a): gỡ lại −1 ⇒ 21 / 24
  accountant: [8, 10], // R126: −2 (trước: 10 / 12)
  officer: [6, 8],
  collaborator: [1, 3], // R126: −4 (trước: 5 / 7)
  user: [1, 3], // R126: −3 (trước: 4 / 6)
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

describe("(c) menu ⊆ proxy — mục một vai thấy được proxy cho đi tiếp, KHÔNG bị rẽ đi đâu", () => {
  /** Đường mà proxy THẬT rẽ `href` tới với token của `role`; `null` = proxy cho đi tiếp (không có `location`). */
  const dichRe = async (role: string, href: string): Promise<string | null> => {
    const req = new NextRequest(new URL(href, BASE))
    req.cookies.set("access_token", token(role))
    const dich = (await proxy(req)).headers.get("location")
    return dich === null ? null : new URL(dich, BASE).pathname
  }

  // Bản cũ chỉ đòi đích rẽ ≠ `/dashboard` (Codex 07-12, K4): mục `/dashboard` của Quản lý bị rẽ sang `/dashboard/officer` — đích thật
  // sau rẽ của vai ấy — vẫn xanh. Nay: mục đã hiện cho vai nào thì proxy phải để vai đó MỞ ĐÚNG mục ấy, không rẽ đi đâu.
  it.each(VAI)("vai %s", async (role) => {
    const thay = flattenNavigation(filterNavigation(navigationConfig.groups, role, BAT_HET, MAY_CHU_CHO_HET))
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

describe("(d) – (g) luật toàn cây", () => {
  // Tên cũ "chỉ cho vai trang /dashboard không đẩy đi (admin, manager)" đã SAI NGHĨA từ owner 05-12-2026 (a): Quản lý bị rẽ sang
  // `/dashboard/officer` nên không còn là vai "không bị đẩy đi"; vai duy nhất ở lại `/dashboard` là Admin. Khoá MỘT bất biến: roles = [admin].
  it("(d) mục /dashboard CHỈ cho Admin — vai duy nhất mà trang /dashboard không đẩy đi", () => {
    const muc = TAT_CA.find((i) => i.href === "/dashboard")
    expect(muc).toBeDefined()
    expect(muc?.roles).toEqual(["admin"])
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

// ─────────────────────────────── (h) R126 — mục BỊ CẤM theo vai ───────────────────────────────
// Bảng cấm viết TAY ở `src/test/muc-bi-cam-theo-vai.ts` — nguồn = phiếu đọc bảng phân quyền production 03-12-2026 (không dẫn xuất
// từ `navigation.ts`). Ca (a) khoá cây ĐÚNG; ca (h) khoá riêng điều CẤM — hai nguồn viết tay độc lập nhau.
describe("(h) R126 — mục BỊ CẤM theo vai không xuất hiện ở thanh bên (mọi cờ máy chủ BẬT HẾT)", () => {
  it("bảng cấm đúng biên bản phiếu đọc: Quản lý 7 · Cộng tác viên 4 · vai user 3 · Kế toán 2 (admin, cán bộ: không có dòng)", () => {
    expect([...VAI_CO_MUC_BI_CAM]).toEqual(["manager", "collaborator", "user", "accountant"])
    expect([soMucBiCam("manager"), soMucBiCam("collaborator"), soMucBiCam("user"), soMucBiCam("accountant")]).toEqual([7, 4, 3, 2])
    expect(soMucBiCam("admin")).toBe(0)
    expect(soMucBiCam("officer")).toBe(0)
  })

  it("đối chứng dương: mỗi mục trong bảng cấm CÓ thật trong cấu hình (đúng nhãn + href) và Admin thấy nó — bảng không xanh vì gõ sai", () => {
    const adminThay = flattenNavigation(filterNavigation(navigationConfig.groups, "admin", BAT_HET, MAY_CHU_CHO_HET))
    for (const vai of VAI_CO_MUC_BI_CAM) {
      for (const m of MUC_BI_CAM_THEO_VAI[vai]) {
        expect(TAT_CA.find((i) => i.href === m.href)?.label, `vai ${vai} — ${m.href}`).toBe(m.label)
        expect(
          adminThay.some((i) => i.href === m.href && i.label === m.label),
          `Admin phải thấy "${m.label}" (${m.href})`,
        ).toBe(true)
      }
    }
  })

  it.each(VAI_CO_MUC_BI_CAM)("vai %s — cờ BẬT HẾT: không mục nào trong bảng cấm hiện ở thanh bên (theo href LẪN nhãn)", (vai) => {
    const thay = flattenNavigation(filterNavigation(navigationConfig.groups, vai, BAT_HET, MAY_CHU_CHO_HET))
    const hrefThay = thay.map((i) => i.href)
    const nhanThay = thay.map((i) => i.label)
    for (const m of MUC_BI_CAM_THEO_VAI[vai]) {
      expect(hrefThay, `vai ${vai} — "${m.label}" (${m.href})`).not.toContain(m.href)
      expect(nhanThay, `vai ${vai} — "${m.label}"`).not.toContain(m.label)
    }
  })

  it("mục có trong bảng cấm của BẤT KỲ vai nào đều liệt kê vai tường minh (không để `roles` rỗng = mọi vai)", () => {
    const hrefCam = new Set(VAI_CO_MUC_BI_CAM.flatMap((v) => MUC_BI_CAM_THEO_VAI[v].map((m) => m.href)))
    const muc = TAT_CA.filter((i) => hrefCam.has(i.href))
    expect(muc).toHaveLength(hrefCam.size)
    for (const i of muc) expect(i.roles?.length ?? 0, `"${i.label}" (${i.href}) không được roles rỗng`).toBeGreaterThan(0)
  })

  it("vai lạ (ngoài sáu vai chuẩn, vd. vai tự tạo): fail-closed — chỉ còn hai mục theo cờ máy chủ (roles rỗng), không mục nào của bảng cấm", () => {
    // Hệ quả có chủ đích của việc liệt kê vai TƯỜNG MINH (R126): vai lạ không tự nhận mục nào theo vai. Production hiện không có
    // tài khoản vai tự tạo (phiếu đọc 03-12: chỉ sáu vai chuẩn); nếu sau này có, thêm vai ấy vào `roles` rồi sửa ca này.
    expect(cay("vai_tu_tao", ALL_FLAGS_OFF)).toEqual([])
    expect(cay("vai_tu_tao", BAT_HET)).toEqual([["Hồ sơ và duyệt giấy", ["Lô duyệt giấy", "Duyệt chéo"]]])
  })
})
