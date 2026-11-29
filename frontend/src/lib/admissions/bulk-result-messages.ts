/**
 * Câu thông báo kết quả lô Phê duyệt / Từ chối / Giao hồ sơ — bảng câu chữ 5.4 / 5.5 (owner duyệt nguyên bảng 26-11, R2):
 *   "{n} hồ sơ chưa {động từ} được:" rồi mỗi hồ sơ một dòng "Hồ sơ #{mã}: {lý do}", tối đa 5 dòng, còn lại "và {k} hồ sơ khác";
 *   không hồ sơ nào được ⇒ tiêu đề "Không thể {động từ} hồ sơ nào" + CÙNG danh sách. Động từ: "phê duyệt" / "từ chối" /
 *   "phân công" (R13, owner 26-11 — lô giao hồ sơ dùng "phân công", thay "giao" của bảng 5.4).
 * Lý do = ĐÚNG câu máy chủ (`failed_items[].reason`, cùng câu nút thao tác từng hồ sơ) — giao diện không viết lại.
 * Nhiều dòng dùng "\n" — Toaster đã đặt `whitespace-pre-line` cho phần mô tả (`app/providers.tsx`).
 */
import type { BulkActionResponse, BulkFailedItem } from "@/lib/zod/admissions"

/** Động từ của ba lô (bảng 5.4; R13 owner 26-11: lô giao hồ sơ dùng chữ "phân công" ở MỌI chỗ). */
export type BulkActionVerb = "phê duyệt" | "từ chối" | "phân công"

/** Bảng 5.4: hiện tối đa 5 dòng. */
export const BULK_MAX_FAILED_LINES = 5

/** Bảng 5.5 — tiêu đề khi không hồ sơ nào được. */
export function bulkNoneSucceededTitle(verb: BulkActionVerb): string {
  return `Không thể ${verb} hồ sơ nào`
}

/** Bảng 5.4 — dòng đầu. */
export function bulkFailedHeader(verb: BulkActionVerb, count: number): string {
  return `${count} hồ sơ chưa ${verb} được:`
}

/** Bảng 5.4 — một dòng. */
export function bulkFailedLine(item: BulkFailedItem): string {
  return `Hồ sơ #${item.profile_id}: ${item.reason}`
}

/** Bảng 5.4 — phần còn lại. */
export function bulkFailedMore(rest: number): string {
  return `và ${rest} hồ sơ khác`
}

/** Danh sách 5.4 dạng nhiều dòng; `items` rỗng ⇒ `undefined`. */
export function bulkFailedDescription(verb: BulkActionVerb, items: readonly BulkFailedItem[]): string | undefined {
  if (items.length === 0) return undefined
  const shown = items.slice(0, BULK_MAX_FAILED_LINES)
  const lines = [bulkFailedHeader(verb, items.length), ...shown.map(bulkFailedLine)]
  if (items.length > shown.length) lines.push(bulkFailedMore(items.length - shown.length))
  return lines.join("\n")
}

/**
 * Thông báo cho MỘT kết quả lô. Máy chủ cũ chưa trả `failed_items` ⇒ giữ câu cũ ("{n} hồ sơ thất bại" / câu tóm tắt máy chủ)
 * thay vì tự ghép từ `errors` (khoá chuỗi).
 */
export function describeBulkResult(
  result: BulkActionResponse,
  verb: BulkActionVerb,
  successTitle: string,
): { kind: "success" | "error"; title: string; description: string | undefined } {
  const items = result.failed_items ?? []
  const list = bulkFailedDescription(verb, items)
  if (result.success_count > 0) {
    const legacy = result.failed_count > 0 ? `${result.failed_count} hồ sơ thất bại` : undefined
    return { kind: "success", title: successTitle, description: list ?? legacy }
  }
  return { kind: "error", title: bulkNoneSucceededTitle(verb), description: list ?? result.message }
}
