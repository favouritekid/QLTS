"use client"

import type { Dispatch, SetStateAction } from "react"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import { DraftChangedNotice } from "@/components/admission-review/DraftChangedNotice"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Textarea } from "@/components/ui/textarea"
import { formatDateTimeVN } from "@/lib/document-review/messages"
import { useCorrectRemovalMark } from "@/lib/hooks/use-review-outcome"
import { useReviewWritesPending } from "@/lib/hooks/use-review-sessions"
import { newDraftId, onlyDraft } from "@/lib/review-sessions/draft-id"
import {
  MEMBER_STALE_FACT,
  NOT_WRITTEN,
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
  MARK_BUTTON,
  MARK_CONFIRM,
  MARK_DONE,
  MARK_HINT,
  MARK_REASON_LABEL,
  MISTAKE_LABEL,
  ON_PAPER_LABEL,
  REMOVED_TITLE,
} from "@/lib/review-sessions/outcome-messages"
import { codePointLength } from "@/lib/zod/review-common"
import type { RemovedMember } from "@/lib/zod/review-outcome"
import { MEMBER_REMOVE_REASON_MAX_LENGTH } from "@/lib/zod/review-sessions"

import { ClosedDraftError } from "./ClosedDraftError"
import { ReviewErrorAlert } from "./ReviewErrorAlert"

/** Bản soạn của hộp "Sửa dấu", màn cha giữ. */
export interface MarkDraft {
  draftId: number
  memberId: number
  asMistake: boolean
  reason: string
  /** `session_version` của bản `caps` lúc mở hộp */
  baseVersion: number
  /** câu từ chối của lần lưu gần nhất */
  error: WriteError | null
}

interface Props {
  sessionId: number
  version: number
  members: readonly RemovedMember[]
  busy: boolean
  draft: MarkDraft | null
  onDraftChange: Dispatch<SetStateAction<MarkDraft | null>>
  /** lượt đọc `caps` */
  read: ReadState
  onReload: () => void
}

