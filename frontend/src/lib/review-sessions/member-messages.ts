/**
 * S1 "lần xét theo danh sách" — câu GIỮ Ở GIAO DIỆN (hợp đồng S1 §7) và nhãn trình bày. Kết quả từng em, câu lý do, nhóm xử lý,
 * bước tiếp theo, băng `notice`, lý do không tải được: do MÁY CHỦ viết — tệp này không chép, không suy. Không `console.*`.
 */
import { formatIsoDateVN } from "@/lib/document-review/cross-queue"
import { WRITE_UNCERTAIN_FACT, describeReviewSessionError, type ReviewErrorView } from "./messages"
import type { ReviewOldDecision, ReviewScopeKind } from "@/lib/zod/review-sessions"

// ───────────────────────────── bốn câu cố định (hợp đồng §7; câu "Chốt …" theo bổ sung 3 §1) ─────────────────────────────
export const LIST_NO_SEAT_NOTE = "Kết quả nháp chưa giữ chỗ. Hai danh sách có thể cùng thấy một chỗ còn trống."
export const LIST_NOT_ADMITTED_NOTE = "Đủ ở bước kiểm hồ sơ chưa phải trúng tuyển."
/** Dặn người LÀM danh sách ⇒ chỉ hiện khi máy chủ cho sửa danh sách; Ban thư ký và lần xét đã huỷ không có việc này. */
export const LIST_FREEZE_FIRST_NOTE =
  "Chốt danh sách, điểm sàn, số tối đa và bảng chỉ tiêu trước, rồi mới chọn. Đổi sau đó thì phải kiểm lại và chọn lại."
export const LIST_MEMBERS_EMPTY = "Chưa có hồ sơ. Bấm “Dán danh sách” để thêm."
/** Danh sách rỗng mà người xem không có nút "Dán danh sách". [ĐX] */
export const LIST_MEMBERS_EMPTY_READONLY = "Chưa có hồ sơ."

// ───────────────────────────── phạm vi + Quyết định cũ ─────────────────────────────
export const SCOPE_LABEL: Record<ReviewScopeKind, string> = { year: "Toàn năm", list: "Theo danh sách" }

export function oldDecisionLabel(decision: ReviewOldDecision): string {
  return `Số ${decision.number} ngày ${formatIsoDateVN(decision.signed_on) ?? decision.signed_on}`
}

export const OLD_DECISION_NONE = "Chưa gắn Quyết định cũ"
export const OLD_DECISION_PAIR_HINT = "Số và ngày Quyết định cũ phải cùng có hoặc cùng để trống."

// ───────────────────────────── lọc theo kết quả (nhãn hợp đồng §6) ─────────────────────────────
export const RESULT_FILTERS = [
  { value: "passed", label: "Đạt" },
  { value: "passed_with_warning", label: "Đạt, có cảnh báo" },
  { value: "action_needed", label: "Cần xử lý" },
  { value: "needs_decision", label: "Cần quyết" },
  { value: "incomplete", label: "Chưa đủ" },
  { value: "not_passed", label: "Không đạt" },
  { value: "withdrawn", label: "Đã rút" },
  { value: "not_checked", label: "Chưa kiểm" },
] as const

/** Bốn ô đếm bấm để lọc (phác thảo owner). */
export const COUNT_BOXES = [
  { value: "passed", label: "Đạt" },
  { value: "passed_with_warning", label: "Đạt, có cảnh báo" },
  { value: "action_needed", label: "Cần xử lý" },
  { value: "withdrawn", label: "Đã rút" },
] as const

// ───────────────────────────── ô tìm (bổ sung 3 §2) ─────────────────────────────
/**
 * Mã hồ sơ gõ trọn — chín chữ số trở lên nhưng KHÔNG phải số định danh. Phải có chữ "HS" hoặc dấu gạch sau năm: chín chữ số trơn bắt đầu
 * bằng 20 trùng dạng số chứng minh nhân dân cũ.
 */
const PROFILE_CODE_TEXT = /^(hs-?20\d{2}-?|20\d{2}-)\d{1,7}$/i
/**
 * Chữ tìm trông như số CCCD / điện thoại (từ chín chữ số liền nhau, bỏ qua dấu cách, chấm, gạch) ⇒ không gửi, không đưa vào bộ lọc.
 * Máy chủ vốn không tìm theo hai số ấy; chặn ở đây để số dán nhầm không rời ô nhập.
 */
export function looksLikePersonalNumber(text: string): boolean {
  const t = text.trim()
  return !PROFILE_CODE_TEXT.test(t) && /\p{Nd}{9}/u.test(t.replace(/[^\p{L}\p{Nd}]/gu, ""))
}
/** [ĐX] */
export const SEARCH_PERSONAL_NUMBER =
  "Ô này chỉ tìm theo họ tên hoặc mã hồ sơ (dạng HS-2026-00131), không tìm theo số CCCD hay số điện thoại. Chưa gửi gì đi, danh sách bên dưới không theo chữ trong ô này."
