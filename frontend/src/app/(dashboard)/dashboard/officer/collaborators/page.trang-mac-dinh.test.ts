/**
 * K6 (Codex, gói thu hẹp menu 03-12-2026) — trang "Cộng tác viên của cán bộ": chỉ cán bộ ở lại; vai khác về TRANG CHỦ CỦA CHÍNH
 * VAI ấy (một bảng `homePathForRole`). Trước đây chỉ Cộng tác viên có đích riêng, mọi vai khác về `/dashboard`.
 *
 * Cùng khuôn với `dashboard/page.trang-mac-dinh.test.ts`: gọi thẳng thành phần máy chủ bên trong `<Suspense>`; `redirect` giả bằng
 * ngoại lệ mang đích. Kỳ vọng viết TAY.
 */
import { describe, expect, it, vi } from "vitest";

const st = vi.hoisted(() => ({ nguoiDung: null as { role?: unknown } | null }));

vi.mock("next/navigation", () => ({
  redirect: (den: string) => {
    throw new Error(`REDIRECT:${den}`);
  },
}));
vi.mock("@/lib/api/server", () => ({
  serverApi: {
    users: { getCurrentUser: async () => st.nguoiDung },
    admin: { collaborators: { getCollaborators: async () => ({}) } },
  },
}));
vi.mock("./_components/OfficerCollaboratorsClient", () => ({ OfficerCollaboratorsClient: () => null }));

import OfficerCollaboratorsPage from "./page";

const KHONG_CHUYEN = "(không chuyển hướng)";

/** Chạy thành phần máy chủ bên trong `<Suspense>`; trả đích chuyển hướng ("REDIRECT:…") hoặc `KHONG_CHUYEN`. */
async function chayTrang(nguoiDung: { role?: unknown } | null): Promise<string> {
  st.nguoiDung = nguoiDung;
  const goc = OfficerCollaboratorsPage() as unknown as { props: { children: { type: () => Promise<unknown> } } };
  try {
    await goc.props.children.type();
    return KHONG_CHUYEN;
  } catch (loi) {
    return (loi as Error).message;
  }
}

describe("officer/collaborators/page.tsx — vai ngoài cán bộ về trang chủ của chính vai ấy (K6)", () => {
  it("cán bộ ở lại trang (không chuyển hướng)", async () => {
    expect(await chayTrang({ role: "officer" })).toBe(KHONG_CHUYEN);
  });

  it.each([
    ["admin", "REDIRECT:/dashboard"],
    ["manager", "REDIRECT:/dashboard/officer"], // R-owner 05-12-2026 (a) (cũ: /dashboard — trang 403 với Quản lý)
    ["accountant", "REDIRECT:/finance"], // R138 (cũ: /dashboard/officer — trang đó chặn Kế toán)
    ["collaborator", "REDIRECT:/ctv"],
    ["user", "REDIRECT:/notifications"],
  ])("vai %s ⇒ %s", async (vai, ketQua) => {
    expect(await chayTrang({ role: vai })).toBe(ketQua);
  });

  it.each(["vai_tu_tao", "", "ADMIN"])("vai lạ %j ⇒ REDIRECT:/profile", async (vai) => {
    expect(await chayTrang({ role: vai })).toBe("REDIRECT:/profile");
  });

  it("không có người dùng (getCurrentUser trả null) ⇒ REDIRECT:/profile", async () => {
    expect(await chayTrang(null)).toBe("REDIRECT:/profile");
  });
});
