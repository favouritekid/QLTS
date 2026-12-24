import { formatInt } from "@/lib/format";

/** Phần đơn vị chưa giao. Kế hoạch cũ có thể đã giao vượt, khi ấy số là số âm. */
export const describeRemaining = (remaining: number): string =>
  remaining < 0
    ? `giao vượt ${formatInt(-remaining)} em`
    : `còn ${formatInt(remaining)} em chưa giao`;
