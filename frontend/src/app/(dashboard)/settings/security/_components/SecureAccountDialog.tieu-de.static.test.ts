/**
 * Khoá TĨNH — tiêu đề hộp thoại xác nhận "Bảo mật tài khoản" (owner 08-12-2026, quyết định 1 của gói dọn mã chết + nợ nhỏ).
 *
 * Vì sao: hộp thoại hiện khi bấm "Không phải tôi" / "Bảo mật ngay" (thu hồi mọi phiên, xoá thiết bị tin cậy, buộc đăng nhập lại). Tiêu đề cũ
 * "Bảo mật tài khoản" TRÙNG tên trang / thẻ "Bảo mật tài khoản" của thanh Cài đặt (`lib/navigation/routes.ts`) — người dùng đọc hộp thoại
 * như một trang khác thay vì một bước XÁC NHẬN hành động không hoàn lại được. Chữ mới: "Xác nhận bảo mật tài khoản" (nút "Bảo mật ngay" giữ).
 *
 * Hộp thoại này được dựng ở HAI nơi (chép tay, không dùng chung một thành phần):
 *  - `settings/security/_components/SecureAccountDialog.tsx` (trang Bảo mật);
 *  - `settings/login-history/_components/LoginHistoryClient.tsx` (trang Lịch sử đăng nhập — hộp thoại dựng thẳng trong tệp).
 * Hai nơi phải cùng chữ (CLAUDE.md §6: vá một nhánh thì còn nhánh kia) ⇒ mỗi tệp một ca: có `<DialogTitle>` chữ mới, và KHÔNG còn
 * `<DialogTitle>` nào mang đúng chữ cũ (tên trang).
 *
 * KHÔNG đổi tên trang Cài đặt "Bảo mật tài khoản" (`routes.ts`) — ca ở `useRecentPages.nhan-trang.test.tsx` / `SettingsNav.nhan-dong-bo.test.tsx`
 * vẫn khoá chữ ấy cho thẻ điều hướng.
 *
 * Ca dựng thật (jsdom) của `SecureAccountDialog` nằm ở `SecureAccountDialog.tieu-de.test.tsx`; tệp này chỉ đọc mã nguồn nên phủ được cả
 * `LoginHistoryClient.tsx` (cả trang, không dựng nổi gọn).
 *
 * Biến thể phá dự kiến: một trong hai tệp về `<DialogTitle>Bảo mật tài khoản</DialogTitle>` ⇒ ca của đúng tệp ấy ĐỎ; đổi sang chữ khác
 * (không phải chữ mới) ⇒ ca của tệp ấy ĐỎ (vế "có chữ mới").
 */
import fs from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

const TIEU_DE_MOI = "Xác nhận bảo mật tài khoản"
const TIEU_DE_CU_TRUNG_TEN_TRANG = "Bảo mật tài khoản"

const HOP_THOAI: Array<[string, string]> = [
  ["settings/security/_components/SecureAccountDialog.tsx", path.join(__dirname, "SecureAccountDialog.tsx")],
  ["settings/login-history/_components/LoginHistoryClient.tsx", path.join(__dirname, "../../login-history/_components/LoginHistoryClient.tsx")],
]

/** Chữ bên trong mọi thẻ `<DialogTitle>…</DialogTitle>` của tệp (chỉ chữ trần một dòng — đúng cách cả hai tệp đang viết). */
function cacTieuDe(ma: string): string[] {
  return [...ma.matchAll(/<DialogTitle>([^<]*)<\/DialogTitle>/g)].map((m) => m[1].trim())
}

describe("tiêu đề hộp thoại xác nhận bảo mật tài khoản — hai nơi cùng chữ", () => {
  it.each(HOP_THOAI)("%s: có <DialogTitle> 'Xác nhận bảo mật tài khoản', không còn <DialogTitle> trùng tên trang", (_ten, tep) => {
    const tieuDe = cacTieuDe(fs.readFileSync(tep, "utf8"))
    expect(tieuDe).toContain(TIEU_DE_MOI)
    expect(tieuDe).not.toContain(TIEU_DE_CU_TRUNG_TEN_TRANG)
  })
})
