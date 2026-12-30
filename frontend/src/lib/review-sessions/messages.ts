/**
 * GĐ2-B — câu tiếng Việt và nhãn cho màn lần xét (thiết kế giao diện GĐ2-B, Phụ lục A + §5). Chỉ ÁNH XẠ mã / trạng thái máy chủ
 * → câu (trình bày): KHÔNG quyết nút nào hiện (máy chủ quyết qua `available_actions`), KHÔNG suy trạng thái. Giá trị lạ ⇒ hiện
 * chữ máy chủ (trạng thái, tab) hoặc bỏ qua (hành động) — HĐ4 §1.8. Không `console.*`.
 *
 * Nhãn câu: câu lấy từ Phụ lục A / câu máy chủ / câu có sẵn trong ứng dụng ghi nguồn ở chú thích; câu MỚI của đợt F0 / F1 / F2 ghi
 * `[ĐX]` — chờ owner duyệt cùng G8 (bàn giao từng đợt liệt kê đủ).
 */
import { isCSRFError } from "@/lib/api/csrf"
import { userFacingUnavailableDetail } from "@/lib/api/error-codes"
import { isRefreshFailure, isSessionKeptAliveError } from "@/lib/api/refresh"
import { readApiError } from "@/lib/error-handler"
import type { ReviewRoundOption } from "@/lib/zod/review-sessions"

import type { FloorGroupKey } from "./floor-draft"

// ═══════════════════════════════════════ nhãn ═══════════════════════════════════════
/** Phụ lục A "Trạng thái lần xét" (`locked` / `signed` của GĐ2-C có sẵn nhãn). */
export const SESSION_STATUS_LABEL: Record<string, string> = {
  draft: "Nháp",
  cancelled: "Đã huỷ",
  locked: "Đã khoá",
  signed: "Đã ký",
}

/** Trạng thái lạ ⇒ hiện NGUYÊN chữ máy chủ (HĐ4 §1.8). */
export function sessionStatusLabel(status: string): string {
  return SESSION_STATUS_LABEL[status] ?? status
}

/** Bộ lọc trạng thái của E2 — đúng các giá trị máy chủ nhận (giá trị khác ⇒ 422). */
export const SESSION_STATUS_FILTERS = ["draft", "cancelled"] as const
export type SessionStatusFilter = (typeof SESSION_STATUS_FILTERS)[number]

/** Phụ lục A "Hành động" — thứ tự nút trên thanh nút. */
export const SESSION_ACTIONS = ["edit_members", "edit_old_decision", "edit_floors", "run_evaluate", "cancel"] as const
export type SessionAction = (typeof SESSION_ACTIONS)[number]
export const SESSION_ACTION_LABEL: Record<SessionAction, string> = {
  edit_members: "Dán danh sách",
  edit_old_decision: "Sửa Quyết định cũ",
  edit_floors: "Sửa điểm sàn",
  run_evaluate: "Kiểm hồ sơ",
  cancel: "Huỷ lần xét",
}

/**
 * Hành động máy chủ cho phép mà giao diện BIẾT vẽ nút — giữ thứ tự cố định; giá trị lạ BỎ QUA (HĐ4 §1.8). Không thêm hành
 * động nào máy chủ không trả (thin client).
 */
export function knownSessionActions(availableActions: readonly string[]): SessionAction[] {
  return SESSION_ACTIONS.filter((a) => availableActions.includes(a))
}

/** Phụ lục A "Trạng thái lượt kiểm". */
export const RUN_STATUS_LABEL: Record<string, string> = {
  queued: "Đang chờ chạy",
  running: "Đang chạy",
  done: "Xong",
  failed: "Hỏng",
}
export function runStatusLabel(status: string): string {
  return RUN_STATUS_LABEL[status] ?? status
}

/** Tab [CHỐT ĐTB4 §6.7] — thứ tự máy chủ (HĐ4 §2 E9). */
export const ROW_TABS = ["auto", "needs_decision", "not_passed", "ineligible"] as const
export const TAB_LABEL: Record<string, string> = {
  auto: "Đạt — máy đề xuất",
  needs_decision: "Cần Ban thư ký quyết",
  not_passed: "Chưa đạt — chờ lần sau",
  ineligible: "Chưa đủ điều kiện",
}
export function tabLabel(tab: string): string {
  return TAB_LABEL[tab] ?? tab
}

export interface TabCountEntry {
  tab: string
  label: string
  count: number
}

/** Số theo tab của MÁY CHỦ — bốn tab biết trước theo thứ tự cố định, tab lạ (GĐ2-C `excluded`) nối sau với chữ máy chủ. */
export function tabCountEntries(counts: Record<string, number> | null | undefined): TabCountEntry[] {
  if (!counts) return []
  const known = ROW_TABS.filter((t) => t in counts)
  const extra = Object.keys(counts)
    .filter((t) => !(ROW_TABS as readonly string[]).includes(t))
    .sort()
  return [...known, ...extra].map((tab) => ({ tab, label: tabLabel(tab), count: counts[tab] }))
}

/** Thiết kế §3.3 — trạng thái bảng chỉ tiêu năm. */
export const QUOTA_TABLE_STATUS_LABEL: Record<string, string> = {
  draft: "Nháp",
  locked: "Đã khoá",
}
export function quotaTableStatusLabel(status: string): string {
  return QUOTA_TABLE_STATUS_LABEL[status] ?? status
}

/**
 * Nhãn tình trạng đợt — CÙNG chữ trang "Cấu hình tuyển sinh › Đợt" đang dùng (`RoundsManagementTab.tsx` `statusLabel`). CHỈ là
 * nhãn. Đợt nào được chọn để tạo lần xét do MÁY CHỦ quyết (owner G1); hộp "Tạo lần xét" khoá thêm đợt đã lưu trữ như một lớp UX
 * (`CreateReviewSessionDialog.tsx` `roundSelectable`).
 */
export function roundStateLabel(round: Pick<ReviewRoundOption, "is_active" | "archived_at">): string {
  if (round.archived_at) return "Đã lưu trữ"
  if (round.is_active) return "Đang hoạt động"
  return "Tạm dừng"
}

/**
 * Người thao tác (thiết kế §4.3, KT-2; phụ lục S3/S7): hiện HỌ TÊN máy chủ trả (`*_by_full_name`); máy chủ trả `null` (người ấy chưa
 * khai họ tên) ⇒ giữ chỗ tạm "Người dùng #id" (owner Q6); không có người (`*_by_user_id` `null`) ⇒ "—".
 */
