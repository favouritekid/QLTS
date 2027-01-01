/**
 * Khoá TĨNH cho màn hình của cán bộ tư vấn:
 *   - không in thẳng `….phone` / `….phone2` thành chữ, không đưa vào `value=` (ô chép cũ) — phải qua `PhoneLink`;
 *   - liên kết `tel:` viết tay chỉ lấy số từ `useDialNumber`, và chỉ vẽ khi có số ấy (`dialNumber && …`);
 *   - `formatPhone` chỉ `PhoneLink.tsx` dùng.
 *
 * Đọc cây cú pháp TypeScript. Giới hạn: số đã gán sang biến tên khác, hoặc đưa vào thành phần con qua prop tên khác rồi mới
 * in, thì khoá không thấy.
 */
import fs from "node:fs"
import path from "node:path"

import ts from "typescript"
import { describe, expect, it } from "vitest"

const SRC = path.resolve(__dirname, "../..") // frontend/src
const SCOPE = ["components/leads", "components/officer", "app/(dashboard)/leads"]

/** Miễn, kể đủ và đúng số chỗ: thêm một chỗ mới trong cùng tệp cũng đỏ. */
const EXEMPT: Record<string, number> = {
  // Hộp thoại xác nhận xoá / chuyển người: chỉ để nhận ra đúng người.
  "components/leads/command-center/BulkDeleteDialog.tsx": 1,
  "components/leads/ReassignLeadDialog.tsx": 1,
  // Số của cộng tác viên trong ô chọn người giới thiệu.
  "components/leads/LeadDialog.tsx": 1,
  // Năm tệp không màn nào dùng.
  "components/leads/LeadInfoTab.tsx": 1,
  "components/leads/LeadCard.tsx": 1,
  "components/leads/command-center/LeadDetailSheet.tsx": 2,
  "components/leads/command-center/LeadListItem.tsx": 1,
  "app/(dashboard)/leads/[id]/_components/LeadSidebar.tsx": 2,
}
const UNUSED_WITH_TEL = [
  "components/leads/command-center/LeadDetailSheet.tsx",
  "components/leads/command-center/LeadListItem.tsx",
  "app/(dashboard)/leads/[id]/_components/LeadSidebar.tsx",
]

function listFiles(dir: string): string[] {
  const out: string[] = []
  for (const entry of fs.readdirSync(path.join(SRC, dir), { withFileTypes: true })) {
    const rel = dir ? `${dir}/${entry.name}` : entry.name
    if (entry.isDirectory()) out.push(...listFiles(rel))
    else if (/\.(ts|tsx)$/.test(entry.name) && !/\.(test|spec)\.tsx?$/.test(entry.name)) out.push(rel)
  }
  return out
}

const parse = (name: string, code: string) =>
  ts.createSourceFile(name, code, ts.ScriptTarget.Latest, true, name.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS)

function walk(node: ts.Node, visit: (n: ts.Node) => void) {
  visit(node)
  ts.forEachChild(node, (child) => walk(child, visit))
}

const isPhoneName = (name: string) => name === "phone" || name === "phone2"

/** Giá trị của biểu thức có phải là số điện thoại không (không tính phần điều kiện). `deep` = tính cả ghép chuỗi, gọi hàm. */
function yieldsPhone(e: ts.Expression, deep: boolean): boolean {
  const again = (x: ts.Expression) => yieldsPhone(x, deep)
  if (ts.isPropertyAccessExpression(e)) return isPhoneName(e.name.text)
  if (ts.isIdentifier(e)) return isPhoneName(e.text)
  if (ts.isParenthesizedExpression(e) || ts.isNonNullExpression(e) || ts.isAsExpression(e)) return again(e.expression)
  if (ts.isConditionalExpression(e)) return again(e.whenTrue) || again(e.whenFalse)
  if (ts.isBinaryExpression(e)) {
    const op = e.operatorToken.kind
    if (op === ts.SyntaxKind.AmpersandAmpersandToken) return again(e.right)
    if (op === ts.SyntaxKind.BarBarToken || op === ts.SyntaxKind.QuestionQuestionToken) return again(e.left) || again(e.right)
    if (op === ts.SyntaxKind.PlusToken) return deep && (again(e.left) || again(e.right))
    return false
  }
  if (!deep) return false
  if (ts.isTemplateExpression(e)) return e.templateSpans.some((s) => again(s.expression))
  if (ts.isCallExpression(e))
    return (ts.isPropertyAccessExpression(e.expression) && again(e.expression.expression)) || e.arguments.some(again)
  return false
}

