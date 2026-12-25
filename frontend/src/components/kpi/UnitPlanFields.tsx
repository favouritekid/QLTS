// src/components/kpi/UnitPlanFields.tsx
"use client";

import Link from "next/link";
import { useId } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatInt, formatPercent } from "@/lib/format";
import { parseApiError } from "@/lib/utils/api-errors";
import {
  DEFAULT_SEASONAL_WEIGHTS,
  EVEN_WEIGHTS,
  HIGH_SEASON_WEIGHTS,
  type KpiPlanPreviewResponse,
} from "@/types/kpi-planning.types";
import { NumberField } from "./NumberField";
import { RecheckNotice } from "./RecheckNotice";
import {
  balancePercents,
  toPercents,
  type UnitPlanDraft,
} from "./useUnitPlanDraft";

const WEIGHT_PRESETS = [
  { label: "Mặc định", weights: DEFAULT_SEASONAL_WEIGHTS },
  { label: "Đều 12 tháng", weights: EVEN_WEIGHTS },
  { label: "Dồn tháng 6 tới 9", weights: HIGH_SEASON_WEIGHTS },
];

/** Các ô của kế hoạch đơn vị và bảng xem trước, dùng ở hộp thoại lẫn trang lập mới. */
export function UnitPlanFields({ draft }: { draft: UnitPlanDraft }) {
  const { values, edit, invalid, preview } = draft;

  return (
    <div className="space-y-4">
      <NumberField
        label="Chỉ tiêu nhập học cả năm (em)"
        value={values.target}
        invalid={invalid.target}
        min={1}
        max={10000}
        step={1}
        onChange={(target) => edit({ target })}
        hint={invalid.target ? "Nhập số nguyên từ 1 tới 10.000." : undefined}
      />

      {/* Hai ô này nhận số lẻ tuỳ ý: đặt bước nhảy thì trình duyệt không cho lưu khi số
          đang lưu lẻ hơn bước, kể cả lúc chỉ sửa ô khác. */}
      <div className="grid gap-4 sm:grid-cols-2">
        <NumberField
          label="Liên hệ đúng hạn, SLA (%)"
          value={values.sla}
          invalid={invalid.sla}
          min={0}
          max={100}
          step="any"
          onChange={(sla) => edit({ sla })}
          hint={
            invalid.sla
              ? "Nhập từ 0 tới 100."
              : "Tỷ lệ em được liên hệ trong số giờ bên cạnh, kể từ lúc giao cho cán bộ."
          }
        />
        <NumberField
          label="Thời gian phản hồi (giờ)"
          value={values.hours}
          invalid={invalid.hours}
          min={1}
          max={48}
          step="any"
          onChange={(hours) => edit({ hours })}
          hint={
            invalid.hours
              ? "Nhập từ 1 tới 48 giờ."
              : draft.isEditing
                ? "Đổi số giờ thì tỷ lệ đúng hạn của các tháng cũ cũng tính lại theo giờ mới."
                : undefined
          }
        />
      </div>

      <WeightFields draft={draft} />

      {preview && draft.alreadyPlanned && (
        <RecheckNotice checking={preview.updating} onRecheck={preview.recheck}>
          Đơn vị này đã có kế hoạch năm {draft.fiscalYear}. Mở kế hoạch ấy để sửa.
        </RecheckNotice>
      )}
      {preview?.error && (
        <RecheckNotice checking={preview.updating} onRecheck={preview.recheck}>
          {parseApiError(preview.error, "Không xem trước được")}
        </RecheckNotice>
      )}
      {preview?.data && (
        <PreviewTable
          preview={preview.data}
          updating={preview.updating}
          onRecheck={preview.recheck}
        />
      )}
    </div>
  );
}

