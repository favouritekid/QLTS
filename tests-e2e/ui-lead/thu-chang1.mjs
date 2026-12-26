// Bấm thử chặng 1 trên bản dựng thật: số điện thoại, đặt / giữ / dời / huỷ hẹn, từ chối phải có lý do, thẻ nhắc. Mọi câu "đã lưu" hỏi CSDL.
// node --experimental-websocket thu-chang1.mjs <thư mục nháp của ui.sh> [--man=360|1280|820] [--buoc=1,2]
import fs from "node:fs";
import path from "node:path";
import { WORK, ONLY, SHOTS, sleep, docker, sql, maxId, launch, newPage, J, TEXTAREA, resultButton, saveNow, toasts, hasToast, login,
  openLead, closeToasts } from "./khung.mjs";

const STEPS = process.argv.find((a) => a.startsWith("--buoc="))?.slice(7).split(",").map(Number);
const run = (q) => docker("exec", "olead-ui-pg", "psql", "-U", "test", "-d", "qlts_dev", "-tAc", q);
const reseed = () => {
  docker("exec", "olead-ui-rd", "redis-cli", "FLUSHALL");
  const out = docker("exec", "olead-ui-be", "bash", "-c", "cd /tmp/app && python /kit/seed_chang1.py 2>/dev/null");
  return JSON.parse(out.split("\n").find((l) => l.startsWith("JSON:")).slice(5));
};
const VN = (col) => `to_char(${col} at time zone 'Asia/Ho_Chi_Minh', 'HH24:MI DD/MM')`;
const leadRow = (id) => sql(`select ${VN("next_activity_at")} hen, is_overdue tre, consultation_status_id kq from lead where id = ${id}`)[0];
const visits = (id) => sql(`select id, consultation_status_id kq, ${VN("scheduled_at")} gio, loss_reason_code ly_do, notes from consultation where lead_id = ${id} and deleted_at is null order by consultation_date, id`);
// Nhật ký chỉ được ghi thêm nên dòng của màn trước còn nguyên, mà mã lead thì đánh lại từ đầu: chỉ lấy dòng ghi sau khi dựng lại dữ liệu.
const lastAudit = () => Number(sql(`select coalesce(max(id), 0) m from entity_audit_log`)[0].m);
let auditBase = 0;
const audits = (id) => sql(`select reason from entity_audit_log where id > ${auditBase} and entity_type = 'Lead' and entity_id = ${id} and changes ? 'scheduled_at' order by id`).map((r) => r.reason);

const results = [];
let current;
const check = (ok, what) => current.checks.push({ ok: !!ok, what });
const same = (got, want, what) => check(J(got) === J(want), `${what}: ${J(got)}${J(got) === J(want) ? "" : ` (mong ${J(want)})`}`);
async function step(page, id, title, fn) {
  if ((STEPS && !STEPS.includes(id)) || (page.vp.steps && !page.vp.steps.includes(id))) return;
  current = { man: page.vp.name, id, title, checks: [] };
  results.push(current);
  try { await fn(); } catch (e) { current.checks.push({ ok: false, what: `dừng giữa bước: ${e.message}` }); }
  await page.shot(`${String(id).padStart(2, "0")}-cuoi`).catch(() => {});
  current.ok = current.checks.length > 0 && current.checks.every((c) => c.ok);
  console.log(`[${page.vp.name}] bước ${id} ${current.ok ? "ĐẠT" : "KHÔNG ĐẠT"} — ${title}`);
  for (const c of current.checks) console.log(`      ${c.ok ? "ok " : "SAI"} ${c.what}`);
}

const list = async (page) => {
  page.acceptDialog = true;
  await page.goto("/leads");
  await page.wait("document.body.innerText.includes('Trịnh Thử')", "danh sách lead");
};
const saved = async (page, base, what) => { await page.wait(`true`, what); for (let i = 0; i < 100 && maxId() <= base; i++) await sleep(150); await sleep(900); };
// Các dòng "Hẹn HH:mm dd/MM" ở dòng thời gian, kèm: có tô nổi không, có nút Dời / Hủy không.
const PILLS = `__u.all('span').filter((s) => /^Hẹn \\d\\d:\\d\\d \\d\\d\\/\\d\\d$/.test(s.textContent.trim()) && s.children.length === 0).map((s) => ({
  chu: s.textContent.trim(), noi: s.parentElement.className.includes('text-primary'), nut: [...s.parentElement.parentElement.querySelectorAll('button')].map((b) => b.textContent.trim()).join('/') }))`;
