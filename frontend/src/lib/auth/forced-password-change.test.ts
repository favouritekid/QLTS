/**
 * F131 — nhận diện 403 "phải đổi mật khẩu" và trang đích của nó.
 */
import { describe, it, expect } from "vitest";
import {
  FORCED_PASSWORD_CHANGE_PATH,
  FORCED_PASSWORD_CHANGE_URL,
  isOnForcedPasswordChangePage,
  isPasswordChangeRequiredBody,
  isPasswordChangeRequiredError,
} from "./forced-password-change";

describe("isPasswordChangeRequiredBody", () => {
  it("nhận đúng thân 403 của backend", () => {
    expect(
      isPasswordChangeRequiredBody({
        detail: { code: "PASSWORD_CHANGE_REQUIRED", message: "x" },
        error_code: "HTTP_403",
      }),
    ).toBe(true);
  });

  it.each([
    ["detail là chuỗi", { detail: "PASSWORD_CHANGE_REQUIRED" }],
    ["mã khác", { detail: { code: "MFA_REQUIRED" } }],
    ["mã chỉ ở error_code", { error_code: "PASSWORD_CHANGE_REQUIRED" }],
    ["detail null", { detail: null }],
    ["null", null],
    ["chuỗi", "PASSWORD_CHANGE_REQUIRED"],
    ["undefined", undefined],
  ])("không nhận: %s", (_ten, body) => {
    expect(isPasswordChangeRequiredBody(body)).toBe(false);
  });
});

/**
 * Vị từ MỘT nguồn cho interceptor (`client.ts`) và truy vấn menu (`useNavigationPermissions`): phải đủ CẢ HAI — status 403 VÀ thân
 * mang mã. Mỗi ca âm chỉ vi phạm một vế (hoặc một dạng lỗi lạ), để gỡ riêng vế nào cũng đỏ đúng ca của nó.
 */
describe("isPasswordChangeRequiredError", () => {
  const THAN_DUNG = { detail: { code: "PASSWORD_CHANGE_REQUIRED", message: "x" }, error_code: "HTTP_403" };

  it("nhận lỗi 403 mang mã PASSWORD_CHANGE_REQUIRED", () => {
    expect(isPasswordChangeRequiredError({ response: { status: 403, data: THAN_DUNG } })).toBe(true);
  });

  it.each([
    ["403 không mã (detail là chuỗi)", { response: { status: 403, data: { detail: "Forbidden" } } }],
    ["403 mã khác", { response: { status: 403, data: { detail: { code: "MFA_REQUIRED" } } } }],
    ["đúng mã nhưng status 401", { response: { status: 401, data: THAN_DUNG } }],
    ["đúng mã nhưng status 404", { response: { status: 404, data: THAN_DUNG } }],
    ["đúng mã nhưng status 500", { response: { status: 500, data: THAN_DUNG } }],
    ["lỗi mạng (không có response)", { message: "Network Error" }],
    ["response là null", { response: null }],
    ["Error thường", new Error("boom")],
    ["null", null],
    ["undefined", undefined],
    ["chuỗi", "PASSWORD_CHANGE_REQUIRED"],
  ])("không nhận: %s", (_ten, loi) => {
    expect(isPasswordChangeRequiredError(loi)).toBe(false);
  });
});

describe("trang đích", () => {
  it("là trang CÓ form đổi mật khẩu, không phải route /settings/change-password (không tồn tại)", () => {
    expect(FORCED_PASSWORD_CHANGE_PATH).toBe("/settings");
    expect(FORCED_PASSWORD_CHANGE_URL).toBe("/settings?forced=true");
  });

  it.each([
    ["/settings", true],
    ["/settings/security", false],
    ["/settings/change-password", false],
    ["/leads", false],
    [null, false],
  ])("isOnForcedPasswordChangePage(%s) = %s", (pathname, expected) => {
    expect(isOnForcedPasswordChangePage(pathname)).toBe(expected);
  });
});
