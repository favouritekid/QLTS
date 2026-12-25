/**
 * React Query hook — live KV preview (Q9 #07 Phase D.4)
 *
 * Debounced auto-fetch khi candidate edit cultural/vocational/history.
 * Stale time 0 — always fresh per form state. Keep previous data trong khi
 * fetching để avoid flicker badge.
 */
import { useQuery, keepPreviousData, type QueryClient } from "@tanstack/react-query"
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
      JSON.stringify(body.priority_object_codes ?? []),
    ] as const,
}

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
 * @param profileId — admission profile ID
 * @param formState — current form snapshot (cultural/vocational/history/etc.)
 * @param enabled — opt-out flag (e.g., when form invalid)
 *
 * @example
 * const { data, isLoading } = usePreviewPriorityKv(profileId, {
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

  return useQuery<PreviewPriorityKvResponse>({
    queryKey: priorityKvQueryKeys.preview(profileId, debounced),
    queryFn: () => priorityKvApi.preview(profileId, debounced),
    // `enabled` của nơi gọi bật NGAY lúc chọn trình độ, còn thân yêu cầu trễ 0,5 giây: thiếu vế cuối thì có một
    // lượt gọi thừa với trình độ trống, máy chủ trả "chưa khai trình độ" và thẻ khu vực nháy sai.
    enabled: enabled && !!profileId && !!debounced.cultural_education_level,
    staleTime: 0,
    placeholderData: keepPreviousData,
    retry: 1,
  })
}
