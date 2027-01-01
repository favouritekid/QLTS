/**
 * ARCHITECTURE STANDARD: Centralized Error Handler
 * 
 * This module provides unified error handling for all API mutations.
 * 
 * Rules:
 * - ALL mutations MUST use handleApiError() in onError
 * - NO direct toast.error() calls in mutation handlers
 * - Backend error codes are mapped to Vietnamese user messages
 * 
 * @see FRONTEND_ARCHITECTURE_V3.md Section 2.4
 */

import axios, { AxiosError } from 'axios'
import { toast } from 'sonner'
import type { QueryClient } from '@tanstack/react-query'

import { userFacingUnavailableDetail } from '@/lib/api/error-codes'

import { PROFILE_HELD_BY_REVIEW_SESSION_ERROR_CODE, PROFILE_VERSION_CONFLICT_ERROR_CODE } from '@/lib/api/error-codes'

// =============================================================================
// ERROR CODE TAXONOMY
// =============================================================================

export type ErrorCode = 
  | 'VALIDATION_FAILED'       // 400 - Form validation errors
  | 'AUTHENTICATION_REQUIRED' // 401 - Redirect to login
  | 'PERMISSION_DENIED'       // 403 - Show access denied
  | 'RESOURCE_NOT_FOUND'      // 404 - Show not found
  | 'STATE_CONFLICT'          // 409 - Optimistic lock conflict
  | 'BUSINESS_RULE_VIOLATION' // 422 - Business logic error
  | 'RATE_LIMITED'            // 429 - Too many requests
  | 'SERVER_ERROR'            // 500 - System error
  | 'UNKNOWN'                 // Fallback

// =============================================================================
// API ERROR STRUCTURE
// =============================================================================

export interface ApiErrorResponse {
  code?: ErrorCode
  /**
   * Mã lỗi máy-đọc do backend gửi (`base_app_exception_handler` trả
   * `{detail, error_code}` — xem `app/middleware/exception_handlers.py`).
   * KHÁC `code` ở trên: `code` là taxonomy của frontend và backend hiện
   * KHÔNG gửi field đó. Chỉ dùng `error_code` để phân biệt các nghĩa khác
   * nhau của cùng một HTTP status (xem `handleConflictError`) — việc map
   * toàn bộ taxonomy sang `error_code` là một thay đổi riêng.
   */
  error_code?: string
  message?: string
  detail?: string | Array<{ msg: string; loc: string[] }>
  field_errors?: Record<string, string[]>
  /** 422 kiểm dạng (`pydantic_validation_error_handler`): danh sách `{type, loc, msg, …}` — CHỈ đọc `loc`, không in `msg`. */
  errors?: unknown[]
}

/**
 * `error_code` của backend mà message ĐÃ được viết cho người dùng cuối:
 * tiếng Việt, nói rõ phải làm gì. Chỉ những mã này được hiện `detail` thô.
 *
 * `DuplicateResourceError` (`app/utils/exceptions.py`) là mã như vậy — vd
 * "Số điện thoại này đã được sử dụng. Lead: … - Đơn vị: … - Quản lý bởi: …",
 * và backend CỐ Ý kèm tên/đơn vị/officer để officer xử lý được ca cross-unit
 * (`app/services/lead_service.py:1564`).
 *
 * Ngược lại `ConflictError` dùng chung mã `CONFLICT` cho nhiều thứ, trong đó
 * có chuỗi nội bộ/tiếng Anh không được để lộ ra UI: "Technical user 'system'
 * is not configured", "Inconsistent application fee ledger: payment method",
 * "Multiple application fee rows exist for this profile".
 */
