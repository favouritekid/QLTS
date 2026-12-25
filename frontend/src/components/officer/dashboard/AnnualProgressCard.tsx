// src/components/officer/dashboard/AnnualProgressCard.tsx
/**
 * Chỉ tiêu nhập học của năm: được giao bao nhiêu, đã đạt bao nhiêu.
 *
 * Không có "còn lại", "mục tiêu mỗi tháng", mốc kỳ vọng hay trạng thái: máy chủ chưa trả
 * những số ấy, và trang này không tự suy ra.
 */

"use client";

import { Target } from "lucide-react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import type { AnnualProgressInfo } from "@/hooks/useDashboardStats";
import { formatInt, formatPercent } from "@/lib/format";
import { cn } from "@/lib/utils";
import { formatNgayVN } from "@/lib/utils/vn-date";

interface AnnualProgressCardProps {
  progress: AnnualProgressInfo | null | undefined;
  className?: string;
}

export function AnnualProgressCard({ progress, className }: AnnualProgressCardProps) {
  const fiscalYear = progress?.fiscal_year ?? new Date().getFullYear();

  return (
    <Card className={cn("border bg-card overflow-hidden", className)}>
      <CardHeader className="pb-2">
        <CardTitle className="text-sm font-medium text-muted-foreground flex items-center gap-2">
          <Target className="h-4 w-4 text-primary" aria-hidden="true" />
          Chỉ tiêu năm {fiscalYear}
        </CardTitle>
      </CardHeader>
      {progress ? (
        <CardContent className="space-y-3">
          <div className="flex items-baseline justify-between">
            <div>
              <span className="text-3xl font-bold tabular-nums">
                {formatInt(progress.achieved_ytd)}
              </span>
              <span className="text-lg text-muted-foreground ml-1 tabular-nums">
                / {formatInt(progress.annual_target)}
              </span>
            </div>
            <div className="text-2xl font-semibold tabular-nums">
              {formatPercent(progress.progress_pct)}
            </div>
          </div>
          <Progress
            value={Math.min(progress.progress_pct, 100)}
            className="h-3"
          />
          <p className="text-xs text-muted-foreground">
            Đã nhập học tính tới {formatNgayVN(progress.as_of)}
          </p>
          {progress.allocated_target != null && (
            <p className="text-xs text-muted-foreground">
              Đã giao cho cán bộ {formatInt(progress.allocated_target)} trên{" "}
              {formatInt(progress.annual_target)} em
            </p>
          )}
        </CardContent>
      ) : (
        <CardContent>
          <div className="flex flex-col items-center justify-center py-6 text-center">
            <div className="h-10 w-10 rounded-full bg-muted flex items-center justify-center mb-3">
              <Target className="h-5 w-5 text-muted-foreground" aria-hidden="true" />
            </div>
            <p className="text-sm text-muted-foreground">Chưa giao chỉ tiêu</p>
            <p className="text-xs text-muted-foreground mt-1">
              Liên hệ quản trị để được giao
            </p>
          </div>
        </CardContent>
      )}
    </Card>
  );
}
