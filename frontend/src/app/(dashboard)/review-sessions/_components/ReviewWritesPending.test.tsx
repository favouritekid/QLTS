/**
 * Lệnh ghi đang gửi mà cả trang tải lại lỗi: trang được lại thì mọi hộp, mọi chỗ soạn dựng mới từ đầu và `isPending` của hook mới dựng là
 * `false`. Chỗ soạn vẫn phải khoá tới khi lệnh ấy có kết quả, và kết quả vẫn phải tới đúng bản soạn. Số em, dấu, điểm sàn có ca riêng ở tệp
 * của chúng. Dựng qua ĐÚNG trang lần xét, máy chủ giả MSW. Dữ liệu giả.
 */
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

import { ADD_DONE, OLD_DECISION_DONE, REMOVE_DONE } from "@/lib/review-sessions/member-messages"
import { CANCEL_DONE } from "@/lib/review-sessions/messages"
import { mocCoMenu } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import {
  E9_BANG_DIEM_CHO_CUOI,
  RS,
  decisionGia,
  memberDetailGia,
  memberPageGia,
  memberPreviewGia,
  sessionDaHuyGia,
  sessionDanhSachGia,
} from "@/test/mocks/review-sessions-data"
import { renderApp } from "@/test/review-sessions-render"
import { resolveServerTree } from "@/test/server-component"

import ReviewSessionDetailPage from "../[sessionId]/page"

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/review-sessions/3",
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND")
  },
}))
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

beforeEach(() => mocCoMenu())
afterEach(() => server.resetHandlers())

chanRequestRo()

const go = (testId: string, value: string) => fireEvent.change(screen.getByTestId(testId), { target: { value } })
const bam = async (testId: string) => {
  await waitFor(() => expect(screen.getByTestId(testId)).toBeEnabled())
  fireEvent.click(screen.getByTestId(testId))
}
const dong = (testId: string) => waitFor(() => expect(screen.queryByTestId(testId)).toBeNull())
const baoXong = (cau: string) => expect(vi.mocked(toast.success)).toHaveBeenCalledWith(cau)

async function moEm() {
  await bam("em-501-chi-tiet")
  await screen.findByTestId("khung-ket-qua-cuoi")
}

/** Dòng lựa chọn vừa ghi, theo khuôn máy chủ trả. */
const daGhi = (question: string, kind: string) =>
  HttpResponse.json({
    id: 55,
    session_id: 3,
    profile_id: 131,
    question,
    kind,
    choice_id: null,
    based_on_run_id: 11,
    based_on_row_hash: "c".repeat(64),
    decided_by_user_id: 3,
    decided_by_username: "<tài khoản>",
    decided_by_full_name: "<người chọn>",
    decided_at: "2026-11-22T02:00:00Z",
    note: "<lý do>",
    supersedes_id: null,
    is_stale: false,
    stale_reasons: [],
  })

interface Cho {
  ten: string
  method: "post" | "put"
  url: string
  /** mở chỗ soạn và gõ */
  soan: () => Promise<void>
  /** nút gửi, ô đang gõ và chữ trong ô */
  gui: string
  o: string
  chu: string
  tra: () => Response
  /** điều phải thấy sau khi có kết quả */
  xong: () => Promise<void>
}

