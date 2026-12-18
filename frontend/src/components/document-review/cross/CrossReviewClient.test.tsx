/**
 * GĐ1b §2.2 — trang duyệt chéo. Ca BẮT BUỘC Codex 69 (phía giao diện): cùng cán bộ, cùng đơn vị, hai quyền — G1 chỉ
 * `reject` (hạn xa), G2 chỉ `verify` (hạn gần) — hàng đợi trả `{verify: G2, reject: G1}` ⇒ "Duyệt" gửi ĐÚNG G2, "Từ
 * chối" gửi ĐÚNG G1; giao diện không tự chọn một quyền cho cả hai. `null` ⇒ không nút. 409 actor_not_authorized ⇒
 * làm mới hàng đợi. Không có quyền ⇒ không gọi hàng đợi.
 *
 * Phần "tên, lọc người tư vấn, khoá nút" (cuối tệp): hiện họ tên / ngày sinh / người tư vấn / người nhận giấy / tên loại giấy,
 * ô lọc người tư vấn (lọc Ở MÁY CHỦ, đổi lọc ⇒ trang 1), khoá mọi nút thao tác khi hàng đang hiện KHÔNG phải của lựa chọn
 * hiện tại (đang tải trang / bộ lọc mới, `applied_filter` không khớp, truy vấn lỗi), tương thích máy chủ cũ, không rò dữ liệu
 * giữa hai người xem trong cùng QueryClient. Mọi dữ liệu giả.
 *
 * Phần "thẻ hồ sơ và 'Duyệt cả hồ sơ'" (cuối tệp): hàng đợi chia trang theo HỒ SƠ (`page_by=profile`, 10 hồ sơ một trang), thẻ cha
 * / thẻ con, nút cha + hộp "Duyệt cả hồ sơ" (đối chiếu với ảnh chụp thẻ, khoá theo hàng đợi, lần mở cũ không lẫn lần mở mới, đúng
 * một lần `execute`), tương thích máy chủ cũ, trang vượt cuối. Các nhóm ca phía trên dùng máy chủ giả KHÔNG nhắc `page_by`
 * (chế độ giấy) — thứ chúng canh (lọc, khoá nút, người xem) không phụ thuộc chế độ chia trang.
 */
import { Profiler, type ReactElement } from "react"
import { renderToString } from "react-dom/server"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { act, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { http, HttpResponse } from "msw"

import { crossReviewKeys } from "@/hooks/document-review/useCrossReview"
import { getCrossReviewQueue } from "@/lib/api/document-cross-review"
import { clearLastBatchId, readLastBatchId } from "@/lib/document-review/batch-session"
import { isProfilePaged } from "@/lib/document-review/cross-queue"
import { confirmationSentence } from "@/lib/document-review/messages"
import { useAuthStore } from "@/lib/stores/auth.store"
import { server } from "@/test/mocks/server"
import type { User } from "@/types/api.types"

import { API, B1, B2, loGia, renderWithClient } from "../test-helpers"
import { CrossReviewClient } from "./CrossReviewClient"

// Ca 13 đo việc GỬI LẠI của bộ gọi API chung (`lib/api/client.ts`) sau 401 / 403 CSRF — bộ gọi chỉ gửi lại khi
// `refreshAccessToken()` xong. Làm mới THẬT cần khoá Web Locks + nhật ký IndexedDB + cookie CSRF (dựng ở `src/test/phien-luot2`),
// ngoài phạm vi tệp này; để nguyên thì nó hỏng trong jsdom và bộ gọi không gửi lại ⇒ giả nó luôn THÀNH CÔNG. Hàm thường, không
// `vi.fn`: cấu hình `mockReset` xoá thân `vi.fn` giữa các ca. Các ca khác trong tệp không gặp 401 / 403 nên không đi qua đây.
vi.mock("@/lib/api/refresh", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/refresh")>()
  return { ...actual, refreshAccessToken: async () => undefined }
})

// Ca 9 / 9b chờ ĐÚNG lúc phản hồi xem trước của lần mở cũ đã được hook xử lý xong, thay cho một khoảng chờ đoán: giữ lại lời hứa
// THẬT của từng lần gọi `previewBulkVerify` (hành vi không đổi). Hook gắn `.then` ngay khi gọi, ca `await` cùng lời hứa ấy SAU ⇒
// lượt chạy tiếp của ca đứng sau lời gọi lại của hook. Hàm thường, không `vi.fn` (cấu hình `mockReset`).
const { huaXemTruoc } = vi.hoisted(() => ({ huaXemTruoc: [] as Array<Promise<unknown>> }))
vi.mock("@/lib/api/document-bulk", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/document-bulk")>()
  return {
    ...actual,
    previewBulkVerify: (...args: Parameters<typeof actual.previewBulkVerify>) => {
      const hua = actual.previewBulkVerify(...args)
      huaXemTruoc.push(hua)
      return hua
    },
  }
})

const C = `${API}/api/admissions/cross-review`
const G1 = 11 // chỉ từ chối, hạn xa hơn
const G2 = 22 // chỉ duyệt, hạn gần hơn

const QUYEN = {
  eligible: true,
  grants: [
    { grant_id: G1, unit_id: 3, allow_verify: false, allow_reject: true, expires_at: "2026-11-30T10:00:00Z" },
    { grant_id: G2, unit_id: 3, allow_verify: true, allow_reject: false, expires_at: "2026-11-20T10:00:00Z" },
  ],
}

function muc(over: Record<string, unknown>) {
  return {
    profile_id: 5,
    document_row_id: 101,
    document_type_code: "cccd",
    row_version: 4,
    actual_submission_format: "original",
    profile_status: "submitted",
    grant_id_by_action: { verify: G2, reject: G1 },
    ...over,
  }
}

/** Người xem giả: hàng đợi chỉ được hỏi khi đã biết mã người xem (khoá truy vấn theo người). */
function nguoiXem(id: number): User {
  return { id, username: `nguoi${id}`, email: `nguoi${id}@vi-du.test`, full_name: `Người xem ${id}`, role: "officer", status: "active" }
}
function datNguoiXem(user: User | null) {
  useAuthStore.setState({ user, isAuthenticated: user !== null })
}

let soQueue = 0
let trangHoi: Record<string, string>[] = []
let thanVerify: unknown[] = []
let thanReject: unknown[] = []
let thanXemTruoc: unknown[] = []
/** Phản hồi hàng đợi đang GIỮ (test gọi `thaGiu()` để trả) — mô phỏng "đang tải lượt mới". */
let dangGiu: Array<() => void> = []
/** Bật ⇒ máy chủ giả trả 500 cho hàng đợi (nơi dùng `loi`). */
let loiBat = false
/** Mọi lần gửi `execute` tới máy chủ giả: mã lô trong đường dẫn + thân. */
let lanExecute: Array<{ batchId: string; than: unknown }> = []

function hangDoi(items: unknown[]) {
  server.use(
    http.get(`${C}/eligibility`, () => HttpResponse.json(QUYEN)),
    http.get(`${C}/queue`, ({ request }) => {
      soQueue++
      trangHoi.push(Object.fromEntries(new URL(request.url).searchParams))
      return HttpResponse.json({ items, page: 1, page_size: 50, total_count: items.length })
    }),
    http.get(`${C}/bulk-verify`, () => HttpResponse.json({ items: [], next_cursor: null, can_view_all: false })),
  )
}

beforeEach(() => {
  datNguoiXem(nguoiXem(1))
  dangGiu = []
  loiBat = false
  soQueue = 0
  trangHoi = []
  thanVerify = []
  thanReject = []
  thanXemTruoc = []
  lanExecute = []
  huaXemTruoc.length = 0
  clearLastBatchId()
  server.use(
    http.post(`${C}/verify`, async ({ request }) => {
      thanVerify.push(await request.json())
      return HttpResponse.json({ profile_id: 5, document_row_id: 101, action: "verify", new_status: "verified", row_version: 5 })
    }),
    http.post(`${C}/reject`, async ({ request }) => {
      thanReject.push(await request.json())
      return HttpResponse.json({ profile_id: 5, document_row_id: 101, action: "reject", new_status: "rejected", row_version: 5 })
    }),
  )
})
afterEach(() => {
  server.resetHandlers()
  datNguoiXem(null)
  clearLastBatchId()
})

