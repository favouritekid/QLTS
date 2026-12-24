"use client";

import { useState } from "react";

import { KpiFormDialog } from "@/components/kpi/KpiFormDialog";
import { NumberField, parseNumber } from "@/components/kpi/NumberField";
import { useAllocateOfficers } from "@/hooks/useKpiPlanning";
import { formatInt } from "@/lib/format";
import type { OfficerCoverage, UnitCoverage } from "@/types/kpi-setup.types";
import { describeRemaining } from "./describe-remaining";
import { MonthSelect } from "./MonthSelect";

interface Props {
  unit: UnitCoverage;
  unitPlanId: number;
  officer: OfficerCoverage;
  openMonth: number;
  onClose: () => void;
}

/** Giao mới, sửa hay giao tiếp cho một cán bộ. */
export function OfficerTargetDialog({
  unit,
  unitPlanId,
  officer,
  openMonth,
  onClose,
}: Props) {
  const current = officer.annual_target ?? 0;
  const [text, setText] = useState(current > 0 ? String(current) : "");
  const [fromMonth, setFromMonth] = useState(openMonth);
  const allocate = useAllocateOfficers(unitPlanId);

  const target = parseNumber(text, { min: 1, max: 10_000, integer: true });
  const invalid = text !== "" && target === null;
  const remaining = unit.remaining_target ?? 0;
  // Đơn vị đang giao vượt thì vẫn hạ được từng người, chỉ không nâng thêm.
  const available = current + Math.max(remaining, 0);
  const tooMany = (target ?? 0) > available;

  return (
    <KpiFormDialog
      title={officer.plan_id === null ? "Giao chỉ tiêu" : "Sửa chỉ tiêu"}
      description={`${officer.officer_name} · ${unit.unit_name}`}
      confirmLabel="Lưu"
      disabled={target === null || (target === current && fromMonth === openMonth)}
      pending={allocate.isPending}
      onConfirm={(reason) => {
        if (target === null) return;
        allocate.mutate(
          {
            from_month: fromMonth,
            items: [
              {
                officer_id: officer.officer_id,
                annual_target: target,
                current_target: current,
              },
            ],
            reason,
          },
          { onSuccess: onClose },
        );
      }}
      onClose={onClose}
    >
      {current > 0 && (
        <p className="text-sm text-muted-foreground">
          Đang có {formatInt(current)} em cả năm, trong đó còn giữ{" "}
          {formatInt(officer.held_target)} em từ tháng {openMonth}.
        </p>
      )}
      <NumberField
        label="Chỉ tiêu cả năm (em)"
        value={text}
        invalid={invalid || tooMany}
        min={1}
        max={10000}
        step={1}
        autoFocus
        onChange={setText}
        hint={
          invalid
            ? "Nhập số nguyên từ 1 tới 10.000."
            : tooMany
              ? `Đơn vị chỉ còn giao được ${formatInt(available)} em cho cán bộ này.`
              : `Đơn vị còn giao được ${formatInt(available)} em cho cán bộ này. Sau khi lưu đơn vị ${describeRemaining(remaining + current - (target ?? 0))}.`
        }
      />
      <MonthSelect
        label="Áp dụng từ tháng"
        openMonth={openMonth}
        value={fromMonth}
        onChange={setFromMonth}
        hint={
          current > 0
            ? "Chỉ tiêu các tháng trước đó giữ nguyên, phần còn lại chia vào các tháng từ mốc này."
            : "Các tháng trước đó không giao. Cả chỉ tiêu chia vào các tháng từ mốc này."
        }
      />
    </KpiFormDialog>
  );
}
