/**
 * K6 (Codex, gói thu hẹp menu 03-12-2026) — proxy THẬT: `/dashboard` là bí danh "trang chủ", rẽ MỘT lần theo vai; người đã đăng
 * nhập mở `/login` cũng về trang chủ của vai.
 *
 * Trước: chỉ cán bộ và Cộng tác viên được rẽ; vai "user" và vai lạ ở lại `/dashboard`, nơi `dashboard/page.tsx` đẩy họ sang
 * `/dashboard/officer` rồi hiện "Không có quyền truy cập". Giờ cả hai nhánh của proxy đọc cùng một bảng (`lib/auth/home-path.ts`).
 *
 * Chạy proxy THẬT với `NextRequest` (khuôn `proxy.test.ts` / `proxy.thu-ky-ngoai-admin.test.ts`). Bảng kỳ vọng VIẾT TAY ở đây,
 * không dẫn xuất từ `home-path.ts`. Bảng ở tầng hàm: `lib/auth/home-path.test.ts`; tầng trang: `page.trang-mac-dinh.test.ts`.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";

import { proxy } from "./proxy";

const BASE = "https://qlts.tnpc.edu.vn";

// U2-K6 (việc 1, lượt 1): ở `/login` proxy nay HỎI máy chủ trước khi chuyển (`GET /api/users/me`); máy chủ giả trả 200 `{id}` —
// phiên sống — để bảng vai → trang chủ dưới đây giữ NGUYÊN kỳ vọng. Các ca `/dashboard` không hỏi máy chủ, giả này vô hại với chúng.
const fetchMock = vi.fn(async () => ({
  status: 200,
  ok: true,
  headers: new Headers(),
  json: async () => ({ id: 25 }),
}));

beforeEach(() => {
  vi.stubEnv("BACKEND_INTERNAL_URL", "http://backend:8000");
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

function makeToken(payload: Record<string, unknown>): string {
  const b64 = (obj: unknown) =>
    Buffer.from(JSON.stringify(obj))
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64(payload)}.sig`;
}

/** `role` là `unknown` có chủ đích: claim trong JWT chưa được xác thực kiểu (`undefined` ⇒ khoá vắng khỏi payload). */
function accessToken(role: unknown): string {
  return makeToken({
    sub: "nguoi-dung-thu",
    user_id: 25,
    role,
    type: "access",
    jti: "jti-trang-mac-dinh",
    exp: Math.floor(Date.now() / 1000) + 600,
  });
}

function requestAs(role: unknown, pathname: string): NextRequest {
  const req = new NextRequest(new URL(pathname, BASE));
  req.cookies.set("access_token", accessToken(role));
  return req;
}

/** Pathname mà phản hồi chuyển hướng tới; không chuyển hướng ⇒ `null`. */
function diDen(res: Response): string | null {
  const dich = res.headers.get("location");
  return dich === null ? null : new URL(dich, BASE).pathname;
}

/** Proxy cho đi tiếp: không chuyển hướng, chuyển tiếp đúng đường cho Server Component. */
function expectPassedThrough(res: Response, pathname: string) {
  expect(res.headers.get("location")).toBeNull();
  expect(res.headers.get("x-middleware-request-x-qlts-pathname")).toBe(pathname);
}

/** Vai → trang chủ, VIẾT TAY. */
const TRANG_CHU: Array<[string, string]> = [
  ["officer", "/dashboard/officer"],
  // R138: Kế toán về `/finance`. Điểm dừng ở đây là NHÁNH `/finance` của chính proxy (`isFinanceRoute` + `FINANCE_ROLES`): nếu nó
  // không cho Kế toán vào thì `/finance` đẩy về `/dashboard`, `/dashboard` lại đẩy về `/finance` — vòng. Hai ca "điểm dừng" và
  // "chuỗi chuyển hướng" bên dưới khoá đúng chỗ đó.
  ["accountant", "/finance"],
  ["collaborator", "/ctv"],
  ["user", "/notifications"],
  ["admin", "/dashboard"],
  // Owner 05-12-2026 (a): Quản lý về `/dashboard/officer` (cũ: `/dashboard` — phía máy chủ Next của trang đó gọi thống kê người dùng,
  // máy chủ trả 403 cho Quản lý ⇒ "Không tải được trang"). Điểm dừng là NHÁNH `/dashboard/officer` của proxy: Quản lý vào được trang đó.
  ["manager", "/dashboard/officer"],
];
/** Vai có trang chủ KHÁC `/dashboard` — bị rẽ khỏi bí danh. */
const BI_RE = TRANG_CHU.filter(([, den]) => den !== "/dashboard");
const O_LAI = ["admin"];
const VAI_LA = ["vai_tu_tao", "", "ADMIN", "constructor", "__proto__"];
const CLAIM_LA: Record<string, unknown> = {
  "vắng mặt": undefined,
  null: null,
  "số 5": 5,
  'mảng ["admin"]': ["admin"],
  "đối tượng rỗng": {},
};
const DICH_DU_PHONG = "/profile";

