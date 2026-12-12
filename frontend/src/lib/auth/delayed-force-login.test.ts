// src/lib/auth/delayed-force-login.test.ts
/**
 * Gói socket việc 1 lượt 2 → lượt 4 (owner 12-12-2026) — hàm THUẦN `decideDelayedForceLogin`: việc phải làm lúc hẹn giờ
 * đăng xuất TRỄ chạy (và lúc màn hình "Bảo mật tài khoản" kiểm trước khi dọn). Các luật, đúng thứ tự:
 *  1. phiên mà dấu nói tới không còn là việc của tab (cờ chặn đã tắt, HOẶC tab đã mở phiên mới sau lúc chụp dấu) ⇒ `none`;
 *  2. kỷ nguyên đăng nhập chứng minh có lần đăng nhập KHÁC sau lúc chụp dấu ⇒ `reload_home`;
 *  3. (lượt 4, T2) một lần dọn MỚI HƠN đã đặt hẹn giờ của riêng nó ⇒ `taken_over`;
 *  4. đang có lần đăng nhập giữ khoá ⇒ `defer`;
 *  5. (lượt 4, T1) khoá đăng nhập HẾT HẠN mà chưa rõ kết cục ⇒ `reload_home` (giữ cookie);
 *  6. còn lại ⇒ `force_login`.
 *
 * Mỗi ca dựng dấu (`stamp`) và trạng thái lúc quyết (`now`) bằng tay, đổi đúng MỘT biến số so với ca đối chứng L6 (hoặc
 * đúng hai biến số khi ca đo THỨ TỰ giữa hai luật — nói rõ ở tên ca).
 *
 * Lượt 4: ca L3 cũ ("thế hệ đổi ⇒ none") đổi thành "lần dọn mới hơn đã tiếp quản ⇒ taken_over"; thêm L3-storage (thế hệ
 * bị đẩy lên mà KHÔNG ai tiếp quản ⇒ vẫn `force_login` — T2) và nhóm U (khoá hết hạn chưa rõ kết cục — T1).
 */
import { describe, expect, it } from "vitest"

import type { LoginEpochRead, SessionStamp } from "@/lib/api/session-flags"
import { decideDelayedForceLogin, type DelayedForceLoginNow, type LoginHoldState } from "./delayed-force-login"

const NGUOI_A = 25
const NGUOI_KHAC = 99
const THE_HE_SAU_DON = 7

const kyNguyen = (epoch: string | null, userId: number | null = NGUOI_A): LoginEpochRead => ({
  known: true,
  epoch,
  userId,
})
const KHONG_BIET: LoginEpochRead = { known: false }

/** Dấu của hẹn giờ: thế hệ SAU bước dọn (7), kỷ nguyên đã kiểm của lần đăng nhập A. */
const dauSauDon = (epoch: LoginEpochRead = kyNguyen("ky-nguyen-A")): SessionStamp => ({
  generation: THE_HE_SAU_DON,
  epoch,
})

interface TrangThai {
  /** Cờ chặn request (mặc định bật). */
  dangXuat?: boolean
  /** Thế hệ mà lần đăng nhập gần nhất trong tab mở ra (mặc định 0 — chưa có). */
  moPhien?: number
  /** Thế hệ của lần dọn gần nhất đã đặt hẹn giờ (mặc định = thế hệ của dấu: chính lần dọn này). */
  tiepQuan?: number
  /** Thế hệ hiện tại của tab (mặc định = thế hệ của dấu). */
  theHe?: number
  /** Kỷ nguyên đăng nhập lúc quyết (mặc định kỷ nguyên A). */
  kyNguyen?: LoginEpochRead
  /** Khoá đăng nhập dùng chung (mặc định không ai giữ). */
  khoa?: LoginHoldState
}

/** Trạng thái lúc quyết; mặc định = ca đối chứng L6 (`force_login`). Ca nào đo luật nào tự đổi đúng biến số của luật ấy. */
const luc = (t: TrangThai = {}): DelayedForceLoginNow => ({
  loggedOut: t.dangXuat ?? true,
  sessionOpenedGeneration: t.moPhien ?? 0,
  takeoverGeneration: t.tiepQuan ?? THE_HE_SAU_DON,
  session: { generation: t.theHe ?? THE_HE_SAU_DON, epoch: t.kyNguyen ?? kyNguyen("ky-nguyen-A") },
  loginHold: t.khoa ?? "free",
})

