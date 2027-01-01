/**
 * S2 — bảng tổng của lần xét và số em trên Quyết định cũ. Chỉ lần xét theo danh sách (toàn năm ⇒ 409 `REVIEW_SCOPE_NOT_LIST`).
 *
 *   GET  …/review-sessions/{id}/outcome                                 — Ban thư ký, Admin
 *   GET  …/review-sessions/{id}/caps                                    — Admin
 *   PUT  …/review-sessions/{id}/caps                                    — Admin, thay TOÀN BỘ (`version` + 1)
 *   POST …/review-sessions/{id}/members/{member_id}/removal-mark        — Admin, sửa dấu "đưa nhầm" (`version` + 1)
 *
 * Mọi thân gửi đi qua Zod `.strict()`; mọi phản hồi qua Zod.
 */
import { api } from "@/lib/api/client"
import { REVIEW_SESSIONS_PATH } from "@/lib/api/review-selections"
import {
  capsPutBodySchema,
  capsSchema,
  outcomeSchema,
  removalMarkBodySchema,
  type CapsPutBody,
  type RemovalMarkBody,
  type ReviewCaps,
  type ReviewOutcome,
} from "@/lib/zod/review-outcome"
import { sessionSchema, type ReviewSession } from "@/lib/zod/review-sessions"

export async function getReviewOutcome(sessionId: number, signal?: AbortSignal): Promise<ReviewOutcome> {
  const res = await api.get(`${REVIEW_SESSIONS_PATH}/${sessionId}/outcome`, { signal })
  return outcomeSchema.parse(res.data)
}

export async function getReviewCaps(sessionId: number, signal?: AbortSignal): Promise<ReviewCaps> {
  const res = await api.get(`${REVIEW_SESSIONS_PATH}/${sessionId}/caps`, { signal })
  return capsSchema.parse(res.data)
}

export async function putReviewCaps(sessionId: number, body: CapsPutBody): Promise<ReviewCaps> {
  const data = capsPutBodySchema.parse(body)
  const res = await api.put(`${REVIEW_SESSIONS_PATH}/${sessionId}/caps`, data)
  return capsSchema.parse(res.data)
}

export async function correctRemovalMark(
  sessionId: number,
  memberId: number,
  body: RemovalMarkBody,
): Promise<ReviewSession> {
  const data = removalMarkBodySchema.parse(body)
  const res = await api.post(`${REVIEW_SESSIONS_PATH}/${sessionId}/members/${memberId}/removal-mark`, data)
  return sessionSchema.parse(res.data)
}
