/**
 * Thẻ của thanh Cài đặt (`SettingsNav`) — gói menu lượt 4 (owner duyệt chữ 08-12): thẻ ghi ĐÚNG nhãn của trang ở `routes.ts`
 * ("Bảo mật tài khoản", "Xác thực hai lớp", "Cài đặt thông báo") thay vì chữ riêng cũ ("Bảo mật", "Xác thực 2 lớp", "Thông báo"), và
 * thẻ + breadcrumb + "Trang gần đây" (cũng là Ctrl+K) của MỘT trang phải cùng chữ.
 *
 * Dựng `SettingsNav` + `useRecentPages` THẬT (cùng `routes.ts` thật), máy chủ giả MSW cho menu (như `useRecentPages.nhan-trang.test.tsx`).
 *  - t1: bốn thẻ đúng thứ tự, đúng chữ owner duyệt (viết tay), đúng đường;
 *  - t2: với từng trang: chữ thẻ = chữ mắt xích cuối của breadcrumb = nhãn "Gần đây" (cả danh sách trả ra lẫn bản lưu);
 *  - t3: MỘT nguồn — đổi nhãn ở `routes.ts` ⇒ thẻ đổi theo (thẻ không giữ bản chép chữ, kể cả bản chép chữ MỚI).
 *
 * Biến thể phá dự kiến: thẻ về chữ cũ ⇒ t1 + t2 ĐỎ; thẻ chép chữ MỚI thành chuỗi riêng (không đọc `routes.ts`) ⇒ chỉ t3 ĐỎ; bỏ nhãn
 * "Cài đặt thông báo" ở `routes.ts` ⇒ t1 + t2 (trang thông báo) + t3 (trang thông báo) ĐỎ; đổi thứ tự thẻ ⇒ t1 ĐỎ.
 */
import type { ReactNode } from "react"
import { render, renderHook, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { useRecentPages } from "@/hooks/useRecentPages"
import { getBreadcrumbs, routes } from "@/lib/navigation/routes"
import { mocCoMenu, mocMenuMayChu, taoWrapper } from "@/test/navigation-test-helpers"
import { chanRequestRo } from "@/test/review-sessions-msw"

import { SettingsNav } from "./SettingsNav"

chanRequestRo()

const authState: { user: { id: number; username: string; role: string } | null } = { user: null }
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: authState.user }) }))
vi.mock("@/hooks/useSessionUser", async () => {
  const { useAuth } = await import("@/hooks/useAuth")
  return { useSessionUser: () => useAuth().user ?? null }
})
// Đường hiện tại do từng ca đặt (hook "Gần đây" ghi nhận trang đang xem).
const trang = vi.hoisted(() => ({ pathname: "/settings" }))
vi.mock("next/navigation", () => ({ usePathname: () => trang.pathname, useRouter: () => ({ push: () => {} }) }))
// `next/link` cần router context của App Router; ở đây chỉ cần đúng thẻ <a>.
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children?: ReactNode; className?: string }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}))

const KHOA = "recent-pages"
const nguoi = { id: 1, username: "admintest", role: "admin" }

/** Bốn thẻ ĐÚNG THỨ TỰ — chữ viết tay theo quyết định owner (không đọc từ `routes.ts`, để không tự đúng với chính mình). */
const BON_THE: Array<[chu: string, duong: string]> = [
  ["Mật khẩu", "/settings"],
  ["Bảo mật tài khoản", "/settings/security"],
  ["Xác thực hai lớp", "/settings/mfa"],
  ["Cài đặt thông báo", "/settings/notifications"],
]

/** Ba thẻ lấy nhãn từ `routes.ts` — [đường, khoá ở `routes`, chữ owner duyệt]. */
const BA_THE_THEO_ROUTES: Array<[duong: string, khoa: string, chu: string]> = [
  ["/settings/security", "settingsSecurity", "Bảo mật tài khoản"],
  ["/settings/mfa", "settingsMfa", "Xác thực hai lớp"],
  ["/settings/notifications", "settingsNotifications", "Cài đặt thông báo"],
]

/** Bản lưu "Trang gần đây" trong `localStorage` — thứ người dùng còn mang theo sang các lần đăng nhập sau. */
function docBanLuu(): Array<{ path: string; label: string }> {
  const raw = localStorage.getItem(KHOA)
  return raw ? (JSON.parse(raw) as { data: Array<{ path: string; label: string }> }).data : []
}

/** Chữ của thẻ trỏ tới `duong`. */
function chuTheCua(duong: string): string | null | undefined {
  return screen.getAllByRole("link").find((a) => a.getAttribute("href") === duong)?.textContent
}

beforeEach(() => {
  localStorage.clear()
  trang.pathname = "/settings"
  authState.user = nguoi
  mocCoMenu()
  mocMenuMayChu({ kieu: "ok" })
})

afterEach(() => {
  authState.user = null
  localStorage.clear()
})

describe("thanh Cài đặt — thẻ cùng chữ với routes.ts (breadcrumb, 'Trang gần đây', Ctrl+K)", () => {
  it("t1 bốn thẻ đúng thứ tự, đúng chữ owner duyệt, đúng đường", () => {
    render(<SettingsNav />)
    const cacThe = screen.getAllByRole("link").map((a) => [a.textContent, a.getAttribute("href")])
    expect(cacThe).toEqual(BON_THE)
  })

  it.each(BA_THE_THEO_ROUTES)(
    "t2 %s: chữ thẻ = mắt xích cuối của breadcrumb = nhãn 'Trang gần đây' (danh sách trả ra lẫn bản lưu)",
    async (duong, _khoa, chu) => {
      render(<SettingsNav />)
      const chuThe = chuTheCua(duong)

      const matBanh = getBreadcrumbs(duong)
      const chuBreadcrumb = matBanh[matBanh.length - 1].label

      trang.pathname = duong
      const { result } = renderHook(() => useRecentPages(), { wrapper: taoWrapper() })
      await waitFor(() => expect(result.current.recentPages.map((p) => p.path)).toContain(duong))
      const chuGanDayTraRa = result.current.recentPages.find((p) => p.path === duong)?.label
      const chuGanDayDaLuu = docBanLuu().find((p) => p.path === duong)?.label

      // So với chữ owner duyệt VIẾT TAY (không với nhau): cả bốn nơi cùng sai một kiểu thì vẫn đỏ.
      expect([chuThe, chuBreadcrumb, chuGanDayTraRa, chuGanDayDaLuu]).toEqual([chu, chu, chu, chu])
    },
  )

  it.each(BA_THE_THEO_ROUTES)(
    "t3 %s — MỘT nguồn: đổi nhãn ở routes.ts ⇒ thẻ đổi theo (thẻ không giữ bản chép chữ)",
    (duong, khoa) => {
      const cauHinh = routes[khoa]
      const nhanGoc = cauHinh.label
      cauHinh.label = "Nhãn thử một nguồn"
      try {
        render(<SettingsNav />)
        expect(chuTheCua(duong)).toBe("Nhãn thử một nguồn")
      } finally {
        cauHinh.label = nhanGoc
      }
      expect(routes[khoa].label).not.toBe("Nhãn thử một nguồn") // đã khôi phục: không để nhãn thử rò sang ca sau
    },
  )
})
