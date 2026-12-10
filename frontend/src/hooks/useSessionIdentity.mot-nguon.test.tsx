/**
 * Codex L2 lượt 1 — Q1 phương án (b) (owner chốt 07-12), tệp **I**: menu, ba cờ cũ (Lô duyệt giấy, Duyệt chéo, Văn bản Hội
 * đồng) và API năm bảng chỉ tiêu dùng CHUNG MỘT danh tính — người đã qua cổng hydrate mà `useAppNavigation` dùng
 * (`useSessionIdentity` ← `useSessionUser`, cùng luật `useAuth().user`: `/users/me` trong bộ đệm, không thì kho phiên).
 *
 * Mã THẬT toàn chuỗi (không giả hook nào của danh tính / menu / cờ / năm); máy chủ giả MSW. Kịch bản LỆCH: `/users/me` trong bộ
 * đệm là B trong khi kho phiên vẫn là A (cửa sổ trước khi `useAuth` đồng bộ kho — trước đây menu theo B, cờ + năm theo A).
 * Ghi MỌI lần commit render: tập khoá React Query đang có người xem (mỗi họ khoá mang `[mã người, vai]` ở hai phần tử cuối).
 *
 * L3b (kế hoạch bản 2 §4.1): menu KHÔNG còn hỏi ba cờ — ba hook cờ chỉ còn ở trang. Thành phần dò dựng THÊM ba hook cờ của trang
 * cạnh menu để GIỮ bất biến "một danh tính" cho cả năm họ khoá (menu, ba cờ, năm).
 */
import { useEffect } from "react"
import { act, render, waitFor } from "@testing-library/react"
import { QueryClient, QueryClientProvider, useQueryClient, type QueryKey } from "@tanstack/react-query"
import { http, HttpResponse } from "msw"
import { afterEach, describe, expect, it, vi } from "vitest"

import { councilDocumentKeys, useCouncilDocumentPermissions } from "@/hooks/admin/useCouncilDocuments"
import { bulkVerifyKeys, useBulkVerifyEligibility } from "@/hooks/document-review/useBulkVerify"
import { crossReviewKeys, useCrossReviewEligibility } from "@/hooks/document-review/useCrossReview"
import { useAuth } from "@/hooks/useAuth"
import { navigationPermissionsKey } from "@/hooks/useNavigationPermissions"
import { quotaTableAccessKey, useQuotaTableAccess } from "@/hooks/useQuotaTableAccess"
import { useSessionUser } from "@/hooks/useSessionUser"
import { useVisibleNavigation } from "@/hooks/useVisibleNavigation"
import { identityKeyPart } from "@/lib/auth/identity-key"
import { AUTH_ME_QUERY_KEY } from "@/lib/auth/session-user"
import { useAuthStore } from "@/lib/stores/auth.store"
import { server } from "@/test/mocks/server"
import { API, datNguoiTrongKho, mocCoMenu, mocMenuMayChu, mocNamBangChiTieu, nguoiThu } from "@/test/navigation-test-helpers"
import { chanRequestRo } from "@/test/review-sessions-msw"
import type { User } from "@/types/api.types"

chanRequestRo()

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: () => undefined, replace: () => undefined, back: () => undefined, refresh: () => undefined }),
}))

// Cùng vai (Admin), KHÁC mã người.
const A = nguoiThu(31, "admin")
const B = nguoiThu(32, "admin")
const C = nguoiThu(33, "admin")

/** Năm họ khoá theo người (menu, ba cờ, năm) của một người — dạng chuẩn để so tập. */
function hoKhoa(u: User): string[] {
  const k = identityKeyPart(u)
  return [
    navigationPermissionsKey(u),
    crossReviewKeys.eligibilityOf(k),
    bulkVerifyKeys.eligibilityOf(k),
    councilDocumentKeys.permissionsOf(k),
    quotaTableAccessKey(k),
  ]
    .map((x) => JSON.stringify(x))
    .sort()
}

