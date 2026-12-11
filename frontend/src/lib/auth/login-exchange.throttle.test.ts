// @vitest-environment jsdom
/**
 * Gói socket sau đăng nhập (11-12-2026), kế hoạch bản 3 — PHẦN A.
 *
 * Đăng nhập xong (danh tính `/users/me` đã KHỚP) ⇒ ghi mốc throttle của hook làm
 * mới chủ động. Không có mốc, hook mount trên dashboard POST `/auth/refresh`
 * ngay lập tức — đổi cookie đúng lúc socket đang bắt tay bằng cookie lúc đăng
 * nhập ⇒ máy chủ từ chối socket.
 *
 * Lối nào KHÔNG mở phiên thì KHÔNG ghi: còn chờ MFA, khoá đăng nhập đã mất
 * (`hold-lost`), phiên đổi trong lúc hỏi `/users/me` (`session-changed`), danh
 * tính lệch (`mismatch`), không kiểm được danh tính (`unknown`).
 *
 * Đường thật: `performLoginExchange` → khoá đăng nhập + nhật ký THẬT trên
 * IndexedDB giả. Chỉ `writeThrottleAt` bị bọc spy (vẫn chạy bản thật) — đếm số
 * lần GỌI, vì hai lối `mismatch` / `unknown` dọn mốc ngay sau đó
 * (`clearClientAuthState`): nhìn `localStorage` sẽ không thấy một lần ghi sai.
 *
 * Mỗi ca canh MỘT bất biến.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";

vi.mock("@/lib/api/session-flags", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/api/session-flags")>();
  return { ...actual, writeThrottleAt: vi.fn(actual.writeThrottleAt) };
});

const refreshAccessToken = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/refresh", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/api/refresh")>();
  return { ...actual, refreshAccessToken: () => refreshAccessToken() };
});

import {
  bumpAuthGeneration,
  markAuthenticatedSession,
  readThrottleAt,
  setApiLoggedOut,
  writeNewLoginEpoch,
  writeThrottleAt,
} from "@/lib/api/session-flags";
import { installFakeIdb, removeWebLocks } from "@/lib/api/refresh-coordination/test-harness";
import { selectJournalStore } from "@/lib/api/refresh-coordination/storage";
import { LoginBlockedError, performLoginExchange } from "./login-exchange";
import { useProactiveTokenRefresh } from "@/hooks/useProactiveTokenRefresh";
import type { LoginResponse } from "@/types/api.types";

const KHOA_MOC = "qlts_last_refresh_at";

function phanHoiDangNhap(userId: number): LoginResponse {
  return { user: { id: userId, username: `u${userId}`, role: "officer" } } as unknown as LoginResponse;
}

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
}

const cho = (ms = 20) => new Promise((r) => setTimeout(r, ms));

/** Lý do chặn của một lần đăng nhập (ném gì khác ⇒ test đỏ đúng chỗ). */
async function lyDoChan(p: Promise<unknown>): Promise<string> {
  const loi = await p.then(
    () => null,
    (e: unknown) => e,
  );
  expect(loi, "đăng nhập phải bị chặn").toBeInstanceOf(LoginBlockedError);
  return (loi as LoginBlockedError).reason;
}

beforeEach(() => {
  window.localStorage.clear();
  installFakeIdb();
  removeWebLocks();
  setApiLoggedOut(false);
  writeNewLoginEpoch(1);
  markAuthenticatedSession();
  setVisibility("visible");
  refreshAccessToken.mockResolvedValue(undefined);
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: { pathname: "/login", search: "", href: "", assign: vi.fn(), replace: vi.fn() },
  });
});

afterEach(() => {
  setVisibility("visible");
  setApiLoggedOut(false);
});

