/**
 * GĐ2-B — API lần xét nháp (hợp đồng API GĐ2-B bản 4, E1–E9; tiền tố `/api/admission-config/review-sessions` — MỘT hằng, dùng
 * chung với route lựa chọn của Ban thư ký C2). Máy chủ là chốt quyền (GĐ2-B: chỉ Admin — Casbin + `require_review_admin`).
 *
 *   E1 POST /review-sessions                                — tạo lần xét nháp
 *   E2 GET  /review-sessions                                — danh sách (năm ↓, số thứ tự ↓)
 *   E3 GET  /review-sessions/{id}                           — chi tiết + điểm sàn + lượt mới nhất + `available_actions`
 *   E4 PUT  /review-sessions/{id}/floors                    — thay TOÀN BỘ điểm sàn
 *   E5 POST /review-sessions/{id}/cancel                    — huỷ (giải phóng sàn, trạng thái cuối)
 *   E6 POST /review-sessions/{id}/runs                      — chạy kiểm hồ sơ (202; GĐ2-B đồng bộ, GĐ2-C có thể chạy nền)
 *   E7 GET  /review-sessions/{id}/runs                      — danh sách lượt kiểm (id ↓)
 *   E8 GET  /review-sessions/{id}/runs/{run_id}             — chi tiết lượt kiểm
 *   E9 GET  /review-sessions/{id}/runs/{run_id}/rows        — dòng kết quả (bốn tab, lọc, phân trang)
 *   E10 GET /review-sessions/{id}/floor-candidates          — học vụ của năm cho màn nhập điểm sàn (phụ lục HĐ4 E10, máy chủ S1)
 *
 * S1 — lần xét theo danh sách (hợp đồng S1 §4):
 *   M1 GET  /review-sessions/{id}/members                    — bảng kiểm theo danh sách
 *      POST /review-sessions/{id}/members/search             — bảng kiểm khi CÓ chữ tìm (cùng phản hồi M1; chữ tìm không lên URL)
 *   M2 GET  /review-sessions/{id}/members/{member_id}        — chi tiết một em
 *   M3 GET  /review-sessions/{id}/members/export             — tải XLSX
 *   M4 POST /review-sessions/{id}/members/preview            — xem trước danh sách dán (không ghi)
 *   M5 POST /review-sessions/{id}/members                    — thêm
 *   M6 POST /review-sessions/{id}/members/{member_id}/remove — bỏ
 *   M7 PUT  /review-sessions/{id}/old-decision               — sửa Quyết định cũ
 *
 * Mọi thân gửi đi qua Zod `.strict()`; mọi phản hồi qua Zod (bỏ qua trường lạ). Không `console.*`.
 */
import axios from "axios"

import { listRoundsByYear } from "@/lib/api/admission-rounds"
import { api } from "@/lib/api/client"
import { filenameFromContentDisposition } from "@/lib/api/council-documents"
import { REVIEW_SESSIONS_PATH } from "@/lib/api/review-selections"
import {
  floorCandidatesSchema,
  memberDetailSchema,
  memberPageSchema,
  memberPreviewSchema,
  reviewMemberAddBodySchema,
  reviewMemberPreviewBodySchema,
  reviewMemberRemoveBodySchema,
  reviewMemberSearchBodySchema,
  reviewOldDecisionBodySchema,
  reviewFloorsPutBodySchema,
  reviewReasonCatalogSchema,
  reviewRoundListSchema,
  reviewRunCreateBodySchema,
  reviewSessionCancelBodySchema,
  reviewSessionCreateBodySchema,
  rowPageSchema,
  runPageSchema,
  runSchema,
  sessionPageSchema,
  sessionSchema,
  type ReviewFloorCandidates,
  type ReviewFloorsPutBody,
  type ReviewMemberAddBody,
  type ReviewMemberDetail,
  type ReviewMemberPage,
  type ReviewMemberPreview,
  type ReviewMemberPreviewBody,
  type ReviewMemberRemoveBody,
  type ReviewOldDecisionBody,
  type ReviewReasonCatalog,
  type ReviewRoundList,
  type ReviewRowPage,
  type ReviewRun,
  type ReviewRunCreateBody,
  type ReviewRunPage,
  type ReviewSession,
  type ReviewSessionCancelBody,
  type ReviewSessionCreateBody,
  type ReviewScopeKind,
  type ReviewSessionPage,
} from "@/lib/zod/review-sessions"

export { REVIEW_SESSIONS_PATH }

/**
 * KT-11 / R5: axios không có thời gian chờ mặc định, nginx cắt 60 s ⇒ E6 tự đặt thời gian chờ RIÊNG > 60 s (HĐ4 E6). Hết giờ ⇒
 * lỗi không phản hồi ⇒ màn tra E7 xem lượt đã được ghi chưa (thiết kế §3.5 bước 3), không bấm lại ngay.
 */
export const REVIEW_RUN_TIMEOUT_MS = 90_000

export interface ReviewSessionListParams {
  academic_year?: number
  /** `draft` | `cancelled` (E2 — giá trị khác máy chủ trả 422; GĐ2-C mở rộng). */
  status?: string
  scope_kind?: ReviewScopeKind
  page?: number
  page_size?: number
}

