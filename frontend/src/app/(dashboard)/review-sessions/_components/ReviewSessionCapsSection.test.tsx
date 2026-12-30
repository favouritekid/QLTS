/**
 * Thẻ "Số em theo Quyết định" và khối "Em đã bỏ khỏi danh sách", dựng qua ĐÚNG `[sessionId]/page.tsx`, máy chủ giả MSW.
 *
 * Biến thể phá: người không phải Admin vẫn gọi `GET caps`; thiếu trình độ cạnh tên ngành; `matches = null` bị coi là lệch; `version`
 * lấy từ trang thay vì từ bản `caps`; 409 làm mất chữ đã gõ; "Sửa dấu" hiện khi `can_correct_mark` sai.
 */
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { toast } from "sonner"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { MEMBER_STALE, MEMBER_STALE_FACT, NOT_WRITTEN, RELOAD_FAILED } from "@/lib/review-sessions/member-messages"
import {
  CAPS_BAD_MEMBER_HINT,
  CAPS_SAVE,
  CAPS_SAVED,
  PAPER_FROM_REMOVED,
  PAPER_TITLE,
} from "@/lib/review-sessions/outcome-messages"
import { mocCoMenu } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import {
  RS,
  capRowGia,
  capTotalsGia,
  capsGia,
  memberPageGia,
  removedMemberGia,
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

beforeEach(() => {
  mocCoMenu()
})
afterEach(() => server.resetHandlers())

chanRequestRo()

/** E3, M1, GET caps giả. `trang.loi` đặt `true` ⇒ E3 trả 429. */
function mayChu(session: Record<string, unknown> = sessionDanhSachGia(), ...chuoiCaps: Record<string, unknown>[]) {
  const dem = { caps: 0, loi: false }
  const chuoi = chuoiCaps.length ? chuoiCaps : [capsGia()]
  server.use(
    http.get(`${RS}/3`, () => (dem.loi ? HttpResponse.json({}, { status: 429 }) : HttpResponse.json(session))),
    http.post(`${RS}/3/members/search`, () => HttpResponse.json(memberPageGia())),
    http.get(`${RS}/3/members`, () => HttpResponse.json(memberPageGia())),
    http.get(`${RS}/3/caps`, () => {
      dem.caps += 1
      return HttpResponse.json(chuoi[Math.min(dem.caps, chuoi.length) - 1])
    }),
  )
  return dem
}

async function moTrang() {
  return renderApp(await resolveServerTree(ReviewSessionDetailPage({ params: Promise.resolve({ sessionId: "3" }) })))
}

/** Bắt thân của `PUT caps`; trả danh sách thân đã gửi. */
function batPut(traLoi: () => Response = () => HttpResponse.json(capsGia({ session_version: 3 }))): unknown[] {
  const than: unknown[] = []
  server.use(
    http.put(`${RS}/3/caps`, async ({ request }) => {
      than.push(await request.json())
      return traLoi()
    }),
  )
  return than
}

const go = (testId: string, value: string) => fireEvent.change(screen.getByTestId(testId), { target: { value } })

const STALE_409 = () =>
  HttpResponse.json({ detail: "<x>", error_code: "REVIEW_SESSION_STALE", reason_code: "review_session_stale" }, { status: 409 })

async function moBanSoan() {
  fireEvent.click(await screen.findByTestId("so-em-sua"))
  await screen.findByTestId("so-em-soan")
}

describe("thẻ số em — xem", () => {
  it("tên thẻ theo Quyết định cũ; ngành kèm trình độ; số trong danh sách; dòng tổng", async () => {
    mayChu()
    await moTrang()
    const dong = await screen.findByTestId("so-em-nganh-41")
    expect(screen.getByTestId("so-em")).toHaveTextContent("Số em theo Quyết định")
    expect(dong).toHaveTextContent("<mã> — <tên ngành> (Cao đẳng)")
    expect(dong).toHaveTextContent("đang có 2 em, đã bỏ 1 em")
    expect(screen.getByTestId("so-em-tong").textContent).toBe("Cộng 3 em, danh sách có 2 em, đã bỏ có lý do 1 em.")
    expect(screen.queryByTestId("so-em-lech-tong")).toBeNull()
  })

  it("chưa nhập khác 0; lệch đánh dấu bằng chữ; có em đưa nhầm; dòng ngành không còn hợp lệ", async () => {
    mayChu(
      sessionDanhSachGia(),
      capsGia({
        rows: [capRowGia({ max_admissions: null, differs: true }), capRowGia({ offering_academic_info_id: 42, max_admissions: 0 })],
        paper_only: [{ major_label: "<tên trên giấy>", max_admissions: 4, from_removed_major: true, offering_academic_info_id: null }],
        other_on_paper: { paper_total: 4, in_list: 1, removed_counted: 0, differs: true },
        totals: capTotalsGia({ removed_as_mistake: 2, matches: false }),
      }),
    )
    await moTrang()
    expect(await screen.findByTestId("so-em-nganh-41")).toHaveTextContent("Chưa nhập")
    expect(screen.getByTestId("so-em-lech-41")).toHaveTextContent("Lệch")
    expect(within(screen.getByTestId("so-em-nganh-42")).getAllByRole("cell")[1].textContent).toBe("0")
    expect(screen.getByTestId("so-em-nganh-khac")).toHaveTextContent(PAPER_FROM_REMOVED)
    expect(screen.getByTestId("so-em-lech-nganh-khac")).toHaveTextContent("Lệch")
    expect(screen.getByTestId("so-em-tong")).toHaveTextContent("và 2 em đưa nhầm, không tính.")
    expect(screen.getByTestId("so-em-lech-tong")).toBeInTheDocument()
  })

  it("không có Quyết định cũ: đổi tên thẻ, ẩn khối ngành khác, không so tổng", async () => {
    mayChu(
      sessionDanhSachGia({ old_decision: null }),
      capsGia({ has_old_decision: false, totals: capTotalsGia({ compared: false, matches: null }) }),
    )
    await moTrang()
    await screen.findByTestId("so-em-bang")
    expect(screen.getByTestId("so-em")).toHaveTextContent("Số tối đa từng ngành")
    expect(screen.queryByTestId("so-em-nganh-khac")).toBeNull()
    expect(screen.queryByTestId("so-em-lech-tong")).toBeNull()
  })

  it("người không phải Admin (can_view_runs sai) ⇒ không thẻ, không gọi GET caps", async () => {
    const dem = mayChu(sessionDanhSachGia({ can_view_runs: false, available_actions: [] }))
    await moTrang()
    await screen.findByTestId("chot-bang-nganh")
    expect(screen.queryByTestId("so-em")).toBeNull()
    expect(dem.caps).toBe(0)
  })

  it("nút Tải lại của trang tải lại cả thẻ này", async () => {
    mayChu(sessionDanhSachGia(), capsGia(), capsGia({ rows: [capRowGia({ max_admissions: 27 })] }))
    await moTrang()
    await screen.findByTestId("so-em-nganh-41")
    await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await waitFor(() => expect(within(screen.getByTestId("so-em-nganh-41")).getAllByRole("cell")[1]).toHaveTextContent("27"))
  })

  it("phản hồi caps không cho edit_caps ⇒ không nút sửa", async () => {
    mayChu(sessionDanhSachGia(), capsGia({ available_actions: ["edit_members"] }))
    await moTrang()
    await screen.findByTestId("so-em-bang")
    expect(screen.queryByTestId("so-em-sua")).toBeNull()
  })
})

describe("thẻ số em — soạn", () => {
  it("thân gửi đúng từng khoá, version của bản caps (không phải của trang)", async () => {
    mayChu(sessionDanhSachGia({ version: 2 }), capsGia({ session_version: 7 }))
    const than = batPut()
    await moTrang()
    await moBanSoan()
    go("so-em-o-41", "5")
    go("so-em-them-nganh", "57")
    go("so-em-o-57", "0")
    fireEvent.click(screen.getByTestId("so-em-them-dong"))
    go("so-em-ten-0", "  Ngành trên giấy ")
    go("so-em-so-0", "2")
    fireEvent.click(screen.getByTestId("so-em-luu"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({
      version: 7,
      caps: [
        { offering_academic_info_id: 41, max_admissions: 5 },
        { offering_academic_info_id: 57, max_admissions: 0 },
      ],
      paper_only: [{ major_label: "Ngành trên giấy", max_admissions: 2, offering_academic_info_id: null }],
    })
    await waitFor(() => expect(screen.queryByTestId("so-em-soan")).toBeNull())
  })

  it("chữ không phải số ⇒ báo ngay dưới ô, khoá Lưu", async () => {
    mayChu()
    await moTrang()
    await moBanSoan()
    go("so-em-o-41", "ba")
    expect(screen.getByTestId("so-em-o-loi-41")).toBeInTheDocument()
    expect(screen.getByTestId("so-em-luu")).toBeDisabled()
  })

  it("409: hiện câu, giữ chữ, ngành người khác vừa thêm hiện ra; chỉ nút đè mới gửi version mới", async () => {
    const moi = capsGia({ session_version: 3, rows: [capRowGia(), capRowGia({ offering_academic_info_id: 60, max_admissions: 7 })] })
    mayChu(sessionDanhSachGia(), capsGia(), moi)
    const than = batPut(() =>
      HttpResponse.json({ error_code: "REVIEW_SESSION_STALE", reason_code: "review_session_stale", detail: "<câu>" }, { status: 409 }),
    )
    await moTrang()
    await moBanSoan()
    go("so-em-o-41", "5")
    fireEvent.click(screen.getByTestId("so-em-luu"))
    expect(await screen.findByTestId("so-em-loi")).toHaveTextContent(MEMBER_STALE)
    expect(await screen.findByTestId("so-em-o-60")).toHaveValue("7")
    expect(screen.getByTestId("so-em-o-41")).toHaveValue("5")
    expect(than).toHaveLength(1)
    await waitFor(() => expect(screen.getByTestId("so-em-luu-de")).toBeEnabled())
    fireEvent.click(screen.getByTestId("so-em-luu-de"))
    await waitFor(() => expect(than).toHaveLength(2))
    expect(than[1]).toEqual({
      version: 3,
      caps: [
        { offering_academic_info_id: 41, max_admissions: 5 },
        { offering_academic_info_id: 60, max_admissions: 7 },
      ],
      paper_only: [],
    })
  })

  it("409 lần xét không còn nháp ⇒ đóng bản soạn, báo câu của máy chủ", async () => {
    mayChu()
    batPut(() =>
      HttpResponse.json(
        { error_code: "REVIEW_SESSION_NOT_DRAFT", reason_code: "review_session_not_draft", detail: "<không còn nháp>" },
        { status: 409 },
      ),
    )
    await moTrang()
    await moBanSoan()
    go("so-em-o-41", "5")
    fireEvent.click(screen.getByTestId("so-em-luu"))
    await waitFor(() => expect(screen.queryByTestId("so-em-soan")).toBeNull())
    expect(toast.error).toHaveBeenCalledWith("<không còn nháp>")
  })

  it("trang tải lại lỗi rồi được ⇒ chữ đã gõ còn nguyên", async () => {
    const dem = mayChu()
    await moTrang()
    await moBanSoan()
    go("so-em-o-41", "5")
    dem.loi = true
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await screen.findByTestId("lan-xet-loi")
    dem.loi = false
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    expect(await screen.findByTestId("so-em-o-41")).toHaveValue("5")
  })
})

describe("em đã bỏ khỏi danh sách", () => {
  it("không em nào ⇒ ẩn khối", async () => {
    mayChu(sessionDanhSachGia(), capsGia({ removed_members: [] }))
    await moTrang()
    await screen.findByTestId("so-em-bang")
    expect(screen.queryByTestId("em-da-bo")).toBeNull()
  })

  it("nhãn đưa nhầm; nút Sửa dấu chỉ khi can_correct_mark", async () => {
    mayChu(
      sessionDanhSachGia(),
      capsGia({
        removed_members: [
          removedMemberGia(),
          removedMemberGia({ member_id: 503, profile_id: 133, removed_as_mistake: true, can_correct_mark: false }),
        ],
      }),
    )
    await moTrang()
    await screen.findByTestId("em-da-bo")
    expect(screen.getByTestId("em-da-bo-502")).toHaveTextContent("<lý do>")
    expect(screen.getByTestId("sua-dau-502")).toBeInTheDocument()
    expect(screen.queryByTestId("sua-dau-503")).toBeNull()
    expect(screen.getByTestId("em-da-bo-nham-503")).toHaveTextContent("Đưa nhầm")
    expect(screen.queryByTestId("em-da-bo-nham-502")).toBeNull()
  })

  it("chọn đúng dấu đang có ⇒ khoá; thân gửi đúng từng khoá", async () => {
    mayChu()
    const than: unknown[] = []
    server.use(
      http.post(`${RS}/3/members/502/removal-mark`, async ({ request }) => {
        than.push(await request.json())
        return HttpResponse.json(sessionDanhSachGia({ version: 3 }))
      }),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("sua-dau-502"))
    go("dau-ly-do", " nhập trùng ")
    expect(screen.getByTestId("dau-xac-nhan")).toBeDisabled()
    fireEvent.click(screen.getByTestId("dau-nham"))
    fireEvent.click(screen.getByTestId("dau-xac-nhan"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({ version: 2, as_mistake: true, reason: "nhập trùng" })
  })
})

describe("hộp đang soạn khi trang tải lại; câu ở hộp Quyết định cũ", () => {
  it("lý do sửa dấu đang gõ còn nguyên sau khi trang tải lại lỗi rồi được", async () => {
    const dem = mayChu()
    await moTrang()
    fireEvent.click(await screen.findByTestId("sua-dau-502"))
    go("dau-ly-do", "<đang gõ>")
    dem.loi = true
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await screen.findByTestId("lan-xet-loi")
    dem.loi = false
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    expect(await screen.findByTestId("dau-ly-do")).toHaveValue("<đang gõ>")
  })

  it("hộp Sửa Quyết định cũ nhắc phải đề xuất lại", async () => {
    mayChu()
    await moTrang()
    fireEvent.click(await screen.findByTestId("nut-edit_old_decision"))
    expect(await screen.findByTestId("hop-quyet-dinh-cu")).toHaveTextContent(
      "Nếu Ban thư ký đã đề xuất khoá thì sửa xong phải đề xuất lại.",
    )
  })
})

describe("mốc và câu lỗi ở thẻ số em", () => {

  async function taiLai(dem: { caps: number }) {
    const truoc = dem.caps
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await waitFor(() => expect(dem.caps).toBeGreaterThan(truoc))
    await waitFor(() => expect(screen.queryByTestId("lan-xet-dang-tai-lai")).toBeNull())
    await new Promise((r) => setTimeout(r, 30))
  }

  it("sửa dấu: lần xét đổi giữa chừng ⇒ khoá tới khi xem lại, rồi gửi version mới", async () => {
    const dem = mayChu(sessionDanhSachGia(), capsGia(), capsGia({ session_version: 3 }))
    const than: unknown[] = []
    server.use(
      http.post(`${RS}/3/members/502/removal-mark`, async ({ request }) => {
        than.push(await request.json())
        return HttpResponse.json(capsGia({ session_version: 4 }))
      }),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("sua-dau-502"))
    fireEvent.click(screen.getByTestId("dau-nham"))
    go("dau-ly-do", "<lý do>")
    await taiLai(dem)
    expect(screen.getByTestId("doi-dau")).toBeInTheDocument()
    expect(screen.getByTestId("dau-xac-nhan")).toBeDisabled()
    expect(screen.getByTestId("dau-ly-do")).toHaveValue("<lý do>")
    fireEvent.click(screen.getByTestId("doi-dau-da-xem"))
    fireEvent.click(screen.getByTestId("dau-xac-nhan"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({ version: 3, as_mistake: true, reason: "<lý do>" })
  })

  it("sửa dấu bị 409 rồi em ấy được đưa lại vào danh sách ⇒ hộp đóng, câu từ chối còn ngoài hộp tới khi bấm Đóng", async () => {
    mayChu(sessionDanhSachGia(), capsGia(), capsGia({ session_version: 3, removed_members: [] }))
    server.use(http.post(`${RS}/3/members/502/removal-mark`, STALE_409))
    await moTrang()
    fireEvent.click(await screen.findByTestId("sua-dau-502"))
    fireEvent.click(screen.getByTestId("dau-nham"))
    go("dau-ly-do", "<lý do>")
    fireEvent.click(screen.getByTestId("dau-xac-nhan"))
    const nut = await screen.findByTestId("dau-loi-dong")
    expect(screen.queryByTestId("dau-ly-do")).toBeNull()
    expect(screen.queryByTestId("em-da-bo")).toBeNull()
    expect(screen.getByTestId("dau-loi")).toHaveTextContent(`${NOT_WRITTEN} ${MEMBER_STALE_FACT}`)
    fireEvent.click(nut)
    expect(screen.queryByTestId("dau-loi")).toBeNull()
  })

  it("đang soạn lý do sửa dấu mà em ấy được đưa lại vào danh sách ⇒ nói vì sao hộp đóng", async () => {
    const con = removedMemberGia({ member_id: 503, profile_id: 133 })
    const dem = mayChu(
      sessionDanhSachGia(),
      capsGia({ removed_members: [removedMemberGia(), con] }),
      capsGia({ session_version: 3, removed_members: [con] }),
    )
    await moTrang()
    fireEvent.click(await screen.findByTestId("sua-dau-502"))
    go("dau-ly-do", "<lý do>")
    await taiLai(dem)
    expect(screen.queryByTestId("dau-ly-do")).toBeNull()
    expect(screen.getByTestId("em-da-bo-503")).toBeInTheDocument()
    expect(screen.getByTestId("dau-loi")).toHaveTextContent(`${NOT_WRITTEN} ${MEMBER_STALE_FACT}`)
  })

  it("lưu số em bị 409 rồi thẻ tải lại hỏng ⇒ câu 409 còn, không nói đã tải; tải được mới nói", async () => {
    mayChu()
    batPut(() => {
      server.use(http.get(`${RS}/3/caps`, () => HttpResponse.json({ detail: "x" }, { status: 429 })))
      return STALE_409()
    })
    await moTrang()
    fireEvent.click(await screen.findByTestId("so-em-sua"))
    go("so-em-o-41", "5")
    fireEvent.click(screen.getByTestId("so-em-luu"))
    await screen.findByTestId("so-em-tai-loi")
    const loi = screen.getByTestId("so-em-loi")
    expect(loi).toHaveTextContent(`${MEMBER_STALE_FACT} ${RELOAD_FAILED}`)
    expect(loi).not.toHaveTextContent("Đã tải")
    server.use(http.get(`${RS}/3/caps`, () => HttpResponse.json(capsGia({ session_version: 3 }))))
    fireEvent.click(screen.getByTestId("so-em-tai-lai"))
    await waitFor(() => expect(screen.getByTestId("so-em-loi")).toHaveTextContent(MEMBER_STALE))
    expect(screen.getByTestId("so-em-o-41")).toHaveValue("5")
  })

  it("lưu số em bị 409 mà máy chủ thôi cho sửa ⇒ câu từ chối không bảo bấm lại", async () => {
    mayChu()
    batPut(() => {
      server.use(http.get(`${RS}/3/caps`, () => HttpResponse.json(capsGia({ session_version: 3, available_actions: [] }))))
      return STALE_409()
    })
    await moTrang()
    fireEvent.click(await screen.findByTestId("so-em-sua"))
    go("so-em-o-41", "5")
    fireEvent.click(screen.getByTestId("so-em-luu"))
    await screen.findByTestId("so-em-khong-sua-duoc")
    expect(screen.getByTestId("so-em-loi")).toHaveTextContent(`${NOT_WRITTEN} ${MEMBER_STALE_FACT}`)
  })

  it.each([
    [
      "đã lưu số",
      [{ major_label: "<tên do máy chủ ghi>", max_admissions: 3, from_removed_major: true, offering_academic_info_id: 41 }],
      "<tên do máy chủ ghi>",
    ],
    ["chưa từng lưu", [], "<mã> — <tên ngành> (Cao đẳng)"],
  ])("ngành bị xoá khỏi danh mục khi đang soạn (%s) ⇒ số vừa gõ còn trên màn và đi vào thân gửi", async (_ten, paper_only, ten) => {
    const dem = mayChu(sessionDanhSachGia(), capsGia(), capsGia({ rows: [], other_majors: [], paper_only }))
    const than = batPut()
    await moTrang()
    fireEvent.click(await screen.findByTestId("so-em-sua"))
    go("so-em-o-41", "7")
    await taiLai(dem)
    expect(screen.queryByTestId("so-em-o-41")).toBeNull()
    expect(screen.getByTestId("so-em-ten-0")).toHaveValue(ten)
    expect(screen.getByTestId("so-em-so-0")).toHaveValue("7")
    expect(screen.getByTestId("so-em-ten-dong-0")).toHaveTextContent(PAPER_FROM_REMOVED)
    fireEvent.click(screen.getByTestId("so-em-luu"))
    await waitFor(() => expect(than).toHaveLength(1))
    expect(than[0]).toEqual({
      version: 2,
      caps: [],
      paper_only: [{ major_label: ten, max_admissions: 7, offering_academic_info_id: 41 }],
    })
  })
})

describe("ngành rời danh mục đúng lúc bấm Lưu", () => {
  const BAD_MEMBER = () =>
    HttpResponse.json(
      { detail: "<ngành không hợp lệ>", error_code: "VALIDATION_ERROR", reason_code: "review_cap_bad_member" },
      { status: 400 },
    )

  it("máy chủ từ chối ⇒ câu lỗi chỉ chỗ số đã chuyển tới, không dặn nhập lại; bấm Lưu lần nữa thì chỉ gửi MỘT số cho ngành ấy", async () => {
    const ten = "<tên do máy chủ ghi>"
    const paper_only = [{ major_label: ten, max_admissions: 3, from_removed_major: true, offering_academic_info_id: 41 }]
    mayChu(sessionDanhSachGia(), capsGia(), capsGia({ rows: [], other_majors: [], paper_only }))
    let lan = 0
    const than = batPut(() => {
      lan += 1
      return lan === 1 ? BAD_MEMBER() : HttpResponse.json(capsGia({ session_version: 3 }))
    })
    await moTrang()
    await moBanSoan()
    go("so-em-o-41", "7")
    fireEvent.click(screen.getByTestId("so-em-luu"))
    expect(await screen.findByTestId("so-em-loi")).toHaveTextContent(`<ngành không hợp lệ> ${CAPS_BAD_MEMBER_HINT}`)
    expect(await screen.findByTestId("so-em-so-0")).toHaveValue("7")
    // Câu ấy gọi đúng tên phần và nút đang có trên màn.
    expect(within(screen.getByTestId("so-em-soan")).getByRole("heading", { name: PAPER_TITLE })).toBeInTheDocument()
    expect(screen.getByTestId("so-em-luu")).toHaveTextContent(CAPS_SAVE)
    await waitFor(() => expect(screen.getByTestId("so-em-luu")).toBeEnabled())
    fireEvent.click(screen.getByTestId("so-em-luu"))
    await waitFor(() => expect(than).toHaveLength(2))
    expect(than[1]).toEqual({
      version: 2,
      caps: [],
      paper_only: [{ major_label: ten, max_admissions: 7, offering_academic_info_id: 41 }],
    })
  })

  it("máy chủ từ chối vì lý do khác ⇒ không kèm câu chỉ chỗ ấy", async () => {
    mayChu()
    batPut(() =>
      HttpResponse.json({ detail: "<trùng>", error_code: "VALIDATION_ERROR", reason_code: "review_cap_duplicate" }, { status: 400 }),
    )
    await moTrang()
    await moBanSoan()
    go("so-em-o-41", "7")
    fireEvent.click(screen.getByTestId("so-em-luu"))
    expect((await screen.findByTestId("so-em-loi")).textContent).toBe("<trùng>")
  })
})

describe("lệnh ghi đang gửi mà trang hoặc thẻ tải lại", () => {
  /** Máy chủ giả giữ câu trả lời của một lệnh ghi tới khi gọi `tra`. */
  function treo(ghi: typeof http.put, url: string) {
    const giu: { tra: (r: Response) => void } = { tra: () => undefined }
    server.use(ghi(url, () => new Promise<Response>((xong) => (giu.tra = xong))))
    return (r: Response) => act(async () => giu.tra(r))
  }
  const bam = async (testId: string) => {
    await waitFor(() => expect(screen.getByTestId(testId)).toBeEnabled())
    fireEvent.click(screen.getByTestId(testId))
  }

  it("lưu số em chưa xong mà thẻ tải lại hỏng ⇒ chưa bỏ được bản soạn; tải được thì ô gõ vẫn khoá; lưu xong mới đóng", async () => {
    // Bỏ được bản soạn lúc này là mở được bản soạn mới, rồi câu trả lời của lệnh cũ về đóng mất nó.
    mayChu()
    const tra = treo(http.put, `${RS}/3/caps`)
    await moTrang()
    await moBanSoan()
    go("so-em-o-41", "5")
    await bam("so-em-luu")
    server.use(http.get(`${RS}/3/caps`, () => HttpResponse.json({ detail: "x" }, { status: 429 })))
    await bam("lan-xet-tai-lai")
    await screen.findByTestId("so-em-tai-loi")
    expect(screen.getByTestId("so-em-bo")).toBeDisabled()

    server.use(http.get(`${RS}/3/caps`, () => HttpResponse.json(capsGia())))
    await bam("so-em-tai-lai")
    const o = await screen.findByTestId("so-em-o-41")
    expect(o).toHaveValue("5")
    expect(o).toBeDisabled()
    expect(screen.getByTestId("so-em-bo")).toBeDisabled()
    expect(screen.getByTestId("so-em-luu")).toBeDisabled()

    await tra(HttpResponse.json(capsGia({ session_version: 3 })))
    await waitFor(() => expect(screen.queryByTestId("so-em-soan")).toBeNull())
    expect(toast.success).toHaveBeenCalledWith(CAPS_SAVED)
  })

  it("lưu số em chưa xong mà cả trang tải lại lỗi ⇒ trang được lại thì mọi nút ghi khoá; bị từ chối thì bản soạn và câu ấy còn", async () => {
    const dem = mayChu()
    const tra = treo(http.put, `${RS}/3/caps`)
    await moTrang()
    await moBanSoan()
    go("so-em-o-41", "5")
    await bam("so-em-luu")
    dem.loi = true
    await bam("lan-xet-tai-lai")
    await screen.findByTestId("lan-xet-loi")
    dem.loi = false
    await bam("lan-xet-tai-lai")
    expect(await screen.findByTestId("so-em-o-41")).toBeDisabled()
    await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled()) // trang đã đọc xong, chỉ còn lệnh ghi
    for (const nut of ["nut-cancel", "nut-edit_floors", "nut-edit_members", "nut-edit_old_decision", "nut-run_evaluate"]) {
      expect(screen.getByTestId(nut), nut).toBeDisabled()
    }

    await tra(STALE_409())
    await waitFor(() => expect(screen.getByTestId("so-em-loi")).toHaveTextContent(MEMBER_STALE))
    expect(screen.getByTestId("so-em-o-41")).toHaveValue("5")
    await waitFor(() => expect(screen.getByTestId("nut-cancel")).toBeEnabled())
  })

  it("sửa dấu chưa xong mà cả trang tải lại lỗi ⇒ trang được lại thì không đóng hộp hay gửi lần hai được; bị từ chối thì câu ấy hiện", async () => {
    const dem = mayChu()
    const tra = treo(http.post, `${RS}/3/members/502/removal-mark`)
    await moTrang()
    fireEvent.click(await screen.findByTestId("sua-dau-502"))
    fireEvent.click(screen.getByTestId("dau-nham"))
    go("dau-ly-do", "<lý do>")
    fireEvent.click(screen.getByTestId("dau-xac-nhan"))
    dem.loi = true
    await bam("lan-xet-tai-lai")
    await screen.findByTestId("lan-xet-loi")
    dem.loi = false
    await bam("lan-xet-tai-lai")
    expect(await screen.findByTestId("dau-ly-do")).toBeDisabled()
    await waitFor(() => expect(screen.queryByTestId("lan-xet-dang-tai-lai")).toBeNull())
    expect(screen.getByTestId("dau-xac-nhan")).toBeDisabled()
    // nút ở góc hộp và nút ở chân hộp
    for (const nut of within(screen.getByTestId("hop-sua-dau")).getAllByRole("button", { name: "Đóng" })) fireEvent.click(nut)
    expect(screen.getByTestId("hop-sua-dau")).toBeInTheDocument()

    await tra(STALE_409())
    await waitFor(() => expect(screen.getByTestId("dau-loi")).toHaveTextContent(MEMBER_STALE))
    expect(screen.getByTestId("dau-ly-do")).toHaveValue("<lý do>")
  })

  it.each([
    ["lưu số em", "so-em-loi"],
    ["sửa dấu", "dau-loi"],
  ])("%s chưa xong mà người dùng thôi được xem số em ⇒ thẻ đóng, bị từ chối thì câu ấy vẫn hiện tới khi bấm Đóng", async (viec, loi) => {
    mayChu()
    const laLuu = viec === "lưu số em"
    const tra = laLuu ? treo(http.put, `${RS}/3/caps`) : treo(http.post, `${RS}/3/members/502/removal-mark`)
    await moTrang()
    if (laLuu) {
      await moBanSoan()
      go("so-em-o-41", "5")
      await bam("so-em-luu")
    } else {
      fireEvent.click(await screen.findByTestId("sua-dau-502"))
      fireEvent.click(screen.getByTestId("dau-nham"))
      go("dau-ly-do", "<lý do>")
      fireEvent.click(screen.getByTestId("dau-xac-nhan"))
    }
    server.use(http.get(`${RS}/3`, () => HttpResponse.json(sessionDanhSachGia({ can_view_runs: false, available_actions: [] }))))
    await bam("lan-xet-tai-lai")
    await waitFor(() => expect(screen.queryByTestId("so-em")).toBeNull())

    await tra(STALE_409())
    expect(await screen.findByTestId(loi)).toHaveTextContent(`${NOT_WRITTEN} ${MEMBER_STALE_FACT}`)
    fireEvent.click(screen.getByTestId(`${loi}-dong`))
    expect(screen.queryByTestId(loi)).toBeNull()
  })

  it("lượt kiểm hồ sơ đang gửi ⇒ vẫn gõ và bỏ bản soạn được, chỉ khoá nút lưu", async () => {
    mayChu()
    const tra = treo(http.post, `${RS}/3/runs`)
    await moTrang()
    await moBanSoan()
    await bam("nut-run_evaluate")
    await waitFor(() => expect(screen.getByTestId("so-em-luu")).toBeDisabled())
    expect(screen.getByTestId("so-em-o-41")).toBeEnabled()
    expect(screen.getByTestId("so-em-bo")).toBeEnabled()
    await tra(HttpResponse.json({ detail: "x" }, { status: 429 }))
    await waitFor(() => expect(screen.getByTestId("so-em-luu")).toBeEnabled())
  })
})
