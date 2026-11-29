// @vitest-environment jsdom
/**
 * Gói C R27 — lối thoát DÙNG CHUNG `leaveForReauth()` (interceptor + `useAuth`).
 *
 * Ba bất biến, mỗi ca một bất biến:
 *  1. đích là `/login?reauth=true&reason=session_expired&redirect=<trang>` —
 *     KHÔNG `force_login`;
 *  2. dọn state client (cờ chặn request + store) TRƯỚC khi điều hướng;
 *  3. chỉ MỘT lần: lần sau, hoặc khi tab đã đăng xuất, trả `false`, không làm gì.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";

import { leaveForReauth } from "./reauth-after-session-loss";
import { isApiLoggedOut, setApiLoggedOut } from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";

beforeEach(() => {
  setApiLoggedOut(false);
  useAuthStore.setState({
    user: { id: 25, username: "officer1" } as never,
    isAuthenticated: true,
  });
  // `location` THẬT của jsdom (không thay object): helper chỉ ĐỌC đường dẫn,
  // còn điều hướng đi qua `navigate` truyền vào.
  window.history.replaceState({}, "", "/admissions/611?tab=hoc-phi");
});

afterEach(() => {
  setApiLoggedOut(false);
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

describe("leaveForReauth", () => {
  it("điều hướng tới /login?reauth=true kèm return-url, KHÔNG force_login; dọn state trước đó", () => {
    const thayDoi: Array<{ url: string; daChan: boolean; user: unknown }> = [];
    const navigate = vi.fn((url: string) => {
      thayDoi.push({ url, daChan: isApiLoggedOut(), user: useAuthStore.getState().user });
    });

    expect(leaveForReauth(navigate)).toBe(true);

    expect(thayDoi).toEqual([
      {
        url: "/login?reauth=true&reason=session_expired&redirect=%2Fadmissions%2F611%3Ftab%3Dhoc-phi",
        daChan: true,
        user: null,
      },
    ]);
  });

  it("gọi lần hai (nhiều request cùng hỏng) ⇒ false, không điều hướng nữa", () => {
    const navigate = vi.fn();

    expect(leaveForReauth(navigate)).toBe(true);
    expect(leaveForReauth(navigate)).toBe(false);
    expect(leaveForReauth(navigate)).toBe(false);

    expect(navigate).toHaveBeenCalledTimes(1);
  });

  it("tab đã/đang đăng xuất (cờ bật sẵn) ⇒ false, không dọn, không điều hướng", () => {
    setApiLoggedOut(true);
    const navigate = vi.fn();

    expect(leaveForReauth(navigate)).toBe(false);

    expect(navigate).not.toHaveBeenCalled();
    expect(useAuthStore.getState().user).not.toBeNull();
  });
});
