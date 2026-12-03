import { describe, expect, it } from "vitest"

import { server } from "@/test/mocks/server"

describe("p6 biến thể — tệp MSW mới quên chanRequestRo()", () => {
  it("dùng máy chủ giả", () => {
    expect(server).toBeDefined()
  })
})
