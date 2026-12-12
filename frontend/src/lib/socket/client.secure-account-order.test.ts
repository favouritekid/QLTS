// @vitest-environment jsdom
/**
 * Gói socket việc 1 lượt 3 (G — Codex Q-5 SỬA 2, owner 12-12-2026): thứ tự giữa sự kiện `password_change_required` của
 * socket và phản hồi HTTP của "Bảo mật tài khoản" ở CHÍNH tab đã gửi yêu cầu.
 *
 * Máy chủ (`secure_account`) thu hồi phiên, phát `password_change_required` rồi cắt socket — TRƯỚC khi trả phản hồi HTTP.
 * Phản hồi mới nói tab này còn phiên không (`relogin_required`):
 *  - `false` (giữ phiên): dù sự kiện hay phản hồi tới trước, tab tới được form đổi mật khẩu — sự kiện tới trước thì trang
 *    tự tới form sau 2 s (đo ở `SecurityClient.relogin.test.tsx`, ca G), sự kiện tới sau thì socket đưa tới ngay;
 *  - `true` (thu hồi cả phiên này): KHÔNG rời sang form vô dụng trước khi lối đăng nhập lại (dọn + hẹn giờ) chạy, và không
 *    bỏ lỡ bước dọn.
 *
 * Chạy đúng handler mà `SocketService` đăng ký (khung của `client.password-change.test.ts`) cùng hai hàm THẬT mà màn hình
 * gọi: `sendSecureAccountRequest` (mutationFn) và `startSecureAccountRelogin` (nhánh relogin của onSuccess).
 *
 * Ghi nhận trước khi khẳng định (đếm lần điều hướng vào biến) rồi mới cho yêu cầu kết thúc: ca đỏ giữa chừng không được để
 * lại một yêu cầu "đang chờ" làm hỏng ca sau.
 *
 * Lượt 4 (T3 — owner 12-12-2026, Codex rà phần chênh lần 8 Q-5): yêu cầu đang chờ và lệnh hoãn GẮN với phiên sở hữu.
 *  - G5 đổi lời khẳng định: mất phản hồi ⇒ lệnh hoãn KHÔNG chạy thẳng; chỉ chạy khi máy chủ còn nhận phiên
 *    (`confirmSessionStillOpen` — ở đây là hàm giả, ca tự quyết câu trả lời; hàm thật đo ở
 *    `lib/auth/secure-account-session-probe.test.ts`);
 *  - G6: máy chủ đã thu hồi cả phiên này rồi phản hồi mất ⇒ không tới form vô dụng;
 *  - G7: yêu cầu A còn chờ, tab mở phiên B, socket B báo phải đổi mật khẩu, rồi phản hồi thành công của A về ⇒ lệnh của B
 *    vẫn chạy;
 *  - G8: lệnh của A đang hoãn, tab mở phiên B, rồi yêu cầu A mất phản hồi (máy chủ vẫn nhận phiên — của B) ⇒ lệnh của A
 *    kiểm phiên ĐÚNG LÚC chạy, không đưa B tới form.
 *
 * Lượt 5 (owner 12-12-2026):
 *  - T1/T2: hẹn giờ rời trang tới route kiểm phiên (`SESSION_CHECK_PATH`), không còn `/login?force_login=true` — G2, G3 đổi
 *    lời khẳng định (cũ: `/login?force_login=true`; mới: `SESSION_CHECK_PATH`);
 *  - T3: "HTTP báo lỗi trước, lệnh socket đến sau vẫn phải kiểm phiên A trước khi mở form đổi mật khẩu."
 *    G9 — yêu cầu HỎNG trước (chưa có lệnh nào hoãn), lệnh socket của CÙNG phiên tới sau, máy chủ từ chối phiên ⇒ 0 lần tới
 *    form; G10 (đối chứng) — như G9, máy chủ còn nhận phiên ⇒ đúng 1 lần.
 *    Biến thể phá dự kiến: chỉ nhớ kết cục "chưa rõ" khi đang có lệnh hoãn ⇒ G9 ĐỎ (lệnh tới sau đi thẳng tới form).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

const handlers = vi.hoisted(() => ({} as Record<string, (...args: unknown[]) => void>));

vi.mock("socket.io-client", () => ({
  io: vi.fn(() => ({
    connected: true,
    on: vi.fn((event: string, h: (...args: unknown[]) => void) => {
      handlers[event] = h;
    }),
    emit: vi.fn(),
    disconnect: vi.fn(),
    io: { opts: {} as Record<string, unknown> },
  })),
}));

const authStore = vi.hoisted(() => ({ logout: vi.fn() }));
vi.mock("@/lib/stores/auth.store", () => ({
  useAuthStore: { getState: () => authStore },
}));

vi.mock("sonner", () => ({
  toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

/** Lượt 4 (T3): câu trả lời của máy chủ cho "phiên này còn được nhận không" — ca tự đặt (`mockResolvedValue`). */
const xacNhanPhien = vi.hoisted(() => vi.fn());
vi.mock("@/lib/auth/secure-account-session-probe", () => ({
  confirmSessionStillOpen: () => xacNhanPhien(),
}));

