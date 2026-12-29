/**
 * S2 — khuôn lựa chọn của Ban thư ký và điều chỉnh của Admin (máy chủ: `app/schemas/admission_review_selection.py`). Thân gửi đi phải đúng
 * thứ máy chủ nhận: khoá lạ, thiếu `supersedes_id`, hay "cho vào" mà không kèm nguyện vọng đều dừng ở đây. Dữ liệu giả.
 */
import { describe, expect, it } from "vitest"

import { thieuTungKhoa } from "@/test/schema-keys"
import { luaChonGia } from "@/test/mocks/review-sessions-data"

import {
  SELECTION_KINDS_READ,
  STALE_REASONS,
  adjustmentClearBodySchema,
  adjustmentPutBodySchema,
  selectionClearBodySchema,
  selectionHistorySchema,
  selectionPutBodySchema,
  selectionSchema,
} from "./review-selections"

const BAM = "a".repeat(64)
const duoc = (s: { safeParse: (x: unknown) => { success: boolean } }, o: unknown) => s.safeParse(o).success

describe("đọc một lựa chọn", () => {
  it.each(SELECTION_KINDS_READ)("loại %s đọc được, kể cả điều chỉnh của Admin và lần bỏ lựa chọn", (kind) => {
    expect(selectionSchema.parse(luaChonGia({ kind })).kind).toBe(kind)
  })

  it.each(STALE_REASONS)("lý do cũ %s đọc được", (ly_do) => {
    expect(selectionSchema.parse(luaChonGia({ is_stale: true, stale_reasons: [ly_do] })).stale_reasons).toEqual([ly_do])
  })

  it("thiếu bất kỳ khoá nào ⇒ lỗi hợp đồng, không đoán", () => {
    const thieu = thieuTungKhoa(luaChonGia())
    expect(thieu.length).toBeGreaterThan(10)
    expect(thieu.filter(([, o]) => duoc(selectionSchema, o)).map(([d]) => d)).toEqual([])
  })

  it("lịch sử: dòng cuối và câu trả lời đang có của từng câu hỏi", () => {
    const than = {
      session_id: 3,
      profile_id: 1001,
      effective_selection_id: 9,
      current_answers: [
        { question: "seat", selection_id: 1 },
        { question: "admin", selection_id: 9 },
      ],
      items: [luaChonGia({ id: 9, question: "admin", kind: "admin_remove" }), luaChonGia()],
    }
    expect(selectionHistorySchema.parse(than).current_answers).toEqual(than.current_answers)
    expect(thieuTungKhoa(than).filter(([, o]) => duoc(selectionHistorySchema, o)).map(([d]) => d)).toEqual([])
  })
})

describe("thân gửi đi", () => {
  const CHON = { kind: "consider_next_choice", based_on_row_hash: BAM, supersedes_id: null, note: null, based_on_run_id: 11 }
  const BO = { question: "seat", supersedes_id: 5 }
  const CHO_VAO = { kind: "admin_add", choice_id: 5001, note: "lý do", based_on_run_id: 11, based_on_row_hash: BAM, supersedes_id: null }
  const LOAI = { ...CHO_VAO, kind: "admin_remove", choice_id: null }

  it("đối chứng: năm thân đúng đều gửi được", () => {
    expect([
      duoc(selectionPutBodySchema, CHON),
      duoc(selectionClearBodySchema, BO),
      duoc(adjustmentPutBodySchema, CHO_VAO),
      duoc(adjustmentPutBodySchema, LOAI),
      duoc(adjustmentClearBodySchema, { supersedes_id: 5 }),
    ]).toEqual([true, true, true, true, true])
  })

  it.each([
    ["ghi lựa chọn", selectionPutBodySchema, CHON],
    ["bỏ lựa chọn", selectionClearBodySchema, BO],
    ["cho vào", adjustmentPutBodySchema, CHO_VAO],
    ["loại ra", adjustmentPutBodySchema, LOAI],
    ["bỏ điều chỉnh", adjustmentClearBodySchema, { supersedes_id: 5 }],
  ])("%s: khoá lạ ⇒ không gửi (máy chủ trả 422)", (_ten, khuon, than) => {
    expect(duoc(khuon, { ...than, them: 1 })).toBe(false)
  })

  it.each([
    ["Ban thư ký không gửi được loại của Admin", selectionPutBodySchema, { ...CHON, kind: "admin_add" }],
    ["Ban thư ký không gửi được loại 'bỏ lựa chọn'", selectionPutBodySchema, { ...CHON, kind: "clear_seat" }],
    ["bỏ lựa chọn không có câu 'admin' (đường riêng)", selectionClearBodySchema, { ...BO, question: "admin" }],
    ["em chưa có lựa chọn nào thì không có gì để bỏ", selectionClearBodySchema, { ...BO, supersedes_id: null }],
    ["em chưa có điều chỉnh thì không có gì để bỏ", adjustmentClearBodySchema, { supersedes_id: null }],
    ["cho vào mà không kèm nguyện vọng", adjustmentPutBodySchema, { ...CHO_VAO, choice_id: null }],
    ["loại ra mà kèm nguyện vọng", adjustmentPutBodySchema, { ...LOAI, choice_id: 5001 }],
    ["lý do điều chỉnh toàn khoảng trắng", adjustmentPutBodySchema, { ...LOAI, note: "  \n " }],
    ["lý do điều chỉnh quá 500 ký tự", adjustmentPutBodySchema, { ...LOAI, note: "ạ".repeat(501) }],
    ["mã băm sai dạng", adjustmentPutBodySchema, { ...LOAI, based_on_row_hash: "ABC" }],
  ])("%s ⇒ không gửi", (_ten, khuon, than) => {
    expect(duoc(khuon, than)).toBe(false)
  })

  it("điều chỉnh thiếu bất kỳ khoá nào ⇒ không gửi (`choice_id`, `supersedes_id` phải có mặt dù là null)", () => {
    for (const than of [CHO_VAO, LOAI]) {
      expect(thieuTungKhoa(than).filter(([, o]) => duoc(adjustmentPutBodySchema, o)).map(([d]) => d)).toEqual([])
    }
  })
})