//
// Review max PR #724 (R8): hai mã 409 của Văn bản Hội đồng có câu tiếng Việt viết cho người dùng (kể cả hướng dẫn
// ghi nhận văn bản điều chỉnh / huỷ trước, làm dòng cấu hình mới) — trước đây bị thay bằng câu chung:
// `COUNCIL_DECISION_LOCKS_PROFILE` (`QuyetDinhKhoaHoSo`, `app/utils/exceptions.py`) và
// `CAU_HINH_DA_DUOC_QUYET_DINH_DUNG` (trigger khoá cấu hình, `exception_handlers.py`). Câu "thử lại" của deadlock đi
// ra với mã chung `CONFLICT` (mang cả chuỗi nội bộ) ⇒ KHÔNG thêm — giữ câu chung "…kiểm tra lại".
//
// Owner 22-11 (công cụ ghép trường THCS câu 1 + câu 409): `PROFILE_VERSION_CONFLICT` — lưu / thao tác trên hồ sơ bằng bản
// đã cũ (khoá lạc quan `version` lệch) ở MỌI đường của hồ sơ. Câu của máy chủ nói rõ phải tải lại trang.
//
// `PROFILE_HELD_BY_REVIEW_SESSION` — em đang giữ chỗ ở một lần xét đã khoá. Câu của máy chủ nêu số lần xét và việc phải làm
// trước; thay bằng câu chung thì cán bộ không biết phải mở khoá lần xét, cứ bấm lại.
const USER_FACING_CONFLICT_CODES = new Set<string>([
  'DUPLICATE_RESOURCE',
  'COUNCIL_DECISION_LOCKS_PROFILE',
  'CAU_HINH_DA_DUOC_QUYET_DINH_DUNG',
  PROFILE_VERSION_CONFLICT_ERROR_CODE,
  PROFILE_HELD_BY_REVIEW_SESSION_ERROR_CODE,
])

// =============================================================================
// HANDLER OPTIONS
// =============================================================================

export interface HandleErrorOptions {
  /** QueryClient for invalidating queries on conflict */
  queryClient?: QueryClient
  /** Query keys to invalidate on conflict */
  invalidateKeys?: unknown[][]
  /**
   * Callback khi gặp 409. ⚠️ Chạy TỰ ĐỘNG trên mọi 409 (trước đây chỉ chạy
   * khi user bấm nút "Làm mới" — nút đó đã bỏ). Không dùng cho hành động phá
   * huỷ (đóng dialog, điều hướng, huỷ draft): một 409 trùng số điện thoại sẽ
   * kích hoạt nó và xoá mất form officer đang nhập.
   */
  onConflict?: () => void
  /** Callback when validation error (400) occurs with field errors */
  onValidation?: (errors: Record<string, string[]>) => void
  /** Custom context for error message (e.g., "cập nhật hồ sơ") */
  context?: string
  /**
   * Nhãn ô của biểu mẫu cho lỗi 422 kiểm dạng (bảng câu chữ 2.2): khoá = đường dẫn ô trong thân gửi lên (phần CHUỖI của `loc`, bỏ
   * `body` / `query` / `path` đầu, nối bằng dấu chấm — vd `phone`, `guardian.phone`), giá trị = ĐÚNG nhãn đang hiện trên biểu mẫu.
   * Không truyền / không khớp ô nào ⇒ câu 2.3. Tên ô CHỈ lấy từ đây — không bao giờ in `msg` kỹ thuật của máy chủ.
   */
  fieldLabels?: Readonly<Record<string, string>>
}

// =============================================================================
// 422 KIỂM DẠNG — bảng câu chữ nhóm 2 (owner duyệt 26-11, R2)
// =============================================================================

/** Bảng câu chữ 2.2 — tiêu đề khi biết ô sai. */
export const VALIDATION_FIELDS_TITLE = 'Chưa lưu được — có ô chưa đúng'
/** Bảng câu chữ 2.3 — tiêu đề khi không biết ô nào sai. */
export const VALIDATION_UNKNOWN_TITLE = 'Chưa lưu được — dữ liệu chưa hợp lệ'
/** Bảng câu chữ 2.3 — dòng dưới. */
export const VALIDATION_UNKNOWN_DESCRIPTION = 'Kiểm tra lại các ô vừa sửa rồi lưu lại.'
/** Bảng câu chữ 2.2: hiện tối đa 3 tên ô. */
export const VALIDATION_MAX_FIELDS_SHOWN = 3