export function userRef(userId: number | null | undefined, fullName: string | null | undefined): string {
  if (userId === null || userId === undefined) return "—"
  const name = fullName?.trim()
  return name ? name : `Người dùng #${userId}`
}

// ═══════════════════════════════════════ câu cố định ═══════════════════════════════════════
/** Phụ lục A "Câu khác". */
export const REVIEW_DRAFT_NOTE = "Lần xét nháp không đổi gì trên hồ sơ; mỗi lượt kiểm là một bản chụp không sửa được."
/** Nửa đầu câu dưới, cho người không xem được lượt kiểm nào. [ĐX] */
export const CANCELLED_NOTE = "Lần xét đã huỷ — điểm sàn đã được giải phóng."
/** Phụ lục A "Câu khác". */
export const CANCELLED_FLOORS_NOTE = `${CANCELLED_NOTE} Mức sàn đã dùng của từng lượt kiểm xem ở lượt ấy.`
/** [ĐX] */
export const LOCKED_BANNER = "Lần xét đã khoá: em trúng đang giữ chỗ chỉ tiêu. Muốn sửa thì phải mở khoá trước."
/** [ĐX] */
export function lockedByText(user: string, at: string): string {
  return `Khoá bởi ${user} lúc ${at}`
}
/** [ĐX] */
export function unlockedByText(user: string, at: string, reason: string | null): string {
  const base = `Mở khoá bởi ${user} lúc ${at}`
  return reason === null ? base : `${base}, lý do: ${reason}`
}
/** Phụ lục A "Câu khác". */
export const NO_DONE_RUN = "Chưa có lượt kiểm nào xong."
/** Thiết kế §3.2 (M1 rỗng). */
export const LIST_EMPTY = "Chưa có lần xét nào cho bộ lọc này."
/** Thiết kế §3.2 — nhãn khi `config_changed_since_run`. [ĐX] */
export const CONFIG_CHANGED_BADGE = "Cấu hình đã đổi"
/**
 * Mục 43 (R120: câu chữ theo kế hoạch menu + P2 §4.1) — phần "chỉ nêu sự thật" của băng `config_changed_since_run`, KHÔNG bảo
 * bấm nút: dùng khi người xem không có nút "Kiểm hồ sơ" (máy chủ không trả `run_evaluate`).
 */
export const CONFIG_CHANGED_FACT =
  "Điểm sàn hoặc bảng chỉ tiêu đã đổi sau lượt kiểm gần nhất — kết quả đang xem có thể không còn đúng."
/** Thiết kế §3.3 — băng khi `latest_run.config_changed_since_run` VÀ máy chủ cho chạy kiểm (`run_evaluate`). [ĐX] */
export const CONFIG_CHANGED_BANNER = `${CONFIG_CHANGED_FACT} Bấm "Kiểm hồ sơ" để có kết quả mới.`

/** Phần của lần xét (E3) mà hai hàm dưới đọc; dòng danh sách (E2) không có `available_actions`. */
type RunnableSession = { available_actions?: readonly string[]; member_count?: number | null }

/**
 * Người đang xem BẤM được nút chạy kiểm hay không — MỘT chỗ cho nút, băng theo dõi và mọi câu có lời khuyên "bấm …": máy chủ cho
 * `run_evaluate` VÀ danh sách còn em (`member_count = 0` ⇒ máy chủ trả 409 `REVIEW_LIST_EMPTY`; lần xét toàn năm: `null`).
 */
export function canStartRun(session: RunnableSession | null | undefined): boolean {
  return Boolean(session?.available_actions?.includes("run_evaluate")) && session?.member_count !== 0
}

/**
 * Mục 43 — MỘT chỗ quyết băng / nhãn "cấu hình đã đổi" cho trang lần xét, trang lượt kiểm, danh sách lần xét, danh sách lượt:
 *  - cờ máy chủ tắt ⇒ `null`;
 *  - lần xét đã huỷ ⇒ `null` (huỷ tăng `version` nên cờ luôn bật — không phải cấu hình đổi; đã có băng "Lần xét đã huỷ");
 *  - lần xét đã khoá ⇒ `"fact"`: đã khoá không phải đã huỷ, cờ vẫn nói, nhưng không bảo bấm gì;
 *  - chưa biết lần xét (chưa tải) ⇒ `"fact"` (câu không có lời khuyên — an toàn);
 *  - bấm được nút chạy kiểm (`canStartRun`) ⇒ `"act"` (câu cũ, bảo bấm "Kiểm hồ sơ"); không ⇒ `"fact"`;
 *  - `buttonLocked`: nút ấy nằm ngay trên trang và đang khoá tạm (trang đang tải lại, lượt đang chạy) ⇒ `"fact"`.
 * Thin client: chỉ đọc `status` + `available_actions` + `member_count` máy chủ trả; dòng danh sách không có `available_actions` ⇒ `"fact"`.
 */
export type ConfigChangedNotice = "act" | "fact" | null
export function configChangedNotice(
  session: ({ status: string } & RunnableSession) | null | undefined,
  configChanged: boolean | null | undefined,
  buttonLocked = false,
): ConfigChangedNotice {
  if (!configChanged) return null
  if (!session) return "fact"
  if (session.status === "cancelled") return null
  if (session.status === "locked") return "fact"
  return !buttonLocked && canStartRun(session) ? "act" : "fact"
}
/** S1 — nhãn khi máy chủ trả `input_outdated` (chỉ lần xét theo danh sách). [ĐX] */
export const INPUT_OUTDATED_BADGE = "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi"
/**
 * Nhãn "đã cũ" của MỘT lượt kiểm ở danh sách lần xét / danh sách lượt — một chỗ quyết cho cả hai. Đầu vào danh sách đổi được nói
 * trước (câu "Cấu hình đã đổi" sai khi chỉ thêm / bỏ em); lần xét đã huỷ ⇒ `null` như `configChangedNotice`.
 */
