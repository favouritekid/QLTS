"use client"

import type { Dispatch, SetStateAction } from "react"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { usePutReviewCaps } from "@/lib/hooks/use-review-outcome"
import { useReviewWritesPending } from "@/lib/hooks/use-review-sessions"
import {
  addMajor,
  addPaperRow,
  addableMajors,
  buildCapsPlan,
  capDraftConflicts,
  capDraftRows,
  newCapDraft,
  paperDraftRows,
  parseCap,
  removeMajor,
  removePaperRow,
  setCapText,
  setPaperRow,
  type CapDraft,
} from "@/lib/review-sessions/cap-draft"
import { onlyDraft } from "@/lib/review-sessions/draft-id"
import {
  detachedWriteErrorMessage,
  isStaleWrite,
  memberWriteErrorMessage,
  reloadState,
  writeError,
  type ReadState,
  type WriteError,
} from "@/lib/review-sessions/member-messages"
import { RELOAD_BUTTON } from "@/lib/review-sessions/messages"
import {
  CAPS_ADD_LINE,
  CAPS_ADD_MAJOR,
  CAPS_COL_MINE,
  CAPS_COL_SAVED,
  CAPS_DISCARD,
  CAPS_LINE_DELETED,
  CAPS_NOT_EDITABLE,
  CAPS_REMOVE_LINE,
  CAPS_REMOVE_MAJOR,
  CAPS_SAVE,
  CAPS_SAVED,
  CAPS_SAVE_MINE,
  CAPS_STALE_NOTE,
  CAPS_STALE_NO_DIFF,
  CAPS_STALE_TITLE,
  CAPS_USE_NEW,
  CAP_INVALID,
  NOT_ENTERED,
  PAPER_ERROR_TEXT,
  PAPER_FROM_REMOVED,
  PAPER_MAJOR_GONE,
  PAPER_NOTE,
  PAPER_TITLE,
  capsBadMemberHint,
  capsTooMany,
  inListText,
  majorWithDegree,
} from "@/lib/review-sessions/outcome-messages"
import { CAPS_MAX_ITEMS, type ReviewCaps } from "@/lib/zod/review-outcome"

import { ReviewErrorAlert } from "./ReviewErrorAlert"

/** Ngành bị từ chối luôn là ngành vừa gõ số. Gọi tên nó ngay lúc nhận lỗi: bỏ dòng ấy rồi thì bản soạn thôi giữ tên. */
function nameRejectedMajors(failed: WriteError, draft: CapDraft, hasOldDecision: boolean): WriteError {
  const { view, at } = failed
  if (view.reasonCode !== "review_cap_bad_member") return failed
  const ids = view.data?.offering_academic_info_ids
  const majors = (Array.isArray(ids) ? ids : []).map((id) => draft.names[Number(id)] ?? `#${id}`)
  return { view: { ...view, message: `${view.message} ${capsBadMemberHint(majors, hasOldDecision)}` }, at }
}

interface Props {
  sessionId: number
  /** bản `caps` mới nhất */
  caps: ReviewCaps
  busy: boolean
  draft: CapDraft
  onDraftChange: Dispatch<SetStateAction<CapDraft | null>>
  /** lượt đọc `caps` */
  read: ReadState
  onReload: () => void
}

