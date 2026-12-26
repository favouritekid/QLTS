// Bấm thử bốn chỗ sửa của đợt sau trên bản dựng thật: phương án trả góp, quy tắc thông báo, khu vực của hồ sơ nháp.
// Mọi câu "đã lưu" / "chưa lưu" đều hỏi thẳng CSDL.
// node --experimental-websocket thu-dot-sau.mjs <thư mục nháp> [--mong-hong=1,2,...] [--buoc=1,2,...]
//   --mong-hong: các bước PHẢI hỏng (chạy đối chứng trên bản chưa sửa). Hỏng thiếu hay thừa một bước đều là lỗi của lượt chạy.
import fs from "node:fs";
import path from "node:path";
import { WORK, SHOTS, sleep, docker, sql, launch, newPage, J, toasts, hasToast, login, closeToasts } from "./khung.mjs";

const listArg = (name) => (process.argv.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3) || "").split(",").filter(Boolean).map(Number);
const MUST_FAIL = listArg("mong-hong");
const ONLY = listArg("buoc");
const run = (q) => docker("exec", "olead-ui-pg", "psql", "-U", "test", "-d", "qlts_dev", "-tAc", q);

const results = [];
let current;
const check = (ok, what) => current.checks.push({ ok: !!ok, what });
const same = (got, want, what) => check(J(got) === J(want), `${what}: ${J(got)}${J(got) === J(want) ? "" : ` (mong ${J(want)})`}`);
async function step(page, id, title, fn) {
  if (ONLY.length && !ONLY.includes(id)) return;
  current = { id, title, checks: [] };
  results.push(current);
  try { await closeToasts(page); await fn(); } catch (e) { check(false, `dừng giữa bước: ${e.message}`); }
  page.induced = false;
  await page.shot(`${String(id).padStart(2, "0")}-cuoi`).catch(() => {});
  current.ok = current.checks.length > 0 && current.checks.every((c) => c.ok);
  console.log(`bước ${id} ${current.ok ? "ĐẠT" : "KHÔNG ĐẠT"} — ${title}`);
  for (const c of current.checks) console.log(`      ${c.ok ? "ok " : "SAI"} ${c.what}`);
}

// ---------------- dùng chung ----------------
const button = (text, root = "document") => `__u.all('button', ${root}).find((b) => b.textContent.trim() === ${J(text)})`;
const dialog = `__u.all('[role="dialog"]').filter((d) => !d.closest('[data-sonner-toaster]')).pop()`;
const field = (name) => `document.querySelector('[role="dialog"] input[name=${J(name)}]')`;
/** Thay cả nội dung ô: bôi đen rồi chèn, như người dùng gõ đè. */
const replaceIn = async (page, expr, text, what) => {
  await page.click(expr, what);
  await page.eval(`(${expr}).focus(); (${expr}).select()`);
  await page.send("Input.insertText", { text });
  await sleep(250);
};
/** Phím Enter có kèm ký tự xuống dòng: thiếu nó trình duyệt không coi là gửi biểu mẫu. */
const pressEnter = async (page) => {
  const key = { key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 };
  await page.send("Input.dispatchKeyEvent", { type: "keyDown", text: "\r", unmodifiedText: "\r", ...key });
  await page.send("Input.dispatchKeyEvent", { type: "keyUp", ...key });
};
/** Chờ điều kiện đọc từ CSDL. */
const until = async (read, ok, ms = 10000) => {
  const end = Date.now() + ms;
  let v = read();
  while (!ok(v) && Date.now() < end) { await sleep(300); v = read(); }
  return v;
};

