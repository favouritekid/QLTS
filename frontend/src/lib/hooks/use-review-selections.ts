/**
 * GĐ2-C C2 — React Query cho lựa chọn của Ban thư ký; S2 — bỏ lựa chọn và điều chỉnh của Admin. Ghi xong HAY lỗi (409 cũ / đã đổi, 404)
 * ⇒ làm mới lần xét, bảng tổng và chi tiết em đang mở (`refreshAfterResultChange`).
 */
import { useMutation, useQueryClient } from "@tanstack/react-query"

import {
  clearReviewAdjustment,
  clearReviewSelection,
  putReviewAdjustment,
  putReviewSelection,
} from "@/lib/api/review-selections"
import { refreshAfterResultChange, reviewWriteKey } from "@/lib/hooks/use-review-sessions"
import type {
  AdjustmentClearBody,
  AdjustmentPutBody,
  SelectionClearBody,
  SelectionPutBody,
} from "@/lib/zod/review-selections"

export function usePutReviewSelection(sessionId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ profileId, body }: { profileId: number; body: SelectionPutBody }) =>
      putReviewSelection(sessionId, profileId, body),
    retry: false,
    gcTime: 0,
    onSettled: () => refreshAfterResultChange(queryClient, sessionId),
  })
}

export function useClearReviewSelection(sessionId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ profileId, body }: { profileId: number; body: SelectionClearBody }) =>
      clearReviewSelection(sessionId, profileId, body),
    retry: false,
    gcTime: 0,
    onSettled: () => refreshAfterResultChange(queryClient, sessionId),
  })
}

export function usePutReviewAdjustment(sessionId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ profileId, body }: { profileId: number; body: AdjustmentPutBody }) =>
      putReviewAdjustment(sessionId, profileId, body),
    retry: false,
    gcTime: 0,
    onSettled: () => refreshAfterResultChange(queryClient, sessionId),
  })
}

export function useClearReviewAdjustment(sessionId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ profileId, body }: { profileId: number; body: AdjustmentClearBody }) =>
      clearReviewAdjustment(sessionId, profileId, body),
    retry: false,
    gcTime: 0,
    onSettled: () => refreshAfterResultChange(queryClient, sessionId),
  })
}
