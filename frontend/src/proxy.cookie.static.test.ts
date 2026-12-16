/**
 * U10 (việc 1, lượt 1) — khoá TĨNH phụ cho bất biến I1: lớp đầu web KHÔNG ghi cookie.
 *
 * Ca hành vi ở `proxy.session-check.test.ts` (U1) chỉ phủ những nhánh nó gọi tới. Khoá này canh cả những nhánh chưa ai viết ca:
 *  - `proxy.ts` không chứa lời gọi xoá / đặt cookie, cũng không nhắc tới header ghi cookie (kể cả trong chú thích — chép phản
 *    hồi máy chủ sang thì luôn phải gọi tên header ấy);
 *  - toàn bộ mã ứng dụng dưới `frontend/src` (trừ tệp test và trợ giúp test) không gán `document.cookie`, không gọi
 *    `cookies().set` / `cookies().delete` của Next.
 *
 * Giới hạn đã biết: bộ dò theo văn bản; `const c = await cookies(); c.set(…)` (qua biến trung gian) KHÔNG bị bắt. Lối ghi
 * cookie phía máy chủ Next hiện là 0 [đo bằng grep lúc viết], nên bộ dò hẹp vẫn khoá được trạng thái hôm nay.
 */
import fs from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

const SRC = path.resolve(__dirname); // frontend/src

function docTep(rel: string): string {
  return fs.readFileSync(path.join(SRC, rel), "utf8");
}

/** Mọi tệp mã ứng dụng dưới `src` — bỏ tệp test (`*.test.*`, `*.spec.*`) và thư mục trợ giúp test `src/test`. */
function moiTepUngDung(): string[] {
  const out: string[] = [];
  const di = (d: string) => {
    for (const e of fs.readdirSync(path.join(SRC, d), { withFileTypes: true })) {
      const p = d === "" ? e.name : `${d}/${e.name}`;
      if (e.isDirectory()) {
        if (p === "test") continue;
        di(p);
      } else if (/\.[cm]?[jt]sx?$/.test(e.name) && !/\.(test|spec)\.[cm]?[jt]sx?$/.test(e.name)) {
        out.push(p);
      }
    }
  };
  di("");
  return out.sort();
}

describe("U10 — lớp đầu web không ghi cookie (khoá tĩnh, I1)", () => {
  it("U10-a: proxy.ts không xoá / đặt cookie, không nhắc header ghi cookie", () => {
    const src = docTep("proxy.ts");
    expect(src.includes("cookies.delete("), "proxy.ts gọi cookies.delete(").toBe(false);
    expect(src.includes("cookies.set("), "proxy.ts gọi cookies.set(").toBe(false);
    expect(/set-cookie/i.test(src), "proxy.ts nhắc header ghi cookie").toBe(false);
  });

  it("U10-b: mã ứng dụng không gán document.cookie, không gọi cookies().set / cookies().delete", () => {
    const tep = moiTepUngDung();
    // Mẫu dương: bộ quét phải THẤY proxy.ts — quét rỗng thì ca xanh mà chẳng kiểm gì.
    expect(tep).toContain("proxy.ts");
    const viPham = tep.flatMap((rel) => {
      const src = docTep(rel);
      const ly: string[] = [];
      if (/document\.cookie\s*=(?!=)/.test(src)) ly.push("gán document.cookie");
      if (/cookies\(\)\s*\)?\s*\.\s*(set|delete)\s*\(/.test(src)) ly.push("cookies().set/delete");
      return ly.map((l) => `${rel}: ${l}`);
    });
    expect(viPham).toEqual([]);
  });
});
