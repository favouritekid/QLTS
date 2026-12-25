/**
 * Phần tính thử khu vực: chọn trình độ LẦN ĐẦU chỉ được gọi máy chủ với trình độ vừa chọn.
 *
 * Cờ `enabled` của tab bật ngay lúc chọn, thân yêu cầu trễ 0,5 giây ⇒ từng có một lượt gọi thừa với trình độ
 * trống; máy chủ trả "chưa khai trình độ" và thẻ khu vực nháy sang "Cần xác minh thủ công".
 */
import type { ReactNode } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { renderHook, waitFor } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import type { PreviewPriorityKvRequest } from "../api/priority-kv"
import { usePreviewPriorityKv } from "./use-preview-priority-kv"

const sentLevels = vi.hoisted(() => [] as Array<string | null | undefined>)
vi.mock("../api/priority-kv", () => ({
  priorityKvApi: {
    preview: async (_profileId: number, body: PreviewPriorityKvRequest) => {
      sentLevels.push(body.cultural_education_level)
      return { kv_resolved: "KV1" }
    },
  },
}))

const EMPTY: PreviewPriorityKvRequest = { cultural_education_level: null }
const CHOSEN: PreviewPriorityKvRequest = { cultural_education_level: "graduated_thpt" }

describe("usePreviewPriorityKv", () => {
  it("chọn trình độ lần đầu ⇒ không có lượt gọi nào mang trình độ trống", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    )
    const { result, rerender } = renderHook(
      ({ body }) => usePreviewPriorityKv(77, body, !!body.cultural_education_level),
      { wrapper, initialProps: { body: EMPTY } },
    )
    rerender({ body: CHOSEN })
    await waitFor(() => expect(result.current.data?.kv_resolved).toBe("KV1"), { timeout: 3000 })
    await waitFor(() => expect(sentLevels).toContain("graduated_thpt"), { timeout: 3000 })
    expect(sentLevels).toEqual(["graduated_thpt"])
  })
})
