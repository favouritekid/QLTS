/**
 * E2E hồi quy — việc 1 "đóng phiên / đổi người" (suite nightly `session`).
 *
 * Khung đo K (15-12-2026). CÙNG một tệp, cùng byte, chạy ở hai nơi:
 *  - `ci/…-nen`  = main `0e5da846` + K  ⇒ chỉ đọc E0: PHẢI đỏ đúng lý do (xem E0/E2).
 *  - `ci/…-sua`  = nhánh việc 1 + K     ⇒ mọi ca phải xanh.
 * Tệp KHÔNG import mã ứng dụng: chỉ `@playwright/test` + `./helpers/e2e-fixtures` + `./helpers/safe-api`.
 *
 * ⛔ MỌI lời gọi HTTP có mang cookie đi qua `./helpers/safe-api` (nợ việc 1, CX-1): khi một lời gọi
 * `APIRequestContext` hỏng, Playwright in khối "Call log" kèm header `cookie:` ra log CI — mà log của kho
 * này là CÔNG KHAI. Spec KHÔNG được tự chạm bề mặt yêu cầu: không `.request`, không `.ctx`, không dựng hũ
 * riêng, không `fetch`, không đặt tay header cookie, không nhận fixture `request` / `playwright`. Khoá TĨNH:
 * `Backend_FastAPI/tests/unit/test_e2e_credential_contract.py` (lớp `TestKhoaSafeApiSpecPhien`).
 *
 * Nguồn: KE-HOACH bản 2 (:627-634) ← DINH-CHINH bản 2 (E8/E9, E7 mở rộng) ← SUA vòng 1
 * (S6.1 E0, S4.3 E10/E11) ← CHOT vòng 2 (W6.4 E8b) ← DINH-CHINH-CHOT ĐC2 ← BO-SUNG B1/B2
 * (E12). Tệp sau thắng tệp trước.
 *
 * ---------------------------------------------------------------------------
 * Tài khoản (chỉ đọc biến môi trường workflow đã khai; KHÔNG có mật khẩu trong mã)
 * ---------------------------------------------------------------------------
 *  - X = cán bộ `E2E_OFFICER_*` (không MFA), đăng nhập qua form.
 *  - Y = kế toán `E2E_ACCOUNTANT_*` (không MFA) — "người khác" ở các ca đổi người.
 *  - quản trị `E2E_ADMIN_*` + `E2E_ADMIN_TOTP_SECRET` — chỉ E12, qua `loginPrincipal`.
 * Thiếu biến ⇒ NÉM lỗi (không `test.skip`): cổng `verify` chỉ nhìn `outcome`, một suite
 * mọi ca bị skip vẫn `success`.
 *
 * ---------------------------------------------------------------------------
 * Điều kiện dựng TỪ NGOÀI ứng dụng (mỗi chỗ ghi tình huống thật tương ứng ở ca)
 * ---------------------------------------------------------------------------
 *  - "Người khác đăng nhập trên cùng trình duyệt" bằng hũ cookie của context (qua `safe-api`;
 *    CÙNG hũ với các trang, KHÔNG ghi `localStorage`) ở E0/E2, E1, E4: lối duy nhất để đổi hũ mà
 *    không kích listener kỷ nguyên của tab A — listener ấy điều hướng tab A và làm hỏng
 *    phép đo (E0: cắt ngang điều hướng đang giữ). E4 gửi kèm đúng User-Agent của trang để
 *    máy chủ coi là CÙNG thiết bị (thu hồi phiên cũ cùng thiết bị ⇒ đẩy `force_logout`).
 *  - E0/E2 "phản hồi về muộn": `page.route` giữ yêu cầu tài liệu `/login?force_login=true`
 *    của tab A; máy chủ thật trả lời cho cookie của A qua một hũ RIÊNG (`replayRequestWithJar`;
 *    hũ riêng ⇒ Set-Cookie KHÔNG chạm hũ trình duyệt lúc hỏi); phản hồi ấy chỉ được giao cho
 *    trình duyệt (`route.fulfill`) SAU khi B đăng nhập. Kèm một cookie mồi để chứng minh
 *    trình duyệt thật sự áp Set-Cookie của phản hồi giao lại (xem ca E0/E2).
 *  - Trang B tới ô đăng nhập qua `/login?reauth=true` (E6, E7): hũ còn access của A sống
 *    thì `/login` trần bị lớp đầu web đẩy về trang chủ. `reauth` là lối thật của ứng dụng
 *    (nút "Đăng nhập lại" của trang làm mới phiên).
 *  - `page.route` dựng phản hồi: đăng xuất lỗi mạng (E5, E6 — `abort`), 403
 *    `CSRF_TOKEN_MISSING` cho POST đăng xuất ĐẦU (E8, E8b, E9, E12 — D5 (a): máy chủ hằng
 *    đêm chạy `APP_ENV=test`, không có lớp chống giả mạo), `secure-account`
 *    `relogin_required: true` + một dòng "đăng nhập đáng ngờ" (E10, E11).
 *  - Cookie mất: `context.clearCookies({ name: "csrf_token" })` (E8, E8b, E9).
 *
 * Khoá nội bộ GHI TAY — chỉ ở nơi kế hoạch bắt buộc, E12 KHÔNG ghi khoá nào:
 *  - E7: `auth-storage` = X ở tài liệu đầu tiên sau mốc chuyển (DINH-CHINH bản 2, E7 (2)).
 *  - E8b: bản ghi `success` trong IndexedDB `qlts-refresh-coordination`/`journal`/`current`
 *    (CHOT W6.4).
 * Khoá nội bộ chỉ ĐỌC: `qlts_shown_user` (E10/E11, kiểm vắng trước khi bấm),
 * `qlts_login_epoch` (E8b, để bản ghi mang đúng kỷ nguyên). Bằng chứng sửa E4/E12 (15-12),
 * cũng chỉ đọc và chỉ in có/không: E4 `qlts_last_refresh_at`; E12 `qlts_shown_user` (script
 * khởi tạo, lúc tài liệu bắt đầu), `auth-storage`, `qlts_login_epoch`, `window.__qlts_logged_out`,
 * `window.__qlts_auth_generation`.
 *
 * ---------------------------------------------------------------------------
 * Chữ hiển thị
 * ---------------------------------------------------------------------------
 * Đã có trong mã: "Chào mừng trở lại", "Chưa làm mới được phiên đăng nhập", "Thử lại",
 * "Không phải tôi", "Bảo mật ngay", "Đăng xuất". Lượt 2 (CHƯA có trong mã đã commit — lấy
 * từ kế hoạch, chữ owner duyệt): "Chưa xác nhận được việc đăng xuất. Vui lòng thử lại.",
 * "Phiên đăng nhập đã chuyển sang tài khoản khác.", hộp thoại có vai trò `dialog` hoặc
 * `alertdialog` với nút "Thử lại", tham số `csrf=1` của `/session-refresh`.
 *
 * ---------------------------------------------------------------------------
 * Nhật ký
 * ---------------------------------------------------------------------------
 * Log CI của kho là CÔNG KHAI. Chỉ in: số đếm, mã trạng thái, id số, đường dẫn, và 8 ký
 * tự đầu sha256 của giá trị cookie. KHÔNG in token, cookie, mật khẩu, TOTP, họ tên,
 * email, tên đăng nhập. Phép so họ tên / email chạy TRONG trang và chỉ trả `true/false`.
 */
import { createHash, randomBytes } from "node:crypto";
import {
  test,
  expect,
  type BrowserContext,
  type Cookie,
  type Page,
  type Request,
  type Route,
  type TestInfo,
} from "@playwright/test";
import { API_URL, expectOk, type Principal } from "./helpers/e2e-fixtures";
import {
  ME_PATH,
  REFRESH_PATH,
  SESSIONS_PATH,
  cookieFields,
  probeWithOnlyCookie,
  readInboxEvidence,
  readMe,
  readServerSessions,
  refreshWithOnlyRefreshCookie,
  replayRequestWithJar,
  safeDelete,
  safeGet,
  safeListActiveOfficers,
  safeLoginPrincipal,
  safePost,
  type ServerSessions,
  type UserIdentity,
} from "./helpers/safe-api";

// ---------------------------------------------------------------------------
// Cấu hình
// ---------------------------------------------------------------------------

function mustEnv(name: string): string {
  const value = process.env[name];
  if (!value) {
    throw new Error(
      `Thiếu biến môi trường ${name} — workflow nightly-regression.yml khai nó ở khối env ` +
        `của job (hoặc GITHUB_ENV cho TOTP). KHÔNG in giá trị.`
    );
  }
  return value;
}

interface Account {
  label: string;
  username: string;
  password: string;
}

function officerAccount(): Account {
  return {
    label: "cán bộ X",
    username: mustEnv("E2E_OFFICER_USERNAME"),
    password: mustEnv("E2E_OFFICER_PASSWORD"),
  };
}

function accountantAccount(): Account {
  return {
    label: "kế toán Y",
    username: mustEnv("E2E_ACCOUNTANT_USERNAME"),
    password: mustEnv("E2E_ACCOUNTANT_PASSWORD"),
  };
}

// `ME_PATH`, `REFRESH_PATH`, `SESSIONS_PATH`: MỘT nguồn ở `./helpers/safe-api` (nơi chúng được gọi).
const LOGIN_PATH = "/api/auth/login";
const LOGOUT_PATH = "/api/auth/logout";
const SECURE_ACCOUNT_PATH = "/api/security/secure-account";
const LOGIN_HISTORY_PATH = "/api/security/login-history";
const REVOKE_ALL_PATH = "/api/sessions/revoke-all";
const SOCKET_IO_WS = /\/socket\.io\//;
const TOAST_SELECTOR = "li[data-sonner-toast], [data-sonner-toaster] > li";
/** Nút mở menu người dùng ở thanh bên (`NavUser.tsx`, Radix gắn `aria-haspopup="menu"`). */
const USER_MENU_TRIGGER = 'aside button[aria-haspopup="menu"]';

const LOGIN_HEADING = "Chào mừng trở lại";
const RETRY_LABEL = "Thử lại";
const REFRESH_FAILED_HEADING = "Chưa làm mới được phiên đăng nhập";
/** Lượt 2 — chữ owner duyệt (KE-HOACH bản 2 Δ5, DINH-CHINH bản 2 :212). */
const LOGOUT_NOT_CONFIRMED_TEXT = "Chưa xác nhận được việc đăng xuất. Vui lòng thử lại.";
/** Lượt 2 — chữ owner duyệt (KE-HOACH bản 2 Δ11 / mục 6). */
const ACCOUNT_SWITCHED_TEXT = "Phiên đăng nhập đã chuyển sang tài khoản khác.";

/** Thân 403 giống hình thân thật (`Backend_FastAPI/app/middleware/csrf.py:154-160`). */
const CSRF_MISSING_BODY = {
  detail: "CSRF token missing. Please refresh the page and try again.",
  error_code: "CSRF_TOKEN_MISSING",
};

const TEST_TIMEOUT_MS = 300_000;
const STEP_TIMEOUT_MS = 30_000;
const TOAST_DEADLINE_MS = 15_000;
const TOAST_SETTLE_MS = 5_000;
const SETTLE_MS = 2_000;
const NO_POST_WINDOW_MS = 10_000;
/** E8b: tuổi bản ghi lúc cắm — còn 20 s đệm trước mốc tươi 30 s (`proof.ts:30`). */
const PLANTED_AGE_MS = 10_000;
/** E8b: tuổi để bản ghi chắc chắn hết tươi (cửa sổ 30 s + 1 s). */
const PROOF_STALE_AFTER_MS = 31_000;
/** `SecurityClient` hẹn 2 s rồi mới `location.assign` — cookie của Y phải vào hũ trước đó. */
const SECURE_RELOGIN_DELAY_MS = 2_000;
/** E0/E2: cookie mồi — chứng minh trình duyệt áp Set-Cookie của phản hồi giao lại. */
const E0_CANARY_COOKIE = "e2e_e0_canary";
/** E0/E2: header dấu trên phản hồi giao lại — chứng minh trang A nhận ĐÚNG phản hồi ấy. */
const E0_MARKER_HEADER = "x-e2e-e0-held";
/** Header gắn với cách truyền của phản hồi gốc; thân giao lại đã được giải nén. */
const E0_DROPPED_HEADERS = new Set(["content-encoding", "content-length", "transfer-encoding", "connection", "keep-alive"]);

// ---------------------------------------------------------------------------
// Tiện ích nhỏ
// ---------------------------------------------------------------------------

type Evidence = Record<string, unknown>;

function sha8(value: string): string {
  return createHash("sha256").update(value).digest("hex").slice(0, 8);
}

function pathOf(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return "";
  }
}

function isCall(req: Request, method: string, path: string): boolean {
  return req.method() === method && pathOf(req.url()) === path;
}

/** Khoá đếm yêu cầu: phương thức + đường dẫn, KHÔNG query (không có id / mã nào lọt vào khoá). */
function requestKey(req: Request): string {
  return `${req.method()} ${pathOf(req.url())}`;
}

function bump(counts: Map<string, number>, key: string): void {
  counts.set(key, (counts.get(key) ?? 0) + 1);
}

function isPath(path: string): (url: URL) => boolean {
  return (url: URL) => url.pathname === path;
}

/** Cùng chỗ: cùng đường dẫn, cùng tham số — bỏ dấu `_sr` mà vòng cứu phiên có thể gắn. */
function samePlace(current: string, expected: string): boolean {
  try {
    const a = new URL(current);
    const b = new URL(expected);
    a.searchParams.delete("_sr");
    b.searchParams.delete("_sr");
    a.searchParams.sort();
    b.searchParams.sort();
    return a.pathname === b.pathname && a.searchParams.toString() === b.searchParams.toString();
  } catch {
    return false;
  }
}

/** Cùng cách sinh số với spec bước 3 (`socket-sau-dang-nhap-regression.spec.ts`). */
function generatePhone(): string {
  const prefixes = ["091", "093", "097", "098", "035", "036", "085", "086"];
  const prefix = prefixes[Math.floor(Math.random() * prefixes.length)];
  const suffix = Math.floor(Math.random() * 10_000_000)
    .toString()
    .padStart(7, "0");
  return prefix + suffix;
}

/** Ghi lại URL khung chính MỖI lần đổi (kể cả đổi trong tài liệu) — để bắt URL thoáng qua. */
function trackMainFrameUrls(page: Page): string[] {
  const urls: string[] = [];
  page.on("framenavigated", (f) => {
    if (f === page.mainFrame()) urls.push(f.url());
  });
  return urls;
}

function frameText(payload: string | Buffer): string {
  return typeof payload === "string" ? payload : payload.toString("utf8");
}

/** socket.io CONNECT được chấp nhận: `40{"sid":…}`. */
function isSocketIoConnect(text: string): boolean {
  return /^40(?:\{|$)/.test(text);
}

function createDeferred<T>(): { promise: Promise<T>; resolve: (value: T) => void } {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

async function withDeadline<T>(promise: Promise<T>, ms: number, message: string): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      promise,
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => reject(new Error(message)), ms);
      }),
    ]);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

async function jarCookie(
  context: BrowserContext,
  name: string,
  path: string
): Promise<Cookie | undefined> {
  const all = await context.cookies();
  return all.find((c) => c.name === name && c.path === path && c.value !== "");
}

function fingerprint(cookie: Cookie | undefined): string {
  return cookie ? sha8(cookie.value) : "(vắng)";
}

/**
 * `jti` của refresh token (JWT `{sub, exp, jti, type}` — `auth_service.create_refresh_token`).
 * Chỉ đọc phần thân, KHÔNG kiểm chữ ký: phép so với máy chủ (`refresh_jti` của phiên) mới là
 * phép đo; giá trị này không bao giờ được in (chỉ sha8).
 */
function refreshJti(cookie: Cookie): string | null {
  const parts = cookie.value.split(".");
  if (parts.length !== 3) return null;
  try {
    const body: unknown = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"));
    if (!body || typeof body !== "object") return null;
    const jti = (body as Record<string, unknown>).jti;
    return typeof jti === "string" && jti !== "" ? jti : null;
  } catch {
    return null;
  }
}

/**
 * `r_jti` của access token (`auth_service.create_access_token`: `{sub, role, exp, jti, type, r_jti}`) — `jti` của
 * refresh token cùng phiên. Cùng cách đọc và cùng luật in với `refreshJti`: chỉ phần thân, không kiểm chữ ký, không in.
 */
function accessTokenRefreshJti(cookie: Cookie): string | null {
  const parts = cookie.value.split(".");
  if (parts.length !== 3) return null;
  try {
    const body: unknown = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"));
    if (!body || typeof body !== "object") return null;
    const rJti = (body as Record<string, unknown>).r_jti;
    return typeof rJti === "string" && rJti !== "" ? rJti : null;
  } catch {
    return null;
  }
}

/** Một dòng Set-Cookie rút gọn: tên, Path, XOÁ hay GHI — KHÔNG giữ giá trị. */
interface SetCookieVerdict {
  name: string;
  path: string;
  deletes: boolean;
}

function parseSetCookie(line: string): SetCookieVerdict {
  const eq = line.indexOf("=");
  const name = (eq < 0 ? line : line.slice(0, eq)).trim();
  const value = eq < 0 ? "" : line.slice(eq + 1).split(";", 1)[0].trim();
  const path = /;\s*path=([^;]*)/i.exec(line);
  const deletes =
    value === "" || /;\s*max-age=(?:0|-\d+)\s*(?:;|$)/i.test(line) || /;\s*expires=[^;]*\b1970\b/i.test(line);
  return { name, path: path ? path[1].trim() : "(mặc định)", deletes };
}

