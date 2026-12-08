/**
 * Gói "nhãn Settings" (07-12, sửa theo Codex K4 08-12) — nhãn của "Trang gần đây" (và Ctrl+K, vì ô tìm nhanh đọc danh sách của CHÍNH
 * hook này): nhãn mục menu (`findNavLabel`) rồi nhãn khai báo ở `routes.ts` CHỈ cho route KHÔNG tham số khớp nguyên văn
 * (`getExactRouteConfig`), rồi mới tới nhánh dự phòng viết hoa đoạn đường. `/settings` là trang tài khoản NGOÀI danh mục menu nên trước
 * đây hiện "Settings" trong khi breadcrumb ghi "Cài đặt tài khoản". Nhãn phải đúng ở CẢ HAI chiều: lúc GHI mục mới (kiểm bản lưu trong
 * `localStorage`, không chỉ danh sách trả ra — vì danh sách trả ra còn qua bước tính lại lúc ĐỌC) và lúc ĐỌC mục cũ người dùng đã có
 * (lưu "Settings").
 *
 * Trang chi tiết có tham số (`/leads/12`, `/leads/15`) KHÔNG lấy nhãn tĩnh "Chi tiết lead" của route động (owner chọn cách (1), 08-12):
 * nhãn tĩnh cho mọi hồ sơ ⇒ "Gần đây" nhiều dòng giống hệt, người dùng không phân biệt được (Ctrl+K nay định danh mục theo `item.id`,
 * không còn gộp mục cùng nhãn — ca riêng ở `CommandPalette.trung-nhan.test.tsx`). Chúng giữ hành vi của `0247c1b3`: ghi bằng nhánh viết
 * hoa đoạn đường cuối ("12", "15"), đọc giữ nhãn đã lưu.
 *
 * Bốn trang tài khoản (gói menu lượt 3 + 4, owner duyệt chữ 08-12): `/settings/security`, `/settings/mfa`, `/settings/notifications`,
 * `/profile` KHÔNG có mục menu nên trước đây "Gần đây" / Ctrl+K hiện "Security" / "Mfa" / "Notifications" / "Profile" (nhánh viết hoa)
 * và breadcrumb cũng tự sinh đúng các chữ ấy (riêng `/settings/notifications` ra "Thông báo", đoạn đường có bảng chữ riêng). Nay khai
 * ở `routes.ts` (MỘT nguồn): breadcrumb, mục mới ghi vào "Gần đây" và mục CŨ đã lưu chữ tiếng Anh đều ra chữ tiếng Việt.
 *
 * Biến thể phá dự kiến: bỏ tra `routes.ts` ⇒ d1, d2 + bốn trang (ghi / đọc) ĐỎ; áp nhãn routes.ts cả cho đường có tham số ⇒ b, c, d4 (ghi),
 * d5 (đọc) + khoá `getExactRouteConfig` ĐỎ; khớp tiền tố thay vì nguyên văn ⇒ d4, d5 ĐỎ; chỉ sửa lúc ghi ⇒ d2 + bốn trang (đọc) ĐỎ; chỉ sửa
 * lúc đọc ⇒ d1 (bản lưu) + bốn trang (ghi) ĐỎ; bỏ MỘT nhãn trang tài khoản ở routes.ts ⇒ ba ca (ghi, đọc, breadcrumb) của trang ấy ĐỎ; chép
 * nhãn sang bảng riêng ở hook ⇒ ca "MỘT nguồn" ĐỎ. Thẻ của thanh Cài đặt, tiêu đề trang hồ sơ và mục menu tài khoản có ca riêng
 * (`SettingsNav.nhan-dong-bo.test.tsx`, `nhan-ho-so-ca-nhan.dong-bo.test.tsx`).
 */
import { renderHook, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { getBreadcrumbs, getExactRouteConfig, getRouteConfig, routes } from "@/lib/navigation/routes"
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
    // `/profile` đã có nhãn ở routes.ts (gói lượt 3) nên không còn là đường "chưa biết". Dùng một đường dưới trang hồ sơ nhưng KHÔNG khai ở
    // đâu: vẫn qua bộ lọc hiển thị (`ACCOUNT_PATHS` tính cả trang con) — đường ngoài mọi mục menu và `ACCOUNT_PATHS` sẽ bị lọc bỏ trước khi tới nhãn.
    ganBanLuuCu([{ path: "/profile/trang-la", label: "nhãn đã lưu tuỳ ý" }])
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(result.current.recentPages.map((p) => p.path)).toEqual(["/profile/trang-la"]))
    expect(result.current.recentPages[0].label).toBe("nhãn đã lưu tuỳ ý")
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

  it("d4 GHI MỚI đường nằm DƯỚI trang cố định nhưng không khai ở đâu (/settings/trang-la) ⇒ nhánh viết hoa ('Trang La'), không lấy nhãn của /settings (khớp nguyên văn, không khớp tiền tố)", async () => {
    trang.pathname = "/settings/trang-la"
    renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(docBanLuu().map((p) => p.path)).toContain("/settings/trang-la"))
    expect(docBanLuu().find((p) => p.path === "/settings/trang-la")?.label).toBe("Trang La")
  })

  it("d5 ĐỌC mục đã lưu của đường nằm DƯỚI trang cố định nhưng không khai ở đâu (/settings/trang-la) ⇒ giữ nhãn đã lưu, không bị đổi thành nhãn của /settings", async () => {
    ganBanLuuCu([{ path: "/settings/trang-la", label: "nhãn tuỳ ý" }])
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(result.current.recentPages.map((p) => p.path)).toEqual(["/settings/trang-la"]))
    expect(result.current.recentPages[0].label).toBe("nhãn tuỳ ý")
  })
})