export function runOutdatedBadge(
  session: Parameters<typeof configChangedNotice>[0],
  run: { config_changed_since_run: boolean; input_outdated: boolean },
): string | null {
  if (configChangedNotice(session, run.config_changed_since_run || run.input_outdated) === null) return null
  return run.input_outdated ? INPUT_OUTDATED_BADGE : CONFIG_CHANGED_BADGE
}
/** Thiết kế §3.3 — băng khi `quota_table.status = "draft"`. [ĐX] */
export function quotaTableDraftBanner(year: number): string {
  return `Bảng chỉ tiêu năm ${year} đang ở trạng thái nháp.`
}
/** Thiết kế §3.8 — hộp huỷ. [ĐX] */
export const CANCEL_CONFIRM_TEXT =
  "Huỷ là trạng thái cuối, không mở lại. Mọi điểm sàn của lần xét được giải phóng (dời năm ngành không còn bị chặn bởi lần xét này). Các lượt kiểm cũ vẫn xem được, giữ đúng mức sàn đã dùng."
/** Lần xét đổi từ lúc mở hộp huỷ. Hộp che cả trang nên phải đóng mới xem lại được (lý do đã gõ vẫn còn). [ĐX] */
export const CANCEL_STALE = "Lần xét vừa được sửa ở nơi khác. Bấm Đóng để xem lại trang, rồi bấm “Huỷ lần xét” lần nữa."
/** Thiết kế §3.8 — 422 ở hộp huỷ. */
export const CANCEL_REASON_INVALID = "Lý do không được trống / quá 1000 ký tự"
/** [ĐX] — gợi ý dưới ô lý do huỷ. */
export const CANCEL_REASON_HINT = "Bắt buộc, tối đa 1000 ký tự."
/** [ĐX] — toast sau khi huỷ thành công. */
export const CANCEL_DONE = "Đã huỷ lần xét."
/** Thiết kế §3.2 — E1 mất kết nối / 5xx. */
export const CREATE_UNCERTAIN = "Chưa rõ đã tạo hay chưa — tải lại danh sách để xem."
/** Thiết kế §7.1 (phác thảo hộp "Tạo lần xét"). [ĐX] */
export const CREATE_NOTE = "Lần xét nháp chỉ để chạy thử: không đổi gì trên hồ sơ."
/** Thiết kế §3.2 — liên kết từ 409 `REVIEW_QUOTA_TABLE_MISSING`. */
export function quotaTableLinkLabel(year: number): string {
  return `Mở Bảng chỉ tiêu năm ${year}`
}
/**
 * Đính chính §2 + đính chính 2 §3: liên kết tới bảng chỉ tiêu LUÔN là `/quota-tables?year=<năm>` (không `/admin/quota-tables`:
 * chuyển hướng làm mất tham số; cán bộ là Thư ký bị proxy đẩy khỏi `/admin/*`).
 */
export function quotaTableHref(year: number): string {
  return `/quota-tables?year=${year}`
}
/** Thiết kế §7.1 (phác thảo M1: lượt kiểm gần nhất chưa có). [ĐX] */
export const NO_RUN_YET = "Chưa chạy"
/** [ĐX] */
export const RELOADING = "Đang tải lại…"

// ═══════════════════════════════════════ F2 — điểm sàn (M3) ═══════════════════════════════════════
/** Phụ lục A "Trạng thái ngành ở chỉ tiêu tham khảo / màn sàn" — HĐ4 §4.10 (mở rộng được; lạ ⇒ chữ máy chủ). */
export const QUOTA_STATE_LABEL: Record<string, string> = {
  ok: "Có sàn",
  floor_missing: "Thiếu sàn",
  quota_closed: "Đóng tuyển (chỉ tiêu 0)",
  quota_not_configured: "Chưa có chỉ tiêu",
  group_missing: "Chưa thuộc nhóm",
  deleted: "Đã xoá",
}
export function quotaStateLabel(state: string): string {
  return QUOTA_STATE_LABEL[state] ?? state
}

/** Thiết kế §3.4: chỉ tiêu năm `null` ⇒ "Chưa cấu hình", `0` ⇒ "0 — đóng tuyệt đối" (HĐ4 §1.4: `null` ≠ `0`). Chỉ là nhãn. */
export function annualQuotaLabel(quota: number | null): string {
  if (quota === null) return "Chưa cấu hình"
  if (quota === 0) return "0 — đóng tuyệt đối"
  return String(quota)
}

/** Thiết kế §3.4 / §7.2: "<mã> — <tên ngành>" (nhãn HIỆN TẠI máy chủ trả; trống ⇒ "—"). */
export function majorLabel(code: string | null, name: string | null): string {
  return `${code ?? "—"} — ${name ?? "—"}`
}

/** Phụ lục HĐ4 E10 §1.1 "ánh xạ nhóm" + phác thảo §7.2; nhóm "khác" (trạng thái mới của máy chủ) [ĐX]. */
export const FLOOR_GROUP_TITLE: Record<FloorGroupKey, string> = {
  needs_floor: "Cần nhập sàn",
  closed: "Không cần sàn — đã đóng (chỉ tiêu 0)",
  not_reviewable: "Không xét được — chưa có chỉ tiêu / chưa thuộc nhóm / đã xoá",
  other: "Trạng thái khác",
}
/** Phác thảo §7.2 — sau tiêu đề nhóm "Không xét được". */
export const NOT_REVIEWABLE_HINT = "(sửa ở Bảng chỉ tiêu năm)"
/** Phác thảo §7.2. */
export const INACTIVE_LABEL = "Đang ngừng"
/** Thiết kế §3.4 (`is_deleted`). */
export const DELETED_LABEL = "Đã xoá"

