/**
 * Bảng câu chữ 5.4 / 5.5 (owner duyệt 26-11) — thông báo kết quả lô Phê duyệt / Từ chối / Giao: liệt kê hồ sơ lỗi kèm lý do máy chủ,
 * tối đa 5 dòng rồi "và {k} hồ sơ khác". Dữ liệu giả.
 */
import { describe, expect, it } from "vitest"

import { bulkActionResponseSchema, type BulkActionResponse } from "@/lib/zod/admissions"

import { BULK_MAX_FAILED_LINES, bulkFailedDescription, describeBulkResult } from "./bulk-result-messages"

const LY_DO_NGANH_DONG = "Ngành đã đóng tuyển (chỉ tiêu 0) — chặn Phê duyệt"

function ketQua(over: Partial<BulkActionResponse> = {}): BulkActionResponse {
  return bulkActionResponseSchema.parse({
    success_count: 1,
    failed_count: 1,
    failed_ids: [12],
    errors: { "12": LY_DO_NGANH_DONG },
    message: "Đã phê duyệt 1/2 hồ sơ",
    failed_items: [{ profile_id: 12, reason: LY_DO_NGANH_DONG }],
    ...over,
  })
}

describe("5.4 — có hồ sơ hỏng: danh sách hồ sơ + lý do", () => {
  it("một phần thành công ⇒ tiêu đề thành công + '{n} hồ sơ chưa phê duyệt được:' + 'Hồ sơ #{mã}: {lý do}'", () => {
    expect(describeBulkResult(ketQua(), "phê duyệt", "Đã phê duyệt 1 hồ sơ")).toEqual({
      kind: "success",
      title: "Đã phê duyệt 1 hồ sơ",
      description: `1 hồ sơ chưa phê duyệt được:\nHồ sơ #12: ${LY_DO_NGANH_DONG}`,
    })
  })

  it("tối đa 5 dòng, còn lại ⇒ 'và {k} hồ sơ khác'; giữ ĐÚNG thứ tự máy chủ", () => {
    const items = [9, 3, 7, 1, 5, 8, 2].map((id) => ({ profile_id: id, reason: `Lý do ${id}` }))
    expect(BULK_MAX_FAILED_LINES).toBe(5)
    expect(bulkFailedDescription("từ chối", items)).toBe(
      [
        "7 hồ sơ chưa từ chối được:",
        "Hồ sơ #9: Lý do 9",
        "Hồ sơ #3: Lý do 3",
        "Hồ sơ #7: Lý do 7",
        "Hồ sơ #1: Lý do 1",
        "Hồ sơ #5: Lý do 5",
        "và 2 hồ sơ khác",
      ].join("\n"),
    )
    expect(bulkFailedDescription("phân công", items.slice(0, 5))).not.toContain("hồ sơ khác")
    expect(bulkFailedDescription("phân công", [])).toBeUndefined()
  })
})

describe("5.5 — không hồ sơ nào được", () => {
  it.each<["phê duyệt" | "từ chối" | "phân công", string]>([
    ["phê duyệt", "Không thể phê duyệt hồ sơ nào"],
    ["từ chối", "Không thể từ chối hồ sơ nào"],
    ["phân công", "Không thể phân công hồ sơ nào"],
  ])("%s ⇒ tiêu đề %j + cùng danh sách 5.4 (KHÔNG câu tóm tắt máy chủ)", (verb, title) => {
    const r = ketQua({
      success_count: 0,
      failed_count: 2,
      failed_ids: [12, 13],
      message: "Đã phê duyệt 0/2 hồ sơ",
      failed_items: [
        { profile_id: 12, reason: LY_DO_NGANH_DONG },
        { profile_id: 13, reason: "Không tìm thấy hồ sơ" },
      ],
    })
    expect(describeBulkResult(r, verb, "không dùng")).toEqual({
      kind: "error",
      title,
      description: `2 hồ sơ chưa ${verb} được:\nHồ sơ #12: ${LY_DO_NGANH_DONG}\nHồ sơ #13: Không tìm thấy hồ sơ`,
    })
  })
})

describe("R13 (owner 26-11) — lô giao hồ sơ dùng chữ 'phân công'", () => {
  it("dòng đầu '{n} hồ sơ chưa phân công được:'; dòng hồ sơ / 'và {k} hồ sơ khác' không đổi", () => {
    const items = [1, 2, 3, 4, 5, 6].map((id) => ({ profile_id: id, reason: "Không tìm thấy hồ sơ" }))
    const d = bulkFailedDescription("phân công", items)
    expect(d?.split("\n")).toEqual([
      "6 hồ sơ chưa phân công được:",
      "Hồ sơ #1: Không tìm thấy hồ sơ",
      "Hồ sơ #2: Không tìm thấy hồ sơ",
      "Hồ sơ #3: Không tìm thấy hồ sơ",
      "Hồ sơ #4: Không tìm thấy hồ sơ",
      "Hồ sơ #5: Không tìm thấy hồ sơ",
      "và 1 hồ sơ khác",
    ])
    expect(d).not.toContain("giao")
  })
})

describe("máy chủ cũ chưa có failed_items (tương thích ngược)", () => {
  it("schema nhận thân không có failed_items; thông báo giữ câu cũ", () => {
    const cu = bulkActionResponseSchema.parse({
      success_count: 0,
      failed_count: 1,
      failed_ids: [4],
      errors: { "4": "x" },
      message: "Đã phê duyệt 0/1 hồ sơ",
    })
    expect(cu.failed_items).toBeUndefined()
    expect(describeBulkResult(cu, "phê duyệt", "—")).toEqual({
      kind: "error",
      title: "Không thể phê duyệt hồ sơ nào",
      description: "Đã phê duyệt 0/1 hồ sơ",
    })
    expect(describeBulkResult({ ...cu, success_count: 2 }, "phê duyệt", "Đã phê duyệt 2 hồ sơ").description).toBe("1 hồ sơ thất bại")
  })
})
