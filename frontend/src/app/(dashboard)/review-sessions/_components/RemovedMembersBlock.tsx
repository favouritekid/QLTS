"use client"

import type { Dispatch, SetStateAction } from "react"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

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
import { memberWriteErrorMessage } from "@/lib/review-sessions/member-messages"
import { describeReviewSessionError } from "@/lib/review-sessions/messages"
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

import { ReviewErrorAlert } from "./ReviewErrorAlert"

/** Bản soạn của hộp "Sửa dấu", màn cha giữ. */
export interface MarkDraft {
  memberId: number
  asMistake: boolean
  reason: string
}

interface Props {
  sessionId: number
  version: number
  members: readonly RemovedMember[]
  busy: boolean
  draft: MarkDraft | null
  onDraftChange: Dispatch<SetStateAction<MarkDraft | null>>
}

export function RemovedMembersBlock({ sessionId, version, members, busy, draft, onDraftChange }: Props) {
  const save = useCorrectRemovalMark(sessionId)
  if (members.length === 0) return null
  // Máy chủ thôi cho sửa ⇒ hộp đóng.
  const target = draft === null ? undefined : members.find((m) => m.member_id === draft.memberId && m.can_correct_mark)
  const length = draft === null ? 0 : codePointLength(draft.reason.trim())
  const canSubmit =
    draft !== null &&
    target !== undefined &&
    draft.asMistake !== target.removed_as_mistake &&
    length >= 1 &&
    length <= MEMBER_REMOVE_REASON_MAX_LENGTH &&
    !busy &&
    !save.isPending

  const close = () => {
    save.reset()
    onDraftChange(null)
  }
  const submit = () => {
    if (draft === null || !canSubmit) return
    save.mutate(
      { memberId: draft.memberId, body: { version, as_mistake: draft.asMistake, reason: draft.reason.trim() } },
      {
        onSuccess: () => {
          close()
          toast.success(MARK_DONE)
        },
        onError: (error) => {
          const v = describeReviewSessionError(error, "write")
          if (v.errorCode === "MEMBER_MARK_NOT_LATEST" || v.errorCode === "REVIEW_SESSION_NOT_DRAFT") {
            close()
            toast.error(v.message)
          }
        },
      },
    )
  }

  return (
    <div className="space-y-2" data-testid="em-da-bo">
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
                    disabled={busy}
                    aria-label={`${MARK_BUTTON} ${m.profile_code}`}
                    onClick={() => onDraftChange({ memberId: m.member_id, asMistake: m.removed_as_mistake, reason: "" })}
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
          if (!open && !save.isPending) close()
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
              disabled={save.isPending}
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
                disabled={save.isPending}
                onChange={(e) => onDraftChange({ ...draft, reason: e.target.value })}
              />
              <p className="text-xs text-muted-foreground">
                {length}/{MEMBER_REMOVE_REASON_MAX_LENGTH}
              </p>
            </div>
            {save.error ? (
              <ReviewErrorAlert
                testId="dau-loi"
                message={memberWriteErrorMessage(describeReviewSessionError(save.error, "write"))}
              />
            ) : null}
            <DialogFooter>
              <Button variant="outline" onClick={close} disabled={save.isPending}>
                Đóng
              </Button>
              <Button onClick={submit} disabled={!canSubmit} data-testid="dau-xac-nhan">
                {save.isPending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                {MARK_CONFIRM}
              </Button>
            </DialogFooter>
          </DialogContent>
        ) : null}
      </Dialog>
    </div>
  )
}
