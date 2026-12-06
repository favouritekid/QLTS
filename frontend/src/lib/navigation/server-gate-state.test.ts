/**
 * Lượt L2 (kế hoạch bản 4 §2.2, §2.8, §3.1) — tệp **S**: hàm THUẦN, không React, không mạng.
 *  - `deriveServerGateState`: bảng T0–T13 (mỗi dòng một ca con có tên) — F-L2-5a (T2), F-L2-5b (T6), F-L2-5h (T12);
 *  - `navTargetOf`: F-L2-23 (bỏ `?…#…`), F-L2-24 (bảng bí danh đóng, không khớp trang con);
 *  - `destinationNavPath`: A15 (`leads_snapshot` ⇒ `/leads`, drilldown ⇒ `null` — PV-6).
 */
import { describe, expect, it } from "vitest"

import { destinationNavPath } from "@/lib/dashboard/buildDashboardDestination"
import { deriveServerGateState, type ServerGateQueryState, type ServerGateState } from "@/lib/navigation/server-gate-state"
import { NAV_REDIRECT_ALIASES, navTargetOf } from "@/lib/navigation/visibility"

const BAT: Omit<ServerGateQueryState, "status" | "fetchStatus" | "failureCount"> = { enabled: true, isPlaceholderData: false }

const BANG_T: Array<[string, ServerGateQueryState, ServerGateState]> = [
  ["T0 chưa có người / trước hydrate", { enabled: false, isPlaceholderData: false, status: "pending", fetchStatus: "idle", failureCount: 0 }, "idle"],
  ["T1 tải đầu đang bay", { ...BAT, status: "pending", fetchStatus: "fetching", failureCount: 0 }, "loading"],
  // F-L2-5a
  ["T2 tải đầu lỗi lần 1, chờ tự thử ⇒ error NGAY", { ...BAT, status: "pending", fetchStatus: "fetching", failureCount: 1 }, "error"],
  ["T3 tải đầu tạm dừng (mất mạng)", { ...BAT, status: "pending", fetchStatus: "paused", failureCount: 0 }, "error"],
  ["T3 tải đầu tạm dừng sau một lỗi", { ...BAT, status: "pending", fetchStatus: "paused", failureCount: 1 }, "error"],
  ["T4 tải đầu hết lượt", { ...BAT, status: "error", fetchStatus: "idle", failureCount: 2 }, "error"],
  ["T5 thành công", { ...BAT, status: "success", fetchStatus: "idle", failureCount: 0 }, "ready"],
  // F-L2-5b
  ["T6 làm mới nền đang bay ⇒ ready (giữ menu)", { ...BAT, status: "success", fetchStatus: "fetching", failureCount: 0 }, "ready"],
  ["T7 làm mới lỗi lần 1, chờ tự thử ⇒ error NGAY", { ...BAT, status: "success", fetchStatus: "fetching", failureCount: 1 }, "error"],
  ["T8 làm mới tạm dừng", { ...BAT, status: "success", fetchStatus: "paused", failureCount: 0 }, "error"],
  ["T9 làm mới hết lượt (giữ data cũ)", { ...BAT, status: "error", fetchStatus: "idle", failureCount: 2 }, "error"],
  ["T10 status error, đang tải, failureCount 0", { ...BAT, status: "error", fetchStatus: "fetching", failureCount: 0 }, "loading"],
  ["T11 đổi người: khoá mới chưa có dữ liệu", { ...BAT, status: "pending", fetchStatus: "fetching", failureCount: 0 }, "loading"],
  // F-L2-5h
  ["T12 dữ liệu giữ chỗ (kể cả trông như thành công)", { enabled: true, isPlaceholderData: true, status: "success", fetchStatus: "idle", failureCount: 0 }, "error"],
  ["T13 sau resetQueries, lượt mới đang bay", { ...BAT, status: "pending", fetchStatus: "fetching", failureCount: 0 }, "loading"],
]

describe("deriveServerGateState — bảng T0–T13 (§2.2)", () => {
  it.each(BANG_T)("%s", (_ten, q, mong) => {
    expect(deriveServerGateState(q)).toBe(mong)
  })
})

describe("navTargetOf — đích hiệu lực (F-L2-23, F-L2-24)", () => {
  it("F-L2-23 bỏ ?… và #…: /finance/invoices?tab=overdue ⇒ /finance/invoices; /leads#x ⇒ /leads", () => {
    expect(navTargetOf("/finance/invoices?tab=overdue")).toBe("/finance/invoices")
    expect(navTargetOf("/leads?nav_source=dashboard&action=create")).toBe("/leads")
    expect(navTargetOf("/leads#x")).toBe("/leads")
  })

  it.each([
    ["/finance/payments", "/finance/invoices"],
    ["/finance/fees?action=calculate", "/finance/invoices"],
    ["/admin", "/admin/organization"],
    ["/settings/sessions", "/settings/security"],
    ["/", "/tuyen-sinh"],
  ])("F-L2-24 bí danh: %s ⇒ %s", (vao, ra) => {
    expect(navTargetOf(vao)).toBe(ra)
  })

  it("F-L2-24 bí danh KHÔNG khớp trang con: /finance/payments/import giữ nguyên", () => {
    expect(navTargetOf("/finance/payments/import")).toBe("/finance/payments/import")
  })

  it("F-L2-24 bảng bí danh đóng đúng 9 dòng (R6-c đối chiếu với mã trang thật)", () => {
    expect(Object.keys(NAV_REDIRECT_ALIASES)).toHaveLength(9)
  })
})

describe("destinationNavPath — A15 (§2.8.1)", () => {
  it("leads_snapshot ⇒ /leads; ba đích drilldown ⇒ null (PV-6); null ⇒ null", () => {
    expect(destinationNavPath({ target: "leads_snapshot", exactness: "exact", metric_key: "active_leads", filters: { is_final: false } })).toBe("/leads")
    expect(destinationNavPath({ target: "consultations", exactness: "exact", metric_key: "consultations_today" })).toBeNull()
    expect(destinationNavPath({ target: "transitions", exactness: "exact", metric_key: "win_rate" })).toBeNull()
    expect(destinationNavPath({ target: "cohorts", exactness: "exact", metric_key: "new_lead_conversion" })).toBeNull()
    expect(destinationNavPath(null)).toBeNull()
  })
})