/** Đọc từ `headersArray()` (mỗi dòng Set-Cookie một mục; chịu được cả dạng nối bằng `\n`). */
function setCookieVerdicts(headers: ReadonlyArray<{ name: string; value: string }>): SetCookieVerdict[] {
  const out: SetCookieVerdict[] = [];
  for (const h of headers) {
    if (h.name.toLowerCase() !== "set-cookie") continue;
    for (const line of h.value.split("\n")) {
      if (line.trim()) out.push(parseSetCookie(line));
    }
  }
  return out;
}

function describeVerdicts(verdicts: SetCookieVerdict[]): string[] {
  return verdicts.map((c) => `${c.name}@${c.path}:${c.deletes ? "xoá" : "ghi"}`);
}

/** Lệnh xoá đúng dạng `ResponseCookies.delete({ name, path })` của Next (không Domain, không HttpOnly). */
function deleteCookieLine(name: string, path: string): string {
  return `${name}=; Path=${path}; Expires=Thu, 01 Jan 1970 00:00:00 GMT`;
}

/**
 * Header để giao lại một phản hồi đã hỏi ở APIRequestContext: giữ nguyên mọi header (kể cả
 * từng dòng Set-Cookie), bỏ header truyền tải (thân đã giải nén; Playwright tự tính
 * `content-length`), nối thêm dòng Set-Cookie phụ và header dấu. Set-Cookie nối bằng `\n`:
 * Playwright tách lại thành từng dòng trước khi giao cho Chromium.
 */
function fulfillHeadersFrom(
  headers: ReadonlyArray<{ name: string; value: string }>,
  extraSetCookie: string[],
  marker: string
): Record<string, string> {
  const out: Record<string, string> = {};
  const setCookies: string[] = [];
  for (const h of headers) {
    const lc = h.name.toLowerCase();
    if (E0_DROPPED_HEADERS.has(lc)) continue;
    if (lc === "set-cookie") {
      setCookies.push(h.value);
      continue;
    }
    out[lc] = lc in out ? `${out[lc]}, ${h.value}` : h.value;
  }
  setCookies.push(...extraSetCookie);
  out["set-cookie"] = setCookies.join("\n");
  out[E0_MARKER_HEADER] = marker;
  return out;
}

async function report(id: string, ev: Evidence, testInfo: TestInfo): Promise<void> {
  const body = JSON.stringify(ev);
  console.log(`[bang-chung ${id}] ${body}`);
  await testInfo.attach(`bang-chung-${id.replace(/[^A-Za-z0-9]+/g, "-")}.json`, {
    body: JSON.stringify(ev, null, 2),
    contentType: "application/json",
  });
}

// ---------------------------------------------------------------------------
// Danh tính — đọc từ phiên (`readMe` ở `./helpers/safe-api`), so TRONG trang, chỉ trả true/false
// ---------------------------------------------------------------------------

/**
 * Trang đang hiện đúng người `u` không: khối người dùng ở thanh bên mang tên hiển thị
 * (`full_name || username`, như `NavUser.tsx`) và email; ở Hồ sơ thì thêm ô "Tên đăng
 * nhập" (`EditProfileForm.tsx`). Lỗi giữa lúc chuyển trang ⇒ `false` (poll đọc lại).
 */
async function showsIdentity(page: Page, u: UserIdentity, onProfile: boolean): Promise<boolean> {
  return page
    .evaluate(
      (a) => {
        const btn = document.querySelector(a.trigger);
        const nav = btn ? btn.textContent || "" : "";
        const navOk = nav.includes(a.display) && (a.email === "" || nav.includes(a.email));
        if (!a.onProfile) return navOk;
        const values = Array.from(document.querySelectorAll("input")).map((i) => i.value);
        return navOk && values.includes(a.username);
      },
      {
        trigger: USER_MENU_TRIGGER,
        display: u.fullName || u.username,
        email: u.email,
        username: u.username,
        onProfile,
      }
    )
    .catch(() => false);
}

/** Chuỗi dò "người cũ X còn hiện không" — kèm điều kiện để phép dò có nghĩa. */
function needlesOf(x: UserIdentity, y: UserIdentity): string[] {
  const needles = [x.fullName, x.email].filter((s) => s.trim().length >= 3);
  if (needles.length === 0) {
    throw new Error("X không có họ tên / email để dò — không dựng được phép đo (KHÔNG in giá trị)");
  }
  const yText = [y.fullName, y.email, y.username].join("\n");
  if (needles.some((n) => yText.includes(n))) {
    throw new Error(
      "họ tên / email của X nằm trong thông tin của Y — phép đo 'không hiện X' vô nghĩa (KHÔNG in giá trị)"
    );
  }
  return needles;
}

// ---------------------------------------------------------------------------
// Thao tác giao diện
// ---------------------------------------------------------------------------

function loginHeading(page: Page) {
  return page.locator("h1").filter({ hasText: LOGIN_HEADING });
}

async function fillLoginForm(page: Page, acc: Account): Promise<void> {
  await expect(loginHeading(page), `${acc.label}: trang phải hiện ô đăng nhập`).toBeVisible({
    timeout: STEP_TIMEOUT_MS,
  });
  await page.fill('input[placeholder="Tên đăng nhập"]', acc.username);
  await page.fill('input[type="password"]', acc.password);
  await page.click('button[type="submit"]:has-text("Đăng nhập")');
  await expect
    .poll(() => pathOf(page.url()), {
      message: `${acc.label}: gửi form xong phải rời /login (lỗi DỰNG, không phải lý do đỏ mong đợi)`,
      timeout: STEP_TIMEOUT_MS,
    })
    .not.toBe("/login");
}

async function loginViaForm(page: Page, acc: Account, entry = "/login"): Promise<void> {
  await page.goto(entry);
  await fillLoginForm(page, acc);
}

/**
 * Một lần đăng nhập vào CHÍNH hũ cookie của trình duyệt (hũ của context, dùng chung với mọi
 * trang của context; đi qua `safePost`), không đi qua giao diện nên không ghi `localStorage`.
 * Trả các dòng Set-Cookie của phản hồi đăng nhập (tên / Path / xoá-ghi, không giá trị):
 * E0/E2 dùng làm ĐỐI CHỨNG DƯƠNG cho kênh đọc Set-Cookie; E1, E4 bỏ qua giá trị trả.
 */
async function loginIntoJar(
  context: BrowserContext,
  acc: Account,
  userAgent: string
): Promise<SetCookieVerdict[]> {
  const resp = await safePost(context, `${API_URL}${LOGIN_PATH}`, `${acc.label}: POST ${LOGIN_PATH} vào hũ của trình duyệt`, {
    form: { username: acc.username, password: acc.password },
    headers: { "User-Agent": userAgent },
  });
  await expectOk(resp, `${acc.label}: đăng nhập vào hũ của trình duyệt`, [200]);
  const body: unknown = await resp.json();
  if (body && typeof body === "object" && (body as Record<string, unknown>).mfa_required) {
    throw new Error(`${acc.label} bị đòi MFA — tài khoản này phải không bật MFA (lỗi DỰNG)`);
  }
  return setCookieVerdicts(resp.headersArray());
}

async function clickLogout(page: Page): Promise<void> {
  const trigger = page.locator(USER_MENU_TRIGGER).first();
  await expect(trigger, "khối người dùng ở thanh bên phải hiện để mở menu").toBeVisible({
    timeout: STEP_TIMEOUT_MS,
  });
  await trigger.click();
  await page.getByRole("menuitem", { name: "Đăng xuất" }).click();
}

function logoutDialog(page: Page) {
  return page
    .locator('[role="dialog"], [role="alertdialog"]')
    .filter({ hasText: LOGOUT_NOT_CONFIRMED_TEXT });
}

async function expectLogoutDialog(page: Page, why: string): Promise<void> {
  await expect(logoutDialog(page), why).toBeVisible({ timeout: TOAST_DEADLINE_MS });
}

async function clickDialogRetry(page: Page): Promise<void> {
  await logoutDialog(page).getByRole("button", { name: RETRY_LABEL, exact: true }).click();
}

/** Phản hồi dựng cho yêu cầu khác nguồn có cookie: trình duyệt đòi hai tiêu đề CORS. */
async function corsHeaders(req: Request, page: Page): Promise<Record<string, string>> {
  const origin = (await req.headerValue("origin")) ?? new URL(page.url()).origin;
  return {
    "access-control-allow-origin": origin,
    "access-control-allow-credentials": "true",
    vary: "Origin",
  };
}

/** Lỗi mạng cho MỌI POST đăng xuất cho tới khi gỡ. Trả hàm gỡ. */
async function abortLogout(page: Page): Promise<() => Promise<void>> {
  const matcher = isPath(LOGOUT_PATH);
  const handler = (route: Route) => route.abort();
  await page.route(matcher, handler);
  return () => page.unroute(matcher, handler);
}

/**
 * 403 `CSRF_TOKEN_MISSING` cho ĐÚNG MỘT POST đăng xuất đầu tiên, rồi tự gỡ (D5 (a)).
 * Không dùng `{ times: 1 }`: một preflight lọt vào handler sẽ ăn mất lượt ấy.
 */
async function rejectFirstLogoutWithCsrf403(page: Page): Promise<{ hits: () => number }> {
  let hits = 0;
  const matcher = isPath(LOGOUT_PATH);
  const handler = async (route: Route) => {
    const req = route.request();
    if (req.method() !== "POST" || hits > 0) {
      await route.continue();
      return;
    }
    hits += 1;
    await route.fulfill({
      status: 403,
      headers: await corsHeaders(req, page),
      contentType: "application/json",
      body: JSON.stringify(CSRF_MISSING_BODY),
    });
    await page.unroute(matcher, handler);
  };
  await page.route(matcher, handler);
  return { hits: () => hits };
}

interface CallCounter {
  readonly count: number;
  start(): void;
  stop(): number;
}

function countCalls(page: Page, method: string, path: string): CallCounter {
  let n = 0;
  let on = false;
  page.on("request", (r) => {
    if (on && isCall(r, method, path)) n += 1;
  });
  return {
    get count() {
      return n;
    },
    start() {
      n = 0;
      on = true;
    },
    stop() {
      on = false;
      return n;
    },
  };
}

/** Một khung EVENT nhận được: CHỈ tên sự kiện, không giữ thân. */
interface SocketEventSeen {
  /** Thứ tự WebSocket của trang (1 = cái đầu tiên). */
  ws: number;
  name: string;
  t: number;
}

interface SocketWatch {
  sockets: number;
  /** Mốc `Date.now()` của từng CONNECT được chấp nhận. */
  acks: number[];
  connectErrors: number;
  forceLogoutFrames: number;
  /** Bằng chứng E12 (sửa E4/E12, 15-12): tên sự kiện của mọi khung `42[…]`, theo thứ tự nhận. */
  events: SocketEventSeen[];
  /** Mốc `Date.now()` của từng WebSocket đóng. */
  closes: number[];
}

