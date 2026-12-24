"use client";

import { Suspense, useState } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { Target } from "lucide-react";

import { PageContainer } from "@/components/layouts/PageContainer";
import { PageHeader } from "@/components/layouts/PageHeader";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { useKpiCoverage } from "@/hooks/useKpiSetup";
import { parseApiError } from "@/lib/utils/api-errors";
import { KpiSetupProgressBar } from "./_components/KpiSetupProgressBar";
import { InlineSummary } from "./_components/InlineSummary";
import { HolidaySection } from "./_components/HolidaySection";
import { UnitSections } from "./_components/UnitSections";
import { KpiConfigLinkCard } from "./_components/KpiConfigLinkCard";

const currentYear = new Date().getFullYear();
const yearOptions = Array.from({ length: 5 }, (_, i) => currentYear - 2 + i);

export default function KpiSetupPage() {
  return (
    <Suspense fallback={<Skeleton className="h-[300px] w-full" />}>
      <KpiSetup />
    </Suspense>
  );
}

/**
 * Năm ghi trên địa chỉ của trang này.
 *
 * Next.js không gỡ trang đã rời mà ẩn đi, và vẫn vẽ nó theo địa chỉ của trang mới. Vì vậy:
 * quay lại bằng liên kết của năm khác thì phải đổi theo; còn đang ở trang khác thì giữ năm
 * cũ, để quay lại thì hộp đang mở và số đang gõ còn nguyên.
 */
function useYearInAddress(): number {
  const isShowing = usePathname() === "/admin/kpi-setup";
  const requested = Number(useSearchParams().get("fiscal_year"));
  const addressed = yearOptions.includes(requested) ? requested : currentYear;
  const [year, setYear] = useState(addressed);
  if (isShowing && year !== addressed) setYear(addressed);
  return year;
}

function KpiSetup() {
  const fiscalYear = useYearInAddress();
  const { data: report, isLoading, error } = useKpiCoverage(fiscalYear);

  return (
    <PageContainer maxWidth="full">
      <PageHeader
        title="Bảng chỉ tiêu"
        icon={<Target aria-hidden="true" className="h-6 w-6" />}
        actions={
          <Select
            value={String(fiscalYear)}
            onValueChange={(year) => {
              // Trang được hiện lại với năm khác thì Radix tự báo chuỗi rỗng, không phải ai chọn.
              if (year) window.history.replaceState(null, "", `?fiscal_year=${year}`);
            }}
          >
            <SelectTrigger className="w-[140px]" aria-label="Chọn năm tài chính">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {yearOptions.map((y) => (
                <SelectItem key={y} value={String(y)}>
                  Năm {y}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        }
      />

      {isLoading && (
        <div className="space-y-4">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-[300px] w-full" />
        </div>
      )}

      {error && (
        <div className="rounded-md border border-destructive/50 bg-destructive/10 p-4 text-sm text-destructive">
          {parseApiError(error, "Không tải được bảng chỉ tiêu.")}
        </div>
      )}

      {report && (
        <div className="space-y-6">
          <KpiSetupProgressBar report={report} />
          <InlineSummary report={report} />
          <HolidaySection
            holiday={report.holiday_status}
            fiscalYear={report.fiscal_year}
            canEdit={report.can_allocate}
          />
          <UnitSections report={report} />
          <KpiConfigLinkCard />
        </div>
      )}
    </PageContainer>
  );
}
