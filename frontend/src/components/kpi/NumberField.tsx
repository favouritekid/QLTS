// src/components/kpi/NumberField.tsx
"use client";

import { useId, type ComponentProps, type ReactNode } from "react";

import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/** Số trong ô nhập, hoặc `null` khi ô trống, sai dạng hay ngoài khoảng. */
export function parseNumber(
  text: string,
  { min, max, integer = false }: { min: number; max: number; integer?: boolean },
): number | null {
  if (text.trim() === "") return null;
  const value = Number(text);
  if (!Number.isFinite(value) || value < min || value > max) return null;
  return integer && !Number.isInteger(value) ? null : value;
}

interface Props
  extends Omit<ComponentProps<typeof Input>, "type" | "id" | "value" | "onChange"> {
  label: ReactNode;
  value: string;
  onChange: (value: string) => void;
  hint?: ReactNode;
  invalid?: boolean;
}

/** Ô nhập số giữ nguyên chữ người dùng gõ, để xoá trắng rồi gõ lại được. */
export function NumberField({
  label,
  value,
  onChange,
  hint,
  invalid = false,
  ...input
}: Props) {
  const id = useId();
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>{label}</Label>
      <Input
        {...input}
        id={id}
        type="number"
        value={value}
        aria-invalid={invalid || undefined}
        aria-describedby={hint ? `${id}-hint` : undefined}
        onChange={(e) => onChange(e.target.value)}
      />
      {hint && (
        <p
          id={`${id}-hint`}
          className={
            invalid
              ? "text-xs text-destructive"
              : "text-xs text-muted-foreground"
          }
        >
          {hint}
        </p>
      )}
    </div>
  );
}
