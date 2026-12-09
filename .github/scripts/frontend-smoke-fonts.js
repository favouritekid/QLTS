/**
 * Smoke PHÔNG CHỮ TỰ LƯU trên ảnh production đang chạy (frontend-image-smoke.yml, sau R0–R4).
 *
 * Gói 08-12-2026 bỏ next/font/google: tệp phông nằm ở frontend/src/fonts/, fonts.css trỏ tới chúng, layout.tsx tải
 * trước 3 tệp bằng `preload()` của react-dom với URL lấy từ `new URL(…, import.meta.url)`. Ca vitest
 * `src/app/fonts.guard.test.ts` khoá MÃ NGUỒN; script này đo HÀNH VI của bản build webpack thật bằng request thật:
 *
 *   F0 GET /login, không cookie ⇒ curl-tương-đương trọn vẹn + 200.
 *   F1 Lời tải trước phông: ĐÚNG 3, đủ 3 địa chỉ khác nhau, mỗi lời có `crossorigin`, trỏ /_next/static/media/<tệp>.woff2.
 *      Đọc CẢ HAI nơi React có thể đặt: header `Link` của phản hồi (React đưa lời tải trước phông vào header khi còn chỗ
 *      — `onHeaders` + `maxHeadersLength` mà Next truyền cho Fizz) và thẻ `<link rel="preload" as="font">` trong HTML.
 *   F2 Mỗi URL tải trước: GET 200, content-type font/woff2, 4 byte đầu "wOF2".
 *   F3 CSS mà trang nạp (/_next/static/…css, đọc từ HTML): mỗi tệp GET 200; tập `url(…woff2)` trong CSS có ĐÚNG
 *      SO_TEP_PHONG địa chỉ khác nhau (Inter 7 + Plus Jakarta Sans 4 — thêm next/font/google trở lại sẽ làm số này tăng).
 *   F4 Mỗi URL tải trước NẰM TRONG tập url() của CSS — cùng một tệp, trình duyệt không tải hai lần.
 *   F5 Mỗi url(…woff2) trong CSS: GET 200, content-type font/woff2, 4 byte đầu "wOF2".
 *
 * CLI: node frontend-smoke-fonts.js <base-url> <out-dir>
 * FRONTEND_SMOKE_MAX_TIME (giây, mặc định 60) = thời hạn mỗi request.
 * Kết quả ghi vào <out-dir>/ket-qua-phong.txt (cũng in ra stdout).
 * Thoát: 0 đạt cả F0–F5 · 1 một phép đo hỏng (kể cả ngoại lệ bất ngờ) · 2 tham số sai / không ghi được tệp kết quả.
 */

'use strict';

const fs = require('fs');
const path = require('path');

