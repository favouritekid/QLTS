// src/lib/auth/login-epoch-listener.test.ts
/**
 * Gói C R41 (Codex Z1) — tab này phản ứng khi TAB KHÁC đăng nhập (sự kiện
 * `storage` trên `qlts_login_epoch`): việc đang chờ của phiên trước bị bỏ (thế
 * hệ mới); lần đăng nhập mới là người KHÁC người tab này đang hiển thị ⇒ chặn
 * request + tải lại.
 *
 * Việc 1 lượt 2 (I16, SW2 / SW16 — đảo CÓ CHỦ ĐÍCH): đích tải lại đổi từ `/` sang `/login?force_login=true` (trang kiểm phiên
 * của lớp đầu web: phiên sống ⇒ đưa về trang chủ theo vai, phiên chết ⇒ trang đăng nhập), và TRƯỚC khi rời trang ghi dấu
 * "người đang hiện" (`sessionStorage.qlts_shown_user`) để tài liệu sau báo "đã chuyển sang tài khoản khác".
 */
import { describe, it, expect, beforeEach, afterEach } from "vitest";

import {
  getAuthGeneration,
  isApiLoggedOut,
  LOGIN_EPOCH_KEY,
  setApiLoggedOut,
  subscribeAuthGeneration,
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

  it("SW2: tab khác đăng nhập NGƯỜI KHÁC ⇒ chặn request + tải lại tới /login?force_login=true (không `/`)", () => {
    handleLoginEpochStorageEvent(suKien(2));

    expect(isApiLoggedOut()).toBe(true);
    expect(locationGia.href).toBe("/login?force_login=true");
  });

  it("SW16: tab khác đăng nhập NGƯỜI KHÁC ⇒ dấu người đang hiện = id người tab này đang hiện (1)", () => {
    window.sessionStorage.clear();

    handleLoginEpochStorageEvent(suKien(2));

    expect(window.sessionStorage.getItem("qlts_shown_user")).toBe("1");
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

/**
 * Q-4 (Codex rà phần chênh lần 3, 12-12-2026): `SocketHandler` nghe thế hệ phiên
 * và dựng socket mới khi cờ chặn request TẮT. Nhánh "người KHÁC" phải bật cờ
 * TRƯỚC khi báo thế hệ mới — người nghe nào (kể cả chạy đồng bộ ngay trong lúc
 * báo) cũng thấy "đừng dựng".
 */
describe("Q-4 — thứ tự: cờ chặn TRƯỚC thế hệ mới", () => {
  it("Q4-tt: tab khác đăng nhập NGƯỜI KHÁC ⇒ lúc người nghe thế hệ được báo, cờ chặn request ĐÃ bật", () => {
    const coLucBao: boolean[] = [];
    const go = subscribeAuthGeneration(() => {
      coLucBao.push(isApiLoggedOut());
    });
    try {
      handleLoginEpochStorageEvent(suKien(2));
    } finally {
      go();
    }

    expect(coLucBao).toEqual([true]);
  });

  it("Q4-tt-dc (đối chứng): tab khác đăng nhập CÙNG người ⇒ người nghe được báo đúng một lần, cờ chặn vẫn tắt", () => {
    const coLucBao: boolean[] = [];
    const go = subscribeAuthGeneration(() => {
      coLucBao.push(isApiLoggedOut());
    });
    try {
      handleLoginEpochStorageEvent(suKien(1));
    } finally {
      go();
    }

    expect(coLucBao).toEqual([false]);
  });
});
