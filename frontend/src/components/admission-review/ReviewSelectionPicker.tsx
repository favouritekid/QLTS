"use client"

/**
 * S2 — MỘT câu hỏi của Ban thư ký về một em, gắn ở khung chi tiết em. Câu hỏi, nhãn nút, nút nào tắt và vì sao đều do máy chủ trả; thành
 * phần chỉ hiện và gửi đúng thân. `supersedes_id` = dòng CUỐI của em (mọi câu hỏi), không phải id câu trả lời đang hiện. Bản soạn dở do
 * màn cha giữ.
 */
import { useId } from "react"
import { Loader2 } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { Textarea } from "@/components/ui/textarea"
import { formatDateTimeVN } from "@/lib/document-review/messages"
import { useClearReviewSelection, usePutReviewSelection } from "@/lib/hooks/use-review-selections"
import {
  ANSWER_REQUIRED_LABEL,
  CLEAR_SELECTION_LABEL,
  IN_ADVANCE_NOTE,
  SELECTION_KIND_LABEL,
  staleBadges,
} from "@/lib/review-selections/messages"
import { decisionWriteErrorMessage } from "@/lib/review-sessions/member-messages"
import { describeReviewSessionError } from "@/lib/review-sessions/messages"
import type { MemberQuestion } from "@/lib/zod/review-decision"
import { NOTE_MAX_LENGTH, type Selection, type SelectionKind } from "@/lib/zod/review-selections"
import { codePointLength } from "@/lib/zod/review-sessions"

/** Bản soạn dở của MỘT câu hỏi. */
export interface AnswerDraft {
  kind: SelectionKind | null
  note: string
}

export interface ReviewSelectionPickerProps {
  sessionId: number
  profileId: number
  question: MemberQuestion
  /** Gửi lại nguyên ở mọi thao tác ghi: lượt kiểm, mã băm của dòng, dòng lựa chọn CUỐI của em. */
  basedOn: { runId: number; rowHash: string; lastSelectionId: number | null }
  canAnswer: boolean
  /** Đang tải lại hoặc đang gửi ở nơi khác ⇒ khoá nút ghi. */
  busy: boolean
  draft: AnswerDraft | null
  onDraftChange: (draft: AnswerDraft | null) => void
}

/** Câu trả lời (hoặc điều chỉnh) đang có: nhãn, "đã cũ", lý do, ai, lúc nào. */
export function CurrentSelection({
  selection,
  label,
  title,
  testId,
}: {
  selection: Selection
  label: string
  title: string
  testId: string
}) {
  return (
    <div className="space-y-1 text-sm" data-testid={testId}>
      {/* `Badge` là khối `div` ⇒ không đặt trong `p`. */}
      <div>
        {title}: <span className="font-medium">{label}</span>
        {staleBadges(selection).map((badge) => (
          <Badge key={badge} variant="warning" className="ml-2">
            {badge}
          </Badge>
        ))}
      </div>
      {selection.note !== null ? <p className="text-muted-foreground">Lý do: {selection.note}</p> : null}
      <p className="text-xs text-muted-foreground">
        {selection.decided_by_full_name ?? selection.decided_by_username ?? `#${selection.decided_by_user_id}`} ·{" "}
        {formatDateTimeVN(selection.decided_at)}
      </p>
    </div>
  )
}

