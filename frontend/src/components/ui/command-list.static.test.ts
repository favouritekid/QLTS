/**
 * Khoá TĨNH — mọi ô chọn dựng bằng cmdk phải có `<CommandList>` bao ngoài các `<CommandItem>` (gói menu lượt 6, 08-12).
 *
 * Vì sao có tệp này: cmdk 1.1.1 `getValidItems()` chỉ tìm mục trong `listInnerRef`, ref này chỉ do `Command.List` gắn.
 * `selectFirstItem`, phím mũi tên và Enter đều dựa vào nó. Ba bộ `Smart*` đặt `CommandItem` trong `CommandGroup` trực tiếp dưới `Command`
 * (không `CommandList`) nên KHÔNG mục nào được `aria-selected` — mũi tên / Enter không làm gì, chỉ chuột chọn được; lỗi nằm im ở production
 * và chỉ lộ khi lượt 5 viết ca bàn phím. Sau khi sửa (lượt 6) còn hai nơi cùng lỗi (`CollaboratorDialog`, `DocumentTypesSelector`) — rà
 * toàn `frontend/src` mới thấy (`DocumentTypesSelector` đã xoá ở đợt dọn mã chết 08-12). Khoá này để tệp VIẾT SAU không tái phạm: tệp có
 * `<CommandItem` mà thiếu `<CommandList>` ⇒ ĐỎ.
 *
 * Ba luật (mỗi luật một ca; chỉ đọc MÃ SẢN PHẨM — bỏ tệp test, `test/`, `mocks/`, `.d.ts`; bỏ chú thích trước khi đếm):
 *  - r1: tệp có `<CommandItem` ⇒ phải có `<CommandList`;
 *  - r2: tệp có `<CommandItem` và ĐÃ có `<CommandList` ⇒ số `<CommandList` ≥ số `<Command` gốc (tệp dựng hai ô chọn mà một ô thiếu danh sách
 *        không lọt qua r1). Biểu tượng `Command` của lucide cũng khớp `<Command ` — gặp ở tệp có ô chọn thì đổi tên khi import
 *        (`Command as CommandIcon`);
 *  - r3: vùng cuộn duy nhất của ô chọn là `CommandList` (`ui/command.tsx` đã có `max-h-[300px] overflow-y-auto`); hai vùng cuộn lồng nhau làm
 *        cuộn trên điện thoại kẹt. Vi phạm khi (a) `<CommandGroup>` mang `max-h-` / `overflow-`, hoặc (b) MỘT thẻ bất kỳ nằm BÊN TRONG `CommandList`
 *        (giữa thẻ mở và thẻ đóng của nó, không tính thẻ mở của chính danh sách) mang `overflow-auto|scroll` / `overflow-y-auto|scroll`
 *        (nợ 2, Codex 08-12). `overflow-hidden` / `overflow-x-*` không tạo vùng cuộn dọc nên không tính.
 *
 * Nợ 2 (Codex 08-12, gói dọn) — ba lối LỌT của bản lượt 6 nay đã bắt: (1) `CommandItem` nhập dưới tên khác (`CommandItem as Dong`, hoặc
 * `import * as UI from ".../command"` rồi `<UI.CommandItem`) — tên nhập được dò từ câu `import` của MÔ-ĐUN lớp bọc (`@/components/ui/command`,
 * `../ui/command`, `./command`); (2) dựng thẳng cmdk (`import { Command as CommandPrimitive } from "cmdk"` rồi `<CommandPrimitive.Item`, `.List`, gốc
 * `<CommandPrimitive`); (3) `div` (hay thẻ bất kỳ) tự cuộn trong `CommandList` — r3(b). Tệp `components/ui/command.tsx` (định nghĩa các lớp bọc, mỗi lớp
 * một phần tử, không dựng ô chọn) được miễn đúng ở lối (2).
 *
 * Giới hạn đã biết (KHÔNG đọc quá): khoá đếm theo TỆP, không kiểm lexical `<CommandItem>` nằm TRONG `<CommandList>` (không thể: `CommandPalette`
 * dựng mục ở hàm `renderItem` ngoài danh sách rồi gọi bên trong). Một `CommandGroup` đặt NGOÀI `CommandList` trong tệp đã có `CommandList`
 * lọt khoá — chỉ ca hành vi (`*.trung-nhan.test.tsx`) canh được ở các ô có ca bàn phím. `CollaboratorDialog` có ca bàn phím riêng
 * (`CollaboratorDialog.ban-phim.test.tsx`). r3(b) chỉ thấy lớp nằm NGAY trong thẻ mở; `className` đặt qua biến (`const cls = "overflow-y-auto"`),
 * thẻ nằm trong hàm `renderItem` ngoài danh sách, hay `[&_x]:overflow-y-auto` thì lọt. Dò theo văn bản (không cây cú pháp): chuỗi chứa `import ... from`
 * hay `<Danh` trong câu chữ có thể báo nhầm (chưa gặp).
 *
 * Biến thể phá dự kiến: gỡ `CommandList` khỏi một ô chọn ⇒ r1 ĐỎ; thêm tệp mới có `CommandItem` không `CommandList` ⇒ r1 ĐỎ (kể cả khi `CommandItem` nhập
 * dưới tên khác hay là `CommandPrimitive.Item`); `<CommandList` chỉ còn trong chú thích ⇒ r1 ĐỎ (m2 canh bộ bỏ chú thích); một tệp hai ô chọn, một ô
 * mất `CommandList` ⇒ r2 ĐỎ; thêm `overflow-auto` / `max-h-` vào `CommandGroup`, hoặc một `div overflow-y-auto` trong `CommandList` ⇒ r3 ĐỎ.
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

/** Mô-đun lớp bọc của dự án (`@/components/ui/command`, `../ui/command`, `./command`) — phân biệt với `cmdk` gốc. */
const LA_MO_DUN_LOP_BOC = /(?:^|\/)command$/
/**
 * Tệp ĐỊNH NGHĨA các lớp bọc (`CommandItem` = một `CommandPrimitive.Item`, …): mỗi lớp bọc đúng một phần tử, không dựng ô chọn nên không áp luật
 * dựng thẳng cmdk gốc cho nó (nếu áp, `<CommandPrimitive` + `<CommandDialog><Command>` đếm hai gốc mà chỉ có một danh sách ⇒ r2 báo nhầm).
 */
