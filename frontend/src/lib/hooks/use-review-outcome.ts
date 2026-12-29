/**
 * S2 — React Query cho bảng tổng của lần xét và số em trên Quyết định cũ. CÙNG khuôn với E2 / E3 (`FRESH_ONLY_QUERY_OPTIONS`): không giữ bản
 * cũ, không tự thử lại, tải lỗi ⇒ màn hiện LỖI chứ không vẽ số cũ. Ghi xong HAY lỗi ⇒ làm mới cả lần xét.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { correctRemovalMark, getReviewCaps, getReviewOutcome, putReviewCaps } from "@/lib/api/review-outcome"
import { FRESH_ONLY_QUERY_OPTIONS, refreshAfterReviewWrite, reviewSessionKeys, reviewWriteKey } from "@/lib/hooks/use-review-sessions"
import type { CapsPutBody, RemovalMarkBody } from "@/lib/zod/review-outcome"

/** Khai ở `useMutation` chứ không ở `mutate()`: ô gửi bị tháo giữa chừng thì lời gọi lại vẫn chạy. */
export interface WriteHandlers {
  onSuccess: () => void
  onError: (error: unknown) => void
}

/** Chỉ lần xét theo danh sách; Ban thư ký và Admin. */
export function useReviewOutcome(sessionId: number, enabled = true) {
  return useQuery({
    queryKey: reviewSessionKeys.outcome(sessionId),
    queryFn: ({ signal }) => getReviewOutcome(sessionId, signal),
    enabled,
    ...FRESH_ONLY_QUERY_OPTIONS,
  })
}

/** Chỉ lần xét theo danh sách; chỉ Admin (người khác ⇒ 403) ⇒ màn gọi khi máy chủ cho biết người xem là Admin. */
export function useReviewCaps(sessionId: number, enabled = true) {
  return useQuery({
    queryKey: reviewSessionKeys.caps(sessionId),
    queryFn: ({ signal }) => getReviewCaps(sessionId, signal),
    enabled,
    ...FRESH_ONLY_QUERY_OPTIONS,
  })
}

export function usePutReviewCaps(sessionId: number, handlers?: WriteHandlers) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: (body: CapsPutBody) => putReviewCaps(sessionId, body),
    retry: false,
    gcTime: 0,
    onSuccess: () => handlers?.onSuccess(),
    onError: (error) => handlers?.onError(error),
    onSettled: () => refreshAfterReviewWrite(queryClient, sessionId),
  })
}

/** `gcTime: 0` ⇒ lý do sửa dấu không nằm lại trong MutationCache. */
export function useCorrectRemovalMark(sessionId: number, handlers?: WriteHandlers) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationKey: reviewWriteKey(sessionId),
    mutationFn: ({ memberId, body }: { memberId: number; body: RemovalMarkBody }) => correctRemovalMark(sessionId, memberId, body),
    retry: false,
    gcTime: 0,
    onSuccess: () => handlers?.onSuccess(),
    onError: (error) => handlers?.onError(error),
    onSettled: () => refreshAfterReviewWrite(queryClient, sessionId),
  })
}