/** Tiêu đề thẻ (thiết kế §3.3 "Thẻ: Điểm sàn"). */
export const FLOORS_SECTION_TITLE = "Điểm sàn"
/** Owner G2 + phác thảo §7.2: MỘT dòng chung, không cột "ai sửa" từng dòng. */
export function floorsLastSaved(user: string, at: string): string {
  return `Danh sách điểm sàn lưu lần cuối bởi ${user} lúc ${at}`
}
/** [ĐX] — E3 `floors = []`. */
export const FLOORS_EMPTY = "Chưa có điểm sàn nào."
/** [ĐX] — E10 `items = []`. */
export function floorCandidatesEmpty(year: number): string {
  return `Năm ${year} chưa có học vụ nào.`
}
/** [ĐX] */
export const FLOORS_LOADING = "Đang tải danh sách ngành…"
/** [ĐX] — ô điểm sai dạng (kiểm DẠNG theo HĐ4 §1.4; máy chủ là chốt). */
export const FLOOR_INPUT_INVALID = "Điểm chưa đúng dạng: từ 0 đến 999,99, tối đa 2 chữ số sau dấu phẩy."
/** [ĐX] — dòng nhận sàn được nhưng máy chủ báo sàn không có tác dụng (`floor_applicable = false`, phụ lục E10 §1.1). */
export const FLOOR_NOT_APPLICABLE_NOTE = "Sàn không có tác dụng ở ngành này."
/** [ĐX] — dòng `floor_accepted = false` còn mức đang lưu (phụ lục E10 §1.1 "khi Lưu … phải bỏ ra"). */
export function floorDroppedNote(score: string): string {
  return `Đang lưu ${score} — học vụ không nhận điểm sàn được nữa, sẽ bỏ khi lưu.`
}
/** Phác thảo §7.2 "[ Lưu điểm sàn (12 ngành) ]". */
export function floorsSaveLabel(count: number): string {
  return `Lưu điểm sàn (${count} ngành)`
}
/** Phác thảo §7.2. */
export const FLOORS_DISCARD = "Bỏ thay đổi"
/** Thiết kế §3.4 — danh sách rỗng ⇒ hỏi lại. */
export const FLOORS_CONFIRM_EMPTY = "Xoá hết điểm sàn của lần xét này?"
/** [ĐX] */
export const FLOORS_CONFIRM_EMPTY_NOTE = "Danh sách gửi đi rỗng — mọi điểm sàn đang lưu của lần xét này sẽ bị xoá."
/** [ĐX] */
export const FLOORS_CONFIRM_EMPTY_YES = "Xoá hết"
/** [ĐX] */
export const FLOORS_CONFIRM_EMPTY_NO = "Không"
/** [ĐX] — thiết kế §3.4 "Trần 500 dòng (giới hạn kỹ thuật HĐ4) — quá ⇒ khoá nút Lưu, báo số dòng". */
export function floorsTooMany(count: number, max: number): string {
  return `Có ${count} dòng điểm sàn — quá giới hạn ${max} dòng của máy chủ; bớt dòng rồi lưu.`
}
/** Phác thảo §7.2 — 409 STALE. */
export const FLOORS_STALE_TITLE = "Điểm sàn vừa được lưu ở nơi khác"
/** [ĐX] — dòng người dùng không sửa đã lấy mức vừa lưu (bản soạn chỉ giữ ô đã gõ). */
export const FLOORS_STALE_NOTE = "Dòng bạn không sửa đã lấy mức vừa lưu. Các dòng bạn đã sửa khác mức vừa lưu:"
/** [ĐX] */
export const FLOORS_STALE_NO_DIFF = "Không dòng nào bạn đã sửa khác mức vừa lưu."
/** Phác thảo §7.2. */
export const FLOORS_COL_MINE = "Bạn đang soạn"
/** Phác thảo §7.2. */
export const FLOORS_COL_SAVED = "Vừa lưu ở nơi khác"
/** Phác thảo §7.2. */
export const FLOORS_USE_NEW = "Dùng bản mới (bỏ thay đổi của tôi)"
/** Phác thảo §7.2. */
export const FLOORS_SAVE_MINE = "Lưu bản của tôi đè lên"
/** [ĐX] — ô trống ở bảng so. */
export const FLOOR_EMPTY_VALUE = "(trống)"
/** [ĐX] — toast sau khi lưu thành công. */
export const FLOORS_SAVED = "Đã lưu điểm sàn."
/** Thiết kế §3.4 dòng 422. */
export const FLOORS_INVALID_422 = "Điểm sàn chưa đúng dạng."
/** [ĐX] — thiết kế §3.4 dòng 400 `bad_member` "gợi ý bỏ các dòng đó rồi lưu lại". */
export const FLOORS_BAD_MEMBER_HINT = "Bỏ mức sàn ở các dòng tô đỏ rồi lưu lại."
/** [ĐX] — E10 không còn `edit_floors` (lần xét vừa đổi trạng thái ở nơi khác). */
export const FLOORS_NOT_EDITABLE = "Lần xét không còn sửa điểm sàn được."

// ═══════════════════════════════════════ F3 — "Kiểm hồ sơ" + theo dõi lượt (M4) ═══════════════════════════════════════
/** Thiết kế §3.5 bước 1. */
export const RUN_SUBMITTING = "Đang kiểm hồ sơ — có thể mất tới một phút, đừng đóng trang."
/** Thiết kế §3.5 bước 3. */
export const RUN_UNCERTAIN_CHECKING = "Chưa rõ lượt kiểm đã chạy hay chưa — đang kiểm tra…"
/**
 * Chữ đang ghi trên nút chạy kiểm ("Kiểm hồ sơ" / "Kiểm lại"), `null` = người xem KHÔNG bấm được (lần xét đã huỷ, máy chủ không cho
 * `run_evaluate`, danh sách không còn em nào, chưa tải được lần xét, hoặc trang đang tải lại nên nút khoá tạm) ⇒ câu trong băng theo dõi
 * chỉ nêu sự thật, không bảo bấm (Codex lần 4 W5, lần 6 Y4).
 */
export type RunButtonLabel = string | null
/** Thiết kế §3.5 bước 3. */
export function runNoNew(button: RunButtonLabel): string {
  return button === null ? "Chưa có lượt kiểm mới." : "Chưa có lượt kiểm mới. Có thể bấm lại."
}
/** Thiết kế §3.5 bước 5 (409 `REVIEW_SESSION_STALE` ở E6). */
export function runStale(button: RunButtonLabel): string {
  const fact = "Lần xét vừa được sửa ở nơi khác — đã tải bản mới"
  return button === null ? `${fact}.` : `${fact}, bấm lại "${button}" nếu vẫn muốn chạy.`
}
/** Đính chính 1 §5 "F3": 409 `REVIEW_RUN_IN_PROGRESS`, theo dõi tới trần mà lượt ấy chưa xong. */
export function runOtherCeiling(button: RunButtonLabel): string {
  return button === null ? "Lượt của người khác chưa xong." : "Lượt của người khác chưa xong — thử lại sau."
}
/** [ĐX] — lần bấm bị máy chủ từ chối mà nay không còn nút chạy: lý do từ chối (thường kèm cách sửa rồi bấm lại) không còn dùng được. */
export const RUN_NOT_STARTED = "Lần bấm kiểm hồ sơ vừa rồi không chạy được."
/** [ĐX] — dưới câu `detail` của 409 `REVIEW_RUN_IN_PROGRESS`. */
export const RUN_OTHER_WAITING = "Đang chờ lượt kiểm ấy xong — tự kiểm tra lại, không cần bấm lại."
/** [ĐX] */
export const RUN_CHECK_AGAIN = "Kiểm tra lại"
/** [ĐX] */
export const RUN_VIEW_RESULT = "Xem kết quả"
/** [ĐX] — sau câu "Lượt kiểm hỏng — mã: …", chỉ khi còn nút. */
export function runFailedHint(button: string): string {
  return `Có thể bấm lại "${button}".`
}
/** [ĐX] — 202 có `Location` không khớp `id` trong thân (lỗi hợp đồng — không theo dõi theo một trong hai số mâu thuẫn). */
export const RUN_LOCATION_MISMATCH =
  "Máy chủ trả đường dẫn lượt kiểm (Location) không khớp mã lượt trong phản hồi — không theo dõi tiếp. Báo quản trị hệ thống; xem danh sách lượt kiểm để biết trạng thái."