describe("Phần A — đăng nhập khớp danh tính ⇒ ghi mốc throttle", () => {
  it("T1: danh tính KHỚP ⇒ ghi mốc đúng MỘT lần, mốc ≈ bây giờ", async () => {
    const truoc = Date.now();

    await performLoginExchange(async () => phanHoiDangNhap(7), {
      fetchMe: async () => ({ id: 7 }),
    });

    expect(writeThrottleAt).toHaveBeenCalledTimes(1);
    const moc = readThrottleAt();
    expect(moc).not.toBeNull();
    expect(moc!).toBeGreaterThanOrEqual(truoc);
    expect(moc!).toBeLessThanOrEqual(Date.now());
  });
});

describe("Phần A — lối KHÔNG mở phiên ⇒ KHÔNG ghi mốc", () => {
  it("T2: mới qua bước mật khẩu, còn chờ MFA ⇒ 0 lần ghi", async () => {
    const ketQua = await performLoginExchange(
      async () => ({ mfa_required: true, mfa_token: "mfa-tam" }) as unknown as LoginResponse,
      { fetchMe: async () => ({ id: 7 }) },
    );

    expect(ketQua.mfa_required).toBe(true);
    expect(writeThrottleAt).not.toHaveBeenCalled();
  });

  it("T3: phiên đổi trong lúc hỏi /users/me (session-changed) ⇒ 0 lần ghi", async () => {
    const lyDo = lyDoChan(
      performLoginExchange(async () => phanHoiDangNhap(7), {
        fetchMe: async () => {
          bumpAuthGeneration();
          return { id: 7 };
        },
      }),
    );

    expect(await lyDo).toBe("session-changed");
    expect(writeThrottleAt).not.toHaveBeenCalled();
  });

  it("T3b: danh tính LỆCH (mismatch) ⇒ 0 lần ghi", async () => {
    const lyDo = lyDoChan(
      performLoginExchange(async () => phanHoiDangNhap(7), {
        fetchMe: async () => ({ id: 99 }),
      }),
    );

    expect(await lyDo).toBe("identity-mismatch");
    expect(writeThrottleAt).not.toHaveBeenCalled();
  });

  it("T3c: không kiểm được danh tính (unknown) ⇒ 0 lần ghi", async () => {
    const lyDo = lyDoChan(
      performLoginExchange(async () => phanHoiDangNhap(7), {
        fetchMe: async () => {
          throw new Error("mạng chập");
        },
      }),
    );

    expect(await lyDo).toBe("identity-unknown");
    expect(writeThrottleAt).not.toHaveBeenCalled();
  });

  it("T4: khoá đăng nhập đã mất trong lúc gửi (hold-lost) ⇒ 0 lần ghi", async () => {
    const lyDo = lyDoChan(
      performLoginExchange(
        async () => {
          // Nhật ký bị dọn giữa chừng ⇒ khoá của lần đăng nhập này không còn.
          const store = await selectJournalStore();
          await store!.clear();
          return phanHoiDangNhap(7);
        },
        { fetchMe: async () => ({ id: 7 }) },
      ),
    );

    expect(await lyDo).toBe("hold-lost");
    expect(writeThrottleAt).not.toHaveBeenCalled();
  });
});

describe("Phần A — tác dụng thật lên hook làm mới chủ động", () => {
  it("T5: đăng nhập xong rồi hook THẬT mount (tab visible, bật) ⇒ KHÔNG POST refresh", async () => {
    await performLoginExchange(async () => phanHoiDangNhap(7), {
      fetchMe: async () => ({ id: 7 }),
    });

    renderHook(() => useProactiveTokenRefresh(true));
    await cho();

    expect(refreshAccessToken).not.toHaveBeenCalled();
  });

  it("T5 (đối chứng): KHÔNG có mốc ⇒ hook THẬT mount POST refresh đúng MỘT lần", async () => {
    expect(window.localStorage.getItem(KHOA_MOC)).toBeNull();

    renderHook(() => useProactiveTokenRefresh(true));

    await waitFor(() => expect(refreshAccessToken).toHaveBeenCalledTimes(1));
  });
});
