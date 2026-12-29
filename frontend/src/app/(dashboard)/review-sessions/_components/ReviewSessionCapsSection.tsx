"use client"

import type { Dispatch, SetStateAction } from "react"
import { Loader2, RefreshCw } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { useReviewCaps } from "@/lib/hooks/use-review-outcome"
import { useReviewWritesPending } from "@/lib/hooks/use-review-sessions"
import { newCapDraft, type CapDraft } from "@/lib/review-sessions/cap-draft"
import { detachedWriteErrorMessage, type ReadState } from "@/lib/review-sessions/member-messages"
import { describeReviewSessionError } from "@/lib/review-sessions/messages"
import {
  CAPS_DISCARD,
  CAPS_EDIT,
  CAPS_EMPTY,
  DIFFERS_LABEL,
  LOADING,
  NOT_ENTERED,
  PAPER_FROM_REMOVED,
  PAPER_NOTE,
  PAPER_TITLE,
  capsTitle,
  inListText,
  majorWithDegree,
  totalsText,
} from "@/lib/review-sessions/outcome-messages"
import type { ReviewCaps } from "@/lib/zod/review-outcome"

import { RemovedMembersBlock, type MarkDraft } from "./RemovedMembersBlock"
import { ReviewErrorAlert } from "./ReviewErrorAlert"
import { ReviewSessionCapsEditor } from "./ReviewSessionCapsEditor"

function Differs({ testId }: { testId: string }) {
  return (
    <Badge variant="warning" className="ml-2" data-testid={testId}>
      {DIFFERS_LABEL}
    </Badge>
  )
}

