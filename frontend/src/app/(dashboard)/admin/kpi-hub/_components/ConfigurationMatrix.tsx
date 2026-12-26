"use client";

import { useState, useMemo } from "react";
import { AlertTriangle, ChevronDown, LayoutGrid } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { MetricCatalogEntry } from "@/lib/api/meta";
import {
  ENROLLMENT_CODES,
  type CoverageReport,
  type KpiConfigItem,
} from "@/types/kpi-setup.types";

const PERIOD_LABELS: Record<string, string> = {
  daily: "Hàng ngày",
  monthly: "Hàng tháng",
  annual: "Hàng năm",
};

const UNIT_SUFFIXES: Record<string, string> = {
  percent: "%",
  hours: "h",
  count: "",
};

interface ConfigurationMatrixProps {
  catalog: MetricCatalogEntry[];
  catalogMap: Map<string, MetricCatalogEntry>;
  configs: KpiConfigItem[];
  report: CoverageReport;
}

interface MetricRow {
  code: string;
  displayName: string;
  period: string;
  defaultValue: string;
  globalValue: string | null;
  /** Ghi gì khi toàn trường không đặt số chung. */
  fallbackLabel: string;
  unitCoverage: number;
  officerCoverage: number;
}

function CoverageBadge({
  count,
  total,
}: {
  count: number;
  total: number;
}) {
  if (total === 0) return <span className="text-muted-foreground">—</span>;

  const variant =
    count >= total ? "default" : count > 0 ? "secondary" : "outline";

  return (
    <Badge variant={variant} className="text-xs tabular-nums">
      {count}/{total}
    </Badge>
  );
}

export function ConfigurationMatrix({
  catalog,
  catalogMap,
  configs,
  report,
}: ConfigurationMatrixProps) {
  const [open, setOpen] = useState(true);
  const { summary } = report;

  // Ghost config detection: configs with period_type mismatch
  const ghostCount = useMemo(
    () =>
      configs.filter((c) => {
        const entry = catalogMap.get(c.kpi_code);
        return entry && c.period_type !== entry.period_type;
      }).length,
    [configs, catalogMap],
  );

  const rows: MetricRow[] = useMemo(() => {
    const units = report.units.filter((u) => u.is_distributing);
    const unitIds = new Set(units.map((u) => u.unit_id));
    const officerIds = new Set(
      units.flatMap((u) =>
        u.officers.filter((o) => o.standing === "active").map((o) => o.officer_id),
      ),
    );

    return catalog.map((m) => {
      const suffix = UNIT_SUFFIXES[m.unit] ?? "";
      const shared = {
        code: m.code,
        displayName: m.display_aliases.config,
        period: PERIOD_LABELS[m.period_type] ?? m.period_type,
      };

      // Chỉ tiêu nhập học nằm ở kế hoạch: đếm nơi đã có kế hoạch, không có số mặc định.
      if (ENROLLMENT_CODES.includes(m.code)) {
        return {
          ...shared,
          defaultValue: "—",
          globalValue: null,
          fallbackLabel: "Theo kế hoạch",
          unitCoverage: summary.units_with_plan,
          officerCoverage: summary.officers_with_target,
        };
      }

      const matched = configs.filter(
        (c) => c.kpi_code === m.code && c.period_type === m.period_type,
      );
      const globalConfig = matched.find(
        (c) => c.unit_id === null && c.officer_id === null,
      );
      const configuredUnits = matched.filter(
        (c) => c.officer_id === null && c.unit_id !== null && unitIds.has(c.unit_id),
      );
      const configuredOfficers = matched.filter(
        (c) => c.officer_id !== null && officerIds.has(c.officer_id),
      );
      return {
        ...shared,
        defaultValue: `${m.default_value}${suffix}`,
        globalValue: globalConfig ? `${globalConfig.target_value}${suffix}` : null,
        fallbackLabel: "Mặc định",
        unitCoverage: new Set(configuredUnits.map((c) => c.unit_id)).size,
        officerCoverage: new Set(configuredOfficers.map((c) => c.officer_id)).size,
      };
    });
  }, [catalog, configs, report.units, summary]);

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <Card>
        <CollapsibleTrigger asChild>
          <CardHeader className="cursor-pointer select-none hover:bg-muted/50">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <LayoutGrid className="h-5 w-5 text-primary" />
                <CardTitle className="text-base">
                  Ma trận cấu hình KPI ({catalog.length} chỉ tiêu)
                </CardTitle>
              </div>
              <ChevronDown
                className={`h-4 w-4 text-muted-foreground transition-transform ${open ? "rotate-180" : ""}`}
              />
            </div>
          </CardHeader>
        </CollapsibleTrigger>

        <CollapsibleContent>
          <CardContent className="pt-0">
            {ghostCount > 0 && (
              <Alert variant="destructive" className="mb-4">
                <AlertTriangle className="h-4 w-4" />
                <AlertTitle>Cấu hình không hợp lệ</AlertTitle>
                <AlertDescription>
                  {ghostCount} định mức đặt sai chu kỳ nên không có tác dụng.
                </AlertDescription>
              </Alert>
            )}

            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Chỉ tiêu</TableHead>
                  <TableHead>Chu kỳ</TableHead>
                  <TableHead className="text-right">Mặc định</TableHead>
                  <TableHead className="text-right">Toàn trường</TableHead>
                  <TableHead className="text-center">Đơn vị</TableHead>
                  <TableHead className="text-center">Cán bộ</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <TableRow key={row.code}>
                    <TableCell className="font-medium">
                      {row.displayName}
                    </TableCell>
                    <TableCell>{row.period}</TableCell>
                    <TableCell className="text-right text-muted-foreground tabular-nums">
                      {row.defaultValue}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {row.globalValue ? (
                        <Badge variant="default" className="text-xs">
                          {row.globalValue}
                        </Badge>
                      ) : (
                        <span className="text-xs text-muted-foreground">
                          {row.fallbackLabel}
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="text-center">
                      <CoverageBadge
                        count={row.unitCoverage}
                        total={summary.total_units}
                      />
                    </TableCell>
                    <TableCell className="text-center">
                      <CoverageBadge
                        count={row.officerCoverage}
                        total={summary.total_officers}
                      />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>

            <p className="mt-3 text-xs text-muted-foreground">
              Chỉ số nào chưa đặt định mức thì dùng giá trị mặc định. Hai cột cuối
              đếm đơn vị và cán bộ nằm trong phân phối ngành đã có số riêng.
            </p>
          </CardContent>
        </CollapsibleContent>
      </Card>
    </Collapsible>
  );
}
