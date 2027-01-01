/**
 * GĐ2-B F0 — hook lần xét, khoá ở MỨC HOOK (máy chủ giả MSW, QueryClient mang ĐÚNG mặc định của ứng dụng):
 *
 * 1. ĐÍNH CHÍNH 2 §1 (DC-1, CHẶN): E2 / E3 / E7 / E8 mang `config_changed_since_run` (máy chủ tính LÚC GET).
 *    a. Cấu hình đổi KHÔNG qua thao tác ghi (vd sửa bảng chỉ tiêu ở thẻ khác) — rời màn rồi quay lại, lần gọi thứ hai TREO ⇒ hook
 *       KHÔNG trả bản cũ (`data` rỗng, đang tải). Biến thể phá: bỏ `gcTime: 0` (rơi về mặc định 5 phút của ứng dụng) ⇒ ĐỎ.
 *    b. Một thành phần mới gắn vào khi bản cũ còn sống ⇒ gọi lại máy chủ. Biến thể phá: `staleTime > 0` ⇒ ĐỎ.
 *    c. E8 (và E2) đổi khoá (lượt khác / trang khác) khi lần gọi mới treo ⇒ KHÔNG mượn dữ liệu khoá cũ. Biến thể phá: thêm
 *       `placeholderData: keepPreviousData` ⇒ ĐỎ.
 * 2. Làm mới sau MỌI thao tác ghi khi thao tác KẾT THÚC, BẤT KỂ kết quả (thành công / 409 / mất kết nối): E2 (+ E3, E7, E8 với thao
 *    tác trên một lần xét — gồm cả ghi lựa chọn C2). Biến thể phá: chuyển làm mới từ `onSettled` sang `onSuccess` ⇒ các ca 409 /
 *    mất kết nối ĐỎ; bỏ `refreshAfterReviewWrite` khỏi hook lựa chọn C2 ⇒ ba ca "C2 …" ĐỎ.
 * 3. E6 tự đặt thời gian chờ > 60 s (KT-11). Biến thể phá: bỏ `timeout` ⇒ ĐỎ.
 * 4. F2 — E10 (`floor-candidates`, mang `session_version` / `available_actions` / mức sàn ĐANG lưu) theo CÙNG khuôn: (a), (b), không
 *    mượn dữ liệu khi đổi khoá; và được làm mới cùng E3 / E7 / E8 sau mọi thao tác ghi trên lần xét. Biến thể phá: hook E10 không dùng
 *    `FRESH_ONLY_QUERY_OPTIONS` (rơi về mặc định 5 phút) ⇒ ca E10 (a) / (b) ĐỎ; bỏ dòng E10 ở `refreshAfterReviewWrite` ⇒ 12 ca
 *    ma trận ĐỎ.
 * 5. S2 — bảng tổng (`outcome`) và số em trên Quyết định cũ (`caps`) theo CÙNG khuôn, và được làm mới sau mọi thao tác ghi trên lần xét; năm
 *    thao tác ghi mới cũng làm mới tất cả. Chi tiết em đang mở (M2) tải lại sau khi ghi / bỏ lựa chọn, điều chỉnh, nhưng KHÔNG sau khi bỏ
 *    chính em ấy (tải lại chỉ ra 404). Biến thể phá: đổi `refreshAfterResultChange` thành `refreshAfterReviewWrite` ⇒ 5 ca M2 ĐỎ; thêm M2
 *    vào `refreshAfterReviewWrite` ⇒ ca "bỏ em" ĐỎ.
 */
import type { ReactNode } from "react"
import { QueryClientProvider, type QueryClient, type UseQueryResult } from "@tanstack/react-query"
import { act, renderHook, waitFor } from "@testing-library/react"
import { delay, http, HttpResponse } from "msw"
import { afterEach, describe, expect, it, vi } from "vitest"

import { api } from "@/lib/api/client"
import {
  REVIEW_RUN_TIMEOUT_MS,
  createReviewRun,
  reviewRunLocationPath,
  type ReviewRowParams,
} from "@/lib/api/review-sessions"
import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import { appLikeQueryClient } from "@/test/review-sessions-render"
import {
  E9_BANG_DIEM_CHO_CUOI,
  RS,
  capsGia,
  floorCandidateGia,
  floorCandidatesGia,
  listItemGia,
  luaChonGia,
  memberDetailGia,
  outcomeGia,
  pageGia,
  runGia,
  runSummaryGia,
  sessionDanhSachGia,
  sessionGia,
} from "@/test/mocks/review-sessions-data"

