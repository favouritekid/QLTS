// chay.cjs <tệp khai bản phá> [mảnh/tổng] — kiểm ngược giao diện bằng vitest thật. Chạy TRONG container của fe-pha.sh, ở /w
// (bản chép của mã), nên phá thoải mái. Mỗi bản: ghi mã đã phá, chạy đúng tệp ca đã khai, đòi MỌI ca đã khai phải đỏ, trả mã về.
const fs = require("fs");
const { spawnSync } = require("child_process");
const { BAN, NGUYEN_BAN } = require(process.argv[2]);

function chay(tep, loc) {
  fs.rmSync("/tmp/kq.json", { force: true });
  const kq = spawnSync(
    "npx",
    ["vitest", "run", ...tep, ...(loc ? ["-t", loc] : []), "--reporter=json", "--outputFile=/tmp/kq.json"],
    { encoding: "utf8", timeout: 240000 }
  );
  if (!fs.existsSync("/tmp/kq.json")) return { do: [], xanh: 0, hong: (kq.stdout + kq.stderr).slice(-1500) };
  const { testResults } = JSON.parse(fs.readFileSync("/tmp/kq.json", "utf8"));
  const ca = testResults.flatMap((t) => t.assertionResults);
  return {
    do: ca.filter((c) => c.status === "failed").map((c) => ({ ten: c.fullName, vi: (c.failureMessages[0] || "").split("\n")[0] })),
    xanh: ca.filter((c) => c.status === "passed").length,
    hong: testResults.filter((t) => t.status === "failed" && !t.assertionResults.length).map((t) => t.message).join("\n"),
  };
}

let loi = 0;
const goc = chay(NGUYEN_BAN);
console.log(`### NGUYÊN BẢN · xanh ${goc.xanh} · đỏ ${goc.do.length}${goc.hong ? " · HỎNG " + goc.hong : ""}`);
goc.do.forEach((c) => console.log(`   ${c.ten} · ${c.vi}`));
if (goc.do.length || goc.hong || !goc.xanh) loi += 1;
for (const { ten, tep, cap, ca, loc, phaiDo } of BAN) {
  const cu = fs.readFileSync(tep, "utf8");
  let moi = cu;
  for (const [a, b] of cap) {
    if (moi.split(a).length !== 2) throw new Error(`${ten}: khớp ${moi.split(a).length - 1} lần: ${a.slice(0, 80)}`);
    moi = moi.replace(a, () => b);
  }
  let kq;
  try {
    fs.writeFileSync(tep, moi);
    kq = chay([].concat(ca), loc);
  } finally {
    fs.writeFileSync(tep, cu);
  }
  const thieu = phaiDo.filter((p) => !kq.do.some((c) => c.ten.includes(p)));
  if (thieu.length || kq.hong) loi += 1;
  console.log(`### ${ten} · ${thieu.length || kq.hong ? "HỎNG" : "ĐỎ ĐÚNG CHỖ"} · đỏ ${kq.do.length} · xanh ${kq.xanh}`);
  kq.do.forEach((c) => console.log(`   ${phaiDo.some((p) => c.ten.includes(p)) ? "  " : "+ "}${c.ten} · ${c.vi.slice(0, 170)}`));
  if (kq.hong) console.log("   " + kq.hong.slice(0, 700));
  thieu.forEach((p) => console.log(`   KHÔNG ĐỎ: ${p}`));
}
console.log(`XONG · ${BAN.length} bản phá · hỏng ${loi}`);
process.exit(loi ? 1 : 0);