describe("decideDelayedForceLogin — luật 6 (đối chứng)", () => {
  it("L6: cờ vẫn bật, không ai tiếp quản, kỷ nguyên giữ nguyên, không ai giữ khoá ⇒ force_login", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc())).toBe("force_login")
  })
})

describe("decideDelayedForceLogin — luật 1: phiên của dấu không còn là việc của tab", () => {
  it("L1: chỉ cờ chặn đã tắt (thế hệ, kỷ nguyên giữ nguyên) ⇒ none", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc({ dangXuat: false }))).toBe("none")
  })

  it("L1-mo-phien (T2): tab đã MỞ phiên mới sau lúc chụp dấu, rồi phiên mới ấy bị dọn (cờ lại bật) ⇒ none", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc({ moPhien: THE_HE_SAU_DON + 1, theHe: THE_HE_SAU_DON + 2 })),
    ).toBe("none")
  })

  it("L1 đứng TRƯỚC luật 2: đăng nhập lại trong chính tab (cờ tắt + kỷ nguyên mới) ⇒ none, không tải lại", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc({ dangXuat: false, kyNguyen: kyNguyen("ky-nguyen-B") })),
    ).toBe("none")
  })
})

describe("decideDelayedForceLogin — luật 2: đã có lần đăng nhập khác ⇒ tải lại về trang chủ", () => {
  it("L2: tab khác đăng nhập CÙNG tài khoản, tab này chưa xử lý `storage` (thế hệ giữ nguyên) ⇒ reload_home", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc({ kyNguyen: kyNguyen("ky-nguyen-B") }))).toBe("reload_home")
  })

  it("L2: tab khác đăng nhập tài khoản KHÁC ⇒ reload_home", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc({ kyNguyen: kyNguyen("ky-nguyen-B", NGUOI_KHAC) })),
    ).toBe("reload_home")
  })

  it("L2 đứng TRƯỚC luật 3: một lần dọn mới hơn đã tiếp quản, kỷ nguyên cũng đã đổi ⇒ vẫn reload_home", () => {
    expect(
      decideDelayedForceLogin(
        dauSauDon(),
        luc({ tiepQuan: THE_HE_SAU_DON + 1, theHe: THE_HE_SAU_DON + 1, kyNguyen: kyNguyen("ky-nguyen-B") }),
      ),
    ).toBe("reload_home")
  })

  it("L2: dấu chụp lúc CHƯA có kỷ nguyên (null), lúc quyết đã có ⇒ reload_home", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(kyNguyen(null, null)), luc({ kyNguyen: kyNguyen("ky-nguyen-B") })),
    ).toBe("reload_home")
  })
})

describe("decideDelayedForceLogin — luật 3: lần dọn mới hơn đã đặt hẹn giờ tiếp quản (T2)", () => {
  it("L3: lần dọn mới hơn đã đặt hẹn giờ, kỷ nguyên giữ nguyên, cờ vẫn bật ⇒ taken_over (hẹn giờ của lần dọn sau tự quyết)", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc({ tiepQuan: THE_HE_SAU_DON + 1, theHe: THE_HE_SAU_DON + 1 })),
    ).toBe("taken_over")
  })

  it("L3: kỷ nguyên KHÔNG BIẾT (storage bị chặn) và lần dọn mới hơn đã tiếp quản ⇒ taken_over", () => {
    expect(
      decideDelayedForceLogin(
        dauSauDon(KHONG_BIET),
        luc({ tiepQuan: THE_HE_SAU_DON + 1, theHe: THE_HE_SAU_DON + 1, kyNguyen: KHONG_BIET }),
      ),
    ).toBe("taken_over")
  })

  it("L3-storage (T2): thế hệ bị đẩy lên (sự kiện `storage` cùng kỷ nguyên) mà KHÔNG lần dọn nào tiếp quản ⇒ vẫn force_login", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc({ theHe: THE_HE_SAU_DON + 1 }))).toBe("force_login")
  })
})

