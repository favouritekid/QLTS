/**
 * Khoá TĨNH — mọi ô chọn dựng bằng cmdk phải có `<CommandList>` bao ngoài các `<CommandItem>` (gói menu lượt 6, 08-12).
 *
 * Vì sao có tệp này: cmdk 1.1.1 `getValidItems()` chỉ tìm mục trong `listInnerRef`, ref này chỉ do `Command.List` gắn.
 * `selectFirstItem`, phím mũi tên và Enter đều dựa vào nó. Ba bộ `Smart*` đặt `CommandItem` trong `CommandGroup` trực tiếp dưới `Command`
 * (không `CommandList`) nên KHÔNG mục nào được `aria-selected` — mũi tên / Enter không làm gì, chỉ chuột chọn được; lỗi nằm im ở production
 * và chỉ lộ khi lượt 5 viết ca bàn phím. Sau khi sửa (lượt 6) còn hai nơi cùng lỗi (`CollaboratorDialog`, `DocumentTypesSelector`) — rà
 * toàn `frontend/src` mới thấy. Khoá này để tệp VIẾT SAU không tái phạm: tệp có `<CommandItem` mà thiếu `<CommandList>` ⇒ ĐỎ.
 *
 * Ba luật (mỗi luật một ca; chỉ đọc MÃ SẢN PHẨM — bỏ tệp test, `test/`, `mocks/`, `.d.ts`; bỏ chú thích trước khi đếm):
 *  - r1: tệp có `<CommandItem` ⇒ phải có `<CommandList`;
 *  - r2: tệp có `<CommandItem` và ĐÃ có `<CommandList` ⇒ số `<CommandList` ≥ số `<Command` gốc (tệp dựng hai ô chọn mà một ô thiếu danh sách
 *        không lọt qua r1). Biểu tượng `Command` của lucide cũng khớp `<Command ` — gặp ở tệp có ô chọn thì đổi tên khi import
 *        (`Command as CommandIcon`);
 *  - r3: `<CommandGroup>` KHÔNG mang `max-h-` / `overflow-` — vùng cuộn duy nhất của ô chọn là `CommandList` (`ui/command.tsx` đã có
 *        `max-h-[300px] overflow-y-auto`); hai vùng cuộn lồng nhau làm cuộn trên điện thoại kẹt.
 *
 * Giới hạn đã biết (KHÔNG đọc quá): khoá đếm theo TỆP, không kiểm lexical `<CommandItem>` nằm TRONG `<CommandList>` (không thể: `CommandPalette`
 * dựng mục ở hàm `renderItem` ngoài danh sách rồi gọi bên trong). Một `CommandGroup` đặt NGOÀI `CommandList` trong tệp đã có `CommandList`
 * lọt khoá — chỉ ca hành vi (`*.trung-nhan.test.tsx`) canh được ở các ô có ca bàn phím. Hai ô `CollaboratorDialog` / `DocumentTypesSelector`
 * chưa có ca hành vi riêng: khoá này là guard DUY NHẤT của chúng.
 *
 * Biến thể phá dự kiến: gỡ `CommandList` khỏi một ô chọn ⇒ r1 ĐỎ; thêm tệp mới có `CommandItem` không `CommandList` ⇒ r1 ĐỎ; `<CommandList` chỉ còn
 * trong chú thích ⇒ r1 ĐỎ (m2 canh bộ bỏ chú thích); một tệp hai ô chọn, một ô mất `CommandList` ⇒ r2 ĐỎ; thêm `overflow-auto` / `max-h-` vào
 * `CommandGroup` ⇒ r3 ĐỎ.
 */
import fs from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

const SRC = path.resolve(__dirname, "../..") // frontend/src

/**
 * Ngoại lệ ĐÓNG: tệp mã có `<CommandItem` mà CỐ Ý không có `<CommandList`, kèm LÝ DO. Hiện rỗng — mọi ô chọn đều cần `CommandList` để
 * bàn phím hoạt động; chỉ thêm khi một `Command` thật sự không để chọn bằng bàn phím (đọc mã, ghi lý do).
 */
