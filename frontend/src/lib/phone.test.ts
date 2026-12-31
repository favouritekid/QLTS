import { describe, expect, it } from "vitest"

import { formatPhone, toDialNumber } from "./phone"

describe("formatPhone", () => {
  it("số 10 chữ số bắt đầu bằng 0 tách 4-3-3", () => {
    expect(formatPhone("0900123456")).toBe("0900 123 456")
  })

  it.each(["+84900123456", "84900123456", "090012345", "09001234567", "0900 123 456", "1900123456", "abc", ""])(
    "dạng khác giữ nguyên văn: %j",
    (phone) => {
      expect(formatPhone(phone)).toBe(phone)
    },
  )
})

describe("toDialNumber", () => {
  it.each([
    ["0900123456", "0900123456"],
    ["0900 123.456", "0900123456"],
    ["(028) 0000-0000", "02800000000"],
    ["+84 900 123 456", "+84900123456"],
    ["12345678", "12345678"],
    ["123456789012345", "123456789012345"],
  ])("%j ⇒ %j", (phone, dial) => {
    expect(toDialNumber(phone)).toBe(dial)
  })

  it.each(["1234567", "1234567890123456", "0900123456 / 0900123457", "0900123456 mẹ", "84+900123456", ""])(
    "không gọi được: %j",
    (phone) => {
      expect(toDialNumber(phone)).toBeNull()
    },
  )
})
