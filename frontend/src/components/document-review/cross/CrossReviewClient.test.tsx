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
 */
import { Profiler, type ReactElement } from "react"
import { renderToString } from "react-dom/server"
import { afterEach, beforeEach, describe, expect, it } from "vitest"
import { act, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { http, HttpResponse } from "msw"

import { crossReviewKeys } from "@/hooks/document-review/useCrossReview"
import { useAuthStore } from "@/lib/stores/auth.store"
import { server } from "@/test/mocks/server"
import type { User } from "@/types/api.types"

import { API, B1, renderWithClient } from "../test-helpers"
import { CrossReviewClient } from "./CrossReviewClient"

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
    // hàng đợi hỏi theo SỐ TRANG (bản 5 B2), mỗi trang 50 giấy
    expect(trangHoi[0]).toEqual({ page: "1", page_size: "50" })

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

  it("phân trang theo số trang (50 giấy một trang): total_count 120 ⇒ Trang 1/3; 'Trang sau' hỏi page=2", async () => {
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
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "2", page_size: "50" }))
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

/** Thân phản hồi của máy chủ MỚI: `counselors` tính trên TOÀN BỘ tập (trước lọc), `applied_filter` nhắc lại tham số. */
function thanTrang(tatCa: DongGia[], loc: DongGia[], q: Record<string, string>, tong?: number) {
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
    page_size: 50,
    total_count: tong ?? loc.length,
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
      const body = thanTrang(tatCa, tuy.chonDong ? tuy.chonDong(khop, q) : khop, q, tuy.tongCount)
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
  it("dòng hiện họ tên + ngày sinh dd/mm/yyyy, người tư vấn, người nhận giấy và tên loại giấy tiếng Việt", async () => {
    mayChuLoc([DONG_A1])
    renderWithClient(<CrossReviewClient />)
    const hang = await screen.findByTestId("hang-doi-cheo")
    expect(hang).toHaveTextContent("Hồ sơ #5 · Học Sinh Một (09/03/2008) · Căn cước công dân")
    expect(hang).toHaveTextContent("Tư vấn: Cán Bộ Tư Vấn A · Người nhận giấy: Cán Bộ Nhận Giấy")
    expect(screen.getByRole("button", { name: "Duyệt giấy Căn cước công dân của hồ sơ #5" })).toBeEnabled()
    expect(screen.getByRole("button", { name: "Từ chối giấy Căn cước công dân của hồ sơ #5" })).toBeEnabled()
  })

  it("học sinh không có ngày sinh ⇒ KHÔNG in dấu ngoặc rỗng; chưa phân công ⇒ 'Tư vấn: Chưa phân công'", async () => {
    mayChuLoc([DONG_A2, DONG_U1])
    renderWithClient(<CrossReviewClient />)
    const hang = await screen.findByTestId("hang-doi-cheo")
    expect(hang).toHaveTextContent("Hồ sơ #6 · Học Sinh Hai · Căn cước công dân")
    expect(hang.textContent).not.toContain("()")
    expect(hang).toHaveTextContent("Hồ sơ #8 · Học Sinh Bốn (09/03/2008)")
    expect(hang).toHaveTextContent("Tư vấn: Chưa phân công · Người nhận giấy: Cán Bộ Nhận Giấy")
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
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "2", page_size: "50" }))
    await screen.findByText(/Trang 2\/3/)

    await u.selectOptions(loc, String(NGUOI_A.id))
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "1", page_size: "50", counselor_id: String(NGUOI_A.id) }))
    await screen.findByText(/Trang 1\/3/)

    await u.selectOptions(loc, "unassigned")
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "1", page_size: "50", unassigned: "true" }))

    await u.selectOptions(loc, "Tất cả")
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "1", page_size: "50" }))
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
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "1", page_size: "50" }))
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
  it("máy chủ CŨ (không counselors / applied_filter / trường tên) ⇒ không lỗi, ô lọc ẩn, dòng hiện 'Hồ sơ #số' như cũ, nút mở", async () => {
    hangDoi([muc({}), muc({ profile_id: 6, document_row_id: 102 })])
    renderWithClient(<CrossReviewClient />)
    const hang = await screen.findByTestId("hang-doi-cheo")
    expect(hang).toHaveTextContent("Hồ sơ #5 · cccd")
    expect(hang.textContent).not.toContain("Tư vấn:")
    expect(hang.textContent).not.toContain("()")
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
    await waitFor(() => expect(trangHoi.at(-1)).toEqual({ page: "1", page_size: "50" }))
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
