// src/components/kpi/useUnitPlanDraft.ts
"use client";

import { useState } from "react";

import { useKpiPlanPreview } from "@/hooks/useKpiPlanning";
import { useDebouncedValue } from "@/lib/hooks/use-debounced-value";
import { useKpiCatalog } from "@/lib/hooks/use-kpi-catalog";
import {
  DEFAULT_SEASONAL_WEIGHTS,
  type KpiPlan,
  type KpiPlanCreate,
  type KpiPlanPreviewRequest,
  type KpiPlanUpdate,
} from "@/types/kpi-planning.types";
import { parseNumber } from "./NumberField";
import { useStandingError } from "./useStandingError";

/** Ô nhập giữ nguyên chữ người dùng gõ; tỷ trọng tính bằng phần trăm. */
export interface UnitPlanFieldValues {
  target: string;
  sla: string;
  hours: string;
  weights: string[];
}

interface Input {
  /** `null` = chưa chọn đơn vị. */
  unitId: number | null;
  fiscalYear: number;
  /** Có thì đang sửa, không thì đang lập mới. */
  plan?: KpiPlan;
  /** Đang lưu hoặc vừa lưu xong: kế hoạch máy chủ vừa báo có là chính bản nháp này. */
  saving?: boolean;
}

/** Hai số lẻ phần trăm là đủ bốn số lẻ máy chủ lưu, nên đọc ra ghi lại không lệch. */
export function toPercents(weights: readonly number[]): string[] {
  return weights.map((w) => String(Math.round(w * 10_000) / 100));
}

/** Giữ tỷ lệ giữa các tháng, đưa tổng về đúng 100%. */
export function balancePercents(percents: readonly string[]): string[] {
  const numbers = percents.map((text) => Math.max(0, Number(text) || 0));
  const total = numbers.reduce((sum, n) => sum + n, 0);
  if (total === 0) return toPercents(DEFAULT_SEASONAL_WEIGHTS);
  const scaled = numbers.map((n) => Math.round((n / total) * 10_000));
  const peak = scaled.indexOf(Math.max(...scaled));
  scaled[peak] += 10_000 - scaled.reduce((sum, n) => sum + n, 0);
  return scaled.map((n) => String(n / 100));
}

/**
 * Bản nháp của một kế hoạch đơn vị, dùng chung cho lập mới và sửa.
 *
 * Sửa thì chỉ gửi ô người dùng đã chạm vào. Số xem trước do máy chủ tính.
 */
export function useUnitPlanDraft({
  unitId,
  fiscalYear,
  plan,
  saving = false,
}: Input) {
  const { catalogMap } = useKpiCatalog();
  const defaultOf = (code: string) => catalogMap.get(code)?.default_value ?? "";

  const savedWeights = toPercents(plan?.seasonal_weights ?? DEFAULT_SEASONAL_WEIGHTS);
  const [edits, setEdits] = useState<Partial<UnitPlanFieldValues>>({});
  const values: UnitPlanFieldValues = {
    target: plan ? String(plan.annual_enrollment_target) : "",
    sla: String(plan?.sla_target ?? defaultOf("sla_compliance_rate")),
    hours: String(plan?.response_time_target ?? defaultOf("response_time_hours")),
    weights: savedWeights,
    ...edits,
  };

  const target = parseNumber(values.target, { min: 1, max: 10_000, integer: true });
  const sla = parseNumber(values.sla, { min: 0, max: 100 });
  const hours = parseNumber(values.hours, { min: 1, max: 48 });
  const percents = values.weights
    .map((text) => parseNumber(text, { min: 0.01, max: 100 }))
    .filter((n) => n !== null);
  const weightsTotal = percents.reduce((sum, n) => sum + n, 0);
  const weightsValid =
    percents.length === values.weights.length &&
    weightsTotal >= 99 &&
    weightsTotal <= 101;
  const seasonalWeights = edits.weights ? percents.map((n) => n / 100) : undefined;

  const request: KpiPlanPreviewRequest | null =
    unitId !== null && target !== null && weightsValid
      ? {
          unit_id: unitId,
          fiscal_year: fiscalYear,
          annual_enrollment_target: target,
          seasonal_weights: seasonalWeights,
        }
      : null;
  // Chờ bằng chuỗi: so theo nội dung, nên vẽ lại mà không đổi số thì không hỏi lại.
  const requestKey = JSON.stringify(request);
  const settledKey = useDebouncedValue(requestKey);
  const query = useKpiPlanPreview(
    JSON.parse(settledKey) as KpiPlanPreviewRequest | null,
  );
  const error = useStandingError(query, settledKey);
  // Câu hỏi đang chờ hay đã trả lời là đúng những số trong ô.
  const asked = request !== null && settledKey === requestKey;
  const upToDate = asked && !query.isPlaceholderData;
  const alreadyPlanned =
    !plan && !saving && upToDate && query.data?.current_annual_target != null;
  // Thiếu ngày lễ thì ngày công sai, máy chủ không cho chia chỉ tiêu ra các tháng. Sửa
  // riêng hai mức liên hệ thì không phải chia lại, vẫn lưu được.
  const splitsMonths =
    !plan ||
    target !== plan.annual_enrollment_target ||
    percents.some((n, i) => n !== Number(savedWeights[i]));
  const missingHolidays = splitsMonths && query.data?.holiday_warning != null;
  // Xem trước chạy đúng luật của lúc lưu: đã từ chối những số này thì lưu cũng bị từ chối.
  const refused = splitsMonths && asked && error?.response?.status === 400;

  const valid =
    unitId !== null &&
    target !== null &&
    sla !== null &&
    hours !== null &&
    weightsValid &&
    !alreadyPlanned &&
    !missingHolidays &&
    !refused;

  const newPlan: KpiPlanCreate | null = valid
    ? {
        unit_id: unitId,
        fiscal_year: fiscalYear,
        annual_enrollment_target: target,
        sla_target: sla,
        response_time_target: hours,
        seasonal_weights: seasonalWeights,
      }
    : null;
  const changes: Omit<KpiPlanUpdate, "reason"> | null =
    valid && Object.keys(edits).length > 0
      ? {
          annual_enrollment_target: edits.target === undefined ? undefined : target,
          sla_target: edits.sla === undefined ? undefined : sla,
          response_time_target: edits.hours === undefined ? undefined : hours,
          seasonal_weights: seasonalWeights,
        }
      : null;

  return {
    values,
    edit: (patch: Partial<UnitPlanFieldValues>) =>
      setEdits((current) => ({ ...current, ...patch })),
    isEditing: plan !== undefined,
    fiscalYear,
    invalid: {
      target: values.target !== "" && target === null,
      sla: sla === null,
      hours: hours === null,
      weights: !weightsValid,
    },
    weightsTotal,
    /** `null` = các ô chưa đủ để xem trước. */
    preview: request && {
      // Đang hỏi lại những số vừa bị từ chối thì chưa có bảng nào của chúng để xem.
      data: error && query.isPlaceholderData ? undefined : query.data,
      error,
      updating: !upToDate || query.isFetching,
      recheck: () => void query.refetch(),
    },
    alreadyPlanned,
    newPlan,
    changes,
  };
}

export type UnitPlanDraft = ReturnType<typeof useUnitPlanDraft>;
