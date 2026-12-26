"use client";

import { useCallback, useState } from "react";
import { Target } from "lucide-react";

import { UnitPlanDialog } from "@/components/kpi/UnitPlanDialog";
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
import { useKpiCoverage, useKpiConfigs } from "@/hooks/useKpiSetup";
import { useKpiCatalog } from "@/lib/hooks/use-kpi-catalog";
import { parseApiError } from "@/lib/utils/api-errors";

// Reuse existing components from kpi-setup (cross-page import)
import { KpiSetupProgressBar } from "../kpi-setup/_components/KpiSetupProgressBar";
import { HolidaySection } from "../kpi-setup/_components/HolidaySection";
import { SummaryCards } from "../kpi-setup/_components/SummaryCards";
import { UnitSections } from "../kpi-setup/_components/UnitSections";

// Hub-specific components
import { ConfigurationMatrix } from "./_components/ConfigurationMatrix";
import { AggregatedWarnings } from "./_components/AggregatedWarnings";
import { QuickActionsFooter } from "./_components/QuickActionsFooter";

const currentYear = new Date().getFullYear();
const yearOptions = Array.from({ length: 5 }, (_, i) => currentYear - 2 + i);

export default function KpiHubPage() {
  const [fiscalYear, setFiscalYear] = useState(currentYear);
  const [planningUnit, setPlanningUnit] = useState<{
    id: number;
    name: string;
  } | null>(null);

  // Data hooks
  const { data: report, isLoading: loadingCoverage, error: coverageError } = useKpiCoverage(fiscalYear);
  const { catalog, catalogMap } = useKpiCatalog();
  const { data: configs } = useKpiConfigs({ is_active: true });

  const handleScrollToUnit = useCallback((unitId: number) => {
    document
      .getElementById(`unit-${unitId}`)
      ?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, []);

  const handleIndicatorClick = useCallback((sectionId: string) => {
    document
      .getElementById(sectionId)
      ?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  return (
    <PageContainer maxWidth="full">
      <PageHeader
        title="Tổng quan Cấu hình KPI"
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

      {/* Loading state */}
      {loadingCoverage && (
        <div className="space-y-4">
          <Skeleton className="h-10 w-full" />
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {[1, 2, 3, 4].map((i) => (
              <Skeleton key={i} className="h-24 w-full" />
            ))}
          </div>
          <Skeleton className="h-[300px] w-full" />
        </div>
      )}

      {/* Error state */}
      {coverageError && (
        <div className="rounded-md border border-destructive/50 bg-destructive/10 p-4 text-sm text-destructive">
          {parseApiError(coverageError, "Không tải được bảng chỉ tiêu.")}
        </div>
      )}

      {/* Main content */}
      {report && (
        <div className="space-y-6">
          {/* ① System Readiness */}
          <KpiSetupProgressBar
            report={report}
            onIndicatorClick={handleIndicatorClick}
          />

          {/* ② Summary Cards */}
          <SummaryCards summary={report.summary} />

          {/* ③ Configuration Matrix */}
          {catalog.length > 0 && (
            <ConfigurationMatrix
              catalog={catalog}
              catalogMap={catalogMap}
              configs={configs ?? []}
              report={report}
            />
          )}

          {/* ④ Holiday Section (id="holiday-section" is on the Card inside HolidaySection) */}
          <HolidaySection
            holiday={report.holiday_status}
            fiscalYear={report.fiscal_year}
            canEdit={report.can_allocate}
          />

          {/* ⑤ Unit Coverage (id="unit-coverage-section" is inside UnitSections) */}
          <UnitSections report={report} />

          {/* ⑥ Aggregated Warnings */}
          <AggregatedWarnings
            report={report}
            configs={configs ?? []}
            catalogMap={catalogMap}
            onScrollToUnit={handleScrollToUnit}
            onOpenPlanDialog={(id, name) => setPlanningUnit({ id, name })}
          />

          {/* ⑦ Quick Actions */}
          <QuickActionsFooter />
        </div>
      )}

      {/* Plan dialog triggered from warnings */}
      {planningUnit && (
        <UnitPlanDialog
          unitId={planningUnit.id}
          unitName={planningUnit.name}
          fiscalYear={fiscalYear}
          onClose={() => setPlanningUnit(null)}
        />
      )}
    </PageContainer>
  );
}
