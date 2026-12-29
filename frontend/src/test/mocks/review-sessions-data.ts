/**
 * CHỈ cho test GĐ2-B (màn lần xét): dữ liệu GIẢ theo đúng hình máy chủ (`app/schemas/admission_review.py`, HĐ4 bản 4 §3, §9).
 * Không dữ liệu cá nhân (họ tên = `<họ tên>`). Mỗi hàm trả một đối tượng đủ trường; test ghi đè đúng trường cần.
 */
export const API = "http://localhost:8000"
/** Tiền tố E1–E9. */
export const RS = `${API}/api/admission-config/review-sessions`

type Obj = Record<string, unknown>

export function floorGia(over: Obj = {}): Obj {
  return {
    offering_academic_info_id: 41,
    floor_score: "15.00",
    major_code: "<mã>",
    major_name: "<tên ngành>",
    offering_type: "<loại hình>",
    annual_admission_quota: 30,
    group_code: "N1",
    is_deleted: false,
    updated_by_user_id: 1,
    updated_by_full_name: null,
    updated_at: "2026-11-24T02:05:00Z",
    ...over,
  }
}

export function runSummaryGia(over: Obj = {}): Obj {
  return {
    id: 11,
    kind: "evaluate",
    status: "done",
    rule_version: "gd2b-1",
    requested_by_user_id: 1,
    requested_by_full_name: null,
    requested_at: "2026-11-24T02:12:00Z",
    finished_at: "2026-11-24T02:12:14Z",
    duration_ms: 14000,
    tab_counts: { auto: 120, needs_decision: 8, not_passed: 31, ineligible: 57 },
    config_changed_since_run: false,
    rule_outdated: false,
    input_outdated: false,
    scope_kind: "year",
    ...over,
  }
}

/** `SessionOut` — lần xét nháp số 3 năm 2026, đủ ba hành động. */
export function sessionGia(over: Obj = {}): Obj {
  return {
    id: 3,
    academic_year: 2026,
    admission_round: { id: 7, round_code: "D2", round_name: "Đợt 2" },
    seq_no: 3,
    status: "draft",
    version: 2,
    created_by_user_id: 1,
    created_by_full_name: null,
    created_at: "2026-11-22T01:00:00Z",
    updated_at: "2026-11-24T02:05:00Z",
    cancelled_by_user_id: null,
    cancelled_by_full_name: null,
    cancelled_at: null,
    cancel_reason: null,
    quota_table: { status: "locked", version: 2, quota_fingerprint: "a".repeat(64) },
    floors: [floorGia()],
    latest_run: runSummaryGia(),
    latest_done_run_id: 11,
    available_actions: ["edit_floors", "run_evaluate", "cancel"],
    scope_kind: "year",
    old_decision: null,
    member_count: null,
    can_view_runs: true,
    locked_by_user_id: null,
    locked_by_full_name: null,
    locked_at: null,
    unlocked_by_user_id: null,
    unlocked_by_full_name: null,
    unlocked_at: null,
    unlock_reason: null,
    has_selections: false,
    ...over,
  }
}

/** HĐ4 §9 — phản hồi E5 (bản rút gọn của hợp đồng, điền đủ trường còn lại). */
export function sessionDaHuyGia(over: Obj = {}): Obj {
  return sessionGia({
    status: "cancelled",
    version: 3,
    floors: [],
    available_actions: [],
    cancelled_by_user_id: 1,
    cancelled_at: "2026-11-24T03:00:00Z",
    cancel_reason: "<lý do>",
    latest_done_run_id: 11,
    ...over,
  })
}

/** `SessionListItemOut`. */
export function listItemGia(over: Obj = {}): Obj {
  return {
    id: 3,
    academic_year: 2026,
    admission_round: { id: 7, round_code: "D2", round_name: "Đợt 2" },
    seq_no: 3,
    status: "draft",
    version: 2,
    created_by_user_id: 1,
    created_by_full_name: null,
    created_at: "2026-11-22T01:00:00Z",
    floor_count: 14,
    latest_run: runSummaryGia(),
    scope_kind: "year",
    old_decision: null,
    member_count: null,
    ...over,
  }
}

