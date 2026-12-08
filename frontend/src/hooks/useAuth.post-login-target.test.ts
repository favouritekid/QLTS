// @vitest-environment jsdom
/**
 * F131 — đích sau đăng nhập: người bị buộc đổi mật khẩu đi THẲNG tới form.
 *
 * Hai lối đăng nhập thành công (mật khẩu, MFA) phải cùng đi qua
 * `postLoginTarget`; ca cuối khoá chỗ nối — một lối tự tính đích riêng là đỏ.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it, expect } from "vitest";
import { postLoginTarget } from "./useAuth";

describe("postLoginTarget", () => {
  it("cờ bật ⇒ /settings?forced=true, bỏ qua cả ?redirect= hợp lệ", () => {
    expect(
      postLoginTarget(
        { role: "admin", password_reset_required: true },
        "?redirect=%2Fleads%2F42",
      ),
    ).toBe("/settings?forced=true");
  });

  it.each([
    ["officer", "/dashboard/officer"],
    ["collaborator", "/ctv"],
    ["admin", "/dashboard"],
  ])("cờ tắt, không redirect: %s ⇒ %s", (role, expected) => {
    expect(postLoginTarget({ role, password_reset_required: false }, "")).toBe(expected);
  });

  it("cờ tắt + redirect hợp lệ ⇒ giữ redirect như trước", () => {
    expect(
      postLoginTarget({ role: "admin", password_reset_required: false }, "?redirect=%2Fleads%2F42"),
    ).toBe("/leads/42");
  });

  it("cờ vắng (backend cũ) ⇒ như cờ tắt", () => {
    expect(postLoginTarget({ role: "admin" }, "")).toBe("/dashboard");
  });
});

/**
 * K6 (Codex, gói thu hẹp menu 03-12-2026): trước đây vai "user" và vai lạ đều ra `/dashboard`, rồi bị `dashboard/page.tsx` đẩy
 * sang `/dashboard/officer` ("Không có quyền truy cập"). Giờ đích mặc định đọc từ MỘT bảng (`lib/auth/home-path.ts`).
 * Bảng kỳ vọng viết TAY; đối chứng Admin (đích không đổi `/dashboard`) nằm ở khối `postLoginTarget` phía trên. Owner 05-12-2026
 * (a): Quản lý về `/dashboard/officer` (trước đó hàng "manager" ở khối này là đối chứng đích `/dashboard`). R138
 * (04-12-2026): Kế toán về `/finance` — trước đó cũng ra `/dashboard` rồi `/dashboard/officer` ("Không có quyền truy cập").
 */
describe("postLoginTarget — vai user và vai lạ (K6)", () => {
  it.each([
    ["user", "/notifications"],
    ["manager", "/dashboard/officer"], // owner 05-12-2026 (a) (cũ: /dashboard — trang 403 với Quản lý)
    ["accountant", "/finance"],
  ])("cờ tắt, không redirect: %s ⇒ %s", (role, expected) => {
    expect(postLoginTarget({ role, password_reset_required: false }, "")).toBe(expected);
  });

  it.each(["vai_tu_tao", "", "ADMIN", "constructor"])("vai lạ %j, cờ tắt, không redirect ⇒ /profile", (role) => {
    expect(postLoginTarget({ role, password_reset_required: false }, "")).toBe("/profile");
  });

  it("vai user + redirect hợp lệ ⇒ redirect thắng đích mặc định", () => {
    expect(
      postLoginTarget({ role: "user", password_reset_required: false }, "?redirect=%2Fnotifications%2F7"),
    ).toBe("/notifications/7");
  });

  it("vai user bị buộc đổi mật khẩu ⇒ vẫn đi thẳng tới form, không về trang chủ", () => {
    expect(postLoginTarget({ role: "user", password_reset_required: true }, "")).toBe("/settings?forced=true");
  });
});

describe("call site trong useAuth", () => {
  it("cả login lẫn verify-mfa đều điều hướng bằng postLoginTarget, không tự tính đích", () => {
    const nguon = readFileSync(join(process.cwd(), "src/hooks/useAuth.ts"), "utf8");
    const goi = nguon.match(/router\.push\(postLoginTarget\(user, window\.location\.search\)\)/g) ?? [];
    expect(goi).toHaveLength(2);
    // Chỉ còn MỘT chỗ tính defaultPath: bên trong postLoginTarget.
    expect(nguon.match(/const defaultPath =/g) ?? []).toHaveLength(1);
  });
});
