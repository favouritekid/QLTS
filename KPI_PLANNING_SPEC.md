# KPI Planning Engine — Reverse-Funnel Spec

> **Trạng thái**: đang chạy. **Mục 0 là luật hiện hành.** Các mục sau là bản thiết kế ban đầu, giữ lại công thức và cấu trúc bảng; chỗ nào khác mục 0 thì theo mục 0.
> **Input**: chỉ tiêu nhập học của năm → Output: chỉ tiêu từng tháng, kèm số ước tính cho các chỉ số khác.

---

## 0. Luật hiện hành

Mã: phép chia và luật giao ở `services/kpi_allocation.py`, mọi thao tác ghi ở `services/kpi_planning_service.py`, đường đọc mục tiêu ở `services/kpi_resolver.py`. Quyền từng đường gọi: `Backend_FastAPI/AUTHORIZATION_MATRIX.md`. Thứ tự tra mục tiêu của cán bộ: `Backend_FastAPI/docs/officer-dashboard-kpi-contract.md`, mục A.

**Chỉ tiêu nhập học**

1. Chỉ nằm ở `kpi_plan` và `kpi_plan_month`. Kế hoạch đơn vị (`officer_id` trống) giữ chỉ tiêu của đơn vị, kế hoạch cán bộ giữ phần đã giao cho từng người. Màn hình đọc thẳng hai bảng này, không có bước đồng bộ sang bảng khác.
2. Quản trị giao từng người, tổng không vượt chỉ tiêu đơn vị. "Đã giao" cộng mọi kế hoạch cán bộ đang chạy của đơn vị, kể cả người đã nghỉ hoặc chuyển đi, cho tới khi trả về. Đơn vị vốn đã giao vượt từ bản trước thì vẫn hạ dần từng người được, chỉ không vượt thêm.
3. Chưa giao thì cán bộ thấy "Chưa giao chỉ tiêu". Không lấy số của đơn vị, không lấy số mặc định. Trong năm mà có kế hoạch ở nhiều đơn vị (chuyển đơn vị giữa năm) thì chỉ tiêu của người ấy là tổng các kế hoạch đó. Đây là số của chính người ấy, nên ai xem được người ấy đều thấy cùng một bộ số, không lọc theo đơn vị của người xem; còn mở kế hoạch và lịch sử của đơn vị khác thì vẫn theo quyền đơn vị.
4. `weight = 0` ở một tháng của kế hoạch cán bộ nghĩa là tháng ấy không giao; khác với tháng có giao mà chỉ tiêu bằng 0. Bản trước còn sót số ở tháng không giao thì lần chia lại hay trả về kế tiếp đưa về 0, nên 12 tháng cộng lại đúng chỉ tiêu năm. Riêng khi các tháng trả về cộng ra số âm (phép chia của bản trước có thể để −1) thì số âm ấy nằm lại ở tháng 12: không có em nào để trả, mà bỏ nó đi thì 12 tháng cộng lại hơn chỉ tiêu năm.
5. Tháng trước tháng đang mở (giờ Việt Nam) và năm đã qua là đã chốt: mọi thao tác ghi bị từ chối. "Đang mở" tính ở lúc ghi, sau khi đã khoá và đọc xong hết, nên thao tác phải chờ qua nửa đêm cuối tháng thì theo tháng mới. Sửa giữa năm thì chỉ chia lại từ tháng đang mở; các tháng trước giữ nguyên chỉ tiêu đã giao, không thay bằng số đạt được.
6. Trả về: phần từ tháng trả về trở đi quay lại đơn vị, phần các tháng trước vẫn tính cho cán bộ. Chỉ tiêu năm của người ấy chỉ hạ, không bao giờ tăng, thấp nhất là 0. Không còn em nào thì kế hoạch ấy bị xoá mềm.
7. Còn kế hoạch cán bộ thì không xoá được kế hoạch đơn vị. Sang năm mới chỉ chép kế hoạch đơn vị, không chép kế hoạch cán bộ.

**Mục tiêu khác**

8. Tư vấn/ngày, ba tỷ lệ, SLA và thời gian phản hồi chỉ lấy số do người đặt (ô đặt tay trong kế hoạch, định mức `kpi_config`), cuối cùng là mặc định của danh mục.
9. Số suy ngược từ chỉ tiêu nhập học (công thức ở mục 1) là số ƯỚC TÍNH: chỉ hiện ở màn hình lập kế hoạch, không thành mục tiêu của cán bộ. Hệ số `k_t`, `L_t`, `C_t` giữ giá trị đang lưu, máy không tự hiệu chỉnh.
10. Đặt tay trên kế hoạch đơn vị là mức cho MỖI cán bộ của đơn vị.

**Ghi**

11. Mọi thao tác ghi, kể cả tác vụ điền số thực tế hằng đêm, khoá hàng kế hoạch đơn vị trước khi đọc, nên hai thao tác trong cùng đơn vị, cùng năm luôn nối đuôi nhau.
12. Mọi thao tác ghi để lại vết trong cùng giao dịch; sửa, xoá, giao, trả về, đặt tay đều bắt buộc lý do. Đổi tỷ trọng thì từng cán bộ bị chia lại cũng có vết, kể cả khi số em làm tròn vẫn y nguyên. Tháng đổi giữa giao và không giao cũng vậy: tháng không giao ghi trống, số bản trước để sót ở đó ghi riêng (`leftover_targets`).
13. Giao và trả về gửi kèm chỉ tiêu mà người bấm đang thấy (`current_target`). Trả về gửi thêm số em sẽ trả đang hiện trong hộp (`expected_return`, lấy ở `returnable` của bảng chỉ tiêu), vì đổi tỷ trọng thì chỉ tiêu năm y nguyên mà số em giữa các tháng đã khác. Khác số thật là có người vừa đổi trước: máy chủ từ chối (409), giao diện bắt xem số mới rồi mới cho làm tiếp.

**Số thực đạt**

14. Số đã nhập học trong năm đếm theo ngày Việt Nam, từ 0 giờ ngày 1/1 tới hết ngày ghi cạnh con số (`as_of`), muộn nhất là hôm nay.
15. Số lượt tư vấn mỗi ngày chia cho ngày công của NGƯỜI, không phải của từng kế hoạch. Tháng bị hai đơn vị cùng giao (chỉ có ở dữ liệu bản trước) thì cộng ngày công đặt tay của hai bên, không quá lịch; mỗi bên vẫn chỉ đếm số lượt ở đơn vị của mình, nên cộng hai số trung bình lại là đúng. Tháng đang chạy chỉ tính những ngày đã qua.

Bảng `kpi_target` và các hàng `kpi_config` có `source_plan_id` là dữ liệu của bản trước: giữ nguyên, không đọc và không ghi.

---

## 1. Tổng quan mô hình

```
Admin nhập: enrollments_annual = 300
                    ↓
         Seasonal Weights (12 tháng)
                    ↓
         M_t = enrollments_monthly per tháng
                    ↓
    ┌───────────────┼───────────────┐
    ↓               ↓               ↓
 DERIVED         DERIVED        GUARDRAIL
 (từ M_t +       (từ M_t +      (policy,
  historical)     forecast)      không đổi
                                 theo volume)
```

### 3 lớp KPI