/** Khoá mà máy chủ S1 thêm vào phản hồi có sẵn. */
const KHOA_S1 = ["scope_kind", "old_decision", "member_count", "can_view_runs", "can_create", "supports_list_scope", "input_outdated"]

/** Khoá mà máy chủ S2 thêm vào phản hồi có sẵn. */
const KHOA_S2 = [
  "locked_by_user_id",
  "locked_by_full_name",
  "locked_at",
  "unlocked_by_user_id",
  "unlocked_by_full_name",
  "unlocked_at",
  "unlock_reason",
  "session_caps",
  "session_caps_unmatched",
  "seat_ties",
  "outcome",
  "outcome_label",
  "decision_source",
  "decision",
]
/** Như trên, nhưng tên khoá đã có nghĩa khác ở tầng ngoài ⇒ chỉ tính trong từng dòng của `per_choice`. */
const KHOA_S2_NGUYEN_VONG = [
  "offering_id",
  "admission_path_id",
  "tuition_major_matches",
  "offering_inactive",
  "major_inactive",
]

function boKhoa<T>(o: T, khoa: readonly string[], khoaNguyenVong: readonly string[] = []): T {
  const bo = (x: unknown, boThem: readonly string[]): unknown => {
    if (Array.isArray(x)) return x.map((y) => bo(y, boThem))
    if (x === null || typeof x !== "object") return x
    return Object.fromEntries(
      Object.entries(x)
        .filter(([k]) => !khoa.includes(k) && !boThem.includes(k))
        .map(([k, v]) => [k, bo(v, k === "per_choice" ? khoaNguyenVong : [])]),
    )
  }
  return bo(o, []) as T
}

/** Bỏ mọi khoá S2 (ở mọi tầng) khỏi một phản hồi ⇒ đúng thân mà máy chủ trước S2 trả. */
export function truocS2Gia<T>(o: T): T {
  return boKhoa(o, KHOA_S2, KHOA_S2_NGUYEN_VONG)
}

/** Bỏ mọi khoá S1 và S2 khỏi một phản hồi ⇒ đúng thân mà máy chủ trước S1 (`97021f47`) trả. `themKhoa` = bỏ thêm khoá có trước S1. */
export function truocS1Gia<T>(o: T, themKhoa: readonly string[] = []): T {
  return boKhoa(truocS2Gia(o), [...KHOA_S1, ...themKhoa])
}

/** Trang (HĐ4 §1.6). `can_create` chỉ E2 đọc, `scope_kind` chỉ E7 đọc, `supports_list_scope` cả hai (S1); trang khác bỏ qua. */
export function pageGia(items: Obj[], over: Obj = {}): Obj {
  return {
    items,
    can_create: true,
    supports_list_scope: true,
    scope_kind: "year",
    total: items.length,
    page: 1,
    page_size: 20,
    total_pages: items.length ? 1 : 0,
    ...over,
  }
}

