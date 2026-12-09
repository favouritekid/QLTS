/**
 * Khoá TĨNH gói "phông chữ tự lưu" (08-12-2026) — thay `next/font/google`, vì build tải phông từ Google lúc build từng đỏ
 * chập chờn (`loader.js:122`, ≥ 8 lần). Phông nay nằm ở `src/fonts/`, khai ở `src/app/fonts.css`, tải trước ở `src/app/layout.tsx`.
 *
 * Điều kiện của owner: (1) giữ phông lâu dài · (2) tự tải trước · (3) thiếu tệp phải ĐỎ. Mỗi ca dưới đây canh MỘT bất biến:
 *  - F1  mọi `url()` trong fonts.css trỏ tới tệp CÓ THẬT;
 *  - F2  mỗi tổ hợp (họ, độ đậm, kiểu) có một khối mà `unicode-range` phủ TRỌN vùng tiếng Việt U+1EA0–1EF9
 *        (thiếu ⇒ chữ có dấu rơi sang phông dự phòng, không ai thấy lỗi);
 *  - F3  8 ký tự cuối tên tệp `.woff2` = 8 ký tự đầu sha256 NỘI DUNG (đổi nội dung mà giữ tên ⇒ đỏ);
 *  - F4  đủ 2 tệp giấy phép OFL (Inter, Plus Jakarta Sans) — điều kiện phân phối lại của SIL OFL 1.1;
 *  - F5  `--font-sans` / `--font-display` khai ở fonts.css, trỏ họ đã khai + họ dự phòng đã khai;
 *  - F6  KHÔNG tệp CSS nào khác trong `src/` khai lại hai biến ấy (globals.css nạp SAU fonts.css ⇒ khai lại là ĐÈ);
 *  - F7  mỗi khối trỏ tệp đúng HỌ, và `unicode-range` = đúng chuỗi Google của PHẦN CHỮ ghi trong tên tệp (khối trỏ nhầm phần chữ
 *        ⇒ F1/F2/F3 vẫn xanh — Codex 09-12);
 *  - F8  mỗi họ có ĐỦ bộ (độ đậm × phần chữ) như CSS Google hôm nay;
 *  - P1  mỗi lời `preload` ở layout.tsx trỏ tới tệp có thật MÀ fonts.css cũng trỏ tới (cùng tệp ⇒ không tải hai lần);
 *  - P2  mỗi lời `preload` có `crossOrigin` (phông tải trước thiếu crossorigin ⇒ trình duyệt bỏ bản tải trước, tải lại);
 *  - P3  mỗi lời `preload` khai `as: "font"` và `type: "font/woff2"`;
 *  - P4  tải trước ĐÚNG 3 phần chữ: Inter latin, Inter vietnamese, Plus Jakarta Sans latin;
 *  - G1  KHÔNG tệp mã nào trong `src/` nhập `next/font/google` / `@next/font/google` — đọc bằng CÂY CÚ PHÁP TypeScript
 *        (chú thích không tính, ví dụ `components/sms/smsContent.ts`): import tĩnh, `import "…"`, `export … from`,
 *        `import()` động, `require()`, `import x = require()`, `typeof import()`;
 *  - G2  bộ dò của G1 có mẫu dương / âm (bắt đúng từng dạng, không bắt chú thích / chuỗi thường).
 * Mỗi ca có khẳng định chống "xanh rỗng" (đọc được > 0 khối / tệp / lời gọi).
 *
 * Môi trường: mặc định của `vitest.config.ts` (jsdom) như các khoá tĩnh khác — `src/test/setup.ts` chạm `window` ngay khi nạp
 * nên không chạy được dưới môi trường "node" của vitest; ca này chỉ dùng `node:fs` / `node:crypto`, không cần DOM.
 * KHÔNG viết nguyên chỉ thị chọn môi trường (dấu @ + tên chỉ thị) trong chú thích này: vitest đọc nó như chỉ thị thật, kể cả trong câu
 * văn — lượt CI đầu (08-12) đỏ cả tệp vì đúng điều ấy.
 *
 * Giới hạn đã biết (KHÔNG đọc quá): G1 không thấy tên mô-đun dựng lúc chạy (`const p = "next/font/" + x; import(p)`); không quét
 * ngoài `frontend/src`. P1–P4 chỉ nhận dạng `preload(new URL("<chuỗi>", import.meta.url).href, { … })` — dạng khác ⇒ ĐỎ
 * (không đọc được thì không coi là sạch). Bằng chứng HÀNH VI (URL thật, 200, không tải hai lần) nằm ở bước smoke phông của
 * `.github/workflows/frontend-image-smoke.yml`.
 */
