// src/components/officer/dashboard/MonthlyBreakdownCard.tsx
/**
 * Gap 2+3: Monthly KPI Plan Breakdown Card
 * Collapsed by default, full-width, shows 12-month target vs actual.
 * Gap 3: consultation daily target vs actual with achievement coloring.
 */

"use client";

import { useState } from "react";
import { ChevronDown, ChevronUp, CalendarDays } from "lucide-react";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { formatNgayVN } from "@/lib/utils/vn-date";
import type { OfficerKpiPlanResponse } from "@/lib/api/officer";

interface MonthlyBreakdownCardProps {
  plan: OfficerKpiPlanResponse | null | undefined;
  isLoading?: boolean;
  /** Controlled expanded state (synced to URL by parent). Falls back to internal state if omitted. */
  expanded?: boolean;
  onExpandedChange?: (expanded: boolean) => void;
}

const MONTH_NAMES = [
  "Tháng 1", "Tháng 2", "Tháng 3", "Tháng 4",
  "Tháng 5", "Tháng 6", "Tháng 7", "Tháng 8",
  "Tháng 9", "Tháng 10", "Tháng 11", "Tháng 12",
];

function fmtNum(n: number | null | undefined): string {
  if (n == null) return "—";
  return n.toLocaleString("vi-VN", { maximumFractionDigits: 1 });
}

