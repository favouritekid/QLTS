"use client"

/**
 * Hộp "Duyệt cả hồ sơ" của trang Duyệt chéo — duyệt MỌI giấy bắt buộc đủ điều kiện của MỘT hồ sơ bằng đúng một lô chéo.
 *
 * Luồng: bấm nút cha trên thẻ hồ sơ (SỰ KIỆN, không effect) ⇒ chụp ảnh thẻ (mã hồ sơ, quyền duyệt, các giấy kèm phiên bản dòng) ⇒
 * xem trước lô (hook `useProfileVerifyBox`: quyền đi CÙNG lần gọi, `include_optional = false`, kiểm token trước khi ghi "lô gần
 * nhất") ⇒ hiện tên giấy sẽ duyệt / không vào lô / không vào lần này ⇒ một nút "Duyệt N giấy" (không ô tích; câu xác nhận gửi
 * đi là `confirmationSentence`) ⇒ kết quả qua khung tra lô CHỈ ĐỌC.
 *
 * Bất biến (mỗi cái có ca khoá ở `CrossReviewClient.test.tsx`):
 *  - H1 mọi giấy máy chủ chọn khớp ĐÚNG một giấy của ảnh chụp theo (hồ sơ, dòng giấy, phiên bản dòng) — lệch ⇒ không nút duyệt;
 *  - H2 hộp khoá (Duyệt + Xem trước lại) khi hàng đợi phía sau đang tải lại / lỗi / mất chế độ hồ sơ (`locked` do trang truyền vào);
 *  - H3 không có giấy bắt buộc đủ điều kiện ⇒ không nút duyệt;
 *  - H5 phản hồi xem trước của lần mở CŨ không hiện, không được chạy, không ghi "lô gần nhất" trong lần mở mới;
 *  - H6 trong hộp, đường gửi `execute` DUY NHẤT là nút "Duyệt N giấy": khung tra lô truyền `readOnly`.
 * Lô chạy đúng một lần do MÁY CHỦ bảo đảm (khoá lô + `previewed` ⇒ `processing`); giao diện không tự gửi lại `execute`.
 */
import { useState, type ReactElement } from "react"

import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { useBatch, useExecuteBatch } from "@/hooks/document-review/useBulkVerify"
import type { ProfileVerifyBox } from "@/hooks/document-review/useProfileVerifyBox"
import {
  CROSS_QUEUE_TEXT,
  describeProfilePreview,
  previewMatchesSnapshot,
  PROFILE_VERIFY_TEXT,
  type PreviewLine,
} from "@/lib/document-review/cross-queue"
import { classifyExecuteError, confirmationSentence, documentReasonText } from "@/lib/document-review/messages"
import type { BulkPreview } from "@/lib/zod/document-review"

import { BatchStatusPanel } from "../bulk/BatchStatusPanel"

/** Sau khi bấm "Duyệt N giấy": kết quả / tra lô / phải xem trước lại. */
type After =
  | { kind: "result"; batchId: string }
  | { kind: "lookup"; batchId: string; message: string }
  | { kind: "restart"; message: string }

interface Props {
  box: ProfileVerifyBox
  /** Hàng đợi phía sau không đối chiếu được (đang tải lại / lỗi / mất chế độ hồ sơ) ⇒ khoá "Duyệt N giấy" + "Xem trước lại". */
  locked: boolean
  onRetry: () => void
  onClose: () => void
}

function PreviewSection({ title, lines, testId }: { title: string; lines: readonly PreviewLine[]; testId: string }) {
  if (lines.length === 0) return null
  return (
    <section className="space-y-1 text-sm" data-testid={testId}>
      <h4 className="font-semibold">
        {title} ({lines.length})
      </h4>
      <ul className="list-disc pl-5">
        {lines.map((l) => (
          <li key={l.documentRowId}>
            {l.name}
            {l.reasonCode !== undefined ? ` — ${documentReasonText(l.reasonCode)}` : ""}
          </li>
        ))}
      </ul>
    </section>
  )
}

