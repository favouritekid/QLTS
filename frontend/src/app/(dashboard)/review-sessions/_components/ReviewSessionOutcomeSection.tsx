"use client"

import { useState } from "react"
import Link from "next/link"
import { Loader2, RefreshCw } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useReviewOutcome } from "@/lib/hooks/use-review-outcome"
import { annualQuotaLabel, describeReviewSessionError } from "@/lib/review-sessions/messages"
import {
  BLOCKERS_EMPTY,
  BLOCKERS_TITLE,
  BLOCKS_LABEL,
  COL_LEFT,
  COL_USED,
  DIFFERS_LABEL,
  LOADING,
  NEXT_STEP_PREFIX,
  NOT_ENTERED,
  OUTCOME_TITLE,
  PAPER_TITLE,
  PROFILES_SHOWN,
  RUN_UNUSABLE,
  RUN_UNUSABLE_FACT,
  SEATS_NOT_CONFIGURED,
  WARNING_LABEL,
  groupExceedText,
  inListText,
  majorWithDegree,
  memberTotalText,
  outcomeCounts,
  pathExceedText,
  showMoreText,
  tieSeatsText,
} from "@/lib/review-sessions/outcome-messages"
import type { Blocker, ReviewOutcome } from "@/lib/zod/review-outcome"

import { ReviewErrorAlert } from "./ReviewErrorAlert"

function BlockerItem({ blocker }: { blocker: Blocker }) {
  const [all, setAll] = useState(false)
  const shown = all ? blocker.profiles : blocker.profiles.slice(0, PROFILES_SHOWN)
  const hidden = blocker.profiles.length - shown.length
  const blocks = blocker.blocks_proposal || blocker.blocks_lock
  return (
    <li className="space-y-1" data-testid="dieu-vuong">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant={blocks ? "destructive" : "warning"} data-testid="dieu-vuong-muc">
          {blocks ? BLOCKS_LABEL : WARNING_LABEL}
        </Badge>
        <span>{blocker.text}</span>
      </div>
      <p className="text-muted-foreground">
        {NEXT_STEP_PREFIX}
        {blocker.next_step}
      </p>
      {shown.length ? (
        <ul className="flex flex-wrap gap-x-4 gap-y-1">
          {shown.map((p) => (
            <li key={p.profile_id}>
              <Link href={`/admissions/${p.profile_id}`} target="_blank" rel="noopener noreferrer" className="underline">
                {p.profile_code}
              </Link>
              {p.note !== null ? <span className="ml-1 text-muted-foreground">({p.note})</span> : null}
            </li>
          ))}
        </ul>
      ) : null}
      {hidden > 0 ? (
        <Button variant="ghost" size="sm" onClick={() => setAll(true)} data-testid="dieu-vuong-xem-them">
          {showMoreText(hidden)}
        </Button>
      ) : null}
    </li>
  )
}

/** Gộp theo nhãn người xử lý, giữ thứ tự xuất hiện của máy chủ. */
function groupByOwner(blockers: readonly Blocker[]): [string, Blocker[]][] {
  const groups = new Map<string, Blocker[]>()
  for (const b of blockers) groups.set(b.owner_group_label, [...(groups.get(b.owner_group_label) ?? []), b])
  return [...groups]
}

