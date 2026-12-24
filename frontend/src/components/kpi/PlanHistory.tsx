// src/components/kpi/PlanHistory.tsx
"use client";

import { ChevronDown } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Skeleton } from "@/components/ui/skeleton";
import { useKpiPlanHistory } from "@/hooks/useKpiPlanning";
import { formatDateTimeVN } from "@/lib/document-review/messages";
import { parseApiError } from "@/lib/utils/api-errors";
import type { KpiPlanHistoryEntry } from "@/types/kpi-planning.types";
import { describeChanges, HISTORY_ACTION_LABELS } from "./describePlanChanges";

/** Ai đã đổi gì, lúc nào, vì sao. Mở ra mới tải. */
export function PlanHistory({ planId }: { planId: number }) {
  const [open, setOpen] = useState(false);
  const { data: entries, error } = useKpiPlanHistory(planId, open);

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger asChild>
        <Button variant="ghost" size="sm" className="gap-1">
          <ChevronDown
            aria-hidden="true"
            className={`h-4 w-4 transition-transform ${open ? "rotate-180" : ""}`}
          />
          Lịch sử thay đổi
        </Button>
      </CollapsibleTrigger>
      <CollapsibleContent className="pt-2">
        {error ? (
          <p className="text-sm text-destructive">
            {parseApiError(error, "Không tải được lịch sử")}
          </p>
        ) : !entries ? (
          <Skeleton className="h-24 w-full" />
        ) : entries.length === 0 ? (
          <p className="text-sm text-muted-foreground">Chưa có thay đổi nào.</p>
        ) : (
          <ol className="space-y-3">
            {entries.map((entry) => (
              <HistoryItem key={entry.id} entry={entry} />
            ))}
          </ol>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}

function HistoryItem({ entry }: { entry: KpiPlanHistoryEntry }) {
  const lines = describeChanges(entry.changes);
  return (
    <li className="rounded-md border p-3 text-sm">
      <p>
        <span className="font-medium">
          {HISTORY_ACTION_LABELS[entry.action] ?? entry.action}
        </span>
        {entry.officer_name && ` · ${entry.officer_name}`}
      </p>
      <p className="text-xs text-muted-foreground">
        {formatDateTimeVN(entry.created_at)} · {entry.actor_name ?? "Hệ thống"}
      </p>
      {entry.reason && <p className="mt-1">Lý do: {entry.reason}</p>}
      {lines.length > 0 && (
        <details className="mt-1 text-xs text-muted-foreground">
          <summary className="cursor-pointer">Chi tiết thay đổi</summary>
          <ul className="mt-1 list-disc space-y-0.5 pl-5">
            {lines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}
