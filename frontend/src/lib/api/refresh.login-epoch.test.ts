// src/lib/api/refresh.login-epoch.test.ts
/**
 * Gói C R38 (owner 27-11-2026) — bản ghi nhật ký refresh của PHIÊN TRƯỚC không
 * được làm bằng chứng (hay lệnh cấm) cho phiên hiện tại.
 *
 * Kịch bản: một lần refresh của phiên cũ để lại kết quả trong nhật ký DÙNG
 * CHUNG giữa tab; rồi đăng nhập lại (ở bất kỳ tab nào). `csrf_token` đổi vì
 * đăng nhập, và nhánh "generation đã đổi + bản ghi còn tươi" của `refresh.ts`
 * từng coi đó là "một tab vừa rotate xong" ⇒ lần refresh của phiên MỚI trả về
 * "xong" mà không POST.
 *
 * Ràng buộc chọn: "kỷ nguyên đăng nhập" (`readLoginEpoch`) — mã ngẫu nhiên trong
 * `localStorage`, đổi ở mỗi lần đăng nhập thành công, mọi tab đọc cùng giá trị.
 * KHÔNG dùng bộ đếm thế hệ của từng tab (`getAuthGeneration`): tab A ở 7, tab B
 * ở 2 — so chúng trong bản ghi dùng chung là vô nghĩa.
 *
 * Lớp dọn nhật ký lúc `login-success` vẫn còn; các ca dưới đây CỐ Ý không gọi
 * nó (mô phỏng lần dọn hỏng / một lối đăng nhập quên gọi) để đo riêng lớp R38.
 *
 * Chỉ giả lập `Date` (cùng lý do với `refresh.proof-freshness.test.ts`).
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import axios from "axios";

import { acquireRefreshLock, LEASE_TTL_MS } from "./refresh-coordination/lock";
import { selectJournalStore } from "./refresh-coordination/storage";
import { installFakeIdb, removeWebLocks } from "./refresh-coordination/test-harness";
import type { ResultKind } from "./refresh-coordination/types";
import {
  markAuthenticatedSession,
  readLoginEpoch,
  setApiLoggedOut,
  writeNewLoginEpoch,
} from "./session-flags";
import { refreshAccessToken } from "./refresh";

const T0 = 1_800_000_000_000;

function setCsrf(value: string) {
  document.cookie = `csrf_token=${value}; path=/`;
}

/** Một attempt đã chạy xong và để lại bản ghi — qua ĐÚNG đường thật của khoá. */
async function attemptDaXong(
  generationBefore: string,
  resultKind: ResultKind,
  extra: Record<string, unknown> = {},
) {
  const a = await acquireRefreshLock(generationBefore, T0);
  if (a.status !== "acquired") throw new Error("không dựng được nhật ký");
  await a.handle.update({ phase: "in-flight" });
  await a.handle.update({ resultKind, ...extra });
  await a.handle.release();
}

/**
 * Một lần đăng nhập xong: kỷ nguyên mới (R41: ghi ở `commit` của khoá đăng
 * nhập — ở đây gọi thẳng hàm ghi) + mở phiên trong tab.
 */
let nguoiDung = 0;
function dangNhapMoi() {
  writeNewLoginEpoch(++nguoiDung);
  markAuthenticatedSession();
}

function postThanhCong() {
  return vi.spyOn(axios, "post").mockImplementation(async () => {
    setCsrf("gen-sau-rotate");
    return {} as never;
  });
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(T0);
  window.localStorage.clear();
  installFakeIdb();
  removeWebLocks();
  setApiLoggedOut(false);
  // Phiên CŨ: một lần đăng nhập đã đặt kỷ nguyên.
  dangNhapMoi();
  setCsrf("gen-cu");
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  setApiLoggedOut(false);
});

