/**
 * Khoá TĨNH V7 (nợ việc 1, gói V) — mọi store zustand được KHAI BÁO dưới `src/lib/stores/`, không đâu khác.
 *
 * Vì sao có khoá này: hai store (`useLogoutRetry` trong `lib/auth/logout-attempt.ts`, `useSecurityBannerStore` trong
 * `components/layouts/SecurityBanner.tsx`) từng nằm lẫn trong tệp HÀNH VI. Tệp hành vi import nhau theo vòng, test phải
 * giả (mock) cả tệp để lấy một store, và không ai biết "trạng thái toàn cục của ứng dụng" nằm ở đâu. Đã chuyển hai store
 * ấy sang `lib/stores/` (V-5, V-6); khoá này giữ cho chúng không quay lại và cho store MỚI không mọc ở chỗ khác.
 *
 * Cách dò: một tệp dưới `src` (ngoài `lib/stores/`) có câu import / `require(` / `import(` từ `zustand` hoặc `zustand/…`
 * ⇒ nó đang dựng store (hoặc sắp dựng). `vi.mock("zustand", …)` KHÔNG tính (giả mô-đun không phải khai báo store).
 * Dò theo DÒNG, bỏ dòng chú thích (`//`, `*`, `/*`): dòng mã chứa chuỗi `from "zustand"` trong một chuỗi ký tự cũng bị tính —
 * lỗi theo hướng ĐỎ rồi người sửa đưa tệp vào `NGOAI_LE`, không bao giờ theo hướng lặng lẽ bỏ sót.
 *
 * Ngoại lệ (`NGOAI_LE`) liệt kê TƯỜNG MINH từng tệp kèm lý do. Hiện RỖNG. Ngoại lệ nào còn trong danh sách mà tệp không còn
 * import zustand (hoặc đã bị xoá) ⇒ ĐỎ cho tới khi xoá khỏi danh sách: danh sách chỉ rút ngắn, không phình ra.
 *
 * Đối chứng dương (khoá không mù): (1) bộ dò bắt đủ các dạng import mẫu và bỏ qua chú thích / `vi.mock`; (2) phép quét thật
 * thấy ĐỦ năm tệp store đang có dưới `lib/stores/` (nếu phép quét hỏng đường dẫn, nó sẽ thấy 0 tệp và ca này đỏ).
 *
 * Biến thể phá dự kiến: thêm `import { create } from "zustand"` vào một tệp ngoài `lib/stores/` ⇒ ĐỎ (ca quét); đưa lại
 * `useLogoutRetry` về `logout-attempt.ts` ⇒ ĐỎ.
 */
import fs from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

const SRC = path.resolve(__dirname, "..", ".."); // frontend/src
const STORES_DIR = "lib/stores";

/** Tệp được phép import zustand ngoài `lib/stores/` — đường dẫn tương đối `src`, dấu `/`, kèm lý do. Hiện không có. */
const NGOAI_LE: ReadonlyArray<{ tep: string; lyDo: string }> = [];

const IMPORT_TU_ZUSTAND = [
  /\bfrom\s+["'`]zustand(?:\/[^"'`]*)?["'`]/,
  /\b(?:require|import)\s*\(\s*["'`]zustand(?:\/[^"'`]*)?["'`]\s*\)/,
  /^\s*import\s+["'`]zustand(?:\/[^"'`]*)?["'`]/,
];

/** Dòng chú thích thuần (`//…`, `* …`, `/* …`) — không tính là mã. */
function laDongChuThich(dong: string): boolean {
  const t = dong.trimStart();
  return t.startsWith("//") || t.startsWith("*") || t.startsWith("/*");
}

/** Văn bản có một dòng MÃ import từ `zustand` không. */
function importZustand(text: string): boolean {
  return text
    .split(/\r?\n/)
    .some((dong) => !laDongChuThich(dong) && IMPORT_TU_ZUSTAND.some((re) => re.test(dong)));
}

/** Mọi tệp `.ts` / `.tsx` dưới `src` (đường dẫn tương đối, dấu `/`). */
function moiTepMa(): string[] {
  const out: string[] = [];
  const di = (d: string) => {
    for (const e of fs.readdirSync(path.join(SRC, d), { withFileTypes: true })) {
      const p = d === "" ? e.name : `${d}/${e.name}`;
      if (e.isDirectory()) di(p);
      else if (/\.tsx?$/.test(e.name)) out.push(p);
    }
  };
  di("");
  return out.sort();
}

const trongStores = (rel: string) => rel.startsWith(`${STORES_DIR}/`);

describe("V7 — store zustand chỉ được khai báo dưới lib/stores/", () => {
  it("không tệp nào ngoài lib/stores/ import zustand (trừ NGOAI_LE tường minh)", () => {
    const duocPhep = new Set(NGOAI_LE.map((x) => x.tep));
    const viPham = moiTepMa()
      .filter((rel) => !trongStores(rel) && !duocPhep.has(rel))
      .filter((rel) => importZustand(fs.readFileSync(path.join(SRC, rel), "utf8")));

    expect(viPham, "store zustand phải nằm dưới src/lib/stores/ — chuyển phần KHAI BÁO sang đó").toEqual([]);
  });

  it("ngoại lệ còn trong danh sách phải còn thật: tệp tồn tại và vẫn import zustand (danh sách chỉ rút ngắn)", () => {
    const cu = NGOAI_LE.filter((x) => {
      const dd = path.join(SRC, x.tep);
      return !fs.existsSync(dd) || !importZustand(fs.readFileSync(dd, "utf8"));
    }).map((x) => x.tep);

    expect(cu).toEqual([]);
  });

  it("đối chứng dương: phép quét THẤY đủ năm tệp store dưới lib/stores/ (không xanh rỗng)", () => {
    const thay = moiTepMa()
      .filter(trongStores)
      .filter((rel) => importZustand(fs.readFileSync(path.join(SRC, rel), "utf8")))
      .map((rel) => rel.slice(STORES_DIR.length + 1));

    expect(thay).toEqual(
      expect.arrayContaining([
        "auth.store.ts",
        "council-selection.store.ts",
        "logout-retry.store.ts",
        "security-banner.store.ts",
        "ui.store.ts",
      ])
    );
  });

  describe("bộ dò importZustand (hàm thuần, mẫu dương + mẫu âm)", () => {
    it.each([
      ['import { create } from "zustand";'],
      ["import { create } from 'zustand'"],
      ['import { persist, createJSONStorage } from "zustand/middleware";'],
      ['import { createStore } from "zustand/vanilla"'],
      ['import {\n  create,\n  type StateCreator,\n} from "zustand";'],
      ['const { create } = require("zustand");'],
      ['const z = await import("zustand");'],
      ['import "zustand";'],
    ])("BẮT: %s", (mau) => {
      expect(importZustand(mau)).toBe(true);
    });

    it.each([
      ['// import { create } from "zustand";'],
      [' * import { create } from "zustand";'],
      ['/* import { create } from "zustand" */'],
      ['vi.mock("zustand", () => ({}));'],
      ['import { x } from "zustand-like";'],
      ['import { x } from "@/lib/stores/ui.store";'],
      ["const nhan = 'zustand';"],
    ])("BỎ QUA: %s", (mau) => {
      expect(importZustand(mau)).toBe(false);
    });
  });
});
