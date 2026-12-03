// src/hooks/useVisibleNavigation.ts
/**
 * Danh sách menu NGƯỜI ĐANG ĐĂNG NHẬP thấy — ĐÚNG chuỗi lọc của thanh bên (`AppSidebar`): vai (`useAppNavigation`) rồi cờ
 * máy chủ (`useServerFlagNavigation`, fail-closed). R121: ô tìm nhanh Ctrl+K (kết quả tìm + "Trang gần đây"), thanh điều hướng
 * đầu trang và khối "Gần đây" đọc qua đây — không lặp thẳng `navigationConfig`.
 *
 * Câu hỏi cờ dùng chung khoá React Query với thanh bên ⇒ không phát thêm request.
 */
import { useAppNavigation } from "@/hooks/useAppNavigation";
import { useServerFlagNavigation } from "@/hooks/useServerFlagNavigation";
import type { NavGroup } from "@/types/navigation";

export interface VisibleNavigation {
  /** Nhóm → mục người này thấy (đã qua vai + cờ máy chủ). */
  navigation: NavGroup[];
  /** Vai đã qua cổng hydrate (lần render đầu `null`). */
  role: string | null;
}

export function useVisibleNavigation(): VisibleNavigation {
  const { navigation: byRole, role } = useAppNavigation();
  const navigation = useServerFlagNavigation(byRole);
  return { navigation, role };
}
