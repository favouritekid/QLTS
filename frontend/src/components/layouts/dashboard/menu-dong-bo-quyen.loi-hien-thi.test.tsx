/**
 * Lượt L2 — tệp L (kế hoạch bản 4 §3.1, bản 2 §3.1): mọi LỐI HIỂN THỊ dẫn tới một mục menu (thanh bên, thanh dưới di động, lối tắt
 * đầu trang, Ctrl+K, "Trang gần đây", vụn bánh mì, nhóm A — A1…A20) đi qua CÙNG chuỗi lọc với menu: lớp đường (L3b, thay vai + cờ)
 * → quyền menu máy chủ (`GET /api/me/navigation`). Máy chủ thôi trả một mục ⇒ lối tới mục ấy biến mất (hoặc còn số / chữ thường); máy chủ trả
 * ⇒ lối hiện với ĐÚNG đích gốc.
 *
 * Đo ở tầng hook THẬT: chuỗi lọc không bị giả lập; API menu, ba cờ, dữ liệu từng trang là máy chủ giả MSW (`server.use`). Chỉ
 * giả `useAuth` (đọc kho phiên) và `next/navigation` (đường hiện tại + bộ ghi điều hướng). Giả thêm, có lý do:
 *  - `next/dynamic` ⇒ khung rỗng: bảng kéo thả / biểu đồ nạp động không thuộc phạm vi ca (A12, A14);
 *  - `@/lib/socket/client` ⇒ đối tượng tĩnh: `useDashboardStats` mở socket.io thật sẽ gửi request polling không handler (A14);
 *  - barrel `@/components/officer/dashboard` (GIỮ `SmartHeader` thật — nơi vẽ nút "Thêm Lead"), `WorkloadCard`, `TodaySchedule`
 *    ⇒ khung rỗng: các khối dữ liệu anh em của A14 trong `OfficerDashboardClient`, mỗi khối gọi API riêng ngoài phạm vi ca.
 *
 * Mỗi ca nhóm A có HAI NỬA: nửa âm (máy chủ bỏ mục) và nửa dương (máy chủ trả mục) — nửa âm chỉ kiểm "không hiện" SAU một mốc
 * dương (menu `ready` + nội dung trang đã vẽ + mọi truy vấn xong). Dữ liệu giả, không PII thật.
 */
import type { ReactNode } from "react"
import { useEffect } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { http, HttpResponse } from "msw"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { server } from "@/test/mocks/server"
import { chanRequestRo } from "@/test/review-sessions-msw"
import {
  API,
  choNhip,
  choTruyVanXong,
  datNguoiTrongKho,
  ganTrangGanDay,
  mocCoMenu,
  mocMenuMayChu,
  nguoiThu,
  type CoMenu,
  type MenuMayChuGia,
} from "@/test/navigation-test-helpers"
import { RS, pageGia, roundGia, sessionGia } from "@/test/mocks/review-sessions-data"
import { hrefChup } from "@/test/menu-chup-may-chu"
import { useAuthStore } from "@/lib/stores/auth.store"
import { useUIStore } from "@/lib/stores/ui.store"
import { useCouncilSelectionStore } from "@/lib/stores/council-selection.store"
import { TooltipProvider } from "@/components/ui/tooltip"
import { useVisibleNavigation } from "@/hooks/useVisibleNavigation"
import { useCommandPalette } from "@/hooks/useCommandPalette"
import { useRecentPages } from "@/hooks/useRecentPages"
import { flattenNavigation, navTargetOf } from "@/lib/navigation/visibility"
import { getBreadcrumbs } from "@/lib/navigation/routes"
import { NO_COUNCIL_PERMISSIONS } from "@/hooks/admin/useCouncilDocuments"
import { COUNCIL_DOCUMENTS_PREFIX } from "@/lib/api/council-documents"
import {
  PRIORITY_CONFIG_HREF,
  PRIORITY_CONFIG_LABEL,
  quotaTableHref,
  quotaTableLinkLabel,
} from "@/lib/review-sessions/messages"
import { DashboardDateProvider } from "@/contexts/DashboardDateContext"

import {
  AppSidebar,
  MENU_EMPTY_TEXT,
  MENU_LOAD_ERROR_TEXT,
  MENU_PASSWORD_CHANGE_TEXT,
  MENU_RETRY_TEXT,
} from "./AppSidebar"
import { MobileBottomNav } from "./MobileBottomNav"
import { Header } from "./Header"
import { Breadcrumbs } from "@/components/common/Breadcrumbs"
import { NotificationDropdown } from "@/components/notifications/NotificationDropdown"
import { ReminderBody } from "@/components/leads/AppointmentReminder"
import { KPICardsGrid } from "@/components/officer/dashboard/KPICardsGrid"
import { FunnelChart } from "@/components/officer/FunnelChart"
import { FunnelTable } from "@/components/officer/FunnelTable"
import { DashboardClient } from "@/app/(dashboard)/dashboard/_components/DashboardClient"
import { OfficerDashboardClient } from "@/app/(dashboard)/dashboard/officer/_components/OfficerDashboardClient"
import { FinanceDashboardClient } from "@/app/(dashboard)/finance/_components/FinanceDashboardClient"
import { FeeDetailClient } from "@/app/(dashboard)/finance/fees/[feeId]/_components/FeeDetailClient"
import { TuitionTab } from "@/app/(dashboard)/admissions/[id]/_components/tabs/TuitionTab"
import { CouncilHandoffButton, BUILD_DOCUMENT_PATH } from "@/app/(dashboard)/admissions/_components/CouncilHandoffButton"
import { PipelineClient as LeadPipelineClient } from "@/app/(dashboard)/leads/pipeline/_components/PipelineClient"
import { PipelineClient as AdminPipelineClient } from "@/app/(dashboard)/admin/pipeline/_components/PipelineClient"
import { CreateReviewSessionDialog } from "@/app/(dashboard)/review-sessions/_components/CreateReviewSessionDialog"
import { ReviewSessionDetailClient } from "@/app/(dashboard)/review-sessions/_components/ReviewSessionDetailClient"
import { ReviewRunTrackerBand } from "@/app/(dashboard)/review-sessions/_components/ReviewRunTrackerBand"

// ---------------------------------------------------------------------------------------------------------------------------------
// Giả lập (hàm thường, KHÔNG vi.fn — cấu hình `mockReset: true` xoá cài đặt của vi.fn giữa các ca)
// ---------------------------------------------------------------------------------------------------------------------------------

/** Đường hiện tại + bộ ghi điều hướng (router ỔN ĐỊNH qua các lần vẽ). */
const dieuHuong = vi.hoisted(() => {
  const trang = {
    pathname: "/dashboard",
    params: new URLSearchParams(),
    pushed: [] as string[],
    backs: 0,
  }
  const router = {
    push: (href: string) => {
      trang.pushed.push(href)
    },
    replace: (_href: string) => undefined,
    back: () => {
      trang.backs += 1
    },
    forward: () => undefined,
    refresh: () => undefined,
    prefetch: () => Promise.resolve(),
  }
  return { trang, router }
})

vi.mock("next/navigation", () => ({
  usePathname: () => dieuHuong.trang.pathname,
  useRouter: () => dieuHuong.router,
  useSearchParams: () => dieuHuong.trang.params,
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND")
  },
}))

vi.mock("@/hooks/useAuth", () => ({ useAuth: () => ({ user: useAuthStore((s) => s.user) }) }))

// Lý do: bảng kéo thả (A12) / biểu đồ (A14) nạp động — ngoài phạm vi ca.
vi.mock("next/dynamic", () => ({
  default: () =>
    function KhungDongGia() {
      return null
    },
}))

// Lý do: socket.io thật (useDashboardStats, A14) gửi request polling không handler.
vi.mock("@/lib/socket/client", () => ({
  socket: {
    connected: true,
    connect: () => undefined,
    disconnect: () => undefined,
    on: () => undefined,
    off: () => undefined,
    emit: () => undefined,
  },
}))

// Lý do: khối dữ liệu anh em của A14 (mỗi khối gọi API riêng). GIỮ `SmartHeader` thật — nơi vẽ nút "Thêm Lead".
vi.mock("@/components/officer/dashboard", async (importOriginal) => {
  const that = await importOriginal<typeof import("@/components/officer/dashboard")>()
  const KhungRong = () => null
  return {
    ...that,
    KPICardsGrid: KhungRong,
    ActionInsightsPanel: KhungRong,
    WeeklyLeaderboard: KhungRong,
    OfficerDistributionPanel: KhungRong,
    AnnualProgressCard: KhungRong,
    MonthlyBreakdownCard: KhungRong,
    CurrentMonthSnapshot: KhungRong,
    KpiSummaryBanner: KhungRong,
  }
})
vi.mock("@/components/officer/WorkloadCard", () => ({
  WorkloadCard: () => <div data-testid="gia-workload" />,
}))
vi.mock("@/components/officer/TodaySchedule", () => ({
  TodaySchedule: () => null,
}))

chanRequestRo()

// ---------------------------------------------------------------------------------------------------------------------------------
// Dữ liệu giả
// ---------------------------------------------------------------------------------------------------------------------------------

