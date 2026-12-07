/**
 * Lượt L2 (kế hoạch bản 4 §2.2, §3.1) — tệp **H**: hook THẬT `useNavigationPermissions` + MSW (không giả hook, không giả
 * `deriveServerGateState`). Người đăng nhập truyền thẳng vào hook (đúng hợp đồng: hook nhận người ĐÃ qua cổng hydrate từ
 * `useAppNavigation`); máy chủ giả trả theo "người đang gửi" (mô phỏng cookie phiên).
 *
 * Ca: F-L2-5k, F-L2-7, F-L2-7b, F-L2-8, F-L2-9, F-L2-13, F-L2-18, F-L2-19, F-L2-20 (ba ca cuối [PHẢI-ĐO] của kế hoạch — đo
 * qua `lib/api/client.ts` thật).
 */
import { useLayoutEffect } from "react"
import { renderToString } from "react-dom/server"
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { focusManager } from "@tanstack/react-query"
import { http, HttpResponse } from "msw"
import { afterEach, describe, expect, it, vi } from "vitest"

import { bumpAuthGeneration } from "@/lib/api/session-flags"
import { REQUIRED_NAV_CONTRACT } from "@/lib/navigation/nav-contract"
import { server } from "@/test/mocks/server"
import { API, MENU_API_URL, choNhip, mocMenuMayChu, taoWrapperVaQc } from "@/test/navigation-test-helpers"
import { chanRequestRo } from "@/test/review-sessions-msw"

import { navigationPermissionsKey, useNavigationPermissions } from "./useNavigationPermissions"

chanRequestRo()

const dieuHuong = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), refresh: vi.fn() }))
vi.mock("next/navigation", () => ({ useRouter: () => dieuHuong, usePathname: () => "/dashboard" }))

const roiTrang = vi.hoisted(() => ({ leaveForReauth: vi.fn() }))
vi.mock("@/lib/auth/reauth-after-session-loss", () => roiTrang)

type Nguoi = { id: number; role: string }
const A: Nguoi = { id: 11, role: "manager" }
const B: Nguoi = { id: 12, role: "manager" }

interface BanGhi {
  nguoi: number | null
  status: string
  hrefs: string[]
}

/** Thành phần dò: ghi MỌI lần commit render (người hiển thị, trạng thái, tập). */
function Do({ user, ghi }: { user: Nguoi | null; ghi?: (b: BanGhi) => void }) {
  const { permission, retry } = useNavigationPermissions(user)
  const hrefs = permission.status === "ready" ? [...permission.hrefs].sort() : []
  useLayoutEffect(() => {
    ghi?.({ nguoi: user?.id ?? null, status: permission.status, hrefs })
  })
  return (
    <div>
      <span data-testid={`trang-thai-${user?.id ?? "khong"}`}>{permission.status}</span>
      <span data-testid={`tap-${user?.id ?? "khong"}`}>{hrefs.join(",")}</span>
      <button type="button" onClick={retry}>
        Thử lại
      </button>
    </div>
  )
}

interface KichBan {
  hrefs?: string[]
  ma?: number
  than?: unknown
  treo?: boolean
}

/** Máy chủ giả trả theo NGƯỜI đang gửi (mô phỏng cookie phiên); bộ đếm request nhận / đã trả theo người. */
function mayChuTheoNguoi(kichBan: Record<number, KichBan>, dau: number) {
  let hienTai = dau
  const nhan = new Map<number, number>()
  const daTra = new Map<number, number>()
  const treo = new Map<number, Array<() => void>>()
  server.use(
    http.get(MENU_API_URL, async () => {
      const ai = hienTai
      nhan.set(ai, (nhan.get(ai) ?? 0) + 1)
      if (kichBan[ai].treo) {
        await new Promise<void>((tra) => treo.set(ai, [...(treo.get(ai) ?? []), tra]))
      }
      daTra.set(ai, (daTra.get(ai) ?? 0) + 1)
      const k = kichBan[ai]
      if (k.ma !== undefined) return HttpResponse.json(k.than ?? { detail: "lỗi giả" }, { status: k.ma })
      return HttpResponse.json({ hrefs: k.hrefs ?? [], contract: REQUIRED_NAV_CONTRACT })
    }),
  )
  return {
    doiSang: (ai: number) => {
      hienTai = ai
    },
    nhan: (ai: number) => nhan.get(ai) ?? 0,
    daTra: (ai: number) => daTra.get(ai) ?? 0,
    tha: (ai: number) => {
      kichBan[ai] = { ...kichBan[ai], treo: false }
      for (const tra of treo.get(ai) ?? []) tra()
      treo.set(ai, [])
    },
  }
}

