"use client";

import { ChevronDown, Eye, Pencil, Plus, Split, Undo2 } from "lucide-react";
import { useState } from "react";

import { EditUnitPlanDialog, UnitPlanDialog } from "@/components/kpi/UnitPlanDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Progress } from "@/components/ui/progress";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useKpiCoverage } from "@/hooks/useKpiSetup";
import { formatInt, formatPercent } from "@/lib/format";
import {
  STANDING_LABELS,
  type CoverageReport,
  type OfficerCoverage,
  type UnitCoverage,
} from "@/types/kpi-setup.types";
import { describeRemaining } from "./describe-remaining";
import { EvenSplitDialog } from "./EvenSplitDialog";
import { OfficerTargetDialog } from "./OfficerTargetDialog";
import { PlanDetailSheet } from "./PlanDetailSheet";
import { ReleaseDialog } from "./ReleaseDialog";

interface Props {
  unit: UnitCoverage;
  report: CoverageReport;
}

type OpenDialog =
  | { type: "create" }
  | { type: "edit"; planId: number }
  | { type: "split"; planId: number }
  | { type: "target"; planId: number; officer: OfficerCoverage }
  | { type: "release"; planId: number; officer: OfficerCoverage }
  | { type: "detail"; planId: number };

/** Một đơn vị trên Bảng chỉ tiêu: chỉ tiêu đơn vị, phần đã giao, từng cán bộ. */
export function UnitKpiCard({ unit, report }: Props) {
  const { plan_id: planId } = unit;
  const { can_allocate: canAllocate } = report;
  const [toggled, setToggled] = useState<boolean | null>(null);
  const [dialog, setDialog] = useState<OpenDialog | null>(null);
  // Chưa ai bấm thì mở sẵn đơn vị đang có chỉ tiêu, kể cả vừa lập kế hoạch xong.
  const expanded = toggled ?? (planId !== null || unit.allocated_target > 0);

  return (
    <Card id={`unit-${unit.unit_id}`}>
      <Collapsible open={expanded} onOpenChange={setToggled}>
        <CardHeader className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CollapsibleTrigger className="flex items-center gap-2 text-left">
              <ChevronDown
                aria-hidden="true"
                className={`h-4 w-4 shrink-0 text-muted-foreground transition-transform ${expanded ? "rotate-180" : ""}`}
              />
              <span className="font-semibold">{unit.unit_name}</span>
              {planId === null && (
                <Badge variant={unit.is_distributing ? "warning" : "outline"}>
                  Chưa lập kế hoạch
                </Badge>
              )}
            </CollapsibleTrigger>
            <div className="flex flex-wrap gap-2">
              {canAllocate && planId === null && (
                <Button size="sm" onClick={() => setDialog({ type: "create" })}>
                  <Plus aria-hidden="true" className="h-4 w-4" />
                  Lập kế hoạch
                </Button>
              )}
              {canAllocate && planId !== null && (
                <>
                  <Button size="sm" onClick={() => setDialog({ type: "split", planId })}>
                    <Split aria-hidden="true" className="h-4 w-4" />
                    Chia đều
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => setDialog({ type: "edit", planId })}
                  >
                    <Pencil aria-hidden="true" className="h-4 w-4" />
                    Sửa kế hoạch
                  </Button>
                </>
              )}
              {planId !== null && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setDialog({ type: "detail", planId })}
                >
                  <Eye aria-hidden="true" className="h-4 w-4" />
                  Chi tiết
                </Button>
              )}
            </div>
          </div>
          <AllocationBar unit={unit} />
        </CardHeader>
        <CollapsibleContent>
          <CardContent>
            {unit.officers.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                Đơn vị chưa có cán bộ tuyển sinh nào.
              </p>
            ) : (
              <OfficerTable
                unit={unit}
                canAllocate={canAllocate}
                onOpen={setDialog}
              />
            )}
          </CardContent>
        </CollapsibleContent>
      </Collapsible>
      {dialog && (
        <UnitDialogs
          dialog={dialog}
          unit={unit}
          report={report}
          onClose={() => setDialog(null)}
        />
      )}
    </Card>
  );
}

function UnitDialogs({
  dialog,
  unit,
  report,
  onClose,
}: Props & { dialog: OpenDialog; onClose: () => void }) {
  const { fiscal_year: fiscalYear, open_month: openMonth } = report;
  const { unit_id: unitId, unit_name: unitName } = unit;
  // Mở hộp là hỏi lại bảng. Hộp khoá nút theo số trên bảng, mà bảng giữ số tới hai phút:
  // không hỏi lại thì đơn vị đã được nâng mà hộp vẫn khoá, đóng rồi mở lại cũng thế.
  const board = useKpiCoverage(fiscalYear, { staleTime: 0 });

  if (dialog.type === "detail") {
    return <PlanDetailSheet planId={dialog.planId} onClose={onClose} />;
  }
  if (dialog.type === "create") {
    return <UnitPlanDialog {...{ unitId, unitName, fiscalYear, onClose }} />;
  }
  if (dialog.type !== "release" && dialog.planId !== unit.plan_id) {
    return <PlanGoneDialog {...{ unitName, onClose }} />;
  }
  if (dialog.type === "edit") {
    return (
      <EditUnitPlanDialog
        {...{ unitId, unitName, fiscalYear, onClose }}
        planId={dialog.planId}
      />
    );
  }
  // Ba thao tác còn lại chỉ có trong năm đang mở.
  if (openMonth === null) return null;
  const recheck = { checking: board.isFetching, onRecheck: () => void board.refetch() };
  if (dialog.type === "split") {
    return (
      <EvenSplitDialog
        {...{ unitName, openMonth, onClose }}
        {...recheck}
        unitPlanId={dialog.planId}
      />
    );
  }
  // Hộp giữ đúng kế hoạch lúc mở, còn số thì theo bảng mới nhất để báo được khi có người
  // vừa đổi. Không còn dòng thì giữ số lúc mở; tháo hộp giữa chừng là lệnh đóng hộp không
  // chạy.
  const row = unit.officers.find((o) => o.officer_id === dialog.officer.officer_id);
  const officer = row ?? dialog.officer;
  if (dialog.type === "release") {
    return (
      <ReleaseDialog
        {...{ unitName, officer, openMonth, onClose }}
        officerPlanId={dialog.planId}
        planGone={row?.plan_id !== dialog.planId}
        defaultMonth={report.default_release_month ?? openMonth}
      />
    );
  }
  return (
    <OfficerTargetDialog
      {...{ unit, officer, openMonth, onClose }}
      {...recheck}
      unitPlanId={dialog.planId}
    />
  );
}