export function ReviewSelectionPicker({
  sessionId,
  profileId,
  question,
  basedOn,
  canAnswer,
  busy,
  draft,
  onDraftChange,
}: ReviewSelectionPickerProps) {
  const baseId = useId()
  const put = usePutReviewSelection(sessionId)
  const clear = useClearReviewSelection(sessionId)
  const answer = question.answer
  const pending = put.isPending || clear.isPending
  const locked = busy || pending
  // Lựa chọn trong bản soạn nay không còn hoặc đang tắt ⇒ coi như chưa chọn.
  const chosen = question.options.find((o) => o.enabled && o.kind === draft?.kind) ?? null
  const note = draft?.note ?? ""
  const trimmed = note.trim()
  const noteRequired = chosen?.note_required ?? false
  const noteOk = codePointLength(trimmed) <= NOTE_MAX_LENGTH && (!noteRequired || trimmed.length > 0)
  const canSubmit = chosen !== null && noteOk && !locked
  const error = put.error ?? clear.error

  const submit = () => {
    if (chosen === null) return
    clear.reset()
    put.mutate(
      {
        profileId,
        body: {
          kind: chosen.kind,
          based_on_row_hash: basedOn.rowHash,
          supersedes_id: basedOn.lastSelectionId,
          note: trimmed.length > 0 ? trimmed : null,
          based_on_run_id: basedOn.runId,
        },
      },
      { onSuccess: () => onDraftChange(null) },
    )
  }

  const remove = () => {
    if (basedOn.lastSelectionId === null) return
    put.reset()
    clear.mutate({ profileId, body: { question: question.question, supersedes_id: basedOn.lastSelectionId } })
  }

  return (
    <div className="space-y-2 rounded-md border p-3" data-testid={`cau-hoi-${question.question}`}>
      <div id={`${baseId}-cau`} className="text-sm font-medium">
        {question.text}
        {question.required && (answer === null || answer.is_stale) ? (
          <Badge variant="warning" className="ml-2">
            {ANSWER_REQUIRED_LABEL}
          </Badge>
        ) : null}
      </div>
      {question.in_advance ? <p className="text-sm text-muted-foreground">{IN_ADVANCE_NOTE}</p> : null}

      {answer !== null ? (
        <CurrentSelection
          selection={answer}
          title="Đang chọn"
          label={question.options.find((o) => o.kind === answer.kind)?.label ?? SELECTION_KIND_LABEL[answer.kind]}
          testId={`tra-loi-${question.question}`}
        />
      ) : null}

      {/* Không có lựa chọn nào (lượt kiểm theo luật cũ) ⇒ chỉ xem câu đã trả lời. */}
      {canAnswer && question.options.length > 0 ? (
        <>
          <RadioGroup
            aria-labelledby={`${baseId}-cau`}
            value={chosen?.kind ?? ""}
            onValueChange={(value) => {
              const option = question.options.find((o) => o.kind === value)
              if (option?.enabled) onDraftChange({ kind: option.kind, note })
            }}
          >
            {question.options.map((o) => {
              const itemId = `${baseId}-${o.kind}`
              const reasonId = o.blocked_text !== null ? `${itemId}-ly-do` : undefined
              return (
                <div key={o.kind} className="space-y-1">
                  <div className="flex items-center gap-2">
                    <RadioGroupItem value={o.kind} id={itemId} disabled={!o.enabled || pending} aria-describedby={reasonId} />
                    <Label htmlFor={itemId}>{o.label}</Label>
                  </div>
                  {o.blocked_text !== null ? (
                    <p id={reasonId} className="pl-6 text-xs text-muted-foreground">
                      {o.blocked_text}
                    </p>
                  ) : null}
                </div>
              )
            })}
          </RadioGroup>

          <div className="space-y-1">
            <Label htmlFor={`${baseId}-ly-do`}>{noteRequired ? "Lý do (bắt buộc)" : "Lý do"}</Label>
            <Textarea
              id={`${baseId}-ly-do`}
              data-testid={`ly-do-${question.question}`}
              value={note}
              disabled={pending}
              maxLength={NOTE_MAX_LENGTH}
              rows={2}
              onChange={(e) => onDraftChange({ kind: draft?.kind ?? null, note: e.target.value })}
            />
          </div>

          <div className="flex flex-wrap gap-2">
            <Button type="button" onClick={submit} disabled={!canSubmit} data-testid={`ghi-${question.question}`}>
              {put.isPending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
              {answer !== null ? "Đổi lựa chọn" : "Ghi lựa chọn"}
            </Button>
            {question.can_clear ? (
              <Button
                type="button"
                variant="outline"
                onClick={remove}
                disabled={locked || basedOn.lastSelectionId === null}
                data-testid={`bo-chon-${question.question}`}
              >
                {clear.isPending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                {CLEAR_SELECTION_LABEL}
              </Button>
            ) : null}
          </div>
        </>
      ) : null}

      {error ? (
        <p role="alert" className="text-sm text-destructive" data-testid={`loi-${question.question}`}>
          {decisionWriteErrorMessage(describeReviewSessionError(error, "write"))}
        </p>
      ) : null}
    </div>
  )
}