describe("CrossReviewClient", () => {
  it("không có quyền còn hiệu lực ⇒ báo, KHÔNG gọi hàng đợi", async () => {
    server.use(
      http.get(`${C}/eligibility`, () => HttpResponse.json({ eligible: false, grants: [] })),
      http.get(`${C}/queue`, () => {
        soQueue++
        return HttpResponse.json({ items: [], page: 1, page_size: 50, total_count: 0 })
      }),
    )
    renderWithClient(<CrossReviewClient />)
    expect(await screen.findByTestId("khong-co-quyen-cheo")).toBeInTheDocument()
    expect(soQueue).toBe(0)
  })

  it("Codex 69: {verify: G2, reject: G1} ⇒ Duyệt gửi G2, Từ chối gửi G1 (kèm expected_row_version, lý do)", async () => {
    hangDoi([muc({})])
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    await u.click(await screen.findByRole("button", { name: "Duyệt giấy cccd của hồ sơ #5" }))
    await waitFor(() => expect(thanVerify).toHaveLength(1))
    expect(thanVerify[0]).toEqual({ grant_id: G2, profile_id: 5, document_row_id: 101, expected_row_version: 4 })
    // hàng đợi hỏi theo SỐ TRANG (bản 5 B2), chia theo HỒ SƠ, mỗi trang 10 hồ sơ
    expect(trangHoi[0]).toEqual({ page: "1", page_size: "10", page_by: "profile" })

    await u.click(screen.getByRole("button", { name: "Từ chối giấy cccd của hồ sơ #5" }))
    const hop = await screen.findByRole("dialog")
    await u.type(within(hop).getByLabelText(/Lý do từ chối/), "giấy mờ")
    await u.click(within(hop).getByRole("button", { name: "Từ chối" }))
    await waitFor(() => expect(thanReject).toHaveLength(1))
    expect(thanReject[0]).toEqual({
      grant_id: G1,
      profile_id: 5,
      document_row_id: 101,
      expected_row_version: 4,
      reason: "giấy mờ",
    })
  })

  it("verify = null ⇒ không nút Duyệt; reject = null ⇒ không nút Từ chối", async () => {
    hangDoi([
      muc({ document_row_id: 101, grant_id_by_action: { verify: null, reject: G1 } }),
      muc({ document_row_id: 102, document_type_code: "hoc_ba_thpt", grant_id_by_action: { verify: G2, reject: null } }),
    ])
    renderWithClient(<CrossReviewClient />)
    await screen.findByTestId("hang-doi-cheo")
    expect(screen.queryByRole("button", { name: "Duyệt giấy cccd của hồ sơ #5" })).toBeNull()
    expect(screen.getByRole("button", { name: "Từ chối giấy cccd của hồ sơ #5" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Duyệt giấy hoc_ba_thpt của hồ sơ #5" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Từ chối giấy hoc_ba_thpt của hồ sơ #5" })).toBeNull()
  })

  it("409 actor_not_authorized ⇒ làm mới hàng đợi", async () => {
    hangDoi([muc({})])
    server.use(
      http.post(`${C}/verify`, () =>
        HttpResponse.json(
          { reason_code: "actor_not_authorized", error_code: "ACTOR_NOT_AUTHORIZED", detail: "x" },
          { status: 409 },
        ),
      ),
    )
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    await u.click(await screen.findByRole("button", { name: "Duyệt giấy cccd của hồ sơ #5" }))
    await waitFor(() => expect(soQueue).toBeGreaterThanOrEqual(2))
  })

  it("máy chủ CŨ (không page_by) phân trang theo giấy theo page_size máy chủ trả (50): total_count 120 ⇒ Trang 1/3; 'Trang sau' hỏi page=2", async () => {
    server.use(
      http.get(`${C}/eligibility`, () => HttpResponse.json(QUYEN)),
      http.get(`${C}/queue`, ({ request }) => {
        const q = Object.fromEntries(new URL(request.url).searchParams)
        trangHoi.push(q)
        return HttpResponse.json({ items: [muc({})], page: Number(q.page), page_size: 50, total_count: 120 })
      }),
      http.get(`${C}/bulk-verify`, () => HttpResponse.json({ items: [], next_cursor: null, can_view_all: false })),
    )
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    expect(await screen.findByTestId("phan-trang-cheo")).toHaveTextContent("Trang 1/3")
    await u.click(screen.getByRole("button", { name: "Trang sau" }))
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "2", page_size: "10", page_by: "profile" }))
  })

  it("hàng đợi 403 ⇒ báo không có quyền gọn (bản 5 B7)", async () => {
    server.use(
      http.get(`${C}/eligibility`, () => HttpResponse.json(QUYEN)),
      http.get(`${C}/queue`, () => HttpResponse.json({ detail: "Forbidden" }, { status: 403 })),
      http.get(`${C}/bulk-verify`, () => HttpResponse.json({ items: [], next_cursor: null, can_view_all: false })),
    )
    renderWithClient(<CrossReviewClient />)
    expect(await screen.findByText("Bạn không có quyền xem hàng đợi duyệt chéo.")).toBeInTheDocument()
  })

  it("nút lô theo TỪNG quyền duyệt của hàng đợi", async () => {
    hangDoi([muc({ profile_id: 5 }), muc({ profile_id: 6, document_row_id: 103 })])
    renderWithClient(<CrossReviewClient />)
    expect(await screen.findByRole("button", { name: /Duyệt lô theo quyền #22/ })).toHaveTextContent("2 hồ sơ")
    expect(screen.queryByRole("button", { name: /Duyệt lô theo quyền #11/ })).toBeNull()
  })

  // Nút lô gom ĐÚNG hồ sơ của quyền duyệt ấy trong trang đang hiện: hai quyền duyệt (5, 7) trên cùng trang; hồ sơ 101 có hai giấy
  // (phải ra MỘT hồ sơ); hồ sơ 104 chỉ có quyền từ chối (không vào lô nào); tổng 120 giấy nên còn trang khác không liên quan.
  // So thân xem trước như TẬP (sắp thứ tự, không trùng). Biến thể phá: tập chụp lúc mở hộp (`profiles` của quyền) thành mọi hồ sơ trên trang
  // ⇒ thân có cả hồ sơ của quyền kia (và 104) ⇒ ĐỎ ở so tập hồ sơ; hoặc lấy nhầm quyền ⇒ ĐỎ ở cả `grant_id` lẫn tập hồ sơ.
  it.each<[number, number[]]>([
    [5, [101, 102]],
    [7, [103]],
  ])("duyệt lô theo quyền #%i ⇒ thân xem trước chứa ĐÚNG tập hồ sơ của quyền ấy trên trang hiện tại", async (quyen, hoSo) => {
    const nhomQuyen = (verify: number | null, reject: number | null) => ({ verify, reject })
    server.use(
      http.get(`${C}/eligibility`, () =>
        HttpResponse.json({
          eligible: true,
          grants: [
            { grant_id: 5, unit_id: 3, allow_verify: true, allow_reject: false, expires_at: "2026-11-30T10:00:00Z" },
            { grant_id: 7, unit_id: 4, allow_verify: true, allow_reject: true, expires_at: "2026-11-30T10:00:00Z" },
          ],
        }),
      ),
      http.get(`${C}/queue`, () =>
        HttpResponse.json({
          items: [
            muc({ profile_id: 101, document_row_id: 1011, grant_id_by_action: nhomQuyen(5, null) }),
            muc({ profile_id: 101, document_row_id: 1012, document_type_code: "hoc_ba_thpt", grant_id_by_action: nhomQuyen(5, null) }),
            muc({ profile_id: 102, document_row_id: 1021, grant_id_by_action: nhomQuyen(5, null) }),
            muc({ profile_id: 103, document_row_id: 1031, grant_id_by_action: nhomQuyen(7, 7) }),
            muc({ profile_id: 104, document_row_id: 1041, grant_id_by_action: nhomQuyen(null, 7) }),
          ],
          page: 1,
          page_size: 50,
          total_count: 120,
        }),
      ),
      http.get(`${C}/bulk-verify`, () => HttpResponse.json({ items: [], next_cursor: null, can_view_all: false })),
      http.post(`${C}/bulk-verify/preview`, async ({ request }) => {
        thanXemTruoc.push(await request.json())
        return HttpResponse.json(
          {
            batch_id: B1,
            expires_at: "2026-11-17T08:30:00Z",
            counts: { profiles: hoSo.length, documents: 1, required: 1, optional: 0 },
            items: [{ profile_id: hoSo[0], document_row_id: 1011, document_type_code: "cccd", expected_row_version: 4, is_mandatory: true }],
            excluded: [],
          },
          { status: 201 },
        )
      }),
    )
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const nutLo = await screen.findByRole("button", { name: new RegExp(`Duyệt lô theo quyền #${quyen} `) })
    expect(nutLo).toHaveTextContent(`${hoSo.length} hồ sơ`)
    await u.click(nutLo)
    const hop = await screen.findByRole("dialog")
    await u.click(within(hop).getByRole("button", { name: "Xem trước" }))
    await within(hop).findByTestId("lo-xem-truoc")
    expect(thanXemTruoc).toHaveLength(1)
    const than = thanXemTruoc[0] as { profile_ids: number[]; grant_id: number; include_optional: boolean }
    expect(than.grant_id).toBe(quyen)
    expect(than.include_optional).toBe(false)
    expect([...than.profile_ids].sort((a, b) => a - b)).toEqual(hoSo)
  })

  // Codex L2 lượt 2 SỬA 1: truy vấn quyền chỉ bật SAU cổng hydrate ⇒ trước đó CHƯA có câu trả lời. Nhánh chờ phải theo "chưa có
  // câu trả lời" (`isPending`), không theo "đang tải" (`isLoading` sai khi truy vấn tắt) — nếu không trang nháy "Bạn chưa có quyền…".
  it("SỬA 1 vẽ ở máy chủ (trước hydrate, truy vấn quyền còn tắt) ⇒ trạng thái chờ, KHÔNG có 'không quyền'", () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const html = renderToString(
      <QueryClientProvider client={queryClient}>
        <CrossReviewClient />
      </QueryClientProvider>,
    )
    // Điều kiện của ca: CHƯA có câu trả lời quyền nào trong bộ đệm (không dữ liệu, không lỗi).
    const coTraLoi = queryClient
      .getQueryCache()
      .findAll({ queryKey: crossReviewKeys.eligibility() })
      .filter((q) => q.state.status !== "pending")
    expect(coTraLoi).toEqual([])
    expect(html).toContain("Đang kiểm quyền duyệt chéo")
    expect(html).not.toContain("khong-co-quyen-cheo")
  })

  it("SỬA 1 máy khách: GIỮ request quyền ⇒ MỌI lần commit tới lúc đó là trạng thái chờ, không 'không quyền'; trả eligible=false ⇒ mới hiện", async () => {
    let nhan = 0
    const treo: Array<() => void> = []
    server.use(
      http.get(`${C}/eligibility`, async () => {
        nhan++
        await new Promise<void>((tra) => treo.push(tra))
        return HttpResponse.json({ eligible: false, grants: [] })
      }),
    )
    // Ghi DOM sau MỖI lần commit (Profiler gọi trong pha commit, sau khi DOM đã đổi) — bắt cả khung hình vẽ đầu trước hydrate.
    const banGhi: Array<{ khongQuyen: boolean; cho: boolean }> = []
    const ghi = () =>
      banGhi.push({
        khongQuyen: document.querySelector('[data-testid="khong-co-quyen-cheo"]') !== null,
        cho: (document.body.textContent ?? "").includes("Đang kiểm quyền duyệt chéo"),
      })
    renderWithClient(
      <Profiler id="duyet-cheo" onRender={ghi}>
        <CrossReviewClient />
      </Profiler>,
    )
    await waitFor(() => expect(nhan).toBe(1))
    // Điều kiện của ca: request quyền ĐANG GIỮ (chưa có câu trả lời) và đã có lần commit được ghi.
    expect(treo).toHaveLength(1)
    expect(banGhi.length).toBeGreaterThan(0)
    // Bất biến: chưa có câu trả lời ⇒ không lần commit nào hiện "không quyền", lần nào cũng là trạng thái chờ.
    expect(banGhi.filter((b) => b.khongQuyen || !b.cho)).toEqual([])

    for (const tra of treo.splice(0)) tra()
    expect(await screen.findByTestId("khong-co-quyen-cheo")).toBeInTheDocument()
    expect(screen.queryByText("Đang kiểm quyền duyệt chéo…")).toBeNull()
  })
})

// ───────────────────────── Tên, lọc người tư vấn, khoá nút ─────────────────────────

const NGUOI_A = { id: 31, name: "Cán Bộ Tư Vấn A" }
const NGUOI_B = { id: 32, name: "Cán Bộ Tư Vấn B" }
const CHUA_PHAN_CONG = "Chưa phân công"

// `muc` nhận phần đè kiểu `Record<string, unknown>` nên kiểu trả về không có các trường mới ⇒ khai riêng hai trường mà máy chủ giả
// đọc để đếm ô chọn / lọc (các trường hiển thị khác chỉ đi qua MSW, không đọc trong test).
type DongGia = ReturnType<typeof muc> & { counselor_id?: number | null; counselor_name?: string | null }

/** Dòng hàng đợi của máy chủ MỚI: đủ bảy trường hiển thị. */
function dongTen(over: Record<string, unknown>): DongGia {
  return muc({
    student_name: "Học Sinh Một",
    student_dob: "2008-03-09",
    counselor_id: NGUOI_A.id,
    counselor_name: NGUOI_A.name,
    receiver_id: 41,
    receiver_name: "Cán Bộ Nhận Giấy",
    document_type_name: "Căn cước công dân",
    ...over,
  })
}

const DONG_A1 = dongTen({ profile_id: 5, document_row_id: 101 })
const DONG_A2 = dongTen({ profile_id: 6, document_row_id: 102, student_name: "Học Sinh Hai", student_dob: null })
const DONG_B1 = dongTen({
  profile_id: 7,
  document_row_id: 103,
  student_name: "Học Sinh Ba",
  counselor_id: NGUOI_B.id,
  counselor_name: NGUOI_B.name,
})
const DONG_U1 = dongTen({
  profile_id: 8,
  document_row_id: 104,
  student_name: "Học Sinh Bốn",
  counselor_id: null,
  counselor_name: null,
})

/**
 * Thân phản hồi của máy chủ có `counselors` + `applied_filter` (`counselors` tính trên TOÀN BỘ tập, trước lọc; `applied_filter`
 * nhắc lại tham số). Mặc định KHÔNG nhắc `page_by` / `total_profiles` và trả `page_size` 50 như máy chủ chưa chia theo hồ sơ
 * (chế độ giấy); `hoSo` có mặt ⇒ như máy chủ MỚI: `page_by = profile`, `page_size` = số đã xin, `total_profiles` (mặc định số hồ sơ
 * khác nhau trên trang; `tongHoSo` đè để mô phỏng nhiều trang).
 */
function thanTrang(
  tatCa: DongGia[],
  loc: DongGia[],
  q: Record<string, string>,
  tong?: number,
  hoSo?: { tongHoSo?: number },
) {
  const dem = new Map<number | null, { name: string; n: number }>()
  for (const d of tatCa) {
    const id = d.counselor_id as number | null
    dem.set(id, { name: id === null ? CHUA_PHAN_CONG : String(d.counselor_name), n: (dem.get(id)?.n ?? 0) + 1 })
  }
  const counselors = [...dem.entries()]
    .sort(([ia, a], [ib, b]) => (ia === null ? 1 : ib === null ? -1 : a.name.localeCompare(b.name, "vi")))
    .map(([id, v]) => ({ id, name: v.name, document_count: v.n }))
  return {
    items: loc,
    page: Number(q.page ?? 1),
    page_size: hoSo ? Number(q.page_size ?? 10) : 50,
    total_count: tong ?? loc.length,
    ...(hoSo
      ? { page_by: "profile" as const, total_profiles: hoSo.tongHoSo ?? new Set(loc.map((d) => d.profile_id)).size }
      : {}),
    counselors,
    applied_filter: {
      counselor_id: q.counselor_id === undefined ? null : Number(q.counselor_id),
      unassigned: q.unassigned === "true",
    },
  }
}

interface TuyChonMayChu {
  /** Trả true ⇒ GIỮ phản hồi tới khi test gọi `thaGiu()`. */
  giu?: (q: Record<string, string>) => boolean
  /** Trả true ⇒ trả 500. */
  loi?: (q: Record<string, string>) => boolean
  /** Thay `total_count` (mô phỏng nhiều trang). */
  tongCount?: number
  /** Có mặt ⇒ máy chủ MỚI: nhắc `page_by = profile` + `total_profiles` (`tongHoSo` đè số hồ sơ), `page_size` theo yêu cầu. */
  theoHoSo?: { tongHoSo?: number }
  /** Chọn dòng của trang theo tham số (mặc định: các dòng khớp bộ lọc). */
  chonDong?: (loc: DongGia[], q: Record<string, string>) => DongGia[]
  /** Chỉnh thân phản hồi cuối (bỏ / đổi `applied_filter`, `counselors`…). */
  sua?: (body: ReturnType<typeof thanTrang>, q: Record<string, string>) => Record<string, unknown>
}

const thaGiu = () => {
  for (const tra of dangGiu.splice(0)) tra()
}

const traJson = (body: Record<string, unknown>, status = 200) => HttpResponse.json(body, { status })

/** Máy chủ giả LỌC THẬT theo `counselor_id` / `unassigned` như máy chủ mới. */
function mayChuLoc(tatCa: DongGia[], tuy: TuyChonMayChu = {}) {
  server.use(
    http.get(`${C}/eligibility`, () => HttpResponse.json(QUYEN)),
    http.get(`${C}/bulk-verify`, () => HttpResponse.json({ items: [], next_cursor: null, can_view_all: false })),
    http.get(`${C}/queue`, async ({ request }) => {
      const q = Object.fromEntries(new URL(request.url).searchParams)
      soQueue++
      trangHoi.push(q)
      if (tuy.giu?.(q)) await new Promise<void>((tra) => dangGiu.push(tra))
      if (tuy.loi?.(q)) return traJson({ detail: "lỗi giả" }, 500)
      const idLoc = q.counselor_id === undefined ? null : Number(q.counselor_id)
      const khop = tatCa.filter((d) =>
        q.unassigned === "true" ? d.counselor_id === null : idLoc === null || d.counselor_id === idLoc,
      )
      const body = thanTrang(tatCa, tuy.chonDong ? tuy.chonDong(khop, q) : khop, q, tuy.tongCount, tuy.theoHoSo)
      return traJson(tuy.sua ? tuy.sua(body, q) : body)
    }),
  )
}

/** Như `renderWithClient`, nhưng thử lại nhanh (hook hàng đợi tự thử lại 5xx hai lần) để ca lỗi không chờ hàng giây. */
function renderCheo(ui: ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, retryDelay: 1 }, mutations: { retry: false } },
  })
  const utils = render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
  return { queryClient, ...utils }
}

const NUT_THAO_TAC = /^(Duyệt|Từ chối) giấy /
const NUT_LO = /Duyệt lô theo quyền #22/

function moiNutThaoTac(): HTMLElement[] {
  const nut = screen.getAllByRole("button", { name: NUT_THAO_TAC })
  expect(nut.length).toBeGreaterThan(0)
  return nut
}

describe("CrossReviewClient — tên, lọc người tư vấn, khoá nút", () => {
  it("thẻ hiện họ tên + ngày sinh dd/mm/yyyy, người tư vấn (thẻ hồ sơ), người nhận giấy và tên loại giấy tiếng Việt (thẻ giấy)", async () => {
    mayChuLoc([DONG_A1])
    renderWithClient(<CrossReviewClient />)
    const the = await screen.findByTestId("the-ho-so-cheo")
    expect(the).toHaveTextContent("Hồ sơ #5 · Học Sinh Một (09/03/2008)")
    expect(the).toHaveTextContent("Tư vấn: Cán Bộ Tư Vấn A")
    const giay = within(the).getByTestId("the-giay-cheo")
    expect(giay).toHaveTextContent("Căn cước công dân")
    expect(giay).toHaveTextContent("Người nhận giấy: Cán Bộ Nhận Giấy")
    expect(giay.textContent).not.toContain("Tư vấn:")
    expect(screen.getByRole("button", { name: "Duyệt giấy Căn cước công dân của hồ sơ #5" })).toBeEnabled()
    expect(screen.getByRole("button", { name: "Từ chối giấy Căn cước công dân của hồ sơ #5" })).toBeEnabled()
  })

  it("học sinh không có ngày sinh ⇒ KHÔNG in dấu ngoặc rỗng; chưa phân công ⇒ 'Tư vấn: Chưa phân công'", async () => {
    mayChuLoc([DONG_A2, DONG_U1])
    renderWithClient(<CrossReviewClient />)
    const hang = await screen.findByTestId("hang-doi-cheo")
    const the = within(hang).getAllByTestId("the-ho-so-cheo")
    expect(the).toHaveLength(2)
    expect(the[0]).toHaveTextContent("Hồ sơ #6 · Học Sinh Hai")
    expect(the[0]).toHaveTextContent("Căn cước công dân")
    expect(hang.textContent).not.toContain("()")
    expect(the[1]).toHaveTextContent("Hồ sơ #8 · Học Sinh Bốn (09/03/2008)")
    expect(the[1]).toHaveTextContent("Tư vấn: Chưa phân công")
    expect(the[1]).toHaveTextContent("Người nhận giấy: Cán Bộ Nhận Giấy")
  })

  it("chọn người tư vấn / chưa phân công / tất cả ⇒ gọi API đúng tham số VÀ về trang 1 (đang ở trang 2)", async () => {
    mayChuLoc([DONG_A1, DONG_A2, DONG_B1, DONG_U1], { tongCount: 120 })
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const loc = await screen.findByTestId("loc-nguoi-tu-van")
    expect(within(loc).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Tất cả",
      "Cán Bộ Tư Vấn A (2)",
      "Cán Bộ Tư Vấn B (1)",
      "Chưa phân công (1)",
    ])
    await u.click(await screen.findByRole("button", { name: "Trang sau" }))
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "2", page_size: "10", page_by: "profile" }))
    await screen.findByText(/Trang 2\/3/)

    await u.selectOptions(loc, String(NGUOI_A.id))
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "1", page_size: "10", page_by: "profile", counselor_id: String(NGUOI_A.id) }))
    await screen.findByText(/Trang 1\/3/)

    await u.selectOptions(loc, "unassigned")
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "1", page_size: "10", page_by: "profile", unassigned: "true" }))

    await u.selectOptions(loc, "Tất cả")
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "1", page_size: "10", page_by: "profile" }))
  })

  it("lọc theo người tư vấn ⇒ hàng chỉ còn giấy của người ấy; nút lô và thân xem trước chỉ gồm hồ sơ của trang đã lọc", async () => {
    mayChuLoc([DONG_A1, DONG_A2, DONG_B1, DONG_U1])
    server.use(
      http.post(`${C}/bulk-verify/preview`, async ({ request }) => {
        thanXemTruoc.push(await request.json())
        return HttpResponse.json(
          {
            batch_id: B1,
            expires_at: "2026-11-17T08:30:00Z",
            counts: { profiles: 2, documents: 2, required: 2, optional: 0 },
            items: [{ profile_id: 5, document_row_id: 101, document_type_code: "cccd", expected_row_version: 4, is_mandatory: true }],
            excluded: [],
          },
          { status: 201 },
        )
      }),
    )
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    expect(await screen.findByRole("button", { name: NUT_LO })).toHaveTextContent("4 hồ sơ")
    expect(screen.getByText(/Học Sinh Ba/)).toBeInTheDocument()

    await u.selectOptions(screen.getByTestId("loc-nguoi-tu-van"), String(NGUOI_A.id))
    await waitFor(() => expect(screen.queryByText(/Học Sinh Ba/)).toBeNull())
    expect(screen.queryByText(/Học Sinh Bốn/)).toBeNull()
    const nutLo = screen.getByRole("button", { name: NUT_LO })
    expect(nutLo).toHaveTextContent("2 hồ sơ")
    expect(nutLo).toBeEnabled()

    await u.click(nutLo)
    const hop = await screen.findByRole("dialog")
    await u.click(within(hop).getByRole("button", { name: "Xem trước" }))
    await within(hop).findByTestId("lo-xem-truoc")
    const than = thanXemTruoc[0] as { profile_ids: number[] }
    expect([...than.profile_ids].sort((a, b) => a - b)).toEqual([5, 6])
  })

  it("lựa chọn biến mất khỏi ô chọn (người ấy hết giấy chờ) ⇒ về 'Tất cả' và gọi lại không kèm tham số lọc", async () => {
    mayChuLoc([DONG_A1, DONG_B1], {
      sua: (body, q) =>
        q.counselor_id === String(NGUOI_A.id)
          ? { ...body, items: [], total_count: 0, counselors: body.counselors.filter((o) => o.id !== NGUOI_A.id) }
          : body,
    })
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const loc = await screen.findByTestId("loc-nguoi-tu-van")
    await u.selectOptions(loc, String(NGUOI_A.id))
    await waitFor(() => expect(trangHoi.some((q) => q.counselor_id === String(NGUOI_A.id))).toBe(true))
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "1", page_size: "10", page_by: "profile" }))
    await waitFor(() => expect(screen.getByTestId("loc-nguoi-tu-van")).toHaveValue(""))
    expect(await screen.findByText(/Học Sinh Ba/)).toBeInTheDocument()
  })

  // [L1-K3] Đổi bộ lọc khi phản hồi mới chưa về: hàng cũ còn hiện (đỡ nháy) nhưng KHÔNG ĐƯỢC thao tác trên chúng.
  it("đổi lọc khi phản hồi mới chưa về ⇒ hàng cũ còn hiện nhưng nút lô + Duyệt / Từ chối bị KHOÁ; về rồi ⇒ mở, nút lô chỉ gồm hồ sơ mới", async () => {
    mayChuLoc([DONG_A1, DONG_A2, DONG_B1, DONG_U1], { giu: (q) => q.counselor_id === String(NGUOI_A.id) })
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    expect(await screen.findByRole("button", { name: NUT_LO })).toBeEnabled()
    for (const nut of moiNutThaoTac()) expect(nut).toBeEnabled()

    await u.selectOptions(screen.getByTestId("loc-nguoi-tu-van"), String(NGUOI_A.id))
    await waitFor(() => expect(dangGiu).toHaveLength(1))
    // hàng CŨ (cả giấy của người khác) vẫn hiện, nhưng mọi nút thao tác khoá + báo đang tải
    expect(screen.getByText(/Học Sinh Ba/)).toBeInTheDocument()
    expect(screen.getByTestId("hang-doi-dang-tai")).toHaveTextContent("Đang tải…")
    expect(screen.getByRole("button", { name: NUT_LO })).toBeDisabled()
    for (const nut of moiNutThaoTac()) expect(nut).toBeDisabled()

    thaGiu()
    await waitFor(() => expect(screen.queryByTestId("hang-doi-dang-tai")).toBeNull())
    expect(screen.queryByText(/Học Sinh Ba/)).toBeNull()
    const nutLo = screen.getByRole("button", { name: NUT_LO })
    expect(nutLo).toBeEnabled()
    expect(nutLo).toHaveTextContent("2 hồ sơ")
    for (const nut of moiNutThaoTac()) expect(nut).toBeEnabled()
  })

  it("đổi TRANG khi phản hồi mới chưa về ⇒ hàng cũ còn hiện nhưng nút bị KHOÁ; về rồi ⇒ mở, nút lô chỉ gồm hồ sơ của trang mới", async () => {
    mayChuLoc([DONG_A1, DONG_B1], {
      tongCount: 120,
      chonDong: (_loc, q) => (q.page === "2" ? [DONG_B1] : [DONG_A1]),
      giu: (q) => q.page === "2",
    })
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    expect(await screen.findByRole("button", { name: NUT_LO })).toHaveTextContent("1 hồ sơ")
    for (const nut of moiNutThaoTac()) expect(nut).toBeEnabled()

    await u.click(screen.getByRole("button", { name: "Trang sau" }))
    await waitFor(() => expect(dangGiu).toHaveLength(1))
    expect(screen.getByText(/Học Sinh Một/)).toBeInTheDocument()
    expect(screen.getByTestId("hang-doi-dang-tai")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: NUT_LO })).toBeDisabled()
    for (const nut of moiNutThaoTac()) expect(nut).toBeDisabled()

    thaGiu()
    expect(await screen.findByText(/Học Sinh Ba/)).toBeInTheDocument()
    expect(screen.queryByText(/Học Sinh Một/)).toBeNull()
    expect(screen.queryByTestId("hang-doi-dang-tai")).toBeNull()
    expect(screen.getByRole("button", { name: NUT_LO })).toBeEnabled()
    for (const nut of moiNutThaoTac()) expect(nut).toBeEnabled()
  })

  // [L1-K4] Cửa sổ deploy / lùi bản: giao diện mới + máy chủ CŨ (không `counselors`, không `applied_filter`, dòng không có tên).
  it("máy chủ CŨ (không counselors / applied_filter / trường tên / page_by) ⇒ không lỗi, ô lọc ẩn, thẻ hiện 'Hồ sơ #số' + mã loại giấy như cũ, không nút cha, nút lẻ mở", async () => {
    hangDoi([muc({}), muc({ profile_id: 6, document_row_id: 102 })])
    renderWithClient(<CrossReviewClient />)
    const hang = await screen.findByTestId("hang-doi-cheo")
    const the = within(hang).getAllByTestId("the-ho-so-cheo")
    expect(the[0]).toHaveTextContent("Hồ sơ #5")
    expect(within(the[0]).getByTestId("the-giay-cheo")).toHaveTextContent("cccd")
    expect(hang.textContent).not.toContain("Tư vấn:")
    expect(hang.textContent).not.toContain("Người nhận giấy:")
    expect(hang.textContent).not.toContain("()")
    expect(screen.queryByRole("button", { name: "Duyệt cả hồ sơ" })).toBeNull()
    expect(screen.queryByTestId("loc-nguoi-tu-van")).toBeNull()
    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.getByRole("button", { name: NUT_LO })).toBeEnabled()
    for (const nut of moiNutThaoTac()) expect(nut).toBeEnabled()
  })

  // Máy chủ cũ BỎ QUA tham số lạ ⇒ không bao giờ được tin là đã lọc nếu không có `applied_filter` khớp.
  it.each<[string, (b: ReturnType<typeof thanTrang>) => Record<string, unknown>, boolean]>([
    [
      "đang 'Tất cả' nhưng máy chủ nói đã lọc theo người khác",
      (b) => ({ ...b, applied_filter: { counselor_id: NGUOI_B.id, unassigned: false } }),
      false,
    ],
    [
      "đã chọn một người nhưng phản hồi KHÔNG có applied_filter",
      (b) => Object.fromEntries(Object.entries(b).filter(([k]) => k !== "applied_filter")),
      true,
    ],
    [
      "đã chọn người A nhưng máy chủ nói đã lọc theo người B",
      (b) => ({ ...b, applied_filter: { counselor_id: NGUOI_B.id, unassigned: false } }),
      true,
    ],
  ])("[applied_filter không khớp] %s ⇒ nút lô + Duyệt / Từ chối KHOÁ", async (_ten, doiThan, chonNguoiA) => {
    mayChuLoc([DONG_A1, DONG_A2, DONG_B1], { sua: (body, q) => (chonNguoiA && q.counselor_id === undefined ? body : doiThan(body)) })
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    if (chonNguoiA) {
      // lượt đầu (Tất cả) khớp ⇒ mở; chọn người A ⇒ phản hồi lệch ⇒ khoá
      expect(await screen.findByRole("button", { name: NUT_LO })).toBeEnabled()
      await u.selectOptions(screen.getByTestId("loc-nguoi-tu-van"), String(NGUOI_A.id))
      await waitFor(() => expect(trangHoi.some((q) => q.counselor_id === String(NGUOI_A.id))).toBe(true))
      // đợi tới khi phản hồi THẬT (chỉ giấy của A) thay hàng cũ — trước đó nút khoá vì hàng cũ là placeholder, chưa đo được gì
      await waitFor(() => expect(screen.queryByText(/Học Sinh Ba/)).toBeNull())
      expect(screen.getByText(/Học Sinh Một/)).toBeInTheDocument()
    }
    expect(await screen.findByRole("button", { name: NUT_LO })).toBeDisabled()
    for (const nut of moiNutThaoTac()) expect(nut).toBeDisabled()
    expect(screen.getByTestId("hang-doi-dang-tai")).toBeInTheDocument()
  })

  // [L1-K6] Lớp phụ: khoá hàng đợi gồm MÃ NGƯỜI XEM. Tầng chủ (`queryClient.clear()` ở `useAuth`) KHÔNG được dùng trong ca này.
  it("đổi người xem trong CÙNG QueryClient (không qua đăng nhập) ⇒ KHÔNG hiện tên / ngày sinh của người trước, kể cả placeholder", async () => {
    let lanGoi = 0
    server.use(
      http.get(`${C}/eligibility`, () => HttpResponse.json(QUYEN)),
      http.get(`${C}/bulk-verify`, () => HttpResponse.json({ items: [], next_cursor: null, can_view_all: false })),
      http.get(`${C}/queue`, async ({ request }) => {
        lanGoi++
        const q = Object.fromEntries(new URL(request.url).searchParams)
        if (lanGoi === 1) {
          const dong = [dongTen({ student_name: "Học Sinh Của Người Xem Một", student_dob: "2001-02-03" })]
          return HttpResponse.json(thanTrang(dong, dong, q))
        }
        await new Promise<void>((tra) => dangGiu.push(tra))
        const dong = [dongTen({ profile_id: 9, document_row_id: 109, student_name: "Học Sinh Của Người Xem Hai" })]
        return HttpResponse.json(thanTrang(dong, dong, q))
      }),
    )
    const { queryClient } = renderWithClient(<CrossReviewClient />)
    expect(await screen.findByText(/Học Sinh Của Người Xem Một \(03\/02\/2001\)/)).toBeInTheDocument()

    // Người xem 2 ĐÃ có câu trả lời quyền trong bộ đệm ⇒ trang không rơi về "Đang kiểm quyền…" (nếu rơi thì ca này không đo
    // được lớp khoá hàng đợi, chỉ đo được khoá quyền).
    queryClient.setQueryData(crossReviewKeys.eligibilityOf([2, "officer"]), QUYEN)
    act(() => datNguoiXem(nguoiXem(2)))

    // Dữ liệu của người 1 phải biến mất NGAY (không còn dưới khoá của người 2, không làm placeholder)…
    await waitFor(() => expect(screen.queryByText(/Học Sinh Của Người Xem Một/)).toBeNull())
    expect(screen.queryByText(/03\/02\/2001/)).toBeNull()
    // …và hàng đợi của người 2 được hỏi riêng (đang giữ), trang đang ở nhánh hàng đợi chứ không phải "Đang kiểm quyền…".
    await waitFor(() => expect(dangGiu).toHaveLength(1))
    expect(screen.queryByText("Đang kiểm quyền duyệt chéo…")).toBeNull()
    expect(screen.getByTestId("hang-doi-dang-tai")).toBeInTheDocument()
    expect(screen.queryByText(/Học Sinh Của Người Xem Một/)).toBeNull()

    thaGiu()
    expect(await screen.findByText(/Học Sinh Của Người Xem Hai/)).toBeInTheDocument()
    expect(screen.queryByText(/Học Sinh Của Người Xem Một/)).toBeNull()
  })

  it("chưa biết mã người xem ⇒ KHÔNG gọi hàng đợi", async () => {
    datNguoiXem(null)
    mayChuLoc([DONG_A1])
    renderWithClient(<CrossReviewClient />)
    await screen.findByTestId("quyen-cheo-dang-co")
    await new Promise((tra) => setTimeout(tra, 50))
    expect(soQueue).toBe(0)
    expect(screen.getByTestId("hang-doi-dang-tai")).toBeInTheDocument()
  })

  // [L2-K8c] Truy vấn LỖI là trạng thái RIÊNG — không phải "Đang tải…" — và không được khoá nút vĩnh viễn.
  it("lỗi 500 khi đang chọn lọc ⇒ câu lỗi + 'Tải lại', KHÔNG 'Đang tải…'; bấm 'Tải lại' ⇒ gọi lại, đúng về ⇒ mở", async () => {
    mayChuLoc([DONG_A1, DONG_A2, DONG_B1], { loi: (q) => loiBat && q.counselor_id === String(NGUOI_A.id) })
    const u = userEvent.setup()
    renderCheo(<CrossReviewClient />)
    await screen.findByTestId("hang-doi-cheo")
    loiBat = true
    await u.selectOptions(screen.getByTestId("loc-nguoi-tu-van"), String(NGUOI_A.id))

    const loi = await screen.findByTestId("hang-doi-loi")
    expect(within(loi).getByRole("alert")).toHaveTextContent("Không tải được hàng đợi — thử lại sau.")
    expect(screen.queryByTestId("hang-doi-dang-tai")).toBeNull()
    expect(screen.queryByRole("button", { name: NUT_THAO_TAC })).toBeNull()

    loiBat = false
    const truoc = soQueue
    await u.click(within(loi).getByRole("button", { name: "Tải lại" }))
    await waitFor(() => expect(soQueue).toBeGreaterThan(truoc))
    expect(await screen.findByText(/Học Sinh Hai/)).toBeInTheDocument()
    expect(screen.queryByTestId("hang-doi-loi")).toBeNull()
    expect(screen.queryByTestId("hang-doi-dang-tai")).toBeNull()
    expect(screen.getByRole("button", { name: NUT_LO })).toBeEnabled()
    for (const nut of moiNutThaoTac()) expect(nut).toBeEnabled()
  })

  it("lỗi khi làm mới SAU thao tác (hàng cũ còn giữ) ⇒ nút lô + Duyệt / Từ chối KHOÁ, có câu lỗi + 'Tải lại'; hết lỗi ⇒ mở", async () => {
    mayChuLoc([DONG_A1, DONG_B1], { loi: () => loiBat })
    const u = userEvent.setup()
    renderCheo(<CrossReviewClient />)
    await screen.findByTestId("hang-doi-cheo")
    loiBat = true
    await u.click(screen.getByRole("button", { name: "Duyệt giấy Căn cước công dân của hồ sơ #5" }))
    await waitFor(() => expect(thanVerify).toHaveLength(1))

    const loi = await screen.findByTestId("hang-doi-loi")
    // hàng cũ còn hiện (có dữ liệu cũ) nhưng KHÔNG thao tác được
    expect(screen.getByText(/Học Sinh Ba/)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: NUT_LO })).toBeDisabled()
    for (const nut of moiNutThaoTac()) expect(nut).toBeDisabled()
    expect(screen.queryByTestId("hang-doi-dang-tai")).toBeNull()

    loiBat = false
    await u.click(within(loi).getByRole("button", { name: "Tải lại" }))
    await waitFor(() => expect(screen.queryByTestId("hang-doi-loi")).toBeNull())
    expect(screen.getByRole("button", { name: NUT_LO })).toBeEnabled()
    for (const nut of moiNutThaoTac()) expect(nut).toBeEnabled()
  })

  it("lỗi khi đang chọn lọc ⇒ có lối ra: 'Bỏ lọc' về 'Tất cả' và gọi lại không kèm tham số lọc", async () => {
    mayChuLoc([DONG_A1, DONG_B1], { loi: (q) => loiBat && q.counselor_id === String(NGUOI_A.id) })
    const u = userEvent.setup()
    renderCheo(<CrossReviewClient />)
    await screen.findByTestId("hang-doi-cheo")
    loiBat = true
    await u.selectOptions(screen.getByTestId("loc-nguoi-tu-van"), String(NGUOI_A.id))
    const loi = await screen.findByTestId("hang-doi-loi")
    await u.click(within(loi).getByRole("button", { name: "Bỏ lọc" }))
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "1", page_size: "10", page_by: "profile" }))
    await waitFor(() => expect(screen.queryByTestId("hang-doi-loi")).toBeNull())
    expect(await screen.findByText(/Học Sinh Ba/)).toBeInTheDocument()
  })

  it("hai người tư vấn TRÙNG tên ⇒ ô chọn thêm '· #mã' cho từng người để không chọn nhầm", async () => {
    const trungTen = "Cán Bộ Trùng Tên"
    mayChuLoc([
      dongTen({ profile_id: 5, document_row_id: 101, counselor_id: NGUOI_A.id, counselor_name: trungTen }),
      dongTen({ profile_id: 7, document_row_id: 103, counselor_id: NGUOI_B.id, counselor_name: trungTen }),
    ])
    renderWithClient(<CrossReviewClient />)
    const loc = await screen.findByTestId("loc-nguoi-tu-van")
    expect(within(loc).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Tất cả",
      `${trungTen} · #${NGUOI_A.id} (1)`,
      `${trungTen} · #${NGUOI_B.id} (1)`,
    ])
  })
})

