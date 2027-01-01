/**
 * Bản soạn số em theo Quyết định (hàm thuần).
 * Biến thể phá: ô trống gửi thành 0 ⇒ "ô trống không gửi"; dựng dòng từ bản soạn thay vì bản `caps` mới ⇒ "ngành người khác vừa
 * thêm" ĐỎ; nhớ số đã bỏ theo TÊN thay vì theo mã học vụ ⇒ các ca "ngành trở lại danh mục" ĐỎ; số của ngành đã rời danh mục gửi ở
 * `paper_only` ⇒ các ca "số gửi theo mã" ĐỎ; tính cả tên ngành vào phép so trùng ⇒ ca "trùng tên ngành" ĐỎ. Chuỗi thao tác dài:
 * `cap-draft.sequences.test.ts`.
 */
import { describe, expect, it } from "vitest"

import {
  addMajor,
  addPaperRow,
  addableMajors,
  buildCapsPlan,
  capDraftConflicts,
  capDraftRows,
  newCapDraft,
  paperDraftRows,
  parseCap,
  removeMajor,
  removePaperRow,
  setCapText,
  setPaperRow,
  type CapDraft,
} from "@/lib/review-sessions/cap-draft"
import { onlyDraft } from "@/lib/review-sessions/draft-id"
import { capsGia, capRowGia, majorRefGia } from "@/test/mocks/review-sessions-data"
import { capsPutBodySchema, capsSchema, type ReviewCaps } from "@/lib/zod/review-outcome"

function caps(over: Record<string, unknown> = {}): ReviewCaps {
  return capsSchema.parse(capsGia(over))
}

const paper = (label: string, count: number) => ({
  major_label: label,
  max_admissions: count,
  from_removed_major: false,
  offering_academic_info_id: null,
})

/** Dòng máy chủ trả cho số của một ngành đã rời danh mục. */
const cuaNganh = (majorId: number, label: string, count: number) => ({
  ...paper(label, count),
  from_removed_major: true,
  offering_academic_info_id: majorId,
})

/** Một dòng theo tên, một số theo mã ngành, của thân gửi. */
const gui = (major_label: string, max_admissions: number) => ({ major_label, max_admissions })
const guiMa = (offering_academic_info_id: number, max_admissions: number) => ({ offering_academic_info_id, max_admissions })

/** Thêm một dòng theo tên rồi gõ tên, số. */
function themDong(c: ReviewCaps, draft: CapDraft, label: string, count: string): CapDraft {
  const moi = addPaperRow(draft)
  const rows = paperDraftRows(c, moi)
  return setPaperRow(moi, rows[rows.length - 1], { label, count })
}

describe("parseCap", () => {
  it.each([
    ["", { kind: "empty" }],
    ["  ", { kind: "empty" }],
    ["0", { kind: "ok", value: 0 }],
    [" 12 ", { kind: "ok", value: 12 }],
    ["9999", { kind: "ok", value: 9999 }],
    ["10000", { kind: "invalid" }],
    ["-1", { kind: "invalid" }],
    ["1.5", { kind: "invalid" }],
    ["1e2", { kind: "invalid" }],
    ["ba", { kind: "invalid" }],
  ])("%j", (raw, expected) => {
    expect(parseCap(raw)).toEqual(expected)
  })
})

