"use client";

import { useState } from "react";
import Link from "next/link";
import { CalendarDays, Copy, Eye, Plus, Trash2 } from "lucide-react";

import { ClonePlanDialog } from "@/components/kpi/ClonePlanDialog";
import { KpiFormDialog } from "@/components/kpi/KpiFormDialog";
import { PageContainer } from "@/components/layouts/PageContainer";
import { PageHeader } from "@/components/layouts/PageHeader";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useDeletePlan, useKpiPlans } from "@/hooks/useKpiPlanning";
import { useKpiCoverage } from "@/hooks/useKpiSetup";
import { formatInt, formatPercent } from "@/lib/format";
import { parseApiError } from "@/lib/utils/api-errors";
import type { KpiPlan } from "@/types/kpi-planning.types";

const currentYear = new Date().getFullYear();

type OpenDialog = { type: "clone" | "delete"; plan: KpiPlan };

/** Kế hoạch của đơn vị. Chỉ tiêu từng cán bộ nằm ở Bảng chỉ tiêu. */
export default function KpiPlanningPage() {
  const [fiscalYear, setFiscalYear] = useState(currentYear);
  const [dialog, setDialog] = useState<OpenDialog | null>(null);
  const closeDialog = () => setDialog(null);

  const { data: plans, error } = useKpiPlans({
    fiscal_year: fiscalYear,
    unit_plans_only: true,
    limit: 100,
  });
  const { data: coverage } = useKpiCoverage(fiscalYear);
  // Năm đã đóng vẫn chép được sang năm đang mở, nên hỏi quyền của năm nay.
  const { data: thisYear } = useKpiCoverage(currentYear);
  const canPlan = thisYear?.can_allocate ?? false;

  const unitName = (unitId: number) =>
    coverage?.units.find((unit) => unit.unit_id === unitId)?.unit_name ??
    `Đơn vị ${unitId}`;

  return (
    <PageContainer maxWidth="full">
      <PageHeader
        title="Kế hoạch KPI của đơn vị"
        description="Chỉ tiêu nhập học, tỷ trọng từng tháng và mục tiêu liên hệ đúng hạn theo năm"
      />

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Select
          value={String(fiscalYear)}
          onValueChange={(v) => setFiscalYear(Number(v))}
        >
          <SelectTrigger className="w-[140px]" aria-label="Chọn năm tài chính">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {[currentYear - 1, currentYear, currentYear + 1].map((y) => (
              <SelectItem key={y} value={String(y)}>
                Năm {y}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {canPlan && (
          <Button asChild>
            <Link href="/admin/kpi-planning/new">
              <Plus aria-hidden="true" className="h-4 w-4" />
              Lập kế hoạch
            </Link>
          </Button>
        )}
        <Button variant="outline" asChild>
          <Link href="/admin/kpi-planning/holidays">
            <CalendarDays aria-hidden="true" className="h-4 w-4" />
            Lịch nghỉ
          </Link>
        </Button>
        <Link
          href={`/admin/kpi-setup?fiscal_year=${fiscalYear}`}
          className="text-sm text-primary hover:underline"
        >
          Giao chỉ tiêu cho cán bộ ở Bảng chỉ tiêu
        </Link>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Kế hoạch năm {fiscalYear}</CardTitle>
        </CardHeader>
        <CardContent>
          {error ? (
            <p className="text-sm text-destructive">
              {parseApiError(error, "Không tải được kế hoạch")}
            </p>
          ) : !plans ? (
            <Skeleton className="h-36 w-full" />
          ) : plans.items.length === 0 ? (
            <p className="py-8 text-center text-muted-foreground">
              Chưa có đơn vị nào lập kế hoạch năm {fiscalYear}
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Đơn vị</TableHead>
                  <TableHead className="text-right">Chỉ tiêu năm</TableHead>
                  <TableHead className="text-right">Liên hệ đúng hạn</TableHead>
                  <TableHead className="text-right">Thời gian phản hồi</TableHead>
                  <TableHead className="text-right">Thao tác</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {plans.items.map((plan) => {
                  const name = unitName(plan.unit_id);
                  return (
                    <TableRow key={plan.id}>
                      <TableCell className="font-medium">{name}</TableCell>
                      <TableCell className="text-right font-semibold tabular-nums">
                        {formatInt(plan.annual_enrollment_target)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatPercent(plan.sla_target)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {plan.response_time_target} giờ
                      </TableCell>
                      <TableCell>
                        <div className="flex justify-end gap-1">
                          <Button size="sm" variant="ghost" asChild>
                            <Link
                              href={`/admin/kpi-planning/${plan.id}`}
                              aria-label={`Xem kế hoạch của ${name}`}
                            >
                              <Eye aria-hidden="true" className="h-4 w-4" />
                            </Link>
                          </Button>
                          {canPlan && (
                            <Button
                              size="sm"
                              variant="ghost"
                              aria-label={`Chép kế hoạch của ${name} sang năm khác`}
                              onClick={() => setDialog({ type: "clone", plan })}
                            >
                              <Copy aria-hidden="true" className="h-4 w-4" />
                            </Button>
                          )}
                          {coverage?.can_allocate && (
                            <Button
                              size="sm"
                              variant="ghost"
                              className="text-destructive"
                              aria-label={`Xoá kế hoạch của ${name}`}
                              onClick={() => setDialog({ type: "delete", plan })}
                            >
                              <Trash2 aria-hidden="true" className="h-4 w-4" />
                            </Button>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      {dialog?.type === "clone" && (
        <ClonePlanDialog
          plan={dialog.plan}
          unitName={unitName(dialog.plan.unit_id)}
          onClose={closeDialog}
        />
      )}
      {dialog?.type === "delete" && (
        <DeletePlanDialog
          plan={dialog.plan}
          unitName={unitName(dialog.plan.unit_id)}
          onClose={closeDialog}
        />
      )}
    </PageContainer>
  );
}

function DeletePlanDialog({
  plan,
  unitName,
  onClose,
}: {
  plan: KpiPlan;
  unitName: string;
  onClose: () => void;
}) {
  const remove = useDeletePlan();
  return (
    <KpiFormDialog
      title={`Xoá kế hoạch năm ${plan.fiscal_year}`}
      description={`${unitName}, chỉ tiêu ${formatInt(plan.annual_enrollment_target)} em. Còn cán bộ đang giữ chỉ tiêu thì phải trả về đơn vị trước.`}
      confirmLabel="Xoá kế hoạch"
      destructive
      pending={remove.isPending}
      onConfirm={(reason) =>
        remove.mutate({ planId: plan.id, reason }, { onSuccess: onClose })
      }
      onClose={onClose}
    />
  );
}