const NOTICE = `__u.all('p').find((p) => p.textContent.includes('Đang có hẹn'))`;
const button = (text, root = "document") => `__u.all('button', ${root}).find((b) => b.textContent.trim() === ${J(text)})`;
const dialog = `__u.all('[role="dialog"], [role="alertdialog"]').filter((d) => !d.closest('[data-sonner-toaster]')).pop()`;
// Mỗi số điện thoại (không tính trong bảng) cùng biểu tượng và nút chép của nó phải nằm trên một hàng.
const PHONE_ROWS = `__u.all('a[href^="tel:"]').filter((a) => /^\\d/.test(a.textContent.trim()) && !a.closest('table')).map((a) => { const mid = (e) => { const r = e.getBoundingClientRect(); return r.y + r.height / 2; };
  return [a.textContent.trim(), [...a.parentElement.children].filter(__u.vis).every((e) => Math.abs(mid(e) - mid(a)) <= 2)]; })`;
const phoneLink = (prefix, name, root = "document") => `__u.all('a[href^="tel:"]', ${root}).find((a) => (a.getAttribute('aria-label') || '').startsWith(${J(`${prefix}${name}, `)}))`;

async function scenario(browser, vp) {
  const L = reseed();
  auditBase = lastAudit();
  fs.mkdirSync(path.join(SHOTS, vp.name), { recursive: true });
  const page = await newPage(browser, vp);
  await browser.send("Browser.grantPermissions", { browserContextId: page.contextId, permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"] });
  // Chrome headless mở liên kết tel: xong thì tab không nhận chạm / chuột nữa: tự chặn việc mở ứng dụng ngoài, và ghi lại ỨNG DỤNG có chặn không.
  await page.send("Page.addScriptToEvaluateOnNewDocument", { source: `window.__tel = []; try { localStorage.setItem('leads_table_columns', '{"phone":true}'); } catch {}
    addEventListener('click', (e) => { const a = e.target.closest && e.target.closest('a[href^="tel:"]'); if (!a) return;
      const muc = { href: a.getAttribute('href'), chiChep: false }; e.preventDefault(); e.preventDefault = () => { muc.chiChep = true; }; __tel.push(muc); }, true);` });
  await page.goto("/login");
  await login(page, "ui_canbo1");
  const clip = () => page.eval("navigator.clipboard.readText().catch((e) => 'không đọc được: ' + e.message)");

  await step(page, 1, vp.touch ? "điện thoại: chạm số là gọi, có nút chép cạnh số" : "máy tính: bấm số là chép số liền, không mở trình gọi", async () => {
    await list(page);
    const lead = L.co_hen;
    if (vp.touch) {
      await openLead(page, lead);
      const link = phoneLink("Gọi ", lead.name);
      const info = await page.wait(`(() => { const a = ${link}; if (!a) return false; const r = a.getBoundingClientRect(); const c = a.parentElement.querySelector('button'); const k = c && c.getBoundingClientRect();
        return { chu: a.textContent.trim(), href: a.getAttribute('href'), cao: Math.round(r.height), chepCao: k && Math.round(k.height), chepNhan: c && c.getAttribute('aria-label'), coChu: getComputedStyle(a).fontSize }; })()`, "số điện thoại trong khung");
      same(info.chu, "0900 110 002", "số tách nhóm");
      same(info.href, "tel:0900110002", "liên kết gọi");
      check(info.cao >= 44 && info.chepCao >= 44, `vùng bấm: số ${info.cao}px, nút chép ${info.chepCao}px (mong ≥ 44)`);
      check(parseFloat(info.coChu) >= 16, `cỡ chữ của số ${info.coChu}`);
      await page.click(`(${link}).parentElement.querySelector('button')`, "nút chép cạnh số");
      check(await page.wait(hasToast("Đã chép 0900 110 002"), "báo đã chép", 5000).catch(() => false), "báo «Đã chép 0900 110 002»");
      same(await clip(), "0900110002", "số trong bộ nhớ chép");
      await page.click(link, "chạm vào số");
      await sleep(400);
      same(await page.eval("__tel"), [{ href: "tel:0900110002", chiChep: false }], "chạm vào số thì để máy mở trình gọi");
      check(!!(await page.eval(`!!${phoneLink("Gọi ", lead.name, "document")} && __u.all('a[href="tel:0911223344"]').length > 0`)), "số phụ cũng là liên kết gọi");
      check(!(await page.eval(`document.documentElement.scrollWidth > innerWidth`)), "không tràn ngang");
      same(await page.eval(PHONE_ROWS), [["0900 110 002", true], ["0911 223 344", true]], "mỗi số cùng hàng với nút chép của nó");
      await page.shot("01-khung-hai-so");
    } else {
      const link = phoneLink("Chép số của ", lead.name, "document.querySelector('table')");
      await page.wait(`!!(${link})`, "số điện thoại trong bảng");
      same(await page.eval(`(${link}).textContent.trim()`), "0900 110 002", "số tách nhóm trong bảng");
      await page.click(link, "số trong bảng");
      check(await page.wait(hasToast("Đã chép 0900 110 002"), "báo đã chép", 5000).catch(() => false), "báo «Đã chép 0900 110 002»");
      same(await clip(), "0900110002", "số trong bộ nhớ chép");
      same(await page.eval("__tel"), [{ href: "tel:0900110002", chiChep: true }], "bấm số không mở trình gọi");
      check(!(await page.eval(`__u.all('a[href="/leads/${lead.id}"]').some((a) => a.textContent.trim() === 'Xem')`)), "bấm số không mở lead đó ra");
      await openLead(page, lead);
      const panel = await page.eval(`({ goi: __u.all('a[href^="tel:"]').filter((a) => /^Gọi( ngay)?$/.test(a.textContent.trim())).length,
        so: __u.all('a[href^="tel:"]').filter((a) => !a.closest('table')).map((a) => a.textContent.trim() + ' ' + getComputedStyle(a).fontSize) })`);
      same(panel.goi, 0, "nút gọi trong khung chi tiết trên máy tính");
      check(panel.so.some((s) => s.startsWith("0900 110 002") && parseFloat(s.slice(13)) >= 16) && panel.so.some((s) => s.startsWith("0911 223 344")), `số chính và số phụ trong khung: ${J(panel.so)}`);
      same(await page.eval(PHONE_ROWS), [["0900 110 002", true], ["0911 223 344", true]], "mỗi số cùng hàng với biểu tượng của nó");
      await page.shot("01-khung-hai-so");
    }
    await closeToasts(page);
    await page.goto(`/leads/${lead.id}`);
    await page.wait(`__u.all('a[href^="tel:"]').length > 0`, "số ở trang chi tiết");
    const big = await page.eval(`({ goi: __u.all('a[href^="tel:"]').filter((a) => /^(GỌI NGAY|Gọi)$/i.test(a.innerText.trim())).length, so: __u.all('a[href^="tel:"]').map((a) => a.innerText.trim() + ' ' + getComputedStyle(a).fontSize) })`);
    check(vp.touch ? big.goi > 0 : big.goi === 0, `trang chi tiết: ${big.goi} nút gọi; các số ${J(big.so)}`);
    check(!(await page.eval("document.documentElement.scrollWidth > innerWidth")), "trang chi tiết không tràn ngang");
  });

  /** Trong hộp "Dời lịch hẹn" đang mở: chọn `hour`:30 (giờ chiều) rồi đóng ô chọn giờ. */
  const pickAfternoonHour = async (hour) => {
    await page.click(`__u.all('button', ${dialog}).find((b) => /\\d\\d:\\d\\d/.test(b.textContent) || b.textContent.includes('Chọn giờ'))`, "ô chọn giờ");
    const column = (label, value) => `[...document.querySelectorAll('div')].filter((d) => d.textContent.trim() === ${J(label)} && !d.children.length).map((d) => d.parentElement).filter((c) => __u.vis(c)).flatMap((c) => [...c.querySelectorAll('button')]).find((b) => b.textContent.trim() === ${J(value)})`;
    await page.click(`__u.all('button').find((b) => b.textContent.trim() === 'CH')`, "buổi chiều");
    await page.click(column("Giờ", `0${hour - 12}`), `giờ ${hour}`);
    await page.click(column("Phút", "30"), "phút 30");
    if (vp.touch) await page.click(button("Xong"), "Xong"); else await page.key("Escape", "Escape", 27);
    check(await page.wait(`!!(${dialog})?.innerText.includes('Dời lịch hẹn')`, "hộp Dời lịch hẹn", 4000).catch(() => false), "đóng ô chọn giờ xong, hộp Dời lịch hẹn còn mở");
    await sleep(400);
  };
  /** Người khác huỷ hẹn từ máy của họ: sửa thẳng CSDL nên màn hình này không hay biết gì. */
  const cancelElsewhere = (id) => run(`update consultation set scheduled_at = null where lead_id = ${id}; update lead set next_activity_at = null, is_overdue = false where id = ${id}`);

  let booked;
  await step(page, 2, "đặt hẹn ngày mai, gọi sớm không gặp: hẹn vẫn còn, vẫn dời và huỷ được", async () => {
    await list(page);
    await openLead(page, L.dat_hen);
    let base = maxId();
    await page.type(TEXTAREA, "Khách hẹn mai gọi lại", "ô ghi chú");
    await page.click(`__u.all('button').find((b) => b.textContent.trim().startsWith('Đặt lịch hẹn'))`, "mở phần đặt lịch hẹn");
    await page.click(button("Ngày mai"), "Ngày mai");
    await page.click(resultButton("Hẹn liên hệ lại"), "kết quả Hẹn liên hệ lại");
    await page.click(saveNow, "Lưu ngay");
    await saved(page, base, "lượt đặt hẹn");
    booked = leadRow(L.dat_hen.id).hen;
    const rows = visits(L.dat_hen.id);
    check(rows.length === 2 && booked && rows[1].gio === booked, `lượt mới mang giờ ${rows[1]?.gio}; giờ hẹn của lead ${booked}`);
    await page.wait(`!!(${NOTICE})`, "dòng nhắc đang có hẹn", 8000);
    check((await page.eval(`(${NOTICE}).textContent`)).includes(booked), `dòng nhắc nói đúng giờ: ${await page.eval(`(${NOTICE}).textContent`)}`);
    await page.shot("02-dang-co-hen");
    base = maxId();
    await page.click(resultButton("Không nghe máy"), "kết quả Không nghe máy");
    await page.click(saveNow, "Lưu ngay");
    await saved(page, base, "lượt gọi hụt");
    same(leadRow(L.dat_hen.id).hen, booked, "gọi hụt xong, giờ hẹn của lead giữ nguyên");
    const pills = await page.eval(PILLS);
    check(pills.length === 1 && pills[0].noi && pills[0].nut === "Dời/Hủy" && pills[0].chu === `Hẹn ${booked}`, `dòng thời gian: ${J(pills)}`);
  });

  await step(page, 3, "dời hẹn: đổi đúng giờ, giữ kết quả đã ghi, có dòng trong lịch sử", async () => {
    const before = visits(L.dat_hen.id)[1];
    await page.click(button("Dời"), "nút Dời");
    await page.wait(`(${dialog})?.innerText.includes('Dời lịch hẹn')`, "hộp Dời lịch hẹn");
    const hour = before.gio.startsWith("16") ? 17 : 16;
    await pickAfternoonHour(hour);
    await page.shot("03-hop-doi");
    await page.click(button("Lưu"), "Lưu giờ mới");
    for (let i = 0; i < 60 && visits(L.dat_hen.id)[1].gio === before.gio; i++) await sleep(150);
    const after = visits(L.dat_hen.id)[1];
    same(after.gio, `${hour}:30 ${before.gio.slice(6)}`, "giờ hẹn sau khi dời");
    same([after.kq, after.notes], [before.kq, before.notes], "kết quả và ghi chú của lượt ấy giữ nguyên");
    same(leadRow(L.dat_hen.id).hen, after.gio, "giờ hẹn của lead theo giờ mới");
    same(audits(L.dat_hen.id), [`Dời lịch hẹn (lượt tư vấn #${after.id})`], "lịch sử của lead");
    await page.wait(`(${PILLS}).some((p) => p.chu === ${J(`Hẹn ${after.gio}`)} && p.noi)`, "màn hình tự hiện giờ mới", 8000);
    check((await page.eval(`(${NOTICE})?.textContent || ''`)).includes(after.gio), "dòng nhắc cũng theo giờ mới, không phải tải lại");
    booked = after.gio;
  });

  await step(page, 4, "huỷ hẹn: chỉ bỏ giờ, giữ kết quả; lịch sử hiện giờ hẹn bằng tiếng Việt", async () => {
    const before = visits(L.dat_hen.id)[1];
    await closeToasts(page);
    await page.click(button("Hủy"), "nút Hủy ở dòng hẹn");
    const text = await page.wait(`(${dialog})?.innerText.includes('Hủy lịch hẹn này?') && (${dialog}).innerText`, "hộp hỏi huỷ");
    check(text.includes("Lead sẽ không còn lịch hẹn nào và không ai được nhắc nữa") && text.includes("Kết quả tư vấn"), `câu hỏi: ${text.replace(/\s+/g, " ").slice(0, 200)}`);
    await page.shot("04-hop-huy");
    await page.click(button("Hủy lịch hẹn", dialog), "xác nhận huỷ");
    for (let i = 0; i < 60 && visits(L.dat_hen.id)[1].gio; i++) await sleep(150);
    const after = visits(L.dat_hen.id)[1];
    same([after.gio, after.kq], [null, before.kq], "giờ bị bỏ, kết quả giữ nguyên");
    same(leadRow(L.dat_hen.id).hen, null, "lead không còn giờ hẹn");
    await page.wait(`!(${PILLS}).length && !(${NOTICE})`, "màn hình tự bỏ dòng hẹn", 8000);
    await closeToasts(page);
    await page.goto(`/leads/${L.dat_hen.id}`);
    await page.click(button("Audit Log"), "tab nhật ký");
    const log = await page.wait(`document.body.innerText.includes('Giờ hẹn') && document.body.innerText`, "nhật ký có dòng giờ hẹn", 10000);
    const lines = log.split("\n").filter((l) => /Giờ hẹn|Huỷ lịch hẹn|Dời lịch hẹn|\d\d:\d\d \d\d\/\d\d\/\d{4}/.test(l));
    check(lines.some((l) => l.includes(booked.slice(0, 5))) && !/T\d\d:\d\d:\d\d/.test(lines.join(" ")), `nhật ký: ${lines.slice(0, 8).join(" | ")}`);
    await page.eval(`__u.all('*').find((e) => !e.children.length && e.textContent.includes('Giờ hẹn')).scrollIntoView({ block: 'center' })`);
    await page.shot("04-nhat-ky");
  });

  await step(page, 5, "nói chuyện được mà bấm «Giữ giờ hẹn này»: lượt mới mang đúng giờ cũ", async () => {
    await list(page);
    await openLead(page, L.co_hen);
    const hen = leadRow(L.co_hen.id).hen;
    await page.wait(`!!(${NOTICE})`, "dòng nhắc đang có hẹn");
    const base = maxId();
    await page.click(button("Giữ giờ hẹn này"), "Giữ giờ hẹn này");
    check(!(await page.eval(`!!(${NOTICE})`)) && (await page.eval("document.body.innerText")).includes(`Giữ hẹn ${hen.slice(0, 5)}`), "bấm rồi thì dòng nhắc đổi thành «Giữ hẹn» kèm đúng giờ");
    await page.click(resultButton("Đồng ý tư vấn"), "kết quả Đồng ý tư vấn");
    await page.click(saveNow, "Lưu ngay");
    await saved(page, base, "lượt mới");
    const rows = visits(L.co_hen.id);
    same([rows.length, rows[1]?.kq, rows[1]?.gio, leadRow(L.co_hen.id).hen], [2, "sts06", hen, hen], "lượt mới, giờ của lượt mới, giờ của lead");
    const pills = await page.eval(PILLS);
    same(pills.map((p) => [p.noi, p.nut]), [[true, "Dời/Hủy"], [false, ""]], "chỉ lượt mới được tô nổi và có nút");
  });

  await step(page, 6, "nói chuyện được, không đặt giờ: hẹn cũ hết, không còn nút", async () => {
    await list(page);
    await openLead(page, L.da_noi);
    same(leadRow(L.da_noi.id).hen, null, "lead không còn giờ hẹn");
    const pills = await page.eval(PILLS);
    same(pills.map((p) => [p.noi, p.nut]), [[false, ""]], "dòng hẹn cũ không tô, không nút");
    check(!(await page.eval(`!!(${NOTICE})`)), "không có dòng nhắc");
  });

  await step(page, 7, "huỷ hẹn mới hơn: hẹn cũ đã bị thay không sống lại", async () => {
    await list(page);
    await openLead(page, L.hen_chong);
    const rows = visits(L.hen_chong.id);
    same(leadRow(L.hen_chong.id).hen, rows[1].gio, "đang tính theo hẹn mới hơn");
    await page.click(button("Hủy"), "nút Hủy");
    await page.click(button("Hủy lịch hẹn", dialog), "xác nhận huỷ");
    for (let i = 0; i < 60 && visits(L.hen_chong.id)[1].gio; i++) await sleep(150);
    same([visits(L.hen_chong.id).map((r) => r.gio), leadRow(L.hen_chong.id).hen], [[null, null], null], "cả hai giờ và giờ của lead");
    same(audits(L.hen_chong.id).map((r) => r.replace(/ \(.*/, "")).sort(), ["Bỏ lịch hẹn cũ khi huỷ lịch hẹn mới hơn", "Huỷ lịch hẹn"], "lịch sử ghi đủ hai việc");
  });

  await step(page, 13, "vừa xem nhật ký, sang danh sách huỷ hẹn, mở lại trong 30 giây: nhật ký có ngay dòng mới", async () => {
    const count = `(document.body.innerText.match(/Huỷ lịch hẹn \\(lượt/g) || []).length`;
    // Đi bằng liên kết trong trang: tải lại trang là mất bản nhật ký đang nhớ, bước này hết ý nghĩa.
    const openLog = async () => {
      await page.click(`__u.all('a[href="/leads/${L.co_hen.id}"]').find((a) => a.textContent.trim() === 'Xem')`, "nút Xem");
      await page.wait(`location.pathname === '/leads/${L.co_hen.id}' && !!(${button("Audit Log")})`, "trang chi tiết lead");
      await page.click(button("Audit Log"), "tab nhật ký");
      return Date.now();
    };
    await closeToasts(page);
    await list(page);
    await openLead(page, L.co_hen);
    await openLog();
    await page.wait(`/Chưa có lịch sử thay đổi|Tổng cộng \\d+ thay đổi/.test(document.body.innerText)`, "nhật ký lần đầu", 10000);
    const seenAt = Date.now();
    const before = await page.eval(count);
    await page.eval("history.back()");
    await page.wait(`location.pathname === '/leads' && document.body.innerText.includes('Trịnh Thử')`, "về danh sách lead");
    await openLead(page, L.co_hen);
    await page.click(button("Hủy"), "nút Hủy");
    await page.click(button("Hủy lịch hẹn", dialog), "xác nhận huỷ");
    for (let i = 0; i < 60 && leadRow(L.co_hen.id).hen; i++) await sleep(150);
    same(leadRow(L.co_hen.id).hen, null, "lead không còn giờ hẹn");
    await closeToasts(page);
    const openedAt = await openLog();
    const shown = await page.wait(`${count} === ${before + 1}`, "dòng mới trong nhật ký", 6000).catch(() => false);
    check(openedAt - seenAt < 30000, `mở lại sau ${Math.round((openedAt - seenAt) / 1000)} giây (quá 30 giây thì bản cũ tự hết hạn, bước này không nói lên gì)`);
    check(shown, `số dòng «Huỷ lịch hẹn» trên màn: trước ${before}, sau ${await page.eval(count)}`);
  });

  await step(page, 14, "chọn giữ hẹn mà người khác vừa huỷ: máy báo, chữ còn nguyên, bỏ giữ thì lưu được", async () => {
    const { id } = L.giu_bi_huy;
    await list(page);
    await openLead(page, L.giu_bi_huy);
    await page.type(TEXTAREA, "Khách hỏi học phí", "ô ghi chú");
    await page.click(button("Giữ giờ hẹn này"), "Giữ giờ hẹn này");
    cancelElsewhere(id);
    const base = maxId();
    page.induced = true;
    await page.click(resultButton("Đồng ý tư vấn"), "kết quả Đồng ý tư vấn");
    await page.click(saveNow, "Lưu ngay");
    await page.wait(`__u.all('[role="status"]').some((e) => e.textContent.includes('Hẹn bạn chọn giữ vừa bị huỷ'))`, "dòng báo hẹn vừa bị huỷ", 8000);
    same([maxId(), leadRow(id).hen], [base, null], "máy chủ không ghi lượt nào, không đặt lại hẹn");
    same(await page.eval(`(${TEXTAREA}).value`), "Khách hỏi học phí", "chữ đang ghi còn nguyên");
    check(await page.eval(hasToast("Giờ hẹn bạn chọn giữ vừa được dời hoặc huỷ")), `câu báo: ${J(await page.eval(toasts))}`);
    await page.shot("14-hen-vua-bi-huy");
    page.induced = false;
    await closeToasts(page);
    await page.click(button("Không giữ hẹn"), "Không giữ hẹn");
    await page.click(saveNow, "Lưu ngay");
    await saved(page, base, "lượt mới");
    const rows = visits(id);
    same([rows.length, rows[1]?.kq, rows[1]?.gio, rows[1]?.notes, leadRow(id).hen], [2, "sts06", null, "Khách hỏi học phí", null], "lượt mới, không kèm hẹn");
  });

  await step(page, 15, "đang mở ô Dời mà người khác vừa huỷ: máy báo màn hình đã cũ, không đặt lại hẹn", async () => {
    const { id } = L.doi_bi_huy;
    await closeToasts(page);
    await list(page);
    await openLead(page, L.doi_bi_huy);
    await page.click(button("Dời"), "nút Dời");
    await page.wait(`(${dialog})?.innerText.includes('Dời lịch hẹn')`, "hộp Dời lịch hẹn");
    await pickAfternoonHour(16);
    cancelElsewhere(id);
    page.induced = true;
    await page.click(button("Lưu"), "Lưu giờ mới");
    await page.wait(hasToast("Chưa lưu vì lịch hẹn trên màn hình đã cũ"), "câu báo màn hình đã cũ", 8000);
    await page.shot("15-doi-hen-da-huy");
    same([visits(id).map((r) => r.gio), leadRow(id).hen, audits(id)], [[null], null, []], "hẹn đã huỷ vẫn là đã huỷ");
    page.induced = false;
    await closeToasts(page);
    await page.key("Escape", "Escape", 27);
    await page.wait(`!(${dialog})?.innerText.includes('Dời lịch hẹn') && !(${PILLS}).length`, "đóng hộp ra thì dòng thời gian đã là bản mới", 8000);
    check(true, "đóng hộp ra, dòng thời gian không còn hẹn cũ, không phải tải lại trang");
  });

  await step(page, 8, "«Từ chối tư vấn» phải có lý do; chạm nhầm thì hoàn tác được", async () => {
    await list(page);
    await openLead(page, L.tu_choi);
    const base = maxId();
    const bar = `__u.all('span').find((s) => /(Chưa lưu|Sẽ lưu).*Từ chối tư vấn/.test(s.textContent))`;
    await page.click(resultButton("Từ chối tư vấn"), "kết quả Từ chối tư vấn");
    same(await page.wait(`(${bar})?.textContent.replace(/\\s+/g, ' ').trim()`, "thanh lưu"), "Chưa lưu: Từ chối tư vấn. Chọn lý do để lưu.", "thanh lưu nói thiếu gì");
    same(await page.eval(`[!!(${saveNow}), !!(${button("Hoàn tác")})]`), [false, true], "có nút Lưu ngay, Hoàn tác");
    await page.shot("08-thieu-ly-do");
    await page.click(button("Hoàn tác"), "Hoàn tác");
    check(await page.wait(`!(${bar})`, "thanh lưu đóng", 4000).catch(() => false), "hoàn tác xong thì thanh lưu mất");
    await page.click(resultButton("Từ chối tư vấn"), "kết quả Từ chối tư vấn lần hai");
    await sleep(7000);
    same(maxId(), base, "đợi 7 giây, chưa có lý do thì không lưu gì (mã lượt lớn nhất)");
    await page.click(`__u.one('button[aria-label^="Học phí:"]')`, "lý do Học phí");
    await page.click(saveNow, "Lưu ngay");
    await saved(page, base, "lượt từ chối");
    const last = visits(L.tu_choi.id).pop();
    same([last.kq, last.ly_do], ["sts04", "PRICE_HIGH"], "lượt đã lưu kèm lý do");
  });

  await step(page, 9, "lượt từ chối cũ thiếu lý do: sửa ghi chú vẫn được", async () => {
    await list(page);
    await openLead(page, L.tu_choi_cu);
    const row = visits(L.tu_choi_cu.id)[0];
    const menu = `__u.all('button[aria-haspopup="menu"]').filter((b) => b.closest('.group') && b.querySelector('svg.lucide-ellipsis-vertical, svg.lucide-more-vertical')).pop()`;
    if (!vp.touch) await page.eval(`document.querySelectorAll('.group button').forEach((b) => { b.style.opacity = 1; })`);
    await page.click(menu, "nút ba chấm của lượt");
    await page.click(`__u.all('[role="menuitem"]').find((e) => e.textContent.trim() === 'Sửa')`, "Sửa");
    const note = `__u.all('textarea', ${dialog})[0]`;
    await page.wait(`!!(${note})`, "ô ghi chú trong hộp sửa");
    await page.type(note, " thêm một câu", "ô ghi chú trong hộp sửa");
    await page.click(`__u.all('button', ${dialog}).find((b) => /^(Cập nhật|Lưu)/i.test(b.textContent.trim()))`, "nút lưu trong hộp sửa");
    for (let i = 0; i < 40 && visits(L.tu_choi_cu.id)[0].notes === row.notes; i++) await sleep(150);
    const after = visits(L.tu_choi_cu.id)[0];
    check(after.notes !== row.notes && after.notes.includes("thêm một câu"), `ghi chú: ${after.notes}`);
    same([after.kq, after.ly_do], ["sts04", null], "kết quả và lý do giữ nguyên");
  });

  await step(page, 10, vp.touch ? "thẻ nhắc: bấm gọi thì thẻ ẩn đi" : "thẻ nhắc: bấm số chỉ chép, thẻ đứng yên", async () => {
    await closeToasts(page);
    run(`update consultation set scheduled_at = now() + interval '25 seconds' where lead_id = ${L.sap_toi.id}; update lead set next_activity_at = now() + interval '25 seconds' where id = ${L.sap_toi.id}`);
    docker("exec", "olead-ui-rd", "redis-cli", "-n", "1", "FLUSHDB");
    await page.goto("/login").catch(() => {});
    if (await page.eval("location.pathname.startsWith('/login')")) await login(page, "ui_canbo1");
    await page.goto("/leads");
    const card = `__u.all('[role="alertdialog"][aria-label="Nhắc gọi lại"]')[0]`;
    await page.wait(`(${card})?.innerText.includes(${J(L.sap_toi.name)})`, "thẻ nhắc bật lên", 60000);
    await page.shot("10-the-nhac");
    const info = await page.eval(`(() => { const c = ${card}; const a = c.querySelector('a'); const h = [...c.querySelectorAll('button')].find((b) => b.textContent.includes('Hoãn')); return { nhan: a.getAttribute('aria-label'), chu: a.textContent.trim(), cao: [a, h].map((e) => Math.round(e.getBoundingClientRect().height)) }; })()`);
    same([info.nhan, info.chu], vp.touch ? [`Gọi ${L.sap_toi.name}, 0900 110 007`, "Gọi 0900 110 007"] : [`Chép số của ${L.sap_toi.name}, 0900 110 007`, "Chép 0900 110 007"], "nhãn và chữ của nút");
    check(info.cao[0] === info.cao[1] && (!vp.touch || info.cao[0] >= 44), `hai nút cao bằng nhau: ${J(info.cao)}`);
    await page.click(`(${card}).querySelector('a')`, "nút gọi / chép trên thẻ");
    await sleep(1500);
    same(await page.eval(`!!(${card})`), !vp.touch, "thẻ còn hiện sau khi bấm");
    if (!vp.touch) same(await clip(), "0900110007", "số trong bộ nhớ chép");
  });

  await step(page, 11, "các màn khác có in số: danh sách, Kanban, việc ưu tiên không vỡ khuôn", async () => {
    for (const [ten, duong, cho] of [["danh-sach", "/leads", "Trịnh Thử"], ["kanban", "/leads/pipeline", "Trịnh Thử"], ["viec-uu-tien", "/dashboard/officer", null]]) {
      await page.goto(duong);
      await page.wait(cho ? `document.body.innerText.includes(${J(cho)})` : `__u.all('a[href^="tel:"]').length > 0`, `nội dung ${duong}`).catch((e) => check(false, e.message));
      await sleep(1500);
      await closeToasts(page);
      const so = await page.eval(`({ tran: document.documentElement.scrollWidth - innerWidth, rong: innerWidth,
        so: __u.all('a[href^="tel:"]').filter((a) => /\\d/.test(a.textContent)).map((a) => { const r = a.getBoundingClientRect(); return { chu: a.textContent.trim(), cao: Math.round(r.height), phai: Math.round(r.right) }; }),
        tho: (document.body.innerText.match(/0900\\d{6}/g) || []).length })`);
      check(so.tran <= 0, `${duong}: thừa ngang ${so.tran}px`);
      check(so.tho === 0 && so.so.every((s) => /^\d{4} \d{3} \d{3}$/.test(s.chu)), `${duong}: ${so.so.length} số, ${so.tho} số in liền; mẫu ${J(so.so.slice(0, 2))}`);
      // Danh sách lead trên điện thoại và máy tính bảng là thẻ, cố ý không in số; mọi màn khác phải có số, nếu không thì phép kiểm này không kiểm gì.
      if (!(vp.touch && duong === "/leads")) check(so.so.length > 0, `${duong}: có số để kiểm`);
      if (vp.touch && so.so.length) check(so.so.every((s) => s.cao >= 44), `${duong}: vùng chạm của số ≥ 44px`);
      await page.eval(`__u.all('a[href^="tel:"]')[0]?.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' })`);
      await sleep(400);
      await page.shot(`11-${ten}`);
    }
  });

  await step(page, 12, "không có lỗi trên trình duyệt", async () => {
    const real = [...new Set(page.errors.filter((e) => !e.induced).map((e) => e.text))];
    check(!real.length, `${real.length} loại lỗi: ${real.slice(0, 6).join(" ‖ ") || "không"}`);
  });
  await page.close();
}

const browser = await launch();
try {
  for (const vp of [{ name: "360", width: 360, height: 740, touch: true }, { name: "1280", width: 1280, height: 800, touch: false },
    { name: "820", width: 820, height: 1180, touch: true, steps: [11, 12] }]) {
    if (ONLY && ONLY !== vp.name) continue;
    await scenario(browser, vp);
  }
} finally {
  await browser.close();
}
fs.writeFileSync(path.join(WORK, "ket-qua-chang1.json"), JSON.stringify(results, null, 1));
const failed = results.filter((r) => !r.ok);
console.log(`\nTỔNG: ${results.length - failed.length}/${results.length} bước ĐẠT. KHÔNG ĐẠT: ${failed.map((r) => `${r.man}/bước ${r.id}`).join(", ") || "không"}. Ảnh: ${SHOTS}`);
process.exit(failed.length ? 1 : 0);