/** Route tìm là POST nên bị chặn khi đóng băng tuyển sinh; bảng không tìm vẫn đọc được. [ĐX] */
export const SEARCH_FROZEN =
  "Đang đóng băng tuyển sinh nên ô tìm tạm không dùng được. Xoá chữ tìm rồi bấm “Tìm” để xem cả danh sách."
/** Chữ trên hai nút tải: câu lỗi gọi đúng tên nút vừa bấm. */
export const EXPORT_ALL = "Tải Excel toàn bộ"
export const EXPORT_FILTERED = "Tải Excel theo bộ lọc"
/** [ĐX] */
export const EXPORT_IGNORES_SEARCH = "Tệp Excel không theo ô tìm, chỉ theo hai ô lọc “Kết quả” và “Ai xử lý”."

// ───────────────────────────── câu lỗi của lần ghi ─────────────────────────────
/** Đứng trước câu nêu lý do, khi người bấm dễ tưởng là đã ghi. [ĐX] */
export const NOT_WRITTEN = "Thao tác vừa rồi chưa được ghi."
/** Lựa chọn đầu tiên vừa có, người bấm chưa thấy câu `RESELECT_ALL_NOTE`. [ĐX] */
export const RESELECT_FACT = "Lần xét vừa có lựa chọn của Ban thư ký."
export const RESELECT_UNSEEN = `${NOT_WRITTEN} ${RESELECT_FACT} Vẫn làm thì Ban thư ký phải chọn lại cả lần xét. Bấm lần nữa nếu đồng ý.`
/** Lượt đọc lại ngay trước khi ghi bị hỏng. [ĐX] */
export const RECHECK_FACT = "Chưa đọc lại được lần xét."
export const RECHECK_FAILED = `${NOT_WRITTEN} ${RECHECK_FACT} Bấm lần nữa để thử lại.`

/** Màn tự dừng TRƯỚC khi gửi lệnh ghi. `message`: câu hiện ở chỗ soạn; `fact`: phần còn đúng khi chỗ soạn không còn được vẽ. */
export class NotSentError extends Error {
  readonly fact: string
  constructor(message: string, fact: string) {
    super(message)
    this.name = "NotSentError"
    this.fact = fact
  }
}

/** Lỗi của một lần ghi, sống cùng bản soạn ở màn cha. `at`: lúc nhận lỗi — bản đọc xong trước lúc ấy chưa phải bản mới. */
export interface WriteError {
  view: ReviewErrorView
  at: number
}
export function writeError(error: unknown): WriteError {
  // Chưa gửi thì không được nói "chưa rõ đã ghi hay chưa".
  const view: ReviewErrorView =
    error instanceof NotSentError
      ? { kind: "known", message: error.message, fact: error.fact, validation: [] }
      : describeReviewSessionError(error, "write")
  return { view, at: Date.now() }
}

/** Trạng thái lượt đọc mà màn đang hiện. */
export interface ReadState {
  isFetching: boolean
  isError: boolean
  dataUpdatedAt: number
}
export type ReloadState = "loading" | "loaded" | "failed"
export function reloadState(read: ReadState, errorAt: number): ReloadState {
  if (read.isFetching) return "loading"
  if (read.isError) return "failed"
  return read.dataUpdatedAt >= errorAt ? "loaded" : "failed"
}

/** Các mã 409 "vừa đổi ở nơi khác": nói điều đã xảy ra, rồi tình trạng bản mới. [ĐX] */
export const SELECTION_CHANGED_FACT = "Lựa chọn của em này vừa được người khác đổi."
export const SELECTION_STALE_FACT = "Em này vừa có kết quả kiểm mới."
export const MEMBER_STALE_FACT = "Lần xét vừa được sửa ở nơi khác."
export const OLD_DECISION_FACT = "Quyết định cũ vừa được sửa ở nơi khác."
export const RELOAD_LOADING = "Đang tải bản mới…"
export const RELOAD_FAILED = "Chưa tải được bản mới."
const CHOOSE_AGAIN = "Đã tải bản mới, xem lại rồi chọn lần nữa."
const PRESS_AGAIN = "Đã tải bản mới, xem lại rồi bấm lần nữa."
const SAVE_AGAIN = "Đã tải bản mới ở dòng “Hiện có”. Xem lại rồi bấm Lưu lần nữa nếu vẫn muốn đổi."

export const SELECTION_CHANGED_RELOADED = `${SELECTION_CHANGED_FACT} ${CHOOSE_AGAIN}`
export const SELECTION_STALE_RELOADED = `${SELECTION_STALE_FACT} ${CHOOSE_AGAIN}`
export const MEMBER_STALE = `${MEMBER_STALE_FACT} ${PRESS_AGAIN}`
export const OLD_DECISION_STALE = `${OLD_DECISION_FACT} ${SAVE_AGAIN}`
export const PREVIEW_STALE = "Lần xét vừa được sửa ở nơi khác — bấm \"Xem trước\" lại rồi xác nhận."