describe("thân gửi", () => {
  it("chưa sửa gì ⇒ gửi lại nguyên số đang lưu, đúng từng khoá", () => {
    const c = caps({ paper_only: [paper("Ngành cũ", 4)] })
    expect(buildCapsPlan(c, newCapDraft(2), 2).body).toEqual({
      version: 2,
      caps: [{ offering_academic_info_id: 41, max_admissions: 3 }],
      paper_only: [gui("Ngành cũ", 4)],
    })
  })

  it("ô trống không gửi; số 0 thì gửi", () => {
    const c = caps({ rows: [capRowGia(), capRowGia({ offering_academic_info_id: 42, max_admissions: null })] })
    const trong = setCapText(newCapDraft(2), 41, "", "<tên ngành>")
    expect(buildCapsPlan(c, trong, 2).body.caps).toEqual([])
    const khong = setCapText(trong, 42, "0", "<tên ngành>")
    expect(buildCapsPlan(c, khong, 2).body.caps).toEqual([{ offering_academic_info_id: 42, max_admissions: 0 }])
  })

  it("ô sai ⇒ không hợp lệ", () => {
    const plan = buildCapsPlan(caps(), setCapText(newCapDraft(2), 41, "3a", "<tên ngành>"), 2)
    expect(plan.invalidMajorIds).toEqual([41])
    expect(plan.valid).toBe(false)
  })

  it("thêm ngành: ngành đã thêm rời danh sách chọn; gỡ thì trở lại", () => {
    const c = caps()
    const them = addMajor(newCapDraft(2), 57)
    expect(addableMajors(c, them)).toEqual([])
    expect(capDraftRows(c, them).map((r) => [r.major.offering_academic_info_id, r.removable])).toEqual([
      [41, false],
      [57, true],
    ])
    expect(addableMajors(c, removeMajor(them, 57)).map((m) => m.offering_academic_info_id)).toEqual([57])
  })

  it("ngành người khác vừa thêm hiện ra và được gửi lại, ô đã gõ giữ nguyên", () => {
    const draft = setCapText(newCapDraft(2), 41, "5", "<tên ngành>")
    const moi = caps({
      session_version: 3,
      rows: [capRowGia(), capRowGia({ offering_academic_info_id: 60, max_admissions: 7 })],
    })
    expect(buildCapsPlan(moi, draft, 3).body.caps).toEqual([
      { offering_academic_info_id: 41, max_admissions: 5 },
      { offering_academic_info_id: 60, max_admissions: 7 },
    ])
  })

  it("dòng theo tên người khác vừa thêm không bị xoá, dòng đã xoá không sống lại", () => {
    const cu = caps({ paper_only: [paper("A", 1), paper("B", 2)] })
    const draft = removePaperRow(newCapDraft(2), paperDraftRows(cu, newCapDraft(2))[0])
    const moi = caps({ paper_only: [paper("A", 1), paper("B", 2), paper("C", 3)] })
    expect(buildCapsPlan(moi, draft, 3).body.paper_only).toEqual([
      gui("B", 2),
      gui("C", 3),
    ])
  })

  it("500 ngành đang lưu số, một ngành rời danh mục, thêm số cho một ngành nữa ⇒ gửi được đủ 501 số", () => {
    const rows = Array.from({ length: 499 }, (_, i) => capRowGia({ offering_academic_info_id: i + 1 }))
    const other_majors = [majorRefGia({ offering_academic_info_id: 501 })]
    const c = caps({ rows, other_majors, paper_only: [cuaNganh(500, "Ngành đã xoá", 3)] })
    const { body, valid } = buildCapsPlan(c, setCapText(addMajor(newCapDraft(2), 501), 501, "7", "<tên ngành>"), 2)
    expect([valid, body.caps.length, body.caps.at(-2), body.caps.at(-1)]).toEqual([true, 501, guiMa(500, 3), guiMa(501, 7)])
    expect(capsPutBodySchema.safeParse(body).success).toBe(true)
  })

  it("dòng theo tên: thiếu tên, thiếu số, trùng tên đều báo; dòng trống hẳn thì bỏ qua", () => {
    const c = caps({ paper_only: [paper("Ngành  Cũ", 1)] })
    expect(buildCapsPlan(c, addPaperRow(newCapDraft(2)), 2).valid).toBe(true)
    expect(buildCapsPlan(c, themDong(c, newCapDraft(2), "", "2"), 2).paperErrors).toEqual({ "moi:1": "label_missing" })
    expect(buildCapsPlan(c, themDong(c, newCapDraft(2), "Khác", ""), 2).paperErrors).toEqual({ "moi:1": "count_missing" })
    expect(buildCapsPlan(c, themDong(c, newCapDraft(2), " ngành cũ ", "2"), 2).paperErrors).toEqual({
      "luu:Ngành  Cũ": "duplicate",
      "moi:1": "duplicate",
    })
  })
})

