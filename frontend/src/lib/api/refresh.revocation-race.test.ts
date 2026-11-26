// src/lib/api/refresh.revocation-race.test.ts
/**
 * Gói C R16 / Codex C1 — refresh đã qua guard rồi mới nhận thu hồi.
 *
 * Kịch bản Codex nêu: hook proactive qua guard `isApiLoggedOut()` tại
 * `useProactiveTokenRefresh.ts`, rồi `refreshAccessToken()` ngồi chờ nhật ký /
 * khoá (IndexedDB, Web Locks). Trong lúc đó thu hồi tới và
 * `clearClientAuthState()` bật cờ. Trước bản vá, refresh vẫn đi tiếp tới
 * `axios.post(/auth/refresh)` — một request mang cookie của phiên vừa bị thu
 * hồi, gửi SAU khi trang đã kết luận phải đăng xuất.
 *
 * Ở đây chạy `refresh.ts` THẬT với nhật ký + khoá THẬT (fake IndexedDB), chỉ
 * thay `axios.post` (để đếm POST) và bọc `acquireRefreshLock` / `handle.update`
 * để chèn thu hồi vào ĐÚNG khoảng chờ. Không dùng hook đã mock của
 * `SocketHandler.force-logout.test.tsx`.
 *
 * Bất biến: thu hồi tới ở BẤT KỲ khoảng chờ nào trước POST ⇒ 0 POST, và lần
 * làm mới kế tiếp (sau khi đăng nhập lại / ở trang `/session-refresh`) KHÔNG
 * bị bản ghi bỏ dở chặn lại.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";

import {
  installFakeIdb,
  installWebLocks,
  removeWebLocks,
} from "./refresh-coordination/test-harness";

const post = vi.hoisted(() => vi.fn());

vi.mock("axios", async (importActual) => {
  const actual = await importActual<typeof import("axios")>();
  return {
    ...actual,
    default: { ...actual.default, post, isAxiosError: actual.default.isAxiosError },
  };
});

/**
 * Điểm chèn thu hồi. `null` = không chèn. Bọc hàm THẬT, không thay nó: mọi
 * thứ khác của khoá (ghi nhật ký, Web Lock) vẫn chạy như production.
 */
const chen = vi.hoisted(() => ({
  diem: null as null | "trong-luc-gianh-khoa" | "trong-luc-ghi-in-flight",
}));

vi.mock("./refresh-coordination/lock", async (importActual) => {
  const actual = await importActual<typeof import("./refresh-coordination/lock")>();
  const { setApiLoggedOut } = await import("./session-flags");
  return {
    ...actual,
    acquireRefreshLock: async (...args: Parameters<typeof actual.acquireRefreshLock>) => {
      const result = await actual.acquireRefreshLock(...args);
      if (chen.diem === "trong-luc-gianh-khoa") setApiLoggedOut(true);
      if (result.status !== "acquired" || chen.diem !== "trong-luc-ghi-in-flight") {
        return result;
      }
      const handle = result.handle;
      return {
        ...result,
        handle: {
          ...handle,
          attemptId: handle.attemptId,
          update: async (patch: Parameters<typeof handle.update>[0]) => {
            const next = await handle.update(patch);
            if (patch.phase === "in-flight") setApiLoggedOut(true);
            return next;
          },
          release: () => handle.release(),
          abandon: () => handle.abandon(),
        },
      };
    },
  };
});

import { refreshAccessToken, RefreshAbortedError } from "./refresh";
import { isApiLoggedOut, setApiLoggedOut } from "./session-flags";
import { selectJournalStore } from "./refresh-coordination/storage";
import { useProactiveTokenRefresh } from "@/hooks/useProactiveTokenRefresh";

function setCsrf(value: string) {
  document.cookie = `csrf_token=${value}; path=/`;
}

function postThanhCong() {
  post.mockImplementation(async () => {
    setCsrf(`gen-${post.mock.calls.length}-moi`);
    return { status: 200, data: {} };
  });
}

async function docNhatKy() {
  const store = await selectJournalStore();
  return store ? store.read() : null;
}

