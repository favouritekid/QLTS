/**
 * Mã của một bản soạn. Lệnh ghi mang mã này đi cùng: lúc máy chủ trả lời, màn có thể đã tháo, dựng lại hoặc đang mở bản soạn khác, nên lời
 * gọi lại chỉ được đụng đúng bản soạn đã gửi nó, và chỉ chính bản soạn ấy bị khoá ô gõ.
 */
let last = 0

export function newDraftId(): number {
  last += 1
  return last
}

/** Số do `newDraftId` cấp; ở khung một em, mỗi phần chỉ có một chỗ soạn nên dùng tên chỗ ấy (`memberSlotId`). */
export type DraftId = number | string

export const memberSlotId = (memberId: number, slot: string): DraftId => `${memberId}:${slot}`

export const isMemberSlot = (id: DraftId | undefined, memberId: number): boolean =>
  typeof id === "string" && id.startsWith(`${memberId}:`)

/** Đổi hoặc bỏ (`null`) đúng bản soạn `draftId`; bản soạn khác đang mở thì để yên. */
export function onlyDraft<D extends { draftId: number }>(draftId: number, next: (draft: D) => D | null) {
  return (current: D | null): D | null => (current !== null && current.draftId === draftId ? next(current) : current)
}
