/**
 * React Query hook — live KV preview (Q9 #07 Phase D.4)
 *
 * Debounced auto-fetch khi candidate edit cultural/vocational/history.
 * Stale time 0 — always fresh per form state.
 */
import { hashKey, useQuery, type QueryClient, type QueryKey } from "@tanstack/react-query"
import { useEffect, useState } from "react"
import {
  priorityKvApi,
  type PreviewPriorityKvRequest,
  type PreviewPriorityKvResponse,
} from "../api/priority-kv"

export const priorityKvQueryKeys = {
  preview: (profileId: number, body: PreviewPriorityKvRequest) =>
    [
      "priority-kv-preview",
      profileId,
      body.cultural_education_level ?? null,
      body.vocational_qualification ?? null,
      body.area_resolution_basis ?? null,
      body.permanent_commune_code ?? null,
      JSON.stringify(body.academic_history ?? []),
      // Phải đứng CUỐI: `sameArea` bỏ phần tử này.
      JSON.stringify(body.priority_object_codes ?? []),
    ] as const,
}

/**
 * Hai khoá có cùng dữ liệu quyết định khu vực không. Bỏ mã đối tượng ưu tiên: máy chủ không đọc nó khi tính khu vực và
 * khi xét ấn định tay còn hiệu lực (`kv_inputs_fingerprint`).
 */
const sameArea = (a: QueryKey, b: QueryKey) => hashKey(a.slice(0, -1)) === hashKey(b.slice(0, -1))

/**
 * Làm mới MỌI bản xem trước KV của một hồ sơ (mọi tổ hợp đầu vào). Q7 / bug P8 (26-11): sau khi LƯU hồ sơ hoặc "Ấn định KV thủ
 * công", khoá xem trước không đổi (cùng dữ liệu biểu mẫu) ⇒ thẻ KV giữ kết quả cũ cho tới khi làm mới. Một chỗ cho cả hai đường.
 */
export function invalidatePriorityKvPreview(queryClient: QueryClient, profileId: number): Promise<void> {
  return queryClient.invalidateQueries({
    predicate: (query) =>
      Array.isArray(query.queryKey) && query.queryKey[0] === "priority-kv-preview" && query.queryKey[1] === profileId,
  })
}

function useDebounced<T>(value: T, delay = 500): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(t)
  }, [value, delay])
  return debounced
}

/**
 * Live KV preview hook.
 *
 * `data` chỉ có khi máy chủ đã trả lời cho ĐÚNG trình độ, trường và xã đang có trên form; vừa đổi một trong ba thì
 * `undefined` tới khi có câu trả lời mới. Giữ kết quả cũ cho đỡ nháy từng làm thẻ hiện khu vực của lựa chọn trước ngay
 * dưới lựa chọn mới.
 *
 * `isRefreshing`: `data` còn đúng khu vực nhưng sắp được thay (tick đối tượng, duyệt minh chứng, lưu, ấn định tay) ⇒ nơi
 * gọi làm mờ, vì điểm trên thẻ có thể là điểm trước thao tác vừa rồi.
 *
 * @param profileId — admission profile ID
 * @param formState — current form snapshot (cultural/vocational/history/etc.)
 * @param enabled — opt-out flag (e.g., when form invalid)
 *
 * @example
 * const { data, isError, isRefreshing } = usePreviewPriorityKv(profileId, {
 *   cultural_education_level: useWatch({ control: form.control, name: "cultural_education_level" }),
 *   vocational_qualification: useWatch({ control: form.control, name: "vocational_qualification" }),
 *   academic_history: useWatch({ control: form.control, name: "academic_history" }),
 * })
 */
export function usePreviewPriorityKv(
  profileId: number,
  formState: PreviewPriorityKvRequest,
  enabled: boolean = true,
) {
  const debounced = useDebounced(formState, 500)
  const queryKey = priorityKvQueryKeys.preview(profileId, debounced)

  const query = useQuery<PreviewPriorityKvResponse>({
    queryKey,
    queryFn: () => priorityKvApi.preview(profileId, debounced),
    // Ô trình độ vừa được chọn mà thân yêu cầu (trễ 0,5 giây) còn trống thì chờ: gửi lúc ấy là một lượt gọi thừa. Còn ô
    // và thân cùng trống thì vẫn gọi, hồ sơ ngành sơ cấp không có trình độ.
    enabled: enabled && !!profileId && (!formState.cultural_education_level || !!debounced.cultural_education_level),
    staleTime: 0,
    // Tick đối tượng ưu tiên thì giữ kết quả đang hiện trong lúc tính lại: các ô tick nằm ngay dưới thẻ khu vực, thẻ co
    // giãn là ô nhảy khỏi con trỏ.
    placeholderData: (previous, previousQuery) =>
      previousQuery && sameArea(previousQuery.queryKey, queryKey) ? previous : undefined,
    retry: 1,
  })

  const formKey = priorityKvQueryKeys.preview(profileId, formState)
  const isCurrent = sameArea(queryKey, formKey)
  const data = isCurrent && query.isSuccess ? query.data : undefined
  return {
    data,
    isError: isCurrent && query.isError,
    isRefreshing: !!data && (query.isFetching || hashKey(queryKey) !== hashKey(formKey)),
  }
}
