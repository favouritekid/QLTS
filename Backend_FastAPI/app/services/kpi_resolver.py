# app/services/kpi_resolver.py
"""
Chỉ tiêu và mục tiêu mà một cán bộ nhìn thấy. MỘT đường đọc cho mọi màn hình.

Hai loại số, hai luật khác nhau:

- Chỉ tiêu NHẬP HỌC chỉ có khi đã giao cho chính cán bộ: cộng các kế hoạch của người ấy
  ở mọi đơn vị trong năm. Không có thì là ``None`` và màn hình ghi "chưa giao"; không
  suy từ đơn vị, không lấy số mặc định.
- Mục tiêu KHÁC luôn ra một con số, và chỉ lấy số do người đặt. Không ai đặt thì lấy
  mặc định của danh mục. Số máy ước tính trong kế hoạch không ra tới đây.
"""
from dataclasses import dataclass
from typing import Any, Collection, Dict, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.config import KpiPlan, KpiPlanMonth
from app.repositories.kpi_planning_repository import KpiPlanningRepository
from app.repositories.kpi_repository import KpiRepository
from app.services import kpi_allocation as ka
from app.services.kpi_catalog import (
    ENROLLMENT_CODES,
    METRIC_CATALOG,
    get_default,
    get_period_map,
)

#: Tên ô ngày công trong ``overridden_fields`` của một tháng.
WORKING_DAYS = "working_days"

#: (cán bộ, đơn vị, mã, tháng) -> số. Đơn vị ``None`` là toàn trường, tháng ``None`` là
#: áp cho mọi tháng.
NormKey = Tuple[Optional[int], Optional[int], str, Optional[int]]


def days_worked(
    rows: Sequence[KpiPlanMonth], calendar_days: int, *, month_is_over: bool = True
) -> int:
    """
    Số ngày công đem chia cho số lượt tư vấn của một tháng.

    ``rows`` là các kế hoạch đang giao tháng ấy, ``calendar_days`` là ngày công theo
    lịch (tháng đang chạy thì chỉ những ngày đã qua). Số đặt tay ở kế hoạch nào là phần
    của đơn vị ấy: bản cũ có người được hai đơn vị cùng giao một tháng, khi ấy cộng các
    phần lại, không quá lịch. Tháng đang chạy thì chưa biết số đặt tay đã đi được bao
    nhiêu ngày, nên cũng không quá số ngày đã qua.
    """
    days = [
        (
            row.working_days
            if WORKING_DAYS in (row.overridden_fields or {})
            else calendar_days
        )
        for row in rows
    ]
    most = max([calendar_days, *days]) if month_is_over else calendar_days
    return min(sum(days), most) if days else calendar_days


@dataclass(frozen=True)
class Norms:
    """Định mức do người đặt, đã nạp cho một nhóm cán bộ, đơn vị."""

    values: Mapping[NormKey, float]

    def get(
        self,
        code: str,
        *,
        officer_id: Optional[int] = None,
        unit_id: Optional[int] = None,
        month: Optional[int] = None,
    ) -> Optional[float]:
        """
        Số đặt ở ĐÚNG phạm vi ấy. ``None`` là chưa ai đặt; 0 là người đặt chọn số 0.

        Định mức riêng của cán bộ gắn với đơn vị lúc đặt, chuyển đơn vị thì không theo.
        """
        scope = (officer_id, unit_id, code)
        by_month = self.values.get((*scope, month))
        return by_month if by_month is not None else self.values.get((*scope, None))

    def nearest(
        self, code: str, officer_id: Optional[int], unit_id: Optional[int]
    ) -> Optional[float]:
        """Số đặt gần cán bộ nhất: của riêng người ấy, của đơn vị, rồi toàn trường."""
        return _first(
            (
                self.get(code, officer_id=officer_id, unit_id=unit_id),
                self.get(code, unit_id=unit_id),
                self.get(code),
            )
        )


def _first(candidates: Sequence[Optional[float]]) -> Optional[float]:
    return next((value for value in candidates if value is not None), None)


async def load_norms(
    db: AsyncSession,
    periods: Mapping[str, str],
    *,
    officer_ids: Collection[int] = (),
    unit_ids: Collection[int] = (),
    fiscal_year: Optional[int] = None,
) -> Norms:
    """``periods`` là ``{mã: loại kỳ}``. Một câu truy vấn, bao nhiêu cán bộ cũng vậy."""
    rows = await KpiRepository(db).list_norms(
        periods, officer_ids=officer_ids, unit_ids=unit_ids, fiscal_year=fiscal_year
    )
    # Hàng mới nhất đứng cuối nên đè lên hàng trùng cũ hơn.
    return Norms(
        {
            (row.officer_id, row.unit_id, row.kpi_code, row.effective_month): float(
                row.target_value
            )
            for row in rows
        }
    )


