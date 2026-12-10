/**
 * L3b bản 2 — F-L3b-5 (+ F-L3b-7 phần hàm): lớp ĐƯỜNG của menu ≡ cổng vào trang (`proxy.ts`), MỘT hàm chung
 * `lib/auth/route-access.ts` (CLAUDE.md §7 — chủ sở hữu là cổng vào trang; menu chỉ gọi lại).
 *
 * Ba vế, mỗi vế bắt một kiểu phá mà vế kia mù:
 *  (1) BẢNG CHÂN TRỊ VIẾT TAY ghim hành vi hôm nay (phép `startsWith` thô): sửa ngay hàm chung (vd `p === "/admin" ||
 *      p.startsWith("/admin/")`) thì menu và proxy đổi CÙNG LÚC ⇒ vế (2) vẫn xanh — chỉ bảng này đỏ (Codex V1-1, M-5c);
 *  (2) HÀNH VI ở ĐẦU RA của menu: nhóm menu tổng hợp = mọi `href` bản kê + đường dò (`/admin`, `/administrator`, `/finance`,
 *      `/financex`, `/dashboard`, `/dashboard/officer`, `/dashboard/officer/collaborators/x`, `/dashboard/officer/collaboratorsx`);
 *      với 6 vai + vai lạ + không vai: mục còn sau `filterNavigationByPath` ⇔
 *      `proxy()` THẬT không đẩy đi. Menu tự viết lớp riêng (vd `startsWith("/admin/")`) ⇒ đường dò `/admin` lệch ⇒ đỏ (M-5a);
 *  (3) TĨNH: `proxy.ts` và `lib/navigation/visibility.ts` import từ `lib/auth/route-access`; KHÔNG tệp nguồn nào khác so tiền tố
 *      `/admin` / `/finance` bằng `startsWith` — kể cả dạng gián tiếp (mảng tiền tố + `.some(r => p.startsWith(r))`, hằng chuỗi)
 *      — proxy giữ bản chép riêng y hệt thì (1), (2) đều xanh, chỉ vế này đỏ (M-5b). Khoá chuỗi hợp lệ (`"/admin"` làm khoá
 *      bảng bí danh ở `visibility.ts`, `href: "/admin"` ở `PipelineClient.tsx`) không bị tính: chúng không đi vào `startsWith`.
 *
 * NỢ-1 sau L3b (Codex rà mã L3b): luật "chỉ Cán bộ" của "CTV của tôi" (`/dashboard/officer/collaborators`) từng nằm RIÊNG trong
 * trang — ngoài lớp đường và ngoài proxy ⇒ vế (2) không thấy. Nay là mảnh thứ tư của lớp đường (bảng `ROLE_ONLY_ROUTES`). Bảng chân
 * trị viết tay của mảnh này (hàm `isRoleOnlyRouteAllowed` và `canRoleOpenPath`, cả claim không phải chuỗi) nằm trong vế (1); đường
 * dò ranh giới (trang con, đường dán liền) nằm trong vế (2). Ba vế mới:
 *  (4) hằng đường của mã khớp mục bản kê thật và có trang thật (không trôi khỏi bản kê);
 *  (5) KHOÁ BẰNG với bản chụp máy chủ (CLAUDE.md §7 — luật còn một bản ở `deps.require_own_collaborators_menu_access`): với MỖI
 *      dòng bản chụp, lớp đường mở đường này ⇔ máy chủ trả mục này cho dòng ấy. Lớp đường cho thêm một vai ⇒ đỏ;
 *  (6) proxy THẬT: vai ngoài Cán bộ về đúng TRANG CHỦ của vai ấy — cùng đích mà trang tự đẩy trước đây (bảng viết tay).
 *  Trang `collaborators/page.tsx` không còn luật riêng: khoá ở `page.mot-nguon.test.ts` cùng thư mục.
 */
import fs from "node:fs"
import path from "node:path"

import ts from "typescript"
import { NextRequest } from "next/server"
import { describe, expect, it } from "vitest"

import { navigationConfig } from "@/lib/config/navigation"
import { filterNavigationByPath, flattenNavigation } from "@/lib/navigation/visibility"
import { proxy } from "@/proxy"
import { DONG_CHUP, hrefChup, vaiCuaDong } from "@/test/menu-chup-may-chu"
import type { NavGroup } from "@/types/navigation"

import { OFFICER_COLLABORATORS_PATH, canRoleOpenPath, isAdminRoute, isFinanceRoute, isRoleOnlyRouteAllowed } from "./route-access"

