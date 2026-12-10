/**
 * Gói "menu ở chế độ buộc đổi mật khẩu" (07-12) — cổng nhóm A `useNavPathGate` đọc CHUỖI LỌC THẬT (`useVisibleNavigation`) + MSW.
 *
 * Cổng chỉ mở khi quyền menu `ready` (fail-closed). Trạng thái mới `password_change_required` KHÔNG được coi là `ready`: kể cả
 * trang tài khoản (`/settings`, `/profile` — không thuộc mục menu nào, `isPathVisible` cho qua khi đã có danh sách) cũng phải
 * ĐÓNG ở trạng thái này, y như `error`. Chỉ giả `useAuth` (đọc THẲNG kho phiên) và `next/navigation`.
 *
 * L3b bản 2 (D9, Codex V1-2) — F-L3b-10: cổng xét THÊM lớp đường trên ĐƯỜNG GỐC (bỏ `?…` / `#…`), không chỉ trên đích bí danh.
 */
import { renderHook, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { useAuthStore } from "@/lib/stores/auth.store"
import {
  choNhip,
  datNguoiTrongKho,
  mocCoMenu,
  mocMenuMayChu,
  mocMenuTheoVai,
  nguoiThu,
  taoWrapper,
} from "@/test/navigation-test-helpers"
import { chanRequestRo } from "@/test/review-sessions-msw"

import { useNavPathGate } from "./useNavPathGate"
import { useVisibleNavigation } from "./useVisibleNavigation"

chanRequestRo()

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: useAuthStore((s) => s.user) }),
}))
vi.mock("next/navigation", () => ({
  usePathname: () => "/settings",
  useRouter: () => ({ push: () => undefined, replace: () => undefined, back: () => undefined, refresh: () => undefined }),
}))

/** Lối đại diện: mục menu, lối có `?truy-vấn` (đích hiệu lực vẫn là mục menu), và hai trang tài khoản ngoài menu. */
const DUONG = ["/leads", "/finance/invoices?tab=overdue", "/settings", "/profile"] as const

function dungHook() {
  return renderHook(
    () => {
      const gate = useNavPathGate()
      const { permission } = useVisibleNavigation()
      return { gate, trangThai: permission.status }
    },
    { wrapper: taoWrapper() },
  )
}

beforeEach(() => {
  mocCoMenu()
  window.history.pushState({}, "", "/settings")
})

afterEach(() => {
  datNguoiTrongKho(null)
  window.history.pushState({}, "", "/")
})

describe("useNavPathGate — trạng thái quyền menu không phải ready ⇒ đóng MỌI lối", () => {
  it("403 PASSWORD_CHANGE_REQUIRED ⇒ password_change_required và cổng đóng với cả mục menu lẫn trang tài khoản", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    mocMenuMayChu({ kieu: "ma", ma: 403, than: { detail: { code: "PASSWORD_CHANGE_REQUIRED" } } })
    const { result } = dungHook()
    await waitFor(() => expect(result.current.trangThai).toBe("password_change_required"))
    await choNhip()
    for (const d of DUONG) expect(result.current.gate(d)).toBe(false)
  })

  it("403 trần (không mã) ⇒ error và cổng đóng y như vậy (hai trạng thái lỗi cùng một luật đóng)", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    mocMenuMayChu({ kieu: "ma", ma: 403 })
    const { result } = dungHook()
    await waitFor(() => expect(result.current.trangThai).toBe("error"))
    await choNhip()
    for (const d of DUONG) expect(result.current.gate(d)).toBe(false)
  })

  it("đối chứng: 200 đủ ⇒ ready và cổng mở với mục menu lẫn trang tài khoản (hai ca trên không xanh rỗng vì cổng luôn đóng)", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    mocMenuMayChu({ kieu: "ok" })
    const { result } = dungHook()
    await waitFor(() => expect(result.current.trangThai).toBe("ready"))
    for (const d of DUONG) expect(result.current.gate(d)).toBe(true)
  })
})

/**
 * F-L3b-10 — bí danh `/admin/quota-tables` → `/quota-tables` trỏ RA NGOÀI khu quản trị. Sau L3b Cán bộ là Thư ký Hội đồng có
 * `/quota-tables` (máy chủ trả) nhưng cổng vào trang (`proxy`) vẫn đẩy Cán bộ khỏi `/admin*` ⇒ lối tắt tới `/admin/quota-tables`
 * phải ĐÓNG. Biến thể phá M-10: bỏ `canRoleOpenPath` khỏi cổng (chỉ còn đích bí danh) ⇒ ca Cán bộ ĐỎ; bộ cũ xanh (chưa có ca Thư ký).
 */
describe("F-L3b-10 — cổng lối tắt xét cả ĐƯỜNG GỐC, không chỉ đích bí danh", () => {
  it("Cán bộ là Thư ký (máy chủ trả bản chụp Cán bộ + /quota-tables) ⇒ /quota-tables MỞ; /admin/quota-tables (kể cả có ?… / #…) ĐÓNG", async () => {
    datNguoiTrongKho(nguoiThu(5, "officer"))
    mocMenuTheoVai("officer", ["/quota-tables"])
    const { result } = dungHook()
    await waitFor(() => expect(result.current.trangThai).toBe("ready"))
    expect(result.current.gate("/quota-tables")).toBe(true)
    expect(result.current.gate("/admin/quota-tables")).toBe(false)
    expect(result.current.gate("/admin/quota-tables?nam=2026")).toBe(false)
    expect(result.current.gate("/admin/quota-tables#bang")).toBe(false)
  })

  it("Admin (bản chụp Admin có /quota-tables) ⇒ cả /quota-tables lẫn /admin/quota-tables MỞ", async () => {
    datNguoiTrongKho(nguoiThu(6, "admin"))
    mocMenuTheoVai("admin")
    const { result } = dungHook()
    await waitFor(() => expect(result.current.trangThai).toBe("ready"))
    expect(result.current.gate("/quota-tables")).toBe(true)
    expect(result.current.gate("/admin/quota-tables")).toBe(true)
  })

  it("đối chứng: Quản lý là Thư ký ⇒ cả hai MỞ (khu quản trị mở cho Quản lý); Quản lý KHÔNG là Thư ký ⇒ cả hai ĐÓNG (máy chủ quyết)", async () => {
    datNguoiTrongKho(nguoiThu(7, "manager"))
    mocMenuTheoVai("manager", ["/quota-tables"])
    const co = dungHook()
    await waitFor(() => expect(co.result.current.trangThai).toBe("ready"))
    expect(co.result.current.gate("/quota-tables")).toBe(true)
    expect(co.result.current.gate("/admin/quota-tables")).toBe(true)
    co.unmount()

    datNguoiTrongKho(nguoiThu(8, "manager"))
    mocMenuTheoVai("manager")
    const khong = dungHook()
    await waitFor(() => expect(khong.result.current.trangThai).toBe("ready"))
    expect(khong.result.current.gate("/quota-tables")).toBe(false)
    expect(khong.result.current.gate("/admin/quota-tables")).toBe(false)
  })
})
