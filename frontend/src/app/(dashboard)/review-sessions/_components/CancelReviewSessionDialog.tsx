"use client"

import type { Dispatch, SetStateAction } from "react"
import { Loader2 } from "lucide-react"
import { toast } from "sonner"

import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { useCancelReviewSession, useReviewWritesPending } from "@/lib/hooks/use-review-sessions"
import { onlyDraft } from "@/lib/review-sessions/draft-id"
import { writeError, type WriteError } from "@/lib/review-sessions/member-messages"
import {
  CANCEL_CONFIRM_TEXT,
  CANCEL_DONE,
  CANCEL_REASON_HINT,
  CANCEL_REASON_INVALID,
  CANCEL_STALE,
} from "@/lib/review-sessions/messages"
import { CANCEL_REASON_MAX_LENGTH, codePointLength } from "@/lib/zod/review-sessions"

import { ReviewErrorAlert } from "./ReviewErrorAlert"

/**
 * Bản soạn của hộp huỷ — do màn cha GIỮ (ngoài nhánh dữ liệu / lỗi của E3), hộp chỉ hiện và sửa. Rà F01-4: E5 409 ⇒ E3 tải lại lỗi ⇒
 * nhánh lỗi tháo hộp; nếu bản soạn nằm trong hộp thì lý do đã gõ mất, kể cả khi tải lại sau đó thành công. Đóng hộp vẫn giữ lý do.
 */
export interface CancelDraft {
  draftId: number
  open: boolean
  reason: string
  /** `version` lúc MỞ hộp — gửi kèm (phiên bản lạc quan, HĐ4 §1.5) */
  baseVersion: number
  error: WriteError | null
}

interface Props {
  sessionId: number
  /** `version` của E3 đang xem */
  version: number
  seqNo: number
  academicYear: number
  /** E3 đang tải lại ⇒ khoá nút */
  busy: boolean
  draft: CancelDraft | null
  onDraftChange: Dispatch<SetStateAction<CancelDraft | null>>
}

/** Câu lỗi của E5 (thiết kế §3.8): 422 ⇒ câu lý do; còn lại theo bảng chung §5. Rẽ nhánh theo MÃ. */
function cancelError(error: unknown): WriteError {
  const failed = writeError(error)
  return failed.view.kind === "invalid" ? { ...failed, view: { ...failed.view, message: CANCEL_REASON_INVALID } } : failed
}

/**
 * M7 — huỷ lần xét (E5). Chỉ mở được khi máy chủ trả `cancel` trong `available_actions` (màn cha quyết). Lý do bắt buộc: đếm sau
 * khi cắt khoảng trắng, 1–1000 KÝ TỰ (kiểm DẠNG để khoá nút; máy chủ là chốt). Làm mới E2 / E3 / E7 / E8 do hook lo, khi thao tác
 * kết thúc bất kể kết quả.
 *  - Lần xét đổi từ lúc mở hộp (409 `REVIEW_SESSION_STALE`, hoặc E3 vừa tải ngầm bản khác) ⇒ khoá nút: huỷ là trạng thái cuối mà hộp che
 *    cả trang, nên phải đóng, xem lại rồi mới mở hộp theo bản mới. Lý do đã gõ còn nguyên.
 *  - 409 `REVIEW_SESSION_NOT_DRAFT` ⇒ đóng hộp, báo câu máy chủ (lần xét có thể đã huỷ ở nơi khác).
 *  - Mất kết nối ⇒ "chưa rõ đã ghi"; E3 tải lại cho biết — đã huỷ thì máy chủ thôi trả `cancel` và hộp tự đóng.
 */
export function CancelReviewSessionDialog({ sessionId, version, seqNo, academicYear, busy, draft, onDraftChange }: Props) {
  const cancel = useCancelReviewSession(sessionId, {
    onSuccess: (draftId) => {
      onDraftChange(onlyDraft<CancelDraft>(draftId, () => null))
      toast.success(CANCEL_DONE)
    },
    onError: (e, draftId) => {
      const failed = cancelError(e)
      if (failed.view.errorCode === "REVIEW_SESSION_NOT_DRAFT") {
        onDraftChange(onlyDraft<CancelDraft>(draftId, (d) => ({ ...d, open: false, error: null })))
        toast.error(failed.view.message)
        return
      }
      onDraftChange(onlyDraft<CancelDraft>(draftId, (d) => ({ ...d, error: failed })))
    },
  })
  const pending = useReviewWritesPending(sessionId)
  const sending = draft !== null && pending.includes(draft.draftId)
  const reason = draft?.reason ?? ""
  const length = codePointLength(reason.trim())
  const reasonOk = length >= 1 && length <= CANCEL_REASON_MAX_LENGTH
  const error = draft?.error ?? null
  const refusedAsStale = error?.view.errorCode === "REVIEW_SESSION_STALE"
  const changed = draft !== null && draft.baseVersion !== version
  const canSubmit = reasonOk && pending.length === 0 && !busy && !changed

  const submit = () => {
    if (draft === null || !canSubmit) return
    onDraftChange({ ...draft, error: null })
    cancel.mutate({ draftId: draft.draftId, body: { version: draft.baseVersion, reason: reason.trim() } })
  }

  return (
    <AlertDialog
      open={draft?.open ?? false}
      onOpenChange={(open) => {
        if (!open && !sending) onDraftChange((d) => (d === null ? d : { ...d, open: false, error: null }))
      }}
    >
      <AlertDialogContent data-testid="hop-huy-lan-xet">
        <AlertDialogHeader>
          <AlertDialogTitle>
            Huỷ lần xét số {seqNo} năm {academicYear}?
          </AlertDialogTitle>
          <AlertDialogDescription>{CANCEL_CONFIRM_TEXT}</AlertDialogDescription>
        </AlertDialogHeader>

        <div className="space-y-1">
          <Label htmlFor="huy-ly-do">Lý do (bắt buộc)</Label>
          <Textarea
            id="huy-ly-do"
            data-testid="huy-ly-do"
            value={reason}
            disabled={sending}
            onChange={(e) => {
              const text = e.target.value
              onDraftChange((d) => (d === null ? d : { ...d, reason: text }))
            }}
          />
          <p className="text-xs text-muted-foreground" data-testid="huy-ly-do-dem">
            {CANCEL_REASON_HINT} ({length}/{CANCEL_REASON_MAX_LENGTH})
          </p>
        </div>

        {error !== null ? (
          <ReviewErrorAlert testId="huy-loi" message={refusedAsStale ? CANCEL_STALE : error.view.message} />
        ) : null}
        {changed && !refusedAsStale ? <ReviewErrorAlert testId="huy-doi" message={CANCEL_STALE} /> : null}

        <AlertDialogFooter>
          <AlertDialogCancel disabled={sending}>Đóng</AlertDialogCancel>
          <Button variant="destructive" disabled={!canSubmit} onClick={submit} data-testid="huy-xac-nhan">
            {sending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
            Huỷ lần xét
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
