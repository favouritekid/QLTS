/**
 * GĐ2-B F0 — bảng lỗi chung (thiết kế §5) chạy THEO BẢNG: mỗi dòng HĐ4 §5 một ca (thân lỗi đúng hình máy chủ
 * `admission_review_errors.py` + `exception_handlers.py`), cộng đóng băng HAI tầng qua khoá `code`, 403 không lộ câu Casbin,
 * mất kết nối ở route ghi ⇒ "chưa rõ". Rẽ nhánh theo MÃ, không theo chữ `detail`.
 *
 * Cùng tệp: nhãn trạng thái / hành động / tab — giá trị lạ hiện chữ máy chủ hoặc bị bỏ qua (HĐ4 §1.8).
 */
import { AxiosError, AxiosHeaders } from "axios"
import { describe, expect, it } from "vitest"

import { z } from "zod"

import { RefreshFailure, markSessionKeptAlive } from "@/lib/api/refresh"
import {
  NOT_WRITTEN,
  detachedWriteErrorMessage,
  reloadState,
  writeError,
  type ReadState,
  type ReloadState,
} from "@/lib/review-sessions/member-messages"
import { E4_BAD_MEMBER_BODY } from "@/test/mocks/review-sessions-data"

import {
  CONFIG_CHANGED_BANNER,
  CONFIG_CHANGED_FACT,
  RUN_CONFIG_CHANGED_BANNER,
  RUN_CONFIG_CHANGED_FACT,
  configChangedNotice,
  BAD_RESPONSE,
  FORBIDDEN_MESSAGE,
  FROZEN_MESSAGE,
  INVALID_MESSAGE,
  MEMBER_NOT_FOUND_MESSAGE,
  NETWORK_DOWN,
  RATE_LIMITED_MESSAGE,
  REVIEW_KNOWN_ERROR_CODES,
  REVIEW_KNOWN_REASON_CODES,
  ROW_NOT_FOUND_MESSAGE,
  RUN_NOT_FOUND_MESSAGE,
  RUN_NOT_STARTED,
  SERVER_FAILED,
  SESSION_NOT_FOUND_MESSAGE,
  SESSION_NOT_RENEWED_MESSAGE,
  UNAUTHORIZED_MESSAGE,
  describeReviewSessionError,
  durationLabel,
  feeGateModeLabel,
  isAccessLost,
  knownSessionActions,
  loadedAtLabel,
  quotaTableHref,
  roundStateLabel,
  runFailedMessage,
  runRunningFor,
  runSubmitErrorMessage,
  runWarningLabel,
  sessionStatusLabel,
  tabCountEntries,
  userRef,
  writeUncertainMessage,
  type ReviewErrorKind,
} from "./messages"

function loi(status: number, data: unknown): AxiosError {
  return new AxiosError("x", "ERR", undefined, undefined, {
    status,
    statusText: "",
    headers: {},
    config: { headers: new AxiosHeaders() },
    data,
  })
}

function matKetNoi(): AxiosError {
  return new AxiosError("Network Error", "ERR_NETWORK", { headers: new AxiosHeaders() })
}

/** Câu `detail` GIẢ của máy chủ — ca "mã đã biết" phải hiện NGUYÊN câu này. */
const D = (s: string) => `Câu máy chủ: ${s}`

interface Dong {
  ten: string
  loi: AxiosError
  kind: ReviewErrorKind
  message: string
}