const TAP_A = ["/dashboard", "/document-batches"]
const TAP_B = ["/dashboard"]

function dungCay(qcWrapper: ReturnType<typeof taoWrapperVaQc>, user: Nguoi | null, ghi?: (b: BanGhi) => void) {
  const { wrapper: W } = qcWrapper
  const kq = render(
    <W>
      <Do user={user} ghi={ghi} />
    </W>,
  )
  const doiNguoi = (moi: Nguoi | null) =>
    kq.rerender(
      <W>
        <Do user={moi} ghi={ghi} />
      </W>,
    )
  return { ...kq, doiNguoi }
}

afterEach(() => {
  focusManager.setFocused(undefined)
  vi.useRealTimers()
})

describe("useNavigationPermissions — khoá theo người + vai", () => {
  it("F-L2-7 khoá theo NGƯỜI — đổi A → B (cùng vai) lúc B đang tải: mọi render của B là loading, tập rỗng; thả ⇒ tập B", async () => {
    const may = mayChuTheoNguoi({ [A.id]: { hrefs: TAP_A }, [B.id]: { hrefs: TAP_B, treo: true } }, A.id)
    const ghi: BanGhi[] = []
    const cay = dungCay(taoWrapperVaQc(), A, (b) => ghi.push(b))
    await waitFor(() => expect(screen.getByTestId(`tap-${A.id}`).textContent).toBe(TAP_A.join(",")))

    may.doiSang(B.id)
    cay.doiNguoi(B)
    await waitFor(() => expect(may.nhan(B.id)).toBe(1))
    await choNhip()
    const truocKhiTha = ghi.filter((b) => b.nguoi === B.id)
    expect(truocKhiTha.length).toBeGreaterThan(0)
    for (const b of truocKhiTha) expect(b).toEqual({ nguoi: B.id, status: "loading", hrefs: [] })

    may.tha(B.id)
    await waitFor(() => expect(screen.getByTestId(`tap-${B.id}`).textContent).toBe(TAP_B.join(",")))
    expect(ghi.filter((b) => b.nguoi === B.id).every((b) => !b.hrefs.includes("/document-batches"))).toBe(true)
  })

  it("F-L2-7b phản hồi A về MUỘN sau B — không lần hiển thị nào của B mang dữ liệu A; lượt A hoàn tất đúng một lần", async () => {
    const may = mayChuTheoNguoi({ [A.id]: { hrefs: TAP_A, treo: true }, [B.id]: { hrefs: TAP_B } }, A.id)
    const qcw = taoWrapperVaQc()
    const { wrapper: W, qc } = qcw
    const ghi: BanGhi[] = []
    // Codex L2 lượt 1 SỬA 3: CHÍNH thành phần sẽ đổi người phải là observer khởi động lượt tải A (React Query chạy `queryFn`
    // của observer gây ra lượt tải). Trước đây observer phụ vẽ TRƯỚC ⇒ `queryFn` của A thuộc thành phần KHÔNG đổi người ⇒ bản
    // phá "ghi vào khoá hiện hành" (v17) chỉ đỏ ở điều kiện chờ, bản tinh hơn "chỉ ghi khi khoá đã đổi" xanh.
    const kq = render(
      <W>
        <Do user={A} ghi={(b) => ghi.push(b)} />
      </W>,
    )
    await waitFor(() => expect(may.nhan(A.id)).toBe(1))

    may.doiSang(B.id)
    // Observer PHỤ trên khoá A gắn SAU khi request A đã đi (giữ khoá A có người xem tới khi lượt A xong) — đứng SAU thành phần
    // đổi người, không khởi động lượt tải nào (lượt A đang bay ⇒ dùng chung).
    kq.rerender(
      <W>
        <Do user={B} ghi={(b) => ghi.push(b)} />
        <Do user={A} />
      </W>,
    )
    await waitFor(() => expect(screen.getByTestId(`tap-${B.id}`).textContent).toBe(TAP_B.join(",")))
    expect(may.nhan(A.id)).toBe(1)

    may.tha(A.id)
    // Chờ "A ĐÃ TRẢ LỜI" (máy chủ giả đã trả, truy vấn A rảnh) — không chờ theo dữ liệu khoá A (bản phá có thể đổi số lần ghi).
    await waitFor(() => {
      expect(may.daTra(A.id)).toBe(1)
      expect(qc.getQueryState(navigationPermissionsKey(A))?.fetchStatus).toBe("idle")
    })
    await choNhip()
    // Bất biến B TRƯỚC: không lần hiển thị nào của B mang dữ liệu A.
    expect(screen.getByTestId(`tap-${B.id}`).textContent).toBe(TAP_B.join(","))
    const cuaB = ghi.filter((b) => b.nguoi === B.id)
    expect(cuaB.length).toBeGreaterThan(0)
    for (const b of cuaB) expect(b.hrefs).not.toContain("/document-batches")
    // Rồi mới đếm — đối chứng "lượt A hoàn tất đúng một lần" (thiếu thì ca có thể xanh rỗng).
    expect(may.nhan(A.id)).toBe(1)
    expect(qc.getQueryState(navigationPermissionsKey(A))?.dataUpdateCount).toBe(1)
  })

  it("F-L2-8 khoá theo VAI — cùng mã, vai officer → accountant ⇒ hỏi lại máy chủ", async () => {
    const may = mocMenuMayChu({ kieu: "ok", hrefs: TAP_B })
    const cay = dungCay(taoWrapperVaQc(), { id: 7, role: "officer" })
    await waitFor(() => expect(screen.getByTestId("trang-thai-7").textContent).toBe("ready"))
    expect(may.so()).toBe(1)

    cay.doiNguoi({ id: 7, role: "accountant" })
    await waitFor(() => expect(may.so()).toBe(2))
    await waitFor(() => expect(screen.getByTestId("trang-thai-7").textContent).toBe("ready"))
  })

  it("F-L2-5k Thử lại chỉ chạm khoá người + vai HIỆN HÀNH — khoá của người trước giữ nguyên", async () => {
    const kichBan: Record<number, KichBan> = { [B.id]: { hrefs: TAP_A }, [A.id]: { ma: 404 } }
    const may = mayChuTheoNguoi(kichBan, B.id)
    const qcw = taoWrapperVaQc()
    const ghi: BanGhi[] = []
    const cay = dungCay(qcw, B, (b) => ghi.push(b))
    await waitFor(() => expect(screen.getByTestId(`tap-${B.id}`).textContent).toBe(TAP_A.join(",")))

    may.doiSang(A.id)
    cay.doiNguoi(A)
    await waitFor(() => expect(screen.getByTestId(`trang-thai-${A.id}`).textContent).toBe("error"))
    const truoc = qcw.qc.getQueryState(navigationPermissionsKey(B))
    const chup = { data: truoc?.data, status: truoc?.status, dataUpdatedAt: truoc?.dataUpdatedAt }
    const demB = may.nhan(B.id)
    const demA = may.nhan(A.id)
    ghi.length = 0

    // Lượt tải lại của A TREO cho tới khi ca thả: React Query gom thông báo qua `setTimeout(0)` (query-core 5.90
    // `notifyManager`), một 404 giả về đủ nhanh thì lần vẽ "loading" bị gộp mất ⇒ đo khung chờ phải giữ request lại
    // (CI 06-12 run 47662945042: ca bản cũ đỏ ở đối chứng dưới). Hook KHÔNG về khung chờ thì ca vẫn đỏ ở `waitFor` "loading".
    kichBan[A.id] = { ...kichBan[A.id], treo: true }
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }))
    await waitFor(() => expect(may.nhan(A.id)).toBe(demA + 1))
    await waitFor(() => expect(screen.getByTestId(`trang-thai-${A.id}`).textContent).toBe("loading"))
    // Đối chứng: khoá A về chờ (khung chờ) — ghi nhận ở lần commit render, không chỉ ở DOM.
    expect(ghi.some((b) => b.nguoi === A.id && b.status === "loading")).toBe(true)
    may.tha(A.id)
    await waitFor(() => expect(screen.getByTestId(`trang-thai-${A.id}`).textContent).toBe("error"))

    const sau = qcw.qc.getQueryState(navigationPermissionsKey(B))
    expect({ data: sau?.data, status: sau?.status, dataUpdatedAt: sau?.dataUpdatedAt }).toEqual(chup)
    expect(may.nhan(B.id)).toBe(demB)
  })
})

