// src/lib/auth/delayed-force-login.test.ts
/**
 * Gói socket việc 1 lượt 2 (owner 12-12-2026) — hàm THUẦN `decideDelayedForceLogin`: việc phải làm lúc hẹn giờ đăng xuất
 * TRỄ chạy. Bốn luật, đúng thứ tự:
 *  1. cờ chặn request đã tắt ⇒ `none`;
 *  2. kỷ nguyên đăng nhập chứng minh có lần đăng nhập KHÁC sau lúc chụp dấu ⇒ `reload_home`;
 *  3. thế hệ của tab đổi mà không có bằng chứng ấy (lần dọn mới hơn trong chính tab) ⇒ `none`;
 *  4. còn lại ⇒ `force_login`.
 *
 * Mỗi ca dựng dấu (`stamp`, chụp NGAY SAU bước dọn) và trạng thái lúc hẹn giờ chạy (`now`) bằng tay, đổi đúng MỘT biến số
 * so với ca đối chứng của luật 4 (hoặc đúng hai biến số khi ca đo THỨ TỰ giữa hai luật — nói rõ ở tên ca).
 *
 * Biến thể phá dự kiến: luật 2 trả `none` ⇒ L2-* đỏ; luật 2 trả `force_login` ⇒ L2-* đỏ; luật 3 trả `reload_home` ⇒ L3-*
 * đỏ; bỏ luật 1 ⇒ L1-* đỏ.
 */
import { describe, expect, it } from "vitest"

import type { LoginEpochRead, SessionStamp } from "@/lib/api/session-flags"
import { decideDelayedForceLogin } from "./delayed-force-login"

const NGUOI_A = 25
const NGUOI_KHAC = 99
const THE_HE_SAU_DON = 7

const kyNguyen = (epoch: string | null, userId: number | null = NGUOI_A): LoginEpochRead => ({
  known: true,
  epoch,
  userId,
})
const KHONG_BIET: LoginEpochRead = { known: false }

/** Dấu chụp ngay sau bước dọn: thế hệ 7, kỷ nguyên của lần đăng nhập A. */
const dauSauDon = (epoch: LoginEpochRead = kyNguyen("ky-nguyen-A")): SessionStamp => ({
  generation: THE_HE_SAU_DON,
  epoch,
})

/** Lượt 3 (B): `loginPending` mặc định `false` — các ca của bốn luật giữ nguyên nghĩa; ca nào đo luật hoãn tự bật. */
const luc = (loggedOut: boolean, generation: number, epoch: LoginEpochRead, loginPending = false) => ({
  loggedOut,
  session: { generation, epoch },
  loginPending,
})

describe("decideDelayedForceLogin — luật 4 (đối chứng)", () => {
  it("L4: cờ vẫn bật, thế hệ và kỷ nguyên giữ nguyên ⇒ force_login", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc(true, THE_HE_SAU_DON, kyNguyen("ky-nguyen-A")))).toBe("force_login")
  })
})

describe("decideDelayedForceLogin — luật 1: phiên đã sống lại trong chính tab", () => {
  it("L1: chỉ cờ chặn đã tắt (thế hệ, kỷ nguyên giữ nguyên) ⇒ none", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc(false, THE_HE_SAU_DON, kyNguyen("ky-nguyen-A")))).toBe("none")
  })

  it("L1 đứng TRƯỚC luật 2: đăng nhập lại trong chính tab (cờ tắt + thế hệ đổi + kỷ nguyên mới) ⇒ none, không tải lại", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc(false, THE_HE_SAU_DON + 1, kyNguyen("ky-nguyen-B"))),
    ).toBe("none")
  })
})

