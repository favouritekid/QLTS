/** Mảnh dùng chung của các khuôn lần xét (`review-sessions`, `review-selections`, `review-decision`, `review-outcome`). */
import { z } from "zod"

/** Chuỗi điểm của PHẢN HỒI (HĐ4 §1.4, HĐ3). */
export const SCORE_TEXT_PATTERN = /^\d{1,3}\.\d{2}$/

export const id = z.number().int().positive()
export const int = z.number().int()
export const isoTime = z.string().min(1)
export const scoreText = z.string().regex(SCORE_TEXT_PATTERN)
/** Mã băm của dòng kiểm. */
export const rowHash = z.string().regex(/^[0-9a-f]{64}$/)

/** Độ dài theo KÝ TỰ (code point) như `len()` của Python ở máy chủ — không theo đơn vị UTF-16 của JS. */
export function codePointLength(s: string): number {
  return Array.from(s).length
}

/** Lý do BẮT BUỘC của một thao tác: 1 tới `max` ký tự SAU khi cắt khoảng trắng hai đầu (kiểm DẠNG; máy chủ là chốt). */
export function reasonText(max: number) {
  return z.string().refine((s) => {
    const n = codePointLength(s.trim())
    return n >= 1 && n <= max
  })
}

/**
 * Khoá S2 thêm vào phản hồi CÓ SẴN: máy chủ trước S2 không gửi (hai ảnh lệch phiên bản lúc triển khai hoặc lùi) ⇒ đọc là `null`. Chỉ
 * dùng cho khoá mà `null` nghĩa là "không biết", không bao giờ cho khoá mang nghĩa "được phép" hay "còn mới".
 */
export function nullIfAbsent<T extends z.ZodType>(schema: T) {
  return schema.nullable().default(null)
}