/** Danh tính (hai phần tử cuối của khoá) KHÁC rỗng có trong một lần ghi. */
const nguoiTrong = (khoa: string[]) =>
  [...new Set(khoa.map((s) => JSON.stringify((JSON.parse(s) as unknown[]).slice(-2))))].filter((d) => d !== "[null,null]").sort()
const danhTinh = (u: User) => JSON.stringify(identityKeyPart(u))

/**
 * Thành phần dò: menu (chuỗi lọc thật) + ba hook cờ của TRANG (L3b: menu không còn hỏi cờ) + API năm; hiệu ứng KHAI SAU mọi hook
 * ⇒ chạy sau khi observer đã đổi sang khoá của lần vẽ này.
 */
function Do({ ghi }: { ghi: (khoa: string[]) => void }) {
  const { permission } = useVisibleNavigation()
  useCrossReviewEligibility()
  useBulkVerifyEligibility()
  useCouncilDocumentPermissions()
  const nam = useQuotaTableAccess()
  const qc = useQueryClient()
  useEffect(() => {
    const dangXem: QueryKey[] = qc
      .getQueryCache()
      .getAll()
      .filter((q) => q.getObserversCount() > 0)
      .map((q) => q.queryKey)
    ghi(dangXem.map((k) => JSON.stringify(k)).sort())
  })
  return (
    <span>
      {permission.status} {nam.state}
    </span>
  )
}

afterEach(() => {
  datNguoiTrongKho(null)
})

