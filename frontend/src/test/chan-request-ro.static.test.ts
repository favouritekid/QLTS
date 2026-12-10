/**
 * Khoá TĨNH — tệp test dùng MSW phải CHẶN REQUEST RÒ (gói P6, nợ 14; mở rộng khoá của `review-sessions.static.test.ts`).
 *
 * Vì sao có tệp này: `chanRequestRo()` (`src/test/review-sessions-msw.ts`) biến một request KHÔNG có handler thành lỗi của chính ca
 * phát ra nó — nhưng chỉ ở tệp nào gọi nó. Khoá cũ (`review-sessions.static.test.ts`) chỉ canh MƯỜI tệp của màn lần xét và quét đúng hai
 * thư mục ấy; Codex đoàn 4 đã nêu hở: một test ngoài phạm vi vẫn phát request thật qua nhánh "warn" mà không ai thấy (ví dụ
 * `MajorProgramPanel`, hộp thoại dựng `SmartUnitSelector` thật). Đo ngày 03-12: 71 tệp test import máy chủ giả, 16 gọi `chanRequestRo()`.
 *
 * Hai phần, khác tính chất:
 *  1. `TEST_DA_CHAN_P6` — tám tệp gói P6 đã bật (đọc từng thành phần để biết request nào phát, thêm handler đúng hợp đồng router ở chính
 *     tệp test, hoặc giả hook không thuộc phạm vi ca). Danh sách ĐÓNG: gỡ `chanRequestRo()` khỏi một tệp ⇒ ĐỎ đúng tệp ấy.
 *  2. Cái CHỐT (ratchet) cho phần còn lại — mọi tệp test CÓ `import … from "@/test/mocks/server"` phải gọi `chanRequestRo()`
 *     trừ các tệp trong `CHUA_BAT_CHAN_REQUEST_RO` (nợ có tên, đo ngày 03-12). Tệp MỚI dùng MSW mà quên ⇒ ĐỎ; tệp trong danh sách mà
 *     đã bật (hoặc bị xoá, hoặc không còn dùng MSW) ⇒ ĐỎ cho tới khi xoá khỏi danh sách ⇒ danh sách chỉ RÚT NGẮN, không phình ra.
 *
 * Phạm vi cố ý hẹp ở cái chốt: nhận theo CÂU IMPORT máy chủ giả (như khoá cũ), không ép cả 300+ tệp test chưa dùng MSW trực tiếp — nhiều
 * tệp trong số đó phát request gián tiếp qua hook thật mà không import máy chủ giả; các tệp ấy cần đọc từng cái (như tám tệp P6), không
 * thể ép hàng loạt mà không biết handler nào còn thiếu (ép sai ⇒ cả bộ đỏ do lỗi đo, không do lỗi mã).
 *
 * Biến thể phá dự kiến: gỡ `chanRequestRo()` khỏi một tệp trong `TEST_DA_CHAN_P6` ⇒ ĐỎ; thêm một tệp test import `@/test/mocks/server`
 * mà không gọi `chanRequestRo()` và không có trong danh sách nợ ⇒ ĐỎ; bật `chanRequestRo()` ở một tệp nợ mà quên xoá khỏi danh sách ⇒ ĐỎ.
 *
 * Lượt sửa Codex 03-12 (K2): cấm "tự đặt `onUnhandledRequest`" trước chỉ áp tám tệp P6 — tệp MỚI chỉ cần có dòng `chanRequestRo()` là
 * qua cái chốt, rồi `server.close()` + `server.listen({ onUnhandledRequest: "bypass" })` tắt chặn mà không ai thấy. Nay phần 3 áp cho
 * MỌI tệp mã dưới `src` (tệp test lẫn trợ giúp test): không tự đặt `onUnhandledRequest`, không đóng / mở lại máy chủ giả, không dựng
 * máy chủ giả riêng — trừ ĐÚNG hai tệp là chính cơ chế (`MIEN_TRU_CO_CHE`). Bộ dò là hàm thuần, có ca âm trên văn bản mẫu.
 *
 * Lượt sửa Codex lượt 2 (K2): bộ dò lọt `import * as m` + `m.server.close()` / `m.server.listen()`, `server!.close()`,
 * `(server as any).close()`, `server.dispose()` (msw 2.12.7 có `dispose()`). Nay bắt cả bốn (thêm `m["server"]`, `{ server: x } = m`,
 * `(<any>server)`, `[Symbol.dispose]`, khai báo `using`, `dispose` qua bí danh) — mỗi dạng một mẫu âm; mẫu sạch tương ứng không đỏ.
 *
 * Lượt sửa Codex lượt 3 (K2): máy chủ giả làm giá trị mặc định `(s = server) => s.close()` / làm đối số `dong(server)` lọt (bộ dò chỉ
 * biết vài khuôn gán). Nay ở tệp nhắc mô-đun máy chủ giả, MỌI lần nhắc `server` / bí danh / `m.server` phải ở vị trí đã biết
 * (`viTriMayChu`); chỗ khác ⇒ ĐỎ. Kèm: gọi phương thức bị cấm qua ngoặc bọc có ngoặc lồng (`boc` chỉ biết `[^()]*`).
 */
import fs from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

const SRC = path.resolve(__dirname, "..") // frontend/src

