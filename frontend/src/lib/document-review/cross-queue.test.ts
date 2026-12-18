/**
 * Hàm thuần của trang duyệt chéo (`cross-queue.ts`): bộ lọc người tư vấn ↔ giá trị ô chọn, lựa chọn hợp lệ, phản hồi có "khớp"
 * lựa chọn hay không, cách một dòng hàng đợi được hiện. Dữ liệu giả.
 */
import { describe, expect, it } from "vitest"

import type { CrossReviewAppliedFilter, CrossReviewCounselorOption } from "@/lib/zod/document-review"

import {
  appliedFilterMatches,
  counselorOptionLabel,
  documentTypeName,
  filterToOptionValue,
  formatIsoDateVN,
  NO_QUEUE_FILTER,
  optionValueToFilter,
  peopleLine,
  profileHeadline,
  sameQueueFilter,
  validQueueFilter,
} from "./cross-queue"

const A: CrossReviewAppliedFilter = { counselor_id: 31, unassigned: false }
const CHUA_PHAN_CONG: CrossReviewAppliedFilter = { counselor_id: null, unassigned: true }
const O_A: CrossReviewCounselorOption = { id: 31, name: "Cán Bộ Tư Vấn A", document_count: 4 }
const O_CHUA: CrossReviewCounselorOption = { id: null, name: "Chưa phân công", document_count: 2 }

describe("bộ lọc ↔ giá trị ô chọn", () => {
  it.each<[CrossReviewAppliedFilter, string]>([
    [NO_QUEUE_FILTER, ""],
    [A, "31"],
    [CHUA_PHAN_CONG, "unassigned"],
  ])("khứ hồi %j ⇒ %j", (filter, value) => {
    expect(filterToOptionValue(filter)).toBe(value)
    expect(optionValueToFilter(value)).toEqual(filter)
  })

  it.each(["abc", "-3", "0", "1.5", " 7", "9999999999999999999999"])("giá trị lạ %j ⇒ Tất cả (không gửi tham số lạ)", (v) => {
    expect(optionValueToFilter(v)).toEqual(NO_QUEUE_FILTER)
  })

  it("so sánh hai bộ lọc theo CẢ hai trường", () => {
    expect(sameQueueFilter(A, { counselor_id: 31, unassigned: false })).toBe(true)
    expect(sameQueueFilter(A, CHUA_PHAN_CONG)).toBe(false)
    expect(sameQueueFilter(A, { counselor_id: 31, unassigned: true })).toBe(false)
    expect(sameQueueFilter(NO_QUEUE_FILTER, CHUA_PHAN_CONG)).toBe(false)
  })
})

describe("validQueueFilter — lựa chọn không còn trong ô chọn ⇒ Tất cả", () => {
  it("Tất cả luôn hợp lệ, kể cả khi chưa có phản hồi", () => {
    expect(validQueueFilter(NO_QUEUE_FILTER, undefined)).toEqual(NO_QUEUE_FILTER)
    expect(validQueueFilter(NO_QUEUE_FILTER, { counselors: [] })).toEqual(NO_QUEUE_FILTER)
  })

  it("chưa có phản hồi nào ⇒ giữ nguyên lựa chọn (chưa biết gì để bác)", () => {
    expect(validQueueFilter(A, undefined)).toEqual(A)
  })

  it("người tư vấn còn trong danh sách ⇒ giữ; không còn ⇒ Tất cả", () => {
    expect(validQueueFilter(A, { counselors: [O_A, O_CHUA] })).toEqual(A)
    expect(validQueueFilter(A, { counselors: [O_CHUA] })).toEqual(NO_QUEUE_FILTER)
    expect(validQueueFilter(A, { counselors: [] })).toEqual(NO_QUEUE_FILTER)
  })

  it("'Chưa phân công' chỉ hợp lệ khi có mục id = null", () => {
    expect(validQueueFilter(CHUA_PHAN_CONG, { counselors: [O_A, O_CHUA] })).toEqual(CHUA_PHAN_CONG)
    expect(validQueueFilter(CHUA_PHAN_CONG, { counselors: [O_A] })).toEqual(NO_QUEUE_FILTER)
  })

  it("máy chủ cũ (có phản hồi, không có danh sách) ⇒ Tất cả", () => {
    expect(validQueueFilter(A, {})).toEqual(NO_QUEUE_FILTER)
    expect(validQueueFilter(CHUA_PHAN_CONG, {})).toEqual(NO_QUEUE_FILTER)
  })
})

describe("counselorOptionLabel — chữ mục ô chọn người tư vấn", () => {
  const A: CrossReviewCounselorOption = { id: 31, name: "Cán Bộ A", document_count: 3 }
  const B: CrossReviewCounselorOption = { id: 32, name: "Cán Bộ B", document_count: 1 }
  const U: CrossReviewCounselorOption = { id: null, name: "Chưa phân công", document_count: 2 }

  it("tên không trùng ⇒ 'Tên (số giấy)'", () => {
    expect(counselorOptionLabel(A, [A, B, U])).toBe("Cán Bộ A (3)")
    expect(counselorOptionLabel(U, [A, B, U])).toBe("Chưa phân công (2)")
  })

  it("hai người trùng tên ⇒ CẢ HAI thêm '· #mã'; người khác tên giữ nguyên", () => {
    const A2: CrossReviewCounselorOption = { id: 33, name: "Cán Bộ A", document_count: 5 }
    expect(counselorOptionLabel(A, [A, A2, B])).toBe("Cán Bộ A · #31 (3)")
    expect(counselorOptionLabel(A2, [A, A2, B])).toBe("Cán Bộ A · #33 (5)")
    expect(counselorOptionLabel(B, [A, A2, B])).toBe("Cán Bộ B (1)")
  })

  it("một người tên đúng 'Chưa phân công' ⇒ người ấy thêm '· #mã'; mục chưa phân công (id null) giữ nguyên", () => {
    const P: CrossReviewCounselorOption = { id: 40, name: "Chưa phân công", document_count: 1 }
    expect(counselorOptionLabel(P, [P, U])).toBe("Chưa phân công · #40 (1)")
    expect(counselorOptionLabel(U, [P, U])).toBe("Chưa phân công (2)")
  })
})