describe("decideDelayedForceLogin — kỷ nguyên không chứng minh được gì ⇒ rơi xuống các luật sau", () => {
  it("không biết kỷ nguyên LÚC CHỤP DẤU, lúc quyết đã có kỷ nguyên khác ⇒ force_login (giới hạn đã ghi)", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(KHONG_BIET), luc({ kyNguyen: kyNguyen("ky-nguyen-B") })),
    ).toBe("force_login")
  })

  it("không biết kỷ nguyên LÚC QUYẾT ⇒ force_login (giới hạn đã ghi)", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc({ kyNguyen: KHONG_BIET }))).toBe("force_login")
  })

  it("kỷ nguyên MẤT lúc quyết (`epoch: null`) không phải bằng chứng đăng nhập khác (R48) ⇒ force_login", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc({ kyNguyen: kyNguyen(null, null) }))).toBe("force_login")
  })
})

/**
 * Lượt 3 (B — Codex Q-1 PHẢI-ĐO, owner 12-12-2026): đang có lần đăng nhập giữ khoá đăng nhập dùng chung (cookie mới có
 * thể đã áp, kỷ nguyên mới CHƯA ghi) ⇒ `defer`. Luật hoãn đứng SAU ba luật không phá gì và ngay TRƯỚC `force_login`.
 */
describe("decideDelayedForceLogin — luật 4: đang có lần đăng nhập giữ khoá (B)", () => {
  it("H1: như ca đối chứng L6 nhưng đang có lần đăng nhập giữ khoá ⇒ defer, không force_login", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc({ khoa: "held" }))).toBe("defer")
  })

  it("H2 đứng SAU luật 1: cờ chặn đã tắt ⇒ none dù đang có khoá", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc({ dangXuat: false, khoa: "held" }))).toBe("none")
  })

  it("H3 đứng SAU luật 2: kỷ nguyên đã chứng minh lần đăng nhập khác ⇒ reload_home dù khoá còn", () => {
    expect(
      decideDelayedForceLogin(dauSauDon(), luc({ kyNguyen: kyNguyen("ky-nguyen-B"), khoa: "held" })),
    ).toBe("reload_home")
  })

  it("H4 đứng SAU luật 3: lần dọn mới hơn đã tiếp quản ⇒ taken_over dù đang có khoá", () => {
    expect(
      decideDelayedForceLogin(
        dauSauDon(),
        luc({ tiepQuan: THE_HE_SAU_DON + 1, theHe: THE_HE_SAU_DON + 1, khoa: "held" }),
      ),
    ).toBe("taken_over")
  })
})

/**
 * Lượt 4 (T1 — owner 12-12-2026, Codex rà phần chênh lần 8 Q-2): khoá đăng nhập HẾT HẠN mà bản ghi vẫn mang dấu khoá
 * (chưa commit, chưa release) — lần đăng nhập ấy có thể đã nhận cookie rồi treo trước bước ghi kỷ nguyên ⇒ giữ cookie,
 * tải lại `/`. Đối chứng "không có lần đăng nhập mới" là L6 (`free` ⇒ `force_login`).
 */
describe("decideDelayedForceLogin — luật 5: khoá hết hạn chưa rõ kết cục (T1)", () => {
  it("U1: như ca đối chứng L6 nhưng khoá hết hạn chưa rõ kết cục ⇒ reload_home, KHÔNG force_login", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc({ khoa: "unresolved" }))).toBe("reload_home")
  })

  it("U2 đứng SAU luật 1: cờ chặn đã tắt ⇒ none dù khoá chưa rõ kết cục", () => {
    expect(decideDelayedForceLogin(dauSauDon(), luc({ dangXuat: false, khoa: "unresolved" }))).toBe("none")
  })

  it("U3 đứng SAU luật 3: lần dọn mới hơn đã tiếp quản ⇒ taken_over dù khoá chưa rõ kết cục", () => {
    expect(
      decideDelayedForceLogin(
        dauSauDon(),
        luc({ tiepQuan: THE_HE_SAU_DON + 1, theHe: THE_HE_SAU_DON + 1, khoa: "unresolved" }),
      ),
    ).toBe("taken_over")
  })
})
