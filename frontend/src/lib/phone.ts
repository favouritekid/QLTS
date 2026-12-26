/**
 * Số điện thoại: cách HIỆN và cách GỌI. Chỉ là trình bày; số gốc từ máy chủ không đổi.
 */

/** Tách nhóm 4-3-3 cho số 10 chữ số bắt đầu bằng 0; mọi dạng khác (kể cả `+84…`) giữ nguyên văn. */
export function formatPhone(phone: string): string {
  return /^0\d{9}$/.test(phone) ? `${phone.slice(0, 4)} ${phone.slice(4, 7)} ${phone.slice(7)}` : phone
}

/**
 * Số liền để gọi / chép: bỏ khoảng trắng, chấm, gạch, ngoặc; giữ dấu `+` đầu. Không ra 8–15 chữ số (vd hai số trong một ô,
 * có chữ) ⇒ `null`: không tạo liên kết gọi.
 */
export function toDialNumber(phone: string): string | null {
  const compact = phone.replace(/[\s.\-()]/g, "")
  return /^\+?\d{8,15}$/.test(compact) ? compact : null
}
