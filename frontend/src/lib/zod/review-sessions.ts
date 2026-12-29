/**
 * GĐ2-B — schema của 9 API lần xét nháp (hợp đồng API GĐ2-B bản 4 `b877fba1…` §1–§4; máy chủ:
 * `Backend_FastAPI/app/schemas/admission_review.py`) + E10 `floor-candidates` (phụ lục HĐ4 E10, máy chủ S1).
 *
 * Quy ước (thiết kế giao diện GĐ2-B §6.1, HĐ4 §1.8):
 *  - Thân REQUEST `.strict()` — máy chủ `extra = "forbid"` (khoá lạ ⇒ 422, kể cả mọi khoá kiểu "vượt chỉ tiêu").
 *  - Thân PHẢN HỒI KHÔNG `.strict()` — trường lạ bị bỏ qua (thêm trường là thay đổi "không phá").
 *  - `status`, `tab`, mã lý do / cờ / gợi ý / hành động là `z.string()` (không `z.enum`): giá trị mới (GĐ2-C thêm `locked`,
 *    `excluded`, …) không làm hỏng cả trang; giao diện tra nhãn, lạ ⇒ hiện chữ máy chủ / câu chung.
 *  - Điểm là CHUỖI đúng hai chữ số (`^\d{1,3}\.\d{2}$`, HĐ3) — giữ nguyên chuỗi, không đổi sang số; `null` giữ nguyên `null`
 *    (không đổi thành 0 — `frontend/CLAUDE.md` "Default business values").
 *  - Trường "không áp dụng" là `null`, KHÔNG bỏ khoá (HĐ4 §1.4) ⇒ `.nullable()` chứ không `.optional()`.
 *  - Trường S1 thêm vào phản hồi CÓ SẴN (E1–E8): giao diện mới còn phải đọc được máy chủ cũ (lúc triển khai hai ảnh lệch phiên bản,
 *    hoặc lùi riêng máy chủ). Máy chủ cũ chỉ có lần xét toàn năm và chỉ Admin vào được ⇒ `year`, xem được lượt, tạo được lần xét.
 *    Bù CHỈ khi phản hồi KHÔNG mang khoá S1 nào (`fillPreS1…`). Có bất kỳ khoá S1 nào ⇒ máy chủ mới ⇒ thiếu một khoá là lỗi hợp đồng,
 *    không đoán là "được phép" / "còn mới" (Codex lần 2 R3, lần 3 V2).
 */
import { z } from "zod"

import { codePointLength, id, int, isoTime, nullIfAbsent, reasonText, scoreText } from "./review-common"
import { memberDecisionSchema, seatTieSchema } from "./review-decision"

export { codePointLength } from "./review-common"

// ───────────────────────────── giới hạn kỹ thuật (HĐ4 §1.6, §2 E4 / E5) ─────────────────────────────
export const LIST_PAGE_SIZE_DEFAULT = 20 // E2, E7
export const LIST_PAGE_SIZE_MAX = 100
export const ROWS_PAGE_SIZE_DEFAULT = 50 // E9
export const ROWS_PAGE_SIZE_MAX = 200
export const FLOORS_MAX_ITEMS = 500
export const CANCEL_REASON_MAX_LENGTH = 1000
// S1 "lần xét theo danh sách" (hợp đồng S1 §3–§4)
export const MEMBER_PAGE_SIZE_DEFAULT = 50 // M1
export const MEMBER_CODES_MAX = 1000 // M4, M5
export const MEMBER_REMOVE_REASON_MAX_LENGTH = 500 // M6
export const MEMBER_QUERY_MAX_LENGTH = 100 // tìm trong danh sách, `q`
export const OLD_DECISION_NUMBER_MAX_LENGTH = 100 // E1, M7

/** Chuỗi điểm của REQUEST E4 — cùng mẫu máy chủ `_SCORE_IN_TEXT` (chữ số ASCII, tối đa 2 chữ số thập phân). */
export const FLOOR_SCORE_INPUT_PATTERN = /^[0-9]{1,3}(\.[0-9]{1,2})?$/

// ───────────────────────────── đọc phản hồi của máy chủ TRƯỚC S1 (ảnh `97021f47`) ─────────────────────────────
type Raw = Record<string, unknown>
const isRecord = (v: unknown): v is Raw => typeof v === "object" && v !== null && !Array.isArray(v)

/** Khoá S1 của lần xét (E1–E5, dòng E2), của lượt (E6–E8, `latest_run`), của trang E2 và của trang E7. MỘT khoá có mặt là đủ kết luận máy chủ có S1. */
const S1_SESSION_KEYS = ["scope_kind", "old_decision", "member_count", "can_view_runs"]
const S1_RUN_KEYS = ["scope_kind", "input_outdated"]
const S1_PAGE_KEYS = ["can_create", "supports_list_scope"]
const S1_RUN_PAGE_KEYS = ["scope_kind", "supports_list_scope"]
/** Khoá S1 trong `inputs` của lượt `list` — lượt toàn năm vắng cả ba (máy chủ nào cũng vậy). */
const S1_LIST_INPUT_KEYS = ["scope_kind", "member_count", "member_set_sha256"]
const hasAnyKey = (raw: Raw, keys: readonly string[]) => keys.some((k) => k in raw)

