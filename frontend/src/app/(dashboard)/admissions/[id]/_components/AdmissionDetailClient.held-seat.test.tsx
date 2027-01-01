/**
 * Trang hồ sơ phải thật sự GẮN dòng "Đang giữ chỗ ở lần xét …": `HeldSeatNotice.test.tsx` chỉ dựng riêng thành phần ấy nên gỡ nó khỏi
 * trang vẫn xanh. Ở đây chạy thật hook dữ liệu của trang, lớp dựng dữ liệu hiển thị và thông báo; khung trang và các tab thay bằng ruột rỗng.
 */
import type { ReactNode } from "react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { admissionsApi } from "@/lib/api/admissions"
import type { AdmissionProfileResponse } from "@/lib/zod/admissions"

import { AdmissionDetailClient } from "./AdmissionDetailClient"

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }) }))
vi.mock("@/lib/api/admissions", async (importOriginal) => {
  const original = await importOriginal<typeof import("@/lib/api/admissions")>()
  return { ...original, admissionsApi: { ...original.admissionsApi, getAdmission: vi.fn() } }
})
vi.mock("./layout/AdmissionLayout", () => ({ AdmissionLayout: ({ children }: { children: ReactNode }) => <main>{children}</main> }))
vi.mock("./AdmissionActions", () => ({ AdmissionActions: () => null }))
vi.mock("./tabs/PersonalInfoTab", () => ({ PersonalInfoTab: () => null }))
vi.mock("./tabs/FamilyTab", () => ({ FamilyTab: () => null }))
vi.mock("./tabs/AcademicHistoryTab", () => ({ AcademicHistoryTab: () => null }))
vi.mock("./tabs/PriorityTab", () => ({ PriorityTab: () => null }))
vi.mock("./tabs/ScoresTab", () => ({ ScoresTab: () => null }))
vi.mock("./tabs/DocumentsTab", () => ({ DocumentsTab: () => null }))
vi.mock("./tabs/TuitionTab", () => ({ TuitionTab: () => null }))
vi.mock("./tabs/FinalizeTab", () => ({ FinalizeTab: () => null }))

const getAdmission = vi.mocked(admissionsApi.getAdmission)

const profile = (over: Partial<AdmissionProfileResponse> = {}) =>
  ({
    id: 7,
    lead_id: 70,
    status: "submitted",
    version: 1,
    permissions: {},
    available_actions: [],
    held_by_review_session: null,
    ...over,
  }) as unknown as AdmissionProfileResponse

const HELD = { session_id: 71, seq_no: 3, academic_year: 2026 }

function openPage(initialData: AdmissionProfileResponse) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queryClient}>
      <AdmissionDetailClient profileId={7} initialData={initialData} />
    </QueryClientProvider>,
  )
}

describe("Trang hồ sơ của em đang giữ chỗ", () => {
  beforeEach(() => getAdmission.mockReset())

  it("lần xét vừa khoá ⇒ trang tải lại là hiện thông báo", async () => {
    getAdmission.mockResolvedValue(profile({ held_by_review_session: HELD }))
    openPage(profile())
    expect(screen.queryByTestId("dang-giu-cho")).toBeNull()
    expect(await screen.findByTestId("dang-giu-cho")).toHaveTextContent("Đang giữ chỗ ở lần xét số 3 năm 2026")
  })

  it("lần xét vừa mở khoá ⇒ thông báo tự mất", async () => {
    getAdmission.mockResolvedValue(profile())
    openPage(profile({ held_by_review_session: HELD }))
    expect(screen.getByTestId("dang-giu-cho")).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByTestId("dang-giu-cho")).toBeNull())
  })
})
