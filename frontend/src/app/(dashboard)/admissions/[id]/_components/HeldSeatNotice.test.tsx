/**
 * Trang hồ sơ — dòng "Đang giữ chỗ ở lần xét số n". Chữ lấy từ máy chủ (`held_by_review_session`); `null` hoặc máy chủ bản trước
 * (vắng khoá) ⇒ không hiện gì.
 */
import { describe, expect, it } from "vitest"
import { render, screen } from "@testing-library/react"

import { admissionProfileResponseSchema, heldByReviewSessionSchema } from "@/lib/zod/admissions"

import { HeldSeatNotice } from "./HeldSeatNotice"

describe("HeldSeatNotice", () => {
  it("có lần xét giữ chỗ ⇒ nêu đúng số và năm, nói việc phải làm trước", () => {
    render(<HeldSeatNotice heldBy={{ session_id: 71, seq_no: 3, academic_year: 2026 }} />)
    const khoi = screen.getByTestId("dang-giu-cho")
    expect(khoi).toHaveTextContent("Đang giữ chỗ ở lần xét số 3 năm 2026")
    expect(khoi).toHaveTextContent("mở khoá lần xét ấy trước")
    // Mã nội bộ của lần xét không phải thứ người dùng đọc.
    expect(khoi).not.toHaveTextContent("71")
  })

  it.each([null, undefined])("%s ⇒ không hiện gì", (heldBy) => {
    const { container } = render(<HeldSeatNotice heldBy={heldBy} />)
    expect(container).toBeEmptyDOMElement()
  })

  it("khuôn hồ sơ nhận cả ba dạng của máy chủ: đang giữ, null, vắng khoá", () => {
    const o = admissionProfileResponseSchema.shape.held_by_review_session
    expect(o.parse({ session_id: 71, seq_no: 3, academic_year: 2026 })).toEqual({ session_id: 71, seq_no: 3, academic_year: 2026 })
    expect(o.parse(null)).toBeNull()
    expect(o.parse(undefined)).toBeUndefined()
    expect(heldByReviewSessionSchema.safeParse({ session_id: 71, academic_year: 2026 }).success).toBe(false)
  })
})