const isS1Run = (raw: unknown): boolean =>
  isRecord(raw) && (hasAnyKey(raw, S1_RUN_KEYS) || (isRecord(raw.inputs) && hasAnyKey(raw.inputs, S1_LIST_INPUT_KEYS)))
const isS1Session = (raw: unknown): boolean =>
  isRecord(raw) && (hasAnyKey(raw, S1_SESSION_KEYS) || isS1Run(raw.latest_run))

/** Vật nằm trong phản hồi của máy chủ có S1 mà tự nó không mang khoá S1 nào ⇒ đặt một khoá hỏng để khuôn báo lỗi hợp đồng, không bù. */
const markBroken = (raw: unknown, isS1: (v: unknown) => boolean): unknown =>
  isRecord(raw) && !isS1(raw) ? { ...raw, scope_kind: null } : raw

/**
 * Máy chủ có S1 chỉ gửi `supports_list_scope: true`. `false` là giá trị do CHÍNH giao diện bù cho máy chủ trước S1 ⇒ nhận nó từ dây thì
 * trang của máy chủ có S1 bị coi là của máy chủ cũ ⇒ mọi giá trị khác `true` thành `null` để khuôn báo lỗi hợp đồng.
 */
const sentListSupport = (raw: Raw) => (raw.supports_list_scope === true ? true : null)

/** Dòng E2 / `SessionOut` của máy chủ trước S1 ⇒ bù đủ các khoá S1. */
function fillPreS1Session(raw: unknown): unknown {
  if (!isRecord(raw)) return raw
  if (isS1Session(raw)) return { ...raw, latest_run: markBroken(raw.latest_run, isS1Run) }
  return { ...raw, scope_kind: "year", old_decision: null, member_count: null, can_view_runs: true }
}

/** Trang E2 của máy chủ trước S1 ⇒ tạo được lần xét, nhưng `supports_list_scope` sai: máy chủ ấy từ chối `scope_kind` (422). */
function fillPreS1SessionPage(raw: unknown): unknown {
  if (!isRecord(raw)) return raw
  const items = Array.isArray(raw.items) ? raw.items : []
  if (!hasAnyKey(raw, S1_PAGE_KEYS) && !items.some(isS1Session)) {
    return { ...raw, can_create: true, supports_list_scope: false }
  }
  const page = { ...raw, supports_list_scope: sentListSupport(raw) }
  return Array.isArray(raw.items) ? { ...page, items: items.map((r) => markBroken(r, isS1Session)) } : page
}

/** Lượt (E6–E8, `latest_run`) của máy chủ trước S1. `rule_outdated` có từ R20 (trước S1) ⇒ giữ nếu có. */
function fillPreS1Run(raw: unknown): unknown {
  if (!isRecord(raw) || isS1Run(raw)) return raw
  return { rule_outdated: false, ...raw, scope_kind: "year", input_outdated: false }
}

/**
 * Trang E7: chính trang mang `scope_kind` hoặc `supports_list_scope`, hoặc một lượt mang khoá S1 ⇒ cả trang của máy chủ có S1. Hai khoá ở
 * trang (bổ sung 6, 7) để mất MỘT khoá vẫn nhận ra: trang rỗng của lần xét theo danh sách không được đọc thành trang toàn năm.
 */
function fillPreS1RunPage(raw: unknown): unknown {
  if (!isRecord(raw)) return raw
  const items = Array.isArray(raw.items) ? raw.items : []
  if (!hasAnyKey(raw, S1_RUN_PAGE_KEYS) && !items.some(isS1Run)) return { ...raw, scope_kind: "year", supports_list_scope: false }
  const page = { ...raw, supports_list_scope: sentListSupport(raw) }
  return Array.isArray(raw.items) ? { ...page, items: items.map((r) => markBroken(r, isS1Run)) } : page
}

/** Hai chỗ trong MỘT phản hồi cùng nói một điều mà lệch nhau ⇒ lỗi hợp đồng: không biết tin chỗ nào. */
const contractIssue = (ctx: z.RefinementCtx, path: (string | number)[]) =>
  ctx.addIssue({ code: "custom", path, message: "lệch hợp đồng: hai chỗ trong phản hồi nói khác nhau" })

/** Lần xét (E1–E5, dòng E2): `member_count` có giá trị ĐÚNG khi `list`; Quyết định cũ chỉ có ở `list`; lượt gần nhất cùng phạm vi. */
function checkSessionScope(
  s: {
    scope_kind: ReviewScopeKind
    old_decision: object | null
    member_count: number | null
    latest_run: { scope_kind: ReviewScopeKind } | null
  },
  ctx: z.RefinementCtx,
): void {
  if ((s.member_count !== null) !== (s.scope_kind === "list")) contractIssue(ctx, ["member_count"])
  if (s.old_decision !== null && s.scope_kind !== "list") contractIssue(ctx, ["old_decision"])
  if (s.latest_run !== null && s.latest_run.scope_kind !== s.scope_kind) contractIssue(ctx, ["latest_run", "scope_kind"])
}

