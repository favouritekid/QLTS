// src/components/kpi/PlanMonthsTable.tsx
"use client";

import { Pencil, RotateCcw } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useResetMonthOverride } from "@/hooks/useKpiPlanning";
import { formatInt, formatPercent } from "@/lib/format";
import type { KpiPlan, KpiPlanMonth } from "@/types/kpi-planning.types";
import { MonthTargetsDialog, WorkingDaysDialog } from "./MonthTargetsDialog";

interface Props {
  plan: KpiPlan;
  /** Tháng sớm nhất còn sửa được; `null` = năm đã đóng. */
  openMonth: number | null;
  /** Ngày công chỉ quản trị đặt và bỏ. */
  canEditWorkingDays: boolean;
}

const orDash = (value: number | null, format: (n: number) => string) =>
  value === null ? "—" : format(value);

/** 12 tháng của một kế hoạch: mục tiêu ở trên, thực đạt ở dưới. */
export function PlanMonthsTable({ plan, openMonth, canEditWorkingDays }: Props) {
  const [selected, setSelected] = useState<number[]>([]);
  const [settingTargets, setSettingTargets] = useState(false);
  const [workingDaysOf, setWorkingDaysOf] = useState<KpiPlanMonth | null>(null);
  const reset = useResetMonthOverride();

  const isUnitPlan = plan.officer_id === null;
  const months = [...plan.months].sort((a, b) => a.month - b.month);
  const canEdit = (m: KpiPlanMonth) =>
    openMonth !== null && m.month >= openMonth && m.weight > 0;
  const canClear = (m: KpiPlanMonth) =>
    canEdit(m) &&
    Object.keys(m.overridden_fields).some(
      (name) => canEditWorkingDays || name !== "working_days",
    );
  const editable = months.filter(canEdit);
  const chosen = editable.filter((m) => selected.includes(m.id));

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <Button
          size="sm"
          variant="outline"
          disabled={chosen.length === 0}
          onClick={() => setSettingTargets(true)}
        >
          Đặt mục tiêu cho {chosen.length} tháng
        </Button>
        <p className="text-xs text-muted-foreground">
          {isUnitPlan
            ? "Số in đậm là mức đặt tay cho MỖI cán bộ của đơn vị. Số mờ là máy ước tính cho cả đơn vị."
            : "Số in đậm là mức đặt tay cho cán bộ này. Số mờ là máy ước tính, không phải mục tiêu của cán bộ."}
        </p>
      </div>

      <div className="overflow-x-auto rounded-md border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-10">
                <Checkbox
                  aria-label="Chọn mọi tháng còn sửa được"
                  disabled={editable.length === 0}
                  checked={
                    chosen.length === 0
                      ? false
                      : chosen.length === editable.length || "indeterminate"
                  }
                  onCheckedChange={(checked) =>
                    setSelected(checked === true ? editable.map((m) => m.id) : [])
                  }
                />
              </TableHead>
              <TableHead>Tháng</TableHead>
              <TableHead className="text-right">Chỉ tiêu</TableHead>
              <TableHead className="text-right">Ngày công</TableHead>
              <TableHead className="text-right">Tư vấn mỗi ngày</TableHead>
              <TableHead className="text-right">Chuyển đổi</TableHead>
              <TableHead className="text-right">Chốt</TableHead>
              <TableHead className="text-right">Hiệu quả</TableHead>
              <TableHead className="text-right">Đúng hạn</TableHead>
              <TableHead>
                <span className="sr-only">Thao tác</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {months.map((m) => (
              <TableRow key={m.id}>
                <TableCell>
                  <Checkbox
                    aria-label={`Chọn tháng ${m.month}`}
                    disabled={!canEdit(m)}
                    checked={chosen.includes(m)}
                    onCheckedChange={(checked) =>
                      setSelected((old) =>
                        checked === true
                          ? [...old, m.id]
                          : old.filter((id) => id !== m.id),
                      )
                    }
                  />
                </TableCell>
                <TableCell className="font-medium">T{m.month}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {m.weight > 0 ? (
                    formatInt(m.enrollment_target)
                  ) : (
                    <span className="text-muted-foreground">Không giao</span>
                  )}
                  <Actual text={orDash(m.actual_enrollments, formatInt)} />
                </TableCell>
                <TableCell className="tabular-nums">
                  <div className="flex items-center justify-end gap-1">
                    <span
                      className={m.overridden_fields.working_days ? "font-semibold" : ""}
                    >
                      {m.working_days}
                    </span>
                    {canEditWorkingDays &&
                      (canEdit(m) ? (
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-7 w-7 p-0"
                          aria-label={`Sửa ngày công tháng ${m.month}`}
                          onClick={() => setWorkingDaysOf(m)}
                        >
                          <Pencil aria-hidden="true" className="h-3.5 w-3.5" />
                        </Button>
                      ) : (
                        // Chừa chỗ của nút để số các tháng thẳng cột.
                        <span className="w-7" />
                      ))}
                  </div>
                </TableCell>
                <TargetCell
                  value={orDash(m.consultations_daily, formatInt)}
                  overridden={m.overridden_fields.consultations_daily}
                  actual={orDash(m.actual_consultations_avg, formatInt)}
                />
                <TargetCell
                  value={orDash(m.conversion_rate, formatPercent)}
                  overridden={m.overridden_fields.conversion_rate}
                  actual={orDash(m.actual_conversion_rate, formatPercent)}
                />
                <TargetCell
                  value={orDash(m.win_rate, formatPercent)}
                  overridden={m.overridden_fields.win_rate}
                  actual={orDash(m.actual_win_rate, formatPercent)}
                />
                <TargetCell
                  value={orDash(m.consultation_effectiveness, formatPercent)}
                  overridden={m.overridden_fields.consultation_effectiveness}
                  actual={orDash(m.actual_consultation_effectiveness, formatPercent)}
                />
                <TableCell className="text-right tabular-nums">
                  {orDash(m.actual_sla_compliance_rate, formatPercent)}
                </TableCell>
                <TableCell className="text-right">
                  {canClear(m) && (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={reset.isPending}
                      title={m.override_reason ?? undefined}
                      onClick={() => reset.mutate(m.id)}
                    >
                      <RotateCcw aria-hidden="true" className="h-3.5 w-3.5" />
                      Bỏ số đặt tay
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      {settingTargets && (
        <MonthTargetsDialog
          months={chosen}
          forUnit={isUnitPlan}
          onClose={() => {
            setSettingTargets(false);
            setSelected([]);
          }}
        />
      )}
      {workingDaysOf && (
        <WorkingDaysDialog
          month={workingDaysOf}
          onClose={() => setWorkingDaysOf(null)}
        />
      )}
    </div>
  );
}

function Actual({ text }: { text: string }) {
  return (
    <span className="block text-xs text-muted-foreground">
      thực đạt {text}
    </span>
  );
}

function TargetCell({
  value,
  overridden = false,
  actual,
}: {
  value: string;
  overridden?: boolean;
  actual: string;
}) {
  return (
    <TableCell className="text-right tabular-nums">
      <span className={overridden ? "font-semibold" : "text-muted-foreground"}>
        {value}
        <span className="sr-only">{overridden ? " (đặt tay)" : " (ước tính)"}</span>
      </span>
      <Actual text={actual} />
    </TableCell>
  );
}