/** `RunOut` — lượt 11 đã xong. */
export function runGia(over: Obj = {}): Obj {
  return {
    id: 11,
    session_id: 3,
    kind: "evaluate",
    status: "done",
    rule_version: "gd2b-1",
    requested_by_user_id: 1,
    requested_by_full_name: null,
    requested_at: "2026-11-24T02:12:00Z",
    started_at: "2026-11-24T02:12:00Z",
    finished_at: "2026-11-24T02:12:14Z",
    duration_ms: 14000,
    error_code: null,
    inputs: {
      academic_year: 2026,
      session_version: 2,
      floors: [{ offering_academic_info_id: 41, floor_score: "15.00" }],
      quota_table: { status: "locked", version: 2, quota_fingerprint: "a".repeat(64) },
      fee_gate_mode: "legacy",
      snapshot_at: "2026-11-24T02:12:00Z",
    },
    summary: {
      rows_total: 216,
      pool_total: 216,
      tab_counts: { auto: 120, needs_decision: 8, not_passed: 31, ineligible: 57 },
      reason_counts: { tie_at_last_seat: 3 },
      flag_counts: {},
      warnings: [],
    },
    quota_view: {
      majors: [
        {
          offering_academic_info_id: 41,
          offering_id: 12,
          major_code: "<mã>",
          major_name: "<tên ngành>",
          offering_type: "<loại hình>",
          group_id: 5,
          group_code: "N1",
          annual_admission_quota: 30,
          floor_score: "15.00",
          used_publish: 0,
          used_approved: 0,
          used: 0,
          remaining: 30,
          state: "ok",
          candidates: 40,
          auto: 30,
          needs_decision: 2,
          offering_inactive: false,
          major_inactive: false,
        },
      ],
      groups: [
        {
          group_id: 5,
          code: "N1",
          name: "<nhóm>",
          ceiling: 100,
          used_publish: 0,
          used_approved: 0,
          used: 0,
          auto_in_run: 30,
          remaining_after_auto: -2,
          would_exceed: true,
        },
      ],
    },
    config_changed_since_run: false,
    rule_outdated: false,
    input_outdated: false,
    scope_kind: "year",
    ...over,
  }
}

/** HĐ4 §9 — E9 dòng `ineligible` vì mất cấu hình giấy. */
export const E9_MAT_CAU_HINH_GIAY: Obj = {
  profile_id: 1003,
  full_name: "<họ tên>",
  unit_id: 4,
  unit_name: null,
  profile_status: "submitted",
  tab: "ineligible",
  reason_codes: ["document_config_missing"],
  flags: [],
  decision_hints: [],
  document_gaps: null,
  considered_choice: null,
  review_total: null,
  score_parts: null,
  floor_score: null,
  rank_in_major: null,
  within_seats: null,
  ethnic_priority_state: null,
  per_choice: [],
  prior_year_findings: [],
  row_hash: "b".repeat(64),
  seat_ties: [],
}

/** HĐ4 §9 — E9 dòng `ineligible` vì giấy bắt buộc chưa có dòng + một giấy chưa duyệt. */
export const E9_THIEU_GIAY: Obj = {
  ...E9_MAT_CAU_HINH_GIAY,
  profile_id: 1004,
  profile_status: "resubmitted",
  reason_codes: ["mandatory_document_missing", "mandatory_document_not_verified"],
  document_gaps: { missing: ["hoc_ba_thpt"], not_verified: ["giay_khai_sinh"] },
}

/** HĐ4 §9 — E9 dòng `needs_decision` (bằng điểm ở chỗ cuối). */
export const E9_BANG_DIEM_CHO_CUOI: Obj = {
  profile_id: 1001,
  full_name: "<họ tên>",
  unit_id: 4,
  unit_name: null,
  profile_status: "submitted",
  tab: "needs_decision",
  reason_codes: ["tie_at_last_seat"],
  flags: [],
  document_gaps: null,
  decision_hints: ["admit_over_major_quota", "consider_next_choice"],
  considered_choice: {
    choice_id: 5001,
    display_order: 1,
    offering_academic_info_id: 41,
    offering_id: 12,
    admission_path_id: 88,
    major_code: "<mã>",
    major_name: "<tên ngành>",
    offering_type: "<loại hình>",
  },
  review_total: "18.50",
  score_parts: { subject_total: "17.00", area: "0.50", object: "1.00", priority_total: "1.50" },
  floor_score: "15.00",
  rank_in_major: 40,
  within_seats: false,
  ethnic_priority_state: "full_evidence",
  per_choice: [
    {
      choice_id: 5001,
      display_order: 1,
      offering_academic_info_id: 41,
      status: "passed_floor",
      reason_codes: [],
      review_total: "18.50",
      floor_score: "15.00",
      offering_id: 12,
      admission_path_id: 88,
      tuition_major_matches: true,
      offering_inactive: false,
      major_inactive: false,
    },
    {
      choice_id: 5002,
      display_order: 2,
      offering_academic_info_id: 57,
      status: "not_considered",
      reason_codes: [],
      review_total: null,
      floor_score: null,
      offering_id: 13,
      admission_path_id: 89,
      tuition_major_matches: null,
      offering_inactive: false,
      major_inactive: false,
    },
  ],
  prior_year_findings: [],
  row_hash: "c".repeat(64),
  seat_ties: [{ limit: "major_quota", seats: 1, tied: 3 }],
}

