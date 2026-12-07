// src/hooks/useQuotaTableAccess.ts
/**
 * Năm tuyển sinh máy chủ đang xét cho trang "Bảng chỉ tiêu năm" (kế hoạch L2 bản 4 §2.12 — Q-L1b-3 ĐÃ QUYẾT: có).
 *
 * API năm = chính API quyền `quota-table-access` của L1b (§2.7): 200 `{academic_year}` cho người xem được bảng; người khác
 * 403 / 404 ⇒ trang rơi về hành vi hôm nay (năm trình duyệt) — quyết ở `chooseInitialYear`, không ở đây.
 *
 *  - khoá `["quota-table-access", mã người, vai]` — KHÔNG dùng chung truy vấn menu (menu chỉ cần có / không);
 *  - `staleTime` 60 s; tự thử lại như menu (`retryOnceUnless4xx`);
 *  - trạng thái suy bằng CÙNG hàm thuần của mọi cổng máy chủ (`deriveServerGateState`);
 *  - bật khi có người (danh tính DUY NHẤT `useSessionIdentity`, đã qua cổng hydrate — cùng người với menu, Codex L2 lượt 1
 *    Q1) VÀ người gọi cần (`enabled` — trang có `?year=` thì không cần hỏi).
 */
import { useQuery } from "@tanstack/react-query"

import { useSessionIdentity } from "@/hooks/useSessionIdentity"
import { getQuotaTableAccess } from "@/lib/api/navigation"
import type { IdentityKeyPart } from "@/lib/auth/identity-key"
import { retryOnceUnless4xx } from "@/lib/navigation/retry-policy"
import { deriveServerGateState, type ServerGateState } from "@/lib/navigation/server-gate-state"

export function quotaTableAccessKey(identity: IdentityKeyPart) {
  return ["quota-table-access", ...identity] as const
}

export interface QuotaYearAccess {
  state: ServerGateState
  /** Chỉ có khi `state === "ready"`. */
  academicYear?: number
}

export function useQuotaTableAccess({ enabled: wanted = true }: { enabled?: boolean } = {}): QuotaYearAccess {
  const { keyPart } = useSessionIdentity()
  const enabled = wanted && keyPart[0] !== null

  const q = useQuery({
    queryKey: quotaTableAccessKey(keyPart),
    queryFn: getQuotaTableAccess,
    enabled,
    staleTime: 60_000,
    retry: retryOnceUnless4xx,
  })

  const state = deriveServerGateState({
    enabled,
    status: q.status,
    fetchStatus: q.fetchStatus,
    failureCount: q.failureCount,
    isPlaceholderData: q.isPlaceholderData,
  })

  if (state === "ready" && q.data) return { state, academicYear: q.data.academic_year }
  if (state === "ready") return { state: "error" }
  return { state }
}
