# Officer Dashboard — KPI Contract v2.0

> **Mục đích**: Chốt vocabulary, semantics, source of truth và render rules cho mọi metric hiển thị trên officer dashboard. Dùng làm tham chiếu khi thêm/sửa KPI, tránh drift giữa catalog, backend và frontend.

---

## A. Canonical KPI Table (8 metrics)

Source of truth: `Backend_FastAPI/app/services/kpi_catalog.py` → `METRIC_CATALOG`

| # | `code` | Display name | `unit` | `period_type` | Target source | Actual source | Comparison policy | Dashboard location |
|---|--------|-------------|--------|--------------|---------------|--------------|-------------------|-------------------|
| 1 | `consultations_daily` | Tư vấn/ngày | count | daily | `month` | Activity count in day | **Comparable** — always | Tier 1 card #1 |
| 2 | `conversion_rate` | Tỷ lệ chuyển đổi | % | monthly | `month` | Cohort rate (created→converted) | **Not comparable** — target is funnel-derived, actual is cohort-based | Tier 1 card #4 |
| 3 | `win_rate` | Tỷ lệ chốt đơn | % | monthly | `month` | Activity rate (won / (won+lost)) | **Comparable** — requires period = calendar month | Tier 1 card #3 |
| 4 | `response_time_hours` | Thời gian phản hồi | hours | daily | `plan` | Activity avg (assign→first consult) | **Comparable** — always | Tier 2 stat #3 |
| 5 | `enrollments_monthly` | Nhập học tháng | count | monthly | `allocation` | KpiPlanMonth.actual_enrollments snapshot | **Comparable** — requires period = calendar month | MonthlyBreakdown |
| 6 | `enrollments_annual` | Nhập học năm | count | annual | `allocation` | Live YTD query | **Comparable** — always | AnnualProgressCard |
| 7 | `sla_compliance_rate` | SLA tuân thủ | % | monthly | `plan` | Activity rate (% responded ≤ SLA hours) | **Comparable** — always | Tier 2 stat #1 |
| 8 | `consultation_effectiveness` | Hiệu quả tư vấn | % | monthly | `month` | Activity rate (consulted-final→won) | **Not comparable** — target funnel-derived, actual activity-based | Tier 2 stat #2 |

### Notes

Mục tiêu của một cán bộ tra ở `services/kpi_resolver.py`, dừng ở số đầu tiên tìm thấy:

- **`allocation`**: chỉ tiêu nhập học quản trị đã giao cho chính người ấy, cộng các kế hoạch của họ trong năm ở mọi đơn vị (`KpiPlan` có `officer_id`, `KpiPlanMonth.enrollment_target`), ai xem cũng cùng một số. Chưa giao thì là `null` và giao diện ghi "Chưa giao chỉ tiêu". Không lấy số của đơn vị, không lấy `default_value`.
- **`month`**: số đặt tay trong kế hoạch của cán bộ → định mức của cán bộ → số đặt tay trong kế hoạch đơn vị → định mức của đơn vị → định mức toàn trường → `default_value`. Số đặt tay trên kế hoạch đơn vị là mức cho MỖI cán bộ.
- **`plan`**: `KpiPlan.sla_target`, `KpiPlan.response_time_target` của kế hoạch đơn vị → định mức của cán bộ → đơn vị → toàn trường → `default_value`.
- "Định mức" là hàng `KpiConfig` do người đặt. "Số đặt tay" là ô có tên trong `KpiPlanMonth.overridden_fields`; ô không có tên ở đó là số máy ước tính, chỉ hiện ở màn hình lập kế hoạch và không bao giờ thành mục tiêu của cán bộ.
- Trang đội: tư vấn mỗi ngày là tổng mục tiêu của từng cán bộ; chỉ tiêu nhập học năm là tổng kế hoạch đơn vị trong phạm vi, đơn vị cha và con cùng có kế hoạch thì chỉ tính cha.
- Bảng `kpi_target` và hàng `KpiConfig` có `source_plan_id` là dữ liệu của bản trước, không đọc và không ghi.
- **"Not comparable"** = backend sends `null` for target field; frontend never shows "Mục tiêu: X".

---

## B. Dashboard Mapping Table

### B1. KPICardsGrid — Tier 1 (4 primary cards)

| Slot | Component | Field rendered | Canonical code | Target shown? | Render rule |
|------|-----------|---------------|----------------|---------------|-------------|
| #1 | `KPICard` | `consultations_today / consultations_target` (today in range) **or** `consultations_avg_per_day` (past range) | `consultations_daily` | Yes — always when `todayInRange` | Subtitle switches: "Mục tiêu hàng ngày" vs period label. |
| #2 | `KPICard` | `active_leads` | — (operational) | No | **Not a canonical KPI.** Realtime snapshot of non-final leads. Trend compares `active_leads_in_period` between current/previous period. |
| #3 | `KPICard` | `win_rate` | `win_rate` | Yes — when `canShowTarget("win_rate", range)` (calendar month only) | Uses `KPICard.target` + `actualValue` for green/orange coloring. |
| #4 | `KPICard` | `new_lead_conversion_rate` | `conversion_rate` | **Never** (not comparable) | Backend sends `new_lead_conversion_rate_target: null`. |

