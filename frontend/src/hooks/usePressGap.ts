// src/hooks/usePressGap.ts
import { useCallback, useRef } from "react";

/** Hai lần bấm gần nhau hơn mức này là MỘT thao tác (chạm đúp, chạm dồn), không phải bấm rồi quyết định bấm tiếp. */
export const PRESS_GAP_MS = 500;

/**
 * Cho nút mà lần bấm sau mang nghĩa khác lần trước (xác nhận bỏ, gửi lại lượt chưa rõ). Gọi ở MỌI lần bấm; `true` là lần này tách
 * hẳn khỏi lần trước. Lần bị bỏ qua cũng tính là một lần bấm, nên chạm dồn bao lâu cũng không thành lời xác nhận.
 */
export function usePressGap(): () => boolean {
  const lastPressAt = useRef(-Infinity);
  return useCallback(() => {
    const now = Date.now();
    const isSeparate = now - lastPressAt.current >= PRESS_GAP_MS;
    lastPressAt.current = now;
    return isSeparate;
  }, []);
}
