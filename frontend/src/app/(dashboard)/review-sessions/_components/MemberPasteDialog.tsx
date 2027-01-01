"use client"

import { useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react"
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
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { previewReviewMembers } from "@/lib/api/review-sessions"
import { useAddReviewMembers, useReloadReviewSession, useReviewWritesPending } from "@/lib/hooks/use-review-sessions"
import { newDraftId, onlyDraft } from "@/lib/review-sessions/draft-id"
import {
  ADD_DONE,
  PREVIEW_STALE,
  RESELECT_ALL_NOTE,
  writeError,
  type WriteError,
} from "@/lib/review-sessions/member-messages"
import { describeReviewSessionError, isAccessLost, type ReviewErrorView } from "@/lib/review-sessions/messages"
import { MEMBER_CODES_MAX, type ReviewMemberPreview } from "@/lib/zod/review-sessions"

import { ReviewErrorAlert } from "./ReviewErrorAlert"

/** Mỗi dòng một mã; bỏ dòng trắng trước khi gửi ⇒ `line_no` của máy chủ = vị trí trong mảng này (từ 1). */
function splitCodes(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line !== "")
}

interface AddRowError {
  line_no: number
  text: string
}

/** `rows` của 400 `review_members_invalid` (M5) — chỉ nhận đúng dạng; `line_no` = vị trí trong `profile_ids` đã gửi. */
function readAddRowErrors(data: Record<string, unknown> | undefined): AddRowError[] {
  const rows = data?.rows
  if (!Array.isArray(rows)) return []
  return rows.flatMap((r: unknown) => {
    const o = r && typeof r === "object" ? (r as Record<string, unknown>) : {}
    return typeof o.line_no === "number" && typeof o.text === "string" ? [{ line_no: o.line_no, text: o.text }] : []
  })
}

/** S2 — báo trước khi thêm hoặc bỏ em: lần xét đã có lựa chọn (cờ máy chủ `has_selections`) thì Ban thư ký phải chọn lại. */
export function ReselectNotice({ show }: { show: boolean }) {
  if (!show) return null
  return (
    <p role="note" className="text-sm text-warning-700 dark:text-warning-400" data-testid="bao-chon-lai">
      {RESELECT_ALL_NOTE}
    </p>
  )
}

/**
 * Bản soạn của hộp — do màn cha GIỮ trong bộ nhớ (sống qua lúc trang tải lại lỗi), `null` = hộp đóng: đóng là xoá danh sách đã dán. `text`
 * là số CCCD: KHÔNG đưa vào URL, `localStorage`, bộ đệm React Query hay `console`, chỉ đi trong thân M4.
 */
export interface PasteDraft {
  draftId: number
  text: string
  error: PasteError | null
}

/** Máy chủ thôi cho thêm em ⇒ không còn việc gì cho danh sách đã dán. Cùng luật với lúc trang bị từ chối đọc (màn cha). */
function endsPaste(view: ReviewErrorView): boolean {
  return view.errorCode === "REVIEW_SESSION_NOT_DRAFT" || isAccessLost(view)
}

const PREVIEW_BUTTON = "Xem trước"

/** Chỉ giữ CÂU và mã lỗi — đối tượng lỗi mang thân yêu cầu (số CCCD). */
interface PasteError extends WriteError {
  rows: AddRowError[]
}

export function newPasteDraft(): PasteDraft {
  return { draftId: newDraftId(), text: "", error: null }
}

interface Props {
  sessionId: number
  /** E3 đang tải lại ⇒ khoá nút xác nhận */
  busy: boolean
  /** `has_selections` của E3 */
  hasSelections: boolean
  draft: PasteDraft | null
  onDraftChange: Dispatch<SetStateAction<PasteDraft | null>>
}

/**
 * S1 — dán danh sách → xem trước (M4, gọi thẳng API, không qua React Query) → xác nhận (M5, chỉ gửi id hồ sơ + `version` của lần xem
 * trước). Còn dòng lỗi ⇒ máy chủ trả `can_confirm = false` ⇒ sửa rồi xem trước lại. Sửa ô dán ⇒ bản xem trước cũ hết hiệu lực.
 */
