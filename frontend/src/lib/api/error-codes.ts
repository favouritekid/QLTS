/**
 * Backend `error_code` values the frontend branches on — ONE place per code.
 *
 * A code spelled twice drifts, and a drifted code fails silently: the branch
 * simply stops matching and the user is back to the generic message.
 */

/**
 * T6 ("Công bố kết quả") DỪNG hồ sơ, không ghi quyết định nào — thiếu dữ liệu
 * hoặc cấu hình (mức điểm, KV, năm, đóng băng, cấu hình trình độ ngành).
 * `detail` của backend nói cán bộ phải làm gì; giao diện PHẢI hiện nó ở MỌI
 * status (400/500/503) thay vì câu chung "thử lại sau".
 *
 * Backend source: `T6_PER_PROFILE_STOP_ERRORS` in
 * `Backend_FastAPI/app/services/admission_choice_engine_service.py`
 * (a backend test locks the two sets equal).
 */
export const T6_PUBLISH_STOP_ERROR_CODES: ReadonlySet<string> = new Set([
  "PRIORITY_RATE_NOT_CONFIGURED",
  "PRIORITY_YEAR_MISMATCH",
  "PRIORITY_KV_UNRESOLVED",
  "PRIORITY_FREEZE_FAILED",
  "CHOICE_TARGET_LEVEL_NOT_CONFIGURED",
]);

/** `detail` of a T6 stop error (any status), or null for any other response. */
export function t6PublishStopDetail(
  response: { status?: number; data?: unknown } | undefined,
): string | null {
  const data = response?.data;
  if (typeof data !== "object" || data === null) return null;
  const { error_code: code, detail } = data as { error_code?: unknown; detail?: unknown };
  if (typeof code !== "string" || !T6_PUBLISH_STOP_ERROR_CODES.has(code)) return null;
  return typeof detail === "string" && detail ? detail : null;
}

/**
 * The backend refused an auth request because it could not verify auth state
 * kept in Redis (the account lockout checked by `/auth/login`; the user
 * blacklist / session reads of `/auth/refresh`, before any rotation). Always
 * sent with status 503, the same response on both endpoints.
 *
 * Also the code of the 503 pair `refresh-coordination/safe-retry.ts` retries.
 *
 * Backend source of the code (and of its `Retry-After` hint):
 * `AuthStateUnavailable` in `Backend_FastAPI/app/utils/exceptions.py`.
 */
export const AUTH_STATE_UNAVAILABLE_ERROR_CODE = "AUTH_STATE_UNAVAILABLE";

/**
 * True ONLY for a 503 whose JSON body carries exactly
 * `AUTH_STATE_UNAVAILABLE` (case-sensitive).
 *
 * Status AND code: nginx answers its own 503 (e.g. `limit_req` on
 * `/api/auth/login`) with an HTML body and no code, and other backend 503s
 * carry other codes. None of them means "auth state could not be verified".
 */
export function isAuthStateUnavailable(
  response: { status?: number; data?: unknown } | undefined,
): boolean {
  if (response?.status !== 503) return false;
  const data = response.data;
  if (typeof data !== "object" || data === null) return false;
  return (
    (data as { error_code?: unknown }).error_code ===
    AUTH_STATE_UNAVAILABLE_ERROR_CODE
  );
}

/**
 * Một lần lưu tài khoản (Admin sửa người dùng) vừa ĐỔI email vừa khoá tài
 * khoản / đổi vai làm mất quyền (duyệt chéo, hoặc — GĐ2-C C1 — Thư ký Hội
 * đồng) ⇒ máy chủ từ chối 409 (owner 23-11, PR-B lượt 8 — "chặn gộp, làm 2
 * bước"; owner 23-11 C1 "Giữ chặn mọi ca thu hồi"). `detail` của máy chủ nói
 * phải làm gì; giao diện hiện NGUYÊN câu ấy, không tự viết lại. Câu hiện tại:
 * quyết định owner 23-11
 * `gd2/gd2c/c1/QUYET-DINH-OWNER-C1-CHAN-GOP-VA-CAU-409-2026-11-23.md` (khoá ở
 * test API `test_gd2c_c1_thu_ky_chan_gop.py`); tiêu đề "Cần lưu làm hai lần"
 * giữ nguyên (`useAdminUpdateUser`).
 *
 * Backend source: `CombinedKeyChangeAndRevokeError` in
 * `Backend_FastAPI/app/utils/exceptions.py`.
 */
