/**
 * CỔNG DUY NHẤT cho mọi lời gọi HTTP CÓ MANG COOKIE của suite `session` (`session-close-regression.spec.ts`).
 *
 * Vì sao (nợ việc 1, CX-1): Playwright ném lỗi của `APIRequestContext` kèm khối "Call log" in NGUYÊN header
 * của yêu cầu — kể cả `cookie:` — và reporter `list` của CI đưa thông điệp ấy ra log Actions. Kho PUBLIC ⇒ ai
 * cũng đọc được token phiên thật của tài khoản CI. Mọi lời gọi ở đây đi qua `guardedCall` (xem
 * `./safe-api-core`): lỗi gốc bị GIẤU, chỉ còn nhãn bước + tên lớp lỗi.
 *
 * Hợp đồng với spec (khoá TĨNH ở `Backend_FastAPI/tests/unit/test_e2e_credential_contract.py`, lớp
 * `TestKhoaSafeApiSpecPhien`): spec KHÔNG tự chạm bề mặt yêu cầu — không `.request`, không `.ctx`, không
 * `newContext`, không `.fetch(`, không `Cookie:`, không `APIRequest(Context)`, không destructure fixture
 * `request` / `playwright`. Mọi thứ đó nằm Ở ĐÂY. Thêm một lời gọi HTTP mới cho suite ⇒ thêm một hàm ở đây,
 * KHÔNG nới khoá.
 *
 * Đầu vào là NGUỒN (`ApiSource` = `BrowserContext | Page | Principal`), không phải `APIRequestContext`: spec
 * không bao giờ cầm một `APIRequestContext` trần.
 *
 * Phạm vi: chỉ suite `session`. Các suite khác còn gọi `APIRequestContext` trần (NỢ ghi ở bàn giao). Bên trong
 * `loginPrincipal` (`./e2e-fixtures`) lời gọi `GET /api/users/me` có mang cookie của principal cũng đã được
 * bọc bằng `guardedCall`; lời gọi đăng nhập đầu (chưa có cookie) và `verify-mfa` thì chưa (NỢ).
 */
import {
  request as playwrightRequest,
  type APIRequestContext,
  type APIResponse,
  type BrowserContext,
  type Cookie,
  type Page,
  type Request,
} from "@playwright/test";

import {
  API_URL,
  expectOk,
  listActiveOfficers,
  loginPrincipal,
  type OfficerPick,
  type Principal,
} from "./e2e-fixtures";
import { guardedCall } from "./safe-api-core";

export { SafeApiError, guardedCall } from "./safe-api-core";

export const ME_PATH = "/api/users/me";
export const SESSIONS_PATH = "/api/sessions";
export const REFRESH_PATH = "/api/auth/refresh";
const NOTIFICATIONS_PATH = "/api/notifications";

/** Hạn của MỘT lời gọi qua cổng này (bằng `STEP_TIMEOUT_MS` của spec). */
export const SAFE_API_TIMEOUT_MS = 30_000;

/**
 * Nguồn của một lời gọi API: hũ của trình duyệt (`BrowserContext`, hay `Page` — cùng hũ với context của nó) hoặc
 * một principal có hũ RIÊNG. Hũ nào thì cookie ấy đi theo.
 */
export type ApiSource = BrowserContext | Page | Principal;

/** `APIRequestContext` của nguồn. KHÔNG export: spec không được cầm nó. */
function apiOf(source: ApiSource): APIRequestContext {
  if ("ctx" in source) return source.ctx;
  if ("goto" in source) return source.context().request;
  return source.request;
}

type GetOptions = NonNullable<Parameters<APIRequestContext["get"]>[1]>;
type PostOptions = NonNullable<Parameters<APIRequestContext["post"]>[1]>;
type DeleteOptions = NonNullable<Parameters<APIRequestContext["delete"]>[1]>;

/** GET bằng hũ của `source`. Lỗi ⇒ `SafeApiError` (nhãn `step`). */
export function safeGet(
  source: ApiSource,
  url: string,
  step: string,
  options?: GetOptions
): Promise<APIResponse> {
  return guardedCall(step, () => apiOf(source).get(url, options));
}

/** POST bằng hũ của `source`. Lỗi ⇒ `SafeApiError`. */
export function safePost(
  source: ApiSource,
  url: string,
  step: string,
  options?: PostOptions
): Promise<APIResponse> {
  return guardedCall(step, () => apiOf(source).post(url, options));
}

/** DELETE bằng hũ của `source`. Lỗi ⇒ `SafeApiError`. */
export function safeDelete(
  source: ApiSource,
  url: string,
  step: string,
  options?: DeleteOptions
): Promise<APIResponse> {
  return guardedCall(step, () => apiOf(source).delete(url, options));
}

/** Đăng nhập một principal (jar RIÊNG) — nhà máy `APIRequestContext` do cổng này giữ, spec không truyền vào. */
export function safeLoginPrincipal(opts: Parameters<typeof loginPrincipal>[1]): Promise<Principal> {
  return loginPrincipal(playwrightRequest, opts);
}