export function countRawPhone(name: string, code: string): number {
  let count = 0
  walk(parse(name, code), (node) => {
    if (ts.isJsxExpression(node) && node.expression) {
      const parent = node.parent
      if (ts.isJsxElement(parent) || ts.isJsxFragment(parent)) {
        if (yieldsPhone(node.expression, true)) count += 1
      } else if (ts.isJsxAttribute(parent) && parent.name.getText() === "value") {
        if (yieldsPhone(node.expression, false)) count += 1
      }
    }
  })
  return count
}

function hasTelText(node: ts.Node): boolean {
  if (ts.isStringLiteralLike(node) && node.text.startsWith("tel:")) return true
  if (ts.isTemplateExpression(node) && node.head.text.startsWith("tel:")) return true
  return ts.forEachChild(node, (child) => hasTelText(child) || undefined) ?? false
}

/** Số liên kết `tel:` viết tay KHÔNG lấy số từ `useDialNumber`, hoặc không nằm ngay sau `dialNumber &&`. */
export function countLooseTel(name: string, code: string): number {
  const fromHook = /\bconst dialNumber = useDialNumber\(/.test(code)
  let count = 0
  walk(parse(name, code), (node) => {
    if (!ts.isJsxAttribute(node) || node.name.getText() !== "href" || !node.initializer || !hasTelText(node.initializer)) return
    if (fromHook && node.initializer.getText() === "{`tel:${dialNumber}`}") {
      for (let up: ts.Node = node; up.parent; up = up.parent) {
        const parent = up.parent
        if (
          ts.isBinaryExpression(parent) &&
          parent.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken &&
          parent.right === up &&
          parent.left.getText() === "dialNumber"
        )
          return
      }
    }
    count += 1
  })
  return count
}

function countElements(name: string, code: string, tag: string): number {
  let count = 0
  walk(parse(name, code), (node) => {
    if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText() === tag) count += 1
  })
  return count
}

const read = (rel: string) => fs.readFileSync(path.join(SRC, rel), "utf8")
const files = SCOPE.flatMap(listFiles)

function tally(of: (name: string, code: string) => number) {
  const out: Record<string, number> = {}
  for (const file of files) {
    const n = of(file, read(file))
    if (n > 0) out[file] = n
  }
  return out
}

/** Mọi chỗ dùng, đủ từng tệp. Quét hụt tệp, hoặc một màn trả số về chữ, đều làm bảng này lệch. */
const LINKS: Record<string, number> = {
  "app/(dashboard)/leads/[id]/_components/LeadDetailClient.tsx": 1,
  "app/(dashboard)/leads/[id]/_components/LeadInfoTabs.tsx": 2,
  "components/leads/ActionBanner.tsx": 1,
  "components/leads/AppointmentAssistant.tsx": 1,
  "components/leads/AppointmentReminder.tsx": 1,
  "components/leads/LeadKanbanCard.tsx": 1,
  "components/leads/command-center/LeadDetailPanel.tsx": 2,
  "components/leads/command-center/LeadsTable.tsx": 1,
  "components/officer/dashboard/PriorityActionCard.tsx": 1,
}
const COPY_BUTTONS: Record<string, number> = {
  "app/(dashboard)/leads/[id]/_components/LeadDetailClient.tsx": 1,
  "app/(dashboard)/leads/[id]/_components/LeadInfoTabs.tsx": 2,
  "components/leads/LeadKanbanCard.tsx": 1,
  "components/leads/command-center/LeadDetailPanel.tsx": 2,
  "components/leads/command-center/LeadsTable.tsx": 1,
  "components/officer/dashboard/PriorityActionCard.tsx": 1,
}

