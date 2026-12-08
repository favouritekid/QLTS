/**
 * K6 (Codex, gói thu hẹp menu 03-12-2026) — `dashboard/page.tsx` (lớp phụ sau proxy): chỉ Admin ở lại trang quản trị (Quản lý
 * rời đi từ owner 05-12-2026 (a) — trang này gọi thống kê người dùng mà máy chủ từ chối Quản lý);
 * mọi vai khác về TRANG CHỦ CỦA CHÍNH VAI ấy. Trước đây tất cả vai ngoài hai vai đó bị đẩy sang `/dashboard/officer` — kể cả vai
 * "user" và vai lạ, nơi chỉ hiện "Không có quyền truy cập".
 *
 * Chạy thân trang THẬT: `DashboardPage()` trả phần tử `<Suspense>` bọc thành phần máy chủ bất đồng bộ; ta gọi thẳng thành phần
 * ấy. `redirect` của Next giả bằng ngoại lệ mang đích (Next thật cũng ném để cắt luồng). Kỳ vọng viết TAY.
 *
 * Nợ K3 (Codex, gói gộp 3 phần, 08-12-2026): thứ tự "chuyển hướng TRƯỚC, gọi thống kê SAU" (`page.tsx`) từng KHÔNG ca nào khoá —
 * hàm thống kê giả luôn trả bình thường nên biến thể "gọi thống kê rồi mới chuyển hướng" vẫn xanh, trong khi máy chủ thật trả
 * 403 cho `GET /api/admin/users/statistics` với mọi vai ngoài Admin (đó chính là lý do Quản lý bị rẽ). Nay hàm giả mô phỏng đúng
 * máy chủ: gọi với vai khác Admin ⇒ NÉM; mọi lần gọi đều được ĐẾM (khoá thêm biến thể nuốt lỗi `.catch(() => …)` — nuốt xong
 * thì ném không còn thấy, chỉ bộ đếm thấy).
 */
import { describe, expect, it, vi } from "vitest";

const st = vi.hoisted(() => ({
  nguoiDung: null as { role?: unknown } | null,
  soLanGoiThongKe: 0,
  cookie: "access_token=gia; refresh_token=gia",
}));

vi.mock("next/navigation", () => ({
  redirect: (den: string) => {
    throw new Error(`REDIRECT:${den}`);
  },
}));
// Cookie giả KHÔNG RỖNG (`st.cookie`; Codex 08-12-2026, nợ b): trước đây `toString: () => ""` ⇒ biến thể "có cookie thì tải trước thống
// kê" (`if (cookieHeader) await getCachedUserStatistics(cookieHeader)` đặt TRƯỚC chuyển hướng) không bao giờ chạy trong test và vẫn
// xanh, trong khi phiên thật luôn có cookie. Giá trị là chuỗi tuỳ ý, chỉ cần truthy.
vi.mock("next/headers", () => ({ cookies: async () => ({ toString: () => st.cookie }) }));
vi.mock("@/lib/api/server", () => ({
  serverApi: { users: { getCurrentUser: async () => st.nguoiDung } },
}));
// Giả đúng máy chủ thật: thống kê người dùng chỉ Admin được xem (Quản lý và mọi vai khác ⇒ 403). Gọi với vai khác Admin ⇒ NÉM
// (kèm vai, để thông báo đỏ nói rõ ai bị gọi); mọi lần gọi, thành hay bại, đều được đếm.
vi.mock("@/lib/api/cached-data", () => ({
  getCachedUserStatistics: async () => {
    st.soLanGoiThongKe += 1;
    if (st.nguoiDung?.role !== "admin") {
      throw new Error(`THONG_KE_BI_GOI_VOI_VAI:${JSON.stringify(st.nguoiDung?.role ?? null)}`);
    }
    return {};
  },
}));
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
  st.soLanGoiThongKe = 0;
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
    // Owner 05-12-2026 (a): Quản lý cũng bị rẽ — lớp phụ sau proxy; trang này gọi `/api/admin/users/statistics` (403 với Quản lý).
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

  it("Admin ở lại trang quản trị (không chuyển hướng) — vai duy nhất từ owner 05-12", async () => {
    expect(await chayTrang({ role: "admin" })).toBe(KHONG_CHUYEN);
  });
});

// Nợ K3 (Codex 08-12-2026) — thứ tự "chuyển hướng TRƯỚC, gọi thống kê SAU". Mỗi ca khoá ĐÚNG MỘT bất biến: bộ đếm lần gọi hàm
// thống kê. (Đích chuyển hướng đã có ca riêng ở trên; hàm giả còn NÉM với vai khác Admin nên các ca trên cũng đỏ khi thứ tự bị đảo
// — nhưng chỉ bộ đếm thấy biến thể nuốt lỗi của lần gọi sớm.)
describe("dashboard/page.tsx — chuyển hướng TRƯỚC, gọi thống kê SAU (nợ K3)", () => {
  const VAI_KHAC_ADMIN: Array<[ten: string, nguoiDung: { role?: unknown } | null]> = [
    ["officer", { role: "officer" }],
    ["manager", { role: "manager" }],
    ["accountant", { role: "accountant" }],
    ["collaborator", { role: "collaborator" }],
    ["user", { role: "user" }],
    ["lạ vai_tu_tao", { role: "vai_tu_tao" }],
    ["không có người dùng (null)", null],
    ['claim mảng ["admin"]', { role: ["admin"] }],
  ];

  it.each(VAI_KHAC_ADMIN)("vai %s: hàm thống kê KHÔNG bị gọi lần nào (máy chủ thật trả 403 cho vai này)", async (_ten, nguoiDung) => {
    await chayTrang(nguoiDung);
    expect(st.soLanGoiThongKe).toBe(0);
  });

  it("đối chứng dương: Admin ở lại ⇒ hàm thống kê được gọi ĐÚNG MỘT lần (bộ đếm nối thật vào trang, không xanh rỗng)", async () => {
    await chayTrang({ role: "admin" });
    expect(st.soLanGoiThongKe).toBe(1);
  });
});
