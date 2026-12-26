/**
 * Khoá hợp đồng FE của "Bảo mật tài khoản" (F38): backend trả
 * `relogin_required=true` khi đã thu hồi MỌI phiên và xoá cookie ⇒ FE phải đưa
 * người dùng tới trang đăng nhập (lối `force_login`), không tới trang cài đặt.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, it, expect, vi } from "vitest";
import { isLeavingByForce } from "@/lib/api/session-flags";
import {
  RELOGIN_DELAY_MS,
  leaveAfterSecureAccount,
  secureAccountOutcome,
} from "./secure-account-outcome";

describe("secureAccountOutcome", () => {
  it("relogin_required=true ⇒ tới /login?force_login=true, câu báo nói phải đăng nhập lại", () => {
    const kq = secureAccountOutcome({ message: "x", sessions_revoked: 3, relogin_required: true });
    expect(kq.next).toEqual({ kind: "relogin", url: "/login?force_login=true" });
    expect(kq.message).toContain("đăng nhập");
    expect(kq.message).not.toContain("đổi mật khẩu");
  });

  it("relogin_required=false ⇒ giữ phiên, tới form đổi mật khẩu BỊ BUỘC", () => {
    const kq = secureAccountOutcome({ message: "x", sessions_revoked: 2, relogin_required: false });
    expect(kq.next).toEqual({ kind: "settings", url: "/settings?forced=true" });
    expect(kq.message).toContain("2 phiên");
    expect(kq.message).toContain("đổi mật khẩu");
  });
});

describe("leaveAfterSecureAccount", () => {
  const originalLocation = window.location;

  afterEach(() => {
    vi.useRealTimers();
    Object.defineProperty(window, "location", { configurable: true, value: originalLocation });
    Reflect.deleteProperty(window, "__qlts_leaving_by_force");
  });

  it("bật cờ chuyển trang bắt buộc TRƯỚC lúc tải trang, để màn đang ghi dở không hỏi \"ở lại\"", () => {
    vi.useFakeTimers();
    const flagWhenLeaving: boolean[] = [];
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { assign: () => flagWhenLeaving.push(isLeavingByForce()) },
    });

    leaveAfterSecureAccount({ url: "/login?force_login=true" });
    // Còn trong hai giây chờ thì trang vẫn dùng được: cảnh báo vẫn phải hỏi.
    vi.advanceTimersByTime(RELOGIN_DELAY_MS - 1);
    expect(isLeavingByForce()).toBe(false);

    vi.advanceTimersByTime(1);
    expect(flagWhenLeaving).toEqual([true]);
  });
});

describe("call site ở màn hình Bảo mật tài khoản", () => {
  // Hai ca trên chỉ kiểm phép quyết định, KHÔNG chạm màn hình: một màn hình bỏ
  // qua helper (quay lại câu cứng + `router.push("/settings")`) thì chúng vẫn
  // xanh. Ca này khoá đúng chỗ nối — nhánh `relogin` phải tải trang tới URL của
  // helper, và không còn câu báo cứng nào bỏ qua `relogin_required`.
  // Nợ việc 1 (gói V, CX-2): màn "Lịch sử đăng nhập" (`LoginHistoryClient.tsx`) là mã chết — đã xoá, nên chỉ còn một màn. Bảng
  // so từng ca đã xoá với ca còn lại nằm ở bàn giao gói V.
  const MAN_HINH = ["src/app/(dashboard)/settings/security/_components/SecurityClient.tsx"];

  it.each(MAN_HINH)("%s đi qua secureAccountOutcome và tải trang khi phải đăng nhập lại", (tep) => {
    const nguon = readFileSync(join(process.cwd(), tep), "utf8");
    expect(nguon).toMatch(/secureAccountOutcome\(response\)/);
    // Việc 1 lượt 2 (I16): nhánh `relogin` đi qua MỘT hàm rời trang dùng chung (`leaveAfterSecureAccount` — ghi dấu "người
    // đang hiện" rồi mới hẹn giờ tải trang), không tự tải trang ở từng màn.
    expect(nguon).toMatch(/kind === "relogin"[\s\S]{0,400}leaveAfterSecureAccount\(next\)/);
    expect(nguon).not.toMatch(/window\.location\.assign\(next\.url\)/);
    expect(nguon).not.toMatch(/Đang chuyển đến trang đổi mật khẩu/);
  });

  it("leaveAfterSecureAccount ghi dấu TRƯỚC rồi mới hẹn giờ tải trang tới URL của helper", () => {
    const nguon = readFileSync(join(process.cwd(), "src/lib/auth/secure-account-outcome.ts"), "utf8");
    expect(nguon).toMatch(
      /export function leaveAfterSecureAccount[\s\S]{0,200}rememberShownUserFromStore\(\);[\s\S]{0,120}window\.location\.assign\(next\.url\)/,
    );
  });

  // F131: nhánh giữ phiên phải tới ĐÚNG đích của helper (form bị buộc), không
  // còn `router.push("/settings")` cứng.
  it.each(MAN_HINH)("%s: nhánh giữ phiên đi tới next.url của helper", (tep) => {
    const nguon = readFileSync(join(process.cwd(), tep), "utf8");
    expect(nguon).toMatch(/router\.push\(next\.url\)/);
    expect(nguon).not.toMatch(/router\.push\("\/settings"\)/);
  });
});
