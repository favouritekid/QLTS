/**
 * Màn lỗi chung (error boundary) — bảng câu chữ nhóm 4 (4.1–4.10, owner duyệt nguyên bảng 26-11) + R4 (owner 26-11: KHÔNG in câu
 * kỹ thuật `error.message`, chỉ câu tiếng Việt + "Mã lỗi" khi có; câu kỹ thuật vẫn ghi nhật ký).
 *
 * Khoá:
 *  - từng màn: đúng tiêu đề / dòng dưới / nút (nguyên văn);
 *  - lỗi mang chữ kỹ thuật bí mật ⇒ chữ ấy KHÔNG có trong DOM ở MỌI màn (kể cả nhánh 4.2 và màn Lead có câu dự phòng);
 *  - "Mã lỗi: {digest}" chỉ khi có digest; console.error vẫn nhận lỗi gốc;
 *  - 4.2 quyết theo mã trạng thái có cấu trúc (axios 403), KHÔNG theo chữ tiếng Anh "permission" trong câu lỗi;
 *  - MỌI tệp `error.tsx` dưới `src/app` đều nằm trong bảng ca dưới đây (thêm màn lỗi mới mà không thêm ca ⇒ ĐỎ).
 *
 * Biến thể phá dự kiến: màn Lead trả `error.message || LEADS_GENERIC_MESSAGE` (khuôn cũ) ⇒ ca R4 của màn Lead ĐỎ.
 */
import fs from "node:fs"
import path from "node:path"

import { AxiosError, AxiosHeaders, type InternalAxiosRequestConfig } from "axios"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import type { ComponentType } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import AdminError from "@/app/(dashboard)/admin/error"
import AdmissionDetailError from "@/app/(dashboard)/admissions/[id]/error"
import AdmissionsError from "@/app/(dashboard)/admissions/error"
import DashboardError from "@/app/(dashboard)/error"
import LeadsError from "@/app/(dashboard)/leads/error"
import NotificationsError from "@/app/(dashboard)/notifications/error"
import ProfileError from "@/app/(dashboard)/profile/error"
import SettingsError from "@/app/(dashboard)/settings/error"
import GlobalError from "@/app/error"

import { isPermissionDeniedError } from "./messages"

type ErrorProps = { error: Error & { digest?: string }; reset: () => void }

interface Ca {
  /** đường dẫn tệp tương đối `src/` */
  tep: string
  Man: ComponentType<ErrorProps>
  tieuDe: string
  dong: string
  nut: string[]
}

const CA: Ca[] = [
  {
    tep: "app/(dashboard)/admin/error.tsx",
    Man: AdminError,
    tieuDe: "Không tải được trang quản trị",
    dong: "Vui lòng thử lại.",
    nut: ["Thử lại", "Về trang chính"],
  },
  {
    tep: "app/(dashboard)/admissions/error.tsx",
    Man: AdmissionsError,
    tieuDe: "Không tải được danh sách hồ sơ",
    dong: "Vui lòng thử lại.",
    nut: ["Thử lại", "Về trang chính"],
  },
  {
    tep: "app/(dashboard)/error.tsx",
    Man: DashboardError,
    tieuDe: "Không tải được trang",
    dong: "Có thể chỉ là lỗi tạm thời. Vui lòng thử lại.",
    nut: ["Thử lại", "Tải lại trang"],
  },
  {
    tep: "app/error.tsx",
    Man: GlobalError,
    tieuDe: "Đã có lỗi xảy ra",
    dong: "Vui lòng thử lại hoặc quay về trang chính.",
    nut: ["Thử lại", "Về trang chính"],
  },
  {
    tep: "app/(dashboard)/notifications/error.tsx",
    Man: NotificationsError,
    tieuDe: "Lỗi Thông Báo",
    dong: "Không thể tải thông báo. Vui lòng thử lại.",
    nut: ["Thử lại", "Tải lại trang"],
  },
  {
    tep: "app/(dashboard)/profile/error.tsx",
    Man: ProfileError,
    tieuDe: "Lỗi hồ sơ cá nhân",
    dong: "Không thể tải thông tin hồ sơ. Vui lòng thử lại.",
    nut: ["Thử lại", "Tải lại trang"],
  },
  {
    tep: "app/(dashboard)/settings/error.tsx",
    Man: SettingsError,
    tieuDe: "Lỗi Cài Đặt",
    dong: "Không thể tải dữ liệu cài đặt. Vui lòng thử lại.",
    nut: ["Thử lại", "Tải lại trang"],
  },
  {
    tep: "app/(dashboard)/leads/error.tsx",
    Man: LeadsError,
    tieuDe: "Không thể tải dữ liệu",
    dong: "Đã xảy ra lỗi không mong muốn khi tải danh sách lead.",
    nut: ["Thử lại", "Về trang chính"],
  },
  {
    // Màn có sẵn, không thuộc bảng nhóm 4 và vốn không in câu kỹ thuật — chỉ khoá R4.
    tep: "app/(dashboard)/admissions/[id]/error.tsx",
    Man: AdmissionDetailError,
    tieuDe: "Đã xảy ra lỗi!",
    dong: "Không thể tải thông tin hồ sơ tuyển sinh.",
    nut: ["Tải lại trang", "Thử lại"],
  },
]

