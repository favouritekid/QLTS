// @vitest-environment jsdom
/**
 * Kế hoạch menu + P2 §5.2 — thanh dưới di động của Cộng tác viên có ô "CTV" (`/ctv`, trang chính của vai này) đứng ĐẦU;
 * vai khác không có ô này. Lọc vai THẬT (`useAppNavigation` → `lib/navigation/visibility.ts`) trên cấu hình THẬT.
 */
import { describe, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"

import { MobileBottomNav } from "./MobileBottomNav"

const st = vi.hoisted(() => ({ role: "collaborator" as string }))

vi.mock("next/navigation", () => ({ usePathname: () => "/ctv" }))
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: { id: 1, username: "ctvtest", role: st.role } }) }))
vi.mock("@/hooks/useNotifications", () => ({ useNotifications: () => ({ data: { unread_count: 0 } }) }))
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
