// src/lib/auth/session-user.ts
/**
 * MỘT luật "ai đang đăng nhập" phía giao diện (Codex L2 lượt 1 — Q1 phương án (b)): người của `/users/me` trong bộ đệm React
 * Query nếu có, không thì người trong kho phiên. `useAuth` (trường `user`) và hook nhẹ `useSessionUser` (menu, ba cờ cũ, năm
 * bảng chỉ tiêu) cùng gọi hàm này — không viết lại luật ở chỗ thứ hai.
 *
 * Hàm thuần — không đọc kho, không gọi hook.
 */
import type { User } from "@/types/api.types"

/** Khoá React Query của `/users/me` (observer DUY NHẤT nằm trong `useAuth`). */
export const AUTH_ME_QUERY_KEY = ["auth", "me"] as const

export function pickSessionUser(me: User | null | undefined, stored: User | null | undefined): User | null {
  return me ?? stored ?? null
}
