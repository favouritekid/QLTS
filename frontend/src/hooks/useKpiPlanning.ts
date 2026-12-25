// src/hooks/useKpiPlanning.ts
// Kế hoạch chỉ tiêu: lập, sửa, giao, trả về, ghi đè tháng, lịch nghỉ.
"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import type { AxiosError } from "axios";

import { api } from "@/lib/api/client";
import type {
  AllocateRequest,
  AllocateResponse,
  AllocationSuggestion,
  BatchOverrideRequest,
  Holiday,
  HolidayCreate,
  HolidayListResponse,
  HolidayStatus,
  HolidayUpdate,
  KpiPlan,
  KpiPlanCreate,
  KpiPlanHistoryEntry,
  KpiPlanListResponse,
  KpiPlanMonth,
  KpiPlanPreviewRequest,
  KpiPlanPreviewResponse,
  KpiPlanUpdate,
  ReleaseRequest,
  ReleaseResponse,
  WorkingDaysOverrideRequest,
} from "@/types/kpi-planning.types";
import { useKpiMutation } from "./useKpiMutation";

const BASE = "/api/admin/kpi-planning";

export const kpiPlanningKeys = {
  all: ["kpi-planning"] as const,
  plans: (filters: KpiPlanFilters) =>
    [...kpiPlanningKeys.all, "plans", filters] as const,
  plan: (planId: number) => [...kpiPlanningKeys.all, "plan", planId] as const,
  history: (planId: number) =>
    [...kpiPlanningKeys.all, "history", planId] as const,
  preview: (request: KpiPlanPreviewRequest | null) =>
    [...kpiPlanningKeys.all, "preview", request] as const,
  suggestion: (planId: number, params: SuggestionParams) =>
    [...kpiPlanningKeys.all, "suggestion", planId, params] as const,
  holidays: (year: number) =>
    [...kpiPlanningKeys.all, "holidays", year] as const,
  holidayStatus: (year: number) =>
    [...kpiPlanningKeys.all, "holiday-status", year] as const,
};

// =============================================================================
// KẾ HOẠCH
// =============================================================================

export interface KpiPlanFilters {
  fiscal_year: number;
  /** Bỏ kế hoạch của từng cán bộ. */
  unit_plans_only?: boolean;
  skip?: number;
  limit?: number;
}

export function useKpiPlans(filters: KpiPlanFilters) {
  return useQuery<KpiPlanListResponse, AxiosError>({
    queryKey: kpiPlanningKeys.plans(filters),
    queryFn: async () => {
      const res = await api.get<KpiPlanListResponse>(`${BASE}/plans`, {
        params: filters,
      });
      return res.data;
    },
  });
}

/** Mở ra là hỏi lại: hộp sửa điền sẵn theo số này, gửi số cũ là đè mất phần người khác sửa. */
export function useKpiPlan(planId: number, enabled = true) {
  return useQuery<KpiPlan, AxiosError>({
    queryKey: kpiPlanningKeys.plan(planId),
    queryFn: async () =>
      (await api.get<KpiPlan>(`${BASE}/plans/${planId}`)).data,
    staleTime: 0,
    enabled,
  });
}

/** Ai đã đổi gì, lúc nào, vì sao. Kế hoạch đơn vị thì kèm mọi cán bộ của đơn vị. */
export function useKpiPlanHistory(planId: number, enabled = true) {
  return useQuery<KpiPlanHistoryEntry[], AxiosError>({
    queryKey: kpiPlanningKeys.history(planId),
    queryFn: async () =>
      (await api.get<KpiPlanHistoryEntry[]>(`${BASE}/plans/${planId}/history`))
        .data,
    enabled,
  });
}

/**
 * Xem trước số sẽ lưu. `null` = chưa đủ dữ liệu để hỏi.
 *
 * Là truy vấn chứ không phải thao tác ghi, nên câu trả lời đến muộn không đè lên số của
 * yêu cầu mới hơn. Nút lưu khoá theo câu trả lời này, nên mở lại hộp thì hỏi lại: ngày lễ
 * hay kế hoạch có thể vừa được người khác sửa.
 */
