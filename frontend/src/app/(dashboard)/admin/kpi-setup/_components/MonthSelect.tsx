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

interface Props {
  label: string;
  /** Các tháng chọn được. */
  months: readonly number[];
  value: number;
  onChange: (month: number) => void;
  hint?: string;
}

export function MonthSelect({ label, months, value, onChange, hint }: Props) {
  const id = useId();
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <Select
        value={String(value)}
        onValueChange={(month) => {
          // Trang được hiện lại với tháng khác thì Radix tự báo chuỗi rỗng, không phải ai chọn.
          if (month) onChange(Number(month));
        }}
      >
        <SelectTrigger id={id} aria-describedby={hint ? `${id}-hint` : undefined}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {months.map((month) => (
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
