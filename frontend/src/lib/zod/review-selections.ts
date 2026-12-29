/**
 * GĐ2-C C2 — schema lựa chọn của Ban thư ký và điều chỉnh của Admin (máy chủ: `app/schemas/admission_review_selection.py`).
 *
 * Mỗi lựa chọn trả lời MỘT câu hỏi; mỗi câu hỏi có câu trả lời riêng. Ban thư ký GỬI được sáu loại: năm loại ca đặc biệt (ĐT3 §3) +
 * "Vẫn giữ" cho cờ "ngành / loại hình đang ngừng" (owner C5). Khi ĐỌC còn gặp hai loại Admin điều chỉnh và năm loại "bỏ lựa chọn".
 *
 * Thân ghi `strict` như máy chủ (`extra = "forbid"`); `supersedes_id` LUÔN có mặt = dòng CUỐI của em, mọi câu hỏi (`null` = em chưa có
 * lựa chọn nào) — máy chủ trả 409 `SELECTION_CHANGED` nếu người khác vừa đổi. Lý do (`note`) bắt buộc với "Loại khỏi lần này" /
 * "Chờ bổ sung" (owner C6) và mọi điều chỉnh của Admin — máy chủ là chốt; giao diện chỉ khoá nút cho đỡ một lượt gửi.
 */
import { z } from "zod"

import { id, reasonText, rowHash } from "./review-common"

/** Câu hỏi, đúng thứ tự hiển thị của máy chủ. "admin" có đường ghi và đường bỏ riêng, chỉ Admin gọi được. */
export const SELECTION_QUESTIONS = ["seat", "ethnic", "inactive", "exclude", "admin"] as const
export const selectionQuestionSchema = z.enum(SELECTION_QUESTIONS)
export type SelectionQuestion = z.infer<typeof selectionQuestionSchema>
/** Câu hỏi của Ban thư ký. */
export const SECRETARY_QUESTIONS = ["seat", "ethnic", "inactive", "exclude"] as const
export type SecretaryQuestion = (typeof SECRETARY_QUESTIONS)[number]

/** Sáu loại Ban thư ký GỬI được. */
export const SELECTION_KINDS = [
  "admit_over_major_quota",
  "consider_next_choice",
  "defer_supplement",
  "admit_without_ethnic_bonus",
  "exclude_this_session",
  "keep_despite_inactive",
] as const
export const selectionKindSchema = z.enum(SELECTION_KINDS)
export type SelectionKind = z.infer<typeof selectionKindSchema>

export const ADJUSTMENT_KINDS = ["admin_add", "admin_remove"] as const
export type AdjustmentKind = (typeof ADJUSTMENT_KINDS)[number]
/** Loại ĐỌC được: thêm hai loại Admin điều chỉnh và năm loại "bỏ lựa chọn" (chỉ có trong lịch sử). */
export const SELECTION_KINDS_READ = [
  ...SELECTION_KINDS,
  ...ADJUSTMENT_KINDS,
  "clear_seat",
  "clear_ethnic",
  "clear_inactive",
  "clear_exclude",
  "clear_admin",
] as const
export const selectionKindReadSchema = z.enum(SELECTION_KINDS_READ)
export type SelectionKindRead = z.infer<typeof selectionKindReadSchema>

/** Owner C6: hai loại bắt buộc lý do. */
export const SELECTION_KINDS_REASON_REQUIRED: readonly SelectionKind[] = ["exclude_this_session", "defer_supplement"]
/** Cờ "ngành / loại hình đang ngừng" của dòng kết quả GĐ2-B (QĐB:18). */
export const INACTIVE_FLAGS = ["offering_inactive", "major_inactive"] as const

export const NOTE_MAX_LENGTH = 500

/**
 * R40 / Y4 (owner 28-11): lý do máy chủ báo một lựa chọn "đã cũ" (`SelectionView.stale_reasons`, `StaleReason` ở máy chủ).
 * `row_changed`: kết quả của hồ sơ đã đổi (hoặc hồ sơ rời lượt mới nhất); `rule_outdated`: kết quả tính theo luật xét cũ;
 * `input_outdated` (S1): danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu của lần xét theo danh sách đã đổi; `session_cancelled` (S1):
 * lần xét theo danh sách đã huỷ — thay cho `input_outdated`, vì huỷ xoá điểm sàn nên không còn biết đầu vào có đổi hay không;
 * `replaced_by_old_rule` (S2): sau lần chọn này có một lần chọn ghi ở bản phần mềm cũ, bản ấy coi dòng mới thay hẳn mọi dòng trước.
 */