import { socketService } from "./client";
import {
  isApiLoggedOut,
  LOGIN_EPOCH_KEY,
  setApiLoggedOut,
  writeNewLoginEpoch,
} from "@/lib/api/session-flags";
import { handleLoginEpochStorageEvent } from "@/lib/auth/login-epoch-listener";
import {
  secureAccountOutcome,
  SECURE_ACCOUNT_RELOGIN_DELAY_MS,
  sendSecureAccountRequest,
  startSecureAccountRelogin,
} from "@/lib/auth/secure-account-outcome";
import { SESSION_CHECK_PATH } from "@/lib/auth/session-check-path";
import type { SecureAccountResponse } from "@/types/security";

const FORM_DOI_MAT_KHAU = "/settings?forced=true";
const GIU_PHIEN: SecureAccountResponse = { message: "x", sessions_revoked: 2, relogin_required: false };
const THU_HOI_CA_PHIEN_NAY: SecureAccountResponse = { message: "x", sessions_revoked: 3, relogin_required: true };

const assign = vi.fn();

function at(pathname: string) {
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: { pathname, search: "", href: "", assign },
  });
}

function fire(event: string, ...args: unknown[]) {
  const h = handlers[event];
  expect(h, `SocketService không đăng ký handler "${event}"`).toBeTypeOf("function");
  h(...args);
}

/** Cho mọi chuỗi promise đang chờ chạy hết (bước hỏi phiên sau khi yêu cầu hỏng là `async`). */
async function xaViTacVu() {
  for (let i = 0; i < 10; i++) await Promise.resolve();
}

/** Phản hồi HTTP mà ca tự quyết lúc nào về / hỏng. */
function treo() {
  let tra!: (value: SecureAccountResponse) => void;
  let loi!: (error: Error) => void;
  const promise = new Promise<SecureAccountResponse>((resolve, reject) => {
    tra = resolve;
    loi = reject;
  });
  return { promise, tra, loi };
}

beforeEach(() => {
  vi.clearAllMocks();
  setApiLoggedOut(false);
  for (const k of Object.keys(handlers)) delete handlers[k];
  at("/settings/security");
  socketService.connect();
});

afterEach(() => {
  socketService.disconnect();
  vi.useRealTimers();
  setApiLoggedOut(false);
});

