// src/components/kpi/describePlanChanges.ts
// Đổi vết của một kế hoạch thành câu người đọc hiểu được.
import { formatInt, formatPercent } from "@/lib/format";
import {
  FIELD_LABELS,
  type KpiPlanHistoryEntry,
  type OverridableField,
} from "@/types/kpi-planning.types";

/** Khớp các hành động `kpi_planning_service` ghi vết. */
export const HISTORY_ACTION_LABELS: Record<string, string> = {
  created: "Lập kế hoạch",
  cloned: "Chép kế hoạch",
  updated: "Sửa kế hoạch",
  deleted: "Xoá kế hoạch",
  recalculated: "Đếm lại ngày công và số ước tính",
  allocated: "Giao chỉ tiêu",
  released: "Trả chỉ tiêu về đơn vị",
  month_overridden: "Đặt mục tiêu tháng",
  month_override_cleared: "Bỏ số đặt tay",
};

type Formatter = (value: number) => string;

const asWeight: Formatter = (value) => formatPercent(value * 100, 2);
const asRate: Formatter = (value) => formatPercent(value, 2);

const PLAN_FIELDS: Record<string, { label: string; format: Formatter }> = {
  annual_enrollment_target: { label: "Chỉ tiêu năm", format: formatInt },
  sla_target: { label: "Liên hệ đúng hạn", format: asRate },
  response_time_target: {
    label: "Thời gian phản hồi",
    format: (value) => `${value} giờ`,
  },
};

const MONTHLY_FIELDS: Record<
  string,
  { label: string; empty: string; format: Formatter }
> = {
  monthly_targets: {
    label: "Chỉ tiêu từng tháng",
    empty: "không giao",
    format: formatInt,
  },
  leftover_targets: {
    label: "Số sót ở tháng không giao",
    empty: "không còn",
    format: formatInt,
  },
  seasonal_weights: {
    label: "Tỷ trọng từng tháng",
    empty: "mặc định",
    format: asWeight,
  },
};

const show = (value: unknown, format: Formatter, empty: string) =>
  typeof value === "number" ? format(value) : empty;

const asList = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);

function monthlyLines(field: string, before: unknown, after: unknown): string[] {
  const { label, empty, format } = MONTHLY_FIELDS[field];
  const [old, now] = [asList(before), asList(after)];
  const isNew = old.length === 0;
  const parts = Array.from({ length: 12 }, (_, i) => i)
    .filter((i) => (isNew ? now[i] != null : (old[i] ?? null) !== (now[i] ?? null)))
    .map((i) =>
      isNew
        ? `T${i + 1} ${show(now[i], format, empty)}`
        : `T${i + 1} ${show(old[i], format, empty)} → ${show(now[i], format, empty)}`,
    );
  return parts.length > 0 ? [`${label}: ${parts.join("; ")}`] : [];
}

interface MonthValue {
  value: number | null;
  overridden: boolean;
}

function showMonthValue(state: MonthValue | undefined): string {
  if (state?.value == null) return "trống";
  return `${formatInt(state.value)} (${state.overridden ? "đặt tay" : "máy tính"})`;
}

/**
 * `month_7.consultations_daily` → "Tháng 7, Tư vấn mỗi ngày: 12 (máy tính) → 30 (đặt tay)".
 *
 * Đặt lại đúng số cũ với lý do mới cũng có vết: khi ấy ghi "giữ 30 (đặt tay)".
 */
function monthLine(field: string, before: unknown, after: unknown): string {
  const [month, name] = field.replace("month_", "").split(".");
  const label =
    name === "working_days" ? "Ngày công" : FIELD_LABELS[name as OverridableField];
  const [old, now] = [before, after].map((state) =>
    showMonthValue(state as MonthValue | undefined),
  );
  return `Tháng ${month}, ${label ?? name}: ${old === now ? `giữ ${now}` : `${old} → ${now}`}`;
}

function changeLines(field: string, before: unknown, after: unknown): string[] {
  if (field in MONTHLY_FIELDS) return monthlyLines(field, before, after);
  if (field.startsWith("month_")) return [monthLine(field, before, after)];
  const plain = PLAN_FIELDS[field];
  if (!plain) return [];
  const now = show(after, plain.format, "trống");
  return [
    before == null
      ? `${plain.label}: ${now}`
      : `${plain.label}: ${show(before, plain.format, "trống")} → ${now}`,
  ];
}

const FIELD_ORDER = [...Object.keys(PLAN_FIELDS), ...Object.keys(MONTHLY_FIELDS)];

function orderOf(field: string): number {
  const known = FIELD_ORDER.indexOf(field);
  if (known >= 0) return known;
  return FIELD_ORDER.length + Number(/^month_(\d+)/.exec(field)?.[1] ?? 99);
}

/** Mỗi dòng một thay đổi: số của cả kế hoạch trước, rồi từng tháng theo thứ tự. */
export function describeChanges(changes: KpiPlanHistoryEntry["changes"]): string[] {
  return Object.entries(changes)
    .sort(([a], [b]) => orderOf(a) - orderOf(b) || a.localeCompare(b))
    .flatMap(([field, change]) => changeLines(field, change.old, change.new));
}
