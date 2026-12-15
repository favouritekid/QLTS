// src/proxy.ts
/**
 * 🔒 SERVER-SIDE AUTHENTICATION PROXY
 *
 * ✅ SECURITY FIX: Prevents Client-Side Auth Guard vulnerability
 *
 * This proxy runs on the server BEFORE any page is rendered, ensuring:
 * 1. Unauthorized users NEVER receive HTML/data from protected pages
 * 2. Authentication is verified using httpOnly cookies (not localStorage)
 * 3. Role-based access control (RBAC) is enforced server-side
 *
 * IMPORTANT: This middleware MUST run before Server Components render,
 * otherwise sensitive data could leak to unauthorized users.
 */

import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { decodeJWT, isTokenExpired } from "@/lib/auth/jwt-decode";
import { hasAdminAccess, hasFinanceAccess } from "@/lib/config/roles";
import { DASHBOARD_PATH, homePathForRole } from "@/lib/auth/home-path";
import { isAdminRoute, isFinanceRoute, isRoleOnlyRouteAllowed } from "@/lib/auth/route-access";
import {
  buildLoginRedirect,
  isValidRedirect,
  stripRsc,
} from "@/lib/auth/login-redirect";
import { SR_MAX, parseSr, stripSr, withSr } from "@/lib/auth/sr-marker";
import { backendInternalUrl, realClientIpFrom } from "@/lib/api/backend-origin";
import {
  SESSION_CHECK_HEADER,
  SESSION_CHECK_TIMEOUT_MS,
  SESSION_CHECK_UNCONFIRMED,
  monotonicNow,
  type SessionVerdict,
} from "@/lib/auth/session-check";

// ============================================
// 🛣️ ROUTE CONFIGURATION
// ============================================

/**
 * Public routes that don't require authentication
 */
/**
 * Tuổi thọ `refresh_token` phía backend (`REFRESH_TOKEN_EXPIRE_DAYS`, mặc định
 * 30 ngày). Middleware không đọc được cookie đó (Path=/api) nên dùng con số
 * này làm cận trên: access token hết hạn LÂU HƠN mốc này thì refresh_token
 * chắc chắn cũng đã chết, không còn gì để client cứu.
 */
const REFRESH_TOKEN_LIFETIME_MS = 30 * 24 * 60 * 60 * 1000;

/**
 * Trang bootstrap công khai: gọi `/api/auth/refresh` rồi quay lại URL cũ.
 * PHẢI nằm trong `PUBLIC_ROUTE_PREFIXES`, nếu không middleware sẽ tự đá chính
 * nó về /login và tạo vòng lặp.
 */
const SESSION_REFRESH_PATH = "/session-refresh";

const EXACT_PUBLIC_ROUTES = ["/"];

const PUBLIC_ROUTE_PREFIXES = [
  "/login",
  "/register",
  "/register-ctv",
  "/forgot-password",
  "/reset-password",
  "/tuyen-sinh",
  // Admission magic-link confirmation — applicants arrive from email
  // without being logged in. Backend exempts /api/admissions/confirm/*
  // from CSRF; frontend proxy must likewise let the page render.
  "/confirm",
  // PR-CO-2-FE / PR-3E: multi-action magic-link landing (4 actions).
  // Backend exempts /api/v2/admissions/magic-link/* from CSRF; the
  // page itself is candidate-driven and must NOT bounce to /login.
  "/magic-link",
  // SMS Marketing landing (PR-5): /lp/{code} — người nhận tới từ link SMS,
  // KHÔNG đăng nhập. Backend /api/public/sms/* CSRF-exempt; trang phải render.
  "/lp",
  // Trang bootstrap làm mới phiên. Phải công khai: người dùng tới đây CHÍNH VÌ
  // access token đã hết hạn, nếu đòi auth thì middleware đá nó về /login và
  // luồng cứu phiên không bao giờ chạy.
  "/session-refresh",
];

/**
 * Khu quản trị (`/admin*` — Admin, Quản lý) và khu tài chính (`/finance*` — Kế toán, Quản lý, Admin): tiền tố + phép so nằm ở
 * MỘT nơi, `lib/auth/route-access.ts` (`isAdminRoute` / `isFinanceRoute`) — menu gọi lại cùng hàm qua `canRoleOpenPath` (L3b
 * bản 2 D1). Không chép tiền tố về đây (luật tĩnh F-L3b-5 ở `lib/auth/route-access.test.ts`).
 */

