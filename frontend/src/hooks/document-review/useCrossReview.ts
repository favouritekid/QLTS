/**
 * GĐ1b §2.2 — hook duyệt chéo tạm thời: quyền của chính người gọi, hàng đợi hẹp, lệnh duyệt / từ chối, quản lý quyền
 * (Admin). Ẩn / hiện theo phản hồi máy chủ (`eligible`, `grant_id_by_action`), KHÔNG theo `user.role`.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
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
import { NO_QUEUE_FILTER } from "@/lib/document-review/cross-queue"
import {
  CROSS_REVIEW_QUEUE_PAGE_SIZE,
  type CrossReviewActionBody,
  type CrossReviewAppliedFilter,
  type CrossReviewGrantCreateBody,
} from "@/lib/zod/document-review"

export const crossReviewKeys = {
  all: ["cross-review"] as const,
  eligibility: () => [...crossReviewKeys.all, "eligibility"] as const,
  /** Khoá ĐẦY ĐỦ của cờ — theo người + vai (lượt L2 §2.7); làm mới theo tiền tố `eligibility()` vẫn chạm. */
  eligibilityOf: (identity: IdentityKeyPart) => [...crossReviewKeys.eligibility(), ...identity] as const,
  queue: () => CROSS_REVIEW_QUEUE_KEY,
  /**
   * Khoá ĐẦY ĐỦ của một trang hàng đợi: người + vai (cùng khuôn `eligibilityOf` — một nguồn danh tính), bộ lọc người tư vấn,
   * số trang. Làm mới theo tiền tố `queue()` vẫn phủ mọi trang / bộ lọc / người.
   */
  queueOf: (identity: IdentityKeyPart, filter: CrossReviewAppliedFilter, page: number) =>
    [...CROSS_REVIEW_QUEUE_KEY, ...identity, filter, page] as const,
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

/** Phần DANH TÍNH của khoá hàng đợi (ngay sau tiền tố `queue()`): `[mã người, vai]`. */
function queueKeyHasIdentity(key: readonly unknown[], identity: IdentityKeyPart): boolean {
  const at = CROSS_REVIEW_QUEUE_KEY.length
  return key[at] === identity[0] && key[at + 1] === identity[1]
}

/**
 * Hàng đợi theo SỐ TRANG + bộ lọc người tư vấn (bản 5 B2). Khoá gồm NGƯỜI XEM, bộ lọc và số trang.
 *
 * - Lớp phụ chống rò dữ liệu người trước (tầng CHỦ là `queryClient.clear()` ở `useAuth` khi xác lập / bỏ phiên): khoá có danh tính
 *   ⇒ người B không bao giờ nhận dữ liệu dưới khoá của người A. Chưa có mã người xem (hoặc chưa qua cổng hydrate) ⇒ KHÔNG gọi.
 * - Đổi trang / bộ lọc thì hàng của lượt trước còn hiện trong lúc tải (đỡ nháy) — nhưng CHỈ khi lượt trước cùng người xem:
 *   `keepPreviousData` đưa dữ liệu của A làm placeholder dưới khoá của B. Người gọi PHẢI khoá nút thao tác khi
 *   `isPlaceholderData` (xem `CrossReviewClient`).
 */
export function useCrossReviewQueue(enabled: boolean, page: number, filter: CrossReviewAppliedFilter = NO_QUEUE_FILTER) {
  const { hydrated, keyPart } = useSessionIdentity()
  return useQuery({
    queryKey: crossReviewKeys.queueOf(keyPart, filter, page),
    queryFn: () => getCrossReviewQueue(page, CROSS_REVIEW_QUEUE_PAGE_SIZE, filter),
    enabled: enabled && hydrated && keyPart[0] !== null,
    staleTime: 0,
    placeholderData: (previousData, previousQuery) =>
      previousQuery !== undefined && queueKeyHasIdentity(previousQuery.queryKey, keyPart) ? previousData : undefined,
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
