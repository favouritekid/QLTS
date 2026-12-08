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
 * MỘT nguồn: `Combobox` và hai bộ chọn `Smart*` (đơn vị, trạng thái tư vấn — qua `filterByKeywordKeepOrder` bên dưới) dùng chung phép
 * chấm này (đừng chép lại khuôn `defaultFilter(keywords[0], search)`). `SmartOfferingSelector` tự lọc (`shouldFilter={false}`).
 */
export const filterByKeyword = (_value: string, search: string, keywords?: string[]): number =>
  defaultFilter(keywords?.[0] ?? "", search);

/**
 * Biến thể GIỮ THỨ TỰ cho ô chọn có thứ tự tự nhiên (cây đơn vị, giai đoạn → trạng thái): gõ tìm chỉ LỌC, không xếp lại theo điểm khớp
 * (owner chốt 08-12, mục 16). CÙNG điều kiện giữ / loại với `filterByKeyword` (điểm > 0 ⇔ còn hiện) nhưng điểm trả về chỉ là 1 hoặc 0.
 *
 * Vì sao điểm phải bằng nhau: cmdk 1.1.1 `sort()` (`src/index.tsx:368-426`) khi đang gõ tìm xếp lại DOM theo điểm giảm dần — so sánh
 * `scores.get(B) - scores.get(A)` (`:401-405`), mục được `appendChild` lại theo thứ tự đó (`:406-416`). Các mục cùng điểm có hiệu = 0 và
 * `Array.prototype.sort` ỔN ĐỊNH (ES2019) nên giữ nguyên thứ tự DOM hiện có ⇒ thứ tự cây. DOM không bao giờ bị xáo nên xoá chữ tìm cũng
 * không để lại thứ tự lạ (cmdk KHÔNG tự trả DOM về thứ tự cũ khi `search` rỗng — `sort()` thoát sớm ở `:369-375` — nên một lần xếp theo
 * điểm là kéo dài tới khi đóng ô). Nhóm (`CommandGroup`) sắp theo điểm cao nhất của nhóm (`:418-425`); điểm 1 chung ⇒ cũng không đổi.
 *
 * Ảnh hưởng: CHỈ nơi dùng hàm này (`SmartUnitSelector`, `SmartConsultationStatusSelector`). `Combobox` vẫn dùng `filterByKeyword` ⇒ vẫn xếp
 * mục khớp mạnh nhất lên đầu khi gõ (chưa có quyết định đổi). Không thể gộp hai hàm làm một: hai bên cần hai hành vi khác nhau.
 */
export const filterByKeywordKeepOrder = (value: string, search: string, keywords?: string[]): number =>
  filterByKeyword(value, search, keywords) > 0 ? 1 + filterByKeyword(value, search, keywords) * 1e-6 : 0;