function CapsView({ caps }: { caps: ReviewCaps }) {
  const other = caps.other_on_paper
  const showPaper = caps.has_old_decision || caps.paper_only.length > 0 || other !== null
  return (
    <>
      {caps.rows.length === 0 ? (
        <p className="text-sm text-muted-foreground" data-testid="so-em-rong">
          {CAPS_EMPTY}
        </p>
      ) : (
        <Table data-testid="so-em-bang">
          <TableHeader>
            <TableRow>
              <TableHead>Ngành</TableHead>
              <TableHead>Số tối đa</TableHead>
              <TableHead>Trong danh sách</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {caps.rows.map((r) => (
              <TableRow key={r.offering_academic_info_id} data-testid={`so-em-nganh-${r.offering_academic_info_id}`}>
                <TableCell>{majorWithDegree(r)}</TableCell>
                <TableCell>
                  {r.max_admissions === null ? NOT_ENTERED : r.max_admissions}
                  {r.differs ? <Differs testId={`so-em-lech-${r.offering_academic_info_id}`} /> : null}
                </TableCell>
                <TableCell>{inListText(r.in_list, r.removed_counted)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}

      {showPaper ? (
        <div className="space-y-1 text-sm" data-testid="so-em-nganh-khac">
          <h3 className="font-semibold">{PAPER_TITLE}</h3>
          <p className="text-xs text-muted-foreground">{PAPER_NOTE}</p>
          <ul className="space-y-1">
            {caps.paper_only.map((p, i) => (
              <li key={`${i}-${p.major_label}`}>
                {p.major_label}: {p.max_admissions}
                {p.from_removed_major ? <span className="block text-xs text-muted-foreground">{PAPER_FROM_REMOVED}</span> : null}
              </li>
            ))}
          </ul>
          {other !== null ? (
            <div data-testid="so-em-cong-nganh-khac">
              Cộng nhóm này: {other.paper_total === null ? NOT_ENTERED : other.paper_total}, {inListText(other.in_list, other.removed_counted)}
              {other.differs ? <Differs testId="so-em-lech-nganh-khac" /> : null}
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="text-sm font-medium" data-testid="so-em-tong">
        {totalsText(caps.totals)}
        {caps.totals.matches === false ? <Differs testId="so-em-lech-tong" /> : null}
      </div>
    </>
  )
}

interface Props {
  sessionId: number
  /** trang đang tải lại ⇒ khoá nút ghi */
  busy: boolean
  /** bản soạn số em, `null` = đang xem. Màn cha giữ để trang tải lại lỗi không mất chữ đã gõ. */
  draft: CapDraft | null
  onDraftChange: Dispatch<SetStateAction<CapDraft | null>>
  markDraft: MarkDraft | null
  onMarkDraftChange: Dispatch<SetStateAction<MarkDraft | null>>
}

/** Thẻ "Số em theo Quyết định". Chỉ dựng cho người máy chủ cho đọc `GET …/caps` (màn cha quyết). */
export function ReviewSessionCapsSection(props: Props) {
  const { sessionId, busy, draft, onDraftChange, markDraft, onMarkDraftChange } = props
  const q = useReviewCaps(sessionId)
  const read: ReadState = { isFetching: q.isFetching, isError: q.isError, dataUpdatedAt: q.dataUpdatedAt }
  const reload = () => void q.refetch()
  const pending = useReviewWritesPending(sessionId)

  if (q.isError) {
    return (
      <section className="space-y-2 rounded-md border p-4" data-testid="so-em">
        <ReviewErrorAlert testId="so-em-tai-loi" message={describeReviewSessionError(q.error, "read").message} />
        {/* Thẻ tải lỗi thì ô soạn bị tháo, câu từ chối của lần ghi vẫn phải còn. */}
        {draft?.writeError ? (
          <ReviewErrorAlert testId="so-em-loi" message={detachedWriteErrorMessage(draft.writeError.view, "page_failed")} />
        ) : null}
        {markDraft?.error ? (
          <ReviewErrorAlert testId="dau-loi" message={detachedWriteErrorMessage(markDraft.error.view, "page_failed")} />
        ) : null}
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => void q.refetch()} disabled={q.isFetching} data-testid="so-em-tai-lai">
            <RefreshCw className="mr-1 h-4 w-4" />
            Tải lại
          </Button>
          {draft !== null ? (
            <Button
              variant="ghost"
              disabled={pending.includes(draft.draftId)}
              onClick={() => onDraftChange(null)}
              data-testid="so-em-bo"
            >
              {CAPS_DISCARD}
            </Button>
          ) : null}
        </div>
      </section>
    )
  }

  if (!q.data) {
    return (
      <section className="rounded-md border p-4" data-testid="so-em">
        <p className="flex items-center gap-2 text-sm text-muted-foreground" data-testid="so-em-dang-tai">
          <Loader2 className="h-4 w-4 animate-spin" /> {LOADING}
        </p>
      </section>
    )
  }

  const caps = q.data
  return (
    <section className="space-y-3 rounded-md border p-4" data-testid="so-em">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">{capsTitle(caps.has_old_decision)}</h2>
        {draft === null && caps.available_actions.includes("edit_caps") ? (
          <Button
            variant="outline"
            size="sm"
            disabled={busy || q.isFetching || pending.length > 0}
            onClick={() => onDraftChange(newCapDraft(caps.session_version))}
            data-testid="so-em-sua"
          >
            {CAPS_EDIT}
          </Button>
        ) : null}
      </div>
      {draft === null ? (
        <>
          <CapsView caps={caps} />
          <RemovedMembersBlock
            sessionId={sessionId}
            version={caps.session_version}
            members={caps.removed_members}
            busy={busy || q.isFetching}
            draft={markDraft}
            onDraftChange={onMarkDraftChange}
            read={read}
            onReload={reload}
          />
        </>
      ) : (
        <ReviewSessionCapsEditor
          sessionId={sessionId}
          caps={caps}
          busy={busy || q.isFetching}
          draft={draft}
          onDraftChange={onDraftChange}
          read={read}
          onReload={reload}
        />
      )}
    </section>
  )
}
