/**
 * GĐ2-C C2, S2 — câu tiếng Việt cho lựa chọn của Ban thư ký và điều chỉnh của Admin. Chỉ ÁNH XẠ mã máy chủ → câu; mã lạ ⇒ câu chung, không lộ chuỗi nội bộ.
 * Mã lý do: `app/services/admission_review_selection_service.py` (`reason_code`) + `REVIEW_SESSION_NOT_DRAFT` của GĐ2-B.
 * Câu MỚI — chờ owner duyệt (bàn giao C2 §câu chữ), TRỪ câu nào ghi rõ "owner duyệt nguyên văn" ở dưới.
 */
import { readApiError } from "@/lib/error-handler"
import type { DecisionSource, SeatLimit, SeatTie } from "@/lib/zod/review-decision"
import type { SelectionKindRead, SelectionQuestion, StaleReason } from "@/lib/zod/review-selections"

/**
 * Nhãn của một lựa chọn ĐÃ GHI (owner C5: "Vẫn giữ" / "Loại khỏi lần này"; owner C6: "Chờ bổ sung"; ca biên B11, C3). Nhãn trên NÚT chọn
 * thì theo máy chủ (`options[].label`): em bằng điểm ở chỗ cuối thấy "Cho trúng", không phải "Trúng vượt chỉ tiêu ngành".
 */
export const SELECTION_KIND_LABEL: Record<SelectionKindRead, string> = {
  admit_over_major_quota: "Trúng vượt chỉ tiêu ngành",
  consider_next_choice: "Xét nguyện vọng kế",
  defer_supplement: "Chờ bổ sung",
  admit_without_ethnic_bonus: "Xét không cộng điểm dân tộc",
  exclude_this_session: "Loại khỏi lần này",
  keep_despite_inactive: "Vẫn giữ",
  admin_add: "Admin cho vào",
  admin_remove: "Admin loại ra",
  clear_seat: "Bỏ lựa chọn",
  clear_ethnic: "Bỏ lựa chọn",
  clear_inactive: "Bỏ lựa chọn",
  clear_exclude: "Bỏ lựa chọn",
  clear_admin: "Bỏ điều chỉnh",
}

/** Tên ngắn của câu hỏi, dùng khi không có câu đầy đủ của máy chủ (`questions[].text`). */
export const QUESTION_LABEL: Record<SelectionQuestion, string> = {
  seat: "Chỗ còn lại",
  ethnic: "Ưu tiên dân tộc",
  inactive: "Ngành hoặc loại hình đang ngừng",
  exclude: "Loại khỏi lần này",
  admin: "Admin điều chỉnh",
}

const DECISION_SOURCE_LABEL: Record<DecisionSource, string> = {
  machine: "Theo kết quả kiểm",
  secretary: "Ban thư ký quyết",
  admin: "Admin điều chỉnh",
}
/** Ai quyết kết quả cuối; chưa có kết quả hoặc mã lạ ⇒ `null` (không hiện gì). */
export function decisionSourceLabel(source: string | null): string | null {
  return (source !== null && (DECISION_SOURCE_LABEL as Record<string, string | undefined>)[source]) || null
}

const SEAT_LIMIT_NAME: Record<SeatLimit, string> = { major_quota: "chỉ tiêu ngành", session_cap: "số tối đa" }
/** Cùng câu với cảnh báo của máy chủ khi Admin cho vào. Giới hạn lạ ⇒ không nêu tên giới hạn. */
export function seatTieText(tie: SeatTie): string {
  const name = (SEAT_LIMIT_NAME as Record<string, string | undefined>)[tie.limit]
  return `Bằng điểm ở chỗ cuối${name ? ` của ${name}` : ""}: nhóm ${tie.tied} em, còn ${tie.seats} chỗ.`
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
export const STALE_INPUT_OUTDATED_BADGE = "Đã cũ — danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần chọn này"
/** S1 — nhãn "đã cũ" khi máy chủ báo lý do `session_cancelled`. [ĐX] */
export const STALE_SESSION_CANCELLED_BADGE = "Đã cũ — lần xét đã huỷ"
/** S2 — nhãn "đã cũ" khi máy chủ báo lý do `replaced_by_old_rule`. */
export const STALE_REPLACED_BY_OLD_RULE_BADGE =
  "Đã cũ: sau lần chọn này có lần chọn ghi ở bản phần mềm trước, hãy chọn lại"
/** S1 — 409 `RUN_INPUT_OUTDATED` (cùng câu máy chủ). */
export const RUN_INPUT_OUTDATED_MESSAGE = "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi, chạy kiểm lại."

/** Mã lý do của máy chủ → nhãn. Mã lạ (không có ở đây) ⇒ nhãn chung `STALE_BADGE`. */
const STALE_REASON_BADGE: Record<StaleReason, string> = {
  row_changed: STALE_BADGE,
  rule_outdated: STALE_RULE_OUTDATED_BADGE,
  input_outdated: STALE_INPUT_OUTDATED_BADGE,
  session_cancelled: STALE_SESSION_CANCELLED_BADGE,
  replaced_by_old_rule: STALE_REPLACED_BY_OLD_RULE_BADGE,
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
