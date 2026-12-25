"use client";

import { useState } from "react";

import { KpiFormDialog } from "@/components/kpi/KpiFormDialog";
import { NumberField, parseNumber } from "@/components/kpi/NumberField";
import { RecheckNotice } from "@/components/kpi/RecheckNotice";
import { useAllocateOfficers } from "@/hooks/useKpiPlanning";
import { formatInt } from "@/lib/format";
import { monthsFrom } from "@/types/kpi-planning.types";
import type { OfficerCoverage, UnitCoverage } from "@/types/kpi-setup.types";
import { ChangedNotice } from "./ChangedNotice";
import {
  describeHolding,
  describeMonthPassed,
  describeRemaining,
  describeTargetChange,
} from "./describe-remaining";
import { MonthSelect } from "./MonthSelect";

interface Props {
  unit: UnitCoverage;
  unitPlanId: number;
  officer: OfficerCoverage;
  openMonth: number;
  /** Bảng đang được hỏi lại. */
  checking: boolean;
  onRecheck: () => void;
  onClose: () => void;
}

/** Giao mới, sửa hay giao tiếp cho một cán bộ. */
export function OfficerTargetDialog({
  unit,
  unitPlanId,
  officer,
  openMonth,
  checking,
  onRecheck,
  onClose,
}: Props) {
  const current = officer.annual_target ?? 0;
  // Chỉ nhớ những gì người dùng đã nhập, còn lại theo bảng: giữ cả số điền sẵn thì bảng đổi
  // mà ô vẫn là số cũ, lưu là đè mất phần người khác vừa giao.
  const [typed, setTyped] = useState<string | null>(null);
  const text = typed ?? (current > 0 ? String(current) : "");
  const [month, setMonth] = useState(openMonth);
  const fromMonth = Math.max(month, openMonth);
  const [seen, setSeen] = useState(current);
  const allocate = useAllocateOfficers(unitPlanId);
  const saving = allocate.isPending || allocate.isSuccess;

  const changes: string[] = [];
  if (!saving) {
    if (month !== fromMonth) changes.push(describeMonthPassed(month, fromMonth));
    if (seen !== current) changes.push(describeTargetChange(seen, current));
  }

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
      disabled={target === null || tooMany || changes.length > 0}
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
          {describeHolding(officer, openMonth)}
        </p>
      )}
      <ChangedNotice
        changes={changes}
        onAccept={() => {
          setMonth(fromMonth);
          setSeen(current);
        }}
      />
      <NumberField
        label="Chỉ tiêu cả năm (em)"
        value={text}
        invalid={invalid || tooMany}
        min={1}
        max={10000}
        step={1}
        autoFocus
        onChange={setTyped}
        hint={
          invalid
            ? "Nhập số nguyên từ 1 tới 10.000."
            : !tooMany &&
              `Đơn vị còn giao được ${formatInt(available)} em cho cán bộ này. Sau khi lưu đơn vị ${describeRemaining(remaining + current - (target ?? 0))}.`
        }
      />
      {tooMany && (
        <RecheckNotice checking={checking} onRecheck={onRecheck}>
          {`Đơn vị chỉ còn giao được ${formatInt(available)} em cho cán bộ này.`}
        </RecheckNotice>
      )}
      <MonthSelect
        label="Áp dụng từ tháng"
        months={monthsFrom(openMonth)}
        value={fromMonth}
        onChange={setMonth}
        hint={
          current > 0
            ? "Chỉ tiêu các tháng trước đó giữ nguyên, phần còn lại chia vào các tháng từ mốc này."
            : "Các tháng trước đó không giao. Cả chỉ tiêu chia vào các tháng từ mốc này."
        }
      />
    </KpiFormDialog>
  );
}
