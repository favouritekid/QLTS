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
 */
import fs from "node:fs"
import path from "node:path"

import { describe, expect, it } from "vitest"

const SRC = path.resolve(__dirname, "..") // frontend/src

/** Câu `import { … } from "@/test/mocks/server"` (nháy đơn / kép, một / nhiều dòng) — cùng biểu thức với `review-sessions.static.test.ts`. */
const IMPORT_MAY_CHU_GIA = /^import\s+(?:type\s+)?\{[^}]*\}\s+from\s+["']@\/test\/mocks\/server["']/m
const GOI_CHAN_REQUEST_RO = /^chanRequestRo\(\)/m
const IMPORT_CHAN_REQUEST_RO = 'import { chanRequestRo } from "@/test/review-sessions-msw"'

/** Tám tệp gói P6 đã bật (đường dẫn tính từ `frontend/src`). */
const TEST_DA_CHAN_P6 = [
  "app/(dashboard)/admin/admission-config/_components/Phase2Program/MajorProgramPanel.test.tsx",
  "app/(dashboard)/admissions/[id]/_components/priority/UtEvidenceCards.gd2f.test.tsx",
  "app/(dashboard)/admissions/[id]/_components/priority/UtEvidenceCards.test.tsx",
  "app/(dashboard)/leads/pipeline/_components/PipelineClient.test.tsx",
  "components/layouts/SocketHandler.force-logout.test.tsx",
  "components/layouts/SocketHandler.safe-link.test.tsx",
  "components/layouts/SocketHandler.test.tsx",
  "hooks/useServerFlagNavigation.test.tsx",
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
})