describe("useNavigationPermissions — làm mới và hydrate", () => {
  it("F-L2-9 quay lại tab khi tập đã cũ (> 60 s) ⇒ hỏi lại máy chủ; còn mới (30 s) ⇒ không", async () => {
    vi.useFakeTimers({ toFake: ["Date"] })
    const may = mocMenuMayChu({ kieu: "ok", hrefs: TAP_B })
    dungCay(taoWrapperVaQc(), A)
    await waitFor(() => expect(screen.getByTestId(`trang-thai-${A.id}`).textContent).toBe("ready"))
    expect(may.so()).toBe(1)

    vi.setSystemTime(Date.now() + 30_000)
    act(() => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
    })
    await choNhip()
    expect(may.so()).toBe(1)

    vi.setSystemTime(Date.now() + 31_000)
    act(() => {
      focusManager.setFocused(false)
      focusManager.setFocused(true)
    })
    await waitFor(() => expect(may.so()).toBe(2))
  })

  it("F-L2-13 không request trước hydrate — renderToString + render đầu người null ⇒ bộ đếm 0; có người ⇒ 1", async () => {
    const may = mocMenuMayChu({ kieu: "ok", hrefs: TAP_B })
    const qcw = taoWrapperVaQc()
    const { wrapper: W } = qcw
    renderToString(
      <W>
        <Do user={null} />
      </W>,
    )
    const cay = dungCay(qcw, null)
    await choNhip()
    expect(may.so()).toBe(0)
    expect(screen.getByTestId("trang-thai-khong").textContent).toBe("idle")

    cay.doiNguoi(A)
    await waitFor(() => expect(may.so()).toBe(1))
  })
})