const STALE_FACTS: ReadonlyMap<string | undefined, string> = new Map([
  ["SELECTION_CHANGED", SELECTION_CHANGED_FACT],
  ["SELECTION_STALE", SELECTION_STALE_FACT],
  ["REVIEW_SESSION_STALE", MEMBER_STALE_FACT],
  ["REVIEW_OLD_DECISION_CHANGED", OLD_DECISION_FACT],
])
/** Lỗi do bản đang xem đã cũ ⇒ có chuyện tải bản mới để nói. */
export function isStaleWrite(error: ReviewErrorView): boolean {
  return STALE_FACTS.has(error.errorCode)
}

function withReload(fact: string, state: ReloadState, loaded: string): string {
  if (state === "loaded") return loaded
  return `${fact} ${state === "loading" ? RELOAD_LOADING : RELOAD_FAILED}`
}

/**
 * Câu từ chối khi KHÔNG còn nút để bấm lại: chỗ soạn không được vẽ (trang, thẻ hoặc khung tải lỗi; máy chủ thôi cho sửa), hoặc còn vẽ mà đã
 * khoá. Chỉ nói điều đã xảy ra: câu của máy chủ hay kèm lời dặn (kiểm lại, chọn lại, chờ rồi bấm lại) nên không dùng ở đây. Mọi nơi hiện
 * câu từ chối phải hỏi "nút ấy còn không" trước khi dùng hai hàm dưới.
 */
export function detachedWriteErrorMessage(error: ReviewErrorView, state: ReloadState): string {
  const stale = STALE_FACTS.get(error.errorCode)
  if (stale !== undefined) return withReload(stale, state, `${NOT_WRITTEN} ${stale}`)
  if (error.outcomeUnknown) return withReload(WRITE_UNCERTAIN_FACT, state, WRITE_UNCERTAIN_FACT)
  return error.fact === undefined ? NOT_WRITTEN : `${NOT_WRITTEN} ${error.fact}`
}

/** Câu lỗi của một thao tác ghi trên danh sách (M6, M7, số em, sửa dấu); mã khác giữ câu của máy chủ. */
export function memberWriteErrorMessage(error: ReviewErrorView, state: ReloadState): string {
  if (error.errorCode === "REVIEW_SESSION_STALE") return withReload(MEMBER_STALE_FACT, state, MEMBER_STALE)
  if (error.errorCode === "REVIEW_OLD_DECISION_CHANGED") return withReload(OLD_DECISION_FACT, state, OLD_DECISION_STALE)
  return error.message
}

/** Câu lỗi của một thao tác ghi về MỘT em (lựa chọn, bỏ lựa chọn, điều chỉnh). */
export function decisionWriteErrorMessage(error: ReviewErrorView, state: ReloadState): string {
  if (error.errorCode === "SELECTION_CHANGED") return withReload(SELECTION_CHANGED_FACT, state, SELECTION_CHANGED_RELOADED)
  if (error.errorCode === "SELECTION_STALE") return withReload(SELECTION_STALE_FACT, state, SELECTION_STALE_RELOADED)
  return error.message
}

/** S2 — bỏ em "đưa nhầm" và câu báo trước khi thêm, bỏ em ở lần xét đã có lựa chọn (hai câu nguyên văn thiết kế). */
export const REMOVE_AS_MISTAKE_LABEL = "Đưa nhầm"
export const REMOVE_AS_MISTAKE_HINT =
  "Đánh dấu nếu em không có tên trên Quyết định; em ấy không tính vào tổng số em"
export const RESELECT_ALL_NOTE =
  "Ban thư ký sẽ phải chọn lại cả lần xét. Em có tên trên Quyết định mà không lấy thì dùng 'Loại khỏi lần này'."

export const ADD_DONE = "Đã thêm vào danh sách."
export const REMOVE_DONE = "Đã bỏ khỏi danh sách."
export const OLD_DECISION_DONE = "Đã lưu Quyết định cũ."

/**
 * Lượt kiểm của lần xét `list` đã cũ so với danh sách / điểm sàn / số tối đa / bảng chỉ tiêu (cờ máy chủ `input_outdated`), ở trang lượt
 * kiểm. [ĐX]
 */
export const RUN_INPUT_OUTDATED_BANNER =
  "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lượt kiểm này — kết quả đang xem không còn đúng với lần xét hiện tại."
/** Máy chủ trả `can_view_runs = false`. [ĐX] */
export const RUNS_NOT_VIEWABLE = "Bạn không xem được lượt kiểm của lần xét này."
