// src/lib/navigation/server-gate-state.ts
/**
 * Luật suy trạng thái cổng máy chủ từ trạng thái một truy vấn React Query — MỘT hàm thuần cho truy vấn menu
 * (`useNavigationPermissions`), cổng cờ Hội đồng của trang (`useCouncilDocumentPermissions`) và truy vấn năm bảng chỉ tiêu
 * (kế hoạch L2 bản 4 §2.2; L3b: menu không còn tải ba cờ).
 *
 *  - `idle`    ⇔ truy vấn không bật (chưa có người dùng / trước cổng hydrate) — ẩn MỌI mục cần kiểm;
 *  - `ready`   ⇔ `status = success` ∧ `failureCount = 0` ∧ `fetchStatus ≠ paused` ∧ ¬`isPlaceholderData`
 *                (làm mới nền đang bay mà chưa lỗi lần nào vẫn `ready` — giữ menu, owner Q-L2-10);
 *  - `loading` ⇔ `fetchStatus = fetching` ∧ `failureCount = 0` ∧ `status ≠ success` (tải đầu, hoặc lượt mới sau "Thử lại");
 *  - còn lại  ⇒ `error` — gồm lỗi lần đầu đang CHỜ tự thử (T2, T7: ẩn NGAY, không đợi hết lượt), tạm dừng vì mất mạng
 *    (T3, T8), hết lượt (T4, T9), dữ liệu giữ chỗ (T12).
 *
 * Hàm thuần: không React, không gọi mạng. Bảng T0–T13 ở kế hoạch §2.2; ca kiểm `server-gate-state.test.ts`.
 */
export type ServerGateState = "idle" | "loading" | "error" | "ready"

export interface ServerGateQueryState {
  /** Truy vấn có được bật không (`enabled` truyền cho `useQuery`). */
  enabled: boolean
  status: "pending" | "error" | "success"
  fetchStatus: "fetching" | "paused" | "idle"
  failureCount: number
  isPlaceholderData: boolean
}

export function deriveServerGateState(q: ServerGateQueryState): ServerGateState {
  if (!q.enabled) return "idle"
  if (q.isPlaceholderData) return "error"
  if (q.status === "success" && q.failureCount === 0 && q.fetchStatus !== "paused") return "ready"
  if (q.fetchStatus === "fetching" && q.failureCount === 0 && q.status !== "success") return "loading"
  return "error"
}