| Lớp | KPI codes | Logic |
|-----|-----------|-------|
| **Anchor** | `enrollments_annual` | Quản trị nhập |
| **Anchor** | `enrollments_monthly` | Chia theo tỷ trọng mùa vụ |
| **Derived** | `consultations_daily`, `conversion_rate`, `win_rate`, `consultation_effectiveness` | Suy ngược từ M_t + k_t/L_t/C_t, chỉ là số ước tính |
| **Guardrail** | `sla_compliance_rate`, `response_time_hours` | Quản trị đặt cho cả kế hoạch đơn vị, giữ nguyên 12 tháng |

### Định nghĩa biến

| Biến | Ý nghĩa |
|------|---------|
| `M_t` | Chỉ tiêu nhập học tháng t |
| `k_t` | Hệ số tư vấn — số lượt tư vấn cần thiết để có 1 nhập học |
| `WD_t` | Số ngày làm việc (T2-T7, trừ lễ) trong tháng t |
| `L_t` | Dự báo số leads mới trong tháng t |
| `C_t` | Dự báo số leads đóng (won + lost) trong tháng t |
| `consulted_closed_t` | Số leads đã tư vấn ít nhất 1 lần VÀ đã đóng (won hoặc lost) trong tháng t. Dùng để đo hiệu quả tư vấn: bao nhiêu % leads được tư vấn cuối cùng chuyển đổi thành nhập học |

### Công thức quy đổi 7 KPI tháng + 1 KPI năm

```
enrollments_annual      = 300                           (input)
enrollments_monthly_t   = round(300 × weight_t)         (seasonal, có reconciliation)
consultations_daily_t   = ceil(M_t × k_t / WD_t)        (reverse-funnel, WD_t=0 → NULL)
conversion_rate_t       = (M_t / L_t) × 100             (reverse-funnel, guard: L_t > 0)
win_rate_t              = (M_t / C_t) × 100              (reverse-funnel, guard: C_t > 0)
consultation_effectiveness_t = max(floor, M_t / consulted_closed_t × 100)  (guard: consulted_closed_t > 0)
sla_compliance_rate_t   = guardrail (e.g. 80%)           (policy)
response_time_hours_t   = guardrail (e.g. 2h)            (policy)
```

### Reconciliation — đảm bảo sum(M_t) == annual_target (Largest Remainder Method)

Mỗi tháng nhận phần nguyên của `annual_target × weight / tổng weight`, phần còn thiếu cộng 1 cho các tháng có số dư lớn nhất. Tính bằng số nguyên (`kpi_allocation.split`), nên tổng luôn đúng dù tổng tỷ trọng là 0,998 hay 1,002.

### Division-by-zero & NULL semantics

`kpi_plan_month` để trống khi không tính được:

```python
# Rule duy nhất: WD_t cho phép = 0 (tháng nghỉ toàn bộ)
# Khi WD_t = 0:
consultations_daily_t = NULL     # Không tính được
conversion_rate_t = NULL
win_rate_t = NULL
consultation_effectiveness_t = NULL

# Khi L_t = 0 hoặc C_t = 0:
conversion_rate_t = NULL
win_rate_t = NULL

# Khi consulted_closed_t = 0:
consultation_effectiveness_t = floor  # Fallback về floor (50%)

# Khi M_t = 0 (weight rất nhỏ + annual_target nhỏ):
consultations_daily = 0          # Hợp lệ: 0 tư vấn cần thiết
conversion_rate = NULL
win_rate = NULL
consultation_effectiveness = floor
```

Màn hình lập kế hoạch hiện "N/A". Trang cán bộ không đọc các ô ước tính này nên không bị ảnh hưởng.

---

## 2. Quyết định đã chốt

### 2.1 Scope & Inheritance

Xem mục 0. Kế hoạch cán bộ không thay thế kế hoạch đơn vị: ô nào không đặt tay thì tra tiếp xuống định mức và kế hoạch đơn vị.

### 2.2 Mặc định năm đầu (chưa có data lịch sử)

| Biến | Default | Ý nghĩa |
|------|---------|---------|
| `k_t` | 7 | 7 tư vấn để có 1 nhập học |
| `L_t` | `6 × M_t` | Conversion target mặc định ~16.7% |
| `C_t` | `3 × M_t` | Win rate target mặc định ~33.3% |
| `consultation_effectiveness` floor | 50% | Khi chưa đủ data |

### 2.4 Working days

- **Tự động**: Thứ 2-7 (T2-T7), loại trừ ngày lễ VN từ bảng `holiday_calendar`
- **Admin override**: Có thể sửa WD_t per tháng (bù ngày làm đặc biệt)
- **Audit**: Lưu `overridden_by`, `overridden_at` khi sửa
- **Cho phép WD_t = 0**: Tháng toàn nghỉ lễ → derived KPIs = NULL trong `kpi_plan_month` (xem section 1 "Division-by-zero & NULL semantics")

### 2.5 Override KPI derived — Per-field granularity

- **Cho phép**: Admin/Manager override bất kỳ KPI derived nào per tháng
- **Granularity**: Override theo **từng field**, không phải cả row
- **Bắt buộc**: `override_reason`, `overridden_by`, `overridden_at`, `overridden_fields` (JSONB)
- **Tính lại**: KHÔNG ghi đè field nằm trong `overridden_fields`
- **Reset**: xóa field khỏi `overridden_fields`; mục tiêu trở về số ước tính, ngày công trở về lịch
- **IDOR**: Xem section 2.6 bên dưới

### 2.6 Security: IDOR Dependencies (MANDATORY)

> **Tuân thủ**: `Backend_FastAPI/AUTHORIZATION_GUIDELINES.md` — KHÔNG dùng `if` trong
> Router/Service để check quyền. LUÔN trả 404, KHÔNG BAO GIỜ trả 403.

```python
# app/core/deps.py — Dependency mới cho KPI Planning

async def get_kpi_plan_for_user(
    plan_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> KpiPlan:
    """
    IDOR-safe: Admin thấy tất cả, Manager chỉ thấy plan thuộc unit mình.
    Trả 404 nếu không tìm thấy HOẶC không có quyền (chống inference).
    """
    plan = await kpi_planning_repo.get_by_id(db, plan_id)
    if not plan or not plan.is_active:
        raise ResourceNotFoundError("KpiPlan", plan_id)  # 404
    if current_user.role == "admin":
        return plan
    if current_user.role == "manager" and plan.unit_id == current_user.unit_id:
        return plan
    raise ResourceNotFoundError("KpiPlan", plan_id)  # 404, KHÔNG 403


async def get_kpi_plan_month_for_user(
    month_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> KpiPlanMonth:
    """
    IDOR-safe cho plan month. Join plan → check unit scope.
    """
    month = await kpi_planning_repo.get_month_with_plan(db, month_id)
    if not month or not month.plan.is_active:
        raise ResourceNotFoundError("KpiPlanMonth", month_id)
    if current_user.role == "admin":
        return month
    if current_user.role == "manager" and month.plan.unit_id == current_user.unit_id:
        return month
    raise ResourceNotFoundError("KpiPlanMonth", month_id)
```