/**
 * Lượt (E6–E8, `latest_run`): "đầu vào đã đổi" chỉ có ở lượt `list` — lượt toàn năm máy chủ luôn trả `false`. Lượt `list` thì
 * `config_changed_since_run` LÀ `input_outdated` (máy chủ tính bằng một vị từ, bổ sung 1 §2) ⇒ hai cờ lệch nhau là lỗi hợp đồng: nhận
 * `true` / `false` thì màn báo "Điểm sàn hoặc bảng chỉ tiêu đã đổi" trong khi có thể chỉ danh sách đổi.
 */
function checkRunScope(
  run: { scope_kind: ReviewScopeKind; input_outdated: boolean; config_changed_since_run: boolean },
  ctx: z.RefinementCtx,
): void {
  if (run.input_outdated && run.scope_kind !== "list") contractIssue(ctx, ["input_outdated"])
  if (run.scope_kind === "list" && run.config_changed_since_run !== run.input_outdated) {
    contractIssue(ctx, ["config_changed_since_run"])
  }
}

const countMap = z.record(z.string(), int)
const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
/** Phạm vi lần xét — quyết màn nào được dựng ⇒ giá trị lạ là lệch hợp đồng (báo lỗi), không đoán. */
export const scopeKindSchema = z.enum(["year", "list"])
export type ReviewScopeKind = z.infer<typeof scopeKindSchema>
/** Số Quyết định cũ gửi đi: 1–100 ký tự sau khi cắt khoảng trắng. */
const oldDecisionNumberIn = z.string().refine((s) => {
  const n = codePointLength(s.trim())
  return n >= 1 && n <= OLD_DECISION_NUMBER_MAX_LENGTH
})

// ═══════════════════════════════════════════ request ═══════════════════════════════════════════
/** E1 — `ReviewSessionCreateIn`. */
export const reviewSessionCreateBodySchema = z
  .object({
    academic_year: int.min(2000).max(2100),
    admission_round_id: id,
    /** S1 — thiếu ⇒ máy chủ hiểu "year". */
    scope_kind: scopeKindSchema.optional(),
    /** S1 — cùng có hoặc cùng trống (máy chủ là chốt: 400 `old_decision_incomplete`). */
    old_decision_number: oldDecisionNumberIn.nullable().optional(),
    old_decision_date: isoDate.nullable().optional(),
  })
  .strict()
export type ReviewSessionCreateBody = z.infer<typeof reviewSessionCreateBodySchema>

/** E4 — một dòng `ReviewFloorIn` (gửi CHUỖI điểm đã chuẩn hoá dấu chấm). */
export const reviewFloorInSchema = z
  .object({
    offering_academic_info_id: id,
    floor_score: z.string().regex(FLOOR_SCORE_INPUT_PATTERN),
  })
  .strict()
export type ReviewFloorIn = z.infer<typeof reviewFloorInSchema>

/** E4 — `ReviewFloorsPutIn`: thay TOÀN BỘ; mảng rỗng = xoá hết. */
export const reviewFloorsPutBodySchema = z
  .object({
    version: id,
    floors: z.array(reviewFloorInSchema).max(FLOORS_MAX_ITEMS),
  })
  .strict()
export type ReviewFloorsPutBody = z.infer<typeof reviewFloorsPutBodySchema>

/** E5 — `ReviewSessionCancelIn`: lý do 1–1000 ký tự SAU khi cắt khoảng trắng (kiểm DẠNG; máy chủ là chốt). */
export const reviewSessionCancelBodySchema = z
  .object({
    version: id,
    reason: reasonText(CANCEL_REASON_MAX_LENGTH),
  })
  .strict()
export type ReviewSessionCancelBody = z.infer<typeof reviewSessionCancelBodySchema>

/** E6 — `ReviewRunCreateIn`: chỉ `kind = "evaluate"` + `session_version`; KHÔNG trường nào khác (HĐ10). */
export const reviewRunCreateBodySchema = z
  .object({
    kind: z.literal("evaluate"),
    session_version: id,
  })
  .strict()
export type ReviewRunCreateBody = z.infer<typeof reviewRunCreateBodySchema>

/** Tìm trong danh sách — chữ tìm chỉ đi trong thân POST, không bao giờ trên URL (bổ sung 3 §2). */
export const reviewMemberSearchBodySchema = z
  .object({
    q: z.string().min(1).refine((s) => codePointLength(s) <= MEMBER_QUERY_MAX_LENGTH),
    result: z.string().optional(),
    owner_group: z.string().optional(),
    page: id.optional(),
    page_size: id.optional(),
  })
  .strict()
export type ReviewMemberSearchBody = z.infer<typeof reviewMemberSearchBodySchema>

/** M4 — xem trước danh sách dán (số CCCD chỉ đi trong thân này). */
export const reviewMemberPreviewBodySchema = z
  .object({ codes: z.array(z.string().min(1)).min(1).max(MEMBER_CODES_MAX) })
  .strict()