import { useCorrectRemovalMark, usePutReviewCaps, useReviewCaps, useReviewOutcome } from "./use-review-outcome"
import {
  useClearReviewAdjustment,
  useClearReviewSelection,
  usePutReviewAdjustment,
  usePutReviewSelection,
} from "./use-review-selections"

import {
  isSameRowsQueryOtherPage,
  reviewSessionKeys,
  useCancelReviewSession,
  useCreateReviewRun,
  useCreateReviewSession,
  usePutReviewFloors,
  useRemoveReviewMember,
  useReviewFloorCandidates,
  useReviewMember,
  useReviewRun,
  useReviewRunRows,
  useReviewRuns,
  useReviewSession,
  useReviewSessionList,
} from "./use-review-sessions"

/** CÙNG mặc định QueryClient của ứng dụng — xem `src/test/review-sessions-render.tsx`. */
const appLikeClient = appLikeQueryClient

function wrapperFor(qc: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  }
}

const roiMan = () => new Promise((r) => setTimeout(r, 20))

afterEach(() => server.resetHandlers())

interface CaDc1 {
  ten: string
  url: string
  /** thân 200 với cờ `config_changed_since_run` */
  than: (changed: boolean) => Record<string, unknown>
  dung: () => UseQueryResult<unknown>
}

const CA_DC1: CaDc1[] = [
  {
    ten: "E2 danh sách lần xét",
    url: RS,
    than: (c) => pageGia([listItemGia({ latest_run: runSummaryGia({ config_changed_since_run: c }) })]),
    dung: () => useReviewSessionList({ page: 1, page_size: 20 }),
  },
  {
    ten: "E3 chi tiết lần xét",
    url: `${RS}/3`,
    than: (c) => sessionGia({ latest_run: runSummaryGia({ config_changed_since_run: c }) }),
    dung: () => useReviewSession(3),
  },
  {
    ten: "E7 danh sách lượt kiểm",
    url: `${RS}/3/runs`,
    than: (c) => pageGia([runSummaryGia({ config_changed_since_run: c })]),
    dung: () => useReviewRuns(3, { page: 1, page_size: 20 }),
  },
  {
    ten: "E8 chi tiết lượt kiểm",
    url: `${RS}/3/runs/11`,
    than: (c) => runGia({ config_changed_since_run: c }),
    dung: () => useReviewRun(3, 11),
  },
  {
    // F2: E10 không mang cờ "cấu hình đã đổi" nhưng mang version / hành động / mức sàn đang lưu ⇒ CÙNG khuôn (yêu cầu F2 điểm 1).
    ten: "E10 học vụ nhập sàn",
    url: `${RS}/3/floor-candidates`,
    than: (c) =>
      floorCandidatesGia({ session_version: c ? 3 : 2, items: [floorCandidateGia({ floor_score: c ? "16.00" : "15.00" })] }),
    dung: () => useReviewFloorCandidates(3),
  },
  {
    ten: "S2 bảng tổng của lần xét",
    url: `${RS}/3/outcome`,
    than: (c) => outcomeGia({ run_usable: !c }),
    dung: () => useReviewOutcome(3),
  },
  {
    ten: "S2 số em trên Quyết định cũ",
    url: `${RS}/3/caps`,
    than: (c) => capsGia({ session_version: c ? 3 : 2 }),
    dung: () => useReviewCaps(3),
  },
]

// Chặn request rò (đối chiếu CI F4; quyết định điều phối 25-11): request không handler ⇒ ghi lại, máy giả trả 500 (KHÔNG ra mạng), ca ĐỎ ở cuối ca (src/test/setup.ts).
chanRequestRo()