/** Bảng câu chữ 2.2 — "Kiểm tra lại: {ô 1}, {ô 2}, {ô 3}" + " và {n} ô khác" khi còn. */
export function validationFieldsDescription(labels: readonly string[], more: number): string {
  const head = `Kiểm tra lại: ${labels.join(', ')}`
  return more > 0 ? `${head} và ${more} ô khác` : head
}

/** Mã `error_code` của handler 422 kiểm dạng (`exception_handlers.py`). */
export const REQUEST_VALIDATION_ERROR_CODE = 'VALIDATION_ERROR'

const LOC_SOURCES = new Set<string>(['body', 'query', 'path', 'header', 'cookie'])

/** Khoá ô của MỘT lỗi kiểm dạng: phần chuỗi của `loc`, bỏ nguồn đầu (`body`…), nối dấu chấm; rỗng ⇒ lỗi cả thân (không có ô). */
function validationFieldKey(loc: readonly string[]): string {
  const parts = loc.length > 0 && LOC_SOURCES.has(loc[0]) ? loc.slice(1) : loc
  return parts.join('.')
}

/**
 * 422 kiểm dạng ⇒ tiêu đề + dòng dưới (bảng câu chữ 2.2 / 2.3). Ô có nhãn trong `fieldLabels` ⇒ tên ô (không lặp, giữ thứ tự máy
 * chủ), tối đa 3; ô còn lại (kể cả ô không có nhãn) gộp vào "và {n} ô khác". Không ô nào có nhãn ⇒ câu 2.3. KHÔNG đọc `msg`.
 */
export function describeRequestValidation(
  view: Pick<ApiErrorView, 'validation'>,
  fieldLabels?: Readonly<Record<string, string>>,
): { title: string; description: string } {
  const labels: string[] = []
  const unknownKeys = new Set<string>()
  const seenKeys = new Set<string>()
  for (const issue of view.validation) {
    const key = validationFieldKey(issue.loc)
    if (seenKeys.has(key)) continue
    seenKeys.add(key)
    const label =
      fieldLabels && key !== '' && Object.prototype.hasOwnProperty.call(fieldLabels, key) ? fieldLabels[key]?.trim() : undefined
    if (label) {
      if (!labels.includes(label)) labels.push(label)
    } else {
      unknownKeys.add(key)
    }
  }
  if (labels.length === 0) {
    return { title: VALIDATION_UNKNOWN_TITLE, description: VALIDATION_UNKNOWN_DESCRIPTION }
  }
  const shown = labels.slice(0, VALIDATION_MAX_FIELDS_SHOWN)
  const more = labels.length - shown.length + unknownKeys.size
  return { title: VALIDATION_FIELDS_TITLE, description: validationFieldsDescription(shown, more) }
}

/** Lỗi này có phải 422 KIỂM DẠNG của máy chủ (không phải 422 nghiệp vụ mang câu tiếng Việt viết cho người dùng)? */
export function isRequestValidationError(view: Pick<ApiErrorView, 'status' | 'errorCode' | 'validation'>): boolean {
  return view.status === 422 && (view.errorCode === REQUEST_VALIDATION_ERROR_CODE || view.validation.length > 0)
}

// =============================================================================
// MAIN HANDLER
// =============================================================================

/**
 * Handle API errors with consistent UI feedback.
 * 
 * @param error - Axios error from mutation
 * @param options - Optional handlers for specific error types
 * 
 * @example
 * useMutation({
 *   mutationFn: updateProfile,
 *   onError: (error) => handleApiError(error, {
 *     queryClient,
 *     invalidateKeys: [profileKeys.detail(id)],
 *   })
 * })
 */
