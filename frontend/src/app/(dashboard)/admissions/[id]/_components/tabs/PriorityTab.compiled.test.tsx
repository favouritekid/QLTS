/**
 * Tab "Trình độ & Ưu tiên" chạy QUA React Compiler như bản dựng production (project `react-compiler` ở
 * vitest.config.ts). Lỗi đã gặp: đổi trình độ hay tick đối tượng ưu tiên mà phần tính thử khu vực và thẻ minh
 * chứng đứng yên tới khi lưu. `PriorityTab.test.tsx` chạy mã chưa biên dịch nên không thấy.
 */
import { beforeEach, describe, expect, it, vi } from "vitest"
import { act, render, screen } from "@testing-library/react"
import { FormProvider, useForm, type UseFormReturn } from "react-hook-form"
import * as React from "react"

import type { PreviewPriorityKvRequest } from "@/lib/api/priority-kv"
import type { AdmissionProfileResponse, AdmissionProfileUpdateInput } from "@/lib/zod/admissions"
import { PriorityTab } from "./PriorityTab"

vi.mock("../priority/ApplicableCircularCard", () => ({ ApplicableCircularCard: () => null }))
vi.mock("../priority/EngineResultCard", () => ({ EngineResultCard: () => null }))
vi.mock("../priority/PriorityHeaderBanner", () => ({ PriorityHeaderBanner: () => null }))
vi.mock("../priority/PriorityInputsSection", () => ({ PriorityInputsSection: () => null }))
vi.mock("../priority/PrioritySummaryPanel", () => ({ PrioritySummaryPanel: () => null }))
vi.mock("../PriorityOverrideDialog", () => ({ PriorityOverrideDialog: () => null }))
vi.mock("../priority/UtEvidenceCards", () => ({
  UtEvidenceCards: ({ formCodes }: { formCodes?: string[] | null }) => (
    <output data-testid="ut-codes">{(formCodes ?? []).join(",")}</output>
  ),
}))
vi.mock("@/lib/hooks/use-preview-priority-kv", () => ({
  usePreviewPriorityKv: (_profileId: number, body: PreviewPriorityKvRequest) => {
    previewBodies.push(body)
    return { data: undefined }
  },
}))

const previewBodies: PreviewPriorityKvRequest[] = []
const lastPreview = () => previewBodies[previewBodies.length - 1]

const PROFILE = { id: 1, status: "draft", version: 1, permissions: {} } as unknown as AdmissionProfileResponse

let form: UseFormReturn<AdmissionProfileUpdateInput>

// Trang cha không được biên dịch, như AdmissionDetailClient (xem AcademicHistoryTab.compiled.test.tsx).
function ProfilePage() {
  "use no memo"
  const hostForm = useForm<AdmissionProfileUpdateInput>({
    defaultValues: {
      cultural_education_level: "graduated_thcs",
      vocational_qualification: null,
      permanent_commune_code: "001",
      academic_history: [],
      priority_object_codes: [],
    } as unknown as AdmissionProfileUpdateInput,
  })
  React.useEffect(() => {
    form = hostForm
  }, [hostForm])
  return (
    <FormProvider {...hostForm}>
      <PriorityTab form={hostForm} profile={PROFILE} isEditable onNavigateToDocuments={() => {}} />
    </FormProvider>
  )
}

describe("PriorityTab sau khi biên dịch", () => {
  beforeEach(() => {
    previewBodies.length = 0
  })

  it("đổi trình độ văn hoá ⇒ phần tính thử khu vực nhận giá trị mới", () => {
    render(<ProfilePage />)
    expect(lastPreview().cultural_education_level).toBe("graduated_thcs")
    act(() => {
      form.setValue("cultural_education_level", "graduated_thpt", { shouldDirty: true })
    })
    expect(lastPreview().cultural_education_level).toBe("graduated_thpt")
  })

  it("đổi quá trình học ⇒ phần tính thử nhận dòng mới", () => {
    render(<ProfilePage />)
    act(() => {
      form.setValue(
        "academic_history",
        [{ school_id: 1057, school_name: "Trường THPT Hồng Đức", level: "THPT", year_from: 2017, year_to: 2018, grade_to: 12, gpa: null }],
        { shouldDirty: true },
      )
    })
    expect(lastPreview().academic_history).toHaveLength(1)
  })

  it("tick đối tượng ưu tiên ⇒ thẻ minh chứng nhận mã ngay, không chờ lưu", () => {
    render(<ProfilePage />)
    act(() => {
      form.setValue("priority_object_codes", ["01"], { shouldDirty: true })
    })
    expect(screen.getByTestId("ut-codes")).toHaveTextContent("01")
  })
})