describe("useNavigationPermissions — phiên ([PHẢI-ĐO] của kế hoạch, qua client axios thật)", () => {
  it("F-L2-18 đổi người khi request của A đang bay, A nhận 401 của phiên CŨ ⇒ khoá A lỗi, B ready tập B, không refresh / điều hướng", async () => {
    const may = mayChuTheoNguoi({ [A.id]: { ma: 401, treo: true }, [B.id]: { hrefs: TAP_B } }, A.id)
    let refresh = 0
    server.use(
      http.post(`${API}/api/auth/refresh`, () => {
        refresh += 1
        return HttpResponse.json({ ok: true })
      }),
    )
    const qcw = taoWrapperVaQc()
    const cay = dungCay(qcw, A)
    await waitFor(() => expect(may.nhan(A.id)).toBe(1))

    bumpAuthGeneration() // đăng xuất + đăng nhập lại trong cùng document ⇒ thế hệ phiên mới
    may.doiSang(B.id)
    cay.doiNguoi(B)
    await waitFor(() => expect(screen.getByTestId(`tap-${B.id}`).textContent).toBe(TAP_B.join(",")))
    may.tha(A.id)
    await waitFor(() => expect(qcw.qc.getQueryState(navigationPermissionsKey(A))?.status).toBe("error"))
    await choNhip()

    expect(screen.getByTestId(`tap-${B.id}`).textContent).toBe(TAP_B.join(","))
    expect(refresh).toBe(0)
    expect(roiTrang.leaveForReauth).not.toHaveBeenCalled()
    expect(dieuHuong.push).not.toHaveBeenCalled()
    expect(dieuHuong.replace).not.toHaveBeenCalled()
  })

  it("F-L2-19 hết phiên (401 cả lần gửi lại sau refresh) ⇒ error; hook không tự điều hướng (rời trang là việc của leaveForReauth)", async () => {
    mocMenuMayChu({ kieu: "ma", ma: 401 })
    const cay = dungCay(taoWrapperVaQc(), A)
    await waitFor(() => expect(screen.getByTestId(`trang-thai-${A.id}`).textContent).toBe("error"), { timeout: 5000 })
    await choNhip()
    expect(dieuHuong.push).not.toHaveBeenCalled()
    expect(dieuHuong.replace).not.toHaveBeenCalled()
    cay.unmount()
  })

  it("F-L2-20 403 PASSWORD_CHANGE_REQUIRED khi đang ở /settings ⇒ error, không vòng tải lại (bộ đếm không tăng khi không bấm)", async () => {
    window.history.pushState({}, "", "/settings")
    try {
      const may = mocMenuMayChu({ kieu: "ma", ma: 403, than: { detail: { code: "PASSWORD_CHANGE_REQUIRED" } } })
      dungCay(taoWrapperVaQc(), A)
      await waitFor(() => expect(screen.getByTestId(`trang-thai-${A.id}`).textContent).toBe("error"))
      const dem = may.so()
      await choNhip(300)
      expect(may.so()).toBe(dem)
      expect(window.location.pathname).toBe("/settings")
    } finally {
      window.history.pushState({}, "", "/")
    }
  })
})