export type ReviewMemberPreviewBody = z.infer<typeof reviewMemberPreviewBodySchema>

/** M5 — thêm theo id đã xem trước + `version` của lần xem trước. */
export const reviewMemberAddBodySchema = z
  .object({ profile_ids: z.array(id).min(1).max(MEMBER_CODES_MAX), version: id })
  .strict()
export type ReviewMemberAddBody = z.infer<typeof reviewMemberAddBodySchema>

/** M6 — bỏ em, lý do bắt buộc 1–500 ký tự sau khi cắt khoảng trắng. */
export const reviewMemberRemoveBodySchema = z
  .object({
    reason: reasonText(MEMBER_REMOVE_REASON_MAX_LENGTH),
    version: id,
    /** S2 — "đưa nhầm": em không có tên trên Quyết định cũ. Chỉ gửi khi có đánh dấu: máy chủ trước S2 trả 422 với khoá lạ. */
    as_mistake: z.boolean().optional(),
  })
  .strict()
export type ReviewMemberRemoveBody = z.infer<typeof reviewMemberRemoveBodySchema>

/** M7 — bốn trường đều BẮT BUỘC có mặt, cho phép `null`. */
export const reviewOldDecisionBodySchema = z
  .object({
    number: oldDecisionNumberIn.nullable(),
    signed_on: isoDate.nullable(),
    expected_number: z.string().nullable(),
    expected_signed_on: isoDate.nullable(),
  })
  .strict()
export type ReviewOldDecisionBody = z.infer<typeof reviewOldDecisionBodySchema>

// ═══════════════════════════════════════════ phản hồi ═══════════════════════════════════════════
/** `old_decision` — `null` khi chưa gắn hoặc lần xét `year`. */
export const oldDecisionSchema = z.object({ number: z.string(), signed_on: isoDate })
export type ReviewOldDecision = z.infer<typeof oldDecisionSchema>
export const admissionRoundRefSchema = z.object({
  id: int,
  round_code: z.string(),
  round_name: z.string(),
})

/** `SessionOut.quota_table` = bảng chỉ tiêu năm HIỆN TẠI; `RunInputs.quota_table` = lúc chạy. */
export const quotaTableStateSchema = z.object({
  status: z.string(),
  version: int,
  quota_fingerprint: z.string(),
})

/** `FloorOut`. `annual_admission_quota`: `null` = chưa cấu hình, `0` = đóng tuyệt đối (HĐ4 §1.4). */
export const floorSchema = z.object({
  offering_academic_info_id: int,
  floor_score: scoreText,
  major_code: z.string().nullable(),
  major_name: z.string().nullable(),
  offering_type: z.string().nullable(),
  annual_admission_quota: int.nullable(),
  group_code: z.string().nullable(),
  is_deleted: z.boolean(),
  updated_by_user_id: int,
  /** S3 — họ tên người lưu sàn, đọc lúc GET; `null` = chưa khai họ tên (phụ lục S3/S7). */
  updated_by_full_name: z.string().nullable(),
  updated_at: isoTime,
})
export type ReviewFloor = z.infer<typeof floorSchema>

/** `RunSummaryOut` — dòng của E7 / `latest_run` của E2, E3. */
export const runSummarySchema = z.preprocess(fillPreS1Run, z.object({
  id: int,
  kind: z.string(),
  status: z.string(),
  rule_version: z.string(),
  requested_by_user_id: int,
  /** S3 — họ tên người chạy, đọc lúc GET; `null` = chưa khai họ tên. */
  requested_by_full_name: z.string().nullable(),
  requested_at: isoTime,
  finished_at: isoTime.nullable(),
  duration_ms: int.nullable(),
  tab_counts: countMap.nullable(),
  /** Tính LÚC GET (HĐ4 §3.3) — mọi query mang trường này không được giữ bản cũ (đính chính 2 §1). Lượt `list`: bằng `input_outdated`. */
  config_changed_since_run: z.boolean(),
  /** R20 (owner 26-11, Codex S1): lượt tính theo bộ luật KHÁC bộ luật hiện hành của máy chủ ⇒ không ghi lựa chọn được (409
   * `SELECTION_RUN_RULE_OUTDATED`). */
  rule_outdated: z.boolean(),
  /** S1 — danh sách / điểm sàn / bảng chỉ tiêu đã đổi sau lượt (chỉ `list`; `year` luôn `false`). */
  input_outdated: z.boolean(),
  /** S1 — phạm vi của lần xét mà lượt này thuộc về. */
  scope_kind: scopeKindSchema,
}).superRefine(checkRunScope))
export type ReviewRunSummary = z.infer<typeof runSummarySchema>