export const COMBINED_KEY_CHANGE_AND_REVOKE_ERROR_CODE = "COMBINED_KEY_CHANGE_AND_REVOKE";

/** `detail` của 409 chặn lưu gộp, hoặc null cho mọi phản hồi khác. */
export function combinedKeyChangeAndRevokeDetail(
  response: { status?: number; data?: unknown } | undefined,
): string | null {
  if (response?.status !== 409) return null;
  const data = response.data;
  if (typeof data !== "object" || data === null) return null;
  const { error_code: code, detail } = data as { error_code?: unknown; detail?: unknown };
  if (code !== COMBINED_KEY_CHANGE_AND_REVOKE_ERROR_CODE) return null;
  return typeof detail === "string" && detail ? detail : null;
}

/**
 * 503 "fail-closed" của backend mà `detail` ĐÃ viết cho người dùng cuối (tiếng
 * Việt, nói phải làm gì / thử lại): họ `ServiceUnavailableError` trong
 * `Backend_FastAPI/app/utils/exceptions.py` (CLAUDE.md dự án, mục Error
 * Handling). Lớp con không tự đặt mã đi ra mã của lớp cha
 * (`AccountLockoutStateUnavailable` / `RefreshStateUnavailable` /
 * `AccessStateUnavailable` ⇒ `AUTH_STATE_UNAVAILABLE`). Hai mã 503 của T6
 * (`PRIORITY_RATE_NOT_CONFIGURED`, `CHOICE_TARGET_LEVEL_NOT_CONFIGURED`) đã ở
 * `T6_PUBLISH_STOP_ERROR_CODES` — KHÔNG chép lại (một chỗ cho mỗi mã).
 *
 * KHÔNG phủ: 503 không có thân JSON / không mã (nginx, mạng), mã `HTTP_503`
 * (`HTTPException` — câu có thể tiếng Anh, nội bộ), 503 đóng băng (khoá `code`,
 * đi nhánh riêng).
 *
 * Một test backend (`tests/unit/test_fe_ma_loi_503_mot_nguon.py`) khoá: mã của
 * MỌI lớp `ServiceUnavailableError` phải được PHÂN LOẠI — ở tập này, ở mã 503
 * của `T6_PUBLISH_STOP_ERROR_CODES`, hoặc ở tập loại trừ `LOAI_TRU_503` của
 * chính test ấy (mỗi mã kèm lý do; vd `BULK_VERIFY_*`: luồng lô duyệt giấy có
 * câu riêng ở `document-review/messages.ts`, không qua `handleApiError`). Lớp
 * 503 mới ở backend mà chưa phân loại ⇒ ĐỎ; mã ở tập này mà họ 503 backend
 * không có ⇒ cũng ĐỎ.
 *
 * `AUDIT_TRAIL_UNAVAILABLE` (N4, `AuditTrailUnavailable`): Phê duyệt vào ngành
 * chỉ tiêu 0 có xin vượt mà không ghi được vết từ chối bắt buộc ⇒ 503, hồ sơ
 * chưa đổi. Câu của máy chủ (owner 22-11 Q1) viết cho người dùng ⇒ hiện nguyên
 * câu ấy. Lô Phê duyệt KHÔNG đi đường này: câu ấy nằm ở mục lỗi của thân 200.
 *
 * `REVIEW_CONFIG_UNAVAILABLE` (GĐ2-B, `ReviewConfigUnavailable`): chạy kiểm hồ
 * sơ của lần xét nháp (E6) bị từ chối vì cấu hình máy chủ thiếu / hỏng (chế độ
 * cổng học phí, loại giấy xác nhận cư trú) ⇒ 503, không ghi gì. `detail` lấy
 * theo `reason_code` từ câu máy chủ viết sẵn cho người dùng (không dữ liệu cá
 * nhân, có lời dặn "Báo quản trị hệ thống") ⇒ hiện nguyên câu ấy (thiết kế
 * giao diện GĐ2-B mục 3.5 bước 7).
 */
