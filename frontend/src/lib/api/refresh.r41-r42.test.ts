// src/lib/api/refresh.r41-r42.test.ts
/**
 * Gói C R41 + R42 (owner 28-11-2026; Codex lần 5 Z2, E1, E2) — lõi refresh.
 *
 * - Z2: đọc kỷ nguyên LỖI (`localStorage.getItem` ném) = "không biết" ⇒ lệnh
 *   cấm và bằng chứng VẪN GIỮ (coi như cùng kỷ nguyên), không bao giờ coi là
 *   "phiên khác".
 * - E1: follower của phiên MỚI không chờ / đọc kết quả của attempt phiên CŨ.
 * - E2: refresh không mở trong lúc có khoá đăng nhập; refresh về SAU khi kỷ
 *   nguyên đổi ⇒ kiểm danh tính `/users/me`, lệch ⇒ đăng xuất hẳn.
 *
 * Refresh + nhật ký + khoá THẬT trên IndexedDB giả (`fake-indexeddb`), Web
 * Locks giả của `test-harness`. Mạng: spy `axios.post` / `axios.get` (không có
 * XHR thật ⇒ `window.location` giả không cắt được request nào). Mỗi ca vi
 * phạm MỘT bất biến.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import axios from "axios";

import { acquireRefreshLock, LEASE_TTL_MS } from "./refresh-coordination/lock";
import { acquireLoginHold } from "./refresh-coordination/login-hold";
import { selectJournalStore } from "./refresh-coordination/storage";
import {
  installFakeIdb,
  installWebLocks,
  removeWebLocks,
} from "./refresh-coordination/test-harness";
import type { ResultKind } from "./refresh-coordination/types";
import {
  isApiLoggedOut,
  markAuthenticatedSession,
  readLoginEpoch,
  setApiLoggedOut,
  writeNewLoginEpoch,
} from "./session-flags";
import { refreshAccessToken, RefreshAbortedError } from "./refresh";

function setCsrf(value: string) {
  document.cookie = `csrf_token=${value}; path=/`;
}

function xoaCsrf() {
  document.cookie = "csrf_token=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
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

/** `localStorage.getItem` ném — storage bị chặn giữa chừng. */
function chanDocStorage() {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new DOMException("blocked", "SecurityError");
  });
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

describe("R41 / Z2 — đọc kỷ nguyên LỖI ⇒ không biết ⇒ giữ lệnh cấm", () => {
  it("🔴 `ambiguous` mang kỷ nguyên E, cookie không đổi, `getItem` ném ⇒ VẪN cấm, KHÔNG POST", async () => {
    const T0 = Date.now();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(T0);
    await attemptDaXong("gen-cu", "ambiguous", T0);
    vi.setSystemTime(T0 + LEASE_TTL_MS + 1_000);
    chanDocStorage();
    const post = postThanhCong();

    await expect(refreshAccessToken()).rejects.toBeTruthy();
    expect(post).not.toHaveBeenCalled();
  });

  it("bằng chứng `success` tươi (tab khác vừa rotate) + `getItem` ném ⇒ vẫn là bằng chứng, KHÔNG POST", async () => {
    const T0 = Date.now();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(T0);
    await attemptDaXong("gen-cu", "success", T0);
    setCsrf("gen-tab-khac-rotate");
    vi.setSystemTime(T0 + 1_000);
    chanDocStorage();
    const post = postThanhCong();

    await expect(refreshAccessToken()).resolves.toBeUndefined();
    expect(post).not.toHaveBeenCalled();
  });

  it("giành khoá lúc kỷ nguyên KHÔNG BIẾT ⇒ bản ghi KHÔNG đóng dấu (áp cho mọi kỷ nguyên)", async () => {
    chanDocStorage();
    const a = await acquireRefreshLock("gen-cu");
    if (a.status !== "acquired") throw new Error("không giành được khoá");
    await a.handle.release();
    vi.restoreAllMocks();

    const store = await selectJournalStore();
    const record = await store!.read();
    expect(record).not.toBeNull();
    expect("loginEpoch" in record!).toBe(false);
  });
});

