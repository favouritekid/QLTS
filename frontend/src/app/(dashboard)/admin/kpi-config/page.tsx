"use client";

import { useState } from "react";
import Link from "next/link";
import {
  Building2,
  Globe,
  Info,
  Pencil,
  Plus,
  RotateCcw,
  Target,
  Trash2,
  User,
} from "lucide-react";

import { TableEmptyState } from "@/components/common/EmptyState";
import { KpiFormDialog } from "@/components/kpi/KpiFormDialog";
import { PageContainer } from "@/components/layouts/PageContainer";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useAdminUsersList } from "@/hooks/useAdminUsers";
import {
  useDeleteKpiConfig,
  useKpiConfigs,
  useKpiCoverage,
  useUpdateKpiConfig,
} from "@/hooks/useKpiSetup";
import { useOrganizationUnits } from "@/hooks/useOrganization";
import { useKpiCatalog } from "@/lib/hooks/use-kpi-catalog";
import { parseApiError } from "@/lib/utils/api-errors";
import type { KpiConfigItem } from "@/types/kpi-setup.types";
import type { OrganizationUnit } from "@/types/organization.types";
import { KpiCatalogOverview } from "./_components/KpiCatalogOverview";
import { KpiConfigDialog } from "./_components/KpiConfigDialog";
import { KpiWorkflowStepper } from "./_components/KpiWorkflowStepper";
import { PERIOD_LABELS } from "./_components/labels";

type OpenDialog =
  | { type: "create" }
  | { type: "edit" | "delete" | "restore"; config: KpiConfigItem };

const currentYear = new Date().getFullYear();

const flattenUnits = (nodes: OrganizationUnit[] = []): OrganizationUnit[] =>
  nodes.flatMap((node) => [node, ...flattenUnits(node.children ?? [])]);

