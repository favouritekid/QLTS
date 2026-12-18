/**
 * Hàm THUẦN của trang "Duyệt chéo": bộ lọc người tư vấn ↔ giá trị ô chọn, dòng hàng đợi hiện thế nào, phản hồi có "khớp" lựa
 * chọn hay không. Một nguồn cho cả khoá truy vấn, tham số gửi đi, ô chọn và việc khoá nút — không tính lại ở chỗ thứ hai.
 *
 * Không đọc kho, không gọi hook. Giao diện CHỈ trình bày thứ máy chủ trả (V3 Thin Client): không suy tên, không suy ai là
 * người tư vấn.
 */
import type {
  CrossReviewAppliedFilter,
  CrossReviewCounselorOption,
  CrossReviewQueueItem,
  CrossReviewQueuePage,
} from "@/lib/zod/document-review"

/** "Tất cả" — không gửi tham số lọc nào. */
export const NO_QUEUE_FILTER: CrossReviewAppliedFilter = { counselor_id: null, unassigned: false }

/** Giá trị `<option>`: "" = Tất cả; mã số = người tư vấn đó; chữ này = "Chưa phân công". */
export const UNASSIGNED_OPTION_VALUE = "unassigned"

export const CROSS_QUEUE_TEXT = {
  filterLabel: "Người tư vấn",
  all: "Tất cả",
  unassigned: "Chưa phân công",
  loading: "Đang tải…",
  reload: "Tải lại",
  clearFilter: "Bỏ lọc",
  errorGeneric: "Không tải được hàng đợi — thử lại sau.",
  errorForbidden: "Bạn không có quyền xem hàng đợi duyệt chéo.",
  dialogLocked: "Hàng đợi phía sau đang tải lại hoặc bị lỗi — chưa gửi được. Chờ tải xong, hoặc đóng hộp rồi bấm \"Tải lại\".",
  counselorPrefix: "Tư vấn:",
  receiverPrefix: "Người nhận giấy:",
} as const

export function sameQueueFilter(a: CrossReviewAppliedFilter, b: CrossReviewAppliedFilter): boolean {
  return a.counselor_id === b.counselor_id && a.unassigned === b.unassigned
}

export function isNoQueueFilter(f: CrossReviewAppliedFilter): boolean {
  return sameQueueFilter(f, NO_QUEUE_FILTER)
}

export function filterToOptionValue(f: CrossReviewAppliedFilter): string {
  if (f.unassigned) return UNASSIGNED_OPTION_VALUE
  return f.counselor_id === null ? "" : String(f.counselor_id)
}

/** Giá trị `<option>` → bộ lọc. Giá trị lạ (không phải "", "unassigned", số nguyên dương) ⇒ "Tất cả". */
export function optionValueToFilter(value: string): CrossReviewAppliedFilter {
  if (value === UNASSIGNED_OPTION_VALUE) return { counselor_id: null, unassigned: true }
  if (!/^\d+$/.test(value)) return NO_QUEUE_FILTER
  const id = Number(value)
  return Number.isSafeInteger(id) && id > 0 ? { counselor_id: id, unassigned: false } : NO_QUEUE_FILTER
}

/**
 * Lựa chọn HỢP LỆ (khuôn `selectedIdIn` của `CrossReviewGrantsClient`): chưa có phản hồi nào ⇒ giữ nguyên lựa chọn; có phản hồi
 * mà không có danh sách `counselors` (máy chủ cũ) ⇒ "Tất cả"; có danh sách mà lựa chọn không còn trong đó (người ấy hết giấy
 * chờ) ⇒ "Tất cả". Thứ hiện trên ô chọn luôn bằng thứ được gửi đi.
 */
export function validQueueFilter(
  selected: CrossReviewAppliedFilter,
  page: Pick<CrossReviewQueuePage, "counselors"> | undefined,
): CrossReviewAppliedFilter {
  if (isNoQueueFilter(selected) || page === undefined) return selected
  const options = page.counselors
  if (options === undefined) return NO_QUEUE_FILTER
  const present = options.some((o) =>
    selected.unassigned ? o.id === null : selected.counselor_id !== null && o.id === selected.counselor_id,
  )
  return present ? selected : NO_QUEUE_FILTER
}