describe("DC-1 — query mang config_changed_since_run không giữ bản cũ", () => {
  it.each(CA_DC1)(
    "$ten: cấu hình đổi KHÔNG qua thao tác ghi, quay lại màn, lần gọi thứ hai treo ⇒ KHÔNG hiện bản cũ",
    async ({ url, than, dung }) => {
      let lan = 0
      server.use(
        http.get(url, async () => {
          lan += 1
          if (lan === 1) return HttpResponse.json(than(false))
          await delay("infinite")
          return HttpResponse.json(than(true))
        }),
      )
      const qc = appLikeClient()
      const dau = renderHook(dung, { wrapper: wrapperFor(qc) })
      await waitFor(() => expect(dau.result.current.isSuccess).toBe(true))
      dau.unmount()
      await roiMan()

      const lai = renderHook(dung, { wrapper: wrapperFor(qc) })
      await waitFor(() => expect(lan).toBe(2))
      expect(lai.result.current.data).toBeUndefined()
      expect(lai.result.current.isPending).toBe(true)
      lai.unmount()
    },
  )

  it.each(CA_DC1)("$ten: thành phần mới gắn vào khi bản cũ còn sống ⇒ gọi lại máy chủ (staleTime 0)", async ({ url, than, dung }) => {
    let lan = 0
    server.use(
      http.get(url, () => {
        lan += 1
        return HttpResponse.json(than(lan > 1))
      }),
    )
    const qc = appLikeClient()
    const dau = renderHook(dung, { wrapper: wrapperFor(qc) })
    await waitFor(() => expect(dau.result.current.isSuccess).toBe(true))
    expect(lan).toBe(1)
    const sau = renderHook(dung, { wrapper: wrapperFor(qc) })
    await waitFor(() => expect(lan).toBe(2))
    dau.unmount()
    sau.unmount()
  })

  it("E8 đổi lượt khi lần gọi mới treo ⇒ không mượn dữ liệu lượt cũ (không placeholderData)", async () => {
    server.use(
      http.get(`${RS}/3/runs/11`, () => HttpResponse.json(runGia({ id: 11 }))),
      http.get(`${RS}/3/runs/12`, async () => {
        await delay("infinite")
        return HttpResponse.json(runGia({ id: 12 }))
      }),
    )
    const qc = appLikeClient()
    const { result, rerender, unmount } = renderHook(({ runId }: { runId: number }) => useReviewRun(3, runId), {
      wrapper: wrapperFor(qc),
      initialProps: { runId: 11 },
    })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    rerender({ runId: 12 })
    await waitFor(() => expect(result.current.isPending).toBe(true))
    expect(result.current.data).toBeUndefined()
    unmount()
  })

  it("E10 đổi lần xét khi lần gọi mới treo ⇒ không mượn học vụ / version của lần xét cũ (không placeholderData)", async () => {
    server.use(
      http.get(`${RS}/3/floor-candidates`, () => HttpResponse.json(floorCandidatesGia())),
      http.get(`${RS}/4/floor-candidates`, async () => {
        await delay("infinite")
        return HttpResponse.json(floorCandidatesGia({ session_id: 4 }))
      }),
    )
    const qc = appLikeClient()
    const { result, rerender, unmount } = renderHook(({ id }: { id: number }) => useReviewFloorCandidates(id), {
      wrapper: wrapperFor(qc),
      initialProps: { id: 3 },
    })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    rerender({ id: 4 })
    await waitFor(() => expect(result.current.isPending).toBe(true))
    expect(result.current.data).toBeUndefined()
    unmount()
  })

  it("E2 lật trang khi trang mới treo ⇒ không hiện dòng của trang cũ", async () => {
    server.use(
      http.get(RS, async ({ request }) => {
        if (new URL(request.url).searchParams.get("page") === "2") await delay("infinite")
        return HttpResponse.json(pageGia([listItemGia()], { total: 21, total_pages: 2 }))
      }),
    )
    const qc = appLikeClient()
    const { result, rerender, unmount } = renderHook(({ page }: { page: number }) => useReviewSessionList({ page, page_size: 20 }), {
      wrapper: wrapperFor(qc),
      initialProps: { page: 1 },
    })
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    rerender({ page: 2 })
    await waitFor(() => expect(result.current.isPending).toBe(true))
    expect(result.current.data).toBeUndefined()
    unmount()
  })
})

// ═══════════════════════ làm mới sau MỌI thao tác ghi, bất kể kết quả ═══════════════════════
interface ThaoTac {
  goi: () => void
  xong: boolean
}

interface CaGhi {
  ten: string
  method: "post" | "put"
  url: string
  /** thao tác trên MỘT lần xét (3) ⇒ làm mới cả E3 / E7 / E8; tạo lần xét ⇒ chỉ E2 */
  theoLanXet: boolean
  thanhCong: () => Response
  dung: () => ThaoTac
}

const BAM = "c".repeat(64)
const EM = { draftId: "501:seat", profileId: 1001, sent: { runId: 11, rowHash: BAM, lastSelectionId: null } }
const DIEU_CHINH = { note: "lý do", based_on_run_id: 11, based_on_row_hash: BAM, supersedes_id: null }

