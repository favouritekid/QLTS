/**
 * Hàm thuần của trang duyệt chéo (`cross-queue.ts`): bộ lọc người tư vấn ↔ giá trị ô chọn, lựa chọn hợp lệ, phản hồi có "khớp"
 * lựa chọn hay không, cách một dòng hàng đợi được hiện. Dữ liệu giả.
 */
import { describe, expect, it } from "vitest"

import type {
  CrossReviewAppliedFilter,
  CrossReviewCounselorOption,
  CrossReviewQueueItem,
} from "@/lib/zod/document-review"

import {
  appliedFilterMatches,
  counselorLine,
  counselorOptionLabel,
  describeProfilePreview,
  documentTypeName,
  filterToOptionValue,
  formatIsoDateVN,
  groupByProfile,
  isProfilePaged,
  NO_QUEUE_FILTER,
  optionValueToFilter,
  previewMatchesSnapshot,
  profileHeadline,
  QUEUE_PAGE_BY,
  QUEUE_PROFILES_PER_PAGE,
  queueTotalPages,
  receiverLine,
  sameQueueFilter,
  snapshotOf,
  validQueueFilter,
  type ProfileSnapshot,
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

  it("dòng người tư vấn (thẻ hồ sơ): máy chủ cũ (không trường nào) ⇒ null; chưa phân công ⇒ 'Chưa phân công'; tên là chuỗi máy chủ dựng", () => {
    expect(counselorLine({})).toBeNull()
    expect(counselorLine({ counselor_id: 31, counselor_name: "Cán Bộ Tư Vấn A" })).toBe("Tư vấn: Cán Bộ Tư Vấn A")
    expect(counselorLine({ counselor_id: null, counselor_name: null })).toBe("Tư vấn: Chưa phân công")
    expect(counselorLine({ counselor_id: 31, counselor_name: null })).toBe("Tư vấn: —")
  })

  it("dòng người nhận giấy (thẻ giấy): không trường nào ⇒ null; có mã mà thiếu tên ⇒ '—'", () => {
    expect(receiverLine({})).toBeNull()
    expect(receiverLine({ receiver_id: 41, receiver_name: "Cán Bộ Nhận Giấy" })).toBe("Người nhận giấy: Cán Bộ Nhận Giấy")
    expect(receiverLine({ receiver_id: 41, receiver_name: "Tài khoản #41" })).toBe("Người nhận giấy: Tài khoản #41")
    expect(receiverLine({ receiver_id: null, receiver_name: null })).toBe("Người nhận giấy: —")
  })
})

// ───────────────────────── Chia trang theo hồ sơ, thẻ hồ sơ, ảnh chụp ─────────────────────────

/** Dòng hàng đợi giả; `verify` / `reject` là mã quyền của từng giấy. */
function dong(over: Partial<CrossReviewQueueItem> & { profile_id: number; document_row_id: number }): CrossReviewQueueItem {
  return {
    document_type_code: "cccd",
    row_version: 4,
    actual_submission_format: "original",
    profile_status: "submitted",
    grant_id_by_action: { verify: 22, reject: 11 },
    ...over,
  }
}

describe("hằng chia trang", () => {
  it("giao diện xin chia theo hồ sơ, 10 hồ sơ một trang", () => {
    expect(QUEUE_PAGE_BY).toBe("profile")
    expect(QUEUE_PROFILES_PER_PAGE).toBe(10)
  })
})

describe("isProfilePaged — chế độ hồ sơ chỉ khi có ĐỦ page_by = profile và total_profiles nguyên ≥ 0", () => {
  it("đủ ⇒ true (kể cả 0 hồ sơ)", () => {
    expect(isProfilePaged({ page_by: "profile", total_profiles: 23 })).toBe(true)
    expect(isProfilePaged({ page_by: "profile", total_profiles: 0 })).toBe(true)
  })

  it.each<[string, Parameters<typeof isProfilePaged>[0]]>([
    ["máy chủ cũ: không có cả hai", { page_by: undefined, total_profiles: undefined }],
    ["thiếu total_profiles", { page_by: "profile", total_profiles: undefined }],
    ["thiếu page_by", { page_by: undefined, total_profiles: 5 }],
    ["page_by = document", { page_by: "document", total_profiles: 5 }],
    ["total_profiles âm", { page_by: "profile", total_profiles: -1 }],
    ["total_profiles lẻ", { page_by: "profile", total_profiles: 2.5 }],
    ["total_profiles sai kiểu (chuỗi lọt qua)", { page_by: "profile", total_profiles: "5" as unknown as number }],
  ])("%s ⇒ false", (_ten, page) => {
    expect(isProfilePaged(page)).toBe(false)
  })
})

