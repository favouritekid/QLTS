import { describe, expect, it } from "vitest"

import { groupUsageSchema } from "./quota-tables"

describe("số chỗ đang giữ của nhóm ngành", () => {
  const dung = { publish_count: 2, approved_count: 3, used: 5 }

  it("máy chủ bản trước chưa trả held ⇒ 0, trang bảng chỉ tiêu vẫn mở được", () => {
    expect(groupUsageSchema.parse(dung)).toEqual({ ...dung, held: 0 })
  })

  it("máy chủ trả held ⇒ giữ nguyên số", () => {
    expect(groupUsageSchema.parse({ ...dung, held: 4 }).held).toBe(4)
  })
})
