/**
 * E2E hồi quy — việc 1 "đóng phiên / đổi người" (suite nightly `session`).
 *
 * Khung đo K (15-12-2026). CÙNG một tệp, cùng byte, chạy ở hai nơi:
 *  - `ci/…-nen`  = main `0e5da846` + K  ⇒ chỉ đọc E0: PHẢI đỏ đúng lý do (xem E0/E2).
 *  - `ci/…-sua`  = nhánh việc 1 + K     ⇒ mọi ca phải xanh.
 * Tệp KHÔNG import mã ứng dụng: chỉ `@playwright/test` + `./helpers/e2e-fixtures`.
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
 *  - "Người khác đăng nhập trên cùng trình duyệt" bằng `context.request` (CÙNG hũ cookie
 *    với các trang, KHÔNG ghi `localStorage`) ở E0/E2, E1, E4: lối duy nhất để đổi hũ mà
 *    không kích listener kỷ nguyên của tab A — listener ấy điều hướng tab A và làm hỏng
 *    phép đo (E0: cắt ngang điều hướng đang giữ). E4 gửi kèm đúng User-Agent của trang để
 *    máy chủ coi là CÙNG thiết bị (thu hồi phiên cũ cùng thiết bị ⇒ đẩy `force_logout`).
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
 * `qlts_login_epoch` (E8b, để bản ghi mang đúng kỷ nguyên).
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
import { createHash } from "node:crypto";
import {
  test,
  expect,
  type APIRequestContext,
  type BrowserContext,
  type CDPSession,
  type Cookie,
  type Page,
  type Request,
  type Route,
  type TestInfo,
} from "@playwright/test";
import {
  API_URL,
  expectOk,
  listActiveOfficers,
  loginPrincipal,
  type Principal,
  type RequestContextFactory,
} from "./helpers/e2e-fixtures";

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

const LOGIN_PATH = "/api/auth/login";
const LOGOUT_PATH = "/api/auth/logout";
const REFRESH_PATH = "/api/auth/refresh";
const ME_PATH = "/api/users/me";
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

async function report(id: string, ev: Evidence, testInfo: TestInfo): Promise<void> {
  const body = JSON.stringify(ev);
  console.log(`[bang-chung ${id}] ${body}`);
  await testInfo.attach(`bang-chung-${id.replace(/[^A-Za-z0-9]+/g, "-")}.json`, {
    body: JSON.stringify(ev, null, 2),
    contentType: "application/json",
  });
}

// ---------------------------------------------------------------------------
// Danh tính — đọc từ phiên, so TRONG trang, chỉ trả true/false
// ---------------------------------------------------------------------------

interface UserIdentity {
  id: number;
  username: string;
  email: string;
  fullName: string;
  unitId: number | null;
  raw: Record<string, unknown>;
}

async function readMe(api: APIRequestContext, what: string): Promise<UserIdentity> {
  const resp = await api.get(`${API_URL}${ME_PATH}`);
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
 * Một lần đăng nhập vào CHÍNH hũ cookie của trình duyệt (`context.request` dùng chung
 * cookie với mọi trang của context), không đi qua giao diện nên không ghi `localStorage`.
 */
