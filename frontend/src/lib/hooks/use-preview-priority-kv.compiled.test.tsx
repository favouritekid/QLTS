/**
 * Phần tính thử khu vực: chỉ trả kết quả khi máy chủ đã trả lời cho ĐÚNG trình độ, trường và xã đang có trên form.
 *
 * Hai lỗi đã gặp: (1) cờ `enabled` của tab bật ngay lúc chọn, thân yêu cầu trễ 0,5 giây ⇒ một lượt gọi thừa với
 * trình độ trống; (2) giữ kết quả cũ cho đỡ nháy ⇒ khu vực của lựa chọn trước hiện dưới lựa chọn mới.
 */
import type { ReactNode } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, renderHook, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import type { PreviewPriorityKvRequest } from "../api/priority-kv"
import { invalidatePriorityKvPreview, usePreviewPriorityKv } from "./use-preview-priority-kv"

interface Call {
  level: string | null | undefined
  answer: (kv: string) => void
  fail: () => void
}
const calls = vi.hoisted(() => [] as Call[])
vi.mock("../api/priority-kv", () => ({
  priorityKvApi: {
    preview: (_profileId: number, body: PreviewPriorityKvRequest) =>
      new Promise((resolve, reject) => {
        calls.push({
          level: body.cultural_education_level,
          answer: (kv) => resolve({ kv_resolved: kv }),
          fail: () => reject(new Error("422")),
        })
      }),
  },
}))

const EMPTY: PreviewPriorityKvRequest = { cultural_education_level: null }
const THCS: PreviewPriorityKvRequest = { cultural_education_level: "graduated_thcs" }
const THPT: PreviewPriorityKvRequest = { cultural_education_level: "graduated_thpt" }
const NO_ANSWER = { data: undefined, isError: false, isRefreshing: false }

/** `shown`: [trình độ đang chọn, khu vực hook trả về, có báo sắp được thay không] ở MỌI lượt vẽ. */
function renderPreview(initial: PreviewPriorityKvRequest, savedLevel: string | null = "graduated_thcs") {
  const client = new QueryClient({ defaultOptions: { queries: { retryDelay: 1 } } })
  const shown: Array<[string | null | undefined, string | null | undefined, boolean]> = []
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const view = renderHook(
    ({ body }) => {
      // Cùng luật với PriorityTab: ô trống thì chỉ hỏi khi bản đã lưu cũng trống.
      const preview = usePreviewPriorityKv(77, body, !!body.cultural_education_level || !savedLevel)
      shown.push([body.cultural_education_level, preview.data?.kv_resolved, preview.isRefreshing])
      return preview
    },
    { wrapper, initialProps: { body: initial } },
  )
  return { ...view, client, shown }
}
const callCount = (n: number) => waitFor(() => expect(calls).toHaveLength(n), { timeout: 3000 })

describe("usePreviewPriorityKv", () => {
  beforeEach(() => {
    calls.length = 0
  })

  it("chọn trình độ lần đầu ⇒ không có lượt gọi nào mang trình độ trống", async () => {
    const { result, rerender } = renderPreview(EMPTY)
    rerender({ body: THPT })
    await callCount(1)
    await act(async () => calls[0].answer("KV1"))
    await waitFor(() => expect(result.current.data?.kv_resolved).toBe("KV1"))
    expect(calls.map((c) => c.level)).toEqual(["graduated_thpt"])
  })

  it("bản đã lưu cũng trống trình độ (ngành sơ cấp) ⇒ hỏi luôn; chọn trình độ thì chỉ hỏi thêm một lượt", async () => {
    const { result, rerender } = renderPreview(EMPTY, null)
    await callCount(1)
    await act(async () => calls[0].answer("KV2"))
    await waitFor(() => expect(result.current.data?.kv_resolved).toBe("KV2"))

    rerender({ body: THPT })
    expect(result.current).toEqual(NO_ANSWER)
    await callCount(2)
    await act(async () => calls[1].answer("KV1"))
    await waitFor(() => expect(result.current.data?.kv_resolved).toBe("KV1"))
    expect(calls.map((c) => c.level)).toEqual([null, "graduated_thpt"])
  })

  it("câu trả lời của lựa chọn trước về sau khi đã đổi ⇒ không lượt vẽ nào đưa nó cho lựa chọn mới", async () => {
    const { result, rerender, shown } = renderPreview(THCS)
    await callCount(1)
    rerender({ body: THPT })
    // Về trong 0,5 giây chờ, rồi vẫn còn trong bộ nhớ đệm lúc lượt mới đang gọi.
    await act(async () => calls[0].answer("KV1"))
    expect(result.current).toEqual(NO_ANSWER)
    await callCount(2)
    expect(result.current).toEqual(NO_ANSWER)

    await act(async () => calls[1].answer("KV3"))
    await waitFor(() => expect(result.current.data?.kv_resolved).toBe("KV3"))
    expect(shown.filter(([level, kv]) => level === "graduated_thpt" && kv === "KV1")).toEqual([])
  })

  it("tick đối tượng ưu tiên ⇒ mọi lượt vẽ còn khu vực, kèm báo sắp được thay cho tới khi có kết quả mới", async () => {
    const { result, rerender, shown } = renderPreview(THCS)
    await callCount(1)
    await act(async () => calls[0].answer("KV1"))
    await waitFor(() => expect(result.current.data?.kv_resolved).toBe("KV1"))

    shown.length = 0
    rerender({ body: { ...THCS, priority_object_codes: ["01"] } })
    await callCount(2)
    await act(async () => calls[1].answer("KV1 tính lại"))
    await waitFor(() => expect(result.current.data?.kv_resolved).toBe("KV1 tính lại"))
    const seen = [...new Set(shown.map(([, kv, refreshing]) => `${kv} · ${refreshing}`))]
    expect(seen).toEqual(["KV1 · true", "KV1 tính lại · false"])
  })

  it("lưu xong máy chủ tính lại ⇒ giữ kết quả đang có lúc chờ; hỏng thì báo hỏng, không giữ kết quả cũ", async () => {
    const { result, rerender, client } = renderPreview(THCS)
    await callCount(1)
    await act(async () => calls[0].answer("KV1"))
    await waitFor(() => expect(result.current.data?.kv_resolved).toBe("KV1"))

    act(() => void invalidatePriorityKvPreview(client, 77))
    await callCount(2)
    expect(result.current).toEqual({ data: { kv_resolved: "KV1" }, isError: false, isRefreshing: true })
    await act(async () => calls[1].fail())
    await callCount(3) // hỏng thì tự thử lại một lần
    await act(async () => calls[2].fail())
    await waitFor(() => expect(result.current).toEqual({ data: undefined, isError: true, isRefreshing: false }))

    // Báo hỏng là của lựa chọn cũ: đổi lựa chọn thì hết ngay, không chờ lượt mới.
    rerender({ body: THPT })
    expect(result.current).toEqual(NO_ANSWER)
  })
})
