"use client"

/**
 * S2 — MỘT câu hỏi của Ban thư ký về một em, gắn ở khung chi tiết em. Câu hỏi, nhãn nút, nút nào tắt và vì sao đều do máy chủ trả; thành
 * phần chỉ hiện và gửi đúng thân. `supersedes_id` = dòng CUỐI của em (mọi câu hỏi), không phải id câu trả lời đang hiện. Bản soạn dở do
 * màn cha giữ.
 */
import { useId, useState } from "react"
import { Loader2 } from "lucide-react"

import { ClearConfirm } from "@/components/admission-review/ClearConfirm"
import { DraftChangedNotice } from "@/components/admission-review/DraftChangedNotice"
import { WriteErrorNotice } from "@/components/admission-review/WriteErrorNotice"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { Textarea } from "@/components/ui/textarea"
import { formatDateTimeVN } from "@/lib/document-review/messages"
import { useClearReviewSelection, usePutReviewSelection } from "@/lib/hooks/use-review-selections"
import { useReviewWritesPending } from "@/lib/hooks/use-review-sessions"
import { sameAnchor, type DraftAnchor } from "@/lib/review-selections/draft-anchor"
import {
  ANSWER_REQUIRED_LABEL,
  CLEAR_SELECTION_LABEL,
  CLEAR_SELECTION_QUESTION,
  IN_ADVANCE_NOTE,
  SELECTION_KIND_LABEL,
  staleBadges,
} from "@/lib/review-selections/messages"
import type { DraftId } from "@/lib/review-sessions/draft-id"
import {
  decisionWriteErrorMessage,
  detachedWriteErrorMessage,
  isStaleWrite,
  reloadState,
  writeError,
  type ReadState,
  type WriteError,
} from "@/lib/review-sessions/member-messages"
import type { MemberQuestion } from "@/lib/zod/review-decision"
import { NOTE_MAX_LENGTH, type Selection, type SelectionKind } from "@/lib/zod/review-selections"
import { codePointLength } from "@/lib/zod/review-sessions"

/** Bản soạn dở của MỘT câu hỏi. */
export interface AnswerDraft {
  kind: SelectionKind | null
  note: string
  /** mốc chụp lúc bắt đầu soạn */
  anchor: DraftAnchor
}

