// @vitest-environment jsdom
/**
 * Kế hoạch menu + P2 §5.2 — thanh dưới di động của Cộng tác viên có ô "CTV" (`/ctv`, trang chính của vai này) đứng ĐẦU;
 * vai khác không có ô này. Lớp đường THẬT (`useAppNavigation` → `lib/navigation/visibility.ts`) trên cấu hình THẬT; máy chủ
 * (giả) trả ĐÚNG dòng bản chụp của vai (`src/test/menu-chup-may-chu.ts` — L3b: giao diện không còn luật vai theo mục).
 *
 * R126 (thu hẹp menu theo phiếu đọc production 03-12): ô di động đi theo cùng một chuỗi lọc ⇒ CTV chỉ còn "CTV" + "Tài khoản";
 * Kế toán mất ô Lead / Hồ sơ TS; vai "user" chỉ còn "Thông báo". Bảng ô theo vai viết TAY. Khối "bảng cấm" cũ thay bằng
 * F-L3b-9 (UI ⊆ máy chủ, mỗi dòng bản chụp).
 */
import { beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"

import { DONG_CHUP, hrefChup, vaiCuaDong } from "@/test/menu-chup-may-chu"

import { MobileBottomNav } from "./MobileBottomNav"

const st = vi.hoisted(() => ({ role: "collaborator" as string, dong: null as string | null }))

vi.mock("next/navigation", () => ({ usePathname: () => "/ctv" }))
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: { id: 1, username: "ctvtest", role: st.role } }) }))
// Codex L2 lượt 1 Q1: chuỗi lọc đọc người qua hook NHẸ `useSessionUser` (cùng luật `useAuth().user`, không còn gọi `useAuth`)
// ⇒ giả theo CHÍNH `useAuth` giả ở trên — một nguồn người cho tệp này.
vi.mock("@/hooks/useSessionUser", async () => {
  const { useAuth } = await import("@/hooks/useAuth")
  return { useSessionUser: () => useAuth().user ?? null }
})
vi.mock("@/hooks/useNotifications", () => ({ useNotifications: () => ({ data: { unread_count: 0 } }) }))
// Lượt L2 / L3b: thanh dưới đọc `useVisibleNavigation` (lớp đường → danh sách máy chủ). Lớp đường THẬT; danh sách máy chủ giả
// lập: có người ⇒ `ready` với ĐÚNG dòng bản chụp của vai (`st.dong` chọn dòng khác, vd. Quản lý chưa gán đơn vị); không người ⇒
// `idle` như hook thật. Tầng máy chủ thật có test riêng (`useNavigationPermissions.test.tsx`).
vi.mock("@/hooks/useNavigationPermissions", async () => {
  const { hrefChup } = await import("@/test/menu-chup-may-chu")
  return {
    useNavigationPermissions: (user: { role?: string | null } | null) => ({
      permission: user ? { status: "ready", hrefs: new Set(hrefChup(st.dong ?? String(user.role))) } : { status: "idle" },
      retry: () => {},
    }),
  }
})
vi.mock("@/lib/stores/ui.store", () => ({
  useUIStore: (selector: (s: unknown) => unknown) =>
    selector({ isSidebarCollapsed: true, requestCloseMobileOverlays: () => {} }),
}))

const o = () => screen.getAllByRole("link").map((a) => [a.getAttribute("href"), a.textContent])

describe("MobileBottomNav — ô CTV cho Cộng tác viên", () => {
  beforeEach(() => {
    st.dong = null
  })

  it("Cộng tác viên: ô đầu là 'CTV' → /ctv; cuối là 'Tài khoản'", () => {
    st.role = "collaborator"
    render(<MobileBottomNav />)
    const cac = o()
    expect(cac[0]).toEqual(["/ctv", "CTV"])
    expect(cac[cac.length - 1]).toEqual(["/profile", "Tài khoản"])
  })

  it("cán bộ: KHÔNG có ô /ctv", () => {
    st.role = "officer"
    render(<MobileBottomNav />)
    expect(o().map(([h]) => h)).not.toContain("/ctv")
  })
})

describe("MobileBottomNav — R126: ô theo vai sau khi thu hẹp menu", () => {
  const cacHref = () => screen.getAllByRole("link").map((a) => a.getAttribute("href"))

  beforeEach(() => {
    st.dong = null
  })

  // Bảng kỳ vọng VIẾT TAY: tối đa 4 ô đầu theo thứ tự ưu tiên (/dashboard/officer, /dashboard, /ctv, /leads, /admissions,
  // /finance, /notifications) mà vai ấy THẤY ở thanh bên, rồi "Tài khoản" (/profile) luôn ở cuối.
  it.each<[string, string[]]>([
    ["admin", ["/dashboard/officer", "/dashboard", "/leads", "/admissions", "/profile"]],
    // owner 05-12 (a): Quản lý không còn mục `/dashboard` ⇒ ô "Quản trị" biến mất, ô thứ tư lùi xuống `/finance` ("Tổng quan tài chính" — Quản lý thấy).
    ["manager", ["/dashboard/officer", "/leads", "/admissions", "/finance", "/profile"]],
    ["officer", ["/dashboard/officer", "/leads", "/admissions", "/notifications", "/profile"]], // không đổi
    ["accountant", ["/finance", "/notifications", "/profile"]], // R126 (cũ: /leads, /admissions, /finance, /notifications, /profile)
    ["collaborator", ["/ctv", "/profile"]], // R126 (cũ: /ctv, /leads, /admissions, /notifications, /profile)
    ["user", ["/notifications", "/profile"]], // R126 (cũ: /leads, /admissions, /notifications, /profile)
  ])("vai %s ⇒ các ô %j", (role, mongDoi) => {
    st.role = role
    render(<MobileBottomNav />)
    expect(cacHref()).toEqual(mongDoi)
  })

  it("Quản lý chưa gán đơn vị (dòng manager_no_unit) ⇒ cùng các ô như Quản lý", () => {
    st.role = "manager"
    st.dong = "manager_no_unit"
    render(<MobileBottomNav />)
    expect(cacHref()).toEqual(["/dashboard/officer", "/leads", "/admissions", "/finance", "/profile"])
  })
})

describe("MobileBottomNav — F-L3b-9: UI ⊆ máy chủ (thay khối bảng cấm R126)", () => {
  const cacHref = () => screen.getAllByRole("link").map((a) => a.getAttribute("href"))

  beforeEach(() => {
    st.dong = null
  })

  // "/profile" là ô tài khoản luôn có (không phải mục menu — ACCOUNT_PATHS), không thuộc danh sách máy chủ.
  it.each([...DONG_CHUP])("dòng %s: mọi ô (trừ 'Tài khoản') đều nằm trong danh sách máy chủ trả", (dong) => {
    st.role = vaiCuaDong(dong)
    st.dong = dong
    render(<MobileBottomNav />)
    const mayChu = hrefChup(dong)
    const cac = cacHref().filter((h) => h !== "/profile")
    expect(cac.length, `dòng ${dong} — phải có ít nhất một ô menu`).toBeGreaterThan(0)
    for (const href of cac) expect(mayChu, `dòng ${dong} — ô ${href}`).toContain(href)
  })
})