/** HĐ4 §5 — từng dòng (thứ tự của hợp đồng). */
const BANG_HD4_5: Dong[] = [
  {
    ten: "400 review_round_invalid (E1)",
    loi: loi(400, { reason_code: "review_round_invalid", admission_round_id: 7, detail: D("đợt"), error_code: "VALIDATION_ERROR" }),
    kind: "known",
    message: D("đợt"),
  },
  {
    // Phụ lục HĐ4 E10 §2 (S1, owner G1 (c)) — thiếu mã này trong bộ nhận diện ⇒ "Có lỗi (mã: VALIDATION_ERROR)." (rà F01-5).
    ten: "400 review_round_archived (E1, phụ lục S1 — đợt đã lưu trữ)",
    loi: loi(400, {
      reason_code: "review_round_archived",
      admission_round_id: 9,
      detail:
        "Đợt tuyển sinh này đã lưu trữ — không tạo lần xét trên đợt đã lưu trữ. Khôi phục đợt hoặc chọn đợt khác rồi làm lại.",
      error_code: "VALIDATION_ERROR",
    }),
    kind: "known",
    message:
      "Đợt tuyển sinh này đã lưu trữ — không tạo lần xét trên đợt đã lưu trữ. Khôi phục đợt hoặc chọn đợt khác rồi làm lại.",
  },
  {
    ten: "400 review_floor_duplicate (E4)",
    loi: loi(400, {
      reason_code: "review_floor_duplicate",
      duplicate_offering_academic_info_ids: [41],
      detail: D("trùng"),
      error_code: "VALIDATION_ERROR",
    }),
    kind: "known",
    message: D("trùng"),
  },
  {
    ten: "400 review_floor_bad_member (E4, ví dụ HĐ4 §9)",
    loi: loi(400, E4_BAD_MEMBER_BODY),
    kind: "known",
    message: "Có học vụ không thuộc năm 2026 (không tồn tại, đã xoá, hoặc khác năm).",
  },
  // S2 — mã 400 dùng chung `VALIDATION_ERROR` ⇒ nhận theo `reason_code`.
  ...["review_cap_duplicate", "review_cap_bad_member", "member_mark_unchanged", "selection_kind_not_applicable", "admin_add_in_force",
    "adjustment_not_needed", "adjustment_hard_limit", "selection_reason_required", "based_on_run_id_required"].map((ma): Dong => ({
    ten: `400 ${ma} (S2)`,
    loi: loi(400, { reason_code: ma, detail: D(ma), error_code: "VALIDATION_ERROR" }),
    kind: "known",
    message: D(ma),
  })),
  { ten: "401", loi: loi(401, { detail: "Not authenticated" }), kind: "unauthorized", message: UNAUTHORIZED_MESSAGE },
  {
    ten: "403 PERMISSION_DENIED (câu Casbin tiếng Anh KHÔNG hiện)",
    loi: loi(403, { detail: "Permission denied: admin role required for /api/admission-config", error_code: "PERMISSION_DENIED" }),
    kind: "forbidden",
    message: FORBIDDEN_MESSAGE,
  },
  // Cùng mã HTTP với hết quyền, nhưng là chuyện của phiên.
  ...["CSRF_TOKEN_MISSING", "CSRF_HEADER_MISSING", "CSRF_TOKEN_INVALID", "CSRF_ORIGIN_INVALID", "CSRF_REFERER_INVALID"].map(
    (ma): Dong => ({
      ten: `403 ${ma}`,
      loi: loi(403, { detail: "CSRF validation failed", error_code: ma }),
      kind: "unauthorized",
      message: SESSION_NOT_RENEWED_MESSAGE,
    }),
  ),
  {
    ten: "404 review_session_not_found",
    loi: loi(404, { reason_code: "review_session_not_found", detail: D("404"), error_code: "RESOURCE_NOT_FOUND" }),
    kind: "not_found",
    message: SESSION_NOT_FOUND_MESSAGE,
  },
  {
    ten: "404 review_run_not_found",
    loi: loi(404, { reason_code: "review_run_not_found", detail: D("404"), error_code: "RESOURCE_NOT_FOUND" }),
    kind: "not_found",
    message: RUN_NOT_FOUND_MESSAGE,
  },
  {
    ten: "404 review_member_not_found (S1)",
    loi: loi(404, { reason_code: "review_member_not_found", detail: D("404"), error_code: "RESOURCE_NOT_FOUND" }),
    kind: "not_found",
    message: MEMBER_NOT_FOUND_MESSAGE,
  },
  {
    ten: "404 selection_row_not_found (S2 — em không có trong lượt kiểm mới nhất, lần xét vẫn còn)",
    loi: loi(404, { reason_code: "selection_row_not_found", detail: D("404"), error_code: "RESOURCE_NOT_FOUND" }),
    kind: "not_found",
    message: ROW_NOT_FOUND_MESSAGE,
  },
  // S2 — mã 409 KHÔNG mở đầu bằng `REVIEW_`: thiếu ở bộ nhận diện thì người bấm chỉ thấy "Có lỗi (mã: …)".
  ...["SELECTION_STALE", "SELECTION_CHANGED", "SELECTION_RUN_RULE_OUTDATED", "RUN_INPUT_OUTDATED", "MEMBER_MARK_NOT_LATEST"].map(
    (ma): Dong => ({
      ten: `409 ${ma} (S2)`,
      loi: loi(409, { reason_code: ma.toLowerCase(), detail: D(ma), error_code: ma }),
      kind: "known",
      message: D(ma),
    }),
  ),
  {
    ten: "409 REVIEW_QUOTA_TABLE_MISSING",
    loi: loi(409, { reason_code: "review_quota_table_missing", academic_year: 2027, detail: D("thiếu bảng"), error_code: "REVIEW_QUOTA_TABLE_MISSING" }),
    kind: "known",
    message: D("thiếu bảng"),
  },
  {
    ten: "409 REVIEW_SESSION_STALE",
    loi: loi(409, { reason_code: "review_session_stale", current_version: 5, detail: D("cũ"), error_code: "REVIEW_SESSION_STALE" }),
    kind: "known",
    message: D("cũ"),
  },
  {
    ten: "409 REVIEW_SESSION_NOT_DRAFT (đường trigger: không có `status`)",
    loi: loi(409, { reason_code: "review_session_not_draft", detail: D("không nháp"), error_code: "REVIEW_SESSION_NOT_DRAFT" }),
    kind: "known",
    message: D("không nháp"),
  },
  {
    ten: "409 REVIEW_RUN_IN_PROGRESS",
    loi: loi(409, { reason_code: "review_run_in_progress", detail: D("đang chạy"), error_code: "REVIEW_RUN_IN_PROGRESS" }),
    kind: "known",
    message: D("đang chạy"),
  },
  {
    ten: "409 REVIEW_RUN_NOT_DONE",
    loi: loi(409, { reason_code: "review_run_not_done", status: "running", detail: D("chưa xong"), error_code: "REVIEW_RUN_NOT_DONE" }),
    kind: "known",
    message: D("chưa xong"),
  },
  {
    ten: "409 ACADEMIC_INFO_IN_REVIEW_FLOOR (không reason_code)",
    loi: loi(409, { detail: D("dời năm"), error_code: "ACADEMIC_INFO_IN_REVIEW_FLOOR" }),
    kind: "known",
    message: D("dời năm"),
  },
  {
    ten: "422 VALIDATION_ERROR (errors[] đọc được để tô ô)",
    loi: loi(422, {
      detail: "Dữ liệu gửi lên chưa hợp lệ.",
      error_code: "VALIDATION_ERROR",
      errors: [{ loc: ["body", "reason"], msg: "Value error" }],
    }),
    kind: "invalid",
    message: INVALID_MESSAGE,
  },
  { ten: "429", loi: loi(429, { detail: "Rate limit exceeded: 300 per 1 hour" }), kind: "rate_limited", message: RATE_LIMITED_MESSAGE },
  {
    ten: "503 REVIEW_CONFIG_UNAVAILABLE / fee_gate_mode_invalid",
    loi: loi(503, { reason_code: "fee_gate_mode_invalid", detail: D("cổng học phí"), error_code: "REVIEW_CONFIG_UNAVAILABLE" }),
    kind: "known",
    message: D("cổng học phí"),
  },
  {
    ten: "503 REVIEW_CONFIG_UNAVAILABLE / residence_proof_doc_type_missing",
    loi: loi(503, { reason_code: "residence_proof_doc_type_missing", detail: D("cư trú"), error_code: "REVIEW_CONFIG_UNAVAILABLE" }),
    kind: "known",
    message: D("cư trú"),
  },
  {
    ten: "503 PRIORITY_RATE_NOT_CONFIGURED",
    loi: loi(503, {
      table: "priority_area",
      academic_year: 2026,
      missing_codes: ["KV1"],
      detail: D("mức ưu tiên"),
      error_code: "PRIORITY_RATE_NOT_CONFIGURED",
    }),
    kind: "known",
    message: D("mức ưu tiên"),
  },
  {
    ten: "503 mã người dùng đọc được của toast chung (S2 — một nguồn với `handleApiError`)",
    loi: loi(503, { detail: D("nhật ký"), error_code: "AUDIT_TRAIL_UNAVAILABLE" }),
    kind: "known",
    message: D("nhật ký"),
  },
  {
    ten: "503 đóng băng tầng ứng dụng (khoá `code`, không error_code)",
    loi: loi(503, { detail: "Admission frozen", code: "ADMISSION_FROZEN", frozen_prefix: "/api/admission-config" }),
    kind: "frozen",
    message: FROZEN_MESSAGE,
  },
  {
    ten: "503 đóng băng tầng nginx",
    loi: loi(503, { detail: "frozen", code: "NGINX_ADMISSION_FROZEN" }),
    kind: "frozen",
    message: FROZEN_MESSAGE,
  },
  {
    ten: "500 INTERNAL_ERROR",
    loi: loi(500, { detail: "Internal server error", error_code: "INTERNAL_ERROR" }),
    kind: "server",
    message: writeUncertainMessage(SERVER_FAILED),
  },
  {
    ten: "503 không mã nào đã biết",
    loi: loi(503, "<html>unavailable</html>"),
    kind: "server",
    message: writeUncertainMessage(SERVER_FAILED),
  },
]

