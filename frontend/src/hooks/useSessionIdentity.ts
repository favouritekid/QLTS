// src/hooks/useSessionIdentity.ts
/**
 * DANH TÍNH DUY NHẤT cho mọi thứ quyết hiện / ẩn theo người gọi — menu (`useAppNavigation` → `useNavigationPermissions`), ba cờ
 * cũ (Lô duyệt giấy, Duyệt chéo, Văn bản Hội đồng) và API năm bảng chỉ tiêu (Codex L2 lượt 1 — Q1 phương án (b), §7 một nguồn).
 * Trước đây menu theo `useAuth` còn cờ + năm theo kho phiên ⇒ hai người khác nhau có thể trộn trong một lần vẽ.
 *
 *  - `user`: người của `useSessionUser` (cùng luật `useAuth().user`) SAU cổng hydrate — lần vẽ client đầu luôn `null`, như máy
 *    chủ (mỗi lời gọi có cờ `useHasMounted` riêng, xem `useAppNavigation.hydration.test.tsx`);
 *  - `hydrated`: đã qua cổng — truy vấn cờ chỉ bật khi `true` (không request dưới khoá `[null, null]` trước hydrate);
 *  - `keyPart`: `[mã người, vai]` cho khoá React Query (`identityKeyPart`).
 *
 * Chỉ dùng làm KHOÁ ĐỆM / cổng bật truy vấn; KHÔNG dùng để quyết hiện / ẩn theo vai (V3 Thin Client — hiện / ẩn theo máy chủ).
 */
import { useMemo } from "react"

import { useHasMounted } from "@/hooks/useHasMounted"
import { useSessionUser } from "@/hooks/useSessionUser"
import { identityKeyPart, type IdentityKeyPart } from "@/lib/auth/identity-key"
import type { User } from "@/types/api.types"

export interface SessionIdentity {
  hydrated: boolean
  user: User | null
  keyPart: IdentityKeyPart
}

export function useSessionIdentity(): SessionIdentity {
  const hydrated = useHasMounted()
  const sessionUser = useSessionUser()
  const user = hydrated ? sessionUser : null
  const [id, role] = identityKeyPart(user)
  return useMemo(() => ({ hydrated, user, keyPart: [id, role] as const }), [hydrated, user, id, role])
}