const BI_MAT = "secret internal text"

let consoleError: { mock: { calls: unknown[][] }; mockRestore: () => void }

beforeEach(() => {
  consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined)
})
afterEach(() => {
  cleanup()
  consoleError.mockRestore()
})

function loiCoDigest(message: string, digest?: string): Error & { digest?: string } {
  const e = new Error(message) as Error & { digest?: string }
  if (digest !== undefined) e.digest = digest
  return e
}

function loiAxios403(message: string): AxiosError {
  const config = { headers: new AxiosHeaders() } as InternalAxiosRequestConfig
  return new AxiosError(message, "ERR_BAD_REQUEST", config, undefined, {
    status: 403,
    statusText: "Forbidden",
    data: { detail: BI_MAT },
    headers: {},
    config,
  })
}

describe("màn lỗi — câu nguyên văn bảng câu chữ nhóm 4 + R4 không in câu kỹ thuật", () => {
  it.each(CA)("$tep: tiêu đề / dòng dưới / nút đúng nguyên văn; câu kỹ thuật KHÔNG có trong DOM", ({ Man, tieuDe, dong, nut }) => {
    const reset = vi.fn()
    const loi = loiCoDigest(BI_MAT)
    const { container } = render(<Man error={loi} reset={reset} />)
    expect(screen.getByText(tieuDe)).toBeInTheDocument()
    expect(screen.getByText(dong)).toBeInTheDocument()
    expect(screen.getAllByRole("button").map((b) => b.textContent?.trim())).toEqual(nut)
    expect(container.textContent).not.toContain(BI_MAT)
    expect(container.textContent).not.toContain("Mã lỗi")
    // Câu kỹ thuật vẫn vào nhật ký (lỗi gốc).
    expect(consoleError.mock.calls.some((c) => c.includes(loi))).toBe(true)
    fireEvent.click(screen.getByRole("button", { name: "Thử lại" }))
    expect(reset).toHaveBeenCalledTimes(1)
  })

  it.each(CA.filter((c) => c.tep !== "app/(dashboard)/admissions/[id]/error.tsx"))(
    "$tep: có digest ⇒ 'Chi tiết lỗi' + 'Mã lỗi: {digest}'",
    ({ Man }) => {
      const { container } = render(<Man error={loiCoDigest(BI_MAT, "1234567890")} reset={() => undefined} />)
      expect(screen.getByText("Chi tiết lỗi")).toBeInTheDocument()
      expect(screen.getByText("Mã lỗi: 1234567890")).toBeInTheDocument()
      expect(container.textContent).not.toContain(BI_MAT)
    },
  )

  it("màn Lead: câu cố định theo loại lỗi (mất mạng / hết giờ) — chữ lỗi chỉ để CHỌN câu, không in ra", () => {
    const { container, unmount } = render(<LeadsError error={loiCoDigest("fetch failed " + BI_MAT)} reset={() => undefined} />)
    expect(
      screen.getByText("Không thể kết nối đến máy chủ. Vui lòng kiểm tra kết nối mạng hoặc thử lại sau."),
    ).toBeInTheDocument()
    expect(container.textContent).not.toContain(BI_MAT)
    unmount()
    const r2 = render(<LeadsError error={loiCoDigest("timeout " + BI_MAT)} reset={() => undefined} />)
    expect(screen.getByText("Yêu cầu hết thời gian chờ. Máy chủ có thể đang bận.")).toBeInTheDocument()
    expect(r2.container.textContent).not.toContain(BI_MAT)
  })
})