// ─────────── Codex rà mã M4: khoá đi VÀO hộp đang mở; tập hồ sơ của hộp lô chụp lúc mở ───────────
// Hàng đợi có thể làm mới khi một hộp đang mở (sự kiện "lô xong" làm mới khoá `queue()`), ở đây gọi thẳng `invalidateQueries`
// cho đúng đường ấy. Mỗi ca chỉ canh MỘT điều: hộp Từ chối khoá / hộp lô khoá ở bước đầu / hộp lô khoá ở bước Duyệt / tập gửi đi
// là tập lúc mở hộp.

const KHOA_HOP = /Hàng đợi phía sau đang tải lại hoặc bị lỗi/

/** Máy chủ giả cho bước "Xem trước" của lô chéo: ghi thân gửi lên, trả số giấy = số hồ sơ. */
function xemTruocGia() {
  server.use(
    http.post(`${C}/bulk-verify/preview`, async ({ request }) => {
      const than = (await request.json()) as { profile_ids: number[] }
      thanXemTruoc.push(than)
      const n = than.profile_ids.length
      return HttpResponse.json(
        {
          batch_id: B1,
          expires_at: "2026-11-17T08:30:00Z",
          counts: { profiles: n, documents: n, required: n, optional: 0 },
          items: than.profile_ids.map((id, i) => ({
            profile_id: id,
            document_row_id: 1000 + i,
            document_type_code: "cccd",
            expected_row_version: 4,
            is_mandatory: true,
          })),
          excluded: [],
        },
        { status: 201 },
      )
    }),
  )
}

