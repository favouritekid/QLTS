/** Mã bản soạn: hàm thuần. Bỏ phép so mã trong `onlyDraft` thì câu trả lời của lệnh cũ xoá hoặc đè bản soạn đang mở ⇒ ĐỎ. */
import { describe, expect, it } from "vitest"

import { isMemberSlot, memberSlotId, newDraftId, onlyDraft } from "./draft-id"

describe("mã của một bản soạn", () => {
  it("mỗi bản soạn một mã", () => {
    const ids = [newDraftId(), newDraftId(), newDraftId()]
    expect(new Set(ids).size).toBe(3)
  })

  it("chỉ đụng đúng bản soạn mang mã đã gửi", () => {
    const dangMo = { draftId: 7, text: "đang gõ" }
    expect(onlyDraft<typeof dangMo>(7, () => null)(dangMo)).toBeNull()
    expect(onlyDraft<typeof dangMo>(7, (d) => ({ ...d, text: "mới" }))(dangMo)).toEqual({ draftId: 7, text: "mới" })
    expect(onlyDraft<typeof dangMo>(6, () => null)(dangMo)).toBe(dangMo)
    expect(onlyDraft<typeof dangMo>(6, (d) => ({ ...d, text: "mới" }))(null)).toBeNull()
  })

  it("chỗ soạn của em này không lẫn với em khác hay với bản soạn đánh số", () => {
    expect(isMemberSlot(memberSlotId(50, "seat"), 50)).toBe(true)
    expect(isMemberSlot(memberSlotId(50, "seat"), 5)).toBe(false)
    expect(isMemberSlot(50, 50)).toBe(false)
    expect(isMemberSlot(undefined, 50)).toBe(false)
  })
})
