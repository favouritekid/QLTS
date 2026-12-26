// Khung bấm thử dùng chung (chép từ phần đầu thu.mjs): Chrome headless qua CDP, đăng nhập, mở lead.
import { spawn, execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const WORK = process.argv[2];
const INVERT = process.argv.includes("--dao");
const ONLY = process.argv.find((a) => a.startsWith("--man="))?.slice(6);
const BASE = "http://127.0.0.1:3196";
const PASSWORD = fs.readFileSync(path.join(WORK, "mat-khau.txt"), "utf8").trim();
const SHOTS = path.join(WORK, "anh");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const docker = (...a) => execFileSync("docker", a, { encoding: "utf8", env: { ...process.env, MSYS_NO_PATHCONV: "1" } });
const sql = (q) => JSON.parse(docker("exec", "olead-ui-pg", "psql", "-U", "test", "-d", "qlts_dev", "-tAc",
  `select coalesce(json_agg(t), '[]') from (${q}) t`));
const maxId = () => sql("select coalesce(max(id),0) m from consultation")[0].m;
const rowsAfter = (id) => sql(`select c.lead_id, u.username, c.notes, c.method, c.consultation_status_id status, c.loss_reason_code reason
  from consultation c join "user" u on u.id=c.officer_id where c.id > ${Number(id)} order by c.id`);

function reseed() {
  docker("exec", "olead-ui-rd", "redis-cli", "FLUSHALL");
  const out = docker("exec", "olead-ui-be", "bash", "-c", "cd /tmp/app && python /kit/seed.py --leads 2>/dev/null");
  return JSON.parse(out.split("\n").find((l) => l.startsWith("JSON:")).slice(5));
}

// ---------------- Chrome ----------------
async function launch() {
  const chrome = process.env.CHROME || "C:/Program Files/Google/Chrome/Application/chrome.exe";
  const profile = path.join(WORK, `chrome-${process.pid}`);
  fs.rmSync(profile, { recursive: true, force: true });
  const proc = spawn(chrome, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`,
    "--no-first-run", "--disable-gpu", "--lang=vi",
    // Máy ảo không cắm chuột thì trang tưởng là máy chạm: ép "có chuột", bản điện thoại tự đổi lại khi giả lập chạm.
    "--blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4",
    ...(process.env.CHROME_ARGS || "").split(" ").filter(Boolean), "about:blank"], { stdio: "ignore" });
  const portFile = path.join(profile, "DevToolsActivePort");
  for (let i = 0; i < 100 && !(fs.existsSync(portFile) && fs.readFileSync(portFile, "utf8").includes("\n")); i++) await sleep(200);
  const [port, wsPath] = fs.readFileSync(portFile, "utf8").trim().split("\n");
  const ws = new WebSocket(`ws://127.0.0.1:${port}${wsPath}`);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let seq = 0;
  const waiting = new Map();
  const listeners = [];
  ws.onmessage = (m) => {
    const d = JSON.parse(m.data);
    if (d.id) {
      const w = waiting.get(d.id);
      waiting.delete(d.id);
      if (!w) return;
      if (d.error) w.rej(new Error(`${w.method}: ${d.error.message}`)); else w.res(d.result);
    } else for (const l of listeners) l(d);
  };
  const send = (method, params = {}, sessionId) => new Promise((res, rej) => {
    const id = ++seq;
    const t = setTimeout(() => { waiting.delete(id); rej(new Error(`CDP quá 30s: ${method}`)); }, 30000);
    waiting.set(id, { res: (v) => { clearTimeout(t); res(v); }, rej: (e) => { clearTimeout(t); rej(e); }, method });
    ws.send(JSON.stringify({ id, method, params, sessionId }));
  });
  const close = async () => {
    await send("Browser.close").catch(() => {});
    await sleep(800);
    proc.kill();
    fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 500 });
  };
  return { send, on: (f) => listeners.push(f), close };
}

