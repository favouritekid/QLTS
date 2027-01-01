"use client"

import type { Dispatch, SetStateAction } from "react"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import { DraftChangedNotice } from "@/components/admission-review/DraftChangedNotice"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { useReviewWritesPending, useSetReviewOldDecision } from "@/lib/hooks/use-review-sessions"
import { newDraftId, onlyDraft } from "@/lib/review-sessions/draft-id"
import {
  OLD_DECISION_DONE,
  OLD_DECISION_NONE,
  OLD_DECISION_PAIR_HINT,
  isStaleWrite,
  memberWriteErrorMessage,
  oldDecisionLabel,
  reloadState,
  writeError,
  type WriteError,
} from "@/lib/review-sessions/member-messages"
import { RELOAD_BUTTON } from "@/lib/review-sessions/messages"
import type { ReviewOldDecision } from "@/lib/zod/review-sessions"

import { OldDecisionFields, oldDecisionInput } from "./OldDecisionFields"
import { ReviewErrorAlert } from "./ReviewErrorAlert"

/** Bản soạn của hộp, màn cha giữ (`null` = hộp đóng): trang tải lại lỗi thì hai ô đã gõ và câu từ chối vẫn còn. */
export interface OldDecisionDraft {
  draftId: number
  number: string
  signedOn: string
  /** giá trị đang lưu mà người soạn đã xem — gửi kèm (`expected_*`) */
  seen: ReviewOldDecision | null
  error: WriteError | null
}

export function newOldDecisionDraft(current: ReviewOldDecision | null): OldDecisionDraft {
  return { draftId: newDraftId(), number: current?.number ?? "", signedOn: current?.signed_on ?? "", seen: current, error: null }
}

const sameDecision = (a: ReviewOldDecision | null, b: ReviewOldDecision | null) =>
  a?.number === b?.number && a?.signed_on === b?.signed_on

interface Props {
  sessionId: number
  /** giá trị đang lưu theo E3 mới nhất — hiện trên hộp */
  current: ReviewOldDecision | null
  busy: boolean
  /** lúc E3 đang xem được đọc xong, và cách đọc lại nó */
  sessionReadAt: number
  onReloadSession: () => void
  draft: OldDecisionDraft | null
  onDraftChange: Dispatch<SetStateAction<OldDecisionDraft | null>>
}

/**
 * S1 — sửa / gỡ Quyết định cũ (M7). Không tăng `version`, nên gửi kèm giá trị người soạn đã xem: người khác vừa đổi ⇒ 409
 * `REVIEW_OLD_DECISION_CHANGED`. Dòng "Hiện có" đổi giữa chừng ⇒ khoá Lưu tới khi người soạn bấm đã xem.
 */
export function OldDecisionDialog(props: Props) {
  const { sessionId, draft, onDraftChange } = props
  const save = useSetReviewOldDecision(sessionId, {
    onSuccess: (draftId) => {
      onDraftChange(onlyDraft<OldDecisionDraft>(draftId, () => null))
      toast.success(OLD_DECISION_DONE)
    },
    onError: (e, draftId) => {
      const failed = writeError(e)
      if (failed.view.errorCode === "REVIEW_SESSION_NOT_DRAFT") {
        onDraftChange(onlyDraft<OldDecisionDraft>(draftId, () => null))
        toast.error(failed.view.message)
        return
      }
      onDraftChange(onlyDraft<OldDecisionDraft>(draftId, (d) => ({ ...d, error: failed })))
    },
  })
  const pending = useReviewWritesPending(sessionId)
  const sending = draft !== null && pending.includes(draft.draftId)
  const close = () => {
    if (!sending) onDraftChange(null)
  }

  return (
    <Dialog open={draft !== null} onOpenChange={(open) => (open ? undefined : close())}>
      <DialogContent data-testid="hop-quyet-dinh-cu">
        <DialogHeader>
          <DialogTitle>Sửa Quyết định cũ</DialogTitle>
          <DialogDescription>
            Để trống cả hai ô để gỡ Quyết định cũ khỏi lần xét. Nếu Ban thư ký đã đề xuất khoá thì sửa xong phải đề xuất lại.
          </DialogDescription>
        </DialogHeader>
        {draft !== null ? (
          <OldDecisionForm
            {...props}
            draft={draft}
            sending={sending}
            writing={pending.length > 0}
            onSave={() => {
              onDraftChange({ ...draft, error: null })
              const input = oldDecisionInput(draft.number, draft.signedOn)
              save.mutate({
                draftId: draft.draftId,
                body: {
                  number: input.number,
                  signed_on: input.signedOn,
                  expected_number: draft.seen?.number ?? null,
                  expected_signed_on: draft.seen?.signed_on ?? null,
                },
              })
            }}
            onClose={close}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

interface FormProps extends Props {
  draft: OldDecisionDraft
  /** đang gửi chính bản soạn này */
  sending: boolean
  /** lần xét còn lệnh ghi đang gửi */
  writing: boolean
  onSave: () => void
  onClose: () => void
}

function OldDecisionForm(props: FormProps) {
  const { current, busy, sessionReadAt, onReloadSession, draft, onDraftChange, sending, writing, onSave, onClose } = props
  const { number, signedOn, error } = draft
  const state = error === null ? null : reloadState({ isFetching: busy, isError: false, dataUpdatedAt: sessionReadAt }, error.at)
  const complete = oldDecisionInput(number, signedOn).complete
  const changed = !sameDecision(draft.seen, current)

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground" data-testid="qd-hien-co">
        Hiện có: {current ? oldDecisionLabel(current) : OLD_DECISION_NONE}
      </p>
      <OldDecisionFields
        idPrefix="sua-qd"
        number={number}
        signedOn={signedOn}
        disabled={sending}
        onNumberChange={(value) => onDraftChange({ ...draft, number: value })}
        onSignedOnChange={(value) => onDraftChange({ ...draft, signedOn: value })}
      />
      {!complete ? (
        <p className="text-sm text-destructive" role="alert" data-testid="qd-thieu">
          {OLD_DECISION_PAIR_HINT}
        </p>
      ) : null}
      {error !== null && state !== null ? (
        <ReviewErrorAlert testId="qd-loi" message={memberWriteErrorMessage(error.view, state)}>
          {isStaleWrite(error.view) && state === "failed" ? (
            <Button type="button" variant="outline" size="sm" onClick={onReloadSession} data-testid="qd-loi-tai-lai">
              {RELOAD_BUTTON}
            </Button>
          ) : null}
        </ReviewErrorAlert>
      ) : null}
      {changed && !busy && !sending ? (
        <DraftChangedNotice testId="doi-qd" onAccept={() => onDraftChange({ ...draft, seen: current })} />
      ) : null}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose} disabled={sending}>
          Đóng
        </Button>
        <Button type="button" onClick={onSave} disabled={!complete || writing || busy || changed} data-testid="qd-luu">
          {sending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
          Lưu
        </Button>
      </DialogFooter>
    </div>
  )
}