export function useKpiPlanPreview(request: KpiPlanPreviewRequest | null) {
  return useQuery<KpiPlanPreviewResponse, AxiosError>({
    queryKey: kpiPlanningKeys.preview(request),
    queryFn: async () =>
      (
        await api.post<KpiPlanPreviewResponse>(
          `${BASE}/plans/preview`,
          request,
        )
      ).data,
    enabled: request !== null,
    staleTime: 0,
    placeholderData: keepPreviousData,
    retry: false,
  });
}

export function useCreatePlan() {
  return useKpiMutation<KpiPlan, KpiPlanCreate>({
    mutationFn: async (data) =>
      (await api.post<KpiPlan>(`${BASE}/plans`, data)).data,
    success: "Đã lập kế hoạch",
    failure: "Không lập được kế hoạch",
  });
}

export function useUpdatePlan(planId: number) {
  return useKpiMutation<KpiPlan, KpiPlanUpdate>({
    mutationFn: async (data) =>
      (await api.put<KpiPlan>(`${BASE}/plans/${planId}`, data)).data,
    success: "Đã lưu kế hoạch",
    failure: "Không lưu được kế hoạch",
  });
}

export function useDeletePlan() {
  return useKpiMutation<void, { planId: number; reason: string }>({
    mutationFn: async ({ planId, reason }) => {
      await api.delete(`${BASE}/plans/${planId}`, { data: { reason } });
    },
    success: "Đã xoá kế hoạch",
    failure: "Không xoá được kế hoạch",
  });
}

export function useClonePlan() {
  return useKpiMutation<KpiPlan, { planId: number; fiscal_year: number }>({
    mutationFn: async ({ planId, fiscal_year }) =>
      (
        await api.post<KpiPlan>(`${BASE}/plans/${planId}/clone`, {
          fiscal_year,
        })
      ).data,
    success: (plan) => `Đã chép kế hoạch sang năm ${plan.fiscal_year}`,
    failure: "Không chép được kế hoạch",
  });
}

export function useRegeneratePlan(planId: number) {
  return useKpiMutation<KpiPlan>({
    mutationFn: async () =>
      (await api.post<KpiPlan>(`${BASE}/plans/${planId}/regenerate`)).data,
    success: "Đã đếm lại ngày công và số ước tính",
    failure: "Không tính lại được",
  });
}

// =============================================================================
// CHỈ TIÊU CỦA CÁN BỘ
// =============================================================================

export interface SuggestionParams {
  from_month: number;
  /** Bỏ trống thì máy chọn người chưa được giao. */
  officer_ids?: number[];
}

/** Gợi ý chia đều phần các tháng còn lại. Chỉ đọc, chưa lưu gì. */
export function useAllocationSuggestion(
  planId: number,
  params: SuggestionParams,
  enabled = true,
) {
  return useQuery<AllocationSuggestion, AxiosError>({
    queryKey: kpiPlanningKeys.suggestion(planId, params),
    queryFn: async () => {
      const res = await api.get<AllocationSuggestion>(
        `${BASE}/plans/${planId}/allocations/suggestion`,
        // FastAPI đọc danh sách theo tham số lặp lại, không theo `officer_ids[]`.
        { params, paramsSerializer: { indexes: null } },
      );
      return res.data;
    },
    enabled,
    // Mỗi lần mở hộp là một lần hỏi lại: gợi ý cũ có thể vượt phần còn giao được.
    gcTime: 0,
    placeholderData: keepPreviousData,
    retry: false,
  });
}

/** Giao mới, sửa, giao tiếp, lưu cả loạt chia đều: cùng một đường. */
export function useAllocateOfficers(unitPlanId: number) {
  return useKpiMutation<AllocateResponse, AllocateRequest>({
    mutationFn: async (data) =>
      (
        await api.post<AllocateResponse>(
          `${BASE}/plans/${unitPlanId}/allocations`,
          data,
        )
      ).data,
    success: (result) =>
      result.changed > 0
        ? `Đã giao chỉ tiêu cho ${result.changed} cán bộ`
        : "Chỉ tiêu không đổi",
    failure: "Không giao được chỉ tiêu",
  });
}