/** `SessionOut` — E1, E3, E4, E5. `floors` luôn `[]` khi đã huỷ (P4). */
export const sessionSchema = z.preprocess(fillPreS1Session, z.object({
  id: int,
  academic_year: int,
  admission_round: admissionRoundRefSchema,
  seq_no: int,
  status: z.string(),
  version: int,
  created_by_user_id: int,
  /** S3 — họ tên người tạo / người huỷ, đọc lúc GET; `null` = chưa khai họ tên (người huỷ: cả khi chưa huỷ). */
  created_by_full_name: z.string().nullable(),
  created_at: isoTime,
  updated_at: isoTime,
  cancelled_by_user_id: int.nullable(),
  cancelled_by_full_name: z.string().nullable(),
  cancelled_at: isoTime.nullable(),
  cancel_reason: z.string().nullable(),
  quota_table: quotaTableStateSchema,
  floors: z.array(floorSchema),
  latest_run: runSummarySchema.nullable(),
  latest_done_run_id: int.nullable(),
  /** Một nguồn với cổng ghi (`session_actions`) — nút hiện theo đây, KHÔNG theo `status` / vai. */
  available_actions: z.array(z.string()),
  scope_kind: scopeKindSchema,
  old_decision: oldDecisionSchema.nullable(),
  /** Số em còn hiệu lực; `null` khi `year`. */
  member_count: int.nullable(),
  /** `false` ⇒ không gọi E7–E9, không hiện liên kết kết quả lượt. */
  can_view_runs: z.boolean(),
  /** S2 — có đủ khi và chỉ khi lần xét đang khoá. */
  locked_by_user_id: nullIfAbsent(int),
  locked_by_full_name: nullIfAbsent(z.string()),
  locked_at: nullIfAbsent(isoTime),
  /** S2 — lần mở khoá GẦN NHẤT; `null` = chưa mở lần nào. */
  unlocked_by_user_id: nullIfAbsent(int),
  unlocked_by_full_name: nullIfAbsent(z.string()),
  unlocked_at: nullIfAbsent(isoTime),
  unlock_reason: nullIfAbsent(z.string()),
  /** Đang có ít nhất một câu trả lời hoặc điều chỉnh chưa bị bỏ. Máy chủ chưa trả khoá này ⇒ coi như có: nhắc thừa chứ không sót. */
  has_selections: z.boolean().default(true),
}).superRefine(checkSessionScope))
export type ReviewSession = z.infer<typeof sessionSchema>

/** `SessionListItemOut` — dòng của E2. */
export const sessionListItemSchema = z.preprocess(fillPreS1Session, z.object({
  id: int,
  academic_year: int,
  admission_round: admissionRoundRefSchema,
  seq_no: int,
  status: z.string(),
  version: int,
  created_by_user_id: int,
  created_by_full_name: z.string().nullable(),
  created_at: isoTime,
  floor_count: int,
  latest_run: runSummarySchema.nullable(),
  scope_kind: scopeKindSchema,
  old_decision: oldDecisionSchema.nullable(),
  member_count: int.nullable(),
}).superRefine(checkSessionScope))
export type ReviewSessionListItem = z.infer<typeof sessionListItemSchema>

/** Dạng trang chung (HĐ4 §1.6) — trừ `items`. */
const pageShape = {
  total: int,
  page: int,
  page_size: int,
  total_pages: int,
}

/** `can_create` (S1, bổ sung 1) — người gọi được tạo lần xét hay không. `supports_list_scope` (bổ sung 5) — E1 nhận phạm vi danh sách. */
export const sessionPageSchema = z.preprocess(
  fillPreS1SessionPage,
  z.object({ items: z.array(sessionListItemSchema), can_create: z.boolean(), supports_list_scope: z.boolean(), ...pageShape }),
)
export type ReviewSessionPage = z.infer<typeof sessionPageSchema>

export const runFloorInputSchema = z.object({
  offering_academic_info_id: int,
  floor_score: scoreText,
})

/** `RunInputs` — BẤT BIẾN; `floors` là ảnh chụp GIÁ TRỊ (P4). */
export const runInputsSchema = z.object({
  academic_year: int,
  session_version: int,
  floors: z.array(runFloorInputSchema),
  quota_table: quotaTableStateSchema,
  fee_gate_mode: z.string(),
  snapshot_at: isoTime,
  /** S1 — chỉ lượt của lần xét `list` có ba khoá này. */
  scope_kind: scopeKindSchema.optional(),
  member_count: int.optional(),
  member_set_sha256: z.string().optional(),
  /** S2 — số tối đa đã chụp lúc chạy. Chỉ lượt của lần xét `list`, và vắng ở lượt chạy trước khi có số tối đa. */
  session_caps: z.array(z.object({ offering_academic_info_id: int, max_admissions: int })).optional(),
  session_caps_unmatched: z.array(z.object({ major_label: z.string(), max_admissions: int })).optional(),
})

/** `RunSummary` (HĐ4 §3.3). */
export const runSummaryCountsSchema = z.object({
  rows_total: int,
  pool_total: int,
  tab_counts: countMap,
  reason_counts: countMap,
  flag_counts: countMap,
  warnings: z.array(z.string()),
})

