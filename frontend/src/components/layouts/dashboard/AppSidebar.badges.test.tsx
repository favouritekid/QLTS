/**
 * L1 / L2 / H8 (kế hoạch menu + P2 §1.5, §3.4) — huy hiệu số của thanh bên gắn theo `href`, KHÔNG theo tên nhóm:
 *  - số thông báo chưa đọc ở "Thông báo của tôi" (`/notifications`);
 *  - số phiếu chờ duyệt ở "Thu học phí" (`/finance/invoices`, H8 — trước gắn vào `/finance/payments` đã rời menu nên chết);
 *  - số tài chính chỉ tải khi danh sách đã lọc có mục `/finance` (kế toán có; cán bộ không).
 * Ca "nhóm đổi tên tuỳ ý" đặt hai mục vào nhóm tên lạ — huy hiệu vẫn phải hiện (biến thể phá: so `group.title` ⇒ ĐỎ).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { render, screen } from "@testing-library/react"
import { Bell, Receipt, DollarSign } from "lucide-react"

import { useUIStore } from "@/lib/stores/ui.store"
import type { NavGroup } from "@/types/navigation"

import { AppSidebar } from "./AppSidebar"

const st = vi.hoisted(() => ({
  role: "officer" as string,
  custom: null as unknown,
  financeOptions: [] as Array<{ enabled?: boolean }>,
}))

vi.mock("next/navigation", () => ({ usePathname: () => "/leads", useRouter: () => ({ push: () => {} }) }))
vi.mock("@/hooks/useAppNavigation", async () => {
  const { navigationConfig } = await import("@/lib/config/navigation")
  const { filterNavigationByRole } = await import("@/lib/navigation/visibility")
  return {
    useAppNavigation: () => ({
      navigation: (st.custom as NavGroup[] | null) ?? filterNavigationByRole(navigationConfig.groups, st.role),
      role: st.role,
      // Lượt L2: người đã qua cổng hydrate — `useVisibleNavigation` đưa vào truy vấn quyền menu máy chủ.
      user: { id: 1, role: st.role },
      isActive: () => false,
    }),
  }
})
// Cờ máy chủ: giữ nguyên (ca này đo huy hiệu, không đo cờ).
vi.mock("@/hooks/useServerFlagNavigation", () => ({ useServerFlagNavigation: <T,>(n: T) => n }))
// Lượt L2 — quyền menu máy chủ: có người ⇒ `ready` với MỌI `href` của bản kê (bước 3 không thu hẹp gì); không người ⇒ `idle`
// như hook thật. Ca này đo huy hiệu, không đo bước 3 (có test riêng: `useNavigationPermissions.test.tsx`,
// `useVisibleNavigation.quyen-may-chu.test.tsx`).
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
vi.mock("@/hooks/useNotifications", () => ({ useNotifications: () => ({ data: { unread_count: 7 } }) }))
vi.mock("@/hooks/finance/useFinanceDashboard", () => ({
  useFinanceDashboard: (opts: { enabled?: boolean }) => {
    st.financeOptions.push(opts)
    return { data: opts.enabled ? { pending_payments_count: 3 } : undefined }
  },
}))
vi.mock("./NavUser", () => ({ NavUser: () => <div data-testid="nav-user" /> }))
vi.mock("./RecentPages", () => ({ RecentPages: () => null }))

/** Thẻ <a> của mục có nhãn `nhan`. */
const lienKet = (nhan: string) => screen.getByText(nhan).closest("a")

beforeEach(() => {
  st.role = "officer"
  st.custom = null
  st.financeOptions = []
  useUIStore.setState({ isSidebarCollapsed: false })
})
afterEach(() => {
  useUIStore.setState({ isSidebarCollapsed: true })
})

describe("AppSidebar — huy hiệu theo href", () => {
  it("cán bộ: số chưa đọc hiện ở 'Thông báo của tôi'; KHÔNG tải số tài chính", () => {
    render(<AppSidebar />)
    expect(lienKet("Thông báo của tôi")).toHaveTextContent("7")
    expect(st.financeOptions.length).toBeGreaterThan(0)
    expect(st.financeOptions.every((o) => o.enabled === false)).toBe(true)
  })

  it("kế toán: tải số tài chính; số phiếu chờ duyệt hiện ở 'Thu học phí' (H8)", () => {
    st.role = "accountant"
    render(<AppSidebar />)
    expect(st.financeOptions.some((o) => o.enabled === true)).toBe(true)
    expect(lienKet("Thu học phí")).toHaveTextContent("3")
    expect(lienKet("Thông báo của tôi")).toHaveTextContent("7")
  })

  it("nhóm đổi tên tuỳ ý: huy hiệu vẫn theo href (không theo tên nhóm)", () => {
    st.role = "accountant"
    st.custom = [
      {
        title: "Nhóm tên lạ",
        items: [
          { label: "Mục thông báo", href: "/notifications", icon: Bell, roles: [] },
          { label: "Mục tài chính", href: "/finance", icon: DollarSign, roles: [] },
          { label: "Mục thu tiền", href: "/finance/invoices", icon: Receipt, roles: [] },
        ],
      },
    ] satisfies NavGroup[]
    render(<AppSidebar />)
    expect(lienKet("Mục thông báo")).toHaveTextContent("7")
    expect(lienKet("Mục thu tiền")).toHaveTextContent("3")
    expect(st.financeOptions.some((o) => o.enabled === true)).toBe(true)
  })
})