export interface ReviewSelectionPickerProps {
  sessionId: number
  /** chỗ soạn của câu hỏi này: còn lệnh mang mã ấy đang gửi thì khoá, kể cả khi khung vừa dựng lại */
  draftId: DraftId
  profileId: number
  question: MemberQuestion
  /** Gửi lại nguyên ở mọi thao tác ghi: lượt kiểm, mã băm của dòng, dòng lựa chọn CUỐI của em. */
  basedOn: DraftAnchor
  canAnswer: boolean
  /** Đang tải lại hoặc đang gửi ở nơi khác ⇒ khoá nút ghi. */
  busy: boolean
  draft: AnswerDraft | null
  onDraftChange: (draft: AnswerDraft | null) => void
  /** lỗi của lần ghi gần nhất, do màn cha giữ */
  error: WriteError | null
  onErrorChange: (error: WriteError | null) => void
  /** ghi (hoặc bỏ) xong: dòng mới `newId` ghi từ mốc `sent` */
  onSaved: (sent: DraftAnchor, newId: number) => void
  /** lượt đọc chi tiết em */
  read: ReadState
  onReload: () => void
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
  draftId,
  profileId,
  question,
  basedOn,
  canAnswer,
  busy,
  draft,
  onDraftChange,
  error,
  onErrorChange,
  onSaved,
  read,
  onReload,
}: ReviewSelectionPickerProps) {
  const baseId = useId()
  const handlers = {
    onError: (e: unknown) => onErrorChange(writeError(e)),
  }
  const put = usePutReviewSelection(sessionId, {
    ...handlers,
    onSuccess: (saved, sent) => {
      onDraftChange(null)
      onSaved(sent, saved.id)
    },
  })
  const clear = useClearReviewSelection(sessionId, { ...handlers, onSuccess: (saved, sent) => onSaved(sent, saved.id) })
  /** mốc chụp lúc bấm "Bỏ lựa chọn" */
  const [confirm, setConfirm] = useState<DraftAnchor | null>(null)
  const answer = question.answer
  const pending = useReviewWritesPending(sessionId).includes(draftId)
  const locked = busy || pending
  // Lựa chọn trong bản soạn nay không còn hoặc đang tắt ⇒ coi như chưa chọn.
  const chosen = question.options.find((o) => o.enabled && o.kind === draft?.kind) ?? null
  const note = draft?.note ?? ""
  const trimmed = note.trim()
  const noteRequired = chosen?.note_required ?? false
  const noteOk = codePointLength(trimmed) <= NOTE_MAX_LENGTH && (!noteRequired || trimmed.length > 0)
  const changed = draft !== null && !sameAnchor(draft.anchor, basedOn)
  const canSubmit = chosen !== null && noteOk && !locked && !changed
  // Dữ liệu đổi ⇒ câu hỏi "bỏ" tự đóng.
  const asking = confirm !== null && question.can_clear && sameAnchor(confirm, basedOn)
  // Không có lựa chọn nào (lượt kiểm theo luật cũ) ⇒ chỉ xem câu đã trả lời.
  const answerable = canAnswer && question.options.length > 0
  /** còn lựa chọn nào bấm được: phần chọn vẫn hiện khi mọi lựa chọn đang tắt, vì mỗi dòng ghi lý do bị tắt */
  const usable = canAnswer && question.options.some((o) => o.enabled)
  const compose = (patch: Partial<AnswerDraft>) =>
    onDraftChange({ kind: draft?.kind ?? null, note, anchor: draft?.anchor ?? basedOn, ...patch })

  const submit = () => {
    if (chosen === null || draft === null) return
    const sent = draft.anchor
    onErrorChange(null)
    put.mutate({
      draftId,
      profileId,
      sent,
      body: {
        kind: chosen.kind,
        based_on_row_hash: sent.rowHash,
        supersedes_id: sent.lastSelectionId,
        note: trimmed.length > 0 ? trimmed : null,
        based_on_run_id: sent.runId,
      },
    })
  }

  const remove = () => {
    if (confirm === null || confirm.lastSelectionId === null) return
    setConfirm(null)
    onErrorChange(null)
    const body = { question: question.question, supersedes_id: confirm.lastSelectionId }
    clear.mutate({ draftId, profileId, sent: confirm, body })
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

      {answerable ? (
        <>
          <RadioGroup
            aria-labelledby={`${baseId}-cau`}
            value={chosen?.kind ?? ""}
            onValueChange={(value) => {
              const option = question.options.find((o) => o.kind === value)
              if (option?.enabled) compose({ kind: option.kind })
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
              onChange={(e) => compose({ note: e.target.value })}
            />
          </div>

          {changed && !busy ? (
            <DraftChangedNotice
              testId={`doi-${question.question}`}
              onAccept={() => onDraftChange({ kind: chosen?.kind ?? null, note, anchor: basedOn })}
            />
          ) : null}

          <div className="flex flex-wrap gap-2">
            <Button type="button" onClick={submit} disabled={!canSubmit} data-testid={`ghi-${question.question}`}>
              {put.isPending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
              {answer !== null ? "Đổi lựa chọn" : "Ghi lựa chọn"}
            </Button>
            {question.can_clear && !asking ? (
              <Button
                type="button"
                variant="outline"
                onClick={() => setConfirm(basedOn)}
                disabled={locked || basedOn.lastSelectionId === null}
                data-testid={`bo-chon-${question.question}`}
              >
                {clear.isPending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                {CLEAR_SELECTION_LABEL}
              </Button>
            ) : null}
          </div>
          {asking ? (
            <ClearConfirm
              testId={`bo-chon-${question.question}`}
              question={CLEAR_SELECTION_QUESTION}
              disabled={locked}
              onConfirm={remove}
              onCancel={() => setConfirm(null)}
            />
          ) : null}
        </>
      ) : null}

      {error !== null ? (
        <WriteErrorNotice
          testId={`loi-${question.question}`}
          message={(usable ? decisionWriteErrorMessage : detachedWriteErrorMessage)(error.view, reloadState(read, error.at))}
          onReload={isStaleWrite(error.view) && reloadState(read, error.at) === "failed" ? onReload : null}
        />
      ) : null}
    </div>
  )
}