describe("R42 / E1 — follower phiên MỚI không chờ attempt phiên CŨ", () => {
  it("🔴 Web Locks: tab khác (phiên cũ) đang giữ khoá ⇒ bỏ ngay, KHÔNG đọc kết quả của nó", async () => {
    installWebLocks();
    xoaCsrf(); // không có csrf ⇒ supersede không chạm mutex, đi thẳng tới giành khoá
    const store = await selectJournalStore();
    const now = Date.now();
    const leaderCu = {
      attemptId: "a-cu",
      owner: "o-cu",
      phase: "in-flight" as const,
      generationBefore: null,
      loginEpoch: "ky-nguyen-cu",
      until: now + LEASE_TTL_MS,
      updatedAt: now,
    };
    await store!.write(leaderCu);
    let thaKhoa!: () => void;
    void navigator.locks.request(
      "qlts-refresh-coordination",
      () => new Promise<void>((r) => (thaKhoa = r)),
    );
    const post = postThanhCong();

    const ketQua = refreshAccessToken().then(
      () => "XONG",
      (e) => e,
    );
    // Leader cũ ghi `success` sau ~50 ms: follower đọc nó là đã nhận kết quả
    // của phiên CŨ.
    setTimeout(() => {
      void store!.write({ ...leaderCu, resultKind: "success" as const, updatedAt: Date.now() });
    }, 50);

    const r = await ketQua;
    thaKhoa();
    expect(r).toBeInstanceOf(RefreshAbortedError);
    expect(post).not.toHaveBeenCalled();
  });
});

describe("R42 / E2 — refresh và khoá đăng nhập", () => {
  it("🔴 có khoá đăng nhập trên một bản ghi vốn cho POST (`success` quá tuổi) ⇒ KHÔNG POST trong lúc đăng nhập", async () => {
    const store = await selectJournalStore();
    const now = Date.now();
    await store!.write({
      attemptId: "a-cu",
      owner: "o-cu",
      phase: "in-flight",
      generationBefore: "gen-cu",
      loginEpoch: readLoginEpoch(),
      resultKind: "success",
      until: now - 40_000,
      updatedAt: now - 60_000,
    });
    setCsrf("gen-moi");
    const held = await acquireLoginHold();
    if (held.status !== "held") throw new Error("không giành được khoá đăng nhập");
    const post = postThanhCong();

    const ketQua = refreshAccessToken().then(
      () => "XONG",
      (e) => e,
    );
    await new Promise((r) => setTimeout(r, 300));
    await held.hold.release();

    expect(await ketQua).toBeInstanceOf(RefreshAbortedError);
    expect(post).not.toHaveBeenCalled();
  });

  it("🔴 refresh về SAU một lần đăng nhập người KHÁC, cookie là của người cũ ⇒ đăng xuất hẳn (force_login)", async () => {
    vi.spyOn(axios, "post").mockImplementation(async () => {
      dangNhap(2); // tab khác đăng nhập người 2 trong lúc POST bay
      setCsrf("gen-rotate-cua-nguoi-1");
      return {} as never;
    });
    vi.spyOn(axios, "get").mockResolvedValue({ data: { id: 1 } } as never);

    await expect(refreshAccessToken()).rejects.toBeInstanceOf(RefreshAbortedError);
    expect(locationGia.href).toContain("force_login=true");
    expect(locationGia.href).toContain("reason=session_mismatch");
    expect(isApiLoggedOut()).toBe(true);
  });

  it("refresh về SAU đăng nhập, `/users/me` KHỚP người mới ⇒ không đăng xuất, kết quả cũ bị bỏ", async () => {
    vi.spyOn(axios, "post").mockImplementation(async () => {
      dangNhap(2);
      setCsrf("gen-sau");
      return {} as never;
    });
    vi.spyOn(axios, "get").mockResolvedValue({ data: { id: 2 } } as never);

    await expect(refreshAccessToken()).rejects.toBeInstanceOf(RefreshAbortedError);
    expect(locationGia.href).toBe("");
    expect(isApiLoggedOut()).toBe(false);
  });
});
