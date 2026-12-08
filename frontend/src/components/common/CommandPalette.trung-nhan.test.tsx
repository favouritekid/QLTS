/**
 * Ctrl+K — hai mục CÙNG NHÃN (gói menu lượt 3, owner chọn 08-12; lỗi CÓ SẴN ở production `0247c1b3`).
 *
 * Trước sửa: `CommandPalette.tsx` đặt `value={item.label}`; cmdk coi các mục cùng `value` là MỘT (cùng `aria-selected`, mũi tên tìm
 * "mục kế" từ mục đầu nên kẹt lại, Enter mở mục đầu). "Trang gần đây" của hai hồ sơ khác loại có cùng nhãn là chuyện thường:
 * `/leads/12` và `/admissions/12` đều ghi "12". Bộ phím riêng của palette (Enter trên `window`) còn chạy CHỒNG bộ của cmdk ⇒ hai
 * lần điều hướng (có thể tới hai trang khác nhau).
 *
 * Dựng `CommandPalette` + hook THẬT (`useCommandPalette` → `useRecentPages` → `useVisibleNavigation`), cmdk THẬT, máy chủ giả MSW cho
 * menu; "Gần đây" ghi sẵn vào `localStorage` đúng như bản lưu của production (hai mục cùng nhãn "12"). Mỗi ca một bất biến:
 *  - A: `data-value` của mọi mục KHÁC nhau (hai mục cùng nhãn không gộp);
 *  - B1: lúc mở đúng MỘT mục được chọn; B2: mũi tên xuống đi tới mục THỨ HAI cùng nhãn rồi tới mục kế;
 *  - C: mũi tên xuống rồi Enter mở TRANG của mục đang chọn (không phải mục đầu);
 *  - D: Enter chỉ điều hướng ĐÚNG MỘT lần (bộ phím riêng không chạy chồng cmdk);
 *  - E: khoá React không trùng (khoá theo định danh, không theo nhãn).
 *
 * Biến thể phá dự kiến: `value` về lại nhãn / `value` = loại + nhãn / chỉ đổi nhánh menu còn "Gần đây" giữ nhãn ⇒ A, B1, B2, C ĐỎ;
 * trả lại nhánh Enter trên `window` ⇒ D ĐỎ; `key` theo nhãn ⇒ E ĐỎ.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"

import { useUIStore } from "@/lib/stores/ui.store"
import { mocCoMenu, mocMenuMayChu, taoWrapper } from "@/test/navigation-test-helpers"
import { chanRequestRo } from "@/test/review-sessions-msw"

import { CommandPalette } from "./CommandPalette"

chanRequestRo()

const authState: { user: { id: number; username: string; role: string } | null } = { user: null }
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: authState.user }) }))
vi.mock("@/hooks/useSessionUser", async () => {
  const { useAuth } = await import("@/hooks/useAuth")
  return { useSessionUser: () => useAuth().user ?? null }
})
// Một đối tượng router DUY NHẤT (không dựng mới mỗi lần vẽ) để đếm số lần điều hướng.
const dieuHuong = vi.hoisted(() => {
  const push = vi.fn()
  return { push, router: { push } }
})
vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard", useRouter: () => dieuHuong.router }))

const nguoi = { id: 1, username: "admintest", role: "admin" }

beforeAll(() => {
  // jsdom không có scrollIntoView (cmdk gọi khi chọn mục).
  if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => {}
})

beforeEach(() => {
  localStorage.clear()
  authState.user = nguoi
  mocCoMenu()
  mocMenuMayChu({ kieu: "ok" })
  useUIStore.setState({ isCommandPaletteOpen: false })
})

afterEach(() => {
  authState.user = null
  localStorage.clear()
  useUIStore.setState({ isCommandPaletteOpen: false })
})

/** "Trang gần đây" như `useRecentPages` lưu (phiên bản 1): hai trang chi tiết khác loại, CÙNG nhãn "12" (nhãn bản mã hiện hành ghi). */
function ganHaiMucCungNhan(): void {
  const now = Date.now()
  localStorage.setItem(
    "recent-pages",
    JSON.stringify({
      version: 1,
      data: [
        { path: "/leads/12", label: "12", timestamp: now, visits: 1 },
        { path: "/admissions/12", label: "12", timestamp: now - 1000, visits: 1 },
      ],
    }),
  )
}