describe("CrossReviewClient — hộp đang mở khi hàng đợi làm mới (Codex rà mã M4)", () => {
  it("hộp Từ chối đang mở, hàng đợi làm mới bị LỖI ⇒ nút 'Từ chối' trong hộp KHOÁ + báo, không gửi; hết lỗi ⇒ gửi được", async () => {
    mayChuLoc([DONG_A1, DONG_B1], { loi: () => loiBat })
    const u = userEvent.setup()
    const { queryClient } = renderCheo(<CrossReviewClient />)
    await u.click(await screen.findByRole("button", { name: "Từ chối giấy Căn cước công dân của hồ sơ #5" }))
    const hop = await screen.findByRole("dialog")
    await u.type(within(hop).getByLabelText(/Lý do từ chối/), "giấy mờ")
    expect(within(hop).getByRole("button", { name: "Từ chối" })).toBeEnabled()
    expect(within(hop).queryByTestId("hop-tu-choi-bi-khoa")).toBeNull()

    loiBat = true
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    await waitFor(() => expect(screen.getByTestId("hang-doi-loi")).toBeInTheDocument())
    expect(within(hop).getByTestId("hop-tu-choi-bi-khoa")).toHaveTextContent(KHOA_HOP)
    expect(within(hop).getByRole("button", { name: "Từ chối" })).toBeDisabled()
    expect(thanReject).toHaveLength(0)

    loiBat = false
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    await waitFor(() => expect(screen.queryByTestId("hang-doi-loi")).toBeNull())
    expect(within(hop).queryByTestId("hop-tu-choi-bi-khoa")).toBeNull()
    await u.click(within(hop).getByRole("button", { name: "Từ chối" }))
    await waitFor(() => expect(thanReject).toHaveLength(1))
    expect(thanReject[0]).toMatchObject({ profile_id: 5, document_row_id: 101, reason: "giấy mờ" })
  })

  it("hộp lô vừa mở, hàng đợi làm mới bị LỖI ⇒ 'Xem trước' KHOÁ + báo, không gửi xem trước; hết lỗi ⇒ mở", async () => {
    mayChuLoc([DONG_A1, DONG_A2], { loi: () => loiBat })
    xemTruocGia()
    const u = userEvent.setup()
    const { queryClient } = renderCheo(<CrossReviewClient />)
    await u.click(await screen.findByRole("button", { name: NUT_LO }))
    const hop = await screen.findByRole("dialog")
    expect(within(hop).getByRole("button", { name: "Xem trước" })).toBeEnabled()

    loiBat = true
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    await waitFor(() => expect(screen.getByTestId("hang-doi-loi")).toBeInTheDocument())
    expect(within(hop).getByTestId("lo-bi-khoa")).toHaveTextContent(KHOA_HOP)
    expect(within(hop).getByRole("button", { name: "Xem trước" })).toBeDisabled()
    expect(thanXemTruoc).toHaveLength(0)

    loiBat = false
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    await waitFor(() => expect(screen.queryByTestId("hang-doi-loi")).toBeNull())
    expect(within(hop).queryByTestId("lo-bi-khoa")).toBeNull()
    expect(within(hop).getByRole("button", { name: "Xem trước" })).toBeEnabled()
  })

  it("hộp lô ở bước xem trước (đã tích xác nhận), hàng đợi làm mới bị LỖI ⇒ 'Duyệt N giấy' + 'Xem trước lại' KHOÁ; hết lỗi ⇒ mở", async () => {
    mayChuLoc([DONG_A1, DONG_A2], { loi: () => loiBat })
    xemTruocGia()
    const u = userEvent.setup()
    const { queryClient } = renderCheo(<CrossReviewClient />)
    await u.click(await screen.findByRole("button", { name: NUT_LO }))
    const hop = await screen.findByRole("dialog")
    await u.click(within(hop).getByRole("button", { name: "Xem trước" }))
    await within(hop).findByTestId("lo-xem-truoc")
    await u.click(within(hop).getByRole("checkbox"))
    expect(within(hop).getByRole("button", { name: "Duyệt 2 giấy" })).toBeEnabled()

    loiBat = true
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    await waitFor(() => expect(screen.getByTestId("hang-doi-loi")).toBeInTheDocument())
    expect(within(hop).getByTestId("lo-bi-khoa")).toHaveTextContent(KHOA_HOP)
    expect(within(hop).getByRole("button", { name: "Duyệt 2 giấy" })).toBeDisabled()
    expect(within(hop).getByRole("button", { name: "Xem trước lại" })).toBeDisabled()

    loiBat = false
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    await waitFor(() => expect(screen.queryByTestId("hang-doi-loi")).toBeNull())
    expect(within(hop).queryByTestId("lo-bi-khoa")).toBeNull()
    expect(within(hop).getByRole("button", { name: "Duyệt 2 giấy" })).toBeEnabled()
  })

  it("hộp lô đang mở mà hàng đợi làm mới ra tập KHÁC ⇒ 'Xem trước' gửi ĐÚNG tập hồ sơ lúc mở hộp", async () => {
    const ds: DongGia[] = [DONG_A1, DONG_A2]
    mayChuLoc(ds)
    xemTruocGia()
    const u = userEvent.setup()
    const { queryClient } = renderCheo(<CrossReviewClient />)
    const nutLo = await screen.findByRole("button", { name: NUT_LO })
    expect(nutLo).toHaveTextContent("2 hồ sơ")
    await u.click(nutLo)
    const hop = await screen.findByRole("dialog")
    expect(hop).toHaveTextContent("2 hồ sơ đang hiện trong hàng đợi lúc mở hộp")

    // người khác vừa xử lý giấy của hồ sơ 5, 6; máy chủ nay chỉ còn giấy của hồ sơ 7 — hàng đợi làm mới khi hộp đang mở
    ds.splice(0, ds.length, DONG_B1)
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    await waitFor(() => expect(screen.getByText(/Học Sinh Ba/)).toBeInTheDocument())
    expect(screen.queryByText(/Học Sinh Một/)).toBeNull()

    await u.click(within(hop).getByRole("button", { name: "Xem trước" }))
    await within(hop).findByTestId("lo-xem-truoc")
    expect(thanXemTruoc).toHaveLength(1)
    const than = thanXemTruoc[0] as { profile_ids: number[]; grant_id: number }
    expect(than.grant_id).toBe(G2)
    expect([...than.profile_ids].sort((a, b) => a - b)).toEqual([5, 6])
  })
})