export function handleApiError(
  error: AxiosError<ApiErrorResponse>,
  options: HandleErrorOptions = {}
): void {
  // Đọc lỗi qua ĐÚNG bộ đọc chung (`readApiError`) — cùng nguồn với lỗi hiện tại chỗ của các
  // module (vd văn bản Hội đồng). Toast giữ nguyên câu chữ như trước.
  const parsed = readApiError(error)
  const status = parsed.status
  const data = parsed.data as ApiErrorResponse | undefined
  const code = data?.code ?? mapStatusToCode(status)

  // Bảng câu chữ 2.2 / 2.3: 422 kiểm dạng ⇒ câu tiếng Việt theo nhãn ô biểu mẫu truyền vào; KHÔNG in `detail` / `msg` kỹ thuật.
  // 422 khác (câu nghiệp vụ tiếng Việt, vd email 3.1) đi tiếp nhánh BUSINESS_RULE_VIOLATION như cũ.
  if (data?.code === undefined && isRequestValidationError(parsed)) {
    const { title, description } = describeRequestValidation(parsed, options.fieldLabels)
    toast.error(title, { description })
    return
  }

  switch (code) {
    case 'STATE_CONFLICT':
      handleConflictError(data, options)
      break
      
    case 'VALIDATION_FAILED':
      handleValidationError(data, options)
      break
      
    case 'PERMISSION_DENIED':
      toast.error('Bạn không có quyền thực hiện thao tác này')
      break
      
    case 'AUTHENTICATION_REQUIRED':
      toast.error('Phiên đăng nhập hết hạn', { 
        description: 'Vui lòng đăng nhập lại' 
      })
      break
      
    case 'RESOURCE_NOT_FOUND':
      toast.error('Không tìm thấy dữ liệu', {
        description: 'Dữ liệu có thể đã bị xóa hoặc di chuyển'
      })
      break
      
    case 'BUSINESS_RULE_VIOLATION':
      toast.error('Không thể thực hiện', { 
        description: extractMessage(data) 
      })
      break
      
    case 'RATE_LIMITED':
      toast.warning('Vui lòng thử lại sau', { 
        description: 'Quá nhiều yêu cầu trong thời gian ngắn' 
      })
      break
      
    case 'SERVER_ERROR':
      // 503 của họ fail-closed (`USER_FACING_UNAVAILABLE_ERROR_CODES` / mã 503 của T6) ⇒ hiện câu máy chủ viết cho
      // người dùng (vd "Không ghi được nhật ký từ chối — hồ sơ chưa đổi, vui lòng thử lại."). 500 / 502 / 504, 503 không
      // thân JSON (nginx, mạng) hay mã khác ⇒ câu chung, KHÔNG in `detail` (tránh lộ chuỗi nội bộ).
      toast.error('Lỗi hệ thống', {
        description:
          userFacingUnavailableDetail({ status, data: parsed.data }) ??
          'Vui lòng thử lại sau hoặc liên hệ hỗ trợ'
      })
      break
      
    default:
      const contextMsg = options.context ? `Lỗi ${options.context}` : 'Đã có lỗi xảy ra'
      toast.error(contextMsg, { description: extractMessage(data) })
  }
}

// =============================================================================
// SHARED PARSER — MỘT nguồn đọc thân lỗi API (toast của handleApiError + lỗi tại chỗ)
// =============================================================================

/** Một lỗi kiểm dạng (422) — CHỈ `loc` (phần chuỗi) + `msg`; KHÔNG `input` / `ctx` (có thể mang
 * dữ liệu người dùng vừa gửi, vd danh sách mã hồ sơ). */
export interface ApiValidationIssue {
  loc: string[]
  msg: string
}