/** Cán bộ đang hoạt động — `GET` đi qua `safeGet` (hũ của `source`). */
export function safeListActiveOfficers(source: ApiSource): Promise<OfficerPick[]> {
  return listActiveOfficers({
    get: (url: string) => safeGet(source, url, "liệt kê cán bộ đang hoạt động"),
  });
}

// ---------------------------------------------------------------------------
// Hũ cookie của một cookie — chép sang hũ khác / dùng cho hũ RIÊNG
// ---------------------------------------------------------------------------

/** Các trường của một cookie trong hũ — đủ để chép sang hũ khác (`storageState`) hay ghi đè (`addCookies`). */
export type JarCookie = Pick<
  Cookie,
  "name" | "value" | "domain" | "path" | "expires" | "httpOnly" | "secure" | "sameSite"
>;

export function cookieFields(c: JarCookie): JarCookie {
  return {
    name: c.name,
    value: c.value,
    domain: c.domain,
    path: c.path,
    expires: c.expires,
    httpOnly: c.httpOnly,
    secure: c.secure,
    sameSite: c.sameSite,
  };
}

/** Kết quả một lần hỏi bằng hũ riêng chỉ mang MỘT cookie. */
export interface CookieProbe {
  status: number;
  /**
   * `error_code` trong thân JSON khi `status >= 400` (chỉ giữ nếu đúng dạng `[A-Z0-9_]{1,64}`); thân không đọc
   * được ⇒ `"(thân không đọc được)"`; thân không có mã ⇒ `"(không có mã)"`. `undefined` khi status < 400.
   */
  errorCode?: string;
  /** Cookie phiên máy chủ phát lại (khi có) — chỉ giữ trong bộ nhớ, KHÔNG in. */
  access?: JarCookie;
  refresh?: JarCookie;
}

async function readErrorCode(resp: APIResponse): Promise<string> {
  try {
    const body: unknown = await resp.json();
    const code = body && typeof body === "object" ? (body as Record<string, unknown>).error_code : undefined;
    if (code === undefined) return "(không có mã)";
    return typeof code === "string" && /^[A-Z0-9_]{1,64}$/.test(code) ? code : "(mã lạ)";
  } catch {
    return "(thân không đọc được)";
  }
}

/**
 * Gửi `method` `path` từ một `APIRequestContext` RIÊNG mà hũ chỉ có ĐÚNG `cookie` (qua `storageState`; KHÔNG đặt
 * tay header). Hũ riêng ⇒ Set-Cookie của phản hồi không chạm hũ trình duyệt. Không có phản hồi ⇒ `SafeApiError`.
 */
export async function probeWithOnlyCookie(
  cookie: JarCookie,
  method: "GET" | "POST",
  path: string,
  what: string
): Promise<CookieProbe> {
  const ctx = await guardedCall(`${what}: mở hũ riêng`, () =>
    playwrightRequest.newContext({ storageState: { cookies: [cookieFields(cookie)], origins: [] } })
  );
  try {
    const url = `${API_URL}${path}`;
    const resp = await guardedCall(`${what}: ${method} ${path}`, () =>
      method === "GET"
        ? ctx.get(url, { timeout: SAFE_API_TIMEOUT_MS })
        : ctx.post(url, { timeout: SAFE_API_TIMEOUT_MS })
    );
    const status = resp.status();
    const errorCode = status >= 400 ? await readErrorCode(resp) : undefined;
    const jar = (await ctx.storageState()).cookies;
    const pick = (name: string, cookiePath: string) =>
      jar.find((c) => c.name === name && c.path === cookiePath && c.value !== "");
    return { status, errorCode, access: pick("access_token", "/"), refresh: pick("refresh_token", "/api") };
  } finally {
    await ctx.dispose();
  }
}

/** POST `/api/auth/refresh` từ hũ riêng chỉ mang cookie `refresh` (E13, E8). */
export function refreshWithOnlyRefreshCookie(refresh: JarCookie, what: string): Promise<CookieProbe> {
  return probeWithOnlyCookie(refresh, "POST", REFRESH_PATH, what);
}

/** Phản hồi đã đọc xong (giá trị thuần) của `replayRequestWithJar`. */
export interface HeldResponse {
  status: number;
  headersArray: Array<{ name: string; value: string }>;
  headers: Record<string, string>;
  body: Buffer;
}

/**
 * Gửi lại `req` (một yêu cầu trình duyệt đang bị `page.route` giữ) tới máy chủ thật bằng một hũ RIÊNG dựng từ ảnh
 * chụp `cookies`, `maxRedirects: 0`. Hũ riêng ⇒ Set-Cookie của phản hồi KHÔNG chạm hũ trình duyệt lúc hỏi (E0/E2).
 * `headers` do bên gọi dựng (đã bỏ `cookie`): cookie đi từ hũ riêng. Hũ riêng luôn được dọn.
 */