// ─────────────────────────────── (1) bảng chân trị viết tay ───────────────────────────────
describe("F-L3b-5 (1) bảng chân trị viết tay — ghim phép startsWith thô của hôm nay", () => {
  it.each([
    ["/admin", true],
    ["/administrator", true],
    ["/admin/users", true],
    ["/admin/quota-tables", true],
    ["/admissions", false],
    ["/quota-tables", false],
    ["/dashboard/admin", false],
  ] as const)("isAdminRoute(%s) = %s", (duong, mong) => {
    expect(isAdminRoute(duong)).toBe(mong)
  })

  it.each([
    ["/finance", true],
    ["/financex", true],
    ["/finance/invoices", true],
    ["/fin", false],
    ["/admin/finance", false],
  ] as const)("isFinanceRoute(%s) = %s", (duong, mong) => {
    expect(isFinanceRoute(duong)).toBe(mong)
  })

  // F-L3b-7 (phần hàm): `/dashboard` so ĐÚNG đường — `/dashboard/officer` không thuộc; chỉ Admin mở `/dashboard`.
  it.each([
    ["/admin/users", "manager", true],
    ["/admin/users", "admin", true],
    ["/admin/users", "officer", false],
    ["/admin", "accountant", false],
    ["/administrator", "collaborator", false],
    ["/finance/invoices", "accountant", true],
    ["/finance", "manager", true],
    ["/finance", "officer", false],
    ["/financex", "user", false],
    ["/dashboard", "admin", true],
    ["/dashboard", "manager", false],
    ["/dashboard", "officer", false],
    ["/dashboard/officer", "officer", true],
    ["/dashboard/officer/collaborators", "officer", true],
    // NỢ-1 (mảnh thứ tư): "CTV của tôi" CHỈ Cán bộ — mọi vai khác, vai lạ, không vai, chữ hoa lệch đều đóng.
    ["/dashboard/officer/collaborators", "admin", false],
    ["/dashboard/officer/collaborators", "manager", false],
    ["/dashboard/officer/collaborators", "accountant", false],
    ["/dashboard/officer/collaborators", "collaborator", false],
    ["/dashboard/officer/collaborators", "user", false],
    ["/dashboard/officer/collaborators", "vai_tu_tao", false],
    ["/dashboard/officer/collaborators", null, false],
    ["/dashboard/officer/collaborators", undefined, false],
    ["/dashboard/officer/collaborators", "", false],
    ["/dashboard/officer/collaborators", "OFFICER", false],
    // so ĐÚNG đường: trang con / đường dán liền / đường cha KHÔNG thuộc luật này (Quản lý mở được như trước).
    ["/dashboard/officer/collaborators/x", "manager", true],
    ["/dashboard/officer/collaboratorsx", "manager", true],
    ["/dashboard/officer", "manager", true],
    ["/quota-tables", "officer", true],
    ["/ctv", "collaborator", true],
    ["/leads", "vai_tu_tao", true],
    ["/admin/users", "vai_tu_tao", false],
    ["/leads", null, true],
    ["/admin/users", null, false],
    ["/finance", undefined, false],
    ["/dashboard", null, false],
    ["/dashboard", "", false],
  ] as const)("canRoleOpenPath(%s, %s) = %s", (duong, vai, mong) => {
    expect(canRoleOpenPath(duong, vai)).toBe(mong)
  })

  // NỢ-1: hàm riêng của mảnh thứ tư (proxy gọi thẳng nó với claim `role` CHƯA xác thực kiểu) — claim không phải chuỗi ⇒ đóng;
  // tên vai trùng thuộc tính kế thừa (`constructor`) ⇒ đóng; đường ngoài bảng ⇒ luôn mở, kể cả không vai.
  it.each<[string, unknown, boolean]>([
    ["/dashboard/officer/collaborators", "officer", true],
    ["/dashboard/officer/collaborators", "manager", false],
    ["/dashboard/officer/collaborators", ["officer"], false],
    ["/dashboard/officer/collaborators", 5, false],
    ["/dashboard/officer/collaborators", undefined, false],
    ["/dashboard/officer/collaborators", "constructor", false],
    ["/dashboard/officer/collaborators/x", "manager", true],
    ["/leads", "constructor", true],
    ["/leads", undefined, true],
  ])("isRoleOnlyRouteAllowed(%s, %j) = %s", (duong, vai, mong) => {
    expect(isRoleOnlyRouteAllowed(duong, vai)).toBe(mong)
  })
})

