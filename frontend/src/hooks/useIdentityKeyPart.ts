// src/hooks/useIdentityKeyPart.ts
/**
 * Phần DANH TÍNH (`[mã người, vai]`) cho khoá React Query của ba cờ cũ (Lô duyệt giấy, Duyệt chéo, Văn bản Hội đồng) và
 * truy vấn năm bảng chỉ tiêu — kế hoạch L2 bản 4 §2.7.
 *
 * Đọc từ kho phiên (`useAuthStore`), KHÔNG qua `useAuth`: các hook cờ được gọi ở nhiều trang / thành phần không gắn bộ định
 * tuyến (`useAuth` kéo `useRouter`) và không được phát thêm request `/users/me`. Chỉ dùng làm KHOÁ ĐỆM (cô lập dữ liệu
 * theo người), KHÔNG dùng để quyết hiện / ẩn theo vai — hiện / ẩn vẫn theo cờ máy chủ (V3 Thin Client).
 */
import { useMemo } from "react"

import { identityKeyPart, type IdentityKeyPart } from "@/lib/auth/identity-key"
import { useAuthStore } from "@/lib/stores/auth.store"

export function useIdentityKeyPart(): IdentityKeyPart {
  const user = useAuthStore((s) => s.user)
  const [id, role] = identityKeyPart(user)
  return useMemo(() => [id, role] as const, [id, role])
}
