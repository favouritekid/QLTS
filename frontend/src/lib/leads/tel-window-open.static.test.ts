/**
 * Khoá TĨNH: số điện thoại phải gọi bằng liên kết `tel:` thật, không bằng `window.open`
 * (mở tab trắng trên di động, trình chặn cửa sổ có thể nuốt mất cú bấm).
 *
 * Đọc cây cú pháp TypeScript nên lệnh viết nhiều dòng, ba kiểu nháy đều bắt được và chú
 * thích không tính. Giới hạn: địa chỉ dựng sẵn vào biến rồi mới đưa vào lệnh mở thì
 * khoá này không thấy.
 */
import fs from "node:fs"
import path from "node:path"

import ts from "typescript"
import { describe, expect, it } from "vitest"

const SRC = path.resolve(__dirname, "../..") // frontend/src

function liet(thuMuc: string): string[] {
  const ra: string[] = []
  for (const muc of fs.readdirSync(path.join(SRC, thuMuc), { withFileTypes: true })) {
    const rel = thuMuc ? `${thuMuc}/${muc.name}` : muc.name
    if (muc.isDirectory()) ra.push(...liet(rel))
    else if (/\.(ts|tsx|js|jsx)$/.test(muc.name) && !/\.(test|spec)\.[tj]sx?$/.test(muc.name)) ra.push(rel)
  }
  return ra
}

/** `window.open`, `globalThis.open`, `window?.open`, `window["open"]`, `open` trần. */
function laLenhMoCuaSo(goi: ts.Expression): boolean {
  if (ts.isIdentifier(goi)) return goi.text === "open"
  const laCuaSo = (e: ts.Expression) => ts.isIdentifier(e) && ["window", "globalThis", "self"].includes(e.text)
  if (ts.isPropertyAccessExpression(goi)) return goi.name.text === "open" && laCuaSo(goi.expression)
  if (ts.isElementAccessExpression(goi))
    return ts.isStringLiteralLike(goi.argumentExpression) && goi.argumentExpression.text === "open" && laCuaSo(goi.expression)
  return false
}

/** Có chuỗi / template nào bên trong biểu thức bắt đầu bằng `tel:` không (kể cả ghép chuỗi, ba ngôi). */
function chuaDiaChiTel(nut: ts.Node): boolean {
  const laTel = (s: string) => /^\s*tel:/i.test(s)
  if (ts.isStringLiteralLike(nut) && laTel(nut.text)) return true
  if (ts.isTemplateExpression(nut) && laTel(nut.head.text)) return true
  return ts.forEachChild(nut, (con) => chuaDiaChiTel(con) || undefined) ?? false
}

export function demMoTel(ten: string, ma: string): number {
  const tep = ts.createSourceFile(ten, ma, ts.ScriptTarget.Latest, true, ten.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  let dem = 0
  const di = (nut: ts.Node) => {
    if (ts.isCallExpression(nut) && laLenhMoCuaSo(nut.expression) && nut.arguments[0] && chuaDiaChiTel(nut.arguments[0])) dem += 1
    ts.forEachChild(nut, di)
  }
  di(tep)
  return dem
}

describe("Gọi điện: cấm mở địa chỉ tel: bằng window.open", () => {
  it("không tệp mã nào trong src làm vậy", () => {
    const tep = liet("")
    expect(tep).toContain("components/leads/ActionBanner.tsx")
    const viPham = tep.filter((t) => demMoTel(t, fs.readFileSync(path.join(SRC, t), "utf8")) > 0)
    expect(viPham).toEqual([])
  })

  it.each([
    ["nháy ngược", "window.open(`tel:${p}`, '_blank')"],
    ["nháy kép, ghép chuỗi", 'window.open("tel:" + p)'],
    ["nháy đơn, nhiều dòng", "window.open(\n  'tel:0900000000',\n  '_blank',\n)"],
    ["gọi dấu hỏi chấm, xuống dòng", "window\n  ?.open(\n    `tel:${p}`)"],
    ["truy cập bằng ngoặc vuông", 'globalThis["open"](co ? `tel:${p}` : "#")'],
    ["open trần", "open(`tel:${p}`)"],
  ])("bộ dò bắt được: %s", (_ten, ma) => {
    expect(demMoTel("mau.tsx", ma)).toBe(1)
  })

  it.each([
    ["chú thích dòng", "// window.open(`tel:${p}`)\nconst a = 1"],
    ["chú thích khối", "/* window.open('tel:1') */"],
    ["địa chỉ khác", "window.open(`https://example.com/${p}`)"],
    ["liên kết thật", "const a = <a href={`tel:${p}`}>Gọi</a>"],
    ["open của đối tượng khác", "dialog.open('tel:1')"],
  ])("bộ dò bỏ qua: %s", (_ten, ma) => {
    expect(demMoTel("mau.tsx", ma)).toBe(0)
  })
})
