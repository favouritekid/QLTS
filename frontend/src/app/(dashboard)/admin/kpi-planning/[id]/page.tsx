"use client";

import { useParams } from "next/navigation";

import { PlanDetail, usePlanDetail } from "@/components/kpi/PlanDetail";
import { PageContainer } from "@/components/layouts/PageContainer";
import { PageHeader } from "@/components/layouts/PageHeader";
import { Skeleton } from "@/components/ui/skeleton";
import { parseApiError } from "@/lib/utils/api-errors";

export default function PlanDetailPage() {
  const { id } = useParams<{ id: string }>();
  const { detail, error } = usePlanDetail(Number(id));

  return (
    <PageContainer maxWidth="full">
      <PageHeader
        title={detail?.title ?? "Chi tiết kế hoạch"}
        backButton={{ href: "/admin/kpi-planning", label: "Kế hoạch KPI" }}
      />
      {detail ? (
        <PlanDetail detail={detail} />
      ) : error ? (
        <p className="text-sm text-destructive">
          {parseApiError(error, "Không tải được kế hoạch")}
        </p>
      ) : (
        <Skeleton className="h-[400px] w-full" />
      )}
    </PageContainer>
  );
}
