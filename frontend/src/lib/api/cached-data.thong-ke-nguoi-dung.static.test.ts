/**
 * Khoá TĨNH — CHỈ `app/(dashboard)/dashboard/page.tsx` được dùng `getCachedUserStatistics` (Codex 08-12-2026, nợ trang chủ Quản lý "a").
 *
 * Vì sao: `getCachedUserStatistics` gọi `GET /api/admin/users/statistics`, máy chủ chỉ cho Admin (Quản lý và mọi vai khác ⇒ 403; đó là
 * lý do Quản lý bị rẽ khỏi `/dashboard` từ owner 05-12-2026 (a)). Thứ tự "chuyển hướng TRƯỚC, gọi thống kê SAU" được khoá bằng
 * `app/(dashboard)/dashboard/page.trang-mac-dinh.test.ts` — nhưng ca ấy chỉ chạy THÂN `DashboardPage`. Một `layout.tsx`, một
 * `generateMetadata`, một hook hay một trang khác mà gọi hàm này thì KHÔNG ca nào thấy: Quản lý hay cán bộ vào là 403 ngay lúc dựng trang.
 * Khoá này giữ "một nơi dùng" để mọi nơi dùng mới buộc phải qua mắt người rà (đổi danh sách dưới đây là một quyết định có chủ ý).
 *
 * Hai ca kiểm kho thật (mỗi ca một bất biến) + một ca neo + bộ dò có mẫu âm/dương:
 *  - L1: tệp mã sản phẩm KHÁC `lib/api/cached-data.ts` mà có tên `getCachedUserStatistics` (bất kỳ dạng nào) = đúng `["app/(dashboard)/dashboard/page.tsx"]`;
 *  - L2: trong `page.tsx`, tên xuất hiện ĐÚNG HAI lần (một nhập, một gọi) và gọi đúng một lần — lần dùng thứ hai (vd. `generateMetadata`
 *    nằm cùng tệp, hay nhập đổi tên rồi gọi bằng bí danh) không nằm dưới ca thứ tự K3;
 *  - neo: quét THẤY tệp định nghĩa (xuất hàm) và `page.tsx` (có lời gọi) — không xanh rỗng.
 *
 * Dò bằng CÂY CÚ PHÁP (không regex): tên trong chú thích không tính; nhập đổi tên (`as`), nhập namespace rồi `ns.getCached…`,
 * `await import(...)` bóc thuộc tính, và truy cập bằng khoá chuỗi `ns["getCached…"]` đều tính. Giới hạn đã biết (KHÔNG đọc quá): chỉ quét
 * `frontend/src` (không quét `frontend/scripts`, tệp cấu hình gốc); chỉ tìm TÊN — một tệp xuất lại cả mô-đun (`export * from "…/cached-data"`) rồi
 * bị gọi qua bí danh khác tên thì lọt (hiện không có); nối chuỗi tên thành `"getCached" + "UserStatistics"` lọt (không ai viết thế).
 * Bước lọc nhanh `includes(TEN)` trước khi dựng cây cú pháp có cùng giới hạn đó.
 *
 * Biến thể phá dự kiến: thêm `app/(dashboard)/dashboard/layout.tsx` (hay bất kỳ tệp nào khác) gọi hàm ⇒ L1 ĐỎ; nhập đổi tên / namespace ở
 * tệp khác ⇒ L1 ĐỎ; thêm `generateMetadata` gọi hàm trong chính `page.tsx` ⇒ L2 ĐỎ; `page.tsx` thôi gọi hàm (đổi sang hàm khác) ⇒ neo ĐỎ.
 */
import fs from "node:fs"
import path from "node:path"

import ts from "typescript"
import { describe, expect, it } from "vitest"

const SRC = path.resolve(__dirname, "../..") // frontend/src
const TEN = "getCachedUserStatistics"
const TEP_DINH_NGHIA = "lib/api/cached-data.ts"
const TEP_DUOC_DUNG = "app/(dashboard)/dashboard/page.tsx"

/** Tệp KHÔNG quét: test, hỗ trợ test, mock, khai báo kiểu (cùng khuôn với khoá L2 `menu-mot-chuoi-loc.static.test.ts`). */
function laTepBoQua(rel: string): boolean {
  if (rel.startsWith("test/") || rel.includes("/test/") || rel.includes("/__tests__/")) return true
  if (/\.(test|spec)\.(ts|tsx)$/.test(rel)) return true
  if (rel.endsWith(".d.ts")) return true
  return rel.startsWith("mocks/") || rel.includes("/mocks/")
}

function docMaSanPham(): Map<string, string> {
  const tep = new Map<string, string>()
  const di = (thuMuc: string) => {
    for (const muc of fs.readdirSync(thuMuc, { withFileTypes: true })) {
      if (muc.name === "node_modules" || muc.name === ".next") continue
      const day = path.join(thuMuc, muc.name)
      if (muc.isDirectory()) di(day)
      else if (/\.(ts|tsx)$/.test(muc.name)) {
        const rel = path.relative(SRC, day).split(path.sep).join("/")
        if (!laTepBoQua(rel)) tep.set(rel, fs.readFileSync(day, "utf8"))
      }
    }
  }
  di(SRC)
  return tep
}

export interface DungTen {
  /** số lần tên xuất hiện như định danh hoặc chuỗi (nhập, gọi, bóc thuộc tính, khoá chuỗi) — chú thích KHÔNG tính */
  soLanCoTen: number
  /** số lời gọi: `TEN(...)`, `ns.TEN(...)`, `ns["TEN"](...)` */
  soLanGoi: number
  /** có `export` hàm / hằng tên TEN (cho ca neo ở tệp định nghĩa) */
  xuatHam: boolean
}

