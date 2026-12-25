// src/components/kpi/UnitPlanDialog.tsx
"use client";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { useCreatePlan, useKpiPlan, useUpdatePlan } from "@/hooks/useKpiPlanning";
import { parseApiError } from "@/lib/utils/api-errors";
import type { KpiPlan } from "@/types/kpi-planning.types";
import { KpiFormDialog } from "./KpiFormDialog";
import { UnitPlanFields } from "./UnitPlanFields";
import { useUnitPlanDraft } from "./useUnitPlanDraft";

interface Props {
  unitId: number;
  unitName: string;
  fiscalYear: number;
  /** Có thì sửa kế hoạch này, không thì lập mới. */
  plan?: KpiPlan;
  onClose: () => void;
}

export function UnitPlanDialog({
  unitId,
  unitName,
  fiscalYear,
  plan,
  onClose,
}: Props) {
  const create = useCreatePlan();
  const update = useUpdatePlan(plan?.id ?? 0);
  const draft = useUnitPlanDraft({
    unitId,
    fiscalYear,
    plan,
    saving: create.isPending,
  });

  const save = (reason: string) => {
    if (plan && draft.changes) {
      update.mutate({ ...draft.changes, reason }, { onSuccess: onClose });
    } else if (!plan && draft.newPlan) {
      create.mutate(draft.newPlan, { onSuccess: onClose });
    }
  };

  return (
    <KpiFormDialog
      title={`${plan ? "Sửa" : "Lập"} kế hoạch năm ${fiscalYear}`}
      description={unitName}
      confirmLabel={plan ? "Lưu" : "Lập kế hoạch"}
      askReason={plan !== undefined}
      disabled={(plan ? draft.changes : draft.newPlan) === null}
      pending={create.isPending || update.isPending}
      className="sm:max-w-3xl"
      onConfirm={save}
      onClose={onClose}
    >
      <UnitPlanFields draft={draft} />
    </KpiFormDialog>
  );
}

/** Sửa một kế hoạch theo mã: nội dung hỏi máy chủ lúc mở, không lấy lại của nơi gọi. */
export function EditUnitPlanDialog({
  planId,
  ...props
}: Omit<Props, "plan"> & { planId: number }) {
  const { data: plan, error } = useKpiPlan(planId);
  if (plan) return <UnitPlanDialog {...props} plan={plan} />;

  return (
    <Dialog open onOpenChange={(open) => !open && props.onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Sửa kế hoạch năm {props.fiscalYear}</DialogTitle>
          <DialogDescription>{props.unitName}</DialogDescription>
        </DialogHeader>
        {error ? (
          <p className="text-sm text-destructive">
            {parseApiError(error, "Không tải được kế hoạch")}
          </p>
        ) : (
          <Skeleton className="h-40 w-full" />
        )}
      </DialogContent>
    </Dialog>
  );
}
