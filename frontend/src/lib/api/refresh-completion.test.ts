// @vitest-environment jsdom
/**
 * Gói socket sau đăng nhập (11-12-2026), kế hoạch bản 3 — B3, ca R1–R7.
 *
 * Tín hiệu "làm mới hoàn tất" (`refresh-completion.ts`) là thứ DUY NHẤT cấp
 * thêm lượt thử bắt tay cho socket bị máy chủ từ chối. Nó chỉ được phát ở MỘT
 * chỗ: cuối `runAsLeader`, sau mọi cổng — tức chỉ khi CHÍNH tab này đã POST,
 * có bằng chứng token mới, đã ghi kết quả bền vào nhật ký, và kỷ nguyên đăng
 * nhập không đổi giữa chừng.
 *
 * Đường thật: `refreshAccessToken` + nhật ký + khoá THẬT trên IndexedDB giả.
 * Mạng: spy `axios.post` / `axios.get`. Người nghe: `subscribeRefreshCompleted`
 * THẬT. Mỗi ca canh MỘT bất biến; điều kiện tiền đề (đã POST hay chưa, mốc
 * throttle đã ghi hay chưa) được khẳng định riêng để ca không xanh vì đi nhầm
 * đường.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import axios from "axios";

import { acquireRefreshLock, LEASE_TTL_MS } from "./refresh-coordination/lock";
import {
  installFakeIdb,
  installWebLocks,
  removeWebLocks,
} from "./refresh-coordination/test-harness";
import type { ResultKind } from "./refresh-coordination/types";
import {
  markAuthenticatedSession,
  readLoginEpoch,
  readThrottleAt,
  setApiLoggedOut,
  writeNewLoginEpoch,
} from "./session-flags";
import { refreshAccessToken, RefreshAbortedError } from "./refresh";
import {
  REFRESH_COMPLETED_KEY,
  subscribeRefreshCompleted,
  type RefreshCompletion,
} from "./refresh-completion";
import { performLoginExchange } from "@/lib/auth/login-exchange";
import type { LoginResponse } from "@/types/api.types";

function setCsrf(value: string) {
  document.cookie = `csrf_token=${value}; path=/`;
}

function dangNhap(userId: number) {
  writeNewLoginEpoch(userId);
  markAuthenticatedSession();
}

/** POST thành công: server rotate xong và cookie mang thế hệ mới. */
function postThanhCong() {
  return vi.spyOn(axios, "post").mockImplementation(async () => {
    setCsrf("gen-sau-rotate");
    return {} as never;
  });
}

/** Tab khác đã chạy xong một attempt — qua ĐÚNG đường thật của khoá. */
async function tabKhacKetThucVoi(resultKind: ResultKind, now: number) {
  const a = await acquireRefreshLock("gen-cu", now);
  if (a.status !== "acquired") throw new Error("không dựng được nhật ký của tab khác");
  await a.handle.update({ phase: "in-flight" });
  await a.handle.update({ resultKind });
  await a.handle.release();
}

/**
 * Lần ghi `put` thứ `nth` trở đi của IndexedDB giả HỎNG. Chặn ở prototype vì
 * `selectJournalStore()` dựng store mới mỗi lần (khuôn của
 * `refresh.outcome-matrix.test.ts`).
 */
async function failPutFrom(nth: number) {
  // prettier-ignore
  // @ts-expect-error — package có `.d.ts` cho đường dẫn này nhưng `exports` không phơi ra
  const { default: FDBObjectStore } = await import("fake-indexeddb/lib/FDBObjectStore");
  let calls = 0;
  const realPut = FDBObjectStore.prototype.put;
  vi.spyOn(FDBObjectStore.prototype, "put").mockImplementation(function (
    this: unknown,
    ...args: unknown[]
  ) {
    calls += 1;
    if (calls >= nth) throw new Error("ghi hỏng");
    return (realPut as (...a: unknown[]) => unknown).apply(this, args);
  } as never);
}

let daNhan: RefreshCompletion[] = [];
let goNguoiNghe: (() => void) | null = null;
const locationGia = { pathname: "/leads", search: "", href: "", assign: vi.fn(), replace: vi.fn() };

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
  daNhan = [];
  goNguoiNghe = subscribeRefreshCompleted((c) => daNhan.push(c));
});

afterEach(() => {
  goNguoiNghe?.();
  goNguoiNghe = null;
  vi.useRealTimers();
  vi.restoreAllMocks();
  setApiLoggedOut(false);
});

