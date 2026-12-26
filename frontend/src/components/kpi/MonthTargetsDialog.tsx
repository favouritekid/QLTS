// src/components/kpi/MonthTargetsDialog.tsx
"use client";

import { useState } from "react";

import { useOverrideMonths, useOverrideWorkingDays } from "@/hooks/useKpiPlanning";
import {
  FIELD_LABELS,
  OVERRIDABLE_FIELDS,
  type KpiPlanMonth,
  type OverridableField,
} from "@/types/kpi-planning.types";
import { KpiFormDialog } from "./KpiFormDialog";
import { NumberField, parseNumber } from "./NumberField";

const rangeOf = (field: OverridableField) =>
  field === "consultations_daily"
    ? { min: 0, max: 10_000, integer: true }
    : { min: 0, max: 100 };

const listMonths = (months: KpiPlanMonth[]) =>
  months.map((m) => m.month).join(", ");

interface Props {
  months: KpiPlanMonth[];
  /** Đặt trên kế hoạch đơn vị là mức cho mỗi cán bộ. */
  forUnit: boolean;
  onClose: () => void;
}

/** Đặt tay mục tiêu phụ cho một hoặc nhiều tháng. Ô để trống thì giữ nguyên. */
export function MonthTargetsDialog({ months, forUnit, onClose }: Props) {
  const [texts, setTexts] = useState<Partial<Record<OverridableField, string>>>({});
  const override = useOverrideMonths();

  const typed = OVERRIDABLE_FIELDS.filter((field) => texts[field]?.trim());
  const invalid = typed.filter(
    (field) => parseNumber(texts[field] ?? "", rangeOf(field)) === null,
  );

  return (
    <KpiFormDialog
      title={`Đặt mục tiêu tháng ${listMonths(months)}`}
      description={
        forUnit
          ? "Số đặt ở kế hoạch đơn vị là mức cho MỖI cán bộ của đơn vị. Ô để trống thì giữ nguyên."
          : "Số đặt ở đây chỉ áp dụng cho cán bộ này. Ô để trống thì giữ nguyên."
      }
      confirmLabel="Lưu"
      disabled={typed.length === 0 || invalid.length > 0}
      pending={override.isPending}
      onConfirm={(reason) =>
        override.mutate(
          {
            month_ids: months.map((m) => m.id),
            overrides: Object.fromEntries(
              typed.map((field) => [field, Number(texts[field])]),
            ),
            reason,
          },
          { onSuccess: onClose },
        )
      }
      onClose={onClose}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        {OVERRIDABLE_FIELDS.map((field) => {
          const range = rangeOf(field);
          return (
            <NumberField
              key={field}
              label={FIELD_LABELS[field]}
              value={texts[field] ?? ""}
              invalid={invalid.includes(field)}
              min={range.min}
              max={range.max}
              step={range.integer ? 1 : 0.01}
              onChange={(text) => setTexts((old) => ({ ...old, [field]: text }))}
              hint={
                invalid.includes(field)
                  ? range.integer
                    ? "Nhập số nguyên từ 0 tới 10.000."
                    : "Nhập từ 0 tới 100."
                  : undefined
              }
            />
          );
        })}
      </div>
    </KpiFormDialog>
  );
}

/** Đặt tay số ngày công của một tháng, thay cho số đếm theo lịch. */
export function WorkingDaysDialog({
  month,
  onClose,
}: {
  month: KpiPlanMonth;
  onClose: () => void;
}) {
  const [text, setText] = useState(String(month.working_days));
  const days = parseNumber(text, { min: 0, max: 31, integer: true });
  // Đặt tay đúng bằng số đếm theo lịch vẫn là một việc: từ đó tháng ấy thôi theo lịch.
  const unchanged =
    days === month.working_days && month.overridden_fields.working_days;
  const override = useOverrideWorkingDays();

  return (
    <KpiFormDialog
      title={`Sửa ngày công tháng ${month.month}`}
      description="Thay cho số ngày đếm theo lịch nghỉ. Bỏ số đặt tay thì trở về lịch."
      confirmLabel="Lưu"
      disabled={days === null || unchanged}
      pending={override.isPending}
      onConfirm={(reason) => {
        if (days !== null) {
          override.mutate(
            { monthId: month.id, data: { working_days: days, reason } },
            { onSuccess: onClose },
          );
        }
      }}
      onClose={onClose}
    >
      <NumberField
        label="Số ngày công"
        value={text}
        invalid={days === null}
        min={0}
        max={31}
        step={1}
        onChange={setText}
        hint={days === null ? "Nhập số nguyên từ 0 tới 31." : undefined}
      />
    </KpiFormDialog>
  );
}
