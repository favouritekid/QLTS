/**
 * GĐ2-C C2 — câu tiếng Việt cho ô chọn của Ban thư ký. Chỉ ÁNH XẠ mã máy chủ → câu; mã lạ ⇒ câu chung, không lộ chuỗi nội bộ.
 * Mã lý do: `app/services/admission_review_selection_service.py` (`reason_code`) + `REVIEW_SESSION_NOT_DRAFT` của GĐ2-B.
 * Câu MỚI — chờ owner duyệt (bàn giao C2 §câu chữ), TRỪ câu nào ghi rõ "owner duyệt nguyên văn" ở dưới.
 */
import { readApiError } from "@/lib/error-handler"
import type { SelectionKind, StaleReason } from "@/lib/zod/review-selections"

/** Nhãn sáu loại (owner C5: "Vẫn giữ" / "Loại khỏi lần này"; owner C6: "Chờ bổ sung"; ca biên B11, C3). */
export const SELECTION_KIND_LABEL: Record<SelectionKind, string> = {
  admit_over_major_quota: "Trúng vượt chỉ tiêu ngành",
  consider_next_choice: "Xét nguyện vọng kế",
  defer_supplement: "Chờ bổ sung",
  admit_without_ethnic_bonus: "Xét không cộng điểm dân tộc",
  exclude_this_session: "Loại khỏi lần này",
  keep_despite_inactive: "Vẫn giữ",
}

export const INACTIVE_FLAG_WARNING =
  "Ngành hoặc loại hình của nguyện vọng này đang ngừng — Ban thư ký phải chọn \"Vẫn giữ\" hoặc \"Loại khỏi lần này\"."
export const NOTE_REQUIRED_HINT = "Bắt buộc ghi lý do với \"Loại khỏi lần này\" và \"Chờ bổ sung\"."
export const STALE_BADGE = "Đã cũ — kết quả của hồ sơ đã đổi sau lần chọn này"
/**
 * R40 / Y4: nhãn "đã cũ" khi máy chủ báo lý do `rule_outdated` — kết quả mà lựa chọn dựa vào (hoặc lượt mới nhất)
 * tính theo luật xét cũ, dù kết quả của hồ sơ có thể chưa đổi. R45 (owner duyệt nguyên văn 28-11): GIỮ NGUYÊN câu này, không
 * sửa chữ nào (dấu gạch ngang là em dash U+2014); `ReviewSelectionPicker.test.tsx` khoá khớp TOÀN chuỗi.
 */
export const STALE_RULE_OUTDATED_BADGE = "Đã cũ — lần chọn này dựa trên kết quả tính theo luật xét cũ"

/** S1 — nhãn "đã cũ" khi máy chủ báo lý do `input_outdated`. [ĐX] */
export const STALE_INPUT_OUTDATED_BADGE = "Đã cũ — danh sách, điểm sàn hoặc bảng chỉ tiêu đã đổi sau lần chọn này"
/** S1 — nhãn "đã cũ" khi máy chủ báo lý do `session_cancelled`. [ĐX] */
export const STALE_SESSION_CANCELLED_BADGE = "Đã cũ — lần xét đã huỷ"
/** S1 — 409 `RUN_INPUT_OUTDATED` (câu theo hợp đồng S1 §5, bổ sung 3 §1). */
export const RUN_INPUT_OUTDATED_MESSAGE = "Danh sách, điểm sàn hoặc bảng chỉ tiêu đã đổi, chạy kiểm lại."

/** Mã lý do của máy chủ → nhãn. Mã lạ (không có ở đây) ⇒ nhãn chung `STALE_BADGE`. */
const STALE_REASON_BADGE: Record<StaleReason, string> = {
  row_changed: STALE_BADGE,
  rule_outdated: STALE_RULE_OUTDATED_BADGE,
  input_outdated: STALE_INPUT_OUTDATED_BADGE,
  session_cancelled: STALE_SESSION_CANCELLED_BADGE,
}