async function loginIntoJar(context: BrowserContext, acc: Account, userAgent: string): Promise<void> {
  const resp = await context.request.post(`${API_URL}${LOGIN_PATH}`, {
    form: { username: acc.username, password: acc.password },
    headers: { "User-Agent": userAgent },
  });
  await expectOk(resp, `${acc.label}: đăng nhập vào hũ của trình duyệt`, [200]);
  const body: unknown = await resp.json();
  if (body && typeof body === "object" && (body as Record<string, unknown>).mfa_required) {
    throw new Error(`${acc.label} bị đòi MFA — tài khoản này phải không bật MFA (lỗi DỰNG)`);
  }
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

interface SocketWatch {
  sockets: number;
  /** Mốc `Date.now()` của từng CONNECT được chấp nhận. */
  acks: number[];
  connectErrors: number;
  forceLogoutFrames: number;
}

function watchSocket(page: Page): SocketWatch {
  const w: SocketWatch = { sockets: 0, acks: [], connectErrors: 0, forceLogoutFrames: 0 };
  page.on("websocket", (ws) => {
    if (!SOCKET_IO_WS.test(ws.url())) return;
    w.sockets += 1;
    ws.on("framereceived", (frame) => {
      const text = frameText(frame.payload);
      if (isSocketIoConnect(text)) w.acks.push(Date.now());
      else if (text.startsWith("44")) w.connectErrors += 1;
      else if (text.startsWith("42") && text.includes("force_logout")) w.forceLogoutFrames += 1;
    });
  });
  return w;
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
  factory: RequestContextFactory,
  testInfo: TestInfo
): Promise<void> {
  const x = officerAccount();
  const y = accountantAccount();
  const ev: Evidence = { ca: id, startPath };
  let yPrincipal: Principal | undefined;
  let watch: SwitchWatch | undefined;
  try {
    await test.step("X: cán bộ đăng nhập qua form", () => loginViaForm(page, x));
    const xMe = await readMe(context.request, "X");
    // Y đăng nhập ở nơi khác TRƯỚC; cookie của Y chỉ vào hũ sau khi X bấm (xem dưới).
    yPrincipal = await loginPrincipal(factory, {
      label: y.label,
      username: y.username,
      password: y.password,
    });
    const yMe = await readMe(yPrincipal.ctx, "Y");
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
   * Dựng từ ngoài: CDP `Fetch` giai đoạn phản hồi giữ phản hồi của A; B đăng nhập bằng
   * `context.request` (cùng hũ). KHÔNG dùng `route.fetch()` + `route.fulfill()`.
   * DỰ ĐOÁN trên `ci/…-nen` (main): ĐỎ ở PHÉP KIỂM QUYẾT ĐỊNH (bước 5) — phản hồi của
   * main mang ba lệnh xoá (`proxy.ts:316-318`) ⇒ `refresh_token` (/api) vắng ≠ mốc B.
   * Đỏ ở chỗ khác (CDP không giữ được, mốc không hợp lệ, điều hướng bị cắt) ⇒ E0 KHÔNG
   * hợp lệ. Trên nhánh: xanh ở cùng phép kiểm, rồi thêm hành vi E2 (trang B hiện B).
   */
  test("E0/E2 — C2: phản hồi force_login của tab A về SAU khi B đăng nhập ⇒ hũ giữ nguyên cookie của B", async ({
    page,
    context,
  }, testInfo) => {
    const x = officerAccount();
    const y = accountantAccount();
    const ev: Evidence = { ca: "E0/E2" };
    let cdp: CDPSession | undefined;
    try {
      await test.step("A: cán bộ X đăng nhập qua form, mở Hồ sơ (trang ít request nền)", async () => {
        await loginViaForm(page, x);
        await page.goto("/profile");
      });
      const userAgent = await page.evaluate(() => navigator.userAgent);

      cdp = await context.newCDPSession(page);
      const session = cdp;
      const held = createDeferred<{
        requestId: string;
        status: number | undefined;
        headers: Array<{ name: string; value: string }>;
      }>();
      let pausedCount = 0;
      session.on("Fetch.requestPaused", (e) => {
        pausedCount += 1;
        if (pausedCount === 1) {
          held.resolve({
            requestId: e.requestId,
            status: e.responseStatusCode,
            headers: e.responseHeaders ?? [],
          });
          return;
        }
        // Lượt dừng thứ hai trở đi: không giữ (tránh treo), ghi lại để biết phép đo bẩn.
        void session.send("Fetch.continueRequest", { requestId: e.requestId }).catch(() => undefined);
      });
      await session.send("Fetch.enable", {
        patterns: [{ urlPattern: "*force_login=true*", requestStage: "Response" }],
      });

      // 1. A mở force_login; phản hồi bị giữ ở giai đoạn phản hồi (Set-Cookie chưa áp).
      const navA = page.goto("/login?force_login=true", { timeout: 90_000 });
      navA.catch(() => undefined);
      const paused = await withDeadline(
        held.promise,
        STEP_TIMEOUT_MS,
        "CDP không giữ được phản hồi /login?force_login=true — E0 KHÔNG hợp lệ (không phải lý do đỏ mong đợi)"
      );

      // 2. B đăng nhập trên cùng trình duyệt; chụp mốc.
      await test.step("B: kế toán Y đăng nhập vào cùng hũ trong lúc phản hồi của A đang bị giữ", () =>
        loginIntoJar(context, y, userAgent)
      );
      const snapAccess = await jarCookie(context, "access_token", "/");
      const snapRefresh = await jarCookie(context, "refresh_token", "/api");
      if (!snapAccess || !snapRefresh) {
        throw new Error(
          "mốc B KHÔNG hợp lệ: thiếu access_token (/) hoặc refresh_token (/api) — E0 không dùng được làm bằng chứng"
        );
      }
      ev.mocB = { access_token: sha8(snapAccess.value), refresh_token: sha8(snapRefresh.value) };
      console.log(
        `[bang-chung E0/E2] mốc B: access_token=${sha8(snapAccess.value)} refresh_token=${sha8(snapRefresh.value)}`
      );
      const yMe = await readMe(context.request, "Y (hũ sau khi B đăng nhập)");

      // 3. Bằng chứng phụ: Set-Cookie của phản hồi đang giữ (trên main phải thấy ba lệnh xoá).
      const setCookies: string[] = [];
      for (const h of paused.headers) {
        if (h.name.toLowerCase() !== "set-cookie") continue;
        for (const line of h.value.split("\n")) {
          const name = line.split("=", 1)[0].trim();
          const value = line.slice(line.indexOf("=") + 1).split(";", 1)[0];
          const deletes = value === "" || /max-age=0\b/i.test(line) || /expires=thu, 01 jan 1970/i.test(line);
          setCookies.push(`${name}:${deletes ? "xoá" : "ghi"}`);
        }
      }
      ev.heldStatus = paused.status ?? null;
      ev.heldSetCookie = setCookies;
      console.log(
        `[bang-chung E0/E2] phản hồi giữ: status=${paused.status ?? "?"} set-cookie=${setCookies.join(",") || "(không có)"}`
      );

      // 4. Thả; chờ điều hướng của A xong.
      await session.send("Fetch.continueRequest", { requestId: paused.requestId });
      try {
        await navA;
      } catch (e) {
        throw new Error(
          `điều hướng của A bị cắt ngang (${(e as Error).message.slice(0, 120)}) — E0 KHÔNG hợp lệ`
        );
      }
      await page.waitForLoadState("load");
      await session.send("Fetch.disable");
      ev.pausedCount = pausedCount;
      ev.pathAfterA = pathOf(page.url());

      // 5. PHÉP KIỂM QUYẾT ĐỊNH (E0 đỏ ở đây trên main).
      const after = await jarCookie(context, "refresh_token", "/api");
      ev.refreshAfter = fingerprint(after);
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
      await cdp?.detach().catch(() => undefined);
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
      const yMe = await readMe(context.request, "Y");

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
    playwright,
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
      other = await loginPrincipal(playwright.request, {
        label: "X ở thiết bị khác",
        username: x.username,
        password: x.password,
      });
      const revoked = await other.ctx.post(`${API_URL}${REVOKE_ALL_PATH}`, { headers: other.headers });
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
   * Dự đoán main: ĐỎ ở phép kiểm hũ (force_login của main xoá cookie MỚI). Nhánh: xanh.
   */
  test("E4 — cùng tài khoản: máy chủ đẩy tab A, hẹn giờ force_login chạy ⇒ hũ giữ cookie của lần đăng nhập mới", async ({
    page,
    context,
  }, testInfo) => {
    const x = officerAccount();
    const ev: Evidence = { ca: "E4" };
    const sock = watchSocket(page);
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
      ev.mocMoi = sha8(snap.value);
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
      const after = await jarCookie(context, "refresh_token", "/api");
      ev.refreshAfter = fingerprint(after);
      expect(
        fingerprint(after),
        "refresh_token (/api) trong hũ phải BẰNG mốc của lần đăng nhập mới sau khi hẹn giờ của A chạy"
      ).toBe(sha8(snap.value));
    } finally {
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
    playwright,
  }, testInfo) => {
    const x = officerAccount();
    const y = accountantAccount();
    const ev: Evidence = { ca: "E7" };
    let watch: SwitchWatch | undefined;
    try {
      await test.step("A: cán bộ X đăng nhập qua form", () => loginViaForm(page, x));
      const xMe = await readMe(context.request, "X");
      // Y chỉ để lấy họ tên / email đối chiếu — jar riêng, không đụng hũ của trình duyệt.
      const yProbe = await loginPrincipal(playwright.request, {
        label: y.label,
        username: y.username,
        password: y.password,
      });
      let yMe: UserIdentity;
      try {
        yMe = await readMe(yProbe.ctx, "Y");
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
    playwright,
  }, testInfo) => {
    const ev: Evidence = { ca: "E8" };
    try {
      const setup = await reachCsrfRejectedDialog(page, context, ev);
      ev.refreshPosts = await retryThroughSessionRefresh(page, setup.oldUrl, ev, () => clickDialogRetry(page));
      const r1 = await logoutWithFreshToken(page, context, setup.c0, ev);
      if (!r1) throw new Error("không có refresh_token để kiểm trạng thái máy chủ — lỗi DỰNG");
      const probe = await playwright.request.newContext();
      try {
        const resp = await probe.post(`${API_URL}${REFRESH_PATH}`, {
          headers: { Cookie: `refresh_token=${r1.value}` },
        });
        ev.probeStatus = resp.status();
        expect(
          resp.status(),
          "refresh_token chụp ngay trước lần đăng xuất phải bị máy chủ từ chối (401) — phiên đã chết ở máy chủ"
        ).toBe(401);
      } finally {
        await probe.dispose();
      }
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
   * Dựng từ ngoài: B đăng nhập bằng APIRequestContext riêng rồi `context.addCookies`
   * (không có sự kiện `storage`). Dự đoán main: ĐỎ (khác lý do) — không có hộp thoại.
   */
  test("E9 — người khác vào hũ trong lúc hộp thoại 403 mở ⇒ Thử lại không đăng xuất ai, trang hiện B, B còn sống", async ({
    page,
    context,
    playwright,
  }, testInfo) => {
    const y = accountantAccount();
    const ev: Evidence = { ca: "E9" };
    let yPrincipal: Principal | undefined;
    try {
      await reachCsrfRejectedDialog(page, context, ev);
      yPrincipal = await loginPrincipal(playwright.request, {
        label: y.label,
        username: y.username,
        password: y.password,
      });
      const yMe = await readMe(yPrincipal.ctx, "Y");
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
      const me = await context.request.get(`${API_URL}${ME_PATH}`);
      ev.meStatus = me.status();
      expect(me.status(), "phiên B phải còn sống (GET /api/users/me bằng hũ hiện tại)").toBe(200);
      const body: unknown = await me.json();
      const meId = body && typeof body === "object" ? (body as Record<string, unknown>).id : undefined;
      expect(meId, "hũ hiện tại phải là đúng người B").toBe(yMe.id);
    } finally {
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
    playwright,
  }, testInfo) => {
    await runSecureAccountCase("E10", "/settings/security", page, context, playwright.request, testInfo);
  });

  /**
   * E11 — như E10, mở từ `/settings/login-history`. ⚠️ Trang ấy (main và lượt 1) chỉ
   * `redirect("/settings/security")` — `LoginHistoryClient.tsx` không có đường nào tới;
   * xem bàn giao §5. Dự đoán main: ĐỎ (khác lý do), như E10.
   */
  test("E11 — như E10, mở từ Lịch sử đăng nhập", async ({ page, context, playwright }, testInfo) => {
    await runSecureAccountCase("E11", "/settings/login-history", page, context, playwright.request, testInfo);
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
   * Dự đoán main: ĐỎ (khác lý do) — main không có hộp thoại, 403 ⇒ force_login xoá cookie.
   */
  test("E12 — quay về sau làm mới phiên (chế độ chuyển, kho rỗng) ⇒ hiện B, socket nối lại, nhận toast phân công ngay trên trang", async ({
    page,
    playwright,
  }, testInfo) => {
    const officer = officerAccount();
    const adminUsername = mustEnv("E2E_ADMIN_USERNAME");
    const adminPassword = mustEnv("E2E_ADMIN_PASSWORD");
    const adminTotpSecret = mustEnv("E2E_ADMIN_TOTP_SECRET");
    const ev: Evidence = { ca: "E12" };
    const sock = watchSocket(page);
    let admin: Principal | undefined;
    let leadId: number | null = null;
    let sawSessionRefresh = false;
    let returnAt = 0;
    const meAfterReturn: number[] = [];
    try {
      // Quản trị đăng nhập TRƯỚC: lượt chờ TOTP không chen vào dòng thời gian của B.
      admin = await test.step("quản trị đăng nhập qua API (jar riêng, TOTP)", () =>
        loginPrincipal(playwright.request, {
          label: "admin",
          username: adminUsername,
          password: adminPassword,
          totpSecret: adminTotpSecret,
        })
      );
      expect(admin.user.role, "tài khoản quản trị phải có role admin").toBe("admin");
      const adminP = admin;
      const offeringsResp = await adminP.ctx.get(`${API_URL}/api/program-offerings?is_active=true&limit=1`);
      await expectOk(offeringsResp, "quản trị: GET /api/program-offerings", [200]);
      const offerings = (await offeringsResp.json()) as Array<{ id: number }>;
      expect(offerings.length, "seed CI phải có ít nhất một offering đang mở").toBeGreaterThan(0);
      const officers = await listActiveOfficers(adminP.ctx);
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
      const officerMe = await readMe(page.context().request, "B (hũ sau khi quay về)");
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

      // (d) quản trị tạo lead ở đơn vị của B rồi phân công ⇒ toast của ĐÚNG lead ấy.
      const leadName = `E2E_PhienDong_E12_${Date.now()}`;
      const created = await adminP.ctx.post(`${API_URL}/api/leads`, {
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
      const assigned = await adminP.ctx.post(`${API_URL}/api/leads/${lead.id}/assign`, {
        headers: adminP.headers,
        data: { officer_id: target.id },
      });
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
      await report("E12", ev, testInfo);
      if (admin && leadId !== null) {
        await admin.ctx
          .delete(`${API_URL}/api/leads/${leadId}`, { headers: admin.headers })
          .catch(() => undefined);
      }
      await admin?.dispose();
    }
  });
});
