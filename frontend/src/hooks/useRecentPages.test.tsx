/**
 * R121.1 / L3b — "Trang gần đây" lọc ở thời điểm HIỂN THỊ qua CÙNG hàm với menu (lớp đường + danh sách máy chủ + trang con + đổi
 * tài khoản). localStorage sống qua các lần đăng nhập trên cùng trình duyệt ⇒ dữ liệu giả ở đây là trang người trước để lại.
 * Danh sách máy chủ đi qua hook THẬT với máy chủ giả MSW trả ĐÚNG dòng bản chụp của vai (`src/test/menu-chup-may-chu.ts`).
 *
 * Biến thể phá dự kiến: bỏ lọc (trả nguyên danh sách) ⇒ mọi ca "không hiện" ĐỎ; bỏ lớp đường ⇒ ca "/admin/users/12" ĐỎ; lọc lúc
 * GHI thay vì lúc hiện ⇒ ca "đổi tài khoản" ĐỎ.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { renderHook, waitFor } from "@testing-library/react"

import { navigationConfig } from "@/lib/config/navigation"
import { flattenNavigation } from "@/lib/navigation/visibility"
import { DONG_CHUP, hrefChup, vaiCuaDong } from "@/test/menu-chup-may-chu"
import { choNhip, choTruyVanXong, ganTrangGanDay, mocMenuTheoVai, taoWrapper, taoWrapperVaQc } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"

import { useNavPathGate } from "./useNavPathGate"
import { useRecentPages } from "./useRecentPages"
import { useVisibleNavigation } from "./useVisibleNavigation"

const authState: { user: { id: number; username: string; role: string } | null } = { user: null }
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: authState.user }) }))
// Codex L2 lượt 1 Q1: chuỗi lọc đọc người qua hook NHẸ `useSessionUser` (cùng luật `useAuth().user`) ⇒ giả theo CHÍNH
// `useAuth` giả ở trên — một nguồn người cho tệp này.
vi.mock("@/hooks/useSessionUser", async () => {
  const { useAuth } = await import("@/hooks/useAuth")
  return { useSessionUser: () => useAuth().user ?? null }
})
// "/dashboard" không được ghi vào trang gần đây ⇒ danh sách chỉ gồm dữ liệu giả.
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard", useRouter: () => ({ push: () => {} }) }))

const vai = (role: string) => ({ id: 1, username: `${role}test`, role })
const duong = (r: { current: ReturnType<typeof useRecentPages> }) => r.current.recentPages.map((p) => p.path)

beforeEach(() => {
  localStorage.clear()
})
afterEach(() => {
  server.resetHandlers()
  authState.user = null
  localStorage.clear()
})

describe("R121.1 — trang gần đây lọc qua cùng hàm với menu", () => {
  it("máy chủ thôi trả /cross-review ⇒ /cross-review và trang con /cross-review/5 KHÔNG hiện lại", async () => {
    mocMenuTheoVai("officer")
    ganTrangGanDay(["/cross-review", "/cross-review/5", "/leads/7"])
    authState.user = vai("officer")
    const { wrapper, qc } = taoWrapperVaQc()
    const { result } = renderHook(() => useRecentPages(), { wrapper })
    // mốc dương: trang công khai của cán bộ đã hiện ⇒ đã nạp + đã có vai
    await waitFor(() => expect(duong(result)).toContain("/leads/7"))
    // mốc hoàn tất (Codex K7): mọi truy vấn đã xử lý xong
    await choTruyVanXong(qc, waitFor)
    expect(duong(result)).toEqual(["/leads/7"])
  })

  it("đối chứng: máy chủ trả /cross-review ⇒ /cross-review và trang con hiện", async () => {
    mocMenuTheoVai("officer", ["/cross-review"])
    ganTrangGanDay(["/cross-review", "/cross-review/5", "/leads/7"])
    authState.user = vai("officer")
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(duong(result)).toEqual(["/cross-review", "/cross-review/5", "/leads/7"]))
  })

  it("trang con của mục bị lớp đường chặn (/admin/users/12 — máy chủ CÓ trả /admin/users cho cán bộ) ⇒ cán bộ không thấy", async () => {
    mocMenuTheoVai("officer")
    ganTrangGanDay(["/admin/users/12", "/admin/users", "/leads/7"])
    authState.user = vai("officer")
    const { wrapper, qc } = taoWrapperVaQc()
    const { result } = renderHook(() => useRecentPages(), { wrapper })
    await waitFor(() => expect(duong(result)).toContain("/leads/7"))
    // Chỉ chờ mọi truy vấn xử lý xong rồi kiểm (Codex K7).
    await choTruyVanXong(qc, waitFor)
    expect(duong(result)).toEqual(["/leads/7"])
  })

  it("đổi tài khoản trên cùng trình duyệt (admin → cán bộ) ⇒ trang của admin biến mất NGAY lúc hiện", async () => {
    mocMenuTheoVai("admin")
    ganTrangGanDay(["/admin/users/12", "/admin/installment-plans", "/leads/7"])
    authState.user = vai("admin")
    const { result, rerender } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(duong(result)).toEqual(["/admin/users/12", "/admin/installment-plans", "/leads/7"]))

    mocMenuTheoVai("officer")
    authState.user = vai("officer")
    rerender()
    await waitFor(() => expect(duong(result)).toEqual(["/leads/7"]))
  })

  it("R117 qua trang gần đây: kế toán không thấy lại 'Kế hoạch trả góp' admin để lại", async () => {
    mocMenuTheoVai("accountant")
    ganTrangGanDay(["/admin/installment-plans", "/finance/refunds"])
    authState.user = vai("accountant")
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(duong(result)).toContain("/finance/refunds"))
    expect(duong(result)).not.toContain("/admin/installment-plans")
  })

  it("chưa có người dùng ⇒ không hiện trang nào", async () => {
    ganTrangGanDay(["/leads/7", "/profile"])
    authState.user = null
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await choNhip(50)
    expect(duong(result)).toEqual([])
  })
})

// F-L3b-9 (thay khối R126 dùng bảng cấm TS) — "UI ⊆ máy chủ": với MỖI dòng bản chụp, máy chủ giả trả đúng dòng ấy ⇒ "Trang gần
// đây" không hiện lại mục (và trang con của mục) máy chủ KHÔNG trả. Bảng cấm viết tay còn MỘT bản ở máy chủ (khoá với bản chụp bằng 6c).
describe("F-L3b-9 — trang gần đây không hiện lại mục máy chủ KHÔNG trả (mỗi dòng bản chụp)", () => {
  const BAN_KE = flattenNavigation(navigationConfig.groups)

  // Một trang CON của mục máy chủ trả (và lớp đường giữ) — mốc dương: danh sách đã nạp + đã lọc cho đúng dòng.
  const TRANG_CON_DUOC_PHEP: Record<string, string> = {
    admin: "/leads/7",
    manager: "/finance/refunds/5",
    manager_no_unit: "/finance/refunds/5",
    officer: "/leads/7",
    accountant: "/finance/refunds/5",
    collaborator: "/ctv/5",
    user: "/notifications/5",
  }

  it("neo: bảng mốc dương phủ ĐỦ 7 dòng bản chụp", () => {
    expect(Object.keys(TRANG_CON_DUOC_PHEP)).toEqual([...DONG_CHUP])
  })

  it.each([...DONG_CHUP])("dòng %s: mục máy chủ không trả (cả trang con) người trước để lại KHÔNG hiện lại", async (dong) => {
    mocMenuTheoVai(dong)
    const cam = BAN_KE.filter((i) => !hrefChup(dong).includes(i.href)).flatMap((m) => [m.href, `${m.href}/12`])
    expect(cam.length, dong).toBeGreaterThan(0)
    const duocPhep = TRANG_CON_DUOC_PHEP[dong]
    ganTrangGanDay([...cam, duocPhep])
    authState.user = vai(vaiCuaDong(dong))
    const { wrapper, qc } = taoWrapperVaQc()
    const { result } = renderHook(() => useRecentPages(), { wrapper })
    await waitFor(() => expect(duong(result)).toContain(duocPhep))
    await choTruyVanXong(qc, waitFor)
    expect(duong(result)).toEqual([duocPhep])
  })
})

// NỢ-2 sau L3b (Codex rà mã L3b) — "Gần đây" gọi CÙNG hàm với cổng lối tắt (`isPathShownInMenu`: lớp đường trên ĐƯỜNG GỐC rồi mục
// sở hữu đích hiệu lực). Trước đây chỉ làm nửa sau trên đường lưu ⇒ không xét đường gốc như D9. Ca then chốt là bí danh
// `/admin/quota-tables` → `/quota-tables` (trỏ RA NGOÀI khu quản trị).
//
// Biến thể phá dự kiến: về lại `isPathVisible(page.path, …)` ⇒ ca "Admin" và "≡ cổng lối tắt" (hàng admin, manager Thư ký) ĐỎ;
// `isPathVisible(navTargetOf(page.path), …)` (có bí danh, KHÔNG lớp đường gốc) ⇒ ca "Cán bộ là Thư ký" và "≡ cổng lối tắt"
// (hàng officer Thư ký) ĐỎ.
describe("NỢ-2 — 'Gần đây' dùng đúng cổng của menu (lớp đường trên ĐƯỜNG GỐC, như D9)", () => {
  it("Cán bộ là Thư ký (máy chủ trả /quota-tables): /admin/quota-tables (đường gốc trong khu quản trị) KHÔNG hiện lại; /quota-tables hiện", async () => {
    mocMenuTheoVai("officer", ["/quota-tables"])
    ganTrangGanDay(["/admin/quota-tables", "/quota-tables", "/leads/7"])
    authState.user = vai("officer")
    const { wrapper, qc } = taoWrapperVaQc()
    const { result } = renderHook(() => useRecentPages(), { wrapper })
    await waitFor(() => expect(duong(result)).toContain("/quota-tables"))
    await choTruyVanXong(qc, waitFor)
    expect(duong(result)).toEqual(["/quota-tables", "/leads/7"])
  })

  it("đối chứng: Admin (đường gốc trong khu của họ) ⇒ /admin/quota-tables HIỆN — đích bí danh /quota-tables đang hiện, y như cổng lối tắt", async () => {
    mocMenuTheoVai("admin")
    ganTrangGanDay(["/admin/quota-tables", "/leads/7"])
    authState.user = vai("admin")
    const { wrapper, qc } = taoWrapperVaQc()
    const { result } = renderHook(() => useRecentPages(), { wrapper })
    await waitFor(() => expect(duong(result)).toContain("/leads/7"))
    await choTruyVanXong(qc, waitFor)
    expect(duong(result)).toEqual(["/admin/quota-tables", "/leads/7"])
  })

  // Khoá "≡ cổng": đường lưu trong "Gần đây" hiện ⇔ `useNavPathGate()` (cùng lần dựng hook, cùng danh sách) cho qua. Kho đường dò:
  // MỌI href bản kê, trang con của chúng, các khoá bảng bí danh, trang tài khoản, đường lạ. Neo: kho có cả đường hiện lẫn ẩn.
  const KHO_DUONG = [
    ...new Set([
      ...flattenNavigation(navigationConfig.groups).flatMap((m) => [m.href, `${m.href}/12`]),
      "/admin",
      "/admin/quota-tables",
      "/admin/quota-tables/5",
      "/finance/fees",
      "/finance/payments",
      "/reports/admissions-weekly",
      "/settings",
      "/settings/sessions",
      "/profile",
      "/administrator",
      "/dashboard/officer/collaborators/x",
      "/khong-co-muc",
    ]),
  ]
  const HANG_DO: ReadonlyArray<readonly [dong: string, them: readonly string[]]> = [
    ...DONG_CHUP.map((d) => [d, []] as const),
    ["officer", ["/quota-tables"]],
    ["manager", ["/quota-tables"]],
  ]

  it.each(HANG_DO)("dòng %s (máy chủ trả thêm %j): 'Gần đây' hiện ĐÚNG những đường mà cổng lối tắt cho qua", async (dong, them) => {
    mocMenuTheoVai(dong, them)
    ganTrangGanDay(KHO_DUONG)
    authState.user = vai(vaiCuaDong(dong))
    const { wrapper, qc } = taoWrapperVaQc()
    const { result } = renderHook(
      () => ({ gan: useRecentPages(), canGo: useNavPathGate(), menu: useVisibleNavigation() }),
      { wrapper },
    )
    await waitFor(() => expect(result.current.menu.permission.status).toBe("ready"))
    await choTruyVanXong(qc, waitFor)
    const hien = new Set(result.current.gan.recentPages.map((p) => p.path))
    const lech = KHO_DUONG.filter((p) => hien.has(p) !== result.current.canGo(p))
    expect(lech, `${dong}: đường lưu lệch giữa "Gần đây" và cổng lối tắt`).toEqual([])
    // neo chống xanh rỗng: cùng một lần dựng, cổng cho qua một phần và chặn một phần của kho
    const choQua = KHO_DUONG.filter((p) => result.current.canGo(p))
    expect(choQua.length, dong).toBeGreaterThan(0)
    expect(choQua.length, dong).toBeLessThan(KHO_DUONG.length)
  })
})