/** Câu `import { … } from "@/test/mocks/server"` (nháy đơn / kép, một / nhiều dòng) — cùng biểu thức với `review-sessions.static.test.ts`. */
const IMPORT_MAY_CHU_GIA = /^import\s+(?:type\s+)?\{[^}]*\}\s+from\s+["']@\/test\/mocks\/server["']/m
const GOI_CHAN_REQUEST_RO = /^chanRequestRo\(\)/m
const IMPORT_CHAN_REQUEST_RO = 'import { chanRequestRo } from "@/test/review-sessions-msw"'

/** Các tệp gói P6 đã bật (đường dẫn tính từ `frontend/src`). Gói P6 bật tám tệp; L3b xoá `hooks/useServerFlagNavigation.test.tsx` cùng hook. */
const TEST_DA_CHAN_P6 = [
  "app/(dashboard)/admin/admission-config/_components/Phase2Program/MajorProgramPanel.test.tsx",
  "app/(dashboard)/admissions/[id]/_components/priority/UtEvidenceCards.gd2f.test.tsx",
  "app/(dashboard)/admissions/[id]/_components/priority/UtEvidenceCards.test.tsx",
  "app/(dashboard)/leads/pipeline/_components/PipelineClient.test.tsx",
  "components/layouts/SocketHandler.force-logout.test.tsx",
  "components/layouts/SocketHandler.safe-link.test.tsx",
  "components/layouts/SocketHandler.test.tsx",
]

/**
 * NỢ CÓ TÊN: tệp test import máy chủ giả MSW mà CHƯA gọi `chanRequestRo()` (đo ngày 03-12-2026 trên `b18b7246` + gói P6). Mỗi tệp cần được
 * đọc riêng — request nào phát, handler nào thiếu — trước khi bật; bật xong thì XOÁ dòng ở đây (khoá đòi vậy).
 */
const CHUA_BAT_CHAN_REQUEST_RO = [
  "app/(dashboard)/admin/council-documents/_components/CouncilCompareStep.test.tsx",
  "app/(dashboard)/admin/council-documents/_components/CouncilDocumentsClient.test.tsx",
  "app/(dashboard)/admin/council-documents/_components/CouncilGate.test.tsx",
  "app/(dashboard)/admin/council-documents/_components/CouncilLogPanels.test.tsx",
  "app/(dashboard)/admin/council-documents/_components/CouncilNewSetClient.test.tsx",
  "app/(dashboard)/admin/council-documents/_components/CouncilRecordStep.test.tsx",
  "app/(dashboard)/admin/council-documents/_components/CouncilSetDetailClient.test.tsx",
  "app/(dashboard)/admin/council-documents/_components/CouncilSetList.test.tsx",
  "app/(dashboard)/admin/council-documents/_components/CouncilTemplatePanel.test.tsx",
  "app/(dashboard)/admin/council-documents/_components/CreateCouncilSetForm.test.tsx",
  "app/(dashboard)/admin/review-secretaries/_components/ReviewSecretariesClient.test.tsx",
  "app/(dashboard)/admissions/[id]/_components/CouncilDecisionCard.test.tsx",
  "app/(dashboard)/admissions/[id]/_components/tabs/DocumentsTab.test.tsx",
  "app/(dashboard)/admissions/[id]/_components/tabs/executive-summary/DocumentChecklist.test.tsx",
  "app/(dashboard)/admissions/_components/CouncilHandoffButton.test.tsx",
  "app/(dashboard)/quota-tables/_components/QuotaTableEditor.test.tsx",
  "app/(dashboard)/quota-tables/_components/QuotaTableView.test.tsx",
  "app/(dashboard)/quota-tables/_components/QuotaTablesClient.test.tsx",
  "components/admission-review/ReviewSelectionPicker.test.tsx",
  "components/document-review/DocumentHistoryDialog.test.tsx",
  "components/document-review/ResetDocumentDialog.test.tsx",
  "components/document-review/VerifyDocumentDialog.test.tsx",
  "components/document-review/bulk/BatchStatusPanel.test.tsx",
  "components/document-review/bulk/BulkVerifyByFilterButton.test.tsx",
  "components/document-review/bulk/BulkVerifyFlow.test.tsx",
  "components/document-review/bulk/DocumentBatchesClient.test.tsx",
  "components/document-review/cross/CrossReviewClient.test.tsx",
  "components/document-review/cross/CrossReviewGrantsClient.test.tsx",
  "components/documents/PriorityEvidencePaperButton.test.tsx",
  "components/forms/LoginForm.error-message.test.tsx",
  "hooks/admin/useCouncilDocuments.test.tsx",
  "hooks/admin/useGhiNhanQuyetDinh.test.tsx",
  "hooks/admissions/useAdmissionChoices.test.tsx",
  "hooks/admissions/useAdmissionPaths.test.tsx",
  "hooks/admissions/useAdmissions.test.tsx",
  "hooks/admissions/useBulkAdmissions.failed-items.test.tsx",
  "hooks/admissions/useUpdateAdmission.validation.test.tsx",
  "hooks/document-review/useBulkVerify.socket.test.ts",
  "hooks/finance/useFees.test.tsx",
  "hooks/finance/useInvoices.test.tsx",
  "hooks/finance/usePayments.test.tsx",
  "hooks/finance/useTuitionExport.test.tsx",
  "hooks/useAdminUsers.email-error.test.tsx",
  "hooks/useCommandPalette.test.tsx",
  "hooks/useLeads.test.tsx",
  "hooks/usePipeline.test.tsx",
  "hooks/useRecentPages.test.tsx",
  "lib/api/admissions.test.ts",
  "lib/api/council-documents.test.ts",
  "lib/api/document-bulk.test.ts",
  "lib/api/document-review.test.ts",
  "lib/api/leads.test.ts",
  "lib/hooks/use-preview-priority-kv.invalidate.test.tsx",
  "lib/hooks/use-priority-evidence.test.ts",
  "lib/socket/client.realtime-verify.test.ts",
]

function docTep(rel: string): string {
  return fs.readFileSync(path.join(SRC, rel), "utf8")
}

/** Mọi tệp `*.test.ts(x)` dưới `src` (đường dẫn tương đối, dấu `/`). */
function moiTepTest(): string[] {
  const out: string[] = []
  const di = (d: string) => {
    for (const e of fs.readdirSync(path.join(SRC, d), { withFileTypes: true })) {
      const p = d === "" ? e.name : `${d}/${e.name}`
      if (e.isDirectory()) di(p)
      else if (/\.test\.tsx?$/.test(e.name)) out.push(p)
    }
  }
  di("")
  return out.sort()
}

// ── Lượt sửa Codex 03-12 (K2): không tệp nào ngoài cơ chế được tự đặt onUnhandledRequest / đóng-mở lại máy chủ giả ──────────────

/** Hai tệp LÀ cơ chế: `setup.ts` gọi `server.listen({ onUnhandledRequest: xuLyRequestKhongHandler })` + `server.close()` đúng một lần;
 * `mocks/server.ts` dựng máy chủ bằng `setupServer`. Ngoài hai tệp này, mọi tệp dưới `src` đều bị canh. */
const MIEN_TRU_CO_CHE = ["test/mocks/server.ts", "test/setup.ts"]

/** Đặt `onUnhandledRequest`: thuộc tính / viết tắt / gán (`{ onUnhandledRequest: … }`, `{ onUnhandledRequest }`, `o.onUnhandledRequest =`),
 * khoá có nháy / truy cập `[]` (`{ "onUnhandledRequest": … }`, `o["onUnhandledRequest"] =`). Tên ca `"… onUnhandledRequest"` không khớp. */
const DAT_ON_UNHANDLED = [/\bonUnhandledRequest\s*[:,}=]/, /["'`]onUnhandledRequest["'`]\s*\]?\s*[:=]/]
const DUNG_MAY_CHU_RIENG = /\bsetup(?:Server|Worker)\b/
/** Ký tự có nghĩa đứng trước mà sau nó `/` mở một regex literal (không phải phép chia). Không có `<` `>`: `</div>` của JSX. */
const TRUOC_REGEX = "(,=:[!&|?{};+-*%~^"

/** Chuỗi được GIỮ nội dung: chỉ đúng tên nhạy cảm (khoá có nháy `"onUnhandledRequest":`, truy cập `server["listen"]`,
 * `m["server"]`, `server["dispose"]`). */
const CHUOI_GIU = /^(?:onUnhandledRequest|listen|close|dispose|server)$/

/** Chỉ còn MÃ: chú thích ⇒ khoảng trắng (chú thích nhắc `server.listen()` không phải lời gọi); chuỗi / template ⇒ `""` (tên ca,
 * thông báo nhắc chữ `onUnhandledRequest` không phải mã) TRỪ chuỗi đúng bằng tên nhạy cảm (`CHUOI_GIU`); regex literal ⇒ `/R/`.
 * Quét từng ký tự — một biểu thức chính quy một lượt đọc nhầm nháy / backtick NẰM TRONG regex literal thành chuỗi.
 * Giới hạn: mã trong `${…}` của template bị bỏ cùng template. */
function boChuThich(src: string): string {
  let ra = ""
  let truoc = ""
  let i = 0
  while (i < src.length) {
    const c = src[i]
    const sau = src[i + 1]
    if (c === "/" && sau === "/") {
      while (i < src.length && src[i] !== "\n") i += 1
    } else if (c === "/" && sau === "*") {
      const j = src.indexOf("*/", i + 2)
      i = j < 0 ? src.length : j + 2
      ra += " "
    } else if (c === '"' || c === "'" || c === "`") {
      let j = i + 1
      while (j < src.length && src[j] !== c && (c === "`" || src[j] !== "\n")) j += src[j] === "\\" ? 2 : 1
      const noiDung = src.slice(i + 1, j)
      ra += CHUOI_GIU.test(noiDung) ? `"${noiDung}"` : '""'
      i = j + 1
      truoc = c
    } else if (c === "/" && (truoc === "" || TRUOC_REGEX.includes(truoc))) {
      let j = i + 1
      let trongLop = false
      while (j < src.length && src[j] !== "\n" && (trongLop || src[j] !== "/")) {
        if (src[j] === "\\") j += 1
        else if (src[j] === "[") trongLop = true
        else if (src[j] === "]") trongLop = false
        j += 1
      }
      j += 1
      while (j < src.length && /[a-z]/i.test(src[j])) j += 1
      ra += "/R/"
      i = j
      truoc = "/"
    } else {
      ra += c
      if (!/\s/.test(c)) truoc = c
      i += 1
    }
  }
  return ra
}

/** `server` + bí danh của nó (`import { server as x }`, `const x = server` / `server!` / `m.server`, `const { server: x } = m`). */
function tenMayChu(ma: string): string[] {
  const ten = new Set(["server"])
  // `as` chỉ là BÍ DANH trong câu import / export (`import { server as x }`); `(server as unknown)` là ép kiểu, không gắn tên mới
  // (lượt sửa Codex lượt 3: nay mọi tên ở đây đều bị canh vị trí — tên giả `unknown` sẽ đỏ nhầm).
  for (const m of ma.matchAll(/\b(?:import|export)\s+(?:type\s+)?\{[^}]*\bserver\s+as\s+([A-Za-z_$][\w$]*)/g)) ten.add(m[1])
  for (const m of ma.matchAll(/\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:[\w$]+\s*\??\.\s*)?server\b(?!\s*[.[?])/g)) ten.add(m[1])
  // `(?<!:\s*)`: `const k: { server: number } = …` là CHÚ THÍCH KIỂU, không phải phép tách (tên giả `number` sẽ đỏ nhầm).
  for (const m of ma.matchAll(/(?<!:\s*)\{[^}]*\bserver\s*:\s*([A-Za-z_$][\w$]*)[^}]*\}\s*=/g)) ten.add(m[1])
  // Lượt sửa Codex lượt 4: bí danh CỦA bí danh (`const mc = server; const mc4 = mc; mc4.close()`) — `viTriMayChu` coi `const mc4 = mc`
  // là vị trí đã biết ("tenMayChu theo tiếp") mà bản trước chỉ theo `= server`. Lặp tới khi tập tên KHÔNG đổi (chuỗi dài bao nhiêu
  // cũng theo hết; một vòng thêm chỉ theo được hai tầng).
  for (let soTen = 0; soTen !== ten.size; ) {
    soTen = ten.size
    for (const t of [...ten].filter((x) => x !== "server")) {
      const biDanh = new RegExp(`\\b(?:const|let|var)\\s+([A-Za-z_$][\\w$]*)\\s*(?::[^=]+)?=\\s*${t.replace(/\$/g, "\\$")}(?![\\w$])(?!\\s*[.[?])`, "g")
      for (const m of ma.matchAll(biDanh)) ten.add(m[1])
    }
  }
  return [...ten]
}