// ───────────────────────── Thẻ hồ sơ và "Duyệt cả hồ sơ" (chia trang theo HỒ SƠ) ─────────────────────────
// Máy chủ giả ở đây là máy chủ MỚI (`theoHoSo`): nhắc lại `page_by = profile`, `total_profiles` và `page_size` đã xin. Mỗi ca chỉ
// canh MỘT bất biến; số "ca N" bám bảng ca của kế hoạch.

const NUT_CHA = "Duyệt cả hồ sơ"
const NUT_DUYET_N = /^Duyệt \d+ giấy$/

/** Một giấy của hồ sơ `hoSo`: mã dòng `dong`, tên tiếng Việt `ten`, phiên bản dòng `phienBan`. */
function giayHoSo(hoSo: number, dong: number, ten: string, phienBan = 4, them: Record<string, unknown> = {}): DongGia {
  return dongTen({
    profile_id: hoSo,
    document_row_id: dong,
    document_type_code: `ma_${dong}`,
    document_type_name: ten,
    row_version: phienBan,
    student_name: `Học Sinh ${hoSo}`,
    ...them,
  })
}

const HO_SO_5 = [giayHoSo(5, 501, "Căn cước công dân", 4), giayHoSo(5, 502, "Học bạ THPT", 7), giayHoSo(5, 503, "Ảnh thẻ", 2)]
const HO_SO_6 = [giayHoSo(6, 601, "Giấy khai sinh"), giayHoSo(6, 602, "Bằng tốt nghiệp")]