describe("B3 — chỗ phát DUY NHẤT: cuối runAsLeader, sau mọi cổng", () => {
  it("R1: tab này POST thành công (leader) ⇒ phát ĐÚNG MỘT thông báo, mang kỷ nguyên hiện tại", async () => {
    const post = postThanhCong();

    await refreshAccessToken();

    expect(post).toHaveBeenCalledTimes(1);
    expect(daNhan).toHaveLength(1);
    expect(daNhan[0].local).toBe(true);
    expect(daNhan[0].epoch).toBe(readLoginEpoch());
    // Tab khác nhận qua `storage` của đúng khoá này, cùng `id`.
    const raw = window.localStorage.getItem(REFRESH_COMPLETED_KEY);
    expect(raw).not.toBeNull();
    expect(JSON.parse(raw!).i).toBe(daNhan[0].id);
  });

  it("R2: POST thành công, mốc throttle ĐÃ ghi, rồi ghi kết quả nhật ký HỎNG (write-failed) ⇒ 0 thông báo", async () => {
    installWebLocks();
    const post = postThanhCong();
    // put #1 = acquire, #2 = in-flight, #3 = ghi kết quả ⇒ hỏng đúng ở #3.
    await failPutFrom(3);

    const loi = await refreshAccessToken().then(
      () => null,
      (e: unknown) => e,
    );

    expect(post).toHaveBeenCalledTimes(1);
    expect((loi as { outcome?: unknown } | null)?.outcome).toEqual({
      kind: "ambiguous",
      reason: "write-failed",
    });
    // Tiền đề: lần làm mới đã đi QUA chỗ ghi mốc throttle (bằng chứng token mới).
    expect(readThrottleAt()).not.toBeNull();
    expect(daNhan).toHaveLength(0);
  });

  it("R3: kỷ nguyên đăng nhập ĐỔI trong lúc POST bay (RefreshAbortedError) ⇒ 0 thông báo", async () => {
    const post = vi.spyOn(axios, "post").mockImplementation(async () => {
      dangNhap(2); // tab khác đăng nhập trong lúc POST bay
      setCsrf("gen-sau");
      return {} as never;
    });
    vi.spyOn(axios, "get").mockResolvedValue({ data: { id: 2 } } as never);

    await expect(refreshAccessToken()).rejects.toBeInstanceOf(RefreshAbortedError);

    expect(post).toHaveBeenCalledTimes(1);
    expect(daNhan).toHaveLength(0);
  });

  it("R4: tab khác VỪA làm mới xong (nhánh `cleared` còn tươi) ⇒ tab này không POST, 0 thông báo", async () => {
    await tabKhacKetThucVoi("success", Date.now());
    // Cookie dùng chung: tab kia rotate xong thì tab này cũng thấy thế hệ mới.
    setCsrf("gen-moi-cua-tab-khac");
    const post = postThanhCong();

    await expect(refreshAccessToken()).resolves.toBeUndefined();

    expect(post).not.toHaveBeenCalled();
    expect(daNhan).toHaveLength(0);
  });

  it("R5: nhật ký còn bản ghi `success` TƯƠI, lease đã hết (nhánh `blocked`/result) ⇒ không POST, 0 thông báo", async () => {
    const T0 = 1_800_000_000_000;
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(T0);
    await tabKhacKetThucVoi("success", T0);
    // csrf KHÔNG đổi ⇒ không `cleared`; lease (20 s) hết, bằng chứng (30 s) còn.
    vi.setSystemTime(T0 + LEASE_TTL_MS + 1_000);
    const post = postThanhCong();

    await expect(refreshAccessToken()).resolves.toBeUndefined();

    expect(post).not.toHaveBeenCalled();
    expect(daNhan).toHaveLength(0);
  });

  it("R6: tab khác đang giữ lease và vừa ghi `success` (followOtherTab) ⇒ không POST, 0 thông báo", async () => {
    const T0 = 1_800_000_000_000;
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(T0);
    await tabKhacKetThucVoi("success", T0);
    vi.setSystemTime(T0 + 1_000);
    const post = postThanhCong();

    await expect(refreshAccessToken()).resolves.toBeUndefined();

    expect(post).not.toHaveBeenCalled();
    expect(daNhan).toHaveLength(0);
  });

  it("R7: đăng nhập thành công (Phần A ghi mốc throttle) ⇒ 0 thông báo", async () => {
    const phanHoi = { user: { id: 1, username: "u1", role: "officer" } } as unknown as LoginResponse;

    await performLoginExchange(async () => phanHoi, { fetchMe: async () => ({ id: 1 }) });

    // Tiền đề: Phần A đã ghi mốc — mốc ấy KHÔNG phải tín hiệu hoàn tất.
    expect(readThrottleAt()).not.toBeNull();
    expect(daNhan).toHaveLength(0);
  });
});