describe("R38 — kết quả của phiên TRƯỚC không làm bằng chứng", () => {
  it("🔴 kịch bản chính: kết quả refresh phiên cũ còn tươi, ĐĂNG NHẬP LẠI ⇒ refresh của phiên mới PHẢI POST", async () => {
    // Phiên cũ refresh xong (bản ghi `success`, generationBefore = csrf cũ).
    await attemptDaXong("gen-cu", "success");

    // Đăng nhập lại (ở tab khác hoặc tab này): csrf mới + kỷ nguyên mới.
    // Cố ý KHÔNG gọi noteSessionTransition("login-success").
    setCsrf("gen-dang-nhap");
    dangNhapMoi();

    // Vẫn trong cửa sổ "bằng chứng tươi" (30 s).
    vi.setSystemTime(T0 + 1_000);
    const post = postThanhCong();

    await expect(refreshAccessToken()).resolves.toBeUndefined();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("kết quả `terminal` của phiên cũ + đăng nhập lại ⇒ phiên mới POST, không nhận lệnh cấm cũ", async () => {
    await attemptDaXong("gen-cu", "terminal", { status: 401 });

    setCsrf("gen-dang-nhap");
    dangNhapMoi();
    vi.setSystemTime(T0 + 1_000);
    const post = postThanhCong();

    await expect(refreshAccessToken()).resolves.toBeUndefined();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("cổng giành khoá: `success` tươi CÙNG csrf nhưng KHÁC kỷ nguyên ⇒ không chặn, POST", async () => {
    await attemptDaXong("gen-cu", "success");

    // Đăng nhập lại mà csrf đọc được không đổi (supersede giữ bản ghi) — chỉ
    // kỷ nguyên phân biệt được.
    dangNhapMoi();
    vi.setSystemTime(T0 + LEASE_TTL_MS + 1_000);
    const post = postThanhCong();

    await expect(refreshAccessToken()).resolves.toBeUndefined();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("cổng giành khoá: `ambiguous` của phiên cũ (vốn cấm vĩnh viễn) ⇒ phiên mới KHÔNG bị cấm", async () => {
    await attemptDaXong("gen-cu", "ambiguous");

    dangNhapMoi();
    vi.setSystemTime(T0 + LEASE_TTL_MS + 1_000);
    const post = postThanhCong();

    await expect(refreshAccessToken()).resolves.toBeUndefined();
    expect(post).toHaveBeenCalledTimes(1);
  });
});

describe("R38 — CÙNG kỷ nguyên ⇒ bảo đảm cũ giữ nguyên", () => {
  it("tab khác vừa rotate xong (csrf đổi, CÙNG kỷ nguyên) ⇒ KHÔNG POST", async () => {
    await attemptDaXong("gen-cu", "success");
    setCsrf("gen-tab-khac-rotate");
    vi.setSystemTime(T0 + 1_000);
    const post = postThanhCong();

    await expect(refreshAccessToken()).resolves.toBeUndefined();
    expect(post).not.toHaveBeenCalled();
  });

  it("`ambiguous` CÙNG kỷ nguyên ⇒ VẪN cấm (không nới lệnh cấm trong một phiên)", async () => {
    await attemptDaXong("gen-cu", "ambiguous");
    vi.setSystemTime(T0 + LEASE_TTL_MS + 1_000);
    const post = postThanhCong();

    await expect(refreshAccessToken()).rejects.toBeTruthy();
    expect(post).not.toHaveBeenCalled();
  });

  it("bản ghi của mã CŨ (không có `loginEpoch`) ⇒ xử lý như trước R38", async () => {
    const store = await selectJournalStore();
    await store!.write({
      attemptId: "a-cu",
      owner: "o-cu",
      phase: "in-flight",
      generationBefore: "gen-cu",
      resultKind: "success",
      until: T0 + LEASE_TTL_MS,
      updatedAt: T0,
    });
    setCsrf("gen-dang-nhap");
    dangNhapMoi();
    vi.setSystemTime(T0 + 1_000);
    const post = postThanhCong();

    await expect(refreshAccessToken()).resolves.toBeUndefined();
    expect(post).not.toHaveBeenCalled();
  });
});

describe("R38 — đóng dấu bản ghi", () => {
  it("giành khoá ⇒ bản ghi mang kỷ nguyên hiện tại; patch KHÔNG sửa được nó", async () => {
    const a = await acquireRefreshLock("gen-cu", T0);
    if (a.status !== "acquired") throw new Error("không giành được khoá");

    const sau = await a.handle.update({ phase: "in-flight", loginEpoch: "gia-mao" });
    await a.handle.release();

    expect(readLoginEpoch()).not.toBeNull();
    expect(sau.loginEpoch).toBe(readLoginEpoch());
  });

  it("mỗi lần đăng nhập thành công ⇒ kỷ nguyên MỚI", () => {
    const a = readLoginEpoch();
    dangNhapMoi();
    const b = readLoginEpoch();

    expect(a).not.toBeNull();
    expect(b).not.toBeNull();
    expect(b).not.toBe(a);
  });
});
