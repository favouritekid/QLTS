/**
 * Khoá TẦNG CHỦ của việc không để dữ liệu của người trước lọt sang người sau: `hooks/useAuth.ts` dọn TOÀN BỘ bộ nhớ đệm React
 * Query (`queryClient.clear()`) khi xác lập phiên mới (đăng nhập, đăng nhập MFA — ngay trước khi mở phiên) và khi bỏ phiên (đổi
 * mật khẩu buộc đăng xuất, phiên bị thay ở thiết bị khác, phiên hết hạn). Hàng đợi duyệt chéo mang họ tên / ngày sinh học sinh
 * nên dựa vào lớp này; khoá truy vấn theo mã người xem (`useCrossReview.ts`) chỉ là lớp PHỤ.
 *
 * Quét tĩnh (đọc mã, bỏ chú thích): gỡ một lệnh dọn thì ca này đỏ. Ca hành vi tương ứng nằm ở `useAuth.test.tsx` cho phần đăng
 * nhập; các lối bỏ phiên còn lại chỉ được khoá ở đây.
 */
import fs from "node:fs"
import path from "node:path"
import { describe, expect, it } from "vitest"

function maKhongChuThich(tep: string): string {
  return fs
    .readFileSync(path.resolve(__dirname, tep), "utf8")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|[^:])\/\/.*$/gm, "$1")
}

const MA = maKhongChuThich("useAuth.ts")

describe("useAuth — dọn bộ nhớ đệm khi đổi phiên (tầng chủ chống lộ dữ liệu giữa hai người)", () => {
  it("đăng nhập và đăng nhập MFA dọn bộ nhớ đệm qua onSessionCommitted (ngay trước khi mở phiên mới)", () => {
    expect(MA.match(/onSessionCommitted:\s*\(\)\s*=>\s*queryClient\.clear\(\)/g) ?? []).toHaveLength(2)
  })

  it("ba lối bỏ phiên (đổi mật khẩu, 409 phiên bị thay, phiên hết hạn) vẫn gọi queryClient.clear()", () => {
    // 5 lần tất cả: 2 ở onSessionCommitted (ca trên) + 3 lối bỏ phiên.
    expect(MA.match(/\bqueryClient\.clear\(\)/g) ?? []).toHaveLength(5)
    expect(MA.match(/^\s*queryClient\.clear\(\);?\s*$/gm) ?? []).toHaveLength(3)
  })
})