/**
 * Nhãn "đã cũ" cho một lựa chọn: MỘT nhãn cho MỖI lý do máy chủ báo (đúng thứ tự máy chủ trả). Máy chủ báo cũ mà không kèm lý do
 * nào đọc được ⇒ nhãn chung. Không cũ ⇒ rỗng. Giao diện không tự suy lý do.
 */
export function staleBadges(selection: { is_stale: boolean; stale_reasons: readonly string[] }): string[] {
  if (!selection.is_stale) return []
  const badges = selection.stale_reasons
    .map((r) =>
      Object.prototype.hasOwnProperty.call(STALE_REASON_BADGE, r) ? STALE_REASON_BADGE[r as StaleReason] : undefined,
    )
    .filter((b): b is string => b !== undefined)
  return badges.length > 0 ? badges : [STALE_BADGE]
}
/**
 * R20 / R24 (owner duyệt nguyên văn 27-11): kết quả của lần xét tính theo bộ luật cũ. MỘT câu cho cả 409
 * `SELECTION_RUN_RULE_OUTDATED` (`reason_code: selection_run_rule_outdated`) lẫn băng cảnh báo khi lượt có `rule_outdated`.
 */
export const RUN_RULE_OUTDATED_MESSAGE = "Kết quả của lần xét này được tính theo luật xét cũ — chạy kiểm hồ sơ lại rồi mới chọn."
/** Phần "chỉ nêu sự thật" của câu trên — băng cảnh báo cho người xem không có nút chạy kiểm. [ĐX] */
export const RUN_RULE_OUTDATED_FACT = "Kết quả của lần xét này được tính theo luật xét cũ."

const REASON_TEXT: Record<string, string> = {
  selection_reason_required: "Lựa chọn \"Loại khỏi lần này\" và \"Chờ bổ sung\" phải ghi lý do.",
  selection_kind_not_applicable: "Lựa chọn này không áp dụng cho hồ sơ ở kết quả hiện tại — tải lại kết quả rồi chọn lại.",
  selection_row_not_found: "Hồ sơ không có trong lượt kiểm hồ sơ mới nhất của lần xét này — tải lại kết quả.",
  selection_stale: "Kết quả của hồ sơ này đã đổi sau khi bạn mở (có lượt kiểm hồ sơ mới) — tải lại rồi chọn lại.",
  selection_changed: "Lựa chọn của hồ sơ này vừa được người khác đổi — tải lại rồi chọn lại.",
  selection_run_rule_outdated: RUN_RULE_OUTDATED_MESSAGE,
  review_session_not_draft: "Lần xét không còn ở trạng thái nháp — không ghi lựa chọn được nữa.",
  review_session_not_found: "Không tìm thấy lần xét.",
  run_input_outdated: RUN_INPUT_OUTDATED_MESSAGE,
  based_on_run_id_required: "Thiếu mã lượt kiểm đang xem — tải lại kết quả rồi chọn lại.",
}

export function describeReviewSelectionError(error: unknown): string {
  const e = readApiError(error)
  if (!e.hasResponse) return "Không kết nối được máy chủ — chưa rõ đã ghi hay chưa, hãy tải lại kết quả."
  if (e.frozen) return "Đang đóng băng tuyển sinh — tạm thời chưa ghi lựa chọn được."
  const reasonCode = typeof e.data?.reason_code === "string" ? e.data.reason_code : undefined
  if (e.errorCode === "RUN_INPUT_OUTDATED") return RUN_INPUT_OUTDATED_MESSAGE
  if (reasonCode && REASON_TEXT[reasonCode]) return REASON_TEXT[reasonCode]
  if (e.status === 404) return "Không tìm thấy (hoặc bạn không còn quyền Thư ký Hội đồng)."
  if (e.status === 422) return "Thông tin chưa hợp lệ — tải lại kết quả rồi chọn lại."
  return "Máy chủ gặp lỗi — thử lại sau."
}