describe("decideDelayedForceLogin — luật 2: đã có lần đăng nhập khác ⇒ tải lại về trang chủ", () => {
  it("L2: tab khác đăng nhập CÙNG tài khoản, tab này chưa xử lý `storage` (thế hệ giữ nguyên) ⇒ reload_home", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc(true, THE_HE_SAU_DON, kyNguyen("ky-nguyen-B"))),
    ).toBe("reload_home")
  })

  it("L2: tab khác đăng nhập tài khoản KHÁC ⇒ reload_home", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc(true, THE_HE_SAU_DON, kyNguyen("ky-nguyen-B", NGUOI_KHAC))),
    ).toBe("reload_home")
  })

  it("L2 đứng TRƯỚC luật 3: tab đã xử lý `storage` (thế hệ cũng đổi) ⇒ vẫn reload_home", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc(true, THE_HE_SAU_DON + 1, kyNguyen("ky-nguyen-B"))),
    ).toBe("reload_home")
  })

  it("L2: dấu chụp lúc CHƯA có kỷ nguyên (null), lúc hẹn giờ chạy đã có ⇒ reload_home", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(kyNguyen(null, null)), luc(true, THE_HE_SAU_DON, kyNguyen("ky-nguyen-B"))),
    ).toBe("reload_home")
  })
})

describe("decideDelayedForceLogin — luật 3: lần dọn mới hơn trong chính tab", () => {
  it("L3: thế hệ đổi, kỷ nguyên giữ nguyên, cờ vẫn bật ⇒ none (hẹn giờ của lần dọn sau tự quyết)", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc(true, THE_HE_SAU_DON + 1, kyNguyen("ky-nguyen-A"))),
    ).toBe("none")
  })

  it("L3: kỷ nguyên KHÔNG BIẾT (storage bị chặn) và thế hệ đổi ⇒ none", () => {
    expect(decideDelayedForceLogin(dauSauDon(KHONG_BIET), luc(true, THE_HE_SAU_DON + 1, KHONG_BIET))).toBe("none")
  })
})

describe("decideDelayedForceLogin — kỷ nguyên không chứng minh được gì ⇒ rơi xuống luật 3 / 4", () => {
  it("không biết kỷ nguyên LÚC CHỤP DẤU, lúc hẹn giờ chạy đã có kỷ nguyên khác ⇒ force_login (giới hạn đã ghi)", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(KHONG_BIET), luc(true, THE_HE_SAU_DON, kyNguyen("ky-nguyen-B"))),
    ).toBe("force_login")
  })

  it("không biết kỷ nguyên LÚC HẸN GIỜ CHẠY ⇒ force_login (giới hạn đã ghi)", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc(true, THE_HE_SAU_DON, KHONG_BIET))).toBe("force_login")
  })

  it("kỷ nguyên MẤT lúc hẹn giờ chạy (`epoch: null`) không phải bằng chứng đăng nhập khác (R48) ⇒ force_login", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc(true, THE_HE_SAU_DON, kyNguyen(null, null)))).toBe("force_login")
  })
})

/**
 * Lượt 3 (B — Codex Q-1 PHẢI-ĐO, owner 12-12-2026): đang có lần đăng nhập giữ khoá đăng nhập dùng chung (cookie mới có
 * thể đã áp, kỷ nguyên mới CHƯA ghi) ⇒ `defer`. Luật hoãn đứng SAU ba luật không phá gì và ngay TRƯỚC `force_login`.
 */
describe("decideDelayedForceLogin — luật hoãn: đang có lần đăng nhập giữ khoá (B)", () => {
  it("H1: như ca đối chứng L4 nhưng đang có lần đăng nhập giữ khoá ⇒ defer, không force_login", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc(true, THE_HE_SAU_DON, kyNguyen("ky-nguyen-A"), true)),
    ).toBe("defer")
  })

  it("H2 đứng SAU luật 1: cờ chặn đã tắt ⇒ none dù đang có khoá", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc(false, THE_HE_SAU_DON, kyNguyen("ky-nguyen-A"), true)),
    ).toBe("none")
  })

  it("H3 đứng SAU luật 2: kỷ nguyên đã chứng minh lần đăng nhập khác ⇒ reload_home dù khoá còn", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc(true, THE_HE_SAU_DON, kyNguyen("ky-nguyen-B"), true)),
    ).toBe("reload_home")
  })

  it("H4 đứng SAU luật 3: thế hệ đổi (lần dọn mới hơn) ⇒ none dù đang có khoá", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc(true, THE_HE_SAU_DON + 1, kyNguyen("ky-nguyen-A"), true)),
    ).toBe("none")
  })
})