// ---------------- phương án trả góp ----------------
const plan = (code) => sql(`select name ten, installment_count so_dot, schedule lich from installment_plan where code = '${code}'`)[0];
const percents = (p) => p?.lich.map((x) => x.percent);
const openPlans = async (page) => {
  await page.goto("/admin/installment-plans");
  await page.wait("document.body.innerText.includes('DANG_DUNG_THU')", "bảng phương án");
};
const editPlan = async (page, name) => {
  await page.click(`document.querySelector('button[aria-label=${J(`Chỉnh sửa ${name}`)}]')`, `nút sửa phương án ${name}`);
  await page.wait(`(${field("name")})?.value === ${J(name)}`, `hộp sửa của ${name}`);
  await sleep(400);
};
const savePlan = async (page, label = "Cập nhật") => {
  await page.click(button(label, dialog), `nút ${label}`);
};
const waitClosed = (page, what) => page.wait(`!(${dialog})`, `hộp ${what} đóng lại`, 10000);
const planRow = (code) => `[...document.querySelectorAll('table tbody tr')].find((r) => r.textContent.includes(${J(code)}))?.querySelector('p')?.textContent`;

// ---------------- quy tắc thông báo ----------------
const EVENT = "lead_assigned";
const NEW_RULE = "/admin/notification-rules/new";
const TITLE = `__u.one('input[placeholder="VD: Lead mới: $lead_name"]')`;
const SWITCHES = `__u.all('button[role="switch"]').map((s) => s.getAttribute('aria-checked'))`;
const rules = () => sql(`select id, enabled bat, title_template tieu_de from notification_rule where event = '${EVENT}'`);
/** Trang tạo quy tắc, đã điền sẵn theo mẫu nhanh, đang ở bước 2. Sự kiện này chưa có quy tắc nào nên lượt lưu nhầm sẽ lưu được. */
const openNewRule = async (page) => {
  run(`delete from notification_rule where event = '${EVENT}'`);
  await page.goto(NEW_RULE);
  await page.click(`__u.all('[data-testid="quick-templates"] button').find((b) => b.textContent.includes('Lead được phân công'))`, "mẫu nhanh");
  await page.wait(`!!(${TITLE})`, "ô tiêu đề ở bước 2");
};
const next = (page) => page.click(button("Tiếp theo"), "nút Tiếp theo");
const notSaved = async (page) => {
  await sleep(3000);
  same(await page.eval("location.pathname"), NEW_RULE, "vẫn ở trang đang soạn");
  same(rules().length, 0, "số quy tắc đã lưu trong CSDL");
  same(await page.eval(toasts), [], "thông báo hiện ra");
};

// ---------------- khu vực của hồ sơ ----------------
const CARD = `__u.one('[data-testid="engine-result-card"]')`;
const CTA = `__u.one('[data-testid="engine-result-ambiguous-cta"]')`;
const savedKv = (id) => sql(`select priority_resolution_snapshot->>'kv_resolved' kv, permanent_commune_code xa from admission_profile where id = ${id}`)[0];
const goStep = (page, label) => page.click(`__u.all('nav button').find((b) => b.textContent.includes(${J(label)}))`, `bước ${label}`);
const cardReady = async (page) => {
  await page.wait(`!!(${CARD})`, "thẻ khu vực");
  await page.wait(`(${CARD}).dataset.state !== 'calculating' && !document.querySelector('[data-testid="priority-tab-workbench"][data-refreshing="true"]')`, "khu vực tính xong", 40000);
  await sleep(900);
};
const openPriority = async (page, id) => {
  await page.goto(`/admissions/${id}`);
  await goStep(page, "Trình độ & Ưu tiên");
  await cardReady(page);
};
const card = () => `({ thai: (${CARD}).dataset.state, chu: (${CARD}).innerText.replace(/\\s+/g, ' ').trim() })`;
const setKv1 = async (page) => {
  await page.click(`__u.one('[data-testid="override-kv-select"]')`, "ô KV mới");
  await page.click(`__u.all('[role="option"]').find((o) => /^KV1 /.test(o.textContent.trim()))`, "mục KV1");
  await page.type(`__u.one('[data-testid="override-reason-input"]')`, "Đã xem giấy xác nhận cư trú tại xã đặc biệt khó khăn.", "ô lý do ấn định");
  await page.click(`__u.one('[data-testid="override-submit"]')`, "nút Ấn định KV");
  await page.wait(hasToast("Đã ấn định KV thành công"), "câu báo đã ấn định");
  await cardReady(page);
};

