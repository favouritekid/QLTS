/**
 * Mục 10 / R117 / R121.1 — ô tìm nhanh Ctrl+K chỉ đưa ra những gì menu của CHÍNH người ấy hiện: kết quả tìm lẫn "Trang gần
 * đây" đi qua cùng chuỗi lọc với thanh bên (vai → cờ máy chủ, fail-closed). Cờ máy chủ qua hook THẬT + máy chủ giả MSW.
 *
 * Biến thể phá dự kiến: palette lặp lại `navigationConfig` thô ⇒ ca "cán bộ gõ users" ĐỎ; lọc vai nhưng bỏ lọc cờ ⇒ ca "cờ
 * duyệt chéo tắt" ĐỎ; trang gần đây không lọc / chỉ lọc vai ⇒ ca "/cross-review/5" ĐỎ.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { act, renderHook, waitFor } from "@testing-library/react"

import { choTruyVanXong, ganTrangGanDay, mocCoMenu, taoWrapperVaQc } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"
import { MUC_BI_CAM_THEO_VAI, VAI_CO_MUC_BI_CAM } from "@/test/muc-bi-cam-theo-vai"

import { useCommandPalette } from "./useCommandPalette"

const authState: { user: { id: number; username: string; role: string } | null } = { user: null }
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: authState.user }) }))
// Codex L2 lượt 1 Q1: chuỗi lọc + ba cờ đọc người qua hook NHẸ `useSessionUser` (cùng luật `useAuth().user`) ⇒ giả theo CHÍNH
// `useAuth` giả ở trên — một nguồn người cho tệp này.
vi.mock("@/hooks/useSessionUser", async () => {
  const { useAuth } = await import("@/hooks/useAuth")
  return { useSessionUser: () => useAuth().user ?? null }
})
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard", useRouter: () => ({ push: () => {} }) }))

const vai = (role: string) => ({ id: 1, username: `${role}test`, role })
type KetQua = { current: ReturnType<typeof useCommandPalette> }
const hrefs = (r: KetQua) => r.current.filteredItems.map((i) => i.href)
const ganDay = (r: KetQua) => r.current.filteredItems.filter((i) => i.category === "recent").map((i) => i.href)

/**
 * Dựng hook cho vai, chờ menu theo vai đã có (mốc dương: palette có ít nhất một mục) rồi chờ MỌI truy vấn (gồm cờ máy chủ) xử lý
 * xong. Codex K7 (gói menu): KHÔNG đếm request cờ làm mốc — biến thể không gọi API cờ phải đỏ ở phép kiểm bất biến, không ở dòng chờ.
 */
async function moPalette(role: string, co: Parameters<typeof mocCoMenu>[0] = {}) {
  mocCoMenu(co)
  authState.user = vai(role)
  const { wrapper, qc } = taoWrapperVaQc()
  const hook = renderHook(() => useCommandPalette(), { wrapper })
  await waitFor(() => expect(hook.result.current.filteredItems.length).toBeGreaterThan(0))
  await choTruyVanXong(qc, waitFor)
  return hook
}

function go(r: KetQua, q: string) {
  act(() => r.current.setQuery(q))
}

beforeEach(() => localStorage.clear())
afterEach(() => {
  server.resetHandlers()
  authState.user = null
  localStorage.clear()
})

describe("Ctrl+K — kết quả tìm theo menu của người ấy (mục 10)", () => {
  it("cán bộ gõ 'users' ⇒ không ra trang /admin/* nào", async () => {
    const { result } = await moPalette("officer")
    go(result, "users")
    expect(hrefs(result).filter((h) => h?.startsWith("/admin/"))).toEqual([])
  })

  it("đối chứng: Admin gõ 'users' ⇒ có /admin/users", async () => {
    const { result } = await moPalette("admin")
    go(result, "users")
    await waitFor(() => expect(hrefs(result)).toContain("/admin/users"))
  })

  it("R117: kế toán gõ 'install' ⇒ KHÔNG có 'Kế hoạch trả góp' (/admin/installment-plans)", async () => {
    const { result } = await moPalette("accountant")
    go(result, "install")
    expect(hrefs(result)).not.toContain("/admin/installment-plans")
  })

  it("đối chứng R117: Admin gõ 'install' ⇒ có /admin/installment-plans", async () => {
    const { result } = await moPalette("admin")
    go(result, "install")
    await waitFor(() => expect(hrefs(result)).toContain("/admin/installment-plans"))
  })

  it("cờ duyệt chéo TẮT ⇒ 'Duyệt chéo' (/cross-review) không hiện dù vai cho qua", async () => {
    const { result } = await moPalette("officer", { cross: false })
    go(result, "/cross-review")
    expect(hrefs(result)).not.toContain("/cross-review")
  })

  it("cờ duyệt chéo BẬT ⇒ 'Duyệt chéo' hiện", async () => {
    const { result } = await moPalette("officer", { cross: true })
    go(result, "/cross-review")
    await waitFor(() => expect(hrefs(result)).toContain("/cross-review"))
  })
})

describe("Ctrl+K — tên cũ (keywords) vẫn tìm ra mục đã đổi tên (commit B)", () => {
  it("cán bộ gõ tên cũ 'pipeline board' ⇒ ra 'Bảng tiến trình lead' (/leads/pipeline)", async () => {
    const { result } = await moPalette("officer")
    go(result, "pipeline board")
    await waitFor(() => expect(result.current.filteredItems.find((i) => i.href === "/leads/pipeline")?.label).toBe("Bảng tiến trình lead"))
  })

  it("Admin gõ tên cũ 'Installment Plans' ⇒ ra 'Kế hoạch trả góp'; kế toán gõ cùng chữ ⇒ không", async () => {
    const admin = await moPalette("admin")
    go(admin.result, "Installment Plans")
    await waitFor(() =>
      expect(admin.result.current.filteredItems.find((i) => i.href === "/admin/installment-plans")?.label).toBe("Kế hoạch trả góp"),
    )
    admin.unmount()
    const ketoan = await moPalette("accountant")
    go(ketoan.result, "Installment Plans")
    expect(hrefs(ketoan.result)).not.toContain("/admin/installment-plans")
  })
})