/** Mở hộp tìm, chờ cả hai mục "12" hiện (menu máy chủ giả đã về ⇒ "Gần đây" qua bộ lọc). */
async function moHop(): Promise<void> {
  ganHaiMucCungNhan()
  useUIStore.setState({ isCommandPaletteOpen: true })
  render(<CommandPalette />, { wrapper: taoWrapper() })
  await waitFor(() => expect(screen.getAllByText("12")).toHaveLength(2))
}

const cacMuc = () => screen.getAllByRole("option")
const oNhap = () => screen.getByRole("combobox")
/** `id` của các mục đang `aria-selected` (so theo `id` phần tử — duy nhất mỗi mục, kể cả khi `data-value` trùng). */
const dangChon = () => cacMuc().filter((o) => o.getAttribute("aria-selected") === "true").map((o) => o.id)

describe("Ctrl+K — hai mục 'Gần đây' cùng nhãn '12' (/leads/12 và /admissions/12)", () => {
  it("A mọi mục có `data-value` KHÁC nhau — hai mục cùng nhãn không bị cmdk gộp", async () => {
    await moHop()
    const giaTri = cacMuc().map((o) => o.getAttribute("data-value"))
    expect(giaTri.length).toBeGreaterThan(2)
    expect(new Set(giaTri).size).toBe(giaTri.length)
    // Đối chứng (ca không xanh rỗng): hai mục "12" đều là mục của palette và là HAI phần tử khác nhau.
    const haiMuc = screen.getAllByText("12").map((s) => s.closest('[role="option"]'))
    expect(haiMuc.every((o) => o !== null)).toBe(true)
    expect(new Set(haiMuc.map((o) => o?.id)).size).toBe(2)
  })

  it("B1 lúc mở đúng MỘT mục được chọn (mục đầu của danh sách)", async () => {
    await moHop()
    const [dau] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
  })

  it("B2 mũi tên xuống đi tới mục THỨ HAI (cùng nhãn với mục đầu) rồi tới mục kế — mỗi lần đúng một mục được chọn", async () => {
    await moHop()
    const [dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oNhap(), { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oNhap(), { key: "ArrowDown" })
    // Mục thứ ba đọc lại LÚC NÀY (không giữ từ trước): mục menu có cờ máy chủ có thể hiện thêm sau khi cờ về.
    await waitFor(() => expect(dangChon()).toEqual([cacMuc()[2].id]))
  })

  it("C mũi tên xuống rồi Enter ⇒ mở TRANG của mục đang chọn (/admissions/12), không phải mục đầu (/leads/12)", async () => {
    await moHop()
    const [dau, hai] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oNhap(), { key: "ArrowDown" })
    await waitFor(() => expect(dangChon()).toEqual([hai.id]))
    fireEvent.keyDown(oNhap(), { key: "Enter" })
    expect(dieuHuong.push).toHaveBeenCalledWith("/admissions/12")
    expect(dieuHuong.push).not.toHaveBeenCalledWith("/leads/12")
  })

  it("D Enter lúc vừa mở ⇒ mở mục đầu ĐÚNG MỘT lần (bộ phím riêng của palette không chạy chồng bộ của cmdk)", async () => {
    await moHop()
    const [dau] = cacMuc()
    await waitFor(() => expect(dangChon()).toEqual([dau.id]))
    fireEvent.keyDown(oNhap(), { key: "Enter" })
    expect(dieuHuong.push).toHaveBeenCalledTimes(1)
    expect(dieuHuong.push).toHaveBeenCalledWith("/leads/12")
  })

  it("E không cảnh báo khoá React trùng — khoá theo định danh, không theo nhãn", async () => {
    const loi = vi.spyOn(console, "error").mockImplementation(() => {})
    await moHop()
    fireEvent.keyDown(oNhap(), { key: "ArrowDown" })
    const trung = loi.mock.calls.filter((c) => c.map((a) => String(a)).join(" ").includes("same key"))
    expect(trung).toEqual([])
  })
})
