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
 * `filterByKeywordKeepOrder` (lượt 7, owner chốt 08-12 mục 16) — cùng điều kiện giữ / loại, nhưng điểm CHỈ là 1 hoặc 0 để cmdk không xếp
 * lại theo điểm khớp (ô chọn đơn vị / trạng thái tư vấn giữ thứ tự cây khi gõ tìm):
 *  - k5: mọi mục khớp đều ra ĐÚNG 1 dù `filterByKeyword` chấm chúng KHÁC nhau (đối chứng ngay trong ca); không khớp ⇒ 0;
 *  - k6: giữ quy ước của `filterByKeyword` — chỉ `keywords[0]` được chấm, `value` (mã nội bộ) không; không `keywords` ⇒ 0.
 *
 * Biến thể phá dự kiến: chấm trên `value` ⇒ k1, k2 ĐỎ; chấm trên `value + keywords` (bộ lọc mặc định) ⇒ k2 ĐỎ; bỏ qua `keywords`
 * (luôn 1) ⇒ k2, k3 ĐỎ; chấm trên mọi mảnh `keywords` ⇒ k4 ĐỎ; `filterByKeywordKeepOrder` trả thẳng điểm (xếp theo điểm) ⇒ k5 ĐỎ;
 * `filterByKeywordKeepOrder` luôn 1 (không lọc) hoặc chấm trên `value` ⇒ k5, k6 ĐỎ.
 */
import { describe, expect, it } from "vitest"

import { filterByKeyword, filterByKeywordKeepOrder } from "./command-filter"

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

describe("filterByKeywordKeepOrder — giữ điều kiện khớp của filterByKeyword nhưng điểm chỉ 1 / 0", () => {
  const DON_VI = ["Khoa Công nghệ faculty", "Bộ môn Mạng department", "Khoa Kinh tế faculty"]

  it("k5 mọi mục khớp ra ĐÚNG 1 dù filterByKeyword chấm KHÁC nhau; mục không khớp ra 0", () => {
    // Đối chứng (ca không xanh rỗng): với chữ "t" ba chuỗi được chấm ba điểm khác nhau — nếu không thì ca này không phân biệt được
    // "trả điểm" với "trả 1".
    const diem = DON_VI.map((chu) => filterByKeyword("id", "t", [chu]))
    expect(new Set(diem).size).toBe(3)
    expect(diem.every((d) => d > 0)).toBe(true)
    expect(DON_VI.map((chu) => filterByKeywordKeepOrder("id", "t", [chu]))).toEqual([1, 1, 1])
    expect(filterByKeywordKeepOrder("id", "zzz", [DON_VI[0]])).toBe(0)
  })

  it("k6 giữ quy ước: chỉ keywords[0] được chấm, value (mã nội bộ) thì không; không keywords ⇒ 0", () => {
    expect(filterByKeywordKeepOrder("W-0001", "Tân", ["Xã Tân Hòa"])).toBe(1)
    expect(filterByKeywordKeepOrder("W-0003", "W-0003", ["Phường Bình An"])).toBe(0)
    expect(filterByKeywordKeepOrder("W-0001", "Hòa", ["Xã Tân", "Hòa"])).toBe(0)
    expect(filterByKeywordKeepOrder("none", "none", undefined)).toBe(0)
    expect(filterByKeywordKeepOrder("none", "none", [])).toBe(0)
  })
})