export function dungTen(ma: string, rel = "mau.tsx"): DungTen {
  const sf = ts.createSourceFile(rel, ma, ts.ScriptTarget.ESNext, true, rel.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  const ra: DungTen = { soLanCoTen: 0, soLanGoi: 0, xuatHam: false }
  const visit = (node: ts.Node) => {
    if (ts.isIdentifier(node) && node.text === TEN) ra.soLanCoTen++
    else if ((ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) && node.text === TEN) ra.soLanCoTen++
    if (ts.isCallExpression(node)) {
      const f = node.expression
      if (
        (ts.isIdentifier(f) && f.text === TEN) ||
        (ts.isPropertyAccessExpression(f) && f.name.text === TEN) ||
        (ts.isElementAccessExpression(f) && ts.isStringLiteralLike(f.argumentExpression) && f.argumentExpression.text === TEN)
      ) {
        ra.soLanGoi++
      }
    }
    if (
      ts.isFunctionDeclaration(node) &&
      node.name?.text === TEN &&
      (ts.getCombinedModifierFlags(node) & ts.ModifierFlags.Export) !== 0
    ) {
      ra.xuatHam = true
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return ra
}

const KHO = docMaSanPham()
/** Tệp mã sản phẩm có TÊN (lọc nhanh bằng `includes` rồi mới dựng cây), trừ tệp định nghĩa. */
const NOI_CO_TEN = [...KHO.entries()]
  .filter(([rel, ma]) => rel !== TEP_DINH_NGHIA && ma.includes(TEN) && dungTen(ma, rel).soLanCoTen > 0)
  .map(([rel]) => rel)
  .sort()

describe("getCachedUserStatistics — chỉ dashboard/page.tsx được dùng (kho thật)", () => {
  it("L1 không tệp mã sản phẩm nào KHÁC tệp định nghĩa và dashboard/page.tsx có tên hàm (layout, generateMetadata, hook, trang khác)", () => {
    expect(NOI_CO_TEN).toEqual([TEP_DUOC_DUNG])
  })

  it("L2 trong page.tsx: tên xuất hiện đúng 2 lần (một nhập, một gọi) và gọi đúng 1 lần — lần dùng thứ hai không nằm dưới ca thứ tự K3", () => {
    const d = dungTen(KHO.get(TEP_DUOC_DUNG) ?? "", TEP_DUOC_DUNG)
    expect({ soLanCoTen: d.soLanCoTen, soLanGoi: d.soLanGoi }).toEqual({ soLanCoTen: 2, soLanGoi: 1 })
  })

  it("neo: quét THẤY tệp định nghĩa (xuất hàm) và page.tsx (có lời gọi) — không xanh rỗng", () => {
    expect(KHO.size).toBeGreaterThanOrEqual(500)
    expect(dungTen(KHO.get(TEP_DINH_NGHIA) ?? "", TEP_DINH_NGHIA).xuatHam).toBe(true)
    expect(dungTen(KHO.get(TEP_DUOC_DUNG) ?? "", TEP_DUOC_DUNG).soLanGoi).toBeGreaterThanOrEqual(1)
  })
})

describe("bộ dò getCachedUserStatistics — mẫu dương (phải THẤY) và mẫu âm (không báo nhầm)", () => {
  const MOD = '"@/lib/api/cached-data"'

  it.each([
    ["nhập thường rồi gọi", `import { ${TEN} } from ${MOD}\nexport const a = () => ${TEN}("c")\n`, { soLanCoTen: 2, soLanGoi: 1 }],
    ["nhập đổi tên (as) rồi gọi bằng bí danh", `import { ${TEN} as thongKe } from ${MOD}\nexport const a = () => thongKe("c")\n`, { soLanCoTen: 1, soLanGoi: 0 }],
    ["nhập namespace rồi gọi ns.tên", `import * as cd from ${MOD}\nexport const a = () => cd.${TEN}("c")\n`, { soLanCoTen: 1, soLanGoi: 1 }],
    ["await import(...) bóc thuộc tính", `export async function a() {\n  const { ${TEN}: f } = await import(${MOD})\n  return f("c")\n}\n`, { soLanCoTen: 1, soLanGoi: 0 }],
    ["truy cập bằng khoá chuỗi ns[\"tên\"]", `import * as cd from ${MOD}\nexport const a = () => cd["${TEN}"]("c")\n`, { soLanCoTen: 1, soLanGoi: 1 }],
  ])("%s ⇒ THẤY", (_ten, ma, ky) => {
    const d = dungTen(ma)
    expect({ soLanCoTen: d.soLanCoTen, soLanGoi: d.soLanGoi }).toEqual(ky)
  })

  it("tên chỉ nằm trong chú thích (dòng + khối) hoặc là tên GẦN GIỐNG (getCachedPipelineStats, hậu tố) ⇒ KHÔNG báo", () => {
    const ma = [
      `// ${TEN} (chỉ chú thích)`,
      `/* ${TEN}("x") */`,
      `import { getCachedPipelineStats, ${TEN}Moi } from ${MOD}`,
      `export const a = () => getCachedPipelineStats("c") ?? ${TEN}Moi("c")`,
    ].join("\n")
    const d = dungTen(ma)
    expect({ soLanCoTen: d.soLanCoTen, soLanGoi: d.soLanGoi }).toEqual({ soLanCoTen: 0, soLanGoi: 0 })
  })

  it("xuatHam chỉ đúng khi hàm được `export` (khai báo không export ⇒ false)", () => {
    expect(dungTen(`export async function ${TEN}() {}\n`).xuatHam).toBe(true)
    expect(dungTen(`async function ${TEN}() {}\n`).xuatHam).toBe(false)
  })
})