const TEP_LOP_BOC = "components/ui/command.tsx"

/** Tên CỤC BỘ mà một tệp dùng cho thành phần cmdk, đọc từ câu `import` (nợ 2: nhập dưới tên khác / dựng thẳng cmdk). */
export interface TenNhap {
  /** `CommandItem as X` từ mô-đun lớp bọc ⇒ X */
  muc: string[]
  /** `CommandList as X` ⇒ X */
  danhSach: string[]
  /** `Command as X` (lớp bọc) ⇒ X */
  goc: string[]
  /** `import * as NS from <lớp bọc>` ⇒ NS (dùng `<NS.CommandItem`, `<NS.CommandList`, `<NS.Command`) */
  nsLopBoc: string[]
  /** `Command as P` từ "cmdk" (kể cả `Command` không đổi tên) ⇒ P (dùng `<P`, `<P.Item`, `<P.List`) */
  cmdkGoc: string[]
}

const thoat = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
/** Thẻ mở `<Ten` KẾT THÚC ở khoảng trắng / `>` / `/` (không ăn `<TenKhac`). */
const moThe = (ten: string) => new RegExp(`<${thoat(ten)}(?=[\\s>/])`, "g")
const demKhop = (ma: string, re: RegExp) => (ma.match(re) ?? []).length