/**
 * Routes to skip entirely (browser/devtool auto-requests)
 * These never need auth checks and should not be logged.
 */
const IGNORED_ROUTES = ["/.well-known"];

/** Đích mặc định khi return-url không dùng được. */
const DEFAULT_TARGET = "/dashboard";

/**
 * Đích khi `/login?force_login=true` mà máy chủ xác nhận phiên CÒN SỐNG (Đ1, owner 15-12): người tới đây từ một trang kiểm phiên
 * (sau thông báo, Bảo mật tài khoản, hết phiên…) ⇒ Hồ sơ — trang mọi người đã đăng nhập đều vào được. Bỏ `redirect=`: trang cũ có
 * thể không thuộc quyền người đang giữ cookie (tab khác vừa đăng nhập người khác).
 */
const FORCE_LOGIN_ALIVE_PATH = "/profile";

// ============================================
// 🔐 PROXY LOGIC
// ============================================

/**
 * URL tới trang bootstrap làm mới phiên, kèm return-url nếu nó hợp lệ.
 *
 * Dùng chung cho MỌI nhánh đưa người dùng sang `/session-refresh`. Nếu mỗi
 * nhánh tự dựng URL thì sớm muộn chúng lệch nhau ở đúng chỗ nguy hiểm nhất —
 * việc lọc return-url — và một nhánh quên `isValidRedirect` là một open
 * redirect.
 */
function buildSessionRefreshUrl(
  request: NextRequest,
  returnTo: string,
  at?: string,
): URL {
  const url = new URL(SESSION_REFRESH_PATH, request.url);
  // LỌC trước, strip sau — `stripRsc()` parse qua `new URL()` nên nó biến
  // `//evil.com/x` thành `/x`, tức "rửa" một giá trị ngoại lai thành path nội
  // bộ trông hợp lệ. Đảo thứ tự là mất luôn guard.
  if (isValidRedirect(returnTo)) {
    url.searchParams.set("redirect", stripRsc(returnTo));
  }
  if (at) url.searchParams.set("at", at);
  return url;
}

/**
 * Request này chỉ là PREFETCH của Next router hay là một lần điều hướng thật?
 *
 * 🔴 Vị từ này phải được hỏi TRƯỚC mọi phân loại khác. Một request prefetch mang
 * ĐỒNG THỜI `rsc: 1` và `next-router-prefetch: 1`; nếu kiểm `rsc` trước thì mỗi
 * lần người dùng rê chuột qua một link là một redirect sang `/session-refresh`
 * và một POST `/api/auth/refresh` — trong khi họ còn chưa bấm gì.
 *
 * `next-router-prefetch` nhận **cả `1` lẫn `2`** (Next đổi giá trị theo loại
 * prefetch), và `next-router-segment-prefetch` là dạng riêng của PPR/segment —
 * chỉ cần CÓ MẶT là đủ, không so giá trị.
 */
function isPrefetchRequest(request: NextRequest): boolean {
  const prefetch = request.headers.get("next-router-prefetch");
  if (prefetch === "1" || prefetch === "2") return true;
  return request.headers.get("next-router-segment-prefetch") !== null;
}

/**
 * Trả lời một prefetch mà KHÔNG làm mới phiên.
 *
 * `204` + `no-store`: Next coi đây là cache miss và sẽ thử lại khi người dùng
 * thật sự điều hướng. Không được redirect — redirect ở đây là ép cả cây
 * prefetch đi qua đường cứu phiên.
 */
function prefetchNoStore(): NextResponse {
  return new NextResponse(null, {
    status: 204,
    headers: { "Cache-Control": "private, no-store" },
  });
}

/**
 * Access token có dùng được không — bốn điều kiện, thiếu một là không.
 *
 * `decodeJWT` KHÔNG verify chữ ký (`jwt-decode.ts`), nó chỉ giải mã payload.
 * Nên mọi thứ ta suy ra từ đây chỉ dùng cho quyết định ĐIỀU HƯỚNG, và phải tự
 * kiểm đủ: đúng loại token, còn hạn, và có `jti` để lấy vân tay.
 */
