"use client";

import { useId } from "react";

import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { MONTHS } from "@/types/kpi-planning.types";

interface Props {
  label: string;
  /** Tháng sớm nhất còn sửa được. */
  openMonth: number;
  value: number;
  onChange: (month: number) => void;
  hint?: string;
}

/** Chọn một tháng từ tháng đang mở tới tháng 12. */
export function MonthSelect({ label, openMonth, value, onChange, hint }: Props) {
  const id = useId();
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <Select value={String(value)} onValueChange={(v) => onChange(Number(v))}>
        <SelectTrigger id={id} aria-describedby={hint ? `${id}-hint` : undefined}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {MONTHS.filter((month) => month >= openMonth).map((month) => (
            <SelectItem key={month} value={String(month)}>
              Tháng {month}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {hint && (
        <p id={`${id}-hint`} className="text-xs text-muted-foreground">
          {hint}
        </p>
      )}
    </div>
  );
}