/** Bốn thao tác ghi về MỘT em còn trong danh sách ⇒ ngoài lần xét còn tải lại chi tiết em ấy. */
const CA_GHI_MOT_EM: CaGhi[] = [
  {
    // Nhánh anh em (CLAUDE.md §6): ghi lựa chọn của Ban thư ký (C2) cũng là thao tác ghi trên lần xét (đính chính 1 §1).
    ten: "C2 ghi lựa chọn của Ban thư ký",
    method: "put",
    url: `${RS}/3/selections/1001`,
    theoLanXet: true,
    thanhCong: () => HttpResponse.json(luaChonGia()),
    dung: () => {
      const m = usePutReviewSelection(3)
      return {
        goi: () =>
          m.mutate({
            ...EM,
            body: { kind: "consider_next_choice", based_on_row_hash: BAM, supersedes_id: null, note: null },
          }),
        xong: m.isSuccess || m.isError,
      }
    },
  },
  {
    ten: "S2 bỏ lựa chọn của Ban thư ký",
    method: "post",
    url: `${RS}/3/selections/1001/clear`,
    theoLanXet: true,
    thanhCong: () => HttpResponse.json(luaChonGia({ id: 2, kind: "clear_seat", supersedes_id: 1 })),
    dung: () => {
      const m = useClearReviewSelection(3)
      return { goi: () => m.mutate({ ...EM, body: { question: "seat", supersedes_id: 1 } }), xong: m.isSuccess || m.isError }
    },
  },
  {
    ten: "S2 Admin điều chỉnh",
    method: "put",
    url: `${RS}/3/adjustments/1001`,
    theoLanXet: true,
    thanhCong: () => HttpResponse.json(luaChonGia({ question: "admin", kind: "admin_add", note: "lý do" })),
    dung: () => {
      const m = usePutReviewAdjustment(3)
      return {
        goi: () => m.mutate({ ...EM, body: { kind: "admin_add", choice_id: 5001, ...DIEU_CHINH } }),
        xong: m.isSuccess || m.isError,
      }
    },
  },
  {
    ten: "S2 Admin bỏ điều chỉnh",
    method: "post",
    url: `${RS}/3/adjustments/1001/clear`,
    theoLanXet: true,
    thanhCong: () => HttpResponse.json(luaChonGia({ id: 2, question: "admin", kind: "clear_admin", supersedes_id: 1 })),
    dung: () => {
      const m = useClearReviewAdjustment(3)
      return { goi: () => m.mutate({ ...EM, body: { supersedes_id: 1 } }), xong: m.isSuccess || m.isError }
    },
  },
]

const CA_GHI: CaGhi[] = [
  ...CA_GHI_MOT_EM,
  {
    ten: "S2 lưu số em trên Quyết định cũ",
    method: "put",
    url: `${RS}/3/caps`,
    theoLanXet: true,
    thanhCong: () => HttpResponse.json(capsGia({ session_version: 3 })),
    dung: () => {
      const m = usePutReviewCaps(3)
      return { goi: () => m.mutate({ draftId: 1, body: { version: 2, caps: [], paper_only: [] } }), xong: m.isSuccess || m.isError }
    },
  },
  {
    ten: "S2 sửa dấu 'đưa nhầm' của em đã bỏ",
    method: "post",
    url: `${RS}/3/members/502/removal-mark`,
    theoLanXet: true,
    thanhCong: () => HttpResponse.json(sessionDanhSachGia({ version: 3 })),
    dung: () => {
      const m = useCorrectRemovalMark(3)
      return {
        goi: () => m.mutate({ draftId: 1, memberId: 502, body: { version: 2, as_mistake: true, reason: "lý do" } }),
        xong: m.isSuccess || m.isError,
      }
    },
  },
  {
    ten: "E1 tạo lần xét",
    method: "post",
    url: RS,
    theoLanXet: false,
    thanhCong: () => HttpResponse.json(sessionGia({ id: 9, version: 1, floors: [], latest_run: null, latest_done_run_id: null }), { status: 201 }),
    dung: () => {
      const m = useCreateReviewSession()
      return { goi: () => m.mutate({ academic_year: 2026, admission_round_id: 7 }), xong: m.isSuccess || m.isError }
    },
  },
  {
    ten: "E4 lưu điểm sàn",
    method: "put",
    url: `${RS}/3/floors`,
    theoLanXet: true,
    thanhCong: () => HttpResponse.json(sessionGia({ version: 3 })),
    dung: () => {
      const m = usePutReviewFloors(3)
      return { goi: () => m.mutate({ draftId: 1, body: { version: 2, floors: [] } }), xong: m.isSuccess || m.isError }
    },
  },
  {
    ten: "E5 huỷ lần xét",
    method: "post",
    url: `${RS}/3/cancel`,
    theoLanXet: true,
    thanhCong: () => HttpResponse.json(sessionGia({ status: "cancelled", version: 3, floors: [], available_actions: [] })),
    dung: () => {
      const m = useCancelReviewSession(3)
      return { goi: () => m.mutate({ draftId: 1, body: { version: 2, reason: "lý do" } }), xong: m.isSuccess || m.isError }
    },
  },
  {
    ten: "E6 kiểm hồ sơ",
    method: "post",
    url: `${RS}/3/runs`,
    theoLanXet: true,
    thanhCong: () => HttpResponse.json(runGia({ id: 12 }), { status: 202 }),
    dung: () => {
      const m = useCreateReviewRun(3)
      return { goi: () => m.mutate({ kind: "evaluate", session_version: 2 }), xong: m.isSuccess || m.isError }
    },
  },
]

