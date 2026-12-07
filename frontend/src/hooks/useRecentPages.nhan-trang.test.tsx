/**
 * Gói "nhãn Settings" (07-12, sửa theo Codex K4 08-12) — nhãn của "Trang gần đây" (và Ctrl+K, vì ô tìm nhanh đọc danh sách của CHÍNH
 * hook này): nhãn mục menu (`findNavLabel`) rồi nhãn khai báo ở `routes.ts` CHỈ cho route KHÔNG tham số khớp nguyên văn
 * (`getExactRouteConfig`), rồi mới tới nhánh dự phòng viết hoa đoạn đường. `/settings` là trang tài khoản NGOÀI danh mục menu nên trước
 * đây hiện "Settings" trong khi breadcrumb ghi "Cài đặt tài khoản". Nhãn phải đúng ở CẢ HAI chiều: lúc GHI mục mới (kiểm bản lưu trong
 * `localStorage`, không chỉ danh sách trả ra — vì danh sách trả ra còn qua bước tính lại lúc ĐỌC) và lúc ĐỌC mục cũ người dùng đã có
 * (lưu "Settings").
 *
 * Trang chi tiết có tham số (`/leads/12`, `/leads/15`) KHÔNG lấy nhãn tĩnh "Chi tiết lead" của route động (owner chọn cách (1), 08-12):
 * nhãn tĩnh cho mọi hồ sơ ⇒ "Gần đây" nhiều dòng giống hệt, còn Ctrl+K (`value={item.label}`, cmdk gộp các mục cùng `value`) có thể mở
 * nhầm hồ sơ. Chúng giữ hành vi của `0247c1b3`: ghi bằng nhánh viết hoa đoạn đường cuối ("12", "15"), đọc giữ nhãn đã lưu.
 *
 * Biến thể phá dự kiến: bỏ tra `routes.ts` ⇒ d1, d2 ĐỎ; áp nhãn routes.ts cả cho đường có tham số ⇒ b, c, d4 (ghi), d5 (đọc) + khoá
 * `getExactRouteConfig` ĐỎ; khớp tiền tố thay vì nguyên văn ⇒ d4, d5 ĐỎ; chỉ sửa lúc ghi ⇒ d2 ĐỎ; chỉ sửa lúc đọc ⇒ d1 (bản lưu) ĐỎ.
 */
import { renderHook, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { getBreadcrumbs, getExactRouteConfig, getRouteConfig } from "@/lib/navigation/routes"
import { findNavLabel } from "@/lib/navigation/visibility"
import { mocCoMenu, mocMenuMayChu, taoWrapper } from "@/test/navigation-test-helpers"
import { chanRequestRo } from "@/test/review-sessions-msw"

import { useRecentPages } from "./useRecentPages"

chanRequestRo()

const authState: { user: { id: number; username: string; role: string } | null } = { user: null }
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: authState.user }) }))
vi.mock("@/hooks/useSessionUser", async () => {
  const { useAuth } = await import("@/hooks/useAuth")
  return { useSessionUser: () => useAuth().user ?? null }
})
// Đường hiện tại do từng ca đặt (hook ghi nhận trang đang xem vào danh sách).
const trang = vi.hoisted(() => ({ pathname: "/dashboard" }))
vi.mock("next/navigation", () => ({ usePathname: () => trang.pathname, useRouter: () => ({ push: () => {} }) }))

const KHOA = "recent-pages"
const NHAN_CAI_DAT = "Cài đặt tài khoản"

const nguoi = { id: 1, username: "admintest", role: "admin" }

/** Bản lưu trong `localStorage` — thứ người dùng còn mang theo sang các lần đăng nhập sau. */
function docBanLuu(): Array<{ path: string; label: string }> {
  const raw = localStorage.getItem(KHOA)
  return raw ? (JSON.parse(raw) as { data: Array<{ path: string; label: string }> }).data : []
}