```python
# Router sử dụng — KHÔNG có logic check quyền trong router body
@router.put("/months/{month_id}/override")
async def override_month(
    overrides: OverrideRequest,
    month: KpiPlanMonth = Depends(get_kpi_plan_month_for_user),  # IDOR ở đây
    db: AsyncSession = Depends(get_db),
):
    result, callback = await kpi_planning_service.override_month_kpi(...)
    await db.commit()
    if callback: await callback()
    return result
```

> **Checklist cho dev**:
> - Tất cả endpoint có `{plan_id}` → dùng `Depends(get_kpi_plan_for_user)`
> - Tất cả endpoint có `{month_id}` → dùng `Depends(get_kpi_plan_month_for_user)`
> - List endpoint: query filter `WHERE unit_id = user.unit_id` cho Manager (trong repository)
> - KHÔNG BAO GIỜ raise `HTTPException(403)` trong toàn bộ module KPI Planning
> - **Existing KPI endpoints** (`/api/admin/kpi-config`): cũng cần IDOR check. Hiện tại
>   `kpi_config.py` router chưa filter theo unit scope cho Manager. Phase A0 nên thêm
>   `get_kpi_config_for_user` dependency hoặc ít nhất filter query theo `user.unit_id`
>   cho GET/PUT/DELETE endpoints. Trả 404 khi Manager access KpiConfig ngoài unit mình.

---

## 3. Data Model

### 3.1 Prerequisite migration: `KpiConfig.target_value` Integer → NUMERIC

```sql
-- KpiConfig hiện tại lưu target_value dạng INTEGER.
-- Các KPI như conversion_rate (16.7%), win_rate (33.3%) cần thập phân.
-- Migration cần chạy TRƯỚC khi planning sync bắt đầu ghi dữ liệu.

-- CHỈ KpiConfig.target_value cần NUMERIC (vì chứa cả rates lẫn counts)
ALTER TABLE kpi_config
    ALTER COLUMN target_value TYPE NUMERIC(12,2) USING target_value::NUMERIC(12,2);

-- KpiTarget: GIỮ INTEGER — chỉ đếm enrollment (không có tỷ lệ)
-- annual_target = 300 (hồ sơ), achieved_ytd = 67 (hồ sơ) → luôn nguyên
-- Nếu sau này thêm kpi_code khác cần decimal, tạo bảng mới thay vì sửa

-- KpiMonthlySnapshot: GIỮ INTEGER — cùng semantics với KpiTarget
-- target_value/actual_value/gap đều là snapshot enrollment counts
```

> **Backward compatible**: Existing integer values trong KpiConfig (e.g. 10, 85) tự cast sang
> NUMERIC (10.00, 85.00). Code hiện tại so sánh `>`, `<` vẫn hoạt động.

### 3.2 Bảng mới: `kpi_plan`

```sql
CREATE TABLE kpi_plan (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    unit_id         INTEGER NOT NULL REFERENCES organization_unit(id) ON DELETE CASCADE,  -- bắt buộc, không có global plan
    officer_id      INTEGER REFERENCES "user"(id) ON DELETE CASCADE,  -- NULL = unit plan
    fiscal_year     INTEGER NOT NULL,

    -- Anchor input
    annual_enrollment_target  INTEGER NOT NULL,  -- 300

    -- Guardrails
    sla_target              NUMERIC(5,2) NOT NULL DEFAULT 85.00,   -- %
    response_time_target    NUMERIC(5,2) NOT NULL DEFAULT 2.00,    -- hours

    -- Seasonal weights (JSON array of 12 floats, sum ≈ 1.0)
    -- NULL = dùng DEFAULT_ENROLLMENT_WEIGHTS
    seasonal_weights        JSONB,

    -- Meta
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_by      INTEGER REFERENCES "user"(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ⚠️ PostgreSQL: NULL != NULL trong unique index.
-- Nếu officer_id IS NULL (unit plan), 1 index gộp sẽ cho phép duplicate.
-- Giải pháp: 2 partial indexes tách biệt.

-- Unit plan: 1 plan active per unit per year
CREATE UNIQUE INDEX uix_kpi_plan_active_unit
ON kpi_plan (unit_id, fiscal_year)
WHERE is_active = TRUE AND officer_id IS NULL;

-- Officer plan: 1 plan active per officer per unit per year
CREATE UNIQUE INDEX uix_kpi_plan_active_officer
ON kpi_plan (unit_id, officer_id, fiscal_year)
WHERE is_active = TRUE AND officer_id IS NOT NULL;

COMMENT ON TABLE kpi_plan IS 'KPI planning — reverse-funnel từ annual target ra 7 KPI tháng + 1 KPI năm';
```

### 3.3 Bảng mới: `kpi_plan_month`

```sql
CREATE TABLE kpi_plan_month (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    plan_id         INTEGER NOT NULL REFERENCES kpi_plan(id) ON DELETE CASCADE,
    month           INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),

    -- Distributable inputs
    enrollment_target       INTEGER NOT NULL,            -- M_t: 46
    working_days            INTEGER NOT NULL DEFAULT 0,  -- WD_t: 26 (0 = tháng nghỉ toàn bộ)
    weight                  NUMERIC(6,4) NOT NULL,       -- 0.1530

    -- Historical factors (computed or manual)
    k_factor                NUMERIC(6,2) NOT NULL DEFAULT 7.00,  -- k_t
    lead_forecast           INTEGER,                     -- L_t (NULL = 6×M_t)
    close_forecast          INTEGER,                     -- C_t (NULL = 3×M_t)

    -- Derived KPI targets (auto-calculated, overridable per-field)
    -- NULL = không tính được (WD_t=0, M_t=0, etc.) → UI hiển thị "N/A"
    consultations_daily     INTEGER,                     -- NULL khi WD_t=0
    conversion_rate         NUMERIC(6,2),                -- % (NULL khi L_t=0)
    win_rate                NUMERIC(6,2),                -- % (NULL khi C_t=0)
    consultation_effectiveness NUMERIC(6,2),             -- %

    -- Per-field override tracking
    -- Ví dụ: {"consultations_daily": true, "win_rate": true}
    -- Tính lại chỉ chừa field nằm trong JSONB này
    overridden_fields       JSONB NOT NULL DEFAULT '{}',
    override_reason         TEXT,           -- DB nullable, nhưng API enforce NOT NULL khi overridden_fields != '{}'
    overridden_by           INTEGER REFERENCES "user"(id),  -- idem
    overridden_at           TIMESTAMPTZ,    -- idem, service tự set = now()

    -- ⚠️ DB cho nullable vì record mới (chưa override) không cần giá trị.
    -- API validation: khi overridden_fields != '{}', bắt buộc:
    --   override_reason NOT NULL AND len >= 5
    --   overridden_by NOT NULL (service tự set từ current_user)
    --   overridden_at NOT NULL (service tự set = now())

    -- Actuals (filled by sync job at month end)
    actual_enrollments              INTEGER,
    actual_consultations_avg        NUMERIC(6,2),
    actual_conversion_rate          NUMERIC(6,2),
    actual_win_rate                 NUMERIC(6,2),
    actual_consultation_effectiveness NUMERIC(6,2),
    actual_sla_compliance_rate      NUMERIC(6,2),

    -- Audit
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    UNIQUE (plan_id, month)
);

COMMENT ON TABLE kpi_plan_month IS 'Monthly breakdown of KPI plan with derived targets and actuals';
```

