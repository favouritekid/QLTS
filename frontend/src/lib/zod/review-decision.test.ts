/**
 * S2 — khuôn "kết quả cuối" của một em (máy chủ: `app/schemas/admission_review_decision.py`). Dữ liệu giả.
 */
import { describe, expect, it } from "vitest"

import { thieuTungKhoa } from "@/test/schema-keys"
import { adjustmentGia, decisionGia, luaChonGia, questionGia } from "@/test/mocks/review-sessions-data"

import { memberDecisionSchema } from "./review-decision"

const duoc = (o: unknown) => memberDecisionSchema.safeParse(o).success

/** Em đã có câu trả lời và điều chỉnh ⇒ mọi nhánh của khuôn đều có dữ liệu để soi. */
const DAY_DU = decisionGia({
  last_selection_id: 9,
  outcome: "admitted",
  decision_source: "admin",
  final_choice_id: 5001,
  questions: [questionGia({ answer: luaChonGia(), can_clear: true })],
  adjustment: adjustmentGia({ current: luaChonGia({ id: 9, question: "admin", kind: "admin_add" }), answers_needed: ["ethnic"], can_clear: true }),
})

describe("kết quả cuối của một em", () => {
  it("giữ nguyên mọi giá trị máy chủ trả", () => {
    expect(memberDecisionSchema.parse(decisionGia())).toEqual(decisionGia())
    expect(memberDecisionSchema.parse(DAY_DU)).toEqual(DAY_DU)
  })

  it("thiếu bất kỳ khoá nào, ở bất kỳ tầng nào ⇒ lỗi hợp đồng, không đoán nút nào bấm được", () => {
    const thieu = thieuTungKhoa(DAY_DU)
    expect(thieu.length).toBeGreaterThan(50)
    expect(thieu.filter(([, o]) => duoc(o)).map(([d]) => d)).toEqual([])
  })

  it("mã chỉ để tra nhãn mà lạ ⇒ vẫn đọc được (không hỏng cả khung chi tiết)", () => {
    expect(
      duoc(decisionGia({ outcome: "ma_moi", decision_source: "ma_moi", seat_ties: [{ limit: "ma_moi", seats: 1, tied: 2 }] })),
    ).toBe(true)
  })

  it("loại lựa chọn hoặc câu hỏi lạ ⇒ lỗi hợp đồng: không gửi được thứ giao diện không hiểu", () => {
    expect(duoc(decisionGia({ questions: [questionGia({ question: "admin" })] }))).toBe(false)
    expect(
      duoc(decisionGia({ questions: [questionGia({ options: [{ kind: "ma_moi", label: "x", note_required: false, enabled: true, blocked_text: null }] })] })),
    ).toBe(false)
  })
})
