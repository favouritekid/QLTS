/**
 * Bản soạn số em theo Quyết định (hàm thuần).
 * Biến thể phá: ô trống gửi thành 0 ⇒ "ô trống không gửi"; dựng dòng từ bản soạn thay vì bản `caps` mới ⇒ "ngành người khác vừa
 * thêm" ĐỎ; nhớ số đã bỏ theo TÊN thay vì theo mã học vụ ⇒ các ca "ngành trở lại danh mục" ĐỎ; sửa số mà cố định luôn tên ⇒ ca "lượt tải
 * sau có dòng trùng tên" ĐỎ. Chuỗi thao tác dài: `cap-draft.sequences.test.ts`.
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
import { CAP_LABEL_MAX_LENGTH, capsSchema, type ReviewCaps } from "@/lib/zod/review-outcome"

function caps(over: Record<string, unknown> = {}): ReviewCaps {
  return capsSchema.parse(capsGia(over))
}

const paper = (label: string, count: number) => ({
  major_label: label,
  max_admissions: count,
  from_removed_major: false,
  offering_academic_info_id: null,
})

/** Một dòng theo tên của thân gửi. `majorId`: ngành mà số thuộc về; `null` = dòng chỉ ghi theo tên. */
const gui = (major_label: string, max_admissions: number, majorId: number | null = null) => ({
  major_label,
  max_admissions,
  offering_academic_info_id: majorId,
})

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