/** HĐ4 §9 — thân 400 của E4 khi học vụ vừa bị dời năm. */
export const E4_BAD_MEMBER_BODY: Obj = {
  reason_code: "review_floor_bad_member",
  offering_academic_info_ids: [41],
  detail: "Có học vụ không thuộc năm 2026 (không tồn tại, đã xoá, hoặc khác năm).",
  error_code: "VALIDATION_ERROR",
}

/** E10 — một `FloorCandidateOut` (phụ lục HĐ4 E10 §1.4, dòng đầu: có sàn 15.00, cần sàn, E4 nhận). */
export function floorCandidateGia(over: Obj = {}): Obj {
  return {
    offering_academic_info_id: 41,
    offering_id: 12,
    major_code: "<mã>",
    major_name: "<tên ngành>",
    offering_type: "<loại hình>",
    annual_admission_quota: 30,
    group_id: 5,
    group_code: "N1",
    is_deleted: false,
    offering_inactive: false,
    major_inactive: false,
    floor_score: "15.00",
    state: "ok",
    floor_applicable: true,
    floor_accepted: true,
    ...over,
  }
}

/** E10 — `FloorCandidatesOut` của lần xét 3 năm 2026 (phụ lục HĐ4 E10 §1.4). `items` mặc định: một dòng có sàn. */
export function floorCandidatesGia(over: Obj = {}): Obj {
  return {
    session_id: 3,
    academic_year: 2026,
    session_version: 2,
    session_status: "draft",
    available_actions: ["edit_floors", "run_evaluate", "cancel"],
    quota_table: { status: "locked", version: 2, quota_fingerprint: "a".repeat(64) },
    items: [floorCandidateGia()],
    state_counts: { ok: 1, quota_closed: 0, quota_not_configured: 0, floor_missing: 0, group_missing: 0, deleted: 0 },
    ...over,
  }
}

/** Đợt của một năm — hình `AdmissionRoundResponse` (route có sẵn). */
export function roundGia(over: Obj = {}): Obj {
  return {
    id: 7,
    academic_year: 2026,
    round_code: "D2",
    round_name: "Đợt 2",
    start_date: null,
    end_date: null,
    is_active: true,
    archived_at: null,
    extended_at: null,
    extended_by_user_id: null,
    extension_reason: null,
    allow_multi_nv: false,
    confirm_expiry_hours: 168,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    ...over,
  }
}

/** Lựa chọn của Ban thư ký (GĐ2-C C2 — `SelectionView`) — cho ca "ghi lựa chọn cũng làm mới lần xét". */
export function luaChonGia(over: Obj = {}): Obj {
  return {
    id: 1,
    session_id: 3,
    profile_id: 1001,
    question: "seat",
    kind: "consider_next_choice",
    choice_id: 5002,
    based_on_run_id: 11,
    based_on_row_hash: "c".repeat(64),
    decided_by_user_id: 1,
    decided_by_username: null,
    decided_by_full_name: null,
    decided_at: "2026-11-24T03:00:00Z",
    note: null,
    supersedes_id: null,
    is_stale: false,
    stale_reasons: [],
    ...over,
  }
}