describe("appliedFilterMatches — chỉ tin là đã lọc khi máy chủ nói đúng bộ lọc", () => {
  it("thiếu applied_filter: chỉ chấp nhận khi đang chọn Tất cả", () => {
    expect(appliedFilterMatches({}, NO_QUEUE_FILTER)).toBe(true)
    expect(appliedFilterMatches({}, A)).toBe(false)
    expect(appliedFilterMatches({}, CHUA_PHAN_CONG)).toBe(false)
  })

  it("có applied_filter: phải BẰNG lựa chọn, kể cả khi lựa chọn là Tất cả", () => {
    expect(appliedFilterMatches({ applied_filter: A }, A)).toBe(true)
    expect(appliedFilterMatches({ applied_filter: NO_QUEUE_FILTER }, NO_QUEUE_FILTER)).toBe(true)
    expect(appliedFilterMatches({ applied_filter: NO_QUEUE_FILTER }, A)).toBe(false)
    expect(appliedFilterMatches({ applied_filter: A }, NO_QUEUE_FILTER)).toBe(false)
    expect(appliedFilterMatches({ applied_filter: CHUA_PHAN_CONG }, A)).toBe(false)
  })
})

describe("hiện một dòng hàng đợi", () => {
  it.each<[string, string | null]>([
    ["2008-03-09", "09/03/2008"],
    ["1999-12-31", "31/12/1999"],
    ["2008-3-9", null],
    ["2008-03-09T00:00:00Z", null],
    ["09/03/2008", null],
    ["", null],
  ])("ngày sinh %j ⇒ %j (cắt chuỗi, không qua Date)", (iso, mong) => {
    expect(formatIsoDateVN(iso)).toBe(mong)
  })

  it("ngày sinh thiếu ⇒ null", () => {
    expect(formatIsoDateVN(null)).toBeNull()
    expect(formatIsoDateVN(undefined)).toBeNull()
  })

  it("tiêu đề hồ sơ: đủ tên + ngày sinh; thiếu ngày sinh ⇒ KHÔNG dấu ngoặc rỗng; thiếu tên ⇒ như cũ", () => {
    expect(profileHeadline({ profile_id: 5, student_name: "Học Sinh Một", student_dob: "2008-03-09" })).toBe(
      "Hồ sơ #5 · Học Sinh Một (09/03/2008)",
    )
    expect(profileHeadline({ profile_id: 5, student_name: "Học Sinh Một", student_dob: null })).toBe("Hồ sơ #5 · Học Sinh Một")
    expect(profileHeadline({ profile_id: 5, student_name: "Học Sinh Một", student_dob: "không phải ngày" })).toBe(
      "Hồ sơ #5 · Học Sinh Một",
    )
    expect(profileHeadline({ profile_id: 5, student_name: null, student_dob: "2008-03-09" })).toBe("Hồ sơ #5")
    expect(profileHeadline({ profile_id: 5, student_name: "   " })).toBe("Hồ sơ #5")
    expect(profileHeadline({ profile_id: 5 })).toBe("Hồ sơ #5")
  })

  it("tên loại giấy: tên tiếng Việt ⇒ mã ⇒ null", () => {
    expect(documentTypeName({ document_type_name: "Căn cước công dân", document_type_code: "cccd" })).toBe("Căn cước công dân")
    expect(documentTypeName({ document_type_name: "  ", document_type_code: "cccd" })).toBe("cccd")
    expect(documentTypeName({ document_type_code: "cccd" })).toBe("cccd")
    expect(documentTypeName({ document_type_name: null, document_type_code: null })).toBeNull()
  })

  it("dòng người: máy chủ cũ (không trường nào) ⇒ null; chưa phân công ⇒ 'Chưa phân công'; tên là chuỗi máy chủ dựng", () => {
    expect(peopleLine({})).toBeNull()
    expect(peopleLine({ counselor_id: 31, counselor_name: "Cán Bộ Tư Vấn A", receiver_id: 41, receiver_name: "Cán Bộ Nhận Giấy" })).toBe(
      "Tư vấn: Cán Bộ Tư Vấn A · Người nhận giấy: Cán Bộ Nhận Giấy",
    )
    expect(peopleLine({ counselor_id: null, counselor_name: null, receiver_id: 41, receiver_name: "Tài khoản #41" })).toBe(
      "Tư vấn: Chưa phân công · Người nhận giấy: Tài khoản #41",
    )
    expect(peopleLine({ counselor_id: 31, counselor_name: null, receiver_id: null, receiver_name: null })).toBe(
      "Tư vấn: — · Người nhận giấy: —",
    )
  })
})
