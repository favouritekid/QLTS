// src/lib/api/refresh.r48-epoch-loss.test.ts
/**
 * Gói C R48 (owner 28-11-2026; Codex lần 6 Q2 + F5, Q1 phần refresh) — lõi
 * refresh.
 *
 * - Q2: kỷ nguyên MẤT (`localStorage.removeItem` / `clear()`; đọc ra `{known:
 *   true, epoch: null}`) KHÔNG phải bằng chứng đã có lần đăng nhập khác: lệnh
 *   cấm `ambiguous` mang kỷ nguyên E vẫn giữ, việc đang chờ của tab không bị
 *   coi là "của phiên cũ". Chỉ một kỷ nguyên MỚI do lần đăng nhập ghi ra mới là
 *   bằng chứng (`epochProvesOtherSession`).
 * - Q1 (CLAUDE.md §6): kiểm danh tính sau refresh về muộn cũng phải kiểm lại
 *   dấu phiên sau `await /users/me` — lại có lần đăng nhập khác trong lúc chờ
 *   ⇒ không đăng xuất.
 *
 * Refresh + nhật ký + khoá THẬT trên IndexedDB giả; mạng: spy `axios.post` /
 * `axios.get`. Mỗi ca vi phạm MỘT bất biến.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import axios from "axios";

import { acquireRefreshLock, LEASE_TTL_MS } from "./refresh-coordination/lock";
import { installFakeIdb, removeWebLocks } from "./refresh-coordination/test-harness";
import type { ResultKind } from "./refresh-coordination/types";
import {
  captureSessionStamp,
  isStaleSessionStamp,
  LOGIN_EPOCH_KEY,
  markAuthenticatedSession,
  setApiLoggedOut,
  writeNewLoginEpoch,
} from "./session-flags";
import { refreshAccessToken, RefreshAbortedError } from "./refresh";

function setCsrf(value: string) {
  document.cookie = `csrf_token=${value}; path=/`;
}

function dangNhap(userId: number) {
  writeNewLoginEpoch(userId);
  markAuthenticatedSession();
}

/** Một attempt đã chạy xong và để lại bản ghi — qua ĐÚNG đường thật của khoá. */
async function attemptDaXong(generationBefore: string, resultKind: ResultKind, now = Date.now()) {
  const a = await acquireRefreshLock(generationBefore, now);
  if (a.status !== "acquired") throw new Error("không dựng được nhật ký");
  await a.handle.update({ phase: "in-flight" });
  await a.handle.update({ resultKind });
  await a.handle.release();
}

function postThanhCong() {
  return vi.spyOn(axios, "post").mockImplementation(async () => {
    setCsrf("gen-sau-rotate");
    return {} as never;
  });
}

const locationGia = { pathname: "/leads", search: "", href: "" };

beforeEach(() => {
  window.localStorage.clear();
  installFakeIdb();
  removeWebLocks();
  setApiLoggedOut(false);
  dangNhap(1);
  setCsrf("gen-cu");
  locationGia.href = "";
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: locationGia,
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  setApiLoggedOut(false);
});

describe("R48 / Q2 — kỷ nguyên MẤT không phải bằng chứng phiên khác", () => {
  it.each([
    ["`removeItem` khoá kỷ nguyên", () => window.localStorage.removeItem(LOGIN_EPOCH_KEY)],
    ["`localStorage.clear()`", () => window.localStorage.clear()],
  ])(
    "🔴 `ambiguous` mang kỷ nguyên E (IndexedDB), cookie không đổi, %s ⇒ VẪN cấm, KHÔNG POST",
    async (_ten, matKyNguyen) => {
      const T0 = Date.now();
      vi.useFakeTimers({ toFake: ["Date"] });
      vi.setSystemTime(T0);
      await attemptDaXong("gen-cu", "ambiguous", T0);
      vi.setSystemTime(T0 + LEASE_TTL_MS + 1_000);
      matKyNguyen();
      const post = postThanhCong();

      await expect(refreshAccessToken()).rejects.toBeTruthy();
      expect(post).not.toHaveBeenCalled();
    },
  );

  it("🔴 dấu phiên của việc đang chờ KHÔNG thành 'của phiên cũ' khi kỷ nguyên bị xoá", () => {
    const dau = captureSessionStamp();

    window.localStorage.removeItem(LOGIN_EPOCH_KEY);

    expect(isStaleSessionStamp(dau)).toBe(false);
  });
});

describe("R48 / Q1 (§6) — kiểm danh tính sau refresh về muộn", () => {
  it("🔴 trong lúc hỏi `/users/me` lại có một lần đăng nhập KHÁC ⇒ KHÔNG đăng xuất (không force_login)", async () => {
    vi.spyOn(axios, "post").mockImplementation(async () => {
      dangNhap(2); // đăng nhập người 2 trong lúc POST refresh bay ⇒ refresh "về muộn"
      setCsrf("gen-sau");
      return {} as never;
    });
    vi.spyOn(axios, "get").mockImplementation(async () => {
      writeNewLoginEpoch(3); // tab khác đăng nhập người 3 trong lúc chờ
      return { data: { id: 1 } } as never;
    });

    await expect(refreshAccessToken()).rejects.toBeInstanceOf(RefreshAbortedError);
    expect(locationGia.href).toBe("");
  });
});