const KET_QUA: [string, (ca: CaGhi) => Response][] = [
  ["thành công", (ca) => ca.thanhCong()],
  [
    "409 REVIEW_SESSION_STALE",
    () =>
      HttpResponse.json(
        { reason_code: "review_session_stale", current_version: 5, detail: "x", error_code: "REVIEW_SESSION_STALE" },
        { status: 409 },
      ),
  ],
  ["mất kết nối (chưa rõ đã ghi)", () => HttpResponse.error()],
]

const MA_TRAN = CA_GHI.flatMap((ca) => KET_QUA.map(([kq, tra]) => ({ ten: `${ca.ten} — ${kq}`, ca, tra })))

describe("làm mới E2 / E3 / E7 / E8 / E10, bảng tổng, số em trên giấy khi thao tác ghi KẾT THÚC, bất kể kết quả", () => {
  it.each(MA_TRAN)("$ten", async ({ ca, tra }) => {
    const dem = { e2: 0, e3: 0, e7: 0, e8: 0, e10: 0, tong: 0, soGiay: 0 }
    const ghi = ca.method === "put" ? http.put(ca.url, () => tra(ca)) : http.post(ca.url, () => tra(ca))
    server.use(
      ghi,
      http.get(RS, () => {
        dem.e2 += 1
        return HttpResponse.json(pageGia([listItemGia()]))
      }),
      http.get(`${RS}/3`, () => {
        dem.e3 += 1
        return HttpResponse.json(sessionGia())
      }),
      http.get(`${RS}/3/runs`, () => {
        dem.e7 += 1
        return HttpResponse.json(pageGia([runSummaryGia()]))
      }),
      http.get(`${RS}/3/runs/11`, () => {
        dem.e8 += 1
        return HttpResponse.json(runGia())
      }),
      http.get(`${RS}/3/floor-candidates`, () => {
        dem.e10 += 1
        return HttpResponse.json(floorCandidatesGia())
      }),
      http.get(`${RS}/3/outcome`, () => {
        dem.tong += 1
        return HttpResponse.json(outcomeGia())
      }),
      http.get(`${RS}/3/caps`, () => {
        dem.soGiay += 1
        return HttpResponse.json(capsGia())
      }),
    )
    const qc = appLikeClient()
    const { result, unmount } = renderHook(
      () => ({
        e2: useReviewSessionList({ page: 1, page_size: 20 }),
        e3: useReviewSession(3),
        e7: useReviewRuns(3, { page: 1, page_size: 20 }),
        e8: useReviewRun(3, 11),
        e10: useReviewFloorCandidates(3),
        tong: useReviewOutcome(3),
        soGiay: useReviewCaps(3),
        tt: ca.dung(),
      }),
      { wrapper: wrapperFor(qc) },
    )
    await waitFor(() => {
      expect(result.current.e2.isSuccess && result.current.e3.isSuccess).toBe(true)
      expect(result.current.e7.isSuccess && result.current.e8.isSuccess).toBe(true)
      expect(result.current.e10.isSuccess).toBe(true)
      expect(result.current.tong.isSuccess && result.current.soGiay.isSuccess).toBe(true)
    })
    expect(dem).toEqual({ e2: 1, e3: 1, e7: 1, e8: 1, e10: 1, tong: 1, soGiay: 1 })

    act(() => result.current.tt.goi())
    await waitFor(() => expect(result.current.tt.xong).toBe(true))
    await waitFor(() => expect(dem.e2).toBe(2))
    if (ca.theoLanXet) {
      await waitFor(() => expect(dem).toEqual({ e2: 2, e3: 2, e7: 2, e8: 2, e10: 2, tong: 2, soGiay: 2 }))
    }
    unmount()
  })
})