/** Soạn số em. Không giữ bản sao nào của chữ đã gõ; mọi phép dựng dòng và thân gửi ở `cap-draft.ts`. */
export function ReviewSessionCapsEditor({ sessionId, caps, busy, draft, onDraftChange, read, onReload }: Props) {
  const change = (next: (d: CapDraft) => CapDraft) => onDraftChange((d) => (d === null ? d : next(d)))
  const put = usePutReviewCaps(sessionId, {
    onSuccess: (draftId) => {
      onDraftChange(onlyDraft<CapDraft>(draftId, () => null))
      toast.success(CAPS_SAVED)
    },
    onError: (e, draftId) => {
      const failed = writeError(e)
      if (failed.view.errorCode === "REVIEW_SESSION_NOT_DRAFT") {
        onDraftChange(onlyDraft<CapDraft>(draftId, () => null))
        toast.error(failed.view.message)
        return
      }
      const stale = failed.view.errorCode === "REVIEW_SESSION_STALE"
      onDraftChange(
        onlyDraft<CapDraft>(draftId, (d) => ({
          ...d,
          writeError: nameRejectedMajors(failed, d, caps.has_old_decision),
          staleConflict: d.staleConflict || stale,
        })),
      )
    },
  })
  const pending = useReviewWritesPending(sessionId)
  const sending = pending.includes(draft.draftId)
  const locked = busy || pending.length > 0
  const canEdit = caps.available_actions.includes("edit_caps")
  // Vừa bị từ chối vì bản cũ ⇒ chỉ nút "đè lên" mới gửi số phiên bản mới.
  const version = draft.staleConflict ? caps.session_version : draft.baseVersion
  const plan = buildCapsPlan(caps, draft, version)
  const rows = capDraftRows(caps, draft)
  const paperRows = paperDraftRows(caps, draft)
  const addable = addableMajors(caps, draft)
  const conflicts = draft.staleConflict ? capDraftConflicts(caps, draft) : []
  const showPaper = caps.has_old_decision || caps.paper_only.length > 0 || paperRows.length > 0
  const rowCount = plan.body.caps.length + plan.body.paper_only.length
  const tooMany = rowCount > CAPS_MAX_ITEMS
  const canSave = canEdit && !locked && plan.valid && !tooMany
  const off = !canEdit || sending

  const discard = () => onDraftChange(null)
  const save = () => {
    if (!canSave) return
    change((d) => ({ ...d, writeError: null }))
    put.mutate({ draftId: draft.draftId, body: plan.body })
  }
  const failed = draft.writeError

  return (
    <div className="space-y-4" data-testid="so-em-soan">
      {canEdit ? null : (
        <p className="text-sm text-muted-foreground" data-testid="so-em-khong-sua-duoc">
          {CAPS_NOT_EDITABLE}
        </p>
      )}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Ngành</TableHead>
            <TableHead>Số tối đa</TableHead>
            <TableHead>Trong danh sách</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((r) => {
            const id = r.major.offering_academic_info_id
            const label = majorWithDegree(r.major)
            const invalid = parseCap(r.text).kind === "invalid"
            return (
              <TableRow key={id} data-testid={`so-em-dong-${id}`}>
                <TableCell>{label}</TableCell>
                <TableCell>
                  <Input
                    data-testid={`so-em-o-${id}`}
                    aria-label={`Số tối đa ${label}`}
                    aria-invalid={invalid}
                    aria-describedby={invalid ? `so-em-o-loi-${id}` : undefined}
                    inputMode="numeric"
                    className="w-24"
                    value={r.text}
                    disabled={off}
                    onChange={(e) => change((d) => setCapText(d, id, e.target.value, label))}
                  />
                  {invalid ? (
                    <p id={`so-em-o-loi-${id}`} className="text-xs text-destructive" data-testid={`so-em-o-loi-${id}`}>
                      {CAP_INVALID}
                    </p>
                  ) : null}
                </TableCell>
                <TableCell>
                  {r.counts ? inListText(r.counts.inList, r.counts.removed) : null}
                  {r.removable ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={off}
                      aria-label={`${CAPS_REMOVE_MAJOR} ${label}`}
                      onClick={() => change((d) => removeMajor(d, id))}
                      data-testid={`so-em-go-${id}`}
                    >
                      {CAPS_REMOVE_MAJOR}
                    </Button>
                  ) : null}
                </TableCell>
              </TableRow>
            )
          })}
        </TableBody>
      </Table>

      {addable.length > 0 ? (
        <label className="flex flex-wrap items-center gap-2 text-sm">
          {CAPS_ADD_MAJOR}
          <select
            className="h-9 max-w-full rounded-md border border-input bg-background px-2"
            value=""
            disabled={off}
            onChange={(e) => {
              const id = Number(e.target.value)
              if (id > 0) change((d) => addMajor(d, id))
            }}
            data-testid="so-em-them-nganh"
          >
            <option value="">Chọn ngành</option>
            {addable.map((m) => (
              <option key={m.offering_academic_info_id} value={m.offering_academic_info_id}>
                {majorWithDegree(m)}
              </option>
            ))}
          </select>
        </label>
      ) : null}

      {showPaper ? (
        <div className="space-y-2" data-testid="so-em-soan-nganh-khac">
          <h3 className="text-sm font-semibold">{PAPER_TITLE}</h3>
          <p className="text-xs text-muted-foreground">{PAPER_NOTE}</p>
          {paperRows.map((r, i) => {
            const error = plan.paperErrors[r.id]
            const errorId = `so-em-ten-loi-${i}`
            return (
              <div key={r.id} className="space-y-1" data-testid={`so-em-ten-dong-${i}`}>
                <div className="flex flex-wrap items-center gap-2">
                  {r.source.kind === "major" ? (
                    <span className="min-w-0 flex-1 text-sm" data-testid={`so-em-ten-${i}`}>
                      {r.label}
                    </span>
                  ) : (
                    <Input
                      aria-label={`Tên ngành dòng ${i + 1}`}
                      aria-invalid={Boolean(error)}
                      aria-describedby={error ? errorId : undefined}
                      className="min-w-0 flex-1"
                      value={r.label}
                      disabled={off}
                      onChange={(e) => change((d) => setPaperRow(d, r, { label: e.target.value }))}
                      data-testid={`so-em-ten-${i}`}
                    />
                  )}
                  <Input
                    aria-label={`Số em dòng ${i + 1}`}
                    aria-invalid={Boolean(error)}
                    aria-describedby={error ? errorId : undefined}
                    inputMode="numeric"
                    className="w-24"
                    value={r.count}
                    disabled={off}
                    onChange={(e) => change((d) => setPaperRow(d, r, { count: e.target.value }))}
                    data-testid={`so-em-so-${i}`}
                  />
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={off}
                    aria-label={`${CAPS_REMOVE_LINE} ${i + 1}`}
                    onClick={() => change((d) => removePaperRow(d, r))}
                    data-testid={`so-em-xoa-${i}`}
                  >
                    {CAPS_REMOVE_LINE}
                  </Button>
                </div>
                {r.source.kind === "major" ? (
                  <p className="text-xs text-muted-foreground">{r.source.saved ? PAPER_FROM_REMOVED : PAPER_MAJOR_GONE}</p>
                ) : null}
                {error ? (
                  <p id={errorId} className="text-xs text-destructive" data-testid={errorId}>
                    {PAPER_ERROR_TEXT[error]}
                  </p>
                ) : null}
              </div>
            )
          })}
          <Button variant="outline" size="sm" disabled={off} onClick={() => change(addPaperRow)} data-testid="so-em-them-dong">
            {CAPS_ADD_LINE}
          </Button>
        </div>
      ) : null}

      {tooMany ? (
        <p className="text-sm text-destructive" data-testid="so-em-qua-nhieu">
          {capsTooMany(rowCount, CAPS_MAX_ITEMS)}
        </p>
      ) : null}

      {failed !== null ? (
        <ReviewErrorAlert
          testId="so-em-loi"
          message={(canEdit ? memberWriteErrorMessage : detachedWriteErrorMessage)(failed.view, reloadState(read, failed.at))}
        >
          {isStaleWrite(failed.view) && reloadState(read, failed.at) === "failed" ? (
            <Button type="button" variant="outline" size="sm" onClick={onReload} data-testid="so-em-loi-tai-lai">
              {RELOAD_BUTTON}
            </Button>
          ) : null}
        </ReviewErrorAlert>
      ) : null}

      {draft.staleConflict ? (
        <div className="space-y-2 rounded-md border border-warning-500 p-3" data-testid="so-em-xung-dot">
          <p className="font-medium">{CAPS_STALE_TITLE}</p>
          {busy ? null : conflicts.length ? (
            <>
              <p className="text-sm text-muted-foreground">{CAPS_STALE_NOTE}</p>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Ngành</TableHead>
                    <TableHead>{CAPS_COL_MINE}</TableHead>
                    <TableHead>{CAPS_COL_SAVED}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {conflicts.map((x) => (
                    <TableRow key={x.id} data-testid={`so-em-so-sanh-${x.id}`}>
                      <TableCell>{typeof x.target === "string" ? x.target : majorWithDegree(x.target)}</TableCell>
                      <TableCell>
                        {x.mine === null ? CAPS_LINE_DELETED : x.mine.trim() === "" ? NOT_ENTERED : x.mine}
                      </TableCell>
                      <TableCell>{x.saved === null ? NOT_ENTERED : x.saved}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </>
          ) : (
            <p className="text-sm text-muted-foreground">{CAPS_STALE_NO_DIFF}</p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              disabled={locked}
              onClick={() => onDraftChange(newCapDraft(caps.session_version))}
              data-testid="so-em-dung-ban-moi"
            >
              {CAPS_USE_NEW}
            </Button>
            <Button onClick={save} disabled={!canSave} data-testid="so-em-luu-de">
              {CAPS_SAVE_MINE}
            </Button>
          </div>
        </div>
      ) : null}

      <div className="flex flex-wrap justify-end gap-2">
        <Button variant="ghost" onClick={discard} disabled={sending} data-testid="so-em-bo">
          {CAPS_DISCARD}
        </Button>
        {draft.staleConflict ? null : (
          <Button onClick={save} disabled={!canSave} data-testid="so-em-luu">
            {sending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
            {CAPS_SAVE}
          </Button>
        )}
      </div>
    </div>
  )
}