const xuHuong = { value: 0, direction: "neutral" as const, comparison: "" }

function kpisGia() {
  return {
    consultations_today: 5,
    consultations_target: 10,
    consultations_trend: xuHuong,
    active_leads: 12,
    active_leads_trend: xuHuong,
    win_rate: 40,
    win_rate_trend: xuHuong,
    new_lead_conversion_rate: 20,
    new_lead_conversion_rate_trend: xuHuong,
    avg_response_time: 2,
    avg_response_time_trend: xuHuong,
    sla_compliance_rate: 85,
    sla_compliance_rate_trend: xuHuong,
    consultation_effectiveness: 55,
    consultation_effectiveness_trend: xuHuong,
    consultations_avg_per_day: 7,
    win_rate_target: 33,
    sla_compliance_rate_target: 80,
    new_lead_conversion_rate_target: null,
    consultation_effectiveness_target: null,
    enrollments_monthly: 3,
    enrollments_monthly_target: null,
  }
}

const THONG_BAO = {
  total_count: 1,
  unread_count: 1,
  notifications: [
    {
      id: 901,
      user_id: 7,
      type: "info",
      title: "Thông báo thử 901",
      message: "Nội dung giả",
      link: null,
      data: null,
      is_read: false,
      created_at: "2026-12-01T01:00:00Z",
      read_at: null,
    },
  ],
}

const LICH_HEN = {
  server_time: "2026-12-06T01:00:00Z",
  scope: "own",
  overdue_count: 0,
  upcoming_count: 1,
  appointments: [
    {
      lead_id: 41,
      lead_name: "Lead thử 41",
      phone: "0900000041",
      source: "website",
      scheduled_at: "2026-12-06T03:00:00Z",
      degree_level: null,
      major: null,
      officer_name: null,
    },
  ],
}

/** Số phân biệt được trên thẻ tài chính: chờ xác minh 17, hoá đơn quá hạn 23. */
const TAI_CHINH = {
  pending_fees_count: 5,
  pending_fees_amount: "0",
  pending_payments_count: 17,
  overdue_invoices_count: 23,
  overdue_amount: "0",
  today_collections: "0",
  monthly_collections: "0",
  period_collections: "0",
  period_start: "2026-11-30",
  period_end: "2026-12-06",
  pending_overpayments_count: 0,
  pending_refunds_count: 0,
  outstanding_total: "0",
}

const THONG_KE_NGUOI_DUNG = {
  total_users: 10,
  active_users: 8,
  pending_users: 1,
  banned_users: 1,
  new_users_last_7_days: 2,
  new_users_last_30_days: 3,
  users_by_role: {},
  recent_activities: [],
}

const HE_THONG = {
  timestamp: "2026-12-06T01:00:00Z",
  overall_status: "healthy",
  api: { status: "healthy" },
  database: { status: "healthy" },
  redis: { status: "healthy" },
  celery: { status: "healthy" },
}

const HOC_PHI_TRONG = {
  admission_profile_id: 178,
  total_fees: "0",
  total_paid: "0",
  total_remaining: "0",
  fees: [],
  pending_invoices: 0,
  overdue_invoices: 0,
}

const HO_SO_178 = {
  id: 178,
  status: "approved",
  permissions: { calculate_fee: true },
  available_actions: ["calculate_fee"],
  applied_rules: { application_fee: 0, requires_application_fee: false, fee_status: "exempt" },
}

const PIPELINE_TRONG = { stages: [], total_leads: 0, conversion_rate: 0, avg_time_in_pipeline_days: 0 }

const PHEU = [
  { stage_id: "st-1", stage_name: "Tiếp cận", stage_order: 1, lead_count: 30, is_final_stage: false, conversion_rate: 80 },
  { stage_id: "st-2", stage_name: "Tư vấn", stage_order: 2, lead_count: 20, is_final_stage: false, conversion_rate: 60 },
  { stage_id: "st-9", stage_name: "Nhập học", stage_order: 9, lead_count: 4, is_final_stage: true },
]

const GOI_Y_LEAD = {
  id: "g-lead",
  type: "bottleneck" as const,
  priority: "high" as const,
  title: "Gợi ý thử: giai đoạn tư vấn nghẽn",
  description: "Mô tả giả",
  action_label: "Mở lead giai đoạn",
  drill_down: {
    target: "leads_snapshot" as const,
    exactness: "exact" as const,
    metric_key: "funnel_stage" as const,
    filters: { stage_id: "st-2" },
  },
}

const GOI_Y_TU_VAN = {
  id: "g-tu-van",
  type: "loss_reason" as const,
  priority: "medium" as const,
  title: "Gợi ý thử: lý do mất lead",
  description: "Mô tả giả",
  action_label: "Xem lượt tư vấn",
  drill_down: {
    target: "consultations" as const,
    exactness: "exact" as const,
    metric_key: "loss_reason" as const,
    filters: { loss_reason_code: "PRICE_HIGH" },
  },
}

const CO_HOI_DONG_DU = { ...NO_COUNCIL_PERMISSIONS, xem_danh_sach_bo: true, tao_bo: true, kiem_truoc: true, tim_ho_so: true }

const LOI_UU_TIEN = {
  kind: "submit_error" as const,
  error: {
    kind: "known" as const,
    message: "Chưa cấu hình mức ưu tiên (thông báo giả).",
    status: 503,
    errorCode: "PRIORITY_RATE_NOT_CONFIGURED",
    data: { missing_codes: ["KV1"] },
    validation: [],
  },
}

const LOI_THIEU_BANG = {
  reason_code: "review_quota_table_missing",
  academic_year: 2027,
  detail: "Năm 2027 chưa có bảng chỉ tiêu — tạo bảng chỉ tiêu năm trước khi tạo lần xét.",
  error_code: "REVIEW_QUOTA_TABLE_MISSING",
}

/** Máy chủ giả cho dữ liệu các trang trong tệp (mọi request đều có handler — chặn rò). */
function mocNen() {
  server.use(
    http.get(`${API}/api/notifications`, () => HttpResponse.json(THONG_BAO)),
    http.get(`${API}/api/leads/my/appointments`, () => HttpResponse.json(LICH_HEN)),
    http.get(`${API}/api/finance/dashboard`, () => HttpResponse.json(TAI_CHINH)),
    http.get(`${API}/api/admin/users/statistics`, () => HttpResponse.json(THONG_KE_NGUOI_DUNG)),
    http.get(`${API}/api/monitoring/system/overview`, () => HttpResponse.json(HE_THONG)),
    http.get(`${API}/api/meta/kpi-catalog`, () => HttpResponse.json([])),
    http.get(`${API}/api/pipeline/loss-reasons`, () => HttpResponse.json([])),
    http.get(`${API}/api/organization-units`, () => HttpResponse.json([])),
    http.get(`${API}/api/admin/users`, () => HttpResponse.json({ total_count: 0, users: [] })),
    http.get(`${API}/api/pipeline/board`, () => HttpResponse.json(PIPELINE_TRONG)),
    http.get(`${API}/api/fees/summary/:profileId`, () => HttpResponse.json(HOC_PHI_TRONG)),
    http.get(`${API}/api/fees/:feeId`, () => HttpResponse.json({ detail: "Không tìm thấy (giả)" }, { status: 404 })),
    http.get(`${API}/api/officer/dashboard`, () =>
      HttpResponse.json({
        kpis: kpisGia(),
        status_overview: {},
        sales_funnel: [],
        performance_trends: [],
        priority_actions: [],
        funnel_suggestions: [],
      }),
    ),
    http.get(`${API}/api/officer/team-stats`, () => HttpResponse.json({ team_avg_consultations: 0 })),
    http.get(`${API}/api/officer/my-kpi-plan`, () => HttpResponse.json(null)),
    http.get(`${RS}/3`, () => HttpResponse.json(sessionGia())),
    http.get(RS, () => HttpResponse.json(pageGia([]))),
    http.get(`${API}/api/v2/admin/years/:year/rounds`, ({ params }) => {
      const nam = Number(params.year)
      const items = nam === 2026 ? [roundGia({ id: 7, round_code: "D2", round_name: "Đợt 2", is_active: true })] : []
      return HttpResponse.json({ total: items.length, items })
    }),
    http.post(RS, () => HttpResponse.json(LOI_THIEU_BANG, { status: 409 })),
  )
}

/** Cờ Hội đồng đủ cho cả mục menu (`xem_danh_sach_bo`) lẫn nút dựng văn bản (`canBuildFromList`). */
function mocCoHoiDongDu() {
  server.use(
    http.get(`${API}${COUNCIL_DOCUMENTS_PREFIX}/quyen`, () => HttpResponse.json({ permissions: CO_HOI_DONG_DU })),
  )
}

// ---------------------------------------------------------------------------------------------------------------------------------
// Dựng cây + mốc
// ---------------------------------------------------------------------------------------------------------------------------------

/** Đo chuỗi lọc THẬT ngay trong cây: trạng thái quyền menu + các href đang hiện. */
function DoMenu() {
  const { navigation, permission } = useVisibleNavigation()
  const hrefs = flattenNavigation(navigation)
    .map((i) => i.href ?? "")
    .filter((h) => h !== "")
  return <div hidden data-testid="do-menu" data-trang-thai={permission.status} data-hrefs={hrefs.join(" ")} />
}