export const quotaViewMajorSchema = z.object({
  offering_academic_info_id: int,
  offering_id: int.nullable(),
  major_code: z.string().nullable(),
  major_name: z.string().nullable(),
  offering_type: z.string().nullable(),
  group_id: int.nullable(),
  group_code: z.string().nullable(),
  annual_admission_quota: int.nullable(),
  floor_score: scoreText.nullable(),
  used_publish: int,
  used_approved: int,
  used: int,
  remaining: int.nullable(),
  state: z.string(),
  candidates: int,
  auto: int,
  needs_decision: int,
  offering_inactive: z.boolean(),
  major_inactive: z.boolean(),
})

export const quotaViewGroupSchema = z.object({
  group_id: int,
  code: z.string(),
  name: z.string(),
  ceiling: int,
  used_publish: int,
  used_approved: int,
  used: int,
  auto_in_run: int,
  /** Có thể ÂM — chỉ cảnh báo (QĐB:25); giao diện không tự tính lại. */
  remaining_after_auto: int,
  would_exceed: z.boolean(),
})

export const quotaViewSchema = z.object({
  majors: z.array(quotaViewMajorSchema),
  groups: z.array(quotaViewGroupSchema),
})

/** `RunOut` — E6 (202), E8. */
export const runSchema = z.preprocess(fillPreS1Run, z.object({
  id: int,
  session_id: int,
  kind: z.string(),
  status: z.string(),
  rule_version: z.string(),
  requested_by_user_id: int,
  requested_by_full_name: z.string().nullable(),
  requested_at: isoTime,
  started_at: isoTime.nullable(),
  finished_at: isoTime.nullable(),
  duration_ms: int.nullable(),
  error_code: z.string().nullable(),
  inputs: runInputsSchema,
  summary: runSummaryCountsSchema.nullable(),
  quota_view: quotaViewSchema.nullable(),
  /** Tính LÚC GET — xem `runSummarySchema`. */
  config_changed_since_run: z.boolean(),
  /** R20 — xem `runSummarySchema.rule_outdated`. */
  rule_outdated: z.boolean(),
  /** S1 — xem `runSummarySchema`. */
  input_outdated: z.boolean(),
  scope_kind: scopeKindSchema,
}).superRefine((run, ctx) => {
  checkRunScope(run, ctx)
  // `inputs` của lượt `list` có ĐỦ ba khoá, của lượt toàn năm vắng cả ba (kể cả `scope_kind: "year"`: máy chủ không gửi).
  if (run.inputs.scope_kind !== (run.scope_kind === "list" ? "list" : undefined)) contractIssue(ctx, ["inputs", "scope_kind"])
  for (const key of ["member_count", "member_set_sha256"] as const) {
    if ((run.inputs[key] !== undefined) !== (run.scope_kind === "list")) contractIssue(ctx, ["inputs", key])
  }
  for (const key of ["session_caps", "session_caps_unmatched"] as const) {
    if (run.inputs[key] !== undefined && run.scope_kind !== "list") contractIssue(ctx, ["inputs", key])
  }
}))
export type ReviewRun = z.infer<typeof runSchema>

/** Trang E7. `scope_kind` (S1, bổ sung 6) = phạm vi của lần xét ⇒ mọi lượt trong trang cùng phạm vi ấy. `supports_list_scope`: bổ sung 7. */
export const runPageSchema = z.preprocess(
  fillPreS1RunPage,
  z.object({
    items: z.array(runSummarySchema),
    scope_kind: scopeKindSchema,
    supports_list_scope: z.boolean(),
    ...pageShape,
  }).superRefine((page, ctx) => {
    page.items.forEach((run, i) => {
      if (run.scope_kind !== page.scope_kind) contractIssue(ctx, ["items", i, "scope_kind"])
    })
  }),
)
export type ReviewRunPage = z.infer<typeof runPageSchema>

export const documentGapsSchema = z.object({
  missing: z.array(z.string()),
  not_verified: z.array(z.string()),
})

export const consideredChoiceSchema = z.object({
  choice_id: int,
  display_order: int,
  offering_academic_info_id: int,
  offering_id: int,
  admission_path_id: int,
  major_code: z.string().nullable(),
  major_name: z.string().nullable(),
  offering_type: z.string().nullable(),
})

export const scorePartsSchema = z.object({
  subject_total: scoreText.nullable(),
  area: scoreText.nullable(),
  object: scoreText.nullable(),
  priority_total: scoreText.nullable(),
})

export const perChoiceSchema = z.object({
  choice_id: int,
  display_order: int,
  offering_academic_info_id: int.nullable(),
  status: z.string(),
  reason_codes: z.array(z.string()),
  review_total: scoreText.nullable(),
  floor_score: scoreText.nullable(),
  /** S2 — `null` ở dòng ghi trước khi có năm khoá này, hoặc khi máy xét không biết. */
  offering_id: nullIfAbsent(int),
  admission_path_id: nullIfAbsent(int),
  tuition_major_matches: nullIfAbsent(z.boolean()),
  offering_inactive: nullIfAbsent(z.boolean()),
  major_inactive: nullIfAbsent(z.boolean()),
})

/** Cờ A13 kèm năm + căn cứ (phụ lục kỹ thuật đợt 1 — trường thêm "không phá"). */
export const priorYearFindingSchema = z.object({
  year: int,
  basis: z.string(),
  status: z.string().nullable(),
})