describe("hai học vụ cùng tên cùng rời danh mục", () => {
  const trung = () => caps({ rows: [], paper_only: [cuaNganh(44, "Dược", 2), cuaNganh(43, "Dược", 1)] })

  it("tên ngành không được gửi nên không tính là trùng; mỗi số gửi theo mã, sắp theo mã", () => {
    const plan = buildCapsPlan(trung(), newCapDraft(2), 2)
    expect([plan.valid, plan.paperErrors]).toEqual([true, {}])
    expect(plan.body).toEqual({ version: 2, caps: [guiMa(43, 1), guiMa(44, 2)], paper_only: [] })
  })

  it("xoá một dòng ⇒ dòng kia còn", () => {
    const c = trung()
    const draft = removePaperRow(newCapDraft(2), paperDraftRows(c, newCapDraft(2))[0])
    expect(buildCapsPlan(c, draft, 2).body).toEqual({ version: 2, caps: [guiMa(43, 1)], paper_only: [] })
    expect(capDraftConflicts(c, draft)).toEqual([{ id: "nganh:44", target: "Dược", mine: null, saved: 2 }])
  })
})

describe("so với bản vừa lưu", () => {
  it("chỉ nêu chỗ đã sửa mà khác", () => {
    const c = caps({ rows: [capRowGia(), capRowGia({ offering_academic_info_id: 42, max_admissions: 8 })] })
    const draft = setCapText(setCapText(newCapDraft(2), 41, "3", "<tên ngành>"), 42, "9", "<tên ngành>")
    expect(capDraftConflicts(c, draft)).toEqual([
      { id: "nganh:42", target: expect.objectContaining({ offering_academic_info_id: 42 }), mine: "9", saved: 8 },
    ])
    expect(majorRefGia().offering_academic_info_id).toBe(41)
  })

  it("dòng theo tên mới thêm cũng được nêu; dòng chưa có tên thì không", () => {
    const c = caps({ paper_only: [paper("Điều dưỡng", 5)] })
    const draft = addPaperRow(themDong(c, newCapDraft(2), "Dược cũ", "4"))
    expect(capDraftConflicts(c, draft)).toEqual([{ id: "dong:moi:1", target: "Dược cũ", mine: "Dược cũ: 4", saved: null }])
  })

  it("xoá một dòng rồi thêm lại đúng tên ấy ⇒ một dòng, đặt cạnh số đang lưu; cùng số thì không nêu", () => {
    const c = caps({ paper_only: [paper("Điều dưỡng", 5)] })
    const xoa = removePaperRow(newCapDraft(2), paperDraftRows(c, newCapDraft(2))[0])
    expect(capDraftConflicts(c, xoa)).toEqual([{ id: "ten:Điều dưỡng", target: "Điều dưỡng", mine: null, saved: 5 }])
    expect(capDraftConflicts(c, themDong(c, xoa, "điều dưỡng", "4"))).toEqual([
      { id: "dong:moi:1", target: "điều dưỡng", mine: "điều dưỡng: 4", saved: 5 },
    ])
    expect(capDraftConflicts(c, themDong(c, xoa, "Điều dưỡng", "5"))).toEqual([])
  })
})

