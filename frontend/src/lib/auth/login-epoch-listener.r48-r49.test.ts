// src/lib/auth/login-epoch-listener.r48-r49.test.ts
/**
 * Gói C R48 (Codex lần 6 Q2 + F5) và R49 (Codex Q4 NỢ) — listener sự kiện
 * `storage` của kỷ nguyên đăng nhập và lớp che màn hình.
 *
 * - R48: kỷ nguyên MẤT (`localStorage.clear()` ⇒ `key === null`; `removeItem`
 *   ⇒ `newValue === null`) KHÔNG phải một lần đăng nhập ⇒ tab KHÔNG sang thế
 *   hệ phiên mới (sang thế hệ = bỏ im lặng mọi việc đang chờ của phiên đang
 *   sống).
 * - R49: tab quyết định rời người đang hiển thị (listener "người khác", hoặc
 *   lệch danh tính) ⇒ lớp che ĐỤC đã có TRƯỚC lúc gán `location.href`.
 *
 * "Trước lúc điều hướng" đo bằng setter của `location.href` giả: ghi lại lớp
 * che có mặt hay chưa ĐÚNG lúc gán.
 */
import { describe, it, expect, beforeEach, afterEach } from "vitest";

import { getAuthGeneration, LOGIN_EPOCH_KEY, setApiLoggedOut } from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";
import type { User } from "@/types/api.types";

import { handleLoginEpochStorageEvent } from "./login-epoch-listener";
import { hardLogoutSessionMismatch } from "./session-identity";
import { coverScreenForSessionSwitch, SESSION_SWITCH_COVER_ATTR } from "./session-switch-cover";

const coLopChe = () =>
  document.documentElement.querySelector(`[${SESSION_SWITCH_COVER_ATTR}]`) !== null;

/** `location` giả: nhớ lớp che có mặt hay chưa ĐÚNG lúc gán `href`. */
function locationDoLucDieuHuong() {
  const ghi: { href: string; coLopCheLucGan: boolean | null } = { href: "", coLopCheLucGan: null };
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: {
      pathname: "/leads",
      search: "",
      get href() {
        return ghi.href;
      },
      set href(value: string) {
        ghi.coLopCheLucGan = coLopChe();
        ghi.href = value;
      },
    },
  });
  return ghi;
}

function goLopChe() {
  document.documentElement
    .querySelectorAll(`[${SESSION_SWITCH_COVER_ATTR}]`)
    .forEach((n) => n.remove());
  document.body.style.visibility = "";
  document.body.removeAttribute("aria-hidden");
  document.body.removeAttribute("inert");
}

beforeEach(() => {
  setApiLoggedOut(false);
  goLopChe();
  window.localStorage.clear();
  useAuthStore.setState({ user: { id: 1 } as User, isAuthenticated: true });
});

afterEach(() => {
  setApiLoggedOut(false);
  goLopChe();
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

describe("R48 / Q2 + F5 — kỷ nguyên MẤT không phải đăng nhập", () => {
  it("🔴 tab khác gọi `localStorage.clear()` (key null) ⇒ KHÔNG sang thế hệ phiên mới", () => {
    locationDoLucDieuHuong();
    window.localStorage.setItem(LOGIN_EPOCH_KEY, JSON.stringify({ e: "E1", u: 1 }));
    const truoc = getAuthGeneration();

    window.localStorage.clear();
    handleLoginEpochStorageEvent(new StorageEvent("storage", { key: null }));

    expect(getAuthGeneration()).toBe(truoc);
  });

  it("tab khác `removeItem` khoá kỷ nguyên (newValue null) ⇒ KHÔNG sang thế hệ phiên mới", () => {
    locationDoLucDieuHuong();
    const truoc = getAuthGeneration();

    handleLoginEpochStorageEvent(
      new StorageEvent("storage", {
        key: LOGIN_EPOCH_KEY,
        oldValue: JSON.stringify({ e: "E1", u: 1 }),
        newValue: null,
      }),
    );

    expect(getAuthGeneration()).toBe(truoc);
  });
});

describe("R49 / Q4 — che màn hình TRƯỚC khi điều hướng", () => {
  it("🔴 tab khác đăng nhập NGƯỜI KHÁC ⇒ lớp che đã có lúc gán `location.href`", () => {
    const ghi = locationDoLucDieuHuong();

    handleLoginEpochStorageEvent(
      new StorageEvent("storage", {
        key: LOGIN_EPOCH_KEY,
        oldValue: JSON.stringify({ e: "cu", u: 1 }),
        newValue: JSON.stringify({ e: "moi", u: 2 }),
      }),
    );

    expect(ghi.coLopCheLucGan).toBe(true);
  });

  it("lệch danh tính (`hardLogoutSessionMismatch`) ⇒ lớp che đã có lúc gán `location.href`", () => {
    const ghi = locationDoLucDieuHuong();

    hardLogoutSessionMismatch();

    expect(ghi.coLopCheLucGan).toBe(true);
  });

  it("lớp che: cố định, kín khung nhìn, nền ĐỤC; cây giao diện bị ẩn", () => {
    coverScreenForSessionSwitch();

    const lop = document.documentElement.querySelector<HTMLElement>(
      `[${SESSION_SWITCH_COVER_ATTR}]`,
    )!;
    expect({
      position: lop.style.position,
      top: lop.style.top,
      right: lop.style.right,
      bottom: lop.style.bottom,
      left: lop.style.left,
      opacity: lop.style.opacity,
      nenCoMau: !["", "transparent"].includes(lop.style.backgroundColor),
      bodyAn: document.body.style.visibility,
    }).toEqual({
      position: "fixed",
      top: "0px",
      right: "0px",
      bottom: "0px",
      left: "0px",
      opacity: "1",
      nenCoMau: true,
      bodyAn: "hidden",
    });
  });
});