// ─────────────────────────────── (2) đầu ra của menu ⇔ proxy() thật ───────────────────────────────
const BASE = "https://qlts.tnpc.edu.vn"

/** Mã thông hành KHÔNG ký (proxy chỉ giải mã phần thân). `role === null` ⇒ không có trường `role` (không vai). */
function maThongHanh(role: string | null): string {
  const b64 = (o: unknown) =>
    Buffer.from(JSON.stringify(o)).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "")
  const than: Record<string, unknown> = {
    sub: `${role ?? "khong-vai"}1`,
    user_id: 25,
    type: "access",
    jti: "jti-route-access",
    exp: Math.floor(Date.now() / 1000) + 600,
  }
  if (role !== null) than.role = role
  return `${b64({ alg: "HS256", typ: "JWT" })}.${b64(than)}.sig`
}

/** `true` = proxy THẬT cho đi tiếp (không `location`). */
async function proxyChoQua(role: string | null, duong: string): Promise<boolean> {
  const req = new NextRequest(new URL(duong, BASE))
  req.cookies.set("access_token", maThongHanh(role))
  return (await proxy(req)).headers.get("location") === null
}

// Hai đường dò sau (NỢ-1) canh RANH GIỚI của mảnh thứ tư: trang con và đường dán liền KHÔNG thuộc luật "chỉ Cán bộ" ở CẢ HAI phía —
// proxy đổi sang so tiền tố mà lớp đường vẫn so đúng đường (hay ngược lại) ⇒ đường dò lệch ⇒ vế (2) đỏ.
const DUONG_DO = [
  "/admin",
  "/administrator",
  "/finance",
  "/financex",
  "/dashboard",
  "/dashboard/officer",
  "/dashboard/officer/collaborators/x",
  "/dashboard/officer/collaboratorsx",
]
const MOI_DUONG = [...new Set([...flattenNavigation(navigationConfig.groups).map((i) => i.href), ...DUONG_DO])]
const NHOM_TONG_HOP: NavGroup[] = [{ title: "Tổng hợp", items: MOI_DUONG.map((href) => ({ label: href, href })) }]
const DANH_TINH: ReadonlyArray<string | null> = [
  "admin",
  "manager",
  "officer",
  "accountant",
  "collaborator",
  "user",
  "vai_tu_tao",
  null,
]

describe("F-L3b-5 (2) mục còn sau filterNavigationByPath ⇔ proxy() thật không đẩy đi", () => {
  it("neo: nhóm tổng hợp đủ bản kê (54) + 8 đường dò (3 đường dò trùng mục bản kê), không trùng", () => {
    expect(MOI_DUONG.length).toBe(flattenNavigation(navigationConfig.groups).length + DUONG_DO.length - 3)
    expect(new Set(MOI_DUONG).size).toBe(MOI_DUONG.length)
    for (const d of DUONG_DO) expect(MOI_DUONG).toContain(d)
  })

  it.each(DANH_TINH.map((v) => [v ?? "(không vai)", v] as const))("danh tính %s", async (_ten, vai) => {
    const conLai = new Set(flattenNavigation(filterNavigationByPath(NHOM_TONG_HOP, vai)).map((i) => i.href))
    const lech: string[] = []
    for (const duong of MOI_DUONG) {
      const qua = await proxyChoQua(vai, duong)
      if (conLai.has(duong) !== qua) lech.push(`${duong}: menu ${conLai.has(duong) ? "hiện" : "ẩn"}, proxy ${qua ? "cho qua" : "đẩy đi"}`)
    }
    expect(lech, `danh tính ${vai ?? "(không vai)"}`).toEqual([])
  })

  // Đối chứng: phép so THẤY cả hai phía (không thì "bằng nhau" xanh rỗng — vd. proxy luôn cho qua và menu không lọc gì).
  it("đối chứng: Cán bộ — proxy đẩy khỏi /admin, /administrator, /finance, /financex, /dashboard; cho qua /dashboard/officer", async () => {
    for (const d of ["/admin", "/administrator", "/finance", "/financex", "/dashboard"]) {
      expect(await proxyChoQua("officer", d), d).toBe(false)
    }
    expect(await proxyChoQua("officer", "/dashboard/officer")).toBe(true)
    const conLai = flattenNavigation(filterNavigationByPath(NHOM_TONG_HOP, "officer")).map((i) => i.href)
    expect(conLai).toContain("/dashboard/officer")
    expect(conLai).not.toContain("/admin")
  })
})