describe("thiết kế §5 — bảng lỗi chung, mỗi dòng HĐ4 §5 một ca", () => {
  it.each(BANG_HD4_5)("$ten", ({ loi: e, kind, message }) => {
    const v = describeReviewSessionError(e, "write")
    expect(v.kind).toBe(kind)
    expect(v.message).toBe(message)
  })

  it("500 REVIEW_ISOLATION_UNSUPPORTED (mã riêng) ⇒ hiện câu máy chủ ('… chưa ghi gì')", () => {
    const v = describeReviewSessionError(
      loi(500, { detail: D("cô lập — chưa ghi gì"), error_code: "REVIEW_ISOLATION_UNSUPPORTED" }),
      "write",
    )
    expect(v.kind).toBe("known")
    expect(v.message).toBe(D("cô lập — chưa ghi gì"))
  })

  it("403: câu Casbin tiếng Anh không lọt ra màn (kể cả khi thân có error_code lạ)", () => {
    const v = describeReviewSessionError(loi(403, { detail: "Forbidden: policy denies GET", error_code: "REVIEW_SOMETHING" }))
    expect(v.message).toBe(FORBIDDEN_MESSAGE)
    expect(v.message).not.toContain("Forbidden")
  })

  it("rẽ nhánh theo MÃ, không theo chữ: 409 mã lạ mà `detail` giống câu cũ ⇒ câu chung có mã", () => {
    const v = describeReviewSessionError(loi(409, { detail: "Lần xét đã được sửa ở nơi khác", error_code: "SOMETHING_ELSE" }))
    expect(v.kind).toBe("unknown")
    expect(v.message).toBe("Có lỗi (mã: SOMETHING_ELSE).")
  })

  it("409 STALE: trả `current_version` + reason_code cho màn đọc thêm", () => {
    const v = describeReviewSessionError(
      loi(409, { reason_code: "review_session_stale", current_version: 5, detail: "x", error_code: "REVIEW_SESSION_STALE" }),
    )
    expect(v.errorCode).toBe("REVIEW_SESSION_STALE")
    expect(v.reasonCode).toBe("review_session_stale")
    expect(v.data?.current_version).toBe(5)
  })

  it("422: danh sách `errors[].loc` đọc được (để tô ô)", () => {
    const v = describeReviewSessionError(
      loi(422, { error_code: "VALIDATION_ERROR", errors: [{ loc: ["body", "floors", "0", "floor_score"], msg: "x" }] }),
    )
    expect(v.validation).toEqual([{ loc: ["body", "floors", "0", "floor_score"], msg: "x" }])
  })
})

