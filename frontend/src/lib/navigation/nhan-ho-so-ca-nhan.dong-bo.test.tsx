/**
 * "Hồ sơ cá nhân" — gói menu lượt 4 (owner duyệt chữ 08-12, thay "Hồ Sơ"): tiêu đề trang `/profile` (`ProfileClient`), mục menu tài
 * khoản ở góc người dùng (`NavUser`) và nhãn ở `routes.ts` (breadcrumb, "Trang gần đây", Ctrl+K) cùng MỘT chữ, đọc từ MỘT nguồn.
 *
 * Dựng `ProfileClient` và `NavUser` THẬT. Giả lập: `useAuth` (không gọi mạng), `EditProfileForm` (biểu mẫu nặng, không thuộc ca), menu
 * thả xuống của `NavUser` (luôn mở — cùng cách `ProfileActionMenu.test.tsx`), `next/link` (chỉ cần thẻ <a>).
 *  - p1: tiêu đề trang (h1) = "Hồ sơ cá nhân";
 *  - p2: mục menu tài khoản = "Hồ sơ cá nhân", trỏ `/profile`;
 *  - p3: mắt xích cuối breadcrumb của `/profile` = "Hồ sơ cá nhân";
 *  - p4: MỘT nguồn — đổi nhãn ở `routes.ts` ⇒ tiêu đề trang VÀ mục menu đổi theo (không giữ bản chép chữ, kể cả chữ MỚI).
 *
 * Biến thể phá dự kiến: tiêu đề trang về "Hồ Sơ" ⇒ p1 ĐỎ; mục menu về "Hồ sơ" ⇒ p2 ĐỎ; nhãn `routes.ts` về "Hồ Sơ" ⇒ p1, p2, p3 ĐỎ;
 * tiêu đề / mục menu chép chữ MỚI thành chuỗi riêng ⇒ chỉ p4 ĐỎ.
 */
import type { ReactNode } from "react"
import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { ProfileClient } from "@/app/(dashboard)/profile/_components/ProfileClient"
import { NavUser } from "@/components/layouts/dashboard/NavUser"
import { getBreadcrumbs, routes } from "@/lib/navigation/routes"

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({
    user: { id: 1, username: "votest", full_name: "Vo Test", email: "votest@example.com", role: "officer", avatar_url: null },
    logout: () => {},
    isLoading: false,
  }),
}))
vi.mock("@/components/forms/EditProfileForm", () => ({ EditProfileForm: () => null }))
// Menu thả xuống luôn mở để đọc được các mục (Radix cần sự kiện con trỏ để mở). Chỉ thay lớp vỏ; chữ của mục là của `NavUser` thật.
vi.mock("@/components/ui/dropdown-menu", () => ({
  DropdownMenu: ({ children }: { children?: ReactNode }) => <>{children}</>,
  DropdownMenuTrigger: ({ children }: { children?: ReactNode }) => <>{children}</>,
  DropdownMenuContent: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  DropdownMenuItem: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  DropdownMenuLabel: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  DropdownMenuSeparator: () => <hr />,
}))
// `next/link` cần router context của App Router; ở đây chỉ cần đúng thẻ <a>.
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children?: ReactNode; className?: string }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}))

const NHAN = "Hồ sơ cá nhân" // chữ owner duyệt, viết tay (không đọc từ `routes.ts` để không tự đúng với chính mình)

describe("Hồ sơ cá nhân — tiêu đề trang, menu tài khoản và routes.ts cùng chữ", () => {
  it("p1 tiêu đề trang /profile (h1) là 'Hồ sơ cá nhân'", () => {
    render(<ProfileClient />)
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(NHAN)
  })

  it("p2 mục menu tài khoản ở góc người dùng là 'Hồ sơ cá nhân' và trỏ /profile", () => {
    render(<NavUser isCollapsed={false} />)
    expect(screen.getByRole("link", { name: NHAN }).getAttribute("href")).toBe("/profile")
  })

  it("p3 breadcrumb của /profile: mắt xích cuối là 'Hồ sơ cá nhân' (sau 'Bảng điều khiển')", () => {
    expect(getBreadcrumbs("/profile").map((c) => [c.path, c.label])).toEqual([
      ["/dashboard", "Bảng điều khiển"],
      ["/profile", NHAN],
    ])
  })

  it("p4 MỘT nguồn: đổi nhãn ở routes.ts ⇒ tiêu đề trang VÀ mục menu đổi theo", () => {
    const cauHinh = routes.profile
    const nhanGoc = cauHinh.label
    cauHinh.label = "Nhãn thử một nguồn"
    try {
      const { unmount } = render(<ProfileClient />)
      expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Nhãn thử một nguồn")
      unmount()
      render(<NavUser isCollapsed={false} />)
      expect(screen.getByRole("link", { name: "Nhãn thử một nguồn" }).getAttribute("href")).toBe("/profile")
    } finally {
      cauHinh.label = nhanGoc
    }
    expect(routes.profile.label).toBe(NHAN) // đã khôi phục: không để nhãn thử rò sang ca sau
  })
})
