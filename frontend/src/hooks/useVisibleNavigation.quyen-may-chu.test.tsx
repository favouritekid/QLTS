/**
 * Lượt L2 (kế hoạch bản 4 §2.2–§2.3, §2.7, §3.1) — tệp **C**: CHUỖI LỌC THẬT `useVisibleNavigation` (vai → cờ → quyền máy chủ) +
 * MSW. Chỉ giả `useAuth` (đọc THẲNG kho phiên — cùng người với khoá ba cờ) và `next/navigation`; không giả hook / hàm nào của
 * chuỗi lọc. Máy chủ giả trả theo người đang ở kho phiên (mô phỏng cookie).
 *
 * Ca: F-L2-1, 2, 3, 4 (×10), 4b (403 buộc đổi mật khẩu, 07-12), 5c, 5d, 5e, 5l (×2), 5f, 5g, 5i, 5j, 6, 17a, 17b, 17c, 17d, 17e.
 * 5l, 17d, 17e thêm sau đối chiếu bản phá 07-12 (v05, v19 lọt mọi cổng) — mỗi ca ghi lý do ngay trên nó.
 */
import { Profiler, useLayoutEffect } from "react"
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { BulkVerifyByFilterButton } from "@/components/document-review/bulk/BulkVerifyByFilterButton"
import { NO_COUNCIL_PERMISSIONS } from "@/hooks/admin/useCouncilDocuments"
import { crossReviewKeys } from "@/hooks/document-review/useCrossReview"
import { COUNCIL_DOCUMENTS_PREFIX } from "@/lib/api/council-documents"
import { flattenNavigation } from "@/lib/navigation/visibility"
import { REQUIRED_NAV_CONTRACT } from "@/lib/navigation/nav-contract"
import { useAuthStore } from "@/lib/stores/auth.store"
import { server } from "@/test/mocks/server"
import {
  API,
  MENU_API_URL,
  MOI_HREF_BAN_KE,
  choNhip,
  datNguoiTrongKho,
  mocCoMenu,
  mocMenuMayChu,
  nguoiThu,
  type PhanHoiMenu,
} from "@/test/navigation-test-helpers"
import { chanRequestRo } from "@/test/review-sessions-msw"

import { useVisibleNavigation } from "./useVisibleNavigation"

chanRequestRo()

vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({ user: useAuthStore((s) => s.user) }),
}))
vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: () => undefined, replace: () => undefined, back: () => undefined, refresh: () => undefined }),
}))

interface BanGhi {
  nguoi: number | null
  status: string
  hrefs: string[]
}

function Do({ ghi }: { ghi?: (b: BanGhi) => void }) {
  const { navigation, permission, retry } = useVisibleNavigation()
  const hrefs = flattenNavigation(navigation).map((i) => i.href)
  const nguoi = useAuthStore((s) => s.user?.id ?? null)
  useLayoutEffect(() => {
    ghi?.({ nguoi, status: permission.status, hrefs })
  })
  return (
    <div>
      <span data-testid="trang-thai">{permission.status}</span>
      <ul data-testid="muc">
        {hrefs.map((h) => (
          <li key={h}>{h}</li>
        ))}
      </ul>
      <button type="button" onClick={retry}>
        Thử lại
      </button>
    </div>
  )
}

/** QueryClient riêng mỗi ca; `retryDelay` chỉnh được (ca T2 / T7 đặt dài để "đang chờ tự thử" đứng yên suốt ca). */
function dung(opts: { retryDelay?: number; ghi?: (b: BanGhi) => void } = {}) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false, retryDelay: opts.retryDelay ?? 10 } } })
  const kq = render(
    <QueryClientProvider client={qc}>
      <Do ghi={opts.ghi} />
    </QueryClientProvider>,
  )
  return { qc, ...kq }
}

const mucHienTai = () => Array.from(screen.getByTestId("muc").querySelectorAll("li")).map((li) => li.textContent ?? "")
const trangThai = () => screen.getByTestId("trang-thai").textContent
const lamMoiMenu = (qc: QueryClient) => act(() => void qc.invalidateQueries({ queryKey: ["me", "navigation"] }))

beforeEach(() => {
  mocCoMenu()
})

afterEach(() => {
  datNguoiTrongKho(null)
  onlineManager.setOnline(true)
})

