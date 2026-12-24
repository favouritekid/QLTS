/**
 * Lượt L2 — F-L2-11, tệp **T** (kế hoạch bản 4 §3.2; bản 2 §3.2): khoá TĨNH "MỘT chuỗi lọc" bằng BỘ PHÂN TÍCH TypeScript (cây cú
 * pháp + bộ kiểm kiểu để tra ký hiệu xuyên tệp), KHÔNG regex theo dòng.
 *
 *  - R1  chỉ `lib/navigation/visibility.ts`, `hooks/useAppNavigation.ts` import `lib/config/navigation`;
 *  - R2  chỉ `hooks/useVisibleNavigation.ts` import `hooks/useAppNavigation` (L3b: `useServerFlagNavigation` đã xoá);
 *  - R3  chỉ hai hook ghép import `filterNavigation*` (import `* as` mô-đun visibility cũng tính);
 *  - R4  đối chứng dương: 6 lối S1–S6 + `useNavPathGate` import `useVisibleNavigation`; mọi tệp tiêu thụ nhóm A import
 *        `useNavPathGate` hoặc một lớp bọc cổng (`NavGatedLink`, `useFinanceReturn`) — bọc cổng cũng phải import `useNavPathGate`;
 *  - R5  `proxy.ts`, `lib/auth/**` không import hook menu / API menu; ba hook menu không chứa `router.` / `redirect(` /
 *        `window.location`;
 *  - R6  MỌI chuỗi literal + MỌI template (phần tĩnh, ĐỆ QUY vào `${…}`) có dạng đường giao diện mà ĐÍCH HIỆU LỰC (`navTargetOf` +
 *        `findOwnerNavItem` — import từ mã THẬT) thuộc một mục menu ⇒ ĐÚNG MỘT lớp: luật máy (CATALOG, N0, PV-5, PV-1 — chỉ
 *        "đoạn đường là biểu thức" hoặc "tham số mã bản ghi"; KHÔNG còn luật "dấu / cuối") hoặc danh sách ĐÓNG theo cặp
 *        (tệp, chuỗi) — nhóm A, PV-3, PV-4, PV-5 (tệp dùng chung), PV-6, PV-7, PV-8, S6. Chưa phân loại ⇒ ĐỎ;
 *  - R6-c bảng bí danh `NAV_REDIRECT_ALIASES` = ĐÚNG tập trang `app/**\/page.tsx` mà hàm xuất mặc định gọi `redirect(…)` KHÔNG
 *        điều kiện ở cấp thân hàm;
 *  - R6-d template MỞ ĐẦU bằng biểu thức (`${x}/…`, hoặc `/${x}…` — Codex L2 lượt 2 N1): tra giá trị bằng bộ kiểm kiểu (kiểu
 *        literal, `const`, thành viên đối tượng, giá trị trả của hàm trong kho — sâu ≤ 3). Không tra được ⇒ ĐỎ, trừ khi khớp
 *        `DAU_BIEN_DA_XET` theo (tệp, TOÀN BỘ mẫu template, ĐIỀU KIỆN DÙNG) — Codex lượt 4 SỬA 4: ngoại lệ
 *        `${window.location.origin}` của URL thanh toán KHÔNG miễn một `${window.location.origin}/leads` mới — và ĐÚNG SỐ LẦN
 *        (số dòng trùng khoá; lần thêm ⇒ đỏ, ít hơn ⇒ thừa);
 *  - R7  (L3b, F-L3b-1) mục menu ĐÓNG: `interface NavItem` đúng 8 trường (D7); mọi đối tượng literal mục menu ở
 *        `lib/config/navigation.ts` (MỌI cấp `children`) chỉ mang 8 trường ấy, không khoá trải / khoá tính; không đối tượng nào
 *        trong tệp mang `roles` / `excludeRoles` / `serverFlag`; mã ứng dụng không KHAI BÁO lại hay IMPORT tên của chuỗi lọc cũ
 *        (`canSeeNavItem`, `filterNavigationByRole`, `ServerNavFlag`, `useServerFlagNavigation`…), tệp hook cờ menu không quay lại;
 *  - neo  không xanh rỗng.
 *
 * Giới hạn (giữ ý Codex K1-b): BÁO ĐỘNG SỚM — không thấy đường dựng hoàn toàn từ dữ liệu máy chủ (PV-2) hay ghép chuỗi giữa
 * nhiều biến không ở đầu template. Bằng chứng hành vi là các ca F-L2-16a…16x.
 */
import fs from "node:fs"
import path from "node:path"

import ts from "typescript"
import { beforeAll, describe, expect, it } from "vitest"

import { NAV_REDIRECT_ALIASES, findOwnerNavItem, navTargetOf } from "@/lib/navigation/visibility"

const SRC = path.resolve(__dirname, "../..") // frontend/src
const GOC_AO = "/vsrc/"

// ───────────────────────────── đọc kho ─────────────────────────────

/** Tệp KHÔNG quét (cùng luật máy quét kế hoạch `quet_duong.py`): test, hỗ trợ test, mock, khai báo kiểu. */
export function laTepBoQua(rel: string): boolean {
  if (rel.startsWith("test/") || rel.includes("/test/") || rel.includes("/__tests__/")) return true
  if (/\.(test|spec)\.(ts|tsx)$/.test(rel)) return true
  if (rel.endsWith(".d.ts")) return true
  if (rel.startsWith("mocks/") || rel.includes("/mocks/")) return true
  return false
}