/** Thiết kế §3.5 bước 7 — liên kết khi 503 `PRIORITY_RATE_NOT_CONFIGURED`. */
export const PRIORITY_CONFIG_LABEL = "Cấu hình Ưu tiên"
/** Trang có sẵn (Admin) — thiết kế §3.5 bước 7. */
export const PRIORITY_CONFIG_HREF = "/admin/priority-config"
/** [ĐX] — `missing_codes` của 503 `PRIORITY_RATE_NOT_CONFIGURED` (HĐ4 §5). */
export function priorityMissingCodes(codes: readonly string[]): string {
  return `Mã còn thiếu: ${codes.join(", ")}`
}

/** [ĐX] — dòng trạng thái của lượt đang theo dõi (nhãn trạng thái Phụ lục A; lạ ⇒ chữ máy chủ). */
export function runTrackingLabel(runId: number, status: string | null): string {
  return status === null ? `Lượt kiểm #${runId} — đang kiểm tra trạng thái…` : `Lượt kiểm #${runId} — ${runStatusLabel(status)}`
}

/** [ĐX] Thời lượng: "14 giây", "2 phút 5 giây"; `null` ⇒ "—". Chỉ TRÌNH BÀY số máy chủ trả (`duration_ms`) hoặc thời gian chờ. */
export function durationLabel(ms: number | null): string {
  if (ms === null) return "—"
  const totalSeconds = Math.round(ms / 1000)
  if (totalSeconds < 60) return `${totalSeconds} giây`
  const minutes = Math.floor(totalSeconds / 60)
  const seconds = totalSeconds % 60
  return seconds === 0 ? `${minutes} phút` : `${minutes} phút ${seconds} giây`
}

/** Thiết kế §3.5 bước 2: "Đang chạy {n} phút" khi đã theo dõi quá một phút (dưới một phút ⇒ `null`, không hiện). */
export function runRunningFor(elapsedMs: number): string | null {
  return elapsedMs >= 60_000 ? `Đang chạy ${Math.floor(elapsedMs / 60_000)} phút` : null
}

/** [ĐX] — lượt của lần bấm này quá trần theo dõi: DỪNG tự hỏi, KHÔNG kết luận "kẹt" (ngưỡng kẹt là việc máy chủ / Admin). */
export function runOwnCeiling(runId: number, elapsedMs: number): string {
  return `Lượt kiểm #${runId} vẫn chưa xong sau ${durationLabel(elapsedMs)} theo dõi — đã ngừng tự kiểm tra để không chạm giới hạn truy cập. Bấm "${RUN_CHECK_AGAIN}" để xem trạng thái mới.`
}

/** Thiết kế §3.5 bước 2 — "Lượt kiểm hỏng — mã: …" (`error_code` máy chủ; `null` ⇒ không mã). */
export function runFailedMessage(errorCode: string | null): string {
  return errorCode === null ? "Lượt kiểm hỏng." : `Lượt kiểm hỏng — mã: ${errorCode}.`
}

/** [ĐX] */
export function runDoneMessage(runId: number): string {
  return `Lượt kiểm #${runId} — Xong.`
}

/** [ĐX] — 409 `REVIEW_RUN_IN_PROGRESS`: lượt mới hơn mốc đã kết thúc. */
export function runOtherDone(runId: number, status: string, button: RunButtonLabel): string {
  const fact = `Lượt kiểm #${runId} đang chạy trước đó đã kết thúc — ${runStatusLabel(status)}.`
  return button === null ? fact : `${fact} Bấm "${button}" nếu vẫn muốn chạy lượt mới.`
}

/**
 * [ĐX] F4 (Codex F3-2 NỢ-1) — sau "chưa rõ", lượt mới hơn mốc KHÔNG do người đang đăng nhập yêu cầu (hoặc không biết người đăng
 * nhập): báo, KHÔNG tự mở M5.
 */
export function runForeign(runId: number, status: string, userKnown: boolean, button: RunButtonLabel): string {
  const lead = userKnown
    ? `Lượt kiểm mới nhất #${runId} (${runStatusLabel(status)}) do người khác chạy — lần bấm của bạn có thể chưa tới máy chủ.`
    : `Có lượt kiểm mới #${runId} (${runStatusLabel(status)}) nhưng không xác định được có phải lần bấm của bạn — không tự mở.`
  return button === null ? lead : `${lead} Xem lượt ấy, hoặc bấm lại "${button}".`
}

/** Câu lỗi E6: 409 STALE ⇒ câu thiết kế §3.5 bước 5 (giao diện ĐÃ tự tải lại); còn lại ⇒ câu `describeReviewSessionError`. */
export function runSubmitErrorMessage(error: ReviewErrorView, button: RunButtonLabel): string {
  if (error.errorCode === "REVIEW_SESSION_STALE") return runStale(button)
  if (button !== null || error.errorCode === "REVIEW_SESSION_NOT_DRAFT") return error.message
  return error.outcomeUnknown ? WRITE_UNCERTAIN_FACT : RUN_NOT_STARTED
}

/** Thiết kế §3.3 thẻ "Lượt kiểm hồ sơ". */
export const RUNS_SECTION_TITLE = "Lượt kiểm hồ sơ"
/** [ĐX] — danh sách lượt CHỈ tải khi mở (bớt một lần gọi `ADMIN_READ` mỗi lần vào trang — R6). */
export const RUNS_SHOW = "Xem các lượt kiểm"
/** [ĐX] */
export const RUNS_HIDE = "Ẩn danh sách lượt kiểm"
/** [ĐX] */
export const RUNS_EMPTY = "Chưa có lượt kiểm nào."
/** [ĐX] */
export const RUNS_LOADING = "Đang tải danh sách lượt kiểm…"
/** [ĐX] — liên kết M2 → M5 của `latest_done_run_id` (thiết kế §3.3 thẻ "Kết quả"). */
export function latestDoneRunLink(runId: number): string {
  return `Xem kết quả lượt kiểm xong gần nhất (#${runId})`
}