// ─────────────────────────────── (4)–(6) NỢ-1: luật "chỉ Cán bộ" của "CTV của tôi" ───────────────────────────────
/** Viết TAY (không đọc từ `OFFICER_COLLABORATORS_PATH`): hằng của mã mà đổi đường thì ca (4) đỏ chứ không trôi theo. */
const CTV_CUA_TOI = "/dashboard/officer/collaborators"

/** Đích chuyển hướng (pathname) của proxy THẬT; `null` = proxy cho đi tiếp. */
async function proxyDiDen(role: string | null, duong: string): Promise<string | null> {
  const req = new NextRequest(new URL(duong, BASE))
  req.cookies.set("access_token", maThongHanh(role))
  const dich = (await proxy(req)).headers.get("location")
  return dich === null ? null : new URL(dich, BASE).pathname
}

describe("NỢ-1 (4) hằng đường của mã khớp mục bản kê thật", () => {
  it("OFFICER_COLLABORATORS_PATH = đường viết tay, là href của đúng MỘT mục bản kê và có trang thật", () => {
    expect(OFFICER_COLLABORATORS_PATH).toBe(CTV_CUA_TOI)
    expect(flattenNavigation(navigationConfig.groups).filter((i) => i.href === CTV_CUA_TOI)).toHaveLength(1)
    expect(fs.existsSync(path.resolve(__dirname, `../../app/(dashboard)${CTV_CUA_TOI}/page.tsx`))).toBe(true)
  })
})

// (5) KHOÁ BẰNG (CLAUDE.md §7): luật "chỉ Cán bộ" có HAI bản — lớp đường này và cổng máy chủ (`require_own_collaborators_menu_access`;
// bản chụp TS `menu-chup-may-chu.ts` chép bản chụp máy chủ, khoá từng dòng bằng ca K-L3b-6e). Hai bản phải nói CÙNG một điều với từng
// dòng: lớp đường mở đường này ⇔ máy chủ trả mục này.
describe("NỢ-1 (5) lớp đường ≡ bản chụp máy chủ cho mục 'CTV của tôi' (mỗi dòng bản chụp)", () => {
  it("neo: ĐÚNG một dòng bản chụp có mục này và đó là Cán bộ (không thì ca dưới có thể xanh rỗng)", () => {
    expect([...DONG_CHUP].filter((dong) => hrefChup(dong).includes(CTV_CUA_TOI))).toEqual(["officer"])
  })

  it.each([...DONG_CHUP])("dòng %s: lớp đường mở 'CTV của tôi' ⇔ máy chủ trả mục này cho dòng", (dong) => {
    expect(canRoleOpenPath(CTV_CUA_TOI, vaiCuaDong(dong))).toBe(hrefChup(dong).includes(CTV_CUA_TOI))
  })
})

// (6) proxy THẬT. Bảng đích VIẾT TAY, trùng bảng của `page.trang-mac-dinh.test.ts` (đích mà TRANG tự đẩy trước NỢ-1): hành vi thấy
// được của mỗi vai khi mở thẳng đường này KHÔNG đổi — chỉ đổi nơi đẩy (proxy, sớm hơn một nhịp, theo vai trong mã thông hành).
describe("NỢ-1 (6) proxy THẬT: mở thẳng /dashboard/officer/collaborators", () => {
  it.each<[string | null, string | null]>([
    ["officer", null],
    ["admin", "/dashboard"],
    ["manager", "/dashboard/officer"],
    ["accountant", "/finance"],
    ["collaborator", "/ctv"],
    ["user", "/notifications"],
    ["vai_tu_tao", "/profile"],
    [null, "/profile"],
  ])("danh tính %s ⇒ đích %s (null = cho đi tiếp)", async (vai, den) => {
    expect(await proxyDiDen(vai, CTV_CUA_TOI)).toBe(den)
  })

  it("đối chứng: nhánh mới không chặn quá tay — Quản lý vẫn vào /dashboard/officer và trang con /dashboard/officer/collaborators/x", async () => {
    expect(await proxyDiDen("manager", "/dashboard/officer")).toBeNull()
    expect(await proxyDiDen("manager", `${CTV_CUA_TOI}/x`)).toBeNull()
  })
})

// ─────────────────────────────── (3) tĩnh: một nơi so tiền tố ───────────────────────────────
const SRC = path.resolve(__dirname, "../..") // frontend/src
const TEP_CHU = "lib/auth/route-access.ts"
const PHUONG_THUC_MANG = new Set(["some", "every", "find", "findIndex", "filter", "map", "forEach"])
const TIEN_TO_CAM = /^\/(admin|finance)/