export function ProfileVerifyDialog({ box, locked, onRetry, onClose }: Props) {
  const { snapshot, preview } = box
  const endpoint = { mode: "cross", grantId: snapshot.grantId } as const
  const execute = useExecuteBatch(endpoint)
  const [after, setAfter] = useState<After | null>(null)
  const [runError, setRunError] = useState<string | null>(null)
  // Khung tra lô và câu "Lô chưa chạy" cùng đọc MỘT truy vấn lô (cùng khoá ⇒ MỘT lần hỏi máy chủ).
  const batch = useBatch(endpoint, after !== null && after.kind !== "restart" ? after.batchId : null)

  const doExecute = (p: BulkPreview) => {
    if (locked || execute.isPending) return
    setRunError(null)
    execute.mutate(
      { batchId: p.batch_id, confirmationText: confirmationSentence(p.counts.documents) },
      {
        onSuccess: (view) => setAfter({ kind: "result", batchId: view.batch_id }),
        onError: (e) => {
          const o = classifyExecuteError(e)
          if (o.kind === "lookup") setAfter({ kind: "lookup", batchId: p.batch_id, message: o.message })
          else if (o.kind === "expired" || o.kind === "gone") setAfter({ kind: "restart", message: o.message })
          else setRunError(o.message) // máy chủ từ chối TRƯỚC khi ghi — lô CHƯA chạy
        },
      },
    )
  }

  const lockedNotice = locked && (
    <p role="status" className="text-sm text-muted-foreground" data-testid="ho-so-bi-khoa">
      {CROSS_QUEUE_TEXT.dialogLocked}
    </p>
  )
  const closeButton = (
    <Button variant="outline" onClick={onClose}>
      {PROFILE_VERIFY_TEXT.closeBox}
    </Button>
  )
  const retryButton = (
    <Button variant="outline" onClick={onRetry} disabled={locked || execute.isPending}>
      {PROFILE_VERIFY_TEXT.retryPreview}
    </Button>
  )

  let body: ReactElement
  if (after !== null && after.kind === "restart") {
    body = (
      <div className="space-y-3" data-testid="ho-so-xem-truoc-lai">
        <p role="alert" className="text-sm font-medium">
          {after.message}
        </p>
        {lockedNotice}
        <div className="flex flex-wrap gap-2">
          {retryButton}
          {closeButton}
        </div>
      </div>
    )
  } else if (after !== null) {
    body = (
      <div className="space-y-3" data-testid="ho-so-ket-qua">
        {batch.data?.status === "not_started" && (
          <p role="status" className="text-sm font-medium" data-testid="lo-chua-chay">
            {PROFILE_VERIFY_TEXT.notStarted}
          </p>
        )}
        <BatchStatusPanel
          endpoint={endpoint}
          batchId={after.batchId}
          notice={after.kind === "lookup" ? after.message : null}
          readOnly
        />
        <div className="flex justify-end">{closeButton}</div>
      </div>
    )
  } else if (preview.kind === "loading") {
    body = (
      <div className="space-y-3" data-testid="ho-so-dang-xem-truoc">
        <p className="text-sm text-muted-foreground">{PROFILE_VERIFY_TEXT.previewing}</p>
        {lockedNotice}
        <div className="flex justify-end">{closeButton}</div>
      </div>
    )
  } else if (preview.kind === "error") {
    body = (
      <div className="space-y-3" data-testid="ho-so-xem-truoc-loi">
        <p role="alert" className="text-sm text-destructive">
          {preview.message}
        </p>
        {lockedNotice}
        <div className="flex flex-wrap gap-2">
          {retryButton}
          {closeButton}
        </div>
      </div>
    )
  } else {
    const p = preview.preview
    const lines = describeProfilePreview(p, snapshot)
    const count = p.counts.documents
    if (!previewMatchesSnapshot(p, snapshot)) {
      body = (
        <div className="space-y-3" data-testid="ho-so-lech-anh-chup">
          <p role="alert" className="text-sm text-destructive">
            {PROFILE_VERIFY_TEXT.mismatch}
          </p>
          <div className="flex justify-end">{closeButton}</div>
        </div>
      )
    } else {
      body = (
        <div className="space-y-3" data-testid="ho-so-xem-truoc">
          <PreviewSection title={PROFILE_VERIFY_TEXT.willVerify} lines={lines.willVerify} testId="giay-se-duyet" />
          <PreviewSection title={PROFILE_VERIFY_TEXT.excluded} lines={lines.excluded} testId="giay-khong-vao-lo" />
          <PreviewSection title={PROFILE_VERIFY_TEXT.notThisTime} lines={lines.notThisTime} testId="giay-khong-vao-lan-nay" />
          {count === 0 ? (
            <p className="text-sm text-muted-foreground" data-testid="ho-so-khong-co-giay">
              {PROFILE_VERIFY_TEXT.noMandatory}
            </p>
          ) : (
            <div className="space-y-2 rounded-md border p-3">
              <p className="text-sm">{confirmationSentence(count)}</p>
              {runError && (
                <p role="alert" className="text-sm text-destructive">
                  {runError}
                </p>
              )}
              {lockedNotice}
              <Button onClick={() => doExecute(p)} disabled={locked || execute.isPending}>
                {execute.isPending ? "Đang duyệt…" : `Duyệt ${count} giấy`}
              </Button>
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            {retryButton}
            {closeButton}
          </div>
        </div>
      )
    }
  }

  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v) onClose()
      }}
    >
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{CROSS_QUEUE_TEXT.verifyProfile}</DialogTitle>
          <DialogDescription>{snapshot.headline}</DialogDescription>
        </DialogHeader>
        {body}
      </DialogContent>
    </Dialog>
  )
}