/** Tên sự kiện của khung socket.io EVENT `42[/ns,][ackId]["tên",…]` — chỉ đọc tên, không đọc thân. */
function socketEventName(text: string): string | null {
  const m = /^42(?:\/[^,]*,)?\d*\["([A-Za-z0-9_:.-]{1,64})"/.exec(text);
  return m ? m[1] : null;
}

function watchSocket(page: Page): SocketWatch {
  const w: SocketWatch = { sockets: 0, acks: [], connectErrors: 0, forceLogoutFrames: 0, events: [], closes: [] };
  page.on("websocket", (ws) => {
    if (!SOCKET_IO_WS.test(ws.url())) return;
    w.sockets += 1;
    const index = w.sockets;
    ws.on("framereceived", (frame) => {
      const text = frameText(frame.payload);
      if (isSocketIoConnect(text)) w.acks.push(Date.now());
      else if (text.startsWith("44")) w.connectErrors += 1;
      else if (text.startsWith("42")) {
        if (text.includes("force_logout")) w.forceLogoutFrames += 1;
        const name = socketEventName(text);
        if (name !== null) w.events.push({ ws: index, name, t: Date.now() });
      }
    });
    ws.on("close", () => w.closes.push(Date.now()));
  });
  return w;
}

/** Tóm tắt dòng nhật ký `SocketHandler` từ mốc `since`: số dòng mỗi loại + tên sự kiện đã qua lớp lọc. */
function consoleSince(seen: SocketConsoleSeen[], since: number): Evidence {
  const names: Record<string, number> = {};
  const kinds: Record<string, number> = { thongBao: 0, dangKy: 0, khongChoPhep: 0 };
  for (const s of seen) {
    if (s.t < since) continue;
    if (s.kind === "nhan" && s.name) names[s.name] = (names[s.name] ?? 0) + 1;
    else kinds[s.kind] = (kinds[s.kind] ?? 0) + 1;
  }
  return { ...kinds, nhan: names };
}

/**
 * Cờ của TRANG (E12, sửa E4/E12): chỉ trả có/không. `switchPendingAtLoad` là dấu
 * `qlts_shown_user` CÓ MẶT lúc tài liệu bắt đầu — đọc bởi script khởi tạo (chỉ đọc) — và đúng
 * bằng `isSessionSwitchPending()` của tài liệu ấy: biến module đọc dấu một lần, chỉ
 * `endSessionSwitch` (lúc gửi form đăng nhập) tắt được (`session-switch-notice.ts`).
 */
const E12_SWITCH_AT_LOAD = "__e2e_e12_switchAtLoad";

async function readPageFlags(page: Page, userId: number): Promise<Evidence & { generation?: number }> {
  return page
    .evaluate(
      (o) => {
        const w = window as unknown as Record<string, unknown>;
        const parse = (key: string): unknown => {
          try {
            const raw = window.localStorage.getItem(key);
            return raw === null ? null : (JSON.parse(raw) as unknown);
          } catch {
            return "loi";
          }
        };
        const store = parse("auth-storage") as { state?: { user?: { id?: unknown } | null } } | null | string;
        const storeUserId = store && typeof store === "object" ? store.state?.user?.id ?? null : null;
        const epoch = parse("qlts_login_epoch") as { u?: unknown } | null | string;
        const epochUserId = epoch && typeof epoch === "object" ? epoch.u ?? null : null;
        let shownMarkNow: boolean | string;
        try {
          shownMarkNow = window.sessionStorage.getItem("qlts_shown_user") !== null;
        } catch {
          shownMarkNow = "loi";
        }
        const atLoad = w[o.atLoadKey];
        return {
          apiLoggedOut: !!w.__qlts_logged_out,
          generation: typeof w.__qlts_auth_generation === "number" ? (w.__qlts_auth_generation as number) : 0,
          switchPendingAtLoad: typeof atLoad === "boolean" ? atLoad : "khong-do",
          shownMarkNow,
          storeHasUser: storeUserId !== null,
          storeUserIsB: storeUserId === o.id,
          epochUserIsB: epochUserId === o.id,
        };
      },
      { id: userId, atLoadKey: E12_SWITCH_AT_LOAD }
    )
    .catch(() => ({ loiDoc: true }));
}

// `readInboxEvidence` (hộp thư của người trong hũ) ở `./helpers/safe-api`.

/** Đếm tên sự kiện nhận được từ mốc `since` (chỉ tên + số lần). */
function eventNamesSince(events: SocketEventSeen[], since: number): Record<string, number> {
  const out: Record<string, number> = {};
  for (const e of events) {
    if (e.t >= since) out[e.name] = (out[e.name] ?? 0) + 1;
  }
  return out;
}

/**
 * Dòng nhật ký của `SocketHandler` (sửa E4/E12, 15-12): sự kiện đã QUA lớp lọc phiên của dịch vụ
 * (`onAny` đăng ký qua sổ listener nên bị bọc như mọi listener nghiệp vụ), thông báo đã tới
 * `handleNewNotification`, và lượt đăng ký / từ chối listener. CHỈ giữ loại dòng + tên sự kiện:
 * thân dòng (có thể mang dữ liệu khi bật gỡ lỗi) KHÔNG được giữ.
 */
interface SocketConsoleSeen {
  kind: "nhan" | "thongBao" | "dangKy" | "khongChoPhep";
  name?: string;
  t: number;
}

function watchSocketConsole(page: Page): SocketConsoleSeen[] {
  const seen: SocketConsoleSeen[] = [];
  page.on("console", (msg) => {
    const text = msg.text();
    if (!text.startsWith("[SocketHandler]")) return;
    const t = Date.now();
    const got = /Event received: ([A-Za-z0-9_:.-]{1,64})/.exec(text);
    if (got) seen.push({ kind: "nhan", name: got[1], t });
    else if (text.includes("Received new notification")) seen.push({ kind: "thongBao", t });
    else if (text.includes("Registering event listeners")) seen.push({ kind: "dangKy", t });
    else if (text.includes("Realtime not allowed")) seen.push({ kind: "khongChoPhep", t });
  });
  return seen;
}

async function waitForSocketAck(w: SocketWatch, since: number, message: string): Promise<void> {
  await expect
    .poll(() => w.acks.filter((t) => t >= since).length, { message, timeout: STEP_TIMEOUT_MS })
    .toBeGreaterThan(0);
}

// ---------------------------------------------------------------------------
// Quan sát "sau mốc chuyển" (E7, E10, E11) — cài bằng addInitScript
// ---------------------------------------------------------------------------

const WATCH_ARMED = "e2e-session-watch:armed";
const WATCH_ACTIVE = "e2e-session-watch:active";

interface WatchTotals {
  docs: number;
  injected: number;
  scans: number;
  hits: number;
  toasts: number;
}

interface SwitchWatch {
  totals(): WatchTotals;
}

/**
 * Mỗi tài liệu MỚI của trang chạy script này trước mã ứng dụng. Chỉ tài liệu nạp SAU khi
 * `armSwitchWatch` đặt `window.name` mới hoạt động (quyết một lần lúc khởi tạo — tài
 * liệu cũ còn hiện X trước khi rời trang KHÔNG bị tính). Tài liệu đầu tiên sau mốc
 * (cờ trong `window.name`) ghi `auth-storage` nếu ca yêu cầu (E7).
 * Đếm: số lần quét, số lần thấy chuỗi dò (toàn `document` + giá trị ô nhập), số toast
 * mang câu "đã chuyển sang tài khoản khác" (mỗi phần tử tính một lần).
 */
async function installSwitchWatch(
  page: Page,
  needles: string[],
  authStorageForFirstDoc: string | null
): Promise<SwitchWatch> {
  const perDoc = new Map<string, WatchTotals>();
  await page.exposeFunction("__e2eSessionWatch", (docId: string, payload: string) => {
    const parsed: unknown = JSON.parse(payload);
    if (!parsed || typeof parsed !== "object") return;
    const p = parsed as Record<string, unknown>;
    const num = (k: string) => (typeof p[k] === "number" ? (p[k] as number) : 0);
    perDoc.set(docId, {
      docs: 1,
      injected: num("injected"),
      scans: num("scans"),
      hits: num("hits"),
      toasts: num("toasts"),
    });
  });
  await page.addInitScript(
    (o) => {
      const current = window.name;
      if (current !== o.armed && current !== o.active) return;
      const w = window as unknown as {
        __e2eSessionWatch?: (docId: string, payload: string) => unknown;
      };
      const docId = Math.random().toString(36).slice(2);
      const state = { injected: 0, scans: 0, hits: 0, toasts: 0 };
      let lastSent = "";
      const send = () => {
        const fn = w.__e2eSessionWatch;
        const payload = JSON.stringify(state);
        if (typeof fn !== "function" || payload === lastSent) return;
        lastSent = payload;
        void fn(docId, payload);
      };
      if (current === o.armed) {
        window.name = o.active;
        if (o.authStorage !== null) {
          try {
            window.localStorage.setItem("auth-storage", o.authStorage);
            state.injected += 1;
          } catch {
            // ghi hỏng ⇒ injected = 0 ⇒ ca tự báo dựng hỏng
          }
        }
      }
      const seen = new WeakSet<Element>();
      const scan = () => {
        state.scans += 1;
        let text = document.documentElement ? document.documentElement.textContent || "" : "";
        document.querySelectorAll("input, textarea").forEach((el) => {
          text += "\n" + (el as HTMLInputElement).value;
        });
        let urgent = false;
        if (o.needles.some((n) => n.length > 0 && text.includes(n))) {
          state.hits += 1;
          urgent = true;
        }
        document.querySelectorAll("li[data-sonner-toast]").forEach((li) => {
          if (!seen.has(li) && (li.textContent || "").includes(o.toastText)) {
            seen.add(li);
            state.toasts += 1;
            urgent = true;
          }
        });
        if (urgent || state.scans === 1) send();
      };
      const start = () => {
        scan();
        new MutationObserver(scan).observe(document, {
          subtree: true,
          childList: true,
          characterData: true,
          attributes: true,
        });
      };
      if (document.documentElement) start();
      else document.addEventListener("DOMContentLoaded", start, { once: true });
      window.setInterval(() => {
        scan();
        send();
      }, 250);
      window.addEventListener("pagehide", send);
    },
    {
      needles,
      authStorage: authStorageForFirstDoc,
      armed: WATCH_ARMED,
      active: WATCH_ACTIVE,
      toastText: ACCOUNT_SWITCHED_TEXT,
    }
  );
  return {
    totals() {
      const t: WatchTotals = { docs: 0, injected: 0, scans: 0, hits: 0, toasts: 0 };
      for (const d of perDoc.values()) {
        t.docs += d.docs;
        t.injected += d.injected;
        t.scans += d.scans;
        t.hits += d.hits;
        t.toasts += d.toasts;
      }
      return t;
    },
  };
}

async function armSwitchWatch(page: Page): Promise<void> {
  await page.evaluate((name) => {
    window.name = name;
  }, WATCH_ARMED);
}

// ---------------------------------------------------------------------------
// E8b — cắm bản ghi `success` còn tươi vào nhật ký làm mới (CHOT W6.4)
// ---------------------------------------------------------------------------

interface PlantResult {
  plantedAt: number;
  epochFound: boolean;
  readBackKind: string;
  readBackPhase: string;
  localStorageJournalPresent: boolean;
}

/**
 * Ghi `{resultKind: "success", phase: "in-flight", updatedAt = until = Date.now() − tuổi}`
 * mang kỷ nguyên đăng nhập hiện có (`refresh-coordination/storage.ts` kiểm dạng bản ghi;
 * `lock.ts` đọc `updatedAt`). Đọc lại chỉ để chẩn đoán, không phải phép khẳng định.
 */
async function plantFreshSuccessRecord(page: Page, ageMs: number): Promise<PlantResult> {
  return page.evaluate(async (age) => {
    const rawEpoch = window.localStorage.getItem("qlts_login_epoch");
    let epoch: string | null = null;
    try {
      const v: unknown = rawEpoch ? JSON.parse(rawEpoch) : null;
      const e = v && typeof v === "object" ? (v as { e?: unknown }).e : undefined;
      if (typeof e === "string" && e.length > 0) epoch = e;
    } catch {
      epoch = null;
    }
    const plantedAt = Date.now() - age;
    if (epoch === null) {
      // Không ghi: bản ghi không mang kỷ nguyên thì không chứng minh được "cùng phiên".
      return {
        plantedAt,
        epochFound: false,
        readBackKind: "(không ghi)",
        readBackPhase: "(không ghi)",
        localStorageJournalPresent: window.localStorage.getItem("qlts_refresh_journal") !== null,
      };
    }
    const record: Record<string, unknown> = {
      attemptId: `e2e-e8b-${Math.random().toString(36).slice(2)}`,
      owner: "e2e-e8b",
      phase: "in-flight",
      generationBefore: null,
      resultKind: "success",
      status: 200,
      until: plantedAt,
      updatedAt: plantedAt,
      loginEpoch: epoch,
    };
    const db = await new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open("qlts-refresh-coordination", 1);
      req.onupgradeneeded = () => {
        if (!req.result.objectStoreNames.contains("journal")) {
          req.result.createObjectStore("journal");
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
      req.onblocked = () => reject(new Error("indexedDB.open bị chặn"));
    });
    try {
      await new Promise<void>((resolve, reject) => {
        const tx = db.transaction("journal", "readwrite");
        tx.objectStore("journal").put(record, "current");
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error);
      });
      const back = await new Promise<unknown>((resolve, reject) => {
        const tx = db.transaction("journal", "readonly");
        const r = tx.objectStore("journal").get("current");
        r.onsuccess = () => resolve(r.result);
        r.onerror = () => reject(r.error);
      });
      const b = back && typeof back === "object" ? (back as Record<string, unknown>) : {};
      return {
        plantedAt,
        epochFound: epoch !== null,
        readBackKind: String(b.resultKind),
        readBackPhase: String(b.phase),
        localStorageJournalPresent: window.localStorage.getItem("qlts_refresh_journal") !== null,
      };
    } finally {
      db.close();
    }
  }, ageMs);
}

// ---------------------------------------------------------------------------
// Dựng chung E8 / E8b / E9: đăng nhập X, mất cookie mã, POST đăng xuất đầu bị 403
// ---------------------------------------------------------------------------

interface CsrfLossSetup {
  oldUrl: string;
  c0: string;
}

async function reachCsrfRejectedDialog(
  page: Page,
  context: BrowserContext,
  ev: Evidence
): Promise<CsrfLossSetup> {
  const x = officerAccount();
  await test.step("X: cán bộ đăng nhập qua form", () => loginViaForm(page, x));
  const oldUrl = page.url();
  ev.oldPath = pathOf(oldUrl);
  const c0 = await jarCookie(context, "csrf_token", "/");
  if (!c0) throw new Error("sau đăng nhập không có cookie csrf_token — lỗi DỰNG");
  ev.c0 = sha8(c0.value);
  // Tình huống thật: cookie mã chống giả mạo hết hạn 24 giờ trong khi phiên còn sống.
  await context.clearCookies({ name: "csrf_token" });
  if (await jarCookie(context, "csrf_token", "/")) {
    throw new Error("clearCookies không gỡ được csrf_token — lỗi DỰNG");
  }
  // D5 (a): máy chủ hằng đêm không có lớp chống giả mạo ⇒ dựng 403 cho POST đầu.
  const rejected = await rejectFirstLogoutWithCsrf403(page);
  await clickLogout(page);
  await expectLogoutDialog(
    page,
    `đăng xuất bị 403 CSRF ⇒ phải ở lại trang với câu "${LOGOUT_NOT_CONFIRMED_TEXT}"`
  );
  ev.first403Hits = rejected.hits();
  return { oldUrl, c0: c0.value };
}

/** "Thử lại" ⇒ `/session-refresh` ⇒ làm mới THẬT ⇒ về đúng URL cũ. Trả số POST làm mới. */
async function retryThroughSessionRefresh(
  page: Page,
  oldUrl: string,
  ev: Evidence,
  clickRetry: () => Promise<void>
): Promise<number> {
  const refreshes = countCalls(page, "POST", REFRESH_PATH);
  refreshes.start();
  const refreshed = page.waitForResponse(
    (r) => isCall(r.request(), "POST", REFRESH_PATH) && r.status() === 200,
    { timeout: STEP_TIMEOUT_MS }
  );
  await clickRetry();
  await refreshed;
  await page.waitForURL((u) => samePlace(u.toString(), oldUrl), { timeout: STEP_TIMEOUT_MS });
  await page.waitForTimeout(SETTLE_MS);
  const n = refreshes.stop();
  ev.returnedPath = pathOf(page.url());
  return n;
}

/** Bấm Đăng xuất lần nữa; POST phải mang `x-csrf-token` BẰNG cookie mới và trả 204. */
async function logoutWithFreshToken(
  page: Page,
  context: BrowserContext,
  c0: string,
  ev: Evidence
): Promise<Cookie | undefined> {
  const c1 = await jarCookie(context, "csrf_token", "/");
  ev.c1 = fingerprint(c1);
  expect(
    Boolean(c1) && c1?.value !== c0,
    "sau khi quay về, cookie csrf_token phải có và KHÁC C0 (mã mới từ lần làm mới thật)"
  ).toBe(true);
  const r1 = await jarCookie(context, "refresh_token", "/api");
  ev.r1 = fingerprint(r1);
  const req = page.waitForRequest((r) => isCall(r, "POST", LOGOUT_PATH), {
    timeout: STEP_TIMEOUT_MS,
  });
  const resp = page.waitForResponse((r) => isCall(r.request(), "POST", LOGOUT_PATH), {
    timeout: STEP_TIMEOUT_MS,
  });
  await clickLogout(page);
  const header = (await (await req).headerValue("x-csrf-token")) ?? "";
  ev.logoutHeader = header ? sha8(header) : "(vắng)";
  expect(
    header !== "" && header === c1?.value,
    "POST đăng xuất lần hai phải mang x-csrf-token BẰNG giá trị cookie csrf_token mới"
  ).toBe(true);
  const status = (await resp).status();
  ev.logoutStatus = status;
  expect(status, "đăng xuất bằng mã mới phải được máy chủ xác nhận (204)").toBe(204);
  return r1;
}

// ---------------------------------------------------------------------------
// E10 / E11 — "Bảo mật tài khoản" buộc đăng nhập lại, người khác vào hũ trong 2 s
// ---------------------------------------------------------------------------

async function runSecureAccountCase(
  id: "E10" | "E11",
  startPath: string,
  page: Page,
  context: BrowserContext,
  testInfo: TestInfo,
  /** Chỉ E11: đường mở phải được chuyển về đây TRƯỚC luồng E10 (khẳng định cứng). E10 không truyền. */
  expectedLandingPath?: string
): Promise<void> {
  const x = officerAccount();
  const y = accountantAccount();
  const ev: Evidence = { ca: id, startPath };
  let yPrincipal: Principal | undefined;
  let watch: SwitchWatch | undefined;
  try {
    await test.step("X: cán bộ đăng nhập qua form", () => loginViaForm(page, x));
    const xMe = await readMe(context, "X");
    // Y đăng nhập ở nơi khác TRƯỚC; cookie của Y chỉ vào hũ sau khi X bấm (xem dưới).
    yPrincipal = await safeLoginPrincipal({
      label: y.label,
      username: y.username,
      password: y.password,
    });
    const yMe = await readMe(yPrincipal, "Y");
    watch = await installSwitchWatch(page, needlesOf(xMe, yMe), null);

    // Dựng từ ngoài: (1) một dòng "đăng nhập đáng ngờ" chưa trả lời — nút "Không phải
    // tôi" chỉ hiện với dòng như thế, máy CI không có sẵn; (2) máy chủ trả
    // `relogin_required: true` — tình huống thật: máy chủ không xác định được phiên hiện
    // tại nên thu hồi mọi phiên (`app/routers/security.py`), khó dựng thật trong CI.
    await page.route(isPath(LOGIN_HISTORY_PATH), async (route) => {
      const req = route.request();
      if (req.method() !== "GET") {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        headers: await corsHeaders(req, page),
        contentType: "application/json",
        body: JSON.stringify({
          total: 1,
          items: [
            {
              id: 990_001,
              login_at: new Date().toISOString(),
              ip_address: "127.0.0.1",
              country: null,
              city: null,
              device_type: "desktop",
              browser: "Chrome",
              os: "Linux",
              is_new_ip: true,
              is_new_device: true,
              is_new_location: false,
              risk_score: 80,
              is_suspicious: true,
              user_response: null,
              responded_at: null,
            },
          ],
        }),
      });
    });
    await page.route(isPath(SECURE_ACCOUNT_PATH), async (route) => {
      const req = route.request();
      if (req.method() !== "POST") {
        await route.continue();
        return;
      }
      await route.fulfill({
        status: 200,
        headers: await corsHeaders(req, page),
        contentType: "application/json",
        body: JSON.stringify({
          message: "Account secured",
          sessions_revoked: 1,
          relogin_required: true,
        }),
      });
    });

    await page.goto(startPath);
    if (expectedLandingPath !== undefined) {
      // E11 (Codex N3): khẳng định CỨNG lần chuyển hướng. `poll` chứ không đọc một lần: `redirect()` của trang có thể về
      // dạng 307, hoặc sau khi khung dashboard (`loading.tsx`) đã stream — khi ấy URL đổi sau lần tải đầu [SUY].
      await expect
        .poll(() => pathOf(page.url()), {
          message: `${startPath} phải chuyển về ${expectedLandingPath}`,
          timeout: STEP_TIMEOUT_MS,
        })
        .toBe(expectedLandingPath);
    }
    ev.landedPath = pathOf(page.url());
    const notMe = page.getByRole("button", { name: "Không phải tôi" }).first();
    await expect(notMe, 'màn hình phải hiện nút "Không phải tôi" (lỗi DỰNG nếu đỏ ở đây)').toBeVisible({
      timeout: STEP_TIMEOUT_MS,
    });
    const markerBefore = await page.evaluate(() => window.sessionStorage.getItem("qlts_shown_user") === null);
    expect(markerBefore, "trước khi bấm, sessionStorage KHÔNG được có qlts_shown_user").toBe(true);

    await notMe.click();
    const confirm = page.getByRole("button", { name: "Bảo mật ngay" });
    await expect(confirm, 'hộp thoại xác nhận phải có nút "Bảo mật ngay"').toBeVisible({
      timeout: STEP_TIMEOUT_MS,
    });
    const secured = page.waitForResponse((r) => isCall(r.request(), "POST", SECURE_ACCOUNT_PATH), {
      timeout: STEP_TIMEOUT_MS,
    });
    await armSwitchWatch(page);
    await confirm.click();
    await secured;
    // Tình huống thật: trong 2 s màn hình còn báo, một người khác đăng nhập trên cùng
    // trình duyệt. Không có sự kiện `storage` ⇒ listener kỷ nguyên không chạy.
    const t0 = Date.now();
    await context.addCookies(await yPrincipal.cookies());
    const addMs = Date.now() - t0;
    ev.addCookiesMs = addMs;
    if (addMs >= SECURE_RELOGIN_DELAY_MS) {
      throw new Error(`cookie của Y vào hũ sau ${addMs} ms ≥ 2 s — lỗi DỰNG, ca không đo được`);
    }

    await expect
      .poll(() => pathOf(page.url()), {
        message: "sau khi đi, tab phải tới Hồ sơ (/profile) của người đang giữ cookie",
        timeout: STEP_TIMEOUT_MS,
      })
      .toBe("/profile");
    await expect
      .poll(() => showsIdentity(page, yMe, true), {
        message: "Hồ sơ phải hiện đúng người Y (thanh bên + ô Tên đăng nhập)",
        timeout: TOAST_DEADLINE_MS,
      })
      .toBe(true);
    await expect(
      page.locator(TOAST_SELECTOR).filter({ hasText: ACCOUNT_SWITCHED_TEXT }).first(),
      `phải báo "${ACCOUNT_SWITCHED_TEXT}"`
    ).toBeVisible({ timeout: TOAST_DEADLINE_MS });
    await page.waitForTimeout(TOAST_SETTLE_MS);
    const t = watch.totals();
    ev.watch = t;
    expect(t.docs > 0 && t.scans > 0, "bộ quan sát sau mốc phải đã chạy (lỗi DỰNG nếu đỏ ở đây)").toBe(true);
    expect(t.toasts, `câu "${ACCOUNT_SWITCHED_TEXT}" phải hiện ĐÚNG 1 lần`).toBe(1);
    expect(t.hits, "sau mốc chuyển: 0 lần họ tên / email của X trong toàn document").toBe(0);
  } finally {
    if (watch && ev.watch === undefined) ev.watch = watch.totals();
    await report(id, ev, testInfo);
    await yPrincipal?.dispose();
  }
}