@dataclass(frozen=True)
class OfficerYear:
    """Chỉ tiêu và mục tiêu của một cán bộ trong một năm."""

    officer_id: int
    unit_id: Optional[int]
    plans: Sequence[KpiPlan]
    unit_plan: Optional[KpiPlan]
    norms: Norms

    @property
    def annual_enrollment(self) -> Optional[int]:
        return ka.allocated_total(self.plans) if self.plans else None

    def _rows(self, month: int) -> List[KpiPlanMonth]:
        return [m for plan in self.plans for m in plan.months if m.month == month]

    def allocated_rows(self, month: int) -> List[KpiPlanMonth]:
        """Các kế hoạch đang giao tháng ấy: nhiều nhất một, trừ dữ liệu bản cũ."""
        return [m for m in self._rows(month) if ka.is_allocated(m)]

    def month_row(self, month: int) -> Optional[KpiPlanMonth]:
        """
        Hàng của tháng ấy trong kế hoạch của cán bộ; hàng đang giao đứng trước.

        Người chuyển đơn vị có hai kế hoạch. Máy chỉ cho một bên giao mỗi tháng, trừ dữ
        liệu bản cũ để lại.
        """
        rows = self.allocated_rows(month) or self._rows(month)
        return rows[0] if rows else None

    def month_enrollment(self, month: int) -> Optional[int]:
        """
        Cộng mọi kế hoạch đang giao tháng ấy, như ``annual_enrollment`` cộng cả năm.

        Bản cũ cho hai đơn vị cùng giao một tháng: chỉ lấy một bên thì 12 tháng không
        khớp với cả năm.
        """
        rows = self.allocated_rows(month)
        return sum(m.enrollment_target for m in rows) if rows else None

    def month_actual(self, month: int, field: str) -> Optional[Any]:
        """
        Số thực đạt CỘNG ĐƯỢC của tháng ấy (số em, số lượt mỗi ngày công), qua mọi kế
        hoạch của người ấy. ``None``: chưa điền.

        Mỗi kế hoạch chỉ đếm việc ở đơn vị của nó, nhưng số lượt mỗi ngày đều đã chia
        cho cùng một số ngày công của NGƯỜI (``days_worked``), nên cộng lại vẫn đúng.
        """
        filled = [getattr(row, field) for row in self._rows(month)]
        filled = [value for value in filled if value is not None]
        return sum(filled) if filled else None

    def unit_month(self, month: int) -> Optional[KpiPlanMonth]:
        months = self.unit_plan.months if self.unit_plan is not None else ()
        return next((m for m in months if m.month == month), None)

    def target(self, code: str, month: int) -> Optional[float]:
        """Mục tiêu của một chỉ số trong tháng ấy. ``None`` chỉ có ở mã nhập học."""
        metric = METRIC_CATALOG[code]
        if code in ENROLLMENT_CODES:
            if metric.period_type == "annual":
                return self.annual_enrollment
            return self.month_enrollment(month)

        if metric.target_source == "plan":
            unit_value = (
                float(getattr(self.unit_plan, metric.plan_field))
                if self.unit_plan is not None
                else None
            )
            chain = [unit_value, self._officer_norm(code, month)]
        else:
            chain = [
                _overridden(self.month_row(month), metric.plan_field),
                self._officer_norm(code, month),
                _overridden(self.unit_month(month), metric.plan_field),
            ]
        chain += [
            self.norms.get(code, unit_id=self.unit_id, month=month),
            self.norms.get(code, month=month),
        ]
        value = _first(chain)
        return value if value is not None else float(get_default(code))

    def _officer_norm(self, code: str, month: int) -> Optional[float]:
        return self.norms.get(
            code, officer_id=self.officer_id, unit_id=self.unit_id, month=month
        )

    def targets(self, month: int) -> Dict[str, Optional[float]]:
        return {code: self.target(code, month) for code in METRIC_CATALOG}


def _overridden(month: Optional[KpiPlanMonth], field: str) -> Optional[float]:
    """
    Số người dùng ghi đè ở một tháng có giao.

    Ô không ghi đè là số máy ước tính cho cả đơn vị nên không trả ra.
    """
    if month is None or not ka.is_allocated(month):
        return None
    if field not in (month.overridden_fields or {}):
        return None
    value = getattr(month, field)
    return float(value) if value is not None else None


async def load_officer_years(
    db: AsyncSession, units: Mapping[int, Optional[int]], fiscal_year: int
) -> Dict[int, OfficerYear]:
    """
    ``units`` là ``{cán bộ: đơn vị đang công tác}``.

    Số câu truy vấn cố định, không tăng theo số cán bộ.
    """
    planning = KpiPlanningRepository(db)
    unit_ids = {unit_id for unit_id in units.values() if unit_id is not None}
    plans: Dict[int, List[KpiPlan]] = {officer_id: [] for officer_id in units}
    for plan in await planning.list_plans_of_officers(list(units), fiscal_year):
        plans[plan.officer_id].append(plan)
    unit_plans = {
        plan.unit_id: plan
        for plan in await planning.list_unit_plans(fiscal_year, unit_ids)
    }
    norms = await load_norms(
        db,
        get_period_map(),
        officer_ids=units.keys(),
        unit_ids=unit_ids,
        fiscal_year=fiscal_year,
    )
    return {
        officer_id: OfficerYear(
            officer_id=officer_id,
            unit_id=unit_id,
            plans=plans[officer_id],
            unit_plan=unit_plans.get(unit_id),
            norms=norms,
        )
        for officer_id, unit_id in units.items()
    }


async def school_target(db: AsyncSession, code: str) -> float:
    """Mức chung toàn trường, dùng khi nhiều người phải đo bằng cùng một thước."""
    norms = await load_norms(db, {code: METRIC_CATALOG[code].period_type})
    value = norms.get(code)
    return value if value is not None else float(get_default(code))
