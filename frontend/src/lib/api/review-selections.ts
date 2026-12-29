/**
 * GĐ2-C C2 — API lựa chọn của Ban thư ký; S2 — bỏ lựa chọn và điều chỉnh của Admin. Máy chủ là chốt quyền: lựa chọn qua Casbin +
 * `require_review_secretary` (Admin, hoặc Quản lý / Cán bộ có quyền Thư ký còn hiệu lực; không đạt ⇒ 404), điều chỉnh qua
 * `require_review_admin` (không đạt ⇒ 403).
 *
 *   GET  …/review-sessions/{session_id}/selections                      — câu trả lời đang có của từng câu hỏi, mọi hồ sơ
 *   GET  …/review-sessions/{session_id}/selections/{profile_id}         — lịch sử của một hồ sơ (mới trước)
 *   PUT  …/review-sessions/{session_id}/selections/{profile_id}         — ghi một câu trả lời
 *   POST …/review-sessions/{session_id}/selections/{profile_id}/clear   — bỏ câu trả lời của một câu hỏi
 *   PUT  …/review-sessions/{session_id}/adjustments/{profile_id}        — Admin cho em vào hoặc loại em ra
 *   POST …/review-sessions/{session_id}/adjustments/{profile_id}/clear  — Admin bỏ điều chỉnh
 *
 * Mọi phản hồi qua Zod.
 */
import { api } from "@/lib/api/client"
import {
  adjustmentClearBodySchema,
  adjustmentPutBodySchema,
  selectionClearBodySchema,
  selectionHistorySchema,
  selectionListSchema,
  selectionPutBodySchema,
  selectionSchema,
  type AdjustmentClearBody,
  type AdjustmentPutBody,
  type Selection,
  type SelectionClearBody,
  type SelectionHistory,
  type SelectionList,
  type SelectionPutBody,
} from "@/lib/zod/review-selections"

export const REVIEW_SESSIONS_PATH = "/api/admission-config/review-sessions"

function selectionsPath(sessionId: number): string {
  return `${REVIEW_SESSIONS_PATH}/${sessionId}/selections`
}

function adjustmentPath(sessionId: number, profileId: number): string {
  return `${REVIEW_SESSIONS_PATH}/${sessionId}/adjustments/${profileId}`
}

export async function listReviewSelections(sessionId: number): Promise<SelectionList> {
  const res = await api.get(selectionsPath(sessionId))
  return selectionListSchema.parse(res.data)
}

export async function getReviewSelectionHistory(sessionId: number, profileId: number): Promise<SelectionHistory> {
  const res = await api.get(`${selectionsPath(sessionId)}/${profileId}`)
  return selectionHistorySchema.parse(res.data)
}

export async function putReviewSelection(
  sessionId: number,
  profileId: number,
  body: SelectionPutBody,
): Promise<Selection> {
  const data = selectionPutBodySchema.parse(body)
  const res = await api.put(`${selectionsPath(sessionId)}/${profileId}`, data)
  return selectionSchema.parse(res.data)
}

export async function clearReviewSelection(
  sessionId: number,
  profileId: number,
  body: SelectionClearBody,
): Promise<Selection> {
  const data = selectionClearBodySchema.parse(body)
  const res = await api.post(`${selectionsPath(sessionId)}/${profileId}/clear`, data)
  return selectionSchema.parse(res.data)
}

export async function putReviewAdjustment(
  sessionId: number,
  profileId: number,
  body: AdjustmentPutBody,
): Promise<Selection> {
  const data = adjustmentPutBodySchema.parse(body)
  const res = await api.put(adjustmentPath(sessionId, profileId), data)
  return selectionSchema.parse(res.data)
}

export async function clearReviewAdjustment(
  sessionId: number,
  profileId: number,
  body: AdjustmentClearBody,
): Promise<Selection> {
  const data = adjustmentClearBodySchema.parse(body)
  const res = await api.post(`${adjustmentPath(sessionId, profileId)}/clear`, data)
  return selectionSchema.parse(res.data)
}