describe("hai học vụ cùng tên cùng không còn hợp lệ", () => {
  const cuaNganh = (majorId: number, label: string, count: number) => ({
    ...paper(label, count),
    from_removed_major: true,
    offering_academic_info_id: majorId,
  })
  const trung = () => caps({ paper_only: [cuaNganh(43, "Dược", 1), cuaNganh(44, "Dược", 2)] })

  it("tên do phần mềm điền không trùng nhau ⇒ lưu được ngay", () => {
    const plan = buildCapsPlan(trung(), newCapDraft(2), 2)
    expect(plan.paperErrors).toEqual({})
    expect(plan.body.paper_only).toEqual([
      gui("Dược", 1, 43),
      gui("Dược (2)", 2, 44),
    ])
  })

  it("sửa tên một dòng ⇒ dòng kia giữ nguyên, gửi đủ hai số", () => {
    const c = trung()
    const draft = setPaperRow(newCapDraft(2), paperDraftRows(c, newCapDraft(2))[1], { label: "Dược liên thông" })
    expect(buildCapsPlan(c, draft, 2).body.paper_only).toEqual([
      gui("Dược", 1, 43),
      gui("Dược liên thông", 2),
    ])
    expect(capDraftConflicts(c, draft)).toEqual([expect.objectContaining({ target: "Dược", mine: "Dược liên thông: 2", saved: 2 })])
  })

  it("xoá một dòng ⇒ dòng kia còn", () => {
    const c = trung()
    const draft = removePaperRow(newCapDraft(2), paperDraftRows(c, newCapDraft(2))[1])
    expect(buildCapsPlan(c, draft, 2).body.paper_only).toEqual([gui("Dược", 1, 43)])
    expect(capDraftConflicts(c, draft)).toEqual([expect.objectContaining({ id: "nganh:44", target: "Dược", mine: null, saved: 2 })])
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

describe("số vừa gõ khi ngành bị xoá khỏi danh mục", () => {
  const TEN = "Dược (Cao đẳng)"
  const goBay = () => setCapText(newCapDraft(2), 41, "7", TEN)
  const tuNganh = (label: string, count: number) => ({
    ...paper(label, count),
    from_removed_major: true,
    offering_academic_info_id: 41,
  })
  /** Đã lưu số 5 rồi ngành bị xoá: máy chủ chuyển sang dòng theo tên, kèm học vụ gốc. */
  const daLuu = () => caps({ rows: [], other_majors: [], paper_only: [tuNganh(TEN, 5)] })
  /** Chưa từng lưu số: ngành không còn ở đâu cả. */
  const chuaLuu = (paper_only: unknown[] = []) => caps({ rows: [], other_majors: [], paper_only })
  const dong = (c: ReviewCaps, d: CapDraft) => paperDraftRows(c, d).map((r) => [r.label, r.count, r.fromRemovedMajor])

  it("đã lưu số: chữ đã gõ hiện ở chính dòng ấy, gửi đi và vào bảng so (của tôi 7, đang lưu 5)", () => {
    expect(dong(daLuu(), goBay())).toEqual([[TEN, "7", true]])
    expect(buildCapsPlan(daLuu(), goBay(), 2).body).toEqual({
      version: 2,
      caps: [],
      paper_only: [gui(TEN, 7, 41)],
    })
    expect(capDraftConflicts(daLuu(), goBay())).toEqual([
      { id: "nganh:41", target: TEN, mine: `${TEN}: 7`, saved: 5 },
    ])
  })

  it("chưa từng lưu: dựng dòng theo tên đã giữ, gửi đi và vào bảng so", () => {
    expect(dong(chuaLuu(), goBay())).toEqual([[TEN, "7", true]])
    expect(buildCapsPlan(chuaLuu(), goBay(), 2).body.paper_only).toEqual([gui(TEN, 7, 41)])
    expect(capDraftConflicts(chuaLuu(), goBay())).toEqual([{ id: "nganh:41", target: TEN, mine: `${TEN}: 7`, saved: null }])
  })

  it("trùng tên dòng đang có ⇒ thêm số thứ tự, không tự gây lỗi trùng", () => {
    const c = chuaLuu([paper(TEN, 1), paper(`${TEN} (2)`, 2)])
    const plan = buildCapsPlan(c, goBay(), 2)
    expect(plan.paperErrors).toEqual({})
    expect(plan.body.paper_only).toEqual([
      gui(TEN, 1),
      gui(`${TEN} (2)`, 2),
      gui(`${TEN} (3)`, 7, 41),
    ])
  })

  it("người dùng tự gõ trùng ⇒ vẫn báo trùng tên", () => {
    const c = chuaLuu([paper("Khác", 1)])
    const d = setPaperRow(goBay(), paperDraftRows(c, goBay())[1], { label: "khác" })
    expect(buildCapsPlan(c, d, 2).paperErrors).toEqual({ "luu:Khác": "duplicate", "bo:41": "duplicate" })
  })

  it.each([
    ["đã lưu", daLuu],
    ["chưa lưu", chuaLuu],
  ])("%s: sửa số, đổi tên, xoá đều được; dòng ở nguyên chỗ, nguyên khoá trong lúc gõ", (_ten, lam) => {
    const c = lam()
    const dau = paperDraftRows(c, goBay())[0]
    const sua = setPaperRow(goBay(), dau, { count: "8" })
    const doi = setPaperRow(sua, paperDraftRows(c, sua)[0], { label: "Dược cũ" })
    expect(dong(c, doi)).toEqual([["Dược cũ", "8", true]])
    expect([paperDraftRows(c, sua)[0].id, paperDraftRows(c, doi)[0].id]).toEqual([dau.id, dau.id])
    expect(buildCapsPlan(c, doi, 2).body.paper_only).toEqual([gui("Dược cũ", 8)])
    const xoa = removePaperRow(doi, paperDraftRows(c, doi)[0])
    expect(dong(c, xoa)).toEqual([])
    expect(buildCapsPlan(c, xoa, 2).body.paper_only).toEqual([])
  })

  it("xoá hết số ở dòng để gõ số khác ⇒ dòng còn nguyên, báo thiếu số", () => {
    const trong = setPaperRow(newCapDraft(2), paperDraftRows(daLuu(), newCapDraft(2))[0], { count: "" })
    expect(dong(daLuu(), trong)).toEqual([[TEN, "", true]])
    expect(Object.values(buildCapsPlan(daLuu(), trong, 2).paperErrors)).toEqual(["count_missing"])
    const lai = setPaperRow(trong, paperDraftRows(daLuu(), trong)[0], { count: "9" })
    expect(buildCapsPlan(daLuu(), lai, 2).body.paper_only).toEqual([gui(TEN, 9, 41)])
  })

  it.each([
    ["đã lưu", daLuu, (c: ReviewCaps) => caps({ rows: [], other_majors: [], paper_only: [paper(TEN, 1), ...c.paper_only] }), 5],
    ["chưa lưu", chuaLuu, () => chuaLuu([paper(TEN, 1)]), null],
  ])("%s: chỉ sửa số, lượt tải sau có dòng trùng tên ⇒ tên do phần mềm điền được đánh số, vẫn lưu được", (_ten, lam, sau, saved) => {
    const c = lam()
    const draft = setPaperRow(goBay(), paperDraftRows(c, goBay())[0], { count: "8" })
    const moi = sau(c)
    const plan = buildCapsPlan(moi, draft, 2)
    expect(plan.paperErrors).toEqual({})
    expect(plan.body.paper_only).toEqual([
      gui(TEN, 1),
      gui(`${TEN} (2)`, 8, 41),
    ])
    expect(capDraftConflicts(moi, draft)).toEqual([
      { id: "nganh:41", target: `${TEN} (2)`, mine: `${TEN} (2): 8`, saved },
    ])
  })

  it("tên dài: đánh số vẫn trong 255 ký tự máy chủ nhận", () => {
    const dai = "ạ".repeat(CAP_LABEL_MAX_LENGTH)
    const c = chuaLuu([paper(dai, 1)])
    const plan = buildCapsPlan(c, setCapText(newCapDraft(2), 41, "7", `${dai} dài hơn`), 2)
    expect(plan.paperErrors).toEqual({})
    expect(plan.body.paper_only[1].major_label).toBe(`${"ạ".repeat(CAP_LABEL_MAX_LENGTH - 4)} (2)`)
  })
})

describe("ngành bị xoá khỏi danh mục rồi được khôi phục trong lúc đang soạn", () => {
  const TEN = "Dược (Cao đẳng)"
  /** Máy chủ đang lưu số 5 cho ngành 41: lúc ngành còn trong danh mục, và lúc ngành đã bị xoá. */
  const conNganh = () => caps({ rows: [capRowGia({ max_admissions: 5 })], paper_only: [] })
  const matNganh = () =>
    caps({ rows: [], paper_only: [{ ...paper(TEN, 5), from_removed_major: true, offering_academic_info_id: 41 }] })
  const dongDau = (draft: CapDraft) => paperDraftRows(matNganh(), draft)[0]
  const o41 = (c: ReviewCaps, d: CapDraft) => capDraftRows(c, d).find((r) => r.major.offering_academic_info_id === 41)?.text
  const nganh41 = expect.objectContaining({ offering_academic_info_id: 41 })
  const doiTen = (d: CapDraft, tu: string, label: string) =>
    setPaperRow(d, paperDraftRows(matNganh(), d).find((r) => r.label === tu)!, { label })

  it("xoá dòng của ngành ⇒ ngành trở lại thì ô vẫn trống, không gửi lại số 5, và bảng so nêu ra", () => {
    const draft = removePaperRow(newCapDraft(2), dongDau(newCapDraft(2)))
    expect(capDraftConflicts(matNganh(), draft)).toEqual([{ id: "nganh:41", target: TEN, mine: null, saved: 5 }])
    expect(o41(conNganh(), draft)).toBe("")
    expect(buildCapsPlan(conNganh(), draft, 2).body).toEqual({ version: 2, caps: [], paper_only: [] })
    expect(capDraftConflicts(conNganh(), draft)).toEqual([{ id: "nganh:41", target: nganh41, mine: "", saved: 5 }])
  })

  it("xoá trống ô của ngành ⇒ ngành bị xoá thì không hiện lại dòng mang số 5, và bảng so nêu ra", () => {
    const draft = setCapText(newCapDraft(2), 41, "", TEN)
    expect(paperDraftRows(matNganh(), draft)).toEqual([])
    expect(buildCapsPlan(matNganh(), draft, 2).body.paper_only).toEqual([])
    expect(capDraftConflicts(matNganh(), draft)).toEqual([{ id: "nganh:41", target: TEN, mine: null, saved: 5 }])
  })

  it("sửa số ở dòng ⇒ ngành trở lại thì số mới nằm ở ô của ngành", () => {
    const draft = setPaperRow(newCapDraft(2), dongDau(newCapDraft(2)), { count: "8" })
    expect(o41(conNganh(), draft)).toBe("8")
    expect(paperDraftRows(conNganh(), draft)).toEqual([])
    expect(buildCapsPlan(conNganh(), draft, 2).body.caps).toEqual([{ offering_academic_info_id: 41, max_admissions: 8 }])
  })

  it("đổi tên dòng ⇒ ngành trở lại thì số chỉ nằm ở dòng đã đổi tên, không tính hai lần", () => {
    const draft = setPaperRow(newCapDraft(2), dongDau(newCapDraft(2)), { label: "Dược cũ" })
    expect(buildCapsPlan(conNganh(), draft, 2).body).toEqual({
      version: 2,
      caps: [],
      paper_only: [gui("Dược cũ", 5)],
    })
    expect(paperDraftRows(conNganh(), draft)[0].fromRemovedMajor).toBe(false)
    expect(capDraftConflicts(conNganh(), draft)).toEqual([{ id: "nganh:41", target: nganh41, mine: "Dược cũ: 5", saved: 5 }])
    expect(capDraftConflicts(matNganh(), draft)).toEqual([{ id: "nganh:41", target: TEN, mine: "Dược cũ: 5", saved: 5 }])
  })

  it.each([
    ["đúng tên cũ", TEN],
    ["thừa khoảng trắng, khác chữ hoa", ` ${TEN.toLocaleUpperCase("vi")}  `],
  ])("đổi tên dòng rồi gõ lại (%s) ⇒ số lại là của ngành, bảng so không nêu gì", (_ten, lai) => {
    const doi = setPaperRow(newCapDraft(2), dongDau(newCapDraft(2)), { label: "Dược cũ" })
    const draft = setPaperRow(doi, dongDau(doi), { label: lai })
    expect(dongDau(draft).id).toBe(dongDau(newCapDraft(2)).id)
    expect(buildCapsPlan(matNganh(), draft, 2).body.paper_only.map((p) => [p.max_admissions, p.offering_academic_info_id])).toEqual([[5, 41]])
    expect(capDraftConflicts(matNganh(), draft)).toEqual([])
    const so = setPaperRow(draft, dongDau(draft), { count: "6" })
    expect(capDraftConflicts(matNganh(), so)).toEqual([expect.objectContaining({ id: "nganh:41", saved: 5 })])
  })

  it("đã nhập số khác cho ngành thì dòng gõ lại tên cũ không giành lại mã; mỗi ngành chỉ một dòng mang mã", () => {
    const doi = setPaperRow(newCapDraft(2), dongDau(newCapDraft(2)), { label: "Dược cũ" })
    const nhap = setCapText(doi, 41, "6", TEN)
    const lai = setPaperRow(nhap, paperDraftRows(conNganh(), nhap)[0], { label: TEN })
    expect(buildCapsPlan(conNganh(), lai, 2).body).toEqual({
      version: 2,
      caps: [{ offering_academic_info_id: 41, max_admissions: 6 }],
      paper_only: [gui(TEN, 5)],
    })
    // Ngành lại bị xoá: số 6 thành dòng thứ hai của ngành, đổi tên rồi cũng gõ lại tên cũ.
    const hai = doiTen(doiTen(lai, `${TEN} (2)`, "Tên khác"), "Tên khác", `${TEN} (2)`)
    expect(buildCapsPlan(matNganh(), hai, 2).body.paper_only).toEqual([gui(TEN, 5, 41), gui(`${TEN} (2)`, 6)])
  })

  it("đổi tên dòng rồi gõ lại ở ô của ngành ⇒ gửi hai số thì bảng so nêu cả hai", () => {
    const doi = setPaperRow(newCapDraft(2), dongDau(newCapDraft(2)), { label: "Dược cũ" })
    const draft = setCapText(doi, 41, "6", TEN)
    expect(buildCapsPlan(conNganh(), draft, 2).body).toEqual({
      version: 2,
      caps: [{ offering_academic_info_id: 41, max_admissions: 6 }],
      paper_only: [gui("Dược cũ", 5)],
    })
    const rieng = { id: "dong:bo:41", target: "Dược cũ", mine: "Dược cũ: 5", saved: null }
    expect(capDraftConflicts(conNganh(), draft)).toEqual([{ id: "nganh:41", target: nganh41, mine: "6", saved: 5 }, rieng])
    // Gõ đúng số đang lưu: ô của ngành không khác gì, nhưng dòng kia vẫn là số gửi thêm.
    expect(capDraftConflicts(conNganh(), setCapText(doi, 41, "5", TEN))).toEqual([rieng])
  })

  it("đổi tên, gõ lại ở ô rồi ngành lại bị xoá ⇒ hai dòng, khoá không trùng nhau", () => {
    const doi = setPaperRow(newCapDraft(2), dongDau(newCapDraft(2)), { label: "Dược cũ" })
    const draft = setCapText(doi, 41, "6", TEN)
    const rows = paperDraftRows(matNganh(), draft)
    expect(rows.map((r) => [r.label, r.count])).toEqual([
      ["Dược cũ", "5"],
      [TEN, "6"],
    ])
    expect(new Set(rows.map((r) => r.id)).size).toBe(2)
  })

  /** Ngành 41 tách thành hai dòng: "Dược cũ" mang số 5 đang lưu, "Tên khác" mang số 6 gõ sau. */
  const haiDong = () => {
    const doi = setPaperRow(newCapDraft(2), dongDau(newCapDraft(2)), { label: "Dược cũ" })
    const nhap = setCapText(doi, 41, "6", TEN)
    return doiTen(nhap, TEN, "Tên khác")
  }

  it("ngành tách thành hai dòng, dòng đầu trở về đúng tên và số cũ ⇒ bảng so vẫn nêu cả hai dòng", () => {
    const draft = doiTen(haiDong(), "Dược cũ", TEN)
    expect(buildCapsPlan(matNganh(), draft, 2).body.paper_only).toEqual([gui(TEN, 5, 41), gui("Tên khác", 6)])
    expect(capDraftConflicts(matNganh(), draft)).toEqual([
      { id: "nganh:41", target: TEN, mine: `${TEN}: 5; Tên khác: 6`, saved: 5 },
    ])
  })

  it("ngành tách thành hai dòng, dòng sau gõ lại đúng tên cũ ⇒ số ở dòng ấy là của ngành", () => {
    const draft = doiTen(haiDong(), "Tên khác", TEN)
    expect(buildCapsPlan(matNganh(), draft, 2).body.paper_only).toEqual([gui("Dược cũ", 5), gui(TEN, 6, 41)])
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
