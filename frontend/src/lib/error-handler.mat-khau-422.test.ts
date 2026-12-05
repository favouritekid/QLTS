// src/lib/error-handler.mat-khau-422.test.ts
/**
 * B0 (05-12-2026) — hợp đồng 422 của route nhận mật khẩu: giao diện PHẢI còn đọc được `loc` + `msg` sau khi máy chủ
 * bỏ `input` / `ctx` (không dội giá trị người dùng gõ).
 *
 * Mẫu `422-route-mat-khau-b0.json` là thân THẬT của handler 422 (`exception_handlers.py`,
 * `pydantic_validation_error_handler`) cho `POST /api/auth/reset-password` thiếu `token` + mật khẩu mới sai luật —
 * KHÔNG viết tay: máy chủ khoá nó bằng ca pytest
 * `Backend_FastAPI/tests/security/test_b0_422_khong_doi_mat_khau.py::test_mau_422_dung_chung_voi_giao_dien_bang_phan_hoi_that`
 * (thân thật == tệp này). Đổi handler mà không đổi mẫu (hoặc ngược lại) ⇒ một trong hai bên đỏ.
 *
 * Lý do tồn tại: `readApiError` LOẠI phần tử `errors[]` thiếu `msg`. Lượt B0 đầu đổi tên `msg` thành `message` ⇒
 * `validation = []` ⇒ mất câu "ô X chưa hợp lệ" theo nhãn ô ở cả tám route mật khẩu.
 */
import { describe, expect, it } from "vitest"
import type { AxiosError, InternalAxiosRequestConfig } from "axios"

import { describeRequestValidation, isRequestValidationError, readApiError } from "./error-handler"
import mau422 from "@/test/fixtures/422-route-mat-khau-b0.json"

/** Câu luật mật khẩu (chép tay từ `PASSWORD_RULE_422_MESSAGE` — owner 05-12-2026); mẫu phải mang đúng câu này ở ô mật khẩu mới. */
const CAU_LUAT =
  "Mật khẩu phải có ít nhất 12 ký tự, gồm chữ hoa, chữ thường, chữ số và một ký tự đặc biệt (@ $ ! % * ? &)."

function loiAxios422(data: unknown): AxiosError {
  return {
    response: {
      status: 422,
      data,
      statusText: "Unprocessable Entity",
      headers: {},
      config: {} as InternalAxiosRequestConfig,
    },
    isAxiosError: true,
    name: "AxiosError",
    message: "Request failed with status code 422",
    config: {} as InternalAxiosRequestConfig,
    toJSON: () => ({}),
  }
}

describe("readApiError — 422 của route nhận mật khẩu (mẫu từ handler B0 thật)", () => {
  it("còn lỗi kiểm dạng: validation không rỗng, đủ số phần tử của mẫu", () => {
    const view = readApiError(loiAxios422(mau422))
    expect(view.status).toBe(422)
    expect(view.validation.length).toBeGreaterThan(0)
    expect(view.validation).toHaveLength(mau422.errors.length)
  })

  it("loc đúng ô, giữ thứ tự máy chủ", () => {
    const view = readApiError(loiAxios422(mau422))
    expect(view.validation.map((v) => v.loc)).toEqual([
      ["body", "token"],
      ["body", "new_password"],
    ])
  })

  it("msg của ô mật khẩu mới là nguyên câu luật của máy chủ", () => {
    const view = readApiError(loiAxios422(mau422))
    const o = view.validation.find((v) => v.loc[v.loc.length - 1] === "new_password")
    expect(o?.msg).toBe(CAU_LUAT)
  })

  it("nhận ra 422 kiểm dạng", () => {
    expect(isRequestValidationError(readApiError(loiAxios422(mau422)))).toBe(true)
  })

  it("câu 2.2 hiện tên ô theo nhãn (không rơi về câu chung 2.3)", () => {
    const view = readApiError(loiAxios422(mau422))
    const { title, description } = describeRequestValidation(view, {
      token: "Mã đặt lại mật khẩu",
      new_password: "Mật khẩu mới",
    })
    expect(title).toBe("Chưa lưu được — có ô chưa đúng")
    expect(description).toBe("Kiểm tra lại: Mã đặt lại mật khẩu, Mật khẩu mới")
  })

  it("đối chứng (chống xanh giả): cùng thân nhưng khoá `msg` đổi tên `message` ⇒ validation RỖNG — chính hồi quy cần chặn", () => {
    const doiTen = {
      ...mau422,
      errors: mau422.errors.map(({ msg, ...con }) => ({ ...con, message: msg })),
    }
    const view = readApiError(loiAxios422(doiTen))
    expect(view.validation).toEqual([])
  })
})