interface ThanXemTruoc {
  profile_ids: number[]
  grant_id: number
  include_optional: boolean
}

/** Một giấy máy chủ chọn vào lô: `[dòng, phiên bản]`; hồ sơ mặc định là `hoSo` của thân. */
function mucLo(hoSo: number, dong: number, phienBan: number) {
  return { profile_id: hoSo, document_row_id: dong, document_type_code: `ma_${dong}`, expected_row_version: phienBan, is_mandatory: true }
}

/** Thân xem trước của máy chủ: `chon` = `[dòng, phiên bản]` được chọn vào lô, `loai` = `[dòng, mã lý do]` bị loại. */
function xemTruocCuaHoSo(batchId: string, hoSo: number, chon: Array<[number, number]>, loai: Array<[number, string]> = []) {
  return {
    batch_id: batchId,
    expires_at: "2026-11-17T08:30:00Z",
    counts: { profiles: chon.length > 0 ? 1 : 0, documents: chon.length, required: chon.length, optional: 0 },
    items: chon.map(([dong, phienBan]) => mucLo(hoSo, dong, phienBan)),
    excluded: loai.map(([dong, lyDo]) => ({
      profile_id: hoSo,
      document_row_id: dong,
      document_type_code: `ma_${dong}`,
      reason_code: lyDo,
    })),
  }
}

/** Máy chủ giả cho bước xem trước: ghi thân gửi lên, trả thân do `tra` dựng (có thể GIỮ bằng cách chờ trong `tra`). */
function xemTruocTheo(tra: (than: ThanXemTruoc) => Record<string, unknown> | Promise<Record<string, unknown>>) {
  server.use(
    http.post(`${C}/bulk-verify/preview`, async ({ request }) => {
      const than = (await request.json()) as ThanXemTruoc
      thanXemTruoc.push(than)
      return HttpResponse.json(await tra(than), { status: 201 })
    }),
  )
}

/** Máy chủ giả cho chạy lô + tra lô: ghi MỌI lần gửi `execute`; `chay` đổi phản hồi của `execute`, `viewTra` đổi thân tra lô. */
function chayVaTraLo(
  chay?: (batchId: string, lan: number) => Response | Promise<Response>,
  viewTra: Record<string, unknown> = {},
) {
  server.use(
    http.post(`${C}/bulk-verify/:batchId/execute`, async ({ request, params }) => {
      const batchId = String(params.batchId)
      lanExecute.push({ batchId, than: await request.json() })
      if (chay) return chay(batchId, lanExecute.length)
      return HttpResponse.json(loGia({ batch_id: batchId, status: "completed" }))
    }),
    http.get(`${C}/bulk-verify/:batchId`, ({ params }) =>
      HttpResponse.json(loGia({ batch_id: String(params.batchId), ...viewTra })),
    ),
  )
}

type NguoiDung = ReturnType<typeof userEvent.setup>

/** Bấm nút "Duyệt cả hồ sơ" của thẻ thứ `chiSo` và trả về hộp vừa mở. */
async function moHopHoSo(u: NguoiDung, chiSo = 0) {
  const the = await screen.findAllByTestId("the-ho-so-cheo")
  await u.click(within(the[chiSo]).getByRole("button", { name: NUT_CHA }))
  return screen.findByRole("dialog")
}

const demLan = (chuoi: string | null, mau: string) => (chuoi ?? "").split(mau).length - 1

