/**
 * Gói 403 chuông (quyết định owner 08-12) — G8: `useNotifications` KHÔNG tự thử lại khi máy chủ trả 4xx.
 *
 * Trước đây hook đặt `retry: 3` vô điều kiện ⇒ một người bị máy chủ từ chối (403) phát TỐI ĐA 4 request mỗi lần tải, rồi mới báo
 * lỗi: thử lại chỉ nhân số 403 trong nhật ký, không bao giờ làm câu trả lời đổi. Luật mới: 4xx (403, 404…) ⇒ đúng MỘT request;
 * 5xx / mạng đứt ⇒ vẫn thử lại (tối đa 3 lần, nhịp lùi 1s → 2s → 4s + nhiễu 0–1s).
 *
 * Đo ở tầng hook THẬT qua `api` (axios) + MSW: đếm request tới `GET /api/notifications`. Nhịp thử lại đầu tiên của hook rơi vào
 * 1–2 giây sau lần lỗi đầu ⇒ ca "đúng một request" chờ 2,3 giây rồi mới đếm (chờ ngắn hơn thì "1" xanh vì CHƯA TỚI lúc thử lại).
 * Dữ liệu giả.
 */
import { renderHook, waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { describe, expect, it } from "vitest"

import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import { API, choNhip, taoWrapperVaQc } from "@/test/navigation-test-helpers"

import { useNotifications } from "./useNotifications"

chanRequestRo()

/** Máy chủ giả cho `GET /api/notifications`: luôn trả lỗi `ma`; trả bộ đếm số request đã nhận. */
function mocLoi(ma: number): { so: () => number } {
  let so = 0
  server.use(
    http.get(`${API}/api/notifications`, () => {
      so += 1
      return HttpResponse.json({ detail: `lỗi giả ${ma}` }, { status: ma })
    }),
  )
  return { so: () => so }
}

describe("G8 — useNotifications: thử lại theo loại lỗi", () => {
  it.each([403, 404])("G8 máy chủ trả %i ⇒ đúng MỘT request (không thử lại)", async (ma) => {
    const may = mocLoi(ma)
    const { wrapper } = taoWrapperVaQc()
    const { result } = renderHook(() => useNotifications({ page_size: 10, unread_only: true }), { wrapper })

    // Chờ request ĐẦU (không chờ `isError`: nếu hook còn thử lại thì `isError` chỉ bật sau lần thử cuối, ca sẽ đỏ vì hết giờ chờ
    // chứ không vì đúng lý do — số request).
    await waitFor(() => expect(may.so()).toBeGreaterThanOrEqual(1))
    // Qua hết cửa sổ thử lại đầu tiên (1–2s) mà vẫn chỉ một request ⇒ hook thật sự không thử lại.
    await choNhip(2300)
    expect(may.so()).toBe(1)
    expect(result.current.isError).toBe(true)
  })

  it("G8 đối chứng: máy chủ trả 500 ⇒ CÓ thử lại (từ hai request trở lên)", async () => {
    const may = mocLoi(500)
    const { wrapper, qc } = taoWrapperVaQc()
    const { unmount } = renderHook(() => useNotifications({ page_size: 10, unread_only: true }), { wrapper })

    await waitFor(() => expect(may.so()).toBeGreaterThanOrEqual(2), { timeout: 4500 })

    // Dừng các lần thử lại còn lại: không để hẹn giờ của ca này nổ sang ca sau (request rò sau `resetHandlers`).
    unmount()
    qc.clear()
  })
})
