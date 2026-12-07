// src/lib/quota-tables/initial-year.ts
/**
 * Năm mở mặc định của trang "Bảng chỉ tiêu năm" — MỘT hàm thuần, một chỗ quyết (kế hoạch L2 bản 4 §2.12):
 *
 * | tình huống                                   | kết quả                                                         |
 * |----------------------------------------------|-----------------------------------------------------------------|
 * | có `?year=Y` hợp lệ                          | Y, KHÔNG chờ API năm (cửa sổ chọn năm như hôm nay — năm trình duyệt) |
 * | không `?year=`, API năm chưa bật / đang tải  | CHỜ — không chọn năm nào ⇒ không request `…/quota-tables/<năm>` |
 * | không `?year=`, API năm 200 `{academic_year}`| năm máy chủ; cửa sổ chọn năm quanh năm máy chủ (luôn chứa nó)  |
 * | không `?year=`, API năm lỗi (403/404/5xx/Zod)| như hôm nay — năm trình duyệt                                   |
 *
 * Không React, không gọi mạng, không đọc đồng hồ (năm trình duyệt truyền vào).
 */
import type { ServerGateState } from "@/lib/navigation/server-gate-state"

export interface QuotaYearAccessView {
  state: ServerGateState
  academicYear?: number
}

export type InitialYearChoice =
  | { kind: "wait" }
  | {
      kind: "year"
      year: number
      /** Năm GỐC của cửa sổ chọn năm (gốc − 2 … gốc + 3). */
      windowBase: number
    }

export function chooseInitialYear(
  urlYear: number | undefined,
  access: QuotaYearAccessView,
  browserYear: number,
): InitialYearChoice {
  if (urlYear !== undefined) return { kind: "year", year: urlYear, windowBase: browserYear }
  if (access.state === "idle" || access.state === "loading") return { kind: "wait" }
  if (access.state === "ready" && typeof access.academicYear === "number") {
    return { kind: "year", year: access.academicYear, windowBase: access.academicYear }
  }
  return { kind: "year", year: browserYear, windowBase: browserYear }
}

/** Cửa sổ sáu năm của ô chọn năm: gốc − 2 … gốc + 3. */
export function yearWindow(windowBase: number): number[] {
  return Array.from({ length: 6 }, (_, i) => windowBase - 2 + i)
}