/** `RowOut` — một em trong một lượt kiểm (E9). `full_name` / `unit_id` đọc LÚC GET; mọi trường khác bất biến. */
export const rowSchema = z.object({
  profile_id: int,
  /** `null` = hồ sơ không còn (HĐ4 §3.5). */
  full_name: z.string().nullable(),
  unit_id: int.nullable(),
  /** S7 — tên của CHÍNH đơn vị `unit_id`, đọc lúc GET; `null` khi `unit_id` `null`. */
  unit_name: z.string().nullable(),
  profile_status: z.string(),
  tab: z.string(),
  reason_codes: z.array(z.string()),
  flags: z.array(z.string()),
  decision_hints: z.array(z.string()),
  document_gaps: documentGapsSchema.nullable(),
  considered_choice: consideredChoiceSchema.nullable(),
  review_total: scoreText.nullable(),
  score_parts: scorePartsSchema.nullable(),
  floor_score: scoreText.nullable(),
  rank_in_major: int.nullable(),
  within_seats: z.boolean().nullable(),
  ethnic_priority_state: z.string().nullable(),
  per_choice: z.array(perChoiceSchema),
  prior_year_findings: z.array(priorYearFindingSchema),
  row_hash: z.string(),
  /** S2 — nhóm bằng điểm mà em đang ở, từng giới hạn; rỗng khi không có. */
  seat_ties: z.array(seatTieSchema).default([]),
})
export type ReviewRow = z.infer<typeof rowSchema>

/** E9 — trang dòng + `tab_counts` của CẢ lượt (không theo bộ lọc). */
export const rowPageSchema = z.object({
  items: z.array(rowSchema),
  ...pageShape,
  tab_counts: countMap,
})
export type ReviewRowPage = z.infer<typeof rowPageSchema>

// ───────────────────── E10 — học vụ cho màn nhập điểm sàn (phụ lục HĐ4 E10 §1.1, máy chủ S1 `FloorCandidatesOut`) ─────────────────────
/**
 * `FloorCandidateOut`. Ba cờ do MÁY CHỦ tính — giao diện KHÔNG suy luật (đính chính §3, đính chính 2):
 *  - `state` = `quota_state` (HĐ4 §4.10, mở rộng được ⇒ `z.string()`; lạ ⇒ chữ máy chủ);
 *  - `floor_applicable` = sàn CÓ tác dụng ở máy xét ⇒ nhóm "Cần nhập sàn" đọc CỜ này, không đọc `state`;
 *  - `floor_accepted` = E4 nhận học vụ này (CÙNG vị từ `review_floor_bad_member`) ⇒ chỉ dòng này có ô nhập và được gửi.
 * `floor_score` = mức ĐANG lưu ở CHÍNH lần xét này (`null` = chưa có sàn) — không có mức của lần xét khác (owner G10).
 * `annual_admission_quota`: `null` = chưa cấu hình, `0` = đóng tuyệt đối (HĐ4 §1.4).
 */
export const floorCandidateSchema = z.object({
  offering_academic_info_id: int,
  offering_id: int.nullable(),
  major_code: z.string().nullable(),
  major_name: z.string().nullable(),
  offering_type: z.string().nullable(),
  annual_admission_quota: int.nullable(),
  group_id: int.nullable(),
  group_code: z.string().nullable(),
  is_deleted: z.boolean(),
  offering_inactive: z.boolean(),
  major_inactive: z.boolean(),
  floor_score: scoreText.nullable(),
  state: z.string(),
  floor_applicable: z.boolean(),
  floor_accepted: z.boolean(),
})
export type ReviewFloorCandidate = z.infer<typeof floorCandidateSchema>

/**
 * `FloorCandidatesOut` — đọc trong MỘT ảnh chụp. `session_version` = `version` của lần xét CÙNG ảnh chụp với `items` ⇒ E4 gửi số
 * này (phụ lục E10 §1.1). `available_actions` CÙNG hàm `session_actions` với E3 / cổng ghi ⇒ chỉ soạn sàn khi có `edit_floors`.
 */
export const floorCandidatesSchema = z.object({
  session_id: int,
  academic_year: int,
  session_version: int,
  session_status: z.string(),
  available_actions: z.array(z.string()),
  quota_table: quotaTableStateSchema,
  items: z.array(floorCandidateSchema),
  state_counts: countMap,
})
export type ReviewFloorCandidates = z.infer<typeof floorCandidatesSchema>

// ───────────────────── S1 — thành viên của lần xét theo danh sách (hợp đồng S1 §4: M1, M2, M4) ─────────────────────
/** Câu, nhóm xử lý, bước tiếp theo do MÁY CHỦ viết — giao diện chỉ hiện. */
export const memberIssueSchema = z.object({
  code: z.string(),
  text: z.string(),
  detail: z.string().nullable(),
  owner_group: z.string(),
  owner_group_label: z.string(),
  next_step: z.string(),
})
export type ReviewMemberIssue = z.infer<typeof memberIssueSchema>