/** Kế hoạch đơn vị bị xoá, có khi đã lập lại: lệnh nào gửi theo mã cũ cũng hỏng. */
function PlanGoneDialog({
  unitName,
  onClose,
}: {
  unitName: string;
  onClose: () => void;
}) {
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Kế hoạch đã bị xoá</DialogTitle>
          <DialogDescription>{unitName}</DialogDescription>
        </DialogHeader>
        <p className="text-sm">
          Kế hoạch đơn vị mà hộp này đang mở không còn nữa. Đóng hộp rồi xem lại bảng.
        </p>
      </DialogContent>
    </Dialog>
  );
}

function AllocationBar({ unit }: { unit: UnitCoverage }) {
  if (unit.annual_target === null) {
    return unit.allocated_target > 0 ? (
      <p className="text-sm text-muted-foreground">
        Cán bộ đang giữ {formatInt(unit.allocated_target)} em, đơn vị chưa có kế
        hoạch.
      </p>
    ) : null;
  }
  const share = (unit.allocated_target / unit.annual_target) * 100;
  const remaining = unit.remaining_target ?? 0;
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap justify-between gap-2 text-sm">
        <span>
          Đã giao {formatInt(unit.allocated_target)} trên{" "}
          {formatInt(unit.annual_target)} em
        </span>
        <span className={remaining < 0 ? "text-destructive" : "text-muted-foreground"}>
          Đơn vị {describeRemaining(remaining)}
        </span>
      </div>
      <Progress
        value={Math.min(share, 100)}
        aria-label={`Đã giao ${formatPercent(share)} chỉ tiêu của ${unit.unit_name}`}
      />
      {unit.held_beyond_unit > 0 && remaining >= 0 && (
        <p className="text-xs text-muted-foreground">
          Cán bộ đang giữ nhiều hơn phần đơn vị đặt cho các tháng còn lại{" "}
          {formatInt(unit.held_beyond_unit)} em. Tổng cả năm không vượt nên vẫn giao
          được.
        </p>
      )}
    </div>
  );
}

function OfficerTable({
  unit,
  canAllocate,
  onOpen,
}: {
  unit: UnitCoverage;
  canAllocate: boolean;
  onOpen: (dialog: OpenDialog) => void;
}) {
  return (
    <div className="overflow-x-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Cán bộ</TableHead>
            <TableHead className="text-right">Chỉ tiêu năm</TableHead>
            <TableHead className="text-right">Còn giữ</TableHead>
            <TableHead className="text-right">Đã đạt</TableHead>
            <TableHead className="text-right">Tiến độ</TableHead>
            <TableHead>
              <span className="sr-only">Thao tác</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {unit.officers.map((officer) => {
            const { plan_id: officerPlanId, annual_target: target } = officer;
            return (
              <TableRow key={officer.officer_id}>
                <TableCell>
                  <span className="font-medium">{officer.officer_name}</span>
                  {officer.standing !== "active" && (
                    <Badge variant="secondary" className="ml-2">
                      {STANDING_LABELS[officer.standing]}
                    </Badge>
                  )}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {target === null ? (
                    <span className="text-muted-foreground">Chưa giao</span>
                  ) : (
                    formatInt(target)
                  )}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {target === null ? "—" : formatInt(officer.held_target)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatInt(officer.achieved_ytd)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {target === null ? "—" : formatPercent(officer.progress_pct)}
                </TableCell>
                <TableCell>
                  <div className="flex justify-end gap-1">
                    {canAllocate &&
                      unit.plan_id !== null &&
                      officer.standing === "active" && (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() =>
                            onOpen({ type: "target", planId: unit.plan_id!, officer })
                          }
                        >
                          {officerPlanId === null ? "Giao" : "Sửa"}
                        </Button>
                      )}
                    {canAllocate &&
                      officerPlanId !== null &&
                      officer.is_holding && (
                        <Button
                          size="sm"
                          variant="outline"
                          onClick={() =>
                            onOpen({ type: "release", planId: officerPlanId, officer })
                          }
                        >
                          <Undo2 aria-hidden="true" className="h-4 w-4" />
                          Trả về đơn vị
                        </Button>
                      )}
                    {officerPlanId !== null && (
                      <Button
                        size="sm"
                        variant="ghost"
                        aria-label={`Chi tiết chỉ tiêu của ${officer.officer_name}`}
                        onClick={() => onOpen({ type: "detail", planId: officerPlanId })}
                      >
                        Chi tiết
                      </Button>
                    )}
                  </div>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}
