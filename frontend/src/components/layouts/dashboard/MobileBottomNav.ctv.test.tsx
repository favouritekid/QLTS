// @vitest-environment jsdom
/**
 * Kế hoạch menu + P2 §5.2 — thanh dưới di động của Cộng tác viên có ô "CTV" (`/ctv`, trang chính của vai này) đứng ĐẦU;
 * vai khác không có ô này. Lọc vai THẬT (`useAppNavigation` → `lib/navigation/visibility.ts`) trên cấu hình THẬT.
 *
 * R126 (thu hẹp menu theo phiếu đọc production 03-12): ô di động đi theo cùng một bộ lọc ⇒ CTV chỉ còn "CTV" + "Tài khoản";
 * Kế toán mất ô Lead / Hồ sơ TS; vai "user" chỉ còn "Thông báo". Bảng ô theo vai viết TAY; bảng cấm dùng chung
 * (`src/test/muc-bi-cam-theo-vai.ts`).
 */
import { describe, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"

import { MUC_BI_CAM_THEO_VAI, VAI_CO_MUC_BI_CAM } from "@/test/muc-bi-cam-theo-vai"

import { MobileBottomNav } from "./MobileBottomNav"

const st = vi.hoisted(() => ({ role: "collaborator" as string }))

vi.mock("next/navigation", () => ({ usePathname: () => "/ctv" }))
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: { id: 1, username: "ctvtest", role: st.role } }) }))
// Codex L2 lượt 1 Q1: chuỗi lọc đọc người qua hook NHẸ `useSessionUser` (cùng luật `useAuth().user`, không còn gọi `useAuth`)
// ⇒ giả theo CHÍNH `useAuth` giả ở trên — một nguồn người cho tệp này.
vi.mock("@/hooks/useSessionUser", async () => {
  const { useAuth } = await import("@/hooks/useAuth")
  return { useSessionUser: () => useAuth().user ?? null }
})
vi.mock("@/hooks/useNotifications", () => ({ useNotifications: () => ({ data: { unread_count: 0 } }) }))
// Lượt L2: thanh dưới đọc `useVisibleNavigation` (vai → cờ → quyền máy chủ). Tệp này đo bước lọc VAI (thật) ⇒ bước cờ giữ
// nguyên (không ô nào của thanh dưới mang cờ máy chủ) và bước 3 giả lập: có người ⇒ `ready` với MỌI `href` của bản kê; không
// người ⇒ `idle` như hook thật. Hai bước sau có test riêng (`useServerFlagNavigation.test.tsx`, `useNavigationPermissions.test.tsx`).
vi.mock("@/hooks/useServerFlagNavigation", () => ({ useServerFlagNavigation: <T,>(n: T) => n }))
vi.mock("@/hooks/useNavigationPermissions", async () => {
  const { navigationConfig } = await import("@/lib/config/navigation")
  const { flattenNavigation } = await import("@/lib/navigation/visibility")
  const hrefs: ReadonlySet<string> = new Set(flattenNavigation(navigationConfig.groups).map((i) => i.href))
  return {
    useNavigationPermissions: (user: unknown) => ({
      permission: user ? { status: "ready", hrefs } : { status: "idle" },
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

  it.each(VAI_CO_MUC_BI_CAM)("vai %s: không ô nào trỏ tới mục trong bảng cấm", (role) => {
    st.role = role
    render(<MobileBottomNav />)
    const cam = MUC_BI_CAM_THEO_VAI[role].map((m) => m.href)
    for (const href of cacHref()) expect(cam, `vai ${role} — ô ${href}`).not.toContain(href)
  })
})
