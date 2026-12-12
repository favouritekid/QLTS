// src/lib/auth/session-user-stamp.ts
/**
 * Gói socket việc 1 lượt 4b (K2 — tiêu chí T5 của owner, 12-12-2026): "Phản hồi của A không được ghi A trở lại
 * auth-storage sau khi phiên đã đóng hoặc B đã đăng nhập."
 *
 * Dữ liệu `/users/me` trong bộ đệm React Query (`AUTH_ME_QUERY_KEY`) được hiệu ứng đồng bộ của `useAuth` chép vào store
 * (persist `auth-storage`, DÙNG CHUNG giữa tab) — vào BẤT KỲ lúc nào bộ đệm hoặc store đổi. Cổng "cờ chặn bật ⇒ không chép"
 * (lượt 3 F) không đủ: phản hồi `/users/me` của A gửi trước khi tab khác đăng nhập B mà về TRƯỚC lúc tab này xử lý sự kiện
 * `storage` thì cờ còn tắt ⇒ A đè B trong `auth-storage`. Phải biết dữ liệu sắp chép được lấy dưới phiên NÀO.
 *
 * Cơ chế: mỗi bản người dùng đi vào bộ đệm `/users/me` mang DẤU PHIÊN chụp lúc GỬI yêu cầu sinh ra nó — giữ trong `WeakMap`
 * theo chính đối tượng, không thêm trường nào vào dữ liệu. Ba lối vào bộ đệm (đo bằng grep toàn `src`, bỏ test), cả ba đóng
 * dấu:
 *  1. `queryFn` của `useAuth` — dấu chụp TRƯỚC khi gửi (`stampSessionUser`);
 *  2. `useAdminUpdateUser` (`hooks/useAdminUsers.ts`) ghi thẳng bản người dùng vừa sửa khi đó là chính mình — dấu chụp lúc
 *     gửi (`onMutate`);
 *  3. `initialData` do máy chủ dựng sẵn (Bảng điều khiển, Hồ sơ) — dấu chụp ở lần vẽ đầu (`stampInitialSessionUser`), CHỈ khi
 *     chứng minh được bản ấy thuộc lần đăng nhập hiện tại (lượt 5, T5 — xem hàm).
 * React Query chia sẻ cấu trúc (`replaceEqualDeep`) nên đối tượng thật sự nằm trong bộ đệm có thể là bản CŨ (nội dung bằng
 * nhau) hoặc một bản ghép MỚI — `shareStampedSessionUser` (làm `structuralSharing` của truy vấn) giữ NGUYÊN cách chia sẻ mặc
 * định và chuyển dấu của bản vừa tới sang đúng đối tượng sẽ nằm trong bộ đệm. Mọi lần ghi bộ đệm của truy vấn — kết quả
 * `queryFn` lẫn `setQueryData` — đều đi qua hàm này (`replaceData` của `@tanstack/query-core` 5.90, với tuỳ chọn của truy
 * vấn mà observer của `useAuth` đặt).
 *
 * Cổng (`isSessionUserCurrent`): chỉ chép khi dấu còn là phiên hiện tại — CÙNG phép so với mọi chỗ khác
 * (`isStaleSessionStamp`, như T5 lượt 4 ở `updateProfileMutation`). KHÔNG có dấu ⇒ KHÔNG chép (fail-closed): một lối vào bộ
 * đệm mới mà quên đóng dấu chỉ làm store chậm đồng bộ, không bao giờ chép dữ liệu của một phiên đã qua.
 *
 * `WeakMap` nằm trên `window` như các cờ phiên khác (sống qua HMR). Không có `window` (máy chủ dựng trang) ⇒ không đóng dấu,
 * cổng trả `false` — hiệu ứng đồng bộ không chạy ở máy chủ.
 */
import { replaceEqualDeep } from "@tanstack/react-query";

import { captureSessionStamp, isStaleSessionStamp, type SessionStamp } from "@/lib/api/session-flags";

const SESSION_USER_STAMPS_KEY = "__qlts_session_user_stamps";
const EXAMINED_INITIAL_USERS_KEY = "__qlts_examined_initial_users";

function sessionUserStamps(): WeakMap<object, SessionStamp> | null {
  if (typeof window === "undefined") return null;
  const host = window as unknown as Record<string, unknown>;
  const existing = host[SESSION_USER_STAMPS_KEY];
  if (existing instanceof WeakMap) return existing as WeakMap<object, SessionStamp>;
  const created = new WeakMap<object, SessionStamp>();
  host[SESSION_USER_STAMPS_KEY] = created;
  return created;
}

/** Các bản dựng sẵn đã qua lần vẽ đầu (đóng dấu hay không) — lần vẽ sau không xét lại. Trên `window` như WeakMap ở trên. */
function examinedInitialUsers(): WeakSet<object> | null {
  if (typeof window === "undefined") return null;
  const host = window as unknown as Record<string, unknown>;
  const existing = host[EXAMINED_INITIAL_USERS_KEY];
  if (existing instanceof WeakSet) return existing as WeakSet<object>;
  const created = new WeakSet<object>();
  host[EXAMINED_INITIAL_USERS_KEY] = created;
  return created;
}