export function useReleaseOfficer(officerPlanId: number) {
  return useKpiMutation<ReleaseResponse, ReleaseRequest>({
    mutationFn: async (data) =>
      (
        await api.post<ReleaseResponse>(
          `${BASE}/plans/${officerPlanId}/release`,
          data,
        )
      ).data,
    success: (result) =>
      result.returned > 0
        ? `Đã trả ${result.returned} em về đơn vị từ tháng ${result.from_month}`
        : `Đã ngừng giao từ tháng ${result.from_month}, chỉ tiêu năm giữ nguyên ${result.kept} em`,
    failure: "Không trả về được",
  });
}

// =============================================================================
// GHI ĐÈ THÁNG
// =============================================================================

/** Một tháng hay nhiều tháng đều đi đường này; cả loạt được hoặc cả loạt không. */
export function useOverrideMonths() {
  return useKpiMutation<{ updated: number }, BatchOverrideRequest>({
    mutationFn: async (data) =>
      (await api.put<{ updated: number }>(`${BASE}/months/batch-override`, data))
        .data,
    success: (result) => `Đã đặt mục tiêu cho ${result.updated} tháng`,
    failure: "Không đặt được mục tiêu",
  });
}

/** Bỏ mọi số đặt tay của một tháng; ngày công thì chỉ quản trị bỏ được. */
export function useResetMonthOverride() {
  return useKpiMutation<KpiPlanMonth, number>({
    mutationFn: async (monthId) =>
      (
        await api.post<KpiPlanMonth>(`${BASE}/months/${monthId}/reset`, {
          fields: null,
        })
      ).data,
    success: "Đã bỏ số đặt tay",
    failure: "Không bỏ được số đặt tay",
  });
}

export function useOverrideWorkingDays() {
  return useKpiMutation<
    KpiPlanMonth,
    { monthId: number; data: WorkingDaysOverrideRequest }
  >({
    mutationFn: async ({ monthId, data }) =>
      (
        await api.put<KpiPlanMonth>(
          `${BASE}/months/${monthId}/working-days`,
          data,
        )
      ).data,
    success: "Đã lưu ngày công",
    failure: "Không lưu được ngày công",
  });
}

// =============================================================================
// LỊCH NGHỈ
// =============================================================================

export function useHolidayStatus(year: number, enabled = true) {
  return useQuery<HolidayStatus, AxiosError>({
    queryKey: kpiPlanningKeys.holidayStatus(year),
    queryFn: async () =>
      (await api.get<HolidayStatus>(`${BASE}/holidays/status/${year}`)).data,
    enabled,
  });
}

export function useHolidays(year: number, enabled = true) {
  return useQuery<HolidayListResponse, AxiosError>({
    queryKey: kpiPlanningKeys.holidays(year),
    queryFn: async () =>
      (
        await api.get<HolidayListResponse>(`${BASE}/holidays`, {
          params: { year },
        })
      ).data,
    enabled,
  });
}

export function useCreateHoliday() {
  return useKpiMutation<Holiday, HolidayCreate>({
    mutationFn: async (data) =>
      (await api.post<Holiday>(`${BASE}/holidays`, data)).data,
    success: "Đã thêm ngày nghỉ",
    failure: "Không thêm được ngày nghỉ",
  });
}

export function useUpdateHoliday() {
  return useKpiMutation<Holiday, { id: number; data: HolidayUpdate }>({
    mutationFn: async ({ id, data }) =>
      (await api.put<Holiday>(`${BASE}/holidays/${id}`, data)).data,
    success: "Đã lưu ngày nghỉ",
    failure: "Không lưu được ngày nghỉ",
  });
}

export function useDeleteHoliday() {
  return useKpiMutation<void, number>({
    mutationFn: async (id) => {
      await api.delete(`${BASE}/holidays/${id}`);
    },
    success: "Đã xoá ngày nghỉ",
    failure: "Không xoá được ngày nghỉ",
  });
}

export function useSeedHolidays() {
  return useKpiMutation<{ year: number; seeded: number }, number>({
    mutationFn: async (year) =>
      (
        await api.post<{ year: number; seeded: number }>(
          `${BASE}/holidays/seed/${year}`,
        )
      ).data,
    success: (result) =>
      `Đã thêm ${result.seeded} ngày nghỉ cố định của năm ${result.year}`,
    failure: "Không thêm được ngày nghỉ",
  });
}