function usableAccessToken(token: string | undefined): { jti: string } | null {
  if (!token) return null;
  const payload = decodeJWT(token) as
    | (ReturnType<typeof decodeJWT> & { type?: string; jti?: string })
    | null;
  if (!payload) return null;
  if (payload.type !== "access") return null;
  if (typeof payload.exp !== "number" || !Number.isFinite(payload.exp)) return null;
  if (isTokenExpired(token)) return null;
  if (typeof payload.jti !== "string" || payload.jti.length === 0) return null;
  return { jti: payload.jti };
}

/**
 * Vân tay của `jti` để so "token đã đổi chưa" mà không lộ chính `jti` lên URL.
 */
async function fingerprintJti(jti: string): Promise<string> {
  const digest = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(jti),
  );
  const bytes = new Uint8Array(digest);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "")
    .slice(0, 16);
}

/**
 * Xử lý chính trang `/session-refresh`.
 *
 * PHẢI chạy trước nhánh public, nếu không trang này rơi vào `next()` chung và
 * cả nắp chống lặp lẫn shortcut đều không bao giờ chạy.
 */
async function handleSessionRefresh(request: NextRequest): Promise<NextResponse> {
  const params = request.nextUrl.searchParams;
  const rawTarget = params.get("redirect");
  const target =
    rawTarget && isValidRedirect(rawTarget) ? stripRsc(rawTarget) : DEFAULT_TARGET;
  const hops = parseSr(target);

  // Nắp chống lặp đứng TRƯỚC mọi nhánh khác — kể cả `source=server_401`. Nếu để
  // sau, nhánh SSR sẽ không bao giờ chạm nắp và một endpoint luôn trả 401 sẽ
  // quay vòng mãi giữa trang và bootstrap.
  if (hops >= SR_MAX) {
    console.warn(`[Proxy] 🔁 Đã lặp ${hops} vòng cứu phiên — chuyển sang đăng nhập lại`);
    const url = new URL("/login", request.url);
    url.searchParams.set("reauth", "true");
    const clean = stripSr(target);
    if (isValidRedirect(clean)) url.searchParams.set("redirect", clean);
    return NextResponse.redirect(url);
  }

  // Tới từ SSR 401: server đã nói thẳng là request của nó bị từ chối, nên bằng
  // chứng "token còn hạn" ở đây vô nghĩa — không bao giờ shortcut.
  if (params.get("source") === "server_401") {
    return sessionRefreshPage();
  }

  // Token đã đổi so với lúc rời trang ⇒ không cần bootstrap nữa, quay lại luôn.
  const usable = usableAccessToken(request.cookies.get("access_token")?.value);
  if (usable) {
    const at = params.get("at");
    const current = await fingerprintJti(usable.jti);
    if (at && at !== current) {
      return NextResponse.redirect(
        new URL(withSr(target, hops + 1), request.url),
      );
    }
  }

  return sessionRefreshPage();
}

/**
 * Cho trang bootstrap render. Response mang baseline CSRF nên tuyệt đối không
 * được cache dùng chung.
 */
function sessionRefreshPage(): NextResponse {
  const response = NextResponse.next();
  response.headers.set("Cache-Control", "private, no-store");
  return response;
}

/**
 * Hỏi máy chủ: access token này còn là một phiên sống không? (việc 1, lượt 1 — I2, I2b)
 *
 * - Hỏi `GET {BACKEND_INTERNAL_URL}/api/users/me`, mang ĐÚNG MỘT cookie `access_token` (không chuyển cả header cookie của trình
 *   duyệt) và `X-Real-IP` lấy từ request vào (chỉ `x-real-ip`, `lib/api/backend-origin.ts`). Không theo chuyển hướng, không đệm.
 * - Mỗi request hỏi ĐÚNG MỘT lần, không tự hỏi lại: "Thử lại" của người dùng là một request mới.
 * - Hạn `SESSION_CHECK_TIMEOUT_MS` đo bằng đồng hồ đơn điệu, ở BA chỗ:
 *    · hẹn giờ: tới hạn ⇒ huỷ request và trả `unconfirmed` NGAY (`Promise.race`), dù kết nối không nghe lệnh huỷ;
 *    · KIỂM 1 — ngay khi có phản hồi, với MỌI mã trạng thái: quá hạn (hay đã huỷ) ⇒ `unconfirmed`. Hẹn giờ là callback, có thể
 *      chưa kịp chạy dù đồng hồ đã qua hạn; một 401 về muộn cũng không được biến thành "hiện ô";
 *    · KIỂM 2 — sau khi đọc thân: đọc thân cũng tốn thời gian.
 *   Đồng hồ không đọc được (thiếu `performance.now`, giá trị không hữu hạn) ⇒ `unconfirmed`: không đo được hạn thì không kết luận.
 * - Kết luận: 200 + `id` số ⇒ `alive`; 401 / 400 / 403 ⇒ `show-form`; mọi thứ khác ⇒ `unconfirmed`.
 * - Không chép gì từ phản hồi của máy chủ sang phản hồi của proxy (I5).
 */
