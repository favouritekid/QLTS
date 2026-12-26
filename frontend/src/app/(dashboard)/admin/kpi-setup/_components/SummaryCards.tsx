import { ClipboardCheck, Target, TrendingUp } from "lucide-react";

import { Card, CardContent } from "@/components/ui/card";
import { formatInt, formatPercent } from "@/lib/format";
import type { CoverageSummary } from "@/types/kpi-setup.types";

/** Bốn con số của cả năm, dùng ở Bảng chỉ tiêu và trang Tổng quan. */
export function SummaryCards({ summary }: { summary: CoverageSummary }) {
  const cards = [
    {
      title: "Tổng chỉ tiêu",
      value: formatInt(summary.total_annual_target),
      icon: Target,
    },
    {
      title: "Đã giao cho cán bộ",
      value: formatInt(summary.total_allocated),
      icon: ClipboardCheck,
    },
    {
      title: "Đã nhập học",
      value: formatInt(summary.total_achieved_ytd),
      icon: TrendingUp,
    },
    {
      title: "Tiến độ",
      value: formatPercent(summary.progress_pct),
      icon: TrendingUp,
    },
  ];

  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      {cards.map((card) => (
        <Card key={card.title}>
          <CardContent className="pt-6">
            <div className="flex items-center gap-3">
              <card.icon
                aria-hidden="true"
                className="h-5 w-5 text-muted-foreground"
              />
              <div>
                <p className="text-sm text-muted-foreground">{card.title}</p>
                <p className="text-2xl font-semibold tabular-nums">{card.value}</p>
              </div>
            </div>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
