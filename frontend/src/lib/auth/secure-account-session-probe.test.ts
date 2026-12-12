// src/lib/auth/secure-account-session-probe.test.ts
/**
 * Gói socket việc 1 lượt 4 (T3 — owner 12-12-2026): `confirmSessionStillOpen` — lời hỏi "máy chủ còn nhận phiên này không"
 * trước khi chạy lệnh tới form đã hoãn khi yêu cầu "Bảo mật tài khoản" mất phản hồi.
 *
 * Đo chỗ NỐI: hỏi ĐÚNG `GET /api/users/me` (route máy chủ vẫn cho qua khi đang buộc đổi mật khẩu —
 * `Backend_FastAPI/app/core/password_change.py`, `ALLOWED_ROUTES`) qua API client chung (để 401 đi lối hết phiên chung);
 * 2xx ⇒ `true`; bị từ chối (401 sau khi lối hết phiên chung đã chạy, lỗi mạng, request bị chặn) ⇒ `false`.
 */
import { describe, expect, it, vi } from "vitest"

const apiGet = vi.hoisted(() => vi.fn())

vi.mock("@/lib/api/client", () => ({
  api: { get: (...args: unknown[]) => apiGet(...args) },
}))

import { API_ENDPOINTS } from "@/lib/api/endpoints"
import { confirmSessionStillOpen } from "./secure-account-session-probe"

describe("confirmSessionStillOpen — hỏi máy chủ phiên còn sống không (T3)", () => {
  it("máy chủ trả người dùng (phiên còn sống) ⇒ true, hỏi đúng GET /api/users/me", async () => {
    apiGet.mockResolvedValue({ data: { id: 25 } })

    await expect(confirmSessionStillOpen()).resolves.toBe(true)
    expect(apiGet).toHaveBeenCalledTimes(1)
    expect(apiGet).toHaveBeenCalledWith(API_ENDPOINTS.USERS.ME)
    expect(API_ENDPOINTS.USERS.ME).toBe("/api/users/me")
  })

  it("máy chủ từ chối (phiên đã thu hồi ⇒ 401 sau lối hết phiên chung) ⇒ false, không ném", async () => {
    apiGet.mockRejectedValue(Object.assign(new Error("Request failed with status code 401"), { response: { status: 401 } }))

    await expect(confirmSessionStillOpen()).resolves.toBe(false)
  })
})