describe("số vừa gõ khi ngành rời danh mục", () => {
  const TEN = "Dược (Cao đẳng)"
  const goBay = () => setCapText(newCapDraft(2), 41, "7", TEN)
  /** Đã lưu số 5 rồi ngành rời danh mục: máy chủ chuyển sang phần "ngành khác trên giấy", kèm học vụ gốc. */
  const daLuu = () => caps({ rows: [], other_majors: [], paper_only: [cuaNganh(41, TEN, 5)] })
  /** Chưa từng lưu số: ngành không còn ở đâu cả. */
  const chuaLuu = (paper_only: unknown[] = []) => caps({ rows: [], other_majors: [], paper_only })
  /** Hai trạng thái, kèm số đang lưu. */
  const HAI: [string, () => ReviewCaps, number | null][] = [["đã lưu", daLuu, 5], ["chưa lưu", chuaLuu, null]]
  const dong = (c: ReviewCaps, d: CapDraft) => paperDraftRows(c, d).map((r) => [r.label, r.count, r.source])
  const nganh = (saved: boolean) => ({ kind: "major", majorId: 41, saved })

  it.each(HAI)("%s: số đã gõ hiện ở dòng mang tên ngành, số gửi theo mã, và vào bảng so", (_ten, lam, saved) => {
    expect(dong(lam(), goBay())).toEqual([[TEN, "7", nganh(saved !== null)]])
    expect(buildCapsPlan(lam(), goBay(), 2).body).toEqual({ version: 2, caps: [guiMa(41, 7)], paper_only: [] })
    expect(capDraftConflicts(lam(), goBay())).toEqual([{ id: "nganh:41", target: TEN, mine: "7", saved }])
  })

  it("chưa sửa gì ⇒ số đang lưu của ngành cũng gửi lại theo mã", () => {
    expect(buildCapsPlan(daLuu(), newCapDraft(2), 2).body).toEqual({ version: 2, caps: [guiMa(41, 5)], paper_only: [] })
  })

  it("dòng ghi theo tên trùng tên ngành ⇒ không báo trùng, hai số riêng", () => {
    const plan = buildCapsPlan(chuaLuu([paper(TEN, 1)]), goBay(), 2)
    expect(plan.paperErrors).toEqual({})
    expect(plan.body).toEqual({ version: 2, caps: [guiMa(41, 7)], paper_only: [gui(TEN, 1)] })
  })

  it.each(HAI)("%s: sửa được số, bỏ được dòng, không đổi được tên; dòng giữ nguyên khoá", (_ten, lam, saved) => {
    const c = lam()
    const dau = paperDraftRows(c, goBay())[0]
    const sua = setPaperRow(goBay(), dau, { count: "8", label: "Dược cũ" })
    expect(dong(c, sua)).toEqual([[TEN, "8", nganh(saved !== null)]])
    expect(paperDraftRows(c, sua)[0].id).toBe(dau.id)
    expect(buildCapsPlan(c, sua, 2).body).toEqual({ version: 2, caps: [guiMa(41, 8)], paper_only: [] })
    const xoa = removePaperRow(sua, paperDraftRows(c, sua)[0])
    expect(dong(c, xoa)).toEqual([])
    expect(buildCapsPlan(c, xoa, 2).body).toEqual({ version: 2, caps: [], paper_only: [] })
  })

  it("bỏ dòng của ngành rồi ghi lại theo tên ⇒ số chỉ còn ở dòng theo tên", () => {
    const c = daLuu()
    const draft = themDong(c, removePaperRow(goBay(), paperDraftRows(c, goBay())[0]), TEN, "7")
    expect(buildCapsPlan(c, draft, 2).body).toEqual({ version: 2, caps: [], paper_only: [gui(TEN, 7)] })
    expect(capDraftConflicts(c, draft)).toEqual([
      { id: "nganh:41", target: TEN, mine: null, saved: 5 },
      { id: "dong:moi:1", target: TEN, mine: `${TEN}: 7`, saved: null },
    ])
  })

  it.each([
    ["", "count_missing"],
    ["3a", "count_invalid"],
  ])("số ở dòng của ngành là %j ⇒ dòng còn nguyên, báo lỗi ở dòng, chưa gửi được; gõ số khác thì được", (count, loi) => {
    const sai = setPaperRow(newCapDraft(2), paperDraftRows(daLuu(), newCapDraft(2))[0], { count })
    expect(dong(daLuu(), sai)).toEqual([[TEN, count, nganh(true)]])
    const plan = buildCapsPlan(daLuu(), sai, 2)
    expect([plan.valid, plan.paperErrors]).toEqual([false, { "bo:41": loi }])
    const lai = setPaperRow(sai, paperDraftRows(daLuu(), sai)[0], { count: "9" })
    expect(buildCapsPlan(daLuu(), lai, 2).body.caps).toEqual([guiMa(41, 9)])
  })
})

