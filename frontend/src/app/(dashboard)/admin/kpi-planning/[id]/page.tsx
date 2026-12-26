"use client";

import Link from "next/link";
import { use } from "react";

import { PlanDetail, usePlanDetail } from "@/components/kpi/PlanDetail";
import { PageContainer } from "@/components/layouts/PageContainer";
import { PageHeader } from "@/components/layouts/PageHeader";
import { Skeleton } from "@/components/ui/skeleton";
import { parseApiError } from "@/lib/utils/api-errors";

/**
 * Mã kế hoạch lấy từ `params` của chính trang, không dùng `useParams`: Next.js giữ lại trang
 * đã rời và `useParams` khi ấy theo địa chỉ mới, nên hộp đang mở và số đang gõ sẽ mất.
 */
export default function PlanDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { detail, error } = usePlanDetail(Number(id));

  return (
    <PageContainer maxWidth="full">
      <PageHeader
        title={detail?.title ?? "Chi tiết kế hoạch"}
        backButton={{ href: "/admin/kpi-planning", label: "Kế hoạch KPI" }}
        actions={
          detail && (
            <Link
              href={`/admin/kpi-setup?fiscal_year=${detail.plan.fiscal_year}`}
              className="text-sm text-primary hover:underline"
            >
              Giao chỉ tiêu cho cán bộ ở Bảng chỉ tiêu
            </Link>
          )
        }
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