function docKho(): Map<string, string> {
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

// ───────────────────────────── chương trình TypeScript ảo ─────────────────────────────

function giaiImport(spec: string, tu: string, tep: Map<string, string>): string | null {
  let goc: string
  if (spec.startsWith("@/")) goc = spec.slice(2)
  else if (spec.startsWith("./") || spec.startsWith("../")) goc = path.posix.normalize(path.posix.join(path.posix.dirname(tu), spec))
  else return null
  for (const duoi of ["", ".ts", ".tsx", "/index.ts", "/index.tsx"]) {
    const thu = goc + duoi
    if (/\.(ts|tsx)$/.test(thu) && tep.has(thu)) return thu
  }
  return null
}

function relCua(tenTep: string): string | null {
  const chuan = tenTep.replace(/\\/g, "/")
  return chuan.startsWith(GOC_AO) ? chuan.slice(GOC_AO.length) : null
}

interface DuAn {
  tep: Map<string, string>
  program: ts.Program
  checker: ts.TypeChecker
  sf: (rel: string) => ts.SourceFile
}

/** Chương trình CHỈ gồm tệp của kho (không `lib`, không gói ngoài) — đủ để tra ký hiệu + kiểu literal xuyên tệp. */
export function dungDuAn(tep: Map<string, string>): DuAn {
  const host: ts.CompilerHost = {
    getSourceFile: (ten, lang) => {
      const rel = relCua(ten)
      const text = rel === null ? undefined : tep.get(rel)
      if (rel === null || text === undefined) return undefined
      return ts.createSourceFile(ten, text, lang, true, rel.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
    },
    getDefaultLibFileName: () => `${GOC_AO}__khong_co_lib.d.ts`,
    writeFile: () => undefined,
    getCurrentDirectory: () => "/",
    getCanonicalFileName: (ten) => ten,
    useCaseSensitiveFileNames: () => true,
    getNewLine: () => "\n",
    fileExists: (ten) => {
      const rel = relCua(ten)
      return rel !== null && tep.has(rel)
    },
    readFile: (ten) => {
      const rel = relCua(ten)
      return rel === null ? undefined : tep.get(rel)
    },
    resolveModuleNameLiterals: (literals, chua) =>
      literals.map((lit) => {
        const tu = relCua(chua)
        const ra = tu === null ? null : giaiImport(lit.text, tu, tep)
        return {
          resolvedModule:
            ra === null
              ? undefined
              : { resolvedFileName: GOC_AO + ra, extension: ra.endsWith(".tsx") ? ts.Extension.Tsx : ts.Extension.Ts },
        }
      }),
  }
  const program = ts.createProgram({
    rootNames: [...tep.keys()].map((rel) => GOC_AO + rel),
    options: {
      noLib: true,
      noEmit: true,
      types: [],
      jsx: ts.JsxEmit.Preserve,
      target: ts.ScriptTarget.ESNext,
      module: ts.ModuleKind.ESNext,
      moduleResolution: ts.ModuleResolutionKind.Bundler,
    },
    host,
  })
  const checker = program.getTypeChecker()
  return {
    tep,
    program,
    checker,
    sf: (rel) => {
      const s = program.getSourceFile(GOC_AO + rel)
      if (!s) throw new Error(`không dựng được cây cú pháp: ${rel}`)
      return s
    },
  }
}

// ───────────────────────────── R1–R5: import ─────────────────────────────

export interface ThongTinImport {
  dich: string // tệp đích (rel) hoặc đặc tả gốc khi không giải được
  ten: string[] // tên được import ("*" = import cả mô-đun)
}

export function importCua(rel: string, sf: ts.SourceFile, tep: Map<string, string>): ThongTinImport[] {
  const ra: ThongTinImport[] = []
  const them = (spec: string, ten: string[]) => ra.push({ dich: giaiImport(spec, rel, tep) ?? spec, ten })
  const visit = (node: ts.Node) => {
    if (ts.isImportDeclaration(node) && ts.isStringLiteral(node.moduleSpecifier)) {
      const ten: string[] = []
      const c = node.importClause
      if (c?.name) ten.push("default")
      if (c?.namedBindings && ts.isNamespaceImport(c.namedBindings)) ten.push("*")
      if (c?.namedBindings && ts.isNamedImports(c.namedBindings)) {
        for (const e of c.namedBindings.elements) ten.push((e.propertyName ?? e.name).text)
      }
      them(node.moduleSpecifier.text, ten)
    } else if (ts.isExportDeclaration(node) && node.moduleSpecifier && ts.isStringLiteral(node.moduleSpecifier)) {
      const ten =
        node.exportClause && ts.isNamedExports(node.exportClause)
          ? node.exportClause.elements.map((e) => (e.propertyName ?? e.name).text)
          : ["*"]
      them(node.moduleSpecifier.text, ten)
    } else if (
      ts.isCallExpression(node) &&
      (node.expression.kind === ts.SyntaxKind.ImportKeyword ||
        (ts.isIdentifier(node.expression) && node.expression.text === "require")) &&
      node.arguments.length > 0 &&
      ts.isStringLiteralLike(node.arguments[0])
    ) {
      them(node.arguments[0].text, ["*"])
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return ra
}

const bo = (rel: string) => rel.replace(/\.(ts|tsx)$/, "")

/** Tệp (rel) import mô-đun `dich` (không đuôi), lọc theo tên nếu có. */
function aiImport(bang: Map<string, ThongTinImport[]>, dich: string, theoTen?: (ten: string) => boolean): string[] {
  const ra: string[] = []
  for (const [rel, ds] of bang) {
    if (ds.some((i) => bo(i.dich) === dich && (!theoTen || i.ten.some((t) => t === "*" || theoTen(t))))) ra.push(rel)
  }
  return ra.sort()
}

/** R5 (vế hai): mã của hook menu không chứa `router.` / `redirect(` / `window.location`. */
export function hookTuDieuHuong(sf: ts.SourceFile): string[] {
  const ra: string[] = []
  const visit = (node: ts.Node) => {
    if (ts.isPropertyAccessExpression(node)) {
      if (ts.isIdentifier(node.expression) && /router$/i.test(node.expression.text)) ra.push(`router.${node.name.text}`)
      if (ts.isIdentifier(node.expression) && node.expression.text === "window" && node.name.text === "location") ra.push("window.location")
    }
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && /^(redirect|permanentRedirect)$/.test(node.expression.text)) {
      ra.push(`${node.expression.text}(`)
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return ra
}

// ───────────────────────────── R6-d: tra giá trị ─────────────────────────────

function boVo(e: ts.Expression): ts.Expression {
  let x = e
  for (;;) {
    if (ts.isParenthesizedExpression(x) || ts.isAsExpression(x) || ts.isSatisfiesExpression(x) || ts.isNonNullExpression(x)) x = x.expression
    else if (ts.isTypeAssertionExpression(x)) x = x.expression
    else return x
  }
}

function khaiBaoCua(checker: ts.TypeChecker, e: ts.Node): ts.Declaration | undefined {
  let sym = checker.getSymbolAtLocation(e)
  if (sym && sym.flags & ts.SymbolFlags.Alias) {
    try {
      sym = checker.getAliasedSymbol(sym)
    } catch {
      return undefined
    }
  }
  return sym?.valueDeclaration ?? sym?.declarations?.[0]
}

function giaTriTraVe(checker: ts.TypeChecker, fn: ts.SignatureDeclaration, sau: number): string[] | null {
  if (ts.isArrowFunction(fn) && !ts.isBlock(fn.body)) return giaTri(checker, fn.body, sau + 1)
  const than = (fn as ts.FunctionLikeDeclaration).body
  if (!than || !ts.isBlock(than)) return null
  const tra: ts.Expression[] = []
  let thieu = false
  const visit = (n: ts.Node) => {
    if (ts.isFunctionLike(n)) return // hàm lồng: return của nó không phải của hàm này
    if (ts.isReturnStatement(n)) {
      if (n.expression) tra.push(n.expression)
      else thieu = true
    }
    ts.forEachChild(n, visit)
  }
  ts.forEachChild(than, visit)
  if (thieu || tra.length === 0) return null
  const ra: string[] = []
  for (const t of tra) {
    const v = giaTri(checker, t, sau + 1)
    if (v === null) return null
    ra.push(...v)
  }
  return [...new Set(ra)]
}

/**
 * Giá trị chuỗi CÓ THỂ của biểu thức (đủ mọi nhánh), hoặc `null` nếu không tra được. Template: phần tĩnh giữ nguyên; `${…}` ở
 * ĐẦU phải tra được; `${…}` sau phần tĩnh ⇒ `:p` (đoạn động).
 */
export function giaTri(checker: ts.TypeChecker, e0: ts.Expression, sau = 0): string[] | null {
  if (sau > 3) return null
  const e = boVo(e0)
  if (ts.isStringLiteral(e) || ts.isNoSubstitutionTemplateLiteral(e)) return [e.text]
  if (ts.isTemplateExpression(e)) {
    const duoi = e.templateSpans.map((s, i) => (i === 0 && e.head.text === "" ? "" : ":p") + s.literal.text)
    if (e.head.text !== "") return [e.head.text + duoi.join("")]
    const dau = giaTri(checker, e.templateSpans[0].expression, sau + 1)
    return dau === null ? null : dau.map((d) => d + duoi.join(""))
  }
  if (ts.isConditionalExpression(e)) {
    const a = giaTri(checker, e.whenTrue, sau)
    const b = giaTri(checker, e.whenFalse, sau)
    return a === null || b === null ? null : [...new Set([...a, ...b])]
  }
  if (ts.isIdentifier(e) || ts.isPropertyAccessExpression(e) || ts.isElementAccessExpression(e)) {
    const kieu = checker.getTypeAtLocation(e)
    const lit = (k: ts.Type): string | null => (k.isStringLiteral() ? k.value : null)
    if (kieu.isStringLiteral()) return [kieu.value]
    if (kieu.isUnion() && kieu.types.every((k) => lit(k) !== null)) return kieu.types.map((k) => lit(k) as string)
    const kb = khaiBaoCua(checker, ts.isElementAccessExpression(e) ? e.argumentExpression : e)
    if (!kb) return null
    if (ts.isVariableDeclaration(kb) && kb.initializer && ts.getCombinedNodeFlags(kb) & ts.NodeFlags.Const) {
      return giaTri(checker, kb.initializer, sau + 1)
    }
    if (ts.isPropertyAssignment(kb)) return giaTri(checker, kb.initializer, sau + 1)
    return null
  }
  if (ts.isCallExpression(e)) {
    const kb = khaiBaoCua(checker, e.expression)
    if (!kb) return null
    if (ts.isFunctionDeclaration(kb) || ts.isMethodDeclaration(kb)) return giaTriTraVe(checker, kb, sau)
    if (ts.isVariableDeclaration(kb) && kb.initializer) {
      const f = boVo(kb.initializer)
      if (ts.isArrowFunction(f) || ts.isFunctionExpression(f)) return giaTriTraVe(checker, f, sau)
    }
    if (ts.isPropertyAssignment(kb)) {
      const f = boVo(kb.initializer)
      if (ts.isArrowFunction(f) || ts.isFunctionExpression(f)) return giaTriTraVe(checker, f, sau)
    }
    return null
  }
  return null
}

/** Kiểu KHÔNG thể là chuỗi mở đầu bằng "/" (số, boolean, bigint) — template `${n}/…` không phải đường. */
function khongTheLaDuong(checker: ts.TypeChecker, e: ts.Expression): boolean {
  const kieu = checker.getTypeAtLocation(e)
  const f = ts.TypeFlags.NumberLike | ts.TypeFlags.BigIntLike | ts.TypeFlags.BooleanLike
  if (kieu.isUnion()) return kieu.types.every((k) => (k.flags & f) !== 0)
  return (kieu.flags & f) !== 0
}

/** ĐIỀU KIỆN DÙNG của một template (SỬA 4): chỗ cú pháp nó được dùng. */
export function dieuKienDung(node: ts.Node): string {
  let con: ts.Node = node
  let cha = node.parent
  while (cha && (ts.isParenthesizedExpression(cha) || ts.isAsExpression(cha) || ts.isSatisfiesExpression(cha))) {
    con = cha
    cha = cha.parent
  }
  if (!cha) return "goc"
  // Nhánh của `a ? x : y` / vế của `a ?? x`, `a || x`: điều kiện dùng là chỗ CẢ biểu thức được dùng (kèm vị trí nhánh).
  if (ts.isConditionalExpression(cha) && cha.condition !== con) {
    return `${cha.whenTrue === con ? "nhanh-dung" : "nhanh-sai"}>${dieuKienDung(cha)}`
  }
  if (ts.isBinaryExpression(cha) && /^(\?\?|\|\||&&)$/.test(cha.operatorToken.getText())) {
    return `ve-${cha.left === con ? "trai" : "phai"}${cha.operatorToken.getText()}>${dieuKienDung(cha)}`
  }
  if (ts.isJsxExpression(cha)) return cha.parent && ts.isJsxAttribute(cha.parent) ? `jsx:${cha.parent.name.getText()}` : "jsx-con"
  if (ts.isPropertyAssignment(cha) && cha.initializer === con) return `thuoc-tinh:${cha.name.getText()}`
  if (ts.isVariableDeclaration(cha)) return `bien:${cha.name.getText()}`
  if (ts.isCallExpression(cha) || ts.isNewExpression(cha)) {
    const i = (cha.arguments ?? ts.factory.createNodeArray()).indexOf(con as ts.Expression)
    return `doi-so:${cha.expression.getText()}#${i}`
  }
  if (ts.isReturnStatement(cha) || (ts.isArrowFunction(cha) && cha.body === con)) {
    let f: ts.Node | undefined = cha
    while (f && !ts.isFunctionLike(f)) f = f.parent
    const ten =
      f && (ts.isFunctionDeclaration(f) || ts.isMethodDeclaration(f)) && f.name
        ? f.name.getText()
        : f && f.parent && ts.isVariableDeclaration(f.parent)
          ? f.parent.name.getText()
          : f && f.parent && ts.isPropertyAssignment(f.parent)
            ? f.parent.name.getText()
            : "an-danh"
    return `tra-ve:${ten}`
  }
  if (ts.isBinaryExpression(cha)) return `phep:${cha.operatorToken.getText()}`
  if (ts.isTemplateSpan(cha)) return "trong-template"
  return ts.SyntaxKind[cha.kind]
}

// ───────────────────────────── R6: chuỗi đường ─────────────────────────────

const ROUTE_RE = /^\/[a-z]/
const BO_TIEN_TO = ["/api/", "/_next", "/static", "/images", "/icons", "/fonts", "/favicon"]
const TAI_NGUYEN = /\.(png|svg|ico|jpg|jpeg|webp|json|js|css|woff2?|pdf|xlsx|csv|txt)(\?|$)/i

export interface ChuoiDuong {
  tep: string
  dong: number
  chuoi: string
}

export interface DauBien {
  tep: string
  dong: number
  mau: string // TOÀN BỘ văn bản template (gộp khoảng trắng)
  dung: string // điều kiện dùng
  traDuoc: string[] | null
  khongPhaiDuong: boolean // đầu là số / boolean ⇒ không thể là đường
}

function laChuoiDuong(v: string): boolean {
  if (!ROUTE_RE.test(v)) return false
  if (BO_TIEN_TO.some((t) => v.startsWith(t))) return false
  if (TAI_NGUYEN.test(v)) return false
  if (v.split("?")[0].includes(" ")) return false
  return true
}

export function quetChuoi(duAn: DuAn, rel: string): { chuoi: ChuoiDuong[]; dauBien: DauBien[] } {
  const sf = duAn.sf(rel)
  const chuoi: ChuoiDuong[] = []
  const dauBien: DauBien[] = []
  const dongCua = (n: ts.Node) => sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1
  const them = (n: ts.Node, v0: string) => {
    const v = v0.trim()
    if (laChuoiDuong(v)) chuoi.push({ tep: rel, dong: dongCua(n), chuoi: v })
  }
  const visit = (node: ts.Node) => {
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) them(node, node.text)
    else if (ts.isTemplateExpression(node)) {
      const mau = node.head.text + node.templateSpans.map((s) => ":p" + s.literal.text).join("")
      them(node, mau)
      // R6-d: template MỞ ĐẦU bằng biểu thức — phần tĩnh đầu RỖNG (`${x}/…`) hoặc CHỈ "/" (`/${x}/…` — Codex L2 lượt 2 N1:
      // trước đây "/:p/…" trượt ROUTE_RE vì sau "/" không phải chữ, còn luật đầu-biến chỉ xét phần đầu rỗng ⇒ lọt cả hai lối).
      const dauTinh = node.head.text
      const duoi = mau.slice(dauTinh.length + 2)
      if (dauTinh === "/" || (dauTinh === "" && (duoi === "" || /^[/?#]/.test(duoi)))) {
        const dau = node.templateSpans[0].expression
        const tra = giaTri(duAn.checker, dau)
        const khongPhai = tra === null && khongTheLaDuong(duAn.checker, dau)
        dauBien.push({
          tep: rel,
          dong: dongCua(node),
          mau: node.getText(sf).replace(/\s+/g, " "),
          dung: dieuKienDung(node),
          traDuoc: tra,
          khongPhaiDuong: khongPhai,
        })
        if (tra) for (const v of tra) them(node, dauTinh + v + duoi)
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return { chuoi, dauBien }
}

/** Đường trang nguồn của một tệp dưới `app/` (bỏ nhóm `(…)`, `[x]` ⇒ `X`, dừng ở thư mục `_…`); ngoài `app/` ⇒ null. */
export function duongTrangNguon(rel: string): string | null {
  if (!rel.startsWith("app/")) return null
  const ra: string[] = []
  for (const s of rel.split("/").slice(1, -1)) {
    if (s.startsWith("_")) break
    if (s.startsWith("(") && s.endsWith(")")) continue
    ra.push(s.startsWith("[") ? "X" : s)
  }
  return "/" + ra.join("/")
}

const MA_BAN_GHI = /(^|&)([a-z_]*_id|id|lead|profile|invoice)=/i

export type LopMay = "CATALOG" | "N0" | "PV-5" | "PV-1" | null

/**
 * Phần ĐƯỜNG của một chuỗi (bỏ `?…` / `#…`) — Codex L2 lượt 1 SỬA 1: `:p` chỉ là ĐOẠN ĐỘNG khi đứng TRỌN một đoạn (ngay sau
 * "/" VÀ ngay trước "/", "?", "#" hoặc hết chuỗi). `:p` dán liền phần tĩnh (`/leads${q}` với q = "?stage=…", `/x/${id}-y`) KHÔNG
 * phải đoạn động: cắt tại `:p` ấy, xếp lớp theo PHẦN TĨNH đứng trước (trước đây `/leads${q}` thành `/leadsX` ⇒ N0 / PV-1 ⇒ lọt).
 */
export function phanDuong(chuoi: string): { duong: string; query: string; dong: boolean } {
  const [duong0, query = ""] = chuoi.split("?")
  let duong = duong0.split("#")[0]
  for (let i = duong.indexOf(":p"); i !== -1; i = duong.indexOf(":p", i + 2)) {
    const sau = duong.charAt(i + 2)
    if (duong.charAt(i - 1) !== "/" || (sau !== "" && sau !== "/")) {
      duong = duong.slice(0, i)
      break
    }
  }
  return { duong, query, dong: duong.includes(":p") }
}

/** Luật MÁY (không danh sách): CATALOG (bản kê), N0 (đích không thuộc mục nào), PV-5 (ở lại mục của trang nguồn), PV-1. */
export function lopMay(c: ChuoiDuong): { lop: LopMay; dich: string | null } {
  const { duong, query, dong } = phanDuong(c.chuoi)
  const chuan = duong.replace(/:p/g, "X").replace(/\/$/, "") || "/"
  const dich = findOwnerNavItem(navTargetOf(chuan))?.href ?? null
  if (c.tep === "lib/config/navigation.ts") return { lop: "CATALOG", dich }
  if (dich === null) return { lop: "N0", dich }
  const nguon = duongTrangNguon(c.tep)
  const chuNguon = nguon === null ? null : findOwnerNavItem(nguon)?.href ?? null
  if (chuNguon !== null && chuNguon === dich) return { lop: "PV-5", dich }
  if (dong || MA_BAN_GHI.test(query)) return { lop: "PV-1", dich }
  return { lop: null, dich }
}

// ───────────────────────────── danh sách ĐÓNG ─────────────────────────────

/**
 * Cặp (tệp, chuỗi, SỐ LẦN) của danh sách đóng — Codex L2 lượt 1 SỬA 2: số lần = số chỗ chuỗi ấy xuất hiện trong tệp mà luật máy
 * KHÔNG xếp được (đếm theo nút cú pháp, thứ tự quét). Lần thứ (số lần + 1) ⇒ CHƯA PHÂN LOẠI (đỏ R6); còn ít hơn ⇒ THỪA (đỏ).
 */
type Cap = readonly [tep: string, chuoi: string, soLan: number]

/** Nhóm A (§2.8.1) — mỗi cặp trỏ ca hành vi F-L2-16x (tệp L); cột cuối = số lần (SỬA 2). */
const NHOM_A: ReadonlyArray<readonly [ma: string, tep: string, chuoi: string, ca: string, soLan: number]> = [
  ["A1", "app/(dashboard)/dashboard/_components/DashboardClient.tsx", "/admin/users", "F-L2-16g", 1],
  ["A2", "app/(dashboard)/dashboard/_components/DashboardClient.tsx", "/admin/policies", "F-L2-16h", 1],
  ["A3", "app/(dashboard)/dashboard/_components/DashboardClient.tsx", "/admin/audit-logs", "F-L2-16i", 1],
  ["A4", "app/(dashboard)/dashboard/_components/DashboardClient.tsx", "/admin/monitoring", "F-L2-16j", 1],
  ["A5", "app/(dashboard)/dashboard/_components/DashboardClient.tsx", "/dashboard/officer", "F-L2-16k", 1],
  ["A6", "app/(dashboard)/dashboard/_components/SystemStatusCard.tsx", "/admin/monitoring", "F-L2-16j", 1],
  ["A7", "components/notifications/NotificationDropdown.tsx", "/notifications", "F-L2-16l", 1],
  ["A8", "components/leads/AppointmentReminder.tsx", "/leads", "F-L2-16m", 1],
  ["A9a/A9d", "app/(dashboard)/finance/_components/FinanceDashboardClient.tsx", "/finance/fees?action=calculate", "F-L2-16q[A9a], [A9d]", 2],
  ["A9b/A9g", "app/(dashboard)/finance/_components/FinanceDashboardClient.tsx", "/finance/payments", "F-L2-16q[A9b], [A9g]", 2],
  ["A9c", "app/(dashboard)/finance/_components/FinanceDashboardClient.tsx", "/finance/invoices?tab=overdue", "F-L2-16q[A9c]", 1],
  ["A9e", "app/(dashboard)/finance/_components/FinanceDashboardClient.tsx", "/finance/fees", "F-L2-16q[A9e]", 1],
  ["A9f", "app/(dashboard)/finance/_components/FinanceDashboardClient.tsx", "/finance/invoices", "F-L2-16q[A9f]", 1],
  ["A11", "app/(dashboard)/admissions/[id]/_components/tabs/TuitionTab.tsx", "/finance", "F-L2-16o", 1],
  ["A12", "app/(dashboard)/leads/pipeline/_components/PipelineClient.tsx", "/leads", "F-L2-16p", 1],
  ["A13", "components/layouts/dashboard/Header.tsx", "/dashboard", "F-L2-16c", 1],
  ["A13", "components/layouts/dashboard/Header.tsx", "/leads", "F-L2-16c", 1],
  ["A13", "components/layouts/dashboard/Header.tsx", "/admin/users", "F-L2-16c", 1],
  ["A14", "app/(dashboard)/dashboard/officer/_components/OfficerDashboardClient.tsx", "/leads?nav_source=dashboard&action=create", "F-L2-16r", 1],
  ["A15", "lib/dashboard/buildDashboardDestination.ts", "/leads?:p", "F-L2-16s", 1],
  ["A16", "lib/finance/nav-context.ts", "/finance/invoices", "F-L2-16t", 1],
  ["A17", "lib/review-sessions/messages.ts", "/quota-tables?year=:p", "F-L2-16u", 1],
  ["A18", "lib/review-sessions/messages.ts", "/admin/priority-config", "F-L2-16v", 1],
  ["A19", "app/(dashboard)/admissions/_components/CouncilHandoffButton.tsx", "/admin/council-documents/moi", "F-L2-16w", 1],
  ["A20", "app/(dashboard)/admin/pipeline/_components/PipelineClient.tsx", "/admin", "F-L2-16x", 1],
]

/**
 * Ngoại lệ có tên theo TỆP (§2.8.3; chép `chot_loai.py` FILE_RULES bản 3, bỏ những tệp luật máy đã xếp hết): một lớp cho cả tệp,
 * nhưng DANH SÁCH chuỗi + số lần CHỐT (Codex L2 lượt 1 SỬA 2 — trước đây miễn MỌI chuỗi của tệp ⇒ thêm `<Link href="/admin/users">`
 * vào thanh dưới vẫn xanh). Chuỗi mới / lần thêm ⇒ CHƯA PHÂN LOẠI (đỏ R6); chuỗi đã hết / ít lần hơn ⇒ THỪA (đỏ).
 */
const LUAT_TEP: Record<string, { lop: string; chuoi: ReadonlyArray<readonly [chuoi: string, soLan: number]> }> = {
  // bảng nhãn breadcrumb / tiêu đề — không phải lối vào
  "lib/navigation/routes.ts": {
    lop: "S6",
    chuoi: [
      ["/admin/organization", 2], ["/admin/pipeline", 2], ["/admin/policies", 2], ["/admin/users", 2], ["/dashboard", 4],
      ["/finance/fees/[feeId]", 1], ["/finance/invoices", 2], ["/finance/invoices/[invoiceId]", 1], ["/leads", 3],
      ["/leads/[id]", 1], ["/leads/pipeline", 2], ["/notifications", 2],
      // `PATHS_WITHOUT_PAGE`: bậc không có trang — để breadcrumb KHÔNG thành liên kết
      ["/admin/notification-rules/[id]", 1], ["/dashboard/drilldown", 1], ["/review-sessions/[sessionId]/runs", 1],
    ],
  },
  // trang nhà theo vai (đích sau đăng nhập). Owner 05-12-2026 (a): bảng đổi MỘT hàng — Quản lý `/dashboard` → `/dashboard/officer` ⇒
  // chỉ chốt lại SỐ LẦN (`/dashboard` 3 → 2: bí danh + Admin; `/dashboard/officer` 1 → 2: cán bộ + Quản lý); không thêm chuỗi, không đổi lớp.
  "lib/auth/home-path.ts": {
    lop: "PV-4",
    chuoi: [["/ctv", 1], ["/dashboard", 2], ["/dashboard/officer", 2], ["/finance", 1], ["/notifications", 1]],
  },
  // "Về trang chủ" trên màn lỗi
  "components/common/error-screen/messages.ts": { lop: "PV-4", chuoi: [["/dashboard", 1]] },
  // tầng chặn máy chủ — không phải lối giao diện. L3b C1: tiền tố `/admin`, `/finance` dời sang `lib/auth/route-access.ts`.
  "proxy.ts": { lop: "PV-7", chuoi: [["/dashboard", 3]] },
  // L3b C1 — tiền tố khu quản trị / tài chính của lớp đường dùng chung (proxy + menu): khoá so khớp, không render lối nào.
  // NỢ-1 sau L3b: thêm khoá của bảng "đường chỉ một nhóm vai" (`OFFICER_COLLABORATORS_PATH` — "CTV của tôi", chỉ Cán bộ): cũng khoá
  // so khớp (proxy / menu / trang đọc hằng này), không phải lối vào.
  "lib/auth/route-access.ts": { lop: "PV-7", chuoi: [["/admin", 1], ["/dashboard/officer/collaborators", 1], ["/finance", 1]] },
  // bảng ưu tiên chọn mục — mục đã qua useVisibleNavigation
  "components/layouts/dashboard/MobileBottomNav.tsx": {
    lop: "PV-7",
    chuoi: [
      ["/admissions", 2], ["/ctv", 2], ["/dashboard", 4], ["/dashboard/officer", 4], ["/finance", 2], ["/leads", 2],
      ["/notifications", 3],
    ],
  },
  // trang nhà mặc định; mục gần đây lọc qua useVisibleNavigation
  "hooks/useRecentPages.ts": { lop: "PV-7", chuoi: [["/dashboard", 1]] },
  // chuyển hướng phía máy chủ khi lỗi phiên
  "lib/api/server.ts": { lop: "PV-3", chuoi: [["/dashboard", 1]] },
  // đích mặc định sau làm mới phiên
  "app/session-refresh/SessionRefreshBootstrap.tsx": { lop: "PV-3", chuoi: [["/dashboard", 1]] },
  // href do máy chủ đề xuất cho thẻ — bảng dự phòng
  "hooks/finance/useFinanceDashboard.ts": {
    lop: "PV-8",
    chuoi: [["/finance/fees?status=pending", 1], ["/finance/invoices?tab=overdue", 1], ["/finance/payments?status=pending", 1]],
  },
  // ở lại mục Luật thông báo
  "components/admin/notifications/NotificationRuleEditor.tsx": { lop: "PV-5", chuoi: [["/admin/notification-rules", 1]] },
  "components/admin/notifications/NotificationRuleList.tsx": { lop: "PV-5", chuoi: [["/admin/notification-rules/new", 1]] },
  // ở lại mục Chiến dịch SMS
  "components/sms/admin/campaigns/SmsCampaignWorkspace.tsx": { lop: "PV-5", chuoi: [["/admin/sms/campaigns", 1]] },
  // ở lại trang Cấu hình tuyển sinh
  "hooks/admissions/useAdmissionConfigState.ts": {
    lop: "PV-5",
    chuoi: [
      ["/admin/admission-config", 1], ["/admin/admission-config?:p", 1], ["/admin/admission-config?phase=1&step=:p", 1],
      ["/admin/admission-config?phase=2&step=:p", 1],
    ],
  },
  // tệp dùng chung của mục Phiên xét tuyển
  "lib/review-sessions/url.ts": { lop: "PV-5", chuoi: [["/review-sessions", 1], ["/review-sessions?:p", 1]] },
}

/** Ngoại lệ có tên theo cặp (tệp, chuỗi, số lần) — không số dòng (§2.8.3; `chot_loai.py` LINE_RULES bản 3 + chuỗi mới của mã L2). */
const NGOAI_LE: Record<string, ReadonlyArray<Cap>> = {
  // Trang chỉ chuyển hướng / chuyển hướng sau thao tác (đích là kết quả của chính luồng, không phải lối menu).
  "PV-3": [
    ["app/(dashboard)/admin/page.tsx", "/admin/organization", 1],
    ["app/(dashboard)/admin/quota-tables/page.tsx", "/quota-tables", 1],
    ["app/(dashboard)/admin/sms/page.tsx", "/admin/sms/campaigns", 1],
    ["app/(dashboard)/reports/admissions-weekly/page.tsx", "/reports/admission-overview", 1],
    ["app/(dashboard)/finance/payments/page.tsx", "/finance/invoices?:p", 1],
    // SỬA 1 (Codex L2 lượt 1): `/finance/invoices${qs ? … : ""}` trước đây thành `/finance/invoicesX` ⇒ PV-5 (lọt luật máy). Đích
    // của trang cũ `/finance/fees` chỉ chuyển hướng (`page.tsx` gọi hàm này; bảng bí danh `/finance/fees` → `/finance/invoices`).
    ["app/(dashboard)/finance/fees/redirect-target.ts", "/finance/invoices:p", 1],
    ["app/(dashboard)/admissions/create/page.tsx", "/leads", 1],
    ["hooks/admissions/useAdmissions.ts", "/admissions", 1],
  ],
  // Trang nhà / logo / mẩu "Trang chủ" — đích luôn mở cho người đã đăng nhập.
  "PV-4": [
    ["components/layouts/dashboard/AppSidebar.tsx", "/dashboard", 2],
    ["components/common/Breadcrumbs.tsx", "/dashboard", 1],
  ],
  // Đường dẫn xuống chi tiết dựng từ dữ liệu của chính trang tổng quan.
  "PV-6": [
    ["lib/dashboard/buildDashboardDestination.ts", "/dashboard/drilldown/consultations?:p", 1],
    ["lib/dashboard/buildDashboardDestination.ts", "/dashboard/drilldown/transitions?:p", 1],
    ["lib/dashboard/buildDashboardDestination.ts", "/dashboard/drilldown/cohorts?:p", 1],
  ],
  // Khoá so khớp (huy hiệu theo href; bảng bí danh) — không render lối nào.
  "PV-7": [
    ["components/layouts/dashboard/AppSidebar.tsx", "/notifications", 1],
    ["components/layouts/dashboard/AppSidebar.tsx", "/finance/invoices", 1],
    ["components/layouts/dashboard/AppSidebar.tsx", "/finance", 1],
    ["lib/navigation/visibility.ts", "/admin", 1],
    ["lib/navigation/visibility.ts", "/admin/organization", 1],
    ["lib/navigation/visibility.ts", "/admin/quota-tables", 1],
    ["lib/navigation/visibility.ts", "/quota-tables", 1],
    ["lib/navigation/visibility.ts", "/admin/sms", 1],
    ["lib/navigation/visibility.ts", "/admin/sms/campaigns", 1],
    ["lib/navigation/visibility.ts", "/reports/admissions-weekly", 1],
    ["lib/navigation/visibility.ts", "/reports/admission-overview", 1],
    ["lib/navigation/visibility.ts", "/finance/fees", 1],
    ["lib/navigation/visibility.ts", "/finance/invoices", 2],
    ["lib/navigation/visibility.ts", "/finance/payments", 1],
  ],
}

/** MỌI dòng danh sách đóng, một dạng: (nguồn, lớp, tệp, chuỗi, số lần). */
interface DongDong {
  nguon: string // mã nhóm A, lớp NGOAI_LE, hoặc "LUAT_TEP"
  lop: string
  tep: string
  chuoi: string
  soLan: number
}

export function cacDongDanhSach(): DongDong[] {
  const ra: DongDong[] = []
  for (const [ma, tep, chuoi, , soLan] of NHOM_A) ra.push({ nguon: ma, lop: "A", tep, chuoi, soLan })
  for (const [lop, ds] of Object.entries(NGOAI_LE)) for (const [tep, chuoi, soLan] of ds) ra.push({ nguon: lop, lop, tep, chuoi, soLan })
  for (const [tep, { lop, chuoi }] of Object.entries(LUAT_TEP)) {
    for (const [c, soLan] of chuoi) ra.push({ nguon: "LUAT_TEP", lop, tep, chuoi: c, soLan })
  }
  return ra
}

/**
 * R6-d — template mở đầu bằng biểu thức KHÔNG tra được, ĐÃ XÉT: khoá theo (tệp, TOÀN BỘ mẫu, điều kiện dùng) + lớp + lý do.
 * SỐ LẦN = số dòng trùng khoá (Codex L2 lượt 2 N1 — `dauBienChuaXet` / `danhSachThua`). Trần 55 dòng (kế hoạch R-L2-12): vượt
 * ⇒ dừng, báo.
 */
const DAU_BIEN_DA_XET: ReadonlyArray<readonly [tep: string, mau: string, dung: string, lop: string, lyDo: string]> = [
  ["app/(dashboard)/admin/admission-config/_components/Phase3Config/QuotaMatrix/PathDetailDrawer.tsx", "`${pathname}?${qs}`", "nhanh-dung>doi-so:router.replace#0", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["app/(dashboard)/admin/admission-config/_components/Phase3Config/useAcademicInfoUrlSync.ts", "`${pathname}?${qs}`", "nhanh-dung>doi-so:router.replace#0", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["app/(dashboard)/admin/council-documents/_components/display.ts", "`${m[3]}/${m[2]}/${m[1]}`", "nhanh-dung>tra-ve:formatDate", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/admissions/[id]/_components/priority/UtEvidenceCards.tsx", "`${API_BASE_URL}/api/admissions/${profile.id}/documents/${docItem.document_id}/download`", "jsx:href", "API", "đích là API máy chủ (/api/…), không phải trang"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/DocumentsTab.tsx", "`${API_BASE_URL}/api/admissions/${profile.id}/documents/${documentId}/download`", "bien:url", "API", "đích là API máy chủ (/api/…), không phải trang"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/DocumentsTab.tsx", "`${recordedCount}/${total}`", "jsx:value", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/DocumentsTab.tsx", "`${mandatorySatisfiedCount}/${mandatoryDocs.length}`", "nhanh-dung>jsx:value", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/DocumentsTab.tsx", "`${satisfiedCount}/${total}`", "nhanh-sai>jsx:value", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/DocumentsTab.tsx", "`${state.recordedFormatLabel}`", "nhanh-dung>jsx-con", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/executive-summary/DocumentChecklist.tsx", "`${API_BASE_URL}/api/admissions/${profileId}/documents/${documentId}/download`", "tra-ve:getDocumentUrl", "API", "đích là API máy chủ (/api/…), không phải trang"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/executive-summary/DocumentReviewCard.tsx", "`${submitted}/${mandatory} đã nộp`", "nhanh-sai>bien:primary", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/executive-summary/ScoreReviewCard.tsx", "`${completeCount}/${total} NV đủ điểm`", "nhanh-dung>phep:=", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/executive-summary/ScoreReviewCard.tsx", "`${passedCount}/${total} NV đạt sàn`", "nhanh-dung>nhanh-sai>phep:=", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/finalize/ReadinessHero.tsx", "`${stats.submitted_count}/${stats.mandatory_count} đã nộp`", "nhanh-sai>nhanh-sai>bien:docMetric", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/finalize/SectionReview.tsx", "`${complete}/${choices.length} NV đủ điểm`", "tra-ve:resolveDetail", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/admissions/[id]/_components/tabs/finalize/SectionReview.tsx", "`${s.submitted_count}/${s.mandatory_count} tài liệu`", "nhanh-sai>tra-ve:resolveDetail", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/dashboard/officer/_components/OfficerDashboardClient.tsx", "`${window.location.pathname}?${qs}`", "nhanh-dung>bien:newUrl", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["app/(dashboard)/dashboard/officer/_components/OfficerDashboardClient.tsx", "`${window.location.pathname}?${qs}`", "nhanh-dung>bien:newUrl", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["app/(dashboard)/dashboard/officer/_components/OfficerDashboardClient.tsx", "`${actual}/${target}`", "thuoc-tinh:label", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/dashboard/officer/_components/OfficerDashboardClient.tsx", "`${actual}/${target}`", "thuoc-tinh:label", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/finance/invoices/[invoiceId]/_components/OnlinePaymentDialog.tsx", "`${window.location.origin}/finance/payments/return`", "bien:returnUrl", "PV-3", "URL trả về của cổng thanh toán (máy chủ ngoài gọi lại) — không phải lối menu"],
  ["app/(dashboard)/finance/invoices/_components/InvoiceListClient.tsx", "`${window.location.pathname}?${qs}`", "nhanh-dung>doi-so:window.history.replaceState#2", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["app/(dashboard)/finance/_components/FinanceDashboardClient.tsx", "`${stats.overdue_amount}`", "nhanh-dung>jsx:description", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/quota-tables/_components/QuotaTablesClient.tsx", "`${current.person}#${current.year}`", "jsx:key", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["app/(dashboard)/reports/admission-overview/_components/useOverviewUrlState.ts", "`${pathname}?${qs}`", "nhanh-dung>bien:url", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["app/(dashboard)/review-sessions/[sessionId]/runs/[runId]/page.tsx", "`${sessionId}/${runId}`", "jsx:key", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["components/admin/CommunePicker.tsx", "`${c.id}`", "jsx:value", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["components/admissions/VnSchoolPicker.tsx", "`${school.id}`", "jsx:value", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["components/common/form/DateTimePicker.tsx", "`${day}/${month}/${year} ${formatTwoDigits(hour12)}:${min} ${period}`", "tra-ve:an-danh", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["components/documents/PriorityEvidenceUploadCell.tsx", "`${API_BASE_URL}/api/admissions/${profile.id}/documents/${docItem.document_id}/download`", "jsx:href", "API", "đích là API máy chủ (/api/…), không phải trang"],
  ["components/officer/dashboard/OfficerDistributionPanel.tsx", "`${e.eff_util_pct}`", "jsx:value", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["components/ui/form.tsx", "`${formDescriptionId}`", "nhanh-dung>jsx:aria-describedby", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["contexts/DashboardDateContext.tsx", "`${window.location.pathname}?${qs}`", "nhanh-dung>bien:newUrl", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["hooks/admissions/useAdmissionsFilter.ts", "`${pathname}?${qs}`", "nhanh-dung>bien:newUrl", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["hooks/finance/useInvoicesFilter.ts", "`${pathname}?${qs}`", "nhanh-dung>bien:newUrl", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["hooks/useLeadsFilter.ts", "`${pathname}?${queryString}`", "nhanh-dung>bien:newUrl", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["lib/api/audit-logs.ts", "`${basePath}?${queryString}`", "nhanh-dung>bien:url", "API", "đích là API máy chủ (/api/…), không phải trang"],
  ["lib/api/review-sessions.ts", "`${runsPath(sessionId)}/${runId}`", "tra-ve:reviewRunLocationPath", "API", "đích là API máy chủ (/api/…), không phải trang"],
  ["lib/api/review-sessions.ts", "`${runsPath(sessionId)}/${runId}/rows`", "doi-so:api.get#0", "API", "đích là API máy chủ (/api/…), không phải trang"],
  ["lib/auth/login-redirect.ts", "`${p}/`", "doi-so:normalizedPath.startsWith#0", "PV-7", "so tiền tố đường (khoá so khớp), không render lối"],
  ["lib/document-review/cross-queue.ts", "`${m[3]}/${m[2]}/${m[1]}`", "nhanh-dung>tra-ve:formatIsoDateVN", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["lib/navigation/routes.ts", "`${currentPath}/${segment}`", "nhanh-sai>phep:=", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["lib/navigation/routes.ts", "`/${segment}`", "nhanh-dung>phep:=", "TRANG-HIEN-TAI", "ở lại trang đang xem (đổi query / mẩu breadcrumb của chính đường hiện tại)"],
  ["lib/review-sessions/url.ts", "`${base}?${parts.join(\"&\")}`", "nhanh-dung>tra-ve:reviewRunRowsHref", "PV-1", "base = reviewRunHref(phiên, lượt) — trang chi tiết bản ghi; vượt độ sâu tra 3"],
  ["lib/utils/vn-date.ts", "`${dateStr.slice(8, 10)}/${dateStr.slice(5, 7)}`", "tra-ve:dmVN", "KHONG-PHAI-DUONG", "số đếm / ngày / mã phần tử / khoá React — không phải đường"],
  ["lib/utils.ts", "`${API_BASE_URL}/${cleanPath}`", "tra-ve:getAvatarUrl", "API", "đích là API máy chủ (/api/…), không phải trang"],
]

// ───────────────────────────── R6-c: trang chỉ chuyển hướng ─────────────────────────────

/** Trang `app/**\/page.tsx` mà hàm xuất mặc định gọi `redirect(...)` KHÔNG điều kiện (câu lệnh cấp thân hàm) ⇒ đích tĩnh. */
export function trangChuyenHuong(duAn: DuAn): Map<string, string> {
  const ra = new Map<string, string>()
  for (const rel of duAn.tep.keys()) {
    if (!rel.startsWith("app/") || !/\/page\.tsx$|^app\/page\.tsx$/.test(rel)) continue
    const sf = duAn.sf(rel)
    for (const st of sf.statements) {
      if (!ts.isFunctionDeclaration(st) || !st.body) continue
      const mods = ts.getModifiers(st) ?? []
      if (!mods.some((m) => m.kind === ts.SyntaxKind.DefaultKeyword)) continue
      for (const cau of st.body.statements) {
        if (!ts.isExpressionStatement(cau)) continue
        const goi = boVo(cau.expression)
        if (!ts.isCallExpression(goi) || !ts.isIdentifier(goi.expression) || goi.expression.text !== "redirect") continue
        const doiSo = goi.arguments[0]
        let dich: string | null = null
        if (doiSo && ts.isTemplateExpression(boVo(doiSo))) dich = (boVo(doiSo) as ts.TemplateExpression).head.text
        else if (doiSo) dich = giaTri(duAn.checker, doiSo)?.[0] ?? null
        if (dich === null) continue
        const tinh = dich.split(/[?#]/)[0].split(":p")[0]
        const trang = duongTrangNguon(rel.replace(/page\.tsx$/, "x/page.tsx"))?.replace(/\/x$/, "") || "/"
        ra.set(trang === "" ? "/" : trang, tinh)
      }
    }
  }
  return ra
}

// ───────────────────────────── phân tích cả kho ─────────────────────────────

export interface KetQua {
  soTep: number
  imports: Map<string, ThongTinImport[]>
  /** `vuotHan`: cặp (tệp, chuỗi) CÓ trong danh sách đóng nhưng đây là lần vượt số lần đã chốt (SỬA 2) ⇒ `lop = null`. */
  chuoi: Array<ChuoiDuong & { lop: string | null; dich: string | null; vuotHan: boolean }>
  dauBien: DauBien[]
  chuyenHuong: Map<string, string>
}

export function phanTich(duAn: DuAn): KetQua {
  const imports = new Map<string, ThongTinImport[]>()
  const chuoi: KetQua["chuoi"] = []
  const dauBien: DauBien[] = []
  const han = new Map<string, DongDong>()
  for (const d of cacDongDanhSach()) {
    const k = `${d.tep}\u0000${d.chuoi}`
    if (!han.has(k)) han.set(k, d) // trùng hai dòng ⇒ `danhSachThua` báo
  }
  const daDung = new Map<string, number>()
  for (const rel of duAn.tep.keys()) {
    imports.set(rel, importCua(rel, duAn.sf(rel), duAn.tep))
    const q = quetChuoi(duAn, rel)
    dauBien.push(...q.dauBien)
    for (const c of q.chuoi) {
      const m = lopMay(c)
      const k = `${c.tep}\u0000${c.chuoi}`
      let lop: string | null = m.lop
      let vuotHan = false
      if (lop === null) {
        const d = han.get(k)
        const lan = (daDung.get(k) ?? 0) + 1
        daDung.set(k, lan)
        if (d !== undefined && lan <= d.soLan) lop = d.lop
        else vuotHan = d !== undefined
      }
      chuoi.push({ ...c, lop, dich: m.dich, vuotHan })
    }
  }
  return { soTep: duAn.tep.size, imports, chuoi, dauBien, chuyenHuong: trangChuyenHuong(duAn) }
}

function khoaDauBien(d: Pick<DauBien, "tep" | "mau" | "dung">): string {
  return `${d.tep}\u0000${d.mau}\u0000${d.dung}`
}

/**
 * SỐ LẦN đã chốt của mỗi khoá (tệp, mẫu, điều kiện dùng) = số DÒNG trùng khoá trong `DAU_BIEN_DA_XET` (Codex L2 lượt 2 N1 — như
 * SỬA 2 lượt 1 cho danh sách đóng chuỗi: trước đây khoá là TẬP ⇒ chép thêm một `${pathname}?${qs}` cùng tệp vẫn xanh).
 */
function soLanDaXet(): Map<string, number> {
  const ra = new Map<string, number>()
  for (const [tep, mau, dung] of DAU_BIEN_DA_XET) {
    const k = khoaDauBien({ tep, mau, dung })
    ra.set(k, (ra.get(k) ?? 0) + 1)
  }
  return ra
}

/** Template đầu biến cần xét (không tra được, không phải số). */
const canXet = (d: DauBien) => d.traDuoc === null && !d.khongPhaiDuong

/** Template đầu biến cần xét mà chưa xét — hoặc VƯỢT số lần đã chốt của khoá (lần thứ N+1 theo thứ tự quét) ⇒ vi phạm. */
export function dauBienChuaXet(ds: DauBien[]): DauBien[] {
  const con = soLanDaXet()
  return ds.filter((d) => {
    if (!canXet(d)) return false
    const k = khoaDauBien(d)
    const lai = con.get(k) ?? 0
    if (lai === 0) return true
    con.set(k, lai - 1)
    return false
  })
}

// ───────────────────────────── danh sách luật R1–R5 ─────────────────────────────

const R1_CHO_PHEP = ["hooks/useAppNavigation.ts", "lib/navigation/visibility.ts"]
const R2_CHO_PHEP = ["hooks/useVisibleNavigation.ts"]
const R3_CHO_PHEP = ["hooks/useAppNavigation.ts", "hooks/useVisibleNavigation.ts"]
const LOI_S = [
  "components/layouts/dashboard/AppSidebar.tsx", // S1
  "components/layouts/dashboard/MobileBottomNav.tsx", // S2
  "components/layouts/dashboard/Header.tsx", // S3 + A13
  "hooks/useCommandPalette.ts", // S4
  "hooks/useRecentPages.ts", // S5
  "components/common/Breadcrumbs.tsx", // S6
  "hooks/useNavPathGate.ts",
]
const BOC_CONG = ["components/common/NavGatedLink.tsx", "hooks/finance/useFinanceReturn.ts"]
const TIEU_THU_A = [
  "app/(dashboard)/dashboard/_components/DashboardClient.tsx",
  "app/(dashboard)/dashboard/_components/SystemStatusCard.tsx",
  "components/notifications/NotificationDropdown.tsx",
  "components/leads/AppointmentReminder.tsx",
  "app/(dashboard)/finance/_components/FinanceDashboardClient.tsx",
  "app/(dashboard)/admissions/[id]/_components/tabs/TuitionTab.tsx",
  "app/(dashboard)/leads/pipeline/_components/PipelineClient.tsx",
  "app/(dashboard)/dashboard/officer/_components/OfficerDashboardClient.tsx",
  "components/officer/dashboard/KPICardsGrid.tsx",
  "components/officer/FunnelChart.tsx",
  "components/officer/FunnelTable.tsx",
  "app/(dashboard)/finance/fees/[feeId]/_components/FeeDetailClient.tsx",
  "app/(dashboard)/finance/invoices/[invoiceId]/_components/InvoiceDetailClient.tsx",
  "app/(dashboard)/review-sessions/_components/CreateReviewSessionDialog.tsx",
  "app/(dashboard)/review-sessions/_components/ReviewSessionDetailClient.tsx",
  "app/(dashboard)/review-sessions/_components/ReviewRunTrackerBand.tsx",
  "app/(dashboard)/admissions/_components/CouncilHandoffButton.tsx",
  "app/(dashboard)/admin/pipeline/_components/PipelineClient.tsx",
]
const HOOK_MENU = ["hooks/useNavigationPermissions.ts", "hooks/useVisibleNavigation.ts", "hooks/useNavPathGate.ts"]
const CAM_TRONG_AUTH = ["hooks/useNavigationPermissions", "hooks/useVisibleNavigation", "hooks/useNavPathGate", "lib/api/navigation"]

export function kiemR1R5(kq: KetQua, duAn: DuAn): string[] {
  const loi: string[] = []
  const ngoai = (ds: string[], cho: string[], luat: string) => {
    for (const t of ds) if (!cho.includes(t)) loi.push(`${luat}: ${t}`)
  }
  ngoai(aiImport(kq.imports, "lib/config/navigation"), R1_CHO_PHEP, "R1 import lib/config/navigation")
  ngoai(aiImport(kq.imports, "hooks/useAppNavigation"), R2_CHO_PHEP, "R2 import useAppNavigation")
  ngoai(
    aiImport(kq.imports, "lib/navigation/visibility", (t) => t.startsWith("filterNavigation")),
    R3_CHO_PHEP,
    "R3 import filterNavigation*",
  )
  const coImport = (tep: string, dich: string) => (kq.imports.get(tep) ?? []).some((i) => bo(i.dich) === dich)
  for (const t of LOI_S) if (!coImport(t, "hooks/useVisibleNavigation")) loi.push(`R4 thiếu import useVisibleNavigation: ${t}`)
  for (const t of BOC_CONG) if (!coImport(t, "hooks/useNavPathGate")) loi.push(`R4 lớp bọc cổng thiếu useNavPathGate: ${t}`)
  for (const t of TIEU_THU_A) {
    const qua = coImport(t, "hooks/useNavPathGate") || BOC_CONG.some((b) => coImport(t, bo(b)))
    if (!qua) loi.push(`R4 tệp nhóm A không đi qua cổng: ${t}`)
  }
  for (const [tep, ds] of kq.imports) {
    if (tep !== "proxy.ts" && !tep.startsWith("lib/auth/")) continue
    for (const i of ds) if (CAM_TRONG_AUTH.includes(bo(i.dich))) loi.push(`R5 ${tep} import ${bo(i.dich)}`)
  }
  for (const h of HOOK_MENU) for (const v of hookTuDieuHuong(duAn.sf(h))) loi.push(`R5 ${h} chứa ${v}`)
  return loi
}

// ───────────────────────────── R7 (L3b, F-L3b-1): mục menu ĐÓNG ─────────────────────────────

/** D7 (kế hoạch L3b bản 2 §3) — ĐÚNG 8 trường của `NavItem`, xếp theo thứ tự chữ. */
export const TRUONG_NAV_ITEM = ["badge", "children", "excludePaths", "href", "icon", "keywords", "label", "matchPath"] as const
/** Khoá của luật vai / cờ cũ — không đối tượng nào trong tệp bản kê được mang (kể cả cấp nhóm). */
const KHOA_CAM_R7 = ["roles", "excludeRoles", "serverFlag"]
/** Tên của chuỗi lọc cũ (trước L3b) — mã ứng dụng không khai báo lại, không import. */
const TEN_CU_R7 = [
  "canSeeNavItem",
  "filterNavigation",
  "filterNavigationByRole",
  "filterNavigationByServerFlags",
  "navigationHasFlag",
  "ServerFlagState",
  "ALL_FLAGS_OFF",
  "ServerNavFlag",
  "useServerFlagNavigation",
]
const TEP_CU_R7 = ["hooks/useServerFlagNavigation.ts", "hooks/useServerFlagNavigation.tsx"]

/** Tên khoá của một phần tử đối tượng literal / thành viên kiểu; trải ⇒ `...trải`; khoá tính không phải chuỗi ⇒ `[tính]`. */
function tenKhoa(p: ts.Node): string {
  if (ts.isSpreadAssignment(p)) return "...trải"
  const n = (p as ts.Node & { name?: ts.PropertyName }).name
  if (n === undefined) return "?"
  if (ts.isIdentifier(n) || ts.isPrivateIdentifier(n) || ts.isStringLiteralLike(n) || ts.isNumericLiteral(n)) return n.text
  if (ts.isComputedPropertyName(n) && ts.isStringLiteralLike(n.expression)) return n.expression.text
  return "[tính]"
}

/** Trường của `interface NavItem` (xếp chữ; có `extends` ⇒ thêm "extends"); không thấy interface ⇒ `null`. */
export function truongNavItem(sf: ts.SourceFile): string[] | null {
  let ra: string[] | null = null
  const visit = (n: ts.Node) => {
    if (ts.isInterfaceDeclaration(n) && n.name.text === "NavItem") {
      ra = [...n.members.map(tenKhoa), ...(n.heritageClauses ?? []).map(() => "extends")].sort()
    }
    ts.forEachChild(n, visit)
  }
  visit(sf)
  return ra
}

/** Đối tượng literal mục menu (có `href` hoặc `label`, MỌI cấp) mang khoá ngoài 8 trường; đối tượng khác mang khoá cấm. */
export function khoaLaMucMenu(sf: ts.SourceFile): string[] {
  const ra: string[] = []
  const visit = (n: ts.Node) => {
    if (ts.isObjectLiteralExpression(n)) {
      const khoa = n.properties.map(tenKhoa)
      const dong = sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1
      const laMuc = khoa.includes("href") || khoa.includes("label")
      for (const k of khoa) {
        const sai = laMuc ? !(TRUONG_NAV_ITEM as readonly string[]).includes(k) : KHOA_CAM_R7.includes(k)
        if (sai) ra.push(`${k} (dòng ${dong})`)
      }
    }
    ts.forEachChild(n, visit)
  }
  visit(sf)
  return ra
}

/** Số đối tượng literal mục menu (có `href`) — neo chống xanh rỗng của R7. */
export function demMucMenu(sf: ts.SourceFile): number {
  let dem = 0
  const visit = (n: ts.Node) => {
    if (ts.isObjectLiteralExpression(n) && n.properties.map(tenKhoa).includes("href")) dem += 1
    ts.forEachChild(n, visit)
  }
  visit(sf)
  return dem
}

/** Tên được KHAI BÁO trong tệp (hàm, biến, kiểu, interface, lớp, enum — mọi cấp). */
function tenKhaiBao(sf: ts.SourceFile): string[] {
  const ra: string[] = []
  const visit = (n: ts.Node) => {
    if (
      (ts.isFunctionDeclaration(n) ||
        ts.isTypeAliasDeclaration(n) ||
        ts.isInterfaceDeclaration(n) ||
        ts.isClassDeclaration(n) ||
        ts.isEnumDeclaration(n)) &&
      n.name
    ) {
      ra.push(n.name.text)
    } else if (ts.isVariableDeclaration(n) && ts.isIdentifier(n.name)) {
      ra.push(n.name.text)
    }
    ts.forEachChild(n, visit)
  }
  visit(sf)
  return ra
}

export function kiemR7(kq: KetQua, duAn: DuAn): string[] {
  const loi: string[] = []
  const truong = duAn.tep.has("types/navigation.ts") ? truongNavItem(duAn.sf("types/navigation.ts")) : null
  if (truong === null) loi.push("R7 không thấy `interface NavItem` ở types/navigation.ts")
  else if (truong.join(",") !== TRUONG_NAV_ITEM.join(",")) {
    loi.push(`R7 NavItem có [${truong.join(", ")}] — phải ĐÚNG [${TRUONG_NAV_ITEM.join(", ")}]`)
  }
  if (!duAn.tep.has("lib/config/navigation.ts")) loi.push("R7 không thấy lib/config/navigation.ts")
  else for (const k of khoaLaMucMenu(duAn.sf("lib/config/navigation.ts"))) loi.push(`R7 lib/config/navigation.ts khoá ${k}`)
  for (const t of TEP_CU_R7) if (duAn.tep.has(t)) loi.push(`R7 tệp chuỗi lọc cũ còn: ${t}`)
  for (const [tep, ds] of kq.imports) {
    for (const i of ds) {
      for (const ten of i.ten) if (TEN_CU_R7.includes(ten)) loi.push(`R7 ${tep} import ${ten}`)
      if (bo(i.dich) === "hooks/useServerFlagNavigation") loi.push(`R7 ${tep} import hooks/useServerFlagNavigation`)
    }
  }
  for (const rel of duAn.tep.keys()) {
    for (const ten of tenKhaiBao(duAn.sf(rel))) if (TEN_CU_R7.includes(ten)) loi.push(`R7 ${rel} khai báo ${ten}`)
  }
  return loi
}

export function chuaPhanLoai(kq: KetQua): string[] {
  return kq.chuoi
    .filter((c) => c.lop === null)
    .map((c) =>
      c.vuotHan
        ? `${c.tep}:${c.dong} "${c.chuoi}" (đích ${c.dich}) — VƯỢT số lần đã chốt của danh sách đóng: lần thêm phải qua cổng hoặc chốt lại`
        : `${c.tep}:${c.dong} "${c.chuoi}" (đích ${c.dich}) — lớp đề xuất: nhóm A hoặc ngoại lệ có tên`,
    )
}

/**
 * Dòng danh sách đóng: còn ÍT lần hơn số đã chốt (0 lần = không còn khớp), khớp chuỗi mà luật máy đã xếp lớp (hai lớp), trùng
 * hai dòng, số lần không hợp lệ ⇒ vi phạm "đúng một lớp". Lần VƯỢT số đã chốt do `chuaPhanLoai` báo (SỬA 2).
 */
export function danhSachThua(kq: KetQua): string[] {
  const loi: string[] = []
  const dem = new Map<string, number>()
  for (const c of kq.chuoi) {
    if (lopMay(c).lop !== null) continue
    const k = `${c.tep}\u0000${c.chuoi}`
    dem.set(k, (dem.get(k) ?? 0) + 1)
  }
  const may = new Set(kq.chuoi.filter((c) => lopMay(c).lop !== null).map((c) => `${c.tep}\u0000${c.chuoi}`))
  const daGap = new Set<string>()
  for (const d of cacDongDanhSach()) {
    const k = `${d.tep}\u0000${d.chuoi}`
    const ten = `${d.nguon === "LUAT_TEP" ? `LUAT_TEP ${d.lop}` : d.nguon} (${d.tep}, "${d.chuoi}")`
    if (daGap.has(k)) loi.push(`${ten} trùng một dòng khác của danh sách đóng`)
    daGap.add(k)
    if (!Number.isInteger(d.soLan) || d.soLan < 1) loi.push(`${ten} số lần ${d.soLan} không hợp lệ`)
    const thay = dem.get(k) ?? 0
    if (may.has(k)) loi.push(`${ten} trùng luật máy — hai lớp`)
    else if (thay === 0) loi.push(`${ten} không còn khớp chuỗi nào`)
    else if (thay < d.soLan) loi.push(`${ten} chốt ${d.soLan} lần, chỉ còn ${thay} — chốt lại`)
  }
  const tepCap = new Set([...NHOM_A.map(([, t]) => t), ...Object.values(NGOAI_LE).flatMap((ds) => ds.map(([t]) => t))])
  for (const [t, { lop, chuoi }] of Object.entries(LUAT_TEP)) {
    if (tepCap.has(t)) loi.push(`LUAT_TEP ${lop} ${t} trùng tệp của danh sách cặp — chọn MỘT cách`)
    if (chuoi.length === 0) loi.push(`LUAT_TEP ${lop} ${t} danh sách chuỗi rỗng`)
  }
  const thayDb = new Map<string, number>()
  for (const d of kq.dauBien.filter(canXet)) thayDb.set(khoaDauBien(d), (thayDb.get(khoaDauBien(d)) ?? 0) + 1)
  const daBao = new Set<string>()
  const chot = soLanDaXet()
  for (const [tep, mau, dung, lop] of DAU_BIEN_DA_XET) {
    const k = khoaDauBien({ tep, mau, dung })
    if (daBao.has(k)) continue
    daBao.add(k)
    const thay = thayDb.get(k) ?? 0
    const soLan = chot.get(k) ?? 0
    if (thay === 0) loi.push(`DAU_BIEN_DA_XET ${lop} (${tep}, ${mau}, ${dung}) không còn khớp template nào`)
    else if (thay < soLan) loi.push(`DAU_BIEN_DA_XET ${lop} (${tep}, ${mau}, ${dung}) chốt ${soLan} lần, chỉ còn ${thay} — chốt lại`)
  }
  return loi
}

// ───────────────────────────── ca kiểm trên KHO THẬT ─────────────────────────────

let duAnThat: DuAn
let kqThat: KetQua

describe("F-L2-11 khoá tĩnh MỘT chuỗi lọc — kho thật", () => {
  beforeAll(() => {
    duAnThat = dungDuAn(docKho())
    kqThat = phanTich(duAnThat)
  }, 180_000)

  it("neo: ≥ 1 000 tệp; ≥ 400 chuỗi đường; ≥ 150 template đầu biến đã xét; mọi tệp trong mọi danh sách TỒN TẠI", () => {
    expect(kqThat.soTep).toBeGreaterThanOrEqual(1000)
    expect(kqThat.chuoi.length).toBeGreaterThanOrEqual(400)
    expect(kqThat.dauBien.length).toBeGreaterThanOrEqual(150)
    const tep = new Set([
      ...R1_CHO_PHEP,
      ...R2_CHO_PHEP,
      ...R3_CHO_PHEP,
      ...LOI_S,
      ...BOC_CONG,
      ...TIEU_THU_A,
      ...HOOK_MENU,
      ...NHOM_A.map(([, t]) => t),
      ...Object.values(NGOAI_LE).flatMap((ds) => ds.map(([t]) => t)),
      ...Object.keys(LUAT_TEP),
      ...DAU_BIEN_DA_XET.map(([t]) => t),
    ])
    expect([...tep].filter((t) => !duAnThat.tep.has(t))).toEqual([])
    expect(DAU_BIEN_DA_XET.length).toBeLessThanOrEqual(55)
  })

  it("neo: nhóm A thấy ĐỦ mọi cặp (tệp, chuỗi) đã liệt kê", () => {
    const thay = new Set(kqThat.chuoi.filter((c) => c.lop === "A").map((c) => `${c.tep}\u0000${c.chuoi}`))
    expect(NHOM_A.filter(([, t, c]) => !thay.has(`${t}\u0000${c}`)).map(([ma]) => ma)).toEqual([])
  })

  it("R1–R5 import / điều hướng trong hook menu", () => {
    expect(kiemR1R5(kqThat, duAnThat)).toEqual([])
  })

  it("F-L3b-1 R7 mục menu ĐÓNG: NavItem đúng 8 trường; bản kê không khoá lạ (mọi cấp); không còn tên / tệp của chuỗi lọc cũ", () => {
    expect(demMucMenu(duAnThat.sf("lib/config/navigation.ts")), "neo: bản kê thật có đủ mục").toBeGreaterThanOrEqual(50)
    expect(truongNavItem(duAnThat.sf("types/navigation.ts")), "neo: thấy interface NavItem").not.toBeNull()
    expect(kiemR7(kqThat, duAnThat)).toEqual([])
  })

  it("R6 mọi chuỗi đường tới một mục menu nằm trong ĐÚNG MỘT lớp — chưa phân loại ⇒ đỏ", () => {
    expect(chuaPhanLoai(kqThat)).toEqual([])
  })

  it("R6 danh sách đóng không thừa, không trùng luật máy", () => {
    expect(danhSachThua(kqThat)).toEqual([])
  })

  it("R6-d template mở đầu bằng biểu thức: tra được hoặc nằm trong DAU_BIEN_DA_XET (tệp, toàn mẫu, điều kiện dùng)", () => {
    expect(dauBienChuaXet(kqThat.dauBien).map((d) => `${d.tep}:${d.dong} ${d.mau} [${d.dung}]`)).toEqual([])
  })

  it("R6-c bảng bí danh = ĐÚNG tập trang chỉ chuyển hướng (không điều kiện)", () => {
    expect(Object.fromEntries([...kqThat.chuyenHuong].sort())).toEqual(
      Object.fromEntries(Object.entries(NAV_REDIRECT_ALIASES).sort()),
    )
  })
})

// ───────────────────────────── bộ dò: mẫu âm / mẫu sạch ─────────────────────────────

function duAnMau(tep: Record<string, string>): DuAn {
  return dungDuAn(new Map(Object.entries(tep)))
}

function phanTichMau(tep: Record<string, string>): KetQua {
  return phanTich(duAnMau(tep))
}

const MAU = "components/mau/Mau.tsx"

describe("bộ dò R6 — mẫu âm (phải ĐỎ) và mẫu sạch", () => {
  it.each([
    ["hằng dùng ở tệp khác", { "lib/mau/hang.ts": 'export const X = "/leads"\n', [MAU]: 'import { X } from "@/lib/mau/hang"\nexport const a = X\n' }],
    ["hàm trả template", { [MAU]: "export function f(q: string) { return `/leads?${q}` }\n" }],
    ["đối tượng { href }", { [MAU]: 'export const o = { href: "/admin/users" }\n' }],
    ["router.push(HANG)", { [MAU]: 'const HANG = "/admin/users"\nexport function g(router: { push(x: string): void }) { router.push(HANG) }\n' }],
    ["template ${HANG}?a với HANG tra được", { [MAU]: 'const HANG = "/admin/users"\nexport const u = `${HANG}?a`\n' }],
    // Cả template là MỘT biểu thức điều kiện ⇒ thấy qua nhánh tra giá trị đầu (`giaTri`), KHÔNG cần đệ quy — ca đệ quy ở dưới.
    ["template chỉ gồm ${a ? … : …} (tra qua giaTri)", { [MAU]: 'export const t = (a: boolean) => `${a ? "/leads" : "/x"}`\n' }],
    ["dấu / cuối (không còn là PV-1)", { [MAU]: 'export const l = <a href="/admin/users/">x</a>\n' }],
    ["${HANG}/x với HANG = /admin ⇒ /admin/x", { [MAU]: 'const HANG = "/admin/users"\nexport const u = `${HANG}/x`\n' }],
    // SỬA 1 (Codex L2 lượt 1): biểu thức dán LIỀN phần tĩnh (q = "?stage=…") — trước đây thành `/leadsX` ⇒ N0, lọt.
    ["biểu thức dán liền phần tĩnh: /leads${q}", { [MAU]: "export const f = (q: string) => `/leads${q}`\n" }],
  ])("R6 âm: %s ⇒ chưa phân loại", (_ten, tep) => {
    expect(chuaPhanLoai(phanTichMau(tep)).length).toBeGreaterThan(0)
  })

  // Đối chiếu bản phá 07-12 (v38 bỏ đệ quy vào `${…}`, v33 chỉ nhận chuỗi thuộc tính JSX): mẫu cũ ở trên có phần đầu RỖNG nên
  // `giaTri` mở cả hai nhánh và thấy "/leads" mà không cần đệ quy ⇒ hai bản phá cùng lọt. Ở mẫu này phần tĩnh đứng TRƯỚC
  // (`?next=`, không phải đường) ⇒ không qua R6-d, phần tĩnh không phải đường ⇒ "/leads" CHỈ lộ khi duyệt vào biểu thức con
  // VÀ nhận chuỗi literal ở mọi ngữ cảnh (ở đây: nhánh của `?:`).
  it("R6 âm: chuỗi trong ${…} SAU phần tĩnh — chỉ thấy khi ĐỆ QUY vào biểu thức ⇒ chưa phân loại đúng chuỗi ấy", () => {
    const kq = phanTichMau({ [MAU]: 'export const t = (a: boolean) => `?next=${a ? "/leads" : "/khong-co-muc-nay"}`\n' })
    // Điều kiện của ca: không lối nào khác thấy "/leads" (không có template mở đầu bằng biểu thức ⇒ R6-d không chạm).
    expect(kq.dauBien).toEqual([])
    expect(kq.chuoi.filter((c) => c.lop === null).map((c) => c.chuoi)).toEqual(["/leads"])
  })

  it.each([
    ["đích không thuộc mục nào (N0)", { [MAU]: 'export const o = { href: "/khong-co-muc-nay" }\n' }],
    ["đoạn đường là biểu thức (PV-1)", { [MAU]: "export const f = (id: number) => `/leads/${id}`\n" }],
    ["tham số mã bản ghi (PV-1)", { [MAU]: "export const f = (id: number) => `/finance/invoices?profile_id=${id}`\n" }],
    ["đường API bị bỏ", { [MAU]: 'export const a = "/api/leads"\n' }],
  ])("R6 sạch: %s ⇒ không vi phạm", (_ten, tep) => {
    expect(chuaPhanLoai(phanTichMau(tep))).toEqual([])
  })

  it.each([
    ["/leads/:p", "/leads/:p", true],
    ["/leads/:p/edit", "/leads/:p/edit", true],
    ["/leads/:p?tab=1", "/leads/:p", true],
    ["/leads/:p#x", "/leads/:p", true],
    ["/leads:p", "/leads", false],
    ["/leads/:p-x", "/leads/", false],
    ["/a/:p/b:p", "/a/:p/b", true],
  ])("SỬA 1 phanDuong(%s): :p chỉ là đoạn động khi đứng TRỌN đoạn ⇒ đường %s, động = %s", (vao, duong, dong) => {
    expect(phanDuong(vao)).toMatchObject({ duong, dong })
  })

  // SỬA 2 (Codex L2 lượt 1): danh sách đóng khoá DANH SÁCH chuỗi + SỐ LẦN. Mỗi ca một bất biến; tệp mẫu mang đúng đường tệp thật.
  it("SỬA 2 âm: chuỗi MỚI trong tệp của LUAT_TEP (thanh dưới thêm <a href=/admin/users>) ⇒ chưa phân loại", () => {
    const kq = phanTichMau({ "components/layouts/dashboard/MobileBottomNav.tsx": 'export const a = <a href="/admin/users">x</a>\n' })
    expect(kq.chuoi.map((c) => [c.chuoi, c.lop, c.vuotHan])).toEqual([["/admin/users", null, false]])
    expect(chuaPhanLoai(kq).length).toBe(1)
  })

  it("SỬA 2 âm: lần THỨ HAI cùng chuỗi của nhóm A trong cùng tệp ⇒ lần ấy chưa phân loại (vượt số lần)", () => {
    const kq = phanTichMau({
      "components/notifications/NotificationDropdown.tsx": 'export const a = "/notifications"\nexport const b = "/notifications"\n',
    })
    expect(kq.chuoi.map((c) => [c.dong, c.lop, c.vuotHan])).toEqual([
      [1, "A", false],
      [2, null, true],
    ])
    expect(chuaPhanLoai(kq)).toEqual([expect.stringContaining("VƯỢT số lần đã chốt")])
  })

  it("SỬA 2 âm: còn ÍT lần hơn số đã chốt ⇒ thừa (chốt lại)", () => {
    const tep = "components/layouts/dashboard/AppSidebar.tsx"
    const kq = phanTichMau({ [tep]: 'export const a = "/dashboard"\n' })
    expect(chuaPhanLoai(kq)).toEqual([])
    expect(danhSachThua(kq).filter((l) => l.includes(`(${tep}, "/dashboard")`))).toEqual([
      `PV-4 (${tep}, "/dashboard") chốt 2 lần, chỉ còn 1 — chốt lại`,
    ])
  })

  it("SỬA 2 sạch: đúng số lần đã chốt ⇒ không chuỗi nào chưa phân loại, cặp không thừa", () => {
    const tep = "components/layouts/dashboard/AppSidebar.tsx"
    const kq = phanTichMau({ [tep]: 'export const a = "/dashboard"\nexport const b = "/dashboard"\n' })
    expect(chuaPhanLoai(kq)).toEqual([])
    expect(danhSachThua(kq).filter((l) => l.includes(`(${tep}, "/dashboard")`))).toEqual([])
  })

  it("R6-d âm: ${bienLa}/leads với bienLa không tra được ⇒ chưa xét", () => {
    const kq = phanTichMau({ [MAU]: "export function f(bienLa: string) { return `${bienLa}/leads` }\n" })
    expect(dauBienChuaXet(kq.dauBien).length).toBe(1)
  })

  it("R6-d sạch: đầu là số ⇒ không thể là đường; đầu tra được ⇒ không cần xét", () => {
    const kq = phanTichMau({
      [MAU]: 'const P = "/api/x"\nexport const a = (n: number, t: number) => `${n}/${t} hồ sơ`\nexport const b = `${P}/y`\n',
    })
    expect(dauBienChuaXet(kq.dauBien)).toEqual([])
    expect(kq.dauBien.length).toBe(2)
  })

  // N1 (Codex L2 lượt 2): template mở đầu bằng "/" + biểu thức. Mỗi ca một bất biến.
  it("N1 âm: /${bienLa}/leads với bienLa không tra được ⇒ chưa xét", () => {
    const kq = phanTichMau({ [MAU]: "export const L = ({ bienLa }: { bienLa: string }) => <a href={`/${bienLa}/leads`}>x</a>\n" })
    expect(kq.dauBien.map((d) => [d.mau, d.dung])).toEqual([["`/${bienLa}/leads`", "jsx:href"]])
    expect(dauBienChuaXet(kq.dauBien).length).toBe(1)
  })

  it("N1 âm: /${HANG} với HANG tra được ('admin/users') ⇒ chuỗi /admin/users chưa phân loại", () => {
    const kq = phanTichMau({ [MAU]: 'const HANG = "admin/users"\nexport const u = `/${HANG}`\n' })
    expect(dauBienChuaXet(kq.dauBien)).toEqual([])
    expect(kq.chuoi.filter((c) => c.lop === null).map((c) => c.chuoi)).toEqual(["/admin/users"])
  })

  it("N1 sạch: /${n} với n là số ⇒ không thể là đường", () => {
    const kq = phanTichMau({ [MAU]: "export const f = (n: number) => `/${n}`\n" })
    expect(kq.dauBien.length).toBe(1)
    expect(dauBienChuaXet(kq.dauBien)).toEqual([])
  })

  // N1 — chốt SỐ LẦN cho DAU_BIEN_DA_XET (số dòng trùng khoá). Tệp mẫu mang đúng đường tệp thật; khoá có 2 dòng.
  const TEP_HAI_LAN = "app/(dashboard)/dashboard/officer/_components/OfficerDashboardClient.tsx"
  const nhan = (k: number) =>
    Array.from({ length: k }, (_, i) => `export const o${i} = (actual: string, target: string) => ({ label: \`\${actual}/\${target}\` })\n`).join("")
  const thuaCuaKhoa = (kq: KetQua) => danhSachThua(kq).filter((l) => l.includes(`(${TEP_HAI_LAN}, \`\${actual}/\${target}\``))

  it("N1 âm: lần THỨ BA của khoá đã chốt 2 lần ⇒ chưa xét (vượt số lần)", () => {
    const kq = phanTichMau({ [TEP_HAI_LAN]: nhan(3) })
    expect(kq.dauBien.map((d) => d.dung)).toEqual(["thuoc-tinh:label", "thuoc-tinh:label", "thuoc-tinh:label"])
    expect(dauBienChuaXet(kq.dauBien).map((d) => d.dong)).toEqual([3])
  })

  it("N1 âm: còn ÍT lần hơn số đã chốt ⇒ thừa (chốt lại)", () => {
    const kq = phanTichMau({ [TEP_HAI_LAN]: nhan(1) })
    expect(dauBienChuaXet(kq.dauBien)).toEqual([])
    expect(thuaCuaKhoa(kq)).toEqual([expect.stringContaining("chốt 2 lần, chỉ còn 1")])
  })

  it("N1 sạch: đúng số lần đã chốt ⇒ không chưa xét, không thừa", () => {
    const kq = phanTichMau({ [TEP_HAI_LAN]: nhan(2) })
    expect(dauBienChuaXet(kq.dauBien)).toEqual([])
    expect(thuaCuaKhoa(kq)).toEqual([])
  })

  it("SỬA 4 (K4): giữ biểu thức đầu, ĐỔI ĐUÔI ⇒ ĐỎ dù tệp + biểu thức đầu đã có ngoại lệ", () => {
    const tep = "app/(dashboard)/finance/invoices/[invoiceId]/_components/OnlinePaymentDialog.tsx"
    const goc = DAU_BIEN_DA_XET.find(([t, mau]) => t === tep && mau.startsWith("`${window.location.origin}"))
    expect(goc, "ngoại lệ URL thanh toán phải có trong DAU_BIEN_DA_XET").toBeDefined()
    const [, mau, dung] = goc as (typeof DAU_BIEN_DA_XET)[number]
    // Mẫu sạch: đúng mẫu + đúng điều kiện dùng ⇒ đã xét.
    const sach = dauBienChuaXet([{ tep, dong: 1, mau, dung, traDuoc: null, khongPhaiDuong: false }])
    expect(sach).toEqual([])
    // Âm 1: đổi đuôi, giữ biểu thức đầu ⇒ đỏ.
    const doiDuoi = mau.replace(/`\$\{window\.location\.origin\}[^`]*`/, "`${window.location.origin}/leads`")
    expect(doiDuoi).not.toBe(mau)
    expect(dauBienChuaXet([{ tep, dong: 1, mau: doiDuoi, dung, traDuoc: null, khongPhaiDuong: false }]).length).toBe(1)
    // Âm 2: đúng mẫu nhưng dùng ở chỗ khác (điều kiện dùng khác) ⇒ đỏ.
    expect(dauBienChuaXet([{ tep, dong: 1, mau, dung: "jsx:href", traDuoc: null, khongPhaiDuong: false }]).length).toBe(1)
  })
})

describe("bộ dò R1–R5 — mẫu âm / mẫu sạch", () => {
  const coBan: Record<string, string> = {
    "lib/config/navigation.ts": "export const navigationConfig = { groups: [] }\n",
    "lib/navigation/visibility.ts":
      'import { navigationConfig } from "@/lib/config/navigation"\nexport const filterNavigation = () => navigationConfig\nexport const navTargetOf = (p: string) => p\n',
    "hooks/useAppNavigation.ts": "export const useAppNavigation = () => null\n",
  }
  const loiR1R3 = (them: Record<string, string>) => {
    const duAn = duAnMau({ ...coBan, ...them })
    const kq = phanTich(duAn)
    const ra: string[] = []
    for (const t of aiImport(kq.imports, "lib/config/navigation")) if (!R1_CHO_PHEP.includes(t)) ra.push(`R1 ${t}`)
    for (const t of aiImport(kq.imports, "hooks/useAppNavigation")) if (!R2_CHO_PHEP.includes(t)) ra.push(`R2 ${t}`)
    for (const t of aiImport(kq.imports, "lib/navigation/visibility", (x) => x.startsWith("filterNavigation"))) {
      if (!R3_CHO_PHEP.includes(t)) ra.push(`R3 ${t}`)
    }
    return ra
  }

  it.each([
    ["import nhiều dòng", 'import {\n  navigationConfig,\n} from "@/lib/config/navigation"\nexport const a = navigationConfig\n', "R1"],
    ["import * as", 'import * as v from "@/lib/navigation/visibility"\nexport const a = v\n', "R3"],
    ["xuất lại", 'export { filterNavigation } from "@/lib/navigation/visibility"\n', "R3"],
    ["import() động", 'export const a = () => import("@/hooks/useAppNavigation")\n', "R2"],
    ["đường tương đối", 'import { navigationConfig } from "../../../lib/config/navigation"\nexport const a = navigationConfig\n', "R1"],
  ])("âm: %s ⇒ %s đỏ", (_ten, ma, luat) => {
    const loi = loiR1R3({ "components/mau/x/Mau.tsx": ma })
    expect(loi.some((l) => l.startsWith(luat))).toBe(true)
  })

  it("sạch: import tên khác của visibility ⇒ không R3", () => {
    expect(loiR1R3({ [MAU]: 'import { navTargetOf } from "@/lib/navigation/visibility"\nexport const a = navTargetOf\n' })).toEqual([])
  })

  it("R5: hook menu chứa router. / redirect( / window.location ⇒ thấy; sạch ⇒ rỗng", () => {
    const sf = (ma: string) => ts.createSourceFile("x.ts", ma, ts.ScriptTarget.Latest, true)
    expect(hookTuDieuHuong(sf("router.push('/x')\nredirect('/y')\nconst a = window.location.href\n"))).toEqual([
      "router.push",
      "redirect(",
      "window.location",
    ])
    expect(hookTuDieuHuong(sf("const a = 1\n"))).toEqual([])
  })
})

describe("bộ dò R7 (F-L3b-1) — mẫu âm / mẫu sạch", () => {
  const KIEU_SACH =
    "export interface NavItem {\n  label: string\n  href: string\n  icon?: unknown\n  matchPath?: string[]\n" +
    "  excludePaths?: string[]\n  children?: NavItem[]\n  badge?: string\n  keywords?: string[]\n}\n"
  const muc = (them: string) =>
    `export const navigationConfig = { groups: [{ title: "A", items: [{ label: "x", href: "/x", keywords: ["k"], children: [{ label: "y", href: "/x/y"${them} }] }] }] }\n`
  const loiR7 = (tep: Record<string, string>) => {
    const duAn = duAnMau({ "types/navigation.ts": KIEU_SACH, "lib/config/navigation.ts": muc(""), ...tep })
    return kiemR7(phanTich(duAn), duAn)
  }

  it("sạch: NavItem đúng 8 trường + mục (có trang con) chỉ mang trường cho phép ⇒ rỗng", () => {
    expect(loiR7({})).toEqual([])
  })

  it.each([
    ["M-1a: roles ở trang CON", ', roles: ["admin"]', "khoá roles"],
    ["M-1b: trường tên mới visibleFor", ', visibleFor: ["admin"]', "khoá visibleFor"],
    ["khoá tính bằng chuỗi", ', ["serverFlag"]: "cross-review"', "khoá serverFlag"],
    ["khoá tính không phải chuỗi", ", [K]: 1", "khoá [tính]"],
    ["trải đối tượng", ", ...CHUNG", "khoá ...trải"],
    ["excludeRoles", ', excludeRoles: ["user"]', "khoá excludeRoles"],
  ])("âm (bản kê): %s ⇒ đỏ", (_ten, them, mau) => {
    const loi = loiR7({ "lib/config/navigation.ts": `const K = "k"\nconst CHUNG = {}\n${muc(them)}` })
    expect(loi.some((l) => l.startsWith("R7 lib/config/navigation.ts") && l.includes(mau)), loi.join(" | ")).toBe(true)
  })

  it("âm (bản kê): roles ở cấp NHÓM (đối tượng không phải mục) ⇒ đỏ", () => {
    const loi = loiR7({
      "lib/config/navigation.ts": 'export const navigationConfig = { groups: [{ title: "A", roles: ["admin"], items: [] }] }\n',
    })
    expect(loi.some((l) => l.includes("khoá roles"))).toBe(true)
  })

  it.each([
    ["thêm trường roles", KIEU_SACH.replace("  label: string\n", "  label: string\n  roles?: string[]\n"), "R7 NavItem có"],
    ["thêm trường visibleFor", KIEU_SACH.replace("  label: string\n", "  label: string\n  visibleFor?: string[]\n"), "R7 NavItem có"],
    ["extends kiểu khác", KIEU_SACH.replace("interface NavItem {", "interface NavItem extends Goc {"), "R7 NavItem có"],
    ["bớt một trường", KIEU_SACH.replace("  keywords?: string[]\n", ""), "R7 NavItem có"],
    ["đổi sang type alias", KIEU_SACH.replace("export interface NavItem {", "export type NavItem = {"), "R7 không thấy"],
  ])("âm (kiểu): %s ⇒ đỏ", (_ten, kieu, mau) => {
    expect(loiR7({ "types/navigation.ts": kieu }).some((l) => l.startsWith(mau))).toBe(true)
  })

  it.each([
    ["tệp hook cờ menu quay lại", { "hooks/useServerFlagNavigation.ts": "export const x = 1\n" }, "R7 tệp chuỗi lọc cũ còn"],
    ["khai báo lại canSeeNavItem", { "lib/navigation/visibility.ts": "export function canSeeNavItem() {\n  return true\n}\n" }, "R7 lib/navigation/visibility.ts khai báo canSeeNavItem"],
    ["khai báo hằng filterNavigationByRole", { [MAU]: "export const filterNavigationByRole = () => []\n" }, `R7 ${MAU} khai báo filterNavigationByRole`],
    ["import ServerNavFlag", { [MAU]: 'import type { ServerNavFlag } from "@/types/navigation"\nexport type A = ServerNavFlag\n' }, `R7 ${MAU} import ServerNavFlag`],
  ])("âm (tên cũ): %s ⇒ đỏ", (_ten, tep, mau) => {
    expect(loiR7(tep as Record<string, string>).some((l) => l.startsWith(mau))).toBe(true)
  })
})

describe("bộ dò R6-c — trang chỉ chuyển hướng", () => {
  it("redirect không điều kiện ⇒ có; redirect trong if ⇒ không; template lấy phần tĩnh trước ${ / ?", () => {
    const kq = phanTichMau({
      "app/(dashboard)/mot/page.tsx": 'export default function P() {\n  redirect("/hai")\n}\n',
      "app/(dashboard)/ba/page.tsx": 'export default function P({ x }: { x: boolean }) {\n  if (x) redirect("/bon")\n  return null\n}\n',
      "app/(dashboard)/nam/page.tsx": "export default function P(q: string) {\n  redirect(`/sau?${q}`)\n}\n",
    })
    expect(Object.fromEntries(kq.chuyenHuong)).toEqual({ "/mot": "/hai", "/nam": "/sau" })
  })
})