### 3.3 Bảng mới: `holiday_calendar`

```sql
CREATE TABLE holiday_calendar (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    date            DATE NOT NULL UNIQUE,
    name            VARCHAR(200) NOT NULL,       -- "Tết Nguyên Đán"
    year            INTEGER NOT NULL,
    is_recurring    BOOLEAN NOT NULL DEFAULT FALSE,  -- TRUE = lặp hàng năm (1/1, 30/4, ...)
    created_by      INTEGER REFERENCES "user"(id),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Seed VN holidays 2026
INSERT INTO holiday_calendar (date, name, year, is_recurring) VALUES
('2026-01-01', 'Tết Dương lịch', 2026, TRUE),
('2026-01-28', 'Tết Nguyên Đán (28 Tết)', 2026, FALSE),
('2026-01-29', 'Tết Nguyên Đán (29 Tết)', 2026, FALSE),
('2026-01-30', 'Tết Nguyên Đán (30 Tết)', 2026, FALSE),
('2026-01-31', 'Tết Nguyên Đán (Mùng 1)', 2026, FALSE),
('2026-02-01', 'Tết Nguyên Đán (Mùng 2)', 2026, FALSE),
('2026-02-02', 'Tết Nguyên Đán (Mùng 3)', 2026, FALSE),
('2026-04-30', 'Ngày Giải phóng', 2026, TRUE),
('2026-05-01', 'Ngày Quốc tế Lao động', 2026, TRUE),
('2026-09-02', 'Ngày Quốc khánh', 2026, TRUE),
('2026-09-03', 'Nghỉ bù Quốc khánh', 2026, FALSE),
('2026-04-07', 'Giỗ Tổ Hùng Vương', 2026, FALSE);

-- LƯU Ý: Giỗ Tổ Hùng Vương (10/3 âm lịch) và Tết Nguyên Đán theo âm lịch
-- → is_recurring = FALSE, admin cần seed ngày cụ thể cho mỗi năm mới
-- → Admin UI có nút "Tạo ngày lễ năm [X]" để nhập các ngày âm lịch
```

---

## 4. Validation Rules

### 4.1 `seasonal_weights`

- Đúng 12 số, mỗi số lớn hơn 0, tổng trong khoảng 0,99 tới 1,01 (`kpi_allocation.validated_weights`)
- Làm tròn 4 chữ số thập phân trước khi lưu; gửi lại số cũ là không đổi gì

### 4.2 `annual_enrollment_target`

- Số nguyên từ 1 tới 10.000
- Không thấp hơn phần đã giao cho cán bộ của đơn vị

### 4.3 Guardrails

- `sla_target`: 0-100 (%)
- `response_time_target`: 1-48 (hours)

---

## 5. Service Layer

> **MANDATORY RULE**: Service KHÔNG BAO GIỜ gọi `await db.commit()`.
> Service chỉ `flush()` (hoặc không flush). Router gọi `commit()` sau khi service trả về.
> **Ngoại lệ duy nhất**: Celery tasks tự quản session → được phép `commit()`.
> Xem `Backend_FastAPI/CLAUDE.md` — "Router commits, Service flushes".

### 5.1 `kpi_planning_service.py`

Mọi thao tác ghi khoá kế hoạch đơn vị trước, kiểm luật bằng `kpi_allocation`, tính lại ngày công và số ước tính của các tháng bị đổi, rồi ghi vết. Chỉ `flush()`; trả về `(kết quả, callback)`.

| Hàm | Việc |
|-----|------|
| `create_plan`, `clone_plan` | Lập kế hoạch đơn vị, chép sang năm khác; luôn chia đủ 12 tháng |
| `update_plan` | Sửa chỉ tiêu, tỷ trọng, SLA, giờ phản hồi; chia lại từ tháng đang mở |
| `delete_plan` | Xoá mềm kế hoạch đơn vị khi không còn kế hoạch cán bộ |
| `regenerate_plan` | Tính lại ngày công và số ước tính sau khi sửa lịch nghỉ, không đổi chỉ tiêu |
| `preview_plan` | Xem trước bằng đúng các hàm của lúc lưu, không ghi gì |
| `allocate_officers` | Giao mới, sửa, giao tiếp cho một hay nhiều cán bộ, cả loạt trong một giao dịch |
| `suggest_allocations` | Gợi ý chia đều, chỉ đọc. Trong số đang chọn có người không còn nhận được thì từ chối, nêu tên và lý do |
| `release_officer` | Trả phần còn lại của một cán bộ về đơn vị |
| `override_months`, `override_working_days`, `reset_month_override` | Đặt tay và bỏ đặt tay từng tháng |
| `list_plan_history` | Ai đã đổi gì, lúc nào, vì sao |
| `fill_month_actuals` | Điền số thực đạt của một tháng |

### 5.2 `calendar_service.py` — Working days

```python
async def count_working_days(db, year: int, month: int, *, before: date | None = None) -> int:
    """
    Đếm ngày T2-T7 trong tháng, trừ ngày lễ từ holiday_calendar.
    Bao gồm cả ngày lễ is_recurring=TRUE (match theo tháng/ngày)
    và is_recurring=FALSE (match theo date chính xác).
    Có `before` thì chỉ đếm các ngày trước ngày ấy.
    """
```

---

## 6. Celery Jobs

Hai tác vụ trong `tasks/cache_tasks.py`, chỉ điền số thực đạt, không đổi chỉ tiêu hay mục tiêu nào. Mỗi kế hoạch lưu riêng, một kế hoạch lỗi không ảnh hưởng kế hoạch khác.

| Tác vụ | Lịch | Việc |
|--------|------|------|
| `sync_kpi_plan_monthly_task` | Ngày 1 hằng tháng | `fill_month_actuals` cho tháng vừa xong |
| `sync_kpi_plan_actuals_daily_task` | Hằng ngày | `fill_month_actuals` cho tháng đang chạy, tính tới hết hôm qua |

---

## 7. API Endpoints

> **Thin Client Doctrine**: Frontend KHÔNG BAO GIỜ tự tính KPI (Largest Remainder,
> `ceil(M_t × k_t / WD_t)`, conversion rates). Mọi tính toán 100% server-side.
> Khi admin kéo slider weights → frontend gọi `POST /plans/preview` (debounced 300ms)
> → backend trả về 12 bộ KPI → frontend chỉ render.

### Kế hoạch (`/api/admin/kpi-planning`)

| Method | Endpoint | Mô tả |
|--------|----------|-------|
| `POST` | `/plans` | Lập kế hoạch đơn vị |
| `GET` | `/plans` | Danh sách, lọc theo năm, đơn vị, cán bộ |
| `GET` | `/plans/{id}` | Chi tiết kèm 12 tháng |
| `PUT` | `/plans/{id}` | Sửa kế hoạch đơn vị, kèm lý do |
| `DELETE` | `/plans/{id}` | Xoá mềm kế hoạch đơn vị, kèm lý do |
| `GET` | `/plans/{id}/history` | Lịch sử thay đổi |
| `POST` | `/plans/{id}/clone` | Chép kế hoạch đơn vị sang năm khác |
| `POST` | `/plans/{id}/regenerate` | Tính lại ngày công và số ước tính |
| `POST` | `/plans/preview` | Xem trước, không ghi. Frontend gọi debounced |
| `POST` | `/plans/{id}/allocations` | Giao chỉ tiêu cho cán bộ, kèm lý do |
| `GET` | `/plans/{id}/allocations/suggestion` | Gợi ý chia đều |
| `POST` | `/plans/{id}/release` | Trả chỉ tiêu của một cán bộ về đơn vị, kèm lý do |
| `PUT` | `/months/{id}/override` | Đặt tay mục tiêu của một tháng, kèm lý do |
| `PUT` | `/months/batch-override` | Đặt cùng mức cho nhiều tháng, cả loạt được hoặc cả loạt không |
| `POST` | `/months/{id}/reset` | Bỏ đặt tay; ngày công thì chỉ quản trị bỏ được |
| `PUT` | `/months/{id}/working-days` | Đặt tay ngày công |

