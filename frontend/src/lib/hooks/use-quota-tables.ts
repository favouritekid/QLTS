/**
 * GĐ2-F1 — React Query cho bảng chỉ tiêu năm. Thành công ⇒ ghi thẳng phản hồi vào cache (máy chủ trả bảng mới); lỗi ⇒ làm
 * mới bảng (vd 409 `quota_table_stale`: người khác vừa sửa / khoá — cờ `available_actions` có thể đã đổi).
 *
 * Lần tải lại do lỗi trước có thể VẪN đang chạy khi lần ghi sau thành công ⇒ bỏ nó trước khi ghi cache: kết quả đọc từ trước
 * lúc ghi mà về sau sẽ đè bảng mới bằng bảng cũ, hoặc gắn lỗi 404 "chưa có bảng" lên bảng vừa tạo.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"

import { quotaTablesApi } from "@/lib/api/quota-tables"
import type { QuotaTableLock, QuotaTableOut, QuotaTablePut, QuotaTableUnlock } from "@/lib/zod/quota-tables"

export const quotaTableKeys = {
  all: ["quota-tables"] as const,
  detail: (year: number) => ["quota-tables", year] as const,
}

export function useQuotaTable(year: number) {
  return useQuery<QuotaTableOut>({
    queryKey: quotaTableKeys.detail(year),
    queryFn: () => quotaTablesApi.get(year),
    // 404 = năm chưa có bảng (mã riêng `quota_table_not_found`, trạng thái hợp lệ) HOẶC cổng Thư ký (chưa được gán — thân chung),
    // 403 = vai bị Casbin chặn: không thử lại.
    retry: false,
  })
}

function useQuotaTableMutation<TBody>(year: number, call: (year: number, body: TBody) => Promise<QuotaTableOut>) {
  const queryClient = useQueryClient()
  return useMutation<QuotaTableOut, Error, TBody>({
    mutationFn: (body) => call(year, body),
    onSuccess: async (table) => {
      await queryClient.cancelQueries({ queryKey: quotaTableKeys.detail(year) })
      queryClient.setQueryData(quotaTableKeys.detail(year), table)
    },
    onError: () => {
      queryClient.invalidateQueries({ queryKey: quotaTableKeys.detail(year) })
    },
  })
}

export function useSaveQuotaTable(year: number) {
  return useQuotaTableMutation<QuotaTablePut>(year, quotaTablesApi.put)
}

export function useLockQuotaTable(year: number) {
  return useQuotaTableMutation<QuotaTableLock>(year, quotaTablesApi.lock)
}

export function useUnlockQuotaTable(year: number) {
  return useQuotaTableMutation<QuotaTableUnlock>(year, quotaTablesApi.unlock)
}