export async function replayRequestWithJar(
  cookies: Cookie[],
  req: Request,
  headers: Record<string, string>,
  what: string
): Promise<HeldResponse> {
  const ctx = await guardedCall(`${what}: mở hũ riêng`, () =>
    playwrightRequest.newContext({
      storageState: { cookies: cookies.map((c) => cookieFields(c)), origins: [] },
    })
  );
  try {
    return await guardedCall(`${what}: gửi lại yêu cầu bằng hũ riêng`, async () => {
      const resp = await ctx.fetch(req, { headers, maxRedirects: 0, timeout: SAFE_API_TIMEOUT_MS });
      return {
        status: resp.status(),
        headersArray: resp.headersArray(),
        headers: resp.headers(),
        body: await resp.body(),
      };
    });
  } finally {
    await ctx.dispose().catch(() => undefined);
  }
}

// ---------------------------------------------------------------------------
// Ba hàm ĐỌC (GET, không xoay gì) — chuyển từ spec, đổi chữ ký sang `ApiSource`
// ---------------------------------------------------------------------------

export interface ServerSessions {
  status: number;
  currentSessionId: number | null;
  rows: Array<{ id: number; refreshJti: string }>;
}

/** `GET /api/sessions` bằng hũ của `source` — phiên SỐNG của người đang đăng nhập (GET, không xoay gì). */
export async function readServerSessions(source: ApiSource): Promise<ServerSessions> {
  const resp = await safeGet(source, `${API_URL}${SESSIONS_PATH}`, `GET ${SESSIONS_PATH}`);
  if (resp.status() !== 200) return { status: resp.status(), currentSessionId: null, rows: [] };
  const body: unknown = await resp.json();
  const b = body && typeof body === "object" ? (body as Record<string, unknown>) : {};
  const rows: Array<{ id: number; refreshJti: string }> = [];
  for (const s of Array.isArray(b.sessions) ? b.sessions : []) {
    if (!s || typeof s !== "object") continue;
    const r = s as Record<string, unknown>;
    if (typeof r.id === "number" && typeof r.refresh_jti === "string") rows.push({ id: r.id, refreshJti: r.refresh_jti });
  }
  return {
    status: 200,
    currentSessionId: typeof b.current_session_id === "number" ? b.current_session_id : null,
    rows,
  };
}

export interface UserIdentity {
  id: number;
  username: string;
  email: string;
  fullName: string;
  unitId: number | null;
  raw: Record<string, unknown>;
}

/** `GET /api/users/me` bằng hũ của `source`; danh tính ĐỌC RA từ phiên. */
export async function readMe(source: ApiSource, what: string): Promise<UserIdentity> {
  const resp = await safeGet(source, `${API_URL}${ME_PATH}`, `${what}: GET ${ME_PATH}`);
  await expectOk(resp, `${what}: GET ${ME_PATH}`, [200]);
  const body: unknown = await resp.json();
  if (!body || typeof body !== "object") {
    throw new Error(`${what}: ${ME_PATH} không trả object`);
  }
  const b = body as Record<string, unknown>;
  if (typeof b.id !== "number" || typeof b.username !== "string") {
    throw new Error(`${what}: ${ME_PATH} thiếu id / username`);
  }
  return {
    id: b.id,
    username: b.username,
    email: typeof b.email === "string" ? b.email : "",
    fullName: typeof b.full_name === "string" ? b.full_name : "",
    unitId: typeof b.unit_id === "number" ? b.unit_id : null,
    raw: b,
  };
}

/**
 * Hộp thư của người trong hũ (GET, không xoay gì): có thông báo của lead `leadId` không, và bao
 * nhiêu thông báo tạo trong 60 phút qua (hạn mức `NOTIFICATION_RATE_LIMIT_PER_HOUR` đếm theo giờ).
 * Chỉ trả số đếm / có-không; so chữ chạy ở đây, không in nội dung. Lỗi mạng ⇒ `{ inboxStatus: "loi" }`
 * (bằng chứng, không phải phép khẳng định — GIỮ như bản cũ).
 */
export async function readInboxEvidence(
  source: ApiSource,
  leadId: number,
  leadName: string
): Promise<Record<string, unknown>> {
  let resp: APIResponse;
  try {
    resp = await safeGet(source, `${API_URL}${NOTIFICATIONS_PATH}?page=1&page_size=100`, "đọc hộp thư");
  } catch {
    return { inboxStatus: "loi" };
  }
  if (resp.status() !== 200) return { inboxStatus: resp.status() };
  const body: unknown = await resp.json().catch(() => null);
  const b = body && typeof body === "object" ? (body as Record<string, unknown>) : {};
  const list = Array.isArray(b.notifications) ? (b.notifications as Array<Record<string, unknown>>) : [];
  const textRe = new RegExp(`#${leadId}(?!\\d)|${leadName}`);
  const linkRe = new RegExp(`/leads/${leadId}(?!\\d)`);
  const str = (v: unknown) => (typeof v === "string" ? v : "");
  const hourAgo = Date.now() - 3_600_000;
  return {
    inboxStatus: 200,
    inboxTotal: typeof b.total_count === "number" ? b.total_count : null,
    inboxHasLead: list.some((n) => textRe.test(`${str(n.title)}\n${str(n.message)}`) || linkRe.test(str(n.link))),
    inboxLastHour: list.filter((n) => {
      const t = Date.parse(str(n.created_at));
      return Number.isFinite(t) && t >= hourAgo;
    }).length,
  };
}
