"use client";

import { PlanDetail, usePlanDetail } from "@/components/kpi/PlanDetail";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { parseApiError } from "@/lib/utils/api-errors";

/** Chi tiết một kế hoạch ngay trên Bảng chỉ tiêu, không rời trang. */
export function PlanDetailSheet({
  planId,
  onClose,
}: {
  planId: number;
  onClose: () => void;
}) {
  const { detail, error } = usePlanDetail(planId);
  return (
    <Sheet open onOpenChange={(open) => !open && onClose()}>
      <SheetContent side="right" className="w-full overflow-y-auto sm:max-w-5xl">
        <SheetHeader className="mb-4 pr-10">
          <SheetTitle>{detail?.title ?? "Chi tiết kế hoạch"}</SheetTitle>
          <SheetDescription>
            Mục tiêu và thực đạt từng tháng, kèm lịch sử thay đổi.
          </SheetDescription>
        </SheetHeader>
        {detail ? (
          <PlanDetail detail={detail} />
        ) : error ? (
          <p className="text-sm text-destructive">
            {parseApiError(error, "Không tải được kế hoạch")}
          </p>
        ) : (
          <Skeleton className="h-[400px] w-full" />
        )}
      </SheetContent>
    </Sheet>
  );
}