// ═══════════════════════════ S1 — lần xét theo danh sách (hợp đồng S1 §3–§4) ═══════════════════════════
/** `SessionOut` của lần xét `list` nháp, người xem là Admin. */
export function sessionDanhSachGia(over: Obj = {}): Obj {
  return sessionGia({
    scope_kind: "list",
    old_decision: { number: "1786", signed_on: "2026-08-12" },
    member_count: 2,
    latest_run: runSummaryGia({ scope_kind: "list" }),
    available_actions: ["edit_members", "edit_old_decision", "edit_floors", "run_evaluate", "cancel"],
    ...over,
  })
}

/** `RunOut` của lần xét `list`: `inputs` có thêm ba khoá S1, hai khoá S2. */
export function runDanhSachGia(over: Obj = {}): Obj {
  const inputs = {
    ...(runGia().inputs as Obj),
    scope_kind: "list",
    member_count: 2,
    member_set_sha256: "b".repeat(64),
    session_caps: [{ offering_academic_info_id: 41, max_admissions: 3 }],
    session_caps_unmatched: [],
  }
  return runGia({ scope_kind: "list", inputs, ...over })
}

export function memberIssueGia(over: Obj = {}): Obj {
  return {
    code: "mandatory_document_not_verified",
    text: "Giấy bắt buộc chờ duyệt",
    detail: "Học bạ; Bằng tốt nghiệp",
    owner_group: "document_reviewer",
    owner_group_label: "Người duyệt giấy",
    next_step: "Mở hồ sơ để duyệt từng giấy.",
    ...over,
  }
}

/** `MemberItemOut`. */
export function memberGia(over: Obj = {}): Obj {
  return {
    member_id: 501,
    profile_id: 131,
    profile_code: "HS-2026-00131",
    full_name: "<họ tên>",
    added_at: "2026-12-23T01:00:00Z",
    added_by_full_name: null,
    result: "incomplete",
    result_label: "Chưa đủ",
    issues: [memberIssueGia()],
    warnings: [],
    can_remove: true,
    outcome: null,
    outcome_label: "Chưa có kết quả",
    decision_source: null,
    ...over,
  }
}

/** `MemberDetailOut` (M2) — em chưa có dòng ở lượt mới nhất ⇒ `row`, `decision` là `null`. */
export function memberDetailGia(over: Obj = {}): Obj {
  return { item: memberGia(), run: null, input_outdated: false, row: null, can_open_profile: true, decision: null, ...over }
}

/** `MemberPageOut` (M1). */
export function memberPageGia(over: Obj = {}): Obj {
  const items = (over.items as Obj[] | undefined) ?? [memberGia()]
  return {
    session_id: 3,
    session_version: 2,
    run: { id: 11, finished_at: "2026-11-24T02:12:14Z" },
    input_outdated: false,
    rule_outdated: false,
    notice: null,
    member_count: 2,
    member_limit: 1000,
    removed_count: 0,
    passed_total: 1,
    counts: {
      passed: 1,
      passed_with_warning: 0,
      needs_decision: 0,
      incomplete: 1,
      not_passed: 0,
      withdrawn: 0,
      not_checked: 0,
      action_needed: 1,
    },
    owner_groups: [
      { code: "document_reviewer", label: "Người duyệt giấy", member_count: 1 },
      { code: "accountant", label: "Kế toán", member_count: 0 },
      { code: "profile_officer", label: "Cán bộ hồ sơ", member_count: 0 },
      { code: "secretary", label: "Ban thư ký", member_count: 0 },
      { code: "school_decision", label: "Trường cân nhắc", member_count: 0 },
      { code: "admin", label: "Admin", member_count: 0 },
    ],
    can_export: true,
    export_blocked_text: null,
    items,
    total: items.length,
    page: 1,
    page_size: 50,
    total_pages: items.length ? 1 : 0,
    ...over,
  }
}

