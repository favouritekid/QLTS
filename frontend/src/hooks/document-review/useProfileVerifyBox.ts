/**
 * Trạng thái của hộp "Duyệt cả hồ sơ" (trang Duyệt chéo) + việc gửi xem trước — hook, để thành phần không nhập tầng API.
 *
 * Mỗi lần mở / "Xem trước lại" lấy một `token` mới (bộ đếm trong ref, chỉ đọc / ghi trong hàm xử lý sự kiện và lời gọi lại bất
 * đồng bộ, không bao giờ trong lúc vẽ). Phản hồi — thành công lẫn lỗi — chỉ được áp nếu `token` ấy vẫn là lần mở hiện tại, và
 * `saveLastBatchId` chỉ gọi SAU khi qua kiểm token: phản hồi về muộn của lần mở cũ không hiện, không ghi "lô gần nhất". Đóng hộp
 * cũng đổi token ⇒ phản hồi về muộn của lần mở đã đóng bị bỏ. Trang bị THÁO (rời trang khi xem trước còn chờ) cũng đổi token:
 * "lô gần nhất" nằm trong `sessionStorage` dùng chung giữa các lần gắn trang, nên phản hồi về muộn của trang cũ không được ghi đè
 * lô của lần mở ở trang mới. Đổi token, không dùng cờ "đã tháo" một chiều: chế độ StrictMode gắn / tháo / gắn lại khi chạy dev,
 * cờ một chiều sẽ chặn luôn mọi lần mở sau đó.
 *
 * Quyền duyệt đi CÙNG lần gọi (`snapshot.grantId`), không đọc lại từ thành phần lúc phản hồi về. Không dùng `usePreviewBulkVerify`:
 * hook ấy ghi "lô gần nhất" ở MỌI phản hồi thành công, không phân biệt lần mở.
 */
import { useEffect, useRef, useState } from "react"

import { previewBulkVerify } from "@/lib/api/document-bulk"
import { saveLastBatchId } from "@/lib/document-review/batch-session"
import type { ProfileSnapshot } from "@/lib/document-review/cross-queue"
import { describePreviewError } from "@/lib/document-review/messages"
import type { BulkPreview } from "@/lib/zod/document-review"

/** Trạng thái xem trước của MỘT lần mở hộp. */
export type ProfilePreviewState =
  | { kind: "loading" }
  | { kind: "ready"; preview: BulkPreview }
  | { kind: "error"; message: string }

/** Một lần mở hộp: số lần mở (`token`), ảnh chụp thẻ lúc bấm, và bản xem trước của CHÍNH lần mở này. */
export interface ProfileVerifyBox {
  token: number
  snapshot: ProfileSnapshot
  preview: ProfilePreviewState
}

export function useProfileVerifyBox() {
  const [box, setBox] = useState<ProfileVerifyBox | null>(null)
  const current = useRef(0)

  useEffect(() => {
    const counter = current
    return () => {
      counter.current += 1
    }
  }, [])

  const open = (snapshot: ProfileSnapshot) => {
    const token = current.current + 1
    current.current = token
    setBox({ token, snapshot, preview: { kind: "loading" } })
    void previewBulkVerify(
      { mode: "cross", grantId: snapshot.grantId },
      { kind: "profiles", profileIds: [snapshot.profileId] },
      false,
    ).then(
      (p) => {
        if (current.current !== token) return
        saveLastBatchId(p.batch_id)
        setBox((b) => (b === null ? b : { ...b, preview: { kind: "ready", preview: p } }))
      },
      (e: unknown) => {
        if (current.current !== token) return
        setBox((b) => (b === null ? b : { ...b, preview: { kind: "error", message: describePreviewError(e) } }))
      },
    )
  }

  const retry = () => {
    if (box !== null) open(box.snapshot)
  }

  const close = () => {
    current.current += 1
    setBox(null)
  }

  return { box, open, retry, close }
}
