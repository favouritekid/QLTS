// src/lib/api/refresh-coordination/login-hold.test.ts
/**
 * Gói C R42 (Codex E2) + quy tắc thứ tự kỷ nguyên của R41 (Codex Z2) — KHOÁ
 * ĐĂNG NHẬP dùng chung giữa tab.
 *
 * - Đăng nhập CHỜ refresh đang bay xong rồi mới gửi — ở CẢ HAI nhánh khoá
 *   (Web Locks; chỉ IndexedDB). Ghi nhận hai lớp ở nhánh Web Locks: Web Lock
 *   mà leader giữ suốt lúc POST, và phép xét "lease còn hạn chưa có kết quả".
 * - Hai lần đăng nhập đồng thời: tuần tự; callback về muộn của lần trước KHÔNG
 *   ghi đè kỷ nguyên của lần sau.
 * - Chờ có giới hạn: hết giờ ⇒ fail-closed (không gửi).
 *
 * Đường thật: `performLoginExchange` → `acquireLoginHold` → nhật ký THẬT trên
 * IndexedDB giả; refresh THẬT (`refreshAccessToken`) với `axios.post` bị spy.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import axios from "axios";

import { acquireRefreshLock } from "./lock";
import { acquireLoginHold, LOGIN_HOLD_TTL_MS } from "./login-hold";
import { installFakeIdb, installWebLocks, removeWebLocks } from "./test-harness";
import {
  markAuthenticatedSession,
  readLoginEpochState,
  setApiLoggedOut,
  writeNewLoginEpoch,
} from "../session-flags";
import { refreshAccessToken } from "../refresh";
import { performLoginExchange } from "@/lib/auth/login-exchange";
import type { LoginResponse } from "@/types/api.types";

function setCsrf(value: string) {
  document.cookie = `csrf_token=${value}; path=/`;
}

/** Một POST mà test tự quyết lúc nào trả về. */
function treo<T>() {
  let tra!: (value: T) => void;
  const promise = new Promise<T>((r) => (tra = r));
  return { promise, tra };
}

function phanHoiDangNhap(userId: number): LoginResponse {
  return { user: { id: userId, username: `u${userId}`, role: "officer" } } as unknown as LoginResponse;
}

const cho = (ms: number) => new Promise((r) => setTimeout(r, ms));

beforeEach(() => {
  window.localStorage.clear();
  installFakeIdb();
  removeWebLocks();
  setApiLoggedOut(false);
  writeNewLoginEpoch(1);
  markAuthenticatedSession();
  setCsrf("gen-cu");
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: { pathname: "/login", search: "", href: "" },
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  setApiLoggedOut(false);
});

/** Refresh đang bay: leader đã POST, phản hồi chưa về. */
async function refreshDangBay() {
  const post = treo<unknown>();
  const spy = vi.spyOn(axios, "post").mockImplementation(() => post.promise as never);
  const refresh = refreshAccessToken().catch((e) => e);
  await vi.waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
  return {
    async xong() {
      setCsrf("gen-sau-rotate");
      post.tra({});
      await refresh;
    },
  };
}

describe("R42 / E2 — đăng nhập chờ refresh đang bay", () => {
  it.each([
    ["Web Locks", () => installWebLocks()],
    ["chỉ IndexedDB", () => removeWebLocks()],
  ])("🔴 %s: POST đăng nhập chỉ được gửi SAU khi refresh đang bay đã xong", async (_ten, caiKhoa) => {
    caiKhoa();
    const refresh = await refreshDangBay();
    const send = vi.fn(async () => phanHoiDangNhap(1));

    const login = performLoginExchange(send, { fetchMe: async () => ({ id: 1 }) });
    await cho(400);
    const guiTruocKhiRefreshXong = send.mock.calls.length;

    await refresh.xong();
    await login;

    expect(guiTruocKhiRefreshXong).toBe(0);
    expect(send).toHaveBeenCalledTimes(1);
  });

  it("refresh đang bay QUÁ giới hạn chờ ⇒ fail-closed: không giành được khoá (không gửi đăng nhập)", async () => {
    const a = await acquireRefreshLock("gen-cu");
    if (a.status !== "acquired") throw new Error("không dựng được lease");

    const held = await acquireLoginHold({ waitMs: 400 });

    expect(held.status).toBe("timeout");
    await a.handle.release();
  });
});

describe("R41 / Z2 — hai lần đăng nhập đồng thời", () => {
  it("lần thứ hai CHỜ lần thứ nhất xong; kỷ nguyên cuối là của lần gửi SAU", async () => {
    const p1 = treo<LoginResponse>();
    const p2 = treo<LoginResponse>();
    const send1 = vi.fn(() => p1.promise);
    const send2 = vi.fn(() => p2.promise);

    const l1 = performLoginExchange(send1, { fetchMe: async () => ({ id: 1 }) });
    await vi.waitFor(() => expect(send1).toHaveBeenCalled());
    const l2 = performLoginExchange(send2, { fetchMe: async () => ({ id: 2 }) });
    await cho(400);
    expect(send2).not.toHaveBeenCalled();

    p1.tra(phanHoiDangNhap(1));
    await l1;
    await vi.waitFor(() => expect(send2).toHaveBeenCalled());
    p2.tra(phanHoiDangNhap(2));
    await l2;

    const ep = readLoginEpochState();
    expect(ep.known && ep.userId).toBe(2);
  });

  it("🔴 callback về MUỘN của lần đăng nhập trước (khoá đã hết hạn, lần sau đã commit) ⇒ KHÔNG ghi đè kỷ nguyên", async () => {
    const T0 = Date.now();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(T0);
    const h1 = await acquireLoginHold();
    if (h1.status !== "held") throw new Error("lần 1 không giành được khoá");

    vi.setSystemTime(T0 + LOGIN_HOLD_TTL_MS + 1);
    const h2 = await acquireLoginHold();
    if (h2.status !== "held") throw new Error("lần 2 không giành được khoá");
    // R48: `commit` trả kèm mã kỷ nguyên vừa ghi.
    expect((await h2.hold.commit(2)).status).toBe("committed");
    const sauLan2 = readLoginEpochState();

    const tre = await h1.hold.commit(1);

    expect(tre).toEqual({ status: "lost" });
    expect(readLoginEpochState()).toEqual(sauLan2);
  });
});
