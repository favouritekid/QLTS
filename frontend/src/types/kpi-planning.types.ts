// src/types/kpi-planning.types.ts
// Khớp từng trường với backend `app/schemas/kpi_planning.py`.

export interface KpiPlanMonth {
  id: number;
  month: number;
  enrollment_target: number;
  working_days: number;
  /** 0 = tháng không giao cho cán bộ này. */
  weight: number;
  k_factor: number;
  lead_forecast: number | null;
  close_forecast: number | null;
  consultations_daily: number | null;
  conversion_rate: number | null;
  win_rate: number | null;
  consultation_effectiveness: number | null;
  overridden_fields: Record<string, boolean>;
  override_reason: string | null;
  overridden_by: number | null;
  overridden_at: string | null;
  actual_enrollments: number | null;
  actual_consultations_avg: number | null;
  actual_conversion_rate: number | null;
  actual_win_rate: number | null;
  actual_consultation_effectiveness: number | null;
  actual_sla_compliance_rate: number | null;
}

export interface KpiPlan {
  id: number;
  unit_id: number;
  /** `null` = kế hoạch đơn vị. */
  officer_id: number | null;
  fiscal_year: number;
  annual_enrollment_target: number;
  sla_target: number;
  response_time_target: number;
  seasonal_weights: number[] | null;
  is_active: boolean;
  created_by: number | null;
  created_at: string;
  updated_at: string;
  months: KpiPlanMonth[];
}

export interface KpiPlanListResponse {
  items: KpiPlan[];
  total: number;
  skip: number;
  limit: number;
}

// =============================================================================
// KẾ HOẠCH ĐƠN VỊ
// =============================================================================

/** Ô nào bỏ trống thì máy chủ lấy mặc định của danh mục. */
export interface KpiPlanCreate {
  unit_id: number;
  fiscal_year: number;
  annual_enrollment_target: number;
  sla_target?: number;
  response_time_target?: number;
  seasonal_weights?: number[];
}

/** Chỉ gửi ô người dùng đã sửa. */
export interface KpiPlanUpdate {
  annual_enrollment_target?: number;
  sla_target?: number;
  response_time_target?: number;
  seasonal_weights?: number[];
  reason: string;
}

export interface KpiPlanPreviewRequest {
  unit_id: number;
  fiscal_year: number;
  annual_enrollment_target: number;
  seasonal_weights?: number[];
}

export interface PreviewMonth {
  month: number;
  /** Số đang lưu; lập mới thì `null`. */
  current_target: number | null;
  enrollment_target: number;
  working_days: number;
  weight: number;
  consultations_daily: number | null;
  conversion_rate: number | null;
  win_rate: number | null;
  consultation_effectiveness: number | null;
}

export interface KpiPlanPreviewResponse {
  annual_enrollment_target: number;
  current_annual_target: number | null;
  /** Số em đã giao cho cán bộ trong năm. */
  allocated: number;
  /** Các tháng trước tháng này không đổi. */
  from_month: number;
  months: PreviewMonth[];
  holiday_warning: string | null;
}

export interface KpiPlanHistoryEntry {
  id: number;
  plan_id: number;
  /** `null` = đổi trên kế hoạch đơn vị. */
  officer_id: number | null;
  officer_name: string | null;
  action: string;
  changes: Record<string, { old?: unknown; new?: unknown }>;
  reason: string | null;
  actor_name: string | null;
  created_at: string;
}

// =============================================================================
// CHỈ TIÊU CỦA CÁN BỘ
// =============================================================================

export interface OfficerAllocation {
  officer_id: number;
  annual_target: number;
  /** Số đang hiện lúc người dùng sửa, chưa giao thì 0. Đã cũ thì máy chủ từ chối. */
  current_target: number;
}

export interface AllocateRequest {
  from_month?: number;
  items: OfficerAllocation[];
  /** Phần đem chia mà hộp Chia đều đang hiện; khác số thật thì máy chủ từ chối. */
  expected_pool?: number;
  /** Phần cả năm đơn vị chưa giao mà hộp ấy đang hiện; khác số thật cũng bị từ chối. */
  expected_remaining?: number;
  reason: string;
}

