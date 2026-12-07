/**
 * Codex L2 lượt 1 — Q1 phương án (b) (owner chốt 07-12), tệp **I**: menu, ba cờ cũ (Lô duyệt giấy, Duyệt chéo, Văn bản Hội
 * đồng) và API năm bảng chỉ tiêu dùng CHUNG MỘT danh tính — người đã qua cổng hydrate mà `useAppNavigation` dùng
 * (`useSessionIdentity` ← `useSessionUser`, cùng luật `useAuth().user`: `/users/me` trong bộ đệm, không thì kho phiên).
 *
 * Mã THẬT toàn chuỗi (không giả hook nào của danh tính / menu / cờ / năm); máy chủ giả MSW. Kịch bản LỆCH: `/users/me` trong bộ
 * đệm là B trong khi kho phiên vẫn là A (cửa sổ trước khi `useAuth` đồng bộ kho — trước đây menu theo B, cờ + năm theo A).
 * Ghi MỌI lần commit render: tập khoá React Query đang có người xem (mỗi họ khoá mang `[mã người, vai]` ở hai phần tử cuối).
 */
import { useEffect } from "react"
import { act, render, waitFor } from "@testing-library/react"
import { QueryClient, QueryClientProvider, useQueryClient, type QueryKey } from "@tanstack/react-query"
import { afterEach, describe, expect, it, vi } from "vitest"

import { councilDocumentKeys } from "@/hooks/admin/useCouncilDocuments"
import { bulkVerifyKeys } from "@/hooks/document-review/useBulkVerify"
import { crossReviewKeys } from "@/hooks/document-review/useCrossReview"
import { navigationPermissionsKey } from "@/hooks/useNavigationPermissions"
import { quotaTableAccessKey, useQuotaTableAccess } from "@/hooks/useQuotaTableAccess"
import { useVisibleNavigation } from "@/hooks/useVisibleNavigation"
import { identityKeyPart } from "@/lib/auth/identity-key"
import { AUTH_ME_QUERY_KEY } from "@/lib/auth/session-user"
import { useAuthStore } from "@/lib/stores/auth.store"
import { datNguoiTrongKho, mocCoMenu, mocMenuMayChu, mocNamBangChiTieu, nguoiThu } from "@/test/navigation-test-helpers"
import { chanRequestRo } from "@/test/review-sessions-msw"
import type { User } from "@/types/api.types"

chanRequestRo()

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
  useRouter: () => ({ push: () => undefined, replace: () => undefined, back: () => undefined, refresh: () => undefined }),
}))

// Cùng vai (Admin — thấy đủ ba mục mang cờ ⇒ cả ba cờ được hỏi), KHÁC mã người.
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

/** Thành phần dò: menu (chuỗi lọc thật) + API năm; hiệu ứng KHAI SAU mọi hook ⇒ chạy sau khi observer đã đổi sang khoá của lần vẽ này. */
function Do({ ghi }: { ghi: (khoa: string[]) => void }) {
  const { permission } = useVisibleNavigation()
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
})