function DoTimNhanh({ tu }: { tu: string }) {
  const { setQuery, filteredItems } = useCommandPalette()
  useEffect(() => {
    setQuery(tu)
  }, [tu, setQuery])
  return (
    <ul data-testid="tim-nhanh">
      {filteredItems.map((i, k) => (
        <li key={`${i.href}-${k}`}>{i.href}</li>
      ))}
    </ul>
  )
}

function DoGanDay() {
  const { recentPages } = useRecentPages()
  return (
    <ul data-testid="gan-day">
      {recentPages.map((p) => (
        <li key={p.path}>{p.path}</li>
      ))}
    </ul>
  )
}

const muc = (testId: string) =>
  within(screen.getByTestId(testId))
    .queryAllByRole("listitem")
    .map((li) => li.textContent ?? "")

function dungQc() {
  return new QueryClient({ defaultOptions: { queries: { retry: false, retryDelay: 5 } } })
}

function datDuong(url: string) {
  const [duong, truyVan = ""] = url.split("?")
  dieuHuong.trang.pathname = duong
  dieuHuong.trang.params = new URLSearchParams(truyVan)
}

function datLaiDieuHuong() {
  dieuHuong.trang.pushed = []
  dieuHuong.trang.backs = 0
}

interface MoTrang {
  vai: string
  duong: string
  bo?: string[]
  /** L3b: máy chủ trả ĐÚNG tập này (vd. một dòng bản chụp — `src/test/menu-chup-may-chu.ts`); có thì bỏ qua `bo`. */
  hrefs?: readonly string[]
  co?: CoMenu
  ve: () => ReactNode
}

function moTrang(kb: MoTrang): { qc: QueryClient; may: MenuMayChuGia; unmount: () => void; container: HTMLElement } {
  if (kb.co) mocCoMenu(kb.co)
  datNguoiTrongKho(nguoiThu(7, kb.vai))
  datDuong(kb.duong)
  const may = mocMenuMayChu(kb.hrefs !== undefined ? { kieu: "ok", hrefs: kb.hrefs } : { kieu: "ok", bo: kb.bo ?? [] })
  const qc = dungQc()
  const { unmount, container } = render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        {kb.ve()}
        <DoMenu />
      </TooltipProvider>
    </QueryClientProvider>,
  )
  return { qc, may, unmount, container }
}

/** Mốc dương chung: menu máy chủ đã `ready` + mọi truy vấn xử lý xong. */
async function choMenuSan(qc: QueryClient) {
  await waitFor(() => expect(screen.getByTestId("do-menu")).toHaveAttribute("data-trang-thai", "ready"))
  await choTruyVanXong(qc, waitFor)
}

const hrefsMenu = () => (screen.getByTestId("do-menu").getAttribute("data-hrefs") ?? "").split(" ")

interface HaiNua extends MoTrang {
  /** Mốc dương của NỘI DUNG trang (vd. chữ đã vẽ) — chạy ở cả hai nửa trước khi kiểm. */
  moc?: () => Promise<unknown>
  am: () => void | Promise<void>
  duongTinh: () => void | Promise<void>
}

/** Nửa âm (máy chủ bỏ `bo`) rồi nửa dương (máy chủ trả đủ) — mỗi nửa một QueryClient mới. */
async function chayHaiNua(kb: HaiNua) {
  const am = moTrang(kb)
  await choMenuSan(am.qc)
  if (kb.moc) await kb.moc()
  await choTruyVanXong(am.qc, waitFor)
  // Ca kiểm chỉ vi phạm đúng một bất biến: mục bị bỏ vắng khỏi menu đã lọc ở nửa âm, có mặt ở nửa dương.
  for (const h of kb.bo ?? []) expect(hrefsMenu()).not.toContain(h)
  await kb.am()
  am.unmount()
  datLaiDieuHuong()

  const duong = moTrang({ ...kb, bo: [] })
  await choMenuSan(duong.qc)
  if (kb.moc) await kb.moc()
  await choTruyVanXong(duong.qc, waitFor)
  for (const h of kb.bo ?? []) expect(hrefsMenu()).toContain(h)
  await kb.duongTinh()
  duong.unmount()
}

const lienKetChua = (chu: string) =>
  screen.queryAllByRole("link").find((a) => (a.textContent ?? "").includes(chu)) ?? null

const lienKetDungChu = (chu: string) =>
  screen.queryAllByRole("link").find((a) => (a.textContent ?? "").trim() === chu) ?? null

/** Lối là chữ trong một liên kết: nửa âm KHÔNG có chữ; nửa dương chữ nằm trong `<a href=...>`. */
function kiemKhongCoChu(chu: string) {
  expect(screen.queryByText(chu)).toBeNull()
}
function kiemChuLaLienKet(chu: string, href: string) {
  const a = screen.getByText(chu).closest("a")
  expect(a).not.toBeNull()
  expect(a).toHaveAttribute("href", href)
}

function nutCotPheu(ten: string): HTMLButtonElement {
  const nhan = screen.getAllByText(ten, { selector: "span" }).find((el) => el.parentElement?.className.includes("w-28"))
  if (!nhan) throw new Error(`không thấy nhãn giai đoạn "${ten}" ở cột trái biểu đồ phễu`)
  const nut = nhan.parentElement?.parentElement?.querySelector("button")
  if (!nut) throw new Error(`không thấy thanh bấm của giai đoạn "${ten}"`)
  return nut as HTMLButtonElement
}

function oVun(duongTrang: string, duongVun: string): HTMLElement {
  const i = getBreadcrumbs(duongTrang).findIndex((c) => c.path === duongVun)
  if (i < 0) throw new Error(`vụn bánh mì của ${duongTrang} không có ${duongVun}`)
  const nav = screen.getByRole("navigation", { name: "Breadcrumb" })
  return nav.children[i] as HTMLElement
}

const veTrongNgay = (ui: ReactNode) => <DashboardDateProvider defaultPreset="7d">{ui}</DashboardDateProvider>

beforeEach(() => {
  mocCoMenu()
  mocNen()
  localStorage.clear()
  datLaiDieuHuong()
  useUIStore.setState({ isSidebarCollapsed: false })
  useCouncilSelectionStore.getState().reset()
})

afterEach(() => {
  datNguoiTrongKho(null)
  localStorage.clear()
})

// ---------------------------------------------------------------------------------------------------------------------------------
// F-L2-10 — MỘT truy vấn menu cho mọi lối
// ---------------------------------------------------------------------------------------------------------------------------------

