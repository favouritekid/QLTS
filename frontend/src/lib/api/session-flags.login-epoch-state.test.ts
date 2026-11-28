// src/lib/api/session-flags.login-epoch-state.test.ts
/**
 * Gói C R41 (Codex Z2) — đọc kỷ nguyên đăng nhập có BA trạng thái: có giá trị,
 * chưa có, KHÔNG BIẾT. "Không biết" (storage ném / rác) không bao giờ được coi
 * là "phiên khác" — một nguồn: `epochProvesOtherSession`.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";

import {
  epochProvesOtherSession,
  LOGIN_EPOCH_KEY,
  readLoginEpochState,
  writeNewLoginEpoch,
} from "./session-flags";

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("readLoginEpochState", () => {
  it("chưa có ⇒ biết, kỷ nguyên null", () => {
    expect(readLoginEpochState()).toEqual({ known: true, epoch: null, userId: null });
  });

  it("đã ghi ⇒ biết, kèm id người dùng", () => {
    const id = writeNewLoginEpoch(25);
    expect(readLoginEpochState()).toEqual({ known: true, epoch: id, userId: 25 });
  });

  it("`getItem` ném ⇒ KHÔNG BIẾT (không phải null)", () => {
    writeNewLoginEpoch(25);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    expect(readLoginEpochState()).toEqual({ known: false });
  });

  it("giá trị rác ⇒ KHÔNG BIẾT", () => {
    window.localStorage.setItem(LOGIN_EPOCH_KEY, "{khong-phai-json");
    expect(readLoginEpochState()).toEqual({ known: false });
  });
});

describe("epochProvesOtherSession", () => {
  it.each<[string, string | null | undefined, Parameters<typeof epochProvesOtherSession>[1], boolean]>([
    ["khác kỷ nguyên đã biết", "E1", { known: true, epoch: "E2", userId: 1 }, true],
    ["cùng kỷ nguyên", "E1", { known: true, epoch: "E1", userId: 1 }, false],
    ["hiện tại KHÔNG BIẾT", "E1", { known: false }, false],
    ["bản ghi mã cũ (không dấu)", undefined, { known: true, epoch: "E2", userId: 1 }, false],
    // R48 / Codex Q2: kỷ nguyên MẤT (clear / removeItem) ≠ bằng chứng phiên khác.
    ["hiện tại MẤT kỷ nguyên (null) mà bản ghi mang E1", "E1", { known: true, epoch: null, userId: null }, false],
    // …nhưng một lần đăng nhập ghi kỷ nguyên MỚI thì là bằng chứng, kể cả với bản ghi đóng dấu null.
    ["bản ghi đóng dấu null, sau đó đăng nhập ghi E2", null, { known: true, epoch: "E2", userId: 2 }, true],
  ])("%s", (_ten, ghi, hienTai, ketQua) => {
    expect(epochProvesOtherSession(ghi, hienTai)).toBe(ketQua);
  });
});
