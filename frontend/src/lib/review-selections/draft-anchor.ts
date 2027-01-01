/**
 * Mốc của một bản soạn: thứ người dùng đang nhìn lúc bắt đầu soạn. Gửi đi theo đúng mốc ấy; dữ liệu đổi giữa chừng thì phải xem lại rồi mới
 * gửi được.
 */
export interface DraftAnchor {
  runId: number
  rowHash: string
  lastSelectionId: number | null
}

export function sameAnchor(a: DraftAnchor, b: DraftAnchor): boolean {
  return a.runId === b.runId && a.rowHash === b.rowHash && a.lastSelectionId === b.lastSelectionId
}

/** Chính người dùng vừa ghi xong dòng `newId` từ mốc `sent` ⇒ bản soạn cùng mốc ấy không phải xem lại. */
export function advanceAnchor<T extends { anchor: DraftAnchor }>(draft: T, sent: DraftAnchor, newId: number): T {
  return sameAnchor(draft.anchor, sent) ? { ...draft, anchor: { ...draft.anchor, lastSelectionId: newId } } : draft
}