### B2. KPICardsGrid — Tier 2 (4 secondary stats)

| Slot | Component | Field rendered | Canonical code | Target shown? | Render rule |
|------|-----------|---------------|----------------|---------------|-------------|
| #1 | `StatItem` | `sla_compliance_rate` | `sla_compliance_rate` | Yes — via `canShowTarget("sla_compliance_rate", range)` (always true) | Green/orange based on `isTargetMet`. |
| #2 | `StatItem` | `consultation_effectiveness` | `consultation_effectiveness` | **Never** (not comparable) | Backend sends `consultation_effectiveness_target: null`. |
| #3 | `StatItem` | `avg_response_time` | `response_time_hours` | Yes — via `canShowTarget("response_time_hours", range)` (always true) | Lower is better. |
| #4 | `StatItem` | `enrollments_monthly` | `enrollments_monthly` | Yes — when `canShowTarget("enrollments_monthly", range)` (calendar month only) and the officer has been allocated | Hidden target when `null`. |

### B3. KPICardsGrid — Tier 3 (Daily Quality KPIs)

| Slot | Label | Field | Canonical code | Is KPI? |
|------|-------|-------|----------------|---------|
| #1 | TV hợp lệ | `verified_consultations_daily` | — | Operational insight |
| #2 | Tỷ lệ chất lượng | `quality_rate_daily` | — | Operational insight |
| #3 | Cam kết follow-up | `followup_commitment_rate` | — | Operational insight |
| #4 | Tiến triển D+7 | `progress_rate_d7` | — | Operational insight |
| #5 | Tụt hạng D+3 | `rollback_rate_d3` | — | Operational insight |

> Tier 3 metrics are all **operational insights** — no target, no comparison, no catalog entry. They reflect daily quality signals, not performance KPIs.

### B4. AnnualProgressCard

| Field | Canonical code | Target source | Actual source | Notes |
|-------|----------------|---------------|---------------|-------|
| `annual_target` | `enrollments_annual` | Phần đã giao (trang cá nhân) hoặc tổng kế hoạch đơn vị (trang đội) | `achieved_ytd` (live query) | Cả thẻ là `null` khi chưa giao: hiện "Chưa giao chỉ tiêu". |
| `as_of` | — | — | — | `achieved_ytd` đếm tới hết ngày này theo giờ Việt Nam: ngày cuối kỳ đang lọc, muộn nhất là hôm nay. Thẻ ghi "Đã nhập học tính tới dd/mm/yyyy". |
| `fiscal_year` | — | — | — | Năm của ngày cuối kỳ đang lọc. Kỳ kéo sang năm chưa bắt đầu thì chỉ tiêu là của năm ấy và `achieved_ytd` là 0. |
| `allocated_target` | — | Tổng đã giao cho cán bộ | — | Chỉ có ở trang đội: "Đã giao cho cán bộ X trên Y em". |

Các trường `remaining`, `months_left`, `monthly_target`, `status`, `on_track`, `surplus`, `expected_progress_pct` để `null` có chủ ý: số đã đạt chưa ghi theo ngày nộp tiền nên suy ra sẽ sai. Giao diện không hiện và không tự tính các số ấy.

### B5. MonthlyBreakdownCard

| Column | Source field on `KpiPlanMonth` | Canonical code | Actual field | Comparison? |
|--------|------------------------------|----------------|-------------|-------------|
| CT Tuyển sinh | `enrollment_target` | `enrollments_monthly` | — | "Chưa giao" khi `null` |
| Thực tế | — | `enrollments_monthly` | `actual_enrollments` → `enrollment_actual` | Yes — green/orange coloring |
| TV/ngày | `consultations_daily` | `consultations_daily` | `actual_consultations_avg` → `consultations_actual_avg` | Yes — met/near/behind status |
| CT TV tháng | `consultations_daily × working_days` | — (derived) | `consultations_monthly_total` (computed at API layer) | No |
| Chuyển đổi | `conversion_rate` | `conversion_rate` | `actual_conversion_rate` → `conversion_rate_actual` | No — shown as actual/target |
| Chốt | `win_rate` | `win_rate` | `actual_win_rate` → `win_rate_actual` | No — shown as actual/target |

