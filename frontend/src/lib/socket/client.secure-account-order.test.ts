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

import { socketService } from "./client";
import { isApiLoggedOut, setApiLoggedOut } from "@/lib/api/session-flags";
import {
  secureAccountOutcome,
  SECURE_ACCOUNT_RELOGIN_DELAY_MS,
  sendSecureAccountRequest,
  startSecureAccountRelogin,
} from "@/lib/auth/secure-account-outcome";
import type { SecureAccountResponse } from "@/types/security";

const FORM_DOI_MAT_KHAU = "/settings?forced=true";
const FORCE_LOGIN = "/login?force_login=true";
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

  it("G2 thu hồi cả phiên này, socket báo TRƯỚC phản hồi ⇒ không tới form; dọn phiên rồi force_login đúng hạn 2 s", async () => {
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
    expect(window.location.href).toBe(FORCE_LOGIN);
  });

  it("G3 thu hồi cả phiên này, phản hồi về TRƯỚC ⇒ dọn phiên; sự kiện tới sau không đưa tới form", async () => {
    vi.useFakeTimers();
    const { sentStamp } = await sendSecureAccountRequest(async () => THU_HOI_CA_PHIEN_NAY);
    startSecureAccountRelogin(sentStamp);

    fire("password_change_required");
    fire("disconnect", "io server disconnect");
    await vi.advanceTimersByTimeAsync(SECURE_ACCOUNT_RELOGIN_DELAY_MS);

    expect(assign).not.toHaveBeenCalled();
    expect(window.location.href).toBe(FORCE_LOGIN);
  });

  it("G4 giữ phiên, phản hồi về TRƯỚC ⇒ sự kiện tới sau đưa tới form ngay (tab không còn chờ)", async () => {
    await sendSecureAccountRequest(async () => GIU_PHIEN);

    fire("password_change_required");

    expect(assign).toHaveBeenCalledWith(FORM_DOI_MAT_KHAU);
  });

  it("G5 yêu cầu HỎNG sau khi socket đã báo ⇒ lệnh hoãn chạy: tới form đúng một lần", async () => {
    const phanHoi = treo();
    const gui = sendSecureAccountRequest(() => phanHoi.promise);

    fire("password_change_required");
    const dieuHuongTrongLucCho = assign.mock.calls.length;
    phanHoi.loi(new Error("mạng đứt"));
    await expect(gui).rejects.toThrow("mạng đứt");

    expect(dieuHuongTrongLucCho, "trong lúc chờ phản hồi: socket không rời trang").toBe(0);
    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(FORM_DOI_MAT_KHAU);
  });
});
