"use client"

/**
 * S2 — khối "Admin điều chỉnh" của một em. Bấm được gì, vì sao không, cho vào ở nguyện vọng nào và đang vượt gì đều do máy chủ trả.
 * Bản soạn dở do màn cha giữ.
 */
import { useId, useState } from "react"
import { Loader2 } from "lucide-react"

import { ClearConfirm } from "@/components/admission-review/ClearConfirm"
import { DraftChangedNotice } from "@/components/admission-review/DraftChangedNotice"
import { CurrentSelection } from "@/components/admission-review/ReviewSelectionPicker"
import { WriteErrorNotice } from "@/components/admission-review/WriteErrorNotice"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { Textarea } from "@/components/ui/textarea"
import { useClearReviewAdjustment, usePutReviewAdjustment } from "@/lib/hooks/use-review-selections"
import { useReviewWritesPending } from "@/lib/hooks/use-review-sessions"
import { sameAnchor, type DraftAnchor } from "@/lib/review-selections/draft-anchor"
import {
  ADJUSTMENT_ANSWERS_NEEDED,
  CLEAR_ADJUSTMENT_QUESTION,
  QUESTION_LABEL,
  SELECTION_KIND_LABEL,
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
import { scoreLabel } from "@/lib/review-sessions/row-labels"
import type { MajorRef, MemberAdjustment } from "@/lib/zod/review-decision"
import { NOTE_MAX_LENGTH, type AdjustmentKind, type AdjustmentPutBody } from "@/lib/zod/review-selections"
import { codePointLength } from "@/lib/zod/review-sessions"

/** Bản soạn dở của phần xác nhận đang mở. */
export interface AdjustmentDraft {
  kind: AdjustmentKind
  choiceId: number | null
  note: string
  /** mốc chụp lúc bắt đầu soạn */
  anchor: DraftAnchor
}

interface Props {
  sessionId: number
  /** chỗ soạn của khối này: còn lệnh mang mã ấy đang gửi thì khoá, kể cả khi khung vừa dựng lại */
  draftId: DraftId
  profileId: number
  adjustment: MemberAdjustment
  /** số thứ tự nguyện vọng theo `choice_id`, đọc từ dòng của lượt kiểm */
  choiceOrder: (choiceId: number | null) => number | undefined
  canAdjust: boolean
  basedOn: DraftAnchor
  busy: boolean
  draft: AdjustmentDraft | null
  onDraftChange: (draft: AdjustmentDraft | null) => void
  /** lỗi của lần ghi gần nhất, do màn cha giữ */
  error: WriteError | null
  onErrorChange: (error: WriteError | null) => void
  /** ghi (hoặc bỏ) xong: dòng mới `newId` ghi từ mốc `sent` */
  onSaved: (sent: DraftAnchor, newId: number) => void
  /** lượt đọc chi tiết em */
  read: ReadState
  onReload: () => void
}

/** Tên ngành luôn kèm trình độ: có ngành trùng tên giữa cao đẳng và trung cấp. */
function majorLabel(major: MajorRef): string {
  const name = major.major_name ?? major.major_code ?? `#${major.offering_academic_info_id}`
  return major.degree_level === null ? name : `${name} (${major.degree_level})`
}

/** Hai nguyện vọng có thể cùng ngành, khác phương thức ⇒ tên ngành chưa đủ để phân biệt. */
function withChoiceOrder(text: string, order: number | undefined): string {
  return order === undefined ? text : `${text} · Nguyện vọng ${order}`
}

export function MemberAdjustmentSection({
  sessionId,
  draftId,
  profileId,
  adjustment,
  choiceOrder,
  canAdjust,
  basedOn,
  busy,
  draft,
  onDraftChange,
  error,
  onErrorChange,
  onSaved,
  read,
  onReload,
}: Props) {
  const baseId = useId()
  const handlers = {
    onError: (e: unknown) => onErrorChange(writeError(e)),
  }
  const put = usePutReviewAdjustment(sessionId, {
    ...handlers,
    onSuccess: (saved, sent) => {
      onDraftChange(null)
      onSaved(sent, saved.id)
    },
  })
  const clear = useClearReviewAdjustment(sessionId, { ...handlers, onSuccess: (saved, sent) => onSaved(sent, saved.id) })
  /** mốc chụp lúc bấm "Bỏ điều chỉnh" */
  const [confirm, setConfirm] = useState<DraftAnchor | null>(null)
  const current = adjustment.current
  const pending = useReviewWritesPending(sessionId).includes(draftId)
  const locked = busy || pending
  // Máy chủ thôi cho bấm ⇒ đóng phần xác nhận, lý do đã gõ vẫn nằm ở bản soạn.
  const open =
    draft !== null && canAdjust && (draft.kind === "admin_add" ? adjustment.can_add : adjustment.can_remove)
      ? draft.kind
      : null
  const note = draft?.note ?? ""
  const length = codePointLength(note.trim())
  const noteOk = length >= 1 && length <= NOTE_MAX_LENGTH
  // Chỉ nguyện vọng đã ghi trong bản soạn; không còn trong danh sách ⇒ chưa chọn.
  const choice = adjustment.add_choices.find((c) => c.choice_id === draft?.choiceId)
  const changed = draft !== null && !sameAnchor(draft.anchor, basedOn)
  const canSubmit = open !== null && noteOk && !locked && !changed && (open === "admin_remove" || choice !== undefined)
  // Dữ liệu đổi ⇒ câu hỏi "bỏ" tự đóng.
  const asking = confirm !== null && adjustment.can_clear && sameAnchor(confirm, basedOn)
  /** còn việc gì bấm được ở khối này */
  const usable = adjustment.can_clear || (canAdjust && (adjustment.can_add || adjustment.can_remove))

  const start = (kind: AdjustmentKind) => {
    onErrorChange(null)
    // Chỉ một nguyện vọng thì chọn sẵn NGAY lúc mở.
    const only = kind === "admin_add" && adjustment.add_choices.length === 1 ? adjustment.add_choices[0].choice_id : null
    onDraftChange({ kind, choiceId: only, note: "", anchor: basedOn })
  }

  const submit = () => {
    if (open === null || draft === null || !noteOk) return
    const sent = draft.anchor
    const common = {
      note: note.trim(),
      based_on_run_id: sent.runId,
      based_on_row_hash: sent.rowHash,
      supersedes_id: sent.lastSelectionId,
    }
    let body: AdjustmentPutBody
    if (open === "admin_add") {
      if (choice === undefined) return
      body = { kind: "admin_add", choice_id: choice.choice_id, ...common }
    } else {
      body = { kind: "admin_remove", choice_id: null, ...common }
    }
    onErrorChange(null)
    put.mutate({ draftId, profileId, sent, body })
  }

  const removeCurrent = () => {
    if (confirm === null || confirm.lastSelectionId === null) return
    setConfirm(null)
    onErrorChange(null)
    clear.mutate({ draftId, profileId, sent: confirm, body: { supersedes_id: confirm.lastSelectionId } })
  }

  const currentOrder = current?.kind === "admin_add" ? choiceOrder(current.choice_id) : undefined
  const addReasonId = adjustment.add_blocked_text !== null ? `${baseId}-khong-cho-vao` : undefined
  const removeReasonId = adjustment.remove_blocked_text !== null ? `${baseId}-khong-loai` : undefined

  return (
    <section className="space-y-2 rounded-md border p-3" data-testid="khoi-dieu-chinh">
      <h4 className="text-sm font-medium">Admin điều chỉnh</h4>

      {current !== null ? (
        <CurrentSelection
          selection={current}
          title="Đang điều chỉnh"
          label={withChoiceOrder(SELECTION_KIND_LABEL[current.kind], currentOrder)}
          testId="dieu-chinh-dang-co"
        />
      ) : null}
      {adjustment.can_clear && !asking ? (
        <Button
          type="button"
          variant="outline"
          onClick={() => setConfirm(basedOn)}
          disabled={locked || basedOn.lastSelectionId === null}
          data-testid="bo-dieu-chinh"
        >
          {clear.isPending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
          {SELECTION_KIND_LABEL.clear_admin}
        </Button>
      ) : null}
      {asking ? (
        <ClearConfirm
          testId="bo-dieu-chinh"
          question={CLEAR_ADJUSTMENT_QUESTION}
          disabled={locked}
          onConfirm={removeCurrent}
          onCancel={() => setConfirm(null)}
        />
      ) : null}

      {canAdjust ? (
        <>
          <div className="space-y-1">
            <Button
              type="button"
              variant="outline"
              onClick={() => start("admin_add")}
              disabled={!adjustment.can_add || locked || open === "admin_add"}
              aria-describedby={addReasonId}
              data-testid="cho-vao-mo"
            >
              Cho vào
            </Button>
            {adjustment.add_blocked_text !== null ? (
              <p id={addReasonId} className="text-xs text-muted-foreground">
                {adjustment.add_blocked_text}
              </p>
            ) : null}
          </div>
          <div className="space-y-1">
            <Button
              type="button"
              variant="outline"
              onClick={() => start("admin_remove")}
              disabled={!adjustment.can_remove || locked || open === "admin_remove"}
              aria-describedby={removeReasonId}
              data-testid="loai-ra-mo"
            >
              Loại ra
            </Button>
            {adjustment.remove_blocked_text !== null ? (
              <p id={removeReasonId} className="text-xs text-muted-foreground">
                {adjustment.remove_blocked_text}
              </p>
            ) : null}
          </div>
        </>
      ) : null}

      {open !== null && draft !== null ? (
        <div className="space-y-2 border-t pt-2" data-testid="xac-nhan-dieu-chinh">
          {open === "admin_add" ? (
            <>
              <RadioGroup
                aria-label="Nguyện vọng cho vào"
                value={choice ? String(choice.choice_id) : ""}
                onValueChange={(value) => onDraftChange({ ...draft, choiceId: Number(value) })}
              >
                {adjustment.add_choices.map((c) => {
                  const itemId = `${baseId}-nv-${c.choice_id}`
                  return (
                    <div key={c.choice_id} className="flex items-start gap-2">
                      <RadioGroupItem value={String(c.choice_id)} id={itemId} disabled={pending} className="mt-1" />
                      <Label htmlFor={itemId} className="font-normal">
                        <span className="block font-medium">
                          {withChoiceOrder(majorLabel(c.major), choiceOrder(c.choice_id))}
                        </span>
                        <span className="block text-xs text-muted-foreground">
                          Điểm xét: {scoreLabel(c.review_total)} · Điểm sàn: {scoreLabel(c.floor_score)}
                        </span>
                      </Label>
                    </div>
                  )
                })}
              </RadioGroup>
              {adjustment.add_warnings.length > 0 ? (
                <ul className="list-disc pl-5 text-sm text-warning-700 dark:text-warning-400" data-testid="dieu-dang-vuot">
                  {adjustment.add_warnings.map((w, n) => (
                    <li key={n}>{w}</li>
                  ))}
                </ul>
              ) : null}
              {adjustment.answers_needed.length > 0 ? (
                <p className="text-sm" data-testid="con-phai-tra-loi">
                  {ADJUSTMENT_ANSWERS_NEEDED} {adjustment.answers_needed.map((q) => QUESTION_LABEL[q]).join("; ")}
                </p>
              ) : null}
            </>
          ) : null}
          <Label htmlFor={`${baseId}-ly-do`}>Lý do (bắt buộc)</Label>
          <Textarea
            id={`${baseId}-ly-do`}
            data-testid="ly-do-dieu-chinh"
            value={note}
            disabled={pending}
            rows={2}
            onChange={(e) => onDraftChange({ ...draft, note: e.target.value })}
          />
          <p className="text-xs text-muted-foreground">
            Tối đa {NOTE_MAX_LENGTH} ký tự ({length}/{NOTE_MAX_LENGTH}).
          </p>
          {changed && !busy ? (
            <DraftChangedNotice
              testId="doi-dieu-chinh"
              onAccept={() => onDraftChange({ ...draft, choiceId: choice?.choice_id ?? null, anchor: basedOn })}
            />
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                onErrorChange(null)
                onDraftChange(null)
              }}
              disabled={pending}
            >
              Không điều chỉnh
            </Button>
            <Button type="button" onClick={submit} disabled={!canSubmit} data-testid="xac-nhan-nut">
              {put.isPending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
              {open === "admin_add" ? "Xác nhận cho vào" : "Xác nhận loại ra"}
            </Button>
          </div>
        </div>
      ) : null}

      {error !== null ? (
        <WriteErrorNotice
          testId="loi-dieu-chinh"
          message={(usable ? decisionWriteErrorMessage : detachedWriteErrorMessage)(error.view, reloadState(read, error.at))}
          onReload={isStaleWrite(error.view) && reloadState(read, error.at) === "failed" ? onReload : null}
        />
      ) : null}
    </section>
  )
}