describe("Q1 (b) — một danh tính cho menu, ba cờ, năm", () => {
  it("F-L2-Q1 /users/me (B) ≠ kho phiên (A) ⇒ menu, ba cờ, năm cùng theo B ở MỌI lần commit; đổi /users/me sang C ⇒ cùng đổi, không lần nào trộn", async () => {
    mocMenuMayChu({ kieu: "ok" })
    mocCoMenu()
    mocNamBangChiTieu({ nam: 2026 })
    datNguoiTrongKho(A)
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    qc.setQueryData(AUTH_ME_QUERY_KEY, B)
    const ghi: string[][] = []
    render(
      <QueryClientProvider client={qc}>
        <Do ghi={(k) => ghi.push(k)} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(ghi.at(-1)).toEqual(hoKhoa(B)))

    act(() => {
      qc.setQueryData(AUTH_ME_QUERY_KEY, C)
    })
    await waitFor(() => expect(ghi.at(-1)).toEqual(hoKhoa(C)))

    // Điều kiện của ca: kho phiên VẪN là A suốt ca (không có gì đồng bộ kho) — thiếu thì ca xanh rỗng.
    expect(useAuthStore.getState().user?.id).toBe(A.id)
    // Bất biến: không lần commit nào có khoá của A, không lần nào trộn hai người.
    const tron = ghi.map(nguoiTrong).filter((ds) => ds.includes(danhTinh(A)) || ds.length > 1)
    expect(tron).toEqual([])
  })

  // Codex L2 lượt 2 N2 (a): pha "xoá /users/me khỏi bộ đệm" — luật chung rơi về kho phiên. Bản phá "giữ /users/me cuối cùng" trong
  // hook nhẹ ⇒ năm họ khoá kẹt ở B. Ca riêng (ca trên khẳng định "không lần nào có A"; ở đây A là đích đúng).
  it("F-L2-Q1b xoá /users/me (B) khỏi bộ đệm, kho phiên A ⇒ menu, ba cờ, năm cùng về A; không lần nào trộn", async () => {
    mocMenuMayChu({ kieu: "ok" })
    mocCoMenu()
    mocNamBangChiTieu({ nam: 2026 })
    datNguoiTrongKho(A)
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    qc.setQueryData(AUTH_ME_QUERY_KEY, B)
    const ghi: string[][] = []
    render(
      <QueryClientProvider client={qc}>
        <Do ghi={(k) => ghi.push(k)} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(ghi.at(-1)).toEqual(hoKhoa(B)))

    act(() => {
      qc.removeQueries({ queryKey: AUTH_ME_QUERY_KEY, exact: true })
    })
    // Điều kiện của ca: /users/me KHÔNG còn trong bộ đệm, kho phiên vẫn A.
    expect(qc.getQueryData(AUTH_ME_QUERY_KEY)).toBe(undefined)
    expect(useAuthStore.getState().user?.id).toBe(A.id)
    await waitFor(() => expect(ghi.at(-1)).toEqual(hoKhoa(A)))
    // Bất biến: không lần commit nào trộn hai người.
    expect(ghi.map(nguoiTrong).filter((ds) => ds.length > 1)).toEqual([])
  })

  // Codex L2 lượt 2 N2 (b): `useAuth().user` (NavUser, trang…) và `useSessionUser()` (menu, ba cờ, năm) cùng MỘT người ở MỌI lần
  // commit. Bản phá "chỉ đổi luật trong useAuth" (vd kho phiên trước /users/me) ⇒ lệch ngay lần vẽ đầu. Mã THẬT của `useAuth`
  // (hiệu ứng đồng bộ kho chạy thật ⇒ kho đi theo /users/me — không phải điều kiện của ca này). Tải lại /users/me được GIỮ để có
  // lần commit KHÔNG có /users/me trong bộ đệm.
  it("F-L2-Q1c useAuth().user = useSessionUser() ở MỌI lần commit — /users/me B ≠ kho A, đổi C, xoá (tải lại GIỮ), trả D", async () => {
    const D = nguoiThu(34, "admin")
    let nhanMe = 0
    const treoMe: Array<() => void> = []
    server.use(
      http.get(`${API}/api/users/me`, async () => {
        nhanMe += 1
        await new Promise<void>((tra) => treoMe.push(tra))
        return HttpResponse.json(D)
      }),
    )
    datNguoiTrongKho(A)
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    qc.setQueryData(AUTH_ME_QUERY_KEY, B)
    const ghi: Array<{ auth: number | null; phien: number | null; coMe: boolean }> = []
    render(
      <QueryClientProvider client={qc}>
        <HaiNguon ghi={(b) => ghi.push(b)} />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(ghi.at(-1)?.phien).toBe(B.id))

    act(() => {
      qc.setQueryData(AUTH_ME_QUERY_KEY, C)
    })
    await waitFor(() => expect(ghi.at(-1)?.phien).toBe(C.id))

    act(() => {
      qc.removeQueries({ queryKey: AUTH_ME_QUERY_KEY, exact: true })
    })
    await waitFor(() => expect(nhanMe).toBe(1))
    // Điều kiện của ca: có lần commit KHÔNG có /users/me trong bộ đệm (đang tải lại, request bị giữ).
    expect(treoMe).toHaveLength(1)
    expect(ghi.some((b) => !b.coMe)).toBe(true)

    for (const tra of treoMe.splice(0)) tra()
    await waitFor(() => expect(ghi.at(-1)?.phien).toBe(D.id))
    // Bất biến: không lần commit nào hai nguồn khác người.
    expect(ghi.filter((b) => b.auth !== b.phien)).toEqual([])
  })
})

/** Thành phần dò hai nguồn "ai đang đăng nhập" trong CÙNG một lần vẽ; ghi sau mỗi lần commit. */
function HaiNguon({ ghi }: { ghi: (b: { auth: number | null; phien: number | null; coMe: boolean }) => void }) {
  const { user } = useAuth()
  const phien = useSessionUser()
  const qc = useQueryClient()
  const auth = user?.id ?? null
  const phienId = phien?.id ?? null
  useEffect(() => {
    ghi({ auth, phien: phienId, coMe: qc.getQueryData(AUTH_ME_QUERY_KEY) !== undefined })
  })
  return (
    <span>
      {auth} {phienId}
    </span>
  )
}