export const STALE_REASONS = ["row_changed", "rule_outdated", "input_outdated", "session_cancelled", "replaced_by_old_rule"] as const
export const staleReasonSchema = z.enum(STALE_REASONS)
export type StaleReason = z.infer<typeof staleReasonSchema>

export const selectionPutBodySchema = z
  .object({
    kind: selectionKindSchema,
    based_on_row_hash: rowHash,
    supersedes_id: id.nullable(),
    note: z.string().max(NOTE_MAX_LENGTH).nullable().optional(),
    /** S1 — lượt mà người chọn đang xem; CHỈ gửi ở lần xét `list` (máy chủ: thiếu ⇒ 400 `based_on_run_id_required`). Máy chủ trước S1
     * trả 422 với khoá lạ ⇒ lần xét toàn năm giữ đúng thân cũ. */
    based_on_run_id: id.nullable().optional(),
  })
  .strict()
export type SelectionPutBody = z.infer<typeof selectionPutBodySchema>

/** S2 — bỏ câu trả lời của MỘT câu hỏi; câu ấy trở về chưa trả lời. Em chưa có lựa chọn nào thì không có gì để bỏ ⇒ `supersedes_id` là số. */
export const selectionClearBodySchema = z.object({ question: z.enum(SECRETARY_QUESTIONS), supersedes_id: id }).strict()
export type SelectionClearBody = z.infer<typeof selectionClearBodySchema>

const adjustmentCommon = {
  note: reasonText(NOTE_MAX_LENGTH),
  based_on_run_id: id,
  based_on_row_hash: rowHash,
  supersedes_id: id.nullable(),
}
/** S2 — Admin cho em vào (phải kèm nguyện vọng) hoặc loại em ra (`choice_id` phải là `null`, không được vắng). */
export const adjustmentPutBodySchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("admin_add"), choice_id: id, ...adjustmentCommon }).strict(),
  z.object({ kind: z.literal("admin_remove"), choice_id: z.null(), ...adjustmentCommon }).strict(),
])
export type AdjustmentPutBody = z.infer<typeof adjustmentPutBodySchema>

/** S2 — bỏ điều chỉnh của Admin. */
export const adjustmentClearBodySchema = z.object({ supersedes_id: id }).strict()
export type AdjustmentClearBody = z.infer<typeof adjustmentClearBodySchema>

export const selectionSchema = z.object({
  id,
  session_id: id,
  profile_id: id,
  question: selectionQuestionSchema,
  kind: selectionKindReadSchema,
  choice_id: z.number().int().nullable(),
  based_on_run_id: id,
  based_on_row_hash: z.string(),
  decided_by_user_id: id,
  decided_by_username: z.string().nullable(),
  decided_by_full_name: z.string().nullable(),
  decided_at: z.string().min(1),
  note: z.string().nullable(),
  supersedes_id: id.nullable(),
  /** Máy chủ tính: lựa chọn đã CŨ (= `stale_reasons` không rỗng). */
  is_stale: z.boolean(),
  /** R40 / Y4: máy chủ nói vì sao cũ — giao diện chỉ ánh xạ mã → câu, không tự suy. */
  stale_reasons: z.array(staleReasonSchema),
})
export type Selection = z.infer<typeof selectionSchema>

/** `items`: câu trả lời đang có của từng câu hỏi, mọi hồ sơ (kể cả câu đã cũ). */
export const selectionListSchema = z.object({
  session_id: id,
  latest_run_id: id.nullable(),
  items: z.array(selectionSchema),
})
export type SelectionList = z.infer<typeof selectionListSchema>

/** `effective_selection_id`: dòng CUỐI của em, mọi câu hỏi — gửi lại ở `supersedes_id`. `items`: cả lịch sử, mới trước, gồm lần bỏ lựa chọn. */
export const selectionHistorySchema = z.object({
  session_id: id,
  profile_id: id,
  effective_selection_id: id.nullable(),
  current_answers: z.array(z.object({ question: selectionQuestionSchema, selection_id: id })),
  items: z.array(selectionSchema),
})
export type SelectionHistory = z.infer<typeof selectionHistorySchema>

/**
 * Phần của MỘT dòng kết quả lần xét mà ô chọn cần (dòng do route kết quả của GĐ2-B trả — lát L4, chưa có). `applicable_kinds`
 * là danh sách loại MÁY CHỦ cho phép với dòng (`admission_review_selection_service.applicable_selection_kinds`) — giao diện không
 * tự suy.
 */
export interface SelectionRowInput {
  profile_id: number
  row_hash: string
  flags: readonly string[]
  applicable_kinds: readonly SelectionKind[]
}