describe("Số điện thoại ở màn cán bộ tư vấn đi qua PhoneLink", () => {
  it("quét đủ tệp và thấy đủ chỗ dùng PhoneLink, PhoneCopyButton", () => {
    expect(files.length).toBeGreaterThan(60)
    expect(tally((n, c) => countElements(n, c, "PhoneLink"))).toEqual(LINKS)
    expect(tally((n, c) => countElements(n, c, "PhoneCopyButton"))).toEqual(COPY_BUTTONS)
  })

  it("không in thẳng số thành chữ hay đưa vào value=, ngoài các chỗ được miễn", () => {
    expect(tally(countRawPhone)).toEqual(EXEMPT)
  })

  it("liên kết tel: viết tay chỉ lấy số từ useDialNumber", () => {
    const found = tally(countLooseTel)
    for (const file of UNUSED_WITH_TEL) delete found[file]
    expect(found).toEqual({})
  })

  it("formatPhone chỉ PhoneLink.tsx dùng", () => {
    const users = listFiles("").filter((file) => file !== "lib/phone.ts" && /\bformatPhone\b/.test(read(file)))
    expect(users).toEqual(["components/common/PhoneLink.tsx"])
  })

  it.each([
    ["chữ con", "const a = <span>{lead.phone}</span>"],
    ["số phụ", "const a = <span>{row.original.phone2}</span>"],
    ["nhiều dòng", "const a = (\n  <p>\n    {\n      lead.phone\n    }\n  </p>\n)"],
    ["sau điều kiện", "const a = <p>{ok && lead.phone}</p>"],
    ["mặc định", 'const a = <p>{lead.phone ?? "—"}</p>'],
    ["ba ngôi", 'const a = <p>{ok ? lead.phone : "—"}</p>'],
    ["ghép mẫu", "const a = <p>{`SĐT ${lead.phone}`}</p>"],
    ["gọi hàm trên số", 'const a = <p>{lead.phone.replace(/x/, "")}</p>'],
    ["value của ô chép", 'const a = <CopyableCell value={lead.phone} label="SĐT" />'],
    ["biến tách ra", "const a = <p>{phone}</p>"],
  ])("bộ dò bắt được: %s", (_name, code) => {
    expect(countRawPhone("mau.tsx", code)).toBe(1)
  })

  it.each([
    ["prop phone", "const a = <PhoneLink phone={lead.phone} />"],
    ["điều kiện", "const a = <p>{lead.phone && <PhoneLink phone={lead.phone} />}</p>"],
    ["liên kết", "const a = <a href={`tel:${lead.phone}`}>Gọi</a>"],
    ["thông báo lỗi của ô nhập", "const a = <p>{errors.phone.message}</p>"],
    ["chú thích", "const a = <p>{/* lead.phone */}</p>"],
  ])("bộ dò bỏ qua: %s", (_name, code) => {
    expect(countRawPhone("mau.tsx", code)).toBe(0)
  })

  it.each([
    ["đúng khuôn", "const dialNumber = useDialNumber(p)", "{dialNumber && (<b><a href={`tel:${dialNumber}`}>Gọi</a></b>)}", 0],
    ["vẽ cả khi không có số", "const dialNumber = useDialNumber(p)", "<a href={`tel:${dialNumber}`}>Gọi</a>", 1],
    ["điều kiện ngược", "const dialNumber = useDialNumber(p)", "{!dialNumber && <a href={`tel:${dialNumber}`}>Gọi</a>}", 1],
    ["gọi số thô", "const dialNumber = useDialNumber(p)", "{dialNumber && <a href={`tel:${lead.phone}`}>Gọi</a>}", 1],
    ["số không lấy từ hook", "const dialNumber = lead.phone", "{dialNumber && <a href={`tel:${dialNumber}`}>Gọi</a>}", 1],
  ])("bộ dò liên kết tel: %s", (_name, declare, jsx, expected) => {
    expect(countLooseTel("mau.tsx", `${declare}\nconst a = <p>${jsx}</p>`)).toBe(expected)
  })
})
