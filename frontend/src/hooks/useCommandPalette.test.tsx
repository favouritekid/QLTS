/**
 * Mục 10 / R117 / R121.1 / L3b — ô tìm nhanh Ctrl+K chỉ đưa ra những gì menu của CHÍNH người ấy hiện: kết quả tìm lẫn "Trang gần
 * đây" đi qua cùng chuỗi lọc với thanh bên (lớp đường → danh sách máy chủ, fail-closed). Danh sách máy chủ qua hook THẬT + máy
 * chủ giả MSW trả ĐÚNG dòng bản chụp của vai (`src/test/menu-chup-may-chu.ts`).
 *
 * Biến thể phá dự kiến: palette lặp lại `navigationConfig` thô ⇒ ca "cán bộ gõ users" và F-L3b-9 ĐỎ (M-9); bỏ lớp đường ⇒ ca
 * "cán bộ gõ users" ĐỎ; trang gần đây không lọc ⇒ ca "/cross-review/5" ĐỎ.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { act, renderHook, waitFor } from "@testing-library/react"

import { navigationConfig } from "@/lib/config/navigation"
import { flattenNavigation } from "@/lib/navigation/visibility"
import { DONG_CHUP, hrefChup, vaiCuaDong } from "@/test/menu-chup-may-chu"
import { choTruyVanXong, ganTrangGanDay, mocMenuTheoVai, taoWrapperVaQc } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"

import { useCommandPalette } from "./useCommandPalette"

const authState: { user: { id: number; username: string; role: string } | null } = { user: null }
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: authState.user }) }))
// Codex L2 lượt 1 Q1: chuỗi lọc đọc người qua hook NHẸ `useSessionUser` (cùng luật `useAuth().user`) ⇒ giả theo CHÍNH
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
 * Dựng hook cho một dòng bản chụp (máy chủ giả trả ĐÚNG dòng ấy, cộng `them`), chờ menu đã có (mốc dương: palette có ít nhất một
 * mục) rồi chờ MỌI truy vấn xử lý xong (Codex K7, gói menu).
 */