describe("S2 — chi tiết em đang mở (M2) sau một thao tác ghi", () => {
  function dungKhung(tt: () => ThaoTac) {
    const dem = { e3: 0, m2: 0 }
    server.use(
      http.get(`${RS}/3`, () => {
        dem.e3 += 1
        return HttpResponse.json(sessionDanhSachGia())
      }),
      http.get(`${RS}/3/members/501`, () => {
        dem.m2 += 1
        return HttpResponse.json(memberDetailGia())
      }),
    )
    const r = renderHook(() => ({ e3: useReviewSession(3), m2: useReviewMember(3, 501), tt: tt() }), { wrapper: wrapperFor(appLikeClient()) })
    return { dem, ...r }
  }

  it.each([...CA_GHI_MOT_EM, ...CA_GHI.filter((ca) => ca.ten.startsWith("E6"))])("$ten ⇒ tải lại", async (ca) => {
    server.use((ca.method === "put" ? http.put : http.post)(ca.url, () => ca.thanhCong()))
    const { dem, result, unmount } = dungKhung(ca.dung)
    await waitFor(() => expect(result.current.e3.isSuccess && result.current.m2.isSuccess).toBe(true))
    act(() => result.current.tt.goi())
    await waitFor(() => expect(dem).toEqual({ e3: 2, m2: 2 }))
    unmount()
  })

  const useBoEm = (): ThaoTac => {
    const m = useRemoveReviewMember(3)
    const lenh = { draftId: "501:remove", memberId: 501, body: { reason: "lý do", version: 2 }, noticeShown: true }
    return { goi: () => m.mutate(lenh), xong: m.isSuccess || m.isError }
  }

  it("bỏ em bị từ chối ⇒ em còn trong danh sách nên tải lại", async () => {
    server.use(http.post(`${RS}/3/members/501/remove`, () => HttpResponse.json({ detail: "x" }, { status: 409 })))
    const { dem, result, unmount } = dungKhung(useBoEm)
    await waitFor(() => expect(result.current.e3.isSuccess && result.current.m2.isSuccess).toBe(true))
    act(() => result.current.tt.goi())
    await waitFor(() => expect(dem).toEqual({ e3: 2, m2: 2 }))
    unmount()
  })

  it("bỏ chính em ấy ⇒ KHÔNG tải lại (em không còn trong danh sách, tải lại chỉ ra 404)", async () => {
    server.use(http.post(`${RS}/3/members/501/remove`, () => HttpResponse.json(sessionDanhSachGia({ version: 3 }))))
    const { dem, result, unmount } = dungKhung(useBoEm)
    await waitFor(() => expect(result.current.e3.isSuccess && result.current.m2.isSuccess).toBe(true))
    act(() => result.current.tt.goi())
    await waitFor(() => expect(dem.e3).toBe(2))
    await waitFor(() => expect(result.current.tt.xong).toBe(true))
    expect(dem.m2).toBe(1)
    unmount()
  })
})

