// src/lib/navigation/retry-policy.ts
/**
 * Luật tự thử lại CHUNG của các truy vấn quyền máy chủ lượt L2 (menu, năm bảng chỉ tiêu) — MỘT chỗ (kế hoạch L2 bản 4 §2.2,
 * §2.12 "retry như menu"): 4xx (kể cả 401 / 403 / 404) không tự thử; 5xx / mạng / sai dạng: thử lại đúng một lần.
 */
import axios from "axios"

export function retryOnceUnless4xx(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error) && error.response && error.response.status < 500) return false
  return failureCount < 1
}
