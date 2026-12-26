/** Radix báo "bấm / dời tiêu điểm ra ngoài khung" bằng một `CustomEvent` bọc sự kiện gốc. */
type OutsideEvent = CustomEvent<{ originalEvent: Event }>

/**
 * Bấm vào thông báo (sonner vẽ ngoài mọi khung) không phải là bấm ra ngoài để đóng khung. Hỏi cả từng thông báo: chạm trên điện
 * thoại được báo sau khi nhấc tay, lúc ấy thông báo có thể vừa bị gỡ khỏi khung thông báo.
 */
function isInsideToast(target: EventTarget | null): boolean {
  return (
    target instanceof Element &&
    target.closest("[data-sonner-toaster], [data-sonner-toast]") !== null
  )
}

/** Dùng cho `onInteractOutside` của mọi khung nổi. Hàm của nơi dùng vẫn được gọi. */
export function keepOpenOnToastInteraction<E extends OutsideEvent>(
  onInteractOutside: ((event: E) => void) | undefined
) {
  return (event: E) => {
    if (isInsideToast(event.detail.originalEvent.target)) event.preventDefault()
    onInteractOutside?.(event)
  }
}