export function tenNhap(ma: string): TenNhap {
  const ra: TenNhap = { muc: [], danhSach: [], goc: [], nsLopBoc: [], cmdkGoc: [] }
  // Mệnh đề nhập chỉ gồm định danh, khoảng trắng, `{ } , *` — `import("x")` động không khớp, nên không kéo dài sang câu nhập kế tiếp.
  for (const m of ma.matchAll(/import\s+((?:type\s+)?[\w$\s{},*]+?)\s+from\s*["']([^"']+)["']/g)) {
    const menh = m[1]
    const moDun = m[2]
    const lopBoc = LA_MO_DUN_LOP_BOC.test(moDun)
    if (!lopBoc && moDun !== "cmdk") continue
    const ns = /\*\s+as\s+([\w$]+)/.exec(menh)
    if (ns && lopBoc) ra.nsLopBoc.push(ns[1])
    for (const dac of (/\{([^}]*)\}/.exec(menh)?.[1] ?? "").split(",")) {
      const t = /^\s*(?:type\s+)?([\w$]+)(?:\s+as\s+([\w$]+))?\s*$/.exec(dac)
      if (!t) continue
      const goc = t[1]
      const cucBo = t[2] ?? t[1]
      if (lopBoc && cucBo !== goc) {
        if (goc === "CommandItem") ra.muc.push(cucBo)
        else if (goc === "CommandList") ra.danhSach.push(cucBo)
        else if (goc === "Command") ra.goc.push(cucBo)
      }
      if (moDun === "cmdk" && goc === "Command") ra.cmdkGoc.push(cucBo)
    }
  }
  return ra
}

interface KetQuaDem {
  soMuc: number
  soDanhSach: number
  soGoc: number
  /** r3 (a): `CommandGroup` mang `max-h-` / `overflow-` */
  nhomCuon: boolean
  /** r3 (b): thẻ nằm TRONG danh sách mang `overflow-(y-)auto|scroll` */
  trongDanhSachCuon: boolean
}

