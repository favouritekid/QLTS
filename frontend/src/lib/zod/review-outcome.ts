/**
 * S2 — bảng tổng của lần xét (`GET …/outcome`) và số em trên Quyết định cũ (`GET` / `PUT …/caps`, sửa dấu "đưa nhầm"). Máy chủ:
 * `app/schemas/admission_review_outcome.py`. Chỉ lần xét theo danh sách.
 *
 * Mọi số, mọi câu, mọi cờ do MÁY CHỦ tính — giao diện không cộng, không so. Hai khoá `proposal`, `lock` không khai ở đây: chưa màn nào
 * đọc. Thân gửi `.strict()` như máy chủ; phản hồi không `.strict()`, mã để tra nhãn đọc bằng `z.string()`.
 */
import { z } from "zod"

import { codePointLength, id, int, isoTime, reasonText } from "./review-common"
import { majorRefSchema } from "./review-decision"
import { MEMBER_REMOVE_REASON_MAX_LENGTH, memberRunRefSchema } from "./review-sessions"

// ───────────────────────────── giới hạn kỹ thuật ─────────────────────────────
/** Trần của mỗi danh sách gửi đi. Màn chặn sớm hơn: đếm chung cả hai danh sách. */
export const CAPS_MAX_ITEMS = 1000
export const CAP_MAX = 9999
export const CAP_LABEL_MAX_LENGTH = 255

// ═══════════════════════════════════════════ request ═══════════════════════════════════════════
const capNumber = int.min(0).max(CAP_MAX)
/** Tên ngành gõ tay: máy chủ gộp khoảng trắng rồi mới đếm. */
const majorLabelIn = z.string().refine((s) => {
  const n = codePointLength(s.normalize("NFC").trim().replace(/\s+/g, " "))
  return n >= 1 && n <= CAP_LABEL_MAX_LENGTH
})

export const capInSchema = z.object({ offering_academic_info_id: id, max_admissions: capNumber }).strict()
export type CapIn = z.infer<typeof capInSchema>
/** Dòng chỉ ghi theo tên. Số của một ngành, kể cả ngành đã rời danh mục, luôn gửi ở `caps`. */
export const paperOnlyInSchema = z.object({ major_label: majorLabelIn, max_admissions: capNumber }).strict()
export type PaperOnlyIn = z.infer<typeof paperOnlyInSchema>

/** Thay TOÀN BỘ số trên giấy; hai danh sách rỗng = xoá hết. */
export const capsPutBodySchema = z
  .object({ version: id, caps: z.array(capInSchema).max(CAPS_MAX_ITEMS), paper_only: z.array(paperOnlyInSchema).max(CAPS_MAX_ITEMS) })
  .strict()
export type CapsPutBody = z.infer<typeof capsPutBodySchema>

/** Sửa dấu "đưa nhầm" ở lần bỏ gần nhất của một em. */
export const removalMarkBodySchema = z
  .object({ version: id, as_mistake: z.boolean(), reason: reasonText(MEMBER_REMOVE_REASON_MAX_LENGTH) })
  .strict()
export type RemovalMarkBody = z.infer<typeof removalMarkBodySchema>

// ═══════════════════════════════════════════ phản hồi ═══════════════════════════════════════════
/** `matches`: `paper_total` có bằng `member_count` + `removed_counted` không; `null` khi lần xét không có Quyết định cũ (`compared` sai). */
export const capTotalsSchema = z.object({
  paper_total: int,
  member_count: int,
  removed_counted: int,
  removed_as_mistake: int,
  compared: z.boolean(),
  matches: z.boolean().nullable(),
})
export type CapTotals = z.infer<typeof capTotalsSchema>

/** Hàng gộp "ngành khác trên giấy". `paper_total`: `null` = chưa nhập dòng nào cho nhóm này; `0` = đã nhập rõ số 0. */
export const otherOnPaperSchema = z.object({ paper_total: int.nullable(), in_list: int, removed_counted: int, differs: z.boolean() })
export type OtherOnPaper = z.infer<typeof otherOnPaperSchema>

/** `used`, `seats_left`: trước khi tính em của lần này. `tie_seats_left`: 0 = không có gì phải nhắc. */
export const outcomeMajorSchema = majorRefSchema.extend({
  admitted: int,
  excluded: int,
  undecided: int,
  in_list: int,
  removed_counted: int,
  session_cap: int.nullable(),
  cap_differs: z.boolean(),
  annual_admission_quota: int.nullable(),
  used: int,
  seats_left: int.nullable(),
  tie_seats_left: int,
})
export type OutcomeMajor = z.infer<typeof outcomeMajorSchema>

