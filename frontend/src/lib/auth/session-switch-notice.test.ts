// @vitest-environment jsdom
/**
 * Việc 1 lượt 2, bước 8 (I16 / W4.4) — dấu "người đang hiện" + chế độ chuyển phiên.
 *
 * Dấu `sessionStorage.qlts_shown_user` được ghi ở MỌI lối rời trang vì phiên đổi / mất (qua `clearClientAuthState`, listener
 * kỷ nguyên, hai màn Bảo mật), TRƯỚC khi kho bị dọn. Tài liệu SAU đọc dấu MỘT lần lúc nạp mô-đun ⇒ ở chế độ chuyển (không tin
 * người trong kho chung), và `ProfileClient` báo "đã chuyển sang tài khoản khác" nếu người mới khác người cũ.
 *
 * Mỗi ca nạp lại mô-đun (`vi.resetModules` + `import` động): trạng thái chế độ sống ở cấp mô-đun, và "tài liệu mới" = nạp lại.
 */
import { describe, it, expect, vi, beforeEach } from "vitest";

import { KHOA_DAU_NGUOI_HIEN, caiLocationGia, cacLan, nguoiMau } from "@/test/phien-luot2";

async function napMoi() {
  vi.resetModules();
  const notice = await import("./session-switch-notice");
  const { clearClientAuthState } = await import("./clear-client-auth-state");
  const { hardLogoutSessionMismatch } = await import("./session-identity");
  const { useAuthStore } = await import("@/lib/stores/auth.store");
  return { ...notice, clearClientAuthState, hardLogoutSessionMismatch, useAuthStore };
}

const dau = () => window.sessionStorage.getItem(KHOA_DAU_NGUOI_HIEN);

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("Ghi dấu người đang hiện (I16)", () => {
  it("SW1 / SW17: clearClientAuthState() khi kho có người id 7 ⇒ dấu '7' (ghi TRƯỚC khi kho rỗng)", async () => {
    const m = await napMoi();
    m.useAuthStore.setState({ user: nguoiMau(7), isAuthenticated: true });

    m.clearClientAuthState();

    expect(m.useAuthStore.getState().user).toBeNull();
    expect(dau()).toBe("7");
  });

  it("SW1b: kho rỗng ⇒ dấu '?'; tài liệu kế ở chế độ chuyển nhưng takeShownUserMark() = null (không báo)", async () => {
    const m = await napMoi();
    m.useAuthStore.setState({ user: null, isAuthenticated: false });

    m.clearClientAuthState();
    expect(dau()).toBe("?");

    const sau = await napMoi();
    expect(sau.isSessionSwitchPending()).toBe(true);
    expect(sau.takeShownUserMark()).toBeNull();
  });

  it("SW7: hardLogoutSessionMismatch() khi kho có id 7 ⇒ dấu '7' đã có lúc điều hướng; URL force_login", async () => {
    const { nhatKy, goLai } = caiLocationGia("http://localhost/leads");
    try {
      const m = await napMoi();
      m.useAuthStore.setState({ user: nguoiMau(7), isAuthenticated: true });

      m.hardLogoutSessionMismatch();

      const href = nhatKy.filter((l) => l.kieu === "href");
      expect(href).toHaveLength(1);
      expect(href[0].dau).toBe("7");
      expect(cacLan(nhatKy, "href")[0]).toContain("force_login=true");
    } finally {
      goLai();
    }
  });
});

describe("Chế độ chuyển khi tải tài liệu mới", () => {
  it("SW18: dấu '7' đặt trước khi nạp mô-đun ⇒ isSessionSwitchPending() = true ngay (trước mọi hiệu ứng)", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");

    const m = await napMoi();

    expect(m.isSessionSwitchPending()).toBe(true);
  });

  it("đối chứng: không có dấu ⇒ không ở chế độ chuyển", async () => {
    const m = await napMoi();

    expect(m.isSessionSwitchPending()).toBe(false);
  });
});

describe("Hai lần dọn liên tiếp giữ id đã biết (W4.4 c)", () => {
  it("SW22-a: tài liệu nạp với dấu '7', kho rỗng; clearClientAuthState() ⇒ dấu vẫn '7'", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    const m = await napMoi();
    m.useAuthStore.setState({ user: null, isAuthenticated: false });

    m.clearClientAuthState();

    expect(dau()).toBe("7");
  });

  it("SW22-b: rememberShownUser(7) rồi rememberShownUser(undefined) ⇒ takeShownUserMark() = 7", async () => {
    const m = await napMoi();

    m.rememberShownUser(7);
    m.rememberShownUser(undefined);

    expect(m.takeShownUserMark()).toBe(7);
  });

  it("SW22-c: dấu 7 đã được dùng (take = 7) rồi dọn lần nữa với kho rỗng ⇒ dấu '?', lần take sau = null (không hồi sinh)", async () => {
    const m = await napMoi();

    m.rememberShownUser(7);
    expect(m.takeShownUserMark()).toBe(7);
    m.rememberShownUser(undefined);

    expect(dau()).toBe("?");
    expect(m.takeShownUserMark()).toBeNull();
  });
});

describe("Kết thúc chế độ", () => {
  it("endSessionSwitch() ⇒ hết chế độ chuyển và dấu bị xoá", async () => {
    window.sessionStorage.setItem(KHOA_DAU_NGUOI_HIEN, "7");
    const m = await napMoi();

    m.endSessionSwitch();

    expect(m.isSessionSwitchPending()).toBe(false);
    expect(dau()).toBeNull();
  });
});