describe("màn Quản trị — nhánh không có quyền (4.2) theo mã trạng thái, không theo chữ", () => {
  it("lỗi axios 403 ⇒ 'Không có quyền truy cập' + câu 4.2; không 'Thử lại'; câu kỹ thuật không có trong DOM", () => {
    const { container } = render(<AdminError error={loiAxios403(BI_MAT)} reset={() => undefined} />)
    expect(screen.getByText("Không có quyền truy cập")).toBeInTheDocument()
    expect(screen.getByText("Tài khoản của bạn không được dùng chức năng quản trị này.")).toBeInTheDocument()
    expect(screen.getAllByRole("button").map((b) => b.textContent?.trim())).toEqual(["Về trang chính"])
    expect(container.textContent).not.toContain(BI_MAT)
  })

  it("chữ tiếng Anh 'permission' / 'forbidden' trong câu lỗi KHÔNG đủ để vào nhánh 4.2 (không đọc chữ)", () => {
    render(<AdminError error={loiCoDigest("Forbidden: no permission")} reset={() => undefined} />)
    expect(screen.getByText("Không tải được trang quản trị")).toBeInTheDocument()
    expect(screen.queryByText("Không có quyền truy cập")).toBeNull()
  })

  it("isPermissionDeniedError: axios 403 / status 403 / statusCode 403 ⇒ true; 401, 500, lỗi thường, null ⇒ false", () => {
    expect(isPermissionDeniedError(loiAxios403("x"))).toBe(true)
    expect(isPermissionDeniedError(Object.assign(new Error("x"), { status: 403 }))).toBe(true)
    expect(isPermissionDeniedError(Object.assign(new Error("x"), { statusCode: 403 }))).toBe(true)
    expect(isPermissionDeniedError(Object.assign(new Error("x"), { status: 401 }))).toBe(false)
    expect(isPermissionDeniedError(Object.assign(new Error("x"), { status: "403" }))).toBe(false)
    expect(isPermissionDeniedError(new Error("permission denied"))).toBe(false)
    expect(isPermissionDeniedError(null)).toBe(false)
  })
})

describe("mọi màn lỗi của ứng dụng đều có ca kiểm R4", () => {
  it("danh sách tệp error.tsx / global-error.tsx dưới src/app khớp ĐÚNG bảng ca", () => {
    const SRC = path.resolve(__dirname, "../../..") // frontend/src
    const tim: string[] = []
    const di = (rel: string) => {
      for (const e of fs.readdirSync(path.join(SRC, rel), { withFileTypes: true })) {
        const p = `${rel}/${e.name}`
        if (e.isDirectory()) di(p)
        else if (e.name === "error.tsx" || e.name === "global-error.tsx") tim.push(p)
      }
    }
    di("app")
    expect(tim.length).toBeGreaterThan(0)
    expect([...tim].sort()).toEqual(CA.map((c) => c.tep).sort())
  })
})