// ═══════════════════════════════════════ F3 — lượt kiểm M5: đầu trang + hai thẻ tham khảo ═══════════════════════════════════════
/** Phụ lục A "Câu khác". */
export const OLD_RUN_NOTE = "Đây là lượt cũ — chỉ để xem."
/** Mục 43 — phần "chỉ nêu sự thật" của băng M5 (không bảo bấm nút; xem `configChangedNotice`). */
export const RUN_CONFIG_CHANGED_FACT =
  "Điểm sàn hoặc bảng chỉ tiêu đã đổi sau lượt kiểm này — kết quả đang xem có thể không còn đúng."
/** [ĐX] — băng `config_changed_since_run` ở M5 (thiết kế §3.6 "như M2") khi máy chủ cho `run_evaluate`. */
export const RUN_CONFIG_CHANGED_BANNER = `${RUN_CONFIG_CHANGED_FACT} Bấm "Kiểm hồ sơ" ở trang lần xét để có kết quả mới.`
/** [ĐX] — lượt chưa kết thúc (`queued` / `running` / lạ). */
export const RUN_NOT_DONE_NOTE = "Lượt kiểm chưa xong — chưa có kết quả. Bấm \"Tải lại\" để xem trạng thái mới."
/** [ĐX] — `summary` / `quota_view` = `null` (HĐ4 §3.3: `null` khi chưa `done`). */
export const RUN_NO_SUMMARY = "Chưa có (lượt chưa xong)."
const VN_TIME = new Intl.DateTimeFormat("vi-VN", {
  timeZone: "Asia/Ho_Chi_Minh",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
})
/**
 * [ĐX] F4 — đính chính 2 §1 NỢ: thay vì tự tải lại khi quay lại cửa sổ (đốt `ADMIN_READ` — R6), M5 hiện thời điểm dữ liệu lượt kiểm về
 * ("Tải lúc HH:MM", giờ Việt Nam). `ms` = `dataUpdatedAt` của query E8 (đồng hồ máy người xem — chỉ trình bày).
 */
export function loadedAtLabel(ms: number): string {
  return `Tải lúc ${VN_TIME.format(new Date(ms))}`
}
/** [ĐX] */
export const RUN_FLOORS_USED_EMPTY = "Lượt kiểm này không dùng điểm sàn nào."
/** [ĐX] — học vụ của `inputs.floors` không có trong `quota_view.majors` của cùng lượt. */
export function academicInfoRef(id: number): string {
  return `Học vụ #${id}`
}
/** Thiết kế §3.6 — ba thẻ con. */
export const RUN_VIEW_TABS = [
  { key: "ket-qua", label: "Kết quả" },
  { key: "chi-tieu", label: "Chỉ tiêu tham khảo" },
  { key: "diem-san", label: "Điểm sàn đã dùng" },
] as const
export type RunViewTab = (typeof RUN_VIEW_TABS)[number]["key"]

/** Phụ lục A "Cảnh báo lượt kiểm" — HĐ4 §4.11 (mở rộng được; lạ ⇒ câu chung có mã). */
export const RUN_WARNING_LABEL: Record<string, string> = {
  quota_table_not_locked: "Bảng chỉ tiêu năm chưa khoá lúc chạy",
  group_ceiling_would_exceed: "Có nhóm ngành sẽ vượt trần nếu nhận hết số máy đề xuất (chỉ cảnh báo)",
  quota_closed_present:
    "Có ngành chỉ tiêu 0 — chưa dùng để xét thật khi bản sửa nút \"Phê duyệt\" cũ chưa lên production",
}
export function runWarningLabel(code: string): string {
  return RUN_WARNING_LABEL[code] ?? `Cảnh báo khác (mã: ${code})`
}

/** Phụ lục A "Cổng học phí lúc chạy" (`inputs.fee_gate_mode`; lạ ⇒ chữ máy chủ). */
export const FEE_GATE_MODE_LABEL: Record<string, string> = {
  legacy: "Phải đóng đủ (hoặc được miễn) học phí học kỳ 1",
  semester_hk1: "Cho phép đã đóng một phần học phí học kỳ 1",
}
export function feeGateModeLabel(mode: string): string {
  return FEE_GATE_MODE_LABEL[mode] ?? mode
}

/** Phụ lục A "Cờ" — hai cờ ngừng ở chỉ tiêu tham khảo. */
export const OFFERING_INACTIVE_LABEL = "Loại hình đang ngừng"
/** Phụ lục A "Cờ". */
export const MAJOR_INACTIVE_LABEL = "Ngành đang ngừng"
/** Thiết kế §3.6 — `would_exceed` (CHỈ cảnh báo — QĐB:25). */
export const WOULD_EXCEED_LABEL = "Sẽ vượt trần"
/** Thiết kế §3.6 — cùng câu trang bảng chỉ tiêu (`QuotaTableView.tsx`). Chỉ hiện số máy chủ trả, không cộng. */
export function usedBreakdown(publish: number, approved: number): string {
  return `theo công bố ${publish}, theo “Phê duyệt” cũ ${approved}`
}

// ═══════════════════════════════════════ lỗi — MỘT hàm (thiết kế §5) ═══════════════════════════════════════
/** §5 — đóng băng (503 + `code` hai tầng, `readApiError` nhận diện). */
export const FROZEN_MESSAGE =
  "Đang đóng băng tuyển sinh — tạm thời không tạo, sửa, huỷ hay chạy kiểm được; vẫn xem được."