/** Hỏng mà không có câu nào của máy chủ: [tên, lỗi, loại khi đọc, loại khi ghi, điều đã hỏng]. */
const HONG: [string, unknown, ReviewErrorKind, ReviewErrorKind, string][] = [
  ["mất kết nối", matKetNoi(), "network", "uncertain", NETWORK_DOWN],
  ["502", loi(502, "<html>bad gateway</html>"), "network", "uncertain", NETWORK_DOWN],
  ["504", loi(504, "<html>timeout</html>"), "network", "uncertain", NETWORK_DOWN],
  ["500", loi(500, { error_code: "INTERNAL_ERROR" }), "server", "server", SERVER_FAILED],
  ["503 không mã", loi(503, ""), "server", "server", SERVER_FAILED],
  // Phản hồi 2xx sai hợp đồng: không nhận nhầm là mất kết nối.
  ["không phải lỗi HTTP (Zod)", z.object({ a: z.string() }).safeParse({ a: 1 }).error, "bad_response", "bad_response", BAD_RESPONSE],
]

describe("thiết kế §5 — hỏng mà không rõ máy chủ làm tới đâu", () => {
  it.each(HONG)("%s ở route GHI ⇒ chưa rõ đã ghi, xem lại số liệu trước khi bấm", (_ten, e, _doc, kind, what) => {
    const v = describeReviewSessionError(e, "write")
    expect([v.kind, v.outcomeUnknown, v.fact]).toEqual([kind, true, "Chưa rõ thao tác vừa rồi đã ghi hay chưa."])
    expect(v.message).toBe(
      `${what}. Chưa rõ thao tác vừa rồi đã ghi hay chưa. Trang tự tải lại số liệu, xem lại trước khi bấm lần nữa.`,
    )
  })

  it.each(HONG)("%s ở route ĐỌC ⇒ bảo bấm đúng nút đọc lại của chỗ ấy", (_ten, e, kind, _ghi, what) => {
    const last = what === BAD_RESPONSE ? "; nếu vẫn lỗi, báo quản trị hệ thống" : ""
    const v = describeReviewSessionError(e, "read")
    expect([v.kind, v.outcomeUnknown, v.fact]).toEqual([kind, undefined, `${what}.`])
    expect(v.message).toBe(`${what} — bấm "Tải lại" để thử lại${last}.`)
    expect(describeReviewSessionError(e, "read", "Xem trước").message).toBe(`${what} — bấm "Xem trước" để thử lại${last}.`)
    expect(describeReviewSessionError(e, "read", null).message).toBe(`${what} — thử lại sau ít phút${last}.`)
  })
})

