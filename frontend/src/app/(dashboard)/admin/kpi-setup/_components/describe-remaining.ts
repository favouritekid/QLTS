import { formatInt } from "@/lib/format";
import type { OfficerCoverage } from "@/types/kpi-setup.types";

/** Phần đơn vị chưa giao. Kế hoạch cũ có thể đã giao vượt, khi ấy số là số âm. */
export const describeRemaining = (remaining: number): string =>
  remaining < 0
    ? `giao vượt ${formatInt(-remaining)} em`
    : `còn ${formatInt(remaining)} em chưa giao`;

/** Chỉ tiêu một cán bộ đang có và phần còn giữ từ tháng đang mở. */
export const describeHolding = (officer: OfficerCoverage, openMonth: number): string =>
  `Đang có ${formatInt(officer.annual_target ?? 0)} em cả năm, trong đó còn giữ ${formatInt(officer.held_target)} em từ tháng ${openMonth}.`;

export const describeTargetChange = (seen: number, current: number): string =>
  `Chỉ tiêu của cán bộ này vừa được đổi từ ${formatInt(seen)} thành ${formatInt(current)} em.`;

export const describeMonthPassed = (month: number, next: number): string =>
  `Tháng ${month} đã qua, nên hộp chuyển sang tháng ${next}.`;
