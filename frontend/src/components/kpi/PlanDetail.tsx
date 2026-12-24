// src/components/kpi/PlanDetail.tsx
"use client";

import { Copy, Pencil, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { useKpiPlan, useRegeneratePlan } from "@/hooks/useKpiPlanning";
import { useKpiCoverage } from "@/hooks/useKpiSetup";
import { formatInt, formatPercent } from "@/lib/format";
import type { KpiPlan } from "@/types/kpi-planning.types";
import { ClonePlanDialog } from "./ClonePlanDialog";
import { PlanHistory } from "./PlanHistory";
import { PlanMonthsTable } from "./PlanMonthsTable";
import { UnitPlanDialog } from "./UnitPlanDialog";

/**
 * Một kế hoạch kèm tên và quyền lấy từ Bảng chỉ tiêu của năm ấy.
 *
 * Tiêu đề nằm ở nơi gọi: trang riêng và khung trượt đặt tiêu đề khác nhau.
 */
export function usePlanDetail(planId: number) {
  const { data: plan, error: planError } = useKpiPlan(planId);
  const { data: coverage, error: coverageError } = useKpiCoverage(
    plan?.fiscal_year ?? 0,
    plan !== undefined,
  );
  const error = planError ?? coverageError;
  if (!plan || !coverage) return { detail: undefined, error };

  const unit = coverage.units.find((u) => u.unit_id === plan.unit_id);
  const officer = unit?.officers.find((o) => o.officer_id === plan.officer_id);
  const unitName = unit?.unit_name ?? `Đơn vị ${plan.unit_id}`;
  return {
    detail: {
      plan,
      unitName,
      title:
        plan.officer_id === null
          ? `Kế hoạch năm ${plan.fiscal_year}: ${unitName}`
          : `Chỉ tiêu năm ${plan.fiscal_year}: ${officer?.officer_name ?? `Cán bộ ${plan.officer_id}`}`,
      openMonth: coverage.open_month,
      canAllocate: coverage.can_allocate,
    },
    error,
  };
}

export type PlanDetailData = NonNullable<ReturnType<typeof usePlanDetail>["detail"]>;

export function PlanDetail({ detail }: { detail: PlanDetailData }) {
  const { plan, unitName, openMonth, canAllocate } = detail;
  return (
    <div className="space-y-6">
      {plan.officer_id === null ? (
        <UnitPlanSummary plan={plan} unitName={unitName} canAllocate={canAllocate} />
      ) : (
        <p className="text-sm">
          {unitName} · chỉ tiêu cả năm{" "}
          <strong>{formatInt(plan.annual_enrollment_target)} em</strong>.{" "}
          <Link
            href={`/admin/kpi-setup?fiscal_year=${plan.fiscal_year}`}
            className="text-primary hover:underline"
          >
            Giao, sửa, trả về ở Bảng chỉ tiêu
          </Link>
        </p>
      )}
      <PlanMonthsTable
        plan={plan}
        openMonth={openMonth}
        canEditWorkingDays={canAllocate}
      />
      <PlanHistory planId={plan.id} />
    </div>
  );
}

function UnitPlanSummary({
  plan,
  unitName,
  canAllocate,
}: {
  plan: KpiPlan;
  unitName: string;
  canAllocate: boolean;
}) {
  const [dialog, setDialog] = useState<"edit" | "clone" | null>(null);
  const regenerate = useRegeneratePlan(plan.id);
  const close = () => setDialog(null);

  return (
    <div className="space-y-3">
      <dl className="grid gap-3 text-sm sm:grid-cols-3">
        <Figure
          label="Chỉ tiêu cả năm"
          value={`${formatInt(plan.annual_enrollment_target)} em`}
        />
        <Figure label="Liên hệ đúng hạn, SLA" value={formatPercent(plan.sla_target)} />
        <Figure label="Thời gian phản hồi" value={`${plan.response_time_target} giờ`} />
      </dl>
      {canAllocate && (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" onClick={() => setDialog("edit")}>
            <Pencil aria-hidden="true" className="h-4 w-4" />
            Sửa kế hoạch
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={regenerate.isPending}
            onClick={() => regenerate.mutate()}
          >
            <RefreshCw aria-hidden="true" className="h-4 w-4" />
            Đếm lại ngày công và số ước tính
          </Button>
          <Button size="sm" variant="outline" onClick={() => setDialog("clone")}>
            <Copy aria-hidden="true" className="h-4 w-4" />
            Chép sang năm khác
          </Button>
        </div>
      )}
      {dialog === "edit" && (
        <UnitPlanDialog
          unitId={plan.unit_id}
          unitName={unitName}
          fiscalYear={plan.fiscal_year}
          plan={plan}
          onClose={close}
        />
      )}
      {dialog === "clone" && (
        <ClonePlanDialog plan={plan} unitName={unitName} onClose={close} />
      )}
    </div>
  );
}

function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="text-lg font-semibold tabular-nums">{value}</dd>
    </div>
  );
}