/** Người dùng cũ đã có sẵn các mục (phiên bản lưu 1), nhãn do bản mã CŨ ghi. */
function ganBanLuuCu(muc: Array<{ path: string; label: string }>): void {
  const now = Date.now()
  localStorage.setItem(
    KHOA,
    JSON.stringify({ version: 1, data: muc.map((m, i) => ({ ...m, timestamp: now - i * 1000, visits: 1 })) }),
  )
}

beforeEach(() => {
  localStorage.clear()
  trang.pathname = "/dashboard"
  authState.user = nguoi
  mocCoMenu()
  mocMenuMayChu({ kieu: "ok" })
})

afterEach(() => {
  authState.user = null
  localStorage.clear()
})

describe("nhãn 'Trang gần đây' — một nguồn với breadcrumb", () => {
  it("d1 GHI MỚI: vào /settings ⇒ nhãn 'Cài đặt tài khoản' (không phải 'Settings') cả ở danh sách trả ra lẫn ở bản lưu", async () => {
    trang.pathname = "/settings"
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(result.current.recentPages.map((p) => p.path)).toContain("/settings"))
    expect(result.current.recentPages.find((p) => p.path === "/settings")?.label).toBe(NHAN_CAI_DAT)
    // Bản lưu: kiểm riêng, vì danh sách trả ra còn được tính lại nhãn lúc đọc — bản chỉ sửa lúc đọc sẽ lọt nếu chỉ nhìn danh sách.
    expect(docBanLuu().find((p) => p.path === "/settings")?.label).toBe(NHAN_CAI_DAT)
  })

  it("d2 ĐỌC MỤC CŨ: người dùng cũ đã lưu 'Settings' ⇒ hiện 'Cài đặt tài khoản' (nhãn tính lại lúc đọc)", async () => {
    ganBanLuuCu([{ path: "/settings", label: "Settings" }])
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(result.current.recentPages.map((p) => p.path)).toEqual(["/settings"]))
    expect(result.current.recentPages[0].label).toBe(NHAN_CAI_DAT)
  })

  it("d3 đường KHÔNG có nhãn đã biết ⇒ giữ nhãn đã lưu (không bị ghi đè bằng nhánh viết hoa)", async () => {
    ganBanLuuCu([{ path: "/profile", label: "Hồ sơ của tôi" }])
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(result.current.recentPages.map((p) => p.path)).toEqual(["/profile"]))
    expect(result.current.recentPages[0].label).toBe("Hồ sơ của tôi")
  })

  it("e đường lạ (không mục menu, không có ở routes.ts) vẫn rơi về nhánh viết hoa đoạn đường cuối", async () => {
    trang.pathname = "/khong-co-trang-nay"
    renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(docBanLuu().map((p) => p.path)).toContain("/khong-co-trang-nay"))
    expect(docBanLuu().find((p) => p.path === "/khong-co-trang-nay")?.label).toBe("Khong Co Trang Nay")
  })

  it("mục menu vẫn lấy nhãn MENU (nguồn thứ nhất không bị routes.ts chen)", async () => {
    trang.pathname = "/leads/pipeline"
    renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(docBanLuu().map((p) => p.path)).toContain("/leads/pipeline"))
    const nhanMenu = findNavLabel("/leads/pipeline")
    expect(nhanMenu).not.toBeNull() // đối chứng: đây thật sự là mục menu (ca không xanh rỗng)
    expect(docBanLuu().find((p) => p.path === "/leads/pipeline")?.label).toBe(nhanMenu)
  })

  it("b trang chi tiết CÙNG LOẠI (/leads/12, /leads/15) ⇒ hai nhãn KHÁC nhau như bản 0247c1b3 ('12', '15'), không phải nhãn tĩnh 'Chi tiết lead' của breadcrumb — cả bản lưu lẫn danh sách trả ra", async () => {
    trang.pathname = "/leads/12"
    const { result, rerender } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(docBanLuu().map((p) => p.path)).toContain("/leads/12"))
    trang.pathname = "/leads/15"
    rerender()
    await waitFor(() => expect(docBanLuu().map((p) => p.path)).toContain("/leads/15"))
    // Đối chứng (ca không xanh rỗng): breadcrumb của chính hai đường này VẪN là nhãn tĩnh — "Gần đây" cố ý khác nó.
    const mat = getBreadcrumbs("/leads/12")
    expect(mat[mat.length - 1].label).toBe("Chi tiết lead")
    const nhanBanLuu = (duong: string) => docBanLuu().find((p) => p.path === duong)?.label
    expect(nhanBanLuu("/leads/12")).toBe("12")
    expect(nhanBanLuu("/leads/15")).toBe("15")
    // Danh sách trả ra (qua bước tính lại nhãn lúc ĐỌC) cũng phải giữ hai nhãn khác nhau.
    await waitFor(() => expect(result.current.recentPages.map((p) => p.path)).toEqual(expect.arrayContaining(["/leads/12", "/leads/15"])))
    const nhanTraRa = (duong: string) => result.current.recentPages.find((p) => p.path === duong)?.label
    expect(nhanTraRa("/leads/12")).toBe("12")
    expect(nhanTraRa("/leads/15")).toBe("15")
  })

  it("c ĐỌC mục chi tiết đã lưu từ bản trước ⇒ giữ NGUYÊN nhãn đã lưu (không tính lại bằng nhãn tĩnh của route động)", async () => {
    ganBanLuuCu([
      { path: "/leads/12", label: "12" },
      { path: "/leads/15", label: "nhãn tuỳ ý đã lưu" },
    ])
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(result.current.recentPages.map((p) => p.path)).toEqual(["/leads/12", "/leads/15"]))
    expect(result.current.recentPages.map((p) => p.label)).toEqual(["12", "nhãn tuỳ ý đã lưu"])
  })

  it("d4 GHI MỚI đường nằm DƯỚI trang cố định (/settings/security) ⇒ nhánh viết hoa ('Security'), không lấy nhãn của /settings (khớp nguyên văn, không khớp tiền tố)", async () => {
    trang.pathname = "/settings/security"
    renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(docBanLuu().map((p) => p.path)).toContain("/settings/security"))
    expect(docBanLuu().find((p) => p.path === "/settings/security")?.label).toBe("Security")
  })

  it("d5 ĐỌC mục đã lưu của đường nằm DƯỚI trang cố định (/settings/security) ⇒ giữ nhãn đã lưu, không bị đổi thành nhãn của /settings", async () => {
    ganBanLuuCu([{ path: "/settings/security", label: "Bảo mật tuỳ ý" }])
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(result.current.recentPages.map((p) => p.path)).toEqual(["/settings/security"]))
    expect(result.current.recentPages[0].label).toBe("Bảo mật tuỳ ý")
  })
})

describe("getExactRouteConfig — route KHÔNG tham số, khớp nguyên văn (nguồn nhãn thứ hai của 'Gần đây')", () => {
  it("/settings ⇒ route cố định 'Cài đặt tài khoản'", () => {
    expect(getExactRouteConfig("/settings")?.label).toBe(NHAN_CAI_DAT)
  })

  it.each(["/leads/12", "/leads/[id]", "/finance/fees/9", "/settings/security", "/settings/"])(
    "%s ⇒ null (không phải route cố định: tham số, đoạn dưới, hay dấu / cuối)",
    (duong) => {
      expect(getExactRouteConfig(duong)).toBeNull()
    },
  )

  it("getRouteConfig (breadcrumb) VẪN khớp route động: /leads/12 ⇒ 'Chi tiết lead' — chỉ 'Gần đây' đổi, breadcrumb không", () => {
    expect(getRouteConfig("/leads/12")?.label).toBe("Chi tiết lead")
  })
})