export function MemberPasteDialog(props: Props) {
  const { sessionId, draft, onDraftChange } = props
  const pending = useReviewWritesPending(sessionId)
  const sending = draft !== null && pending.includes(draft.draftId)
  const close = () => {
    if (!sending) onDraftChange(null)
  }
  return (
    <Dialog open={draft !== null} onOpenChange={(open) => (open ? undefined : close())}>
      <DialogContent data-testid="hop-dan-danh-sach" className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Dán danh sách hồ sơ</DialogTitle>
          <DialogDescription>Dán cột số CCCD từ bảng tính, mỗi dòng một số. Xem trước không ghi gì.</DialogDescription>
        </DialogHeader>
        {draft !== null ? (
          <PasteForm {...props} draft={draft} sending={sending} writing={pending.length > 0} onClose={close} />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

interface FormProps extends Props {
  draft: PasteDraft
  /** đang gửi chính bản soạn này */
  sending: boolean
  /** lần xét còn lệnh ghi đang gửi */
  writing: boolean
  onClose: () => void
}

function PasteForm({ sessionId, busy, hasSelections, draft, onDraftChange, sending, writing, onClose }: FormProps) {
  const [preview, setPreview] = useState<{ forText: string; data: ReviewMemberPreview } | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const controller = useRef<AbortController | null>(null)
  const { draftId, text, error } = draft
  const reload = useReloadReviewSession(sessionId)
  const setError = (id: number, next: PasteError | null) => onDraftChange(onlyDraft<PasteDraft>(id, (d) => ({ ...d, error: next })))
  /** đóng hộp là xoá danh sách đã dán */
  const endPaste = (id: number, view: ReviewErrorView) => {
    onDraftChange(onlyDraft<PasteDraft>(id, () => null))
    toast.error(view.message)
  }
  const add = useAddReviewMembers(sessionId, {
    onSuccess: (id) => {
      onDraftChange(onlyDraft<PasteDraft>(id, () => null))
      toast.success(ADD_DONE)
    },
    onError: (e, id) => {
      const { view, at } = writeError(e)
      if (endsPaste(view)) {
        endPaste(id, view)
        return
      }
      if (view.errorCode === "REVIEW_SESSION_STALE" || view.reasonCode === "review_members_invalid") setPreview(null)
      setError(id, { view: { ...view, data: undefined }, at, rows: readAddRowErrors(view.data) })
    },
  })

  useEffect(() => () => controller.current?.abort(), [])

  const codes = splitCodes(text)
  const tooMany = codes.length > MEMBER_CODES_MAX
  const current = preview !== null && preview.forText === text ? preview.data : null
  const canPreview = codes.length > 0 && !tooMany && !previewing && !sending
  const canConfirm = current !== null && current.can_confirm && !writing && !previewing && !busy

  const runPreview = async () => {
    setPreview(null)
    setError(draftId, null)
    setPreviewing(true)
    const abort = new AbortController()
    controller.current = abort
    try {
      const data = await previewReviewMembers(sessionId, { codes }, abort.signal)
      if (!abort.signal.aborted) setPreview({ forText: text, data })
    } catch (e) {
      if (abort.signal.aborted) return
      const view = describeReviewSessionError(e, "read", PREVIEW_BUTTON)
      if (endsPaste(view)) {
        endPaste(draftId, view)
        // Lượt xem trước không ghi gì nên không tự làm mới trang.
        reload()
        return
      }
      const { kind, message, fact } = view
      setError(draftId, { view: { kind, message, fact, validation: [] }, at: Date.now(), rows: [] })
    } finally {
      if (!abort.signal.aborted) setPreviewing(false)
    }
  }

  const confirm = () => {
    if (current === null || !canConfirm) return
    const profileIds = current.rows.flatMap((r) => (r.status !== "error" && r.profile ? [r.profile.profile_id] : []))
    if (profileIds.length === 0) return
    setError(draftId, null)
    add.mutate({
      draftId,
      noticeShown: hasSelections,
      body: { profile_ids: profileIds, version: current.session_version },
    })
  }

  return (
    <div className="space-y-4">
      <ReselectNotice show={hasSelections} />
      <div className="space-y-1">
        <Label htmlFor="dan-ma">Số CCCD (mỗi dòng một số)</Label>
        <Textarea
          id="dan-ma"
          data-testid="dan-ma"
          rows={8}
          value={text}
          disabled={sending}
          spellCheck={false}
          autoComplete="off"
          onChange={(e) => {
            setPreview(null)
            onDraftChange({ draftId, text: e.target.value, error: null })
          }}
        />
        <p className="text-xs text-muted-foreground" data-testid="dan-ma-dem">
          {codes.length} dòng (tối đa {MEMBER_CODES_MAX}).
        </p>
      </div>

      {tooMany ? (
        <ReviewErrorAlert testId="dan-qua-nhieu" message={`Mỗi lần dán tối đa ${MEMBER_CODES_MAX} dòng.`} />
      ) : null}
      {error !== null ? (
        <ReviewErrorAlert
          testId="dan-loi"
          message={error.view.errorCode === "REVIEW_SESSION_STALE" ? PREVIEW_STALE : error.view.message}
        >
          {error.rows.length ? (
            <ul className="list-disc pl-5">
              {error.rows.map((r) => (
                <li key={r.line_no}>
                  Hồ sơ thứ {r.line_no}: {r.text}
                </li>
              ))}
            </ul>
          ) : null}
        </ReviewErrorAlert>
      ) : null}

      {current !== null ? (
        <div className="space-y-2" data-testid="dan-xem-truoc">
          <p className="text-sm" role="status">
            Nhận được {current.ok_count} dòng, lỗi {current.error_count} dòng. Danh sách đang có {current.member_count}/
            {current.member_limit} hồ sơ.
          </p>
          <ul className="max-h-60 space-y-1 overflow-y-auto rounded-md border p-2 text-sm">
            {current.rows.map((r) => (
              <li key={r.line_no} data-testid={`dan-dong-${r.line_no}`}>
                <span className="font-medium">Dòng {r.line_no}</span> — {codes[r.line_no - 1]}
                {r.profile ? ` — ${r.profile.profile_code} · ${r.profile.full_name}` : null}
                {r.status === "error" ? <span className="block text-destructive">Lỗi: {r.text}</span> : null}
                {r.status === "warning" ? <span className="block text-muted-foreground">Lưu ý: {r.text}</span> : null}
              </li>
            ))}
          </ul>
          {!current.can_confirm ? (
            <p className="text-sm text-destructive" role="alert" data-testid="dan-chua-xac-nhan-duoc">
              {current.error_count > 0
                ? "Còn dòng lỗi — sửa hết rồi xem trước lại."
                : `Không thêm được: danh sách sẽ vượt ${current.member_limit} hồ sơ.`}
            </p>
          ) : null}
        </div>
      ) : null}

      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose} disabled={sending}>
          Đóng
        </Button>
        <Button type="button" variant="outline" onClick={() => void runPreview()} disabled={!canPreview} data-testid="dan-xem-truoc-nut">
          {previewing ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
          {PREVIEW_BUTTON}
        </Button>
        <Button type="button" onClick={confirm} disabled={!canConfirm} data-testid="dan-xac-nhan">
          {sending ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
          Xác nhận thêm
        </Button>
      </DialogFooter>
    </div>
  )
}
