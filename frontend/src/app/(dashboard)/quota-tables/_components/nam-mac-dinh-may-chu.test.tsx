/**
 * Lượt L2 (kế hoạch bản 4 §2.12 — Q-L1b-3 ĐÃ QUYẾT: có) — tệp **Q**: trang "Bảng chỉ tiêu năm" mở mặc định đúng năm MÁY CHỦ
 * đang xét. Hook THẬT `useQuotaTableAccess` + `useQuotaTable` + MSW; đồng hồ giả CHỈ cho `Date` (năm trình duyệt).
 *
 * Ca: F-L2-22a, 22b, 22c, 22d + bảng hàm thuần `chooseInitialYear` (một chỗ quyết).
 * Đo production 06-12: `quota-table-access` trả `{"academic_year":2026}` cho Admin; 404 cho Quản lý / Kế toán / Cán bộ.
 * Dữ liệu giả.
 */
import { screen, waitFor } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { renderWithClient } from "@/components/document-review/test-helpers"
import { chooseInitialYear, yearWindow } from "@/lib/quota-tables/initial-year"
import { server } from "@/test/mocks/server"
import { API, choNhip, datNguoiTrongKho, mocNamBangChiTieu, nguoiThu } from "@/test/navigation-test-helpers"
import { chanRequestRo } from "@/test/review-sessions-msw"

import { QuotaTablesClient } from "./QuotaTablesClient"

chanRequestRo()

/** Ghi lại năm của MỌI request dữ liệu `GET …/quota-tables/<năm>` theo thứ tự; trả "năm chưa có bảng" (thân 404 mã riêng). */
function ghiNamDuLieu(): number[] {
  const nam: number[] = []
  server.use(
    http.get(`${API}/api/admission-config/quota-tables/:year`, ({ params }) => {
      nam.push(Number(params.year))
      return HttpResponse.json(
        {
          detail: "Năm chưa có bảng chỉ tiêu.",
          reason_code: "quota_table_not_found",
          available_actions: [],
          quota_fingerprint: "a".repeat(64),
          academic_infos: [],
        },
        { status: 404 },
      )
    }),
  )
  return nam
}

const oNam = () => screen.getByRole("combobox")

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] })
  vi.setSystemTime(new Date("2026-12-15T03:00:00Z"))
  datNguoiTrongKho(nguoiThu(1, "admin"))
})

afterEach(() => {
  vi.useRealTimers()
  datNguoiTrongKho(null)
})

describe("Trang Bảng chỉ tiêu năm — năm mặc định theo máy chủ (§2.12)", () => {
  it("F-L2-22a API năm 200 {academic_year: 2027}, không ?year= ⇒ request dữ liệu ĐẦU TIÊN là /quota-tables/2027; ô năm hiện 2027", async () => {
    mocNamBangChiTieu({ nam: 2027 })
    const nam = ghiNamDuLieu()
    renderWithClient(<QuotaTablesClient />)
    await waitFor(() => expect(nam.length).toBeGreaterThan(0))
    expect(nam[0]).toBe(2027)
    expect(oNam().textContent).toContain("2027")
  })

  it("F-L2-22b ?year=2025 thắng — request /2025 ngay, KHÔNG chờ (không hỏi) API năm", async () => {
    const api = mocNamBangChiTieu({ treo: true })
    const nam = ghiNamDuLieu()
    renderWithClient(<QuotaTablesClient initialYear={2025} />)
    await waitFor(() => expect(nam).toEqual([2025]))
    expect(oNam().textContent).toContain("2025")
    expect(api.so()).toBe(0)
  })

  it("F-L2-22c API năm lỗi (404) ⇒ như hôm nay: năm trình duyệt (2026), không báo lỗi riêng", async () => {
    const api = mocNamBangChiTieu({ ma: 404 })
    const nam = ghiNamDuLieu()
    renderWithClient(<QuotaTablesClient />)
    await waitFor(() => expect(nam.length).toBeGreaterThan(0))
    expect(api.so()).toBe(1)
    expect(nam[0]).toBe(2026)
    expect(oNam().textContent).toContain("2026")
    expect(screen.queryByTestId("loi-tai-bang")).toBeNull()
  })

  it("F-L2-22d API năm treo ⇒ 0 request /quota-tables/<năm> (khung chờ); thả 2027 ⇒ đúng 1 request /2027", async () => {
    const api = mocNamBangChiTieu({ treo: true })
    const nam = ghiNamDuLieu()
    renderWithClient(<QuotaTablesClient />)
    await waitFor(() => expect(api.so()).toBe(1))
    await choNhip(50)
    expect(nam).toEqual([])
    expect(screen.getByTestId("cho-nam-bang-chi-tieu")).toBeInTheDocument()

    api.tha(2027)
    await waitFor(() => expect(nam).toEqual([2027]))
    await choNhip()
    expect(nam).toEqual([2027])
  })
})

describe("chooseInitialYear — MỘT chỗ quyết (hàm thuần)", () => {
  it.each([
    ["?year= thắng, kể cả khi API năm đang tải", 2025, { state: "loading" as const }, { kind: "year", year: 2025, windowBase: 2026 }],
    ["chưa bật (chưa có người) ⇒ chờ", undefined, { state: "idle" as const }, { kind: "wait" }],
    ["đang tải ⇒ chờ", undefined, { state: "loading" as const }, { kind: "wait" }],
    ["200 ⇒ năm máy chủ, cửa sổ quanh năm máy chủ", undefined, { state: "ready" as const, academicYear: 2027 }, { kind: "year", year: 2027, windowBase: 2027 }],
    ["lỗi ⇒ năm trình duyệt", undefined, { state: "error" as const }, { kind: "year", year: 2026, windowBase: 2026 }],
    ["ready mà thiếu năm (phòng thủ) ⇒ năm trình duyệt", undefined, { state: "ready" as const }, { kind: "year", year: 2026, windowBase: 2026 }],
  ])("%s", (_ten, urlYear, access, mong) => {
    expect(chooseInitialYear(urlYear, access, 2026)).toEqual(mong)
  })

  it("cửa sổ năm = gốc − 2 … gốc + 3 (luôn chứa năm gốc)", () => {
    expect(yearWindow(2027)).toEqual([2025, 2026, 2027, 2028, 2029, 2030])
  })
})
