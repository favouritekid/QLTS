/**
 * GĐ1b §2.2 — hook duyệt chéo tạm thời: quyền của chính người gọi, hàng đợi hẹp, lệnh duyệt / từ chối, quản lý quyền
 * (Admin). Ẩn / hiện theo phản hồi máy chủ (`eligible`, `grant_id_by_action`), KHÔNG theo `user.role`.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import axios from "axios"

import { CROSS_REVIEW_QUEUE_KEY } from "@/hooks/document-review/useBulkVerify"
import { useSessionIdentity } from "@/hooks/useSessionIdentity"
import type { IdentityKeyPart } from "@/lib/auth/identity-key"
import {
  createCrossReviewGrant,
  crossReviewReject,
  crossReviewVerify,
  getCrossReviewEligibility,
  getCrossReviewQueue,
  listCrossReviewGrants,
  revokeCrossReviewGrant,
  type CrossReviewGrantFilter,
} from "@/lib/api/document-cross-review"
import type { CrossReviewActionBody, CrossReviewGrantCreateBody } from "@/lib/zod/document-review"

export const crossReviewKeys = {
  all: ["cross-review"] as const,
  eligibility: () => [...crossReviewKeys.all, "eligibility"] as const,
  /** Khoá ĐẦY ĐỦ của cờ — theo người + vai (lượt L2 §2.7); làm mới theo tiền tố `eligibility()` vẫn chạm. */
  eligibilityOf: (identity: IdentityKeyPart) => [...crossReviewKeys.eligibility(), ...identity] as const,
  queue: () => CROSS_REVIEW_QUEUE_KEY,
  grants: () => [...crossReviewKeys.all, "grants"] as const,
  grantList: (f: CrossReviewGrantFilter) => [...crossReviewKeys.grants(), f] as const,
}

function noRetryOn4xx(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error) && error.response && error.response.status < 500) return false
  return failureCount < 2
}

/**
 * Cờ cho trang "Duyệt chéo" (L3b: mục thanh bên theo danh sách menu máy chủ, không theo cờ này). Đang tải / lỗi ⇒ coi như
 * KHÔNG có quyền (fail-closed). Khoá theo danh tính DUY
 * NHẤT `useSessionIdentity` (cùng người với menu — Codex L2 lượt 1 Q1); chỉ hỏi sau cổng hydrate.
 */
export function useCrossReviewEligibility(options?: { enabled?: boolean }) {
  const { hydrated, keyPart } = useSessionIdentity()
  return useQuery({
    queryKey: crossReviewKeys.eligibilityOf(keyPart),
    queryFn: getCrossReviewEligibility,
    enabled: (options?.enabled ?? true) && hydrated,
    staleTime: 60_000,
    retry: noRetryOn4xx,
  })
}

/** Hàng đợi theo SỐ TRANG (bản 5 B2). Khoá gồm số trang; làm mới theo tiền tố `queue()` phủ mọi trang. */
export function useCrossReviewQueue(enabled: boolean, page: number) {
  return useQuery({
    queryKey: [...crossReviewKeys.queue(), page],
    queryFn: () => getCrossReviewQueue(page),
    enabled,
    staleTime: 0,
    placeholderData: keepPreviousData,
    retry: noRetryOn4xx,
  })
}

function useCrossAction(fn: (body: CrossReviewActionBody) => Promise<unknown>) {
  const queryClient = useQueryClient()
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() })
    void queryClient.invalidateQueries({ queryKey: crossReviewKeys.eligibility() })
  }
  return useMutation({
    mutationFn: fn,
    retry: false,
    gcTime: 0,
    onSuccess: refresh,
    onError: (error) => {
      // 409 actor_not_authorized / version_changed, 404 ⇒ quyền hoặc giấy đã đổi ⇒ làm mới hàng đợi + quyền
      if (axios.isAxiosError(error) && (error.response?.status === 409 || error.response?.status === 404)) refresh()
    },
  })
}

export function useCrossReviewVerify() {
  return useCrossAction(crossReviewVerify)
}

export function useCrossReviewReject() {
  return useCrossAction(crossReviewReject)
}

// ── Admin ──

export function useCrossReviewGrants(filter: CrossReviewGrantFilter) {
  return useQuery({
    queryKey: crossReviewKeys.grantList(filter),
    queryFn: () => listCrossReviewGrants(filter),
    staleTime: 0,
    retry: noRetryOn4xx,
  })
}

export function useCreateCrossReviewGrant() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: CrossReviewGrantCreateBody) => createCrossReviewGrant(body),
    retry: false,
    gcTime: 0,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: crossReviewKeys.grants() }),
  })
}

export function useRevokeCrossReviewGrant() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ grantId, reason }: { grantId: number; reason: string }) => revokeCrossReviewGrant(grantId, reason),
    retry: false,
    gcTime: 0,
    onSettled: () => void queryClient.invalidateQueries({ queryKey: crossReviewKeys.grants() }),
  })
}