async function moPalette(dong: string, them: readonly string[] = []) {
  mocMenuTheoVai(dong, them)
  authState.user = vai(vaiCuaDong(dong))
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

  it("máy chủ KHÔNG trả /cross-review cho cán bộ ⇒ 'Duyệt chéo' không hiện (lớp đường cho qua, máy chủ quyết)", async () => {
    const { result } = await moPalette("officer")
    go(result, "/cross-review")
    expect(hrefs(result)).not.toContain("/cross-review")
  })

  it("máy chủ trả thêm /cross-review (cán bộ được cấp quyền duyệt chéo) ⇒ 'Duyệt chéo' hiện", async () => {
    const { result } = await moPalette("officer", ["/cross-review"])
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
  it("máy chủ thôi trả /cross-review: trang con /cross-review/5 người ấy từng mở KHÔNG hiện lại", async () => {
    ganTrangGanDay(["/cross-review/5", "/leads/7"])
    const { result } = await moPalette("officer")
    await waitFor(() => expect(ganDay(result)).toContain("/leads/7"))
    expect(ganDay(result)).not.toContain("/cross-review/5")
  })

  it("đối chứng: máy chủ trả /cross-review ⇒ /cross-review/5 hiện trong 'Trang gần đây'", async () => {
    ganTrangGanDay(["/cross-review/5", "/leads/7"])
    const { result } = await moPalette("officer", ["/cross-review"])
    await waitFor(() => expect(ganDay(result)).toEqual(["/cross-review/5", "/leads/7"]))
  })

  it("đổi tài khoản (admin → cán bộ): trang /admin/users/12 của admin biến mất khỏi 'Trang gần đây'", async () => {
    ganTrangGanDay(["/admin/users/12", "/leads/7"])
    const { result, rerender } = await moPalette("admin")
    await waitFor(() => expect(ganDay(result)).toEqual(["/admin/users/12", "/leads/7"]))
    mocMenuTheoVai("officer")
    authState.user = vai("officer")
    rerender()
    await waitFor(() => expect(ganDay(result)).toEqual(["/leads/7"]))
  })
})

/**
 * F-L3b-9 (thay khối R126 dùng bảng cấm TS) — "UI ⊆ máy chủ": với MỖI dòng bản chụp, máy chủ giả trả đúng dòng ấy ⇒ hai lối ra của
 * ô tìm nhanh (kết quả tìm và "Trang gần đây") KHÔNG đưa ra mục nào máy chủ không trả. Sau L3b giao diện không còn luật vai ⇒
 * "vai X không thấy Y" chỉ còn nghĩa "máy chủ không trả Y cho X"; bảng cấm viết tay còn MỘT bản ở máy chủ (khoá với bản chụp bằng 6c).
 *
 * Biến thể phá dự kiến: palette lặp `navigationConfig` thô (M-9) ⇒ mọi dòng trừ Admin ĐỎ.
 */
describe("Ctrl+K — F-L3b-9: không đưa ra mục máy chủ KHÔNG trả (mỗi dòng bản chụp)", () => {
  const BAN_KE = flattenNavigation(navigationConfig.groups)
  /** Mục bản kê máy chủ KHÔNG trả cho dòng ấy. */
  const khongTra = (dong: string) => BAN_KE.filter((i) => !hrefChup(dong).includes(i.href))

  // Một trang CON của mục máy chủ trả (và lớp đường giữ) — trang con (không trùng href mục menu) mới nằm ở nhóm "recent". Mốc dương:
  // "Trang gần đây" của dòng ấy đã nạp + đã lọc.
  const TRANG_CON_DUOC_PHEP: Record<string, string> = {
    admin: "/leads/7",
    manager: "/leads/7",
    manager_no_unit: "/leads/7",
    officer: "/leads/7",
    accountant: "/finance/refunds/5",
    collaborator: "/ctv/5",
    user: "/notifications/5",
  }

  it("neo: bảng mốc dương phủ ĐỦ 7 dòng bản chụp; mỗi dòng có mục máy chủ không trả (phép đo không rỗng)", () => {
    expect(Object.keys(TRANG_CON_DUOC_PHEP)).toEqual([...DONG_CHUP])
    for (const dong of DONG_CHUP) expect(khongTra(dong).length, dong).toBeGreaterThan(0)
  })

  it.each([...DONG_CHUP])("dòng %s: gõ nhãn / đường dẫn của từng mục máy chủ không trả ⇒ KHÔNG ra mục ấy", async (dong) => {
    const { result } = await moPalette(dong)
    for (const m of khongTra(dong)) {
      for (const truyVan of [m.label, m.href]) {
        go(result, truyVan)
        expect(hrefs(result), `dòng ${dong} — gõ "${truyVan}"`).not.toContain(m.href)
      }
    }
  })

  it("đối chứng dương: dòng Admin gõ nhãn từng mục máy chủ trả ⇒ RA đúng mục ấy (truy vấn tìm được — phép đo không xanh vì gõ sai)", async () => {
    const { result } = await moPalette("admin")
    const tra = BAN_KE.filter((i) => hrefChup("admin").includes(i.href))
    expect(tra).toHaveLength(51)
    for (const m of tra) {
      go(result, m.label)
      await waitFor(() => expect(hrefs(result), `Admin gõ "${m.label}"`).toContain(m.href))
    }
  })

  it.each([...DONG_CHUP])("dòng %s: 'Trang gần đây' người trước để lại ở mục máy chủ không trả (và trang con) KHÔNG hiện lại", async (dong) => {
    const cam = khongTra(dong).flatMap((m) => [m.href, `${m.href}/12`])
    const duocPhep = TRANG_CON_DUOC_PHEP[dong]
    ganTrangGanDay([...cam, duocPhep])
    const { result } = await moPalette(dong)
    await waitFor(() => expect(ganDay(result)).toContain(duocPhep)) // mốc dương: danh sách đã nạp + đã lọc
    for (const href of cam) expect(ganDay(result), `dòng ${dong} — trang gần đây ${href}`).not.toContain(href)
  })
})
