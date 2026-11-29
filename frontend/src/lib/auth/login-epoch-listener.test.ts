// src/lib/auth/login-epoch-listener.test.ts
/**
 * Gói C R41 (Codex Z1) — tab này phản ứng khi TAB KHÁC đăng nhập (sự kiện
 * `storage` trên `qlts_login_epoch`): việc đang chờ của phiên trước bị bỏ (thế
 * hệ mới); lần đăng nhập mới là người KHÁC người tab này đang hiển thị ⇒ chặn
 * request + tải lại về `/`, KHÔNG `force_login` (cookie mới là hợp lệ).
 */
import { describe, it, expect, beforeEach, afterEach } from "vitest";

import {
  getAuthGeneration,
  isApiLoggedOut,
  LOGIN_EPOCH_KEY,
  setApiLoggedOut,
} from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";
import type { User } from "@/types/api.types";

import { handleLoginEpochStorageEvent, installLoginEpochListener } from "./login-epoch-listener";

const locationGia = { pathname: "/leads", search: "", href: "" };

function suKien(newUserId: number, key: string = LOGIN_EPOCH_KEY) {
  return new StorageEvent("storage", {
    key,
    oldValue: JSON.stringify({ e: "cu", u: 1 }),
    newValue: JSON.stringify({ e: "moi", u: newUserId }),
  });
}

beforeEach(() => {
  setApiLoggedOut(false);
  locationGia.href = "";
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: locationGia,
  });
  useAuthStore.setState({ user: { id: 1 } as User, isAuthenticated: true });
});

afterEach(() => {
  setApiLoggedOut(false);
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

describe("R41 — sự kiện storage của kỷ nguyên đăng nhập", () => {
  it("tab khác đăng nhập CÙNG người ⇒ sang thế hệ mới, không chặn request, không điều hướng", () => {
    const truoc = getAuthGeneration();

    handleLoginEpochStorageEvent(suKien(1));

    expect(getAuthGeneration()).toBe(truoc + 1);
    expect(isApiLoggedOut()).toBe(false);
    expect(locationGia.href).toBe("");
  });

  it("tab khác đăng nhập NGƯỜI KHÁC ⇒ chặn request + tải lại về `/` (không force_login)", () => {
    handleLoginEpochStorageEvent(suKien(2));

    expect(isApiLoggedOut()).toBe(true);
    expect(locationGia.href).toBe("/");
  });

  it("khoá storage KHÁC ⇒ không làm gì", () => {
    const truoc = getAuthGeneration();

    handleLoginEpochStorageEvent(suKien(2, "qlts_last_refresh_at"));

    expect(getAuthGeneration()).toBe(truoc);
    expect(locationGia.href).toBe("");
  });

  it("listener được cài trên `window` (wiring)", () => {
    const truoc = getAuthGeneration();
    const go = installLoginEpochListener();
    try {
      window.dispatchEvent(suKien(1));
    } finally {
      go();
    }
    expect(getAuthGeneration()).toBe(truoc + 1);
  });
});
