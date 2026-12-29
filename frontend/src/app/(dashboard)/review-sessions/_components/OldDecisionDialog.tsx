"use client"

import { useState } from "react"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { useSetReviewOldDecision } from "@/lib/hooks/use-review-sessions"
import {
  OLD_DECISION_DONE,
  OLD_DECISION_NONE,
  OLD_DECISION_PAIR_HINT,
  memberWriteErrorMessage,
  oldDecisionLabel,
} from "@/lib/review-sessions/member-messages"
import { describeReviewSessionError } from "@/lib/review-sessions/messages"
import type { ReviewOldDecision } from "@/lib/zod/review-sessions"

import { OldDecisionFields, oldDecisionInput } from "./OldDecisionFields"
import { ReviewErrorAlert } from "./ReviewErrorAlert"

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  sessionId: number
  /** giá trị đang lưu theo E3 mới nhất — hiện trên hộp và gửi làm `expected_*` */
  current: ReviewOldDecision | null
  busy: boolean
}

/**
 * S1 — sửa / gỡ Quyết định cũ (M7). Gửi kèm giá trị ĐANG THẤY (`expected_*`): người khác vừa đổi ⇒ 409
 * `REVIEW_OLD_DECISION_CHANGED`, E3 tải lại và dòng "Hiện có" đổi theo. Không tăng `version`.
 */
export function OldDecisionDialog(props: Props) {
  return (
    <Dialog open={props.open} onOpenChange={props.onOpenChange}>
      <DialogContent data-testid="hop-quyet-dinh-cu">
        <DialogHeader>
          <DialogTitle>Sửa Quyết định cũ</DialogTitle>
          <DialogDescription>
            Để trống cả hai ô để gỡ Quyết định cũ khỏi lần xét. Nếu Ban thư ký đã đề xuất khoá thì sửa xong phải đề xuất lại.
          </DialogDescription>
        </DialogHeader>
        {props.open ? <OldDecisionForm {...props} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function OldDecisionForm({ onOpenChange, sessionId, current, busy }: Props) {
  const [number, setNumber] = useState(current?.number ?? "")
  const [signedOn, setSignedOn] = useState(current?.signed_on ?? "")
  const save = useSetReviewOldDecision(sessionId)
  const input = oldDecisionInput(number, signedOn)
  const canSubmit = input.complete && !save.isPending && !busy

  const submit = () => {
    save.mutate(
      {
        number: input.number,
        signed_on: input.signedOn,
        expected_number: current?.number ?? null,
        expected_signed_on: current?.signed_on ?? null,
      },
      {
        onSuccess: () => {
          toast.success(OLD_DECISION_DONE)
          onOpenChange(false)
        },
      },
    )
  }

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground" data-testid="qd-hien-co">
        Hiện có: {current ? oldDecisionLabel(current) : OLD_DECISION_NONE}
      </p>
      <OldDecisionFields
        idPrefix="sua-qd"
        number={number}
        signedOn={signedOn}
        disabled={save.isPending}
        onNumberChange={setNumber}
        onSignedOnChange={setSignedOn}
      />
      {!input.complete ? (
        <p className="text-sm text-destructive" role="alert" data-testid="qd-thieu">
          {OLD_DECISION_PAIR_HINT}
        </p>
      ) : null}
      {save.error ? (
        <ReviewErrorAlert testId="qd-loi" message={memberWriteErrorMessage(describeReviewSessionError(save.error, "write"))} />
      ) : null}
      <DialogFooter>
        <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={save.isPending}>
          Đóng
        </Button>
        <Button type="button" onClick={submit} disabled={!canSubmit} data-testid="qd-luu">
          {save.isPending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
          Lưu
        </Button>
      </DialogFooter>
    </div>
  )
}
