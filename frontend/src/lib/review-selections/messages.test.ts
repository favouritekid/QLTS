/** S2 — nhãn lựa chọn, câu bằng điểm, nhãn "đã cũ", ai quyết. Chữ là chữ người dùng thấy ⇒ khoá nguyên văn. */
import { describe, expect, it } from "vitest"

import { SELECTION_KINDS_READ, SELECTION_QUESTIONS, STALE_REASONS } from "@/lib/zod/review-selections"

import { QUESTION_LABEL, SELECTION_KIND_LABEL, decisionSourceLabel, seatTieText, staleBadges } from "./messages"

describe("nhãn", () => {
  it("mọi loại đọc được và mọi câu hỏi đều có nhãn; lần bỏ lựa chọn nói là bỏ", () => {
    expect(SELECTION_KINDS_READ.filter((k) => !SELECTION_KIND_LABEL[k])).toEqual([])
    expect(SELECTION_QUESTIONS.filter((q) => !QUESTION_LABEL[q])).toEqual([])
    expect([SELECTION_KIND_LABEL.admin_add, SELECTION_KIND_LABEL.admin_remove]).toEqual(["Admin cho vào", "Admin loại ra"])
    expect([SELECTION_KIND_LABEL.clear_seat, SELECTION_KIND_LABEL.clear_admin]).toEqual(["Bỏ lựa chọn", "Bỏ điều chỉnh"])
  })

  it("ai quyết: mã biết ⇒ nhãn; chưa có kết quả hoặc mã lạ ⇒ không hiện gì", () => {
    expect(["machine", "secretary", "admin", "ma_moi", null].map(decisionSourceLabel)).toEqual([
      "Theo kết quả kiểm",
      "Ban thư ký quyết",
      "Admin điều chỉnh",
      null,
      null,
    ])
  })

  it("câu bằng điểm nêu số em, số chỗ và đúng giới hạn; giới hạn lạ ⇒ không nêu tên", () => {
    expect(seatTieText({ limit: "major_quota", seats: 1, tied: 3 })).toBe("Bằng điểm ở chỗ cuối của chỉ tiêu ngành: nhóm 3 em, còn 1 chỗ.")
    expect(seatTieText({ limit: "session_cap", seats: 0, tied: 2 })).toBe("Bằng điểm ở chỗ cuối của số tối đa: nhóm 2 em, còn 0 chỗ.")
    expect(seatTieText({ limit: "ma_moi", seats: 1, tied: 2 })).toBe("Bằng điểm ở chỗ cuối: nhóm 2 em, còn 1 chỗ.")
  })
})

describe("nhãn 'đã cũ'", () => {
  it("mỗi lý do một câu riêng", () => {
    const cau = STALE_REASONS.map((r) => staleBadges({ is_stale: true, stale_reasons: [r] }))
    expect(cau.every((c) => c.length === 1 && c[0].startsWith("Đã cũ"))).toBe(true)
    expect(new Set(cau.flat()).size).toBe(STALE_REASONS.length)
    expect(staleBadges({ is_stale: true, stale_reasons: ["replaced_by_old_rule"] })).toEqual([
      "Đã cũ: sau lần chọn này có lần chọn ghi ở bản phần mềm trước, hãy chọn lại",
    ])
  })
})
