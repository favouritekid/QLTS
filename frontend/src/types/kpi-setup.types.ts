// types/kpi-setup.types.ts
// Khớp từng trường với backend `app/schemas/kpi_setup.py` và `routers/kpi_config.py`.

// =============================================================================
// BẢNG CHỈ TIÊU (GET /api/admin/kpi-setup/coverage)
// =============================================================================

export interface HolidayStatusCoverage {
  total_holidays: number;
  is_complete: boolean;
}

/** Tình trạng của cán bộ so với đơn vị của dòng. Khác `active` thì chỉ trả về được. */
export type OfficerStanding = "active" | "locked" | "role_changed" | "moved";

export interface OfficerCoverage {
  officer_id: number;
  officer_name: string;
  standing: OfficerStanding;
  /** `null` = chưa giao chỉ tiêu. */
  plan_id: number | null;
  annual_target: number | null;
  /** Phần còn giữ từ tháng đang mở trở đi. */
  held_target: number;
  /** Còn tháng đang giao để trả về, kể cả khi các tháng ấy là 0 em. */
  is_holding: boolean;
  /** Trả về từ tháng nào thì đơn vị nhận lại bao nhiêu em. Chỉ có các tháng trả về được. */
  returnable: Record<number, number>;
  achieved_ytd: number;
  progress_pct: number;
}

export interface UnitCoverage {
  unit_id: number;
  unit_name: string;
  /** `false` = ngoài phân phối ngành, nằm ở nhóm "Đơn vị khác". */
  is_distributing: boolean;
  plan_id: number | null;
  annual_target: number | null;
  /** Đã giao cho cán bộ, kể cả người đã nghỉ hoặc đã chuyển. */
  allocated_target: number;
  /** Còn giao được trong năm. `null` khi đơn vị chưa có kế hoạch. */
  remaining_target: number | null;
  /** Cán bộ giữ nhiều hơn phần đơn vị đặt cho các tháng còn lại bao nhiêu em. */
  held_beyond_unit: number;
  officers: OfficerCoverage[];
}

export interface CoverageWarning {
  reason_code: string;
  action_hint: string;
  section: number; // 0-2
  detail: string;
  entity_id: number | null;
}

export interface CoverageSummary {
  total_units: number;
  units_with_plan: number;
  total_officers: number;
  officers_with_target: number;
  total_annual_target: number;
  total_allocated: number;
  total_achieved_ytd: number;
  progress_pct: number;
}

export interface CoverageReport {
  fiscal_year: number;
  /** Tháng sớm nhất còn sửa được. `null` = năm đã đóng. */
  open_month: number | null;
  default_release_month: number | null;
  /** Người đang xem được lập, giao, sửa, trả về trong năm này. */
  can_allocate: boolean;
  holiday_status: HolidayStatusCoverage;
  units: UnitCoverage[];
  warnings: CoverageWarning[];
  summary: CoverageSummary;
}

export const ACTION_HINTS = {
  SEED_HOLIDAYS: "seed_holidays",
  CREATE_PLAN: "create_plan",
  ASSIGN_TARGET: "assign_target",
  REVIEW_TARGETS: "review_targets",
} as const;

/** Nhãn cho người không còn làm ở đơn vị của dòng ấy. Đang làm thì không cần nhãn. */
export const STANDING_LABELS: Record<Exclude<OfficerStanding, "active">, string> = {
  locked: "Đã nghỉ",
  role_changed: "Đã đổi vai trò",
  moved: "Đã chuyển đơn vị",
};

// =============================================================================
// ĐỊNH MỨC (/api/admin/kpi-config/configs)
// =============================================================================

/** Chỉ tiêu nhập học nằm ở kế hoạch, máy chủ từ chối đặt ở định mức. */
export const ENROLLMENT_CODES: readonly string[] = [
  "enrollments_monthly",
  "enrollments_annual",
];

export interface KpiConfigItem {
  id: number;
  kpi_code: string;
  target_value: number;
  period_type: string;
  unit_id: number | null;
  officer_id: number | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}