describe("SocketService — password_change_required khi tab đang chờ phản hồi 'Bảo mật tài khoản' (G)", () => {
  it("G1 giữ phiên, socket báo TRƯỚC phản hồi ⇒ socket không rời trang trong lúc chờ, cũng không sau đó (trang tự tới form)", async () => {
    const phanHoi = treo();
    const gui = sendSecureAccountRequest(() => phanHoi.promise);

    fire("password_change_required");
    const dieuHuongTrongLucCho = assign.mock.calls.length;
    phanHoi.tra(GIU_PHIEN);
    const { response } = await gui;
    fire("disconnect", "io server disconnect");

    expect(secureAccountOutcome(response).next, "tiền đề: phản hồi đưa trang tới form").toEqual({
      kind: "settings",
      url: FORM_DOI_MAT_KHAU,
    });
    expect(dieuHuongTrongLucCho, "trong lúc chờ phản hồi: socket không rời trang").toBe(0);
    expect(assign, "sau phản hồi: lệnh hoãn bị bỏ, lần cắt đã báo trước không sang /session-refresh").not.toHaveBeenCalled();
  });

  it("G2 thu hồi cả phiên này, socket báo TRƯỚC phản hồi ⇒ không tới form; dọn phiên rồi tới route kiểm phiên đúng hạn 2 s", async () => {
    vi.useFakeTimers();
    const phanHoi = treo();
    const gui = sendSecureAccountRequest(() => phanHoi.promise);

    fire("password_change_required");
    const dieuHuongTrongLucCho = assign.mock.calls.length;
    phanHoi.tra(THU_HOI_CA_PHIEN_NAY);
    const { sentStamp } = await gui;
    // Đúng việc màn hình làm ở nhánh relogin.
    startSecureAccountRelogin(sentStamp);
    fire("disconnect", "io server disconnect");
    const daDonPhien = isApiLoggedOut();
    await vi.advanceTimersByTimeAsync(SECURE_ACCOUNT_RELOGIN_DELAY_MS);

    expect(dieuHuongTrongLucCho, "trong lúc chờ phản hồi: không rời sang form vô dụng").toBe(0);
    expect(daDonPhien, "không bỏ lỡ bước dọn phiên").toBe(true);
    expect(assign, "không form, không /session-refresh").not.toHaveBeenCalled();
    expect(window.location.href).toBe(SESSION_CHECK_PATH);
  });

  it("G3 thu hồi cả phiên này, phản hồi về TRƯỚC ⇒ dọn phiên; sự kiện tới sau không đưa tới form", async () => {
    vi.useFakeTimers();
    const { sentStamp } = await sendSecureAccountRequest(async () => THU_HOI_CA_PHIEN_NAY);
    startSecureAccountRelogin(sentStamp);

    fire("password_change_required");
    fire("disconnect", "io server disconnect");
    await vi.advanceTimersByTimeAsync(SECURE_ACCOUNT_RELOGIN_DELAY_MS);

    expect(assign).not.toHaveBeenCalled();
    expect(window.location.href).toBe(SESSION_CHECK_PATH);
  });

  it("G4 giữ phiên, phản hồi về TRƯỚC ⇒ sự kiện tới sau đưa tới form ngay (tab không còn chờ)", async () => {
    await sendSecureAccountRequest(async () => GIU_PHIEN);

    fire("password_change_required");

    expect(assign).toHaveBeenCalledWith(FORM_DOI_MAT_KHAU);
  });

  it("G5 yêu cầu HỎNG sau khi socket đã báo, máy chủ VẪN nhận phiên này ⇒ hỏi phiên rồi tới form đúng một lần", async () => {
    xacNhanPhien.mockResolvedValue(true);
    const phanHoi = treo();
    const gui = sendSecureAccountRequest(() => phanHoi.promise);

    fire("password_change_required");
    const dieuHuongTrongLucCho = assign.mock.calls.length;
    phanHoi.loi(new Error("mạng đứt"));
    await expect(gui).rejects.toThrow("mạng đứt");
    await xaViTacVu();

    expect(dieuHuongTrongLucCho, "trong lúc chờ phản hồi: socket không rời trang").toBe(0);
    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(FORM_DOI_MAT_KHAU);
  });

  it("G6 (T3) máy chủ đã thu hồi CẢ phiên này rồi phản hồi MẤT ⇒ lệnh hoãn không đưa tab tới form vô dụng", async () => {
    // Máy chủ: commit → phát thu hồi → phát `password_change_required` → trả phản hồi (bị mất). Lời hỏi phiên bị từ chối
    // (401 ⇒ lối hết phiên chung của API client lo việc đăng nhập lại).
    xacNhanPhien.mockResolvedValue(false);
    const phanHoi = treo();
    const gui = sendSecureAccountRequest(() => phanHoi.promise);

    fire("password_change_required");
    phanHoi.loi(new Error("mạng đứt"));
    await expect(gui).rejects.toThrow("mạng đứt");
    await xaViTacVu();

    expect(assign).not.toHaveBeenCalled();
  });

  it("G7 (T3) yêu cầu A còn chờ, tab mở phiên B (tab khác đăng nhập CÙNG tài khoản), socket B báo phải đổi mật khẩu, RỒI phản hồi thành công của A về ⇒ lệnh của B vẫn chạy: tới form đúng một lần", async () => {
    const phanHoiA = treo();
    const guiA = sendSecureAccountRequest(() => phanHoiA.promise);

    // Tab khác đăng nhập B cùng tài khoản: kỷ nguyên mới + sự kiện `storage` (store giả không có người ⇒ chỉ sang thế hệ
    // mới). `SocketHandler` dựng socket mới cho phiên B — ở đây dựng tay: dấu gốc của socket mới là phiên B.
    const truoc = window.localStorage.getItem(LOGIN_EPOCH_KEY);
    writeNewLoginEpoch(1);
    handleLoginEpochStorageEvent(
      new StorageEvent("storage", {
        key: LOGIN_EPOCH_KEY,
        oldValue: truoc,
        newValue: window.localStorage.getItem(LOGIN_EPOCH_KEY),
      }),
    );
    socketService.disconnect();
    socketService.connect();

    fire("password_change_required");
    phanHoiA.tra(GIU_PHIEN);
    await guiA;
    await xaViTacVu();

    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(FORM_DOI_MAT_KHAU);
  });

  it("G8 (T3) lệnh của A đang hoãn, tab mở phiên B (cùng tài khoản), RỒI yêu cầu A mất phản hồi, máy chủ vẫn nhận phiên (của B) ⇒ lệnh của A KHÔNG đưa B tới form", async () => {
    xacNhanPhien.mockResolvedValue(true);
    const phanHoiA = treo();
    const guiA = sendSecureAccountRequest(() => phanHoiA.promise);
    fire("password_change_required");

    const truoc = window.localStorage.getItem(LOGIN_EPOCH_KEY);
    writeNewLoginEpoch(1);
    handleLoginEpochStorageEvent(
      new StorageEvent("storage", {
        key: LOGIN_EPOCH_KEY,
        oldValue: truoc,
        newValue: window.localStorage.getItem(LOGIN_EPOCH_KEY),
      }),
    );

    phanHoiA.loi(new Error("mạng đứt"));
    await expect(guiA).rejects.toThrow("mạng đứt");
    await xaViTacVu();

    expect(assign).not.toHaveBeenCalled();
  });

  it("G9 (T3 lượt 5) yêu cầu HỎNG TRƯỚC (chưa có lệnh nào hoãn), lệnh socket của CÙNG phiên tới SAU, máy chủ từ chối phiên ⇒ không tới form", async () => {
    xacNhanPhien.mockResolvedValue(false);
    const phanHoi = treo();
    const gui = sendSecureAccountRequest(() => phanHoi.promise);
    phanHoi.loi(new Error("mạng đứt"));
    await expect(gui).rejects.toThrow("mạng đứt");
    await xaViTacVu();
    expect(xacNhanPhien, "tiền đề: chưa có lệnh nào hoãn lúc yêu cầu hỏng — chưa hỏi phiên").not.toHaveBeenCalled();

    fire("password_change_required");
    await xaViTacVu();

    expect(xacNhanPhien, "lệnh tới sau phải hỏi máy chủ trước").toHaveBeenCalledTimes(1);
    expect(assign).not.toHaveBeenCalled();
  });

  it("G10 (T3 lượt 5, đối chứng) yêu cầu HỎNG TRƯỚC, lệnh socket của CÙNG phiên tới SAU, máy chủ VẪN nhận phiên ⇒ tới form đúng một lần", async () => {
    xacNhanPhien.mockResolvedValue(true);
    const phanHoi = treo();
    const gui = sendSecureAccountRequest(() => phanHoi.promise);
    phanHoi.loi(new Error("mạng đứt"));
    await expect(gui).rejects.toThrow("mạng đứt");
    await xaViTacVu();

    fire("password_change_required");
    await xaViTacVu();

    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(FORM_DOI_MAT_KHAU);
  });
});