function laTepNguon(rel: string): boolean {
  if (!/\.(ts|tsx)$/.test(rel) || rel.endsWith(".d.ts")) return false
  if (/\.(test|spec)\.(ts|tsx)$/.test(rel)) return false
  if (rel.startsWith("test/") || rel.includes("/test/") || rel.includes("/__tests__/")) return false
  if (rel.startsWith("mocks/") || rel.includes("/mocks/")) return false
  return true
}

function docNguon(): Map<string, string> {
  const ra = new Map<string, string>()
  const di = (thuMuc: string) => {
    for (const muc of fs.readdirSync(thuMuc, { withFileTypes: true })) {
      if (muc.name === "node_modules" || muc.name === ".next") continue
      const day = path.join(thuMuc, muc.name)
      if (muc.isDirectory()) di(day)
      else {
        const rel = path.relative(SRC, day).split(path.sep).join("/")
        if (laTepNguon(rel)) ra.set(rel, fs.readFileSync(day, "utf8"))
      }
    }
  }
  di(SRC)
  return ra
}

const boBoc = (n: ts.Expression): ts.Expression => {
  let x = n
  while (ts.isParenthesizedExpression(x) || ts.isAsExpression(x) || ts.isTypeAssertionExpression(x) || ts.isSatisfiesExpression(x)) {
    x = x.expression
  }
  return x
}
const laChuoi = (n: ts.Expression) => ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)
const chuoiCam = (n: ts.Expression) => laChuoi(n) && TIEN_TO_CAM.test((n as ts.StringLiteral).text)
const mangCam = (n: ts.Expression) => ts.isArrayLiteralExpression(n) && n.elements.some((e) => chuoiCam(boBoc(e as ts.Expression)))

/**
 * Các chỗ trong `nguon` so tiền tố `/admin` / `/finance` bằng `startsWith`: (a) đối số là chuỗi; (b) đối số là hằng gán bằng
 * chuỗi ấy; (c) đối số là tham số của hàm gọi lại trong `<mảng>.some(…)` (… `every` / `find` / `filter` …) mà mảng — viết
 * thẳng, hoặc qua tên gán bằng mảng — có phần tử là chuỗi ấy. Phân tích CÂY CÚ PHÁP (lệnh trải nhiều dòng vẫn thấy).
 */
