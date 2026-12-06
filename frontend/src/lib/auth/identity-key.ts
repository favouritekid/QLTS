// src/lib/auth/identity-key.ts
/**
 * Phần DANH TÍNH của khoá React Query cho các truy vấn quyết hiện / ẩn theo NGƯỜI GỌI (menu, ba cờ cũ, năm bảng chỉ tiêu —
 * kế hoạch L2 bản 4 §2.7): `[mã người, vai]`.
 *
 * Vì sao: đổi người trong cùng trình duyệt mà không qua đăng nhập (vd. `/users/me` trả người khác) KHÔNG xoá bộ nhớ đệm
 * (`hooks/useAuth.ts`). Khoá không chứa người ⇒ người sau thấy cờ / menu của người trước tới khi làm mới. Khoá chứa mã người
 * VÀ vai ⇒ đổi người hoặc đổi vai là một khoá MỚI chưa có dữ liệu ⇒ đang tải ⇒ ẩn.
 *
 * Hàm thuần — không đọc kho, không gọi hook.
 */
export type IdentityKeyPart = readonly [id: number | null, role: string | null]

export function identityKeyPart(
  user: { id?: number | null; role?: string | null } | null | undefined,
): IdentityKeyPart {
  return [user?.id ?? null, user?.role ?? null] as const
}