export function RemovedMembersBlock({ sessionId, version, members, busy, draft, onDraftChange, read, onReload }: Props) {
  const save = useCorrectRemovalMark(sessionId, {
    onSuccess: (draftId) => {
      onDraftChange(onlyDraft<MarkDraft>(draftId, () => null))
      toast.success(MARK_DONE)
    },
    onError: (e, draftId) => {
      const failed = writeError(e)
      const code = failed.view.errorCode
      if (code === "MEMBER_MARK_NOT_LATEST" || code === "REVIEW_SESSION_NOT_DRAFT") {
        onDraftChange(onlyDraft<MarkDraft>(draftId, () => null))
        toast.error(failed.view.message)
      } else {
        onDraftChange(onlyDraft<MarkDraft>(draftId, (d) => ({ ...d, error: failed })))
      }
    },
  })
  const pending = useReviewWritesPending(sessionId)
  const sending = draft !== null && pending.includes(draft.draftId)
  const close = () => onDraftChange(null)
  // Máy chủ thôi cho sửa (vd em vừa được đưa lại vào danh sách) ⇒ hộp đóng, nhưng người đang soạn phải được báo vì sao.
  const target = draft === null ? undefined : members.find((m) => m.member_id === draft.memberId && m.can_correct_mark)
  const closedError =
    draft !== null && target === undefined && !sending ? (
      <ClosedDraftError
        testId="dau-loi"
        message={
          draft.error === null ? `${NOT_WRITTEN} ${MEMBER_STALE_FACT}` : detachedWriteErrorMessage(draft.error.view, "loaded")
        }
        onClose={close}
      />
    ) : null
  if (members.length === 0) return closedError

  const length = draft === null ? 0 : codePointLength(draft.reason.trim())
  const changed = draft !== null && draft.baseVersion !== version
  const canSubmit =
    !changed &&
    draft !== null &&
    target !== undefined &&
    draft.asMistake !== target.removed_as_mistake &&
    length >= 1 &&
    length <= MEMBER_REMOVE_REASON_MAX_LENGTH &&
    !busy &&
    pending.length === 0

  const submit = () => {
    if (draft === null || !canSubmit) return
    onDraftChange({ ...draft, error: null })
    save.mutate({
      draftId: draft.draftId,
      memberId: draft.memberId,
      body: { version: draft.baseVersion, as_mistake: draft.asMistake, reason: draft.reason.trim() },
    })
  }

  return (
    <div className="space-y-2" data-testid="em-da-bo">
      {closedError}
      <h3 className="text-sm font-semibold">{REMOVED_TITLE}</h3>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Mã hồ sơ</TableHead>
            <TableHead>Họ tên</TableHead>
            <TableHead>Ngày bỏ</TableHead>
            <TableHead>Lý do</TableHead>
            <TableHead>Dấu</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {members.map((m) => (
            <TableRow key={m.member_id} data-testid={`em-da-bo-${m.member_id}`}>
              <TableCell>{m.profile_code}</TableCell>
              <TableCell>{m.full_name}</TableCell>
              <TableCell>{formatDateTimeVN(m.removed_at)}</TableCell>
              <TableCell>{m.remove_reason}</TableCell>
              <TableCell>
                {m.removed_as_mistake ? (
                  <Badge variant="outline" data-testid={`em-da-bo-nham-${m.member_id}`}>
                    {MISTAKE_LABEL}
                  </Badge>
                ) : null}
                {m.can_correct_mark ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={busy || pending.length > 0}
                    aria-label={`${MARK_BUTTON} ${m.profile_code}`}
                    onClick={() =>
                      onDraftChange({
                        draftId: newDraftId(),
                        memberId: m.member_id,
                        asMistake: m.removed_as_mistake,
                        reason: "",
                        baseVersion: version,
                        error: null,
                      })
                    }
                    data-testid={`sua-dau-${m.member_id}`}
                  >
                    {MARK_BUTTON}
                  </Button>
                ) : null}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>

      <Dialog
        open={target !== undefined}
        onOpenChange={(open) => {
          if (!open && !sending) close()
        }}
      >
        {draft !== null && target !== undefined ? (
          <DialogContent data-testid="hop-sua-dau">
            <DialogHeader>
              <DialogTitle>
                {MARK_BUTTON} {target.profile_code}
              </DialogTitle>
              <DialogDescription>{MARK_HINT}</DialogDescription>
            </DialogHeader>
            <RadioGroup
              aria-label={MARK_BUTTON}
              value={draft.asMistake ? "nham" : "co-ten"}
              disabled={sending}
              onValueChange={(value) => onDraftChange({ ...draft, asMistake: value === "nham" })}
            >
              <div className="flex items-center gap-2">
                <RadioGroupItem id="dau-co-ten" value="co-ten" data-testid="dau-co-ten" />
                <Label htmlFor="dau-co-ten">{ON_PAPER_LABEL}</Label>
              </div>
              <div className="flex items-center gap-2">
                <RadioGroupItem id="dau-nham" value="nham" data-testid="dau-nham" />
                <Label htmlFor="dau-nham">{MISTAKE_LABEL}</Label>
              </div>
            </RadioGroup>
            <div className="space-y-1">
              <Label htmlFor="dau-ly-do">{MARK_REASON_LABEL}</Label>
              <Textarea
                id="dau-ly-do"
                data-testid="dau-ly-do"
                value={draft.reason}
                disabled={sending}
                onChange={(e) => onDraftChange({ ...draft, reason: e.target.value })}
              />
              <p className="text-xs text-muted-foreground">
                {length}/{MEMBER_REMOVE_REASON_MAX_LENGTH}
              </p>
            </div>
            {draft.error !== null ? (
              <ReviewErrorAlert testId="dau-loi" message={memberWriteErrorMessage(draft.error.view, reloadState(read, draft.error.at))}>
                {isStaleWrite(draft.error.view) && reloadState(read, draft.error.at) === "failed" ? (
                  <Button type="button" variant="outline" size="sm" onClick={onReload} data-testid="dau-loi-tai-lai">
                    {RELOAD_BUTTON}
                  </Button>
                ) : null}
              </ReviewErrorAlert>
            ) : null}
            {changed && !busy && !sending ? (
              <DraftChangedNotice testId="doi-dau" onAccept={() => onDraftChange({ ...draft, baseVersion: version })} />
            ) : null}
            <DialogFooter>
              <Button variant="outline" onClick={close} disabled={sending}>
                Đóng
              </Button>
              <Button onClick={submit} disabled={!canSubmit} data-testid="dau-xac-nhan">
                {sending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                {MARK_CONFIRM}
              </Button>
            </DialogFooter>
          </DialogContent>
        ) : null}
      </Dialog>
    </div>
  )
}