describe("phiên chưa gia hạn được mà ứng dụng vẫn giữ phiên", () => {
  it.each<[string, unknown]>([
    ["401", markSessionKeptAlive(loi(401, { detail: "Not authenticated" }))],
    ["403 thiếu dấu chống giả mạo, làm mới phiên hỏng", markSessionKeptAlive(new RefreshFailure({ kind: "ambiguous", reason: "network" }))],
  ])("%s ⇒ bảo chờ rồi thử lại, không bảo đăng nhập lại; lệnh ghi thì chắc chắn chưa ghi", (_ten, e) => {
    for (const op of ["read", "write"] as const) {
      const v = describeReviewSessionError(e, op)
      expect([v.kind, v.message, v.fact, v.outcomeUnknown]).toEqual([
        "unauthorized",
        "Chưa gia hạn được phiên đăng nhập — chờ ít phút rồi thử lại.",
        "Chưa gia hạn được phiên đăng nhập.",
        undefined,
      ])
    }
  })

  it("yêu cầu của phiên cũ mất kết nối (cũng mang cờ giữ phiên) ⇒ lệnh ghi vẫn là chưa rõ", () => {
    const v = describeReviewSessionError(markSessionKeptAlive(matKetNoi()), "write")
    expect([v.kind, v.outcomeUnknown]).toEqual(["uncertain", true])
  })
})

describe("mất quyền xem ⇒ màn dọn bản đang soạn", () => {
  it.each<[string, AxiosError, boolean]>([
    ["403 hết quyền", loi(403, { error_code: "PERMISSION_DENIED" }), true],
    ["404", loi(404, {}), true],
    ["403 dấu chống giả mạo", loi(403, { error_code: "CSRF_TOKEN_INVALID" }), false],
    ["401", loi(401, {}), false],
    ["429", loi(429, {}), false],
    ["mất kết nối", matKetNoi(), false],
  ])("%s ⇒ %s", (_ten, e, mat) => {
    expect(isAccessLost(describeReviewSessionError(e))).toBe(mat)
  })
})