import crypto from "node:crypto"
import fs from "node:fs"
import path from "node:path"

import ts from "typescript"
import { describe, expect, it } from "vitest"

const SRC = path.resolve(__dirname, "..") // frontend/src
const APP = path.join(SRC, "app")
const FONTS = path.join(SRC, "fonts")
const FONTS_CSS = path.join(APP, "fonts.css")
const LAYOUT = path.join(APP, "layout.tsx")

const VIET_START = 0x1ea0
const VIET_END = 0x1ef9
const WOFF2_NAME = /^(inter|plus-jakarta-sans)-([a-z]+(?:-ext)?)-([0-9a-f]{8})\.woff2$/
const GOOGLE_FONT_MODULE = /^(?:@next|next)\/font\/google(?:\/|$)/

/**
 * Chuỗi `unicode-range` NGUYÊN VĂN của CSS Google (tải 08-12-2026, `ra-soat-no/phong-tai-2026-12-08/{inter,jakarta}.css`) theo phần
 * chữ — hai họ dùng CHUNG chuỗi. Cập nhật phông ⇒ chép lại bảng này từ CSS Google mới, đừng sửa tay từng khoảng.
 */
const GOOGLE_UNICODE_RANGE: Record<string, string> = {
  "cyrillic-ext": "U+0460-052F, U+1C80-1C8A, U+20B4, U+2DE0-2DFF, U+A640-A69F, U+FE2E-FE2F",
  cyrillic: "U+0301, U+0400-045F, U+0490-0491, U+04B0-04B1, U+2116",
  "greek-ext": "U+1F00-1FFF",
  greek: "U+0370-0377, U+037A-037F, U+0384-038A, U+038C, U+038E-03A1, U+03A3-03FF",
  vietnamese:
    "U+0102-0103, U+0110-0111, U+0128-0129, U+0168-0169, U+01A0-01A1, U+01AF-01B0, U+0300-0301, U+0303-0304, U+0308-0309, U+0323, U+0329, U+1EA0-1EF9, U+20AB",
  "latin-ext":
    "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF",
  latin:
    "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD",
}

const FAMILY_OF_PREFIX: Record<string, string> = { inter: "Inter", "plus-jakarta-sans": "Plus Jakarta Sans" }

/** Bộ khối CSS Google hôm nay: "<họ> | <độ đậm> | <kiểu> | <phần chữ>" — Inter 1 độ đậm biến thiên × 7, Plus Jakarta Sans 3 × 4. */
const EXPECTED_FACES: string[] = [
  ...["cyrillic-ext", "cyrillic", "greek-ext", "greek", "vietnamese", "latin-ext", "latin"].map(
    (s) => `Inter | 100 900 | normal | ${s}`,
  ),
  ...["500", "600", "700"].flatMap((w) =>
    ["cyrillic-ext", "vietnamese", "latin-ext", "latin"].map((s) => `Plus Jakarta Sans | ${w} | normal | ${s}`),
  ),
]

function normalizeRange(v: string): string {
  return v
    .split(",")
    .map((t) => t.trim().toUpperCase())
    .filter(Boolean)
    .join(", ")
}

// ───────────────────────────── đọc fonts.css ─────────────────────────────

type FontFace = {
  family: string
  weight: string
  style: string
  urls: string[]
  unicodeRange: string
  src: string
}