export default function KpiConfigPage() {
  const { catalog, catalogMap, getDisplayName } = useKpiCatalog();
  const [showInactive, setShowInactive] = useState(false);
  const [dialog, setDialog] = useState<OpenDialog | null>(null);
  const closeDialog = () => setDialog(null);
  // Quản lý chỉ xem: máy chủ từ chối mọi thao tác ghi nên không hiện nút.
  const canEdit = useKpiCoverage(currentYear).data?.can_allocate ?? false;

  const { data: configs, error } = useKpiConfigs({ is_active: !showInactive });
  const { data: usersPage } = useAdminUsersList({ page_size: 100 });
  const officers = usersPage?.users ?? [];
  const { data: unitsTree } = useOrganizationUnits();
  const units = flattenUnits(unitsTree);

  const scopeOf = (config: KpiConfigItem) => {
    const unit = units.find((u) => u.id === config.unit_id);
    if (config.officer_id !== null) {
      const officer = officers.find((o) => o.id === config.officer_id);
      const name = officer
        ? `Cán bộ: ${officer.full_name || officer.email}`
        : `Cán bộ #${config.officer_id}`;
      // Kèm đơn vị: chuyển đơn vị rồi thì định mức riêng đặt ở nơi cũ không còn áp dụng.
      return { Icon: User, label: unit ? `${name} (${unit.name})` : name };
    }
    if (config.unit_id !== null) {
      return {
        Icon: Building2,
        label: unit ? `Đơn vị: ${unit.name}` : `Đơn vị #${config.unit_id}`,
      };
    }
    return { Icon: Globe, label: "Toàn trường" };
  };

  return (
    <PageContainer maxWidth="full">
      <div>
        <h1 className="flex items-center gap-2 font-display text-2xl font-bold">
          <Target aria-hidden="true" className="h-6 w-6 text-primary" />
          Cấu hình KPI
        </h1>
        <p className="mt-1 text-muted-foreground">
          Định mức hằng ngày, hằng tháng cho cán bộ, đơn vị và toàn trường
        </p>
      </div>

      <KpiWorkflowStepper />

      <Alert>
        <Info className="h-4 w-4" />
        <AlertTitle>Máy lấy định mức nào?</AlertTitle>
        <AlertDescription className="space-y-2">
          <p>
            Lấy số đầu tiên tìm thấy theo thứ tự: số đặt tay trong kế hoạch của cán
            bộ, định mức của cán bộ, số đặt tay trong kế hoạch đơn vị, định mức của
            đơn vị, định mức toàn trường, cuối cùng là giá trị mặc định. Riêng liên
            hệ đúng hạn và thời gian phản hồi thì xem kế hoạch đơn vị trước. Định mức
            của cán bộ gắn với đơn vị lúc đặt: chuyển đơn vị thì đặt lại.
          </p>
          <p>
            Chỉ tiêu nhập học không đặt ở đây. Giao, sửa, trả về ở{" "}
            <Link href="/admin/kpi-setup" className="font-medium underline">
              Bảng chỉ tiêu
            </Link>
            .
          </p>
        </AlertDescription>
      </Alert>

      <KpiCatalogOverview catalog={catalog} catalogMap={catalogMap} />

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <CardTitle>Định mức</CardTitle>
              <CardDescription>
                Mỗi phạm vi chỉ có một định mức cho cùng một chỉ số
              </CardDescription>
            </div>
            <div className="flex items-center gap-4">
              <div className="flex items-center space-x-2">
                <Switch
                  id="show-inactive"
                  checked={showInactive}
                  onCheckedChange={setShowInactive}
                />
                <Label htmlFor="show-inactive">Xem định mức đã ngừng</Label>
              </div>
              {canEdit && (
                <Button onClick={() => setDialog({ type: "create" })}>
                  <Plus aria-hidden="true" className="h-4 w-4" />
                  Thêm định mức
                </Button>
              )}
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {error ? (
            <p className="text-sm text-destructive">
              {parseApiError(error, "Không tải được định mức")}
            </p>
          ) : !configs ? (
            <Skeleton className="h-36 w-full" />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Chỉ số</TableHead>
                  <TableHead className="text-right">Định mức</TableHead>
                  <TableHead>Chu kỳ</TableHead>
                  <TableHead>Phạm vi</TableHead>
                  <TableHead>Trạng thái</TableHead>
                  {canEdit && <TableHead className="text-right">Thao tác</TableHead>}
                </TableRow>
              </TableHeader>
              <TableBody>
                {configs.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={canEdit ? 6 : 5} className="h-32">
                      <TableEmptyState
                        title={
                          showInactive
                            ? "Chưa ngừng định mức nào"
                            : "Chưa đặt định mức nào"
                        }
                        description="Chỉ số nào chưa đặt thì dùng giá trị mặc định"
                      />
                    </TableCell>
                  </TableRow>
                )}
                {configs.map((config) => {
                  const name = getDisplayName(config.kpi_code, "config");
                  const { Icon, label } = scopeOf(config);
                  return (
                    <TableRow key={config.id}>
                      <TableCell className="font-medium">{name}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {config.target_value}
                      </TableCell>
                      <TableCell>
                        {PERIOD_LABELS[config.period_type] ?? config.period_type}
                      </TableCell>
                      <TableCell>
                        <div className="flex items-center gap-2 text-sm">
                          <Icon aria-hidden="true" className="h-4 w-4" />
                          {label}
                        </div>
                      </TableCell>
                      <TableCell>
                        <Badge variant={config.is_active ? "success" : "secondary"}>
                          {config.is_active ? "Đang dùng" : "Đã ngừng"}
                        </Badge>
                      </TableCell>
                      {canEdit && (
                        <TableCell className="text-right">
                          {config.is_active ? (
                            <>
                              <Button
                                variant="ghost"
                                size="icon"
                                aria-label={`Sửa định mức ${name}, ${label}`}
                                onClick={() => setDialog({ type: "edit", config })}
                              >
                                <Pencil aria-hidden="true" className="h-4 w-4" />
                              </Button>
                              <Button
                                variant="ghost"
                                size="icon"
                                aria-label={`Ngừng dùng định mức ${name}, ${label}`}
                                onClick={() => setDialog({ type: "delete", config })}
                              >
                                <Trash2
                                  aria-hidden="true"
                                  className="h-4 w-4 text-destructive"
                                />
                              </Button>
                            </>
                          ) : (
                            <Button
                              variant="ghost"
                              size="icon"
                              aria-label={`Dùng lại định mức ${name}, ${label}`}
                              onClick={() => setDialog({ type: "restore", config })}
                            >
                              <RotateCcw aria-hidden="true" className="h-4 w-4" />
                            </Button>
                          )}
                        </TableCell>
                      )}
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      {(dialog?.type === "create" || dialog?.type === "edit") && (
        <KpiConfigDialog
          config={dialog.type === "edit" ? dialog.config : undefined}
          scopeLabel={
            dialog.type === "edit" ? scopeOf(dialog.config).label : undefined
          }
          units={units}
          officers={officers}
          onClose={closeDialog}
        />
      )}
      {dialog?.type === "delete" && (
        <DeleteConfigDialog
          config={dialog.config}
          description={`${getDisplayName(dialog.config.kpi_code, "config")} · ${scopeOf(dialog.config).label}`}
          onClose={closeDialog}
        />
      )}
      {dialog?.type === "restore" && (
        <RestoreConfigDialog
          config={dialog.config}
          description={`${getDisplayName(dialog.config.kpi_code, "config")} · ${scopeOf(dialog.config).label}`}
          onClose={closeDialog}
        />
      )}
    </PageContainer>
  );
}

interface ToggleDialogProps {
  config: KpiConfigItem;
  description: string;
  onClose: () => void;
}

function DeleteConfigDialog({ config, description, onClose }: ToggleDialogProps) {
  const remove = useDeleteKpiConfig();
  return (
    <KpiFormDialog
      title="Ngừng dùng định mức"
      description={`${description}. Dùng lại được sau này.`}
      confirmLabel="Ngừng dùng"
      destructive
      pending={remove.isPending}
      onConfirm={(reason) =>
        remove.mutate({ id: config.id, reason }, { onSuccess: onClose })
      }
      onClose={onClose}
    />
  );
}

function RestoreConfigDialog({ config, description, onClose }: ToggleDialogProps) {
  const update = useUpdateKpiConfig();
  return (
    <KpiFormDialog
      title="Dùng lại định mức"
      description={`${description}: ${config.target_value}`}
      confirmLabel="Dùng lại"
      pending={update.isPending}
      onConfirm={(reason) =>
        update.mutate(
          { id: config.id, data: { is_active: true, reason } },
          { onSuccess: onClose },
        )
      }
      onClose={onClose}
    />
  );
}