describe("ngành rời danh mục rồi trở lại trong lúc đang soạn", () => {
  const TEN = "Dược (Cao đẳng)"
  /** Máy chủ đang lưu số 5 cho ngành 41: lúc ngành còn trong danh mục, và lúc ngành đã rời danh mục. */
  const conNganh = () => caps({ rows: [capRowGia({ max_admissions: 5 })], paper_only: [] })
  const matNganh = () => caps({ rows: [], paper_only: [cuaNganh(41, TEN, 5)] })
  const dongDau = (draft: CapDraft) => paperDraftRows(matNganh(), draft)[0]
  const o41 = (c: ReviewCaps, d: CapDraft) => capDraftRows(c, d).find((r) => r.major.offering_academic_info_id === 41)?.text
  const nganh41 = expect.objectContaining({ offering_academic_info_id: 41 })

  it("xoá dòng của ngành ⇒ ngành trở lại thì ô vẫn trống, không gửi lại số 5, và bảng so nêu ra", () => {
    const draft = removePaperRow(newCapDraft(2), dongDau(newCapDraft(2)))
    expect(capDraftConflicts(matNganh(), draft)).toEqual([{ id: "nganh:41", target: TEN, mine: null, saved: 5 }])
    expect(o41(conNganh(), draft)).toBe("")
    expect(buildCapsPlan(conNganh(), draft, 2).body).toEqual({ version: 2, caps: [], paper_only: [] })
    expect(capDraftConflicts(conNganh(), draft)).toEqual([{ id: "nganh:41", target: nganh41, mine: "", saved: 5 }])
  })

  it("xoá trống ô của ngành ⇒ ngành rời danh mục thì không hiện lại dòng mang số 5, và bảng so nêu ra", () => {
    const draft = setCapText(newCapDraft(2), 41, "", TEN)
    expect(paperDraftRows(matNganh(), draft)).toEqual([])
    expect(buildCapsPlan(matNganh(), draft, 2).body).toEqual({ version: 2, caps: [], paper_only: [] })
    expect(capDraftConflicts(matNganh(), draft)).toEqual([{ id: "nganh:41", target: TEN, mine: null, saved: 5 }])
  })

  it("sửa số ở dòng ⇒ ngành trở lại thì số mới nằm ở ô của ngành", () => {
    const draft = setPaperRow(newCapDraft(2), dongDau(newCapDraft(2)), { count: "8" })
    expect(o41(conNganh(), draft)).toBe("8")
    expect(paperDraftRows(conNganh(), draft)).toEqual([])
    expect(buildCapsPlan(conNganh(), draft, 2).body.caps).toEqual([{ offering_academic_info_id: 41, max_admissions: 8 }])
  })

  it("bỏ dòng của ngành, ngành trở lại danh mục rồi được thêm lại ⇒ không còn bị coi là đã bỏ", () => {
    const draft = addMajor(removePaperRow(newCapDraft(2), dongDau(newCapDraft(2))), 41)
    const chuaCoSo = caps({ rows: [], other_majors: [majorRefGia()], paper_only: [] })
    const go = setCapText(draft, 41, "7", TEN)
    expect(buildCapsPlan(chuaCoSo, go, 2).body.caps).toEqual([{ offering_academic_info_id: 41, max_admissions: 7 }])
    expect(capDraftConflicts(chuaCoSo, go)).toEqual([{ id: "nganh:41", target: nganh41, mine: "7", saved: null }])
    // Người khác vừa lưu số cho ngành ấy, mình chưa gõ gì ⇒ số của họ hiện ra và được gửi lại nguyên.
    const moi = caps({ rows: [capRowGia({ max_admissions: 9 })], paper_only: [] })
    expect(o41(moi, draft)).toBe("9")
    expect(buildCapsPlan(moi, draft, 3).body.caps).toEqual([{ offering_academic_info_id: 41, max_admissions: 9 }])
    expect(capDraftConflicts(moi, draft)).toEqual([])
  })

  it("gỡ ngành thêm tay ⇒ quên hẳn, số người khác vừa lưu cho ngành ấy giữ nguyên", () => {
    const draft = removeMajor(setCapText(addMajor(newCapDraft(2), 57), 57, "4", TEN), 57)
    const moi = caps({ rows: [capRowGia(), capRowGia({ offering_academic_info_id: 57, max_admissions: 9 })], other_majors: [] })
    expect(buildCapsPlan(moi, draft, 3).body.caps).toEqual([
      { offering_academic_info_id: 41, max_admissions: 3 },
      { offering_academic_info_id: 57, max_admissions: 9 },
    ])
  })
})

describe("mã bản soạn", () => {
  it("mỗi bản soạn một mã; lời gọi lại mang mã cũ không đụng bản soạn khác", () => {
    const cu = newCapDraft(2)
    const moi = newCapDraft(2)
    expect(moi.draftId).not.toBe(cu.draftId)
    const xoa = onlyDraft<CapDraft>(cu.draftId, () => null)
    expect(xoa(cu)).toBeNull()
    expect(xoa(moi)).toBe(moi)
    expect(xoa(null)).toBeNull()
  })
})
