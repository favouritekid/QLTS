// src/components/ui/command-filter.ts
import { defaultFilter } from "cmdk";

/**
 * Bộ lọc dùng chung cho `<Command filter={…}>` khi `value` của `CommandItem` là ĐỊNH DANH (mã / id), không phải chữ hiển thị.
 *
 * Vì sao `value` phải là định danh: cmdk coi các mục CÙNG `value` là MỘT (cùng `aria-selected`; mũi tên tìm "mục kế" từ mục chọn đầu
 * nên kẹt lại; Enter bắn `onSelect` của mục chọn ĐẦU). Hai lựa chọn trùng chữ (hai xã cùng tên, hai đơn vị cùng tên khác cha, …) mà
 * `value` theo chữ thì bàn phím luôn ra lựa chọn thứ nhất. Chữ để KHỚP TÌM KIẾM đi qua `keywords`; bộ lọc này chấm điểm CHỈ trên
 * `keywords[0]` — định danh nội bộ không lọt vào kết quả tìm (bộ lọc mặc định của cmdk 1.1.1 chấm `value + " " + keywords` ghép lại).
 *
 * Quy ước dùng: mỗi `CommandItem` mang `value={định danh duy nhất}` + `keywords={[chuỗi cần khớp]}` (chuỗi MỘT mảnh — mảnh đầu).
 * Mục không có `keywords` ⇒ điểm 0 khi đang gõ tìm (ẩn khỏi kết quả) — mục cố định như "Không có" / "Tất cả" cũng phải khai `keywords`.
 *
 * MỘT nguồn: `Combobox` và ba bộ chọn `Smart*` dùng chung hàm này (đừng chép lại khuôn `defaultFilter(keywords[0], search)`).
 */
export const filterByKeyword = (_value: string, search: string, keywords?: string[]): number =>
  defaultFilter((keywords ?? []).join(" "), search);
