/**
 * NỢ-1 sau L3b (Codex rà mã L3b) — trang "CTV của tôi" KHÔNG còn luật "chỉ Cán bộ" của riêng nó. Luật ấy là mảnh thứ tư của lớp
 * đường dùng chung (`lib/auth/route-access.ts` — proxy, menu, Ctrl+K, "Gần đây" cùng đọc); cổng trong trang chỉ là cổng PHỤ và hỏi
 * lại ĐÚNG hàm `canRoleOpenPath` của lớp đường (CLAUDE.md §7: một nguồn). Tầng chủ sở hữu: bảng ở `route-access.ts`, proxy gọi nó.
 *
 * Phép đo: thay `canRoleOpenPath` bằng một hàm TA điều khiển, rồi xem trang đi theo hàm ấy chứ không theo vai. Trang còn giữ luật
 * riêng (vd `user.role !== "officer"`, hay `… || role !== "officer"`) ⇒ một trong hai chiều dưới đây ĐỎ.
 *  - chiều mở: lớp đường nói "mở" ⇒ trang không đẩy đi, kể cả Quản lý (luật riêng sẽ đẩy);
 *  - chiều đóng: lớp đường nói "đóng" ⇒ trang đẩy đi, kể cả Cán bộ (luật riêng sẽ để ở lại).
 * Kỳ vọng viết TAY. Bảng đích theo vai (hành vi thật, không giả hàm) ở `page.trang-mac-dinh.test.ts`; lớp đường ≡ proxy ≡ bản chụp
 * máy chủ ở `lib/auth/route-access.test.ts`.
 */
import { describe, expect, it, vi } from "vitest";

const st = vi.hoisted(() => ({
  nguoiDung: null as { role?: unknown } | null,
  /** Hàm thay `canRoleOpenPath`; `null` ⇒ dùng hàm thật. */
  gia: null as null | ((duong: string, vai: unknown) => boolean),
  daHoi: [] as Array<[string, unknown]>,
}));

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
vi.mock("@/lib/auth/route-access", async (importOriginal) => {
  const that = await importOriginal<typeof import("@/lib/auth/route-access")>();
  return {
    ...that,
    canRoleOpenPath: (duong: string, vai: string | null | undefined) => {
      st.daHoi.push([duong, vai]);
      return st.gia === null ? that.canRoleOpenPath(duong, vai) : st.gia(duong, vai);
    },
  };
});

import OfficerCollaboratorsPage from "./page";

const KHONG_CHUYEN = "(không chuyển hướng)";

/** Chạy thành phần máy chủ bên trong `<Suspense>`; trả đích chuyển hướng ("REDIRECT:…") hoặc `KHONG_CHUYEN`. */
async function chayTrang(
  nguoiDung: { role?: unknown } | null,
  gia: null | ((duong: string, vai: unknown) => boolean),
): Promise<string> {
  st.nguoiDung = nguoiDung;
  st.gia = gia;
  st.daHoi = [];
  const goc = OfficerCollaboratorsPage() as unknown as { props: { children: { type: () => Promise<unknown> } } };
  try {
    await goc.props.children.type();
    return KHONG_CHUYEN;
  } catch (loi) {
    return (loi as Error).message;
  }
}

describe("officer/collaborators/page.tsx — cổng PHỤ đọc cùng hàm với lớp đường (NỢ-1)", () => {
  it("lớp đường nói MỞ ⇒ trang không đẩy đi, kể cả Quản lý (trang không giữ luật 'chỉ Cán bộ' riêng)", async () => {
    expect(await chayTrang({ role: "manager" }, () => true)).toBe(KHONG_CHUYEN);
  });

  it("lớp đường nói ĐÓNG ⇒ trang đẩy đi, kể cả Cán bộ — về trang chủ của vai ấy", async () => {
    expect(await chayTrang({ role: "officer" }, () => false)).toBe("REDIRECT:/dashboard/officer");
  });

  it("trang hỏi lớp đường ĐÚNG MỘT lần, về đúng đường 'CTV của tôi' và với đúng vai của người dùng", async () => {
    await chayTrang({ role: "accountant" }, () => true);
    expect(st.daHoi).toEqual([["/dashboard/officer/collaborators", "accountant"]]);
  });

  it("đối chứng: dùng hàm THẬT của lớp đường — Cán bộ ở lại, Quản lý bị đẩy về trang chủ của Quản lý", async () => {
    expect(await chayTrang({ role: "officer" }, null)).toBe(KHONG_CHUYEN);
    expect(await chayTrang({ role: "manager" }, null)).toBe("REDIRECT:/dashboard/officer");
  });
});
