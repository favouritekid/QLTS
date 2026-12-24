"use client";

import { useState } from "react";

import { KpiFormDialog } from "@/components/kpi/KpiFormDialog";
import { useReleaseOfficer } from "@/hooks/useKpiPlanning";
import { formatInt } from "@/lib/format";
import type { OfficerCoverage } from "@/types/kpi-setup.types";
import { MonthSelect } from "./MonthSelect";

interface Props {
  unitName: string;
  officer: OfficerCoverage;
  officerPlanId: number;
  openMonth: number;
  defaultMonth: number;
  onClose: () => void;
}

/** Trả phần các tháng còn lại về đơn vị, để giao lại cho người khác. */
export function ReleaseDialog({
  unitName,
  officer,
  officerPlanId,
  openMonth,
  defaultMonth,
  onClose,
}: Props) {
  const [fromMonth, setFromMonth] = useState(defaultMonth);
  const release = useReleaseOfficer(officerPlanId);
  const describeHeld = () => {
    if (officer.held_target > 0)
      return `Đang giữ ${formatInt(officer.held_target)} em từ tháng ${openMonth}. Phần trả về giao lại được cho người khác.`;
    if (officer.is_holding)
      return "Các tháng còn lại là 0 em nhưng vẫn đang giao cho cán bộ này. Trả về thì đơn vị khác mới giao được cho cán bộ ấy.";
    return `Cán bộ này không còn giữ chỉ tiêu nào từ tháng ${openMonth}.`;
  };

  return (
    <KpiFormDialog
      title="Trả chỉ tiêu về đơn vị"
      description={`${officer.officer_name} · ${unitName}`}
      confirmLabel="Trả về đơn vị"
      disabled={!officer.is_holding}
      pending={release.isPending}
      onConfirm={(reason) =>
        release.mutate({ from_month: fromMonth, reason }, { onSuccess: onClose })
      }
      onClose={onClose}
    >
      <p className="text-sm text-muted-foreground">{describeHeld()}</p>
      <MonthSelect
        label="Trả về từ tháng"
        openMonth={openMonth}
        value={fromMonth}
        onChange={setFromMonth}
        hint="Chỉ tiêu các tháng trước đó vẫn tính cho cán bộ này."
      />
    </KpiFormDialog>
  );
}
