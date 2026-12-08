/**
 * `filterByKeyword` — bộ lọc chung của `Combobox` và ba bộ chọn `Smart*` (gói menu lượt 5): chấm điểm CHỈ trên `keywords[0]`.
 *
 * Ca đơn vị (hàm thuần, không dựng cmdk) để biến thể "bộ lọc chấm trên `value`" / "bộ lọc bỏ qua `keywords`" bị bắt NGAY ở một nơi,
 * không chỉ qua các ca dựng cmdk của từng bộ chọn:
 *  - k1: chữ gõ khớp `keywords[0]` ⇒ điểm > 0 dù `value` là mã không liên quan;
 *  - k2: gõ đúng `value` (mã nội bộ) mà `keywords[0]` không chứa ⇒ điểm 0;
 *  - k3: mục không có `keywords` ⇒ điểm 0 khi đang gõ tìm (mục cố định như "Không có" / "Tất cả" phải tự khai `keywords`);
 *  - k4: chỉ `keywords[0]` được chấm (mảnh sau không vào điểm) — quy ước "chuỗi MỘT mảnh".
 *
 * Biến thể phá dự kiến: chấm trên `value` ⇒ k1, k2 ĐỎ; chấm trên `value + keywords` (bộ lọc mặc định) ⇒ k2 ĐỎ; bỏ qua `keywords`
 * (luôn 1) ⇒ k2, k3 ĐỎ; chấm trên mọi mảnh `keywords` ⇒ k4 ĐỎ.
 */
import { describe, expect, it } from "vitest"

import { filterByKeyword } from "./command-filter"

describe("filterByKeyword — chấm điểm trên keywords[0], không trên value", () => {
  it("k1 chữ gõ khớp keywords[0] ⇒ điểm > 0, dù value là mã không liên quan", () => {
    expect(filterByKeyword("W-0001", "Tân", ["Xã Tân Hòa"])).toBeGreaterThan(0)
  })

  it("k2 gõ đúng value (mã nội bộ) mà keywords[0] không chứa ⇒ điểm 0", () => {
    expect(filterByKeyword("W-0003", "W-0003", ["Phường Bình An"])).toBe(0)
  })

  it("k3 mục không có keywords ⇒ điểm 0 khi đang gõ tìm", () => {
    expect(filterByKeyword("none", "none", undefined)).toBe(0)
    expect(filterByKeyword("none", "none", [])).toBe(0)
  })

  it("k4 chỉ keywords[0] được chấm: chữ chỉ có ở mảnh thứ hai ⇒ điểm 0", () => {
    expect(filterByKeyword("W-0001", "Hòa", ["Xã Tân", "Hòa"])).toBe(0)
  })
})
