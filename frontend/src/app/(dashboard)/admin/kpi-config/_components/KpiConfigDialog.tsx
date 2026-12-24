"use client";

import { useId, useState, type ReactNode } from "react";

import { KpiFormDialog } from "@/components/kpi/KpiFormDialog";
import { NumberField, parseNumber } from "@/components/kpi/NumberField";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useCreateKpiConfig, useUpdateKpiConfig } from "@/hooks/useKpiSetup";
import { useKpiCatalog } from "@/lib/hooks/use-kpi-catalog";
import {
  ENROLLMENT_CODES,
  type KpiConfigItem,
} from "@/types/kpi-setup.types";
import { ConfigConflictWarnings } from "./ConfigConflictWarnings";
import { PERIOD_LABELS } from "./labels";

interface Props {
  /** Có thì sửa số của định mức này, không thì thêm mới. */
  config?: KpiConfigItem;
  scopeLabel?: string;
  units: { id: number; name: string }[];
  officers: {
    id: number;
    full_name?: string | null;
    email: string;
    unit_id?: number | null;
  }[];
  onClose: () => void;
}

type Scope = "global" | "unit" | "officer";

const SCOPES: { value: Scope; label: string }[] = [
  { value: "global", label: "Toàn trường" },
  { value: "unit", label: "Một đơn vị" },
  { value: "officer", label: "Một cán bộ" },
];

export function KpiConfigDialog({
  config,
  scopeLabel,
  units,
  officers,
  onClose,
}: Props) {
  const { catalogMap, getKpiOptions, getDisplayName } = useKpiCatalog();
  const [code, setCode] = useState(config?.kpi_code ?? "");
  const [text, setText] = useState(config ? String(config.target_value) : "");
  const [scope, setScope] = useState<Scope>("global");
  const [unitId, setUnitId] = useState<number | null>(null);
  const [officerId, setOfficerId] = useState<number | null>(null);
  const create = useCreateKpiConfig();
  const update = useUpdateKpiConfig();

  const metric = catalogMap.get(code);
  const max = metric?.unit === "percent" ? 100 : 10_000;
  const target = parseNumber(text, { min: 0, max });
  const invalid = text !== "" && target === null;
  const officer = officers.find((o) => o.id === officerId);
  const placed =
    scope === "global" ||
    (scope === "unit" ? unitId !== null : officer?.unit_id != null);

  const save = (reason: string) => {
    if (target === null) return;
    if (config) {
      update.mutate(
        { id: config.id, data: { target_value: target, reason } },
        { onSuccess: onClose },
      );
    } else if (metric) {
      create.mutate(
        {
          kpi_code: code,
          target_value: target,
          period_type: metric.period_type,
          unit_id: scope === "officer" ? (officer?.unit_id ?? null) : unitId,
          officer_id: officerId,
        },
        { onSuccess: onClose },
      );
    }
  };

  return (
    <KpiFormDialog
      title={config ? "Sửa định mức" : "Thêm định mức"}
      description={
        config && `${getDisplayName(config.kpi_code, "config")} · ${scopeLabel}`
      }
      confirmLabel={config ? "Lưu" : "Thêm"}
      askReason={config !== undefined}
      disabled={
        target === null ||
        (config
          ? target === Number(config.target_value)
          : metric === undefined || !placed)
      }
      pending={create.isPending || update.isPending}
      onConfirm={save}
      onClose={onClose}
    >
      {!config && (
        <Choice
          label="Chỉ số"
          placeholder="Chọn chỉ số"
          value={code}
          onChange={setCode}
          options={getKpiOptions().filter(
            (option) => !ENROLLMENT_CODES.includes(option.value),
          )}
          hint={metric && PERIOD_LABELS[metric.period_type]}
        />
      )}
      <NumberField
        label="Định mức"
        value={text}
        invalid={invalid}
        min={0}
        max={max}
        step="any"
        onChange={setText}
        hint={invalid ? `Nhập từ 0 tới ${max.toLocaleString("vi-VN")}.` : undefined}
      />
      {!config && (
        <>
          <Choice
            label="Phạm vi áp dụng"
            value={scope}
            onChange={(value) => {
              setScope(value as Scope);
              setUnitId(null);
              setOfficerId(null);
            }}
            options={SCOPES}
          />
          {scope === "unit" && (
            <Choice
              label="Đơn vị"
              placeholder="Chọn đơn vị"
              value={unitId === null ? "" : String(unitId)}
              onChange={(value) => setUnitId(Number(value))}
              options={units.map((u) => ({ value: String(u.id), label: u.name }))}
            />
          )}
          {scope === "officer" && (
            <Choice
              label="Cán bộ"
              placeholder="Chọn cán bộ"
              value={officerId === null ? "" : String(officerId)}
              onChange={(value) => setOfficerId(Number(value))}
              options={officers.map((o) => ({
                value: String(o.id),
                label: o.full_name || o.email,
              }))}
              hint={
                officer && officer.unit_id == null
                  ? "Người này chưa thuộc đơn vị nào nên chưa đặt được định mức riêng."
                  : undefined
              }
            />
          )}
          {metric && (
            <ConfigConflictWarnings
              metric={metric}
              scope={scope}
              unitId={unitId}
              officerId={officerId}
            />
          )}
        </>
      )}
    </KpiFormDialog>
  );
}

function Choice({
  label,
  placeholder,
  value,
  onChange,
  options,
  hint,
}: {
  label: string;
  placeholder?: string;
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string }[];
  hint?: ReactNode;
}) {
  const id = useId();
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id}>
          <SelectValue placeholder={placeholder} />
        </SelectTrigger>
        <SelectContent>
          {options.map((option) => (
            <SelectItem key={option.value} value={option.value}>
              {option.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}