// Lượt sửa Codex lượt 2 (K2): bốn đường lọt — `import * as m` + `m.server.close()`, `server!.close()`, `(server as any).close()`,
// `server.dispose()` (msw 2.12.7 có `dispose()`; kể cả `[Symbol.dispose]` và khai báo `using`). Mỗi đường một mảnh dưới đây.
/** Phương thức đóng / mở lại / huỷ máy chủ giả. */
const PHUONG_THUC = "(?:listen|close|dispose)"
/** Truy cập phương thức sau biểu thức máy chủ: `!` không-null của TS, `.` / `?.`, `["close"]`, `[Symbol.dispose]`. */
const TRUY_CAP = `\\s*!?\\s*(?:(?:\\?\\.|\\.)\\s*${PHUONG_THUC}\\b|\\[\\s*["'\`]${PHUONG_THUC}["'\`]|\\[\\s*Symbol\\s*\\.\\s*(?:asyncDispose|dispose)\\b)`
/** Máy chủ lấy qua THUỘC TÍNH `server` của một đối tượng bất kỳ: `m.server` (`import * as m`), `m?.server`, `m["server"]`,
 * `(await import("@/test/mocks/server")).server`. */
const THUOC_TINH_SERVER = `(?:\\??\\.\\s*server\\b|\\[\\s*["'\`]server["'\`]\\s*\\])`
/** Biểu thức máy chủ bọc ngoặc + ép kiểu / không-null: `(server as any)`, `(<any>server)`, `((server!))`. */
const boc = (bieuThuc: string) => `\\(\\s*(?:<[^<>()]*>\\s*)?\\(*\\s*${bieuThuc}[^()]*\\)+`
/** `using s = server` (TS 5.2): ra khỏi khối là `[Symbol.dispose]()` — huỷ máy chủ giả. */
const KHAI_USING = (bieuThuc: string) => `\\busing\\s+[A-Za-z_$][\\w$]*\\s*=\\s*${bieuThuc}`

