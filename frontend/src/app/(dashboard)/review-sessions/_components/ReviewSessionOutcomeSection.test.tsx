/**
 * Thẻ "Chốt lần xét", dựng qua ĐÚNG `[sessionId]/page.tsx`, máy chủ giả MSW.
 *
 * Biến thể phá: cảnh báo mang nhãn "Phải xong"; mất `note` của em ngoài danh sách; thiếu trình độ cạnh tên ngành.
 */
import { fireEvent, screen, waitFor, within } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { BLOCKERS_EMPTY, RUN_UNUSABLE, RUN_UNUSABLE_FACT, memberTotalText } from "@/lib/review-sessions/outcome-messages"
import { mocCoMenu } from "@/test/navigation-test-helpers"
import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import {
  RS,
  blockerGia,
  memberPageGia,
  outcomeGia,
  outcomeMajorGia,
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

beforeEach(() => {
  mocCoMenu()
})
afterEach(() => server.resetHandlers())

chanRequestRo()

const BAN_THU_KY = { can_view_runs: false, available_actions: [] as string[] }

/** Người xem là Ban thư ký: không thẻ số em, không lượt kiểm. */
async function moTrang(outcome: Record<string, unknown>, status = 200, nguoiXem: Record<string, unknown> = BAN_THU_KY) {
  server.use(
    http.get(`${RS}/3`, () => HttpResponse.json(sessionDanhSachGia(nguoiXem))),
    http.post(`${RS}/3/members/search`, () => HttpResponse.json(memberPageGia())),
    http.get(`${RS}/3/members`, () => HttpResponse.json(memberPageGia())),
    http.get(`${RS}/3/outcome`, () => HttpResponse.json(outcome, { status })),
  )
  return renderApp(await resolveServerTree(ReviewSessionDetailPage({ params: Promise.resolve({ sessionId: "3" }) })))
}

describe("thẻ chốt lần xét", () => {
  it("số em, bảng theo ngành kèm trình độ, lý do chưa đề xuất được; không nút đề xuất / khoá", async () => {
    await moTrang(outcomeGia())
    expect((await screen.findByTestId("chot-so-em")).textContent).toBe("Trúng 1, loại 0, chưa có kết quả 1, trên tổng 2 em.")
    const dong = screen.getByTestId("chot-nganh-41")
    expect(dong).toHaveTextContent("<mã> — <tên ngành> (Cao đẳng)")
    expect(within(dong).getAllByRole("cell").slice(1).map((c) => c.textContent)).toEqual(["1", "0", "1", "3", "30", "10", "20"])
    expect(screen.getByTestId("chot-ly-do-chua-de-xuat")).toHaveTextContent("Phần mềm chưa mở bước đề xuất và khoá lần xét.")
    expect(within(screen.getByTestId("chot")).queryByRole("button", { name: /Đề xuất|Khoá|Mở khoá/ })).toBeNull()
    expect(screen.queryByTestId("chot-vuot-tran")).toBeNull()
  })

  it.each([
    ["Ban thư ký ⇒ chỉ nêu sự thật", BAN_THU_KY, RUN_UNUSABLE_FACT],
    ["người chạy kiểm được ⇒ bảo kiểm hồ sơ", { can_view_runs: false, available_actions: ["run_evaluate"] }, RUN_UNUSABLE],
  ])("lượt kiểm chưa dùng được, %s; không ghi số trúng, loại", async (_ten, nguoiXem, cau) => {
    await moTrang(outcomeGia({ run_usable: false, admitted: 0, excluded: 0, undecided: 2 }), 200, nguoiXem)
    const so = await screen.findByTestId("chot-so-em")
    await waitFor(() => expect(so.textContent).toBe(`${cau} ${memberTotalText(2)}`))
  })

  it("chỉ tiêu chưa cấu hình, lệch số tối đa, còn chỗ bằng điểm, ngành khác trên giấy, nhóm vượt trần", async () => {
    await moTrang(
      outcomeGia({
        majors: [outcomeMajorGia({ annual_admission_quota: null, seats_left: null, cap_differs: true, tie_seats_left: 2 })],
        other_on_paper: { paper_total: 5, in_list: 1, removed_counted: 0, differs: false },
        groups: [{ group_id: 5, code: "N1", name: "<nhóm>", ceiling: 100, used: 99, held: 4, admitted: 3, would_exceed: true }],
      }),
    )
    const dong = await screen.findByTestId("chot-nganh-41")
    expect(dong).toHaveTextContent("Chưa cấu hình")
    expect(dong).toHaveTextContent("Lệch")
    expect(dong).toHaveTextContent("Nhóm bằng điểm còn trống 2 chỗ")
    expect(screen.getByTestId("chot-nganh-khac")).toHaveTextContent("Ngành khác trên giấy")
    expect(screen.getByTestId("chot-vuot-tran").textContent).toBe(
      "Nhóm <nhóm>: trần 100, đã dùng 99 (gồm 4 chỗ đang giữ), lần này trúng 3.",
    )
  })

  it.each([
    ["chưa nhập dòng nào ⇒ 'Chưa nhập'", null, false, "Chưa nhập"],
    ["đã nhập rõ số 0 ⇒ 0", 0, false, "0"],
    ["đã nhập 0 mà lệch ⇒ 0, lệch", 0, true, "0Lệch"],
    ["chưa nhập mà lệch", null, true, "Chưa nhậpLệch"],
  ])("ngành khác trên giấy: %s", async (_ten, paper_total, differs, chu) => {
    await moTrang(outcomeGia({ other_on_paper: { paper_total, in_list: 1, removed_counted: 0, differs } }))
    const dong = await screen.findByTestId("chot-nganh-khac")
    expect(within(dong).getAllByRole("cell")[4].textContent).toBe(chu)
  })

  it("nút Tải lại của trang tải lại thẻ này và bảng danh sách", async () => {
    await moTrang(outcomeGia())
    await screen.findByTestId("chot-so-em")
    let danhSach = 0
    server.use(
      http.get(`${RS}/3/outcome`, () => HttpResponse.json(outcomeGia({ admitted: 2, undecided: 0 }))),
      http.get(`${RS}/3/members`, () => {
        danhSach += 1
        return HttpResponse.json(memberPageGia())
      }),
    )
    await waitFor(() => expect(screen.getByTestId("lan-xet-tai-lai")).toBeEnabled())
    fireEvent.click(screen.getByTestId("lan-xet-tai-lai"))
    await waitFor(() => expect(screen.getByTestId("chot-so-em")).toHaveTextContent("Trúng 2, loại 0, chưa có kết quả 0"))
    expect(danhSach).toBe(1)
  })

  it("điều vướng gộp theo người xử lý; cảnh báo không mang nhãn phải xong; liên kết hồ sơ kèm ghi chú", async () => {
    await moTrang(
      outcomeGia({
        blockers: [
          blockerGia({ profiles: [{ profile_id: 131, profile_code: "HS-2026-00131", note: "<ghi chú>" }] }),
          blockerGia({
            code: "<cảnh báo>",
            blocks_proposal: false,
            blocks_lock: false,
            text: "<câu cảnh báo>",
            owner_group: "admin",
            owner_group_label: "Admin",
            profiles: [],
          }),
        ],
      }),
    )
    const nhom = await screen.findAllByTestId("chot-nhom-viec")
    expect(nhom.map((n) => within(n).getByRole("heading").textContent)).toEqual(["Ban thư ký", "Admin"])
    expect(screen.getAllByTestId("dieu-vuong-muc").map((n) => n.textContent)).toEqual(["Phải xong trước khi khoá", "Cảnh báo"])
    const lienKet = within(nhom[0]).getByRole("link", { name: "HS-2026-00131" })
    expect(lienKet).toHaveAttribute("href", "/admissions/131")
    expect(lienKet).toHaveAttribute("target", "_blank")
    expect(lienKet).toHaveAttribute("rel", "noopener noreferrer")
    expect(nhom[0]).toHaveTextContent("(<ghi chú>)")
    expect(nhom[0]).toHaveTextContent('Bước tiếp theo: Trả lời câu còn thiếu')
  })

  it("hơn 10 em ⇒ hiện 10 em đầu và nút xem thêm", async () => {
    const profiles = Array.from({ length: 13 }, (_, i) => ({ profile_id: i + 1, profile_code: `HS-${i + 1}`, note: null }))
    await moTrang(outcomeGia({ blockers: [blockerGia({ profiles })] }))
    const nhom = await screen.findByTestId("chot-nhom-viec")
    expect(within(nhom).getAllByRole("link")).toHaveLength(10)
    fireEvent.click(screen.getByTestId("dieu-vuong-xem-them"))
    expect(within(nhom).getAllByRole("link")).toHaveLength(13)
  })

  it("không điều nào vướng", async () => {
    await moTrang(outcomeGia({ blockers: [], propose_blocked_text: null }))
    expect(await screen.findByText(BLOCKERS_EMPTY)).toBeInTheDocument()
    expect(screen.queryByTestId("chot-ly-do-chua-de-xuat")).toBeNull()
  })

  it("tải lỗi ⇒ hiện lỗi, không vẽ số", async () => {
    await moTrang({ error_code: "REVIEW_CONFIG_UNAVAILABLE", detail: "<câu máy chủ>" }, 409)
    expect(await screen.findByTestId("chot-tai-loi")).toHaveTextContent("<câu máy chủ>")
    expect(screen.queryByTestId("chot-so-em")).toBeNull()
  })

  it("lần xét đã huỷ ⇒ không thẻ, không gọi GET outcome", async () => {
    let goi = 0
    server.use(
      http.get(`${RS}/3`, () =>
        HttpResponse.json(sessionDanhSachGia({ ...sessionDaHuyGia(), scope_kind: "list", member_count: 2, latest_run: null })),
      ),
      http.post(`${RS}/3/members/search`, () => HttpResponse.json(memberPageGia())),
      http.get(`${RS}/3/members`, () => HttpResponse.json(memberPageGia())),
      http.get(`${RS}/3/outcome`, () => {
        goi += 1
        return HttpResponse.json(outcomeGia())
      }),
    )
    renderApp(await resolveServerTree(ReviewSessionDetailPage({ params: Promise.resolve({ sessionId: "3" }) })))
    await screen.findByTestId("bang-da-huy")
    expect(screen.queryByTestId("chot")).toBeNull()
    expect(goi).toBe(0)
  })
})