export interface AllocationSummary {
  unit_target: number | null;
  allocated: number;
  remaining: number | null;
}

export interface AllocateResponse extends AllocationSummary {
  changed: number;
}

export interface ReleaseRequest {
  from_month?: number;
  /** Chỉ tiêu năm người bấm đang thấy. Khác số thật thì máy chủ trả 409. */
  current_target: number;
  /** Số em sẽ trả mà hộp đang hiện, lấy ở `returnable` của bảng. Khác số thật cũng trả 409. */
  expected_return: number;
  reason: string;
}

export interface ReleaseResponse extends AllocationSummary {
  from_month: number;
  returned: number;
  kept: number;
}

export interface SuggestedAllocation {
  officer_id: number;
  officer_name: string;
  chosen: boolean;
  current_target: number;
  add: number;
  annual_target: number;
}

export interface AllocationSuggestion {
  from_month: number;
  /** Số em đem chia đều. */
  pool: number;
  /** Số em đơn vị chưa giao trong cả năm. */
  remaining: number;
  items: SuggestedAllocation[];
}

// =============================================================================
// GHI ĐÈ THÁNG
// =============================================================================

export interface BatchOverrideRequest {
  month_ids: number[];
  overrides: Partial<Record<OverridableField, number>>;
  reason: string;
}

export interface WorkingDaysOverrideRequest {
  working_days: number;
  reason: string;
}

// =============================================================================
// LỊCH NGHỈ
// =============================================================================

export interface HolidayStatus {
  year: number;
  total_holidays: number;
  has_lunar_holidays: boolean;
  is_complete: boolean;
  warning: string | null;
}

export interface Holiday {
  id: number;
  date: string;
  name: string;
  year: number;
  is_recurring: boolean;
  created_by: number | null;
  created_at: string;
}

export interface HolidayCreate {
  date: string;
  name: string;
  is_recurring?: boolean;
}

export interface HolidayUpdate {
  date?: string;
  name?: string;
  is_recurring?: boolean;
}

export interface HolidayListResponse {
  items: Holiday[];
  total: number;
}

// =============================================================================
// HẰNG SỐ HIỂN THỊ
// =============================================================================

export const MONTHS: readonly number[] = Array.from({ length: 12 }, (_, i) => i + 1);

/** Các tháng còn sửa được, tính từ tháng đang mở. */
export const monthsFrom = (openMonth: number): number[] =>
  MONTHS.filter((month) => month >= openMonth);

/** Tỷ trọng mặc định theo mùa, khớp `DEFAULT_ENROLLMENT_WEIGHTS` ở máy chủ. */
export const DEFAULT_SEASONAL_WEIGHTS: readonly number[] = [
  0.040, 0.033, 0.050, 0.060, 0.073, 0.127,
  0.153, 0.160, 0.133, 0.093, 0.043, 0.033,
];

/** Chia đều 12 tháng. */
export const EVEN_WEIGHTS: readonly number[] = MONTHS.map(() => 1 / 12);

/** Dồn vào cao điểm tháng 6 tới tháng 9. */
export const HIGH_SEASON_WEIGHTS: readonly number[] = [
  0.040, 0.040, 0.050, 0.060, 0.080, 0.130,
  0.160, 0.160, 0.140, 0.080, 0.030, 0.030,
];

/** Bốn mục tiêu đặt tay được theo từng tháng. */
export const OVERRIDABLE_FIELDS = [
  "consultations_daily",
  "conversion_rate",
  "win_rate",
  "consultation_effectiveness",
] as const;

export type OverridableField = (typeof OVERRIDABLE_FIELDS)[number];

export const FIELD_LABELS: Record<OverridableField, string> = {
  consultations_daily: "Tư vấn mỗi ngày",
  conversion_rate: "Tỷ lệ chuyển đổi (%)",
  win_rate: "Tỷ lệ chốt (%)",
  consultation_effectiveness: "Hiệu quả tư vấn (%)",
};
