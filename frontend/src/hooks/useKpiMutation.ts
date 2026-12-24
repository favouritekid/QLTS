// src/hooks/useKpiMutation.ts
"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { AxiosError } from "axios";
import { toast } from "sonner";

import { parseApiError } from "@/lib/utils/api-errors";

/** Mọi màn hình có số chỉ tiêu: kế hoạch, bảng chỉ tiêu, định mức, trang cán bộ. */
const KPI_QUERY_ROOTS = [["kpi-planning"], ["kpi-setup"], ["officer"]] as const;

interface KpiMutationOptions<TData, TVariables> {
  mutationFn: (variables: TVariables) => Promise<TData>;
  success: string | ((data: TData) => string);
  /** Câu dùng khi máy chủ không trả lý do. */
  failure: string;
}

/**
 * Khung chung của mọi thao tác ghi về chỉ tiêu, định mức, lịch nghỉ.
 *
 * Bị từ chối thì hiện nguyên lý do của máy chủ. Được hay không cũng tải lại mọi màn hình
 * chỉ tiêu: bị từ chối thường là vì số trên màn hình đã cũ.
 */
export function useKpiMutation<TData, TVariables = void>({
  mutationFn,
  success,
  failure,
}: KpiMutationOptions<TData, TVariables>) {
  const queryClient = useQueryClient();
  return useMutation<TData, AxiosError, TVariables>({
    mutationFn,
    onSuccess: (data) => {
      toast.success(typeof success === "function" ? success(data) : success);
    },
    onError: ({ response }) => {
      // Chỉ đưa câu trả lời, không đưa cả lỗi: mất mạng hay cổng chặn thì axios chỉ có một
      // câu tiếng Anh, khi ấy câu `failure` có ích hơn.
      toast.error(parseApiError({ response }, failure));
    },
    onSettled: () =>
      Promise.all(
        KPI_QUERY_ROOTS.map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      ),
  });
}