function stripCssComments(css: string): string {
  return css.replace(/\/\*[\s\S]*?\*\//g, "")
}

function unquote(v: string): string {
  return v.trim().replace(/^(['"])(.*)\1$/, "$2")
}

function parseFontFaces(css: string): FontFace[] {
  const faces: FontFace[] = []
  for (const m of stripCssComments(css).matchAll(/@font-face\s*\{([^}]*)\}/g)) {
    const decl = new Map<string, string>()
    for (const part of m[1].split(";")) {
      const i = part.indexOf(":")
      if (i < 0) continue
      decl.set(part.slice(0, i).trim().toLowerCase(), part.slice(i + 1).trim())
    }
    const src = decl.get("src") ?? ""
    faces.push({
      family: unquote(decl.get("font-family") ?? ""),
      weight: decl.get("font-weight") ?? "normal",
      style: decl.get("font-style") ?? "normal",
      urls: [...src.matchAll(/url\(\s*(['"]?)([^'")]+)\1\s*\)/g)].map((u) => u[2]),
      unicodeRange: decl.get("unicode-range") ?? "",
      src,
    })
  }
  return faces
}

/** `U+0102-0103, U+1EA0-1EF9, U+20AB` ⇒ [[0x102,0x103], …]. Ký tự đại diện `U+1E??` cũng đọc. */
function parseUnicodeRange(v: string): Array<[number, number]> {
  const out: Array<[number, number]> = []
  for (const raw of v.split(",")) {
    const t = raw.trim().toUpperCase()
    const m = /^U\+([0-9A-F?]{1,6})(?:-([0-9A-F]{1,6}))?$/.exec(t)
    if (!m) continue
    if (m[1].includes("?")) {
      out.push([parseInt(m[1].replace(/\?/g, "0"), 16), parseInt(m[1].replace(/\?/g, "F"), 16)])
    } else {
      const a = parseInt(m[1], 16)
      out.push([a, m[2] ? parseInt(m[2], 16) : a])
    }
  }
  return out
}

function coversVietnamese(unicodeRange: string): boolean {
  const ranges = parseUnicodeRange(unicodeRange)
  for (let cp = VIET_START; cp <= VIET_END; cp++) {
    if (!ranges.some(([a, b]) => a <= cp && cp <= b)) return false
  }
  return true
}

function readCss(): string {
  return fs.readFileSync(FONTS_CSS, "utf8")
}

/** Đường tuyệt đối (chuẩn hoá) của mọi tệp mà fonts.css trỏ tới. */
function cssReferencedFiles(): Set<string> {
  const out = new Set<string>()
  for (const f of parseFontFaces(readCss())) {
    for (const u of f.urls) out.add(path.resolve(path.dirname(FONTS_CSS), u))
  }
  return out
}

function readRootVars(css: string): Map<string, string> {
  const vars = new Map<string, string>()
  for (const m of stripCssComments(css).matchAll(/:root\s*\{([^}]*)\}/g)) {
    for (const d of m[1].matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) vars.set(d[1], d[2].trim())
  }
  return vars
}

function listFiles(dir: string, pred: (name: string) => boolean): string[] {
  const out: string[] = []
  const walk = (d: string) => {
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      if (e.name === "node_modules" || e.name === ".next") continue
      const p = path.join(d, e.name)
      if (e.isDirectory()) walk(p)
      else if (pred(e.name)) out.push(p)
    }
  }
  walk(dir)
  return out
}

// ───────────────────────────── đọc lời preload ở layout.tsx ─────────────────────────────

type PreloadCall = {
  line: number
  /** Chuỗi trong `new URL("<chuỗi>", import.meta.url).href`; null = không đúng dạng ⇒ không đọc được. */
  relUrl: string | null
  /** Thuộc tính chuỗi của đối tượng tuỳ chọn; null = không phải object literal thuần. */
  options: Map<string, string> | null
}

function isImportMetaUrl(n: ts.Expression): boolean {
  return (
    ts.isPropertyAccessExpression(n) &&
    n.name.text === "url" &&
    ts.isMetaProperty(n.expression) &&
    n.expression.keywordToken === ts.SyntaxKind.ImportKeyword &&
    n.expression.name.text === "meta"
  )
}

function readNewUrlHref(n: ts.Expression): string | null {
  if (!ts.isPropertyAccessExpression(n) || n.name.text !== "href") return null
  const nu = n.expression
  if (!ts.isNewExpression(nu) || !ts.isIdentifier(nu.expression) || nu.expression.text !== "URL") return null
  const args = nu.arguments ?? []
  if (args.length !== 2 || !ts.isStringLiteralLike(args[0]) || !isImportMetaUrl(args[1])) return null
  return args[0].text
}

function readOptions(n: ts.Expression | undefined): Map<string, string> | null {
  if (!n || !ts.isObjectLiteralExpression(n)) return null
  const out = new Map<string, string>()
  for (const p of n.properties) {
    if (!ts.isPropertyAssignment(p)) return null // spread / method / viết tắt ⇒ không đọc được tĩnh
    const key = ts.isIdentifier(p.name) || ts.isStringLiteralLike(p.name) ? p.name.text : null
    if (key === null) return null
    if (ts.isStringLiteralLike(p.initializer)) out.set(key, p.initializer.text)
    else out.set(key, "<không phải chuỗi>")
  }
  return out
}

function findPreloadCalls(fileName: string, text: string): PreloadCall[] {
  const sf = ts.createSourceFile(fileName, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const named = new Set<string>() // tên cục bộ của `preload` nhập từ react-dom
  const namespaces = new Set<string>() // `import ReactDOM from "react-dom"` / `* as ReactDOM`
  for (const st of sf.statements) {
    if (!ts.isImportDeclaration(st) || !ts.isStringLiteral(st.moduleSpecifier)) continue
    if (st.moduleSpecifier.text !== "react-dom") continue
    const c = st.importClause
    if (!c) continue
    if (c.name) namespaces.add(c.name.text)
    if (c.namedBindings && ts.isNamespaceImport(c.namedBindings)) namespaces.add(c.namedBindings.name.text)
    if (c.namedBindings && ts.isNamedImports(c.namedBindings)) {
      for (const el of c.namedBindings.elements) {
        if ((el.propertyName ?? el.name).text === "preload") named.add(el.name.text)
      }
    }
  }
  const calls: PreloadCall[] = []
  const visit = (n: ts.Node) => {
    if (ts.isCallExpression(n)) {
      const e = n.expression
      const hit =
        (ts.isIdentifier(e) && named.has(e.text)) ||
        (ts.isPropertyAccessExpression(e) &&
          e.name.text === "preload" &&
          ts.isIdentifier(e.expression) &&
          namespaces.has(e.expression.text))
      if (hit) {
        calls.push({
          line: sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1,
          relUrl: n.arguments[0] ? readNewUrlHref(n.arguments[0]) : null,
          options: readOptions(n.arguments[1]),
        })
      }
    }
    ts.forEachChild(n, visit)
  }
  visit(sf)
  return calls
}

function layoutPreloads(): PreloadCall[] {
  return findPreloadCalls(LAYOUT, fs.readFileSync(LAYOUT, "utf8"))
}

// ───────────────────────────── bộ dò nhập next/font/google ─────────────────────────────

function scriptKindOf(fileName: string): ts.ScriptKind {
  if (fileName.endsWith(".tsx")) return ts.ScriptKind.TSX
  if (fileName.endsWith(".jsx")) return ts.ScriptKind.JSX
  if (/\.(c|m)?js$/.test(fileName)) return ts.ScriptKind.JS
  return ts.ScriptKind.TS
}

/** Mọi tên mô-đun Google-font mà một tệp NHẬP (theo cây cú pháp; chú thích và chuỗi thường không tính). */
function findGoogleFontImports(fileName: string, text: string): string[] {
  const sf = ts.createSourceFile(fileName, text, ts.ScriptTarget.Latest, true, scriptKindOf(fileName))
  const found: string[] = []
  const check = (spec: ts.Node | undefined) => {
    if (spec && ts.isStringLiteralLike(spec) && GOOGLE_FONT_MODULE.test(spec.text)) found.push(spec.text)
  }
  const visit = (n: ts.Node) => {
    if (ts.isImportDeclaration(n) || ts.isExportDeclaration(n)) check(n.moduleSpecifier)
    else if (ts.isImportEqualsDeclaration(n) && ts.isExternalModuleReference(n.moduleReference)) {
      check(n.moduleReference.expression)
    } else if (ts.isCallExpression(n)) {
      const isDynamicImport = n.expression.kind === ts.SyntaxKind.ImportKeyword
      const isRequire = ts.isIdentifier(n.expression) && n.expression.text === "require"
      if (isDynamicImport || isRequire) check(n.arguments[0])
    } else if (ts.isImportTypeNode(n) && ts.isLiteralTypeNode(n.argument)) {
      check(n.argument.literal)
    }
    ts.forEachChild(n, visit)
  }
  visit(sf)
  return found
}

// ───────────────────────────── các ca ─────────────────────────────

describe("phông tự lưu — fonts.css và src/fonts", () => {
  it("F1: mọi url() trong fonts.css trỏ tới tệp có thật", () => {
    const faces = parseFontFaces(readCss())
    const urls = faces.flatMap((f) => f.urls)
    expect(faces.length).toBeGreaterThan(0) // chống xanh rỗng
    expect(urls.length).toBeGreaterThan(0)
    const missing = urls.filter((u) => !fs.existsSync(path.resolve(path.dirname(FONTS_CSS), u)))
    expect(missing).toEqual([])
  })

  it("F2: mỗi (họ, độ đậm, kiểu) có khối unicode-range phủ trọn vùng tiếng Việt U+1EA0-1EF9", () => {
    const faces = parseFontFaces(readCss()).filter((f) => f.urls.length > 0) // khối dự phòng dùng local(), không xét
    const families = new Set(faces.map((f) => f.family))
    expect([...families].sort()).toEqual(["Inter", "Plus Jakarta Sans"]) // chống xanh rỗng: đọc được cả hai họ
    const combos = new Set(faces.map((f) => `${f.family} | ${f.weight} | ${f.style}`))
    const missing = [...combos].filter(
      (k) => !faces.some((f) => `${f.family} | ${f.weight} | ${f.style}` === k && coversVietnamese(f.unicodeRange)),
    )
    expect(missing).toEqual([])
  })

  it("F3: 8 ký tự băm trong tên tệp .woff2 = 8 ký tự đầu sha256 nội dung", () => {
    const files = fs.readdirSync(FONTS).filter((n) => n.toLowerCase().endsWith(".woff2"))
    expect(files.length).toBeGreaterThan(0) // chống xanh rỗng
    const bad = files.filter((n) => {
      const m = WOFF2_NAME.exec(n)
      if (!m) return true // tên không theo khuôn ⇒ không kiểm được băm ⇒ không coi là sạch
      const sha = crypto.createHash("sha256").update(fs.readFileSync(path.join(FONTS, n))).digest("hex")
      return sha.slice(0, 8) !== m[3]
    })
    expect(bad).toEqual([])
  })

  it("F4: đủ 2 tệp giấy phép SIL OFL 1.1 cạnh tệp phông", () => {
    const licences = ["OFL-inter.txt", "OFL-plusjakartasans.txt"]
    const bad = licences.filter((n) => {
      const p = path.join(FONTS, n)
      return !fs.existsSync(p) || !fs.readFileSync(p, "utf8").includes("SIL Open Font License, Version 1.1")
    })
    expect(bad).toEqual([])
  })

  it("F5: --font-sans / --font-display ở fonts.css trỏ họ đã khai và họ dự phòng đã khai", () => {
    const css = readCss()
    const vars = readRootVars(css)
    const declared = new Set(parseFontFaces(css).map((f) => f.family))
    expect(declared.size).toBeGreaterThan(0) // chống xanh rỗng
    const expected: Record<string, [string, string]> = {
      "--font-sans": ["Inter", "Inter Fallback"],
      "--font-display": ["Plus Jakarta Sans", "Plus Jakarta Sans Fallback"],
    }
    const bad = Object.entries(expected).filter(([name, fams]) => {
      const list = (vars.get(name) ?? "").split(",").map(unquote)
      return list.join(" | ") !== fams.join(" | ") || !fams.every((f) => declared.has(f))
    })
    expect(bad).toEqual([])
  })

  it("F6: không tệp CSS nào khác trong src/ khai lại --font-sans / --font-display", () => {
    const cssFiles = listFiles(SRC, (n) => n.endsWith(".css"))
    expect(cssFiles.length).toBeGreaterThan(1) // chống xanh rỗng: thấy fonts.css VÀ các tệp khác
    const offenders = cssFiles
      .filter((p) => path.resolve(p) !== path.resolve(FONTS_CSS))
      .filter((p) => /--font-(?:sans|display)\s*:/.test(stripCssComments(fs.readFileSync(p, "utf8"))))
      .map((p) => path.relative(SRC, p).split(path.sep).join("/"))
    expect(offenders).toEqual([])
  })

  it("F7: mỗi khối trỏ tệp ĐÚNG họ, và unicode-range = đúng chuỗi Google của phần chữ ghi trong tên tệp", () => {
    // Codex rà mã 09-12 (SỬA 1): khối tiếng Việt trỏ nhầm tệp latin ⇒ F1/F2/F3 vẫn xanh, chữ có dấu rơi về Arial.
    const faces = parseFontFaces(readCss()).filter((f) => f.urls.length > 0)
    expect(faces.length).toBeGreaterThan(0) // chống xanh rỗng
    const bad: string[] = []
    for (const f of faces) {
      const m = f.urls.length === 1 ? WOFF2_NAME.exec(path.basename(f.urls[0])) : null
      const key = `${f.family} | ${f.weight} | ${f.urls.join(",")}`
      if (!m) {
        bad.push(`${key}: không đọc được họ / phần chữ từ tên tệp`)
        continue
      }
      if (FAMILY_OF_PREFIX[m[1]] !== f.family) bad.push(`${key}: tệp của họ ${m[1]}`)
      const expected = GOOGLE_UNICODE_RANGE[m[2]]
      if (expected === undefined) bad.push(`${key}: phần chữ lạ ${m[2]}`)
      else if (normalizeRange(f.unicodeRange) !== expected) bad.push(`${key}: unicode-range khác chuỗi Google của ${m[2]}`)
    }
    expect(bad).toEqual([])
  })

  it("F8: mỗi họ có ĐỦ bộ (độ đậm × phần chữ) như CSS Google hôm nay — không thừa, không thiếu", () => {
    const faces = parseFontFaces(readCss()).filter((f) => f.urls.length > 0)
    const got = faces
      .map((f) => {
        const m = f.urls.length === 1 ? WOFF2_NAME.exec(path.basename(f.urls[0])) : null
        return `${f.family} | ${f.weight} | ${f.style} | ${m ? m[2] : "?"}`
      })
      .sort()
    expect(got.length).toBeGreaterThan(0) // chống xanh rỗng
    expect(got).toEqual([...EXPECTED_FACES].sort())
  })
})

describe("phông tự lưu — tải trước ở layout.tsx", () => {
  it("P1: mỗi lời preload trỏ tới tệp có thật mà fonts.css cũng trỏ tới", () => {
    const calls = layoutPreloads()
    expect(calls.length).toBeGreaterThan(0) // chống xanh rỗng
    const referenced = cssReferencedFiles()
    expect(referenced.size).toBeGreaterThan(0)
    const bad = calls
      .filter((c) => {
        if (c.relUrl === null) return true
        const abs = path.resolve(path.dirname(LAYOUT), c.relUrl)
        return !fs.existsSync(abs) || !referenced.has(abs)
      })
      .map((c) => `dòng ${c.line}: ${c.relUrl ?? "<không đọc được new URL(…, import.meta.url).href>"}`)
    expect(bad).toEqual([])
  })

  it("P2: mỗi lời preload có crossOrigin", () => {
    const calls = layoutPreloads()
    expect(calls.length).toBeGreaterThan(0) // chống xanh rỗng
    const bad = calls.filter((c) => !c.options || !c.options.has("crossOrigin")).map((c) => `dòng ${c.line}`)
    expect(bad).toEqual([])
  })

  it('P3: mỗi lời preload khai as: "font" và type: "font/woff2"', () => {
    const calls = layoutPreloads()
    expect(calls.length).toBeGreaterThan(0) // chống xanh rỗng
    const bad = calls
      .filter((c) => c.options?.get("as") !== "font" || c.options?.get("type") !== "font/woff2")
      .map((c) => `dòng ${c.line}`)
    expect(bad).toEqual([])
  })

  it("P4: tải trước ĐÚNG 3 phần chữ — Inter latin, Inter vietnamese, Plus Jakarta Sans latin", () => {
    const subsets = layoutPreloads().map((c) => {
      const m = c.relUrl ? WOFF2_NAME.exec(path.basename(c.relUrl)) : null
      return m ? `${m[1]} ${m[2]}` : `<không đọc được: dòng ${c.line}>`
    })
    expect(subsets.sort()).toEqual(["inter latin", "inter vietnamese", "plus-jakarta-sans latin"])
  })
})

describe("phông tự lưu — không còn next/font/google", () => {
  it("G1: không tệp mã nào trong src/ nhập next/font/google hay @next/font/google", () => {
    const files = listFiles(SRC, (n) => /\.(ts|tsx|js|jsx|mjs|cjs|mts|cts)$/.test(n) && !n.endsWith(".d.ts"))
    expect(files.length).toBeGreaterThan(100) // chống xanh rỗng: quét đúng cả kho
    const offenders = files
      .map((p) => {
        const hits = findGoogleFontImports(p, fs.readFileSync(p, "utf8"))
        return hits.length ? `${path.relative(SRC, p).split(path.sep).join("/")}: ${hits.join(", ")}` : null
      })
      .filter((x): x is string => x !== null)
    expect(offenders).toEqual([])
  })

  it.each([
    ["import có tên", `import { Inter } from "next/font/google"`],
    ["import chỉ để chạy", `import "next/font/google"`],
    ["export … from", `export { Inter } from "next/font/google"`],
    ["export * from", `export * from "next/font/google"`],
    ["import() động", `export async function f() { return await import("next/font/google") }`],
    ["import() động bằng template không biến", "export async function f() { return await import(`next/font/google`) }"],
    ["require()", `const m = require("next/font/google")`],
    ["import x = require()", `import m = require("next/font/google")`],
    ["gói cũ @next/font/google", `import { Inter } from "@next/font/google"`],
    ["typeof import()", `type T = typeof import("next/font/google")`],
  ])("G2 dương: bộ dò bắt dạng %s", (_ten, code) => {
    expect(findGoogleFontImports("mau.tsx", code)).toHaveLength(1)
  })

  it.each([
    ["chú thích dòng", `// import { Inter } from "next/font/google"\nexport const x = 1`],
    ["chú thích khối (như smsContent.ts)", `/** Font stack thuần CSS (KHÔNG next/font/google). */\nexport const x = 1`],
    ["chuỗi thường", `export const s = "next/font/google"`],
    ["next/font/local", `import localFont from "next/font/local"`],
  ])("G2 âm: bộ dò KHÔNG bắt %s", (_ten, code) => {
    expect(findGoogleFontImports("mau.tsx", code)).toEqual([])
  })
})
