/**
 * Câu chữ của hai thẻ "Số em theo Quyết định" và "Chốt lần xét". Câu mới ghi `[ĐX]`, chờ owner xem. Số trong câu là số máy chủ trả,
 * không cộng, không so ở đây.
 */
import type { MajorRef } from "@/lib/zod/review-decision"
import type { CapTotals, OutcomeGroup, OutcomePath } from "@/lib/zod/review-outcome"

import type { PaperError } from "./cap-draft"
import { annualQuotaLabel, majorLabel } from "./messages"

/** Tên ngành LUÔN kèm trình độ: nhiều ngành có cả dòng cao đẳng lẫn trung cấp trùng tên. */
export function majorWithDegree(m: Pick<MajorRef, "major_code" | "major_name" | "degree_level">): string {
  return `${majorLabel(m.major_code, m.major_name)} (${m.degree_level ?? "chưa rõ trình độ"})`
}

export const DIFFERS_LABEL = "Lệch"
export const LOADING = "Đang tải…"
export const NOT_ENTERED = "Chưa nhập"

// ═══════════════════════════ thẻ số em theo Quyết định ═══════════════════════════
export function capsTitle(hasOldDecision: boolean): string {
  return hasOldDecision ? "Số em theo Quyết định" : "Số tối đa từng ngành"
}
/** [ĐX] */
export const CAPS_EDIT = "Sửa số em"
/** [ĐX] */
export const CAPS_EMPTY = "Chưa có ngành nào."
export function inListText(inList: number, removed: number): string {
  return `đang có ${inList} em, đã bỏ ${removed} em`
}
export const PAPER_TITLE = "Ngành khác trên giấy"
export const PAPER_NOTE = "Dành cho ngành có trên Quyết định mà phần mềm không còn."
/** Số vừa gõ, lần xét chưa lưu: chưa cộng vào tổng nào, và ngành đã dời năm thì lưu sẽ bị từ chối. [ĐX] */
export const PAPER_MAJOR_GONE = "Ngành này không còn hợp lệ."
/** [ĐX] */
export const PAPER_FROM_REMOVED = `${PAPER_MAJOR_GONE} Số vẫn được giữ và vẫn cộng vào tổng.`
export function totalsText(t: CapTotals): string {
  const base = `Cộng ${t.paper_total} em, danh sách có ${t.member_count} em, đã bỏ có lý do ${t.removed_counted} em`
  return t.removed_as_mistake > 0 ? `${base} và ${t.removed_as_mistake} em đưa nhầm, không tính.` : `${base}.`
}

/** [ĐX] */
export const CAPS_ADD_MAJOR = "Thêm ngành"
/** [ĐX] */
export const CAPS_ADD_LINE = "Thêm dòng"
/** [ĐX] */
export const CAPS_REMOVE_MAJOR = "Gỡ"
/** [ĐX] */
export const CAPS_REMOVE_LINE = "Xoá dòng"
/** Xoá được dòng ở phần "ngành khác trên giấy"; dòng ở bảng ngành thì chỉ để trống được ô số. [ĐX] */
export function capsTooMany(count: number, max: number): string {
  return `Có ${count} dòng có số, quá giới hạn ${max} dòng một lần lưu. Xoá bớt dòng hoặc để trống bớt ô số rồi lưu lại.`
}
export const CAPS_SAVE = "Lưu"
export const CAPS_DISCARD = "Bỏ thay đổi"
/**
 * Sau câu của máy chủ khi có ngành vừa bị dời sang năm khác mà lần xét chưa lưu số. Không gọi tên nút lưu: đang có xung đột thì chỉ còn nút
 * lưu đè. Chỉ dặn ghi theo tên khi có Quyết định cũ: không có thì bỏ dòng cuối là cả phần "Ngành khác trên giấy" không còn. [ĐX]
 */