export interface ReviewPageParams {
  page?: number
  page_size?: number
}

export interface ReviewRowParams extends ReviewPageParams {
  tab?: string
  offering_academic_info_id?: number
  reason_code?: string
  flag?: string
}

/** Bỏ khoá không có giá trị — chỉ gửi tham số người dùng đã chọn. */
function definedOnly<T extends object>(params: T): Partial<T> {
  return Object.fromEntries(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "")) as Partial<T>
}

function sessionPath(sessionId: number): string {
  return `${REVIEW_SESSIONS_PATH}/${sessionId}`
}

function runsPath(sessionId: number): string {
  return `${sessionPath(sessionId)}/runs`
}

// ── E1 ──
export async function createReviewSession(body: ReviewSessionCreateBody): Promise<ReviewSession> {
  const data = reviewSessionCreateBodySchema.parse(body)
  const res = await api.post(REVIEW_SESSIONS_PATH, data)
  return sessionSchema.parse(res.data)
}

// ── E2 ──
export async function listReviewSessions(params: ReviewSessionListParams, signal?: AbortSignal): Promise<ReviewSessionPage> {
  const res = await api.get(REVIEW_SESSIONS_PATH, { params: definedOnly(params), signal })
  return sessionPageSchema.parse(res.data)
}

// ── E3 ──
export async function getReviewSession(sessionId: number, signal?: AbortSignal): Promise<ReviewSession> {
  const res = await api.get(sessionPath(sessionId), { signal })
  return sessionSchema.parse(res.data)
}

// ── E4 ──
export async function putReviewFloors(sessionId: number, body: ReviewFloorsPutBody): Promise<ReviewSession> {
  const data = reviewFloorsPutBodySchema.parse(body)
  const res = await api.put(`${sessionPath(sessionId)}/floors`, data)
  return sessionSchema.parse(res.data)
}

// ── E5 ──
export async function cancelReviewSession(sessionId: number, body: ReviewSessionCancelBody): Promise<ReviewSession> {
  const data = reviewSessionCancelBodySchema.parse(body)
  const res = await api.post(`${sessionPath(sessionId)}/cancel`, data)
  return sessionSchema.parse(res.data)
}

// ── E6 ──
/** E6 — 202 Accepted: thân `RunOut` + header `Location` (HĐ4 E6, HĐ5). */
export interface ReviewRunCreated {
  run: ReviewRun
  /**
   * Header `Location` — CHỈ để đối chiếu (thiết kế §3.5 bước 2: đường dẫn lấy từ `id` trong thân). `null` khi không đọc được:
   * máy chủ không gửi, hoặc trình duyệt giấu vì CORS không `expose` header này. Từ gói S3/S7 máy chủ expose thêm `Location`
   * (`app/main.py` `expose_headers`); khác origin mà máy chủ cũ chưa expose thì vẫn trả `null`, không báo lệch.
   */
  location: string | null
}

/** Đường dẫn E8 của một lượt — CÙNG chỗ khai đường dẫn với E7 / E8 (đối chiếu `Location` của 202). */
export function reviewRunLocationPath(sessionId: number, runId: number): string {
  return `${runsPath(sessionId)}/${runId}`
}

export async function createReviewRun(sessionId: number, body: ReviewRunCreateBody): Promise<ReviewRunCreated> {
  const data = reviewRunCreateBodySchema.parse(body)
  const res = await api.post(runsPath(sessionId), data, { timeout: REVIEW_RUN_TIMEOUT_MS })
  const location: unknown = res.headers["location"]
  return {
    run: runSchema.parse(res.data),
    location: typeof location === "string" && location.length > 0 ? location : null,
  }
}

// ── E7 ──
export async function listReviewRuns(sessionId: number, params: ReviewPageParams, signal?: AbortSignal): Promise<ReviewRunPage> {
  const res = await api.get(runsPath(sessionId), { params: definedOnly(params), signal })
  return runPageSchema.parse(res.data)
}

// ── E8 ──
export async function getReviewRun(sessionId: number, runId: number, signal?: AbortSignal): Promise<ReviewRun> {
  const res = await api.get(reviewRunLocationPath(sessionId, runId), { signal })
  return runSchema.parse(res.data)
}

// ── E9 ──
export async function listReviewRunRows(
  sessionId: number,
  runId: number,
  params: ReviewRowParams,
  signal?: AbortSignal,
): Promise<ReviewRowPage> {
  const res = await api.get(`${runsPath(sessionId)}/${runId}/rows`, { params: definedOnly(params), signal })
  return rowPageSchema.parse(res.data)
}

// ── E10 ──
/** Không tham số truy vấn, không phân trang (phụ lục E10 §1). Đọc, không đóng băng; `no-store` ở máy chủ. */
export async function getReviewFloorCandidates(sessionId: number, signal?: AbortSignal): Promise<ReviewFloorCandidates> {
  const res = await api.get(`${sessionPath(sessionId)}/floor-candidates`, { signal })
  return floorCandidatesSchema.parse(res.data)
}