// Lượt sửa Codex lượt 3 (K2): bộ dò chỉ biết vài khuôn gán (`as`, `const x = …server`, tách đổi tên) nên máy chủ giả đi qua chỗ khác
// lọt hẳn — làm giá trị mặc định `const tat = (s = server) => s.close()`, làm đối số `afterAll(() => dong(server))` với
// `function dong(s) { s.close() }`. Nay MỌI lần nhắc máy chủ giả (tên + bí danh, hoặc thuộc tính `m.server`) phải ở VỊ TRÍ ĐÃ BIẾT;
// chỗ khác ⇒ ĐỎ: máy chủ đi tới nơi bộ dò không theo được.
/** Tệp NHẮC mô-đun máy chủ giả (import tĩnh / động, `vi.mock`, xuất lại …) — đọc trên mã GỐC vì đường dẫn nằm trong chuỗi. Chỉ ở
 * những tệp ấy chữ `server` mới là máy chủ giả MSW (mã ứng dụng có `server` trong chữ JSX / khoá kiểu dữ liệu không liên quan). */
const NHAC_MO_DUN_MAY_CHU = /["'`][^"'`\n]*mocks\/server(?:\.[cm]?[jt]sx?)?["'`]/
/** Từ khoá đứng trước `(` mà ngoặc ấy vẫn là ngoặc BỌC biểu thức (không phải ngoặc của lời gọi hàm). */
const TU_KHOA_TRUOC_BOC = /^(?:return|await|typeof|void|in|of|case|throw|yield|else|do|new)$/
/** Truy cập thành viên ngay sau biểu thức máy chủ (`.x` `?.x` `!.x` `[…]`) — phương thức bị cấm do `goi` / `tach` canh riêng. */
const SAU_TRUY_CAP = /^\s*!?\s*(?:\?\.|\.(?!\.)|\[)/

/** Ngoặc BỌC quanh biểu thức `ma[dau, cuoi)` (kể cả ép kiểu `<T>` đứng trước): trả `[mở, sau-đóng]` của biểu thức đã bọc; `null` nếu
 * không có — hoặc ngoặc ấy là ngoặc của lời gọi `dong(server)` (trước nó là tên / `)` / `]`, trừ từ khoá `return` / `await` …). */
function boNgoac(ma: string, dau: number, cuoi: number): [number, number] | null {
  let k = dau - 1
  while (k >= 0 && /\s/.test(ma[k])) k -= 1
  if (ma[k] === ">") {
    let sau = 0
    for (; k >= 0; k -= 1) {
      if (ma[k] === ">") sau += 1
      else if (ma[k] === "<" && --sau === 0) break
    }
    k -= 1
    while (k >= 0 && /\s/.test(ma[k])) k -= 1
  }
  if (ma[k] !== "(") return null
  let t = k - 1
  while (t >= 0 && /\s/.test(ma[t])) t -= 1
  if (t >= 0 && /[)\]]/.test(ma[t])) return null
  if (t >= 0 && /[\w$]/.test(ma[t])) {
    let s = t
    while (s > 0 && /[\w$]/.test(ma[s - 1])) s -= 1
    if (!TU_KHOA_TRUOC_BOC.test(ma.slice(s, t + 1))) return null
  }
  let sau = 1
  let j = cuoi
  for (; j < ma.length && sau > 0; j += 1) {
    if (ma[j] === "(") sau += 1
    else if (ma[j] === ")") sau -= 1
  }
  return sau === 0 ? [k, j] : null
}

/** Phương thức đọc được ngay sau một truy cập (`.close`, `?.listen`, `["dispose"]`, `[Symbol.dispose]`); `""` nếu không đọc được. */
function phuongThucSau(sau: string): string {
  const m = /^\s*!?\s*(?:(?:\?\.|\.)\s*([A-Za-z_$][\w$]*)|\[\s*"([^"]*)"\s*\]|\[\s*Symbol\s*\.\s*(dispose|asyncDispose)\b)/.exec(sau)
  return m ? (m[1] ?? m[2] ?? m[3] ?? "") : ""
}

/** Một lần nhắc máy chủ giả ở `ma[dau, cuoi)`: `null` = vị trí đã biết; "cam" = gọi phương thức bị cấm qua ngoặc bọc có ngoặc lồng
 * (`(server as unknown as { close(): void }).close()` — `boc` chỉ biết `[^()]*`); chuỗi khác = đoạn mã ở vị trí KHÔNG theo được.
 * Vị trí đã biết: truy cập thành viên ngay sau (kể cả qua ngoặc bọc / ép kiểu); câu `import { … }`; khai báo `const server`; khai
 * bí danh `const x = server` (`tenMayChu` theo tiếp); nguồn của phép tách `const { a } = server` (không `...`) và đích của nó
 * `const { server } = …`; khoá thuộc tính / kiểu `{ server: … }`; `typeof server`. Lần nhắc là THUỘC TÍNH (`loai` "cham" =
 * `m.server`, "ngoac" = `m["server"]`; `dau` = đầu tên đối tượng): chỉ nhận phép tách, và bí danh dạng "cham" — đúng các khuôn
 * `tenMayChu` / `tachQuaThuocTinh` theo được. */
function viTriMayChu(ma: string, dau: number, cuoi: number, loai: "ten" | "cham" | "ngoac"): string | null {
  const truoc = ma.slice(Math.max(0, dau - 300), dau)
  const sau = ma.slice(cuoi, cuoi + 300)
  if (SAU_TRUY_CAP.test(sau)) return null
  if (loai !== "ten") {
    if (/\b(?:const|let|var)\s*\{[^{}.]*\}\s*(?::[^=;]+)?=\s*$/.test(truoc)) return null
    if (loai === "cham" && /\b(?:const|let|var)\s+[A-Za-z_$][\w$]*\s*(?::[^=;]+)?=\s*$/.test(truoc)) return null
  } else {
    if (/\bimport\s+(?:type\s+)?\{[^{}]*$/.test(truoc) && /^[^{}]*\}\s*from\b/.test(sau)) return null
    if (/\b(?:const|let|var)\s+$/.test(truoc)) return null
    // bí danh `const x = server` (`tenMayChu` theo tiếp); `using s = server` — `KHAI_USING` đã canh riêng (huỷ máy chủ)
    if (/\b(?:const|let|var|using)\s+[A-Za-z_$][\w$]*\s*(?::[^=;]+)?=\s*$/.test(truoc)) return null
    if (/\b(?:const|let|var)\s*\{[^{}.]*\}\s*(?::[^=;]+)?=\s*$/.test(truoc)) return null
    if (/\b(?:const|let|var)\s*\{[^{}]*$/.test(truoc) && /^[^{}]*\}\s*(?::[^=;]+)?=/.test(sau)) return null
    if (/^\s*\??\s*:(?!:)/.test(sau) && !/(?:\?|\bcase)\s*$/.test(truoc)) return null
    if (/\btypeof\s+$/.test(truoc)) return null
  }
  let vung: [number, number] | null = [dau, cuoi]
  for (let vong = 0; vong < 8 && vung; vong += 1) {
    vung = boNgoac(ma, vung[0], vung[1])
    if (vung && SAU_TRUY_CAP.test(ma.slice(vung[1], vung[1] + 300))) {
      return /^(?:listen|close|dispose|asyncDispose)$/.test(phuongThucSau(ma.slice(vung[1], vung[1] + 300))) ? "cam" : null
    }
  }
  return ma.slice(Math.max(0, dau - 30), cuoi + 30).replace(/\s+/g, " ").trim()
}

/** Lý do vi phạm của MỘT tệp (rỗng = sạch): tự đặt `onUnhandledRequest`, dựng máy chủ giả riêng, đóng / mở lại / huỷ máy chủ giả
 * (`server.close()`, `server.listen(…)`, `server.dispose()`, `server?.listen`, `server!.close()`, `server["listen"]`,
 * `(server as any).close()`, `const { listen } = server`, qua bí danh, qua `m.server` của `import * as m`); máy chủ giả dùng NGOÀI
 * vị trí đã biết (`viTriMayChu` — lượt sửa Codex lượt 3). */
function viPhamMayChuGia(src: string): string[] {
  const ma = boChuThich(src)
  const ly: string[] = []
  if (DAT_ON_UNHANDLED.some((r) => r.test(ma))) ly.push("tự đặt onUnhandledRequest")
  if (DUNG_MAY_CHU_RIENG.test(ma)) ly.push("dựng máy chủ giả riêng (setupServer / setupWorker)")
  for (const t of tenMayChu(ma)) {
    const e = `(?<![\\w$.])${t.replace(/\$/g, "\\$")}(?![\\w$])`
    const goi = new RegExp(`${e}${TRUY_CAP}|${boc(e)}${TRUY_CAP}|${KHAI_USING(e)}`)
    const tach = new RegExp(`\\{[^}]*\\b${PHUONG_THUC}\\b[^}]*\\}\\s*=\\s*${e}`)
    if (goi.test(ma) || tach.test(ma)) ly.push(`đóng / mở lại máy chủ giả (${t}.listen / ${t}.close)`)
  }
  const quaThuocTinh = `[\\w$)\\]]*${THUOC_TINH_SERVER}`
  const goiQuaThuocTinh = new RegExp(`${quaThuocTinh}${TRUY_CAP}|${boc(quaThuocTinh)}${TRUY_CAP}|${KHAI_USING(quaThuocTinh)}`)
  const tachQuaThuocTinh = new RegExp(`\\{[^}]*\\b${PHUONG_THUC}\\b[^}]*\\}\\s*=\\s*${quaThuocTinh}`)
  if (goiQuaThuocTinh.test(ma) || tachQuaThuocTinh.test(ma)) ly.push("đóng / mở lại máy chủ giả qua thuộc tính (m.server.listen / m.server.close)")
  if (NHAC_MO_DUN_MAY_CHU.test(src)) {
    const them = (x: string) => {
      if (!ly.includes(x)) ly.push(x)
    }
    for (const t of tenMayChu(ma)) {
      // `"server"` (chuỗi giữ nguyên của `boChuThich`) là chữ, không phải tên.
      for (const m of ma.matchAll(new RegExp(`(?<![\\w$."])${t.replace(/\$/g, "\\$")}(?![\\w$"])`, "g"))) {
        const i = m.index ?? 0
        const v = viTriMayChu(ma, i, i + m[0].length, "ten")
        if (v === "cam") them(`đóng / mở lại máy chủ giả (${t}.listen / ${t}.close)`)
        else if (v !== null) them(`máy chủ giả dùng ngoài lời gọi phương thức (${t}): ${v}`)
      }
    }
    for (const m of ma.matchAll(new RegExp(`(?<=[\\w$)\\]])\\s*${THUOC_TINH_SERVER}`, "g"))) {
      let i = m.index ?? 0
      while (i > 0 && /[\w$]/.test(ma[i - 1])) i -= 1 // đầu tên đối tượng (`mocks` của `mocks.server`)
      const v = viTriMayChu(ma, i, (m.index ?? 0) + m[0].length, m[0].includes("[") ? "ngoac" : "cham")
      if (v === "cam") them("đóng / mở lại máy chủ giả qua thuộc tính (m.server.listen / m.server.close)")
      else if (v !== null) them(`máy chủ giả dùng ngoài lời gọi phương thức (m.server): ${v}`)
    }
  }
  return ly
}

/** Phép kiểm trên một TẬP tệp (hàm thuần — ca âm dùng tập giả): mọi tệp không thuộc `MIEN_TRU_CO_CHE` có vi phạm ⇒ liệt kê. */
function viPhamTrenCay(tep: { rel: string; src: string }[]): string[] {
  return tep
    .filter((t) => !MIEN_TRU_CO_CHE.includes(t.rel))
    .map((t) => ({ rel: t.rel, ly: viPhamMayChuGia(t.src) }))
    .filter((t) => t.ly.length > 0)
    .map((t) => `${t.rel}: ${t.ly.join("; ")}`)
}

/** Mọi tệp mã dưới `src` (`.ts` `.tsx` `.js` `.jsx` `.mts` `.cts` …) — tệp test, trợ giúp test, cả mã ứng dụng. */
function moiTepMa(): string[] {
  const out: string[] = []
  const di = (d: string) => {
    for (const e of fs.readdirSync(path.join(SRC, d), { withFileTypes: true })) {
      const p = d === "" ? e.name : `${d}/${e.name}`
      if (e.isDirectory()) di(p)
      else if (/\.[cm]?[jt]sx?$/.test(e.name)) out.push(p)
    }
  }
  di("")
  return out.sort()
}

// Văn bản mẫu cho ca âm — ghép chuỗi để chính tệp này không chứa mẫu vi phạm nguyên văn.
const S = "ser" + "ver"
const O = "onUnhandled" + "Request"
const DAU_TEP_MOI = `import { chanRequestRo } from "@/test/review-sessions-msw"\nimport { ${S} } from "@/test/mocks/server"\n\nchanRequestRo()\n`
const DAU_NS = `import { chanRequestRo } from "@/test/review-sessions-msw"\nimport * as mocks from "@/test/mocks/server"\n\nchanRequestRo()\n`
const MAU_VI_PHAM: [string, string][] = [
  ["đóng rồi mở lại với bypass (kịch bản Codex)", `${DAU_TEP_MOI}beforeAll(() => {\n  ${S}.close()\n  ${S}.listen({ ${O}: "bypass" })\n})\n`],
  ["chỉ mở lại với warn", `${DAU_TEP_MOI}beforeAll(() => ${S}.listen({ ${O}: "warn" }))\n`],
  ["tuỳ chọn qua biến", `${DAU_TEP_MOI}const tuyChon = { ${O}: "bypass" as const }\n`],
  ["thuộc tính viết tắt", `${DAU_TEP_MOI}const ${O} = "bypass"\nconst t = { ${O} }\n`],
  ["khoá có nháy", `${DAU_TEP_MOI}const t = { "${O}": "bypass" }\n`],
  ["gán qua []", `${DAU_TEP_MOI}const t: Record<string, string> = {}\nt["${O}"] = "bypass"\n`],
  ["chỉ đóng máy chủ (request rơi ra mạng)", `${DAU_TEP_MOI}afterAll(() => ${S}.close())\n`],
  ["bí danh máy chủ", `import { ${S} as mayChu } from "@/test/mocks/server"\nchanRequestRo()\nbeforeAll(() => mayChu.close())\n`],
  ["tách hàm ra khỏi máy chủ", `${DAU_TEP_MOI}const { listen } = ${S}\n`],
  ["dựng máy chủ giả riêng", `import { setup${"Server"} } from "msw/node"\nconst rieng = setup${"Server"}()\n`],
  // Lượt sửa Codex lượt 2 (K2) — mỗi dạng một mẫu, mỗi mẫu chỉ phạm MỘT điều (đóng / mở lại / huỷ máy chủ giả):
  ["import * as m rồi m.server.close()", `${DAU_NS}afterAll(() => mocks.${S}.close())\n`],
  ["import * as m rồi m.server.listen()", `${DAU_NS}beforeAll(() => mocks.${S}.listen())\n`],
  ['m["server"].close()', `${DAU_NS}afterAll(() => mocks["${S}"].close())\n`],
  ["tách đổi tên { server: x } = m", `${DAU_NS}const { ${S}: mc } = mocks\nafterAll(() => mc.close())\n`],
  ["không-null server!.close()", `${DAU_TEP_MOI}afterAll(() => ${S}!.close())\n`],
  ["ép kiểu (server as any).close()", `${DAU_TEP_MOI}afterAll(() => (${S} as any).close())\n`],
  ["ép kiểu (<any>server).listen()", `${DAU_TEP_MOI}beforeAll(() => (<any>${S}).listen())\n`],
  ["server.dispose()", `${DAU_TEP_MOI}afterAll(() => ${S}.dispose())\n`],
  ["dispose qua bí danh", `import { ${S} as mayChu } from "@/test/mocks/server"\nchanRequestRo()\nafterAll(() => mayChu.dispose())\n`],
  ["server[Symbol.dispose]()", `${DAU_TEP_MOI}afterAll(() => ${S}[Symbol.dispose]())\n`],
  ["khai báo using", `${DAU_TEP_MOI}it("x", () => {\n  using s = ${S}\n})\n`],
  // Lượt sửa Codex lượt 3 (K2) — máy chủ giả đi tới vị trí bộ dò không theo được; mỗi mẫu chỉ phạm MỘT điều:
  ["giá trị mặc định (s = server) => s.close() (kịch bản Codex)", `${DAU_TEP_MOI}const tat = (s = ${S}) => s.close()\nafterAll(() => tat())\n`],
  ["làm đối số dong(server) (kịch bản Codex)", `${DAU_TEP_MOI}function dong(s) { s.close() }\nafterAll(() => dong(${S}))\n`],
  ["ép kiểu có ngoặc lồng (server as unknown as { close(): void }).close()", `${DAU_TEP_MOI}afterAll(() => (${S} as unknown as { close(): void }).close())\n`],
  // Lượt sửa Codex lượt 4 (K2) — bí danh của bí danh; chuỗi BA tầng phân biệt "lặp tới điểm bất động" với "thêm một vòng":
  ["bí danh của bí danh const mc4 = mc (kịch bản Codex)", `${DAU_TEP_MOI}const mc = ${S}\nconst mc4 = mc\nafterAll(() => mc4.close())\n`],
  ["bí danh ba tầng mcA → mcB → mcC", `${DAU_TEP_MOI}const mcA = ${S}\nconst mcB = mcA\nconst mcC = mcB\nafterAll(() => mcC.close())\n`],
]
/** Mẫu sạch cho chuỗi bí danh (lượt sửa Codex lượt 4): bí danh ba tầng chỉ dùng phương thức được phép. */
const MAU_SACH_BI_DANH_LONG = `${DAU_TEP_MOI}const mcA = ${S}\nconst mcB = mcA\nconst mcC = mcB\nafterEach(() => mcC.resetHandlers())\nit("x", () => mcB.use())\n`
/** Mẫu sạch cho luật vị trí (lượt sửa Codex lượt 3): mọi VỊ TRÍ ĐÃ BIẾT — import / bí danh import, khai bí danh `const mc = server`,
 * tách `const { use: dung } = server`, khoá `{ server: mc2 } = mocks`, `const mc3 = mocks.server`, `typeof`, khoá đối tượng, ép kiểu
 * có ngoặc lồng rồi gọi phương thức được phép. */
const MAU_SACH_VI_TRI = `${DAU_TEP_MOI}import * as mocks from "@/test/mocks/server"\nimport { ${S} as mayChu } from "@/test/mocks/server"\nconst mc = ${S}\nconst { use: dung } = ${S}\nconst { ${S}: mc2 } = mocks\nconst mc3 = mocks.${S}\ntype Kieu = typeof ${S}\nconst khoa: { ${S}: number } = { ${S}: 1 }\nafterEach(() => {\n  mc.use()\n  mc2.resetHandlers()\n  mc3.use()\n  mayChu.use()\n  dung()\n  ;(${S} as unknown as { use(): void }).use()\n  return void khoa\n})\n`
/** Mẫu sạch cho các dạng mới: dùng máy chủ qua `m.server` / `server!` / `(server as …)` mà KHÔNG đóng / mở lại / huỷ. */
const MAU_SACH_DANG_MOI = `${DAU_NS}afterEach(() => mocks.${S}.resetHandlers())\nit("x", () => {\n  ${S}!.use()\n  ;(${S} as unknown as { use(): void }).use()\n  const t = { dispose() {} }\n  t.dispose()\n})\n`
const MAU_SACH = `${DAU_TEP_MOI}// không gọi ${S}.listen() — setup.ts đã gọi đúng một lần (${O} chỉ đặt ở đó)\n/* ${S}.close() cũng không */\nafterEach(() => ${S}.resetHandlers())\nit("không tự đặt ${O}", () => {\n  ${S}.use()\n  expect("http://localhost:8000/api").toBeTruthy()\n})\n`