// ---------------------------------------------------------------------------
// E13 — hỏi `/auth/refresh` bằng một hũ RIÊNG chỉ mang cookie refresh
// ---------------------------------------------------------------------------

// `JarCookie`, `cookieFields`, `refreshWithOnlyRefreshCookie`, `probeWithOnlyCookie`: ở `./helpers/safe-api`.

/** E13 (V-4): mọi yêu cầu `/api` của TRANG (kể cả máy chủ khác nguồn) — bộ lọc huỷ chúng trừ `POST` đăng xuất. */
const BACKGROUND_FILTER_PATTERN = "**/api/**";
/**
 * E13 (V-4) ĐỐI CHỨNG DƯƠNG của bộ lọc: trang mở bằng thao tác giao diện (`page.goto`) để TRANG tự gọi một yêu cầu nền ĐÃ BIẾT.
 * `SecurityClient` (`useQuery(["loginHistory"])`) gọi `GET /api/security/login-history` lúc mount — E10/E11 đã dựa vào đúng
 * yêu cầu này (`page.route` trả hàng giả cho nó). Đo V0b: trang IM LẶNG suốt 10 s (`abortedTotal = 0`) nên bộ lọc mới được
 * chứng minh VÔ HẠI, chưa được chứng minh là CÓ CHẶN — đối chứng này lấp chỗ đó.
 */
const FILTER_CONTROL_PATH = "/settings/security";
const FILTER_CONTROL_KEY = `GET ${LOGIN_HISTORY_PATH}`;
/**
 * E13 (V-4, Codex lượt 2 L4): MỘT mã lỗi RIÊNG mà bộ lọc dùng để huỷ (`route.abort`). Mã mặc định (`failed`) và các mã mạng
 * (`connectionrefused`, `aborted`, `timedout`…) cũng làm `requestfailed` nổ — đối chứng chỉ đòi `requestfailed` thì một lỗi mạng
 * ĐỘC LẬP (hoặc trang tự huỷ khi điều hướng) cũng làm nó đạt. `blockedbyclient` = "client chủ động chặn" (Playwright
 * `route.abort`: "The client chose to block the request"), không đường nào khác trong ca này tự sinh ra nó.
 */
const FILTER_ABORT_CODE = "blockedbyclient";
/**
 * `errorText` Chromium báo ở `requestfailed` cho yêu cầu bị huỷ bằng `FILTER_ABORT_CODE` (project `e2e-workflow` = Desktop Chrome,
 * `playwright.config.ts`; nightly cài `chromium`). Nguồn TRONG KHO (không đoán):
 *  - playwright-core 1.58.0 (bản khoá ở `frontend/package-lock.json`), `lib/server/chromium/crNetworkManager.js`: `errorReasons`
 *    đổi `"blockedbyclient"` → lý do CDP `BlockedByClient` (mỗi mã một lý do riêng); `request.failure().errorText` =
 *    `errorText` của sự kiện CDP `Network.loadingFailed` (`_onLoadingFailed`) — chuỗi lỗi mạng của Chromium, dạng `net::ERR_<TÊN>`;
 *  - `smoke-all-pages.spec.ts` (`NOISE_PATTERNS`): chính dự án đã biết token `ERR_BLOCKED_BY_CLIENT` (kèm tiền tố `net::ERR_`)
 *    là thứ Chromium in cho yêu cầu bị client chặn.
 * Khớp theo TOKEN `ERR_BLOCKED_BY_CLIENT` đứng riêng (`\b` hai đầu ⇒ không là mảnh của token dài hơn như `…_BY_RESPONSE`):
 * `errorText` của các mã khác ở `errorReasons` KHÔNG chứa token này ⇒ không khớp. Chuỗi quan sát thật nằm ở bằng chứng
 * `filterControlErrorTexts` — lượt CI đầu đối chiếu.
 */
const FILTER_ABORT_ERROR_TEXT_TOKEN = /\bERR_BLOCKED_BY_CLIENT\b/;

/** `errorText` để GHI LOG (log CI công khai): chỉ mã lỗi mạng, ký tự lạ ⇒ `?`, cắt ngắn — không để URL / chuỗi tuỳ ý lọt vào. */
function loggableErrorText(text: string): string {
  return text.replace(/[^A-Za-z0-9_:. -]/g, "?").slice(0, 60);
}

/** Cặp tên → giá trị của header `cookie` một yêu cầu đã gửi. Giá trị chỉ dùng để băm sha8, KHÔNG in. */
function cookieHeaderPairs(header: string): Map<string, string> {
  const out = new Map<string, string>();
  for (const part of header.split(";")) {
    const eq = part.indexOf("=");
    if (eq <= 0) continue;
    out.set(part.slice(0, eq).trim(), part.slice(eq + 1).trim());
  }
  return out;
}

// ---------------------------------------------------------------------------
// Các ca
// ---------------------------------------------------------------------------