export const USER_FACING_UNAVAILABLE_ERROR_CODES: ReadonlySet<string> = new Set([
  "SERVICE_UNAVAILABLE",
  "INITIAL_LEAD_STATUS_NOT_CONFIGURED",
  AUTH_STATE_UNAVAILABLE_ERROR_CODE,
  "AUDIT_TRAIL_UNAVAILABLE",
  "REVIEW_CONFIG_UNAVAILABLE",
]);

/**
 * `detail` của một 503 thuộc họ fail-closed (mã ở
 * `USER_FACING_UNAVAILABLE_ERROR_CODES` hoặc mã 503 của T6), hoặc null cho mọi
 * phản hồi khác — kể cả 500 (không bao giờ in `detail` của 500).
 */
export function userFacingUnavailableDetail(
  response: { status?: number; data?: unknown } | undefined,
): string | null {
  if (response?.status !== 503) return null;
  const data = response.data;
  if (typeof data !== "object" || data === null) return null;
  const { error_code: code, detail } = data as { error_code?: unknown; detail?: unknown };
  if (typeof code !== "string") return null;
  if (!USER_FACING_UNAVAILABLE_ERROR_CODES.has(code) && !T6_PUBLISH_STOP_ERROR_CODES.has(code)) return null;
  return typeof detail === "string" && detail ? detail : null;
}

/**
 * Lưu / thao tác trên hồ sơ bằng bản đã CŨ (khoá lạc quan `version` lệch) — 409.
 * Backend: `ProfileVersionConflict` (`app/utils/exceptions.py`), dùng chung cho MỌI
 * chỗ kiểm `version` của hồ sơ (owner 22-11, câu 409). `detail` là câu tiếng Việt
 * viết cho người dùng (lưu form / thao tác) — giao diện hiện NGUYÊN câu.
 */
export const PROFILE_VERSION_CONFLICT_ERROR_CODE = "PROFILE_VERSION_CONFLICT";

/**
 * Hồ sơ đang GIỮ CHỖ ở một lần xét đã khoá nên thao tác bị từ chối — 409.
 * Backend: `ProfileHeldByReviewSession` (`app/utils/exceptions.py`). `detail` nêu số
 * của mọi lần xét đang giữ chỗ và việc phải làm trước — giao diện hiện NGUYÊN câu.
 * KHÔNG phải lệch phiên bản: tải lại trang rồi bấm lại không gỡ được.
 */
export const PROFILE_HELD_BY_REVIEW_SESSION_ERROR_CODE = "PROFILE_HELD_BY_REVIEW_SESSION";

function conflictDetail(
  response: { status?: number; data?: unknown } | undefined,
  expectedCode: string,
): string | null {
  if (response?.status !== 409) return null;
  const data = response.data;
  if (typeof data !== "object" || data === null) return null;
  const { error_code: code, detail } = data as { error_code?: unknown; detail?: unknown };
  if (code !== expectedCode) return null;
  return typeof detail === "string" && detail ? detail : null;
}

/** `detail` của 409 `PROFILE_VERSION_CONFLICT`, hoặc null với mọi phản hồi khác. */
export function profileVersionConflictDetail(
  response: { status?: number; data?: unknown } | undefined,
): string | null {
  return conflictDetail(response, PROFILE_VERSION_CONFLICT_ERROR_CODE);
}

/** `detail` của 409 `PROFILE_HELD_BY_REVIEW_SESSION`, hoặc null với mọi phản hồi khác. */
export function profileHeldByReviewSessionDetail(
  response: { status?: number; data?: unknown } | undefined,
): string | null {
  return conflictDetail(response, PROFILE_HELD_BY_REVIEW_SESSION_ERROR_CODE);
}
