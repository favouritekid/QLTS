"use client";

import { useState } from "react";

import { KpiFormDialog } from "@/components/kpi/KpiFormDialog";
import { parseNumber } from "@/components/kpi/NumberField";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useAllocateOfficers, useAllocationSuggestion } from "@/hooks/useKpiPlanning";
import { formatInt } from "@/lib/format";
import { parseApiError } from "@/lib/utils/api-errors";
import type { SuggestedAllocation } from "@/types/kpi-planning.types";
import { describeRemaining } from "./describe-remaining";
import { MonthSelect } from "./MonthSelect";
import { ChangedNotice, useSeenNumbers } from "./seen-numbers";

interface Props {
  unitName: string;
  unitPlanId: number;
  openMonth: number;
  onClose: () => void;
}

/**
 * Chia đều phần các tháng còn lại. Máy chủ gợi ý, người giao sửa rồi lưu.
 *
 * Đổi người được chọn hay đổi tháng là một gợi ý khác, nên số vừa sửa tay bỏ đi.
 */
export function EvenSplitDialog({
  unitName,
  unitPlanId,
  openMonth,
  onClose,
}: Props) {
  // `null` = chưa chọn, theo tháng đang mở.
  const [month, setMonth] = useState<number | null>(null);
  const fromMonth = month ?? openMonth;
  // `null` = để máy chọn người chưa được giao.
  const [picked, setPicked] = useState<number[] | null>(null);
  const [edits, setEdits] = useState<Record<number, string>>({});
  const nobody = picked?.length === 0;

  const suggestion = useAllocationSuggestion(
    unitPlanId,
    { from_month: fromMonth, officer_ids: picked ?? undefined },
    !nobody,
  );
  const allocate = useAllocateOfficers(unitPlanId);

  const items = suggestion.data?.items ?? [];
  const chosenIds =
    picked ?? items.filter((item) => item.chosen).map((item) => item.officer_id);
  const updating = !nobody && (suggestion.isFetching || suggestion.isPlaceholderData);
  const saving = allocate.isPending || allocate.isSuccess;
  const { changed: outdated, accept, forget } = useSeenNumbers(
    updating || saving || !suggestion.data ? undefined : JSON.stringify(suggestion.data),
  );

  const rows = items.map((item) => {
    const chosen = chosenIds.includes(item.officer_id);
    const suggested = chosen ? item.annual_target : item.current_target;
    // Ô của người không được chọn đang khoá, nên số sửa tay lúc trước không còn tính.
    const text = (chosen ? edits[item.officer_id] : undefined) ?? String(suggested);
    return {
      item,
      chosen,
      text,
      // Đang có mà muốn về 0 thì dùng "Trả về đơn vị", không phải giao 0 em.
      target: parseNumber(text, {
        min: item.current_target > 0 ? 1 : 0,
        max: 10_000,
        integer: true,
      }),
    };
  });
  const changed = rows.filter((row) => row.target !== row.item.current_target);
  const invalid = rows.some((row) => row.target === null);
  const added = rows.reduce(
    (sum, row) => sum + (row.target ?? 0) - row.item.current_target,
    0,
  );
  const available = Math.max(suggestion.data?.remaining ?? 0, 0);
  const tooMany = added > available;

  const restart = () => {
    setEdits({});
    forget();
  };
  const toggle = (item: SuggestedAllocation, checked: boolean) => {
    restart();
    setPicked(
      checked
        ? [...chosenIds, item.officer_id]
        : chosenIds.filter((id) => id !== item.officer_id),
    );
  };

  return (
    <KpiFormDialog
      title="Chia đều chỉ tiêu"
      description={unitName}
      confirmLabel="Lưu"
      disabled={
        updating ||
        suggestion.isError ||
        outdated ||
        invalid ||
        tooMany ||
        changed.length === 0
      }
      pending={allocate.isPending}
      className="sm:max-w-2xl"
      onConfirm={(reason) =>
        allocate.mutate(
          {
            from_month: fromMonth,
            items: changed.map(({ item, target }) => ({
              officer_id: item.officer_id,
              annual_target: target ?? 0,
              current_target: item.current_target,
            })),
            reason,
          },
          { onSuccess: onClose },
        )
      }
      onClose={onClose}
    >
      <MonthSelect
        label="Chia phần từ tháng"
        openMonth={openMonth}
        value={fromMonth}
        onChange={(next) => {
          restart();
          // Đổi tháng thì danh sách người nhận được cũng đổi.
          setPicked(null);
          setMonth(next);
        }}
        hint="Phần của các tháng trước đó không đem chia."
      />

      {suggestion.error ? (
        <p className="text-sm text-destructive">
          {parseApiError(suggestion.error, "Không lấy được gợi ý chia")}
        </p>
      ) : !suggestion.data ? (
        <Skeleton className="h-40 w-full" />
      ) : items.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Đơn vị chưa có cán bộ nào nhận được chỉ tiêu.
        </p>
      ) : (
        <div aria-busy={updating} className={updating ? "opacity-60" : undefined}>
          {outdated && (
            <ChangedNotice onAccept={accept}>
              Chỉ tiêu trong đơn vị vừa được đổi ở nơi khác, bảng dưới đây đã theo số mới.
            </ChangedNotice>
          )}
          <p className="my-2 text-sm">
            Đem chia {formatInt(suggestion.data.pool)} em. Cả năm đơn vị{" "}
            {describeRemaining(suggestion.data.remaining)}.
          </p>
          <div className="max-h-[320px] overflow-auto rounded-md border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-10">
                    <span className="sr-only">Chọn</span>
                  </TableHead>
                  <TableHead>Cán bộ</TableHead>
                  <TableHead className="text-right">Đang có</TableHead>
                  <TableHead className="text-right">Thêm</TableHead>
                  <TableHead className="w-28 text-right">Thành</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map(({ item, chosen, text, target }) => (
                  <TableRow key={item.officer_id}>
                    <TableCell>
                      <Checkbox
                        aria-label={`Chọn ${item.officer_name}`}
                        checked={chosen}
                        onCheckedChange={(checked) => toggle(item, checked === true)}
                      />
                    </TableCell>
                    <TableCell>{item.officer_name}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatInt(item.current_target)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {target === null ? "—" : formatInt(target - item.current_target)}
                    </TableCell>
                    <TableCell className="text-right">
                      <Input
                        type="number"
                        min={0}
                        max={10000}
                        step={1}
                        className="h-8 text-right"
                        aria-label={`Chỉ tiêu cả năm của ${item.officer_name}`}
                        aria-invalid={target === null || undefined}
                        disabled={!chosen}
                        value={text}
                        onChange={(e) =>
                          setEdits((old) => ({
                            ...old,
                            [item.officer_id]: e.target.value,
                          }))
                        }
                      />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <p
            className={
              tooMany
                ? "mt-2 text-sm text-destructive"
                : "mt-2 text-sm text-muted-foreground"
            }
          >
            {tooMany
              ? `Thêm tất cả ${formatInt(added)} em, đơn vị chỉ còn giao được ${formatInt(available)} em.`
              : `${added < 0 ? "Bớt" : "Thêm"} tất cả ${formatInt(Math.abs(added))} em. Sau khi lưu đơn vị ${describeRemaining(suggestion.data.remaining - added)}.`}
          </p>
        </div>
      )}
    </KpiFormDialog>
  );
}