describe("queueTotalPages", () => {
  it("chế độ hồ sơ đếm theo total_profiles / page_size; chế độ giấy theo total_count / page_size; tối thiểu 1", () => {
    expect(queueTotalPages({ page_by: "profile", total_profiles: 23, total_count: 60, page_size: 10 })).toBe(3)
    expect(queueTotalPages({ page_by: "profile", total_profiles: 20, total_count: 60, page_size: 10 })).toBe(2)
    expect(queueTotalPages({ page_by: "profile", total_profiles: 0, total_count: 0, page_size: 10 })).toBe(1)
    expect(queueTotalPages({ page_by: undefined, total_profiles: undefined, total_count: 120, page_size: 50 })).toBe(3)
    // thiếu một trong hai ⇒ chế độ giấy, KHÔNG dùng total_profiles lẻ loi
    expect(queueTotalPages({ page_by: "profile", total_profiles: undefined, total_count: 120, page_size: 50 })).toBe(3)
  })
})

describe("groupByProfile — gom giấy theo hồ sơ, giữ thứ tự xuất hiện", () => {
  it("hai hồ sơ xen kẽ ⇒ hai nhóm theo thứ tự thấy đầu tiên, giấy trong nhóm giữ thứ tự", () => {
    const groups = groupByProfile([
      dong({ profile_id: 7, document_row_id: 701 }),
      dong({ profile_id: 5, document_row_id: 501 }),
      dong({ profile_id: 7, document_row_id: 702 }),
      dong({ profile_id: 5, document_row_id: 502 }),
    ])
    expect(groups.map((g) => g.profileId)).toEqual([7, 5])
    expect(groups.map((g) => g.children.map((c) => c.document_row_id))).toEqual([
      [701, 702],
      [501, 502],
    ])
  })

  it("thẻ cha lấy tiêu đề / người tư vấn / trạng thái từ dòng đầu của hồ sơ", () => {
    const [g] = groupByProfile([
      dong({
        profile_id: 5,
        document_row_id: 501,
        student_name: "Học Sinh Một",
        student_dob: "2008-03-09",
        counselor_id: 31,
        counselor_name: "Cán Bộ Tư Vấn A",
        profile_status: "reviewing",
      }),
      dong({ profile_id: 5, document_row_id: 502 }),
    ])
    expect(g.headline).toBe("Hồ sơ #5 · Học Sinh Một (09/03/2008)")
    expect(g.counselorLine).toBe("Tư vấn: Cán Bộ Tư Vấn A")
    expect(g.profileStatus).toBe("reviewing")
  })

  it("verifyGrant = quyền duyệt DUY NHẤT của các giấy con (giấy không có quyền duyệt không tính)", () => {
    const [g] = groupByProfile([
      dong({ profile_id: 5, document_row_id: 501, grant_id_by_action: { verify: 22, reject: 11 } }),
      dong({ profile_id: 5, document_row_id: 502, grant_id_by_action: { verify: null, reject: 11 } }),
      dong({ profile_id: 5, document_row_id: 503, grant_id_by_action: { verify: 22, reject: null } }),
    ])
    expect(g.verifyGrant).toBe(22)
  })

  it("không giấy nào có quyền duyệt (0 quyền) ⇒ verifyGrant = null", () => {
    const [g] = groupByProfile([
      dong({ profile_id: 5, document_row_id: 501, grant_id_by_action: { verify: null, reject: 11 } }),
      dong({ profile_id: 5, document_row_id: 502, grant_id_by_action: { verify: null, reject: null } }),
    ])
    expect(g.verifyGrant).toBeNull()
  })

  it("hai quyền duyệt KHÁC nhau trong một hồ sơ (≥ 2) ⇒ verifyGrant = null, kể cả khi quyền đứng đầu là cái đầu tiên", () => {
    const [g] = groupByProfile([
      dong({ profile_id: 5, document_row_id: 501, grant_id_by_action: { verify: 22, reject: null } }),
      dong({ profile_id: 5, document_row_id: 502, grant_id_by_action: { verify: 33, reject: null } }),
      dong({ profile_id: 5, document_row_id: 503, grant_id_by_action: { verify: 22, reject: null } }),
    ])
    expect(g.verifyGrant).toBeNull()
  })

  it("danh sách rỗng ⇒ không nhóm nào", () => {
    expect(groupByProfile([])).toEqual([])
  })
})

