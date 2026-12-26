"use client";

import { useId, useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { Save } from "lucide-react";

import { SmartUnitSelector } from "@/components/common/selectors/SmartUnitSelector";
import { UnitPlanFields } from "@/components/kpi/UnitPlanFields";
import { useUnitPlanDraft } from "@/components/kpi/useUnitPlanDraft";
import { PageContainer } from "@/components/layouts/PageContainer";
import { PageHeader } from "@/components/layouts/PageHeader";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useCreatePlan } from "@/hooks/useKpiPlanning";

const currentYear = new Date().getFullYear();

/** Lập kế hoạch năm cho một đơn vị. Giao cho từng cán bộ làm ở Bảng chỉ tiêu. */
export default function KpiPlanningCreatePage() {
  const router = useRouter();
  const yearId = useId();
  const [unitId, setUnitId] = useState<number | null>(null);
  const [fiscalYear, setFiscalYear] = useState(currentYear);
  const create = useCreatePlan();
  // Lưu xong còn chờ mở trang kế hoạch: vẫn khoá nút, không để bấm lập lần nữa. Không dùng
  // `isSuccess`: Next.js giữ nguyên trạng thái trang đã rời, quay lại là nút khoá mãi.
  const [opening, startOpening] = useTransition();
  const saving = create.isPending || opening;
  const draft = useUnitPlanDraft({ unitId, fiscalYear, saving });

  const save = () => {
    if (!draft.newPlan) return;
    create.mutate(draft.newPlan, {
      onSuccess: (plan) =>
        startOpening(() => router.push(`/admin/kpi-planning/${plan.id}`)),
    });
  };

  return (
    <PageContainer maxWidth="lg">
      <PageHeader
        title="Lập kế hoạch KPI"
        description="Chỉ tiêu nhập học cả năm của một đơn vị và cách chia ra 12 tháng"
        backButton={{ href: "/admin/kpi-planning", label: "Kế hoạch KPI" }}
      />
      <Card>
        <CardContent className="space-y-4 pt-6">
          <div className="grid gap-4 sm:grid-cols-[1fr_140px]">
            <div className="space-y-2">
              <Label>Đơn vị</Label>
              <SmartUnitSelector
                value={unitId === null ? undefined : String(unitId)}
                onChange={(value) => setUnitId(value ? Number(value) : null)}
                placeholder="Chọn đơn vị"
                variant="combobox"
                activeOnly
                className="w-full"
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor={yearId}>Năm</Label>
              <Select
                value={String(fiscalYear)}
                onValueChange={(v) => setFiscalYear(Number(v))}
              >
                <SelectTrigger id={yearId}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {[currentYear, currentYear + 1].map((y) => (
                    <SelectItem key={y} value={String(y)}>
                      Năm {y}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
          <UnitPlanFields draft={draft} />
          <div className="flex justify-end">
            <Button onClick={save} disabled={draft.newPlan === null || saving}>
              <Save aria-hidden="true" className="h-4 w-4" />
              {saving ? "Đang lưu…" : "Lập kế hoạch"}
            </Button>
          </div>
        </CardContent>
      </Card>
    </PageContainer>
  );
}