/** `held`: trong `used`, bao nhiêu em mới chỉ đang giữ chỗ ở lần xét đã khoá khác. */
export const outcomeGroupSchema = z.object({
  group_id: int,
  code: z.string(),
  name: z.string(),
  ceiling: int,
  used: int,
  held: int,
  admitted: int,
  would_exceed: z.boolean(),
})
export type OutcomeGroup = z.infer<typeof outcomeGroupSchema>

export const outcomePathSchema = z.object({
  admission_path_id: int,
  name: z.string().nullable(),
  major: majorRefSchema,
  quota: int.nullable(),
  used: int,
  admitted: int,
  would_exceed: z.boolean(),
})
export type OutcomePath = z.infer<typeof outcomePathSchema>

/** Một điều còn vướng; `blocks_proposal` và `blocks_lock` cùng sai ⇒ chỉ cảnh báo. `profiles` rỗng ⇒ điều vướng của cả lần xét. */
export const blockerSchema = z.object({
  code: z.string(),
  question: z.string().nullable(),
  cause: z.string().nullable(),
  major: majorRefSchema.nullable(),
  group_id: int.nullable(),
  blocks_proposal: z.boolean(),
  blocks_lock: z.boolean(),
  owner_group: z.string(),
  owner_group_label: z.string(),
  text: z.string(),
  next_step: z.string(),
  /** Hồ sơ có thể ở NGOÀI danh sách của lần xét. `note`: điều phải biết riêng về em ấy, hiện ngay cạnh mã hồ sơ. */
  profiles: z.array(z.object({ profile_id: id, profile_code: z.string(), note: z.string().nullable() })),
})
export type Blocker = z.infer<typeof blockerSchema>

/** `run_usable` sai (chưa kiểm, hoặc lượt kiểm đã cũ) ⇒ mọi em chưa có kết quả. */
export const outcomeSchema = z.object({
  session_id: id,
  session_version: int,
  status: z.string(),
  run: memberRunRefSchema.nullable(),
  run_usable: z.boolean(),
  totals: capTotalsSchema,
  admitted: int,
  excluded: int,
  undecided: int,
  majors: z.array(outcomeMajorSchema),
  other_on_paper: otherOnPaperSchema.nullable(),
  groups: z.array(outcomeGroupSchema),
  paths: z.array(outcomePathSchema),
  blockers: z.array(blockerSchema),
  can_propose: z.boolean(),
  propose_blocked_text: z.string().nullable(),
  can_lock: z.boolean(),
  lock_blocked_text: z.string().nullable(),
  available_actions: z.array(z.string()),
})
export type ReviewOutcome = z.infer<typeof outcomeSchema>

export const capRowSchema = majorRefSchema.extend({
  /** `null` = chưa nhập (khác 0). */
  max_admissions: int.nullable(),
  in_list: int,
  removed_counted: int,
  differs: z.boolean(),
})
export type CapRow = z.infer<typeof capRowSchema>

/** `from_removed_major`: số đã nhập theo học vụ nay không còn hợp lệ; tên điền sẵn. */
export const paperOnlySchema = z.object({
  major_label: z.string(),
  max_admissions: int,
  from_removed_major: z.boolean(),
  /** Học vụ gốc của dòng `from_removed_major`: lưu lại thì số ấy gửi ở `caps`; `null` ở dòng ghi theo tên. */
  offering_academic_info_id: int.nullable(),
})
export type PaperOnly = z.infer<typeof paperOnlySchema>

/** Lần bỏ GẦN NHẤT của một em không còn trong danh sách. */
export const removedMemberSchema = z.object({
  member_id: id,
  profile_id: id,
  profile_code: z.string(),
  full_name: z.string(),
  removed_at: isoTime,
  removed_by_full_name: z.string().nullable(),
  remove_reason: z.string(),
  removed_as_mistake: z.boolean(),
  can_correct_mark: z.boolean(),
})
export type RemovedMember = z.infer<typeof removedMemberSchema>

export const capsSchema = z.object({
  session_id: id,
  session_version: int,
  available_actions: z.array(z.string()),
  has_old_decision: z.boolean(),
  rows: z.array(capRowSchema),
  paper_only: z.array(paperOnlySchema),
  other_on_paper: otherOnPaperSchema.nullable(),
  /** Ngành khác của năm, để thêm tay. */
  other_majors: z.array(majorRefSchema),
  totals: capTotalsSchema,
  removed_members: z.array(removedMemberSchema),
})
export type ReviewCaps = z.infer<typeof capsSchema>
