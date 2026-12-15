// src/hooks/useSessionUser.ts
/**
 * Hook NHẸ "ai đang đăng nhập" — CÙNG luật với `useAuth().user` (`pickSessionUser`: `/users/me` trong bộ đệm, không thì kho
 * phiên) nhưng KHÔNG kéo phần còn lại của `useAuth`: không observer `/users/me` (không phát request), không thông báo lỗi,
 * không `useRouter`, không hiệu ứng đồng bộ kho (Codex L2 lượt 1 — Q1 (b): trước đây mỗi `useNavPathGate()` sinh thêm một
 * `useAuth()`). Chưa qua cổng hydrate — người gọi dùng `useSessionIdentity`.
 *
 * Đọc bộ đệm bằng đăng ký sự kiện của QueryCache, KHÔNG tạo observer: một observer tắt (`enabled: false` / `skipToken`) sẽ ghi
 * `options` của nó lên truy vấn `/users/me` ⇒ `invalidateQueries(["auth","me"])` có thể chạy `queryFn` sai. Thông báo gom như
 * observer của React Query (`notifyManager.batchCalls`) ⇒ cùng nhịp vẽ lại với `useAuth`, không cập nhật giữa lúc đang vẽ.
 */
import { useCallback, useSyncExternalStore } from "react"
import { notifyManager, useQueryClient } from "@tanstack/react-query"

import { AUTH_ME_QUERY_KEY, pickSessionUser } from "@/lib/auth/session-user"
import { useSessionSwitchPending } from "@/lib/auth/session-switch-notice"
import { useAuthStore } from "@/lib/stores/auth.store"
import type { User } from "@/types/api.types"

export function useSessionUser(): User | null {
  const queryClient = useQueryClient()
  const subscribe = useCallback(
    (onChange: () => void) => queryClient.getQueryCache().subscribe(notifyManager.batchCalls(onChange)),
    [queryClient],
  )
  const readMe = useCallback(() => queryClient.getQueryData<User>(AUTH_ME_QUERY_KEY), [queryClient])
  const me = useSyncExternalStore(subscribe, readMe, readMe)
  const stored = useAuthStore((s) => s.user)
  // Việc 1 lượt 2 (I18): chế độ chuyển phiên ⇒ không tin người trong kho chung (cùng luật với `useAuth().user`).
  const switchPending = useSessionSwitchPending()
  return pickSessionUser(me, stored, !switchPending)
}
