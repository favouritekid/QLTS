# tests/_kpi_cases.py
"""
Dựng cảnh cho các ca chỉ tiêu nhập học. Không phải tệp ca.

Đồng hồ giờ Việt Nam đứng yên ở ``NAM`` để ca không đổi kết quả theo ngày chạy. Tên
người và số liệu đều bịa.
"""
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app import models
from app.services import kpi_allocation as ka
from app.services import kpi_planning_service as kps
from app.utils import datetime_helpers
from tests.conftest import AsyncSessionLocal

NAM = 2031
LY_DO = "Ca thử"
VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def dung_dong_ho(monkeypatch, thang: int, ngay: int = 15, nam: int = NAM) -> None:
    monkeypatch.setattr(datetime_helpers, "today_vn", lambda: date(nam, thang, ngay))


def chi_dung_token(client) -> None:
    """
    Gọi ở đầu ca có từ hai người đăng nhập.

    Máy chủ đọc cookie trước ``Authorization``, nên người đăng nhập sau cùng còn trong
    hộp cookie sẽ âm thầm đứng tên mọi lượt gọi.
    """
    client.cookies.clear()


async def them_can_bo(so_luong: int, unit_id: int, **o: Any) -> List[int]:
    async with AsyncSessionLocal() as s:
        dau = (await s.scalar(select(func.coalesce(func.max(models.User.id), 0)))) + 1
        nguoi = [
            models.User(
                username=f"kpi_cb_{dau + i}",
                email=f"kpi_cb_{dau + i}@example.com",
                password_hash="x",
                full_name=f"Cán bộ {i + 1}",
                unit_id=unit_id,
                **{"role": "officer", "status": "active", **o},
            )
            for i in range(so_luong)
        ]
        s.add_all(nguoi)
        await s.commit()
        return [u.id for u in nguoi]


async def sua_can_bo(officer_id: int, **o: Any) -> None:
    async with AsyncSessionLocal() as s:
        u = await s.get(models.User, officer_id)
        for ten, gia_tri in o.items():
            setattr(u, ten, gia_tri)
        await s.commit()


async def nhap_hoc(unit_id: int, officer_id: int, *luc: datetime) -> List[int]:
    """Mỗi mốc giờ là một em của cán bộ ấy vừa nhập học lúc đó."""
    async with AsyncSessionLocal() as s:
        dong = await s.get(models.ConsultationStatus, "sts11")
        dong.outcome_type, dong.is_final, dong.counts_for_funnel = (
            "positive",
            True,
            True,
        )
        da_co = await s.scalar(select(func.count(models.Lead.id)))
        em = [
            models.Lead(
                full_name=f"Thí sinh thử {da_co + i}",
                phone=f"0900{da_co + i:06d}",
                source="test",
                unit_id=unit_id,
                assigned_officer_id=officer_id,
                pipeline_stage_id="stg06",
                consultation_status_id="sts11",
                created_at=gio,
                updated_at=gio,
            )
            for i, gio in enumerate(luc)
        ]
        s.add_all(em)
        await s.commit()
        return [e.id for e in em]


async def dung_lich_nghi(*nam: int) -> None:
    """Đủ 8 ngày lễ, đặt trong tháng 2, để phép kiểm "lịch nghỉ đã đủ" cho qua."""
    ten = [f"Tết Nguyên Đán {k}" for k in range(1, 6)]
    ten += ["Giỗ Tổ Hùng Vương", "Quốc khánh", "Tết Dương lịch"]
    async with AsyncSessionLocal() as s:
        for y in nam:
            s.add_all(
                models.HolidayCalendar(
                    date=date(y, 2, 1) + timedelta(days=k),
                    name=t,
                    year=y,
                    is_recurring=False,
                )
                for k, t in enumerate(ten)
            )
        await s.commit()