function WeightFields({ draft }: { draft: UnitPlanDraft }) {
  const totalId = useId();
  const { values, edit, invalid, weightsTotal } = draft;

  return (
    <fieldset className="space-y-2" aria-describedby={totalId}>
      <legend className="text-sm font-medium">Tỷ trọng từng tháng (%)</legend>
      <div className="flex flex-wrap gap-1">
        {WEIGHT_PRESETS.map((preset) => (
          <Button
            key={preset.label}
            type="button"
            variant="outline"
            size="sm"
            onClick={() => edit({ weights: toPercents(preset.weights) })}
          >
            {preset.label}
          </Button>
        ))}
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => edit({ weights: balancePercents(values.weights) })}
        >
          Cân về 100%
        </Button>
      </div>
      <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
        {values.weights.map((weight, index) => (
          <div key={index} className="flex items-center gap-1">
            <span
              aria-hidden="true"
              className="w-7 text-xs text-muted-foreground"
            >
              T{index + 1}
            </span>
            <Input
              type="number"
              min={0.01}
              max={100}
              step={0.01}
              className="h-8"
              aria-label={`Tỷ trọng tháng ${index + 1} (%)`}
              value={weight}
              onChange={(e) =>
                edit({
                  weights: values.weights.map((old, i) =>
                    i === index ? e.target.value : old,
                  ),
                })
              }
            />
          </div>
        ))}
      </div>
      <p
        id={totalId}
        className={
          invalid.weights
            ? "text-xs text-destructive"
            : "text-xs text-muted-foreground"
        }
      >
        Tổng {formatPercent(weightsTotal, 2)}
        {invalid.weights &&
          ". Tháng nào cũng phải lớn hơn 0 và tổng trong khoảng 99% tới 101%."}
      </p>
    </fieldset>
  );
}

const orDash = (value: number | null, format: (n: number) => string) =>
  value === null ? "—" : format(value);

function PreviewTable({
  preview,
  updating,
  onRecheck,
}: {
  preview: KpiPlanPreviewResponse;
  updating: boolean;
  onRecheck: () => void;
}) {
  const editing = preview.current_annual_target !== null;
  return (
    <section
      aria-label="Xem trước"
      aria-busy={updating}
      className={updating ? "space-y-2 opacity-60" : "space-y-2"}
    >
      <h3 className="text-sm font-medium">Xem trước 12 tháng</h3>
      {preview.holiday_warning && (
        <RecheckNotice checking={updating} onRecheck={onRecheck}>
          {preview.holiday_warning}. Bổ sung lịch nghỉ rồi mới{" "}
          {editing ? "đổi được chỉ tiêu và tỷ trọng" : "lập được kế hoạch"}.{" "}
          <Link href="/admin/kpi-planning/holidays" className="underline">
            Mở lịch nghỉ
          </Link>
        </RecheckNotice>
      )}
      <div className="max-h-[280px] overflow-auto rounded-md border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Tháng</TableHead>
              {editing && <TableHead className="text-right">Đang lưu</TableHead>}
              <TableHead className="text-right">
                {editing ? "Sau khi sửa" : "Chỉ tiêu"}
              </TableHead>
              <TableHead className="text-right">Ngày công</TableHead>
              <TableHead className="text-right">Tư vấn mỗi ngày</TableHead>
              <TableHead className="text-right">Chuyển đổi</TableHead>
              <TableHead className="text-right">Chốt</TableHead>
              <TableHead className="text-right">Hiệu quả</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {preview.months.map((m) => (
              <TableRow key={m.month}>
                <TableCell className="font-medium">T{m.month}</TableCell>
                {editing && (
                  <TableCell className="text-right tabular-nums text-muted-foreground">
                    {orDash(m.current_target, formatInt)}
                  </TableCell>
                )}
                <TableCell
                  className={`text-right tabular-nums ${
                    editing && m.current_target !== m.enrollment_target
                      ? "font-semibold"
                      : ""
                  }`}
                >
                  {formatInt(m.enrollment_target)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {m.working_days}
                </TableCell>
                <TableCell className="text-right tabular-nums text-muted-foreground">
                  {orDash(m.consultations_daily, formatInt)}
                </TableCell>
                <TableCell className="text-right tabular-nums text-muted-foreground">
                  {orDash(m.conversion_rate, formatPercent)}
                </TableCell>
                <TableCell className="text-right tabular-nums text-muted-foreground">
                  {orDash(m.win_rate, formatPercent)}
                </TableCell>
                <TableCell className="text-right tabular-nums text-muted-foreground">
                  {orDash(m.consultation_effectiveness, formatPercent)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <p className="text-xs text-muted-foreground">
        {editing &&
          preview.from_month > 1 &&
          `Các tháng trước tháng ${preview.from_month} giữ nguyên. `}
        {preview.allocated > 0 &&
          `Đã giao cho cán bộ ${formatInt(preview.allocated)} em. `}
        Bốn cột cuối là ước tính cho cả đơn vị, không phải mục tiêu của cán bộ.
      </p>
    </section>
  );
}