/** M4 — xem trước: một dòng nhận, một dòng cảnh báo. */
export function memberPreviewGia(over: Obj = {}): Obj {
  return {
    session_version: 2,
    member_count: 0,
    member_limit: 1000,
    ok_count: 2,
    error_count: 0,
    can_confirm: true,
    rows: [
      {
        line_no: 1,
        status: "ok",
        error_code: null,
        text: null,
        profile: { profile_id: 131, profile_code: "HS-2026-00131", full_name: "<họ tên>" },
      },
      {
        line_no: 2,
        status: "warning",
        error_code: "in_other_draft_list",
        text: "Em đang ở một lần xét theo danh sách khác còn nháp.",
        profile: { profile_id: 140, profile_code: "HS-2026-00140", full_name: "<họ tên>" },
      },
    ],
    ...over,
  }
}

// ═══════════════════════════ S2 — kết quả cuối, bảng tổng, số em trên Quyết định cũ ═══════════════════════════
/** `SessionOut` của lần xét `list` đã khoá. */
export function sessionDaKhoaGia(over: Obj = {}): Obj {
  return sessionDanhSachGia({
    status: "locked",
    version: 5,
    available_actions: [],
    locked_by_user_id: 1,
    locked_by_full_name: "<họ tên>",
    locked_at: "2026-12-29T03:00:00Z",
    ...over,
  })
}

/** `MajorRefOut`. */
export function majorRefGia(over: Obj = {}): Obj {
  return {
    offering_academic_info_id: 41,
    major_code: "<mã>",
    major_name: "<tên ngành>",
    degree_level: "Cao đẳng",
    offering_type: "<loại hình>",
    ...over,
  }
}

/** `QuestionOptionOut`. */
export function optionGia(over: Obj = {}): Obj {
  return { kind: "admit_over_major_quota", label: "Cho trúng", note_required: false, enabled: true, blocked_text: null, ...over }
}

/** `QuestionOut` — câu về chỗ, chưa trả lời. */
export function questionGia(over: Obj = {}): Obj {
  return {
    question: "seat",
    text: "Có nhận em này vào chỗ còn lại không?",
    required: true,
    in_advance: false,
    answer: null,
    options: [optionGia(), optionGia({ kind: "consider_next_choice", label: "Xét nguyện vọng kế" })],
    can_clear: false,
    ...over,
  }
}

/** `QuestionOut` — câu "loại", luôn có và không bắt buộc. */
export function questionLoaiGia(over: Obj = {}): Obj {
  return questionGia({
    question: "exclude",
    text: "Có loại em này khỏi lần xét không?",
    required: false,
    options: [optionGia({ kind: "exclude_this_session", label: "Loại khỏi lần này", note_required: true })],
    ...over,
  })
}

/** `AdjustmentOut` — Admin cho vào được ở nguyện vọng 1. */
export function adjustmentGia(over: Obj = {}): Obj {
  return {
    current: null,
    add_choices: [{ choice_id: 5001, major: majorRefGia(), review_total: "18.50", floor_score: "15.00" }],
    can_add: true,
    add_blocked_text: null,
    add_warnings: ["Bằng điểm ở chỗ cuối của chỉ tiêu ngành: nhóm 3 em, còn 1 chỗ."],
    answers_needed: [],
    can_remove: true,
    remove_blocked_text: null,
    can_clear: false,
    ...over,
  }
}

/** `MemberDecisionOut` — em bằng điểm ở chỗ cuối, Ban thư ký chưa trả lời; người xem là Admin. Khớp `E9_BANG_DIEM_CHO_CUOI`. */
export function decisionGia(over: Obj = {}): Obj {
  return {
    based_on_run_id: 11,
    row_hash: "c".repeat(64),
    last_selection_id: null,
    seat_ties: [{ limit: "major_quota", seats: 1, tied: 3 }],
    outcome: null,
    decision_source: null,
    final_choice_id: null,
    questions: [questionGia(), questionLoaiGia()],
    adjustment: adjustmentGia(),
    rule_outdated: false,
    can_answer: true,
    can_adjust: true,
    ...over,
  }
}

/** `CapTotalsOut` — khớp: trên giấy 3 = trong danh sách 2 + đã bỏ có lý do 1. */
export function capTotalsGia(over: Obj = {}): Obj {
  return { paper_total: 3, member_count: 2, removed_counted: 1, removed_as_mistake: 0, compared: true, matches: true, ...over }
}