describe("tệp test dùng MSW — chặn request rò (gói P6)", () => {
  it.each(TEST_DA_CHAN_P6)("%s gọi chanRequestRo() ở cấp tệp và KHÔNG tự đặt onUnhandledRequest", (t) => {
    // Biến thể phá: bỏ lời gọi `chanRequestRo()` ở một tệp ⇒ ĐỎ đúng tệp ấy.
    const src = docTep(t)
    expect(src).toContain(IMPORT_CHAN_REQUEST_RO)
    expect(src).toMatch(GOI_CHAN_REQUEST_RO)
    expect(src).not.toMatch(/onUnhandledRequest/)
  })

  it("phép quét thật sự thấy tệp test (không rỗng) và thấy cả tệp đã bật lẫn tệp còn nợ", () => {
    const moi = moiTepTest()
    expect(moi.length).toBeGreaterThan(200)
    const dung = moi.filter((t) => IMPORT_MAY_CHU_GIA.test(docTep(t)))
    expect(dung.length).toBeGreaterThan(CHUA_BAT_CHAN_REQUEST_RO.length)
    // Mỗi tệp gói P6 phải nằm trong tập quét được (nếu không, ca đỏ/xanh ở trên chưa chứng minh gì về cây thật).
    for (const t of TEST_DA_CHAN_P6) expect(moi, t).toContain(t)
  })

  it("MỌI tệp test import máy chủ giả MSW đều gọi chanRequestRo() — trừ danh sách nợ (tệp MỚI không được quên)", () => {
    // Biến thể phá: thêm một tệp test import `@/test/mocks/server` mà không gọi `chanRequestRo()` và không vào danh sách nợ ⇒ ĐỎ.
    const quenGoi = moiTepTest().filter((t) => {
      const src = docTep(t)
      return IMPORT_MAY_CHU_GIA.test(src) && !GOI_CHAN_REQUEST_RO.test(src) && !CHUA_BAT_CHAN_REQUEST_RO.includes(t)
    })
    expect(quenGoi, "tệp test MSW chưa chặn request rò và chưa khai nợ: " + quenGoi.join(", ")).toEqual([])
  })

  it("danh sách nợ không trùng lặp, không chứa tệp P6, và đã sắp xếp (diff gọn)", () => {
    expect(new Set(CHUA_BAT_CHAN_REQUEST_RO).size).toBe(CHUA_BAT_CHAN_REQUEST_RO.length)
    expect(CHUA_BAT_CHAN_REQUEST_RO.filter((t) => TEST_DA_CHAN_P6.includes(t))).toEqual([])
    expect([...CHUA_BAT_CHAN_REQUEST_RO].sort()).toEqual([...CHUA_BAT_CHAN_REQUEST_RO])
  })

  it.each(CHUA_BAT_CHAN_REQUEST_RO)("nợ %s: còn tồn tại, còn import máy chủ giả, CHƯA gọi chanRequestRo() (bật rồi ⇒ xoá khỏi danh sách)", (t) => {
    // Biến thể phá: bật `chanRequestRo()` ở một tệp nợ mà không xoá dòng ở đây ⇒ ĐỎ (danh sách chỉ được rút ngắn).
    const tonTai = fs.existsSync(path.join(SRC, t))
    expect(tonTai, "tệp nợ không còn tồn tại — xoá khỏi danh sách: " + t).toBe(true)
    const src = docTep(t)
    expect(IMPORT_MAY_CHU_GIA.test(src), "tệp nợ không còn import máy chủ giả — xoá khỏi danh sách: " + t).toBe(true)
    expect(GOI_CHAN_REQUEST_RO.test(src), "tệp nợ ĐÃ gọi chanRequestRo() — xoá khỏi danh sách: " + t).toBe(false)
  })

  // ── Lượt sửa Codex 03-12 (K2) ─────────────────────────────────────────────────────────────────────────────────────────────
  it.each(MAU_VI_PHAM)("bộ dò bắt tệp tự đặt onUnhandledRequest / đóng-mở lại máy chủ giả: %s", (_ten, src) => {
    expect(viPhamMayChuGia(src)).not.toEqual([])
  })

  it("bộ dò KHÔNG đỏ nhầm: chú thích nhắc server.listen(), tên ca chứa chữ onUnhandledRequest, URL trong chuỗi, resetHandlers / use", () => {
    expect(viPhamMayChuGia(MAU_SACH)).toEqual([])
  })

  it("bộ dò KHÔNG đỏ nhầm ở các dạng mới: m.server.resetHandlers(), server!.use(), (server as …).use(), dispose của đối tượng khác", () => {
    expect(viPhamMayChuGia(MAU_SACH_DANG_MOI)).toEqual([])
  })

  it("bộ dò KHÔNG đỏ nhầm ở vị trí đã biết: import / bí danh, tách, khoá { server: x }, m.server gán bí danh, typeof, ép kiểu có ngoặc lồng", () => {
    expect(viPhamMayChuGia(MAU_SACH_VI_TRI)).toEqual([])
  })

  it("bộ dò KHÔNG đỏ nhầm ở chuỗi bí danh ba tầng chỉ dùng resetHandlers / use", () => {
    expect(viPhamMayChuGia(MAU_SACH_BI_DANH_LONG)).toEqual([])
  })

  it("tệp MỚI ngoài tám tệp P6 mà đóng / mở lại máy chủ giả với onUnhandledRequest ⇒ bị liệt kê (phép kiểm KHÔNG chỉ nhìn tám tệp)", () => {
    // Biến thể phá: giới hạn phép kiểm về `TEST_DA_CHAN_P6` ⇒ tệp mới (không thuộc tám tệp, có gọi chanRequestRo()) lọt ⇒ ĐỎ ở đây.
    const tepMoi = { rel: "hooks/tep-moi-p6b.test.tsx", src: MAU_VI_PHAM[0][1] }
    expect(TEST_DA_CHAN_P6).not.toContain(tepMoi.rel)
    expect(GOI_CHAN_REQUEST_RO.test(tepMoi.src), "tiền đề: tệp mẫu CÓ gọi chanRequestRo() — cái chốt cũ cho qua").toBe(true)
    expect(viPhamTrenCay([tepMoi])).toEqual([`${tepMoi.rel}: tự đặt onUnhandledRequest; đóng / mở lại máy chủ giả (server.listen / server.close)`])
  })

  it("tiền đề: bộ dò THẤY đúng cơ chế thật ở hai tệp miễn trừ (nếu không, miễn trừ là thừa / bộ dò hỏng)", () => {
    expect(viPhamMayChuGia(docTep("test/setup.ts"))).toEqual([
      "tự đặt onUnhandledRequest",
      "đóng / mở lại máy chủ giả (server.listen / server.close)",
    ])
    expect(viPhamMayChuGia(docTep("test/mocks/server.ts"))).toEqual(["dựng máy chủ giả riêng (setupServer / setupWorker)"])
  })

  it("MỌI tệp mã dưới src (ngoài hai tệp cơ chế) KHÔNG tự đặt onUnhandledRequest, KHÔNG đóng / mở lại / dựng máy chủ giả riêng", () => {
    const tep = moiTepMa()
    // Sàn của phạm vi: mọi tệp test (kể cả 369+ tệp ngoài tám tệp P6) đều nằm trong tập quét.
    expect(tep.length).toBeGreaterThan(1000)
    for (const t of [...TEST_DA_CHAN_P6, ...CHUA_BAT_CHAN_REQUEST_RO, ...moiTepTest()]) expect(tep, t).toContain(t)
    const viPham = viPhamTrenCay(tep.map((rel) => ({ rel, src: docTep(rel) })))
    expect(viPham, "tệp tự tắt / vòng qua chặn request rò:\n" + viPham.join("\n")).toEqual([])
  })
})