export interface ApiErrorView {
  /** lỗi của axios (có thể không có phản hồi) */
  isAxios: boolean
  /** có phản hồi HTTP (false = mất mạng / không tới máy chủ) */
  hasResponse: boolean
  status?: number
  /** `error_code` của máy chủ (`base_app_exception_handler` / handler 422) */
  errorCode?: string
  /** `code` của máy chủ (vd `ADMISSION_FROZEN` của middleware đóng băng) */
  serverCode?: string
  /** `detail` khi là CHUỖI */
  detail?: string
  /** 422 — danh sách ở khoá `errors` của handler THẬT (`exception_handlers.py`
   * `pydantic_validation_error_handler`), không ở `detail` */
  validation: ApiValidationIssue[]
  /** 503 + `code: ADMISSION_FROZEN` — đóng băng tuyển sinh */
  frozen: boolean
  /** thân lỗi (object) — phần riêng của module đọc thêm (vd cổng dựng bộ); undefined nếu không có */
  data?: Record<string, unknown>
}

/** Review max PR #724 (R9): mã 503 của cơ chế đóng băng HAI tầng — `ADMISSION_FROZEN` (middleware backend) và
 * `NGINX_ADMISSION_FROZEN` (nginx trả lời TRƯỚC, `nginx/templates/default.conf.template`; vùng regex phủ
 * `/api/admission-config/council-documents`). Thiếu mã nginx ⇒ mọi nhánh riêng cho đóng băng không chạy ở production. */
const FROZEN_SERVER_CODES = new Set<string>(["ADMISSION_FROZEN", "NGINX_ADMISSION_FROZEN"])

/** Đọc một lỗi bất kỳ ⇒ dạng chuẩn. Không đọc `config` / thân yêu cầu của lỗi axios. */
export function readApiError(error: unknown): ApiErrorView {
  if (!axios.isAxiosError(error)) {
    return { isAxios: false, hasResponse: false, validation: [], frozen: false }
  }
  const res = error.response
  if (!res) return { isAxios: true, hasResponse: false, validation: [], frozen: false }
  const data =
    res.data && typeof res.data === "object" && !Array.isArray(res.data)
      ? (res.data as Record<string, unknown>)
      : undefined
  const asString = (v: unknown) => (typeof v === "string" && v.length > 0 ? v : undefined)
  const errors = Array.isArray(data?.errors) ? (data?.errors as unknown[]) : []
  const validation = errors
    .map((x): ApiValidationIssue | undefined => {
      const o = x && typeof x === "object" ? (x as Record<string, unknown>) : {}
      const msg = asString(o.msg)
      if (!msg) return undefined
      const loc = Array.isArray(o.loc) ? o.loc.filter((p): p is string => typeof p === "string") : []
      return { loc, msg }
    })
    .filter((x): x is ApiValidationIssue => x !== undefined)
  const serverCode = asString(data?.code)
  return {
    isAxios: true,
    hasResponse: true,
    status: res.status,
    errorCode: asString(data?.error_code),
    serverCode,
    detail: asString(data?.detail),
    validation,
    frozen: res.status === 503 && serverCode !== undefined && FROZEN_SERVER_CODES.has(serverCode),
    data,
  }
}

// =============================================================================
// SPECIALIZED HANDLERS
// =============================================================================

/**
 * 409 — nhiều nghĩa rất khác nhau dùng chung một HTTP status: trùng dữ liệu
 * (`DUPLICATE_RESOURCE`), xung đột phiên bản và xung đột trạng thái (cả hai
 * đều là `CONFLICT`).
 *
 * Trước đây handler chỉ xử lý theo một nghĩa: toast cứng "Dữ liệu đã được cập
 * nhật bởi người khác" + nút "Làm mới", và NÉM ĐI `detail` của backend. Audit
 * prod 2026-07-30: một hồ sơ nhận 20 lần 409 trong 6 phút vì officer nhập số
 * điện thoại của phụ huynh vào ô SĐT thí sinh — backend nói rõ lý do, nhưng
 * officer chỉ thấy câu về "người khác cập nhật" nên bấm Làm mới rồi Lưu lại,
 * y hệt, hàng chục lần.
 *
 * Nay:
 *  - LUÔN background-invalidate (im lặng, không cần user bấm gì) để màn hình
 *    tự sửa ở các ca refetch giải quyết được — vd xung đột trạng thái sau khi
 *    người khác đã duyệt. An toàn với form đang nhập dở: effect reset form ở
 *    `AdmissionDetailClient.tsx:200` có guard `!isDirty` nên draft được giữ.
 *  - Chỉ hiện `detail` thô khi mã lỗi nằm trong `USER_FACING_CONFLICT_CODES`;
 *    các mã khác dùng câu tiếng Việt chung để không lộ chuỗi nội bộ.
 *  - KHÔNG có nút "Làm mới": nút đó vốn không thoát được bế tắc (guard
 *    `!isDirty` giữ `version` cũ trong form) mà chỉ khuyến khích bấm lại.
 *    Nút làm mới hiệu quả cần một `error_code` riêng cho optimistic-lock —
 *    thuộc đợt đồng bộ contract, không làm ở hotfix này.
 */
