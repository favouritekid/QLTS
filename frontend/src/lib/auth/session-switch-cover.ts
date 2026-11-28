// src/lib/auth/session-switch-cover.ts
/**
 * Che màn hình NGAY lúc tab quyết định rời phiên đang hiển thị (gói C R49,
 * owner 28-11-2026, Codex Q4 NỢ).
 *
 * Gán `window.location.href` không thay trang ngay: trang cũ còn hiện tới khi
 * trang mới vẽ xong. Trong khoảng đó, dữ liệu của người đang hiển thị (người
 * CŨ) vẫn nằm trên màn hình — trong khi cookie đã là của người khác. Hàm này
 * phủ một lớp ĐỤC kín khung nhìn và ẩn cây giao diện TRƯỚC khi điều hướng.
 *
 * Chỉ trình bày: không chữ, không đổi trạng thái phiên, không chặn request (đó
 * là việc của người gọi). Gọi nhiều lần không sinh thêm lớp. Lớp gắn thẳng vào
 * `<html>` (ngoài `<body>`) để ẩn `<body>` không ẩn luôn lớp che, và để React
 * không gỡ nó khi vẽ lại.
 */

export const SESSION_SWITCH_COVER_ATTR = "data-session-switch-cover";

export function coverScreenForSessionSwitch(): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  if (!root.querySelector(`[${SESSION_SWITCH_COVER_ATTR}]`)) {
    const cover = document.createElement("div");
    cover.setAttribute(SESSION_SWITCH_COVER_ATTR, "");
    cover.setAttribute("aria-hidden", "true");
    const s = cover.style;
    s.position = "fixed";
    s.top = "0px";
    s.right = "0px";
    s.bottom = "0px";
    s.left = "0px";
    s.zIndex = "2147483647";
    // `Canvas`: màu nền hệ thống — luôn ĐỤC, theo sáng / tối của hệ điều hành.
    // Đặt trắng trước làm dự phòng: trình duyệt nào không hiểu `Canvas` thì bỏ
    // qua dòng sau và giữ màu trắng (vẫn đục).
    s.setProperty("color-scheme", "light dark");
    s.backgroundColor = "#ffffff";
    s.backgroundColor = "Canvas";
    s.opacity = "1";
    s.pointerEvents = "auto";
    root.appendChild(cover);
  }
  const body = document.body;
  if (body) {
    body.style.visibility = "hidden";
    body.setAttribute("aria-hidden", "true");
    body.setAttribute("inert", "");
  }
}
