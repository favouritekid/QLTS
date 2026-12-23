/**
 * S1 "lần xét theo danh sách" — câu GIỮ Ở GIAO DIỆN (hợp đồng S1 §7) và nhãn trình bày. Kết quả từng em, câu lý do, nhóm xử lý,
 * bước tiếp theo, băng `notice`, lý do không tải được: do MÁY CHỦ viết — tệp này không chép, không suy. Không `console.*`.
 */
import type { ReviewErrorView } from "./messages"
import type { ReviewOldDecision, ReviewScopeKind } from "@/lib/zod/review-sessions"

// ───────────────────────────── bốn câu cố định (hợp đồng §7, nguyên văn) ─────────────────────────────
export const LIST_NO_SEAT_NOTE = "Kết quả nháp chưa giữ chỗ. Hai danh sách có thể cùng thấy một chỗ còn trống."
export const LIST_NOT_ADMITTED_NOTE = "Đủ ở bước kiểm hồ sơ chưa phải trúng tuyển."
export const LIST_FREEZE_FIRST_NOTE =
  "Chốt danh sách và điểm sàn trước, rồi mới chọn. Đổi sau đó thì phải kiểm lại và chọn lại."
export const LIST_MEMBERS_EMPTY = "Chưa có hồ sơ. Bấm “Dán danh sách” để thêm."
/** Danh sách rỗng mà người xem không có nút "Dán danh sách". [ĐX] */
export const LIST_MEMBERS_EMPTY_READONLY = "Chưa có hồ sơ."

// ───────────────────────────── phạm vi + Quyết định cũ ─────────────────────────────
export const SCOPE_LABEL: Record<ReviewScopeKind, string> = { year: "Toàn năm", list: "Theo danh sách" }

/** `YYYY-MM-DD` ⇒ `dd/mm/yyyy` — cắt chuỗi, không qua `Date` (tránh lệch ngày theo múi giờ). */
export function formatDateOnly(isoDate: string): string {
  const [y, m, d] = isoDate.split("-")
  return `${d}/${m}/${y}`
}

export function oldDecisionLabel(decision: ReviewOldDecision): string {
  return `Số ${decision.number} ngày ${formatDateOnly(decision.signed_on)}`
}

export const OLD_DECISION_NONE = "Chưa gắn Quyết định cũ"
export const OLD_DECISION_PAIR_HINT = "Số và ngày Quyết định cũ phải cùng có hoặc cùng để trống."

// ───────────────────────────── lọc theo kết quả (nhãn hợp đồng §6) ─────────────────────────────
export const RESULT_FILTERS = [
  { value: "passed", label: "Đạt" },
  { value: "passed_with_warning", label: "Đạt, có cảnh báo" },
  { value: "action_needed", label: "Cần xử lý" },
  { value: "needs_decision", label: "Cần quyết" },
  { value: "incomplete", label: "Chưa đủ" },
  { value: "not_passed", label: "Không đạt" },
  { value: "withdrawn", label: "Đã rút" },
  { value: "not_checked", label: "Chưa kiểm" },
] as const

/** Bốn ô đếm bấm để lọc (phác thảo owner). */
export const COUNT_BOXES = [
  { value: "passed", label: "Đạt" },
  { value: "passed_with_warning", label: "Đạt, có cảnh báo" },
  { value: "action_needed", label: "Cần xử lý" },
  { value: "withdrawn", label: "Đã rút" },
] as const

/** Câu lỗi của một thao tác ghi trên danh sách (M5, M6, M7): 409 STALE ⇒ câu riêng; còn lại ⇒ câu chung của màn. [ĐX] */
export const MEMBER_STALE = "Lần xét vừa được sửa ở nơi khác — đã tải bản mới, xem lại rồi bấm lần nữa."
export const PREVIEW_STALE = "Lần xét vừa được sửa ở nơi khác — bấm \"Xem trước\" lại rồi xác nhận."
export function memberWriteErrorMessage(error: ReviewErrorView): string {
  return error.errorCode === "REVIEW_SESSION_STALE" ? MEMBER_STALE : error.message
}

export const ADD_DONE = "Đã thêm vào danh sách."
export const REMOVE_DONE = "Đã bỏ khỏi danh sách."
export const OLD_DECISION_DONE = "Đã lưu Quyết định cũ."

/** Lượt kiểm của lần xét `list` đã cũ so với danh sách / điểm sàn (cờ máy chủ `input_outdated`), ở trang lượt kiểm. [ĐX] */
export const RUN_INPUT_OUTDATED_BANNER =
  "Danh sách hoặc điểm sàn đã đổi sau lượt kiểm này — kết quả đang xem không còn đúng với danh sách hiện tại."
/** Máy chủ trả `can_view_runs = false`. [ĐX] */
export const RUNS_NOT_VIEWABLE = "Bạn không xem được lượt kiểm của lần xét này."