describe("useVisibleNavigation — bước 3 quyền máy chủ: chỉ thu hẹp, so BẰNG", () => {
  it("F-L2-1 thiếu ⇒ ẩn (kể cả Admin): máy chủ bỏ ba href ⇒ đúng ba mục ấy mất", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    mocMenuMayChu({ kieu: "ok" })
    const du = dung()
    await waitFor(() => expect(trangThai()).toBe("ready"))
    const day = mucHienTai()
    du.unmount()

    const BO = ["/admin/organization-tree", "/leads/pipeline", "/admin/audit-logs"]
    for (const h of BO) expect(day).toContain(h)
    mocMenuMayChu({ kieu: "ok", bo: BO })
    dung()
    await waitFor(() => expect(trangThai()).toBe("ready"))
    const thieu = mucHienTai()
    expect(day.filter((h) => !thieu.includes(h)).sort()).toEqual([...BO].sort())
    expect(thieu.filter((h) => !day.includes(h))).toEqual([])
  })

  it("F-L2-2 chỉ thu hẹp: Kế toán, máy chủ trả cả /admin/users, /admin/policies, /leads ⇒ vẫn ẩn", async () => {
    datNguoiTrongKho(nguoiThu(2, "accountant"))
    mocMenuMayChu({ kieu: "ok", hrefs: [...MOI_HREF_BAN_KE] })
    dung()
    await waitFor(() => expect(trangThai()).toBe("ready"))
    const muc = mucHienTai()
    expect(muc.length).toBeGreaterThan(0)
    for (const h of ["/admin/users", "/admin/policies", "/leads"]) expect(muc).not.toContain(h)
  })

  it("F-L2-3 tải đầu ⇒ ẩn (T1): handler treo ⇒ 0 mục bản kê; thả ⇒ có mục", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    const may = mocMenuMayChu({ kieu: "treo" })
    dung()
    await waitFor(() => expect(may.so()).toBe(1))
    expect(trangThai()).toBe("loading")
    expect(mucHienTai()).toEqual([])
    may.tha()
    await waitFor(() => expect(mucHienTai().length).toBeGreaterThan(0))
  })

  const LOI: Array<[string, PhanHoiMenu]> = [
    ["503", { kieu: "ma", ma: 503 }],
    ["500", { kieu: "ma", ma: 500 }],
    ["mang_dut", { kieu: "mang-dut" }],
    ["404", { kieu: "ma", ma: 404 }],
    ["403", { kieu: "ma", ma: 403 }],
    ["zod_hrefs_la_chuoi", { kieu: "than", than: { hrefs: "/leads", contract: REQUIRED_NAV_CONTRACT } }],
    ["zod_thieu_hrefs", { kieu: "than", than: { contract: REQUIRED_NAV_CONTRACT } }],
    ["zod_phan_tu_so", { kieu: "than", than: { hrefs: [1], contract: REQUIRED_NAV_CONTRACT } }],
    ["hop_dong_thap", { kieu: "ok", contract: REQUIRED_NAV_CONTRACT - 1 }],
    ["thieu_contract", { kieu: "than", than: { hrefs: [...MOI_HREF_BAN_KE] } }],
  ]
  it.each(LOI)("F-L2-4 lỗi %s ⇒ ẩn mọi mục bản kê", async (_ten, phanHoi) => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    const may = mocMenuMayChu(phanHoi)
    dung()
    await waitFor(() => expect(may.so()).toBeGreaterThanOrEqual(1))
    await waitFor(() => expect(trangThai()).toBe("error"))
    expect(mucHienTai()).toEqual([])
  })

  // Tài khoản bị buộc đổi mật khẩu (403 mã PASSWORD_CHANGE_REQUIRED): trạng thái RIÊNG (câu chữ + không nút ở thanh bên), nhưng về
  // QUYỀN y hệt `error` — ẩn mọi mục bản kê, kể cả Admin. Ca 403 trần ở bảng LOI phía trên vẫn là `error` (không nới quá tay).
  it("F-L2-4b 403 PASSWORD_CHANGE_REQUIRED ⇒ password_change_required (không phải error), ẩn mọi mục bản kê — kể cả Admin; không tự hỏi lại", async () => {
    window.history.pushState({}, "", "/settings")
    try {
      datNguoiTrongKho(nguoiThu(1, "admin"))
      const may = mocMenuMayChu({
        kieu: "ma",
        ma: 403,
        than: { detail: { code: "PASSWORD_CHANGE_REQUIRED", message: "Bạn phải đổi mật khẩu" } },
      })
      dung()
      await waitFor(() => expect(trangThai()).toBe("password_change_required"))
      expect(mucHienTai()).toEqual([])
      await choNhip(200)
      expect(may.so()).toBe(1)
      expect(trangThai()).toBe("password_change_required")
      expect(mucHienTai()).toEqual([])
    } finally {
      window.history.pushState({}, "", "/")
    }
  })

  it.each([
    ["(i) 503", { kieu: "ma", ma: 503 } as PhanHoiMenu, false],
    ["(ii) 200 thiếu hai href", { kieu: "ok", bo: ["/quota-tables", "/admin/priority-config"] } as PhanHoiMenu, false],
    ["đối chứng: 200 đủ", { kieu: "ok" } as PhanHoiMenu, true],
  ])("F-L2-6 hai mục mới không được miễn — Admin %s", async (_ten, phanHoi, hien) => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    mocMenuMayChu(phanHoi)
    dung()
    await waitFor(() => expect(["ready", "error"]).toContain(trangThai()))
    for (const h of ["/quota-tables", "/admin/priority-config"]) {
      if (hien) expect(mucHienTai()).toContain(h)
      else expect(mucHienTai()).not.toContain(h)
    }
  })
})