async def lay(s, plan_id: int) -> models.KpiPlan:
    """Đọc như dependency của router: trước khi có khoá, kèm 12 tháng."""
    from app.repositories.kpi_planning_repository import KpiPlanningRepository

    plan = await KpiPlanningRepository(s).get_plan_by_id(plan_id, with_months=True)
    assert plan is not None
    return plan


async def lap(unit_id: int, chi_tieu: int, nam: int = NAM, **o: Any) -> int:
    async with AsyncSessionLocal() as s:
        plan, _ = await kps.create_plan(
            s, unit_id=unit_id, fiscal_year=nam, annual_target=chi_tieu, **o
        )
        await s.commit()
        return plan.id


async def giao(
    plan_id: int,
    so: Dict[int, int],
    tu_thang: Optional[int] = None,
    *,
    nguoi: Optional[int] = None,
) -> Dict[str, Any]:
    async with AsyncSessionLocal() as s:
        kq, _ = await kps.allocate_officers(
            s,
            await lay(s, plan_id),
            items=[ka.AllocationItem(o, t) for o, t in so.items()],
            from_month=tu_thang,
            reason=LY_DO,
            user_id=nguoi,
        )
        await s.commit()
        return kq


async def tra_ve(
    plan_id: int,
    tu_thang: Optional[int] = None,
    *,
    nguoi: Optional[int] = None,
    dang_thay: Optional[int] = None,
    se_tra: Optional[int] = None,
):
    async with AsyncSessionLocal() as s:
        kq, _ = await kps.release_officer(
            s,
            await lay(s, plan_id),
            from_month=tu_thang,
            seen_target=dang_thay,
            seen_return=se_tra,
            reason=LY_DO,
            user_id=nguoi,
        )
        await s.commit()
        return kq


async def id_cua(unit_id: int, officer_id: int, nam: int = NAM) -> int:
    """Id kế hoạch đang chạy của một cán bộ ở một đơn vị."""
    async with AsyncSessionLocal() as s:
        return (
            await s.execute(
                select(models.KpiPlan.id).where(
                    models.KpiPlan.unit_id == unit_id,
                    models.KpiPlan.officer_id == officer_id,
                    models.KpiPlan.fiscal_year == nam,
                    models.KpiPlan.is_active.is_(True),
                )
            )
        ).scalar_one()


async def doc(plan_id: int) -> Dict[str, Any]:
    """Trạng thái ĐÃ LƯU của một kế hoạch, đọc ở phiên khác."""
    async with AsyncSessionLocal() as s:
        plan = await s.get(models.KpiPlan, plan_id)
        thang = (
            (
                await s.execute(
                    select(models.KpiPlanMonth)
                    .where(models.KpiPlanMonth.plan_id == plan_id)
                    .order_by(models.KpiPlanMonth.month)
                )
            )
            .scalars()
            .all()
        )
        return {
            "nam": plan.annual_enrollment_target,
            "thang": [m.enrollment_target for m in thang],
            "giao": [m.month for m in thang if m.weight > 0],
            "cong": [m.working_days for m in thang],
            "tu_van": [m.consultations_daily for m in thang],
            "sla": float(plan.sla_target),
            "gio": float(plan.response_time_target),
            "trong_so": plan.seasonal_weights,
            "chay": plan.is_active,
            "hang_thang": thang,
        }


async def vet(plan_id: Optional[int] = None) -> List[models.EntityAuditLog]:
    async with AsyncSessionLocal() as s:
        cau = select(models.EntityAuditLog).where(
            func.lower(models.EntityAuditLog.entity_type).like("kpi%")
        )
        if plan_id is not None:
            cau = cau.where(models.EntityAuditLog.entity_id == plan_id)
        return list(
            (await s.execute(cau.order_by(models.EntityAuditLog.id))).scalars().all()
        )


async def dem_ke_hoach(**loc: Any) -> int:
    async with AsyncSessionLocal() as s:
        return await s.scalar(select(func.count(models.KpiPlan.id)).filter_by(**loc))
