"use client";

import { useState } from "react";

import { KpiFormDialog } from "@/components/kpi/KpiFormDialog";
import { useReleaseOfficer } from "@/hooks/useKpiPlanning";
import { formatInt } from "@/lib/format";
import type { OfficerCoverage } from "@/types/kpi-setup.types";
import { ChangedNotice } from "./ChangedNotice";
import {
  describeHolding,
  describeMonthPassed,
  describeTargetChange,
} from "./describe-remaining";
import { MonthSelect } from "./MonthSelect";

interface Props {
  unitName: string;
  officer: OfficerCoverage;
  officerPlanId: number;
  /** Đã trả hết: người đã chuyển đi thì mất dòng, giao lại thì thành một kế hoạch khác. */
  planGone: boolean;
  openMonth: number;
  defaultMonth: number;
  onClose: () => void;
}

/** Trả phần các tháng còn lại về đơn vị, để giao lại cho người khác. */
export function ReleaseDialog({
  unitName,
  officer,
  officerPlanId,
  planGone,
  openMonth,
  defaultMonth,
  onClose,
}: Props) {
  const { returnable } = officer;
  const annual = officer.annual_target ?? 0;
  const months = Object.keys(returnable).map(Number);
  // Giữ đúng tháng người dùng đang thấy, kể cả khi bảng tải lại gợi ý tháng khác. Chỉ khi
  // không trả về từ tháng ấy được nữa mới chuyển.
  const keep = (wanted: number) =>
    [wanted, defaultMonth].find((m) => months.includes(m)) ?? months.at(-1) ?? wanted;
  const [month, setMonth] = useState(() => keep(defaultMonth));
  const fromMonth = keep(month);
  const returned = returnable[fromMonth] ?? 0;
  // Hai số người dùng đang thấy trong hộp.
  const [seen, setSeen] = useState({ annual, returned });

  const release = useReleaseOfficer(officerPlanId);
  const saving = release.isPending || release.isSuccess;
  const gone = !saving && planGone;
  const canRelease = !gone && months.length > 0;

  const changes: string[] = [];
  if (canRelease && !saving) {
    if (month < openMonth) {
      changes.push(describeMonthPassed(month, fromMonth));
    } else if (month !== fromMonth) {
      changes.push(
        `Từ tháng ${month} cán bộ này không còn giữ chỉ tiêu nào, nên hộp chuyển sang tháng ${fromMonth}.`,
      );
    } else if (seen.returned !== returned) {
      changes.push(
        `Phần trả về từ tháng ${fromMonth} vừa được đổi từ ${formatInt(seen.returned)} thành ${formatInt(returned)} em.`,
      );
    }
    if (seen.annual !== annual) {
      changes.push(describeTargetChange(seen.annual, annual));
    }
  }

  const describeHeld = () => {
    if (gone)
      return "Chỉ tiêu mà hộp này đang mở đã được trả hết về đơn vị. Đóng hộp rồi xem lại bảng.";
    if (!canRelease)
      return `Cán bộ này không còn giữ chỉ tiêu nào từ tháng ${openMonth}.`;
    if (officer.held_target > 0)
      return `${describeHolding(officer, openMonth)} Phần trả về giao lại được cho người khác.`;
    return "Các tháng còn lại là 0 em nhưng vẫn đang giao cho cán bộ này. Trả về thì đơn vị khác mới giao được cho cán bộ ấy.";
  };

  return (
    <KpiFormDialog
      title="Trả chỉ tiêu về đơn vị"
      description={`${officer.officer_name} · ${unitName}`}
      confirmLabel="Trả về đơn vị"
      disabled={!canRelease || changes.length > 0}
      pending={release.isPending}
      onConfirm={(reason) =>
        release.mutate(
          {
            from_month: fromMonth,
            current_target: annual,
            expected_return: returned,
            reason,
          },
          { onSuccess: onClose },
        )
      }
      onClose={onClose}
    >
      <p className="text-sm text-muted-foreground">{describeHeld()}</p>
      <ChangedNotice
        changes={changes}
        onAccept={() => {
          setMonth(fromMonth);
          setSeen({ annual, returned });
        }}
      />
      {canRelease && (
        <>
          <MonthSelect
            label="Trả về từ tháng"
            months={months}
            value={fromMonth}
            onChange={(next) => {
              setMonth(next);
              // Tự chọn tháng thì thấy ngay phần trả về của tháng ấy.
              setSeen({ ...seen, returned: returnable[next] ?? 0 });
            }}
            hint="Chỉ tiêu các tháng trước đó vẫn tính cho cán bộ này."
          />
          <p className="text-sm" aria-live="polite">
            {returned > 0
              ? `Đơn vị nhận lại ${formatInt(returned)} em, cán bộ này còn ${formatInt(annual - returned)} em cả năm.`
              : `Không có em nào để trả về, chỉ ngừng giao từ tháng ${fromMonth}. Chỉ tiêu cả năm vẫn là ${formatInt(annual)} em.`}
          </p>
        </>
      )}
    </KpiFormDialog>
  );
}
