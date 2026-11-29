/**
 * Máy chủ giả MẶC ĐỊNH cho danh mục câu lý do (R2 nhóm 1 — `GET /api/admission-config/review-reasons`).
 *
 * Màn kết quả lần xét luôn tải danh mục này. Mặc định trả `{}` (danh mục rỗng) ⇒ mọi test cũ của màn giữ NGUYÊN câu đang khoá (bảng
 * câu giao diện rồi câu chung có mã) và tệp đã bật `chanRequestRo()` không thấy request rò. Ca cần câu máy chủ tự `server.use(...)`.
 */
import { http, HttpResponse } from "msw"

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"

export const REVIEW_REASONS_URL = `${API_BASE_URL}/api/admission-config/review-reasons`

export const reviewReasonHandlers = [http.get(REVIEW_REASONS_URL, () => HttpResponse.json({}))]
