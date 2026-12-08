/**
 * Câu chữ của màn lỗi chung (error boundary của Next.js) — MỘT chỗ. Nguồn: bảng câu chữ nhóm 4 (4.1–4.10), owner duyệt nguyên bảng
 * 26-11 (R2); R4 (owner 26-11): KHÔNG in câu kỹ thuật (`error.message`) cho người dùng — chỉ câu tiếng Việt + "Mã lỗi" (khi có);
 * câu kỹ thuật vẫn ghi nhật ký (console / công cụ theo dõi lỗi) ở từng màn.
 *
 * Các màn `notifications` / `profile` / `settings` / `leads` đã có câu tiếng Việt từ trước — giữ NGUYÊN câu của chúng (không thuộc
 * bảng), chỉ đổi khuôn và bỏ in câu kỹ thuật.
 */
import axios from "axios"

export interface ErrorScreenCopy {
  title: string
  description: string
}

/** 4.1 — Quản trị (`admin/error.tsx`). */
export const ADMIN_ERROR_COPY: ErrorScreenCopy = {
  title: "Không tải được trang quản trị",
  description: "Vui lòng thử lại.",
}
/** 4.2 — Quản trị, không có quyền. */
export const ADMIN_FORBIDDEN_COPY: ErrorScreenCopy = {
  title: "Không có quyền truy cập",
  description: "Tài khoản của bạn không được dùng chức năng quản trị này.",
}
/** 4.3 — Hồ sơ tuyển sinh (`admissions/error.tsx`). */
export const ADMISSIONS_ERROR_COPY: ErrorScreenCopy = {
  title: "Không tải được danh sách hồ sơ",
  description: "Vui lòng thử lại.",
}
/** 4.4 — Bảng điều khiển (`(dashboard)/error.tsx`). */
export const DASHBOARD_ERROR_COPY: ErrorScreenCopy = {
  title: "Không tải được trang",
  description: "Có thể chỉ là lỗi tạm thời. Vui lòng thử lại.",
}
/** 4.5 — Toàn ứng dụng (`app/error.tsx`). */
export const APP_ERROR_COPY: ErrorScreenCopy = {
  title: "Đã có lỗi xảy ra",
  description: "Vui lòng thử lại hoặc quay về trang chính.",
}

/** Câu có sẵn từ trước (production `3ff8b7eb`) — giữ nguyên. */
export const NOTIFICATIONS_ERROR_COPY: ErrorScreenCopy = {
  title: "Lỗi Thông Báo",
  description: "Không thể tải thông báo. Vui lòng thử lại.",
}
export const PROFILE_ERROR_COPY: ErrorScreenCopy = {
  title: "Lỗi hồ sơ cá nhân",
  description: "Không thể tải thông tin hồ sơ. Vui lòng thử lại.",
}
export const SETTINGS_ERROR_COPY: ErrorScreenCopy = {
  title: "Lỗi Cài Đặt",
  description: "Không thể tải dữ liệu cài đặt. Vui lòng thử lại.",
}
export const LEADS_ERROR_TITLE = "Không thể tải dữ liệu"
export const LEADS_NETWORK_MESSAGE = "Không thể kết nối đến máy chủ. Vui lòng kiểm tra kết nối mạng hoặc thử lại sau."
export const LEADS_TIMEOUT_MESSAGE = "Yêu cầu hết thời gian chờ. Máy chủ có thể đang bận."
export const LEADS_GENERIC_MESSAGE = "Đã xảy ra lỗi không mong muốn khi tải danh sách lead."

/** 4.6 — mục giải thích. */
export const ERROR_DETAILS_HEADING = "Chi tiết lỗi"
/** 4.7 — "Mã lỗi: {mã}". */
export function errorCodeLine(digest: string): string {
  return `Mã lỗi: ${digest}`
}
/** 4.8 */
export const RETRY_LABEL = "Thử lại"
/** 4.9 */
export const GO_HOME_LABEL = "Về trang chính"
/** 4.10 */
export const RELOAD_LABEL = "Tải lại trang"

/** Trang chính của người đã đăng nhập (nút 4.9). */
export const HOME_PATH = "/dashboard"

function numericStatus(value: unknown): number | undefined {
  return typeof value === "number" && Number.isFinite(value) ? value : undefined
}

/**
 * Lỗi "không có quyền" (4.2) — đọc mã trạng thái CÓ CẤU TRÚC (lỗi axios 403, hoặc lỗi mang `status` / `statusCode` 403), KHÔNG đọc
 * chữ tiếng Anh của `error.message`. Lỗi của thành phần máy chủ (Next.js chỉ gửi `digest`, không gửi lỗi gốc) ⇒ không biết ⇒ màn
 * lỗi thường (4.1).
 */
export function isPermissionDeniedError(error: unknown): boolean {
  if (axios.isAxiosError(error)) return error.response?.status === 403
  if (error === null || typeof error !== "object") return false
  const o = error as { status?: unknown; statusCode?: unknown }
  return numericStatus(o.status) === 403 || numericStatus(o.statusCode) === 403
}