/**
 * Bốn trang tài khoản — [đường, nhãn CŨ do bản mã trước ghi (nhánh viết hoa), nhãn tiếng Việt mới, breadcrumb mong đợi]. Cả bốn chữ do
 * owner duyệt nguyên văn (08-12): "Bảo mật tài khoản", "Xác thực hai lớp", "Cài đặt thông báo", "Hồ sơ cá nhân".
 */
const BON_TRANG_TAI_KHOAN: Array<[duong: string, nhanCu: string, nhanMoi: string, matBanh: Array<[string, string]>]> = [
  [
    "/settings/security",
    "Security",
    "Bảo mật tài khoản",
    [["/dashboard", "Bảng điều khiển"], ["/settings", NHAN_CAI_DAT], ["/settings/security", "Bảo mật tài khoản"]],
  ],
  [
    "/settings/mfa",
    "Mfa",
    "Xác thực hai lớp",
    [["/dashboard", "Bảng điều khiển"], ["/settings", NHAN_CAI_DAT], ["/settings/mfa", "Xác thực hai lớp"]],
  ],
  [
    "/settings/notifications",
    "Notifications",
    "Cài đặt thông báo",
    [["/dashboard", "Bảng điều khiển"], ["/settings", NHAN_CAI_DAT], ["/settings/notifications", "Cài đặt thông báo"]],
  ],
  ["/profile", "Profile", "Hồ sơ cá nhân", [["/dashboard", "Bảng điều khiển"], ["/profile", "Hồ sơ cá nhân"]]],
]

describe("bốn trang tài khoản (/settings/security, /settings/mfa, /settings/notifications, /profile) — nhãn tiếng Việt, một nguồn routes.ts", () => {
  it.each(BON_TRANG_TAI_KHOAN)("g1 GHI MỚI: vào %s ⇒ bản lưu mang nhãn tiếng Việt (không phải chữ tiếng Anh viết hoa đoạn đường)", async (duong, nhanCu, nhanMoi) => {
    trang.pathname = duong
    renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(docBanLuu().map((p) => p.path)).toContain(duong))
    expect(docBanLuu().find((p) => p.path === duong)?.label).toBe(nhanMoi)
    expect(nhanMoi).not.toBe(nhanCu) // đối chứng: nhãn mới thật sự khác nhãn cũ (ca không xanh rỗng)
  })

  it.each(BON_TRANG_TAI_KHOAN)("g2 ĐỌC MỤC CŨ: %s đã lưu chữ tiếng Anh của bản trước ⇒ hiện chữ tiếng Việt (nhãn tính lại lúc đọc)", async (duong, nhanCu, nhanMoi) => {
    ganBanLuuCu([{ path: duong, label: nhanCu }])
    const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
    await waitFor(() => expect(result.current.recentPages.map((p) => p.path)).toEqual([duong]))
    expect(result.current.recentPages[0].label).toBe(nhanMoi)
  })

  it.each(BON_TRANG_TAI_KHOAN)("g3 BREADCRUMB của %s: mắt xích cuối mang nhãn tiếng Việt, chuỗi đường cha giữ nguyên", (duong, _nhanCu, _nhanMoi, matBanh) => {
    expect(getBreadcrumbs(duong).map((c) => [c.path, c.label])).toEqual(matBanh)
  })

  it("g4 MỘT nguồn: đổi nhãn ở routes.ts ⇒ breadcrumb VÀ bản lưu 'Gần đây' đổi theo (không có bản sao nhãn ở chỗ khác)", async () => {
    const cauHinh = routes.settingsMfa
    const nhanGoc = cauHinh.label
    cauHinh.label = "Nhãn thử một nguồn"
    try {
      const mat = getBreadcrumbs("/settings/mfa")
      expect(mat[mat.length - 1].label).toBe("Nhãn thử một nguồn")
      trang.pathname = "/settings/mfa"
      renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
      await waitFor(() => expect(docBanLuu().map((p) => p.path)).toContain("/settings/mfa"))
      expect(docBanLuu().find((p) => p.path === "/settings/mfa")?.label).toBe("Nhãn thử một nguồn")
    } finally {
      cauHinh.label = nhanGoc
    }
    expect(routes.settingsMfa.label).toBe("Xác thực hai lớp") // đã khôi phục: không để nhãn thử rò sang ca sau
  })
})

describe("getExactRouteConfig — route KHÔNG tham số, khớp nguyên văn (nguồn nhãn thứ hai của 'Gần đây')", () => {
  it("/settings ⇒ route cố định 'Cài đặt tài khoản'", () => {
    expect(getExactRouteConfig("/settings")?.label).toBe(NHAN_CAI_DAT)
  })

  it.each(["/leads/12", "/leads/[id]", "/finance/fees/9", "/settings/trang-la", "/settings/"])(
    "%s ⇒ null (không phải route cố định: tham số, đoạn dưới, hay dấu / cuối)",
    (duong) => {
      expect(getExactRouteConfig(duong)).toBeNull()
    },
  )

  it("getRouteConfig (breadcrumb) VẪN khớp route động: /leads/12 ⇒ 'Chi tiết lead' — chỉ 'Gần đây' đổi, breadcrumb không", () => {
    expect(getRouteConfig("/leads/12")?.label).toBe("Chi tiết lead")
  })
})