/** §5 — 403: KHÔNG hiện `detail` (câu Casbin tiếng Anh). */
export const FORBIDDEN_MESSAGE = "Chỉ Admin dùng được chức năng này ở giai đoạn hiện tại."
/** §5 — 404 lần xét (hoặc 404 không mã của cổng Thư ký ở GĐ2-C). */
export const SESSION_NOT_FOUND_MESSAGE = "Không tìm thấy lần xét (hoặc bạn không có quyền xem)."
/** S1 — 404 `review_member_not_found` (M2, M6). [ĐX] */
export const MEMBER_NOT_FOUND_MESSAGE = "Không tìm thấy em này trong lần xét (có thể đã bị bỏ)."
/** S2 — 404 `selection_row_not_found` (ghi lựa chọn, điều chỉnh). Cùng câu máy chủ. */
const ROW_NOT_FOUND = "Hồ sơ không có trong lượt kiểm hồ sơ mới nhất của lần xét này"
export const ROW_NOT_FOUND_MESSAGE = `${ROW_NOT_FOUND} — tải lại kết quả.`
/** §5 — 404 lượt kiểm. */
export const RUN_NOT_FOUND_MESSAGE = "Không tìm thấy lượt kiểm."
/** §5 — 422. */
export const INVALID_MESSAGE = "Thông tin chưa đúng dạng."
/** §5 — 429. */
const RATE_LIMITED = "Thao tác quá nhiều trong thời gian ngắn"
export const RATE_LIMITED_MESSAGE = `${RATE_LIMITED} — chờ ít phút rồi thử lại.`
/** [ĐX] — 401 lọt qua cơ chế làm mới phiên. */
const UNAUTHORIZED = "Phiên đăng nhập đã hết hạn"
export const UNAUTHORIZED_MESSAGE = `${UNAUTHORIZED} — đăng nhập lại rồi thử lại.`
/** Máy chủ bận hay mạng đứt đúng lúc gia hạn phiên, ứng dụng vẫn giữ phiên: đăng nhập lại là thừa mà còn mất bản đang soạn. [ĐX] */
const SESSION_NOT_RENEWED = "Chưa gia hạn được phiên đăng nhập"
export const SESSION_NOT_RENEWED_MESSAGE = `${SESSION_NOT_RENEWED} — chờ ít phút rồi thử lại.`
/** Mất kết nối / 502 / 504 · 5xx khác không có mã đã biết · phản hồi 2xx sai hợp đồng (Zod) hoặc lỗi không phải HTTP. [ĐX] */
export const NETWORK_DOWN = "Không kết nối được máy chủ"
export const SERVER_FAILED = "Máy chủ gặp lỗi"
export const BAD_RESPONSE = "Dữ liệu máy chủ trả về không đúng dạng"
/** Nút đọc lại, có ở mọi thẻ, khung, hộp tự tải số liệu. */
export const RELOAD_BUTTON = "Tải lại"
/**
 * Đọc hỏng: bấm lại là an toàn. `button` = chữ trên nút đọc lại của chính chỗ ấy; `null` = nút ấy có thể đã khoá lúc câu hiện ra nên không
 * gọi tên nút nào. [ĐX]
 */
export function readFailedMessage(what: string, button: string | null = RELOAD_BUTTON): string {
  const last = what === BAD_RESPONSE ? "; nếu vẫn lỗi, báo quản trị hệ thống" : ""
  return `${what} — ${button === null ? "thử lại sau ít phút" : `bấm "${button}" để thử lại`}${last}.`
}
/** Ghi hỏng mà không rõ máy chủ đã ghi hay chưa. [ĐX] */
export const WRITE_UNCERTAIN_FACT = "Chưa rõ thao tác vừa rồi đã ghi hay chưa."
/** Đúng cả trước lẫn sau khi trang tải lại xong (mọi lệnh ghi đều tự làm mới số liệu), và không gọi tên nút nào. [ĐX] */
export function writeUncertainMessage(what: string): string {
  return `${what}. ${WRITE_UNCERTAIN_FACT} Trang tự tải lại số liệu, xem lại trước khi bấm lần nữa.`
}
/** §5 — mã lạ. */
export function unknownErrorMessage(code: string): string {
  return `Có lỗi (mã: ${code}).`
}

/** 404 có `reason_code` riêng; không có ở đây ⇒ câu chung về lần xét (cổng quyền cũng trả 404). */
const NOT_FOUND_MESSAGE_BY_REASON: Record<string, string | undefined> = {
  review_run_not_found: RUN_NOT_FOUND_MESSAGE,
  review_member_not_found: MEMBER_NOT_FOUND_MESSAGE,
  selection_row_not_found: ROW_NOT_FOUND_MESSAGE,
}

/**
 * Mã máy (`error_code`) của lần xét có câu `detail` là câu cho người dùng (R7) — thiết kế §5 dòng "Mã đã biết". Tiền tố
 * `REVIEW_` cũng được coi là đã biết (mã mới cùng họ) ⇒ mã 409 nào KHÔNG mở đầu bằng `REVIEW_` thì PHẢI khai ở đây, không thì người bấm
 * chỉ thấy "Có lỗi (mã: …)". Ca `tests/unit/test_s2_giao_dien_ma_dong.py` ở máy chủ so hai tập dưới với mọi mã máy chủ trả.
 */
export const REVIEW_KNOWN_ERROR_CODES: ReadonlySet<string> = new Set([
  "REVIEW_QUOTA_TABLE_MISSING",
  "REVIEW_SESSION_STALE",
  "REVIEW_SESSION_NOT_DRAFT",
  "REVIEW_RUN_IN_PROGRESS",
  "REVIEW_RUN_NOT_DONE",
  "REVIEW_CONFIG_UNAVAILABLE",
  "REVIEW_ISOLATION_UNSUPPORTED",
  "PRIORITY_RATE_NOT_CONFIGURED",
  "ACADEMIC_INFO_IN_REVIEW_FLOOR",
  // S2
  "MEMBER_MARK_NOT_LATEST",
  "RUN_INPUT_OUTDATED",
  "SELECTION_CHANGED",
  "SELECTION_RUN_RULE_OUTDATED",
  "SELECTION_STALE",
])

/**
 * `reason_code` của HĐ4 §5 (máy chủ `admission_review_errors.py`) + phụ lục HĐ4 E10 §2 (S1, owner G1 (c)): `review_round_archived`
 * (400 `VALIDATION_ERROR` {`admission_round_id`} — đợt đã lưu trữ). Câu hiện là `detail` NGUYÊN VĂN của máy chủ (một nguồn câu).
 */
export const REVIEW_KNOWN_REASON_CODES: ReadonlySet<string> = new Set([
  "review_round_invalid",
  "review_round_archived",
  "review_floor_duplicate",
  "review_floor_bad_member",
  "review_session_not_found",
  "review_run_not_found",
  "review_quota_table_missing",
  "review_session_stale",
  "review_session_not_draft",
  "review_run_in_progress",
  "review_run_not_done",
  "fee_gate_mode_invalid",
  "residence_proof_doc_type_missing",
  // S1
  "old_decision_incomplete",
  "old_decision_scope_invalid",
  "review_members_invalid",
  "based_on_run_id_required",
  // S2
  "adjustment_hard_limit",
  "adjustment_not_needed",
  "admin_add_in_force",
  "member_mark_unchanged",
  "review_cap_bad_member",
  "review_cap_duplicate",
  "selection_kind_not_applicable",
  "selection_reason_required",
])

