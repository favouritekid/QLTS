"use client";

import { useState } from "react";

import { KpiFormDialog } from "@/components/kpi/KpiFormDialog";
import { parseNumber } from "@/components/kpi/NumberField";
import { RecheckNotice } from "@/components/kpi/RecheckNotice";
import { useStandingError } from "@/components/kpi/useStandingError";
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
import {
  monthsFrom,
  type AllocationSuggestion,
  type SuggestedAllocation,
} from "@/types/kpi-planning.types";
import { ChangedNotice } from "./ChangedNotice";
import { describeMonthPassed, describeRemaining } from "./describe-remaining";
import { MonthSelect } from "./MonthSelect";

interface Props {
  unitName: string;
  unitPlanId: number;
  openMonth: number;
  /** Bảng chỉ tiêu đang được hỏi lại; tháng đang mở lấy ở đó. */
  checking: boolean;
  onRecheck: () => void;
  onClose: () => void;
}

const isSame = (a: AllocationSuggestion, b: AllocationSuggestion) =>
  JSON.stringify(a) === JSON.stringify(b);

/**
 * Chia đều phần các tháng còn lại. Máy chủ gợi ý, người giao sửa rồi lưu.
 *
 * Đổi người được chọn hay đổi tháng là một gợi ý khác, nên số vừa sửa tay bỏ đi.
 *
 * Hộp dựa vào hai nguồn: gợi ý, và tháng đang mở của Bảng chỉ tiêu. Đang hỏi lại nguồn nào
 * thì cũng chưa lưu được, và "Kiểm tra lại" hỏi lại cả hai.
 */
export function EvenSplitDialog({
  unitName,
  unitPlanId,
  openMonth,
  checking: boardChecking,
  onRecheck,
  onClose,
}: Props) {
  const [month, setMonth] = useState(openMonth);
  const fromMonth = Math.max(month, openMonth);
  // `null` = để máy chọn người chưa được giao.
  const [picked, setPicked] = useState<number[] | null>(null);
  const [edits, setEdits] = useState<Record<number, string>>({});

  const suggestion = useAllocationSuggestion(unitPlanId, {
    from_month: fromMonth,
    // Không chọn ai thì vẫn hỏi danh sách mặc định, để còn dòng mà chọn người mới.
    officer_ids: picked?.length ? picked : undefined,
  });
  const error = useStandingError(suggestion, JSON.stringify([fromMonth, picked]));
  const checking = boardChecking || suggestion.isFetching;
  const recheck = () => {
    onRecheck();
    void suggestion.refetch();
  };
  const allocate = useAllocateOfficers(unitPlanId);
  const saving = allocate.isPending || allocate.isSuccess;

  // Câu trả lời cho đúng lựa chọn hiện tại; chưa trả lời hay bị từ chối thì chưa có.
  const answer = error ? undefined : suggestion.data;
  // Bảng đang hiện là câu trả lời gần nhất: bị từ chối thì vẫn còn bảng để bỏ chọn người
  // không nhận được, thay vì phải đóng hộp và mất số đã gõ.
  const [shown, setShown] = useState<AllocationSuggestion>();
  // Bảng người dùng đã xem. Trống khi họ vừa tự đổi lựa chọn: bảng tới sau đó là xem luôn.
  const [seen, setSeen] = useState<AllocationSuggestion>();
  if (answer && answer !== shown) setShown(answer);
  if (answer && !seen) setSeen(answer);

  const changes: string[] = [];
  if (!saving) {
    if (month !== fromMonth) changes.push(describeMonthPassed(month, fromMonth));
    if (seen && shown && !isSame(seen, shown)) {
      changes.push(
        "Bảng dưới đây vừa được tính lại theo số mới nhất của đơn vị. Xem lại rồi lưu.",
      );
    }
  }

  const items = shown?.items ?? [];
  const chosenIds =
    picked ?? items.filter((item) => item.chosen).map((item) => item.officer_id);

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
  const available = Math.max(shown?.remaining ?? 0, 0);
  const tooMany = added > available;

  const toggle = (item: SuggestedAllocation, checked: boolean) => {
    // Bảng chưa đúng với lựa chọn hiện tại thì đổi người là để gỡ chỗ đang vướng, không
    // phải để chia lại từ đầu: giữ số đã gõ, và bảng mới về thì phải xem lại.
    if (answer) {
      setSeen(undefined);
      // Đang không chọn ai thì số đã gõ là của lúc gỡ chỗ vướng: chọn lại thì vẫn còn.
      if (chosenIds.length > 0) setEdits({});
    }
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
        !answer ||
        checking ||
        changes.length > 0 ||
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
            expected_pool: answer?.pool,
            expected_remaining: answer?.remaining,
            reason,
          },
          { onSuccess: onClose },
        )
      }
      onClose={onClose}
    >
      <MonthSelect
        label="Chia phần từ tháng"
        months={monthsFrom(openMonth)}
        value={fromMonth}
        onChange={(next) => {
          setEdits({});
          setSeen(undefined);
          // Đổi tháng thì danh sách người nhận được cũng đổi.
          setPicked(null);
          setMonth(next);
        }}
        hint="Phần của các tháng trước đó không đem chia."
      />

      <ChangedNotice
        changes={changes}
        onAccept={() => {
          setMonth(fromMonth);
          setSeen(shown);
        }}
      />
      {error && (
        <RecheckNotice checking={checking} onRecheck={recheck}>
          {parseApiError(error, "Không lấy được gợi ý chia")}
        </RecheckNotice>
      )}
      {!shown ? (
        !error && <Skeleton className="h-40 w-full" />
      ) : items.length === 0 ? (
        !error && (
          <RecheckNotice checking={checking} onRecheck={recheck}>
            Đơn vị chưa có cán bộ nào nhận được chỉ tiêu.
          </RecheckNotice>
        )
      ) : (
        <div
          aria-busy={checking}
          className={answer && !checking ? undefined : "opacity-60"}
        >
          <p className="my-2 text-sm">
            Đem chia {formatInt(shown.pool)} em. Cả năm đơn vị{" "}
            {describeRemaining(shown.remaining)}.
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
          <div className="mt-2">
            {chosenIds.length === 0 ? (
              // Bỏ chọn hết là về đúng câu hỏi ban đầu nên không tự hỏi lại: danh sách có thể
              // còn thiếu người vừa đủ điều kiện.
              <RecheckNotice quiet checking={checking} onRecheck={recheck}>
                Chưa chọn cán bộ nào. Không thấy người cần giao trong bảng thì kiểm tra lại.
              </RecheckNotice>
            ) : tooMany ? (
              <RecheckNotice checking={checking} onRecheck={recheck}>
                {`Thêm tất cả ${formatInt(added)} em, đơn vị chỉ còn giao được ${formatInt(available)} em.`}
              </RecheckNotice>
            ) : (
              <p className="text-sm text-muted-foreground">
                {checking
                  ? "Đang lấy số mới nhất của đơn vị…"
                  : `${added < 0 ? "Bớt" : "Thêm"} tất cả ${formatInt(Math.abs(added))} em. Sau khi lưu đơn vị ${describeRemaining(shown.remaining - added)}.`}
              </p>
            )}
          </div>
        </div>
      )}
    </KpiFormDialog>
  );
}
