// src/app/(dashboard)/admin/kpi-config/_components/ConfigConflictWarnings.tsx
"use client";

import { AlertTriangle, Info } from "lucide-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { useKpiConfigs } from "@/hooks/useKpiSetup";
import type { MetricCatalogEntry } from "@/lib/api/meta";

interface Props {
  metric: MetricCatalogEntry;
  scope: "global" | "unit" | "officer";
  /** Đơn vị sẽ gửi lên; chọn một cán bộ thì là đơn vị của người ấy. */
  unitId: number | null;
  officerId: number | null;
}

/** Nhắc trước khi thêm định mức: đã có rồi, hay có nơi đặt riêng nên không ăn theo. */
export function ConfigConflictWarnings({
  metric,
  scope,
  unitId,
  officerId,
}: Props) {
  const { data: activeConfigs } = useKpiConfigs({ is_active: true });
  const sameMetric =
    activeConfigs?.filter(
      (c) => c.kpi_code === metric.code && c.period_type === metric.period_type,
    ) ?? [];

  // Chưa chọn xong đơn vị hay cán bộ thì chưa có gì để so. Định mức riêng gắn với đơn vị
  // lúc đặt, nên người đã chuyển đơn vị vẫn thêm được định mức mới.
  const chosen = scope === "global" || unitId !== null;
  const duplicate =
    chosen &&
    sameMetric.some((c) => c.unit_id === unitId && c.officer_id === officerId);
  const hasOverride =
    scope === "global" &&
    sameMetric.some((c) => c.unit_id !== null || c.officer_id !== null);

  return (
    <div className="space-y-2">
      {duplicate && (
        <Alert variant="destructive">
          <AlertTriangle className="h-4 w-4" />
          <AlertDescription>
            Phạm vi này đã có định mức cho chỉ số ấy. Hãy sửa định mức đang có, thêm
            nữa thì máy sẽ từ chối.
          </AlertDescription>
        </Alert>
      )}

      {hasOverride && (
        <Alert>
          <Info className="h-4 w-4" />
          <AlertDescription>
            Đơn vị hoặc cán bộ đã đặt riêng thì vẫn dùng số riêng, không theo số toàn
            trường.
          </AlertDescription>
        </Alert>
      )}

      {!metric.comparison.comparable && (
        <Alert>
          <Info className="h-4 w-4" />
          <AlertDescription>
            Trang của cán bộ chỉ hiện số thực tế của chỉ số này, không hiện định mức
            bên cạnh, vì hai số tính theo cách khác nhau.
          </AlertDescription>
        </Alert>
      )}
    </div>
  );
}