describe("câu từ chối khi không còn nút để bấm lại", () => {
  /** câu của máy chủ, cố ý mang đủ kiểu lời dặn */
  const DAN = "Câu máy chủ — tải lại, kiểm lại, chọn lại rồi bấm lại."
  const LOI: [string, unknown][] = [
    ...[...REVIEW_KNOWN_ERROR_CODES, "REVIEW_MA_MOI", "MA_LA"].map((ma): [string, unknown] => [ma, loi(409, { error_code: ma, detail: DAN })]),
    ...[...REVIEW_KNOWN_REASON_CODES, "ma_la"].flatMap((ma): [string, unknown][] => [
      [`400 ${ma}`, loi(400, { error_code: "VALIDATION_ERROR", reason_code: ma, detail: DAN })],
      [`404 ${ma}`, loi(404, { error_code: "RESOURCE_NOT_FOUND", reason_code: ma, detail: DAN })],
    ]),
    ["503 câu cho người dùng", loi(503, { error_code: "AUDIT_TRAIL_UNAVAILABLE", detail: DAN })],
    ["đóng băng", loi(503, { code: "ADMISSION_FROZEN", detail: DAN })],
    ...[401, 403, 404, 422, 429].map((ma): [string, unknown] => [String(ma), loi(ma, { detail: DAN })]),
    ["403 dấu chống giả mạo", loi(403, { error_code: "CSRF_TOKEN_INVALID", detail: DAN })],
    ["404 em không có trong lượt kiểm", loi(404, { reason_code: "selection_row_not_found", detail: DAN })],
    ...HONG.map(([ten, e]): [string, unknown] => [ten, e]),
  ]

  it.each(LOI)("%s ⇒ chỉ nêu điều đã xảy ra", (_ten, e) => {
    const { view } = writeError(e)
    for (const state of ["loading", "loaded", "failed"] satisfies ReloadState[]) {
      const cau = detachedWriteErrorMessage(view, state)
      expect(cau).not.toMatch(/máy chủ —|tải lại|kiểm lại|chọn lại|bấm|thử lại|đăng nhập lại|xem lại|chọn lần nữa/i)
      if (view.outcomeUnknown) expect(cau).not.toContain(NOT_WRITTEN)
    }
    // Đã tải bản mới: phải nói thẳng đã ghi hay chưa.
    const xong = detachedWriteErrorMessage(view, "loaded")
    expect(xong.startsWith(view.outcomeUnknown ? "Chưa rõ thao tác vừa rồi đã ghi hay chưa." : NOT_WRITTEN)).toBe(true)
  })

  it("lý do do giao diện viết thì vẫn nói ra", () => {
    const cau = (e: unknown) => detachedWriteErrorMessage(writeError(e).view, "loaded")
    expect(cau(loi(403, {}))).toBe(`${NOT_WRITTEN} ${FORBIDDEN_MESSAGE}`)
    expect(cau(loi(429, {}))).toBe(`${NOT_WRITTEN} Thao tác quá nhiều trong thời gian ngắn.`)
    expect(cau(loi(401, {}))).toBe(`${NOT_WRITTEN} Phiên đăng nhập đã hết hạn.`)
    expect(cau(loi(403, { error_code: "CSRF_TOKEN_INVALID" }))).toBe(`${NOT_WRITTEN} Chưa gia hạn được phiên đăng nhập.`)
    expect(cau(loi(404, { reason_code: "selection_row_not_found" }))).toBe(
      `${NOT_WRITTEN} Hồ sơ không có trong lượt kiểm hồ sơ mới nhất của lần xét này.`,
    )
    expect(cau(loi(409, { error_code: "RUN_INPUT_OUTDATED", detail: DAN }))).toBe(NOT_WRITTEN)
  })

  it("lần bấm kiểm hồ sơ: chưa rõ kết quả thì không được nói là không chạy được", () => {
    const cau = (e: unknown) => runSubmitErrorMessage(describeReviewSessionError(e, "write"), null)
    expect(cau(loi(500, {}))).toBe("Chưa rõ thao tác vừa rồi đã ghi hay chưa.")
    expect(cau(loi(409, { error_code: "REVIEW_QUOTA_TABLE_MISSING", detail: DAN }))).toBe(RUN_NOT_STARTED)
  })
})