export const memberItemSchema = z.object({
  member_id: id,
  profile_id: id,
  profile_code: z.string(),
  full_name: z.string(),
  added_at: isoTime,
  /** `null` = người thêm chưa khai họ tên (cùng quy ước `*_by_full_name`). */
  added_by_full_name: z.string().nullable(),
  result: z.string(),
  result_label: z.string(),
  issues: z.array(memberIssueSchema),
  warnings: z.array(memberIssueSchema),
  can_remove: z.boolean(),
  /** S2 — kết quả cuối; `null` khi em chưa có kết quả, chưa kiểm, hoặc lượt kiểm đã cũ. Nhãn do máy chủ viết. */
  outcome: nullIfAbsent(z.string()),
  outcome_label: nullIfAbsent(z.string()),
  decision_source: nullIfAbsent(z.string()),
})
export type ReviewMember = z.infer<typeof memberItemSchema>

export const memberRunRefSchema = z.object({ id: int, finished_at: isoTime })

export const memberCountsSchema = z.object({
  passed: int,
  passed_with_warning: int,
  needs_decision: int,
  incomplete: int,
  not_passed: int,
  withdrawn: int,
  not_checked: int,
  action_needed: int,
})
export type ReviewMemberCounts = z.infer<typeof memberCountsSchema>

export const memberOwnerGroupSchema = z.object({ code: z.string(), label: z.string(), member_count: int })
export type ReviewMemberOwnerGroup = z.infer<typeof memberOwnerGroupSchema>

/** `MemberPageOut` (M1). `passed_total = null` ⇒ màn hiện "—", không tự cộng. */
export const memberPageSchema = z.object({
  session_id: int,
  session_version: int,
  run: memberRunRefSchema.nullable(),
  input_outdated: z.boolean(),
  rule_outdated: z.boolean(),
  notice: z.string().nullable(),
  member_count: int,
  member_limit: int,
  removed_count: int,
  passed_total: int.nullable(),
  counts: memberCountsSchema,
  owner_groups: z.array(memberOwnerGroupSchema),
  can_export: z.boolean(),
  export_blocked_text: z.string().nullable(),
  items: z.array(memberItemSchema),
  ...pageShape,
})
export type ReviewMemberPage = z.infer<typeof memberPageSchema>

/** M2 — `row` cùng khuôn E9, `null` khi chưa kiểm. `can_open_profile` — người đang xem mở được trang hồ sơ của em ấy hay bị từ chối. */
export const memberDetailSchema = z.object({
  item: memberItemSchema,
  run: memberRunRefSchema.nullable(),
  input_outdated: z.boolean(),
  row: rowSchema.nullable(),
  can_open_profile: z.boolean(),
  /** S2 — `null` khi `row` là `null`. */
  decision: nullIfAbsent(memberDecisionSchema),
})
export type ReviewMemberDetail = z.infer<typeof memberDetailSchema>

/** M4 — phản hồi KHÔNG lặp lại CCCD; màn ghép theo `line_no` với những gì người dùng đã dán. */
export const memberPreviewSchema = z.object({
  session_version: int,
  member_count: int,
  member_limit: int,
  ok_count: int,
  error_count: int,
  can_confirm: z.boolean(),
  rows: z.array(
    z.object({
      line_no: int,
      status: z.enum(["ok", "warning", "error"]),
      error_code: z.string().nullable(),
      text: z.string().nullable(),
      profile: z.object({ profile_id: id, profile_code: z.string(), full_name: z.string() }).nullable(),
    }),
  ),
})
export type ReviewMemberPreview = z.infer<typeof memberPreviewSchema>

// ───────────────────── đợt tuyển sinh cho hộp "Tạo lần xét" (route có sẵn `GET /api/v2/admin/years/{năm}/rounds`) ─────────────────────
/** CHỈ phần hộp thoại cần (bỏ qua trường khác). Đợt nào được chọn do MÁY CHỦ quyết (owner G1) — giao diện chỉ hiện nhãn. */
export const reviewRoundOptionSchema = z.object({
  id: id,
  round_code: z.string(),
  round_name: z.string(),
  is_active: z.boolean(),
  archived_at: z.string().nullable(),
})
export type ReviewRoundOption = z.infer<typeof reviewRoundOptionSchema>

export const reviewRoundListSchema = z.object({
  items: z.array(reviewRoundOptionSchema),
})
export type ReviewRoundList = z.infer<typeof reviewRoundListSchema>

// ───────────────────── danh mục câu lý do (R2 nhóm 1 — `GET /api/admission-config/review-reasons`) ─────────────────────
/**
 * `{mã: câu}` phẳng — câu của MÁY CHỦ (`admission_review_service.reason_catalog`: câu `BLOCK_REASONS` của cổng Hội đồng, viết hoa chữ
 * đầu, + `MISSING_GPA_OVERALL`). Một nguồn: giao diện KHÔNG chép bảng câu này.
 */
export const reviewReasonCatalogSchema = z.record(z.string(), z.string())
export type ReviewReasonCatalog = z.infer<typeof reviewReasonCatalogSchema>