describe("F-L2-10 — mọi lối dùng chung MỘT truy vấn menu", () => {
  it("F-L2-10 S1+S2+S3+S4+S5+S6 và nhóm A trong cùng một cây, cùng QueryClient ⇒ API menu được hỏi đúng 1 lần", async () => {
    mocCoHoiDongDu()
    useUIStore.setState({ isSidebarCollapsed: true }) // thanh dưới di động chỉ vẽ khi thanh bên thu gọn
    ganTrangGanDay(["/leads/12", "/notifications"])
    const { qc, may, container } = moTrang({
      vai: "admin",
      duong: "/leads/12?from=xyz",
      ve: () => (
        <>
          <AppSidebar />
          <MobileBottomNav />
          <Header />
          <Breadcrumbs />
          <DoTimNhanh tu="lead" />
          <DoGanDay />
          <DashboardClient initialUser={nguoiThu(7, "admin") as never} initialStats={THONG_KE_NGUOI_DUNG as never} />
          <NotificationDropdown />
          <ReminderBody />
          <FinanceDashboardClient />
          <TuitionTab profile={HO_SO_178 as never} />
          <LeadPipelineClient initialData={PIPELINE_TRONG as never} />
          {veTrongNgay(
            <>
              <KPICardsGrid kpis={kpisGia() as never} scope="personal" isPersonalView />
              <FunnelChart funnel={PHEU as never} suggestions={[GOI_Y_LEAD] as never} scope="personal" />
              <FunnelTable funnel={PHEU as never} suggestions={[GOI_Y_LEAD] as never} scope="personal" />
            </>,
          )}
          <FeeDetailClient feeId={5} />
          <ReviewSessionDetailClient sessionId={3} />
          <ReviewRunTrackerBand sessionId={3} phase={LOI_UU_TIEN as never} runButton="Kiểm hồ sơ" onRetry={() => undefined} />
          <CouncilHandoffButton profile={[{ id: 31, academic_year: 2026 }]} />
          <AdminPipelineClient initialData={{ stages: [], statuses: [] }} />
        </>
      ),
    })
    await choMenuSan(qc)
    // Mốc dương: các lối của từng nơi đã vẽ (đủ để biết mọi nơi đã gắn hook trước khi đếm).
    await waitFor(() => expect(container.querySelector('a[href="/leads"]')).not.toBeNull())
    await screen.findByTestId("lan-xet-lien-ket-bang-chi-tieu")
    await screen.findByText("Quản Lý Người Dùng")
    await screen.findByTestId("dung-van-ban-hoi-dong")
    await screen.findByRole("link", { name: "Quay lại Admin" })
    await screen.findByRole("link", { name: "Quay lại Leads" })
    await screen.findByText("Không thể tải thông tin học phí")
    await choTruyVanXong(qc, waitFor)
    expect(muc("tim-nhanh")).toContain("/leads")
    expect(muc("gan-day")).toEqual(expect.arrayContaining(["/leads/12", "/notifications"]))
    expect(may.so()).toBe(1)
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// F-L2-14 / F-L2-15 — lỗi, thử lại, menu trống
// ---------------------------------------------------------------------------------------------------------------------------------

describe("F-L2-14 — Thử lại: một lần bấm = một request; không tự hỏi lại", () => {
  it("F-L2-14[404] 4xx không tự thử lại ⇒ T4 + nút Thử lại; máy chủ trả 200, bấm ⇒ bộ đếm +1, mục hiện", async () => {
    datNguoiTrongKho(nguoiThu(7, "admin"))
    datDuong("/dashboard")
    const may = mocMenuMayChu({ kieu: "ma", ma: 404 })
    const qc = dungQc()
    const { container } = render(
      <QueryClientProvider client={qc}>
        <AppSidebar />
      </QueryClientProvider>,
    )
    const loi = await screen.findByRole("alert")
    expect(loi).toHaveTextContent(MENU_LOAD_ERROR_TEXT)
    await choTruyVanXong(qc, waitFor)
    expect(may.so()).toBe(1)
    expect(container.querySelector('a[href="/leads"]')).toBeNull()

    may.doi({ kieu: "ok" })
    fireEvent.click(within(screen.getByRole("alert")).getByRole("button", { name: MENU_RETRY_TEXT }))
    await waitFor(() => expect(container.querySelector('a[href="/leads"]')).not.toBeNull())
    expect(may.so()).toBe(2)
  })

  it("F-L2-14[503] 5xx thử lại đúng một lần rồi dừng ⇒ T4; ~2 giây sau bộ đếm KHÔNG đổi; trả 200 + bấm ⇒ +1, mục hiện", async () => {
    datNguoiTrongKho(nguoiThu(7, "admin"))
    datDuong("/dashboard")
    const may = mocMenuMayChu({ kieu: "ma", ma: 503 })
    const qc = dungQc()
    const { container } = render(
      <QueryClientProvider client={qc}>
        <AppSidebar />
      </QueryClientProvider>,
    )
    const loi = await screen.findByRole("alert")
    expect(loi).toHaveTextContent(MENU_LOAD_ERROR_TEXT)
    await choTruyVanXong(qc, waitFor)
    expect(may.so()).toBe(2) // lần đầu + một lần tự thử lại
    await choNhip(2000)
    expect(may.so()).toBe(2)
    expect(container.querySelector('a[href="/leads"]')).toBeNull()

    may.doi({ kieu: "ok" })
    fireEvent.click(within(screen.getByRole("alert")).getByRole("button", { name: MENU_RETRY_TEXT }))
    await waitFor(() => expect(container.querySelector('a[href="/leads"]')).not.toBeNull())
    expect(may.so()).toBe(3)
  })
})

describe("F-L2-15 — menu trống khác menu lỗi", () => {
  it("F-L2-15[trong] 200 {hrefs: [], contract: <số giao diện đòi>} ⇒ câu 'chưa được giao mục nào', KHÔNG có nút Thử lại", async () => {
    datNguoiTrongKho(nguoiThu(7, "admin"))
    datDuong("/dashboard")
    mocMenuMayChu({ kieu: "ok", hrefs: [] })
    const qc = dungQc()
    render(
      <QueryClientProvider client={qc}>
        <AppSidebar />
      </QueryClientProvider>,
    )
    expect(await screen.findByText(MENU_EMPTY_TEXT)).toBeInTheDocument()
    await choTruyVanXong(qc, waitFor)
    expect(screen.queryByRole("button", { name: MENU_RETRY_TEXT })).toBeNull()
    expect(screen.queryByRole("alert")).toBeNull()
  })

  it("F-L2-15[503] 503 ⇒ nút Thử lại (không phải câu menu trống)", async () => {
    datNguoiTrongKho(nguoiThu(7, "admin"))
    datDuong("/dashboard")
    const may = mocMenuMayChu({ kieu: "ma", ma: 503 })
    const qc = dungQc()
    render(
      <QueryClientProvider client={qc}>
        <AppSidebar />
      </QueryClientProvider>,
    )
    await waitFor(() => expect(may.so()).toBe(2))
    expect(await screen.findByRole("button", { name: MENU_RETRY_TEXT })).toBeInTheDocument()
    await choTruyVanXong(qc, waitFor)
    expect(screen.queryByText(MENU_EMPTY_TEXT)).toBeNull()
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// F-L2-24 — tài khoản bị buộc đổi mật khẩu (403 PASSWORD_CHANGE_REQUIRED): câu riêng, không nút, không lộ mục
// ---------------------------------------------------------------------------------------------------------------------------------

/** Câu owner duyệt 07-12 (phương án A), chép NGUYÊN VĂN ở đây — KHÔNG import hằng, để đổi chữ ở mã ⇒ đỏ. */
const CAU_BUOC_DOI_MK = "Hãy đổi mật khẩu để mở các chức năng."
/** Thân 403 máy chủ trả cho tài khoản bị buộc đổi mật khẩu (dạng thật: `detail.code`). */
const THAN_BUOC_DOI_MK = { detail: { code: "PASSWORD_CHANGE_REQUIRED", message: "Bạn phải đổi mật khẩu" } }

describe("F-L2-24 — menu ở chế độ buộc đổi mật khẩu", () => {
  // Interceptor đưa người dùng tới `/settings` khi nhận 403 mã này — đứng sẵn ở đó để jsdom không phải "điều hướng".
  beforeEach(() => {
    window.history.pushState({}, "", "/settings")
  })
  afterEach(() => {
    window.history.pushState({}, "", "/")
  })

  it("F-L2-24a thanh bên: đúng câu owner duyệt, KHÔNG nút Thử lại, KHÔNG báo lỗi tải menu, KHÔNG mục menu nào, không tự hỏi lại", async () => {
    datNguoiTrongKho(nguoiThu(7, "admin"))
    datDuong("/settings")
    const may = mocMenuMayChu({ kieu: "ma", ma: 403, than: THAN_BUOC_DOI_MK })
    const qc = dungQc()
    const { container } = render(
      <QueryClientProvider client={qc}>
        <AppSidebar />
      </QueryClientProvider>,
    )
    expect(await screen.findByText(CAU_BUOC_DOI_MK)).toBeInTheDocument()
    await choTruyVanXong(qc, waitFor)
    expect(MENU_PASSWORD_CHANGE_TEXT).toBe(CAU_BUOC_DOI_MK)
    expect(may.so()).toBe(1)
    expect(screen.queryByRole("button", { name: MENU_RETRY_TEXT })).toBeNull()
    expect(screen.queryByText(MENU_LOAD_ERROR_TEXT)).toBeNull()
    expect(screen.queryByRole("alert")).toBeNull()
    expect(container.querySelector('a[href="/leads"]')).toBeNull()
    expect(container.querySelector('a[href="/admin/users"]')).toBeNull()
  })

  // Ca chống nới quá tay: 403 KHÔNG mang đúng mã ⇒ vẫn là câu lỗi cũ (owner duyệt Q-L2-3) + nút "Thử lại".
  it.each([
    ["403 thân không mã (detail là chuỗi)", { detail: "Forbidden" }],
    ["403 mã khác (MFA_REQUIRED)", { detail: { code: "MFA_REQUIRED" } }],
  ])("F-L2-24b %s ⇒ câu lỗi cũ + nút Thử lại, KHÔNG nhầm sang câu đổi mật khẩu", async (_ten, than) => {
    datNguoiTrongKho(nguoiThu(7, "admin"))
    datDuong("/dashboard")
    mocMenuMayChu({ kieu: "ma", ma: 403, than })
    const qc = dungQc()
    render(
      <QueryClientProvider client={qc}>
        <AppSidebar />
      </QueryClientProvider>,
    )
    const loi = await screen.findByRole("alert")
    expect(loi).toHaveTextContent(MENU_LOAD_ERROR_TEXT)
    expect(within(loi).getByRole("button", { name: MENU_RETRY_TEXT })).toBeInTheDocument()
    await choTruyVanXong(qc, waitFor)
    expect(screen.queryByText(CAU_BUOC_DOI_MK)).toBeNull()
  })

  it("F-L2-24c thanh bên thu gọn: câu vẫn có cho trình đọc màn hình (sr-only), không nút", async () => {
    useUIStore.setState({ isSidebarCollapsed: true })
    datNguoiTrongKho(nguoiThu(7, "admin"))
    datDuong("/settings")
    mocMenuMayChu({ kieu: "ma", ma: 403, than: THAN_BUOC_DOI_MK })
    const qc = dungQc()
    render(
      <QueryClientProvider client={qc}>
        <AppSidebar />
      </QueryClientProvider>,
    )
    expect(await screen.findByText(CAU_BUOC_DOI_MK)).toHaveClass("sr-only")
    await choTruyVanXong(qc, waitFor)
    expect(screen.queryByRole("button", { name: MENU_RETRY_TEXT })).toBeNull()
  })

  it("F-L2-24d mọi lối dẫn tới mục menu (thanh bên, thanh dưới, lối tắt đầu trang, Ctrl+K, Trang gần đây) ⇒ KHÔNG lộ mục nào", async () => {
    useUIStore.setState({ isSidebarCollapsed: true }) // thanh dưới di động chỉ vẽ khi thanh bên thu gọn
    ganTrangGanDay(["/leads/12", "/notifications", "/settings"])
    datNguoiTrongKho(nguoiThu(7, "admin"))
    datDuong("/settings")
    mocMenuMayChu({ kieu: "ma", ma: 403, than: THAN_BUOC_DOI_MK })
    const qc = dungQc()
    const { container } = render(
      <QueryClientProvider client={qc}>
        <TooltipProvider>
          <AppSidebar />
          <MobileBottomNav />
          <Header />
          <DoTimNhanh tu="lead" />
          <DoGanDay />
          <DoMenu />
        </TooltipProvider>
      </QueryClientProvider>,
    )
    await waitFor(() =>
      expect(screen.getByTestId("do-menu")).toHaveAttribute("data-trang-thai", "password_change_required"),
    )
    // Mốc dương: trang tài khoản (không thuộc mục menu) vẫn hiện ở "Trang gần đây" ⇒ danh sách đã nạp + đã lọc.
    await waitFor(() => expect(muc("gan-day")).toContain("/settings"))
    await choTruyVanXong(qc, waitFor)
    expect(screen.getByTestId("do-menu")).toHaveAttribute("data-hrefs", "")
    for (const h of ["/leads", "/admin/users", "/admin/policies", "/finance/invoices"]) {
      expect(container.querySelector(`a[href="${h}"]`)).toBeNull()
    }
    expect(muc("tim-nhanh")).toEqual([])
    expect(muc("gan-day")).toEqual(["/settings"])
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// F-L2-16a…f — S1…S6
// ---------------------------------------------------------------------------------------------------------------------------------

describe("F-L2-16a…f — các bề mặt dẫn đường (S1…S6) theo máy chủ", () => {
  it("F-L2-16a S1 thanh bên: máy chủ bỏ /leads ⇒ không mục 'Danh sách lead'; trả ⇒ có, href /leads", async () => {
    await chayHaiNua({
      vai: "manager",
      duong: "/dashboard",
      bo: ["/leads"],
      ve: () => <AppSidebar />,
      moc: () => waitFor(() => expect(document.querySelector('a[href="/notifications"]')).not.toBeNull()),
      am: () => {
        expect(document.querySelector('a[href="/leads"]')).toBeNull()
      },
      duongTinh: () => {
        const a = document.querySelector('a[href="/leads"]')
        expect(a).not.toBeNull()
        expect(a).toHaveTextContent("Danh sách lead")
      },
    })
  })

  it("F-L2-16b S2 thanh dưới di động: bỏ /leads ⇒ không ô 'Lead', ô 'Tài khoản' vẫn còn; trả ⇒ ô 'Lead' href /leads", async () => {
    useUIStore.setState({ isSidebarCollapsed: true })
    await chayHaiNua({
      vai: "manager",
      duong: "/dashboard",
      bo: ["/leads"],
      ve: () => <MobileBottomNav />,
      moc: () => waitFor(() => expect(document.querySelector('a[href="/profile"]')).not.toBeNull()),
      am: () => {
        expect(document.querySelector('a[href="/leads"]')).toBeNull()
        expect(document.querySelector('a[href="/profile"]')).toHaveTextContent("Tài khoản")
      },
      duongTinh: () => {
        expect(document.querySelector('a[href="/leads"]')).toHaveTextContent("Lead")
      },
    })
  })

  it("F-L2-16c S3/A13 lối tắt đầu trang: bỏ /leads ⇒ không 'Lead' (lối 'Người dùng' còn lại vẫn hiện); trả ⇒ 'Lead' href /leads", async () => {
    await chayHaiNua({
      vai: "manager",
      duong: "/dashboard",
      bo: ["/leads"],
      ve: () => <Header />,
      // Mốc "menu đã nạp xong": lối 'Người dùng' (có ở cả hai nửa). Trước owner 05-12 (a) mốc là 'Bảng điều khiển', nhưng Quản lý
      // không còn mục `/dashboard` (menu tĩnh đã gỡ cùng máy chủ) nên lối ấy không bao giờ hiện cho vai này.
      moc: () =>
        waitFor(() =>
          expect(within(screen.getByRole("navigation", { name: "Lối tắt" })).getByRole("link", { name: "Người dùng" })).toBeInTheDocument(),
        ),
      am: () => {
        const nav = screen.getByRole("navigation", { name: "Lối tắt" })
        expect(within(nav).queryByRole("link", { name: "Lead" })).toBeNull()
        expect(within(nav).getByRole("link", { name: "Người dùng" })).toHaveAttribute("href", "/admin/users")
      },
      duongTinh: () => {
        const nav = screen.getByRole("navigation", { name: "Lối tắt" })
        expect(within(nav).getByRole("link", { name: "Lead" })).toHaveAttribute("href", "/leads")
      },
    })
  })

  it("F-L2-16d S4 Ctrl+K gõ 'lead': bỏ /leads ⇒ không ra /leads (vẫn ra /leads/pipeline); trả ⇒ có /leads", async () => {
    await chayHaiNua({
      vai: "manager",
      duong: "/dashboard",
      bo: ["/leads"],
      ve: () => <DoTimNhanh tu="lead" />,
      moc: () => waitFor(() => expect(muc("tim-nhanh")).toContain("/leads/pipeline")),
      am: () => {
        expect(muc("tim-nhanh")).not.toContain("/leads")
      },
      duongTinh: () => {
        expect(muc("tim-nhanh")).toContain("/leads")
      },
    })
  })

  it("F-L2-16e S5 'Trang gần đây' /leads/12 + /notifications: bỏ /leads ⇒ chỉ còn /notifications; trả ⇒ cả hai", async () => {
    await chayHaiNua({
      vai: "officer",
      duong: "/dashboard",
      bo: ["/leads"],
      ve: () => {
        ganTrangGanDay(["/leads/12", "/notifications"])
        return <DoGanDay />
      },
      moc: () => waitFor(() => expect(muc("gan-day")).toContain("/notifications")),
      am: () => {
        expect(muc("gan-day")).toEqual(["/notifications"])
      },
      duongTinh: () => {
        expect(muc("gan-day")).toEqual(["/leads/12", "/notifications"])
      },
    })
  })

  it("F-L2-16f S6 vụn bánh mì ở /leads/12: bỏ /leads ⇒ vụn 'Danh sách lead' là chữ thường; trả ⇒ <a href=/leads>", async () => {
    await chayHaiNua({
      vai: "officer",
      duong: "/leads/12",
      bo: ["/leads"],
      ve: () => <Breadcrumbs />,
      moc: () => screen.findByRole("navigation", { name: "Breadcrumb" }),
      am: () => {
        const o = oVun("/leads/12", "/leads")
        expect(o).toHaveTextContent("Danh sách lead")
        expect(o.querySelector("a")).toBeNull()
      },
      duongTinh: () => {
        expect(oVun("/leads/12", "/leads").querySelector("a")).toHaveAttribute("href", "/leads")
      },
    })
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// F-L2-16g…k — bảng điều khiển quản trị (A1…A6)
// ---------------------------------------------------------------------------------------------------------------------------------

const veBangQuanTri = (vai: string) => () => (
  <DashboardClient initialUser={nguoiThu(7, vai) as never} initialStats={THONG_KE_NGUOI_DUNG as never} />
)
const mocBangQuanTri = () => screen.findByText("Thao Tác Nhanh")

describe("F-L2-16g…k — lối tắt ở bảng điều khiển quản trị", () => {
  it("F-L2-16g A1 Admin ở /dashboard: bỏ /admin/users ⇒ không 'Quản Lý Người Dùng'; trả ⇒ liên kết /admin/users", async () => {
    await chayHaiNua({
      vai: "admin",
      duong: "/dashboard",
      bo: ["/admin/users"],
      ve: veBangQuanTri("admin"),
      moc: mocBangQuanTri,
      am: () => kiemKhongCoChu("Quản Lý Người Dùng"),
      duongTinh: () => kiemChuLaLienKet("Quản Lý Người Dùng", "/admin/users"),
    })
  })

  // L3b: giao diện không còn luật vai theo mục ⇒ ô "vai che dù máy chủ trả" (Quản lý) đổi thành "theo máy chủ": máy chủ trả bản
  // chụp Quản lý (không có /admin/policies) ⇒ không thấy; máy chủ (giả) trả cả /admin/policies ⇒ thấy (khu quản trị mở cho Quản lý).
  it.each([
    { ma: "quan-ly-ban-chup", vai: "manager", hrefs: hrefChup("manager"), bo: [] as string[], thay: false },
    { ma: "quan-ly-may-chu-tra", vai: "manager", hrefs: undefined, bo: [] as string[], thay: true },
    { ma: "admin-bo", vai: "admin", hrefs: undefined, bo: ["/admin/policies"], thay: false },
    { ma: "admin-co", vai: "admin", hrefs: undefined, bo: [] as string[], thay: true },
  ])("F-L2-16h[$ma] A2 'Quản Lý Chính Sách' (/admin/policies): theo danh sách máy chủ (L3b)", async (ca) => {
    const { qc } = moTrang({ vai: ca.vai, duong: "/dashboard", hrefs: ca.hrefs, bo: ca.bo, ve: veBangQuanTri(ca.vai) })
    await choMenuSan(qc)
    await mocBangQuanTri()
    await choTruyVanXong(qc, waitFor)
    if (ca.thay) kiemChuLaLienKet("Quản Lý Chính Sách", "/admin/policies")
    else kiemKhongCoChu("Quản Lý Chính Sách")
  })

  it("F-L2-16i A3 bỏ /admin/audit-logs ⇒ không 'Nhật Ký Hoạt Động'; trả ⇒ liên kết /admin/audit-logs", async () => {
    await chayHaiNua({
      vai: "admin",
      duong: "/dashboard",
      bo: ["/admin/audit-logs"],
      ve: veBangQuanTri("admin"),
      moc: mocBangQuanTri,
      am: () => kiemKhongCoChu("Nhật Ký Hoạt Động"),
      duongTinh: () => kiemChuLaLienKet("Nhật Ký Hoạt Động", "/admin/audit-logs"),
    })
  })

  it.each([
    { ma: "A4", chu: "Giám Sát Hệ Thống" },
    { ma: "A6", chu: "Xem chi tiết" },
  ])("F-L2-16j[$ma] bỏ /admin/monitoring ⇒ không '$chu'; trả ⇒ liên kết /admin/monitoring", async (ca) => {
    await chayHaiNua({
      vai: "admin",
      duong: "/dashboard",
      bo: ["/admin/monitoring"],
      ve: veBangQuanTri("admin"),
      moc: async () => {
        await mocBangQuanTri()
        await screen.findByText("Máy chủ API") // thẻ trạng thái hệ thống đã tải xong
      },
      am: () => kiemKhongCoChu(ca.chu),
      duongTinh: () => kiemChuLaLienKet(ca.chu, "/admin/monitoring"),
    })
  })

  it("F-L2-16k A5 bỏ /dashboard/officer ⇒ không 'Officer Dashboard'; trả ⇒ liên kết /dashboard/officer", async () => {
    await chayHaiNua({
      vai: "admin",
      duong: "/dashboard",
      bo: ["/dashboard/officer"],
      ve: veBangQuanTri("admin"),
      moc: mocBangQuanTri,
      am: () => kiemKhongCoChu("Officer Dashboard"),
      duongTinh: () => kiemChuLaLienKet("Officer Dashboard", "/dashboard/officer"),
    })
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// F-L2-16l, m, o, p — thông báo, nhịp hẹn, tab học phí, bảng tiến trình lead
// ---------------------------------------------------------------------------------------------------------------------------------

describe("F-L2-16l…p — lối tắt rải rác", () => {
  // Gói 403 chuông (owner 08-12): nửa âm ĐỔI NGHĨA — trước đây bỏ /notifications chỉ làm mất dòng "Xem tất cả thông báo" (chuông
  // và danh sách vẫn hiện, vẫn gọi API); nay máy chủ bỏ mục ⇒ KHÔNG có chuông (cổng ở mức thành phần, `useNotificationsAccess`).
  it("F-L2-16l A7 chuông: bỏ /notifications ⇒ không vẽ chuông; trả ⇒ mở chuông thấy thông báo + liên kết 'Xem tất cả thông báo' /notifications", async () => {
    await chayHaiNua({
      vai: "officer",
      duong: "/dashboard/officer",
      bo: ["/notifications"],
      ve: () => <NotificationDropdown />,
      am: () => {
        expect(screen.queryByRole("button", { name: "Thông báo" })).toBeNull()
        kiemKhongCoChu("Xem tất cả thông báo")
      },
      duongTinh: async () => {
        fireEvent.keyDown(screen.getByRole("button", { name: "Thông báo" }), { key: "Enter" })
        await screen.findByText("Thông báo thử 901")
        kiemChuLaLienKet("Xem tất cả thông báo", "/notifications")
      },
    })
  })

  it("F-L2-16m A8 nhịp hẹn: bỏ /leads ⇒ không 'Mở danh sách lead', liên kết từng lịch hẹn /leads/41 vẫn còn (PV-1); trả ⇒ liên kết /leads", async () => {
    await chayHaiNua({
      vai: "officer",
      duong: "/dashboard/officer",
      bo: ["/leads"],
      ve: () => <ReminderBody />,
      moc: () => screen.findAllByRole("link", { name: "Mở lead" }),
      am: () => {
        expect(lienKetChua("Mở danh sách lead")).toBeNull()
        for (const a of screen.getAllByRole("link", { name: "Mở lead" })) expect(a).toHaveAttribute("href", "/leads/41")
      },
      duongTinh: () => {
        expect(lienKetChua("Mở danh sách lead")).toHaveAttribute("href", "/leads")
      },
    })
  })

  it("F-L2-16o A11 tab Học phí: bỏ /finance ⇒ chữ 'Finance' thường; trả ⇒ liên kết /finance", async () => {
    await chayHaiNua({
      vai: "accountant",
      duong: "/admissions/178",
      bo: ["/finance"],
      ve: () => <TuitionTab profile={HO_SO_178 as never} />,
      moc: () => screen.findByText("Chưa tính học phí"),
      am: () => {
        const chu = screen.getByText("Finance")
        expect(chu.closest("a")).toBeNull()
      },
      duongTinh: () => {
        expect(screen.getByRole("link", { name: "Finance" })).toHaveAttribute("href", "/finance")
      },
    })
  })

  it("F-L2-16p A12 ở /leads/pipeline: bỏ /leads ⇒ không 'Quay lại Leads'; trả ⇒ liên kết /leads", async () => {
    await chayHaiNua({
      vai: "officer",
      duong: "/leads/pipeline",
      bo: ["/leads"],
      ve: () => <LeadPipelineClient initialData={PIPELINE_TRONG as never} />,
      moc: () => screen.findByText("Bảng Pipeline"),
      am: () => {
        expect(screen.queryByRole("link", { name: "Quay lại Leads" })).toBeNull()
      },
      duongTinh: () => {
        expect(screen.getByRole("link", { name: "Quay lại Leads" })).toHaveAttribute("href", "/leads")
      },
    })
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// F-L2-16q, F-L2-23, F-L2-24 — tổng quan tài chính (A9a…A9g)
// ---------------------------------------------------------------------------------------------------------------------------------

interface LoiTaiChinh {
  ma: string
  href: string
  /** `an`: lối biến mất; `the`: thẻ số giữ số nhưng thôi là liên kết. */
  kieu: "an" | "the"
  chu: string
  so?: string
  tim?: () => HTMLElement | null
}

const LOI_TAI_CHINH: LoiTaiChinh[] = [
  { ma: "A9a", kieu: "an", chu: "Tính phí mới", href: "/finance/fees?action=calculate", tim: () => lienKetDungChu("Tính phí mới") },
  { ma: "A9b", kieu: "the", chu: "Chờ xác minh", so: "17", href: "/finance/payments" },
  { ma: "A9c", kieu: "the", chu: "Hóa đơn quá hạn", so: "23", href: "/finance/invoices?tab=overdue" },
  {
    ma: "A9d",
    kieu: "an",
    chu: "Tính học phí cho hồ sơ đã duyệt",
    href: "/finance/fees?action=calculate",
    tim: () => lienKetChua("Tính học phí cho hồ sơ đã duyệt"),
  },
  { ma: "A9e", kieu: "an", chu: "Xem danh sách phí", href: "/finance/fees", tim: () => lienKetChua("Xem danh sách phí") },
  { ma: "A9f", kieu: "an", chu: "Quản lý hóa đơn", href: "/finance/invoices", tim: () => lienKetChua("Quản lý hóa đơn") },
  { ma: "A9g", kieu: "an", chu: "Xác minh thanh toán", href: "/finance/payments", tim: () => lienKetChua("Xác minh thanh toán") },
]

function kiemThe(chu: string, so: string, href: string | null) {
  const tieuDe = screen.getByText(chu)
  expect(screen.getByText(so)).toBeInTheDocument()
  if (href === null) expect(tieuDe.closest("a")).toBeNull()
  else expect(tieuDe.closest("a")).toHaveAttribute("href", href)
}

const moTaiChinh = { vai: "accountant", duong: "/finance", ve: () => <FinanceDashboardClient />, moc: () => screen.findByText("17") }

describe("F-L2-16q — tổng quan tài chính: đích hiệu lực qua bí danh /finance/fees, /finance/payments ⇒ /finance/invoices", () => {
  it.each(LOI_TAI_CHINH)(
    "F-L2-16q[$ma] Kế toán ở /finance, máy chủ bỏ /finance/invoices ⇒ '$chu' mất / thôi là liên kết; trả ⇒ href gốc $href",
    async (ca) => {
      await chayHaiNua({
        ...moTaiChinh,
        bo: ["/finance/invoices"],
        am: () => {
          if (ca.kieu === "the") kiemThe(ca.chu, ca.so ?? "", null)
          else expect(ca.tim?.() ?? null).toBeNull()
        },
        duongTinh: () => {
          if (ca.kieu === "the") kiemThe(ca.chu, ca.so ?? "", ca.href)
          else expect(ca.tim?.() ?? null).toHaveAttribute("href", ca.href)
        },
      })
    },
  )
})

describe("F-L2-23 / F-L2-24 — mục cha hiện KHÔNG kéo theo mục con; bí danh giữ href gốc", () => {
  it("F-L2-23 máy chủ có /finance, không có /finance/invoices ⇒ thẻ 'Hóa đơn quá hạn' không là <a>; có cả hai ⇒ là <a>", async () => {
    await chayHaiNua({
      ...moTaiChinh,
      bo: ["/finance/invoices"],
      am: () => {
        expect(hrefsMenu()).toContain("/finance")
        expect(hrefsMenu()).not.toContain("/finance/invoices")
        kiemThe("Hóa đơn quá hạn", "23", null)
      },
      duongTinh: () => {
        kiemThe("Hóa đơn quá hạn", "23", "/finance/invoices?tab=overdue")
      },
    })
  })

  it.each([{ ma: "A9b" }, { ma: "A20" }])(
    "F-L2-24[$ma] bí danh: đích hiệu lực quyết định hiện / ẩn, liên kết vẫn mang href GỐC",
    async ({ ma }) => {
      if (ma === "A9b") {
        await chayHaiNua({
          ...moTaiChinh,
          bo: ["/finance/invoices"],
          am: () => kiemThe("Chờ xác minh", "17", null),
          duongTinh: () => kiemThe("Chờ xác minh", "17", "/finance/payments"),
        })
        return
      }
      await chayHaiNua({
        vai: "admin",
        duong: "/admin/pipeline",
        bo: ["/admin/organization"],
        ve: () => <AdminPipelineClient initialData={{ stages: [], statuses: [] }} />,
        moc: () => screen.findByText("Cấu Hình Pipeline"),
        am: () => {
          expect(screen.queryByRole("link", { name: "Quay lại Admin" })).toBeNull()
        },
        duongTinh: () => {
          expect(screen.getByRole("link", { name: "Quay lại Admin" })).toHaveAttribute("href", "/admin")
        },
      })
    },
  )
})

// ---------------------------------------------------------------------------------------------------------------------------------
// F-L2-16r, s — bảng Hiệu suất (A14, A15)
// ---------------------------------------------------------------------------------------------------------------------------------

describe("F-L2-16r…s — bảng Hiệu suất", () => {
  it("F-L2-16r A14 cán bộ ở /dashboard/officer: bỏ /leads ⇒ không nút 'Thêm Lead'; trả ⇒ nút, bấm ⇒ đi tới lead mới", async () => {
    await chayHaiNua({
      vai: "officer",
      duong: "/dashboard/officer",
      bo: ["/leads"],
      ve: () => <OfficerDashboardClient />,
      moc: () => screen.findByTestId("gia-workload"),
      am: () => {
        expect(screen.queryByRole("button", { name: /Thêm Lead/ })).toBeNull()
      },
      duongTinh: () => {
        fireEvent.click(screen.getByRole("button", { name: /Thêm Lead/ }))
        expect(dieuHuong.trang.pushed).toEqual(["/leads?nav_source=dashboard&action=create"])
      },
    })
  })

  type LoiHieuSuat = { ma: string; ve: () => ReactNode; moc: () => Promise<unknown>; am: () => void; duongTinh: () => void }

  const kiemDiLead = () => {
    expect(dieuHuong.trang.pushed).toHaveLength(1)
    expect(dieuHuong.trang.pushed[0].startsWith("/leads?")).toBe(true)
    expect(navTargetOf(dieuHuong.trang.pushed[0])).toBe("/leads")
  }

  const LOI_HIEU_SUAT: LoiHieuSuat[] = [
    {
      ma: "KPICardsGrid",
      ve: () => veTrongNgay(<KPICardsGrid kpis={kpisGia() as never} scope="personal" isPersonalView />),
      moc: () => screen.findByText("Leads đang xử lý"),
      am: () => {
        expect(screen.queryByRole("button", { name: "Leads đang xử lý: 12" })).toBeNull()
        expect(screen.getByText("Leads đang xử lý").closest("button")).toBeNull()
        expect(screen.getByText("12")).toBeInTheDocument()
      },
      duongTinh: () => {
        fireEvent.click(screen.getByRole("button", { name: "Leads đang xử lý: 12" }))
        kiemDiLead()
      },
    },
    {
      ma: "FunnelChart-507",
      ve: () => veTrongNgay(<FunnelChart funnel={PHEU as never} scope="personal" />),
      moc: () => screen.findByText("Phễu Pipeline"),
      am: () => {
        const nut = nutCotPheu("Tư vấn")
        expect(nut).toBeDisabled()
        const nutKetQua = screen
          .getAllByText("Nhập học")
          .map((el) => el.closest("button"))
          .filter((b): b is HTMLButtonElement => b !== null)
        expect(nutKetQua.length).toBeGreaterThan(0)
        for (const b of nutKetQua) expect(b).toBeDisabled()
        fireEvent.click(nut)
        expect(dieuHuong.trang.pushed).toEqual([])
      },
      duongTinh: () => {
        const nut = nutCotPheu("Tư vấn")
        expect(nut).toBeEnabled()
        fireEvent.click(nut)
        kiemDiLead()
        expect(dieuHuong.trang.pushed[0]).toContain("stage=st-2")
      },
    },
    {
      ma: "FunnelChart-1092",
      ve: () => veTrongNgay(<FunnelChart funnel={PHEU as never} suggestions={[GOI_Y_LEAD] as never} scope="personal" />),
      moc: () => screen.findByText(GOI_Y_LEAD.title),
      am: () => {
        expect(screen.queryByRole("button", { name: /Mở lead giai đoạn/ })).toBeNull()
      },
      duongTinh: () => {
        fireEvent.click(screen.getByRole("button", { name: /Mở lead giai đoạn/ }))
        kiemDiLead()
      },
    },
    {
      ma: "FunnelTable-218",
      ve: () => veTrongNgay(<FunnelTable funnel={PHEU as never} scope="personal" />),
      moc: () => screen.findByRole("button", { name: "Tư vấn" }),
      am: () => {
        expect(screen.getByRole("button", { name: "Tư vấn" })).toBeDisabled()
        const hangKetQua = screen.getByText("Nhập học").closest("tr")
        if (!hangKetQua) throw new Error("không thấy hàng kết quả 'Nhập học'")
        fireEvent.click(hangKetQua)
        expect(dieuHuong.trang.pushed).toEqual([])
      },
      duongTinh: () => {
        const nut = screen.getByRole("button", { name: "Tư vấn" })
        expect(nut).toBeEnabled()
        fireEvent.click(nut)
        kiemDiLead()
      },
    },
    {
      ma: "FunnelTable-569",
      ve: () => veTrongNgay(<FunnelTable funnel={PHEU as never} suggestions={[GOI_Y_LEAD] as never} scope="personal" />),
      moc: () => screen.findByText(GOI_Y_LEAD.title),
      am: () => {
        expect(screen.queryByRole("button", { name: /Mở lead giai đoạn/ })).toBeNull()
      },
      duongTinh: () => {
        fireEvent.click(screen.getByRole("button", { name: /Mở lead giai đoạn/ }))
        kiemDiLead()
      },
    },
  ]

  it.each(LOI_HIEU_SUAT)(
    "F-L2-16s[$ma] A15 bỏ /leads ⇒ thẻ / ô / gợi ý dẫn tới 'Danh sách lead' không bấm được hoặc không vẽ (số vẫn hiện); trả ⇒ bấm ⇒ /leads?…",
    async (ca) => {
      await chayHaiNua({ vai: "officer", duong: "/dashboard/officer", bo: ["/leads"], ...ca })
    },
  )

  it("F-L2-16s[PV-6] bỏ /leads ⇒ gợi ý dẫn tới trang drilldown (không thuộc mục menu) VẪN hiện ở biểu đồ lẫn bảng", async () => {
    const { qc } = moTrang({
      vai: "officer",
      duong: "/dashboard/officer",
      bo: ["/leads"],
      ve: () =>
        veTrongNgay(
          <>
            <FunnelChart funnel={PHEU as never} suggestions={[GOI_Y_TU_VAN] as never} scope="personal" />
            <FunnelTable funnel={PHEU as never} suggestions={[GOI_Y_TU_VAN] as never} scope="personal" />
          </>,
        ),
    })
    await choMenuSan(qc)
    await screen.findAllByText(GOI_Y_TU_VAN.title)
    await choTruyVanXong(qc, waitFor)
    expect(hrefsMenu()).not.toContain("/leads")
    const nut = screen.getAllByRole("button", { name: /Xem lượt tư vấn/ })
    expect(nut).toHaveLength(2)
    fireEvent.click(nut[0])
    expect(dieuHuong.trang.pushed).toHaveLength(1)
    expect(dieuHuong.trang.pushed[0].startsWith("/dashboard/drilldown/consultations?")).toBe(true)
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// F-L2-16t…x — chi tiết học phí, lần xét, Hội đồng, cấu hình pipeline (A16…A20)
// ---------------------------------------------------------------------------------------------------------------------------------

describe("F-L2-16t…x — lối quay về / liên kết sang trang khác", () => {
  it("F-L2-16t A16 ở /finance/fees/5?from=xyz: bỏ /finance/invoices ⇒ 'Quay lại' = lùi trình duyệt; trả ⇒ 'Quay lại Thu học phí' ⇒ /finance/invoices", async () => {
    await chayHaiNua({
      vai: "accountant",
      duong: "/finance/fees/5?from=xyz",
      bo: ["/finance/invoices"],
      ve: () => <FeeDetailClient feeId={5} />,
      moc: () => screen.findByText("Không thể tải thông tin học phí"),
      am: () => {
        expect(screen.queryByRole("button", { name: "Quay lại Thu học phí" })).toBeNull()
        fireEvent.click(screen.getByRole("button", { name: "Quay lại" }))
        expect(dieuHuong.trang.backs).toBe(1)
        expect(dieuHuong.trang.pushed).toEqual([])
      },
      duongTinh: () => {
        fireEvent.click(screen.getByRole("button", { name: "Quay lại Thu học phí" }))
        expect(dieuHuong.trang.pushed).toEqual(["/finance/invoices"])
        expect(dieuHuong.trang.backs).toBe(0)
      },
    })
  })

  const taoLanXetLoi = async () => {
    const dot = await screen.findByTestId("tao-dot")
    await waitFor(() => expect(within(dot).getAllByRole("option").length).toBeGreaterThan(1))
    fireEvent.change(dot, { target: { value: "7" } })
    await waitFor(() => expect(screen.getByTestId("tao-xac-nhan")).toBeEnabled())
    fireEvent.click(screen.getByTestId("tao-xac-nhan"))
    await screen.findByTestId("tao-loi")
  }

  it.each([
    {
      ma: "Create",
      duong: "/review-sessions",
      nam: 2027,
      vung: "tao-loi",
      lienKet: "tao-lien-ket-bang-chi-tieu",
      ve: () => <CreateReviewSessionDialog open onOpenChange={() => undefined} defaultYear={2026} allowListScope />,
      moc: taoLanXetLoi,
    },
    {
      ma: "Detail",
      duong: "/review-sessions/3",
      nam: 2026,
      vung: "lan-xet-bang-chi-tieu",
      lienKet: "lan-xet-lien-ket-bang-chi-tieu",
      ve: () => <ReviewSessionDetailClient sessionId={3} />,
      moc: () => screen.findByTestId("lan-xet-tieu-de"),
    },
  ])(
    "F-L2-16u[$ma] A17 Admin: bỏ /quota-tables ⇒ 'Mở Bảng chỉ tiêu năm $nam' là chữ thường; trả ⇒ <a href=/quota-tables?year=$nam>",
    async (ca) => {
      await chayHaiNua({
        vai: "admin",
        duong: ca.duong,
        bo: ["/quota-tables"],
        ve: ca.ve,
        moc: ca.moc,
        am: () => {
          const vung = screen.getByTestId(ca.vung)
          expect(within(vung).queryByTestId(ca.lienKet)).toBeNull()
          expect(within(vung).getByText(quotaTableLinkLabel(ca.nam)).closest("a")).toBeNull()
        },
        duongTinh: () => {
          const a = screen.getByTestId(ca.lienKet)
          expect(a.tagName).toBe("A")
          expect(a).toHaveAttribute("href", quotaTableHref(ca.nam))
          expect(a).toHaveTextContent(quotaTableLinkLabel(ca.nam))
        },
      })
    },
  )

  it("F-L2-16v A18 lỗi PRIORITY_RATE_NOT_CONFIGURED: bỏ /admin/priority-config ⇒ 'Cấu hình Ưu tiên' chữ thường; trả ⇒ liên kết", async () => {
    await chayHaiNua({
      vai: "admin",
      duong: "/review-sessions/3",
      bo: ["/admin/priority-config"],
      ve: () => <ReviewRunTrackerBand sessionId={3} phase={LOI_UU_TIEN as never} runButton="Kiểm hồ sơ" onRetry={() => undefined} />,
      moc: () => screen.findByTestId("kiem-loi"),
      am: () => {
        const loi = screen.getByTestId("kiem-loi")
        expect(within(loi).queryByTestId("kiem-lien-ket-uu-tien")).toBeNull()
        expect(within(loi).getByText(PRIORITY_CONFIG_LABEL).closest("a")).toBeNull()
      },
      duongTinh: () => {
        expect(screen.getByTestId("kiem-lien-ket-uu-tien")).toHaveAttribute("href", PRIORITY_CONFIG_HREF)
      },
    })
  })

  it("F-L2-16w A19 cờ Hội đồng bật: bỏ /admin/council-documents ⇒ không nút 'Dựng văn bản Hội đồng'; trả ⇒ nút, bấm ⇒ trang dựng", async () => {
    mocCoHoiDongDu()
    await chayHaiNua({
      vai: "admin",
      duong: "/admissions",
      bo: ["/admin/council-documents"],
      ve: () => <CouncilHandoffButton profile={[{ id: 31, academic_year: 2026 }]} />,
      am: () => {
        expect(screen.queryByTestId("dung-van-ban-hoi-dong")).toBeNull()
      },
      duongTinh: () => {
        fireEvent.click(screen.getByTestId("dung-van-ban-hoi-dong"))
        expect(dieuHuong.trang.pushed).toEqual([BUILD_DOCUMENT_PATH])
      },
    })
  })

  it("F-L2-16x A20 ở /admin/pipeline: bỏ /admin/organization ⇒ không 'Quay lại Admin'; trả ⇒ liên kết /admin", async () => {
    await chayHaiNua({
      vai: "admin",
      duong: "/admin/pipeline",
      bo: ["/admin/organization"],
      ve: () => <AdminPipelineClient initialData={{ stages: [], statuses: [] }} />,
      moc: () => screen.findByText("Cấu Hình Pipeline"),
      am: () => {
        expect(screen.queryByRole("link", { name: "Quay lại Admin" })).toBeNull()
      },
      duongTinh: () => {
        expect(screen.getByRole("link", { name: "Quay lại Admin" })).toHaveAttribute("href", "/admin")
      },
    })
  })
})

// ---------------------------------------------------------------------------------------------------------------------------------
// F-L2-21a…c — vụn bánh mì của trang con
// ---------------------------------------------------------------------------------------------------------------------------------

describe("F-L2-21 — vụn bánh mì theo mục sở hữu (matchPath) và bí danh", () => {
  const TRANG_KPI = "/admin/kpi-planning/3"

  it("F-L2-21a ở /admin/kpi-planning/3, máy chủ bỏ /admin/kpi-hub ⇒ vụn /admin/kpi-planning là chữ thường", async () => {
    const { qc } = moTrang({ vai: "admin", duong: TRANG_KPI, bo: ["/admin/kpi-hub"], ve: () => <Breadcrumbs /> })
    await choMenuSan(qc)
    await screen.findByRole("navigation", { name: "Breadcrumb" })
    expect(hrefsMenu()).not.toContain("/admin/kpi-hub")
    const o = oVun(TRANG_KPI, "/admin/kpi-planning")
    expect(o.textContent?.trim()).not.toBe("")
    expect(o.querySelector("a")).toBeNull()
  })

  it("F-L2-21b đối chứng: máy chủ trả /admin/kpi-hub ⇒ vụn /admin/kpi-planning là <a href=/admin/kpi-planning>", async () => {
    const { qc } = moTrang({ vai: "admin", duong: TRANG_KPI, ve: () => <Breadcrumbs /> })
    await choMenuSan(qc)
    await screen.findByRole("navigation", { name: "Breadcrumb" })
    expect(oVun(TRANG_KPI, "/admin/kpi-planning").querySelector("a")).toHaveAttribute("href", "/admin/kpi-planning")
  })

  // L3b: Quản lý qua lớp đường thấy được khu quản trị ⇒ "vụn /admin là chữ thường" nay do MÁY CHỦ: bản chụp Quản lý không có
  // /admin/organization (đích bí danh của /admin) và không có /dashboard.
  it("F-L2-21c Quản lý (máy chủ trả bản chụp): vụn /admin (bí danh ⇒ /admin/organization, máy chủ không trả) là chữ thường; vụn đầu /dashboard vẫn là <a> dù máy chủ không trả /dashboard (PV-4)", async () => {
    const { qc } = moTrang({ vai: "manager", duong: TRANG_KPI, hrefs: hrefChup("manager"), ve: () => <Breadcrumbs /> })
    await choMenuSan(qc)
    await screen.findByRole("navigation", { name: "Breadcrumb" })
    // Mốc dương: mục sở hữu trang (kpi-hub) đang hiện với Quản lý ⇒ vụn của nó là liên kết.
    expect(oVun(TRANG_KPI, "/admin/kpi-planning").querySelector("a")).toHaveAttribute("href", "/admin/kpi-planning")
    expect(oVun(TRANG_KPI, "/admin").querySelector("a")).toBeNull()
    expect(oVun(TRANG_KPI, "/dashboard").querySelector("a")).toHaveAttribute("href", "/dashboard")
  })
})
