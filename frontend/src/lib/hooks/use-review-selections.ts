/**
 * GĐ2-C C2 — React Query cho lựa chọn của Ban thư ký; S2 — bỏ lựa chọn và điều chỉnh của Admin. Ghi xong HAY lỗi (409 cũ / đã đổi, 404)
 * ⇒ làm mới lựa chọn của lần xét, lần xét, bảng tổng và chi tiết em đang mở (`refreshAfterResultChange`).
 */
import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query"
import axios from "axios"

import {
  clearReviewAdjustment,
  clearReviewSelection,
  getReviewSelectionHistory,
  listReviewSelections,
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

export const reviewSelectionKeys = {
  all: ["review-selections"] as const,
  session: (sessionId: number) => [...reviewSelectionKeys.all, sessionId] as const,
  list: (sessionId: number) => [...reviewSelectionKeys.session(sessionId), "list"] as const,
  history: (sessionId: number, profileId: number) =>
    [...reviewSelectionKeys.session(sessionId), "history", profileId] as const,
}

function noRetryOn4xx(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error) && error.response && error.response.status < 500) return false
  return failureCount < 2
}

export function useReviewSelections(sessionId: number) {
  return useQuery({
    queryKey: reviewSelectionKeys.list(sessionId),
    queryFn: () => listReviewSelections(sessionId),
    staleTime: 0,
    retry: noRetryOn4xx,
  })
}

export function useReviewSelectionHistory(sessionId: number, profileId: number, enabled = true) {
  return useQuery({
    queryKey: reviewSelectionKeys.history(sessionId, profileId),
    queryFn: () => getReviewSelectionHistory(sessionId, profileId),
    staleTime: 0,
    enabled,
    retry: noRetryOn4xx,
  })
}

/** Chung cho bốn thao tác dưới, gọi khi thao tác KẾT THÚC bất kể kết quả (GĐ2-B đính chính 1 §1, đính chính 2 §1). */
function refreshSelections(queryClient: QueryClient, sessionId: number): void {
  void queryClient.invalidateQueries({ queryKey: reviewSelectionKeys.session(sessionId) })
  refreshAfterResultChange(queryClient, sessionId)
}

export function usePutReviewSelection(sessionId: number) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ profileId, body }: { profileId: number; body: SelectionPutBody }) =>
      putReviewSelection(sessionId, profileId, body),
    retry: false,
    gcTime: 0,
    onSettled: () => refreshSelections(queryClient, sessionId),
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
    onSettled: () => refreshSelections(queryClient, sessionId),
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
    onSettled: () => refreshSelections(queryClient, sessionId),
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
    onSettled: () => refreshSelections(queryClient, sessionId),
  })
}
