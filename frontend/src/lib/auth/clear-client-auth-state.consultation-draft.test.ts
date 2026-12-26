/**
 * Mọi lối thoát phiên phải bỏ ghi chú tư vấn đang ghi dở: máy dùng chung, và lượt đang đếm không được gửi bằng phiên sau.
 */
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { LOGIN_EPOCH_KEY, setApiLoggedOut } from "@/lib/api/session-flags";
import { useAuthStore } from "@/lib/stores/auth.store";
import { useConsultationDraftStore } from "@/lib/stores/consultation-draft.store";
import type { User } from "@/types/api.types";

import { clearClientAuthState } from "./clear-client-auth-state";
import { handleLoginEpochStorageEvent } from "./login-epoch-listener";

const viTriThat = window.location;
const kho = () => useConsultationDraftStore.getState();

const tabKhacDangNhap = (userId: number) =>
  handleLoginEpochStorageEvent(
    new StorageEvent("storage", {
      key: LOGIN_EPOCH_KEY,
      oldValue: JSON.stringify({ e: "cu", u: 1 }),
      newValue: JSON.stringify({ e: "moi", u: userId }),
    })
  );

beforeEach(() => {
  setApiLoggedOut(false);
  useAuthStore.setState({ user: { id: 1 } as User, isAuthenticated: true });
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: { pathname: "/leads", search: "", href: "" },
  });
  kho().editFields({ userId: 1, leadId: 5, leadName: "Học viên A" }, { notes: "riêng tư" });
});

afterEach(() => {
  Object.defineProperty(window, "location", {
    configurable: true,
    writable: true,
    value: viTriThat,
  });
  setApiLoggedOut(false);
  useConsultationDraftStore.setState({ drafts: {}, openLeadCounts: {} });
  useAuthStore.setState({ user: null, isAuthenticated: false });
});

describe("kho ghi dở khi thoát phiên", () => {
  it("dọn phiên ở tab này ⇒ kho rỗng", () => {
    clearClientAuthState();
    expect(kho().drafts).toEqual({});
  });

  it("tab khác đăng nhập NGƯỜI KHÁC ⇒ kho của tab này rỗng ngay, trước khi trang mới tải xong", () => {
    tabKhacDangNhap(2);
    expect(kho().drafts).toEqual({});
    expect(window.location.href).toBe("/login?force_login=true");
  });

  it("tab khác đăng nhập CÙNG người ⇒ giữ ghi chú", () => {
    tabKhacDangNhap(1);
    expect(Object.values(kho().drafts)).toHaveLength(1);
  });
});