/** Giá trị `<option>` của một mục `counselors`. */
export function counselorOptionValue(o: CrossReviewCounselorOption): string {
  return o.id === null ? UNASSIGNED_OPTION_VALUE : String(o.id)
}

/**
 * Chữ của một mục ô chọn: "Tên (số giấy)". Hai mục KHÁC nhau mà trùng tên (kể cả một người tên đúng "Chưa phân công") ⇒ mỗi
 * mục có mã người thêm "· #mã" để không chọn nhầm; mục "Chưa phân công" (id null) giữ nguyên.
 */
export function counselorOptionLabel(
  option: CrossReviewCounselorOption,
  all: readonly CrossReviewCounselorOption[],
): string {
  const duplicated = option.id !== null && all.some((o) => o.id !== option.id && o.name === option.name)
  return `${option.name}${duplicated ? ` · #${option.id}` : ""} (${option.document_count})`
}

/**
 * Phản hồi có chứng minh được là ĐÃ LỌC đúng lựa chọn không? Máy chủ cũ BỎ QUA tham số lạ ⇒ không bao giờ tin là đã lọc nếu
 * thiếu `applied_filter` (trừ khi đang chọn "Tất cả" — không có gì để lọc). Có `applied_filter` mà lệch ⇒ không khớp.
 */
export function appliedFilterMatches(
  page: Pick<CrossReviewQueuePage, "applied_filter">,
  selected: CrossReviewAppliedFilter,
): boolean {
  if (page.applied_filter === undefined) return isNoQueueFilter(selected)
  return sameQueueFilter(page.applied_filter, selected)
}

/** Ngày `YYYY-MM-DD` → `dd/mm/yyyy` bằng cắt chuỗi (không `Date`: tránh lệch múi giờ). Không đúng dạng ⇒ `null` (không in). */
export function formatIsoDateVN(iso: string | null | undefined): string | null {
  if (!iso) return null
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso.trim())
  return m ? `${m[3]}/${m[2]}/${m[1]}` : null
}

/** "Hồ sơ #5" hoặc "Hồ sơ #5 · Họ Tên (09/03/2008)"; thiếu ngày sinh ⇒ không in dấu ngoặc rỗng. */
export function profileHeadline(it: Pick<CrossReviewQueueItem, "profile_id" | "student_name" | "student_dob">): string {
  const name = it.student_name?.trim()
  if (!name) return `Hồ sơ #${it.profile_id}`
  const dob = formatIsoDateVN(it.student_dob)
  return dob ? `Hồ sơ #${it.profile_id} · ${name} (${dob})` : `Hồ sơ #${it.profile_id} · ${name}`
}

/** Tên loại giấy tiếng Việt do máy chủ trả; thiếu ⇒ mã loại giấy; thiếu nốt ⇒ `null` (người gọi tự chọn câu thay thế). */
export function documentTypeName(
  it: Pick<CrossReviewQueueItem, "document_type_name" | "document_type_code">,
): string | null {
  return it.document_type_name?.trim() || it.document_type_code || null
}

/**
 * Dòng nhỏ "Tư vấn: … · Người nhận giấy: …"; `null` khi máy chủ không gửi trường nào (máy chủ cũ) để dòng hiện như trước.
 * Tên là chuỗi MÁY CHỦ đã dựng (kể cả "Tài khoản #id" cho người không có tên dùng được) — giao diện không dựng chuỗi ấy lần hai.
 * `counselor_id = null` ⇒ "Chưa phân công"; có mã mà không có tên (không xảy ra với máy chủ mới) ⇒ "—".
 */
export function peopleLine(
  it: Pick<CrossReviewQueueItem, "counselor_id" | "counselor_name" | "receiver_id" | "receiver_name">,
): string | null {
  const hasAny =
    it.counselor_id !== undefined ||
    it.counselor_name !== undefined ||
    it.receiver_id !== undefined ||
    it.receiver_name !== undefined
  if (!hasAny) return null
  const counselor = it.counselor_name?.trim() || ((it.counselor_id ?? null) === null ? CROSS_QUEUE_TEXT.unassigned : "—")
  const receiver = it.receiver_name?.trim() || "—"
  return `${CROSS_QUEUE_TEXT.counselorPrefix} ${counselor} · ${CROSS_QUEUE_TEXT.receiverPrefix} ${receiver}`
}