beforeEach(() => {
  post.mockReset();
  chen.diem = null;
  setApiLoggedOut(false);
  window.localStorage.clear();
  installFakeIdb();
  setCsrf("gen-cu");
  postThanhCong();
});

afterEach(() => {
  chen.diem = null;
  setApiLoggedOut(false);
});

describe.each([
  ["nhánh lease-IDB (không Web Locks)", () => removeWebLocks()],
  ["nhánh Web Locks", () => installWebLocks()],
])("%s", (_label, setupLocks) => {
  beforeEach(() => setupLocks());

  it("thu hồi tới TRONG LÚC giành khoá ⇒ 0 POST, bỏ bằng RefreshAbortedError", async () => {
    chen.diem = "trong-luc-gianh-khoa";

    await expect(refreshAccessToken()).rejects.toBeInstanceOf(RefreshAbortedError);

    expect(post).not.toHaveBeenCalled();
  });

  it("thu hồi tới TRONG LÚC ghi `in-flight` (await cuối trước POST) ⇒ 0 POST", async () => {
    chen.diem = "trong-luc-ghi-in-flight";

    await expect(refreshAccessToken()).rejects.toBeInstanceOf(RefreshAbortedError);

    expect(post).not.toHaveBeenCalled();
  });

  it.each(["trong-luc-gianh-khoa", "trong-luc-ghi-in-flight"] as const)(
    "bỏ ở %s ⇒ bản ghi KHÔNG chặn lần kế tiếp: hết hạn, không `in-flight`, không kết quả",
    async (diem) => {
      chen.diem = diem;
      await expect(refreshAccessToken()).rejects.toBeInstanceOf(RefreshAbortedError);

      const record = await docNhatKy();
      expect(record).not.toBeNull();
      expect(record!.phase).toBe("acquired");
      expect(record!.resultKind).toBeUndefined();
      expect(record!.until).toBeLessThanOrEqual(Date.now());
    },
  );

  it("sau khi bỏ, lần kế tiếp (đã đăng nhập lại) POST ĐÚNG MỘT lần và thành công", async () => {
    chen.diem = "trong-luc-ghi-in-flight";
    await expect(refreshAccessToken()).rejects.toBeInstanceOf(RefreshAbortedError);

    chen.diem = null;
    setApiLoggedOut(false);

    await expect(refreshAccessToken()).resolves.toBeUndefined();
    expect(post).toHaveBeenCalledTimes(1);
  });
});

describe("không có thu hồi ⇒ không đổi gì", () => {
  beforeEach(() => removeWebLocks());

  it("cờ tắt suốt ⇒ POST đúng một lần", async () => {
    await expect(refreshAccessToken()).resolves.toBeUndefined();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("cờ đã bật từ trước ⇒ 0 POST và KHÔNG đụng nhật ký", async () => {
    setApiLoggedOut(true);

    await expect(refreshAccessToken()).rejects.toBeInstanceOf(RefreshAbortedError);

    expect(post).not.toHaveBeenCalled();
    expect(await docNhatKy()).toBeNull();
  });
});

/**
 * Đúng đường Codex chỉ ra: hook THẬT qua guard của nó, rồi thu hồi tới trong
 * lúc refresh chờ khoá.
 */
describe("qua hook proactive THẬT", () => {
  beforeEach(() => {
    removeWebLocks();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      get: () => "visible",
    });
  });

  it("hook qua guard, thu hồi tới khi refresh đang chờ khoá ⇒ 0 POST, không lỗi lọt ra", async () => {
    chen.diem = "trong-luc-gianh-khoa";

    // Guard của hook chạy khi cờ CÒN tắt — đúng kịch bản.
    expect(isApiLoggedOut()).toBe(false);
    renderHook(() => useProactiveTokenRefresh(true));

    await waitFor(() => expect(isApiLoggedOut()).toBe(true));
    // Cho chuỗi await của refresh chạy hết.
    await new Promise((r) => setTimeout(r, 50));

    expect(post).not.toHaveBeenCalled();
  });
});
