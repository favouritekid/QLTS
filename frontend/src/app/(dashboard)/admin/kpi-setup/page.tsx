"use client";

import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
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

function KpiSetup() {
  // Trang kế hoạch dẫn sang đây kèm năm đang xem.
  const requestedYear = Number(useSearchParams().get("fiscal_year"));
  const [fiscalYear, setFiscalYear] = useState(
    yearOptions.includes(requestedYear) ? requestedYear : currentYear,
  );
  const { data: report, isLoading, error } = useKpiCoverage(fiscalYear);

  return (
    <PageContainer maxWidth="full">
      <PageHeader
        title="Bảng chỉ tiêu"
        icon={<Target aria-hidden="true" className="h-6 w-6" />}
        actions={
          <Select
            value={String(fiscalYear)}
            onValueChange={(v) => setFiscalYear(Number(v))}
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
