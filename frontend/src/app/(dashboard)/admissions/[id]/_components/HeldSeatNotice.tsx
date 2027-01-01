// src/app/(dashboard)/admissions/[id]/_components/HeldSeatNotice.tsx
import type { HeldByReviewSession } from "@/lib/zod/admissions"

/**
 * Em đang giữ chỗ ở một lần xét đã khoá. Trang hồ sơ lúc ấy ẩn gần hết nút (cờ của máy chủ) ⇒ nói rõ vì sao và phải làm gì trước.
 * Máy chủ tính; `null` / vắng ⇒ không hiện. Không gắn liên kết: phần lớn cán bộ không mở được trang lần xét.
 */
export function HeldSeatNotice({ heldBy }: { heldBy: HeldByReviewSession | null | undefined }) {
  if (!heldBy) return null
  return (
    <section
      className="mb-4 rounded-lg border border-warning-300 bg-warning-50 p-4 text-sm"
      data-testid="dang-giu-cho"
      aria-label="Đang giữ chỗ ở lần xét"
    >
      <p className="font-semibold">
        Đang giữ chỗ ở lần xét số {heldBy.seq_no} năm {heldBy.academic_year}
      </p>
      <p className="mt-1 text-muted-foreground">
        Lần xét ấy đã khoá. Rút hồ sơ vẫn làm được; muốn sửa hay đổi trạng thái khác thì mở khoá lần xét ấy trước.
      </p>
    </section>
  )
}