export function soTienToCam(rel: string, nguon: string): string[] {
  const sf = ts.createSourceFile(rel, nguon, ts.ScriptTarget.Latest, true, rel.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  const ganTheoTen = new Map<string, ts.Expression>()
  const gom = (n: ts.Node) => {
    if (ts.isVariableDeclaration(n) && ts.isIdentifier(n.name) && n.initializer) ganTheoTen.set(n.name.text, boBoc(n.initializer))
    ts.forEachChild(n, gom)
  }
  gom(sf)
  const giaTri = (n: ts.Expression): ts.Expression => (ts.isIdentifier(n) ? (ganTheoTen.get(n.text) ?? n) : n)

  const ra: string[] = []
  const dong = (n: ts.Node) => sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1
  const xet = (n: ts.Node) => {
    if (
      ts.isCallExpression(n) &&
      ts.isPropertyAccessExpression(n.expression) &&
      n.expression.name.text === "startsWith" &&
      n.arguments.length >= 1
    ) {
      const doiSo = boBoc(n.arguments[0])
      if (chuoiCam(doiSo)) ra.push(`${rel}:${dong(n)} startsWith(chuỗi)`)
      else if (ts.isIdentifier(doiSo)) {
        if (chuoiCam(giaTri(doiSo))) ra.push(`${rel}:${dong(n)} startsWith(hằng ${doiSo.text})`)
        // tham số của hàm gọi lại trong <mảng tiền tố>.some(…)
        let p: ts.Node | undefined = n.parent
        while (p && !((ts.isArrowFunction(p) || ts.isFunctionExpression(p)) && p.parameters.some((t) => ts.isIdentifier(t.name) && t.name.text === doiSo.text))) {
          p = p.parent
        }
        const goi = p?.parent
        if (
          goi &&
          ts.isCallExpression(goi) &&
          ts.isPropertyAccessExpression(goi.expression) &&
          PHUONG_THUC_MANG.has(goi.expression.name.text) &&
          mangCam(giaTri(boBoc(goi.expression.expression)))
        ) {
          ra.push(`${rel}:${dong(n)} <mảng tiền tố>.${goi.expression.name.text}(… startsWith(${doiSo.text}))`)
        }
      }
    }
    ts.forEachChild(n, xet)
  }
  xet(sf)
  return ra
}

/** Tệp có câu `import … from "@/lib/auth/route-access"` không. */
function importRouteAccess(rel: string, nguon: string): boolean {
  const sf = ts.createSourceFile(rel, nguon, ts.ScriptTarget.Latest, true, rel.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  return sf.statements.some(
    (s) => ts.isImportDeclaration(s) && ts.isStringLiteral(s.moduleSpecifier) && s.moduleSpecifier.text === "@/lib/auth/route-access",
  )
}

describe("F-L3b-5 (3) tĩnh — tiền tố /admin, /finance chỉ được so ở lib/auth/route-access.ts", () => {
  const kho = docNguon()

  it("neo: đọc ≥ 1 000 tệp nguồn; có proxy.ts, visibility.ts, route-access.ts", () => {
    expect(kho.size).toBeGreaterThanOrEqual(1000)
    for (const t of ["proxy.ts", "lib/navigation/visibility.ts", TEP_CHU]) expect(kho.has(t), t).toBe(true)
  })

  it("proxy.ts và lib/navigation/visibility.ts đều import từ @/lib/auth/route-access", () => {
    expect(importRouteAccess("proxy.ts", kho.get("proxy.ts") ?? "")).toBe(true)
    expect(importRouteAccess("lib/navigation/visibility.ts", kho.get("lib/navigation/visibility.ts") ?? "")).toBe(true)
  })

  it("không tệp nguồn nào ngoài route-access.ts so tiền tố /admin, /finance bằng startsWith (trực tiếp lẫn gián tiếp)", () => {
    const viPham = [...kho].filter(([rel]) => rel !== TEP_CHU).flatMap(([rel, nguon]) => soTienToCam(rel, nguon))
    expect(viPham).toEqual([])
  })

  // Đối chứng dương trên TỆP THẬT: bộ dò thấy đúng dạng gián tiếp của chính module chủ (không thì ca trên xanh vì mù).
  it("đối chứng: bộ dò THẤY dạng mảng tiền tố + .some(startsWith) trong route-access.ts thật", () => {
    expect(soTienToCam(TEP_CHU, kho.get(TEP_CHU) ?? "").length).toBe(2)
  })

  it.each([
    ["trực tiếp", 'export const f = (p: string) => p.startsWith("/admin/")\n'],
    ["trực tiếp, template", "export const f = (p: string) => p.startsWith(`/finance`)\n"],
    ["hằng chuỗi", 'const KHU = "/finance"\nexport const f = (p: string) => p.startsWith(KHU)\n'],
    [
      "mảng tiền tố như proxy cũ (trải nhiều dòng)",
      'const ADMIN_ROUTES = ["/admin"];\nexport function f(pathname: string) {\n  return ADMIN_ROUTES.some(\n    (route) =>\n      pathname.startsWith(route),\n  )\n}\n',
    ],
    ["mảng viết thẳng, as const", 'export const f = (p: string) => (["/finance"] as const).some((r) => p.startsWith(r))\n'],
    ["mảng nhiều phần tử", 'const KHU = ["/leads", "/admin"] as const\nexport const f = (p: string) => KHU.find(function (r) { return p.startsWith(r) })\n'],
  ])("bộ dò — mẫu âm %s ⇒ thấy", (_ten, nguon) => {
    expect(soTienToCam("mau.ts", nguon).length).toBeGreaterThan(0)
  })

  it.each([
    ["khoá bảng bí danh", 'export const A = { "/admin": "/admin/organization" }\nexport const f = (p: string) => p.startsWith("/leads")\n'],
    ["href của lối tắt", 'const BACK = { href: "/admin", label: "x" } as const\nexport const f = (p: string, h: string) => p.startsWith(h) && BACK\n'],
    [
      "mảng href ưu tiên duyệt bằng for…of, so bằng tham số khác",
      'const UU_TIEN = ["/finance", "/leads"]\nexport function f(p: string, href: string) { for (const h of UU_TIEN) void h; return p.startsWith(href) }\n',
    ],
  ])("bộ dò — mẫu sạch %s ⇒ không thấy", (_ten, nguon) => {
    expect(soTienToCam("mau.ts", nguon)).toEqual([])
  })
})
