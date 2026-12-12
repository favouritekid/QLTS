// src/lib/auth/session-check-path.ts
/**
 * Gói socket việc 1 lượt 5 (owner chốt 12-12-2026, "Chọn 1 — để máy chủ kiểm cookie"): ĐÍCH DUY NHẤT của mọi lần hẹn giờ
 * đăng xuất trễ phải rời trang (`lib/auth/delayed-force-login.ts`: lối socket `force_logout_*` / `user_deactivated` và
 * nhánh `relogin` của hai màn hình "Bảo mật tài khoản").
 *
 * Owner: "Khi hẹn giờ cần rời trang, tab tải toàn trang tới một route được bảo vệ có gọi /users/me ở phía máy chủ. Như vậy,
 * lệnh thu hồi của A dù đến muộn cũng không còn quyền tự xoá cookie đang thuộc B." Hẹn giờ KHÔNG còn tự đi
 * `/login?force_login=true` (lối proxy xoá cookie) và KHÔNG còn tải `/` (route công khai, chuyển sang `/tuyen-sinh` — không
 * ai hỏi máy chủ phiên còn sống không). Máy chủ quyết:
 *  - cookie còn hiệu lực (vd của B vừa đăng nhập ở tab khác) ⇒ trang dựng bình thường, phiên được giữ;
 *  - cookie đã bị thu hồi (A), kể cả khi access token CÒN HẠN ⇒ `/users/me` 401 ⇒ `serverFetch` chuyển sang
 *    `/session-refresh?…&source=server_401` ⇒ refresh 401 (terminal) ⇒ lối xoá cookie HIỆN CÓ của trang ấy
 *    (`/login?force_login=true`, chỉ khi máy chủ vừa chứng minh phiên đã chết);
 *  - lỗi mạng / 5xx ⇒ `serverFetch` ném ⇒ màn lỗi của route có nút thử lại (`profile/error.tsx`); không xoá gì.
 *
 * Vì sao `/profile` (bằng chứng ở mã, cùng lượt 5):
 *  - `proxy.ts`: KHÔNG nằm trong `EXACT_PUBLIC_ROUTES` (chỉ `/`) hay `PUBLIC_ROUTE_PREFIXES`, không thuộc khu quản trị /
 *    tài chính, không thuộc `ROLE_ONLY_ROUTES` ⇒ đi qua các bước kiểm token, và token còn hạn thì tới STEP 6 (`next()` kèm
 *    `x-qlts-pathname` để `serverFetch` biết quay lại đâu);
 *  - `app/(dashboard)/profile/page.tsx`: thành phần máy chủ gọi `serverApi.users.getCurrentUser()` ⇒ `GET /api/users/me`
 *    bằng cookie của chính request, `cache: 'no-store'` + `cookies()` ⇒ dựng động ở MỌI lần tải;
 *  - `lib/auth/home-path.ts` (`FALLBACK_HOME_PATH`): mọi người đã đăng nhập đều vào được trang tài khoản — không vai nào bị
 *    proxy rẽ khỏi nó (khác `/dashboard`, nơi proxy rẽ mọi vai không phải Admin).
 * Layout `(dashboard)` là thành phần CLIENT, không hỏi máy chủ gì — route nào trong nhóm ấy cũng chỉ kiểm phiên khi CHÍNH
 * trang của nó gọi `/users/me` ở máy chủ.
 *
 * Phép đo ràng hằng này với hai điều trên: `lib/auth/session-check-path.wiring.test.ts` (proxy THẬT, trang THẬT tìm theo
 * đường dẫn của hằng — đổi hằng sang một route không kiểm phiên thì ca đỏ).
 */
export const SESSION_CHECK_PATH = "/settings";
