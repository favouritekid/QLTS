// src/components/kpi/ClonePlanDialog.tsx
"use client";

import { useRouter } from "next/navigation";
import { useId, useState } from "react";

import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useClonePlan } from "@/hooks/useKpiPlanning";
import type { KpiPlan } from "@/types/kpi-planning.types";
import { KpiFormDialog } from "./KpiFormDialog";

interface Props {
  plan: KpiPlan;
  unitName: string;
  onClose: () => void;
}

/** Chép kế hoạch đơn vị sang năm nay hoặc năm sau, rồi mở bản vừa chép để sửa. */
export function ClonePlanDialog({ plan, unitName, onClose }: Props) {
  const router = useRouter();
  const yearId = useId();
  const thisYear = new Date().getFullYear();
  const years = [thisYear, thisYear + 1].filter((y) => y !== plan.fiscal_year);
  const [year, setYear] = useState(years[years.length - 1]);
  const clone = useClonePlan();

  return (
    <KpiFormDialog
      title={`Chép kế hoạch năm ${plan.fiscal_year}`}
      description={`${unitName}. Chép chỉ tiêu năm, tỷ trọng tháng, mục tiêu liên hệ đúng hạn và thời gian phản hồi. Không chép chỉ tiêu của cán bộ.`}
      confirmLabel="Chép"
      askReason={false}
      pending={clone.isPending}
      onConfirm={() =>
        clone.mutate(
          { planId: plan.id, fiscal_year: year },
          {
            onSuccess: (created) => {
              onClose();
              router.push(`/admin/kpi-planning/${created.id}`);
            },
          },
        )
      }
      onClose={onClose}
    >
      <div className="space-y-2">
        <Label htmlFor={yearId}>Sang năm</Label>
        <Select value={String(year)} onValueChange={(v) => setYear(Number(v))}>
          <SelectTrigger id={yearId} className="w-[140px]">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {years.map((y) => (
              <SelectItem key={y} value={String(y)}>
                Năm {y}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    </KpiFormDialog>
  );
}