const TU_CUON_DOC = /(?:^|[\s"'`:])overflow(?:-y)?-(?:auto|scroll)(?![\w-])/

/** Đếm trên mã đã bỏ chú thích (`rel` chỉ để miễn lối dựng thẳng cmdk cho tệp định nghĩa lớp bọc). */
function dem(maGoc: string, rel: string): KetQuaDem {
  const ma = boChuThich(maGoc)
  const t = tenNhap(ma)
  const cmdk = rel === TEP_LOP_BOC ? [] : t.cmdkGoc
  const tong = (ds: string[], tao: (ten: string) => RegExp) => ds.reduce((n, ten) => n + demKhop(ma, tao(ten)), 0)

  const soMuc =
    demKhop(ma, /<CommandItem/g) +
    tong(t.muc, moThe) +
    tong(t.nsLopBoc, (ns) => moThe(`${ns}.CommandItem`)) +
    tong(cmdk, (p) => moThe(`${p}.Item`))
  const soDanhSach =
    demKhop(ma, /<CommandList(?=[\s>/])/g) +
    tong(t.danhSach, moThe) +
    tong(t.nsLopBoc, (ns) => moThe(`${ns}.CommandList`)) +
    tong(cmdk, (p) => moThe(`${p}.List`))
  const soGoc =
    demKhop(ma, /<Command(?=[\s>/])/g) +
    tong(t.goc, moThe) +
    tong(t.nsLopBoc, (ns) => moThe(`${ns}.Command`)) +
    tong(cmdk.filter((p) => p !== "Command"), moThe)

  let nhomCuon = false
  for (const m of ma.matchAll(/<CommandGroup(?=[\s>/])/g)) {
    if (/(?:^|[\s"'`:])(?:max-h|overflow)-/.test(theMo(ma, m.index ?? 0))) nhomCuon = true
  }

  // r3 (b): mọi thẻ mở GIỮA thẻ mở và thẻ đóng của một danh sách (bỏ thẻ mở của chính danh sách — nó được phép cuộn).
  let trongDanhSachCuon = false
  const tenDanhSach = [
    "CommandList",
    ...t.danhSach,
    ...t.nsLopBoc.map((ns) => `${ns}.CommandList`),
    ...cmdk.map((p) => `${p}.List`),
  ]
  for (const ten of tenDanhSach) {
    for (const m of ma.matchAll(moThe(ten))) {
      const batDau = m.index ?? 0
      const thanDau = batDau + theMo(ma, batDau).length
      const dong = ma.indexOf(`</${ten}>`, thanDau)
      const vung = ma.slice(thanDau, dong === -1 ? ma.length : dong)
      for (const the of vung.matchAll(/<[A-Za-z][\w.]*/g)) {
        if (TU_CUON_DOC.test(theMo(vung, the.index ?? 0))) trongDanhSachCuon = true
      }
    }
  }
  return { soMuc, soDanhSach, soGoc, nhomCuon, trongDanhSachCuon }
}

/** Số `<CommandItem…>` của tệp (mọi cách nhập) — neo "quét THẤY ô chọn". */
export function demMuc(ma: string, rel = ""): number {
  return dem(ma, rel).soMuc
}

/** Trả về luật nào bị vi phạm (r1 và r2 không bao giờ cùng đỏ). */
export function phamQuy(maGoc: string, rel = ""): PhamQuy {
  const { soMuc, soDanhSach, soGoc, nhomCuon, trongDanhSachCuon } = dem(maGoc, rel)
  return {
    r1: soMuc > 0 && soDanhSach === 0,
    r2: soMuc > 0 && soDanhSach > 0 && soDanhSach < soGoc,
    r3: nhomCuon || trongDanhSachCuon,
  }
}

const KHO = docMaSanPham()
const coMuc = [...KHO.entries()].filter(([rel, ma]) => demMuc(ma, rel) > 0).map(([rel]) => rel).sort()
const vuot = (luat: keyof PhamQuy) =>
  [...KHO.entries()].filter(([rel, ma]) => !(rel in NGOAI_LE) && phamQuy(ma, rel)[luat]).map(([rel]) => rel).sort()

describe("ô chọn cmdk — mọi tệp có CommandItem phải có CommandList (bàn phím)", () => {
  it("r1 mọi tệp mã sản phẩm có `<CommandItem` đều có `<CommandList` (trừ ngoại lệ có lý do)", () => {
    expect(vuot("r1")).toEqual([])
  })

  it("r2 tệp có `<CommandItem` và đã có `<CommandList`: số `<CommandList` ≥ số `<Command` gốc", () => {
    expect(vuot("r2")).toEqual([])
  })

  it("r3 vùng cuộn duy nhất là `CommandList`: `<CommandGroup>` không mang `max-h-` / `overflow-`, không thẻ nào BÊN TRONG `CommandList` tự cuộn", () => {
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

// Nợ 2 (Codex 08-12) — ba lối lọt của bản lượt 6. Mỗi hàng mẫu vi phạm ĐÚNG MỘT luật và đúng MỘT biến thể; mẫu `muc*` KHÔNG có `CommandList` ⇒ r1.
describe("bộ dò khoá — nợ 2: nhập đổi tên, dựng thẳng cmdk, vùng cuộn lồng (mỗi biến thể một hàng mẫu)", () => {
  const UI = '"@/components/ui/command"'

  it("m6 `CommandItem` nhập dưới tên khác (`CommandItem as Dong`), không CommandList ⇒ chỉ r1 đỏ", () => {
    const mau = `import { Command, CommandInput, CommandItem as Dong } from ${UI}\n<Command><CommandInput /><CommandGroup><Dong value="a" /></CommandGroup></Command>`
    expect(phamQuy(mau)).toEqual({ r1: true, r2: false, r3: false })
  })

  it("m7 `CommandItem` qua nhập namespace (`import * as UI`, `<UI.CommandItem`), không CommandList ⇒ chỉ r1 đỏ", () => {
    const mau = `import * as UI from ${UI}\n<UI.Command><UI.CommandGroup><UI.CommandItem value="a" /></UI.CommandGroup></UI.Command>`
    expect(phamQuy(mau)).toEqual({ r1: true, r2: false, r3: false })
  })

  it("m8 dựng thẳng cmdk (`CommandPrimitive.Item`), không `CommandPrimitive.List` ⇒ chỉ r1 đỏ", () => {
    const mau = `import { Command as CommandPrimitive } from "cmdk"\n<CommandPrimitive><CommandPrimitive.Group><CommandPrimitive.Item value="a" /></CommandPrimitive.Group></CommandPrimitive>`
    expect(phamQuy(mau)).toEqual({ r1: true, r2: false, r3: false })
  })

  it("m9 dựng thẳng cmdk, hai gốc `<CommandPrimitive` mà một `CommandPrimitive.List` ⇒ chỉ r2 đỏ (đếm gốc cmdk, không chỉ lớp bọc)", () => {
    const mau =
      `import { Command as CommandPrimitive } from "cmdk"\n` +
      `<CommandPrimitive><CommandPrimitive.List><CommandPrimitive.Item value="a" /></CommandPrimitive.List></CommandPrimitive>` +
      `<CommandPrimitive><CommandPrimitive.Group><CommandPrimitive.Item value="b" /></CommandPrimitive.Group></CommandPrimitive>`
    expect(phamQuy(mau)).toEqual({ r1: false, r2: true, r3: false })
  })

  it("m10 `div` tự cuộn (`overflow-y-auto`) BÊN TRONG `CommandList` (không phải CommandGroup) ⇒ chỉ r3 đỏ", () => {
    const mau = '<Command><CommandList><div className="max-h-60 overflow-y-auto"><CommandGroup><CommandItem value="a" /></CommandGroup></div></CommandList></Command>'
    expect(phamQuy(mau)).toEqual({ r1: false, r2: false, r3: true })
  })

  it("m11 mẫu SẠCH không báo: danh sách nhập đổi tên, danh sách tự cuộn, `overflow-hidden` / `overflow-x-auto` trong danh sách, div cuộn BÊN NGOÀI danh sách", () => {
    const doiTen = `import { Command, CommandItem as Dong, CommandList as Danh } from ${UI}\n<Command><Danh><Dong value="a" /></Danh></Command>`
    const danhSachCuon = '<Command><CommandList className="max-h-[400px] overflow-y-auto"><CommandGroup><CommandItem value="a" /></CommandGroup></CommandList></Command>'
    const khongCuonDoc = '<Command><CommandList><div className="overflow-hidden overflow-x-auto"><CommandItem value="a" /></div></CommandList></Command>'
    const ngoaiDanhSach = '<div className="max-h-80 overflow-y-auto"><Command><CommandList><CommandItem value="a" /></CommandList></Command></div>'
    for (const mau of [doiTen, danhSachCuon, khongCuonDoc, ngoaiDanhSach]) {
      expect(phamQuy(mau)).toEqual({ r1: false, r2: false, r3: false })
    }
  })

  it("miễn đúng chỗ: tệp định nghĩa lớp bọc (components/ui/command.tsx) không bị r2 báo nhầm khi đếm gốc `CommandPrimitive`", () => {
    const lopBoc =
      `import { Command as CommandPrimitive } from "cmdk"\n` +
      `const Command = (p) => <CommandPrimitive {...p} />\n` +
      `const CommandDialog = (p) => <Dialog><Command>{p.children}</Command></Dialog>\n` +
      `const CommandList = (p) => <CommandPrimitive.List {...p} />\n` +
      `const CommandItem = (p) => <CommandPrimitive.Item {...p} />\n`
    expect(phamQuy(lopBoc, "components/ui/command.tsx")).toEqual({ r1: false, r2: false, r3: false })
    // Cùng văn bản ở một tệp KHÁC (không phải nơi định nghĩa lớp bọc) thì r2 phải đỏ — miễn là miễn ĐÚNG tệp ấy, không miễn mẫu.
    expect(phamQuy(lopBoc, "components/khac/Mau.tsx").r2).toBe(true)
  })
})