describe("proxy — /dashboard là bí danh trang chủ: rẽ theo vai (K6)", () => {
  it.each(BI_RE)("vai %s mở /dashboard ⇒ rẽ tới %s", async (vai, den) => {
    const res = await proxy(requestAs(vai, "/dashboard"));
    expect(res.status).toBe(307);
    expect(diDen(res)).toBe(den);
  });

  it.each(VAI_LA)("vai lạ %j mở /dashboard ⇒ rẽ tới trang dự phòng /profile", async (vai) => {
    const res = await proxy(requestAs(vai, "/dashboard"));
    expect(res.status).toBe(307);
    expect(diDen(res)).toBe(DICH_DU_PHONG);
  });

  it.each(Object.keys(CLAIM_LA))("claim vai không phải chuỗi (%s) mở /dashboard ⇒ rẽ tới /profile", async (ten) => {
    const res = await proxy(requestAs(CLAIM_LA[ten], "/dashboard"));
    expect(res.status).toBe(307);
    expect(diDen(res)).toBe(DICH_DU_PHONG);
  });

  // Điểm dừng: Admin có trang chủ = chính `/dashboard` ⇒ phải ở lại. Bỏ điều kiện này thì Admin bị đẩy về chính nó (vòng).
  it.each(O_LAI)("vai %s mở /dashboard ⇒ ở lại, không rẽ (điểm dừng, không tự đẩy về chính nó)", async (vai) => {
    const res = await proxy(requestAs(vai, "/dashboard"));
    expect(res.status).toBe(200);
    expectPassedThrough(res, "/dashboard");
  });

  // Owner 05-12-2026 (a) — wiring: gọi proxy THẬT (không spy). Hai ca tách bất biến: (1) `/dashboard` của Quản lý bị rẽ MỘT lần sang
  // `/dashboard/officer`; (2) KHÔNG còn ở lại `/dashboard` (không có phản hồi 200, không chuyển tiếp `x-qlts-pathname` cho trang cũ).
  it("owner 05-12 — Quản lý mở /dashboard ⇒ 307 tới /dashboard/officer", async () => {
    const res = await proxy(requestAs("manager", "/dashboard"));
    expect(res.status).toBe(307);
    expect(diDen(res)).toBe("/dashboard/officer");
  });

  it("owner 05-12 — Quản lý mở /dashboard ⇒ proxy KHÔNG cho đi tiếp (không 200, không chuyển tiếp x-qlts-pathname)", async () => {
    const res = await proxy(requestAs("manager", "/dashboard"));
    expect(res.status).not.toBe(200);
    expect(res.headers.get("x-middleware-request-x-qlts-pathname")).toBeNull();
  });
});

describe("proxy — người đã đăng nhập mở /login ⇒ về trang chủ của vai (K6)", () => {
  it.each(TRANG_CHU)("vai %s mở /login ⇒ %s", async (vai, den) => {
    const res = await proxy(requestAs(vai, "/login"));
    expect(res.status).toBe(307);
    expect(diDen(res)).toBe(den);
  });

  it.each(VAI_LA)("vai lạ %j mở /login ⇒ trang dự phòng /profile", async (vai) => {
    const res = await proxy(requestAs(vai, "/login"));
    expect(res.status).toBe(307);
    expect(diDen(res)).toBe(DICH_DU_PHONG);
  });

  it.each(Object.keys(CLAIM_LA))("claim vai không phải chuỗi (%s) mở /login ⇒ /profile", async (ten) => {
    const res = await proxy(requestAs(CLAIM_LA[ten], "/login"));
    expect(res.status).toBe(307);
    expect(diDen(res)).toBe(DICH_DU_PHONG);
  });
});

describe("proxy — trang chủ là điểm dừng, không vòng (K6)", () => {
  it.each(TRANG_CHU)("vai %s: trang chủ %s được proxy cho đi tiếp (không rẽ lần hai)", async (vai, den) => {
    const res = await proxy(requestAs(vai, den));
    expectPassedThrough(res, den);
  });

  it.each(VAI_LA)("vai lạ %j: trang dự phòng /profile được proxy cho đi tiếp", async (vai) => {
    const res = await proxy(requestAs(vai, DICH_DU_PHONG));
    expectPassedThrough(res, DICH_DU_PHONG);
  });

  /** Đi theo chuỗi chuyển hướng của proxy THẬT từ `batDau` cho tới khi được cho đi tiếp (hoặc lặp / quá 5 bước). */
  async function theoChuyenHuong(batDau: string, vai: unknown): Promise<string[]> {
    const daDi = [batDau];
    for (let buoc = 0; buoc < 5; buoc++) {
      const den = diDen(await proxy(requestAs(vai, daDi[daDi.length - 1])));
      if (den === null) return daDi;
      daDi.push(den);
      if (new Set(daDi).size !== daDi.length) return daDi;
    }
    return daDi;
  }

  const DICH_CUOI = new Map(TRANG_CHU);

  it.each([...TRANG_CHU.map(([vai]) => vai), ...VAI_LA])(
    "vai %j: chuỗi chuyển hướng từ /login và từ /dashboard dừng sau tối đa 1 bước, không lặp, cùng một đích",
    async (vai) => {
      const dich = DICH_CUOI.get(vai) ?? DICH_DU_PHONG;
      for (const batDau of ["/login", "/dashboard"]) {
        const duong = await theoChuyenHuong(batDau, vai);
        expect(new Set(duong).size, `${batDau}: ${duong.join(" → ")}`).toBe(duong.length);
        expect(duong.length, `${batDau}: ${duong.join(" → ")}`).toBeLessThanOrEqual(2);
        expect(duong[duong.length - 1], `${batDau}: ${duong.join(" → ")}`).toBe(dich);
      }
    },
  );
});
