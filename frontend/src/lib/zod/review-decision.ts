/**
 * S2 — kết quả cuối của MỘT em (máy chủ: `app/schemas/admission_review_decision.py`): trúng hay loại, ai quyết, Ban thư ký còn trả lời câu
 * nào, Admin điều chỉnh được gì. Câu chữ, nhãn nút, cờ bấm được và lý do nút tắt đều do MÁY CHỦ tính — giao diện chỉ hiện, không suy.
 *
 * Mã chỉ để tra nhãn (`limit`, `outcome`, `decision_source`) đọc bằng `z.string()`: mã lạ không làm hỏng cả màn.
 */
import { z } from "zod"

import { id, int, scoreText } from "./review-common"
import { SECRETARY_QUESTIONS, selectionKindSchema, selectionQuestionSchema, selectionSchema } from "./review-selections"

/** Giới hạn mà một nhóm bằng điểm đang chạm. */
export const SEAT_LIMITS = ["major_quota", "session_cap"] as const
export type SeatLimit = (typeof SEAT_LIMITS)[number]
export const OUTCOMES = ["admitted", "excluded"] as const
export type Outcome = (typeof OUTCOMES)[number]
export const DECISION_SOURCES = ["machine", "secretary", "admin"] as const
export type DecisionSource = (typeof DECISION_SOURCES)[number]

/** Một học vụ. Luôn hiện `degree_level` cạnh tên: nhiều ngành có cả dòng cao đẳng lẫn dòng trung cấp trùng tên. */
export const majorRefSchema = z.object({
  offering_academic_info_id: int,
  major_code: z.string().nullable(),
  major_name: z.string().nullable(),
  degree_level: z.string().nullable(),
  offering_type: z.string().nullable(),
})
export type MajorRef = z.infer<typeof majorRefSchema>

/** Em nằm trong nhóm `tied` em bằng điểm ở chỗ cuối của một giới hạn, còn `seats` chỗ. */
export const seatTieSchema = z.object({ limit: z.string(), seats: int, tied: int })
export type SeatTie = z.infer<typeof seatTieSchema>

export const questionOptionSchema = z.object({
  kind: selectionKindSchema,
  label: z.string(),
  note_required: z.boolean(),
  enabled: z.boolean(),
  /** Vì sao kết quả của em không cho chọn; `null` ⇒ chọn được, trừ khi người xem không có quyền (xem `enabled`). */
  blocked_text: z.string().nullable(),
})
export type QuestionOption = z.infer<typeof questionOptionSchema>

/** Một câu hỏi của Ban thư ký. `answer`: câu trả lời đang có, kể cả đã cũ (`is_stale`). */
export const memberQuestionSchema = z.object({
  question: z.enum(SECRETARY_QUESTIONS),
  text: z.string(),
  /** Chưa trả lời thì em chưa có kết quả. */
  required: z.boolean(),
  /** Em dưới điểm sàn: trả lời trước, phòng khi Admin cho vào. */
  in_advance: z.boolean(),
  answer: selectionSchema.nullable(),
  options: z.array(questionOptionSchema),
  can_clear: z.boolean(),
})
export type MemberQuestion = z.infer<typeof memberQuestionSchema>

export const addChoiceSchema = z.object({
  choice_id: id,
  major: majorRefSchema,
  review_total: scoreText.nullable(),
  floor_score: scoreText.nullable(),
})
export type AddChoice = z.infer<typeof addChoiceSchema>

/** Admin điều chỉnh. `add_warnings`: mọi điều đang vượt nếu cho vào; `answers_needed`: câu Ban thư ký còn phải trả lời nếu cho vào. */
export const memberAdjustmentSchema = z.object({
  current: selectionSchema.nullable(),
  add_choices: z.array(addChoiceSchema),
  can_add: z.boolean(),
  add_blocked_text: z.string().nullable(),
  add_warnings: z.array(z.string()),
  answers_needed: z.array(selectionQuestionSchema),
  can_remove: z.boolean(),
  remove_blocked_text: z.string().nullable(),
  can_clear: z.boolean(),
})
export type MemberAdjustment = z.infer<typeof memberAdjustmentSchema>

/**
 * `last_selection_id`: gửi lại nguyên ở `supersedes_id` của MỌI thao tác ghi cho em này. `based_on_run_id`, `row_hash`: gửi lại ở các thao
 * tác ghi dựa vào kết quả kiểm. Lượt kiểm đã cũ ⇒ `outcome` là `null`.
 */
export const memberDecisionSchema = z.object({
  based_on_run_id: id,
  row_hash: z.string(),
  last_selection_id: id.nullable(),
  seat_ties: z.array(seatTieSchema),
  outcome: z.string().nullable(),
  decision_source: z.string().nullable(),
  final_choice_id: id.nullable(),
  questions: z.array(memberQuestionSchema),
  adjustment: memberAdjustmentSchema,
  /** Lượt kiểm tính theo luật cũ: `questions` chỉ gồm câu đã có câu trả lời, không câu nào chọn được. */
  rule_outdated: z.boolean(),
  can_answer: z.boolean(),
  can_adjust: z.boolean(),
})
export type MemberDecision = z.infer<typeof memberDecisionSchema>
