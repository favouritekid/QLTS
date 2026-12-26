// hooks/useKpiSetup.ts
// Bảng chỉ tiêu (chỉ đọc) và định mức. Lập, giao, sửa, trả về nằm ở `useKpiPlanning`.
"use client";

import { useQuery } from "@tanstack/react-query";
import type { AxiosError } from "axios";

import { api } from "@/lib/api/client";
import type { CoverageReport, KpiConfigItem } from "@/types/kpi-setup.types";
import { useKpiMutation } from "./useKpiMutation";

const CONFIGS = "/api/admin/kpi-config/configs";

export const kpiSetupKeys = {
  all: ["kpi-setup"] as const,
  coverage: (fiscalYear: number) =>
    [...kpiSetupKeys.all, "coverage", fiscalYear] as const,
  configs: (filters: KpiConfigFilters) =>
    [...kpiSetupKeys.all, "configs", filters] as const,
};

interface CoverageOptions {
  enabled?: boolean;
  /** Số đã tải quá chừng này thì màn hình mở ra sẽ hỏi lại. */
  staleTime?: number;
}

export function useKpiCoverage(
  fiscalYear: number,
  { enabled = true, staleTime = 2 * 60 * 1000 }: CoverageOptions = {},
) {
  return useQuery<CoverageReport, AxiosError>({
    queryKey: kpiSetupKeys.coverage(fiscalYear),
    queryFn: async () => {
      const res = await api.get<CoverageReport>("/api/admin/kpi-setup/coverage", {
        params: { fiscal_year: fiscalYear },
      });
      return res.data;
    },
    staleTime,
    enabled,
  });
}

// =============================================================================
// ĐỊNH MỨC
// =============================================================================

export interface KpiConfigFilters {
  is_active: boolean;
}

export interface KpiConfigCreate {
  kpi_code: string;
  target_value: number;
  period_type: string;
  unit_id: number | null;
  officer_id: number | null;
}

export interface KpiConfigUpdate {
  target_value?: number;
  is_active?: boolean;
  reason: string;
}

export function useKpiConfigs(filters: KpiConfigFilters, enabled = true) {
  return useQuery<KpiConfigItem[], AxiosError>({
    queryKey: kpiSetupKeys.configs(filters),
    queryFn: async () => {
      const res = await api.get<KpiConfigItem[]>(CONFIGS, { params: filters });
      return res.data;
    },
    staleTime: 2 * 60 * 1000,
    enabled,
  });
}

export function useCreateKpiConfig() {
  return useKpiMutation<KpiConfigItem, KpiConfigCreate>({
    mutationFn: async (data) => (await api.post<KpiConfigItem>(CONFIGS, data)).data,
    success: "Đã thêm định mức",
    failure: "Không thêm được định mức",
  });
}

export function useUpdateKpiConfig() {
  return useKpiMutation<KpiConfigItem, { id: number; data: KpiConfigUpdate }>({
    mutationFn: async ({ id, data }) =>
      (await api.put<KpiConfigItem>(`${CONFIGS}/${id}`, data)).data,
    success: "Đã lưu định mức",
    failure: "Không lưu được định mức",
  });
}

export function useDeleteKpiConfig() {
  return useKpiMutation<void, { id: number; reason: string }>({
    mutationFn: async ({ id, reason }) => {
      await api.delete(`${CONFIGS}/${id}`, { data: { reason } });
    },
    success: "Đã ngừng dùng định mức",
    failure: "Không ngừng được định mức",
  });
}