describe("Ctrl+K — 'Trang gần đây' qua cùng bộ lọc (R121.1)", () => {
  it("mục mất cờ: trang con /cross-review/5 người ấy từng mở KHÔNG hiện lại", async () => {
    ganTrangGanDay(["/cross-review/5", "/leads/7"])
    const { result } = await moPalette("officer", { cross: false })
    await waitFor(() => expect(ganDay(result)).toContain("/leads/7"))
    expect(ganDay(result)).not.toContain("/cross-review/5")
  })

  it("đối chứng: cờ bật ⇒ /cross-review/5 hiện trong 'Trang gần đây'", async () => {
    ganTrangGanDay(["/cross-review/5", "/leads/7"])
    const { result } = await moPalette("officer", { cross: true })
    await waitFor(() => expect(ganDay(result)).toEqual(["/cross-review/5", "/leads/7"]))
  })

  it("đổi tài khoản (admin → cán bộ): trang /admin/users/12 của admin biến mất khỏi 'Trang gần đây'", async () => {
    ganTrangGanDay(["/admin/users/12", "/leads/7"])
    const { result, rerender } = await moPalette("admin")
    await waitFor(() => expect(ganDay(result)).toEqual(["/admin/users/12", "/leads/7"]))
    authState.user = vai("officer")
    rerender()
    await waitFor(() => expect(ganDay(result)).toEqual(["/leads/7"]))
  })
})

/**
 * R126 — thu hẹp menu theo phiếu đọc bảng phân quyền production 03-12-2026. Bảng "mục BỊ CẤM theo vai" VIẾT TAY ở
 * `src/test/muc-bi-cam-theo-vai.ts` (không dẫn xuất từ cấu hình). Mọi cờ máy chủ BẬT: cờ chỉ làm menu RỘNG hơn, nên bật hết là
 * trường hợp xấu nhất cho phép kiểm "không hiện". Hai lối ra của ô tìm nhanh: kết quả tìm và "Trang gần đây".
 *
 * Biến thể phá dự kiến: một mục bị cấm quay lại `roles` của cấu hình (hoặc về `[]`) ⇒ ca "gõ nhãn / đường dẫn" của vai ấy ĐỎ;
 * palette lặp `navigationConfig` thô ⇒ cả bốn vai ĐỎ.
 */
describe("Ctrl+K — R126: mục BỊ CẤM theo vai không hiện (bảng viết tay từ phiếu đọc production 03-12)", () => {
  const BAT_HET = { cross: true, bulk: true, council: true }

  // Một trang CON của mục máy chủ CHO phép — trang con (không trùng href mục menu) mới nằm ở nhóm "recent"; mục menu thì ở nhóm
  // "navigation". Dùng làm mốc dương: "Trang gần đây" của vai ấy đã nạp xong.
  const TRANG_CON_DUOC_PHEP: Record<string, string> = {
    manager: "/finance/refunds/5", // Hoàn phí — Quản lý được
    collaborator: "/ctv/5", // Bảng điều khiển CTV
    user: "/notifications/5", // Thông báo của tôi — vai user được
    accountant: "/finance/refunds/5", // Hoàn phí — Kế toán được
  }

  it.each(VAI_CO_MUC_BI_CAM)("vai %s: gõ nhãn / đường dẫn của từng mục bị cấm ⇒ KHÔNG ra mục ấy", async (role) => {
    const { result } = await moPalette(role, BAT_HET)
    for (const m of MUC_BI_CAM_THEO_VAI[role]) {
      for (const truyVan of [m.label, m.href]) {
        go(result, truyVan)
        expect(hrefs(result), `vai ${role} — gõ "${truyVan}"`).not.toContain(m.href)
      }
    }
  })

  it("đối chứng dương: Admin gõ nhãn của từng mục trong bảng cấm ⇒ RA đúng mục ấy (truy vấn tìm được — bảng không xanh vì gõ sai)", async () => {
    const { result } = await moPalette("admin", BAT_HET)
    const tatCa = VAI_CO_MUC_BI_CAM.flatMap((v) => MUC_BI_CAM_THEO_VAI[v]).filter(
      (m, i, mang) => mang.findIndex((x) => x.href === m.href) === i,
    )
    expect(tatCa).toHaveLength(11) // 7 mục của Quản lý + 4 mục của Cộng tác viên; vai user / Kế toán chỉ lặp lại mục đã có
    for (const m of tatCa) {
      go(result, m.label)
      await waitFor(() => expect(hrefs(result), `Admin gõ "${m.label}"`).toContain(m.href))
    }
  })

  it.each(VAI_CO_MUC_BI_CAM)("vai %s: 'Trang gần đây' người trước để lại ở mục bị cấm (và trang con) KHÔNG hiện lại", async (role) => {
    const cam = MUC_BI_CAM_THEO_VAI[role].flatMap((m) => [m.href, `${m.href}/12`])
    const duocPhep = TRANG_CON_DUOC_PHEP[role]
    ganTrangGanDay([...cam, duocPhep])
    const { result } = await moPalette(role, BAT_HET)
    await waitFor(() => expect(ganDay(result)).toContain(duocPhep)) // mốc dương: danh sách đã nạp + đã lọc
    for (const href of cam) expect(ganDay(result), `vai ${role} — trang gần đây ${href}`).not.toContain(href)
  })
})
