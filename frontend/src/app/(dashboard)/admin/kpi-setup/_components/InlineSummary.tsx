"use client";

import { AlertTriangle } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import type { CoverageReport, CoverageWarning } from "@/types/kpi-setup.types";
import { ACTION_HINTS } from "@/types/kpi-setup.types";
import { SummaryCards } from "./SummaryCards";

function actionLabel(hint: string, canAllocate: boolean): string {
  switch (hint) {
    case ACTION_HINTS.SEED_HOLIDAYS:
      return canAllocate ? "Cấu hình lịch nghỉ" : "Xem lịch nghỉ";
    case ACTION_HINTS.CREATE_PLAN:
      return canAllocate ? "Lập kế hoạch" : "Xem đơn vị";
    case ACTION_HINTS.ASSIGN_TARGET:
      return canAllocate ? "Giao chỉ tiêu" : "Xem chỉ tiêu";
    default:
      return "Xem chỉ tiêu";
  }
}

function scrollToElement(warning: CoverageWarning) {
  const targetId =
    warning.action_hint === ACTION_HINTS.SEED_HOLIDAYS
      ? "holiday-section"
      : `unit-${warning.entity_id}`;
  document
    .getElementById(targetId)
    ?.scrollIntoView({ behavior: "smooth", block: "center" });
}

export function InlineSummary({ report }: { report: CoverageReport }) {
  const { summary, warnings } = report;

  return (
    <div className="space-y-4">
      <SummaryCards summary={summary} />

      {warnings.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Việc còn thiếu</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="space-y-3">
              {warnings.map((warning) => (
                <div
                  key={`${warning.reason_code}-${warning.entity_id ?? "null"}`}
                  className="flex items-start gap-3 rounded-md border p-3"
                >
                  <AlertTriangle
                    aria-hidden="true"
                    className="h-4 w-4 text-amber-500 shrink-0 mt-0.5"
                  />
                  <div className="flex-1 space-y-1">
                    <p className="text-sm">{warning.detail}</p>
                    <button
                      type="button"
                      onClick={() => scrollToElement(warning)}
                      className="text-xs text-primary hover:underline"
                    >
                      {actionLabel(warning.action_hint, report.can_allocate)}
                    </button>
                  </div>
                  <Badge variant="outline" className="text-xs shrink-0">
                    Bước {warning.section + 1}
                  </Badge>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
