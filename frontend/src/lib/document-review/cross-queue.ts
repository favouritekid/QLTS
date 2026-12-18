/**
 * Hàm THUẦN của trang "Duyệt chéo": bộ lọc người tư vấn ↔ giá trị ô chọn, dòng hàng đợi hiện thế nào, phản hồi có "khớp" lựa
 * chọn hay không. Một nguồn cho cả khoá truy vấn, tham số gửi đi, ô chọn và việc khoá nút — không tính lại ở chỗ thứ hai.
 *
 * Không đọc kho, không gọi hook. Giao diện CHỈ trình bày thứ máy chủ trả (V3 Thin Client): không suy tên, không suy ai là
 * người tư vấn.
 *
 * Chia trang theo HỒ SƠ: giao diện gửi `page_by=profile` + `page_size=10` (hằng ở đây — MỘT nguồn cho khoá truy vấn, tham số gửi
 * đi và tên trang), máy chủ cắt trang theo hồ sơ và nhắc lại `page_by` + `total_profiles`. Chỉ khi phản hồi có ĐỦ hai trường ấy
 * (`isProfilePaged`) giao diện mới coi là chế độ hồ sơ (thẻ hồ sơ có nút "Duyệt cả hồ sơ", đếm trang theo hồ sơ); máy chủ cũ /
 * phản hồi lệch ⇒ chế độ giấy như trước (vẫn nhóm để hiện, không nút cha).
 */
import type {
  BulkPreview,
  CrossReviewAppliedFilter,
  CrossReviewCounselorOption,
  CrossReviewQueueItem,
  CrossReviewQueuePage,
} from "@/lib/zod/document-review"

/** "Tất cả" — không gửi tham số lọc nào. */
export const NO_QUEUE_FILTER: CrossReviewAppliedFilter = { counselor_id: null, unassigned: false }

/** Đơn vị chia trang giao diện yêu cầu, và số HỒ SƠ một trang (quyết định owner: 10 hồ sơ / trang). */
export const QUEUE_PAGE_BY = "profile" as const
export const QUEUE_PROFILES_PER_PAGE = 10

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
  verifyProfile: "Duyệt cả hồ sơ",
} as const