function handleConflictError(
  data: ApiErrorResponse | undefined,
  options: HandleErrorOptions
): void {
  // Background-invalidate: cache có thể đã cũ so với server ở mọi loại 409.
  options.invalidateKeys?.forEach(key =>
    options.queryClient?.invalidateQueries({ queryKey: key })
  )
  options.onConflict?.()

  const isUserFacing =
    data?.error_code !== undefined && USER_FACING_CONFLICT_CODES.has(data.error_code)
  const message = isUserFacing ? extractMessage(data) : ''
  // Không dùng 'Không thể thực hiện' khi thiếu context — đó là tiêu đề của 422
  // BUSINESS_RULE_VIOLATION; trùng tiêu đề thì user (và screenshot hỗ trợ)
  // không phân biệt được "xung đột dữ liệu" với "nghiệp vụ từ chối".
  const title = options.context
    ? `Không thể ${options.context}`
    : 'Dữ liệu bị trùng hoặc đã thay đổi'

  toast.error(title, {
    description:
      message ||
      'Dữ liệu vừa nhập bị trùng hoặc đã thay đổi trên hệ thống. Vui lòng kiểm tra lại.',
    duration: 10000, // Message backend thường dài — để user đọc kịp
  })
}

function handleValidationError(
  data: ApiErrorResponse | undefined, 
  options: HandleErrorOptions
): void {
  const fieldErrors = data?.field_errors ?? {}
  
  if (Object.keys(fieldErrors).length > 0) {
    options.onValidation?.(fieldErrors)
    const errorMessages = Object.values(fieldErrors).flat()
    toast.error('Vui lòng kiểm tra lại thông tin', {
      description: errorMessages.slice(0, 3).join(', ') + 
        (errorMessages.length > 3 ? ` (+${errorMessages.length - 3} lỗi khác)` : '')
    })
  } else {
    toast.error('Dữ liệu không hợp lệ', { 
      description: extractMessage(data) 
    })
  }
}

// =============================================================================
// UTILITY FUNCTIONS
// =============================================================================

function mapStatusToCode(status?: number): ErrorCode {
  switch (status) {
    case 400: return 'VALIDATION_FAILED'
    case 401: return 'AUTHENTICATION_REQUIRED'
    case 403: return 'PERMISSION_DENIED'
    case 404: return 'RESOURCE_NOT_FOUND'
    case 409: return 'STATE_CONFLICT'
    case 422: return 'BUSINESS_RULE_VIOLATION'
    case 429: return 'RATE_LIMITED'
    case 500: 
    case 502:
    case 503:
    case 504:
      return 'SERVER_ERROR'
    default: 
      return 'UNKNOWN'
  }
}

function extractMessage(data?: ApiErrorResponse): string {
  if (!data) return ''
  if (typeof data.detail === 'string') return data.detail
  if (Array.isArray(data.detail)) {
    return data.detail.map(e => e.msg).join(', ')
  }
  return data.message ?? ''
}

/**
 * Check if an error is a specific type.
 * Useful for conditional handling in components.
 */
export function isErrorType(
  error: AxiosError<ApiErrorResponse>, 
  type: ErrorCode
): boolean {
  const status = error.response?.status
  const code = error.response?.data?.code
  return code === type || mapStatusToCode(status) === type
}
