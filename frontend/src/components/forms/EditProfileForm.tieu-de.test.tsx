/**
 * "Sửa hồ sơ cá nhân" — tiêu đề thẻ của biểu mẫu sửa hồ sơ trên trang `/profile` (gói menu lượt 5, owner duyệt chữ 08-12, thay
 * "Sửa Hồ Sơ"). Cùng họ chữ với tiêu đề trang / menu tài khoản "Hồ sơ cá nhân" (`nhan-ho-so-ca-nhan.dong-bo.test.tsx`), nhưng đây là
 * chữ GÕ TAY trong biểu mẫu (không đọc từ `routes.ts`) nên cần ca riêng: trang `/profile` giả lập `EditProfileForm` ở tệp kia.
 *
 * Dựng `EditProfileForm` THẬT; chỉ giả `useAuth` (không gọi mạng).
 *  - e1: tiêu đề thẻ = "Sửa hồ sơ cá nhân", không còn chữ cũ.
 *
 * Biến thể phá dự kiến: tiêu đề về "Sửa Hồ Sơ" ⇒ e1 ĐỎ.
 */
import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { EditProfileForm } from "./EditProfileForm"

const NGUOI_DUNG = vi.hoisted(() => ({
  id: 1,
  username: "votest",
  full_name: "Vo Test",
  email: "votest@example.com",
  phone_number: "",
  role: "officer",
  avatar_url: null,
}))

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: NGUOI_DUNG, updateProfile: () => {}, isUpdatingProfile: false }),
}))

describe("EditProfileForm — tiêu đề thẻ", () => {
  it("e1 tiêu đề thẻ là 'Sửa hồ sơ cá nhân' (không còn 'Sửa Hồ Sơ')", () => {
    render(<EditProfileForm />)
    expect(screen.getByText("Sửa hồ sơ cá nhân")).toBeInTheDocument()
    expect(screen.queryByText("Sửa Hồ Sơ")).toBeNull()
  })

  // Nợ 4 (Codex 08-12, gói dọn): nút lưu và câu mô tả dùng chữ thường như phần còn lại của biểu mẫu ("Lưu thay đổi", không "Lưu Thay Đổi").
  it("e2 nút lưu là 'Lưu thay đổi' và câu mô tả nhắc đúng chữ ấy (không còn 'Lưu Thay Đổi')", () => {
    render(<EditProfileForm />)
    expect(screen.getByRole("button", { name: "Lưu thay đổi" })).toBeInTheDocument()
    expect(screen.getByText(/khi bạn nhấn Lưu thay đổi\./)).toBeInTheDocument()
    expect(screen.queryByText("Lưu Thay Đổi")).toBeNull()
    expect(screen.queryByText(/Lưu Thay Đổi/)).toBeNull()
  })
})
