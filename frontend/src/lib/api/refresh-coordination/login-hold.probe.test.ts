// src/lib/api/refresh-coordination/login-hold.probe.test.ts
/**
 * Gói socket việc 1 lượt 4 (T1 — owner 12-12-2026, Codex rà phần chênh lần 8 Q-2): `probeLoginHold` phân biệt khoá HẾT
 * HẠN chưa rõ kết cục với lần đăng nhập đã kết thúc.
 *
 * Kho nhật ký giả (chỉ `read`): mỗi ca đưa đúng MỘT bản ghi, đổi đúng một biến số (còn hạn / hết hạn / không còn dấu khoá).
 * Bản ghi dựng theo đúng hình mà `login-hold.ts` để lại:
 *  - bản ghi GIỮ CHỖ (`attemptId === loginHoldId`, `phase: "acquired"`) khi nhật ký trống lúc giành khoá;
 *  - bản ghi refresh có sẵn được GẮN dấu khoá (giữ nguyên kết quả của nó);
 *  - `release()` gỡ dấu khoá (giữ chỗ ⇒ cả bản ghi thành `null`), `commit()` xoá cả bản ghi.
 */
import { describe, expect, it } from "vitest"

import { probeLoginHold } from "./login-hold"
import type { JournalRecord, JournalStore } from "./types"

const BAY_GIO = Date.now()

function khoGia(record: JournalRecord | null | (() => never)): JournalStore {
  return {
    kind: "localStorage",
    read: async () => (typeof record === "function" ? record() : record),
    write: async () => undefined,
    clear: async () => undefined,
    mutate: async () => null,
  }
}

function banGhiGiuCho(hanKhoa: number): JournalRecord {
  return {
    attemptId: "khoa-1",
    owner: "khoa-1",
    phase: "acquired",
    generationBefore: null,
    until: hanKhoa,
    updatedAt: BAY_GIO - 1000,
    loginHoldUntil: hanKhoa,
    loginHoldId: "khoa-1",
  }
}

const BAN_GHI_REFRESH: JournalRecord = {
  attemptId: "refresh-cu",
  owner: "refresh-",
  phase: "in-flight",
  generationBefore: null,
  until: BAY_GIO - 120_000,
  updatedAt: BAY_GIO - 120_000,
  resultKind: "success",
}

describe("probeLoginHold — khoá đăng nhập dùng chung (B + T1)", () => {
  it("khoá còn hạn ⇒ held", async () => {
    await expect(probeLoginHold(khoGia(banGhiGiuCho(Date.now() + 30_000)))).resolves.toBe("held")
  })

  it("T1: bản ghi giữ chỗ còn dấu khoá mà khoá HẾT HẠN (không commit, không release) ⇒ unresolved, KHÔNG free", async () => {
    await expect(probeLoginHold(khoGia(banGhiGiuCho(Date.now() - 1)))).resolves.toBe("unresolved")
  })

  it("T1: dấu khoá gắn trên bản ghi refresh có sẵn, khoá HẾT HẠN ⇒ unresolved", async () => {
    const ganKhoa: JournalRecord = { ...BAN_GHI_REFRESH, loginHoldUntil: Date.now() - 1, loginHoldId: "khoa-2" }
    await expect(probeLoginHold(khoGia(ganKhoa))).resolves.toBe("unresolved")
  })

  it("đối chứng T1: bản ghi refresh còn lại SAU khi lần đăng nhập gỡ khoá đúng lối (release) ⇒ free", async () => {
    await expect(probeLoginHold(khoGia(BAN_GHI_REFRESH))).resolves.toBe("free")
  })

  it("đối chứng T1: nhật ký trống (commit xong, hoặc release bản ghi giữ chỗ, hoặc chưa ai đăng nhập) ⇒ free", async () => {
    await expect(probeLoginHold(khoGia(null))).resolves.toBe("free")
  })

  it("không có kho ⇒ unknown; đọc hỏng ⇒ unknown (không ném)", async () => {
    await expect(probeLoginHold(null)).resolves.toBe("unknown")
    await expect(
      probeLoginHold(
        khoGia(() => {
          throw new Error("JSON hỏng")
        }),
      ),
    ).resolves.toBe("unknown")
  })
})