Bảng chỉ tiêu của cả trường: `GET /api/admin/kpi-setup/coverage?fiscal_year=`.

### Lịch nghỉ (`/api/admin/kpi-planning/holidays`)

| Method | Endpoint | Mô tả |
|--------|----------|-------|
| `GET` | `/holidays` | Danh sách, lọc theo năm |
| `GET` | `/holidays/status/{year}` | Năm ấy đã đủ lịch nghỉ chưa (xem bên dưới) |
| `POST` | `/holidays` | Thêm ngày nghỉ |
| `PUT` | `/holidays/{id}` | Sửa ngày nghỉ |
| `DELETE` | `/holidays/{id}` | Xoá ngày nghỉ |
| `POST` | `/holidays/seed/{year}` | Chép các ngày nghỉ cố định sang năm mới |

#### Holiday Calendar Warning (rủi ro vận hành)

> **Vấn đề**: Ngày lễ âm lịch (Tết Nguyên Đán, Giỗ Tổ Hùng Vương) thay đổi mỗi năm.
> Nếu admin quên seed ngày lễ cho năm mới, `count_working_days()` sẽ trả WD_t sai
> (thiếu trừ ngày lễ) → KPI targets sai.

**Giải pháp**: Endpoint `GET /holidays/status/{year}` + Celery warning.

```python
# GET /holidays/status/2027 → Response:
{
    "year": 2027,
    "total_holidays": 3,           # Chỉ có 3 ngày recurring (1/1, 30/4, 1/5)
    "has_lunar_holidays": false,    # Thiếu Tết, Giỗ Tổ
    "is_complete": false,
    "warning": "Chưa cấu hình ngày nghỉ Tết Nguyên Đán và Giỗ Tổ Hùng Vương cho năm 2027"
}

# Celery check (chạy 1/11 hàng năm — 2 tháng trước năm mới):
@celery_app.task
def check_next_year_holidays():
    """
    Kiểm tra holiday_calendar cho năm kế tiếp.
    Nếu < 8 ngày lễ (threshold) → tạo notification cho Admin.
    """
```

> **Admin Dashboard**: Hiển thị banner warning nếu `is_complete = false` cho năm hiện tại hoặc năm kế tiếp.

---

## 8. Integration với hệ thống hiện có

### 8.1 Mã chỉ số

Tám mã, tên hiển thị, mặc định và luật so sánh ở `services/kpi_catalog.py`; giao diện đọc qua `GET /api/meta/kpi-catalog`.

### 8.2 Đường đi của số liệu

```
Quản trị lập kế hoạch đơn vị, giao cho từng cán bộ
        ↓ ghi
KpiPlan + KpiPlanMonth                     KpiConfig (định mức do người đặt)
        ↓ đọc thẳng                                ↓ đọc thẳng
        └───────────────  kpi_resolver  ───────────┘
                               ↓
        Trang cán bộ, trang đội, bảng theo tháng, khuyến nghị
```

### 8.5 Recommendation engine — config-driven thresholds

> **Vấn đề**: `recommendation_engine.py` hardcode `THRESHOLDS` dict (line 52).
> Khi planning engine thay đổi target theo mùa, threshold cố định sẽ không phù hợp.

**Giải pháp**: Phase P3 — chuyển threshold sang đọc từ KpiConfig scope.

```python
# HIỆN TẠI (hardcoded):
THRESHOLDS = {
    "consultations_gap_critical": 0.5,   # < 50% of target
    "conversion_rate_low": 10,           # < 10%
    ...
}

# SAU (config-driven, Phase P3):
async def get_recommendation_thresholds(
    db: AsyncSession,
    officer_id: int,
    unit_id: int,
) -> dict:
    """
    Đọc threshold từ KpiConfig hoặc system config.
    Fallback về THRESHOLDS hardcoded nếu chưa có config.
    """
    # Ưu tiên: officer config → unit config → global config → hardcoded
    thresholds = dict(DEFAULT_THRESHOLDS)  # copy hardcoded as base
    # Override với config nếu có...
    return thresholds
```

> **Lưu ý**: Phase A-B KHÔNG cần sửa recommendation. Vẫn hoạt động vì threshold hardcoded
> là tỷ lệ tương đối (50% of target), không phải absolute value.
> Chỉ sửa ở Phase P3 khi có đủ data để tune thresholds per scope.

---

## 9. Seasonal Weights mặc định

```python
DEFAULT_ENROLLMENT_WEIGHTS = {
    1:  0.040,   # T1:  12/300 — sau Tết
    2:  0.033,   # T2:  10/300 — Tết
    3:  0.050,   # T3:  15/300 — bắt đầu tăng
    4:  0.060,   # T4:  18/300
    5:  0.073,   # T5:  22/300 — trước cao điểm
    6:  0.127,   # T6:  38/300 — CAO ĐIỂM
    7:  0.153,   # T7:  46/300 — CAO ĐIỂM ĐỈNH
    8:  0.160,   # T8:  48/300 — CAO ĐIỂM ĐỈNH
    9:  0.133,   # T9:  40/300 — CAO ĐIỂM
    10: 0.093,   # T10: 28/300 — cao điểm cuối
    11: 0.043,   # T11: 13/300 — giảm
    12: 0.033,   # T12: 10/300 — thấp nhất
}
# Sum = 0.998 → Largest Remainder reconciliation phân bổ diff cho tháng có remainder cao nhất
```

### Ví dụ output cho 300 nhập học/năm

| Tháng | M_t | WD_t | k_t | consultations_daily | conversion_rate | win_rate |
|-------|-----|------|-----|--------------------:|----------------:|---------:|
| T1 | 12 | 21 | 7 | 4 | 16.7% | 33.3% |
| T2 | 10 | 18 | 7 | 4 | 16.7% | 33.3% |
| T3 | 15 | 23 | 7 | 5 | 16.7% | 33.3% |
| T4 | 18 | 22 | 7 | 6 | 16.7% | 33.3% |
| T5 | 22 | 21 | 7 | 8 | 16.7% | 33.3% |
| T6 | 38 | 22 | 7 | 13 | 16.7% | 33.3% |
| **T7** | **46** | **26** | **7** | **13** | **16.7%** | **33.3%** |
| **T8** | **48** | **23** | **7** | **15** | **16.7%** | **33.3%** |
| T9 | 40 | 22 | 7 | 13 | 16.7% | 33.3% |
| T10 | 28 | 22 | 7 | 9 | 16.7% | 33.3% |
| T11 | 13 | 21 | 7 | 5 | 16.7% | 33.3% |
| T12 | 10 | 23 | 7 | 4 | 16.7% | 33.3% |

