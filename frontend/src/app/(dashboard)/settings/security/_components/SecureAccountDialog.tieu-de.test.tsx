/**
 * `SecureAccountDialog` — tiêu đề hộp thoại xác nhận (owner 08-12-2026, quyết định 1 của gói dọn mã chết + nợ nhỏ).
 *
 * Dựng `SecureAccountDialog` THẬT ở trạng thái mở (không giả hộp thoại, không gọi mạng): tiêu đề là "Xác nhận bảo mật tài khoản", KHÔNG
 * còn tiêu đề "Bảo mật tài khoản" (trùng tên trang / thẻ Cài đặt), nút xác nhận "Bảo mật ngay" giữ nguyên.
 * Phần đọc mã nguồn của cả hai nơi dựng hộp thoại nằm ở `SecureAccountDialog.tieu-de.static.test.ts`.
 *
 * Biến thể phá dự kiến: tiêu đề về "Bảo mật tài khoản" ⇒ t1 ĐỎ (vế `queryByRole("heading", { name: "Bảo mật tài khoản" })` khác null và vế
 * chữ mới không còn); đổi chữ nút "Bảo mật ngay" ⇒ t1 ĐỎ.
 */
import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { SecureAccountDialog } from "./SecureAccountDialog"

describe("SecureAccountDialog — tiêu đề", () => {
  it("t1 tiêu đề là 'Xác nhận bảo mật tài khoản' (không trùng tên trang), nút 'Bảo mật ngay' giữ nguyên", () => {
    render(<SecureAccountDialog open onOpenChange={vi.fn()} onConfirm={vi.fn()} isPending={false} />)
    expect(screen.getByRole("heading", { name: "Xác nhận bảo mật tài khoản" })).toBeInTheDocument()
    expect(screen.queryByRole("heading", { name: "Bảo mật tài khoản" })).toBeNull()
    expect(screen.getByRole("button", { name: "Bảo mật ngay" })).toBeInTheDocument()
  })
})
