"use client";

import { useState } from "react";

import { KpiFormDialog } from "@/components/kpi/KpiFormDialog";
import { useReleaseOfficer } from "@/hooks/useKpiPlanning";
import type { OfficerCoverage } from "@/types/kpi-setup.types";
import { describeHolding, describeTargetChange } from "./describe-remaining";
import { MonthSelect } from "./MonthSelect";
import { ChangedNotice, useSeenNumbers } from "./seen-numbers";

interface Props {
  unitName: string;
  officer: OfficerCoverage;
  officerPlanId: number;
  /** Đã trả hết: người đã chuyển đi thì mất dòng, giao lại thì thành một kế hoạch khác. */
  planGone: boolean;
  openMonth: number;
  defaultMonth: number;
  onClose: () => void;
}

/** Trả phần các tháng còn lại về đơn vị, để giao lại cho người khác. */
export function ReleaseDialog({
  unitName,
  officer,
  officerPlanId,
  planGone,
  openMonth,
  defaultMonth,
  onClose,
}: Props) {
  const current = officer.annual_target ?? 0;
  // `null` = chưa chọn, theo tháng máy chủ gợi ý.
  const [month, setMonth] = useState<number | null>(null);
  const fromMonth = month ?? defaultMonth;
  const release = useReleaseOfficer(officerPlanId);
  const saving = release.isPending || release.isSuccess;
  const { seen, changed, accept } = useSeenNumbers(saving ? undefined : current);
  const gone = !saving && planGone;
  const describeHeld = () => {
    if (gone)
      return "Chỉ tiêu mà hộp này đang mở đã được trả hết về đơn vị. Đóng hộp rồi xem lại bảng.";
    if (officer.held_target > 0)
      return `${describeHolding(officer, openMonth)} Phần trả về giao lại được cho người khác.`;
    if (officer.is_holding)
      return "Các tháng còn lại là 0 em nhưng vẫn đang giao cho cán bộ này. Trả về thì đơn vị khác mới giao được cho cán bộ ấy.";
    return `Cán bộ này không còn giữ chỉ tiêu nào từ tháng ${openMonth}.`;
  };

  return (
    <KpiFormDialog
      title="Trả chỉ tiêu về đơn vị"
      description={`${officer.officer_name} · ${unitName}`}
      confirmLabel="Trả về đơn vị"
      disabled={!officer.is_holding || gone || changed}
      pending={release.isPending}
      onConfirm={(reason) =>
        release.mutate(
          { from_month: fromMonth, current_target: current, reason },
          { onSuccess: onClose },
        )
      }
      onClose={onClose}
    >
      <p className="text-sm text-muted-foreground">{describeHeld()}</p>
      {changed && !gone && (
        <ChangedNotice onAccept={accept}>
          {describeTargetChange(seen ?? 0, current)}
        </ChangedNotice>
      )}
      <MonthSelect
        label="Trả về từ tháng"
        openMonth={openMonth}
        value={fromMonth}
        onChange={setMonth}
        hint="Chỉ tiêu các tháng trước đó vẫn tính cho cán bộ này."
      />
    </KpiFormDialog>
  );
}