describe("nhãn — giá trị lạ hiện chữ máy chủ / bị bỏ qua (HĐ4 §1.8)", () => {
  it("trạng thái lần xét: biết ⇒ nhãn Phụ lục A; lạ ⇒ nguyên chữ máy chủ", () => {
    expect(sessionStatusLabel("draft")).toBe("Nháp")
    expect(sessionStatusLabel("locked")).toBe("Đã khoá")
    expect(sessionStatusLabel("cancelled")).toBe("Đã huỷ")
    expect(sessionStatusLabel("trang_thai_moi")).toBe("trang_thai_moi")
  })

  it("hành động: chỉ giá trị biết vẽ nút, theo thứ tự cố định; giá trị lạ bỏ qua; [] ⇒ []", () => {
    expect(knownSessionActions(["cancel", "lock", "edit_floors"])).toEqual(["edit_floors", "cancel"])
    expect(knownSessionActions([])).toEqual([])
  })

  it("số theo tab: bốn tab biết trước theo thứ tự máy chủ, tab lạ nối sau với chữ máy chủ; null ⇒ []", () => {
    expect(tabCountEntries({ ineligible: 4, excluded: 2, auto: 1 })).toEqual([
      { tab: "auto", label: "Đạt — máy đề xuất", count: 1 },
      { tab: "ineligible", label: "Chưa đủ điều kiện", count: 4 },
      { tab: "excluded", label: "excluded", count: 2 },
    ])
    expect(tabCountEntries(null)).toEqual([])
  })

  it("nhãn đợt = chữ có sẵn của trang Cấu hình tuyển sinh (chỉ là nhãn, không khoá đợt nào)", () => {
    expect(roundStateLabel({ is_active: true, archived_at: null })).toBe("Đang hoạt động")
    expect(roundStateLabel({ is_active: false, archived_at: null })).toBe("Tạm dừng")
    expect(roundStateLabel({ is_active: true, archived_at: "2026-01-01T00:00:00Z" })).toBe("Đã lưu trữ")
  })

  it("liên kết bảng chỉ tiêu: `/quota-tables?year=<năm>` — KHÔNG `/admin/quota-tables` (chuyển hướng làm mất năm)", () => {
    expect(quotaTableHref(2027)).toBe("/quota-tables?year=2027")
  })
})

// ═══════════════════════ F3 — nhãn lượt kiểm (chỉ trình bày số / mã máy chủ trả) ═══════════════════════
describe("F3 — nhãn lượt kiểm", () => {
  it.each<[number | null, string]>([
    [null, "—"],
    [14_000, "14 giây"],
    [60_000, "1 phút"],
    [125_000, "2 phút 5 giây"],
  ])("thời lượng %j ⇒ %j (null KHÔNG thành 0)", (ms, ky_vong) => {
    expect(durationLabel(ms)).toBe(ky_vong)
  })

  it("cảnh báo / cổng học phí: mã biết ⇒ câu Phụ lục A; mã lạ ⇒ câu chung có mã / chữ máy chủ", () => {
    expect(runWarningLabel("quota_table_not_locked")).toBe("Bảng chỉ tiêu năm chưa khoá lúc chạy")
    expect(runWarningLabel("canh_bao_moi")).toBe("Cảnh báo khác (mã: canh_bao_moi)")
    expect(feeGateModeLabel("semester_hk1")).toBe("Cho phép đã đóng một phần học phí học kỳ 1")
    expect(feeGateModeLabel("che_do_moi")).toBe("che_do_moi")
  })

  it("'Đang chạy {n} phút' chỉ khi đã theo dõi ≥ 1 phút; lượt hỏng hiện mã máy chủ (không mã ⇒ không bịa)", () => {
    expect(runRunningFor(59_999)).toBeNull()
    expect(runRunningFor(125_000)).toBe("Đang chạy 2 phút")
    expect(runFailedMessage("engine_crash")).toBe("Lượt kiểm hỏng — mã: engine_crash.")
    expect(runFailedMessage(null)).toBe("Lượt kiểm hỏng.")
  })

  it("F4 (đính chính 2 §1 NỢ): 'Tải lúc HH:MM' theo giờ Việt Nam (UTC+7)", () => {
    expect(loadedAtLabel(Date.UTC(2026, 10, 24, 2, 12))).toBe("Tải lúc 09:12")
  })
})

describe("S3 (phụ lục S3/S7) — người thao tác", () => {
  it("có họ tên máy chủ trả ⇒ hiện họ tên; null / trắng ⇒ giữ chỗ tạm 'Người dùng #id' (owner Q6); không có người ⇒ '—'", () => {
    expect(userRef(12, "Nguyễn Văn Giả")).toBe("Nguyễn Văn Giả")
    expect(userRef(12, null)).toBe("Người dùng #12")
    expect(userRef(12, "  ")).toBe("Người dùng #12")
    expect(userRef(null, "Nguyễn Văn Giả")).toBe("—")
    expect(userRef(undefined, undefined)).toBe("—")
  })
})