// ── đợt tuyển sinh của một năm (route có sẵn, cùng hàm với trang Cấu hình tuyển sinh — một chỗ khai đường dẫn) ──
export async function listReviewRounds(academicYear: number): Promise<ReviewRoundList> {
  return reviewRoundListSchema.parse(await listRoundsByYear(academicYear))
}

// ── danh mục câu lý do (R2 nhóm 1, owner 26-11 — "một nguồn") ──
/** Đường NẰM NGOÀI tiền tố `/review-sessions` (máy chủ `admission_review.py` `REVIEW_REASONS_PATH`); chỉ Admin, `no-store`. */
export const REVIEW_REASONS_PATH = "/api/admission-config/review-reasons"

export async function getReviewReasonCatalog(signal?: AbortSignal): Promise<ReviewReasonCatalog> {
  const res = await api.get(REVIEW_REASONS_PATH, { signal })
  return reviewReasonCatalogSchema.parse(res.data)
}

// ═══════════════════════════════════ S1 — danh sách thành viên ═══════════════════════════════════
/** Bộ lọc dùng chung cho M1 và M3. KHÔNG có chữ tìm: hai route ấy nhận bộ lọc trên URL. */
export interface ReviewMemberFilterParams {
  result?: string
  owner_group?: string
}

export interface ReviewMemberListParams extends ReviewMemberFilterParams, ReviewPageParams {
  /** chữ tìm — có thì đi bằng thân POST `/members/search` */
  q?: string
}

// ── M1 / tìm ──
export async function listReviewMembers(
  sessionId: number,
  { q, ...rest }: ReviewMemberListParams,
  signal?: AbortSignal,
): Promise<ReviewMemberPage> {
  const filters = definedOnly(rest)
  const res = q
    ? await api.post(`${sessionPath(sessionId)}/members/search`, reviewMemberSearchBodySchema.parse({ q, ...filters }), { signal })
    : await api.get(`${sessionPath(sessionId)}/members`, { params: filters, signal })
  return memberPageSchema.parse(res.data)
}

// ── M2 ──
export async function getReviewMember(sessionId: number, memberId: number, signal?: AbortSignal): Promise<ReviewMemberDetail> {
  const res = await api.get(`${sessionPath(sessionId)}/members/${memberId}`, { signal })
  return memberDetailSchema.parse(res.data)
}

// ── M3 ──
export interface ReviewMemberExportFile {
  blob: Blob
  filename: string
}

/**
 * M3 — `filters` rỗng ⇒ toàn bộ danh sách; tệp không bao giờ theo chữ tìm. Thân lỗi (Blob) đọc lại thành JSON để `readApiError` thấy
 * `error_code`.
 */
export async function downloadReviewMembers(
  sessionId: number,
  filters: ReviewMemberFilterParams,
): Promise<ReviewMemberExportFile> {
  try {
    const res = await api.get<Blob>(`${sessionPath(sessionId)}/members/export`, {
      params: definedOnly(filters),
      responseType: "blob",
    })
    return {
      blob: res.data,
      filename: filenameFromContentDisposition(
        res.headers["content-disposition"] as string | undefined,
        `kiem-ho-so-lan-xet-${sessionId}.xlsx`,
      ),
    }
  } catch (e) {
    if (axios.isAxiosError(e) && e.response?.data instanceof Blob) {
      try {
        e.response.data = JSON.parse(await e.response.data.text())
      } catch {
        e.response.data = undefined
      }
    }
    throw e
  }
}

// ── M4 — KHÔNG đi qua React Query (số CCCD không được nằm trong bộ đệm) ──
export async function previewReviewMembers(
  sessionId: number,
  body: ReviewMemberPreviewBody,
  signal?: AbortSignal,
): Promise<ReviewMemberPreview> {
  const data = reviewMemberPreviewBodySchema.parse(body)
  const res = await api.post(`${sessionPath(sessionId)}/members/preview`, data, { signal })
  return memberPreviewSchema.parse(res.data)
}

// ── M5 ──
export async function addReviewMembers(sessionId: number, body: ReviewMemberAddBody): Promise<ReviewSession> {
  const data = reviewMemberAddBodySchema.parse(body)
  const res = await api.post(`${sessionPath(sessionId)}/members`, data)
  return sessionSchema.parse(res.data)
}

// ── M6 ──
export async function removeReviewMember(
  sessionId: number,
  memberId: number,
  body: ReviewMemberRemoveBody,
): Promise<ReviewSession> {
  const data = reviewMemberRemoveBodySchema.parse(body)
  const res = await api.post(`${sessionPath(sessionId)}/members/${memberId}/remove`, data)
  return sessionSchema.parse(res.data)
}

// ── M7 ──
export async function putReviewOldDecision(sessionId: number, body: ReviewOldDecisionBody): Promise<ReviewSession> {
  const data = reviewOldDecisionBodySchema.parse(body)
  const res = await api.put(`${sessionPath(sessionId)}/old-decision`, data)
  return sessionSchema.parse(res.data)
}
