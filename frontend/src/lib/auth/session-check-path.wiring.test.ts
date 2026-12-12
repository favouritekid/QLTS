// @vitest-environment jsdom
/**
 * Gói socket việc 1 lượt 5 (T1/T2 — owner chốt 12-12-2026, "Chọn 1 — để máy chủ kiểm cookie"): đích rời trang của mọi hẹn
 * giờ đăng xuất trễ (`SESSION_CHECK_PATH`) phải là route ĐƯỢC BẢO VỆ có gọi `/users/me` ở phía máy chủ ở MỖI lần tải, kể cả
 * khi access token còn hạn.
 *
 * Đo ở tầng nối (wiring), không ở hàm phụ:
 *  - proxy THẬT (`proxy.ts`) với `NextRequest` tới đúng đường dẫn của hằng;
 *  - trang THẬT tìm theo đường dẫn của hằng (`import.meta.glob` mọi `page.tsx`, bỏ đoạn nhóm `(…)`), chạy thành phần máy chủ
 *    của nó tới chỗ nhận dữ liệu người dùng — qua `serverApi` THẬT, `serverFetch` THẬT; chỉ giả `fetch` (máy chủ API),
 *    `next/headers` (cookie / header của request) và `redirect` của Next (ném ngoại lệ mang đích, như Next thật cắt luồng).
 * Đổi hằng sang một route không kiểm phiên (vd `/` — công khai, chuyển sang `/tuyen-sinh`) ⇒ ca W1 / W3 ĐỎ.
 *
 * Hai ca đối xứng của owner, ghép từ các mắt xích:
 *  - cookie B CÒN hiệu lực: W2 (proxy cho đi tiếp, không xoá cookie) + W3 (trang dựng với người dùng máy chủ trả) ⇒ B vào
 *    được trang và giữ phiên;
 *  - cookie A ĐÃ thu hồi, access CÒN hạn: W2 (proxy cho đi tiếp — không tự kết luận gì) + W4 (máy chủ 401 ⇒ sang
 *    `/session-refresh?…&source=server_401`) + W5 (proxy KHÔNG shortcut trang cứu phiên dù token còn hạn) ⇒ trang cứu phiên
 *    gọi refresh; refresh 401 ⇒ lối xoá cookie hiện có — ca có sẵn `SessionRefreshBootstrap.test.tsx` "refresh 401 → sang
 *    /login?force_login=true kèm return-url".
 * Lỗi mạng / 5xx: W-mang, W-5xx (trang NÉM, không chuyển hướng, không xoá gì) + W-thu-lai (màn lỗi của route có nút thử lại).
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const st = vi.hoisted(() => ({ cookie: "", pathname: null as string | null }));

vi.mock("next/headers", () => ({
  cookies: async () => ({ toString: () => st.cookie, get: () => undefined }),
  headers: async () => ({
    get: (name: string) => (name.toLowerCase() === "x-qlts-pathname" ? st.pathname : null),
  }),
}));

vi.mock("next/navigation", () => ({
  redirect: (den: string) => {
    throw new Error(`REDIRECT:${den}`);
  },
  unstable_rethrow: (error: unknown) => {
    throw error;
  },
}));

// Thành phần client của trang Hồ sơ: ca chỉ cần phần tử nhận `initialUser`, không vẽ nó (tránh nạp cả cây giao diện).
vi.mock("@/app/(dashboard)/profile/_components/ProfileClient", () => ({ ProfileClient: () => null }));

import { proxy } from "@/proxy";

import { SESSION_CHECK_PATH } from "./session-check-path";

const BASE = "https://qlts.tnpc.edu.vn";
const COOKIE_PHIEN_B = "access_token=cua-phien-b; csrf_token=csrf-b";
const NGUOI_B = { id: 99, username: "officer99", role: "officer" };

/** JWT không ký (proxy chỉ đọc phần thân, không kiểm chữ ký) — cùng khuôn `proxy.test.ts`. */
function makeToken(payload: Record<string, unknown>): string {
  const b64 = (obj: unknown) =>
    Buffer.from(JSON.stringify(obj)).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64(payload)}.sig`;
}

function accessToken(expiresInSeconds: number, role: string): string {
  return makeToken({
    sub: "nguoi-thu",
    user_id: 99,
    role,
    type: "access",
    exp: Math.floor(Date.now() / 1000) + expiresInSeconds,
  });
}

function requestTo(path: string, token?: string): NextRequest {
  const req = new NextRequest(new URL(path, BASE));
  if (token) req.cookies.set("access_token", token);
  return req;
}

type PageModule = { default: (props?: unknown) => unknown };

/** Mọi `page.tsx` của App Router — nạp lười, chỉ trang khớp hằng mới được nạp. */
const PAGE_MODULES = import.meta.glob<PageModule>("/src/app/**/page.tsx");

/** Đường dẫn URL của một `page.tsx`: bỏ `/src/app`, bỏ `/page.tsx`, bỏ đoạn nhóm `(…)`. */
function routeOf(file: string): string {
  const segments = file
    .replace(/^\/src\/app/, "")
    .replace(/\/page\.tsx$/, "")
    .split("/")
    .filter((segment) => segment !== "" && !/^\(.*\)$/.test(segment));
  return `/${segments.join("/")}`;
}

function sessionCheckPageFile(): string {
  const matches = Object.keys(PAGE_MODULES).filter((file) => routeOf(file) === SESSION_CHECK_PATH);
  expect(matches, `tiền đề: đúng MỘT trang cho ${SESSION_CHECK_PATH}`).toHaveLength(1);
  return matches[0];
}

function isElement(value: unknown): value is { type: unknown; props: Record<string, unknown> } {
  return typeof value === "object" && value !== null && "props" in value && "type" in value;
}

/**
 * Chạy thành phần máy chủ của trang kiểm phiên tới phần tử nhận `initialUser` (bản `/users/me` máy chủ lấy); trả bản ấy.
 * Hàm `async` trả một GIÁ TRỊ (không trả promise trần nào còn treo).
 */
async function runSessionCheckPage(): Promise<unknown> {
  const page = await PAGE_MODULES[sessionCheckPageFile()]();
  let node: unknown = await page.default();
  for (let depth = 0; depth < 8; depth++) {
    if (!isElement(node)) break;
    if ("initialUser" in node.props) return node.props.initialUser;
    node = typeof node.type === "function" ? await (node.type as (p: unknown) => unknown)(node.props) : node.props.children;
  }
  throw new Error("KHONG_THAY_PHAN_TU_NHAN_initialUser");
}

const fetchMock = vi.fn();

beforeEach(() => {
  vi.stubEnv("BACKEND_INTERNAL_URL", "http://backend:8000");
  vi.stubGlobal("fetch", fetchMock);
  st.cookie = COOKIE_PHIEN_B;
  // Proxy chuyển tiếp đường dẫn của request (W2 đo) — trang dùng nó làm return-url khi máy chủ từ chối.
  st.pathname = SESSION_CHECK_PATH;
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("route kiểm phiên — proxy THẬT", () => {
  it("W1: không có cookie access ⇒ proxy KHÔNG coi là công khai: 307 sang /session-refresh kèm return-url", async () => {
    const res = await proxy(requestTo(SESSION_CHECK_PATH));

    expect(res.status).toBe(307);
    const location = new URL(res.headers.get("location") ?? "", BASE);
    expect(location.pathname).toBe("/session-refresh");
    expect(location.searchParams.get("redirect")).toBe(SESSION_CHECK_PATH);
  });

  it.each(["admin", "manager", "accountant", "officer", "collaborator", "user"])(
    "W2: access CÒN hạn (vai %s) ⇒ cho đi tiếp tới trang (200), chuyển tiếp x-qlts-pathname, KHÔNG xoá cookie nào",
    async (vai) => {
      const res = await proxy(requestTo(SESSION_CHECK_PATH, accessToken(600, vai)));

      expect(res.status).toBe(200);
      expect(res.headers.get("location")).toBeNull();
      expect(res.headers.get("x-middleware-request-x-qlts-pathname")).toBe(SESSION_CHECK_PATH);
      expect(res.headers.get("set-cookie") ?? "").not.toMatch(/(access_token|refresh_token|csrf_token)=;/);
    },
  );

  it("W5: trang cứu phiên do máy chủ từ chối (source=server_401) ⇒ proxy KHÔNG shortcut dù access còn hạn (200)", async () => {
    const den = `/session-refresh?${new URLSearchParams({ redirect: SESSION_CHECK_PATH, source: "server_401" })}`;
    const res = await proxy(requestTo(den, accessToken(600, "officer")));

    expect(res.status).toBe(200);
    expect(res.headers.get("location")).toBeNull();
  });
});

describe("route kiểm phiên — trang THẬT gọi /users/me phía máy chủ", () => {
  it("W3: máy chủ nhận cookie (phiên B còn hiệu lực) ⇒ trang dựng với đúng người máy chủ trả, gọi /api/users/me bằng cookie của request", async () => {
    fetchMock.mockResolvedValue({ ok: true, status: 200, json: async () => NGUOI_B });

    const nguoiDung = await runSessionCheckPage();

    expect(nguoiDung).toEqual(NGUOI_B);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, { headers: Record<string, string>; cache?: string }];
    expect(new URL(url).pathname).toBe("/api/users/me");
    expect(init.headers.Cookie).toBe(COOKIE_PHIEN_B);
    expect(init.cache).toBe("no-store");
  });

  it("W4: máy chủ từ chối cookie (phiên A đã thu hồi — 401) ⇒ sang /session-refresh?redirect=<route>&source=server_401", async () => {
    fetchMock.mockResolvedValue({ ok: false, status: 401, text: async () => "{}" });

    const den = `/session-refresh?${new URLSearchParams({ redirect: SESSION_CHECK_PATH, source: "server_401" })}`;
    await expect(runSessionCheckPage()).rejects.toThrow(`REDIRECT:${den}`);
  });

  it("W-mang: lỗi mạng tới máy chủ API ⇒ trang NÉM (màn lỗi), KHÔNG chuyển hướng — không bước nào xoá cookie", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));

    const loi = await runSessionCheckPage().then(
      () => null,
      (error: unknown) => error,
    );

    expect(String(loi)).toMatch(/Backend unavailable/);
    expect(String(loi)).not.toMatch(/REDIRECT:/);
  });

  it("W-5xx: máy chủ API trả 503 ⇒ trang NÉM (màn lỗi), KHÔNG chuyển hướng", async () => {
    fetchMock.mockResolvedValue({ ok: false, status: 503, text: async () => '{"detail":"Auth state unavailable"}' });

    const loi = await runSessionCheckPage().then(
      () => null,
      (error: unknown) => error,
    );

    expect(String(loi)).toMatch(/API Error \(503\)/);
    expect(String(loi)).not.toMatch(/REDIRECT:/);
  });

  it("W-thu-lai: route kiểm phiên có màn lỗi riêng với nút thử lại (error.tsx gọi reset)", () => {
    const tepLoi = sessionCheckPageFile().replace(/^\//, "").replace(/page\.tsx$/, "error.tsx");
    const nguon = readFileSync(join(process.cwd(), tepLoi), "utf8");

    expect(nguon).toMatch(/onRetry=\{reset\}/);
  });
});