let lastBackendCookie: string | null = null;

async function checkSessionWithBackend(
  request: NextRequest,
  accessToken: string,
): Promise<SessionVerdict> {
  const base = backendInternalUrl();
  const startedAt = monotonicNow();
  if (base === null || startedAt === null) return "unconfirmed";

  const expired = (): boolean => {
    const now = monotonicNow();
    return now === null || now - startedAt >= SESSION_CHECK_TIMEOUT_MS;
  };

  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  const deadline = new Promise<SessionVerdict>((resolve) => {
    timer = setTimeout(() => {
      controller.abort();
      resolve("unconfirmed");
    }, SESSION_CHECK_TIMEOUT_MS);
  });

  const ask = (async (): Promise<SessionVerdict> => {
    try {
      const realIp = realClientIpFrom(request.headers);
      const headers: Record<string, string> = { cookie: `access_token=${accessToken}` };
      if (realIp) headers["X-Real-IP"] = realIp;

      const res = await fetch(new URL("/api/users/me", base).toString(), {
        method: "GET",
        headers,
        cache: "no-store",
        redirect: "manual",
        signal: controller.signal,
      });
      // KIỂM 1 — mọi mã trạng thái.
      if (controller.signal.aborted || expired()) return "unconfirmed";

      lastBackendCookie = res.headers.get("set-cookie");
      if (res.status === 200) {
        const body: unknown = await res.json().catch(() => null);
        // KIỂM 2 — sau khi đọc thân.
        if (controller.signal.aborted || expired()) return "unconfirmed";
        const id = (body as { id?: unknown } | null)?.id;
        return typeof id === "number" ? "alive" : "unconfirmed";
      }
      if (res.status === 401 || res.status === 400 || res.status === 403) return "show-form";
      return "unconfirmed";
    } catch {
      return "unconfirmed";
    }
  })();

  try {
    return await Promise.race([ask, deadline]);
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Trang `/login` (chỉ đúng đường này; `/register` và nhánh con vẫn đi khối `isAuthRoute` bên dưới).
 *
 * 🔴 KHÔNG ghi cookie nào, ở mọi lối (I1). Trước việc 1, `force_login` ra lệnh xoá cả ba cookie và `reauth` xoá `access_token`;
 * lệnh xoá ấy đi theo phản hồi, mà phản hồi có thể về SAU lần đăng nhập mới ở tab khác ⇒ xoá luôn cookie MỚI (gốc lỗi socket 401
 * sau đăng nhập). Cookie chỉ còn do máy chủ đặt / xoá (đăng nhập, đăng xuất, làm mới).
 *
 * Thứ tự quyết:
 *  1. `reauth` ⇒ luôn hiện ô, không hỏi (kể cả đi kèm `force_login` — CHOT W4.2 #9b). Người tới đây vì tầng trên vừa bị từ chối;
 *     đẩy họ về trang chủ theo một câu trả lời "còn sống" là ném họ lại đúng chỗ vừa hỏng.
 *  2. Không có access token DÙNG ĐƯỢC (thiếu, hỏng, hết hạn, thiếu `jti`) ⇒ hiện ô, không hỏi, không sang trang làm mới.
 *  3. Prefetch ⇒ 204 không đệm, không hỏi (hover một liên kết không được thành một lời hỏi máy chủ).
 *  4. Hỏi máy chủ (`checkSessionWithBackend`):
 *     - `alive` ⇒ 307 tới đích Đ1: `force_login` ⇒ `FORCE_LOGIN_ALIVE_PATH`; `/login` trần ⇒ trang chủ theo vai đọc từ claim
 *       `role` của CHÍNH token máy chủ vừa nhận (cùng nguồn với RBAC bước 4 / bí danh bước 5). Bỏ `redirect=`;
 *     - `show-form` ⇒ hiện ô;
 *     - `unconfirmed` ⇒ trang nhận request header `SESSION_CHECK_HEADER` và phản hồi không được đệm.
 *
 * Header kiểm phiên client tự gửi lên bị XOÁ ở mọi lối cho trang đi tiếp (I5): trang chỉ tin giá trị do chính proxy đặt.
 */
async function handleLoginPage(request: NextRequest): Promise<NextResponse> {
  const params = request.nextUrl.searchParams;
  const forceLogin = params.get("force_login") === "true";
  const isReauth = params.get("reauth") === "true";

  const headers = new Headers(request.headers);
  headers.delete(SESSION_CHECK_HEADER);
  const showLoginForm = () => NextResponse.next({ request: { headers } });

  if (isReauth) return showLoginForm();

  const accessToken = request.cookies.get("access_token")?.value;
  if (!accessToken || !usableAccessToken(accessToken)) return showLoginForm();

  if (isPrefetchRequest(request)) return prefetchNoStore();

  const verdict = await checkSessionWithBackend(request, accessToken);

  if (verdict === "alive") {
    const destination = forceLogin
      ? FORCE_LOGIN_ALIVE_PATH
      : homePathForRole(decodeJWT(accessToken)?.role);
    const aliveResponse = NextResponse.redirect(new URL(destination, request.url));
    if (lastBackendCookie) aliveResponse.headers.append("set-cookie", lastBackendCookie);
    return aliveResponse;
  }

  if (verdict === "unconfirmed") {
    headers.set(SESSION_CHECK_HEADER, SESSION_CHECK_UNCONFIRMED);
    const response = NextResponse.next({ request: { headers } });
    response.headers.set("Cache-Control", "private, no-store");
    return response;
  }

  return showLoginForm();
}

export async function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;

  // ========================================
  // STEP 1: Check if route requires auth
  // ========================================

  // Skip browser/devtool auto-requests silently (e.g. /.well-known/*)
  const isIgnored = IGNORED_ROUTES.some((route) => pathname.startsWith(route));
  if (isIgnored) {
    return NextResponse.next();
  }

  const isAuthRoute =
    pathname === "/login" ||
    pathname === "/register" ||
    pathname.startsWith("/login/") ||
    pathname.startsWith("/register/");
  const isPublicRoute =
    EXACT_PUBLIC_ROUTES.includes(pathname) ||
    PUBLIC_ROUTE_PREFIXES.some((route) => pathname.startsWith(route));
  const adminRoute = isAdminRoute(pathname);
  const financeRoute = isFinanceRoute(pathname);

  // Trang cứu phiên xử lý TRƯỚC nhánh public: nó nằm trong
  // `PUBLIC_ROUTE_PREFIXES` nên nếu để sau, nó rơi vào `next()` chung và cả nắp
  // chống lặp lẫn shortcut đều không bao giờ chạy.
  if (pathname === SESSION_REFRESH_PATH) {
    return handleSessionRefresh(request);
  }

  // ── Trang đăng nhập: HỎI máy chủ rồi mới quyết, KHÔNG ghi cookie nào (việc 1) ─────
  //
  // Phải nằm TRƯỚC nhánh `isAuthRoute`. ⚠️ So đúng `pathname === "/login"`, KHÔNG
  // dùng `isAuthRoute`: nó còn gồm `/register` và các nhánh con — `reauth` /
  // `force_login` / lời hỏi phiên chỉ có nghĩa ở đúng trang đăng nhập.
  if (pathname === "/login") {
    return handleLoginPage(request);
  }

  // Auth routes khác (`/register`, nhánh con của `/login`): người đã đăng nhập về
  // trang chủ theo vai, không hỏi máy chủ (Đ1, như bản 2). `force_login` ở đây
  // KHÔNG còn nghĩa gì — lớp đầu web không xoá cookie (việc 1).
  if (isAuthRoute) {
    const accessToken = request.cookies.get("access_token")?.value;
    if (accessToken) {
      const payload = decodeJWT(accessToken);
      if (payload && !isTokenExpired(accessToken)) {
        // K6: cùng MỘT bảng với `postLoginTarget` và nhánh `/dashboard` bên dưới (`lib/auth/home-path.ts`).
        return NextResponse.redirect(new URL(homePathForRole(payload.role), request.url));
      }
    }
    // Not authenticated or token invalid — allow access to login/register
    return NextResponse.next();
  }

  // Allow other public routes without auth check
  if (isPublicRoute) {
    return NextResponse.next();
  }

  // ========================================
  // STEP 2: Get access_token from httpOnly cookie
  // ========================================

  const accessToken = request.cookies.get("access_token")?.value;

  if (!accessToken) {
    // "Không có cookie ⇒ chưa từng đăng nhập" là một suy luận SAI, và sai với
    // đúng những người đang dùng hệ thống:
    //
    //  * mọi phiên tạo TRƯỚC khi cookie được nới tuổi thọ (auth.py) vẫn mang
    //    cookie hết hạn sau 15 phút — cả cơ sở người dùng hiện tại rơi vào đây
    //    trong 30 ngày đầu sau deploy;
    //  * trình duyệt evict cookie khi hết dung lượng, xoá theo chính sách, hoặc
    //    người dùng dọn cookie site.
    //
    // Trong cả ba ca, `refresh_token` (Path=/api, 30 ngày) có thể vẫn sống mà
    // middleware KHÔNG nhìn thấy được. Nên ở đây ta cũng không kết luận, mà đưa
    // sang trang bootstrap để client tự hỏi backend — đúng như nhánh token hết
    // hạn bên dưới.
    //
    // Cái giá: khách vãng lai và bot quét cũng đi qua một lần POST
    // /api/auth/refresh. Chấp nhận được vì xô rate-limit đã tách theo chủ thể
    // (`get_refresh_identity_key`): request không chứng minh được danh tính rơi
    // vào nhánh IP 20/giờ và KHÔNG còn ăn vào quota của người dùng thật.
    // Prefetch thì KHÔNG cứu phiên: mỗi lần hover một link là một request loại
    // này, và biến chúng thành refresh nghĩa là tự tay bơm tải vào đúng endpoint
    // mà cả kế hoạch này đang cố giữ cho thưa.
    if (isPrefetchRequest(request)) return prefetchNoStore();

    console.warn(`[Proxy] ⏳ Không có access cookie — thử làm mới phiên: ${pathname}`);
    return NextResponse.redirect(
      buildSessionRefreshUrl(request, pathname + request.nextUrl.search),
    );
  }

  // ========================================
  // STEP 3: Decode and validate token
  // ========================================

  const payload = decodeJWT(accessToken);

  if (!payload) {
    console.warn(`[Proxy] ❌ Invalid token format for: ${pathname}`);

    // Về /login, giữ return-url để đăng nhập xong quay lại. KHÔNG xoá cookie
    // (việc 1, I1): cookie hỏng vô hại — máy chủ tự từ chối nó, và lần đăng
    // nhập kế tiếp ghi đè; còn lệnh xoá đi theo phản hồi có thể về SAU lần
    // đăng nhập mới ở tab khác và xoá luôn cookie mới.
    return NextResponse.redirect(
      new URL(buildLoginRedirect(pathname + request.nextUrl.search), request.url),
    );
  }

  // Access token hết hạn KHÔNG đồng nghĩa phiên đã chết.
  //
  // `refresh_token` sống 30 ngày (REFRESH_TOKEN_EXPIRE_DAYS) và backend set nó
  // với `Path=/api` (auth.py `set_cookie`), nên trình duyệt KHÔNG gửi kèm khi
  // request tới `/admissions/...` hay `/dashboard`: middleware này không hề
  // nhìn thấy nó và do đó không có dữ liệu để kết luận "hết phiên". Trước đây
  // nó vẫn xoá `access_token` rồi đá về /login — quyết định dựa trên thông tin
  // thiếu. Access token chỉ sống 15 phút, nên chỉ cần rời máy một lúc rồi F5,
  // mở hồ sơ ở tab mới hay bấm link gây full document load là officer bị bắt
  // đăng nhập lại (và mất form đang nhập) dù phiên còn hiệu lực hàng tuần.
  //
  // Cách xử lý: đưa sang trang bootstrap công khai `/session-refresh`, nơi
  // client gọi được `/api/auth/refresh` (cookie khớp path) rồi quay lại đúng
  // URL cũ.
  //
  // ⚠️ KHÔNG `NextResponse.next()` ở đây, dù nghe có vẻ "để client tự lo":
  //  1. Server Component sẽ fetch NGAY với access token đã hết hạn (vd
  //     `admissions/[id]/page.tsx` gọi `serverApi`), backend trả 401 và
  //     `lib/api/server.ts` chuyển sang `/session-refresh?source=server_401` —
  //     vẫn tới trang làm mới, nhưng muộn hơn một lượt dựng trang hỏng (và
  //     đường `server_401` không bao giờ shortcut).
  //  2. `next()` nằm TRƯỚC bước RBAC bên dưới, nên một token hết hạn sẽ đi
  //     thẳng vào `/admin/*` mà không qua kiểm quyền. Backend Casbin vẫn chặn
  //     dữ liệu, nhưng vỏ trang thì không nên lộ.
  if (isTokenExpired(accessToken)) {
    const expiredForMs = payload.exp ? Date.now() - payload.exp * 1000 : Infinity;
    const returnTo = pathname + request.nextUrl.search;

    if (expiredForMs < REFRESH_TOKEN_LIFETIME_MS) {
      // Xem chú thích ở nhánh "không có access cookie": prefetch không được
      // biến thành refresh.
      if (isPrefetchRequest(request)) return prefetchNoStore();

      console.warn(
        `[Proxy] ⏳ Access token hết hạn (${Math.round(expiredForMs / 1000)}s) — ` +
          `chuyển sang ${SESSION_REFRESH_PATH} để làm mới, KHÔNG xoá cookie: ${pathname}`,
      );
      // Cố ý KHÔNG xoá cookie nào: `refresh_token` là thứ sẽ cứu phiên, và
      // `access_token` hết hạn vốn vô hại (backend luôn tự kiểm hạn).
      //
      // `at` = vân tay `jti` của chính token đang hết hạn. Khi bootstrap quay
      // lại, proxy so vân tay mới với nó: khác nghĩa là đã có token mới và
      // không cần vào bootstrap lần nữa.
      const expiringJti = (decodeJWT(accessToken) as { jti?: string } | null)?.jti;
      const at = expiringJti ? await fingerprintJti(expiringJti) : undefined;
      return NextResponse.redirect(buildSessionRefreshUrl(request, returnTo, at));
    }

    console.warn(
      `[Proxy] ❌ Token hết hạn quá cửa sổ refresh (refresh_token cũng đã chết): ${pathname}`,
    );

    // Về /login, giữ return-url. KHÔNG xoá cookie (việc 1, I1): token hết hạn
    // vô hại (máy chủ luôn tự kiểm hạn), còn lệnh xoá đi theo phản hồi có thể
    // về SAU lần đăng nhập mới ở tab khác và xoá luôn cookie mới.
    return NextResponse.redirect(
      new URL(buildLoginRedirect(returnTo), request.url),
    );
  }

  // ========================================
  // STEP 4: Role-based access control (RBAC)
  // ========================================
  // NOTE: This is an early check for UX optimization (prevent flash of unauthorized content).
  // Backend Casbin performs the FINAL authorization check. Always keep roles.ts in sync with backend.

  if (adminRoute) {
    const userRole = payload.role;

    // ✅ DYNAMIC ROLE CHECK: Use config instead of hard-coded roles
    if (!hasAdminAccess(userRole)) {
      console.warn(
        `[Proxy] ❌ Unauthorized role '${userRole || "undefined"}' for admin route: ${pathname}`
      );

      // Redirect to dashboard (unauthorized for admin pages)
      return NextResponse.redirect(new URL("/dashboard", request.url));
    }

    // Admin access granted — no log needed in production
  }

  if (financeRoute) {
    const userRole = payload.role;

    if (!hasFinanceAccess(userRole)) {
      console.warn(
        `[Proxy] ❌ Unauthorized role '${userRole || "undefined"}' for finance route: ${pathname}`
      );

      return NextResponse.redirect(new URL("/dashboard", request.url));
    }

    // Finance access granted — no log needed in production
  }

  // Đường chỉ MỘT nhóm vai mở được (bảng `ROLE_ONLY_ROUTES` ở `lib/auth/route-access.ts` — hiện: "CTV của tôi", chỉ Cán bộ; NỢ-1
  // sau L3b). Vai ngoài nhóm về THẲNG trang chủ của chính vai ấy (`homePathForRole`) — cùng đích mà trang đã tự đẩy trước đây
  // (`collaborators/page.tsx`), chỉ sớm hơn một nhịp. KHÔNG đi vòng qua `/dashboard` như hai nhánh trên: vai khác Admin sẽ bị
  // bí danh ấy rẽ lần hai ở bước 5 (hai nhịp, cùng đích); đi thẳng thì một nhịp và không phụ thuộc nhánh bước 5.
  if (!isRoleOnlyRouteAllowed(pathname, payload.role)) {
    console.warn(
      `[Proxy] ❌ Unauthorized role '${payload.role || "undefined"}' for role-only route: ${pathname}`
    );

    return NextResponse.redirect(new URL(homePathForRole(payload.role), request.url));
  }

  // ========================================
  // STEP 5: Role-based Dashboard Redirect
  // ========================================

  // `/dashboard` là bí danh "trang chủ" chung (logo, "Về trang chính", đích sau cứu phiên…). Vai nào có trang chủ KHÁC
  // `/dashboard` thì bị rẽ đi đúng MỘT lần, theo bảng duy nhất `homePathForRole` — Cộng tác viên, cán bộ, Kế toán, vai
  // "user" và vai lạ (K6: trước đây hai vai cuối rơi vào `dashboard/page.tsx` rồi "Không có quyền truy cập"), và từ owner
  // 05-12-2026 (a) cả Quản lý (→ `/dashboard/officer`: trang `/dashboard` gọi thống kê người dùng mà máy chủ trả 403 cho Quản lý).
  // Chỉ Admin ở lại. Điều kiện `home !== DASHBOARD_PATH` là điểm dừng: bỏ nó thì Admin tự đẩy mình về chính nó (vòng).
  if (pathname === DASHBOARD_PATH) {
    const home = homePathForRole(payload.role);
    if (home !== DASHBOARD_PATH) {
      return NextResponse.redirect(new URL(home, request.url));
    }
  }

  // ========================================
  // STEP 6: Allow access
  // ========================================

  // 🔴 `x-qlts-pathname` phải là REQUEST header được chuyển tiếp, không phải
  // header của response: `nextHeaders()` trong Server Component chỉ đọc được
  // header của request. Đặt nhầm lên response thì `server.ts` luôn thấy thiếu,
  // im lặng đi đường fallback, và ta mất return-url mà không có dấu hiệu nào.
  //
  // Và phải GHI ĐÈ, không `append`: đây là header điều khiển redirect, client
  // hoàn toàn có thể tự gửi một giá trị giả để lái người dùng đi nơi khác.
  const headers = new Headers(request.headers);
  headers.set("x-qlts-pathname", pathname + request.nextUrl.search);
  return NextResponse.next({ request: { headers } });
}

// ============================================
// 🎯 MATCHER CONFIGURATION
// ============================================

export const config = {
  matcher: [
    /*
     * Match all request paths except for the ones starting with:
     * - api (API routes - handled by backend)
     * - _next/static (static files)
     * - _next/image (image optimization files)
     * - favicon.ico, robots.txt, sitemap.xml (public files)
     * - manifest.json (PWA manifest)
     * - public folder content (images, etc.)
     * - zalo_verifier*.html (Zalo Developer Console domain ownership proof —
     *   must be reachable without auth redirect; Zalo's verifier does not
     *   follow 307 to /login)
     */
    "/((?!api|_next/static|_next/image|favicon.ico|robots.txt|sitemap.xml|manifest.json|zalo_verifier|.*\\.png|.*\\.jpg|.*\\.jpeg|.*\\.svg|.*\\.gif|.*\\.html).*)",
  ],
};
