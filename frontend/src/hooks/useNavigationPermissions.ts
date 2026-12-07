// src/hooks/useNavigationPermissions.ts
/**
 * Danh sách mục menu NGƯỜI ĐANG ĐĂNG NHẬP được vào — do máy chủ trả (API menu qua `getMyNavigation`, lượt L2 — kế hoạch
 * bản 4 §2.2). Tệp này KHÔNG nhắc đường / hằng API menu: chỉ `lib/api/navigation.ts` (tệp dấu của cổng G1) được gọi.
 *
 * Bất biến:
 *  - khoá `["me", "navigation", mã người, vai]` (`identityKeyPart`) — đổi người / vai ⇒ khoá mới chưa có dữ liệu ⇒ `loading`
 *    ⇒ ẩn; không bao giờ trả tập của người trước;
 *  - KHÔNG giữ tập cũ bằng bất kỳ đường nào (không `placeholderData` / `initialData` / `keepPreviousData` / `useRef` /
 *    `useState` / `setQueryData` / `localStorage`) — trạng thái suy THUẦN từ truy vấn (`deriveServerGateState`);
 *  - bật chỉ khi có người dùng ĐÃ qua cổng hydrate (người do `useAppNavigation` đưa vào — cùng người với bộ lọc vai);
 *  - thử lại tự động: 4xx không; 5xx / mạng / sai dạng: một lần;
 *  - 403 mang mã `PASSWORD_CHANGE_REQUIRED` (tài khoản bị buộc đổi mật khẩu — chủ ý) ⇒ trạng thái RIÊNG
 *    `password_change_required` (thanh bên hiện câu "đổi mật khẩu", không "Thử lại"); vị từ là
 *    `isPasswordChangeRequiredError` — CÙNG vị từ với interceptor `client.ts`. Mọi lỗi khác (403 không mã / mã khác, 5xx, mạng,
 *    Zod) vẫn là `error`. Về quyền hai trạng thái như nhau: không tập `href`, ẩn mọi mục;
 *  - "Thử lại" (`retry`) = `resetQueries` khoá ĐẦY ĐỦ hiện hành, `exact: true`: xoá `data` của CHÍNH khoá này rồi tải lại
 *    ngay ⇒ khung chờ, không bao giờ hiện lại tập cũ (với `refetch()` / `invalidateQueries`, `data` cũ còn đó ⇒ menu cũ
 *    hiện lại suốt một lượt request — Codex lượt 2 SỬA 2); không chạm khoá người khác.
 */
import { useCallback, useMemo } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"

import { getMyNavigation } from "@/lib/api/navigation"
import { isPasswordChangeRequiredError } from "@/lib/auth/forced-password-change"
import { identityKeyPart } from "@/lib/auth/identity-key"
import { retryOnceUnless4xx } from "@/lib/navigation/retry-policy"
import { deriveServerGateState } from "@/lib/navigation/server-gate-state"
import type { ServerNavPermission } from "@/lib/navigation/visibility"

/** Tập `href` máy chủ cho phép — chỉ có khi `status === "ready"` (cùng kiểu với bước lọc 3 của `visibility.ts`). */
export type NavigationPermission = ServerNavPermission

export interface NavigationPermissionsResult {
  permission: NavigationPermission
  /** Nút "Thử lại" — đặt lại ĐÚNG khoá người + vai hiện hành rồi tải lại. */
  retry: () => void
}

type NavIdentity = { id?: number | null; role?: string | null } | null | undefined

export function navigationPermissionsKey(user: NavIdentity) {
  return ["me", "navigation", ...identityKeyPart(user)] as const
}

/**
 * @param user người ĐÃ qua cổng hydrate (lấy từ `useAppNavigation`); `null` ⇒ truy vấn tắt ⇒ `idle`.
 */
export function useNavigationPermissions(user: NavIdentity): NavigationPermissionsResult {
  const queryClient = useQueryClient()
  const enabled = user != null
  const queryKey = navigationPermissionsKey(user)

  const q = useQuery({
    queryKey,
    queryFn: getMyNavigation,
    enabled,
    staleTime: 60_000,
    refetchOnWindowFocus: true,
    retry: retryOnceUnless4xx,
  })

  const state = deriveServerGateState({
    enabled,
    status: q.status,
    fetchStatus: q.fetchStatus,
    failureCount: q.failureCount,
    isPlaceholderData: q.isPlaceholderData,
  })

  // Chỉ xét ở trạng thái `error` (không bao giờ lấn `ready` / `loading`): lỗi cuối cùng của truy vấn là 403 buộc đổi mật khẩu.
  // Tính NGOÀI `useMemo` và đưa vào `deps`: `state` và `q.data` có thể đứng yên trong khi lỗi đổi (5xx tự thử → lượt thử lại
  // trả 403 mã này: `state` vẫn `error`, `data` cùng tham chiếu) — thiếu khoá này thì giữ nhầm câu "không tải được menu".
  const passwordChangeRequired =
    state === "error" &&
    (isPasswordChangeRequiredError(q.error) ||
      (q.error as unknown as { response?: { status?: number } } | null)?.response?.status === 403)

  const permission = useMemo<NavigationPermission>(() => {
    if (passwordChangeRequired) return { status: "password_change_required" }
    if (state === "ready" && q.data) return { status: "ready", hrefs: new Set(q.data.hrefs) }
    if (state === "ready") return { status: "error" }
    return { status: state }
  }, [state, q.data, passwordChangeRequired])

  const [, , id, role] = queryKey
  const retry = useCallback(() => {
    void queryClient.resetQueries({ queryKey: navigationPermissionsKey({ id, role }), exact: true })
  }, [queryClient, id, role])

  return { permission, retry }
}