const CHO: Cho[] = [
  {
    ten: "huỷ lần xét",
    method: "post",
    url: `${RS}/3/cancel`,
    soan: async () => {
      await bam("nut-cancel")
      go("huy-ly-do", "<lý do>")
    },
    gui: "huy-xac-nhan",
    o: "huy-ly-do",
    chu: "<lý do>",
    tra: () => HttpResponse.json(sessionDaHuyGia()),
    xong: async () => {
      await dong("hop-huy-lan-xet")
      baoXong(CANCEL_DONE)
    },
  },
  {
    ten: "Quyết định cũ",
    method: "put",
    url: `${RS}/3/old-decision`,
    soan: async () => {
      await bam("nut-edit_old_decision")
      go("sua-qd-so", "1787")
    },
    gui: "qd-luu",
    o: "sua-qd-so",
    chu: "1787",
    tra: () => HttpResponse.json(sessionDanhSachGia()),
    xong: async () => {
      await dong("hop-quyet-dinh-cu")
      baoXong(OLD_DECISION_DONE)
    },
  },
  {
    ten: "dán danh sách",
    method: "post",
    url: `${RS}/3/members`,
    soan: async () => {
      server.use(http.post(`${RS}/3/members/preview`, () => HttpResponse.json(memberPreviewGia())))
      await bam("nut-edit_members")
      go("dan-ma", "000000000001\n000000000002")
      await bam("dan-xem-truoc-nut")
      await screen.findByTestId("dan-dong-2")
    },
    gui: "dan-xac-nhan",
    o: "dan-ma",
    chu: "000000000001\n000000000002",
    tra: () => HttpResponse.json(sessionDanhSachGia({ version: 3 })),
    xong: async () => {
      await dong("hop-dan-danh-sach")
      baoXong(ADD_DONE)
    },
  },
  {
    ten: "câu của Ban thư ký",
    method: "put",
    url: `${RS}/3/selections/131`,
    soan: async () => {
      await moEm()
      fireEvent.click(within(screen.getByTestId("cau-hoi-exclude")).getByLabelText("Loại khỏi lần này"))
      go("ly-do-exclude", "<lý do>")
    },
    gui: "ghi-exclude",
    o: "ly-do-exclude",
    chu: "<lý do>",
    tra: () => daGhi("exclude", "exclude_this_session"),
    xong: async () => {
      await waitFor(() => expect(screen.getByTestId("ly-do-exclude")).toHaveValue(""))
      expect(screen.getByTestId("ly-do-exclude")).toBeEnabled()
    },
  },
  {
    ten: "điều chỉnh của Admin",
    method: "put",
    url: `${RS}/3/adjustments/131`,
    soan: async () => {
      await moEm()
      await bam("loai-ra-mo")
      go("ly-do-dieu-chinh", "<lý do>")
    },
    gui: "xac-nhan-nut",
    o: "ly-do-dieu-chinh",
    chu: "<lý do>",
    tra: () => daGhi("admin", "admin_remove"),
    xong: () => dong("xac-nhan-dieu-chinh"),
  },
  {
    ten: "bỏ em",
    method: "post",
    url: `${RS}/3/members/501/remove`,
    soan: async () => {
      await moEm()
      await bam("bo-mo")
      go("bo-ly-do", "<lý do>")
    },
    gui: "bo-xac-nhan",
    o: "bo-ly-do",
    chu: "<lý do>",
    tra: () => HttpResponse.json(sessionDanhSachGia({ version: 3 })),
    xong: async () => {
      await dong("khung-ho-so")
      baoXong(REMOVE_DONE)
    },
  },
]

it.each(CHO)("$ten: lệnh chưa xong mà cả trang tải lại lỗi ⇒ trang được lại thì chữ còn, ô khoá, không đóng được; có kết quả mới mở", async (cho) => {
  const e3 = (tra: () => Response) => server.use(http.get(`${RS}/3`, tra))
  e3(() => HttpResponse.json(sessionDanhSachGia()))
  let nhan = 0
  let tra: (r: Response) => void = () => undefined
  server.use(
    http.get(`${RS}/3/members`, () => HttpResponse.json(memberPageGia())),
    http.get(`${RS}/3/members/501`, () =>
      HttpResponse.json(memberDetailGia({ row: E9_BANG_DIEM_CHO_CUOI, decision: decisionGia() })),
    ),
    (cho.method === "put" ? http.put : http.post)(cho.url, () => {
      nhan += 1
      return new Promise<Response>((xong) => (tra = xong))
    }),
  )
  renderApp(await resolveServerTree(ReviewSessionDetailPage({ params: Promise.resolve({ sessionId: "3" }) })))
  await screen.findByTestId("em-501-chi-tiet")
  await cho.soan()
  await bam(cho.gui)
  await waitFor(() => expect(nhan).toBe(1))

  e3(() => HttpResponse.json({ detail: "x" }, { status: 429 }))
  await bam("lan-xet-tai-lai")
  await screen.findByTestId("lan-xet-loi")
  e3(() => HttpResponse.json(sessionDanhSachGia()))
  await bam("lan-xet-tai-lai")
  const o = await screen.findByTestId(cho.o)
  await waitFor(() => expect(screen.queryByTestId("lan-xet-dang-tai-lai")).toBeNull())
  expect(o).toHaveValue(cho.chu)
  expect(o).toBeDisabled()
  expect(screen.getByTestId(cho.gui)).toBeDisabled()
  fireEvent.keyDown(document, { key: "Escape" })
  await new Promise((r) => setTimeout(r, 30))
  expect(screen.getByTestId(cho.o)).toHaveValue(cho.chu)

  await act(async () => tra(cho.tra()))
  await cho.xong()
  expect(nhan).toBe(1)
})