export function capsBadMemberHint(majors: readonly string[], hasOldDecision: boolean): string {
  const drop = `Bỏ dòng của ngành ${majors.length > 0 ? majors.join("; ") : "ấy"} rồi lưu lại.`
  return hasOldDecision ? `${drop} Muốn giữ số thì thêm một dòng ghi theo tên.` : drop
}
/** [ĐX] */
export const CAPS_SAVED = "Đã lưu số em."
/** [ĐX] */
export const CAPS_NOT_EDITABLE = "Lần xét không còn sửa số em được."
/** [ĐX] */
export const CAP_INVALID = "Nhập số nguyên từ 0 đến 9999."
/** [ĐX] */
export const PAPER_ERROR_TEXT: Record<PaperError, string> = {
  label_missing: "Nhập tên ngành.",
  label_too_long: "Tên ngành dài quá 255 ký tự.",
  count_missing: "Nhập số của ngành này.",
  count_invalid: CAP_INVALID,
  duplicate: "Tên ngành bị trùng.",
}
/** [ĐX] */
export const CAPS_STALE_TITLE = "Lần xét vừa được sửa ở nơi khác"
/** [ĐX] */
export const CAPS_STALE_NOTE = "Ô bạn không sửa đã lấy số vừa lưu. Các chỗ bạn đã sửa khác bản vừa lưu:"
/** [ĐX] */
export const CAPS_STALE_NO_DIFF = "Không chỗ nào bạn đã sửa khác bản vừa lưu."
export const CAPS_COL_MINE = "Bạn đang soạn"
export const CAPS_COL_SAVED = "Vừa lưu ở nơi khác"
export const CAPS_USE_NEW = "Dùng bản mới (bỏ thay đổi của tôi)"
export const CAPS_SAVE_MINE = "Lưu bản của tôi đè lên"
/** [ĐX] */
export const CAPS_LINE_DELETED = "Đã xoá dòng"

// ═══════════════════════════ em đã bỏ khỏi danh sách ═══════════════════════════
export const REMOVED_TITLE = "Em đã bỏ khỏi danh sách"
export const MISTAKE_LABEL = "Đưa nhầm"
export const ON_PAPER_LABEL = "Có tên trên Quyết định"
export const MARK_BUTTON = "Sửa dấu"
/** [ĐX] */
export const MARK_HINT = "Em đánh dấu đưa nhầm thì không tính vào tổng số em."
/** [ĐX] */
export const MARK_REASON_LABEL = "Lý do (bắt buộc)"
/** [ĐX] */
export const MARK_CONFIRM = "Lưu dấu"
/** [ĐX] */
export const MARK_DONE = "Đã sửa dấu."

// ═══════════════════════════ thẻ chốt lần xét ═══════════════════════════
export const OUTCOME_TITLE = "Chốt lần xét"
/** Phần của câu dưới dành cho người không bấm được nút chạy kiểm. [ĐX] */
export const RUN_UNUSABLE_FACT = "Chưa có kết quả kiểm dùng được."
export const RUN_UNUSABLE = `${RUN_UNUSABLE_FACT} Kiểm hồ sơ rồi xem lại.`
export function outcomeCounts(admitted: number, excluded: number, undecided: number, total: number): string {
  return `Trúng ${admitted}, loại ${excluded}, chưa có kết quả ${undecided}, trên tổng ${total} em.`
}
/** [ĐX] */
export function memberTotalText(total: number): string {
  return `Danh sách có ${total} em.`
}
export function tieSeatsText(seats: number): string {
  return `Nhóm bằng điểm còn trống ${seats} chỗ`
}
/** [ĐX] */
export const COL_USED = "Đã dùng (trước lần này)"
/** [ĐX] */
export const COL_LEFT = "Còn lại (trước lần này)"
export const SEATS_NOT_CONFIGURED = "Chưa cấu hình"
export function groupExceedText(g: OutcomeGroup): string {
  return `Nhóm ${g.name}: trần ${g.ceiling}, đã dùng ${g.used} (gồm ${g.held} chỗ đang giữ), lần này trúng ${g.admitted}.`
}
/** [ĐX] */
export function pathExceedText(p: OutcomePath): string {
  const name = p.name ? `Đường xét ${p.name}` : "Đường xét"
  return `${name}, ${majorWithDegree(p.major)}: chỉ tiêu ${annualQuotaLabel(p.quota)}, đã dùng ${p.used}, lần này trúng ${p.admitted}.`
}
export const BLOCKERS_TITLE = "Còn phải xử lý"
export const BLOCKERS_EMPTY = "Không còn điều nào vướng."
export const NEXT_STEP_PREFIX = "Bước tiếp theo: "
export const BLOCKS_LABEL = "Phải xong trước khi khoá"
export const WARNING_LABEL = "Cảnh báo"
export const PROFILES_SHOWN = 10
export function showMoreText(count: number): string {
  return `Xem thêm ${count} em`
}