test.describe("Đóng phiên / đổi người — lớp đầu web và luồng đăng xuất (việc 1)", () => {
  // retries 0: mỗi lần xanh/đỏ là ĐÚNG một lần đo (`playwright.config.ts` đặt retries 2 ở CI).
  // mode default: một ca đỏ không làm các ca sau bị bỏ qua.
  test.describe.configure({ mode: "default", retries: 0, timeout: TEST_TIMEOUT_MS });

  /**
   * E0 = E2 (SUA S6.1) — kịch bản C2. Bất biến I10: lớp đầu web không xoá cookie của
   * phiên đang sống.
   * Tình huống thật: tab A bấm một lối `/login?force_login=true`; phản hồi của lớp đầu
   * web (đã quyết bằng cookie của A) về SAU khi người B vừa đăng nhập ở tab khác.
   *
   * Cơ chế giữ — sửa 15-12 (lượt CI 49495904759: bản CDP `Fetch` giai đoạn phản hồi đỏ
   * SAI lý do; [SUY] nó cũng không tạo được thứ tự, vì Chromium lưu Set-Cookie ở tầng mạng
   * trước khi phản hồi tới bộ chặn DevTools):
   *  1. `page.route` giữ ĐÚNG yêu cầu tài liệu khung chính của `page.goto` ở giai đoạn yêu
   *     cầu — chưa có gì rời trình duyệt. Yêu cầu khác khớp mẫu ⇒ huỷ + ghi ⇒ ca KHÔNG
   *     hợp lệ.
   *  2. QUYẾT: hỏi máy chủ thật bằng một APIRequestContext RIÊNG mang ảnh chụp hũ của A,
   *     `maxRedirects: 0`. Hũ riêng ⇒ Set-Cookie KHÔNG chạm hũ trình duyệt lúc hỏi.
   *     (`route.fetch()` thì CÓ chạm: nó đi qua `context.request`, hũ chung, và ghi
   *     Set-Cookie ngay khi có header — `playwright-core` 1.58 `server/fetch.js:273-276`,
   *     `:488-489` ⇒ lệnh xoá áp TRƯỚC khi B đăng nhập ⇒ main có thể xanh giả.)
   *  3. B đăng nhập bằng `context.request` (cùng hũ); chụp mốc. Đối chứng dương cho kênh
   *     ĐỌC Set-Cookie: phản hồi đăng nhập của B (cùng loại APIResponse) phải cho thấy dòng
   *     ghi `refresh_token`.
   *  4. Cắm cookie mồi HttpOnly cùng domain / Path / SameSite với `refresh_token` của B.
   *  5. ÁP: `route.fulfill` phản hồi của bước 2 (nguyên status, header, từng dòng
   *     Set-Cookie, thân) + một dòng xoá cookie mồi đúng dạng Next + một header dấu.
   *  6. Tự chứng minh: bước đầu của điều hướng A mang đúng URL, status và dấu; cookie mồi
   *     đã bị xoá (trình duyệt THẬT SỰ áp Set-Cookie của phản hồi giao lại, kể cả lệnh xoá
   *     cookie HttpOnly ở `/api`); đúng 1 lượt khớp mẫu. Thiếu một ⇒ "E0 KHÔNG hợp lệ".
   *  7. PHÉP KIỂM QUYẾT ĐỊNH: `refresh_token` (/api) trong hũ == mốc B.
   * Luật "không thấy lệnh xoá ⇒ không hợp lệ": phản hồi 2xx (lớp đầu web để trang đăng
   * nhập hiện ra trong khi phiên A sống) mà không mang lệnh xoá `refresh_token` ⇒ KHÔNG hợp
   * lệ — đúng triệu chứng của bản CDP. Phản hồi 3xx (nhánh: 307 `/profile`) không bị luật
   * này chặn: đối chứng dương ở bước 3 chứng minh "không có Set-Cookie" là thật, không mù.
   * DỰ ĐOÁN `ci/…-nen` (main): 200 + ba lệnh xoá (`proxy.ts:316-318`) ⇒ đỏ ở bước 7.
   * Nhánh: 307 `/profile`, không Set-Cookie ⇒ xanh ở bước 7, rồi thêm hành vi E2.
   */
  test("E0/E2 — C2: phản hồi force_login của tab A về SAU khi B đăng nhập ⇒ hũ giữ nguyên cookie của B", async ({
    page,
    context,
  }, testInfo) => {
    const x = officerAccount();
    const y = accountantAccount();
    const ev: Evidence = { ca: "E0/E2" };
    const invalid = (why: string) => new Error(`E0 KHÔNG hợp lệ — ${why} (không phải lý do đỏ mong đợi)`);
    const isForceLogin = (url: URL) => url.pathname === "/login" && url.searchParams.get("force_login") === "true";
    // Mốc thời gian tương đối (ms) kể từ lúc A bấm; -1 = chưa tới.
    const t = { held: -1, decided: -1, bLoginStart: -1, bLoginDone: -1, release: -1, fulfilled: -1, navDone: -1 };
    let t0 = 0;
    const mark = (key: keyof typeof t) => {
      t[key] = Date.now() - t0;
    };
    const hits: Evidence[] = [];
    // Gắn sớm (cùng tham chiếu) để báo cáo ở `finally` có số liệu kể cả khi ca dừng sớm.
    ev.routeHits = hits;
    ev.t = t;
    const hold: { route?: Route; released: boolean } = { released: false };
    const held = createDeferred<Request>();
    const holdDocument = async (route: Route) => {
      const req = route.request();
      let mainFrame = false;
      try {
        mainFrame = req.frame() === page.mainFrame();
      } catch {
        mainFrame = false;
      }
      const isDocument =
        req.isNavigationRequest() && mainFrame && req.resourceType() === "document" && req.method() === "GET";
      const take = !hold.route && isDocument;
      hits.push({
        t: Date.now() - t0,
        resourceType: req.resourceType(),
        navigation: req.isNavigationRequest(),
        mainFrame,
        method: req.method(),
        held: take,
      });
      if (take) {
        hold.route = route;
        mark("held");
        held.resolve(req);
        return; // Giữ: chỉ thân ca giao phản hồi (bước 5).
      }
      await route.abort().catch(() => undefined);
    };
    try {
      await test.step("A: cán bộ X đăng nhập qua form, mở Hồ sơ (trang ít request nền)", async () => {
        await loginViaForm(page, x);
        await page.goto("/profile");
      });
      const userAgent = await page.evaluate(() => navigator.userAgent);
      await page.route(isForceLogin, holdDocument);

      // 1. A mở force_login; yêu cầu tài liệu bị giữ TRƯỚC khi rời trình duyệt.
      t0 = Date.now();
      const navA = page.goto("/login?force_login=true", { timeout: 90_000 });
      navA.catch(() => undefined);
      const req = await withDeadline(
        held.promise,
        STEP_TIMEOUT_MS,
        "E0 KHÔNG hợp lệ — page.route không bắt được yêu cầu tài liệu /login?force_login=true của khung chính (không phải lý do đỏ mong đợi)"
      );
      const heldUrl = new URL(req.url());
      ev.held = {
        url: heldUrl.pathname + heldUrl.search,
        resourceType: req.resourceType(),
        stage: "yêu cầu (page.route) → máy chủ thật, hũ riêng mang cookie của A → giữ → route.fulfill sau B",
      };

      // 2. QUYẾT theo cookie của A — hũ riêng, không chạm hũ trình duyệt.
      const jarA = await context.cookies();
      const accessA = jarA.find((c) => c.name === "access_token" && c.path === "/" && c.value !== "");
      const refreshA = jarA.find((c) => c.name === "refresh_token" && c.path === "/api" && c.value !== "");
      if (!accessA) {
        throw invalid("hũ của A không có access_token (/) lúc bấm — phiên A không sống, không phải kịch bản C2");
      }
      ev.cookieA = {
        names: jarA.map((c) => `${c.name}@${c.path}`),
        access_token: sha8(accessA.value),
        refresh_token: fingerprint(refreshA),
      };
      // Cookie đi từ hũ riêng (ảnh chụp của A), không từ header của yêu cầu trình duyệt. Hũ riêng do
      // `replayRequestWithJar` dựng, dùng một lần, dọn ngay (nằm ở `./helpers/safe-api`).
      const reqHeaders: Record<string, string> = { ...req.headers(), "user-agent": userAgent };
      delete reqHeaders.cookie;
      const decided = await replayRequestWithJar(jarA, req, reqHeaders, "E0/E2: hỏi máy chủ bằng cookie của A");
      const heldHeaders = decided.headersArray;
      const heldBody = decided.body;
      const heldStatus = decided.status;
      const heldCookies = setCookieVerdicts(heldHeaders);
      const heldHeaderNames = [...new Set(heldHeaders.map((h) => h.name.toLowerCase()))];
      const location = decided.headers["location"];
      const locationPath = location ? pathOf(new URL(location, req.url()).href) : null;
      mark("decided");
      ev.heldResponse = {
        status: heldStatus,
        headerNames: heldHeaderNames,
        setCookie: describeVerdicts(heldCookies),
        location: locationPath,
        bodyBytes: heldBody.length,
      };
      console.log(
        `[bang-chung E0/E2] phản hồi giữ: url=${heldUrl.pathname}${heldUrl.search} loại=${req.resourceType()} ` +
          `giai-đoạn=yêu-cầu(page.route)→máy-chủ-thật(cookie A, hũ riêng) status=${heldStatus} ` +
          `header=[${heldHeaderNames.join(",")}] ` +
          `set-cookie=[${describeVerdicts(heldCookies).join(",") || "(không có)"}]` +
          (locationPath ? ` location=${locationPath}` : "")
      );
      if (heldStatus >= 200 && heldStatus < 300) {
        if (!heldCookies.some((c) => c.name === "refresh_token" && c.deletes)) {
          throw invalid(
            `phản hồi giữ để trang đăng nhập hiện ra (status ${heldStatus}) trong khi phiên A sống mà KHÔNG thấy lệnh xoá refresh_token`
          );
        }
      } else if (heldStatus >= 300 && heldStatus < 400) {
        if (!location) throw invalid(`phản hồi giữ là chuyển hướng ${heldStatus} mà không có Location`);
      } else {
        throw invalid(`phản hồi giữ có status ${heldStatus} — không phải 2xx / 3xx`);
      }

      // 3. B đăng nhập trên cùng trình duyệt; đối chứng dương; mốc.
      mark("bLoginStart");
      const bLogin = await test.step("B: kế toán Y đăng nhập vào cùng hũ trong lúc yêu cầu của A đang bị giữ", () =>
        loginIntoJar(context, y, userAgent)
      );
      mark("bLoginDone");
      ev.bLoginSetCookie = describeVerdicts(bLogin);
      if (!bLogin.some((c) => c.name === "refresh_token" && !c.deletes)) {
        throw invalid(
          "đối chứng dương hỏng: phản hồi đăng nhập của B không cho thấy dòng Set-Cookie ghi refresh_token — kênh đọc Set-Cookie không chứng minh được"
        );
      }
      const snapAccess = await jarCookie(context, "access_token", "/");
      const snapRefresh = await jarCookie(context, "refresh_token", "/api");
      if (!snapAccess || !snapRefresh) {
        throw invalid("mốc B thiếu access_token (/) hoặc refresh_token (/api)");
      }
      if (snapAccess.value === accessA.value || (refreshA && snapRefresh.value === refreshA.value)) {
        throw invalid("mốc B: cookie trong hũ không đổi sau khi B đăng nhập — hũ chưa sang B");
      }
      ev.mocB = { access_token: sha8(snapAccess.value), refresh_token: sha8(snapRefresh.value) };
      console.log(
        `[bang-chung E0/E2] mốc B: access_token=${sha8(snapAccess.value)} refresh_token=${sha8(snapRefresh.value)}`
      );
      const yMe = await readMe(context, "Y (hũ sau khi B đăng nhập)");

      // 4. Cookie mồi: cùng domain / Path / SameSite với refresh_token của B, HttpOnly.
      const canaryValue = randomBytes(12).toString("hex");
      await context.addCookies([
        {
          name: E0_CANARY_COOKIE,
          value: canaryValue,
          domain: snapRefresh.domain,
          path: snapRefresh.path,
          expires: snapRefresh.expires,
          httpOnly: true,
          secure: snapRefresh.secure,
          sameSite: snapRefresh.sameSite,
        },
      ]);
      const planted = await jarCookie(context, E0_CANARY_COOKIE, snapRefresh.path);
      if (!planted || planted.value !== canaryValue || !planted.httpOnly) {
        throw invalid("không cắm được cookie mồi HttpOnly cùng Path với refresh_token");
      }

      // 5. ÁP: giao phản hồi đã quyết cho trình duyệt — SAU khi B đăng nhập xong.
      const route = hold.route;
      if (!route) throw invalid("mất yêu cầu đang giữ");
      const marker = randomBytes(8).toString("hex");
      mark("release");
      hold.released = true;
      await route.fulfill({
        status: heldStatus,
        headers: fulfillHeadersFrom(heldHeaders, [deleteCookieLine(E0_CANARY_COOKIE, snapRefresh.path)], marker),
        body: heldBody,
      });
      mark("fulfilled");
      let finalResp: Awaited<typeof navA>;
      try {
        finalResp = await navA;
      } catch (e) {
        throw invalid(`điều hướng của A bị cắt ngang (${(e as Error).message.slice(0, 120)})`);
      }
      await page.waitForLoadState("load");
      mark("navDone");

      // 6. Tự chứng minh (Playwright nuốt phần lớn lỗi giao thức của `fulfill` — phải đo).
      let first = finalResp ? finalResp.request() : null;
      while (first?.redirectedFrom()) first = first.redirectedFrom();
      const firstResp = first ? await first.response() : null;
      const delivered =
        first !== null &&
        firstResp !== null &&
        isForceLogin(new URL(first.url())) &&
        firstResp.status() === heldStatus &&
        firstResp.headers()[E0_MARKER_HEADER] === marker;
      const canaryAfter = await jarCookie(context, E0_CANARY_COOKIE, snapRefresh.path);
      const after = await jarCookie(context, "refresh_token", "/api");
      ev.release = {
        delivered,
        firstHopStatus: firstResp ? firstResp.status() : null,
        canary: canaryAfter ? "còn" : "đã xoá",
      };
      ev.pathAfterA = pathOf(page.url());
      ev.refreshAfter = fingerprint(after);
      console.log(
        `[bang-chung E0/E2] thả: t(ms) held=${t.held} decided=${t.decided} bLoginStart=${t.bLoginStart} ` +
          `bLoginDone=${t.bLoginDone} release=${t.release} fulfilled=${t.fulfilled} navDone=${t.navDone} | ` +
          `dấu=${delivered ? "khớp" : "KHÔNG khớp"} status-bước-đầu=${firstResp ? firstResp.status() : "?"} ` +
          `mồi=${canaryAfter ? "còn" : "đã xoá"} | lượt-khớp-mẫu=${hits.length} | A ở ${pathOf(page.url())} | ` +
          `refresh_token sau=${fingerprint(after)}`
      );
      if (!delivered) {
        throw invalid("trang A không nhận đúng phản hồi đã giữ (URL / status / header dấu của bước đầu không khớp)");
      }
      if (canaryAfter) {
        throw invalid(
          "cookie mồi còn sau khi giao phản hồi — trình duyệt không áp Set-Cookie của phản hồi giao lại, phép kiểm hũ vô nghĩa"
        );
      }
      if (hits.length !== 1) {
        throw invalid(`có ${hits.length} yêu cầu khớp mẫu force_login (chỉ được 1) — phép đo bẩn`);
      }
      if (!(t.decided <= t.bLoginStart && t.release >= t.bLoginDone)) {
        throw invalid("sai thứ tự: phải QUYẾT trước khi B đăng nhập và ÁP sau khi B đăng nhập xong");
      }

      // 7. PHÉP KIỂM QUYẾT ĐỊNH (E0 đỏ ở đây trên main).
      expect(
        fingerprint(after),
        "E0 — refresh_token (/api) trong hũ phải BẰNG mốc của B sau khi phản hồi force_login của A về"
      ).toBe(sha8(snapRefresh.value));

      // E2 — hành vi: trang B mở Hồ sơ thấy B.
      const pageB = await context.newPage();
      await pageB.goto("/profile");
      await expect
        .poll(() => showsIdentity(pageB, yMe, true), {
          message: "E2 — trang B mở /profile phải hiện đúng người B",
          timeout: TOAST_DEADLINE_MS,
        })
        .toBe(true);
    } finally {
      if (hold.route && !hold.released) await hold.route.abort().catch(() => undefined);
      await page.unrouteAll({ behavior: "ignoreErrors" }).catch(() => undefined);
      await report("E0-E2", ev, testInfo);
    }
  });

  /**
   * E1 — C1. Bất biến I10.
   * Tình huống thật: người B đăng nhập trên trình duyệt trước; tab A (của X) sau đó mở
   * một lối `force_login`. Lớp đầu web hỏi máy chủ bằng cookie của B ⇒ còn sống ⇒ Hồ sơ.
   * Dựng từ ngoài: B đăng nhập bằng `context.request` (cùng hũ).
   * Dự đoán main: ĐỎ ở phép kiểm hũ (main xoá ba cookie). Nhánh: xanh.
   */
  test("E1 — C1: B đăng nhập trước, A mở force_login ⇒ A tới Hồ sơ của B, hũ giữ cookie của B", async ({
    page,
    context,
  }, testInfo) => {
    const x = officerAccount();
    const y = accountantAccount();
    const ev: Evidence = { ca: "E1" };
    try {
      await test.step("A: cán bộ X đăng nhập qua form", () => loginViaForm(page, x));
      const userAgent = await page.evaluate(() => navigator.userAgent);
      await test.step("B: kế toán Y đăng nhập vào cùng hũ", () => loginIntoJar(context, y, userAgent));
      const snap = await jarCookie(context, "refresh_token", "/api");
      if (!snap) throw new Error("mốc B thiếu refresh_token (/api) — lỗi DỰNG");
      ev.mocB = sha8(snap.value);
      const yMe = await readMe(context, "Y");

      await page.goto("/login?force_login=true");
      await page.waitForLoadState("load");
      ev.pathAfterA = pathOf(page.url());
      const after = await jarCookie(context, "refresh_token", "/api");
      ev.refreshAfter = fingerprint(after);
      expect(fingerprint(after), "refresh_token (/api) trong hũ phải BẰNG mốc của B").toBe(sha8(snap.value));
      await expect
        .poll(() => pathOf(page.url()), { message: "A phải ở /profile", timeout: STEP_TIMEOUT_MS })
        .toBe("/profile");
      await expect
        .poll(() => showsIdentity(page, yMe, true), {
          message: "Hồ sơ ở tab A phải hiện đúng người B",
          timeout: TOAST_DEADLINE_MS,
        })
        .toBe(true);
    } finally {
      await report("E1", ev, testInfo);
    }
  });

  /**
   * E3 — C3. Bất biến I10 (không vòng `/login` ↔ trang trong).
   * Tình huống thật: phiên của A bị thu hồi từ một thiết bị khác ("Thu hồi mọi phiên khác").
   * Dựng từ ngoài: X đăng nhập ở một APIRequestContext riêng rồi gọi `revoke-all`.
   * Dự đoán main: XANH (main xử lý C3 đúng — xoá cookie chết rồi hiện ô). Nhánh: xanh.
   */
  test("E3 — C3: phiên A bị thu hồi từ nơi khác ⇒ A về ô đăng nhập, đăng nhập lại được, không vòng /login", async ({
    page,
  }, testInfo) => {
    const x = officerAccount();
    const ev: Evidence = { ca: "E3" };
    const sock = watchSocket(page);
    const loginNavs: number[] = [];
    let other: Principal | undefined;
    try {
      await test.step("A: cán bộ X đăng nhập qua form", () => loginViaForm(page, x));
      await waitForSocketAck(sock, 0, "A phải nối socket trước khi bị thu hồi (lệnh đẩy của máy chủ đi qua socket)");
      page.on("request", (r) => {
        if (r.isNavigationRequest() && r.frame() === page.mainFrame() && pathOf(r.url()) === "/login") {
          loginNavs.push(Date.now());
        }
      });
      other = await safeLoginPrincipal({
        label: "X ở thiết bị khác",
        username: x.username,
        password: x.password,
      });
      const revoked = await safePost(other, `${API_URL}${REVOKE_ALL_PATH}`, "X ở thiết bị khác: POST thu hồi mọi phiên khác", {
        headers: other.headers,
      });
      await expectOk(revoked, "X ở thiết bị khác: thu hồi mọi phiên khác", [204]);

      await expect(loginHeading(page), "A phải được đưa về ô đăng nhập sau khi phiên bị thu hồi").toBeVisible({
        timeout: STEP_TIMEOUT_MS,
      });
      await fillLoginForm(page, x);
      await expect
        .poll(() => pathOf(page.url()), {
          message: "đăng nhập lại xong A phải đáp trang chủ của cán bộ (/dashboard/officer)",
          timeout: STEP_TIMEOUT_MS,
        })
        .toBe("/dashboard/officer");
      await page.waitForTimeout(TOAST_SETTLE_MS);
      ev.finalPath = pathOf(page.url());
      ev.loginNavs = loginNavs.length;
      ev.forceLogoutFrames = sock.forceLogoutFrames;
      expect(
        loginNavs.length,
        "số lần điều hướng tới /login từ lúc thu hồi tới 5 s sau khi đăng nhập lại phải ≤ 2"
      ).toBeLessThanOrEqual(2);
    } finally {
      await report("E3", ev, testInfo);
      await other?.dispose();
    }
  });

  /**
   * E4 — cùng tài khoản. Bất biến I10.
   * Tình huống thật: X mở trang ở tab A (socket nối); X đăng nhập lại ở tab khác cùng
   * trình duyệt ⇒ máy chủ thu hồi phiên cũ cùng thiết bị và đẩy `force_logout` tới tab
   * A ⇒ hẹn giờ của tab A chạy `/login?force_login=true`.
   * Dựng từ ngoài: lần đăng nhập lại đi bằng `context.request` (cùng hũ, CÙNG User-Agent
   * của trang) — không ghi `localStorage`, nên tab A không sang thế hệ phiên mới trước
   * khi lệnh đẩy tới (nếu sang, socket cũ bị bỏ và hẹn giờ không bao giờ chạy).
   *
   * Phép so (sửa E4/E12, 15-12-2026 — CI nhánh đỏ vì hũ mang một refresh_token KHÁC mốc
   * nhưng vẫn có mặt): so CÙNG PHIÊN, không so giá trị cookie. Cùng tài khoản thì tài liệu mới
   * của tab A (sau `force_login` ⇒ 307 về trang) được khôi phục đăng nhập và làm mới chủ động
   * — `clearClientAuthState` của tài liệu cũ đã xoá mốc throttle — nên `/auth/refresh` XOAY
   * refresh_token trên CHÍNH hàng `user_session` của lần đăng nhập mới. Hai vế:
   *  (1) hũ CÒN refresh_token (/api) — main xoá cookie của lần đăng nhập mới ⇒ `(vắng)` ⇒ đỏ ở đây;
   *  (2) `jti` của cookie ấy là `refresh_jti` của một phiên SỐNG và phiên ấy là phiên của lần
   *      đăng nhập mới (máy chủ trả qua `GET /api/sessions`). Đối chứng dương ngay sau đăng nhập.
   * Bằng chứng: mọi POST `/api/auth/refresh` — lúc gửi (ms so với mốc), tài liệu thứ mấy, mã trả.
   * Dự đoán main: ĐỎ ở (1). Nhánh: xanh.
   */
  test("E4 — cùng tài khoản: máy chủ đẩy tab A, hẹn giờ force_login chạy ⇒ hũ giữ cookie của lần đăng nhập mới", async ({
    page,
    context,
  }, testInfo) => {
    const x = officerAccount();
    const ev: Evidence = { ca: "E4" };
    const sock = watchSocket(page);
    // Bằng chứng POST /api/auth/refresh: `doc` = số lần khung chính đã điều hướng (`framenavigated`,
    // phát lúc tài liệu mới được COMMIT — trước mọi script của nó) tính tới lúc gửi; `navs` = số yêu
    // cầu điều hướng khung chính đã phát (không tính chặng chuyển hướng).
    interface RefreshPost {
      at: number;
      doc: number;
      navs: number;
      path: string;
      st: number | null;
      done: boolean;
    }
    let docs = 0;
    let navs = 0;
    let snapAt = 0;
    let docsAtForceNav = -1;
    const refreshPosts: RefreshPost[] = [];
    const refreshByReq = new Map<Request, RefreshPost>();
    page.on("framenavigated", (f) => {
      if (f === page.mainFrame()) docs += 1;
    });
    page.on("request", (r) => {
      try {
        if (r.isNavigationRequest() && r.redirectedFrom() === null && r.frame() === page.mainFrame()) {
          navs += 1;
          if (docsAtForceNav < 0 && r.url().includes("force_login=true")) docsAtForceNav = docs;
        }
      } catch {
        // yêu cầu không gắn khung (service worker) — không phải điều hướng khung chính
      }
      if (!isCall(r, "POST", REFRESH_PATH)) return;
      const item: RefreshPost = { at: Date.now(), doc: docs, navs, path: pathOf(page.url()), st: null, done: false };
      refreshPosts.push(item);
      refreshByReq.set(r, item);
    });
    page.on("response", (r) => {
      const item = refreshByReq.get(r.request());
      if (item) item.st = r.status();
    });
    const settleRefresh = (r: Request) => {
      const item = refreshByReq.get(r);
      if (item) item.done = true;
    };
    page.on("requestfinished", settleRefresh);
    page.on("requestfailed", settleRefresh);
    try {
      await test.step("A: cán bộ X đăng nhập qua form", () => loginViaForm(page, x));
      await waitForSocketAck(sock, 0, "A phải nối socket trước khi máy chủ đẩy (lỗi DỰNG nếu đỏ ở đây)");
      const userAgent = await page.evaluate(() => navigator.userAgent);
      const forceNav = page.waitForRequest(
        (r) => r.isNavigationRequest() && r.frame() === page.mainFrame() && r.url().includes("force_login=true"),
        { timeout: STEP_TIMEOUT_MS }
      );
      forceNav.catch(() => undefined);
      await test.step("X đăng nhập lại trên cùng trình duyệt (cùng hũ, cùng thiết bị)", () =>
        loginIntoJar(context, x, userAgent)
      );
      const snap = await jarCookie(context, "refresh_token", "/api");
      if (!snap) throw new Error("mốc lần đăng nhập mới thiếu refresh_token (/api) — lỗi DỰNG");
      snapAt = Date.now();
      ev.mocMoi = sha8(snap.value);

      // Đối chứng dương: phiên của lần đăng nhập mới theo máy chủ (phiên của access token trong
      // hũ), và `jti` đọc từ refresh_token trong hũ khớp `refresh_jti` của CHÍNH phiên ấy. Đọc hũ
      // SAU lượt hỏi: tài liệu khác của trang có xoay trước đó thì cả hai vẫn cùng một lúc.
      const before = await readServerSessions(context);
      const control = await jarCookie(context, "refresh_token", "/api");
      const controlJti = control ? refreshJti(control) : null;
      const controlRow = controlJti === null ? undefined : before.rows.find((r) => r.refreshJti === controlJti);
      const newSessionId = before.currentSessionId;
      ev.controlRotated = control ? sha8(control.value) !== ev.mocMoi : null;
      if (before.status !== 200 || newSessionId === null || !controlRow || controlRow.id !== newSessionId) {
        throw new Error(
          `không xác định được phiên của lần đăng nhập mới (GET ${SESSIONS_PATH} ${before.status}, ` +
            `có phiên hiện tại: ${newSessionId !== null}, đọc được jti: ${controlJti !== null}, ` +
            `khớp một phiên sống: ${!!controlRow}, là phiên hiện tại: ${!!controlRow && controlRow.id === newSessionId}) — lỗi DỰNG`
        );
      }

      try {
        await forceNav;
      } catch {
        throw new Error(
          `tab A không chạy hẹn giờ force_login trong ${STEP_TIMEOUT_MS / 1000} s (force_logout nhận: ${sock.forceLogoutFrames}) — lỗi DỰNG`
        );
      }
      await page.waitForLoadState("load");
      await page.waitForTimeout(SETTLE_MS);
      ev.forceLogoutFrames = sock.forceLogoutFrames;
      ev.pathAfterA = pathOf(page.url());
      // Đọc hũ + hỏi máy chủ như MỘT cặp: không đọc khi một lần làm mới còn đang bay (máy chủ đã
      // xoay mà Set-Cookie chưa tới), và đọc lại nếu một lần làm mới mới chen vào giữa cặp.
      let after: Cookie | undefined;
      let server: ServerSessions = { status: 0, currentSessionId: null, rows: [] };
      let readAttempts = 0;
      for (;;) {
        readAttempts += 1;
        await expect
          .poll(() => refreshPosts.filter((p) => !p.done).length, {
            message: "mọi POST /api/auth/refresh phải xong trước khi đọc hũ (lỗi DỰNG nếu đỏ ở đây)",
            timeout: STEP_TIMEOUT_MS,
          })
          .toBe(0);
        const startedBefore = refreshPosts.length;
        after = await jarCookie(context, "refresh_token", "/api");
        server = after ? await readServerSessions(context) : server;
        if (refreshPosts.length === startedBefore || readAttempts >= 3) break;
      }
      ev.readAttempts = readAttempts;
      ev.throttlePresentAfter = await page
        .evaluate(() => window.localStorage.getItem("qlts_last_refresh_at") !== null)
        .catch(() => "loi");
      ev.refreshAfter = fingerprint(after);
      ev.rotated = after ? sha8(after.value) !== ev.mocMoi : null;

      // (1) Hũ còn refresh_token (/api).
      expect(
        fingerprint(after),
        "refresh_token (/api) trong hũ phải CÒN sau khi hẹn giờ force_login của A chạy (main xoá cookie của lần đăng nhập mới)"
      ).not.toBe("(vắng)");

      // (2) Cookie ấy thuộc phiên SỐNG của lần đăng nhập mới (xoay trong CÙNG phiên là hợp lệ).
      const afterJti = after ? refreshJti(after) : null;
      const afterRow = afterJti === null ? undefined : server.rows.find((r) => r.refreshJti === afterJti);
      ev.sessionsStatusAfter = server.status;
      ev.afterJtiRead = afterJti !== null;
      ev.afterRowAlive = !!afterRow;
      ev.afterIsNewSession = !!afterRow && afterRow.id === newSessionId;
      ev.currentIsNewSession = server.currentSessionId !== null && server.currentSessionId === newSessionId;
      expect(
        ev.afterIsNewSession,
        "refresh_token (/api) trong hũ phải là token của một phiên SỐNG, và phiên ấy là phiên của lần đăng nhập mới"
      ).toBe(true);
    } finally {
      // Bằng chứng: tSauMoc = ms so với mốc lần đăng nhập mới (âm = trước mốc); taiLieuMoi = gửi từ
      // một tài liệu nạp SAU điều hướng force_login (false = tài liệu cũ của tab A).
      ev.refreshPosts = refreshPosts.map((p) => ({
        tSauMoc: snapAt > 0 ? p.at - snapAt : null,
        doc: p.doc,
        navs: p.navs,
        path: p.path,
        st: p.st,
        taiLieuMoi: docsAtForceNav >= 0 ? p.doc > docsAtForceNav : null,
      }));
      ev.refreshPostsAfterSnap = snapAt > 0 ? refreshPosts.filter((p) => p.at >= snapAt).length : null;
      ev.docsAtForceNav = docsAtForceNav;
      ev.docs = docs;
      await report("E4", ev, testInfo);
    }
  });

  /**
   * E5 — I14. Tình huống thật: bấm Đăng xuất lúc mạng chập.
   * Dựng từ ngoài: `abort` POST đăng xuất; gỡ rồi bấm "Thử lại".
   * Dự đoán main: ĐỎ (khác lý do) — main không có hộp thoại, đi thẳng force_login.
   */
  test("E5 — đăng xuất lỗi mạng ⇒ ở lại trang với câu owner; Thử lại ⇒ đăng xuất thật", async ({
    page,
    context,
  }, testInfo) => {
    const x = officerAccount();
    const ev: Evidence = { ca: "E5" };
    try {
      await test.step("X: cán bộ đăng nhập qua form", () => loginViaForm(page, x));
      const unblock = await abortLogout(page);
      await clickLogout(page);
      await expectLogoutDialog(page, `đăng xuất lỗi mạng ⇒ phải ở lại trang với câu "${LOGOUT_NOT_CONFIRMED_TEXT}"`);
      ev.pathWithDialog = pathOf(page.url());
      await unblock();
      const resp = page.waitForResponse((r) => isCall(r.request(), "POST", LOGOUT_PATH), {
        timeout: STEP_TIMEOUT_MS,
      });
      await clickDialogRetry(page);
      const status = (await resp).status();
      ev.retryStatus = status;
      expect(status, '"Thử lại" phải gửi lại POST đăng xuất và được máy chủ xác nhận (204)').toBe(204);
      await expect(loginHeading(page), "đăng xuất xong phải tới ô đăng nhập").toBeVisible({
        timeout: STEP_TIMEOUT_MS,
      });
      const rt = await jarCookie(context, "refresh_token", "/api");
      ev.refreshAfter = fingerprint(rt);
      expect(Boolean(rt), "hũ không còn refresh_token sau khi máy chủ xác nhận đăng xuất").toBe(false);
    } finally {
      await report("E5", ev, testInfo);
    }
  });

  /**
   * E6 — I14. Tình huống thật: đăng xuất lỗi mạng; trong lúc hộp thoại mở, người khác
   * đăng nhập ở tab khác cùng trình duyệt; rồi bấm "Thử lại".
   * Dựng từ ngoài: `abort` POST đầu; trang B tới ô qua `/login?reauth=true`.
   * Dự đoán main: ĐỎ (khác lý do) — không có hộp thoại.
   */
  test("E6 — người khác đăng nhập trong lúc hộp thoại mở ⇒ Thử lại KHÔNG gửi POST đăng xuất, hũ giữ cookie của B", async ({
    page,
    context,
  }, testInfo) => {
    const x = officerAccount();
    const y = accountantAccount();
    const ev: Evidence = { ca: "E6" };
    try {
      await test.step("A: cán bộ X đăng nhập qua form", () => loginViaForm(page, x));
      const unblock = await abortLogout(page);
      await clickLogout(page);
      await expectLogoutDialog(page, `đăng xuất lỗi mạng ⇒ phải ở lại trang với câu "${LOGOUT_NOT_CONFIRMED_TEXT}"`);
      await unblock();
      const logouts = countCalls(page, "POST", LOGOUT_PATH);
      logouts.start();

      const pageB = await context.newPage();
      await test.step("B: kế toán Y đăng nhập qua form ở tab khác", () =>
        loginViaForm(pageB, y, "/login?reauth=true")
      );
      const snap = await jarCookie(context, "refresh_token", "/api");
      if (!snap) throw new Error("mốc B thiếu refresh_token (/api) — lỗi DỰNG");
      ev.mocB = sha8(snap.value);

      await expect(
        logoutDialog(page),
        "hộp thoại ở tab A phải còn mở để bấm Thử lại (xem bàn giao §5 nếu đỏ ở đây)"
      ).toBeVisible({ timeout: STEP_TIMEOUT_MS });
      await clickDialogRetry(page);
      await page.waitForTimeout(NO_POST_WINDOW_MS);
      const n = logouts.stop();
      ev.logoutPostsAfterB = n;
      ev.pathAfterRetry = pathOf(page.url());
      expect(n, "sau khi B đăng nhập, tab A KHÔNG được gửi POST /api/auth/logout nào").toBe(0);
      const after = await jarCookie(context, "refresh_token", "/api");
      ev.refreshAfter = fingerprint(after);
      expect(fingerprint(after), "refresh_token (/api) trong hũ phải BẰNG mốc của B").toBe(sha8(snap.value));
    } finally {
      await report("E6", ev, testInfo);
    }
  });

  /**
   * E7 — I16 + I18 (DINH-CHINH bản 2, E7 mở rộng). Tình huống thật: tab A đang hiện X;
   * người Y đăng nhập ở tab khác cùng trình duyệt.
   * Dựng từ ngoài: trang B tới ô qua `/login?reauth=true`. Khoá nội bộ ghi tay theo kế
   * hoạch: `auth-storage` = X ở tài liệu đầu tiên sau mốc (mô phỏng k1: kho chung còn giữ
   * người cũ khi tài liệu mới rehydrate).
   * Dự đoán main: ĐỎ (khác lý do) — main đưa tab về "/" ⇒ trang chủ theo vai, không /profile.
   */
  test("E7 — tab A bị chuyển sang người khác ⇒ Hồ sơ của Y, báo đúng 1 lần, 0 lần X sau mốc", async ({
    page,
    context,
  }, testInfo) => {
    const x = officerAccount();
    const y = accountantAccount();
    const ev: Evidence = { ca: "E7" };
    let watch: SwitchWatch | undefined;
    try {
      await test.step("A: cán bộ X đăng nhập qua form", () => loginViaForm(page, x));
      const xMe = await readMe(context, "X");
      // Y chỉ để lấy họ tên / email đối chiếu — jar riêng, không đụng hũ của trình duyệt.
      const yProbe = await safeLoginPrincipal({
        label: y.label,
        username: y.username,
        password: y.password,
      });
      let yMe: UserIdentity;
      try {
        yMe = await readMe(yProbe, "Y");
      } finally {
        await yProbe.dispose();
      }
      const authStorageX = JSON.stringify({ state: { user: xMe.raw }, version: 1 });
      watch = await installSwitchWatch(page, needlesOf(xMe, yMe), authStorageX);
      await armSwitchWatch(page);

      const pageB = await context.newPage();
      await test.step("B: kế toán Y đăng nhập qua form ở tab khác", () =>
        loginViaForm(pageB, y, "/login?reauth=true")
      );

      await expect
        .poll(() => pathOf(page.url()), {
          message: "tab A phải tới Hồ sơ (/profile) của người đang đăng nhập thật",
          timeout: STEP_TIMEOUT_MS,
        })
        .toBe("/profile");
      await expect
        .poll(() => showsIdentity(page, yMe, true), {
          message: "tab A phải hiện đúng người Y (thanh bên + ô Tên đăng nhập)",
          timeout: TOAST_DEADLINE_MS,
        })
        .toBe(true);
      await expect(
        page.locator(TOAST_SELECTOR).filter({ hasText: ACCOUNT_SWITCHED_TEXT }).first(),
        `phải báo "${ACCOUNT_SWITCHED_TEXT}"`
      ).toBeVisible({ timeout: TOAST_DEADLINE_MS });
      await page.waitForTimeout(TOAST_SETTLE_MS);
      const t = watch.totals();
      ev.watch = t;
      expect(t.injected, "auth-storage = X phải đã được ghi ở tài liệu đầu tiên sau mốc (lỗi DỰNG nếu đỏ ở đây)").toBe(1);
      expect(t.scans > 0, "bộ quan sát sau mốc phải đã chạy (lỗi DỰNG nếu đỏ ở đây)").toBe(true);
      expect(t.toasts, `câu "${ACCOUNT_SWITCHED_TEXT}" phải hiện ĐÚNG 1 lần`).toBe(1);
      expect(t.hits, "sau mốc chuyển: 0 lần họ tên / email của X trong toàn document").toBe(0);
    } finally {
      if (watch && ev.watch === undefined) ev.watch = watch.totals();
      await report("E7", ev, testInfo);
    }
  });

  /**
   * E8 — I19 (DINH-CHINH bản 2 Đ2). Tình huống thật: cookie mã chống giả mạo hết hạn 24
   * giờ trong khi phiên còn sống; bấm Đăng xuất bị 403.
   * Dựng từ ngoài: xoá cookie `csrf_token`; 403 của POST đầu dựng bằng `page.route` (D5 (a)).
   * Từ "Thử lại" trở đi đều thật. Dự đoán main: ĐỎ (khác lý do) — không có hộp thoại.
   */
  test("E8 — đăng xuất bị 403 CSRF ⇒ Thử lại lấy mã mới qua làm mới phiên ⇒ đăng xuất được, phiên chết ở máy chủ", async ({
    page,
    context,
  }, testInfo) => {
    const ev: Evidence = { ca: "E8" };
    try {
      const setup = await reachCsrfRejectedDialog(page, context, ev);
      ev.refreshPosts = await retryThroughSessionRefresh(page, setup.oldUrl, ev, () => clickDialogRetry(page));

      // V-4 ĐỐI CHỨNG — bước khẳng định RIÊNG, TRƯỚC lần đăng xuất. Chứng minh phép đo ở dưới nhìn đúng thứ nó cần nhìn:
      // hũ trình duyệt đang giữ một phiên SỐNG (GET /api/users/me = 200) và access token của hũ thuộc ĐÚNG phiên của
      // refresh_token trong hũ (`r_jti` của access = `jti` của refresh). Đỏ ở đây ⇒ "đối chứng hỏng" (lỗi DỰNG), KHÔNG
      // phải lỗi sản phẩm. Chỉ ghi ĐÚNG/SAI, không ghi giá trị.
      const access0 = await jarCookie(context, "access_token", "/");
      const refresh0 = await jarCookie(context, "refresh_token", "/api");
      await test.step("E8 đối chứng: phiên hiện tại sống và access token thuộc phiên của refresh_token", async () => {
        const live = await safeGet(context, `${API_URL}${ME_PATH}`, "E8 đối chứng: GET /api/users/me trước đăng xuất");
        const sameSession =
          access0 !== undefined &&
          refresh0 !== undefined &&
          accessTokenRefreshJti(access0) !== null &&
          accessTokenRefreshJti(access0) === refreshJti(refresh0);
        ev.controlMeOk = live.status() === 200;
        ev.controlSameSession = sameSession;
        if (!ev.controlMeOk || !sameSession) {
          throw new Error(
            "ĐỐI CHỨNG HỎNG (lỗi DỰNG, KHÔNG phải lỗi sản phẩm) — trước đăng xuất: " +
              `GET ${ME_PATH} 200 = ${String(ev.controlMeOk)}, r_jti của access token = jti của refresh_token = ${String(sameSession)}`
          );
        }
      });

      const r1 = await logoutWithFreshToken(page, context, setup.c0, ev);
      if (!r1) throw new Error("không có refresh_token để kiểm trạng thái máy chủ — lỗi DỰNG");
      if (!access0 || !refresh0 || r1.value !== refresh0.value) {
        throw new Error(
          "ĐỐI CHỨNG HỎNG (lỗi DỰNG, KHÔNG phải lỗi sản phẩm) — refresh_token chụp trước đăng xuất KHÁC bản đối chứng đã đo " +
            "(cookie xoay giữa hai lần đọc)"
        );
      }
      // V-3: refresh_token chụp ngay trước lần đăng xuất phải bị máy chủ từ chối ĐÚNG lý do — 401 `INVALID_TOKEN`
      // (không phải một 401 chung chung, không phải 5xx / mạng). Hũ RIÊNG chỉ mang cookie ấy (`storageState`).
      const probe = await refreshWithOnlyRefreshCookie(r1, "E8: refresh_token cũ sau đăng xuất");
      ev.probeStatus = probe.status;
      ev.probeErrorCode = probe.errorCode ?? null;
      expect(
        [probe.status, probe.errorCode],
        "refresh_token chụp ngay trước lần đăng xuất phải bị máy chủ từ chối (401, INVALID_TOKEN) — phiên đã chết ở máy chủ"
      ).toEqual([401, "INVALID_TOKEN"]);
      // K3 — access token chụp ngay trước lần đăng xuất, đem sang hũ RIÊNG chỉ mang cookie ấy ⇒ 401. Đây là đường
      // `get_current_user` trên Redis THẬT (STEP 2 `blacklist:{access_jti}` rồi STEP 4 phiên); ca R4 ở
      // `tests/security/test_session_revocation.py` đo khoá `blacklist:{access_jti}` nhưng trên fakeredis dùng chung với
      // ứng dụng. LƯU Ý: 401 ở đây KHÔNG tách được STEP 2 khỏi STEP 4 (cả hai cùng từ chối) — nó chứng minh token cũ
      // KHÔNG còn dùng được sau đăng xuất trên stack thật, không chứng minh riêng khoá blacklist.
      const oldAccess = await probeWithOnlyCookie(access0, "GET", ME_PATH, "E8: access_token cũ sau đăng xuất");
      ev.oldAccessStatus = oldAccess.status;
      expect(
        oldAccess.status,
        "access_token chụp ngay trước lần đăng xuất phải bị từ chối (401) — token cũ không còn dùng được sau đăng xuất"
      ).toBe(401);
      await expect(loginHeading(page), "đăng xuất xong phải tới ô đăng nhập").toBeVisible({
        timeout: STEP_TIMEOUT_MS,
      });
    } finally {
      await report("E8", ev, testInfo);
    }
  });

  /**
   * E8b — I19 (CHOT W6.4). Tình huống thật: như E8, nhưng ngay trước đó một tab khác vừa
   * làm mới phiên thành công (nhật ký còn "tươi").
   * Dựng: như E8 tới hộp thoại; khoá nội bộ ghi tay theo kế hoạch: bản ghi `success`
   * tuổi 10 s trong IndexedDB. Hai pha bằng hành vi ứng dụng; đọc lại IDB chỉ để chẩn đoán.
   * Dự đoán main: ĐỎ (khác lý do) — không có hộp thoại.
   */
  test("E8b — nhật ký làm mới còn tươi ⇒ 0 POST làm mới, màn thất bại; hết tươi ⇒ Thử lại đúng 1 POST, đăng xuất được", async ({
    page,
    context,
  }, testInfo) => {
    const ev: Evidence = { ca: "E8b" };
    try {
      const setup = await reachCsrfRejectedDialog(page, context, ev);
      const planted = await plantFreshSuccessRecord(page, PLANTED_AGE_MS);
      ev.planted = {
        epochFound: planted.epochFound,
        readBackKind: planted.readBackKind,
        readBackPhase: planted.readBackPhase,
        localStorageJournalPresent: planted.localStorageJournalPresent,
      };
      if (!planted.epochFound) {
        throw new Error("không đọc được kỷ nguyên đăng nhập hiện có (qlts_login_epoch) — KHÔNG ghi bản ghi, lỗi DỰNG");
      }

      // Pha 1 — còn tươi.
      const refreshes = countCalls(page, "POST", REFRESH_PATH);
      const urls = trackMainFrameUrls(page);
      refreshes.start();
      await clickDialogRetry(page);
      await expect
        .poll(() => urls.some((u) => pathOf(u) === "/session-refresh"), {
          message: "Thử lại phải đưa trang tới /session-refresh",
          timeout: STEP_TIMEOUT_MS,
        })
        .toBe(true);
      const srUrl = new URL(urls.find((u) => pathOf(u) === "/session-refresh") ?? "http://x/");
      ev.srCsrfParam = srUrl.searchParams.get("csrf");
      await expect(
        page.getByRole("heading", { name: REFRESH_FAILED_HEADING }),
        `pha 1: phải hiện màn "${REFRESH_FAILED_HEADING}"`
      ).toBeVisible({ timeout: STEP_TIMEOUT_MS });
      await page.waitForTimeout(SETTLE_MS);
      const phase1 = refreshes.stop();
      ev.phase1RefreshPosts = phase1;
      ev.phase1Path = pathOf(page.url());
      expect(srUrl.searchParams.get("csrf"), "URL đầu tiên của /session-refresh phải mang csrf=1").toBe("1");
      expect(phase1, "pha 1: bản ghi success còn tươi ⇒ 0 POST /api/auth/refresh").toBe(0);
      expect(pathOf(page.url()), "pha 1: URL vẫn /session-refresh").toBe("/session-refresh");

      // Pha 2 — hết tươi (mốc tính bằng đồng hồ của trang, như bản ghi).
      await page.waitForFunction((deadline) => Date.now() >= deadline, planted.plantedAt + PROOF_STALE_AFTER_MS, {
        timeout: 60_000,
        polling: 500,
      });
      const phase2 = await retryThroughSessionRefresh(page, setup.oldUrl, ev, () =>
        page.getByRole("button", { name: RETRY_LABEL, exact: true }).click()
      );
      ev.phase2RefreshPosts = phase2;
      expect(phase2, "pha 2: bản ghi hết tươi ⇒ đúng 1 POST /api/auth/refresh").toBe(1);
      await logoutWithFreshToken(page, context, setup.c0, ev);
    } finally {
      await report("E8b", ev, testInfo);
    }
  });

  /**
   * E9 — I19 (DINH-CHINH bản 2). Tình huống thật: như E8 tới hộp thoại; trong lúc đó
   * người B đăng nhập trên cùng trình duyệt; rồi bấm "Thử lại".
   * Dựng từ ngoài: B đăng nhập bằng một hũ riêng (`safeLoginPrincipal`) rồi `context.addCookies`
   * (không có sự kiện `storage`). Dự đoán main: ĐỎ (khác lý do) — không có hộp thoại.
   *
   * Chập chờn (E9 đỏ 1/4 lượt trên `e7111d77`, màn "Chưa làm mới được phiên đăng nhập" sau Thử lại): bằng chứng
   * thêm 16-12 (gói V) — mọi POST `/api/auth/refresh` của trang và trạng thái trả (`refreshStatuses`), màn thất bại có
   * hiện lúc kết thúc không (`failedScreenAtEnd`), đường dẫn cuối (`pathAtEnd`). CHỈ bằng chứng, không đổi phép khẳng định.
   */
  test("E9 — người khác vào hũ trong lúc hộp thoại 403 mở ⇒ Thử lại không đăng xuất ai, trang hiện B, B còn sống", async ({
    page,
    context,
  }, testInfo) => {
    const y = accountantAccount();
    const ev: Evidence = { ca: "E9" };
    const refreshStatuses: number[] = [];
    ev.refreshStatuses = refreshStatuses;
    page.on("response", (r) => {
      if (isCall(r.request(), "POST", REFRESH_PATH)) refreshStatuses.push(r.status());
    });
    let yPrincipal: Principal | undefined;
    try {
      await reachCsrfRejectedDialog(page, context, ev);
      yPrincipal = await safeLoginPrincipal({
        label: y.label,
        username: y.username,
        password: y.password,
      });
      const yMe = await readMe(yPrincipal, "Y");
      await context.addCookies(await yPrincipal.cookies());

      const logouts = countCalls(page, "POST", LOGOUT_PATH);
      logouts.start();
      const clickedAt = Date.now();
      await clickDialogRetry(page);
      await expect
        .poll(() => showsIdentity(page, yMe, false), {
          message: "sau Thử lại, trang về phải hiện đúng người B",
          timeout: STEP_TIMEOUT_MS,
        })
        .toBe(true);
      const remaining = NO_POST_WINDOW_MS - (Date.now() - clickedAt);
      if (remaining > 0) await page.waitForTimeout(remaining);
      const n = logouts.stop();
      ev.logoutPosts = n;
      ev.finalPath = pathOf(page.url());
      expect(n, "tab A KHÔNG được gửi POST /api/auth/logout nào trong 10 s sau Thử lại").toBe(0);
      const me = await safeGet(context, `${API_URL}${ME_PATH}`, "E9: GET /api/users/me bằng hũ hiện tại");
      ev.meStatus = me.status();
      expect(me.status(), "phiên B phải còn sống (GET /api/users/me bằng hũ hiện tại)").toBe(200);
      const body: unknown = await me.json();
      const meId = body && typeof body === "object" ? (body as Record<string, unknown>).id : undefined;
      expect(meId, "hũ hiện tại phải là đúng người B").toBe(yMe.id);
    } finally {
      ev.pathAtEnd = pathOf(page.url());
      ev.failedScreenAtEnd = await page
        .getByRole("heading", { name: REFRESH_FAILED_HEADING })
        .isVisible()
        .catch(() => null);
      await report("E9", ev, testInfo);
      await yPrincipal?.dispose();
    }
  });

  /**
   * E10 — I16 (SUA S4.3), mở từ Cài đặt › Bảo mật.
   * Dự đoán main: ĐỎ (khác lý do) — force_login của main xoá cookie của Y ⇒ không tới /profile.
   */
  test("E10 — Bảo mật tài khoản buộc đăng nhập lại, người khác vào hũ trong 2 s ⇒ Hồ sơ của Y, báo 1 lần, 0 lần X", async ({
    page,
    context,
  }, testInfo) => {
    await runSecureAccountCase("E10", "/settings/security", page, context, testInfo);
  });

  /**
   * E11 — ca CHUYỂN HƯỚNG (Codex N3). Đường cũ `/settings/login-history` chỉ
   * `redirect("/settings/security")` (`app/(dashboard)/settings/login-history/page.tsx`): ca khẳng định
   * cứng `landedPath === "/settings/security"`, rồi chạy đúng luồng E10. Ca KHÔNG phủ màn "Lịch sử
   * đăng nhập": màn ấy (`LoginHistoryClient.tsx`) đã là mã chết và đã bị XOÁ (nợ việc 1, CX-2; mọi ca của nó
   * còn lại ở `settings/security`). Dự đoán main: ĐỎ (khác lý do), như E10.
   */
  test("E11 — đường cũ Lịch sử đăng nhập ⇒ chuyển về Bảo mật, rồi như E10", async ({
    page,
    context,
  }, testInfo) => {
    await runSecureAccountCase("E11", "/settings/login-history", page, context, testInfo, "/settings/security");
  });

  /**
   * E12 — I20 (ĐC2 + BO-SUNG B1/B2): luồng THẬT tới "chế độ chuyển + kho rỗng + phiên sống".
   * Tình huống thật: cán bộ B đang mở Hồ sơ, cookie mã chống giả mạo hết hạn 24 giờ, B bấm
   * Đăng xuất ⇒ 403 ⇒ "Thử lại" ⇒ làm mới thật ⇒ quay về trang.
   * Dựng từ ngoài: ĐÚNG MỘT `page.route` cho POST đăng xuất đầu (403 `CSRF_TOKEN_MISSING`),
   * tự gỡ sau lần ấy; KHÔNG xoá cookie `csrf_token`; KHÔNG ghi khoá nội bộ nào.
   * Khẳng định trên CHÍNH trang ấy, không reload / goto, theo thứ tự ĐC2 bước 4: (a) hiện B;
   * (b) có GET /api/users/me 200 gửi sau khi về; (c) socket CONNECT sau khi về; (d) toast
   * phân công đúng lead. Bốn vế là `expect.soft`: một vế đỏ vẫn đo đủ ba vế còn lại, nên
   * biên bản bản phá (X99 + X85 — ĐC2 bước 5 đòi đỏ ở (c) hoặc (d)) đọc được TỪNG vế.
   * Bằng chứng (sửa E4/E12, 15-12-2026; KHÔNG nới vế nào): tên sự kiện socket nhận sau khi về
   * và sau phân công, dòng nhật ký SocketHandler (sự kiện đã qua lớp lọc phiên), cờ trang
   * (`isSessionSwitchPending` lúc nạp, cờ chặn, người trong kho có phải B), và hộp thư của B
   * (có thông báo của lead không, bao nhiêu thông báo trong 60 phút qua).
   * Dự đoán main: ĐỎ (khác lý do) — main không có hộp thoại, 403 ⇒ force_login xoá cookie.
   */
  test("E12 — quay về sau làm mới phiên (chế độ chuyển, kho rỗng) ⇒ hiện B, socket nối lại, nhận toast phân công ngay trên trang", async ({
    page,
  }, testInfo) => {
    const officer = officerAccount();
    const adminUsername = mustEnv("E2E_ADMIN_USERNAME");
    const adminPassword = mustEnv("E2E_ADMIN_PASSWORD");
    const adminTotpSecret = mustEnv("E2E_ADMIN_TOTP_SECRET");
    const ev: Evidence = { ca: "E12" };
    const sock = watchSocket(page);
    // Bằng chứng (sửa E4/E12, 15-12): dòng nhật ký SocketHandler + cờ trang. Script khởi tạo
    // CHỈ ĐỌC dấu `qlts_shown_user` lúc tài liệu bắt đầu — không ghi khoá nào của ứng dụng.
    const sockConsole = watchSocketConsole(page);
    await page.addInitScript(
      (o) => {
        let present: boolean | string;
        try {
          present = window.sessionStorage.getItem(o.markKey) !== null;
        } catch {
          present = "loi";
        }
        (window as unknown as Record<string, unknown>)[o.atLoadKey] = present;
      },
      { markKey: "qlts_shown_user", atLoadKey: E12_SWITCH_AT_LOAD }
    );
    let admin: Principal | undefined;
    let leadId: number | null = null;
    let leadNameUsed = "";
    let officerId: number | null = null;
    let sawSessionRefresh = false;
    let returnAt = 0;
    let assignSentAt = 0;
    let generationAtReturn: number | undefined;
    const meAfterReturn: number[] = [];
    try {
      // Quản trị đăng nhập TRƯỚC: lượt chờ TOTP không chen vào dòng thời gian của B.
      admin = await test.step("quản trị đăng nhập qua API (jar riêng, TOTP)", () =>
        safeLoginPrincipal({
          label: "admin",
          username: adminUsername,
          password: adminPassword,
          totpSecret: adminTotpSecret,
        })
      );
      expect(admin.user.role, "tài khoản quản trị phải có role admin").toBe("admin");
      const adminP = admin;
      const offeringsResp = await safeGet(
        adminP,
        `${API_URL}/api/program-offerings?is_active=true&limit=1`,
        "quản trị: GET /api/program-offerings"
      );
      await expectOk(offeringsResp, "quản trị: GET /api/program-offerings", [200]);
      const offerings = (await offeringsResp.json()) as Array<{ id: number }>;
      expect(offerings.length, "seed CI phải có ít nhất một offering đang mở").toBeGreaterThan(0);
      const officers = await safeListActiveOfficers(adminP);
      const target = officers.find((o) => o.username === officer.username);
      if (!target) {
        throw new Error(`không thấy cán bộ (active, có đơn vị) trong ${officers.length} officer — lỗi seed`);
      }

      page.on("framenavigated", (f) => {
        if (f !== page.mainFrame()) return;
        const p = pathOf(f.url());
        if (p === "/session-refresh") sawSessionRefresh = true;
        else if (sawSessionRefresh && returnAt === 0 && p === "/profile") returnAt = Date.now();
      });
      const meRequests = new Set<Request>();
      page.on("request", (r) => {
        if (returnAt > 0 && isCall(r, "GET", ME_PATH)) meRequests.add(r);
      });
      page.on("response", (r) => {
        if (meRequests.has(r.request()) && r.status() === 200) meAfterReturn.push(Date.now());
      });

      await test.step("B: cán bộ đăng nhập qua form, mở Hồ sơ", async () => {
        await loginViaForm(page, officer);
        await page.goto("/profile");
      });
      await waitForSocketAck(sock, 0, "B phải nối socket trước khi đăng xuất (lỗi DỰNG nếu đỏ ở đây)");
      ev.acksBefore = sock.acks.length;

      const rejected = await rejectFirstLogoutWithCsrf403(page);
      await clickLogout(page);
      await expectLogoutDialog(page, `đăng xuất bị 403 CSRF ⇒ phải ở lại trang với câu "${LOGOUT_NOT_CONFIRMED_TEXT}"`);
      ev.first403Hits = rejected.hits();
      const refreshed = page.waitForResponse(
        (r) => isCall(r.request(), "POST", REFRESH_PATH) && r.status() === 200,
        { timeout: STEP_TIMEOUT_MS }
      );
      await clickDialogRetry(page);
      await refreshed;
      await expect
        .poll(() => returnAt, { message: "sau làm mới, trang phải quay về /profile", timeout: STEP_TIMEOUT_MS })
        .toBeGreaterThan(0);
      ev.sawSessionRefresh = sawSessionRefresh;

      const soft = expect.configure({ soft: true });

      // (a) hiện đúng B.
      const officerMe = await readMe(page, "B (hũ sau khi quay về)");
      officerId = officerMe.id;
      await soft
        .poll(() => showsIdentity(page, officerMe, true), {
          message: "(a) trang quay về phải hiện đúng cán bộ B",
          timeout: TOAST_DEADLINE_MS,
        })
        .toBe(true);

      // (b) có GET /api/users/me 200 gửi SAU khi về. Trình duyệt không phân biệt được ai
      // kích lượt ấy; theo ĐC2 nó là lượt khôi phục của ĐC1 (xem bàn giao §5).
      await soft
        .poll(() => meAfterReturn.length, {
          message: "(b) phải có ít nhất một GET /api/users/me 200 gửi sau khi trang quay về",
          timeout: TOAST_DEADLINE_MS,
        })
        .toBeGreaterThan(0);
      ev.meAfterReturn = meAfterReturn.length;

      // (c) socket CONNECT được chấp nhận SAU khi về.
      await soft
        .poll(() => sock.acks.filter((t) => t >= returnAt).length, {
          message: "(c) WebSocket /socket.io/ phải nhận 40{ (CONNECT chấp nhận) sau khi trang quay về",
          timeout: STEP_TIMEOUT_MS,
        })
        .toBeGreaterThan(0);
      ev.acksAfterReturn = sock.acks.filter((t) => t >= returnAt).length;
      const flagsAtReturn = await readPageFlags(page, officerMe.id);
      generationAtReturn = flagsAtReturn.generation;
      delete flagsAtReturn.generation;
      ev.flagsAtReturn = flagsAtReturn;

      // (d) quản trị tạo lead ở đơn vị của B rồi phân công ⇒ toast của ĐÚNG lead ấy.
      const leadName = `E2E_PhienDong_E12_${Date.now()}`;
      leadNameUsed = leadName;
      const created = await safePost(adminP, `${API_URL}/api/leads`, `quản trị: POST /api/leads ở đơn vị #${target.unit_id}`, {
        headers: adminP.headers,
        data: {
          full_name: leadName,
          phone: generatePhone(),
          source: "online",
          offering_id: offerings[0].id,
          // Tường minh: phân công buộc lead cùng đơn vị với cán bộ (như spec bước 3).
          unit_id: target.unit_id,
        },
      });
      await expectOk(created, `quản trị: tạo lead ở đơn vị #${target.unit_id}`, [200, 201]);
      const lead = (await created.json()) as { id: number };
      leadId = lead.id;
      ev.leadId = lead.id;
      assignSentAt = Date.now();
      const assigned = await safePost(
        adminP,
        `${API_URL}/api/leads/${lead.id}/assign`,
        `quản trị: POST phân công lead #${lead.id}`,
        {
          headers: adminP.headers,
          data: { officer_id: target.id },
        }
      );
      await expectOk(assigned, `quản trị: phân công lead #${lead.id} cho cán bộ #${target.id}`, [200]);
      const changedAt = Date.now();
      await soft(
        page.locator(TOAST_SELECTOR).filter({ hasText: new RegExp(`#${lead.id}(?!\\d)|${leadName}`) }).first(),
        `(d) phải thấy toast "Lead được phân công" của lead #${lead.id} trong ${TOAST_DEADLINE_MS / 1000} s, không tải lại trang`
      ).toBeVisible({ timeout: TOAST_DEADLINE_MS });
      ev.toastAfterMs = Date.now() - changedAt;
      ev.softFailures = testInfo.errors.length;
    } finally {
      ev.sockets = sock.sockets;
      ev.connectErrors = sock.connectErrors;
      ev.acksTotal = sock.acks.length;
      // Bằng chứng (sửa E4/E12, 15-12) — đọc theo bảng quyết ở bàn giao §1:
      //  - khung `notification` tới sau phân công? (máy chủ có phát vào phòng của B không)
      //  - dòng "Received new notification" sau phân công? (sự kiện có QUA lớp lọc phiên không)
      //  - hộp thư có thông báo của lead không? (bộ điều phối có lọc B ra — hạn mức / cooldown)
      ev.closesAfterReturn = returnAt > 0 ? sock.closes.filter((t) => t >= returnAt).length : null;
      ev.eventsAfterReturn = returnAt > 0 ? eventNamesSince(sock.events, returnAt) : null;
      ev.eventsAfterAssign = assignSentAt > 0 ? eventNamesSince(sock.events, assignSentAt) : null;
      ev.consoleAfterReturn = returnAt > 0 ? consoleSince(sockConsole, returnAt) : null;
      ev.consoleAfterAssign = assignSentAt > 0 ? consoleSince(sockConsole, assignSentAt) : null;
      if (officerId !== null) {
        const flagsAfter = await readPageFlags(page, officerId);
        const generationAfter = flagsAfter.generation;
        delete flagsAfter.generation;
        ev.flagsAfterAssign = flagsAfter;
        ev.generationChangedSinceReturn =
          generationAtReturn === undefined || generationAfter === undefined ? null : generationAfter !== generationAtReturn;
      }
      if (leadId !== null) {
        ev.inbox = await readInboxEvidence(page, leadId, leadNameUsed).catch(() => ({ inboxStatus: "loi" }));
      }
      await report("E12", ev, testInfo);
      if (admin && leadId !== null) {
        await safeDelete(admin, `${API_URL}/api/leads/${leadId}`, `quản trị: DELETE lead #${leadId} (dọn)`, {
          headers: admin.headers,
        }).catch(() => undefined);
      }
      await admin?.dispose();
    }
  });

  /**
   * E13 — UR1-1 (ultrareview việc 1, owner chốt 15-12-2026). Bất biến: đăng xuất mà trình duyệt KHÔNG còn cookie
   * `access_token` nhưng còn `refresh_token` ⇒ máy chủ đóng phiên của cookie refresh.
   * Tình huống thật: cookie access bị trình duyệt dọn (hoặc cookie 15 phút cũ đã hết) trên máy dùng chung; người dùng
   * bấm "Đăng xuất". Trước bản sửa máy chủ trả 401 ⇒ giao diện về `/login` trần, phiên máy chủ vẫn SỐNG, người sau mở
   * trang là `/auth/refresh` mở lại phiên của người trước.
   * Dựng từ ngoài:
   *  1. X đăng nhập qua form.
   *  2. ĐỐI CHỨNG DƯƠNG cho cách hỏi ở bước 5: hũ RIÊNG chỉ mang `refresh_token` hiện hành (qua `storageState`) ⇒
   *     POST `/api/auth/refresh` phải 200. Lần hỏi ấy XOAY phiên, nên cặp cookie mới được ghi đè vào hũ trình duyệt
   *     (giữ nguyên domain / Path / cờ của cookie cũ) — trình duyệt đi tiếp bằng phiên HIỆN HÀNH.
   *  3. Xoá RIÊNG cookie `access_token` của context; chụp sha8 `refresh_token`.
   *  4. Bấm "Đăng xuất" ⇒ tới `/login`. Tự kiểm (không đạt ⇒ "E13 KHÔNG hợp lệ", không phải bằng chứng): POST đăng
   *     xuất KHÔNG mang `access_token` và mang đúng `refresh_token` đã chụp (nếu đọc được header cookie); trang không
   *     tự làm mới từ bước 2 tới phản hồi đăng xuất.
   *  5. PHÉP KIỂM QUYẾT ĐỊNH: hũ RIÊNG chỉ mang `refresh_token` đã chụp ⇒ POST `/api/auth/refresh` phải 401, và không
   *     lần làm mới nào của trang sau đăng xuất được 200.
   * V-4 (nợ việc 1, gói V lượt 2) — bộ lọc yêu cầu nền: từ lúc đăng nhập xong tới lúc nhận phản hồi đăng xuất,
   * `page.route(BACKGROUND_FILTER_PATTERN)` HUỶ mọi yêu cầu của TRANG trừ `POST /api/auth/logout`, để không yêu cầu nền nào
   * (làm mới phiên, đọc `/users/me`…) chen vào giữa đối chứng dương và đăng xuất rồi xoay mất cookie đã chụp. `page.route`
   * không chặn `context.request` / hũ riêng của `safe-api` nên các lời gọi kiểm của chính ca không bị huỷ (đo V0b:
   * `GET /api/users/me` lúc đang huỷ vẫn 200; trang không rời `/login` hay `/session-refresh` trong 10 s). Xong phản hồi đăng
   * xuất thì GỠ bộ lọc, để phép kiểm sau đăng xuất thấy trang làm mới được (nếu phiên còn sống) hay không.
   *  - ĐỐI CHỨNG DƯƠNG (bắt buộc, vì V0b cho `abortedTotal = 0`): ngay sau khi cài bộ lọc, mở `FILTER_CONTROL_PATH` bằng
   *    thao tác giao diện để TRANG tự gọi `FILTER_CONTROL_KEY`. Phải chứng minh CHÍNH BỘ LỌC làm yêu cầu ấy thất bại (Codex
   *    lượt 2 L4: chỉ đòi `requestfailed` thì một lỗi mạng độc lập cũng làm đối chứng đạt). Bộ lọc huỷ bằng MỘT mã riêng
   *    (`FILTER_ABORT_CODE`); đạt khi CẢ HAI vế:
   *      vế 1 (bộ lọc): bộ đếm `abortedByFilter` của khoá ≥ 1 — bộ đếm CHỈ tăng SAU khi `route.abort(…)` xong không lỗi;
   *        `abort` ném lỗi ⇒ đếm riêng ở `abortErrorsByFilter`, không tính vào vế này, không nuốt im lặng;
   *      vế 2 (trình duyệt): `requestfailed` của khoá có `failure().errorText` KHỚP mã của bộ lọc
   *        (`FILTER_ABORT_ERROR_TEXT_TOKEN`) ≥ 1 — không chỉ "có thất bại nào đó".
   *    Không đạt ⇒ "ĐỐI CHỨNG HỎNG" (lỗi DỰNG: bộ lọc không chặn được thứ nó phải chặn, kết luận của ca vô nghĩa), thông báo nói
   *    rõ vế nào hỏng.
   *  - Bản phá V5: mẫu nuốt luôn `POST /api/auth/logout` ⇒ phản hồi đăng xuất không bao giờ về ⇒ ca đỏ ở bước 4.
   *  - Bằng chứng: `filterAbortedTotal`, `filterAbortedKeys`, `filterAbortErrorsTotal`, `filterFailedKeys`,
   *    `filterFailedWithCodeKeys` (khoá = phương thức + đường dẫn, không query), `filterLogoutPassed` (số lần bộ lọc cho `POST`
   *    đăng xuất đi qua), `filterAbortCode`, `filterControl*` (kể cả `filterControlErrorTexts`: chỉ mã lỗi mạng quan sát được
   *    của khoá đối chứng). Các trường ghi cả khi ca đỏ.
   * Chỉ in sha8 / mã trạng thái / số đếm (và mã lỗi mạng `net::ERR_…` của khoá đối chứng, đã lọc ký tự lạ — không URL).
   * Dự đoán: `09726a89` ĐỎ ở bước 5 (đăng xuất 401 ⇒ phiên sống ⇒ 200). Sau sửa S1: XANH. main: ĐỎ ở bước 5 [SUY —
   * main cũng trả 401; `force_login` chỉ xoá cookie phía trình duyệt, phiên máy chủ vẫn sống].
   */
  test("E13 — mất cookie access, còn cookie refresh ⇒ đăng xuất đóng phiên ở máy chủ, cookie refresh cũ không mở lại được", async ({
    page,
    context,
  }, testInfo) => {
    const x = officerAccount();
    const ev: Evidence = { ca: "E13" };
    const pageRefreshes: Array<{ t: number; status: number }> = [];
    page.on("response", (r) => {
      if (isCall(r.request(), "POST", REFRESH_PATH)) pageRefreshes.push({ t: Date.now(), status: r.status() });
    });
    // V-4: bộ lọc yêu cầu nền. Hai bên đếm ĐỘC LẬP nhau — đối chứng dương đòi CẢ HAI:
    //  - `abortedByFilter`: số lần bộ lọc huỷ XONG (`await route.abort(…)` không lỗi) — chỉ tăng SAU khi abort hoàn tất;
    //  - `abortErrorsByFilter`: số lần `route.abort(…)` ném lỗi (đếm riêng, không nuốt im lặng, không tính vào bên trên);
    //  - `failedInPage`: mọi lần trình duyệt BÁO `requestfailed` cho yêu cầu `/api` (bất kể nguyên nhân);
    //  - `failedWithFilterCode`: phần của `failedInPage` có `errorText` KHỚP mã huỷ của bộ lọc (`FILTER_ABORT_ERROR_TEXT_TOKEN`).
    const abortedByFilter = new Map<string, number>();
    const abortErrorsByFilter = new Map<string, number>();
    const failedInPage = new Map<string, number>();
    const failedWithFilterCode = new Map<string, number>();
    const controlErrorTexts = new Set<string>();
    let logoutPassedByFilter = 0;
    const backgroundFilter = async (route: Route): Promise<void> => {
      const req = route.request();
      if (isCall(req, "POST", LOGOUT_PATH)) {
        logoutPassedByFilter += 1;
        await route.continue().catch(() => undefined);
        return;
      }
      const key = requestKey(req);
      try {
        await route.abort(FILTER_ABORT_CODE);
        bump(abortedByFilter, key);
      } catch {
        bump(abortErrorsByFilter, key);
      }
    };
    page.on("requestfailed", (r) => {
      if (!pathOf(r.url()).startsWith("/api/")) return;
      const key = requestKey(r);
      const errorText = r.failure()?.errorText ?? "";
      bump(failedInPage, key);
      if (FILTER_ABORT_ERROR_TEXT_TOKEN.test(errorText)) bump(failedWithFilterCode, key);
      if (key === FILTER_CONTROL_KEY) controlErrorTexts.add(loggableErrorText(errorText));
    });
    const recordFilterControlEvidence = (): void => {
      ev.filterControlKey = FILTER_CONTROL_KEY;
      ev.filterAbortCode = FILTER_ABORT_CODE;
      ev.filterControlAborted = abortedByFilter.get(FILTER_CONTROL_KEY) ?? 0;
      ev.filterControlAbortErrors = abortErrorsByFilter.get(FILTER_CONTROL_KEY) ?? 0;
      ev.filterControlFailed = failedInPage.get(FILTER_CONTROL_KEY) ?? 0;
      ev.filterControlFailedWithCode = failedWithFilterCode.get(FILTER_CONTROL_KEY) ?? 0;
      ev.filterControlErrorTexts = Array.from(controlErrorTexts).sort();
    };
    try {
      await test.step("X: cán bộ đăng nhập qua form", () => loginViaForm(page, x));
      await page.waitForTimeout(SETTLE_MS);

      await page.route(BACKGROUND_FILTER_PATTERN, backgroundFilter);
      await test.step("E13 đối chứng dương của bộ lọc: mở Bảo mật ⇒ trang tự gọi GET login-history ⇒ CHÍNH bộ lọc huỷ", async () => {
        try {
          await page.goto(FILTER_CONTROL_PATH);
          // Vế 1 — BỘ LỌC: nó đã huỷ XONG đúng khoá này (không phải một lỗi mạng nào đó xảy ra cạnh nó).
          await expect
            .poll(() => abortedByFilter.get(FILTER_CONTROL_KEY) ?? 0, {
              message:
                `ĐỐI CHỨNG HỎNG (lỗi DỰNG, KHÔNG phải lỗi sản phẩm) — VẾ 1 (BỘ LỌC): mở ${FILTER_CONTROL_PATH} mà bộ lọc yêu cầu ` +
                `nền không huỷ XONG "${FILTER_CONTROL_KEY}" lần nào (filterControlAborted = 0; filterControlAbortErrors = số lần ` +
                `route.abort ném lỗi) — nếu trình duyệt vẫn báo thất bại thì đó là lỗi mạng ĐỘC LẬP, không phải bộ lọc`,
              timeout: STEP_TIMEOUT_MS,
            })
            .toBeGreaterThanOrEqual(1);
          // Vế 2 — TRÌNH DUYỆT: thất bại báo ra mang đúng mã của bộ lọc (không phải "có thất bại nào đó").
          await expect
            .poll(() => failedWithFilterCode.get(FILTER_CONTROL_KEY) ?? 0, {
              message:
                `ĐỐI CHỨNG HỎNG (lỗi DỰNG, KHÔNG phải lỗi sản phẩm) — VẾ 2 (TRÌNH DUYỆT): bộ lọc đã huỷ "${FILTER_CONTROL_KEY}" ` +
                `bằng mã "${FILTER_ABORT_CODE}" nhưng trình duyệt không báo requestfailed nào có errorText khớp mã ấy ` +
                `(filterControlFailedWithCode = 0; chuỗi quan sát được ở filterControlErrorTexts) — huỷ không thật sự có hiệu lực, ` +
                `hoặc mã của bộ lọc không phải thứ gây ra thất bại`,
              timeout: STEP_TIMEOUT_MS,
            })
            .toBeGreaterThanOrEqual(1);
        } finally {
          recordFilterControlEvidence();
        }
      });
      await page.waitForTimeout(SETTLE_MS);

      const a0 = await jarCookie(context, "access_token", "/");
      const r0 = await jarCookie(context, "refresh_token", "/api");
      ev.a0 = fingerprint(a0);
      ev.r0 = fingerprint(r0);
      if (!a0 || !r0) throw new Error("E13: sau đăng nhập hũ phải có access_token (/) và refresh_token (/api) — lỗi DỰNG");

      const windowStart = Date.now();
      const positive = await refreshWithOnlyRefreshCookie(r0, "E13 đối chứng dương");
      ev.positiveStatus = positive.status;
      expect(
        positive.status,
        "đối chứng dương: hũ riêng chỉ mang cookie refresh HIỆN HÀNH phải làm mới được (200) — không thì cách hỏi ở bước 5 mù"
      ).toBe(200);
      if (!positive.access || !positive.refresh || positive.refresh.value === r0.value) {
        throw new Error("E13: lần làm mới 200 phải phát lại access_token và refresh_token MỚI — lỗi DỰNG");
      }
      await context.addCookies([
        { ...cookieFields(a0), value: positive.access.value },
        { ...cookieFields(r0), value: positive.refresh.value },
      ]);
      ev.r1 = sha8(positive.refresh.value);
      const refreshInJar = (await context.cookies()).filter((c) => c.name === "refresh_token" && c.value !== "");
      ev.refreshCookiesInJar = refreshInJar.length;
      if (refreshInJar.length !== 1 || refreshInJar[0].value !== positive.refresh.value) {
        throw new Error("E13: hũ trình duyệt phải có ĐÚNG một refresh_token = cookie vừa xoay — lỗi DỰNG");
      }

      await context.clearCookies({ name: "access_token" });
      const rBefore = await jarCookie(context, "refresh_token", "/api");
      const accessLeft = (await context.cookies()).some((c) => c.name === "access_token" && c.value !== "");
      ev.rBefore = fingerprint(rBefore);
      ev.accessInJarBeforeLogout = accessLeft;
      if (!rBefore || accessLeft) {
        throw new Error("E13: sau khi xoá, hũ phải còn refresh_token và KHÔNG còn access_token — lỗi DỰNG");
      }

      const req = page.waitForRequest((r) => isCall(r, "POST", LOGOUT_PATH), { timeout: STEP_TIMEOUT_MS });
      const resp = page.waitForResponse((r) => isCall(r.request(), "POST", LOGOUT_PATH), {
        timeout: STEP_TIMEOUT_MS,
      });
      await clickLogout(page);
      const sentHeaders = await (await req).allHeaders();
      const cookieHeader = sentHeaders["cookie"];
      const logoutStatus = (await resp).status();
      const logoutAt = Date.now();
      // V-4: phản hồi đăng xuất đã về ⇒ GỠ bộ lọc, để phép kiểm sau đăng xuất thấy trang làm mới được (200) hay không.
      await page.unroute(BACKGROUND_FILTER_PATTERN, backgroundFilter);
      ev.logoutStatus = logoutStatus;
      ev.logoutCarriedAuthorization = sentHeaders["authorization"] !== undefined;
      if (ev.logoutCarriedAuthorization) {
        throw new Error("E13 KHÔNG hợp lệ: POST đăng xuất mang header Authorization — access token vẫn đi đường khác");
      }
      if (cookieHeader === undefined) {
        ev.logoutCookieHeader = "(không đọc được)";
      } else {
        const sent = cookieHeaderPairs(cookieHeader);
        const sentRefresh = sent.get("refresh_token");
        const carriedAccess = sent.has("access_token");
        const sentRefreshSha8 = sentRefresh ? sha8(sentRefresh) : "(vắng)";
        ev.logoutCarriedAccess = carriedAccess;
        ev.logoutRefresh = sentRefreshSha8;
        if (carriedAccess || sentRefreshSha8 !== sha8(rBefore.value)) {
          throw new Error(
            "E13 KHÔNG hợp lệ: POST đăng xuất phải KHÔNG mang access_token và mang ĐÚNG refresh_token đã chụp"
          );
        }
      }
      const refreshesBeforeLogout = pageRefreshes.filter((r) => r.t >= windowStart && r.t <= logoutAt).length;
      ev.pageRefreshesBeforeLogout = refreshesBeforeLogout;
      if (refreshesBeforeLogout > 0) {
        throw new Error("E13 KHÔNG hợp lệ: trang tự làm mới giữa đối chứng dương và đăng xuất — cookie đã chụp có thể đã cũ");
      }

      await expect(loginHeading(page), "đăng xuất xong phải tới ô đăng nhập (/login)").toBeVisible({
        timeout: STEP_TIMEOUT_MS,
      });
      ev.finalPath = pathOf(page.url());
      // Cho mọi lần làm mới tự phát của trang (nếu có) kịp về trước phép kiểm.
      await page.waitForTimeout(SETTLE_MS);

      const probe = await refreshWithOnlyRefreshCookie(rBefore, "E13 phép kiểm");
      ev.probeStatus = probe.status;
      const pageRefresh200After = pageRefreshes.filter((r) => r.t > logoutAt && r.status === 200).length;
      ev.pageRefresh200AfterLogout = pageRefresh200After;
      expect(
        { probe: probe.status, pageRefresh200After },
        "cookie refresh chụp ngay trước đăng xuất KHÔNG được mở lại phiên (401), và trang không làm mới được (200) sau " +
          "đăng xuất — phiên phải đã chết ở máy chủ"
      ).toEqual({ probe: 401, pageRefresh200After: 0 });
    } finally {
      ev.filterAbortedTotal = Array.from(abortedByFilter.values()).reduce((sum, n) => sum + n, 0);
      ev.filterAbortedKeys = Object.fromEntries(abortedByFilter);
      ev.filterAbortErrorsTotal = Array.from(abortErrorsByFilter.values()).reduce((sum, n) => sum + n, 0);
      ev.filterFailedKeys = Object.fromEntries(failedInPage);
      ev.filterFailedWithCodeKeys = Object.fromEntries(failedWithFilterCode);
      ev.filterLogoutPassed = logoutPassedByFilter;
      await report("E13", ev, testInfo);
    }
  });
});
