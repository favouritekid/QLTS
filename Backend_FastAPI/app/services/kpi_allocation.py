# app/services/kpi_allocation.py
"""
Phép tính chỉ tiêu nhập học. Thuần tính toán, không chạm CSDL.

NƠI DUY NHẤT quyết định mỗi tháng của một kế hoạch có bao nhiêu em. Tạo, sửa, giao cho
cán bộ, trả về đơn vị, chia đều, xem trước, và con số "đã giao" đều lấy ở đây.
``kpi_planning_service`` chỉ lo khoá, nạp, ghi và lưu vết.

Ba quy ước:

- Tháng KHÔNG GIAO là tháng có ``weight = 0`` và chỉ tiêu 0. Chỉ kế hoạch của cán bộ
  mới có tháng như thế.
- Tháng ĐANG MỞ là tháng hiện tại theo giờ Việt Nam. Tháng trước nó và năm đã qua thì
  không thao tác nào đổi được.
- Trọng số tính bằng số nguyên (× 10.000), nên phép chia không có sai số dấu phẩy động.

Các hàm nhận mọi đối tượng có đúng tên trường của ``KpiPlan`` / ``KpiPlanMonth``: hàng
thật của CSDL, hoặc ``PlanDraft`` là bản chép trong bộ nhớ dùng cho xem trước, gợi ý và
ca thử.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    Tuple,
)

from app.core.constants import UserRole
from app.services.kpi_errors import KpiConflict, KpiRuleViolation

WEIGHT_SCALE = 10_000
NOT_ALLOCATED = Decimal("0")
LAST_MONTH = 12
#: ``open_month`` của một năm đã qua: không còn tháng nào mở.
YEAR_CLOSED = LAST_MONTH + 1
MAX_ANNUAL_TARGET = 10_000
#: Đơn vị và cán bộ làm tròn riêng, lệch nhau không quá chừng này em mỗi kế hoạch.
ROUNDING_SLACK_PER_PLAN = 2

#: Tỷ trọng từng tháng khi đơn vị không tự đặt.
DEFAULT_ENROLLMENT_WEIGHTS: Dict[int, float] = {
    1: 0.040,
    2: 0.033,
    3: 0.050,
    4: 0.060,
    5: 0.073,
    6: 0.127,
    7: 0.153,
    8: 0.160,
    9: 0.133,
    10: 0.093,
    11: 0.043,
    12: 0.033,
}


class MonthLike(Protocol):
    month: int
    enrollment_target: int
    weight: Any


class PlanLike(Protocol):
    annual_enrollment_target: int
    seasonal_weights: Any
    months: Any


@dataclass
class MonthDraft:
    month: int
    enrollment_target: int = 0
    weight: Decimal = NOT_ALLOCATED


@dataclass
class PlanDraft:
    """Bản chép trong bộ nhớ của một kế hoạch."""

    annual_enrollment_target: int = 0
    seasonal_weights: Optional[List[float]] = None
    months: List[MonthDraft] = field(
        default_factory=lambda: [MonthDraft(m) for m in range(1, LAST_MONTH + 1)]
    )

    @classmethod
    def copy_of(cls, plan: PlanLike) -> "PlanDraft":
        return cls(
            annual_enrollment_target=plan.annual_enrollment_target,
            seasonal_weights=(
                list(plan.seasonal_weights) if plan.seasonal_weights else None
            ),
            months=[
                MonthDraft(m.month, m.enrollment_target, m.weight) for m in plan.months
            ],
        )


# =============================================================================
# THÁNG ĐANG MỞ
# =============================================================================


def open_month(fiscal_year: int, today: date) -> int:
    """Tháng sớm nhất còn ghi được. Năm sau: 1. Năm đã qua: ``YEAR_CLOSED``."""
    if fiscal_year > today.year:
        return 1
    if fiscal_year < today.year:
        return YEAR_CLOSED
    return today.month


def default_release_month(fiscal_year: int, today: date) -> int:
    """Mốc mặc định khi trả về đơn vị: tháng sau (tháng 12 thì chính tháng 12)."""
    if fiscal_year != today.year:
        return open_month(fiscal_year, today)
    return min(today.month + 1, LAST_MONTH)


def require_open_year(fiscal_year: int, opened: int) -> None:
    if opened > LAST_MONTH:
        raise KpiRuleViolation(
            "KPI_YEAR_CLOSED",
            f"Năm {fiscal_year} đã qua, không đổi được kế hoạch của năm ấy nữa.",
        )


def require_open_month(fiscal_year: int, month: int, opened: int) -> None:
    """Chặn mọi thao tác ghi vào tháng đã qua."""
    require_open_year(fiscal_year, opened)
    if not opened <= month <= LAST_MONTH:
        raise KpiRuleViolation(
            "KPI_MONTH_CLOSED",
            f"Tháng {month}/{fiscal_year} đã qua. "
            f"Chỉ đổi được từ tháng {opened}/{fiscal_year} trở đi.",
        )


# =============================================================================
# TRỌNG SỐ VÀ PHÉP CHIA
# =============================================================================


def integer_weights(weights: Sequence[Any]) -> Tuple[int, ...]:
    """Làm tròn 4 số lẻ (đúng cột ``weight``) rồi đổi ra số nguyên."""
    return tuple(
        int((Decimal(str(w)) * WEIGHT_SCALE).to_integral_value(rounding=ROUND_HALF_UP))
        for w in weights
    )


def validated_weights(weights: Sequence[Any]) -> Tuple[int, ...]:
    """
    Trọng số người dùng nhập cho kế hoạch đơn vị.

    Đủ 12 tháng, tháng nào cũng lớn hơn 0 sau khi làm tròn, cộng lại khoảng 100%.
    """
    if len(weights) != LAST_MONTH:
        raise KpiRuleViolation(
            "KPI_WEIGHTS_INVALID",
            f"Cần đủ 12 tỷ trọng tháng, đang có {len(weights)}.",
        )
    scaled = integer_weights(weights)
    empty = [str(i + 1) for i, w in enumerate(scaled) if w <= 0]
    if empty:
        raise KpiRuleViolation(
            "KPI_WEIGHTS_INVALID",
            f"Tỷ trọng tháng {', '.join(empty)} phải lớn hơn 0 (ít nhất 0,01%).",
        )
    if not 0.99 * WEIGHT_SCALE <= sum(scaled) <= 1.01 * WEIGHT_SCALE:
        percent = f"{sum(scaled) * 100 / WEIGHT_SCALE:.1f}".replace(".", ",")
        raise KpiRuleViolation(
            "KPI_WEIGHTS_INVALID",
            f"Tổng tỷ trọng 12 tháng là {percent}%, cần trong khoảng 99% tới 101%.",
        )
    return scaled


def stored_weights(scaled: Sequence[int]) -> List[float]:
    """Dạng lưu ở cột ``seasonal_weights``."""
    return [w / WEIGHT_SCALE for w in scaled]


def plan_weights(plan: PlanLike) -> Tuple[int, ...]:
    """
    Trọng số của một kế hoạch đơn vị; để trống thì dùng tỷ trọng mặc định.

    Kế hoạch đơn vị không có tháng nào "không giao", nên trọng số lưu từ trước mà làm
    tròn ra 0 thì nâng lên một phần vạn.
    """
    if plan.seasonal_weights and len(plan.seasonal_weights) == LAST_MONTH:
        return tuple(max(1, w) for w in integer_weights(plan.seasonal_weights))
    return integer_weights(
        [DEFAULT_ENROLLMENT_WEIGHTS[m] for m in range(1, LAST_MONTH + 1)]
    )


def validate_annual_target(target: Any) -> None:
    is_int = isinstance(target, int) and not isinstance(target, bool)
    if not is_int or not 1 <= target <= MAX_ANNUAL_TARGET:
        raise KpiRuleViolation(
            "KPI_TARGET_INVALID",
            f"Chỉ tiêu năm phải là số nguyên từ 1 tới {MAX_ANNUAL_TARGET}.",
        )


def split(total: int, weights: Sequence[int]) -> List[int]:
    """
    Chia ``total`` theo trọng số nguyên, phương pháp số dư lớn nhất.

    Tổng kết quả luôn đúng bằng ``total``, không cần trọng số cộng lại thành 100%.
    Bằng số dư thì phần đứng trước nhận trước.
    """
    whole = sum(weights)
    shares = [total * w // whole for w in weights]
    by_remainder = sorted(
        range(len(weights)), key=lambda i: (-(total * weights[i] % whole), i)
    )
    for i in by_remainder[: total - sum(shares)]:
        shares[i] += 1
    return shares


# =============================================================================
# MỘT KẾ HOẠCH
# =============================================================================


def is_allocated(month: MonthLike) -> bool:
    return month.weight > 0


def is_allocated_from(plan: PlanLike, from_month: int) -> bool:
    """Từ tháng ấy trở đi còn tháng nào được giao không."""
    return any(is_allocated(m) for m in plan.months if m.month >= from_month)


def target_before(plan: PlanLike, month: int) -> int:
    return sum(m.enrollment_target for m in plan.months if m.month < month)


def target_from(plan: PlanLike, month: int) -> int:
    return sum(m.enrollment_target for m in plan.months if m.month >= month)


def redistribute(
    plan: PlanLike,
    from_month: int,
    unit_weights: Sequence[int],
    owner: Optional[str] = None,
) -> None:
    """
    Chia lại chỉ tiêu từ ``from_month``: phần đem chia là chỉ tiêu năm trừ các tháng
    trước mốc.

    Chỉ chia vào tháng ĐANG GIAO, theo trọng số của đơn vị. Tháng không giao là 0, kể cả
    khi bản cũ để sót số ở đó, nên 12 tháng luôn cộng lại đúng chỉ tiêu năm. ``owner`` là
    tên cán bộ, để câu lỗi chỉ đúng người khi làm cả loạt.
    """
    kept = target_before(plan, from_month)
    to_split = plan.annual_enrollment_target - kept
    if to_split < 0:
        of_owner = f" của {owner}" if owner else ""
        raise KpiRuleViolation(
            "KPI_TARGET_BELOW_PAST",
            f"Chỉ tiêu năm {plan.annual_enrollment_target} em{of_owner} thấp hơn "
            f"{kept} em đã đặt cho các tháng trước tháng {from_month}.",
        )
    for month in plan.months:
        if month.month >= from_month and not is_allocated(month):
            month.enrollment_target = 0
    window = sorted(
        (m for m in plan.months if m.month >= from_month and is_allocated(m)),
        key=lambda m: m.month,
    )
    if not window:
        if to_split:
            raise KpiRuleViolation(
                "KPI_NO_MONTH_LEFT", f"Không còn tháng nào để chia {to_split} em."
            )
        return
    weights = [unit_weights[m.month - 1] for m in window]
    for month, weight, share in zip(window, weights, split(to_split, weights)):
        month.enrollment_target = share
        month.weight = Decimal(weight) / WEIGHT_SCALE


def assign(
    plan: PlanLike,
    annual_target: int,
    from_month: int,
    unit_weights: Sequence[int],
    owner: Optional[str] = None,
) -> None:
    """Đặt chỉ tiêu năm và mở giao MỌI tháng từ ``from_month``, rồi chia lại."""
    plan.annual_enrollment_target = annual_target
    for month in plan.months:
        if month.month >= from_month:
            month.weight = Decimal(unit_weights[month.month - 1]) / WEIGHT_SCALE
    redistribute(plan, from_month, unit_weights, owner)


def _kept_after_release(plan: PlanLike, from_month: int) -> int:
    """
    Chỉ tiêu năm còn lại nếu trả về từ ``from_month``: tổng các tháng trước đó.

    Bản cũ có thể để 12 tháng cộng lại hơn chỉ tiêu năm, hoặc để tháng âm. Chỉ tiêu năm
    vẫn chỉ hạ, và thấp nhất là 0.
    """
    return max(0, min(plan.annual_enrollment_target, target_before(plan, from_month)))


def returnable(plan: PlanLike, opened: int) -> Dict[int, int]:
    """
    Trả về từ tháng nào thì đơn vị nhận lại bao nhiêu em: ``{tháng: số em}``.

    Chỉ có những tháng trả về được. Cùng phép tính với ``release``, nên hộp xác nhận báo
    bao nhiêu thì trả đúng bấy nhiêu.
    """
    return {
        month: plan.annual_enrollment_target - _kept_after_release(plan, month)
        for month in range(opened, LAST_MONTH + 1)
        if is_allocated_from(plan, month)
    }


def release(plan: PlanLike, from_month: int) -> int:
    """
    Trả phần từ ``from_month`` về đơn vị: các tháng ấy thành tháng không giao, chỉ tiêu
    năm hạ xuống phần còn giữ. Trả về số em được trả.
    """
    if not is_allocated_from(plan, from_month):
        raise KpiRuleViolation(
            "KPI_NOTHING_TO_RELEASE",
            f"Cán bộ không còn tháng nào được giao từ tháng {from_month} trở đi.",
        )
    returned = returnable(plan, from_month)[from_month]
    # Phép chia của bản cũ có thể để các tháng ấy cộng lại ra số âm. Không có em nào để
    # trả, mà xoá số âm đi thì 12 tháng cộng lại hơn chỉ tiêu năm, nên giữ ở tháng 12.
    negative = min(0, target_from(plan, from_month))
    for month in plan.months:
        if month.month >= from_month:
            month.enrollment_target = negative if month.month == LAST_MONTH else 0
            month.weight = NOT_ALLOCATED
    plan.annual_enrollment_target -= returned
    return returned


def allocated_total(officer_plans: Iterable[PlanLike]) -> int:
    """
    "Đã giao" của một đơn vị: cộng chỉ tiêu năm của mọi kế hoạch cán bộ đang chạy.

    MỘT hàm cho phép kiểm của máy chủ, bảng chỉ tiêu và trang đội. Không xét tài khoản
    còn hoạt động hay đã chuyển đi: người đã nghỉ vẫn giữ chỗ cho tới khi có người bấm
    "Trả về đơn vị".
    """
    return sum(p.annual_enrollment_target for p in officer_plans)


def combined_unit_target(
    unit_plans: Iterable[Any], parents: Mapping[int, Optional[int]]
) -> int:
    """
    Chỉ tiêu chung của nhiều đơn vị.

    Chỉ tiêu đơn vị con nằm trong chỉ tiêu đơn vị cha, nên cha và con cùng có kế hoạch
    thì chỉ cộng cha. ``parents`` là ``{đơn vị: đơn vị cha}``.
    """
    targets = {plan.unit_id: plan.annual_enrollment_target for plan in unit_plans}

    def is_counted_in_ancestor(unit_id: int) -> bool:
        seen = {unit_id}
        parent = parents.get(unit_id)
        while parent is not None and parent not in seen:
            if parent in targets:
                return True
            seen.add(parent)
            parent = parents.get(parent)
        return False

    return sum(
        target
        for unit_id, target in targets.items()
        if not is_counted_in_ancestor(unit_id)
    )


def progress_pct(achieved: int, target: int) -> float:
    return round(achieved / target * 100, 1) if target > 0 else 0.0


# =============================================================================
# NGƯỜI NHẬN CHỈ TIÊU
# =============================================================================

STANDING_ACTIVE = "active"
STANDING_LOCKED = "locked"
STANDING_ROLE_CHANGED = "role_changed"
STANDING_MOVED = "moved"

_STANDING_REASON = {
    STANDING_LOCKED: "tài khoản đã khoá",
    STANDING_ROLE_CHANGED: "không còn là cán bộ tuyển sinh",
    STANDING_MOVED: "không thuộc đơn vị này",
}


def officer_standing(user: Any, unit_id: int) -> str:
    """Tình trạng của một người so với đơn vị. Chỉ ``STANDING_ACTIVE`` mới được giao."""
    if user is None or user.status != "active":
        return STANDING_LOCKED
    if user.role != UserRole.OFFICER:
        return STANDING_ROLE_CHANGED
    if user.unit_id != unit_id:
        return STANDING_MOVED
    return STANDING_ACTIVE


def display_name(user: Any, officer_id: int) -> str:
    if user is None:
        return f"Cán bộ #{officer_id}"
    return user.full_name or user.username


def require_seen(what: str, seen: Optional[int], current: int) -> None:
    """
    Dừng lại khi người thao tác đang nhìn số cũ: có người vừa đổi trước.

    ``seen`` là số họ thấy trong hộp (chưa giao thì 0). ``None`` thì không so. ``what``
    là tên của con số, đứng đầu câu lỗi.
    """
    if seen is not None and seen != current:
        raise KpiConflict(
            "KPI_ALLOCATION_STALE",
            f"{what} vừa được đổi từ {seen} thành {current} em. "
            "Xem lại số mới rồi làm lại.",
        )


@dataclass(frozen=True)
class AllocationItem:
    """Một dòng người dùng bấm lưu. ``seen_target``: xem ``require_seen``."""

    officer_id: int
    annual_target: int
    seen_target: Optional[int] = None


@dataclass(frozen=True)
class SuggestedShare:
    officer_id: int
    current: int
    add: int
    chosen: bool

    @property
    def total(self) -> int:
        return self.current + self.add


# =============================================================================
# MỘT ĐƠN VỊ TRONG MỘT NĂM
# =============================================================================


@dataclass
class UnitYearPlans:
    """
    Kế hoạch đơn vị và mọi kế hoạch cán bộ đang chạy của đơn vị ấy trong một năm.

    Mỗi thao tác hoặc làm trọn, hoặc ném lỗi. Ném lỗi thì đối tượng có thể đã đổi dở:
    người gọi phải bỏ cả giao dịch.
    """

    unit_id: int
    fiscal_year: int
    open_month: int
    unit_plan: Optional[PlanLike]
    officer_plans: Dict[int, PlanLike] = field(default_factory=dict)
    #: Chỉ để câu lỗi gọi đúng tên người.
    officer_names: Mapping[int, str] = field(default_factory=dict)

    # --- đọc

    @property
    def weights(self) -> Tuple[int, ...]:
        return plan_weights(self._required_unit_plan())

    @property
    def allocated(self) -> int:
        return allocated_total(self.officer_plans.values())

    @property
    def remaining(self) -> int:
        """Còn giao được bao nhiêu em, tính theo cả năm."""
        return self._required_unit_plan().annual_enrollment_target - self.allocated

    def held_beyond_unit(self) -> int:
        """
        Cán bộ giữ nhiều hơn phần đơn vị đặt cho các tháng còn lại bao nhiêu em.

        Chỉ để nhắc, không chặn.
        """
        held = sum(target_from(p, self.open_month) for p in self.officer_plans.values())
        planned = target_from(self._required_unit_plan(), self.open_month)
        return max(0, held - planned)

    def copy(self) -> "UnitYearPlans":
        """Bản chép trong bộ nhớ: thao tác trên nó không chạm hàng CSDL nào."""
        return UnitYearPlans(
            unit_id=self.unit_id,
            fiscal_year=self.fiscal_year,
            open_month=self.open_month,
            unit_plan=(
                PlanDraft.copy_of(self.unit_plan)
                if self.unit_plan is not None
                else None
            ),
            officer_plans={
                officer_id: PlanDraft.copy_of(plan)
                for officer_id, plan in self.officer_plans.items()
            },
            officer_names=self.officer_names,
        )

    def _required_unit_plan(self) -> PlanLike:
        if self.unit_plan is None:
            raise KpiRuleViolation(
                "KPI_UNIT_PLAN_MISSING",
                f"Đơn vị chưa có kế hoạch năm {self.fiscal_year}. "
                "Hãy lập kế hoạch đơn vị trước.",
            )
        return self.unit_plan

    def _check_from_month(self, from_month: int) -> None:
        require_open_month(self.fiscal_year, from_month, self.open_month)

    # --- đơn vị

    def change_unit(
        self,
        annual_target: Optional[int] = None,
        weights: Optional[Sequence[Any]] = None,
    ) -> List[PlanLike]:
        """
        Đổi chỉ tiêu năm và / hoặc tỷ trọng của đơn vị, chia lại từ tháng đang mở.

        Trả về các kế hoạch bị đổi.

        Đổi tỷ trọng thì mọi cán bộ chia lại theo tỷ trọng mới, tổng năm của từng người
        giữ nguyên. Tỷ trọng so sau khi làm tròn, nên gửi lại số cũ là không đổi gì.
        """
        plan = self._required_unit_plan()
        require_open_year(self.fiscal_year, self.open_month)
        old_weights = plan_weights(plan)
        new_weights = old_weights if weights is None else validated_weights(weights)
        new_target = (
            plan.annual_enrollment_target if annual_target is None else annual_target
        )
        validate_annual_target(new_target)
        weights_changed = new_weights != old_weights
        target_changed = new_target != plan.annual_enrollment_target
        if not target_changed and not weights_changed:
            return []
        if target_changed and new_target < self.allocated:
            raise KpiRuleViolation(
                "KPI_TARGET_BELOW_ALLOCATED",
                f"Chỉ tiêu đơn vị không được thấp hơn {self.allocated} em đã giao "
                "cho cán bộ.",
            )
        if weights_changed:
            plan.seasonal_weights = stored_weights(new_weights)
        assign(plan, new_target, self.open_month, new_weights)
        changed = [plan]
        if weights_changed:
            for officer_id, officer_plan in self.officer_plans.items():
                if is_allocated_from(officer_plan, self.open_month):
                    name = self.officer_names.get(officer_id)
                    redistribute(officer_plan, self.open_month, new_weights, name)
                    changed.append(officer_plan)
        return changed

    def check_unit_deletable(self) -> None:
        """Chỉ xoá được kế hoạch đơn vị khi không còn kế hoạch cán bộ nào."""
        require_open_year(self.fiscal_year, self.open_month)
        if not self.officer_plans:
            return
        past = sum(
            target_before(p, self.open_month) for p in self.officer_plans.values()
        )
        if past:
            raise KpiRuleViolation(
                "KPI_UNIT_PLAN_HAS_PAST_TARGETS",
                f"Cán bộ đã có {past} em ở các tháng đã qua nên không xoá được kế "
                "hoạch đơn vị. Muốn giảm thì hạ chỉ tiêu đơn vị, thấp nhất là "
                f"{self.allocated} em.",
            )
        raise KpiRuleViolation(
            "KPI_UNIT_PLAN_HAS_OFFICERS",
            f"Còn {len(self.officer_plans)} cán bộ đang giữ {self.allocated} em. "
            "Trả về đơn vị trước rồi mới xoá.",
        )

    # --- cán bộ

    def refusal(
        self,
        officer_id: int,
        user: Any,
        plans_elsewhere: Sequence[Tuple[str, PlanLike]],
        from_month: int,
    ) -> Optional[KpiRuleViolation]:
        """
        Vì sao không giao được cho người này. ``None``: giao được.

        MỘT phép kiểm cho lúc giao và lúc gợi ý chia đều. ``user=None`` là không còn tài
        khoản nào mang mã ấy.
        """
        name = display_name(user, officer_id)
        standing = officer_standing(user, self.unit_id)
        if standing != STANDING_ACTIVE:
            return KpiRuleViolation(
                "KPI_OFFICER_NOT_ELIGIBLE",
                f"Không giao được cho {name}: {_STANDING_REASON[standing]}.",
            )
        for other_unit, other_plan in plans_elsewhere:
            if is_allocated_from(other_plan, from_month):
                return KpiRuleViolation(
                    "KPI_OFFICER_HELD_ELSEWHERE",
                    f"{name} còn chỉ tiêu ở {other_unit} từ tháng {from_month} "
                    "trở đi. Vào bảng chỉ tiêu của đơn vị ấy bấm “Trả về đơn vị” "
                    "trước.",
                )
        return None

    def allocate(
        self,
        items: Sequence[AllocationItem],
        from_month: int,
        *,
        seen_pool: Optional[int] = None,
        seen_remaining: Optional[int] = None,
        users: Mapping[int, Any],
        plans_elsewhere: Mapping[int, Sequence[Tuple[str, PlanLike]]],
        new_plan: Callable[[int], PlanLike],
    ) -> List[PlanLike]:
        """
        MỘT đường cho giao mới, sửa, giao tiếp và lưu cả loạt.

        Trả về các kế hoạch bị đổi.

        Tháng trước ``from_month`` giữ nguyên; người mới thì các tháng ấy là tháng không
        giao. ``plans_elsewhere``: kế hoạch đang chạy của người nhận ở đơn vị KHÁC, kèm
        tên đơn vị.

        ``seen_pool`` và ``seen_remaining`` là phần đem chia và phần cả năm đơn vị chưa
        giao mà hộp Chia đều đang hiện, xem ``require_seen``. So riêng chỉ tiêu từng người
        thì chưa đủ: đổi tỷ trọng không đổi số nào của họ mà vẫn đổi phần đem chia; nâng
        chỉ tiêu đơn vị rồi đổi tỷ trọng thì phần đem chia lại có thể y nguyên.
        """
        self._check_from_month(from_month)
        unit_target = self._required_unit_plan().annual_enrollment_target
        weights = self.weights
        allocated_before = self.allocated
        if not items or len({i.officer_id for i in items}) != len(items):
            raise KpiRuleViolation(
                "KPI_ALLOCATION_INVALID",
                "Danh sách giao phải có ít nhất một cán bộ, mỗi người một dòng.",
            )
        require_seen(
            f"Phần đem chia từ tháng {from_month}",
            seen_pool,
            self.pool_to_share(from_month),
        )
        require_seen("Phần đơn vị chưa giao", seen_remaining, self.remaining)
        changed: List[PlanLike] = []
        for item in items:
            user = users.get(item.officer_id)
            name = display_name(user, item.officer_id)
            refusal = self.refusal(
                item.officer_id,
                user,
                plans_elsewhere.get(item.officer_id, ()),
                from_month,
            )
            if refusal is not None:
                raise refusal
            validate_annual_target(item.annual_target)
            plan = self.officer_plans.get(item.officer_id)
            current = plan.annual_enrollment_target if plan is not None else 0
            require_seen(f"Chỉ tiêu của {name}", item.seen_target, current)
            if plan is None:
                plan = self.officer_plans[item.officer_id] = new_plan(item.officer_id)
            elif item.annual_target == current and all(
                is_allocated(m) for m in plan.months if m.month >= from_month
            ):
                continue
            assign(plan, item.annual_target, from_month, weights, name)
            changed.append(plan)
        # Đơn vị vốn đã giao vượt từ bản cũ thì vẫn cho hạ dần, miễn không vượt thêm.
        if self.allocated > max(unit_target, allocated_before):
            raise KpiRuleViolation(
                "KPI_ALLOCATION_EXCEEDS_UNIT",
                f"Tổng giao cho cán bộ là {self.allocated} em, vượt chỉ tiêu "
                f"{unit_target} em của đơn vị.",
            )
        return changed

    def release(
        self,
        officer_id: int,
        from_month: int,
        seen_target: Optional[int] = None,
        seen_return: Optional[int] = None,
    ) -> int:
        """
        Trả phần còn lại của một cán bộ về đơn vị.

        Giữ lại 0 em thì kế hoạch ấy ra khỏi danh sách đang chạy. ``seen_target`` và
        ``seen_return`` là chỉ tiêu năm và số em sẽ trả mà hộp xác nhận đang hiện, xem
        ``require_seen``. So riêng chỉ tiêu năm thì chưa đủ: đổi tỷ trọng không đổi chỉ
        tiêu năm mà vẫn dời số em giữa các tháng.
        """
        self._check_from_month(from_month)
        plan = self.officer_plans.get(officer_id)
        if plan is None:
            raise KpiRuleViolation(
                "KPI_NOTHING_TO_RELEASE",
                "Cán bộ này chưa được giao chỉ tiêu ở đơn vị.",
            )
        name = self.officer_names.get(officer_id) or display_name(None, officer_id)
        require_seen(f"Chỉ tiêu của {name}", seen_target, plan.annual_enrollment_target)
        returned = release(plan, from_month)
        require_seen(
            f"Phần trả về từ tháng {from_month} của {name}", seen_return, returned
        )
        if plan.annual_enrollment_target == 0:
            del self.officer_plans[officer_id]
        return returned

    # --- chia đều

    def pool_to_share(self, from_month: int) -> int:
        """
        Số em đem chia đều: phần đơn vị đặt cho các tháng từ ``from_month``, trừ phần
        cán bộ đang giữ trong các tháng ấy.

        Đơn vị và từng cán bộ làm tròn riêng nên hai phép trừ có thể lệch vài em. Lệch
        trong ngưỡng làm tròn thì lấy đúng phần chưa giao của cả năm, để số một người
        vừa trả về được chia lại đủ.
        """
        plans = self.officer_plans.values()
        whole_year = self.remaining
        rest_of_year = target_from(self._required_unit_plan(), from_month) - sum(
            target_from(p, from_month) for p in plans
        )
        if whole_year - rest_of_year <= ROUNDING_SLACK_PER_PLAN * len(plans):
            rest_of_year = whole_year
        return max(0, rest_of_year)

    def suggest_even_shares(
        self,
        from_month: int,
        candidates: Sequence[int],
        chosen: Optional[Iterable[int]] = None,
    ) -> List[SuggestedShare]:
        """
        Gợi ý chia đều cho những người giao được (``candidates``).

        ``chosen=None`` thì tự chọn người chưa có tháng nào được giao từ mốc trở đi, ai
        cũng có rồi thì chọn tất cả.
        """
        self._check_from_month(from_month)
        pool = self.pool_to_share(from_month)
        if chosen is None:
            waiting = [
                oid
                for oid in candidates
                if oid not in self.officer_plans
                or not is_allocated_from(self.officer_plans[oid], from_month)
            ]
            picked = set(waiting or candidates)
        else:
            picked = set(chosen)
            if not picked <= set(candidates):
                raise KpiRuleViolation(
                    "KPI_OFFICER_NOT_ELIGIBLE",
                    "Danh sách chia đều có người không nhận được chỉ tiêu ở đơn vị.",
                )
        receivers = [oid for oid in candidates if oid in picked]
        added = (
            dict(zip(receivers, split(pool, [1] * len(receivers)))) if receivers else {}
        )
        return [
            SuggestedShare(
                officer_id=oid,
                current=(
                    self.officer_plans[oid].annual_enrollment_target
                    if oid in self.officer_plans
                    else 0
                ),
                add=added.get(oid, 0),
                chosen=oid in picked,
            )
            for oid in candidates
        ]