describe("CrossReviewClient — thẻ hồ sơ và 'Duyệt cả hồ sơ'", () => {
  it("ca 1 — hai hồ sơ (3 + 2 giấy) ⇒ hai thẻ hồ sơ, mỗi thẻ đúng giấy của mình; 'Tư vấn:' ở thẻ cha đúng MỘT lần, 'Người nhận giấy:' ở từng giấy", async () => {
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {} })
    renderWithClient(<CrossReviewClient />)
    const the = await screen.findAllByTestId("the-ho-so-cheo")
    expect(the).toHaveLength(2)
    expect(the[0]).toHaveTextContent("Hồ sơ #5 · Học Sinh 5 (09/03/2008)")
    expect(the[1]).toHaveTextContent("Hồ sơ #6 · Học Sinh 6 (09/03/2008)")
    const giay5 = within(the[0]).getAllByTestId("the-giay-cheo")
    const giay6 = within(the[1]).getAllByTestId("the-giay-cheo")
    expect(giay5).toHaveLength(3)
    expect(giay6).toHaveLength(2)
    expect(within(the[0]).getByText("Học bạ THPT")).toBeInTheDocument()
    expect(within(the[1]).queryByText("Học bạ THPT")).toBeNull()
    expect(within(the[1]).getByText("Giấy khai sinh")).toBeInTheDocument()
    expect(demLan(the[0].textContent, "Tư vấn:")).toBe(1)
    expect(demLan(the[1].textContent, "Tư vấn:")).toBe(1)
    expect(demLan(the[0].textContent, "Người nhận giấy:")).toBe(3)
    expect(demLan(the[1].textContent, "Người nhận giấy:")).toBe(2)
    for (const g of [...giay5, ...giay6]) expect(g.textContent).not.toContain("Tư vấn:")
  })

  it("ca 2 — hàng đợi xin chia theo HỒ SƠ: page=1, page_size=10, page_by=profile (không tham số nào khác)", async () => {
    mayChuLoc(HO_SO_5, { theoHoSo: {} })
    renderWithClient(<CrossReviewClient />)
    await screen.findByTestId("the-ho-so-cheo")
    expect(trangHoi[0]).toEqual({ page: "1", page_size: "10", page_by: "profile" })
  })

  it("ca 3 — 'Duyệt cả hồ sơ' ⇒ xem trước đúng thân MỘT lần, hộp liệt kê tên giấy, MỘT nút 'Duyệt 3 giấy' (không ô tích) ⇒ đúng MỘT execute với câu xác nhận; kết quả hiện, không 'Chạy lô này'", async () => {
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {} })
    xemTruocTheo((than) => xemTruocCuaHoSo(B1, than.profile_ids[0], [[501, 4], [502, 7], [503, 2]]))
    chayVaTraLo()
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const hop = await moHopHoSo(u)
    await within(hop).findByTestId("ho-so-xem-truoc")
    expect(thanXemTruoc).toEqual([{ grant_id: G2, profile_ids: [5], include_optional: false }])
    const se = within(hop).getByTestId("giay-se-duyet")
    expect(se).toHaveTextContent("Căn cước công dân")
    expect(se).toHaveTextContent("Học bạ THPT")
    expect(se).toHaveTextContent("Ảnh thẻ")
    expect(within(hop).queryByRole("checkbox")).toBeNull()
    expect(hop).toHaveTextContent(confirmationSentence(3))
    expect(lanExecute).toHaveLength(0)

    await u.click(within(hop).getByRole("button", { name: "Duyệt 3 giấy" }))
    await within(hop).findByTestId("ket-qua-lo")
    expect(lanExecute).toEqual([{ batchId: B1, than: { confirmation_text: confirmationSentence(3) } }])
    expect(thanXemTruoc).toHaveLength(1)
    expect(within(hop).queryByRole("button", { name: "Chạy lô này" })).toBeNull()
    expect(within(hop).queryByRole("button", { name: "Chốt lô" })).toBeNull()
  })

  // Ca 4, 5, 5b — H1: MỌI giấy máy chủ chọn phải khớp ĐÚNG một giấy của ảnh chụp thẻ theo (hồ sơ, dòng, phiên bản). Mỗi ca đổi
  // đúng MỘT thành phần của bộ ba; ca nào lệch cũng KHÔNG có nút "Duyệt N giấy" và không gửi execute.
  async function thuLech(muc: Array<ReturnType<typeof mucLo>>) {
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {} })
    xemTruocTheo(() => ({
      ...xemTruocCuaHoSo(B1, 5, []),
      counts: { profiles: 1, documents: muc.length, required: muc.length, optional: 0 },
      items: muc,
    }))
    chayVaTraLo()
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const hop = await moHopHoSo(u)
    expect(await within(hop).findByTestId("ho-so-lech-anh-chup")).toHaveTextContent("đóng hộp và tải lại")
    expect(within(hop).queryByRole("button", { name: NUT_DUYET_N })).toBeNull()
    expect(within(hop).queryByTestId("ho-so-xem-truoc")).toBeNull()
    expect(lanExecute).toHaveLength(0)
  }

  it("ca 4 — H1: máy chủ chọn một giấy KHÔNG có trên thẻ (mã dòng lạ) ⇒ không nút duyệt, báo đóng hộp tải lại", async () => {
    await thuLech([mucLo(5, 501, 4), mucLo(5, 999, 4)])
  })

  it("ca 5 — H1: cùng mã dòng nhưng PHIÊN BẢN dòng khác (thẻ 4, máy chủ 5) ⇒ không nút duyệt", async () => {
    await thuLech([mucLo(5, 501, 5)])
  })

  it("ca 5b — H1: cùng mã dòng, cùng phiên bản nhưng HỒ SƠ khác (6, thẻ là 5) ⇒ không nút duyệt", async () => {
    await thuLech([mucLo(6, 501, 4)])
  })

  it("ca 6 — H2: hộp mở, hàng đợi làm mới bị LỖI ⇒ 'Duyệt N giấy' + 'Xem trước lại' KHOÁ + báo, không gửi; hết lỗi ⇒ mở lại", async () => {
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {}, loi: () => loiBat })
    xemTruocTheo((than) => xemTruocCuaHoSo(B1, than.profile_ids[0], [[501, 4], [502, 7], [503, 2]]))
    chayVaTraLo()
    const u = userEvent.setup()
    const { queryClient } = renderCheo(<CrossReviewClient />)
    const hop = await moHopHoSo(u)
    await within(hop).findByTestId("ho-so-xem-truoc")
    expect(within(hop).getByRole("button", { name: "Duyệt 3 giấy" })).toBeEnabled()
    expect(within(hop).queryByTestId("ho-so-bi-khoa")).toBeNull()

    loiBat = true
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    await waitFor(() => expect(screen.getByTestId("hang-doi-loi")).toBeInTheDocument())
    expect(queryClient.isFetching({ queryKey: crossReviewKeys.queue() })).toBe(0) // khoá dưới đây do LỖI, không do đang tải (ca 6b)
    expect(within(hop).getByTestId("ho-so-bi-khoa")).toHaveTextContent(KHOA_HOP)
    expect(within(hop).getByRole("button", { name: "Duyệt 3 giấy" })).toBeDisabled()
    expect(within(hop).getByRole("button", { name: "Xem trước lại" })).toBeDisabled()
    expect(lanExecute).toHaveLength(0)

    loiBat = false
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    await waitFor(() => expect(screen.queryByTestId("hang-doi-loi")).toBeNull())
    expect(within(hop).queryByTestId("ho-so-bi-khoa")).toBeNull()
    expect(within(hop).getByRole("button", { name: "Duyệt 3 giấy" })).toBeEnabled()
    expect(within(hop).getByRole("button", { name: "Xem trước lại" })).toBeEnabled()
  })

  // Ca 6b — H2 khi hàng đợi CÙNG trang đang tải lại nền (Codex rà mã M3): không lỗi, không placeholder, chế độ hồ sơ còn nguyên,
  // chỉ có lượt tải lại chưa trả ⇒ hàng đang hiện có thể đã cũ ⇒ hộp KHOÁ tới khi lượt ấy về.
  it("ca 6b — H2: hộp mở, hàng đợi cùng trang đang tải lại nền (chưa trả) ⇒ 'Duyệt N giấy' + 'Xem trước lại' KHOÁ + báo; trả về ⇒ mở", async () => {
    let giuBat = false
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {}, giu: () => giuBat })
    xemTruocTheo((than) => xemTruocCuaHoSo(B1, than.profile_ids[0], [[501, 4], [502, 7], [503, 2]]))
    chayVaTraLo()
    const u = userEvent.setup()
    const { queryClient } = renderCheo(<CrossReviewClient />)
    const hop = await moHopHoSo(u)
    await within(hop).findByTestId("ho-so-xem-truoc")
    expect(within(hop).getByRole("button", { name: "Duyệt 3 giấy" })).toBeEnabled()
    expect(within(hop).queryByTestId("ho-so-bi-khoa")).toBeNull()

    giuBat = true
    act(() => {
      void queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() })
    })
    await waitFor(() => expect(dangGiu).toHaveLength(1))
    await waitFor(() => expect(within(hop).getByTestId("ho-so-bi-khoa")).toHaveTextContent(KHOA_HOP))
    expect(screen.queryByTestId("hang-doi-loi")).toBeNull()
    expect(within(hop).getByRole("button", { name: "Duyệt 3 giấy" })).toBeDisabled()
    expect(within(hop).getByRole("button", { name: "Xem trước lại" })).toBeDisabled()
    expect(lanExecute).toHaveLength(0)

    giuBat = false
    await act(async () => {
      for (const tra of dangGiu.splice(0)) tra()
    })
    await waitFor(() => expect(within(hop).queryByTestId("ho-so-bi-khoa")).toBeNull())
    expect(within(hop).getByRole("button", { name: "Duyệt 3 giấy" })).toBeEnabled()
    expect(within(hop).getByRole("button", { name: "Xem trước lại" })).toBeEnabled()
  })

  it("ca 7 — H2: hộp mở, hàng đợi làm mới trả phản hồi KHÔNG còn page_by (mất chế độ hồ sơ) ⇒ hộp KHOÁ; phản hồi đủ trở lại ⇒ mở", async () => {
    let mayCu = false
    mayChuLoc([...HO_SO_5, ...HO_SO_6], {
      theoHoSo: {},
      sua: (than) => (mayCu ? Object.fromEntries(Object.entries(than).filter(([k]) => k !== "page_by")) : than),
    })
    xemTruocTheo((than) => xemTruocCuaHoSo(B1, than.profile_ids[0], [[501, 4], [502, 7], [503, 2]]))
    chayVaTraLo()
    const u = userEvent.setup()
    const { queryClient } = renderCheo(<CrossReviewClient />)
    const hop = await moHopHoSo(u)
    await within(hop).findByTestId("ho-so-xem-truoc")
    expect(within(hop).getByRole("button", { name: "Duyệt 3 giấy" })).toBeEnabled()

    mayCu = true
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    // Chờ phản hồi MẤT chế độ hồ sơ đã VẼ xong (dòng đếm trang thôi có "hồ sơ") — dữ liệu mới và "hết tải" về trong cùng một lần
    // cập nhật ⇒ từ đây khoá chỉ còn do mất chế độ hồ sơ, không do đang tải lại (ca 6b) — để bản bỏ `!profilePaged` vẫn bị bắt.
    await waitFor(() => expect(screen.getByTestId("dem-trang-cheo")).not.toHaveTextContent("hồ sơ"))
    expect(queryClient.isFetching({ queryKey: crossReviewKeys.queue() })).toBe(0)
    expect(within(hop).getByTestId("ho-so-bi-khoa")).toHaveTextContent(KHOA_HOP)
    expect(screen.queryByTestId("hang-doi-loi")).toBeNull()
    expect(within(hop).getByRole("button", { name: "Duyệt 3 giấy" })).toBeDisabled()
    expect(within(hop).getByRole("button", { name: "Xem trước lại" })).toBeDisabled()
    expect(lanExecute).toHaveLength(0)

    mayCu = false
    await act(() => queryClient.invalidateQueries({ queryKey: crossReviewKeys.queue() }))
    await waitFor(() => expect(within(hop).queryByTestId("ho-so-bi-khoa")).toBeNull())
    expect(within(hop).getByRole("button", { name: "Duyệt 3 giấy" })).toBeEnabled()
  })

  it("ca 8 — H3: máy chủ không chọn giấy bắt buộc nào (0 giấy) ⇒ báo, KHÔNG có nút 'Duyệt N giấy' (kể cả 'Duyệt 0 giấy'); giấy bị loại vẫn liệt kê kèm lý do", async () => {
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {} })
    xemTruocTheo(() =>
      xemTruocCuaHoSo(B1, 5, [], [[501, "own_submission"], [502, "own_submission"], [503, "own_submission"]]),
    )
    chayVaTraLo()
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const hop = await moHopHoSo(u)
    expect(await within(hop).findByTestId("ho-so-khong-co-giay")).toBeInTheDocument()
    expect(within(hop).queryByRole("button", { name: /^Duyệt .* giấy$/ })).toBeNull()
    expect(within(hop).getByTestId("giay-khong-vao-lo")).toHaveTextContent("không tự duyệt")
    expect(lanExecute).toHaveLength(0)
  })

  // Ca 9 — H5: mở thẻ A (xem trước còn GIỮ), đóng hộp, mở thẻ B; B về TRƯỚC, A về MUỘN. Ba thứ phải thuộc về B và không bị A đè:
  // (1) danh sách giấy hiện trong hộp, (2) mã lô mà "Duyệt" gửi tới, (3) "lô gần nhất" của phiên.
  it("ca 9 — H5: lần mở cũ (A) về muộn sau lần mở mới (B) ⇒ hộp vẫn là của B, 'Duyệt' gửi ĐÚNG lô của B, 'lô gần nhất' là của B", async () => {
    const giuA: Array<() => void> = []
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {} })
    xemTruocTheo(async (than) => {
      if (than.profile_ids[0] === 5) {
        await new Promise<void>((tra) => giuA.push(tra))
        return xemTruocCuaHoSo(B1, 5, [[501, 4], [502, 7], [503, 2]])
      }
      return xemTruocCuaHoSo(B2, 6, [[601, 4], [602, 4]])
    })
    chayVaTraLo()
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const hopA = await moHopHoSo(u, 0)
    await waitFor(() => expect(giuA).toHaveLength(1))
    await u.click(within(hopA).getByRole("button", { name: "Đóng hộp" }))
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    const hopB = await moHopHoSo(u, 1)
    await within(hopB).findByTestId("ho-so-xem-truoc")
    expect(readLastBatchId()).toBe(B2)

    // A về MUỘN (sau B): chờ tới khi lời gọi lại của hook cho A đã chạy xong (lời hứa đầu tiên là của A)
    expect(huaXemTruoc).toHaveLength(2)
    await act(async () => {
      for (const tra of giuA.splice(0)) tra()
      await huaXemTruoc[0]
    })
    expect(readLastBatchId()).toBe(B2)
    expect(within(hopB).getByTestId("giay-se-duyet")).toHaveTextContent("Giấy khai sinh")
    expect(within(hopB).queryByText("Học bạ THPT")).toBeNull()
    await u.click(within(hopB).getByRole("button", { name: "Duyệt 2 giấy" }))
    await within(hopB).findByTestId("ho-so-ket-qua")
    expect(lanExecute.map((l) => l.batchId)).toEqual([B2])
    expect(readLastBatchId()).toBe(B2)
  })

  // Ca 9b — H5 qua lần THÁO trang (Codex rà mã M3): mở A (xem trước còn GIỮ), RỜI trang khi hộp A còn mở (không bấm đóng), vào
  // lại trang, mở B; B về trước, A về sau. "Lô gần nhất" nằm trong sessionStorage dùng chung ⇒ hook của trang cũ không được ghi đè.
  it("ca 9b — H5: rời trang khi xem trước của A còn chờ, vào lại mở B; A về sau B ⇒ 'lô gần nhất' vẫn là của B", async () => {
    const giuA: Array<() => void> = []
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {} })
    xemTruocTheo(async (than) => {
      if (than.profile_ids[0] === 5) {
        await new Promise<void>((tra) => giuA.push(tra))
        return xemTruocCuaHoSo(B1, 5, [[501, 4], [502, 7], [503, 2]])
      }
      return xemTruocCuaHoSo(B2, 6, [[601, 4], [602, 4]])
    })
    chayVaTraLo()
    const u = userEvent.setup()
    const trangCu = renderWithClient(<CrossReviewClient />)
    await moHopHoSo(u, 0)
    await waitFor(() => expect(giuA).toHaveLength(1))
    trangCu.unmount()
    expect(screen.queryByRole("dialog")).toBeNull()

    renderWithClient(<CrossReviewClient />)
    const hopB = await moHopHoSo(u, 1)
    await within(hopB).findByTestId("ho-so-xem-truoc")
    expect(readLastBatchId()).toBe(B2)

    expect(huaXemTruoc).toHaveLength(2)
    await act(async () => {
      for (const tra of giuA.splice(0)) tra()
      await huaXemTruoc[0]
    })
    expect(readLastBatchId()).toBe(B2)
    expect(within(hopB).getByTestId("giay-se-duyet")).toHaveTextContent("Giấy khai sinh")
  })

  it("ca 10 — một hồ sơ có HAI quyền duyệt khác nhau ⇒ thẻ ấy không có 'Duyệt cả hồ sơ' (nút lẻ còn); hồ sơ dùng một quyền vẫn có", async () => {
    mayChuLoc(
      [
        giayHoSo(5, 501, "Căn cước công dân"),
        giayHoSo(5, 502, "Học bạ THPT", 4, { grant_id_by_action: { verify: 33, reject: null } }),
        ...HO_SO_6,
      ],
      { theoHoSo: {} },
    )
    renderWithClient(<CrossReviewClient />)
    const the = await screen.findAllByTestId("the-ho-so-cheo")
    expect(within(the[0]).queryByRole("button", { name: NUT_CHA })).toBeNull()
    expect(within(the[0]).getByRole("button", { name: "Duyệt giấy Căn cước công dân của hồ sơ #5" })).toBeInTheDocument()
    expect(within(the[0]).getByRole("button", { name: "Duyệt giấy Học bạ THPT của hồ sơ #5" })).toBeInTheDocument()
    expect(within(the[1]).getByRole("button", { name: NUT_CHA })).toBeInTheDocument()
  })

  // Ca 11 — G6: thiếu một trong hai trường chia trang ⇒ KHÔNG phải chế độ hồ sơ: vẫn nhóm thẻ để hiện, không nút cha, đếm trang
  // theo số GIẤY (`total_count` / `page_size` máy chủ trả).
  it.each<[string, (than: ReturnType<typeof thanTrang>) => Record<string, unknown>]>([
    ["máy chủ cũ: không page_by, không total_profiles", (than) => than],
    ["chỉ có total_profiles (thiếu page_by)", (than) => ({ ...than, total_profiles: 2 })],
    ["chỉ có page_by = profile (thiếu total_profiles)", (than) => ({ ...than, page_by: "profile" })],
  ])("ca 11 — %s ⇒ vẫn nhóm thẻ, KHÔNG nút 'Duyệt cả hồ sơ', chia trang theo số giấy", async (_ten, doiThan) => {
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { tongCount: 120, sua: (than) => doiThan(than) })
    renderWithClient(<CrossReviewClient />)
    expect(await screen.findAllByTestId("the-ho-so-cheo")).toHaveLength(2)
    expect(screen.queryByRole("button", { name: NUT_CHA })).toBeNull()
    const phanTrang = screen.getByTestId("phan-trang-cheo")
    expect(phanTrang).toHaveTextContent("Trang 1/3 · 120 giấy")
    expect(phanTrang.textContent).not.toContain("hồ sơ")
  })

  // Ca 11b — qua HÀM GỌI THẬT (`getCrossReviewQueue` + Zod): một giá trị sai kiểu ở HAI trường chia trang không được làm hỏng cả
  // hàng đợi; trường hỏng rơi về vắng, hàng vẫn qua.
  it.each<[string, Record<string, unknown>, string | undefined]>([
    ["total_profiles là chuỗi và page_by lạ", { total_profiles: "abc", page_by: "x" }, undefined],
    ["total_profiles âm", { total_profiles: -3, page_by: "profile" }, "profile"],
    ["total_profiles lẻ", { total_profiles: 2.5, page_by: "profile" }, "profile"],
  ])("ca 11b — %s ⇒ hàng đợi KHÔNG hỏng: giấy vẫn qua, total_profiles rơi về vắng, không phải chế độ hồ sơ", async (_ten, them, pageByMong) => {
    server.use(
      http.get(`${C}/queue`, () =>
        HttpResponse.json({ items: [muc({})], page: 1, page_size: 10, total_count: 1, ...them }),
      ),
    )
    const trang = await getCrossReviewQueue(1)
    expect(trang.items).toHaveLength(1)
    expect(trang.total_profiles).toBeUndefined()
    expect(trang.page_by).toBe(pageByMong)
    expect(isProfilePaged(trang)).toBe(false)
  })

  it("ca 12 — execute mất phản hồi (lỗi mạng) ⇒ chuyển sang TRA lô: lô còn 'chưa chạy' (can_execute = true) mà hộp KHÔNG có 'Chạy lô này', báo 'Lô chưa chạy…'; tổng execute vẫn là 1", async () => {
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {} })
    xemTruocTheo((than) => xemTruocCuaHoSo(B1, than.profile_ids[0], [[501, 4], [502, 7], [503, 2]]))
    chayVaTraLo(() => HttpResponse.error(), { status: "not_started", can_execute: true })
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const hop = await moHopHoSo(u)
    await within(hop).findByTestId("ho-so-xem-truoc")
    await u.click(within(hop).getByRole("button", { name: "Duyệt 3 giấy" }))
    await within(hop).findByTestId("ho-so-ket-qua")
    expect(await within(hop).findByTestId("trang-thai-lo")).toBeInTheDocument()
    expect(await within(hop).findByTestId("lo-chua-chay")).toHaveTextContent("Lô chưa chạy")
    expect(within(hop).queryByRole("button", { name: "Chạy lô này" })).toBeNull()
    expect(within(hop).queryByRole("checkbox")).toBeNull()
    await new Promise((xong) => setTimeout(xong, 100))
    expect(lanExecute).toHaveLength(1)
  })

  // Ca 13 — bộ gọi API chung (`lib/api/client.ts`) tự làm mới phiên rồi gửi lại ĐÚNG MỘT lần với 401 / 403 CSRF: mỗi lần bấm là một
  // `mutate`, giao diện không gửi thêm. Người dùng thấy kết quả của lần gửi lại. Phản hồi 409 BATCH_EXISTS thì KHÔNG gửi lại: chuyển
  // sang tra lô.
  it.each<[string, number, Record<string, unknown>]>([
    ["401 (phiên hết hạn)", 401, { detail: "Not authenticated" }],
    ["403 CSRF_TOKEN_INVALID", 403, { error_code: "CSRF_TOKEN_INVALID", detail: "CSRF token missing or invalid" }],
  ])("ca 13 — execute gặp %s một lần ⇒ bộ gọi chung làm mới phiên rồi gửi lại đúng MỘT lần (2 POST), giao diện không thêm lần nào; kết quả hiện", async (_ten, status, than) => {
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {} })
    xemTruocTheo((t) => xemTruocCuaHoSo(B1, t.profile_ids[0], [[501, 4], [502, 7], [503, 2]]))
    chayVaTraLo((batchId, lan) =>
      lan === 1 ? HttpResponse.json(than, { status }) : HttpResponse.json(loGia({ batch_id: batchId, status: "completed" })),
    )
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const hop = await moHopHoSo(u)
    await within(hop).findByTestId("ho-so-xem-truoc")
    await u.click(within(hop).getByRole("button", { name: "Duyệt 3 giấy" }))
    await within(hop).findByTestId("ket-qua-lo")
    await new Promise((xong) => setTimeout(xong, 100))
    expect(lanExecute.map((l) => l.batchId)).toEqual([B1, B1])
    expect(lanExecute[1].than).toEqual({ confirmation_text: confirmationSentence(3) })
    expect(within(hop).queryByRole("button", { name: "Chạy lô này" })).toBeNull()
  })

  it("ca 13c — execute 409 BATCH_EXISTS ⇒ KHÔNG gửi lại: chuyển sang tra lô, báo 'đang tra kết quả'; tổng execute là 1", async () => {
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {} })
    xemTruocTheo((t) => xemTruocCuaHoSo(B1, t.profile_ids[0], [[501, 4], [502, 7], [503, 2]]))
    chayVaTraLo(() => HttpResponse.json({ error_code: "BATCH_EXISTS", detail: "x" }, { status: 409 }), { status: "running" })
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const hop = await moHopHoSo(u)
    await within(hop).findByTestId("ho-so-xem-truoc")
    await u.click(within(hop).getByRole("button", { name: "Duyệt 3 giấy" }))
    expect(await within(hop).findByText(/Lô này đã được chạy hoặc đang chạy/)).toBeInTheDocument()
    await within(hop).findByTestId("trang-thai-lo")
    await new Promise((xong) => setTimeout(xong, 100))
    expect(lanExecute).toHaveLength(1)
    expect(within(hop).queryByRole("button", { name: "Chạy lô này" })).toBeNull()
  })

  it("ca 14 — total_profiles 23, page_size 10 ⇒ 'Trang 1/3 · 23 hồ sơ · 61 giấy' (đếm theo HỒ SƠ, không theo total_count); 'Trang sau' hỏi page=2", async () => {
    mayChuLoc(HO_SO_5, { theoHoSo: { tongHoSo: 23 }, tongCount: 61 })
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    expect(await screen.findByTestId("dem-trang-cheo")).toHaveTextContent("Trang 1/3 · 23 hồ sơ · 61 giấy")
    await u.click(screen.getByRole("button", { name: "Trang sau" }))
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "2", page_size: "10", page_by: "profile" }))
  })

  it("ca 15 — đang ở trang 2 mà phản hồi thành công nói chỉ còn 8 hồ sơ (1 trang) ⇒ tự về trang 1 (hỏi lần lượt trang 1, 2, 1)", async () => {
    let tongHoSo = 23
    mayChuLoc(HO_SO_5, {
      theoHoSo: {},
      chonDong: (loc, q) => (q.page === "2" ? [] : loc),
      sua: (than) => ({ ...than, total_profiles: tongHoSo }),
    })
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    await screen.findByTestId("phan-trang-cheo")
    tongHoSo = 8
    await u.click(screen.getByRole("button", { name: "Trang sau" }))
    await waitFor(() => expect(trangHoi.map((q) => q.page)).toEqual(["1", "2", "1"]))
    // trang 1 còn trong bộ đệm với con số cũ (23 hồ sơ) cho tới khi lượt hỏi lại về ⇒ chờ phân trang biến mất theo con số mới
    await waitFor(() => expect(screen.queryByTestId("phan-trang-cheo")).toBeNull())
    expect(await screen.findAllByTestId("the-ho-so-cheo")).toHaveLength(1)
    expect(trangHoi.map((q) => q.page)).toEqual(["1", "2", "1"])
  })

  it("ca 16 — hộp: 'Không vào lô' kèm lý do (tên từ thẻ, giấy ngoài thẻ ⇒ mã loại giấy), 'Không vào lần này — duyệt từng giấy' cho giấy của thẻ vắng ở cả hai", async () => {
    mayChuLoc([...HO_SO_5, ...HO_SO_6], { theoHoSo: {} })
    xemTruocTheo(() => ({
      ...xemTruocCuaHoSo(B1, 5, [[501, 4]], [[502, "own_submission"]]),
      excluded: [
        { profile_id: 5, document_row_id: 502, document_type_code: "ma_502", reason_code: "own_submission" },
        { profile_id: 5, document_row_id: 900, document_type_code: "bang_tot_nghiep", reason_code: "outside_config" },
      ],
    }))
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    const hop = await moHopHoSo(u)
    await within(hop).findByTestId("ho-so-xem-truoc")
    expect(within(hop).getByTestId("giay-se-duyet")).toHaveTextContent("Căn cước công dân")
    const loai = within(hop).getByTestId("giay-khong-vao-lo")
    expect(loai).toHaveTextContent("Học bạ THPT")
    expect(loai).toHaveTextContent("không tự duyệt")
    expect(loai).toHaveTextContent("bang_tot_nghiep")
    expect(loai).toHaveTextContent("Giấy ngoài cấu hình hiện tại")
    const lanNay = within(hop).getByTestId("giay-khong-vao-lan-nay")
    expect(lanNay).toHaveTextContent("Không vào lần này — duyệt từng giấy")
    expect(lanNay).toHaveTextContent("Ảnh thẻ")
    expect(within(hop).getByRole("button", { name: "Duyệt 1 giấy" })).toBeEnabled()
  })

  it("nút 'Duyệt cả hồ sơ' KHOÁ khi đổi trang mà phản hồi mới chưa về (hàng cũ là placeholder); về rồi ⇒ mở", async () => {
    mayChuLoc(HO_SO_5, { theoHoSo: { tongHoSo: 23 }, giu: (q) => q.page === "2" })
    const u = userEvent.setup()
    renderWithClient(<CrossReviewClient />)
    expect(await screen.findByRole("button", { name: NUT_CHA })).toBeEnabled()
    await u.click(screen.getByRole("button", { name: "Trang sau" }))
    await waitFor(() => expect(dangGiu).toHaveLength(1))
    expect(screen.getByRole("button", { name: NUT_CHA })).toBeDisabled()
    thaGiu()
    await waitFor(() => expect(screen.queryByTestId("hang-doi-dang-tai")).toBeNull())
    expect(screen.getByRole("button", { name: NUT_CHA })).toBeEnabled()
  })
})
