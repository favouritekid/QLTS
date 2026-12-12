/**
 * Khoá hợp đồng FE của "Bảo mật tài khoản" (F38): backend trả
 * `relogin_required=true` khi đã thu hồi MỌI phiên ⇒ FE phải đưa người dùng đi
 * đăng nhập lại, không tới trang cài đặt. Lượt 5 (gói socket việc 1, owner chốt
 * 12-12-2026, "để máy chủ kiểm cookie"): đích của nhánh `relogin` là route kiểm
 * phiên (`SESSION_CHECK_PATH`) — máy chủ thấy cookie đã thu hồi thì đưa tới đăng
 * nhập; ca đầu đổi lời khẳng định (cũ: `/login?force_login=true`).
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it, expect } from "vitest";
import { secureAccountOutcome } from "./secure-account-outcome";
import { SESSION_CHECK_PATH } from "./session-check-path";

describe("secureAccountOutcome", () => {
  it("relogin_required=true ⇒ tới route kiểm phiên (không còn force_login), câu báo nói phải đăng nhập lại", () => {
    const kq = secureAccountOutcome({ message: "x", sessions_revoked: 3, relogin_required: true });
    expect(kq.next).toEqual({ kind: "relogin", url: SESSION_CHECK_PATH });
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

describe("call site ở hai màn hình Bảo mật tài khoản", () => {
  // Hai ca trên chỉ kiểm phép quyết định, KHÔNG chạm màn hình: một màn hình bỏ
  // qua helper (quay lại câu cứng + `router.push("/settings")`) thì chúng vẫn
  // xanh. Ca này khoá đúng chỗ nối — nhánh `relogin` phải tải trang tới URL của
  // helper, và không còn câu báo cứng nào bỏ qua `relogin_required`.
  const MAN_HINH = [
    "src/app/(dashboard)/settings/security/_components/SecurityClient.tsx",
    "src/app/(dashboard)/settings/login-history/_components/LoginHistoryClient.tsx",
  ];

  // Gói socket việc 1 lượt 2 (owner 12-12-2026): nhánh `relogin` KHÔNG còn tự hẹn giờ `window.location.assign(next.url)`
  // — hẹn giờ ấy không kiểm lại phiên, nên một lần đăng nhập ở tab khác trong 2 s bị `force_login` xoá cookie. Nhánh này
  // nay gọi đúng hàm chung `startSecureAccountRelogin(...)` (hành vi đo ở `secure-account-outcome.relogin.test.ts`).
  // Lượt 3 (A): đối số là dấu phiên lúc GỬI (`sentStamp` do `sendSecureAccountRequest` trả kèm phản hồi), không phải dấu
  // chụp lúc nhận kết quả.
  it.each(MAN_HINH)("%s đi qua secureAccountOutcome; nhánh relogin gọi startSecureAccountRelogin(sentStamp)", (tep) => {
    const nguon = readFileSync(join(process.cwd(), tep), "utf8");
    expect(nguon).toMatch(/secureAccountOutcome\(response\)/);
    expect(nguon).toMatch(/kind === "relogin"\)\s*\{[^}]*?\bstartSecureAccountRelogin\(sentStamp\);\s*return;\s*\}/);
    expect(nguon).not.toMatch(/Đang chuyển đến trang đổi mật khẩu/);
  });

  // Lượt 3 (A + G): lời GỬI đi qua hàm chung — nó chụp dấu phiên NGAY TRƯỚC khi gửi và báo socket tab đang chờ câu trả
  // lời của chính nó. `sentStamp` ở nhánh relogin phải là đúng dấu hàm ấy trả về (lấy từ kết quả của `mutationFn`).
  it.each(MAN_HINH)("%s gửi qua sendSecureAccountRequest và lấy sentStamp từ kết quả của nó", (tep) => {
    const nguon = readFileSync(join(process.cwd(), tep), "utf8");
    expect(nguon).toMatch(/mutationFn:\s*\(loginId: number\)\s*=>\s*sendSecureAccountRequest\(\(\)\s*=>\s*secureAccount\(loginId\)\)/);
    expect(nguon).toMatch(/onSuccess:\s*\(\{\s*response,\s*sentStamp\s*\}\)\s*=>/);
    expect(nguon).not.toMatch(/\bcaptureSessionStamp\b/);
  });

  // Lối tắt bị cấm: màn hình tự đổi `window.location` (hẹn giờ trần cũ, hoặc điều hướng ngay) là đi vòng qua phép quyết
  // lại lúc hẹn giờ chạy. Mọi lần rời trang kiểu tải-toàn-trang ở nhánh relogin phải đi qua hàm chung.
  it.each(MAN_HINH)("%s không tự đổi window.location (không hẹn giờ trần nào)", (tep) => {
    const nguon = readFileSync(join(process.cwd(), tep), "utf8");
    expect(nguon).not.toMatch(/window\.location/);
  });

  // Nhánh giữ phiên (R7: phiên hiện tại CÒN sống) không được dọn phiên: hàm chung chỉ được gọi ĐÚNG MỘT lần, ở nhánh
  // relogin.
  it.each(MAN_HINH)("%s gọi startSecureAccountRelogin(...) đúng một lần (nhánh giữ phiên không dọn phiên)", (tep) => {
    const nguon = readFileSync(join(process.cwd(), tep), "utf8");
    expect(nguon.match(/\bstartSecureAccountRelogin\(/g) ?? []).toHaveLength(1);
    expect(nguon).not.toMatch(/\bclearClientAuthState\b|\bclearAuthAndScheduleForceLogin\b/);
  });

  // F131: nhánh giữ phiên phải tới ĐÚNG đích của helper (form bị buộc), không
  // còn `router.push("/settings")` cứng.
  it.each(MAN_HINH)("%s: nhánh giữ phiên đi tới next.url của helper", (tep) => {
    const nguon = readFileSync(join(process.cwd(), tep), "utf8");
    expect(nguon).toMatch(/router\.push\(next\.url\)/);
    expect(nguon).not.toMatch(/router\.push\("\/settings"\)/);
  });

  // Lượt 4 (T3 — Codex rà phần chênh lần 8 Q-5): hẹn giờ 2 s của nhánh giữ phiên đi qua hàm chung — nó kiểm lại dấu lúc
  // GỬI đúng lúc chạy (hành vi đo ở `SecurityClient.relogin.test.tsx`, ca G2). Màn hình Lịch sử đăng nhập không còn route
  // nào dẫn tới nên không có ca dựng trang — phép khoá tĩnh này là chỗ duy nhất giữ nó đi cùng lối.
  it.each(MAN_HINH)("%s: hẹn giờ của nhánh giữ phiên đi qua startSecureAccountPasswordChange(sentStamp, …), không setTimeout trần", (tep) => {
    const nguon = readFileSync(join(process.cwd(), tep), "utf8");
    expect(nguon).toMatch(
      /\bstartSecureAccountPasswordChange\(sentStamp,\s*\(\)\s*=>\s*\{[^}]*\brouter\.push\(next\.url\);?\s*\}\)/,
    );
    expect(nguon).not.toMatch(/setTimeout\(\(\)\s*=>\s*\{[^}]*\brouter\.push\(next\.url\)/);
  });
});