/** Câu chữ của hộp "Duyệt cả hồ sơ" (`ProfileVerifyDialog`). */
export const PROFILE_VERIFY_TEXT = {
  previewing: "Đang xem trước…",
  retryPreview: "Xem trước lại",
  closeBox: "Đóng hộp",
  willVerify: "Sẽ duyệt",
  excluded: "Không vào lô",
  notThisTime: "Không vào lần này — duyệt từng giấy",
  mismatch:
    "Giấy trên thẻ vừa thay đổi hoặc máy chủ chọn giấy không có trên thẻ — đóng hộp và tải lại",
  noMandatory: "Không có giấy bắt buộc nào đủ điều kiện để duyệt cả hồ sơ này.",
  notStarted: "Lô chưa chạy — đóng hộp và bấm \"Duyệt cả hồ sơ\" lại",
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
 * Dòng "Tư vấn: …" của THẺ HỒ SƠ; `null` khi máy chủ không gửi trường người tư vấn nào (máy chủ cũ) để thẻ hiện như trước.
 * Tên là chuỗi MÁY CHỦ đã dựng (kể cả "Tài khoản #id" cho người không có tên dùng được) — giao diện không dựng chuỗi ấy lần hai.
 * `counselor_id = null` ⇒ "Chưa phân công"; có mã mà không có tên (không xảy ra với máy chủ mới) ⇒ "—".
 */
export function counselorLine(it: Pick<CrossReviewQueueItem, "counselor_id" | "counselor_name">): string | null {
  if (it.counselor_id === undefined && it.counselor_name === undefined) return null
  const counselor = it.counselor_name?.trim() || ((it.counselor_id ?? null) === null ? CROSS_QUEUE_TEXT.unassigned : "—")
  return `${CROSS_QUEUE_TEXT.counselorPrefix} ${counselor}`
}

/** Dòng "Người nhận giấy: …" của THẺ GIẤY (con); `null` khi máy chủ không gửi trường người nhận nào. Thiếu tên ⇒ "—". */
export function receiverLine(it: Pick<CrossReviewQueueItem, "receiver_id" | "receiver_name">): string | null {
  if (it.receiver_id === undefined && it.receiver_name === undefined) return null
  return `${CROSS_QUEUE_TEXT.receiverPrefix} ${it.receiver_name?.trim() || "—"}`
}

type QueuePagingFields = Pick<CrossReviewQueuePage, "page_by" | "total_profiles">

/**
 * Phản hồi có phải ở CHẾ ĐỘ HỒ SƠ không? Máy chủ nói `page_by = "profile"` VÀ có `total_profiles` là số nguyên ≥ 0. Thiếu một
 * (máy chủ cũ) hoặc sai kiểu (zod đã chuẩn hoá về vắng; hàm này còn tự kiểm) ⇒ chế độ giấy: chia trang theo `total_count`, không
 * nút cha. Một nguồn cho số trang, nút cha và việc khoá hộp "Duyệt cả hồ sơ".
 */
export function isProfilePaged<T extends QueuePagingFields>(page: T): page is T & { page_by: "profile"; total_profiles: number } {
  return (
    page.page_by === "profile" &&
    typeof page.total_profiles === "number" &&
    Number.isInteger(page.total_profiles) &&
    page.total_profiles >= 0
  )
}

/** Số trang của phản hồi: chế độ hồ sơ ⇒ ⌈`total_profiles` / `page_size`⌉; chế độ giấy ⇒ ⌈`total_count` / `page_size`⌉; tối thiểu 1. */
export function queueTotalPages(
  page: Pick<CrossReviewQueuePage, "page_by" | "total_profiles" | "total_count" | "page_size">,
): number {
  const total = isProfilePaged(page) ? page.total_profiles : page.total_count
  return Math.max(1, Math.ceil(total / page.page_size))
}

/** Một hồ sơ trên trang: thẻ cha (hồ sơ) + các thẻ con (giấy) theo thứ tự máy chủ trả. */
export interface ProfileGroup {
  profileId: number
  /** "Hồ sơ #id · Họ tên (dd/mm/yyyy)" — `profileHeadline` của dòng đầu. */
  headline: string
  /** "Tư vấn: …" của dòng đầu (`null` ⇒ máy chủ cũ không gửi). */
  counselorLine: string | null
  profileStatus: string
  children: CrossReviewQueueItem[]
  /**
   * Quyền DUYỆT của cả hồ sơ = phần tử DUY NHẤT của tập `{grant_id_by_action.verify ≠ null}` của các giấy con. Không có (0) hoặc
   * hai quyền khác nhau (≥ 2) ⇒ `null` ⇒ không có nút "Duyệt cả hồ sơ"; duyệt từng giấy vẫn còn.
   */
  verifyGrant: number | null
}

/** Gom dòng hàng đợi theo `profile_id`, GIỮ thứ tự xuất hiện (không giả định các dòng của một hồ sơ nằm liền nhau). */
export function groupByProfile(items: readonly CrossReviewQueueItem[]): ProfileGroup[] {
  const groups = new Map<number, CrossReviewQueueItem[]>()
  for (const it of items) {
    const group = groups.get(it.profile_id)
    if (group) group.push(it)
    else groups.set(it.profile_id, [it])
  }
  return [...groups.values()].map((children) => {
    const first = children[0]
    const verifyGrants = new Set<number>()
    for (const child of children) {
      if (child.grant_id_by_action.verify !== null) verifyGrants.add(child.grant_id_by_action.verify)
    }
    return {
      profileId: first.profile_id,
      headline: profileHeadline(first),
      counselorLine: counselorLine(first),
      profileStatus: first.profile_status,
      children,
      verifyGrant: verifyGrants.size === 1 ? [...verifyGrants][0] : null,
    }
  })
}

/** Giấy của ảnh chụp thẻ lúc bấm "Duyệt cả hồ sơ": mã dòng, phiên bản dòng, tên hiện cho người dùng. */
export interface ProfileSnapshotDoc {
  documentRowId: number
  rowVersion: number
  name: string
}

/** Ảnh chụp thẻ hồ sơ lúc bấm nút cha: mọi đối chiếu của hộp dựa vào ảnh này, KHÔNG vào hàng đợi đang hiện sau đó. */
export interface ProfileSnapshot {
  profileId: number
  grantId: number
  headline: string
  docs: readonly ProfileSnapshotDoc[]
}

/** Ảnh chụp từ một nhóm hồ sơ (`verifyGrant` đã khác `null`). */
export function snapshotOf(group: ProfileGroup, grantId: number): ProfileSnapshot {
  return {
    profileId: group.profileId,
    grantId,
    headline: group.headline,
    docs: group.children.map((c) => ({
      documentRowId: c.document_row_id,
      rowVersion: c.row_version,
      name: documentTypeName(c) ?? `giấy #${c.document_row_id}`,
    })),
  }
}

/**
 * Bất biến H1: MỌI giấy máy chủ chọn vào lô khớp ĐÚNG MỘT giấy của ảnh chụp theo bộ ba (mã hồ sơ, mã dòng giấy, phiên bản dòng).
 * Lệch bất kỳ thành phần nào — giấy lạ, phiên bản đã đổi, hồ sơ khác — ⇒ `false`: không được duyệt thứ người dùng chưa thấy.
 */
export function previewMatchesSnapshot(preview: Pick<BulkPreview, "items">, snapshot: ProfileSnapshot): boolean {
  return preview.items.every(
    (it) =>
      it.profile_id === snapshot.profileId &&
      snapshot.docs.filter((d) => d.documentRowId === it.document_row_id && d.rowVersion === it.expected_row_version)
        .length === 1,
  )
}

/** Một dòng trong hộp xem trước: mã dòng giấy + tên hiện ra (+ mã lý do với giấy bị loại). */
export interface PreviewLine {
  documentRowId: number
  name: string
  reasonCode?: string
}

/**
 * Chia giấy của hộp thành ba nhóm theo thứ máy chủ trả + ảnh chụp: "Sẽ duyệt" (`items`), "Không vào lô" (`excluded` kèm mã lý do),
 * "Không vào lần này" (giấy CỦA ẢNH CHỤP vắng ở cả `items` lẫn `excluded` — vd giấy tuỳ chọn, giấy ngoài cấu hình). Tên lấy từ
 * ảnh chụp; không có thì `document_type_code`; rỗng nốt ⇒ "giấy #mã".
 */
export function describeProfilePreview(
  preview: Pick<BulkPreview, "items" | "excluded">,
  snapshot: ProfileSnapshot,
): { willVerify: PreviewLine[]; excluded: PreviewLine[]; notThisTime: PreviewLine[] } {
  const nameOf = (documentRowId: number, code: string | null): string =>
    snapshot.docs.find((d) => d.documentRowId === documentRowId)?.name || code || `giấy #${documentRowId}`
  const covered = new Set<number>([
    ...preview.items.map((it) => it.document_row_id),
    ...preview.excluded.map((x) => x.document_row_id),
  ])
  return {
    willVerify: preview.items.map((it) => ({
      documentRowId: it.document_row_id,
      name: nameOf(it.document_row_id, it.document_type_code),
    })),
    excluded: preview.excluded.map((x) => ({
      documentRowId: x.document_row_id,
      name: nameOf(x.document_row_id, x.document_type_code),
      reasonCode: x.reason_code,
    })),
    notThisTime: snapshot.docs
      .filter((d) => !covered.has(d.documentRowId))
      .map((d) => ({ documentRowId: d.documentRowId, name: d.name })),
  }
}