describe("useVisibleNavigation — làm mới, lỗi, Thử lại (T5–T10, T13)", () => {
  it("F-L2-5c làm mới TREO ⇒ menu giữ, không nút lỗi; thả bằng 200 ⇒ tập mới", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    const may = mocMenuMayChu({ kieu: "ok" }, { kieu: "treo" })
    const { qc } = dung()
    await waitFor(() => expect(mucHienTai()).toContain("/leads"))
    lamMoiMenu(qc)
    await waitFor(() => expect(may.so()).toBe(2))
    await choNhip()
    expect(trangThai()).toBe("ready")
    expect(mucHienTai()).toContain("/leads")
    may.tha({ kieu: "ok", bo: ["/leads"] })
    await waitFor(() => expect(mucHienTai()).not.toContain("/leads"))
    expect(trangThai()).toBe("ready")
  })

  it("F-L2-5d T7 làm mới lỗi lần 1, đang chờ tự thử ⇒ ẩn NGAY + có trạng thái lỗi (trước khi lượt thử lại chạy)", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    const may = mocMenuMayChu({ kieu: "ok" }, { kieu: "ma", ma: 503 })
    const { qc } = dung({ retryDelay: 60_000 })
    await waitFor(() => expect(mucHienTai()).toContain("/leads"))
    lamMoiMenu(qc)
    await waitFor(() => expect(trangThai()).toBe("error"))
    expect(may.so()).toBe(2)
    expect(qc.getQueryState(["me", "navigation", 1, "admin"])?.fetchStatus).toBe("fetching")
    expect(mucHienTai()).toEqual([])
  })

  it("F-L2-5e T9 hết lượt thử ⇒ ẩn, không dùng data cũ", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    const may = mocMenuMayChu({ kieu: "ok" }, { kieu: "ma", ma: 503 })
    const { qc } = dung({ retryDelay: 5 })
    await waitFor(() => expect(mucHienTai()).toContain("/leads"))
    lamMoiMenu(qc)
    await waitFor(() => expect(may.so()).toBe(3))
    await waitFor(() => expect(qc.getQueryState(["me", "navigation", 1, "admin"])?.fetchStatus).toBe("idle"))
    expect(trangThai()).toBe("error")
    expect(mucHienTai()).toEqual([])
  })

  // Đối chiếu bản phá 07-12 (v05 `(state === "ready" || q.status === "error") && q.data` lọt mọi cổng): ở 5e (503) lần hỏng đầu
  // là T7 (`status` còn `success` ⇒ `error`), lần hỏng thứ hai mới sang T9 mà trạng thái suy ra vẫn `error`, `data` cùng tham
  // chiếu ⇒ `useMemo([state, q.data])` không tính lại ⇒ điều kiện đột biến không bao giờ được xét. Với 4xx (không tự thử) lượt
  // làm mới đi THẲNG T6 → T9: `status` và trạng thái suy ra đổi cùng một lần ⇒ tính lại ⇒ mã nào lấy `data` cũ khi `status = error`
  // sẽ hiện lại menu cũ sau lỗi quyền. Bảng T (kế hoạch bản 4 §2.2): T9 ⇒ `error`, thanh bên "báo + Thử lại", ẨN mọi mục.
  it.each([
    ["404", 404],
    ["403", 403],
  ] as const)("F-L2-5l T9 qua lỗi %s (4xx không tự thử): đã có tập, làm mới hỏng NGAY lần đầu ⇒ ẩn, không dùng data cũ", async (_ten, ma) => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    const may = mocMenuMayChu({ kieu: "ok" }, { kieu: "ma", ma })
    const { qc } = dung()
    await waitFor(() => expect(mucHienTai()).toContain("/leads"))
    lamMoiMenu(qc)
    // Tìm truy vấn menu theo TIỀN TỐ (không theo khoá chuẩn) ⇒ ca chỉ đo bất biến T9, không đo hình dạng khoá. CHỈ truy vấn
    // ĐANG DÙNG (`type: "active"` — có observer bật): bộ nhớ đệm còn giữ truy vấn đã tắt của lúc chưa xác định người
    // (`pending`), lấy nhầm nó thì ca đỏ sai đường (CI 07-12 run 47724302481: "expected 'pending' to be 'error'").
    const truyVanMenu = () => qc.getQueryCache().findAll({ queryKey: ["me", "navigation"], type: "active" })
    await waitFor(() => expect(truyVanMenu()[0]?.state.status).toBe("error"))
    await choNhip()
    // Điều kiện của ca: đúng T9 sau MỘT request hỏng (không tự thử), `data` cũ CÒN trong bộ nhớ đệm — thiếu `data` thì ca xanh rỗng.
    expect(may.so()).toBe(2)
    expect(truyVanMenu()).toHaveLength(1)
    const st = truyVanMenu()[0].state
    expect(st.fetchStatus).toBe("idle")
    expect(st.fetchFailureCount).toBe(1)
    expect(st.data).toBeDefined()
    // Bất biến:
    expect(trangThai()).toBe("error")
    expect(mucHienTai()).toEqual([])
  })

  it("F-L2-5f T9 → bấm Thử lại ⇒ khung chờ, KHÔNG lần render nào mang tập cũ", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    const ghi: BanGhi[] = []
    const may = mocMenuMayChu({ kieu: "ok" }, { kieu: "ma", ma: 503 })
    const { qc } = dung({ retryDelay: 5, ghi: (b) => ghi.push(b) })
    await waitFor(() => expect(mucHienTai()).toContain("/leads"))
    lamMoiMenu(qc)
    await waitFor(() => expect(may.so()).toBe(3))
    await waitFor(() => expect(trangThai()).toBe("error"))

    may.doi({ kieu: "treo" })
    ghi.length = 0
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }))
    await waitFor(() => expect(may.so()).toBe(4))
    await choNhip()
    expect(trangThai()).toBe("loading")
    expect(ghi.length).toBeGreaterThan(0)
    for (const b of ghi) expect(b.hrefs).toEqual([])
    may.tha()
  })

  it("F-L2-5i T7 → bấm Thử lại ⇒ menu CŨ không bao giờ hiện lại; thả ⇒ tập mới", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    const ghi: BanGhi[] = []
    const may = mocMenuMayChu({ kieu: "ok" }, { kieu: "ma", ma: 503 }, { kieu: "treo" })
    const { qc } = dung({ retryDelay: 60_000, ghi: (b) => ghi.push(b) })
    await waitFor(() => expect(mucHienTai()).toContain("/leads"))
    lamMoiMenu(qc)
    await waitFor(() => expect(trangThai()).toBe("error"))
    expect(mucHienTai()).toEqual([])

    ghi.length = 0
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }))
    await waitFor(() => expect(may.so()).toBe(3))
    await choNhip()
    expect(ghi.some((b) => b.status === "loading")).toBe(true)
    for (const b of ghi) expect(b.hrefs).toEqual([])

    may.tha({ kieu: "ok", bo: ["/leads"] })
    await waitFor(() => expect(trangThai()).toBe("ready"))
    expect(mucHienTai().length).toBeGreaterThan(0)
    expect(mucHienTai()).not.toContain("/leads")
    for (const b of ghi) expect(b.hrefs).not.toContain("/leads")
  })

  it("F-L2-5j T2 → bấm Thử lại ⇒ request mới NGAY (không chờ hết thời gian chờ tự thử), khung chờ", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    const may = mocMenuMayChu({ kieu: "ma", ma: 503 }, { kieu: "treo" })
    dung({ retryDelay: 60_000 })
    await waitFor(() => expect(trangThai()).toBe("error"))
    expect(may.so()).toBe(1)

    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }))
    await waitFor(() => expect(may.so()).toBe(2))
    expect(trangThai()).toBe("loading")
    may.tha()
    await waitFor(() => expect(trangThai()).toBe("ready"))
  })

  it("F-L2-5g T8 làm mới tạm dừng (mất mạng) ⇒ ẩn", async () => {
    datNguoiTrongKho(nguoiThu(1, "admin"))
    mocMenuMayChu({ kieu: "ok" })
    const { qc } = dung()
    await waitFor(() => expect(mucHienTai()).toContain("/leads"))
    act(() => onlineManager.setOnline(false))
    lamMoiMenu(qc)
    await waitFor(() => expect(qc.getQueryState(["me", "navigation", 1, "admin"])?.fetchStatus).toBe("paused"))
    expect(trangThai()).toBe("error")
    expect(mucHienTai()).toEqual([])
  })
})

