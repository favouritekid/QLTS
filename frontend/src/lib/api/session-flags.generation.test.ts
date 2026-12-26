// @vitest-environment jsdom
/**
 * Gói C R33 — THẾ HỆ phiên: một nguồn (`session-flags`), tăng ở ĐÚNG hai lối:
 * dọn phiên (`clearClientAuthState`) và đăng nhập thành công
 * (`markAuthenticatedSession`). Mọi chốt "phản hồi của phiên cũ ⇒ bỏ qua"
 * (chuỗi kiểm phiên, interceptor) đều dựa vào việc số này đổi.
 */
import { describe, it, expect, beforeEach, vi } from "vitest";

import {
  bumpAuthGeneration,
  getAuthGeneration,
  isApiLoggedOut,
  isLeavingByForce,
  markAuthenticatedSession,
  markLeavingByForce,
  setApiLoggedOut,
  subscribeAuthGeneration,
} from "./session-flags";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";
import { useAuthStore } from "@/lib/stores/auth.store";
import type { User } from "@/types/api.types";

beforeEach(() => {
  setApiLoggedOut(false);
});

describe("thế hệ phiên", () => {
  it("tăng đơn điệu", () => {
    const a = getAuthGeneration();
    const b = bumpAuthGeneration();
    const c = bumpAuthGeneration();

    expect(b).toBe(a + 1);
    expect(c).toBe(b + 1);
    expect(getAuthGeneration()).toBe(c);
  });

  it("clearClientAuthState ⇒ sang thế hệ mới VÀ bật cờ chặn", () => {
    const truoc = getAuthGeneration();

    clearClientAuthState();

    expect(getAuthGeneration()).toBe(truoc + 1);
    expect(isApiLoggedOut()).toBe(true);
  });

  it("markAuthenticatedSession ⇒ sang thế hệ mới VÀ tắt cờ chặn", () => {
    setApiLoggedOut(true);
    const truoc = getAuthGeneration();

    markAuthenticatedSession();

    expect(getAuthGeneration()).toBe(truoc + 1);
    expect(isApiLoggedOut()).toBe(false);
  });
});

/**
 * Q-4 (Codex rà phần chênh lần 3, 12-12-2026): `SocketHandler` nghe thế hệ qua
 * `subscribeAuthGeneration` (`useSyncExternalStore`) để dựng socket MỚI khi phiên
 * đổi mà `isAuthenticated` không đổi.
 */
describe("Q-4 — theo dõi thế hệ phiên", () => {
  it("Q4-sub: mỗi lần sang thế hệ báo đúng MỘT lần, lúc báo đã đọc được số MỚI; gỡ rồi thì không báo nữa", () => {
    const thayLucBao: number[] = [];
    const go = subscribeAuthGeneration(() => {
      thayLucBao.push(getAuthGeneration());
    });
    const truoc = getAuthGeneration();

    bumpAuthGeneration();
    bumpAuthGeneration();
    go();
    bumpAuthGeneration();

    expect(thayLucBao).toEqual([truoc + 1, truoc + 2]);
  });

  it("Q4-sub-loi: một người nghe NÉM LỖI không chặn clearClientAuthState dọn store (phiên đã thu hồi không được nằm lại)", () => {
    useAuthStore.setState({ user: { id: 7 } as User, isAuthenticated: true });
    const loi = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const go = subscribeAuthGeneration(() => {
      throw new Error("người nghe hỏng");
    });
    try {
      clearClientAuthState();
    } finally {
      go();
    }

    expect(useAuthStore.getState().user).toBeNull();
    expect(useAuthStore.getState().isAuthenticated).toBe(false);
    expect(loi).toHaveBeenCalled();
  });
});

describe("cờ chuyển trang bắt buộc", () => {
  it("mọi người nghe của lượt rời trang đều thấy cờ, kể cả người đăng ký sau; ở lại thì cờ tắt", () => {
    vi.useFakeTimers();
    const thay: boolean[] = [];
    const nghe = () => thay.push(isLeavingByForce());
    try {
      markLeavingByForce();
      // Trình duyệt phát sự kiện ở một nhịp sau lúc gọi: cờ phải sống tới đó.
      vi.runAllTimers();
      window.addEventListener("beforeunload", nghe);
      window.dispatchEvent(new Event("beforeunload"));
      expect(thay).toEqual([true]);

      vi.runAllTimers();
      expect(isLeavingByForce()).toBe(false);
      window.dispatchEvent(new Event("beforeunload"));
      expect(thay).toEqual([true, false]);
    } finally {
      window.removeEventListener("beforeunload", nghe);
      vi.useRealTimers();
    }
  });
});