> Mục tiêu từng tháng đi cùng một đường tra với các thẻ ở B1, nên thẻ và bảng luôn cùng số. Số thực tế lấy từ `KpiPlanMonth`, do tác vụ hằng ngày điền. Luôn đủ 12 tháng, kể cả khi chưa giao chỉ tiêu.
>
> `null` là chưa có số, không phải 0: ghi "—" và không so đạt hay chưa đạt, ở cả bảng này, dòng tổng và khung tháng hiện tại. Số đã nhập học cả năm ở đầu bảng đếm trực tiếp, cùng hàm với B4, không cộng các tháng.
>
> Đầu bảng luôn đếm tới hôm nay (hết năm, nếu là năm đã qua), không theo khoảng ngày đang lọc, nên có thể nhiều hơn thẻ ở B4. Cả hai nơi đều ghi rõ ngày đếm tới (`as_of`).
>
> Người có hai kế hoạch chồng tháng (dữ liệu của bản trước): chỉ tiêu, số em và số lượt tư vấn mỗi ngày cộng cả hai, vì mỗi kế hoạch chỉ đếm ở đơn vị của nó. Số lượt mỗi ngày của cả hai đều đã chia cho cùng một số ngày công của người ấy: cộng ngày công đặt tay của hai đơn vị, không quá lịch. Hai tỷ lệ không cộng được nên lấy ở kế hoạch đang giao.

---

## C. Documented Decisions

### D1. SLA và thời gian phản hồi dùng chung một số giờ

`response_time_hours` vừa là mục tiêu của thẻ "Thời gian phản hồi", vừa là hạn để tính `sla_compliance_rate`. Đổi số giờ thì tỷ lệ đúng hạn của các kỳ đã qua cũng tính lại theo số giờ mới; hộp sửa kế hoạch ghi rõ điều này.

### D2. `conversion_rate` and `consultation_effectiveness` targets permanently null

**Status**: By design — different measurement grain.

Both metrics have targets derived from planning formulas (funnel math), but their dashboard actuals use different computation methods (cohort-based, activity-based). Showing a target would mislead officers into thinking the numbers are directly comparable.

### D3. `active_leads` is not a canonical KPI

**Status**: By design.

It's a real-time operational count with no target or comparison policy. The trend is period-scoped for relative context only.

### D4. Số thực tế theo tháng là ảnh chụp

`enrollment_actual`, `consultations_actual_avg`, `conversion_rate_actual` và `win_rate_actual` do tác vụ nền ghi vào `KpiPlanMonth`, không truy vấn trực tiếp, nên có thể chậm tới lần chạy kế tiếp. Trung bình tư vấn của tháng đang chạy chia cho số ngày công đã qua, tính tới hết hôm qua.

---

## D. Findings

### F1. No current mismatch between catalog and frontend rendering

All 8 canonical metrics are correctly:
- Registered in `METRIC_CATALOG` with accurate `ComparisonPolicy`
- Mirrored in `use-kpi-catalog.ts` `LOCAL_FALLBACK` (matches backend exactly)
- Backend correctly nullifies targets for non-comparable metrics (`officer_service.py`)
- Frontend `canShowTarget()` correctly gates on catalog comparison policy

### F2. P1 naming drift issues (from prior audit) are resolved

The old `project_kpi_naming_drift.md` findings are no longer active:
- Canonical catalog exists and is the single source of truth
- `kpi_resolver.py` consolidates target resolution (no duplicated logic)
- Frontend `use-kpi-catalog` fetches from `/api/meta/kpi-catalog` (with local fallback)

---

## E. Recommendations

1. **Document Tier 3 quality KPIs formally** (Priority: Low)
   The 5 daily quality metrics (`verified_consultations_daily`, `quality_rate_daily`, `followup_commitment_rate`, `progress_rate_d7`, `rollback_rate_d3`) have no catalog entries. If they graduate to full KPIs with targets, they should be added to `METRIC_CATALOG`.

2. **Keep `LOCAL_FALLBACK` in sync via CI** (Priority: Medium)
   The `use-kpi-catalog.ts` local fallback mirrors the backend catalog manually. A drift test (comparing `/api/meta/kpi-catalog` response to `LOCAL_FALLBACK`) would catch accidental divergence. The comment says "Exported for drift testing only" but no test exists yet.

---

## F. Quick Reference: Source Files

| Layer | File | Responsibility |
|-------|------|---------------|
| Catalog | `services/kpi_catalog.py` | 8 canonical metrics, defaults, comparison policies |
| Resolver | `services/kpi_resolver.py` | One read path for every officer target (section A) |
| Allocation rules | `services/kpi_allocation.py` | Pure rules: split, allocate, release, totals |
| Planning | `services/kpi_planning_service.py` | Every write to `KpiPlan` / `KpiPlanMonth`, month actuals |
| Service | `services/kpi_service.py` | Annual progress, `KpiConfig` and threshold CRUD |
| Dashboard | `services/officer_service.py` | `get_enhanced_dashboard_stats()` — builds KPI response |
| Schema | `schemas/officer.py` | `KPIStats`, `AnnualProgressInfo`, `OfficerKpiPlanResponse` |
| FE Hook | `hooks/useDashboardStats.ts` | React Query fetch + types |
| FE Catalog | `lib/hooks/use-kpi-catalog.ts` | `canShowTarget()`, display name resolution |
| FE Cards | `components/officer/dashboard/KPICardsGrid.tsx` | Tier 1/2/3 rendering |
| FE Annual | `components/officer/dashboard/AnnualProgressCard.tsx` | Annual progress bar + status |
| FE Monthly | `components/officer/dashboard/MonthlyBreakdownCard.tsx` | 12-month plan table |
