/**
 * R121.1 — "Trang gần đây" lọc ở thời điểm HIỂN THỊ qua CÙNG hàm với menu (vai + cờ máy chủ + trang con + đổi tài khoản).
 * localStorage sống qua các lần đăng nhập trên cùng trình duyệt ⇒ dữ liệu giả ở đây là trang người trước để lại. Cờ máy chủ
 * đi qua hook THẬT với máy chủ giả MSW (không giả lập hook cờ).
 *
 * Biến thể phá dự kiến: bỏ lọc (trả nguyên danh sách) ⇒ mọi ca "không hiện" ĐỎ; lọc CHỈ theo vai (bỏ cờ) ⇒ ca "mất cờ duyệt
 * chéo" ĐỎ; lọc lúc GHI thay vì lúc hiện ⇒ ca "đổi tài khoản" ĐỎ.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { renderHook, waitFor } from "@testing-library/react"

import { choNhip, choTruyVanXong, ganTrangGanDay, mocCoMenu, taoWrapper, taoWrapperVaQc } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"
import { MUC_BI_CAM_THEO_VAI, VAI_CO_MUC_BI_CAM } from "@/test/muc-bi-cam-theo-vai"

import { useRecentPages } from "./useRecentPages"

const authState: { user: { id: number; username: string; role: string } | null } = { user: null }
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: authState.user }) }))
// Codex L2 lượt 1 Q1: chuỗi lọc + ba cờ đọc người qua hook NHẸ `useSessionUser` (cùng luật `useAuth().user`) ⇒ giả theo CHÍNH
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
  it("mất cờ duyệt chéo ⇒ /cross-review và trang con /cross-review/5 KHÔNG hiện lại", async () => {
    mocCoMenu({ cross: false })
    ganTrangGanDay(["/cross-review", "/cross-review/5", "/leads/7"])
    authState.user = vai("officer")
    const { wrapper, qc } = taoWrapperVaQc()
    const { result } = renderHook(() => useRecentPages(), { wrapper })
    // mốc dương: trang công khai của cán bộ đã hiện ⇒ đã nạp + đã có vai
    await waitFor(() => expect(duong(result)).toContain("/leads/7"))
    // mốc hoàn tất (Codex K7): mọi truy vấn (gồm cờ máy chủ) đã xử lý xong — KHÔNG đếm request cờ
    await choTruyVanXong(qc, waitFor)
    expect(duong(result)).toEqual(["/leads/7"])
  })

  it("đối chứng: cờ duyệt chéo bật ⇒ /cross-review và trang con hiện", async () => {
    mocCoMenu({ cross: true })
    ganTrangGanDay(["/cross-review", "/cross-review/5", "/leads/7"])
    authState.user = vai("officer")
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(duong(result)).toEqual(["/cross-review", "/cross-review/5", "/leads/7"]))
  })

  it("trang con của mục bị chặn theo vai (/admin/users/12) ⇒ cán bộ không thấy", async () => {
    mocCoMenu()
    ganTrangGanDay(["/admin/users/12", "/admin/users", "/leads/7"])
    authState.user = vai("officer")
    const { wrapper, qc } = taoWrapperVaQc()
    const { result } = renderHook(() => useRecentPages(), { wrapper })
    await waitFor(() => expect(duong(result)).toContain("/leads/7"))
    // Ca kiểm VAI: không phụ thuộc API cờ (Codex K7) — chỉ chờ mọi truy vấn xử lý xong rồi kiểm.
    await choTruyVanXong(qc, waitFor)
    expect(duong(result)).toEqual(["/leads/7"])
  })

  it("đổi tài khoản trên cùng trình duyệt (admin → cán bộ) ⇒ trang của admin biến mất NGAY lúc hiện", async () => {
    mocCoMenu()
    ganTrangGanDay(["/admin/users/12", "/admin/installment-plans", "/leads/7"])
    authState.user = vai("admin")
    const { result, rerender } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(duong(result)).toEqual(["/admin/users/12", "/admin/installment-plans", "/leads/7"]))

    authState.user = vai("officer")
    rerender()
    await waitFor(() => expect(duong(result)).toEqual(["/leads/7"]))
  })

  it("R117 qua trang gần đây: kế toán không thấy lại 'Kế hoạch trả góp' admin để lại", async () => {
    mocCoMenu()
    ganTrangGanDay(["/admin/installment-plans", "/finance/refunds"])
    authState.user = vai("accountant")
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(duong(result)).toContain("/finance/refunds"))
    expect(duong(result)).not.toContain("/admin/installment-plans")
  })

  it("chưa có người dùng ⇒ không hiện trang nào", async () => {
    mocCoMenu()
    ganTrangGanDay(["/leads/7", "/profile"])
    authState.user = null
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await choNhip(50)
    expect(duong(result)).toEqual([])
  })
})

describe("R126 — trang gần đây không hiện lại mục BỊ CẤM theo vai (bảng viết tay từ phiếu đọc production 03-12)", () => {
  // Một trang CON của mục máy chủ CHO phép — mốc dương: danh sách đã nạp + đã lọc cho đúng vai.
  const TRANG_CON_DUOC_PHEP: Record<string, string> = {
    manager: "/finance/refunds/5", // Hoàn phí — Quản lý được
    collaborator: "/ctv/5", // Bảng điều khiển CTV
    user: "/notifications/5", // Thông báo của tôi — vai user được
    accountant: "/finance/refunds/5", // Hoàn phí — Kế toán được
  }

  it.each(VAI_CO_MUC_BI_CAM)(
    "vai %s: mục bị cấm (cả trang con) người trước để lại KHÔNG hiện lại, kể cả khi mọi cờ máy chủ bật",
    async (role) => {
      mocCoMenu({ cross: true, bulk: true, council: true })
      const cam = MUC_BI_CAM_THEO_VAI[role].flatMap((m) => [m.href, `${m.href}/12`])
      const duocPhep = TRANG_CON_DUOC_PHEP[role]
      ganTrangGanDay([...cam, duocPhep])
      authState.user = vai(role)
      const { wrapper, qc } = taoWrapperVaQc()
      const { result } = renderHook(() => useRecentPages(), { wrapper })
      await waitFor(() => expect(duong(result)).toContain(duocPhep))
      await choTruyVanXong(qc, waitFor)
      expect(duong(result)).toEqual([duocPhep])
    },
  )
})