export type ReviewErrorKind =
  | "frozen"
  | "known"
  | "unauthorized"
  | "forbidden"
  | "not_found"
  | "invalid"
  | "rate_limited"
  | "uncertain"
  | "network"
  | "server"
  | "bad_response"
  | "unknown"

export interface ReviewErrorView {
  kind: ReviewErrorKind
  message: string
  /** điều đã xảy ra, không kèm lời dặn nào: phần dùng khi không còn nút để bấm. Trống = câu của máy chủ, có thể kèm lời dặn */
  fact?: string
  /** lệnh GHI hỏng mà không rõ máy chủ đã ghi hay chưa ⇒ không được nói "chưa được ghi" */
  outcomeUnknown?: true
  status?: number
  errorCode?: string
  reasonCode?: string
  /** thân lỗi (object) — màn đọc thêm trường công khai (vd `academic_year` của 409 thiếu bảng) */
  data?: Record<string, unknown>
  /** 422 — vị trí lỗi (`loc`) để tô ô */
  validation: { loc: string[]; msg: string }[]
}

/**
 * Máy chủ từ chối chính người đang xem: hết quyền, hoặc không còn thấy lần xét. Mạng, 429, 5xx là trục trặc lúc gọi, không tính. 401 cũng
 * không: phiên hết thật thì ứng dụng tự chuyển sang trang đăng nhập, 401 tới được màn là phiên chưa gia hạn được lúc ấy.
 */
export function isAccessLost(view: ReviewErrorView): boolean {
  return view.kind === "forbidden" || view.kind === "not_found"
}

/**
 * Thiết kế §5 — MỘT hàm đọc lỗi cho mọi màn lần xét, dựa trên `readApiError` (một bộ đọc thân lỗi, R11). Rẽ nhánh CHỈ theo
 * `error_code` / `reason_code` / `code` / mã HTTP — KHÔNG theo chữ `detail`. `op`: thao tác đọc hay ghi (mất kết nối ở route
 * ghi ⇒ "chưa rõ đã ghi hay chưa"). `retryButton`: chữ trên nút đọc lại của chỗ đọc, khi nó không phải "Tải lại"; `null` = câu không gọi
 * tên nút nào.
 */
export function describeReviewSessionError(
  error: unknown,
  op: "read" | "write" = "read",
  retryButton: string | null = RELOAD_BUTTON,
): ReviewErrorView {
  const e = readApiError(error)
  const reasonCode = typeof e.data?.reason_code === "string" ? e.data.reason_code : undefined
  const base = { status: e.status, errorCode: e.errorCode, reasonCode, data: e.data, validation: e.validation }

  // Câu do giao diện viết ⇒ luôn có `fact`; câu của máy chủ thì không (không biết nó dặn bấm gì).
  const own = (kind: ReviewErrorKind, message: string, fact: string = message): ReviewErrorView => ({ ...base, kind, message, fact })
  const broken = (kind: ReviewErrorKind, what: string): ReviewErrorView =>
    op === "read"
      ? own(kind, readFailedMessage(what, retryButton), `${what}.`)
      : { ...own(kind, writeUncertainMessage(what), WRITE_UNCERTAIN_FACT), outcomeUnknown: true }

  // Yêu cầu bị chặn ngay ở cửa vì phiên, chưa được xử lý. Cờ giữ phiên còn gắn lên mọi lỗi của yêu cầu thuộc phiên cũ, kể cả mất kết nối ⇒ một
  // mình nó chưa đủ để nói "chưa được ghi".
  if (isSessionKeptAliveError(error) && (e.status === 401 || isRefreshFailure(error))) {
    return own("unauthorized", SESSION_NOT_RENEWED_MESSAGE, `${SESSION_NOT_RENEWED}.`)
  }
  if (!e.isAxios) return broken("bad_response", BAD_RESPONSE)
  if (e.frozen) return own("frozen", FROZEN_MESSAGE)
  if (!e.hasResponse || e.status === 502 || e.status === 504) {
    return broken(op === "write" ? "uncertain" : "network", NETWORK_DOWN)
  }
  if (e.status === 401) return own("unauthorized", UNAUTHORIZED_MESSAGE, `${UNAUTHORIZED}.`)
  // Dấu chống giả mạo của phiên bị từ chối, ứng dụng đã gia hạn và gửi lại một lần mà chưa được: chuyện của phiên, không phải của quyền.
  if (e.status === 403 && isCSRFError(e.errorCode)) return own("unauthorized", SESSION_NOT_RENEWED_MESSAGE, `${SESSION_NOT_RENEWED}.`)
  if (e.status === 403) return own("forbidden", FORBIDDEN_MESSAGE)
  if (e.status === 404) {
    const message = NOT_FOUND_MESSAGE_BY_REASON[reasonCode ?? ""] ?? SESSION_NOT_FOUND_MESSAGE
    return own("not_found", message, message === ROW_NOT_FOUND_MESSAGE ? `${ROW_NOT_FOUND}.` : message)
  }
  if (e.status === 429) return own("rate_limited", RATE_LIMITED_MESSAGE, `${RATE_LIMITED}.`)
  if (e.status === 422) return own("invalid", INVALID_MESSAGE)

  const knownCode =
    (e.errorCode !== undefined && (REVIEW_KNOWN_ERROR_CODES.has(e.errorCode) || e.errorCode.startsWith("REVIEW_"))) ||
    (reasonCode !== undefined && REVIEW_KNOWN_REASON_CODES.has(reasonCode))
  if (knownCode) {
    return {
      ...base,
      kind: "known",
      message: e.detail ?? unknownErrorMessage(e.errorCode ?? reasonCode ?? String(e.status)),
    }
  }
  // 503 "từ chối cho an toàn" mà câu của máy chủ đã viết cho người dùng: một nguồn mã với toast chung của ứng dụng.
  const unavailable = userFacingUnavailableDetail({ status: e.status, data: e.data })
  if (unavailable !== null) return { ...base, kind: "known", message: unavailable }
  if ((e.status ?? 0) >= 500) return broken("server", SERVER_FAILED)
  return own("unknown", unknownErrorMessage(e.errorCode ?? `HTTP ${e.status ?? "?"}`))
}