/**
 * Mục 43 — MỘT chỗ quyết băng / nhãn "cấu hình đã đổi". Câu cũ (có lời khuyên bấm "Kiểm hồ sơ") giữ NGUYÊN VĂN — chép tay từ
 * bản trước sửa (đọc từ mã thì sửa chữ vẫn xanh); câu "sự thật" = câu cũ bỏ vế lời khuyên (kế hoạch §4.1).
 */
describe("configChangedNotice — mục 43", () => {
  it.each<[string, Parameters<typeof configChangedNotice>[0], boolean, "act" | "fact" | null]>([
    ["cờ tắt", { status: "draft", available_actions: ["run_evaluate"] }, false, null],
    ["đã huỷ (cờ bật oan khi huỷ)", { status: "cancelled", available_actions: [] }, true, null],
    ["đã huỷ dù máy chủ vẫn trả run_evaluate", { status: "cancelled", available_actions: ["run_evaluate"] }, true, null],
    ["đã khoá: cờ vẫn nói, chỉ nêu sự thật", { status: "locked", available_actions: ["run_evaluate"] }, true, "fact"],
    ["nháp + run_evaluate", { status: "draft", available_actions: ["edit_floors", "run_evaluate"] }, true, "act"],
    ["nháp, không run_evaluate", { status: "draft", available_actions: ["cancel"] }, true, "fact"],
    ["danh sách còn em", { status: "draft", available_actions: ["run_evaluate"], member_count: 1 }, true, "act"],
    ["danh sách rỗng (máy chủ vẫn trả run_evaluate)", { status: "draft", available_actions: ["run_evaluate"], member_count: 0 }, true, "fact"],
    ["toàn năm", { status: "draft", available_actions: ["run_evaluate"], member_count: null }, true, "act"],
    ["dòng danh sách (không có available_actions)", { status: "draft" }, true, "fact"],
    ["chưa tải lần xét", null, true, "fact"],
  ])("%s ⇒ %s", (_ten, session, co, mong) => {
    expect(configChangedNotice(session, co)).toBe(mong)
  })

  it("nút trên trang đang khoá tạm ⇒ chỉ nêu sự thật; lần xét đã huỷ vẫn không băng", () => {
    const nhap = { status: "draft", available_actions: ["run_evaluate"] }
    expect([configChangedNotice(nhap, true, false), configChangedNotice(nhap, true, true)]).toEqual(["act", "fact"])
    expect(configChangedNotice({ ...nhap, status: "cancelled" }, true, true)).toBeNull()
  })

  it("câu giữ nguyên văn; câu 'sự thật' không có lời khuyên", () => {
    expect(CONFIG_CHANGED_BANNER).toBe(
      'Điểm sàn hoặc bảng chỉ tiêu đã đổi sau lượt kiểm gần nhất — kết quả đang xem có thể không còn đúng. Bấm "Kiểm hồ sơ" để có kết quả mới.',
    )
    expect(RUN_CONFIG_CHANGED_BANNER).toBe(
      'Điểm sàn hoặc bảng chỉ tiêu đã đổi sau lượt kiểm này — kết quả đang xem có thể không còn đúng. Bấm "Kiểm hồ sơ" ở trang lần xét để có kết quả mới.',
    )
    expect(CONFIG_CHANGED_FACT).toBe("Điểm sàn hoặc bảng chỉ tiêu đã đổi sau lượt kiểm gần nhất — kết quả đang xem có thể không còn đúng.")
    expect(RUN_CONFIG_CHANGED_FACT).toBe("Điểm sàn hoặc bảng chỉ tiêu đã đổi sau lượt kiểm này — kết quả đang xem có thể không còn đúng.")
  })
})

describe("tình trạng bản mới sau một lần ghi bị từ chối", () => {
  const doc = (over: Partial<ReadState> = {}): ReadState => ({ isFetching: false, isError: false, dataUpdatedAt: 2000, ...over })

  it.each([
    ["đang tải", doc({ isFetching: true }), "loading"],
    ["tải hỏng", doc({ isError: true }), "failed"],
    ["đọc xong sau lúc lỗi", doc(), "loaded"],
    // vd mất mạng: lượt tải lại bị hoãn, không đang chạy, không lỗi, dữ liệu vẫn là bản trước lỗi
    ["chỉ có bản đọc xong trước lúc lỗi", doc({ dataUpdatedAt: 999 }), "failed"],
  ])("%s", (_ten, read, mong) => {
    expect(reloadState(read, 1000)).toBe(mong)
  })
})