function OutcomeBody({ data, canRecheck }: { data: ReviewOutcome; canRecheck: boolean }) {
  const total = data.totals.member_count
  const usable = data.run_usable
  const other = data.other_on_paper
  const exceeded = [
    ...data.groups.filter((g) => g.would_exceed).map((g) => ({ key: `nhom-${g.group_id}`, text: groupExceedText(g) })),
    ...data.paths.filter((p) => p.would_exceed).map((p) => ({ key: `duong-${p.admission_path_id}`, text: pathExceedText(p) })),
  ]
  return (
    <>
      <p className="text-sm font-medium" data-testid="chot-so-em">
        {usable
          ? outcomeCounts(data.admitted, data.excluded, data.undecided, total)
          : `${canRecheck ? RUN_UNUSABLE : RUN_UNUSABLE_FACT} ${memberTotalText(total)}`}
      </p>
      <Table data-testid="chot-bang-nganh">
        <TableHeader>
          <TableRow>
            <TableHead>Ngành</TableHead>
            <TableHead>Trúng</TableHead>
            <TableHead>Loại</TableHead>
            <TableHead>Chưa có kết quả</TableHead>
            <TableHead>Số tối đa</TableHead>
            <TableHead>Chỉ tiêu năm</TableHead>
            <TableHead>{COL_USED}</TableHead>
            <TableHead>{COL_LEFT}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {data.majors.map((m) => (
            <TableRow key={m.offering_academic_info_id} data-testid={`chot-nganh-${m.offering_academic_info_id}`}>
              <TableCell>
                {majorWithDegree(m)}
                {m.tie_seats_left > 0 ? (
                  <span className="block text-xs text-muted-foreground">{tieSeatsText(m.tie_seats_left)}</span>
                ) : null}
              </TableCell>
              <TableCell>{usable ? m.admitted : "—"}</TableCell>
              <TableCell>{usable ? m.excluded : "—"}</TableCell>
              <TableCell>{m.undecided}</TableCell>
              <TableCell>
                {m.session_cap === null ? NOT_ENTERED : m.session_cap}
                {m.cap_differs ? (
                  <Badge variant="warning" className="ml-2">
                    {DIFFERS_LABEL}
                  </Badge>
                ) : null}
              </TableCell>
              <TableCell>{annualQuotaLabel(m.annual_admission_quota)}</TableCell>
              <TableCell>{m.used}</TableCell>
              <TableCell>{m.seats_left === null ? SEATS_NOT_CONFIGURED : m.seats_left}</TableCell>
            </TableRow>
          ))}
          {other !== null ? (
            <TableRow data-testid="chot-nganh-khac">
              <TableCell>
                {PAPER_TITLE}
                <span className="block text-xs text-muted-foreground">{inListText(other.in_list, other.removed_counted)}</span>
              </TableCell>
              <TableCell>—</TableCell>
              <TableCell>—</TableCell>
              <TableCell>—</TableCell>
              <TableCell>
                {other.paper_total === null ? NOT_ENTERED : other.paper_total}
                {other.differs ? (
                  <Badge variant="warning" className="ml-2">
                    {DIFFERS_LABEL}
                  </Badge>
                ) : null}
              </TableCell>
              <TableCell>—</TableCell>
              <TableCell>—</TableCell>
              <TableCell>—</TableCell>
            </TableRow>
          ) : null}
        </TableBody>
      </Table>

      {exceeded.length ? (
        <ul className="space-y-1 text-sm" data-testid="chot-vuot-tran">
          {exceeded.map((e) => (
            <li key={e.key}>{e.text}</li>
          ))}
        </ul>
      ) : null}

      <div className="space-y-2 text-sm" data-testid="chot-con-phai-xu-ly">
        <h3 className="font-semibold">{BLOCKERS_TITLE}</h3>
        {data.blockers.length === 0 ? (
          <p className="text-muted-foreground">{BLOCKERS_EMPTY}</p>
        ) : (
          groupByOwner(data.blockers).map(([label, blockers]) => (
            <div key={label} className="space-y-1" data-testid="chot-nhom-viec">
              <h4 className="font-medium">{label}</h4>
              <ul className="space-y-2">
                {blockers.map((b, i) => (
                  <BlockerItem
                    key={`${b.code}:${b.question ?? ""}:${b.cause ?? ""}:${b.major?.offering_academic_info_id ?? ""}:${b.group_id ?? ""}:${i}`}
                    blocker={b}
                  />
                ))}
              </ul>
            </div>
          ))
        )}
      </div>

      {data.propose_blocked_text !== null ? (
        <p className="text-sm text-muted-foreground" data-testid="chot-ly-do-chua-de-xuat">
          {data.propose_blocked_text}
        </p>
      ) : null}
    </>
  )
}

/** Thẻ "Chốt lần xét": chỉ xem. Mọi số, câu, cờ là của máy chủ. `canRecheck`: người xem bấm được nút chạy kiểm ở trang. */
export function ReviewSessionOutcomeSection({ sessionId, canRecheck }: { sessionId: number; canRecheck: boolean }) {
  const q = useReviewOutcome(sessionId)
  return (
    <section className="space-y-3 rounded-md border p-4" data-testid="chot">
      <h2 className="text-lg font-semibold">{OUTCOME_TITLE}</h2>
      {q.isError ? (
        <div className="space-y-2">
          <ReviewErrorAlert testId="chot-tai-loi" message={describeReviewSessionError(q.error, "read").message} />
          <Button variant="outline" size="sm" onClick={() => void q.refetch()} disabled={q.isFetching} data-testid="chot-tai-lai">
            <RefreshCw className="mr-1 h-4 w-4" />
            Tải lại
          </Button>
        </div>
      ) : !q.data ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground" data-testid="chot-dang-tai">
          <Loader2 className="h-4 w-4 animate-spin" /> {LOADING}
        </p>
      ) : (
        <OutcomeBody data={q.data} canRecheck={canRecheck} />
      )}
    </section>
  )
}