> conversion_rate/win_rate đồng nhất vì dùng default L_t/C_t.

---

## 10. Edge Cases & Business Rules

### 10.1 Sửa chỉ tiêu đơn vị giữa năm

```
Tháng 6, quản trị đổi chỉ tiêu đơn vị 300 → 350

Tháng 1-5: giữ nguyên chỉ tiêu đã giao, tổng 77
Phần chia lại = 350 - 77 = 273, chia cho tháng 6-12 theo tỷ trọng của các tháng ấy
Số ước tính của tháng 6-12 tính lại theo chỉ tiêu mới, chừa ô đã đặt tay
```

- Không hạ được xuống dưới phần đã giao cho cán bộ.
- Đổi tỷ trọng thì chia lại cả cán bộ theo tỷ trọng mới; tổng năm của từng người giữ nguyên.
- Đổi riêng SLA hoặc giờ phản hồi thì không chạm chỉ tiêu.

### 10.2 Xoá kế hoạch đơn vị

Còn kế hoạch cán bộ nào thì máy từ chối: trả hết về đơn vị rồi mới xoá được. Cán bộ đã có chỉ tiêu ở tháng đã qua thì không xoá được nữa, chỉ hạ được chỉ tiêu đơn vị. Xoá là xoá mềm, lịch sử vẫn xem được.

### 10.3 Giao cho cán bộ

```
Đơn vị được giao 1.200 em
Cán bộ A: 300, cán bộ B: 300  → đã giao 600, còn 600
Cán bộ C, D: chưa giao        → thấy "Chưa giao chỉ tiêu"
```

- Giao vượt phần còn lại thì cả loạt bị từ chối, không ghi người nào.
- "Chia đều phần còn lại" chỉ là gợi ý; quản trị sửa rồi mới lưu. Phần dư lẻ cộng lần lượt cho từng người nên tổng luôn đúng.
- Mỗi dòng gửi kèm con số người giao đang thấy; đã có ai đổi trước đó thì máy từ chối và mời tải lại.

### 10.4 Cán bộ vào giữa năm, nghỉ, chuyển đơn vị

- Vào giữa năm: giao từ tháng đang mở hoặc tháng sau. Các tháng trước ghi "Chưa giao".
- Nghỉ hoặc chuyển đi: phần đã giao vẫn tính cho đơn vị cũ tới khi quản trị bấm trả về. Bảng chỉ tiêu nhắc những người này.
- Chuyển đơn vị: đơn vị mới chỉ giao được các tháng mà đơn vị cũ không còn giao.

### 10.5 Division-by-zero / NULL KPIs

Xem section 1 "Division-by-zero & NULL semantics".

---

## 11. Instrumentation: Assignment Decision Log (v2.1 prep)

> **Mục đích**: Chuẩn bị dữ liệu cho fairness allocation v2.1.
> Auto-assign hiện có eligible pool ở runtime nhưng không lưu lại.
> Thêm logging ngay Phase A (không đổi logic assign) để sau có data phân tích.

```sql
CREATE TABLE assignment_decision_log (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    lead_id             INTEGER NOT NULL REFERENCES lead(id) ON DELETE CASCADE,
    assigned_officer_id INTEGER REFERENCES "user"(id),       -- NULL nếu không assign được
    decision_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- Context snapshot tại thời điểm quyết định
    eligible_officer_ids   INTEGER[] NOT NULL,    -- pool trước khi chọn
    channel                VARCHAR(50),           -- "auto", "manual", "round_robin"
    unit_id                INTEGER REFERENCES organization_unit(id),

    -- Scoring factors (snapshot, không FK)
    scores_snapshot        JSONB,                 -- {"officer_1": 85, "officer_2": 72, ...}
    capacity_snapshot      JSONB,                 -- {"officer_1": {"current": 12, "max": 20}, ...}

    -- Result
    reason                 VARCHAR(200)           -- "lowest_workload", "round_robin", "manual_override"
);

CREATE INDEX idx_assignment_log_lead ON assignment_decision_log(lead_id);
CREATE INDEX idx_assignment_log_officer ON assignment_decision_log(assigned_officer_id);
CREATE INDEX idx_assignment_log_time ON assignment_decision_log(decision_at);
```

> **Phase A**: Thêm bảng + ghi log trong `assignment_service.py` (1 dòng `await log_decision(...)` sau assign).
> **Phase P2** (sau 1-2 tháng data): Dùng log để tính fairness metrics, redistribute workload.

---

## 13. Ví dụ End-to-End

```
1. Quản trị lập kế hoạch năm 2026 cho một đơn vị: 300 em
   → 12 tháng chia theo tỷ trọng, tổng đúng 300; xem trước và số lưu là một
2. Mở Bảng chỉ tiêu, "Chia đều phần còn lại" cho 4 cán bộ → 75 em mỗi người, lưu cả loạt
3. Cán bộ mở trang của mình → thấy ngay 75 em cả năm và số của từng tháng
4. Quản lý đặt tháng 8: 16 lượt tư vấn mỗi ngày cho mỗi cán bộ của đơn vị
   → mọi cán bộ chưa có số riêng thấy 16 trong tháng 8, tháng khác không đổi
5. Tháng 6, một cán bộ nghỉ → quản trị bấm "Trả về", từ tháng 7
   → phần tháng 1-6 vẫn tính cho người ấy, phần còn lại về đơn vị để giao tiếp
6. Cuối năm chép kế hoạch đơn vị sang 2027, sửa chỉ tiêu, giao lại cho từng người
```

---

## 14. Ca kiểm

- Phép chia và luật giao: `tests/unit/test_kpi_allocation.py`
- Thao tác ghi, khoá, vết: `tests/services/test_kpi_planning_write.py`
- Đường gọi và quyền: `tests/api/test_kpi_planning_api.py`, `test_kpi_config_api.py`, `test_kpi_setup.py`
- Trang cán bộ, trang đội: `tests/api/test_kpi_officer_pages.py`
- Thứ tự tra mục tiêu: `tests/unit/test_kpi_resolver.py`
- Tác vụ nền: `tests/services/test_kpi_tasks.py`

---

## 15. Daily KPIs — Ops + Quality

> **Scope**: 7 KPI ngày bổ sung cho officer dashboard.
> Không cần migration mới — tất cả data source đã tồn tại.
> Chỉ cần thêm repository methods, service logic, schema fields, frontend cards.

### 15.1 Tổng quan

| Nhóm | KPI code | Tên | Công thức |
|------|----------|-----|-----------|
| **Ops** | `consultations_today` | Số tư vấn trong ngày | `H_D = count(consultation)` ngày D |
| **Ops** | `consultations_target` | Chỉ tiêu tư vấn/ngày | Tra bằng `kpi_resolver` (mục 0) |
| **Quality** | `verified_consultations_daily` | Tư vấn hợp lệ/ngày | `V_D = count(DISTINCT lead_id)` ngày D, lọc chất lượng |
| **Quality** | `quality_rate_daily` | Tỷ lệ tư vấn chất lượng | `V_D / H_D × 100` |
| **Quality** | `followup_commitment_rate` | Tỷ lệ có cam kết follow-up | `F_D / V_D_non_final × 100` |
| **Quality-Rolling** | `progress_rate_d7` | Tỷ lệ tiến triển sau 7 ngày | `% leads trong V_D có progress trong D..D+7` |
| **Quality-Rolling** | `rollback_rate_d3` | Tỷ lệ tụt trạng thái sau 3 ngày | `% leads trong V_D bị rollback trong D..D+3` |

