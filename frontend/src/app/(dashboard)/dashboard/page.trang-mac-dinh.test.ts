/**
 * K6 (Codex, gói thu hẹp menu 03-12-2026) — `dashboard/page.tsx` (lớp phụ sau proxy): chỉ Admin ở lại trang quản trị (Quản lý
 * rời đi từ R-owner 05-12-2026 — trang này gọi thống kê người dùng mà máy chủ từ chối Quản lý);
 * mọi vai khác về TRANG CHỦ CỦA CHÍNH VAI ấy. Trước đây tất cả vai ngoài hai vai đó bị đẩy sang `/dashboard/officer` — kể cả vai
 * "user" và vai lạ, nơi chỉ hiện "Không có quyền truy cập".
 *
 * Chạy thân trang THẬT: `DashboardPage()` trả phần tử `<Suspense>` bọc thành phần máy chủ bất đồng bộ; ta gọi thẳng thành phần
 * ấy. `redirect` của Next giả bằng ngoại lệ mang đích (Next thật cũng ném để cắt luồng). Kỳ vọng viết TAY.
 */
import { describe, expect, it, vi } from "vitest";

const st = vi.hoisted(() => ({ nguoiDung: null as { role?: unknown } | null }));

vi.mock("next/navigation", () => ({
  redirect: (den: string) => {
    throw new Error(`REDIRECT:${den}`);
  },
}));
vi.mock("next/headers", () => ({ cookies: async () => ({ toString: () => "" }) }));
vi.mock("@/lib/api/server", () => ({
  serverApi: { users: { getCurrentUser: async () => st.nguoiDung } },
}));
vi.mock("@/lib/api/cached-data", () => ({ getCachedUserStatistics: async () => ({}) }));
vi.mock("./_components/DashboardClient", () => ({ DashboardClient: () => null }));

import DashboardPage from "./page";

const KHONG_CHUYEN = "(không chuyển hướng)";
const CLAIM_KHONG_PHAI_CHUOI: Record<string, unknown> = {
  "số 5": 5,
  'mảng ["admin"]': ["admin"],
};

/** Chạy thành phần máy chủ bên trong `<Suspense>`; trả đích chuyển hướng ("REDIRECT:…") hoặc `KHONG_CHUYEN`. */
async function chayTrang(nguoiDung: { role?: unknown } | null): Promise<string> {
  st.nguoiDung = nguoiDung;
  const goc = DashboardPage() as unknown as { props: { children: { type: () => Promise<unknown> } } };
  try {
    await goc.props.children.type();
    return KHONG_CHUYEN;
  } catch (loi) {
    return (loi as Error).message;
  }
}

describe("dashboard/page.tsx — mỗi vai về trang chủ của chính vai ấy (K6)", () => {
  it.each([
    ["officer", "REDIRECT:/dashboard/officer"],
    // R-owner 05-12-2026 (a): Quản lý cũng bị rẽ — lớp phụ sau proxy; trang này gọi `/api/admin/users/statistics` (403 với Quản lý).
    ["manager", "REDIRECT:/dashboard/officer"],
    ["accountant", "REDIRECT:/finance"], // R138 (cũ: /dashboard/officer — trang đó chặn Kế toán)
    ["collaborator", "REDIRECT:/ctv"],
    ["user", "REDIRECT:/notifications"],
  ])("vai %s ⇒ %s", async (vai, ketQua) => {
    expect(await chayTrang({ role: vai })).toBe(ketQua);
  });

  it.each(["vai_tu_tao", "", "ADMIN", "constructor"])("vai lạ %j ⇒ REDIRECT:/profile", async (vai) => {
    expect(await chayTrang({ role: vai })).toBe("REDIRECT:/profile");
  });

  it("không có người dùng (getCurrentUser trả null) ⇒ REDIRECT:/profile, không bao giờ ở lại trang quản trị", async () => {
    expect(await chayTrang(null)).toBe("REDIRECT:/profile");
  });

  it.each(Object.keys(CLAIM_KHONG_PHAI_CHUOI))("claim vai không phải chuỗi (%s) ⇒ REDIRECT:/profile", async (ten) => {
    expect(await chayTrang({ role: CLAIM_KHONG_PHAI_CHUOI[ten] })).toBe("REDIRECT:/profile");
  });

  it("Admin ở lại trang quản trị (không chuyển hướng) — vai duy nhất từ R-owner 05-12", async () => {
    expect(await chayTrang({ role: "admin" })).toBe(KHONG_CHUYEN);
  });
});
