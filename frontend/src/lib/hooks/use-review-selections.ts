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
import type { DraftAnchor } from "@/lib/review-selections/draft-anchor"
import type { DraftId } from "@/lib/review-sessions/draft-id"
import type {
  AdjustmentClearBody,
  AdjustmentPutBody,
  Selection,
  SelectionClearBody,
  SelectionPutBody,
} from "@/lib/zod/review-selections"

/** `sent`: mốc mà lần ghi này dựa vào (không đi vào thân gửi). */
export interface SelectionWrite<B> {
  /** chỗ soạn ở khung của em (`memberSlotId`) */
  draftId: DraftId
  profileId: number
  body: B
  sent: DraftAnchor
}
/** Khai ở `useMutation` chứ không ở `mutate()`: ô gửi bị tháo giữa chừng thì lời gọi lại vẫn chạy. */
export interface SelectionWriteHandlers {
  onSuccess: (saved: Selection, sent: DraftAnchor) => void
  onError: (error: unknown) => void
}

export function usePutReviewSelection(sessionId: number, handlers?: SelectionWriteHandlers) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ profileId, body }: SelectionWrite<SelectionPutBody>) =>
      putReviewSelection(sessionId, profileId, body),
    retry: false,
    gcTime: 0,
    onSuccess: (saved, { sent }) => handlers?.onSuccess(saved, sent),
    onError: (error) => handlers?.onError(error),
    onSettled: () => refreshAfterResultChange(queryClient, sessionId),
  })
}

export function useClearReviewSelection(sessionId: number, handlers?: SelectionWriteHandlers) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ profileId, body }: SelectionWrite<SelectionClearBody>) =>
      clearReviewSelection(sessionId, profileId, body),
    retry: false,
    gcTime: 0,
    onSuccess: (saved, { sent }) => handlers?.onSuccess(saved, sent),
    onError: (error) => handlers?.onError(error),
    onSettled: () => refreshAfterResultChange(queryClient, sessionId),
  })
}

export function usePutReviewAdjustment(sessionId: number, handlers?: SelectionWriteHandlers) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ profileId, body }: SelectionWrite<AdjustmentPutBody>) =>
      putReviewAdjustment(sessionId, profileId, body),
    retry: false,
    gcTime: 0,
    onSuccess: (saved, { sent }) => handlers?.onSuccess(saved, sent),
    onError: (error) => handlers?.onError(error),
    onSettled: () => refreshAfterResultChange(queryClient, sessionId),
  })
}

export function useClearReviewAdjustment(sessionId: number, handlers?: SelectionWriteHandlers) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ profileId, body }: SelectionWrite<AdjustmentClearBody>) =>
      clearReviewAdjustment(sessionId, profileId, body),
    retry: false,
    gcTime: 0,
    onSuccess: (saved, { sent }) => handlers?.onSuccess(saved, sent),
    onError: (error) => handlers?.onError(error),
    onSettled: () => refreshAfterResultChange(queryClient, sessionId),
  })
}