const [BASE, OUT] = process.argv.slice(2);
const MAX_TIME = process.env.FRONTEND_SMOKE_MAX_TIME || '60';
const SO_TAI_TRUOC = 3;
const SO_TEP_PHONG = 11;
const DUONG_PHONG = /^\/_next\/static\/media\/[^/?#]+\.woff2$/;

if (!BASE || !OUT) {
  console.error('Usage: node frontend-smoke-fonts.js <base-url> <out-dir>');
  process.exit(2);
}
if (!/^[1-9][0-9]*$/.test(MAX_TIME)) {
  console.error(`FRONTEND_SMOKE_MAX_TIME phải là số nguyên dương, nhận '${MAX_TIME}'`);
  process.exit(2);
}
let KQ;
try {
  fs.mkdirSync(OUT, { recursive: true });
  KQ = path.join(OUT, 'ket-qua-phong.txt');
  fs.writeFileSync(KQ, '');
} catch (e) {
  console.error(`không ghi được thư mục kết quả ${OUT}: ${e.message}`);
  process.exit(2);
}

let hong = 0;
function ghi(s) {
  console.log(s);
  fs.appendFileSync(KQ, s + '\n');
}
const dat = (s) => ghi(`ĐẠT  ${s}`);
const truot = (s) => {
  ghi(`HỎNG ${s}`);
  hong = 1;
};

/** GET trọn vẹn (đọc hết thân) — lỗi truyền tải / hết hạn ⇒ ném, không bao giờ thành "thân rỗng". */
async function lay(url) {
  const res = await fetch(url, { redirect: 'manual', signal: AbortSignal.timeout(Number(MAX_TIME) * 1000) });
  const than = Buffer.from(await res.arrayBuffer());
  return { status: res.status, headers: res.headers, than };
}

function docThuocTinh(the) {
  const tt = new Map();
  const re = /([^\s=/<>"']+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;
  let m;
  const than = the.replace(/^<link\b/i, '').replace(/\/?>$/, '');
  while ((m = re.exec(than))) tt.set(m[1].toLowerCase(), m[2] ?? m[3] ?? m[4] ?? '');
  return tt;
}

function giaiHtml(s) {
  return s.replace(/&amp;/g, '&').replace(/&quot;/g, '"').replace(/&#x27;|&#39;/g, "'");
}

/** Lời tải trước phông trong header Link: `</a.woff2>; rel=preload; as="font"; crossorigin=""; type="font/woff2", …`. */
function taiTruocTuHeader(link) {
  const ra = [];
  const re = /<([^>]*)>([^<]*)/g;
  let m;
  while ((m = re.exec(link || ''))) {
    const tt = new Map();
    for (const phan of m[2].split(';')) {
      const p = phan.trim().replace(/,\s*$/, '');
      if (!p) continue;
      const i = p.indexOf('=');
      const k = (i < 0 ? p : p.slice(0, i)).trim().toLowerCase();
      const v = i < 0 ? '' : p.slice(i + 1).trim().replace(/^"(.*)"$/, '$1');
      tt.set(k, v);
    }
    const rel = (tt.get('rel') || '').toLowerCase().split(/\s+/);
    if (rel.includes('preload') && (tt.get('as') || '').toLowerCase() === 'font') {
      ra.push({ noi: 'header Link', href: m[1], crossorigin: tt.has('crossorigin') });
    }
  }
  return ra;
}

function taiTruocTuHtml(html) {
  const ra = [];
  for (const m of html.matchAll(/<link\b[^>]*>/gi)) {
    const tt = docThuocTinh(m[0]);
    const rel = (tt.get('rel') || '').toLowerCase().split(/\s+/);
    if (rel.includes('preload') && (tt.get('as') || '').toLowerCase() === 'font') {
      ra.push({ noi: 'thẻ <link>', href: giaiHtml(tt.get('href') || ''), crossorigin: tt.has('crossorigin') });
    }
  }
  return ra;
}

/** Đường (pathname) của một địa chỉ, giải theo `goc`. */
function duong(u, goc) {
  return new URL(u, goc).pathname;
}

/** Kiểm một tệp phông bằng request thật: 200 + font/woff2 + chữ ký wOF2. Trả chuỗi lỗi hoặc null. */
async function kiemTepPhong(p) {
  const r = await lay(new URL(p, BASE).href);
  const ct = r.headers.get('content-type') || '';
  const chuKy = r.than.subarray(0, 4).toString('latin1');
  if (r.status !== 200 || !/^font\/woff2\b/i.test(ct) || chuKy !== 'wOF2') {
    return `${p}: http=${r.status} content-type='${ct}' 4 byte đầu='${chuKy}' (phải 200, font/woff2, wOF2)`;
  }
  return null;
}

async function main() {
  // F0
  const trang = await lay(new URL('/login', BASE).href);
  const html = trang.than.toString('utf8');
  if (trang.status !== 200) {
    truot(`F0 /login: http=${trang.status} (phải 200) — không đo tiếp được`);
    return;
  }
  dat(`F0 /login: http=200, ${trang.than.length} byte`);

  // F1
  const taiTruoc = [...taiTruocTuHeader(trang.headers.get('link')), ...taiTruocTuHtml(html)];
  const duongTaiTruoc = taiTruoc.map((t) => duong(t.href, BASE));
  const khacNhau = new Set(duongTaiTruoc);
  for (const t of taiTruoc) ghi(`     tải trước (${t.noi}): ${t.href} crossorigin=${t.crossorigin ? 'có' : 'THIẾU'}`);
  const saiDuong = duongTaiTruoc.filter((p) => !DUONG_PHONG.test(p));
  const thieuCors = taiTruoc.filter((t) => !t.crossorigin);
  if (taiTruoc.length === SO_TAI_TRUOC && khacNhau.size === SO_TAI_TRUOC && !saiDuong.length && !thieuCors.length) {
    dat(`F1 tải trước phông: ${taiTruoc.length} lời, ${khacNhau.size} địa chỉ khác nhau, đều có crossorigin, đều /_next/static/media/*.woff2`);
  } else {
    truot(
      `F1 tải trước phông: ${taiTruoc.length} lời / ${khacNhau.size} địa chỉ khác nhau (phải ${SO_TAI_TRUOC}/${SO_TAI_TRUOC}), ` +
        `sai đường ${saiDuong.length}, thiếu crossorigin ${thieuCors.length}`,
    );
  }

  // F2
  const loiTaiTruoc = [];
  for (const p of khacNhau) {
    const loi = await kiemTepPhong(p);
    if (loi) loiTaiTruoc.push(loi);
  }
  if (khacNhau.size > 0 && !loiTaiTruoc.length) dat(`F2 ${khacNhau.size} tệp tải trước: đều 200, font/woff2, wOF2`);
  else truot(`F2 tệp tải trước (${khacNhau.size} tệp): ${loiTaiTruoc.join(' | ') || 'không có tệp nào để đo'}`);

  // F3
  const cssDuong = new Set();
  for (const m of html.matchAll(/\/_next\/static\/[^"'\s\\<>()]+?\.css(?=[?"'\s\\<>)]|$)/g)) cssDuong.add(m[0]);
  for (const m of (trang.headers.get('link') || '').matchAll(/<([^>]*\.css)>/g)) cssDuong.add(duong(m[1], BASE));
  const urlPhongCss = new Set();
  const loiCss = [];
  for (const p of cssDuong) {
    const r = await lay(new URL(p, BASE).href);
    if (r.status !== 200) {
      loiCss.push(`${p}: http=${r.status}`);
      continue;
    }
    const cssUrl = new URL(p, BASE).href;
    for (const u of r.than.toString('utf8').matchAll(/url\(\s*(['"]?)([^'")]+)\1\s*\)/g)) {
      const dich = u[2].trim();
      if (/\.woff2(?:[?#].*)?$/i.test(dich)) urlPhongCss.add(duong(dich, cssUrl));
    }
  }
  ghi(`     CSS trang nạp: ${cssDuong.size} tệp; url(…woff2) khác nhau trong CSS: ${urlPhongCss.size}`);
  for (const u of [...urlPhongCss].sort()) ghi(`     css → ${u}`);
  if (cssDuong.size > 0 && !loiCss.length && urlPhongCss.size === SO_TEP_PHONG) {
    dat(`F3 CSS: ${cssDuong.size} tệp đều 200; ${urlPhongCss.size} url(…woff2) khác nhau (phải ${SO_TEP_PHONG})`);
  } else {
    truot(
      `F3 CSS: ${cssDuong.size} tệp (phải > 0), lỗi tải ${loiCss.length} [${loiCss.join(' | ')}], ` +
        `${urlPhongCss.size} url(…woff2) khác nhau (phải ${SO_TEP_PHONG})`,
    );
  }

  // F4
  const ngoaiCss = [...khacNhau].filter((p) => !urlPhongCss.has(p));
  if (khacNhau.size > 0 && !ngoaiCss.length) dat(`F4 cả ${khacNhau.size} tệp tải trước đều là tệp CSS trỏ tới (không tải hai lần)`);
  else truot(`F4 tệp tải trước KHÔNG có trong url() của CSS: ${ngoaiCss.join(', ') || '(không có lời tải trước nào)'}`);

  // F5
  const loiPhong = [];
  for (const p of urlPhongCss) {
    if (!DUONG_PHONG.test(p)) {
      loiPhong.push(`${p}: không nằm dưới /_next/static/media/`);
      continue;
    }
    const loi = await kiemTepPhong(p);
    if (loi) loiPhong.push(loi);
  }
  if (urlPhongCss.size > 0 && !loiPhong.length) dat(`F5 ${urlPhongCss.size} tệp phông CSS trỏ tới: đều 200, font/woff2, wOF2`);
  else truot(`F5 tệp phông trong CSS (${urlPhongCss.size}): ${loiPhong.join(' | ') || 'không có tệp nào để đo'}`);
}

main().then(
  () => process.exit(hong),
  (e) => {
    try {
      truot(`ngoại lệ: ${(e && e.stack) || e}`);
    } catch (_) {
      console.error(e);
    }
    process.exit(1);
  },
);
