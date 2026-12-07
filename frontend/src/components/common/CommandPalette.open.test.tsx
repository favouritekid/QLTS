/**
 * R121.3 (H9) — MỘT trạng thái mở ô tìm nhanh dùng chung. Trước sửa: `Header` và `CommandPalette` mỗi bên gọi
 * `useCommandPalette()` ⇒ hai `useState` riêng ⇒ bấm nút tìm trên thanh đầu trang chỉ mở bản của `Header`, hộp KHÔNG mở
 * (Ctrl+K vẫn chạy vì cả hai cùng nghe phím).
 *
 * Dựng `Header` + `CommandPalette` THẬT cạnh nhau (như `DashboardLayout`), kho giao diện THẬT. Kiểm cả MỞ HỘP (không chỉ danh
 * sách kết quả): bấm nút ⇒ hộp mở; Ctrl+K ⇒ hộp mở; đóng ở một nơi ⇒ đóng ở mọi nơi; mở lại một lần Ctrl+K (không bật / tắt
 * hai lần).
 *
 * Biến thể phá dự kiến: trả `isOpen` về `useState` riêng trong `useCommandPalette` (Header gọi lại hook) ⇒ ca "bấm nút" ĐỎ.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"

import { Header } from "@/components/layouts/dashboard/Header"
import { useUIStore } from "@/lib/stores/ui.store"

import { CommandPalette } from "./CommandPalette"

vi.mock("next/navigation", () => ({ usePathname: () => "/dashboard", useRouter: () => ({ push: () => {} }) }))
vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: { id: 1, username: "admintest", role: "admin" } }),
}))
// Codex L2 lượt 1 Q1: chuỗi lọc đọc người qua hook NHẸ `useSessionUser` (cùng luật `useAuth().user`, không còn gọi `useAuth`)
// ⇒ giả theo CHÍNH `useAuth` giả ở trên — một nguồn người cho tệp này.
vi.mock("@/hooks/useSessionUser", async () => {
  const { useAuth } = await import("@/hooks/useAuth")
  return { useSessionUser: () => useAuth().user ?? null }
})
// Cờ máy chủ giữ nguyên (ca này đo trạng thái mở, không đo lọc cờ — có test riêng).
vi.mock("@/hooks/useServerFlagNavigation", () => ({ useServerFlagNavigation: <T,>(n: T) => n }))
vi.mock("@/components/layouts/SecurityBanner", () => ({
  useShouldShowSecurityBanner: () => false,
  SECURITY_BANNER_HEIGHT: 40,
}))
vi.mock("@/components/ui/theme-toggle", () => ({ ThemeToggle: () => null }))
vi.mock("@/components/notifications/NotificationDropdown", () => ({ NotificationDropdown: () => null }))
vi.mock("@/components/leads/AppointmentReminder", () => ({ AppointmentReminder: () => null }))

beforeAll(() => {
  // jsdom không có scrollIntoView (cmdk gọi khi chọn mục).
  if (!Element.prototype.scrollIntoView) Element.prototype.scrollIntoView = () => {}
})

function dung() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <Header />
      <CommandPalette />
    </QueryClientProvider>,
  )
}

const hop = () => screen.queryByRole("dialog")
const ctrlK = () => fireEvent.keyDown(window, { key: "k", ctrlKey: true })

beforeEach(() => {
  useUIStore.setState({ isCommandPaletteOpen: false })
  localStorage.clear()
})
afterEach(() => {
  useUIStore.setState({ isCommandPaletteOpen: false })
})

describe("R121.3 — một trạng thái mở ô tìm nhanh", () => {
  it("bấm nút tìm trên thanh đầu trang ⇒ hộp tìm MỞ", async () => {
    dung()
    expect(hop()).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "Tìm kiếm trang và thao tác" }))
    expect(await screen.findByRole("dialog")).toBeInTheDocument()
    expect(useUIStore.getState().isCommandPaletteOpen).toBe(true)
  })

  it("Ctrl+K ⇒ hộp tìm MỞ (một lần nhấn, không bật rồi tắt)", async () => {
    dung()
    ctrlK()
    expect(await screen.findByRole("dialog")).toBeInTheDocument()
    expect(useUIStore.getState().isCommandPaletteOpen).toBe(true)
  })

  it("mở bằng nút, đóng bằng Esc ⇒ đóng ở mọi nơi; Ctrl+K mở lại được", async () => {
    dung()
    fireEvent.click(screen.getByRole("button", { name: "Tìm kiếm trang và thao tác" }))
    await screen.findByRole("dialog")
    fireEvent.keyDown(window, { key: "Escape" })
    await waitFor(() => expect(hop()).toBeNull())
    expect(useUIStore.getState().isCommandPaletteOpen).toBe(false)
    ctrlK()
    expect(await screen.findByRole("dialog")).toBeInTheDocument()
  })

  it("mở bằng Ctrl+K, đóng từ nơi khác (kho chung) ⇒ hộp đóng; bấm nút mở lại", async () => {
    dung()
    ctrlK()
    await screen.findByRole("dialog")
    act(() => useUIStore.getState().closeCommandPalette())
    await waitFor(() => expect(hop()).toBeNull())
    fireEvent.click(screen.getByRole("button", { name: "Tìm kiếm trang và thao tác" }))
    expect(await screen.findByRole("dialog")).toBeInTheDocument()
  })
})