describe("ảnh chụp thẻ + đối chiếu xem trước (H1) + chia ba nhóm hộp", () => {
  const nhom = groupByProfile([
    dong({ profile_id: 5, document_row_id: 501, document_type_code: "cccd", document_type_name: "Căn cước công dân", row_version: 4 }),
    dong({ profile_id: 5, document_row_id: 502, document_type_code: "hoc_ba", document_type_name: "Học bạ THPT", row_version: 7 }),
    dong({ profile_id: 5, document_row_id: 503, document_type_code: "anh", document_type_name: null, row_version: 2 }),
  ])[0]
  const anh: ProfileSnapshot = snapshotOf(nhom, 22)

  const muc = (profile_id: number, document_row_id: number, expected_row_version: number, code: string | null = "cccd") => ({
    profile_id,
    document_row_id,
    document_type_code: code,
    expected_row_version,
    is_mandatory: true,
  })
  const loai = (document_row_id: number, reason_code = "not_mandatory", code: string | null = "cccd") => ({
    profile_id: 5,
    document_row_id,
    document_type_code: code,
    reason_code,
  })

  it("snapshotOf chụp mã hồ sơ, quyền, tiêu đề và từng giấy (mã dòng, phiên bản dòng, tên hiện)", () => {
    expect(anh).toEqual({
      profileId: 5,
      grantId: 22,
      headline: "Hồ sơ #5",
      docs: [
        { documentRowId: 501, rowVersion: 4, name: "Căn cước công dân" },
        { documentRowId: 502, rowVersion: 7, name: "Học bạ THPT" },
        { documentRowId: 503, rowVersion: 2, name: "anh" },
      ],
    })
  })

  it("mọi giấy khớp ĐÚNG bộ ba (hồ sơ, dòng, phiên bản) ⇒ khớp; danh sách rỗng ⇒ khớp (không có gì lạ)", () => {
    expect(previewMatchesSnapshot({ items: [muc(5, 501, 4), muc(5, 502, 7)] }, anh)).toBe(true)
    expect(previewMatchesSnapshot({ items: [] }, anh)).toBe(true)
  })

  it("giấy lạ (mã dòng không có trên thẻ) ⇒ không khớp", () => {
    expect(previewMatchesSnapshot({ items: [muc(5, 501, 4), muc(5, 999, 4)] }, anh)).toBe(false)
  })

  it("cùng mã dòng nhưng PHIÊN BẢN khác ⇒ không khớp", () => {
    expect(previewMatchesSnapshot({ items: [muc(5, 502, 8)] }, anh)).toBe(false)
  })

  it("cùng mã dòng, cùng phiên bản nhưng HỒ SƠ khác ⇒ không khớp", () => {
    expect(previewMatchesSnapshot({ items: [muc(6, 501, 4)] }, anh)).toBe(false)
  })

  it("chia ba nhóm: sẽ duyệt / không vào lô (kèm mã lý do) / không vào lần này (giấy của thẻ vắng ở cả hai)", () => {
    const d = describeProfilePreview({ items: [muc(5, 501, 4)], excluded: [loai(502, "not_mandatory", "hoc_ba")] }, anh)
    expect(d.willVerify).toEqual([{ documentRowId: 501, name: "Căn cước công dân" }])
    expect(d.excluded).toEqual([{ documentRowId: 502, name: "Học bạ THPT", reasonCode: "not_mandatory" }])
    expect(d.notThisTime).toEqual([{ documentRowId: 503, name: "anh" }])
  })

  it("giấy bị loại KHÔNG có trên ảnh chụp ⇒ tên lấy theo mã loại giấy; không có cả mã ⇒ 'giấy #mã'", () => {
    const d = describeProfilePreview({ items: [], excluded: [loai(900, "x", "bang_tot_nghiep"), loai(901, "x", null)] }, anh)
    expect(d.excluded.map((l) => l.name)).toEqual(["bang_tot_nghiep", "giấy #901"])
  })
})