### 15.2 Quy tắc chống gian lận (chốt)

| # | Quy tắc | Lý do |
|---|---------|-------|
| 1 | Loại `method = 'system'` (NULL-safe) | Dùng `IS DISTINCT FROM 'system'` (không phải `!=`). `method` nullable trong model (`lead.py:280`). SQL `NULL != 'system'` = NULL → bị loại nhầm. `IS DISTINCT FROM` giữ NULL records |
| 2 | `verified_consultations_daily` đếm `DISTINCT lead_id` | Chống spam nhiều log cho cùng 1 lead trong ngày |
| 3 | Không dùng `duration_minutes` làm điều kiện bắt buộc | Dễ fake, khó validate. System consultations đã có `duration_minutes=0` |
| 4 | Rolling KPIs (`progress_rate_d7`, `rollback_rate_d3`) có độ trễ | Dữ liệu D+7/D+3 cần thời gian thu thập. UI hiển thị data từ 7/3 ngày trước |

### 15.3 Chi tiết từng KPI

#### Timezone convention (áp dụng tất cả query ngày)

> **Chốt**: Business day = `Asia/Ho_Chi_Minh` (UTC+7).
> Tất cả query ngày dùng **range [day_start, day_end)** thay vì `DATE(...)`.
> Lý do: `DATE(timestamptz)` phụ thuộc session timezone, kém index.

```python
# Python helper — dùng cho tất cả query bên dưới
from zoneinfo import ZoneInfo
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
day_start = datetime(year, month, day, tzinfo=VN_TZ)  # 00:00:00+07
day_end = day_start + timedelta(days=1)                # 00:00:00+07 ngày kế
# Query: WHERE c.consultation_date >= :day_start AND c.consultation_date < :day_end
```

#### `consultations_today` (H_D)

```sql
SELECT COUNT(*)
FROM consultation c
WHERE c.consultation_date >= :day_start AND c.consultation_date < :day_end  -- range, index-friendly
  AND c.officer_id = :officer_id
  AND c.deleted_at IS NULL
  AND c.method IS DISTINCT FROM 'system'  -- NULL-safe: method=NULL vẫn pass
```

> **Đã có sẵn** trong `officer_service.get_enhanced_dashboard_stats()`.
> ⚠️ **Code hiện tại CHƯA filter** `method != 'system'` — đang đếm tất cả consultations
> bao gồm cả system-generated từ admission flow (`admission_service.py:820`).
> Task D5 bắt buộc implement filter này trước khi ship Daily Quality KPIs.

#### `consultations_target`

Tra bằng `kpi_resolver` (mục 0).

#### `verified_consultations_daily` (V_D)

**Định nghĩa**: Số lead DISTINCT được tư vấn hợp lệ trong ngày D.

**Điều kiện "hợp lệ"**:
1. `method != 'system'` — loại consultation tự động
2. `deleted_at IS NULL` — loại soft-deleted
3. `consultation_status.counts_for_funnel = TRUE` — status có ý nghĩa phễu
4. `consultation_status.updates_pipeline = TRUE` — status thay đổi pipeline
5. Có `lead_status_history` entry cho cùng `lead_id` trong cùng ngày D **(Phương án A)**

```sql
SELECT COUNT(DISTINCT c.lead_id)
FROM consultation c
JOIN consultation_status cs ON c.consultation_status_id = cs.id
WHERE c.consultation_date >= :day_start AND c.consultation_date < :day_end
  AND c.officer_id = :officer_id
  AND c.deleted_at IS NULL
  AND c.method IS DISTINCT FROM 'system'  -- NULL-safe: method=NULL vẫn pass
  AND cs.counts_for_funnel = TRUE
  AND cs.updates_pipeline = TRUE
  AND EXISTS (
      SELECT 1 FROM lead_status_history lsh
      WHERE lsh.lead_id = c.lead_id
        AND lsh.changed_at >= :day_start AND lsh.changed_at < :day_end
  )
```

> **Lưu ý**: `DISTINCT lead_id` — officer tư vấn lead X 3 lần trong ngày → đếm 1.
> Lead X tư vấn lại vào ngày khác → đếm 1 lần cho ngày đó. Đây là hành vi mong muốn.

#### `quality_rate_daily`

```python
quality_rate = (V_D / H_D * 100) if H_D > 0 else None
# NULL khi không có tư vấn nào trong ngày → UI hiển thị "N/A"
```

#### `followup_commitment_rate`

**Định nghĩa**: Trong tập V_D non-final, bao nhiêu % có `scheduled_at` hợp lệ.

**"Hợp lệ"** = `scheduled_at IS NOT NULL AND scheduled_at > consultation_date`

```sql
-- Tử số: verified non-final consultations có follow-up hẹn lịch
SELECT COUNT(DISTINCT c.lead_id)
FROM consultation c
JOIN consultation_status cs ON c.consultation_status_id = cs.id
WHERE c.consultation_date >= :day_start AND c.consultation_date < :day_end
  AND c.officer_id = :officer_id
  AND c.deleted_at IS NULL
  AND c.method IS DISTINCT FROM 'system'  -- NULL-safe: method=NULL vẫn pass
  AND cs.counts_for_funnel = TRUE
  AND cs.updates_pipeline = TRUE
  AND cs.is_final = FALSE                          -- chỉ non-final
  AND c.scheduled_at IS NOT NULL                   -- có hẹn follow-up
  AND c.scheduled_at > c.consultation_date         -- hẹn sau thời điểm tư vấn
  AND EXISTS (
      SELECT 1 FROM lead_status_history lsh
      WHERE lsh.lead_id = c.lead_id
        AND lsh.changed_at >= :day_start AND lsh.changed_at < :day_end
  )

-- Mẫu số: V_D_non_final = verified consultations non-final (query tương tự, bỏ scheduled_at conditions)
```

#### `progress_rate_d7`

**Định nghĩa**: Trong tập lead_ids của V_D, bao nhiêu % có tiến triển trong 7 ngày.

**"Tiến triển"** = bất kỳ điều nào sau, VỚI điều kiện outcome không âm:
- `new_pipeline_stage.order > old_pipeline_stage.order` **VÀ** outcome không phải `'negative'` (loại case lên stage nhưng kết quả xấu, VD: chuyển sang stage "Lost" có order cao)
- `new_consultation_status.is_final = TRUE AND outcome_type = 'positive'` (vào final tích cực)

