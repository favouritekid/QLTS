// @vitest-environment jsdom
/**
 * Gói C R33 — THẾ HỆ phiên: một nguồn (`session-flags`), tăng ở ĐÚNG hai lối:
 * dọn phiên (`clearClientAuthState`) và đăng nhập thành công
 * (`markAuthenticatedSession`). Mọi chốt "phản hồi của phiên cũ ⇒ bỏ qua"
 * (chuỗi kiểm phiên, interceptor) đều dựa vào việc số này đổi.
 */
import { describe, it, expect, beforeEach } from "vitest";

import {
  bumpAuthGeneration,
  getAuthGeneration,
  isApiLoggedOut,
  markAuthenticatedSession,
  setApiLoggedOut,
} from "./session-flags";
import { clearClientAuthState } from "@/lib/auth/clear-client-auth-state";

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