async function scenario(browser) {
  const out = docker("exec", "olead-ui-be", "bash", "-c", "cd /tmp/app && python /kit/seed_dot_sau.py --data");
  const seeded = JSON.parse(out.split("\n").find((l) => l.startsWith("JSON:")).slice(5));
  const P = seeded.ho_so;
  const vp = { name: "1440", width: 1440, height: 900, touch: false };
  fs.mkdirSync(path.join(SHOTS, vp.name), { recursive: true });
  const page = await newPage(browser, vp);
  await page.goto("/login");
  await login(page, "ui_quantri");

  await step(page, 1, "thêm phương án hai đợt 33,33 / 66,67 thì lưu được", async () => {
    await openPlans(page);
    await page.click(button("Thêm phương án"), "nút Thêm phương án");
    await page.wait(`!!(${field("code")})`, "hộp thêm phương án");
    await replaceIn(page, field("code"), "HAI_DOT_THU", "ô mã");
    await replaceIn(page, field("name"), "Hai đợt & ưu đãi", "ô tên");
    await replaceIn(page, field("installment_count"), "2", "ô số đợt");
    await page.wait(`!!(${field("schedule.1.percent")})`, "dòng đợt 2");
    await replaceIn(page, field("schedule.0.percent"), "33.33", "tỷ lệ đợt 1");
    await replaceIn(page, field("schedule.1.percent"), "66.67", "tỷ lệ đợt 2");
    await replaceIn(page, field("schedule.1.due_days_offset"), "90", "ngày của đợt 2");
    same(await page.eval(`(${dialog}).innerText.match(/Tổng: [^\\n]*/)?.[0]`), "Tổng: 100%", "tổng phần trăm trên hộp");
    await page.shot("01-truoc-khi-luu");
    await savePlan(page, "Tạo mới");
    const p = await until(() => plan("HAI_DOT_THU"), Boolean);
    check(p, `phương án có trong CSDL${p ? "" : `; máy chủ báo: ${J(await page.eval(toasts))}`}`);
    same([p?.ten, p?.so_dot, percents(p), p?.lich.map((x) => x.due_days_offset)], ["Hai đợt & ưu đãi", 2, [33.33, 66.67], [0, 90]], "nội dung đã lưu");
    await waitClosed(page, "thêm");
    same(await page.eval(planRow("HAI_DOT_THU")), "Hai đợt & ưu đãi", "tên trên bảng");
  });

  await step(page, 2, "phương án đang có khoản thu dùng: đổi tên được, lịch giữ nguyên", async () => {
    await openPlans(page);
    const before = plan("DANG_DUNG_THU");
    await editPlan(page, "Đang dùng (thử)");
    await replaceIn(page, field("name"), "Đang dùng, tên mới", "ô tên");
    await savePlan(page);
    const p = await until(() => plan("DANG_DUNG_THU"), (x) => x.ten !== before.ten);
    check(p.ten === "Đang dùng, tên mới", `tên trong CSDL: ${p.ten}; máy chủ báo: ${J(await page.eval(toasts))}`);
    same([p.so_dot, p.lich], [before.so_dot, before.lich], "số đợt và lịch");
    await waitClosed(page, "sửa");
  });

  await step(page, 3, "phương án đang có khoản thu dùng: đổi lịch thì bị từ chối, nói rõ vì sao", async () => {
    await openPlans(page);
    const before = plan("DANG_DUNG_THU");
    await editPlan(page, before.ten);
    page.induced = true; // máy chủ từ chối 400 là điều đang thử
    await replaceIn(page, field("schedule.0.percent"), "40", "tỷ lệ đợt 1");
    await replaceIn(page, field("schedule.1.percent"), "60", "tỷ lệ đợt 2");
    await savePlan(page);
    await page.wait(hasToast("Không thể thay đổi lịch trả góp của phương án đang được sử dụng"), "câu từ chối", 10000);
    same(plan("DANG_DUNG_THU"), before, "phương án trong CSDL");
    check(await page.eval(`!!(${dialog})`), "hộp sửa còn mở để người dùng sửa lại");
    await page.click(button("Hủy", dialog), "nút Hủy");
  });

  await step(page, 4, "phương án cũ có tỷ lệ lẻ ba chữ số: đổi tên được, lịch giữ nguyên", async () => {
    await openPlans(page);
    const before = plan("LICH_LE_THU");
    await editPlan(page, "Ba đợt lẻ (thử)");
    await replaceIn(page, field("name"), "Ba đợt lẻ, tên mới", "ô tên");
    await savePlan(page);
    const p = await until(() => plan("LICH_LE_THU"), (x) => x.ten !== before.ten);
    check(p.ten === "Ba đợt lẻ, tên mới", `tên trong CSDL: ${p.ten}; máy chủ báo: ${J(await page.eval(toasts))}`);
    same(p.lich, before.lich, "lịch");
    await waitClosed(page, "sửa");
  });

  await step(page, 5, "tên có dấu & sửa hai lần vẫn nguyên một dấu &", async () => {
    await openPlans(page);
    for (const [from, to] of [["Hai đợt & ưu đãi", "Hai đợt & ưu đãi 1"], ["Hai đợt & ưu đãi 1", "Hai đợt & ưu đãi 2"]]) {
      await editPlan(page, from);
      await replaceIn(page, field("name"), to, "ô tên");
      await savePlan(page);
      same((await until(() => plan("HAI_DOT_THU"), (x) => x.ten === to)).ten, to, "tên trong CSDL");
      await waitClosed(page, "sửa");
      await page.wait(`(${planRow("HAI_DOT_THU")}) === ${J(to)}`, `tên ${to} trên bảng`, 10000);
    }
  });

  await step(page, 6, "ấn Enter trong ô tiêu đề ở bước 2 thì chưa lưu gì", async () => {
    await openNewRule(page);
    await page.click(TITLE, "ô tiêu đề");
    await pressEnter(page);
    await notSaved(page);
    check(await page.eval(`!!(${TITLE})`), "vẫn ở bước 2, ô tiêu đề còn đó");
  });

  await step(page, 7, "bấm Thêm nhóm nhân viên thì có thêm nhóm, chưa lưu gì", async () => {
    await openNewRule(page);
    await next(page);
    const groups = `__u.all('*').filter((e) => !e.children.length || e.tagName === 'SPAN').filter((e) => /^Nhóm nhận #\\d+/.test(e.textContent.trim())).length`;
    await page.wait(`!!(__u.one('[data-testid="add-internal-group"]'))`, "nút Thêm nhóm nhân viên");
    same(await page.eval(groups), 1, "số nhóm lúc đầu");
    await page.click(`__u.one('[data-testid="add-internal-group"]')`, "nút Thêm nhóm nhân viên");
    await notSaved(page);
    same(await page.eval(groups), 2, "số nhóm sau khi bấm");
    const inherit = `[...document.querySelectorAll('input[type="radio"]')].filter((r) => r.closest('label')?.textContent.trim() === 'Dùng nội dung từ Bước 2').map((r) => r.checked)`;
    same(await page.eval(inherit), [true, true], "dấu chọn Dùng nội dung từ Bước 2 của từng nhóm");
  });

  await step(page, 15, "bấm Tiếp theo sang bước 4 (chuột, rồi bàn phím) thì chưa lưu gì", async () => {
    await openNewRule(page);
    await next(page);
    const step3 = `!!(__u.one('[data-testid="add-internal-group"]'))`;
    const step4 = `!!(__u.one('[data-testid="submit-rule"]'))`;
    const box = (expr) => page.eval(`(({ x, y, width, height }) => [x, y, width, height].map(Math.round))((${expr}).getBoundingClientRect())`);
    await page.wait(step3, "bước 3");
    await page.eval(`(${button("Tiếp theo")}).scrollIntoView({ block: 'center' })`);
    const before = await box(button("Tiếp theo"));
    await next(page);
    await notSaved(page);
    check(await page.eval(step4), "bấm chuột: đang ở bước 4, có nút Tạo quy tắc");
    console.log(`      (chỗ nút Tiếp theo ${J(before)}; chỗ nút Tạo quy tắc ${J(await box(`__u.one('[data-testid="submit-rule"]')`))})`);
    await page.click(button("Quay lại", "document.querySelector('form')"), "nút Quay lại");
    await page.wait(step3, "bước 3 lần nữa");
    await page.eval(`(${button("Tiếp theo")}).focus()`);
    await pressEnter(page);
    await notSaved(page);
    check(await page.eval(step4), "ấn Enter trên nút: đang ở bước 4, có nút Tạo quy tắc");
  });

  await step(page, 16, "hai nhóm nhận, kéo xuống đáy, bấm đúp Tiếp theo ở bước 3 thì chưa lưu gì", async () => {
    await openNewRule(page);
    await next(page);
    await page.click(`__u.one('[data-testid="add-internal-group"]')`, "nút Thêm nhóm nhân viên");
    const box = (expr) => page.eval(`(({ x, y, width, height }) => [x, y, width, height].map(Math.round))((${expr}).getBoundingClientRect())`);
    await page.eval(`(() => { for (let e = ${button("Tiếp theo")}; e; e = e.parentElement) e.scrollTop = e.scrollHeight; })()`);
    await sleep(600);
    const [x, y, w, h] = await box(button("Tiếp theo"));
    const at = { x: x + w / 2, y: y + h / 2, button: "left" };
    check(await page.eval(`(${button("Tiếp theo")}).contains(document.elementFromPoint(${at.x}, ${at.y}))`), "nút Tiếp theo nằm trong tầm bấm");
    await page.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: at.x, y: at.y });
    for (const clickCount of [1, 2]) {
      for (const type of ["mousePressed", "mouseReleased"]) await page.send("Input.dispatchMouseEvent", { type, ...at, clickCount });
      await sleep(120);
    }
    const save = `__u.one('[data-testid="submit-rule"]')`;
    const after = await page.eval(`!!(${save})`) ? await box(save) : null;
    console.log(`      (chỗ nút Tiếp theo ${J([x, y, w, h])}; chỗ nút Tạo quy tắc sau đó ${J(after)})`);
    await notSaved(page);
    check(await page.eval(`!!(${save})`), "đang ở bước 4, có nút Tạo quy tắc");
    await page.click(save, "nút Tạo quy tắc, bấm một cái");
    same((await until(rules, (r) => r.length > 0)).length, 1, "bấm một cái thì lưu, số quy tắc trong CSDL");
  });

  await step(page, 8, "gạt công tắc ở bước 4 thì màn hình đổi theo, lưu đúng thứ đang hiện", async () => {
    await openNewRule(page);
    await next(page);
    await page.wait(`!!(__u.one('[data-testid="add-internal-group"]'))`, "bước 3");
    await next(page);
    await page.wait(`!!(__u.one('[data-testid="submit-rule"]'))`, "bước 4");
    same(await page.eval(SWITCHES), ["true", "true"], "hai công tắc lúc đầu");
    await page.click(`__u.all('button[role="switch"]').pop()`, "công tắc ở cột bên");
    await sleep(500);
    same(await page.eval(SWITCHES), ["false", "false"], "hai công tắc sau khi gạt");
    check(await page.eval("!!__u.one('p', 'Bản nháp')"), "cột bên đổi chữ thành Bản nháp");
    await page.shot("08-sau-khi-gat");
    await page.click(`__u.one('[data-testid="submit-rule"]')`, "nút Tạo quy tắc");
    const saved = await until(rules, (r) => r.length > 0);
    same(saved.map((r) => r.bat), [false], "quy tắc đã lưu, trạng thái bật");
  });

  await step(page, 9, "sửa quy tắc: bật lại rồi lưu bằng nút ở cột bên", async () => {
    if (!rules().length) throw new Error("bước 8 chưa tạo được quy tắc");
    run(`update notification_rule set enabled = false where event = '${EVENT}'`);
    await page.goto(`/admin/notification-rules/${rules()[0].id}/edit`);
    const last = `__u.all('button[role="switch"]').pop()`;
    await page.wait(`(${last})?.getAttribute('aria-checked') === 'false' && !!(${button("Cập nhật quy tắc")})`, "trang sửa quy tắc");
    await page.click(last, "công tắc ở cột bên");
    await sleep(500);
    same(await page.eval(`(${last}).getAttribute('aria-checked')`), "true", "công tắc sau khi gạt");
    check(await page.eval("!!__u.one('p', 'Đang bật')"), "cột bên đổi chữ thành Đang bật");
    await page.click(button("Cập nhật quy tắc"), "nút Cập nhật quy tắc");
    same((await until(rules, (r) => r[0]?.bat === true)).map((r) => r.bat), [true], "trạng thái đã lưu");
  });

  await step(page, 10, "hồ sơ sơ cấp không khai trình độ: quản lý ấn định được khu vực ngay trên màn hình", async () => {
    await openPriority(page, P.so_cap.id);
    const c = await page.eval(card());
    same(c.thai, "ambiguous", `trạng thái thẻ (${c.chu.slice(0, 90)}…)`);
    await page.shot("10-truoc");
    await page.click(CTA, "nút Chọn KV thủ công");
    await setKv1(page);
    same(savedKv(P.so_cap.id).kv, "KV1", "khu vực trong CSDL");
    const after = await page.eval(card());
    check(after.thai === "override" && /KV1/.test(after.chu) && /0[.,]75/.test(after.chu), `thẻ sau khi ấn định: ${after.thai} — ${after.chu.slice(0, 160)}`);
    await openPriority(page, P.so_cap.id);
    const again = await page.eval(card());
    check(again.thai === "override" && /KV1/.test(again.chu) && /0[.,]75/.test(again.chu), `tải lại trang: ${again.thai} — ${again.chu.slice(0, 160)}`);
  });

  await step(page, 11, "đổi tỉnh (xã trống) rồi sang bước khu vực: thẻ luôn khớp với xã đang có trên biểu mẫu", async () => {
    await openPriority(page, P.doi_xa.id);
    await page.click(CTA, "nút Chọn KV thủ công");
    await setKv1(page);
    same((await page.eval(card())).thai, "override", "thẻ sau khi ấn định");
    const changeProvince = async () => {
      await goStep(page, "Thông tin cá nhân");
      await page.click(`__u.one('button[aria-label="Chọn tỉnh/thành phố — Hộ khẩu thường trú"]')`, "ô tỉnh");
      await page.click(`__u.all('[role="option"]').find((o) => o.textContent.trim() === 'Tỉnh Thử Hai')`, "Tỉnh Thử Hai");
      await sleep(500);
      await goStep(page, "Trình độ & Ưu tiên");
      await sleep(700);
      return page.eval(`!!__u.one('[role="alertdialog"]', 'Thay đổi chưa lưu')`);
    };
    const asked = await changeProvince();
    check(true, `hộp "Thay đổi chưa lưu" ${asked ? "CÓ hiện" : "KHÔNG hiện"}`);
    await page.shot("11-hop-hoi");
    if (asked) {
      await page.click(button("Bỏ thay đổi và tiếp tục"), "Bỏ thay đổi và tiếp tục");
      await cardReady(page);
      const kept = await page.eval(card());
      check(kept.thai === "override" && /KV1/.test(kept.chu), `bỏ thay đổi, xã cũ còn nguyên ⇒ vẫn KV1: ${kept.thai}`);
      await changeProvince();
      await page.click(button("Ở lại và lưu"), "Ở lại và lưu");
      await page.click(`__u.all('button').find((b) => b.textContent.trim() === 'Lưu thay đổi')`, "nút Lưu thay đổi");
      same((await until(() => savedKv(P.doi_xa.id), (x) => !x.xa)).xa, null, "xã trong CSDL sau khi lưu");
      await sleep(1500);
      await goStep(page, "Trình độ & Ưu tiên");
    }
    await cardReady(page);
    const c = await page.eval(card());
    check(c.thai === "ambiguous" && !/KV1 *\(/.test(c.chu), `xã đã trống ⇒ không còn KV1 của xã cũ: ${c.thai} — ${c.chu.slice(0, 200)}`);
  });

  await step(page, 12, "lượt tính khu vực hỏng: thẻ nói thẳng, quản lý vẫn mở được hộp ấn định", async () => {
    page.induced = true;
    page.intercept = 500;
    await page.send("Fetch.enable", { patterns: [{ urlPattern: "*preview-priority-kv*" }] });
    try {
      await openPriority(page, P.tinh_hong.id);
      const c = await page.eval(card());
      same(c.thai, "unavailable", `trạng thái thẻ (${c.chu.slice(0, 90)}…)`);
      await page.click(`__u.one('[data-testid="engine-result-override-disclosure"]')`, "mục Ấn định KV thủ công");
      await page.click(`__u.one('[data-testid="engine-result-override-trigger"]')`, "nút Mở hộp thoại ấn định KV");
      await page.wait(`(${dialog})?.innerText.includes('Cán bộ ấn định KV thủ công')`, "hộp ấn định mở ra", 8000);
      check(true, "hộp ấn định mở ra");
      check(page.intercepted.length > 0, `đã chặn ${page.intercepted.length} lượt tính`);
    } finally {
      page.intercept = null;
      await page.send("Fetch.disable");
    }
  });

  const officer = await newPage(browser, vp);
  await officer.goto("/login");
  await login(officer, "ui_canbo1");
  await step(officer, 13, "cán bộ mở hồ sơ sơ cấp: thấy lời nhắc nhờ quản lý, không có nút ấn định", async () => {
    await openPriority(officer, P.so_cap_2.id);
    const c = await officer.eval(card());
    same(c.thai, "ambiguous", `trạng thái thẻ (${c.chu.slice(0, 90)}…)`);
    check(await officer.eval(`!!__u.one('[data-testid="engine-result-officer-deny-cta"]')`), "có lời nhắc nhờ quản lý");
    check(!(await officer.eval(`!!(${CTA}) || !!__u.one('[data-testid="engine-result-override-disclosure"]')`)), "không có nút ấn định");
  });

  await step(page, 14, "không có lỗi trên trình duyệt ngoài lỗi cố ý gây ra", async () => {
    const real = [...new Set([...page.errors, ...officer.errors].filter((e) => !e.induced).map((e) => e.text))];
    check(!real.length, `${real.length} loại lỗi: ${real.slice(0, 8).join(" ‖ ") || "không"}`);
  });
  await officer.close();
  await page.close();
}

const browser = await launch();
try { await scenario(browser); } finally { await browser.close(); }
fs.writeFileSync(path.join(WORK, "ket-qua-dot-sau.json"), JSON.stringify(results, null, 1));
const failed = results.filter((r) => !r.ok).map((r) => r.id);
const missing = MUST_FAIL.filter((id) => !failed.includes(id));
const extra = failed.filter((id) => !MUST_FAIL.includes(id));
console.log(`\nTỔNG: ${results.length} bước, đạt ${results.length - failed.length}, không đạt ${failed.length}: ${failed.join(", ") || "không"}.`);
if (MUST_FAIL.length) console.log(`ĐỐI CHỨNG: phải hỏng ${MUST_FAIL.join(", ")}; đáng lẽ hỏng mà lại đạt: ${missing.join(", ") || "không"}; hỏng ngoài dự kiến: ${extra.join(", ") || "không"}.`);
process.exit(missing.length || extra.length || !results.length ? 1 : 0);
