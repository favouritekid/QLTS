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

import { useCommandPalette } from "./useCommandPalette"

const authState: { user: { id: number; username: string; role: string } | null } = { user: null }
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: authState.user }) }))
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
