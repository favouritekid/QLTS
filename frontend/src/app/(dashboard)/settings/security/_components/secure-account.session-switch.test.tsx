// @vitest-environment jsdom
/**
 * Việc 1 lượt 2, bước 8 (I16, SW13 / SW14) — "Bảo mật tài khoản" thu hồi MỌI phiên (`relogin_required: true`) ⇒ hai màn
 * (Cài đặt › Bảo mật, Lịch sử đăng nhập) ghi dấu "người đang hiện" NGAY trong `onSuccess`, TRƯỚC hẹn giờ 2 giây — lúc trang
 * còn hiện người cũ. Đo ĐÚNG lúc `location.assign` được gọi, không đo cuối ca. Không đặt dấu sẵn.
 *
 * Chỉ thay lớp mạng `api` (hàm trả theo đường dẫn), router, toast, banner.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

const apiGet = vi.hoisted(() => vi.fn());
const apiPost = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/settings/security",
}));

vi.mock("sonner", () => ({
  toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}));

vi.mock("@/components/layouts/SecurityBanner", () => ({
  triggerBannerCheck: vi.fn(),
  triggerSuspiciousLoginBanner: vi.fn(),
  SecurityBanner: () => null,
}));

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children?: ReactNode }) => <a href={href}>{children}</a>,
}));

vi.mock("@/lib/api/client", async () => {
  const flags = await import("@/lib/api/session-flags");
  return {
    api: { get: apiGet, post: apiPost, delete: vi.fn() },
    setApiLoggedOut: vi.fn(),
    isApiLoggedOut: () => false,
    requestSessionStamp: () => flags.captureSessionStamp(),
    readStampOnConfig: () => null,
  };
});

import { useAuthStore } from "@/lib/stores/auth.store";
import { KHOA_DAU_NGUOI_HIEN, caiLocationGia, nguoiMau, type LanDieuHuong } from "@/test/phien-luot2";
import type { LoginHistoryItem } from "@/types/security";

import { SecurityClient } from "./SecurityClient";
import { LoginHistoryClient } from "../../login-history/_components/LoginHistoryClient";

const dangNgo: LoginHistoryItem = {
  id: 501,
  login_at: "2026-12-15T01:00:00Z",
  ip_address: "203.0.113.5",
  country: null,
  city: null,
  device_type: "desktop",
  browser: "Firefox",
  os: "Linux",
  is_new_ip: true,
  is_new_device: true,
  is_new_location: false,
  risk_score: 80,
  is_suspicious: true,
  user_response: null,
  responded_at: null,
};

let nhatKy: LanDieuHuong[];
let goLai: () => void;

function dung(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  ({ nhatKy, goLai } = caiLocationGia("http://localhost/settings/security"));
  window.localStorage.clear();
  window.sessionStorage.clear();
  useAuthStore.setState({ user: nguoiMau(7), isAuthenticated: true });
  apiGet.mockReset();
  apiPost.mockReset();
  apiGet.mockImplementation(async (url: string) => {
    if (url.includes("login-history")) return { data: { total: 1, items: [dangNgo] } };
    if (url.includes("users/me")) return { data: nguoiMau(7) };
    return { data: { sessions: [], total: 0, current_session_id: null, items: [] } };
  });
  apiPost.mockImplementation(async (url: string) => {
    if (url.includes("secure-account")) {
      return { data: { message: "ok", sessions_revoked: 3, relogin_required: true } };
    }
    return { data: {} };
  });
});

afterEach(() => {
  goLai();
});

async function baoMatNgay() {
  // Màn Bảo mật có thể hiện cùng một lần đăng nhập ở hai mục (đáng ngờ + lịch sử) — bấm nút đầu tiên.
  fireEvent.click((await screen.findAllByRole("button", { name: /Không phải tôi/ }))[0]);
  fireEvent.click(await screen.findByRole("button", { name: "Bảo mật ngay" }));
}

describe("Bảo mật tài khoản thu hồi mọi phiên ⇒ dấu có trước lúc rời trang", () => {
  it("SW13: Cài đặt › Bảo mật — lúc location.assign được gọi (sau 2 giây), dấu người đang hiện = '7'", async () => {
    dung(<SecurityClient initialSessionsData={{ sessions: [], total: 0, current_session_id: null }} />);

    await baoMatNgay();

    await waitFor(() => expect(nhatKy.filter((l) => l.kieu === "assign")).toHaveLength(1), { timeout: 4000 });
    expect(nhatKy.filter((l) => l.kieu === "assign")[0].dau).toBe("7");
    expect(window.sessionStorage.getItem(KHOA_DAU_NGUOI_HIEN)).toBe("7");
  });

  it("SW14: Lịch sử đăng nhập — lúc location.assign được gọi (sau 2 giây), dấu người đang hiện = '7'", async () => {
    dung(<LoginHistoryClient />);

    await baoMatNgay();

    await waitFor(() => expect(nhatKy.filter((l) => l.kieu === "assign")).toHaveLength(1), { timeout: 4000 });
    expect(nhatKy.filter((l) => l.kieu === "assign")[0].dau).toBe("7");
  });
});