```sql
-- Bước 1: Lấy V_D lead_ids (từ query verified_consultations_daily)
-- Bước 2: Đếm leads có progress
SELECT COUNT(DISTINCT lsh.lead_id)
FROM lead_status_history lsh
JOIN pipeline_stage old_ps ON lsh.old_pipeline_stage_id = old_ps.id
JOIN pipeline_stage new_ps ON lsh.new_pipeline_stage_id = new_ps.id
WHERE lsh.lead_id IN (:verified_lead_ids_day_D)
  AND lsh.changed_at > :day_D_end                      -- sau ngày tư vấn
  AND lsh.changed_at <= :day_D_end + INTERVAL '7 days'  -- trong 7 ngày
  AND (
      (new_ps."order" > old_ps."order"                  -- stage tiến lên
       AND NOT EXISTS (                                 -- nhưng KHÔNG phải outcome âm
           SELECT 1 FROM consultation_status cs_neg
           WHERE cs_neg.id = lsh.new_consultation_status_id
             AND cs_neg.outcome_type = 'negative'
       ))
      OR (new_ps.is_final_stage = TRUE                  -- hoặc vào final positive
          AND EXISTS (
              SELECT 1 FROM consultation_status cs2
              WHERE cs2.id = lsh.new_consultation_status_id
                AND cs2.outcome_type = 'positive'
          ))
  )

-- progress_rate = progress_count / total_V_D × 100
```

> **UI notice**: "Tỷ lệ tiến triển — dữ liệu tính từ 7 ngày trước"
> Khi hiển thị hôm nay (D=today), thực tế hiện data cho D=today-7.

#### `rollback_rate_d3`

**Định nghĩa**: Trong tập lead_ids của V_D, bao nhiêu % bị tụt trạng thái trong 3 ngày.

**"Tụt"** = `new_pipeline_stage.order < old_pipeline_stage.order` (xuống stage thấp hơn)

```sql
SELECT COUNT(DISTINCT lsh.lead_id)
FROM lead_status_history lsh
JOIN pipeline_stage old_ps ON lsh.old_pipeline_stage_id = old_ps.id
JOIN pipeline_stage new_ps ON lsh.new_pipeline_stage_id = new_ps.id
WHERE lsh.lead_id IN (:verified_lead_ids_day_D)
  AND lsh.changed_at > :day_D_end
  AND lsh.changed_at <= :day_D_end + INTERVAL '3 days'
  AND new_ps."order" < old_ps."order"                   -- stage tụt xuống

-- rollback_rate = rollback_count / total_V_D × 100
```

> **KHÔNG dùng `changed_by_user_id IS NULL`** làm tiêu chí loại trừ.
> Nhiều system-like transitions vẫn có actor user (VD: admission flow projections
> ghi `actor.id` dù là system action). Bám theo stage order thuần túy.

> **Tính gross rollback**: Lead tụt rồi lên lại trong 3 ngày → vẫn đếm rollback.
> Net rollback quá phức tạp cho MVP.

### 15.4 Data Sources — xác nhận tồn tại

| Data | Model | Field | Indexed? | Ref |
|------|-------|-------|----------|-----|
| Consultation date | `Consultation` | `consultation_date` | ✅ | `lead.py:270` |
| Consultation method | `Consultation` | `method` (String, có `"system"`) | ❌ | `lead.py:280` |
| Scheduled follow-up | `Consultation` | `scheduled_at` | ✅ | `lead.py:277` |
| Soft delete | `Consultation` | `deleted_at` | ✅ | `lead.py:290` |
| Funnel counting | `ConsultationStatus` | `counts_for_funnel` (Boolean) | ❌ | `pipeline.py:188` |
| Pipeline update | `ConsultationStatus` | `updates_pipeline` (Boolean) | ❌ | `pipeline.py:179` |
| Final status | `ConsultationStatus` | `is_final` (Boolean) | ❌ | `pipeline.py:144` |
| Outcome type | `ConsultationStatus` | `outcome_type` (String) | ❌ | `pipeline.py:152` |
| Stage order | `PipelineStage` | `order` (Integer, unique) | ✅ (implicit) | `pipeline.py:79` |
| History timestamp | `LeadStatusHistory` | `changed_at` | ✅ | `lead_history.py:21` |
| History stages | `LeadStatusHistory` | `old/new_pipeline_stage_id` | ✅ | `lead_history.py:42-47` |
| System consultation | `admission_service` | `method="system"` | — | `admission_service.py:826` |

### 15.5 Performance indexes (khuyến nghị cho production)

```sql
-- Consultation: query theo ngày + officer thường xuyên
CREATE INDEX idx_consultation_daily_officer
ON consultation (officer_id, consultation_date)
WHERE deleted_at IS NULL;

-- Consultation: filter method != 'system' (nếu tỷ lệ system cao)
-- Không bắt buộc cho MVP, cân nhắc khi system consultations > 10% total

-- LeadStatusHistory: rolling window queries (D+3, D+7)
-- changed_at đã indexed. lead_id đã indexed. Đủ cho MVP.
-- Nếu chậm ở scale lớn → composite index:
CREATE INDEX idx_lsh_lead_changed
ON lead_status_history (lead_id, changed_at);
```

### 15.6 Implementation tasks

| Task | Files | Effort |
|------|-------|--------|
| D1. Repository: `count_human_consultations_daily()`, `count_verified_consultations_daily()` | `app/repositories/officer_repository.py` | S |
| D2. Repository: `get_followup_commitment_stats()` | `app/repositories/officer_repository.py` | S |
| D3. Repository: `get_progress_rate_d7()`, `get_rollback_rate_d3()` | `app/repositories/officer_repository.py` | M |
| D4. Service: thêm 5 quality KPIs vào `get_enhanced_dashboard_stats()` | `app/services/officer_service.py` | M |
| D5. Service: filter `method != 'system'` cho `consultations_today` hiện tại | `app/services/officer_service.py` | XS |
| D6. Schema: thêm 5 fields vào `KPIStats` | `app/schemas/officer.py` | S |
| D7. Frontend type: thêm 5 fields vào `KPIStats` interface | `frontend/src/hooks/useDashboardStats.ts` | S |
| D8. Frontend UI: Quality metrics section trong `KPICardsGrid` | `frontend/src/components/officer/dashboard/KPICardsGrid.tsx` | M |
| D9. Performance indexes (optional) | `alembic/versions/` | S |

> **Thứ tự khuyến nghị**: D5 → D1 → D6 → D7 (có thể ship riêng, dashboard hiện quality)
> → D2 → D3 → D4 → D8 (ship rolling metrics sau)

### 15.7 Schema changes

```python
# app/schemas/officer.py — thêm vào class KPIStats:

# Daily Quality KPIs
verified_consultations_daily: int = 0
quality_rate_daily: Optional[float] = None     # NULL khi H_D = 0
followup_commitment_rate: Optional[float] = None  # NULL khi V_D_non_final = 0

# Rolling Quality KPIs (data có độ trễ 7/3 ngày)
progress_rate_d7: Optional[float] = None       # NULL khi chưa đủ data
progress_rate_d7_date: Optional[date] = None   # Ngày D thực tế (today - 7)
rollback_rate_d3: Optional[float] = None       # NULL khi chưa đủ data
rollback_rate_d3_date: Optional[date] = None   # Ngày D thực tế (today - 3)
```

```typescript
// frontend/src/hooks/useDashboardStats.ts — thêm vào KPIStats interface:

verified_consultations_daily: number;
quality_rate_daily: number | null;
followup_commitment_rate: number | null;

progress_rate_d7: number | null;
progress_rate_d7_date: string | null;  // ISO date, hiển thị "Dữ liệu ngày DD/MM"
rollback_rate_d3: number | null;
rollback_rate_d3_date: string | null;
```