/** Máy chủ cờ giả trả theo người đang ở kho phiên (mô phỏng cookie). */
function coTheoKho(co: Record<number, { cross?: boolean; bulk?: boolean; council?: boolean }>) {
  const dem = { cross: 0, bulk: 0, council: 0 }
  const ai = () => useAuthStore.getState().user?.id ?? -1
  server.use(
    http.get(`${API}/api/admissions/cross-review/eligibility`, () => {
      dem.cross += 1
      return HttpResponse.json({ eligible: co[ai()]?.cross === true, grants: [] })
    }),
    http.get(`${API}/api/admissions/documents/bulk-verify/eligibility`, () => {
      dem.bulk += 1
      return HttpResponse.json({ eligible: co[ai()]?.bulk === true })
    }),
    http.get(`${API}${COUNCIL_DOCUMENTS_PREFIX}/quyen`, () => {
      dem.council += 1
      return HttpResponse.json({ permissions: { ...NO_COUNCIL_PERMISSIONS, xem_danh_sach_bo: co[ai()]?.council === true } })
    }),
  )
  return dem
}

describe("ba cờ cũ khoá theo người + vai (§2.7)", () => {
  it.each([
    ["F-L2-17a", "Lô duyệt giấy", "/document-batches", "manager", { bulk: true }],
    ["F-L2-17b", "Duyệt chéo", "/cross-review", "officer", { cross: true }],
    ["F-L2-17c", "Văn bản Hội đồng", "/admin/council-documents", "manager", { council: true }],
  ] as const)("%s A→B cùng vai, khác cờ %s ⇒ B không bao giờ thấy", async (ma, _nhan, href, vai, coA) => {
    const A = nguoiThu(31, vai)
    const B = nguoiThu(32, vai)
    coTheoKho({ [A.id]: { ...coA }, [B.id]: {} })
    server.use(http.get(MENU_API_URL, () => HttpResponse.json({ hrefs: [...MOI_HREF_BAN_KE], contract: REQUIRED_NAV_CONTRACT })))
    datNguoiTrongKho(A)
    const ghi: BanGhi[] = []
    const { qc } = dung({ ghi: (b) => ghi.push(b) })
    await waitFor(() => expect(mucHienTai()).toContain(href))

    act(() => datNguoiTrongKho(B))
    await waitFor(() => expect(trangThai()).toBe("ready"))
    await waitFor(() => expect(qc.isFetching()).toBe(0))
    await choNhip()
    const cuaB = ghi.filter((b) => b.nguoi === B.id)
    expect(cuaB.length).toBeGreaterThan(0)
    for (const b of cuaB) expect(b.hrefs, ma).not.toContain(href)
  })

  it("F-L2-17c (đối chứng) làm mới theo TIỀN TỐ crossReviewKeys.eligibility() vẫn chạm khoá mới ⇒ request mới", async () => {
    const A = nguoiThu(41, "officer")
    const B = nguoiThu(42, "officer")
    const dem = coTheoKho({ [A.id]: { cross: true }, [B.id]: { cross: true } })
    datNguoiTrongKho(A)
    const { qc } = dung()
    await waitFor(() => expect(mucHienTai()).toContain("/cross-review"))
    act(() => datNguoiTrongKho(B))
    await waitFor(() => expect(dem.cross).toBe(2))
    await waitFor(() => expect(qc.isFetching()).toBe(0))
    await act(() => qc.invalidateQueries({ queryKey: crossReviewKeys.eligibility() }))
    await waitFor(() => expect(dem.cross).toBeGreaterThanOrEqual(3))
  })

  // Đối chiếu bản phá 07-12 (v19: khoá cờ lô bỏ phần người + `removeQueries` trong hiệu ứng khi đổi người — lọt mọi cổng): ở 17a
  // B chưa từng có tập menu ⇒ lần vẽ đầu của B là `loading` ⇒ mọi mục bị ẨN bởi tầng quyền máy chủ, che mất cờ cũ của A (hai
  // tầng cùng che một hành vi). Ca này CÔ LẬP tầng cờ: B quay lại khi tập menu của B còn MỚI trong bộ nhớ đệm ⇒ lần vẽ đầu của B
  // đã `ready`, tầng quyền KHÔNG che; chỉ còn khoá cờ theo người giữ "B không bao giờ thấy".
  it("F-L2-17d B (cờ lô tắt) → A (bật) → B lần hai, tập menu của B còn trong bộ nhớ đệm ⇒ không lần vẽ nào của B có Lô duyệt giấy", async () => {
    const A = nguoiThu(61, "manager")
    const B = nguoiThu(62, "manager")
    coTheoKho({ [A.id]: { bulk: true }, [B.id]: {} })
    server.use(http.get(MENU_API_URL, () => HttpResponse.json({ hrefs: [...MOI_HREF_BAN_KE], contract: REQUIRED_NAV_CONTRACT })))
    datNguoiTrongKho(B)
    const ghi: BanGhi[] = []
    const { qc } = dung({ ghi: (b) => ghi.push(b) })
    await waitFor(() => expect(trangThai()).toBe("ready"))
    await waitFor(() => expect(qc.isFetching()).toBe(0))

    act(() => datNguoiTrongKho(A))
    // Đối chứng dương: cờ của A thật sự bật trên menu (không thì ca xanh rỗng).
    await waitFor(() => expect(mucHienTai()).toContain("/document-batches"))
    await waitFor(() => expect(qc.isFetching()).toBe(0))

    ghi.length = 0
    act(() => datNguoiTrongKho(B))
    await waitFor(() => expect(qc.isFetching()).toBe(0))
    await choNhip()
    const cuaB = ghi.filter((b) => b.nguoi === B.id)
    expect(cuaB.length).toBeGreaterThan(0)
    // Điều kiện của ca: lần vẽ ĐẦU của B đã `ready` ⇒ tầng quyền máy chủ không che tầng cờ.
    expect(cuaB[0].status).toBe("ready")
    for (const b of cuaB) expect(b.hrefs).not.toContain("/document-batches")
  })

  // Cùng bản phá v19, lối KHÔNG qua menu: nút "Duyệt giấy theo bộ lọc hiện tại" (trang hồ sơ) đọc thẳng cờ lô, không có tầng
  // quyền menu nào che. `Profiler.onRender` chạy ở pha commit SAU khi DOM đã cập nhật ⇒ ghi MỌI lần commit trong cây (kể cả lần
  // chỉ nút vẽ lại vì truy vấn cờ đổi), như các ca F-L2-7.
  it("F-L2-17e nút Duyệt giấy theo bộ lọc: A (cờ lô bật) → B cùng vai, cờ tắt ⇒ không lần commit nào của B có nút", async () => {
    const A = nguoiThu(71, "manager")
    const B = nguoiThu(72, "manager")
    const dem = coTheoKho({ [A.id]: { bulk: true }, [B.id]: {} })
    datNguoiTrongKho(A)
    const ghi: Array<{ nguoi: number | null; coNut: boolean }> = []
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <Profiler
          id="nut-duyet-theo-bo-loc"
          onRender={() =>
            ghi.push({
              nguoi: useAuthStore.getState().user?.id ?? null,
              coNut: screen.queryByTestId("nut-duyet-theo-bo-loc") !== null,
            })
          }
        >
          <BulkVerifyByFilterButton filter={{ status: "submitted" }} />
        </Profiler>
      </QueryClientProvider>,
    )
    // Đối chứng dương: A thấy nút.
    await waitFor(() => expect(screen.getByTestId("nut-duyet-theo-bo-loc")).toBeInTheDocument())

    ghi.length = 0
    act(() => datNguoiTrongKho(B))
    await waitFor(() => expect(qc.isFetching()).toBe(0))
    await choNhip()
    const cuaB = ghi.filter((b) => b.nguoi === B.id)
    expect(cuaB.length).toBeGreaterThan(0)
    for (const b of cuaB) expect(b.coNut).toBe(false)
    expect(screen.queryByTestId("nut-duyet-theo-bo-loc")).toBeNull()
    // Đối chứng: cờ của B thật sự được hỏi máy chủ (một lượt cho A, một cho B).
    expect(dem.bulk).toBe(2)
  })
})
