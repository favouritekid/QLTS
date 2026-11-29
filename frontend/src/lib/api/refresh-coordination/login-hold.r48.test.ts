// src/lib/api/refresh-coordination/login-hold.r48.test.ts
/**
 * Gói C R48 (owner 28-11-2026; Codex lần 6 Q3 + F4, NỢ giới hạn 25 s) — khoá
 * đăng nhập khi kho nhật ký LỖI.
 *
 * - CÓ kho mà lỗi (IndexedDB mở hỏng, Web Locks hỏng) ⇒ KHÔNG gửi POST đăng
 *   nhập: lỗi của tab này không chứng minh mọi tab đều không có refresh đang
 *   bay.
 * - KHÔNG CÓ kho nào theo cấu tạo (không IndexedDB, không Web Locks) ⇒ vẫn
 *   đăng nhập không khoá như trước (refresh ở mọi tab cũng fail-closed).
 * - Giới hạn chờ tính TỪ ĐẦU: bao cả bước chọn kho và nhánh chỉ IndexedDB.
 * - Hết giờ khi giao dịch đặt khoá đã bắt đầu ⇒ khoá đặt muộn được gỡ.
 *
 * Đường thật: `performLoginExchange` / `acquireLoginHold` → nhật ký THẬT trên
 * IndexedDB giả (hoặc IndexedDB / Web Locks hỏng có chủ đích).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";

import { acquireLoginHold } from "./login-hold";
import { selectJournalStore } from "./storage";
import {
  installBrokenWebLocks,
  installFakeIdb,
  installWebLocks,
  removeIdb,
  removeWebLocks,
} from "./test-harness";
import { markAuthenticatedSession, setApiLoggedOut, writeNewLoginEpoch } from "../session-flags";
import { performLoginExchange } from "@/lib/auth/login-exchange";
import type { LoginResponse } from "@/types/api.types";

const cho = (ms: number) => new Promise((r) => setTimeout(r, ms));

function phanHoiDangNhap(userId: number): LoginResponse {
  return { user: { id: userId, username: `u${userId}`, role: "officer" } } as unknown as LoginResponse;
}

function datIndexedDb(value: unknown) {
  Object.defineProperty(globalThis, "indexedDB", { configurable: true, writable: true, value });
}

beforeEach(() => {
  window.localStorage.clear();
  installFakeIdb();
  removeWebLocks();
  setApiLoggedOut(false);
  writeNewLoginEpoch(1);
  markAuthenticatedSession();
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: { pathname: "/login", search: "", href: "" },
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  setApiLoggedOut(false);
});

describe("R48 / Q3 + F4 — kho LỖI ⇒ không gửi đăng nhập", () => {
  it.each([
    [
      "IndexedDB có mà mở hỏng",
      () => {
        datIndexedDb({
          open: () => {
            throw new Error("hỏng tạm");
          },
        });
        removeWebLocks();
      },
    ],
    ["Web Locks có mà hỏng (mutex lỗi)", () => installBrokenWebLocks()],
  ])("🔴 %s ⇒ KHÔNG gửi POST đăng nhập", async (_ten, lamHong) => {
    lamHong();
    const send = vi.fn(async () => phanHoiDangNhap(1));

    await performLoginExchange(send, { fetchMe: async () => ({ id: 1 }) }).catch(() => undefined);

    expect(send).not.toHaveBeenCalled();
  });

  it("trình duyệt KHÔNG CÓ kho nào (không IndexedDB, không Web Locks) ⇒ vẫn đăng nhập (giữ hành vi cũ)", async () => {
    removeIdb();
    removeWebLocks();
    const send = vi.fn(async () => phanHoiDangNhap(1));

    await performLoginExchange(send, { fetchMe: async () => ({ id: 1 }) });

    expect(send).toHaveBeenCalledTimes(1);
  });
});

describe("R48 / NỢ Q3 — giới hạn chờ tính TỪ ĐẦU", () => {
  it("🔴 bước chọn kho treo (`indexedDB.open` không bao giờ trả lời) ⇒ hết giờ ĐÚNG hạn chờ", async () => {
    installWebLocks();
    datIndexedDb({ open: () => ({}) });

    const ketQua = await Promise.race([
      acquireLoginHold({ waitMs: 300 }),
      cho(1_500).then(() => "TREO"),
    ]);

    expect(ketQua).toEqual({ status: "timeout" });
  });

  it("🔴 chỉ IndexedDB: giao dịch đặt khoá treo ⇒ hết giờ ĐÚNG hạn chờ", async () => {
    const store = await selectJournalStore();
    vi.spyOn(Object.getPrototypeOf(store!), "mutate").mockImplementation(
      () => new Promise(() => undefined),
    );

    const ketQua = await Promise.race([
      acquireLoginHold({ waitMs: 300 }),
      cho(1_500).then(() => "TREO"),
    ]);

    expect(ketQua).toEqual({ status: "timeout" });
  });

  it("hết giờ khi giao dịch đặt khoá ĐÃ bắt đầu, khoá đặt muộn ⇒ được gỡ (không chặn tới hết hạn)", async () => {
    const store = await selectJournalStore();
    const proto = Object.getPrototypeOf(store!);
    const goc = proto.mutate as (...args: unknown[]) => Promise<unknown>;
    vi.spyOn(proto, "mutate").mockImplementation(async function (this: unknown, ...args: unknown[]) {
      await cho(600);
      return goc.apply(this, args);
    });
    const ketQua = await acquireLoginHold({ waitMs: 300 });
    if (ketQua.status !== "timeout") throw new Error("ca dựng sai: không hết giờ");

    await cho(2_000);
    vi.restoreAllMocks();
    const banGhi = await store!.read();

    expect(banGhi?.loginHoldId).toBeUndefined();
  });
});