function fmtPct(n: number | null | undefined): string {
  if (n == null) return "—";
  return n.toLocaleString("vi-VN", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + "%";
}

/**
 * Consultation achievement: actual_avg vs target daily.
 * Returns "met" | "near" | "behind" | null (no actual data).
 */
function consultationStatus(
  target: number | null | undefined,
  actualAvg: number | null | undefined,
): "met" | "near" | "behind" | null {
  if (actualAvg == null || target == null || target === 0) return null;
  const ratio = actualAvg / target;
  if (ratio >= 1) return "met";
  if (ratio >= 0.8) return "near";
  return "behind";
}

const STATUS_COLORS = {
  met: "text-success-600 dark:text-success-500",
  near: "text-warning-600 dark:text-warning-500",
  behind: "text-destructive",
} as const;

export function MonthlyBreakdownCard({ plan, isLoading, expanded: controlledExpanded, onExpandedChange }: MonthlyBreakdownCardProps) {
  const [internalExpanded, setInternalExpanded] = useState(false);
  const expanded = controlledExpanded ?? internalExpanded;
  const setExpanded = (v: boolean) => {
    setInternalExpanded(v);
    onExpandedChange?.(v);
  };

  // Don't render if no plan or loading
  if (isLoading || !plan) return null;

  const currentMonth = new Date().getMonth() + 1; // 1-based
  const currentYear = new Date().getFullYear();
  const isCurrentYear = plan.fiscal_year === currentYear;

  // Compute footer totals from displayed rows (must match table body)
  const hasTarget = plan.months.some((m) => m.enrollment_target != null);
  const hasActual = plan.months.some((m) => m.enrollment_actual != null);
  const hasConsult = plan.months.some((m) => m.consultations_monthly_total != null);
  const totalTarget = plan.months.reduce(
    (sum, m) => sum + (m.enrollment_target ?? 0), 0
  );
  const totalActual = plan.months.reduce(
    (sum, m) => sum + (m.enrollment_actual ?? 0), 0
  );
  const totalConsultMonthly = plan.months.reduce(
    (sum, m) => sum + (m.consultations_monthly_total ?? 0), 0
  );

  return (
    <Card className="border bg-card">
      <CardHeader className="p-0">
        <button
          type="button"
          onClick={() => setExpanded(!expanded)}
          className="flex items-center justify-between w-full px-4 py-3 text-left rounded-t-xl transition-colors hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
          aria-expanded={expanded}
          aria-label="Kế hoạch theo tháng"
        >
          <div className="flex items-center gap-2">
            <CalendarDays className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
            <span className="text-sm font-semibold">Kế hoạch theo tháng</span>
            <span className="text-xs text-muted-foreground">({plan.fiscal_year})</span>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-xs text-muted-foreground hidden sm:inline">
              {plan.annual_target != null
                ? `${plan.achieved_ytd}/${plan.annual_target} (${fmtPct(plan.progress_pct)})`
                : `Đã nhập học ${plan.achieved_ytd}, chưa giao chỉ tiêu`}
            </span>
            {expanded ? (
              <ChevronUp className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
            ) : (
              <ChevronDown className="h-4 w-4 text-muted-foreground" aria-hidden="true" />
            )}
          </div>
        </button>
      </CardHeader>

      {expanded && (
        <CardContent className="px-0 pb-0 pt-0">
          {/* Color legend */}
          <div className="flex flex-wrap items-center gap-x-5 gap-y-1 px-4 py-1.5 text-[11px] text-muted-foreground border-b" data-testid="monthly-legend">
            <span className="font-medium">Thực tế tuyển sinh:</span>
            <span className="flex items-center gap-1">
              <span className="inline-block w-2 h-2 rounded-full bg-success-500" aria-hidden="true" />
              Đạt
            </span>
            <span className="flex items-center gap-1">
              <span className="inline-block w-2 h-2 rounded-full bg-warning-500" aria-hidden="true" />
              Chưa đạt
            </span>
            <span className="mx-1 text-border">|</span>
            <span className="font-medium">TV/ngày:</span>
            <span className="flex items-center gap-1">
              <span className="inline-block w-2 h-2 rounded-full bg-success-500" aria-hidden="true" />
              Đạt
            </span>
            <span className="flex items-center gap-1">
              <span className="inline-block w-2 h-2 rounded-full bg-warning-500" aria-hidden="true" />
              Gần đạt (≥80%)
            </span>
            <span className="flex items-center gap-1">
              <span className="inline-block w-2 h-2 rounded-full bg-destructive" aria-hidden="true" />
              Cần cải thiện
            </span>
            <span className="mx-1 text-border">|</span>
            <span className="font-medium">Chuyển đổi, chốt:</span>
            <span>thực tế<span className="text-muted-foreground/60">/chỉ tiêu</span></span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-sm" data-testid="monthly-breakdown-table">
              <thead>
                <tr className="border-t border-b bg-muted/30">
                  <th className="px-4 py-2 text-left font-medium text-muted-foreground">Tháng</th>
                  <th className="px-3 py-2 text-right font-medium text-muted-foreground">CT Tuyển sinh</th>
                  <th className="px-3 py-2 text-right font-medium text-muted-foreground">Thực tế</th>
                  <th className="px-3 py-2 text-right font-medium text-muted-foreground">TV/ngày</th>
                  <th className="px-3 py-2 text-right font-medium text-muted-foreground">CT TV tháng</th>
                  <th className="px-3 py-2 text-right font-medium text-muted-foreground">Chuyển đổi</th>
                  <th className="px-3 py-2 text-right font-medium text-muted-foreground">Chốt</th>
                </tr>
              </thead>
              <tbody>
                {plan.months.map((m) => {
                  const isCurrent = isCurrentYear && m.month === currentMonth;
                  const isFutureYear = plan.fiscal_year > currentYear;
                  const isFuture = isFutureYear || (isCurrentYear && m.month > currentMonth);
                  const canCompare = m.enrollment_actual != null && m.enrollment_target != null;
                  const isOnTrack = canCompare && m.enrollment_actual! >= m.enrollment_target!;
                  const isBehind = canCompare && !isOnTrack;
                  const cStatus = consultationStatus(m.consultations_daily, m.consultations_actual_avg);

                  return (
                    <tr
                      key={m.month}
                      className={cn(
                        "border-b transition-colors",
                        isCurrent && "bg-primary/5 font-medium",
                        isFuture && "text-muted-foreground/60 opacity-50",
                        !isCurrent && !isFuture && "hover:bg-muted/20",
                      )}
                    >
                      <td className="px-4 py-2">
                        {MONTH_NAMES[m.month - 1]}
                        {isCurrent && (
                          <span className="ml-1.5 text-[10px] bg-primary/10 text-primary px-1.5 py-0.5 rounded">
                            Hiện tại
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">
                        {m.enrollment_target != null ? (
                          fmtNum(m.enrollment_target)
                        ) : (
                          <span className="text-muted-foreground">Chưa giao</span>
                        )}
                      </td>
                      <td className={cn(
                        "px-3 py-2 text-right tabular-nums",
                        isOnTrack && "text-success-600 dark:text-success-500",
                        isBehind && "text-warning-600 dark:text-warning-500",
                      )}>
                        {fmtNum(m.enrollment_actual)}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums" data-testid={`consult-cell-${m.month}`}>
                        {m.consultations_actual_avg != null ? (
                          <span className={cn(cStatus && STATUS_COLORS[cStatus])}>
                            {fmtNum(m.consultations_actual_avg)}
                          </span>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                        {m.consultations_daily != null && (
                          <span className="text-muted-foreground">
                            /{fmtNum(m.consultations_daily)}
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-muted-foreground">{fmtNum(m.consultations_monthly_total)}</td>
                      <td className="px-3 py-2 text-right tabular-nums" data-testid={`conv-cell-${m.month}`}>
                        {m.conversion_rate_actual != null ? (
                          <span>{fmtPct(m.conversion_rate_actual)}</span>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                        {m.conversion_rate != null && (
                          <span className="text-muted-foreground">/{fmtPct(m.conversion_rate)}</span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums" data-testid={`win-cell-${m.month}`}>
                        {m.win_rate_actual != null ? (
                          <span>{fmtPct(m.win_rate_actual)}</span>
                        ) : (
                          <span className="text-muted-foreground">—</span>
                        )}
                        {m.win_rate != null && (
                          <span className="text-muted-foreground">/{fmtPct(m.win_rate)}</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
              <tfoot>
                <tr className="border-t-2 font-semibold bg-muted/20">
                  <td className="px-4 py-2">Tổng cộng</td>
                  <td className="px-3 py-2 text-right tabular-nums">{fmtNum(hasTarget ? totalTarget : null)}</td>
                  <td className={cn(
                    "px-3 py-2 text-right tabular-nums",
                    hasTarget && hasActual && (totalActual >= totalTarget
                      ? "text-success-600 dark:text-success-500"
                      : "text-warning-600 dark:text-warning-500"),
                  )}>
                    {fmtNum(hasActual ? totalActual : null)}
                  </td>
                  <td className="px-3 py-2 text-right text-muted-foreground">—</td>
                  <td className="px-3 py-2 text-right tabular-nums">{fmtNum(hasConsult ? totalConsultMonthly : null)}</td>
                  <td className="px-3 py-2 text-right text-muted-foreground">—</td>
                  <td className="px-3 py-2 text-right text-muted-foreground">—</td>
                </tr>
              </tfoot>
            </table>
          </div>
          <p className="px-4 py-2 text-xs text-muted-foreground">
            Thực tế từng tháng cập nhật mỗi đêm, tính từ khi được giao chỉ tiêu. Số cả năm ở
            đầu bảng tính tới {formatNgayVN(plan.as_of)}, không theo khoảng ngày đang lọc.
          </p>
        </CardContent>
      )}
    </Card>
  );
}