const HELPERS = `window.__u = {
  vis(el) { if (!el) return false; const r = el.getBoundingClientRect(); return !!(r.width && r.height) && el.checkVisibility({ visibilityProperty: true }); },
  all(sel, root = document) { return [...root.querySelectorAll(sel)].filter(__u.vis); },
  one(sel, text) { return __u.all(sel).find((e) => text == null || e.textContent.includes(text)); },
  // Trong tầm nhìn theo chiều ngang: ngăn kéo menu đang đóng vẫn "hiện" nhưng nằm ngoài màn.
  shown(sel) { return __u.all(sel).find((e) => { const r = e.getBoundingClientRect(); return r.right > 0 && r.left < innerWidth; }); },
  toasts() { return [...document.querySelectorAll('[data-sonner-toast]:not([data-removed="true"])')].filter(__u.vis).map((e) => e.innerText.replace(/\\s+/g, ' ').trim()); },
};`;

async function newPage(browser, vp, errors = []) {
  const { browserContextId } = await browser.send("Target.createBrowserContext");
  const { targetId } = await browser.send("Target.createTarget", { url: "about:blank", browserContextId });
  const { sessionId } = await browser.send("Target.attachToTarget", { targetId, flatten: true });
  const send = (m, p) => browser.send(m, p, sessionId);
  const page = { send, vp, contextId: browserContextId, dialogs: [], errors, acceptDialog: true, intercept: null, intercepted: [], induced: false, notes: [] };
  browser.on(async (d) => {
    if (d.sessionId !== sessionId) return;
    const p = d.params;
    if (d.method === "Page.javascriptDialogOpening") {
      page.dialogs.push(p.type);
      await send("Page.handleJavaScriptDialog", { accept: page.acceptDialog }).catch(() => {});
    } else if (d.method === "Runtime.exceptionThrown") {
      page.errors.push({ induced: page.induced, text: `exception: ${p.exceptionDetails.exception?.description?.slice(0, 300) || p.exceptionDetails.text}` });
    } else if (d.method === "Runtime.consoleAPICalled" && p.type === "error") {
      page.errors.push({ induced: page.induced, text: `console.error: ${p.args.map((a) => a.value ?? a.description ?? "").join(" ").slice(0, 300)}` });
    } else if (d.method === "Log.entryAdded" && p.entry.level === "error") {
      page.errors.push({ induced: page.induced, text: `${p.entry.source}: ${p.entry.text} ${(p.entry.url || "").replace(BASE, "")}` });
    } else if (d.method === "Fetch.requestPaused") {
      const { requestId, request } = p;
      if (request.method === "POST" && page.intercept) {
        page.intercepted.push(request.url.replace(BASE, ""));
        if (page.intercept === "offline") await send("Fetch.failRequest", { requestId, errorReason: "InternetDisconnected" }).catch(() => {});
        else await send("Fetch.fulfillRequest", { requestId, responseCode: page.intercept, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
          body: Buffer.from(JSON.stringify({ detail: `Lỗi thử ${page.intercept}` })).toString("base64") }).catch(() => {});
      } else await send("Fetch.continueRequest", { requestId }).catch(() => {});
    }
  });
  for (const d of ["Page", "Runtime", "Log", "Network"]) await send(`${d}.enable`);
  await send("Page.addScriptToEvaluateOnNewDocument", { source: HELPERS });
  await send("Emulation.setDeviceMetricsOverride", { width: vp.width, height: vp.height, deviceScaleFactor: 1, mobile: vp.touch });
  if (vp.touch) await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 1 });
  await send("Emulation.setTimezoneOverride", { timezoneId: "Asia/Ho_Chi_Minh" });
  await send("Emulation.setFocusEmulationEnabled", { enabled: true });

  page.eval = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true, userGesture: true });
    if (r.exceptionDetails) throw new Error(`eval: ${r.exceptionDetails.exception?.description?.slice(0, 200)} ← ${expr.slice(0, 120)}`);
    return r.result.value;
  };
  page.wait = async (expr, what, ms = 20000) => {
    const end = Date.now() + ms;
    let last;
    while (Date.now() < end) {
      try { last = await page.eval(expr); if (last) return last; } catch (e) { last = e.message; }
      await sleep(150);
    }
    throw new Error(`không thấy: ${what}`);
  };
  page.goto = async (url) => {
    await send("Page.navigate", { url: BASE + url });
    await page.wait("document.readyState === 'complete' && !!window.__u", `tải ${url}`);
    await sleep(1200);
  };
  page.click = async (expr, what) => {
    if (process.env.UI_DEBUG) console.log(`   · ${new Date().toISOString().slice(11, 19)} bấm ${what}`);
    await page.wait(`!!(${expr}) && !(${expr}).disabled`, what);
    // Danh sách lead trên điện thoại vẽ dần khi cuộn (thẻ còn dịch chỗ): cuộn trước, đợi vị trí đứng yên rồi mới đo và bấm.
    const measure = `(() => { const el = ${expr}; if (!el) return null; const r = el.getBoundingClientRect(); const x = r.x + Math.min(r.width / 2, 60), y = r.y + r.height / 2;
      const hit = document.elementFromPoint(x, y); return { x, y, ok: !!hit && (el === hit || el.contains(hit)), over: hit ? hit.outerHTML.slice(0, 120) : null }; })()`;
    let pt, prev;
    for (let i = 0; i < 20; i++) {
      pt = await page.eval(measure);
      if (pt?.ok && prev && Math.abs(pt.y - prev.y) < 1 && Math.abs(pt.x - prev.x) < 1) break;
      if (!pt?.ok || !prev) await page.eval(`(${expr})?.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' })`);
      prev = pt;
      await sleep(350);
    }
    if (!pt) throw new Error(`mất phần tử: ${what}`);
    if (!pt.ok) throw new Error(`bị che, không bấm được: ${what} (đè lên: ${pt.over})`);
    if (vp.touch) {
      await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: pt.x, y: pt.y }] });
      await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    } else {
      await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: pt.x, y: pt.y });
      for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x: pt.x, y: pt.y, button: "left", clickCount: 1 });
    }
    await sleep(250);
  };
  page.type = async (expr, text, what) => {
    await page.click(expr, what);
    await page.eval(`(${expr}).focus()`);
    await send("Input.insertText", { text });
    await sleep(200);
  };
  page.key = async (key, code, vk, modifiers = 0) => {
    for (const type of ["rawKeyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key, code, windowsVirtualKeyCode: vk, modifiers });
    await sleep(250);
  };
  page.shot = async (name) => {
    const { data } = await send("Page.captureScreenshot", { format: "png" });
    fs.writeFileSync(path.join(SHOTS, vp.name, `${name}.png`), Buffer.from(data, "base64"));
  };
  page.close = () => browser.send("Target.disposeBrowserContext", { browserContextId });
  page.pageCount = async () => (await browser.send("Target.getTargets")).targetInfos.filter((t) => t.type === "page" && t.browserContextId === browserContextId).length;
  return page;
}

// ---------------- thao tác trên ứng dụng ----------------
const J = JSON.stringify;
const TEXTAREA = `__u.one('textarea[aria-label="Nội dung tư vấn"]')`;
const resultButton = (name) => `(__u.one('button[aria-label=${J(`Chuyển sang trạng thái: ${name}`)}]') || __u.one('button[aria-label=${J(`Ghi nhận: ${name}`)}]'))`;
const reasonOther = `__u.one('button[aria-label^="Khác:"]')`;
// Sau lượt "chưa rõ đã lưu" nút đổi chữ thành "Vẫn lưu lại".
const saveNow = `(__u.one('button', 'Lưu ngay') || __u.one('button', 'Vẫn lưu lại'))`;
const toasts = "__u.toasts()";
const hasToast = (...parts) => `${toasts}.some((t) => ${J(parts)}.every((p) => t.includes(p)))`;
const openSheet = `__u.all('[data-slot="sheet-content"], [role="dialog"]').find((d) => !d.closest('[data-sonner-toaster]'))`;

async function login(page, username) {
  await page.wait(`!!__u.one('input[autocomplete="username"]')`, "ô đăng nhập");
  await sleep(800);
  await page.type(`__u.one('input[autocomplete="username"]')`, username, "tên đăng nhập");
  await page.type(`__u.one('input[autocomplete="current-password"]')`, PASSWORD, "mật khẩu");
  await page.click(`__u.one('button[type="submit"]')`, "nút đăng nhập");
  await page.wait("!location.pathname.startsWith('/login') && !!window.__u", "vào được sau đăng nhập");
  await sleep(1500);
}
async function closeSheet(page) {
  for (let i = 0; i < 3 && await page.eval(`!!(${openSheet})`); i++) await page.key("Escape", "Escape", 27);
  await page.wait(`!(${openSheet})`, "đóng khung chi tiết", 5000);
}
async function openLead(page, lead) {
  if (page.vp.touch) await closeSheet(page);
  const row = page.vp.touch
    ? `__u.all('.virtual-card').find((e) => e.textContent.includes(${J(lead.name)}))`
    : `__u.all('table tbody tr td span, table tbody tr td p, table tbody tr td div, table tbody tr td a').filter((e) => e.textContent.trim() === ${J(lead.name)}).pop()`;
  await page.click(row, `dòng lead ${lead.name}`);
  // Khung chi tiết của đúng lead = khung có liên kết "Xem" tới lead đó, và form đã tải xong.
  await page.wait(`__u.all('a[href="/leads/${lead.id}"]').some((a) => a.textContent.trim() === 'Xem') && !!(${TEXTAREA})`, `khung chi tiết ${lead.name}`);
  await sleep(700);
}
async function gotoLeads(page) {
  await page.goto("/leads");
  await page.wait("document.body.innerText.includes('Trần Thử')", "danh sách lead");
}
/** Thông báo trên điện thoại che nút mở menu: đóng phần hiển thị (nội dung chưa lưu vẫn còn trong ứng dụng). */
const closeToasts = async (page) => {
  await page.eval("document.querySelectorAll('[data-sonner-toast] [data-close-button]').forEach((b) => b.click())");
  await page.wait("!__u.toasts().length", "thông báo đóng hết", 10000).catch(() => {});
};
async function menuTo(page, href) {
  const link = `__u.shown('a[href="${href}"]')`;
  if (!(await page.eval(`!!(${link})`))) await page.click(`__u.one('button[aria-label="Bật/tắt thanh bên"]')`, "nút mở menu");
  await page.click(link, `mục menu ${href}`);
  await page.wait(`location.pathname === ${J(href)}`, `tới ${href}`);
  await sleep(800);
}
async function logout(page) {
  const item = `__u.all('[role="menuitem"], button').find((e) => e.textContent.trim() === 'Đăng xuất')`;
  if (page.vp.touch) { await closeSheet(page); await closeToasts(page); }
  if (!(await page.eval(`!!(${item})`))) {
    const user = "__u.all('button').find((e) => e.textContent.includes('Cán Bộ Thử') && e.getBoundingClientRect().right > 0)";
    if (!(await page.eval(`!!(${user})`))) await page.click(`__u.one('button[aria-label="Bật/tắt thanh bên"]')`, "nút mở menu");
    await page.click(user, "menu người dùng");
  }
  await page.click(item, "Đăng xuất");
  const confirm = `__u.all('[role="alertdialog"] button').find((e) => /Đăng xuất/.test(e.textContent))`;
  if (await page.eval(`!!(${confirm})`)) await page.click(confirm, "xác nhận đăng xuất");
  await page.wait("location.pathname.startsWith('/login')", "về trang đăng nhập");
}

export { WORK, ONLY, BASE, SHOTS, sleep, docker, sql, maxId, rowsAfter, launch, newPage, J, TEXTAREA, resultButton, saveNow,
  toasts, hasToast, openSheet, login, closeSheet, openLead, gotoLeads, closeToasts, menuTo, logout };