function isObject(value: unknown): value is object {
  return typeof value === "object" && value !== null;
}

/** Ghi dấu phiên lúc GỬI cho bản người dùng sắp vào bộ đệm `/users/me`. Trả lại chính bản ấy. */
export function stampSessionUser<T>(user: T, sentStamp: SessionStamp): T {
  if (isObject(user)) sessionUserStamps()?.set(user, sentStamp);
  return user;
}

/**
 * `initialData` do máy chủ dựng sẵn — xét MỘT lần, ở lần vẽ đầu. Lần vẽ sau KHÔNG xét lại / làm mới dấu — làm mới là biến
 * bản của phiên đã qua thành "hiện hành" trở lại.
 *
 * Lượt 5 (T5 — owner 12-12-2026): "Dữ liệu hồ sơ do máy chủ lấy cho A chỉ được ghi vào auth-storage khi còn chứng minh được
 * nó thuộc phiên hiện tại. Ca cần bắt là B đăng nhập trước lần render đầu tiên của dữ liệu A." Lượt 4b đóng dấu phiên của
 * LÚC VẼ ĐẦU — nhưng máy chủ lấy bản này TRƯỚC đó (lúc nhận request trang, bằng cookie lúc ấy); tab khác đăng nhập B trong
 * quãng giữa thì dấu lúc vẽ mang kỷ nguyên B ⇒ bản của A được coi là hiện hành ⇒ effect đồng bộ chép A đè B trong
 * `auth-storage`. Tab không biết lúc máy chủ lấy bản này, nên phép chứng minh đi theo DANH TÍNH: kỷ nguyên đăng nhập dùng
 * chung (lần đăng nhập GẦN NHẤT ở mọi tab) phải biết được, có, và mang ĐÚNG `id` của bản dựng sẵn. Không chứng minh được (B
 * là người khác; kỷ nguyên không biết / mất / không mang người dùng; bản không có `id` số) ⇒ KHÔNG đóng dấu ⇒ không bao giờ
 * chép (fail-closed: store chỉ chậm đồng bộ tới lần `/users/me` kế tiếp do chính trình duyệt gửi, có dấu lúc gửi).
 *
 * Giới hạn (ghi nhận): B là CÙNG tài khoản với A ⇒ phép này không tách được hai phiên. Hệ quả chỉ là ghi một bản người dùng
 * của cùng tài khoản — `User` không mang trường riêng của phiên (vd lần đăng nhập cuối), nên nội dung là bản ghi của cùng một
 * người tại gần cùng lúc.
 */
export function stampInitialSessionUser(user: unknown): void {
  const stamps = sessionUserStamps();
  const examined = examinedInitialUsers();
  if (!stamps || !examined || !isObject(user) || stamps.has(user) || examined.has(user)) return;
  examined.add(user);
  const stamp = captureSessionStamp();
  if (initialUserBelongsToLatestLogin(user, stamp)) stamps.set(user, stamp);
}

/** T5 (lượt 5): kỷ nguyên đăng nhập trong `stamp` biết được, có, và mang đúng `id` của bản dựng sẵn. */
function initialUserBelongsToLatestLogin(user: object, stamp: SessionStamp): boolean {
  const id = (user as { id?: unknown }).id;
  return stamp.epoch.known && stamp.epoch.epoch !== null && typeof id === "number" && stamp.epoch.userId === id;
}

/**
 * `structuralSharing` của truy vấn `/users/me`: chia sẻ cấu trúc như mặc định (`replaceEqualDeep`), rồi đặt dấu của bản VỪA
 * TỚI lên đối tượng sẽ nằm trong bộ đệm (bản cũ khi nội dung bằng nhau, bản ghép mới khi khác). Bản vừa tới không có dấu ⇒
 * không đặt gì (bản ghép mới vì thế không có dấu ⇒ cổng không chép nó).
 */
export function shareStampedSessionUser(oldData: unknown, newData: unknown): unknown {
  const shared = replaceEqualDeep(oldData, newData);
  const stamps = sessionUserStamps();
  const stamp = stamps && isObject(newData) ? stamps.get(newData) : undefined;
  if (stamps && stamp && isObject(shared)) stamps.set(shared, stamp);
  return shared;
}

/** Bản người dùng trong bộ đệm có được chép vào store (`auth-storage`) không: CÓ dấu, và dấu còn là phiên hiện tại. */
export function isSessionUserCurrent(user: unknown): boolean {
  const stamp = isObject(user) ? sessionUserStamps()?.get(user) : undefined;
  return stamp !== undefined && !isStaleSessionStamp(stamp);
}