/** `OutcomeMajorOut`. */
export function outcomeMajorGia(over: Obj = {}): Obj {
  return {
    ...majorRefGia(),
    admitted: 1,
    excluded: 0,
    undecided: 1,
    in_list: 2,
    removed_counted: 1,
    session_cap: 3,
    cap_differs: false,
    annual_admission_quota: 30,
    used: 10,
    seats_left: 20,
    tie_seats_left: 0,
    ...over,
  }
}

/** `BlockerOut` — chặn cả đề xuất lẫn khoá, nêu một em. */
export function blockerGia(over: Obj = {}): Obj {
  return {
    code: "answer_missing",
    question: "seat",
    cause: null,
    major: null,
    group_id: null,
    blocks_proposal: true,
    blocks_lock: true,
    owner_group: "secretary",
    owner_group_label: "Ban thư ký",
    text: "1 em chưa có câu trả lời về chỗ còn lại.",
    next_step: 'Trả lời câu còn thiếu, hoặc chọn "Loại khỏi lần này".',
    profiles: [{ profile_id: 131, profile_code: "HS-2026-00131", note: null }],
    ...over,
  }
}

/** `OutcomeOut` — 1 em trúng, 1 em chưa có kết quả, một điều vướng. Bước đề xuất và khoá chưa mở ⇒ hai nút luôn tắt. */
export function outcomeGia(over: Obj = {}): Obj {
  return {
    session_id: 3,
    session_version: 2,
    status: "draft",
    run: { id: 11, finished_at: "2026-11-24T02:12:14Z" },
    run_usable: true,
    totals: capTotalsGia(),
    admitted: 1,
    excluded: 0,
    undecided: 1,
    majors: [outcomeMajorGia()],
    other_on_paper: null,
    groups: [{ group_id: 5, code: "N1", name: "<nhóm>", ceiling: 100, used: 10, held: 0, admitted: 1, would_exceed: false }],
    paths: [{ admission_path_id: 88, name: "<đường xét>", major: majorRefGia(), quota: 20, used: 10, admitted: 1, would_exceed: false }],
    blockers: [blockerGia()],
    proposal: null,
    lock: null,
    can_propose: false,
    propose_blocked_text: "Phần mềm chưa mở bước đề xuất và khoá lần xét.",
    can_lock: false,
    lock_blocked_text: "Phần mềm chưa mở bước đề xuất và khoá lần xét.",
    available_actions: ["edit_members", "edit_old_decision", "edit_floors", "edit_caps", "run_evaluate", "cancel", "select", "adjust"],
    ...over,
  }
}

/** `CapRowOut`. */
export function capRowGia(over: Obj = {}): Obj {
  return { ...majorRefGia(), max_admissions: 3, in_list: 2, removed_counted: 1, differs: false, ...over }
}

/** `RemovedMemberOut`. */
export function removedMemberGia(over: Obj = {}): Obj {
  return {
    member_id: 502,
    profile_id: 132,
    profile_code: "HS-2026-00132",
    full_name: "<họ tên>",
    removed_at: "2026-12-24T01:00:00Z",
    removed_by_full_name: null,
    remove_reason: "<lý do>",
    removed_as_mistake: false,
    can_correct_mark: true,
    ...over,
  }
}

/** `CapsOut` — một ngành đã nhập số, một em đã bỏ. */
export function capsGia(over: Obj = {}): Obj {
  return {
    session_id: 3,
    session_version: 2,
    available_actions: ["edit_members", "edit_old_decision", "edit_floors", "edit_caps", "run_evaluate", "cancel", "select", "adjust"],
    has_old_decision: true,
    rows: [capRowGia()],
    paper_only: [],
    other_on_paper: null,
    other_majors: [majorRefGia({ offering_academic_info_id: 57, major_name: "<ngành khác>" })],
    totals: capTotalsGia(),
    removed_members: [removedMemberGia()],
    ...over,
  }
}
