/**
 * Bản soạn số em theo Quyết định (hàm thuần).
 * Biến thể phá: ô trống gửi thành 0 ⇒ "ô trống không gửi"; dựng dòng từ bản soạn thay vì bản `caps` mới ⇒ "ngành người khác vừa
 * thêm" ĐỎ.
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
import { capsGia, capRowGia, majorRefGia } from "@/test/mocks/review-sessions-data"
import { capsSchema, type ReviewCaps } from "@/lib/zod/review-outcome"

function caps(over: Record<string, unknown> = {}): ReviewCaps {
  return capsSchema.parse(capsGia(over))
}

const paper = (label: string, count: number) => ({ major_label: label, max_admissions: count, from_removed_major: false })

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
      paper_only: [{ major_label: "Ngành cũ", max_admissions: 4 }],
    })
  })

  it("ô trống không gửi; số 0 thì gửi", () => {
    const c = caps({ rows: [capRowGia(), capRowGia({ offering_academic_info_id: 42, max_admissions: null })] })
    const trong = setCapText(newCapDraft(2), 41, "")
    expect(buildCapsPlan(c, trong, 2).body.caps).toEqual([])
    const khong = setCapText(trong, 42, "0")
    expect(buildCapsPlan(c, khong, 2).body.caps).toEqual([{ offering_academic_info_id: 42, max_admissions: 0 }])
  })

  it("ô sai ⇒ không hợp lệ", () => {
    const plan = buildCapsPlan(caps(), setCapText(newCapDraft(2), 41, "3a"), 2)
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
    const draft = setCapText(newCapDraft(2), 41, "5")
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
      { major_label: "B", max_admissions: 2 },
      { major_label: "C", max_admissions: 3 },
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

describe("hai dòng theo tên trùng nhau (hai học vụ cùng tên cùng không còn hợp lệ)", () => {
  const trung = () => caps({ paper_only: [{ ...paper("Dược", 1), from_removed_major: true }, { ...paper("Dược", 2), from_removed_major: true }] })

  it("sửa tên một dòng ⇒ dòng kia giữ nguyên, gửi đủ hai số", () => {
    const c = trung()
    expect(buildCapsPlan(c, newCapDraft(2), 2).valid).toBe(false)
    const draft = setPaperRow(newCapDraft(2), paperDraftRows(c, newCapDraft(2))[1], { label: "Dược liên thông" })
    expect(buildCapsPlan(c, draft, 2).body.paper_only).toEqual([
      { major_label: "Dược", max_admissions: 1 },
      { major_label: "Dược liên thông", max_admissions: 2 },
    ])
    expect(capDraftConflicts(c, draft)).toEqual([expect.objectContaining({ target: "Dược", mine: "Dược liên thông: 2", saved: 2 })])
  })

  it("xoá một dòng ⇒ dòng kia còn", () => {
    const c = trung()
    const draft = removePaperRow(newCapDraft(2), paperDraftRows(c, newCapDraft(2))[1])
    expect(buildCapsPlan(c, draft, 2).body.paper_only).toEqual([{ major_label: "Dược", max_admissions: 1 }])
    expect(capDraftConflicts(c, draft)).toEqual([expect.objectContaining({ target: "Dược", mine: null, saved: 2 })])
  })
})

describe("so với bản vừa lưu", () => {
  it("chỉ nêu chỗ đã sửa mà khác", () => {
    const c = caps({ rows: [capRowGia(), capRowGia({ offering_academic_info_id: 42, max_admissions: 8 })] })
    const draft = setCapText(setCapText(newCapDraft(2), 41, "3"), 42, "9")
    expect(capDraftConflicts(c, draft)).toEqual([
      { id: "nganh:42", target: expect.objectContaining({ offering_academic_info_id: 42 }), mine: "9", saved: 8 },
    ])
    expect(majorRefGia().offering_academic_info_id).toBe(41)
  })
})