// ═══════════════════════ F4 — E9: chỗ tạm CHỈ khi lật trang ═══════════════════════
describe("F4 — E9 giữ trang cũ làm chỗ tạm CHỈ khi lật trang (đổi tab / bộ lọc ⇒ đang tải)", () => {
  it("so khoá: cùng lần xét / lượt / tab / bộ lọc / cỡ, khác trang ⇒ true; khác tab / lọc / cỡ / lượt / không có ⇒ false", () => {
    const p = { tab: "auto", reason_code: "tie_at_last_seat", page: 2, page_size: 50 }
    const k = (params: ReviewRowParams, runId = 11) => reviewSessionKeys.rows(3, runId, params)
    expect(isSameRowsQueryOtherPage(k({ ...p, page: 1 }), 3, 11, p)).toBe(true)
    expect(isSameRowsQueryOtherPage(k({ ...p, page: 1, tab: "ineligible" }), 3, 11, p)).toBe(false)
    expect(isSameRowsQueryOtherPage(k({ ...p, page: 1, reason_code: undefined }), 3, 11, p)).toBe(false)
    expect(isSameRowsQueryOtherPage(k({ ...p, page: 1, page_size: 100 }), 3, 11, p)).toBe(false)
    expect(isSameRowsQueryOtherPage(k({ ...p, page: 1 }, 12), 3, 11, p)).toBe(false)
    expect(isSameRowsQueryOtherPage(undefined, 3, 11, p)).toBe(false)
  })

  it("lật trang khi trang mới treo ⇒ vẫn hiện trang cũ (chỗ tạm); đổi tab khi treo ⇒ KHÔNG mượn dòng tab cũ", async () => {
    // Biến thể phá: `placeholderData: keepPreviousData` cho mọi đổi khoá ⇒ đổi tab vẫn vẽ dòng tab cũ ⇒ ĐỎ.
    server.use(
      http.get(`${RS}/3/runs/11/rows`, async ({ request }) => {
        const sp = new URL(request.url).searchParams
        if (sp.get("page") !== "1") await delay("infinite")
        if (sp.get("tab") !== "auto") await delay("infinite")
        return HttpResponse.json({
          items: [E9_BANG_DIEM_CHO_CUOI],
          total: 60,
          page: 1,
          page_size: 50,
          total_pages: 2,
          tab_counts: { auto: 60 },
        })
      }),
    )
    const qc = appLikeClient()
    const { result, rerender, unmount } = renderHook(
      ({ tab, page }: { tab: string; page: number }) => useReviewRunRows(3, 11, { tab, page, page_size: 50 }),
      { wrapper: wrapperFor(qc), initialProps: { tab: "auto", page: 1 } },
    )
    await waitFor(() => expect(result.current.isSuccess).toBe(true))
    rerender({ tab: "auto", page: 2 })
    await waitFor(() => expect(result.current.isPlaceholderData).toBe(true))
    expect(result.current.data?.items[0].profile_id).toBe(1001)
    rerender({ tab: "ineligible", page: 1 })
    await waitFor(() => expect(result.current.isPending).toBe(true))
    expect(result.current.data).toBeUndefined()
    unmount()
  })
})

describe("E6 — thời gian chờ riêng > 60 s (nginx cắt 60 s)", () => {
  it("createReviewRun gửi đúng thân + timeout riêng", async () => {
    const spy = vi.spyOn(api, "post").mockResolvedValue({ data: runGia({ id: 12 }), headers: {} } as never)
    await createReviewRun(3, { kind: "evaluate", session_version: 2 })
    expect(spy).toHaveBeenCalledWith(
      "/api/admission-config/review-sessions/3/runs",
      { kind: "evaluate", session_version: 2 },
      { timeout: REVIEW_RUN_TIMEOUT_MS },
    )
    expect(REVIEW_RUN_TIMEOUT_MS).toBeGreaterThan(60_000)
  })
})

describe("E6 — 202 + Location (HĐ4 E6, HĐ5)", () => {
  it("202 kèm Location ⇒ trả thân RunOut + đúng chuỗi Location (để đối chiếu); đường dẫn E8 cùng một chỗ khai", async () => {
    const duong = "/api/admission-config/review-sessions/3/runs/12"
    server.use(
      http.post(`${RS}/3/runs`, () =>
        HttpResponse.json(runGia({ id: 12, status: "queued", summary: null, quota_view: null }), {
          status: 202,
          headers: { Location: duong },
        }),
      ),
    )
    const kq = await createReviewRun(3, { kind: "evaluate", session_version: 2 })
    expect(kq.run.id).toBe(12)
    expect(kq.run.status).toBe("queued")
    expect(kq.location).toBe(duong)
    expect(reviewRunLocationPath(3, 12)).toBe(duong)
  })

  it("202 KHÔNG có Location (vd trình duyệt giấu vì CORS) ⇒ location null, vẫn dùng thân", async () => {
    server.use(http.post(`${RS}/3/runs`, () => HttpResponse.json(runGia({ id: 12 }), { status: 202 })))
    const kq = await createReviewRun(3, { kind: "evaluate", session_version: 2 })
    expect(kq.run.id).toBe(12)
    expect(kq.location).toBeNull()
  })
})