const NGOAI_LE: Record<string, string> = {}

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

// Bỏ chú thích khối (kể cả dạng JSX bọc trong ngoặc nhọn) và chú thích dòng — chú thích dòng chỉ bị cắt khi hai dấu gạch chéo đứng
// đầu dòng hoặc sau khoảng trắng, nên không cắt nhầm `https://`. Giới hạn: một chuỗi chứa cặp dấu mở-đóng chú thích khối có thể nuốt
// mã ở giữa (không có ở các tệp ô chọn hiện nay).
export function boChuThich(ma: string): string {
  return ma.replace(/\/\*[\s\S]*?\*\//g, " ").replace(/(^|\s)\/\/.*$/gm, "$1")
}

/** Thẻ mở bắt đầu tại `tu`: dừng ở `>` đầu tiên NGOÀI ngoặc nhọn và ngoài chuỗi (mũi tên `=>` trong `{…}` không cắt thẻ). */
export function theMo(ma: string, tu: number): string {
  let sau = 0
  let nhay: string | null = null
  for (let i = tu; i < ma.length; i++) {
    const c = ma[i]
    if (nhay) {
      if (c === nhay) nhay = null
      continue
    }
    if (c === '"' || c === "'" || c === "`") nhay = c
    else if (c === "{") sau++
    else if (c === "}") sau--
    else if (c === ">" && sau === 0) return ma.slice(tu, i + 1)
  }
  return ma.slice(tu)
}

export interface PhamQuy {
  r1: boolean
  r2: boolean
  r3: boolean
}

/** Đếm trên mã đã bỏ chú thích; trả về luật nào bị vi phạm (r1 và r2 không bao giờ cùng đỏ). */
export function phamQuy(maGoc: string): PhamQuy {
  const ma = boChuThich(maGoc)
  const soMuc = (ma.match(/<CommandItem/g) ?? []).length
  const soDanhSach = (ma.match(/<CommandList(?=[\s>/])/g) ?? []).length
  const soGoc = (ma.match(/<Command(?=[\s>/])/g) ?? []).length
  let r3 = false
  for (const m of ma.matchAll(/<CommandGroup(?=[\s>/])/g)) {
    if (/(?:^|[\s"'`:])(?:max-h|overflow)-/.test(theMo(ma, m.index ?? 0))) r3 = true
  }
  return {
    r1: soMuc > 0 && soDanhSach === 0,
    r2: soMuc > 0 && soDanhSach > 0 && soDanhSach < soGoc,
    r3,
  }
}

const KHO = docMaSanPham()
const coMuc = [...KHO.entries()].filter(([, ma]) => /<CommandItem/.test(boChuThich(ma))).map(([rel]) => rel).sort()
const vuot = (luat: keyof PhamQuy) =>
  [...KHO.entries()].filter(([rel, ma]) => !(rel in NGOAI_LE) && phamQuy(ma)[luat]).map(([rel]) => rel).sort()

describe("ô chọn cmdk — mọi tệp có CommandItem phải có CommandList (bàn phím)", () => {
  it("r1 mọi tệp mã sản phẩm có `<CommandItem` đều có `<CommandList` (trừ ngoại lệ có lý do)", () => {
    expect(vuot("r1")).toEqual([])
  })

  it("r2 tệp có `<CommandItem` và đã có `<CommandList`: số `<CommandList` ≥ số `<Command` gốc", () => {
    expect(vuot("r2")).toEqual([])
  })

  it("r3 `<CommandGroup>` không mang `max-h-` / `overflow-` — vùng cuộn duy nhất là `CommandList`", () => {
    expect(vuot("r3")).toEqual([])
  })

  it("neo: quét THẤY các ô chọn cần canh (không xanh rỗng)", () => {
    expect(coMuc.length).toBeGreaterThanOrEqual(10)
    for (const rel of [
      "components/ui/combobox.tsx",
      "components/common/selectors/SmartUnitSelector.tsx",
      "components/common/selectors/SmartConsultationStatusSelector.tsx",
      "components/common/selectors/SmartOfferingSelector.tsx",
    ]) {
      expect(coMuc).toContain(rel)
    }
  })

  it("ngoại lệ ĐÓNG: mỗi mục còn tồn tại, còn vi phạm r1 (nếu không thì xoá khỏi danh sách) và có lý do", () => {
    for (const [rel, lyDo] of Object.entries(NGOAI_LE)) {
      expect(KHO.has(rel), `ngoại lệ ${rel} không còn là tệp mã sản phẩm`).toBe(true)
      expect(phamQuy(KHO.get(rel) ?? "").r1, `ngoại lệ ${rel} không còn vi phạm r1 — xoá khỏi NGOAI_LE`).toBe(true)
      expect(lyDo.trim().length, `ngoại lệ ${rel} thiếu lý do`).toBeGreaterThanOrEqual(10)
    }
  })
})

describe("bộ dò khoá — mẫu văn bản (mỗi mẫu vi phạm ĐÚNG một luật)", () => {
  it("m1 Command + CommandItem không CommandList ⇒ chỉ r1 đỏ", () => {
    const mau = '<Command><CommandInput /><CommandGroup><CommandItem value="a" /></CommandGroup></Command>'
    expect(phamQuy(mau)).toEqual({ r1: true, r2: false, r3: false })
  })

  it("m2 `<CommandList` chỉ còn trong chú thích (khối JSX và dòng) ⇒ vẫn r1 đỏ", () => {
    const khoi = '{/* <CommandList> */}<Command><CommandGroup><CommandItem value="a" /></CommandGroup></Command>'
    const dong = '// <CommandList>\n<Command><CommandGroup><CommandItem value="a" /></CommandGroup></Command>'
    expect(phamQuy(khoi)).toEqual({ r1: true, r2: false, r3: false })
    expect(phamQuy(dong)).toEqual({ r1: true, r2: false, r3: false })
  })

  it("m3 hai Command, một CommandList ⇒ chỉ r2 đỏ", () => {
    const mau =
      '<Command><CommandList><CommandItem value="a" /></CommandList></Command>' + '<Command><CommandGroup><CommandItem value="b" /></CommandGroup></Command>'
    expect(phamQuy(mau)).toEqual({ r1: false, r2: true, r3: false })
  })

  it("m4 CommandGroup có overflow- / max-h-, kể cả khi className đứng SAU một hàm mũi tên ⇒ chỉ r3 đỏ", () => {
    const truoc =
      '<Command><CommandList><CommandGroup className="max-h-[300px] overflow-auto"><CommandItem value="a" /></CommandGroup></CommandList></Command>'
    const sau =
      '<Command><CommandList><CommandGroup onWheel={(e) => e.stopPropagation()} className="p-1 overflow-y-auto"><CommandItem value="a" /></CommandGroup></CommandList></Command>'
    expect(phamQuy(truoc)).toEqual({ r1: false, r2: false, r3: true })
    expect(phamQuy(sau)).toEqual({ r1: false, r2: false, r3: true })
  })

  it("m5 mẫu SẠCH không báo: CommandDialog + Command + CommandList, bí danh CommandItemUI, biểu tượng Command không có CommandItem", () => {
    const hopThoai =
      '<CommandDialog open><Command><CommandInput /><CommandList className="max-h-[400px]"><CommandGroup heading="x"><CommandItemUI value="a" /></CommandGroup></CommandList></Command></CommandDialog>'
    const bieuTuong = '<PageHeader icon={<Command className="h-5 w-5" />} />'
    const nhom = '<Command><CommandList><CommandGroup className="p-1"><CommandItem value="a" /></CommandGroup></CommandList></Command>'
    expect(phamQuy(hopThoai)).toEqual({ r1: false, r2: false, r3: false })
    expect(phamQuy(bieuTuong)).toEqual({ r1: false, r2: false, r3: false })
    expect(phamQuy(nhom)).toEqual({ r1: false, r2: false, r3: false })
  })
})
