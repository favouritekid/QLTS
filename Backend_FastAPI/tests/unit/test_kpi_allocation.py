# tests/unit/test_kpi_allocation.py
"""
Phép tính chỉ tiêu nhập học (``app/services/kpi_allocation.py``).

Phần 1 đo từng luật bằng con số cụ thể. Phần 2 chạy nhiều chuỗi thao tác ngẫu nhiên trên
chính các hàm ấy và sau MỖI thao tác kiểm chín bất biến:

  I1  tổng 12 tháng bằng chỉ tiêu năm, với mọi kế hoạch
  I2  tháng đã qua đứng yên
  I3  tổng đã giao không vượt chỉ tiêu đơn vị
  I4  tháng không giao (``weight = 0``) mang chỉ tiêu 0, không tháng nào âm
  I5  một người, một tháng, nhiều nhất một kế hoạch có giao
  I6  "còn giao được" đúng bằng số được nhận: giao đủ thì được, thêm 1 thì bị từ chối
  I7  gợi ý "Chia đều" bấm lưu ngay luôn được nhận
  I8  thao tác trên bản chép (xem trước, bị từ chối) không chạm bản gốc
  I9  tháng không giao chỉ có chỉ tiêu trở lại khi có người bấm giao

Phần 3 làm sai có chủ ý sáu điều. Mỗi biến thể phải bị đúng bất biến của nó bắt; không
bắt được nghĩa là phần 2 đang canh hụt.
"""
import math
import random
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.services import kpi_allocation as ka
from app.services.kpi_errors import KpiConflict, KpiRuleViolation

pytestmark = pytest.mark.unit

YEAR = 2026
DEFAULT = [ka.DEFAULT_ENROLLMENT_WEIGHTS[m] for m in range(1, 13)]
#: Dồn gần hết vào tháng 4 tới tháng 10, có tháng chỉ 0,1%.
SEASONAL = [
    0.001, 0.002, 0.003, 0.068, 0.09, 0.15,
    0.181, 0.18, 0.164, 0.093, 0.035, 0.033,
]  # fmt: skip
#: Nút "Đồng đều" của giao diện: cộng lại 0,996.
EVEN = [0.083] * 12


def unit_plan(target, weights=None):
    plan = ka.PlanDraft(seasonal_weights=weights)
    ka.assign(plan, target, 1, ka.plan_weights(plan))
    return plan


def person(unit_id=1, status="active", role="officer", name="Cán bộ thử"):
    return SimpleNamespace(
        status=status, role=role, unit_id=unit_id, full_name=name, username="thu"
    )


def by_month(plan):
    return [
        m.enrollment_target for m in sorted(plan.months, key=lambda month: month.month)
    ]


class World:
    """Nhiều đơn vị trong một năm. ``month`` là tháng đang mở; 13 là năm đã qua."""

    def __init__(self, month=1):
        self.month = month
        self.books = {}
        self.users = {}

    def add_unit(self, unit_id, target, weights=None):
        self.books[unit_id] = ka.UnitYearPlans(
            unit_id=unit_id,
            fiscal_year=YEAR,
            open_month=self.month,
            unit_plan=unit_plan(target, weights),
        )

    def add_officers(self, *officer_ids, unit_id=1):
        for officer_id in officer_ids:
            self.users[officer_id] = person(unit_id, name=f"Cán bộ {officer_id}")

    def move_to(self, month):
        self.month = month
        for book in self.books.values():
            book.open_month = month

    def copy(self):
        other = World(self.month)
        other.books = {unit_id: book.copy() for unit_id, book in self.books.items()}
        other.users = {
            officer_id: SimpleNamespace(**vars(user))
            for officer_id, user in self.users.items()
        }
        return other

    def elsewhere(self, unit_id):
        found = {}
        for other_id, book in self.books.items():
            if other_id == unit_id:
                continue
            for officer_id, plan in book.officer_plans.items():
                found.setdefault(officer_id, []).append((f"đơn vị {other_id}", plan))
        return found

    def remaining(self, unit_id):
        """Số "còn giao được" mà màn hình cho người dùng thấy."""
        return self.books[unit_id].remaining

    # --- thao tác, đúng cách dịch vụ gọi

    def allocate(self, unit_id, targets, from_month=None, seen=None):
        items = [
            ka.AllocationItem(officer_id, target, (seen or {}).get(officer_id))
            for officer_id, target in targets.items()
        ]
        return self.books[unit_id].allocate(
            items,
            self.month if from_month is None else from_month,
            users=self.users,
            plans_elsewhere=self.elsewhere(unit_id),
            new_plan=lambda officer_id: ka.PlanDraft(),
        )

    def release(self, unit_id, officer_id, from_month=None):
        if from_month is None:
            from_month = min(self.month + 1, 12)
        return self.books[unit_id].release(officer_id, from_month)

    def suggest(self, unit_id, from_month=None, chosen=None):
        from_month = self.month if from_month is None else from_month
        elsewhere = self.elsewhere(unit_id)
        candidates = [
            officer_id
            for officer_id, user in sorted(self.users.items())
            if self.books[unit_id].refusal(
                officer_id, user, elsewhere.get(officer_id, ()), from_month
            )
            is None
        ]
        return self.books[unit_id].suggest_even_shares(from_month, candidates, chosen)

    def share_evenly(self, unit_id, from_month=None):
        """Bấm "Chia đều" rồi lưu nguyên gợi ý."""
        targets = {
            share.officer_id: share.total
            for share in self.suggest(unit_id, from_month)
            if share.add
        }
        if targets:
            self.allocate(unit_id, targets, from_month)
        return targets


def world(month=1, target=120, officers=2, weights=SEASONAL):
    w = World(month)
    w.add_unit(1, target, weights)
    w.add_officers(*range(1, officers + 1))
    return w


def old_split(target, weights):
    """
    Phép chia của bản cũ: tỷ trọng cộng lại hơn 100% thì bớt 1 em ở các tháng có số dư
    nhỏ nhất, kể cả tháng đang là 0.
    """
    exact = [target * weight for weight in weights]
    shares = [math.floor(share) for share in exact]
    by_remainder = sorted(
        range(len(weights)), key=lambda i: exact[i] - shares[i], reverse=True
    )
    left = target - sum(shares)
    for i in by_remainder[:left] if left >= 0 else by_remainder[left:]:
        shares[i] += 1 if left > 0 else -1
    return shares


def refused(code, action, *args, **kwargs):
    with pytest.raises((KpiRuleViolation, KpiConflict)) as error:
        action(*args, **kwargs)
    assert error.value.error_code == code
    return error.value


# =============================================================================
# PHẦN 1. TỪNG LUẬT
# =============================================================================


class TestSplit:
    @pytest.mark.parametrize("weights", [EVEN, DEFAULT, SEASONAL])
    def test_moi_muc_tu_1_toi_10000_deu_chia_du(self, weights):
        """Bộ trọng số không cộng lại đúng 100% cũng phải chia đủ."""
        scaled = ka.integer_weights(weights)
        wrong = []
        for total in range(1, ka.MAX_ANNUAL_TARGET + 1):
            shares = ka.split(total, scaled)
            if sum(shares) != total or min(shares) < 0:
                wrong.append(total)
        assert wrong == []

    def test_bang_so_du_thi_phan_dung_truoc_nhan_truoc(self):
        assert ka.split(5, [1, 1, 1]) == [2, 2, 1]

    def test_chia_deu_100_cho_3_nguoi_du_100(self):
        assert ka.split(100, [1, 1, 1]) == [34, 33, 33]


class TestWeights:
    def test_lam_tron_4_so_le(self):
        assert ka.integer_weights([0.12344, 0.12345, 0.00004]) == (1234, 1235, 0)

    def test_nut_dong_deu_duoc_nhan(self):
        assert ka.validated_weights(EVEN) == (830,) * 12

    def test_thang_lam_tron_ra_0_thi_tu_choi_va_neu_ten_thang(self):
        weights = [0.00004, 0.09996] + [0.09] * 10
        error = refused("KPI_WEIGHTS_INVALID", ka.validated_weights, weights)
        assert "tháng 1 " in error.detail

    @pytest.mark.parametrize("weights", [[0.1] * 11, [0.08] * 12, [0.09] * 12])
    def test_thieu_thang_hoac_tong_lech_qua_1_phan_tram_thi_tu_choi(self, weights):
        refused("KPI_WEIGHTS_INVALID", ka.validated_weights, weights)

    def test_ke_hoach_don_vi_cu_co_thang_gan_bang_0_van_giao_du_12_thang(self):
        plan = unit_plan(120, [0.00001] + [1 / 11] * 11)
        assert all(ka.is_allocated(m) for m in plan.months)
        assert sum(by_month(plan)) == 120


class TestOpenMonth:
    @pytest.mark.parametrize(
        "fiscal_year, today, opened",
        [
            (2027, date(2026, 7, 15), 1),
            (2026, date(2026, 7, 15), 7),
            (2026, date(2026, 12, 31), 12),
            (2025, date(2026, 1, 1), ka.YEAR_CLOSED),
        ],
    )
    def test_thang_dang_mo(self, fiscal_year, today, opened):
        assert ka.open_month(fiscal_year, today) == opened

    @pytest.mark.parametrize("month, expected", [(1, 2), (7, 8), (11, 12), (12, 12)])
    def test_moc_tra_ve_mac_dinh_la_thang_sau(self, month, expected):
        assert ka.default_release_month(2026, date(2026, month, 20)) == expected

    def test_nam_da_qua_va_thang_da_qua_bi_tu_choi_bang_hai_ma_khac_nhau(self):
        refused("KPI_YEAR_CLOSED", ka.require_open_month, 2025, 5, ka.YEAR_CLOSED)
        refused("KPI_MONTH_CLOSED", ka.require_open_month, 2026, 6, 7)
        ka.require_open_month(2026, 7, 7)


class TestUnitPlan:
    def test_chi_doi_chi_tieu_thi_thang_da_qua_dung_yen(self):
        """Nâng 60 thành 72 vào tháng 7: tổng đúng 72, sáu tháng đầu không đổi."""
        w = world(target=60)
        before = by_month(w.books[1].unit_plan)
        w.move_to(7)
        assert w.books[1].change_unit(annual_target=72) == [w.books[1].unit_plan]
        after = by_month(w.books[1].unit_plan)
        assert after[:6] == before[:6]
        assert sum(after) == 72

    def test_gui_lai_dung_so_cu_la_khong_doi_gi(self):
        w = world()
        nearly_same = [x + 1e-9 for x in SEASONAL]
        assert w.books[1].change_unit(annual_target=120, weights=nearly_same) == []

    def test_ha_duoi_tong_da_giao_thi_tu_choi_va_neu_con_so(self):
        w = world()
        w.allocate(1, {1: 80})
        error = refused("KPI_TARGET_BELOW_ALLOCATED", w.books[1].change_unit, 50)
        assert "80 em" in error.detail
        w.books[1].change_unit(80)
        assert w.books[1].remaining == 0

    def test_dang_giao_vuot_thi_chi_chan_khi_doi_chi_tieu(self):
        """Kế hoạch cũ: đơn vị 50 em, cán bộ đã giữ 80. Đổi tỷ trọng thì không vướng."""
        w = world()
        w.allocate(1, {1: 40, 2: 40})
        w.books[1].unit_plan.annual_enrollment_target = 50
        error = refused("KPI_TARGET_BELOW_ALLOCATED", w.books[1].change_unit, 70)
        assert "không được thấp hơn 80 em" in error.detail
        assert len(w.books[1].change_unit(weights=EVEN[:11] + [0.087])) == 3
        w.books[1].change_unit(80)
        assert w.books[1].remaining == 0

    def test_doi_ty_trong_vuong_ke_hoach_cu_cua_ai_thi_neu_ten_nguoi_ay(self):
        w = world()
        w.allocate(1, {1: 60, 2: 60})
        w.move_to(12)
        w.books[1].officer_plans[2].annual_enrollment_target = 5
        w.books[1].officer_names = {2: "Trần Thử"}
        change = {"weights": EVEN[:11] + [0.087]}
        copied = w.books[1].copy()
        for book in (copied, w.books[1]):
            error = refused("KPI_TARGET_BELOW_PAST", book.change_unit, **change)
            assert "của Trần Thử" in error.detail

    def test_ha_duoi_phan_thang_da_qua_thi_tu_choi(self):
        w = world(target=1200)
        w.move_to(10)
        past = sum(by_month(w.books[1].unit_plan)[:9])
        error = refused("KPI_TARGET_BELOW_PAST", w.books[1].change_unit, past - 1)
        assert f"{past} em" in error.detail

    def test_doi_ty_trong_thi_can_bo_theo_va_tong_nam_tung_nguoi_giu_nguyen(self):
        w = world()
        w.allocate(1, {1: 60, 2: 60})
        w.move_to(7)
        before = {i: by_month(w.books[1].officer_plans[i]) for i in (1, 2)}
        later = [0.05] * 7 + [0.06, 0.10, 0.19, 0.15, 0.15]
        changed = w.books[1].change_unit(weights=later)
        plans = w.books[1].officer_plans
        assert len(changed) == 3
        assert [sum(by_month(plans[i])) for i in (1, 2)] == [60, 60]
        assert [by_month(plans[i])[:6] for i in (1, 2)] == [
            before[1][:6],
            before[2][:6],
        ]
        assert by_month(plans[1])[9] > before[1][9]

    def test_doi_ty_trong_thi_ke_hoach_cu_lech_ve_dung_tong(self):
        """
        Bản cũ để lại 99 em trên chỉ tiêu 100, trong đó 5 em nằm ở tháng không giao. Chia
        lại 60 em cho các tháng còn lại thì không được để 5 em ấy cộng thêm vào.
        """
        w = world(target=1000)
        w.allocate(1, {1: 100})
        w.move_to(7)
        plan = w.books[1].officer_plans[1]
        old = [5, 5, 5, 5, 10, 10, 14, 10, 10, 10, 10, 5]
        for month, target in zip(plan.months, old):
            month.enrollment_target = target
        plan.months[11].weight = ka.NOT_ALLOCATED
        w.books[1].change_unit(weights=EVEN[:11] + [0.087])
        months = by_month(plan)
        assert (sum(months), months[:6], months[11]) == (100, old[:6], 0)

    def test_xoa_khi_con_can_bo_thi_tu_choi_va_chi_cach_lam(self):
        w = world(month=7)
        w.books[1].check_unit_deletable()
        w.allocate(1, {1: 60})
        refused("KPI_UNIT_PLAN_HAS_OFFICERS", w.books[1].check_unit_deletable)
        w.move_to(8)
        error = refused(
            "KPI_UNIT_PLAN_HAS_PAST_TARGETS", w.books[1].check_unit_deletable
        )
        assert "hạ chỉ tiêu đơn vị" in error.detail

    def test_nam_da_qua_thi_khong_doi_duoc_gi(self):
        w = world()
        w.allocate(1, {1: 60})
        w.move_to(ka.YEAR_CLOSED)
        refused("KPI_YEAR_CLOSED", w.books[1].change_unit, 130)
        refused("KPI_YEAR_CLOSED", w.allocate, 1, {2: 5}, 12)
        refused("KPI_YEAR_CLOSED", w.release, 1, 1, 12)
        refused("KPI_YEAR_CLOSED", w.suggest, 1, 12)
        refused("KPI_YEAR_CLOSED", w.books[1].check_unit_deletable)


class TestAllocate:
    def test_giao_giua_nam_thi_thang_da_qua_la_thang_khong_giao(self):
        w = world(month=7)
        w.allocate(1, {1: 60})
        plan = w.books[1].officer_plans[1]
        assert by_month(plan)[:6] == [0] * 6
        assert [ka.is_allocated(m) for m in plan.months] == [False] * 6 + [True] * 6
        assert sum(by_month(plan)) == 60

    def test_sua_chi_tieu_can_bo_giu_nguyen_thang_da_qua(self):
        w = world()
        w.allocate(1, {1: 60})
        before = by_month(w.books[1].officer_plans[1])
        w.move_to(7)
        w.allocate(1, {1: 80})
        after = by_month(w.books[1].officer_plans[1])
        assert after[:6] == before[:6]
        assert sum(after) == 80

    def test_vuot_chi_tieu_don_vi_thi_tu_choi_ca_loat(self):
        w = world()
        error = refused("KPI_ALLOCATION_EXCEEDS_UNIT", w.allocate, 1, {1: 60, 2: 61})
        assert "121 em" in error.detail and "120 em" in error.detail

    def test_dang_giao_vuot_thi_van_ha_dan_duoc(self):
        """Kế hoạch cũ đã giao vượt: bước nào không làm vượt thêm thì phải cho qua."""
        w = world()
        w.allocate(1, {1: 40, 2: 40})
        w.books[1].unit_plan.annual_enrollment_target = 50
        error = refused("KPI_ALLOCATION_EXCEEDS_UNIT", w.copy().allocate, 1, {1: 41})
        assert "81 em" in error.detail and "50 em" in error.detail
        w.allocate(1, {1: 45, 2: 35})
        w.allocate(1, {1: 30})
        assert w.books[1].remaining == -15
        refused("KPI_ALLOCATION_EXCEEDS_UNIT", w.copy().allocate, 1, {1: 31})
        w.allocate(1, {2: 20})
        assert w.books[1].remaining == 0

    def test_ca_loat_vuong_o_ai_thi_neu_ten_nguoi_ay(self):
        w = world()
        w.allocate(1, {1: 60, 2: 60})
        w.move_to(7)
        past = sum(by_month(w.books[1].officer_plans[2])[:6])
        error = refused("KPI_TARGET_BELOW_PAST", w.allocate, 1, {1: 50, 2: past - 1})
        assert "của Cán bộ 2" in error.detail and f"{past} em" in error.detail

    @pytest.mark.parametrize(
        "change, reason",
        [
            ({"status": "banned"}, "đã khoá"),
            ({"role": "manager"}, "không còn là cán bộ"),
            ({"unit_id": 2}, "không thuộc đơn vị"),
        ],
    )
    def test_nguoi_nhan_khong_hop_le(self, change, reason):
        w = world()
        vars(w.users[1]).update(change)
        error = refused("KPI_OFFICER_NOT_ELIGIBLE", w.allocate, 1, {1: 10})
        assert reason in error.detail

    def test_nguoi_khong_ton_tai_thi_tu_choi_bang_loi_nghiep_vu(self):
        refused("KPI_OFFICER_NOT_ELIGIBLE", world().allocate, 1, {99: 10})

    @pytest.mark.parametrize("target", [0, -1, ka.MAX_ANNUAL_TARGET + 1, 1.5, True])
    def test_chi_tieu_khong_hop_le(self, target):
        refused("KPI_TARGET_INVALID", world().allocate, 1, {1: target})

    def test_danh_sach_rong_hoac_trung_nguoi_thi_tu_choi(self):
        w = world()
        refused("KPI_ALLOCATION_INVALID", w.allocate, 1, {})
        twice = [ka.AllocationItem(1, 10), ka.AllocationItem(1, 20)]
        refused(
            "KPI_ALLOCATION_INVALID",
            w.books[1].allocate,
            twice,
            1,
            users=w.users,
            plans_elsewhere={},
            new_plan=lambda officer_id: ka.PlanDraft(),
        )

    def test_don_vi_chua_co_ke_hoach_thi_tu_choi(self):
        w = world()
        w.books[1].unit_plan = None
        refused("KPI_UNIT_PLAN_MISSING", w.allocate, 1, {1: 10})

    def test_giao_vao_thang_da_qua_thi_tu_choi(self):
        refused("KPI_MONTH_CLOSED", world(month=7).allocate, 1, {1: 10}, 6)

    def test_hai_nguoi_cung_giao_mot_can_bo_thi_nguoi_sau_bi_tu_choi(self):
        """Người sau mở bảng lúc cán bộ còn 0 em, bấm lưu khi người trước đã giao 50."""
        w = world()
        w.allocate(1, {1: 50}, seen={1: 0})
        error = refused("KPI_ALLOCATION_STALE", w.allocate, 1, {1: 60}, seen={1: 0})
        assert error.status_code == 409
        assert "50 em" in error.detail
        w.allocate(1, {1: 60}, seen={1: 50})
        assert w.books[1].allocated == 60

    def test_bam_luu_ma_khong_doi_so_thi_khong_ke_hoach_nao_bi_dong(self):
        w = world()
        w.allocate(1, {1: 60})
        assert w.allocate(1, {1: 60}) == []


class TestRelease:
    def test_tra_ve_tu_thang_8(self):
        w = world()
        w.allocate(1, {1: 60})
        plan = w.books[1].officer_plans[1]
        before = by_month(plan)
        w.move_to(7)
        returned = w.release(1, 1)
        assert by_month(plan) == before[:7] + [0] * 5
        assert returned == sum(before[7:])
        assert plan.annual_enrollment_target == 60 - returned
        assert w.books[1].remaining == 60 + returned

    @pytest.mark.parametrize("month, kept", [(7, 60), (8, 70), (12, 72)])
    def test_ke_hoach_cu_lech_tong_thi_tra_ve_khong_lam_tang_chi_tieu(
        self, month, kept
    ):
        """Bản cũ sửa 60 thành 72 mà 12 tháng cộng lại hơn 72: chỉ tiêu năm chỉ hạ."""
        w = world()
        w.allocate(1, {1: 60})
        plan = w.books[1].officer_plans[1]
        for m in plan.months:
            m.enrollment_target = 10
        plan.annual_enrollment_target = 72
        w.move_to(month)
        assert w.release(1, 1, from_month=month) == 72 - kept
        assert plan.annual_enrollment_target == kept
        assert not ka.is_allocated_from(plan, month)

    def test_tra_ve_thi_so_con_sot_o_thang_khong_giao_cung_ve_0(self):
        w = world()
        w.allocate(1, {1: 60})
        plan = w.books[1].officer_plans[1]
        plan.months[11].enrollment_target = 5
        plan.months[11].weight = ka.NOT_ALLOCATED
        w.move_to(7)
        w.release(1, 1, from_month=8)
        assert by_month(plan)[7:] == [0] * 5
        assert plan.annual_enrollment_target == sum(by_month(plan))

    def test_ban_cu_de_thang_am_thi_tra_ve_khong_lam_tong_tang(self):
        """
        Bản cũ chia 10.000 em theo bộ tỷ trọng cộng lại hơn 100% một chút thì tháng 12
        thành -1. Trả từ tháng 11: không có em nào để trả, và bỏ luôn số -1 thì 12 tháng
        cộng lại hơn chỉ tiêu năm.
        """
        w, plan = self.old_plan([0.10001] * 9 + [0.10011, 0.000051, 0.000001])
        assert by_month(plan) == [1000] * 9 + [1001, 0, -1]
        w.move_to(11)
        assert w.release(1, 1, from_month=11) == 0
        assert not ka.is_allocated_from(plan, 11)
        assert sum(by_month(plan)) == plan.annual_enrollment_target == 10_000

    def test_ban_cu_de_cac_thang_giu_lai_am_thi_coi_nhu_tra_het(self):
        w, plan = self.old_plan([0.000001, 0.000051, 0.10011] + [0.10001] * 9)
        assert by_month(plan)[:3] == [-1, 0, 1001]
        w.move_to(3)
        assert w.release(1, 1, from_month=3) == 10_000
        assert w.books[1].officer_plans == {}

    @staticmethod
    def old_plan(weights):
        """Một cán bộ giữ 10.000 em, 12 tháng chia bằng phép chia của bản cũ."""
        w = world(target=10_000)
        plan = w.books[1].officer_plans[1] = ka.PlanDraft(
            10_000,
            weights,
            [
                ka.MonthDraft(m, share, Decimal(str(round(weight, 4))))
                for m, (share, weight) in enumerate(
                    zip(old_split(10_000, weights), weights), start=1
                )
            ],
        )
        return w, plan

    def test_bao_truoc_bao_nhieu_em_thi_tra_dung_bay_nhieu(self):
        """Hộp xác nhận hiện số em theo từng tháng; chỉ có tháng trả về được."""
        w = world()
        w.allocate(1, {1: 60})
        plan = w.books[1].officer_plans[1]
        w.move_to(7)
        w.release(1, 1, from_month=11)
        promised = ka.returnable(plan, 7)
        assert list(promised) == [7, 8, 9, 10]
        for month in range(7, 13):
            trial = w.copy()
            if month in promised:
                assert trial.release(1, 1, from_month=month) == promised[month]
            else:
                refused("KPI_NOTHING_TO_RELEASE", trial.release, 1, 1, month)

    def test_so_em_se_tra_da_doi_thi_dung_lai(self):
        """Đổi tỷ trọng thì chỉ tiêu năm y nguyên mà phần trả về khác đi."""
        w = world()
        w.allocate(1, {1: 60})
        book = w.books[1]
        w.move_to(7)
        promised = ka.returnable(book.officer_plans[1], 7)[8]
        book.change_unit(weights=EVEN[:11] + [0.087])
        now = ka.returnable(book.officer_plans[1], 7)[8]
        assert now != promised
        error = refused(
            "KPI_ALLOCATION_STALE", w.copy().books[1].release, 1, 8, 60, promised
        )
        assert f"từ {promised} thành {now} em" in error.detail
        assert book.release(1, 8, 60, now) == now

    def test_da_tra_ve_thi_doi_ty_trong_don_vi_khong_lam_song_lai(self):
        w = world()
        w.allocate(1, {1: 60})
        w.move_to(7)
        w.release(1, 1)
        plan = w.books[1].officer_plans[1]
        kept = by_month(plan)
        w.books[1].change_unit(weights=EVEN[:11] + [0.087])
        assert by_month(plan)[7:] == [0] * 5
        assert sum(by_month(plan)) == sum(kept)

    def test_tra_ve_ngay_tu_dau_thi_khong_con_ke_hoach(self):
        w = world()
        w.allocate(1, {1: 60})
        assert w.release(1, 1, from_month=1) == 60
        assert w.books[1].officer_plans == {}
        w.allocate(1, {1: 30})
        assert w.books[1].allocated == 30

    def test_giao_tiep_sau_khi_tra_ve(self):
        w = world()
        w.allocate(1, {1: 60})
        w.move_to(7)
        w.release(1, 1)
        plan = w.books[1].officer_plans[1]
        kept = plan.annual_enrollment_target
        past = by_month(plan)[:9]
        w.move_to(10)
        w.allocate(1, {1: kept + 20})
        assert by_month(plan)[:9] == past
        assert sum(by_month(plan)[9:]) == 20

    def test_khong_con_gi_de_tra_thi_tu_choi(self):
        w = world()
        refused("KPI_NOTHING_TO_RELEASE", w.release, 1, 1)
        w.allocate(1, {1: 60})
        w.release(1, 1, from_month=8)
        refused("KPI_NOTHING_TO_RELEASE", w.release, 1, 1, 9)

    def test_khoa_tai_khoan_van_giu_cho_cho_toi_khi_tra_ve(self):
        w = world(officers=3)
        w.allocate(1, {1: 60, 2: 60})
        w.users[1].status = "banned"
        w.move_to(7)
        assert w.books[1].remaining == 0
        returned = w.release(1, 1)
        assert w.books[1].remaining == returned > 0
        w.allocate(1, {3: returned}, from_month=8)
        assert w.books[1].remaining == 0

    def test_chuyen_don_vi_phai_tra_ve_o_don_vi_cu_truoc(self):
        w = world()
        w.add_unit(2, 50, SEASONAL)
        w.allocate(1, {1: 60})
        w.move_to(7)
        w.users[1].unit_id = 2
        error = refused("KPI_OFFICER_HELD_ELSEWHERE", w.allocate, 2, {1: 20}, 8)
        assert "đơn vị 1" in error.detail
        w.release(1, 1)
        w.allocate(2, {1: 20}, from_month=8)
        assert w.books[2].allocated == 20


class TestEvenShares:
    def test_giua_nam_chi_chia_phan_cac_thang_con_lai(self):
        """15/7, đơn vị 1.200 em, 6 cán bộ, chưa giao cho ai."""
        w = world(month=7, target=1200, officers=6)
        shares = w.share_evenly(1)
        assert sum(shares.values()) == 823
        assert set(shares.values()) == {137, 138}

    def test_dau_nam_chia_het(self):
        w = world(target=1200, officers=7)
        assert sum(w.share_evenly(1).values()) == 1200
        assert w.books[1].remaining == 0

    def test_con_it_hon_so_nguoi_thi_ai_duoc_0_khong_co_ke_hoach(self):
        w = world(target=124, officers=8)
        w.allocate(1, {1: 60, 2: 60})
        assert w.share_evenly(1) == {3: 1, 4: 1, 5: 1, 6: 1}
        assert set(w.books[1].officer_plans) == {1, 2, 3, 4, 5, 6}

    def test_phan_mot_nguoi_tra_ve_duoc_chia_lai_du(self):
        w = world()
        w.allocate(1, {1: 60, 2: 60})
        w.move_to(7)
        returned = w.release(1, 1)
        w.users[1].status = "banned"
        (share,) = w.suggest(1, from_month=8)
        assert (share.current, share.add, share.total) == (60, returned, 60 + returned)
        w.share_evenly(1, from_month=8)
        assert w.books[1].remaining == 0

    def test_mac_dinh_chon_nguoi_chua_co_ai_cung_co_thi_chon_tat_ca(self):
        w = world(officers=3)
        w.allocate(1, {1: 30})
        assert [s.chosen for s in w.suggest(1)] == [False, True, True]
        w.allocate(1, {2: 20, 3: 20})
        assert [s.chosen for s in w.suggest(1)] == [True, True, True]

    def test_bo_chon_tung_nguoi(self):
        w = world(officers=3)
        shares = w.suggest(1, chosen=[1, 3])
        assert [(s.chosen, s.add) for s in shares] == [
            (True, 60),
            (False, 0),
            (True, 60),
        ]
        assert [s.add for s in w.suggest(1, chosen=[])] == [0, 0, 0]

    def test_chon_nguoi_khong_nhan_duoc_thi_tu_choi(self):
        w = world(officers=2)
        w.users[2].status = "banned"
        refused("KPI_OFFICER_NOT_ELIGIBLE", w.suggest, 1, None, [1, 2])

    def test_khong_co_ai_thi_danh_sach_rong(self):
        assert world(officers=0).suggest(1) == []

    def test_chia_lai_phan_tra_ve_khong_lech_do_lam_tron(self):
        """Ngưỡng làm tròn đủ rộng: chia hết từ đầu năm, một người nghỉ, chia lại đủ."""
        r = random.Random(7)
        for _ in range(400):
            count = r.randint(2, 12)
            w = world(
                target=r.randint(count * 5, 2000),
                officers=count,
                weights=r.choice([DEFAULT, SEASONAL, EVEN]),
            )
            w.share_evenly(1)
            w.move_to(r.randint(2, 11))
            returned = w.release(1, 1)
            w.users[1].status = "banned"
            assert w.books[1].pool_to_share(w.month + 1) == returned


class TestCombinedUnitTarget:
    #: 1 là gốc, 2 và 3 là con của 1, 4 là con của 2, 9 đứng riêng.
    TREE = {1: None, 2: 1, 3: 1, 4: 2, 9: None}

    @pytest.mark.parametrize(
        "targets, total",
        [
            ({}, 0),
            ({1: 1200, 9: 50}, 1250),
            ({2: 300, 3: 200}, 500),
            ({1: 1200, 2: 300, 3: 200}, 1200),
            # Đơn vị ở giữa không có kế hoạch: cháu vẫn nằm trong ông.
            ({1: 1200, 4: 90}, 1200),
            ({2: 300, 4: 90, 3: 200}, 500),
        ],
    )
    def test_cha_va_con_cung_co_ke_hoach_thi_chi_cong_cha(self, targets, total):
        plans = [
            SimpleNamespace(unit_id=u, annual_enrollment_target=t)
            for u, t in targets.items()
        ]
        assert ka.combined_unit_target(plans, self.TREE) == total

    def test_cay_don_vi_bi_vong_thi_khong_treo(self):
        plans = [SimpleNamespace(unit_id=1, annual_enrollment_target=10)]
        assert ka.combined_unit_target(plans, {1: 2, 2: 3, 3: 2}) == 10


@pytest.mark.parametrize(
    "achieved, target, pct", [(0, 0, 0), (5, 0, 0), (1, 3, 33.3), (12, 10, 120)]
)
def test_phan_tram_hoan_thanh(achieved, target, pct):
    assert ka.progress_pct(achieved, target) == pct


def test_giu_nhieu_hon_phan_don_vi_dat_cho_thang_con_lai_thi_chi_nhac():
    """Cả năm còn 120 em, các tháng còn lại chỉ đặt chừng 80: giao 110 vẫn nhận."""
    w = world(month=7)
    planned = sum(by_month(w.books[1].unit_plan)[6:])
    w.allocate(1, {1: 110})
    assert w.books[1].held_beyond_unit() == 110 - planned > 0


# =============================================================================
# PHẦN 2. CHUỖI THAO TÁC NGẪU NHIÊN
# =============================================================================


def snapshot(w):
    plans = {("unit", u): book.unit_plan for u, book in w.books.items()}
    for unit_id, book in w.books.items():
        for officer_id, plan in book.officer_plans.items():
            plans[("officer", unit_id, officer_id)] = plan
    return {
        key: (
            plan.annual_enrollment_target,
            tuple(by_month(plan)),
            frozenset(m.month for m in plan.months if ka.is_allocated(m)),
        )
        for key, plan in plans.items()
    }


def broken_invariants(before, w, opened, action):
    broken, after = set(), snapshot(w)
    for key, (annual, months, allocated) in after.items():
        if sum(months) != annual:
            broken.add("I1")
        if min(months) < 0 or any(
            months[m - 1] and m not in allocated for m in range(1, 13)
        ):
            broken.add("I4")
        if key in before:
            if months[: opened - 1] != before[key][1][: opened - 1]:
                broken.add("I2")
            if action not in ("allocate", "share") and allocated - before[key][2]:
                broken.add("I9")
    for unit_id in w.books:
        given = sum(v[0] for k, v in after.items() if k[:2] == ("officer", unit_id))
        if given > after[("unit", unit_id)][0]:
            broken.add("I3")
    for officer_id in w.users:
        months = [
            month
            for key, (_, _, allocated) in after.items()
            if key[0] == "officer" and key[2] == officer_id
            for month in allocated
        ]
        if len(months) != len(set(months)):
            broken.add("I5")
    return broken


def remaining_is_honest(w, unit_id):
    """I6: người chưa có kế hoạch ở đâu cả thì nhận được đúng số "còn giao được"."""
    left = w.remaining(unit_id)
    holders = {o for book in w.books.values() for o in book.officer_plans}
    free = [
        o
        for o, user in w.users.items()
        if o not in holders and ka.officer_standing(user, unit_id) == ka.STANDING_ACTIVE
    ]
    if not free or not 1 <= left < ka.MAX_ANNUAL_TARGET:
        return True
    try:
        w.copy().allocate(unit_id, {free[0]: left})
    except KpiRuleViolation:
        return False
    try:
        w.copy().allocate(unit_id, {free[0]: left + 1})
    except KpiRuleViolation:
        return True
    return False


def random_action(r, w):
    """(tên thao tác, hàm làm thao tác ấy trên một ``World``)."""
    unit_id, officer_id = r.choice([1, 2]), r.choice(sorted(w.users))
    start = None if w.month > 12 or r.random() < 0.6 else r.randint(w.month, 12)
    kind = r.choice(
        ["allocate"] * 3
        + ["share", "time"] * 2
        + ["release", "target", "weights", "lock", "move"]
    )
    if kind == "allocate":
        top = max(1, w.remaining(unit_id) + 20)
        targets = {officer_id: r.randint(1, top)}
        return kind, lambda x: x.allocate(unit_id, targets, start)
    if kind == "share":
        return kind, lambda x: x.share_evenly(unit_id, start)
    if kind == "release":
        return kind, lambda x: x.release(unit_id, officer_id, start)
    if kind == "target":
        now = w.books[unit_id].unit_plan.annual_enrollment_target
        target = max(1, now + r.randint(-80, 120))
        return kind, lambda x: x.books[unit_id].change_unit(annual_target=target)
    if kind == "weights":
        raw = [r.randint(1, 30) for _ in range(12)]
        weights = [v / sum(raw) for v in raw]
        return kind, lambda x: x.books[unit_id].change_unit(weights=weights)
    if kind == "lock":
        status = "banned" if w.users[officer_id].status == "active" else "active"
        return kind, lambda x: setattr(x.users[officer_id], "status", status)
    if kind == "move":
        return kind, lambda x: setattr(
            x.users[officer_id], "unit_id", 3 - x.users[officer_id].unit_id
        )
    month = min(ka.YEAR_CLOSED, w.month + r.randint(1, 2))
    return kind, lambda x: x.move_to(month)


def random_world(r):
    w = World(r.choice([1, 1, 1, r.randint(2, 12)]))
    for unit_id in (1, 2):
        target = r.choice([r.randint(1, 60), r.randint(60, 1500)])
        w.add_unit(unit_id, target, r.choice([None, SEASONAL, EVEN]))
    for officer_id in range(1, r.randint(3, 9)):
        w.add_officers(officer_id, unit_id=r.choice([1, 1, 2]))
    return w


def run_sequences(seed, sequences, stop_at=None):
    """Trả về ({bất biến hỏng: chuỗi đầu tiên}, số lần được nhận, số lần bị từ chối)."""
    r = random.Random(seed)
    broken, accepted, rejected = {}, 0, 0
    for index in range(sequences):
        w = random_world(r)
        for _ in range(r.randint(4, 14)):
            before, opened = snapshot(w), w.month
            kind, action = random_action(r, w)
            trial, found = w.copy(), set()
            try:
                action(trial)
            except KpiRuleViolation as error:
                rejected += 1
                if kind == "share" and error.error_code != "KPI_YEAR_CLOSED":
                    found.add("I7")
                trial = w
            else:
                accepted += 1
            if snapshot(w) != before:
                found.add("I8")
            w = trial
            found |= broken_invariants(before, w, opened, kind)
            if w.month <= 12 and not all(remaining_is_honest(w, u) for u in (1, 2)):
                found.add("I6")
            for name in found:
                broken.setdefault(name, index)
            if stop_at in broken:
                return broken, accepted, rejected
    return broken, accepted, rejected


def test_chin_bat_bien_dung_sau_moi_thao_tac():
    broken, accepted, rejected = run_sequences(seed=20261224, sequences=1500)
    assert broken == {}
    # Chuỗi ngẫu nhiên phải thật sự đi qua cả hai nhánh, nếu không thì xanh vô nghĩa.
    assert accepted > 5000 and rejected > 1500


def leave_old_data(r, w):
    """
    Làm lệch như dữ liệu bản cũ: đổi chỉ tiêu năm mà không chia lại, có tháng tỷ trọng
    làm tròn ra 0 mà vẫn còn số em, có tháng làm tròn thành -1.
    """
    for book in w.books.values():
        for plan in (book.unit_plan, *book.officer_plans.values()):
            plan.annual_enrollment_target += r.randint(0, 8)
            for month in r.sample(plan.months, 3):
                month.enrollment_target += r.randint(0, 6)
            for month in r.sample(plan.months, r.choice([0, 0, 1, 2])):
                month.enrollment_target = -1
        for plan in book.officer_plans.values():
            for month in r.sample(plan.months, r.randint(0, 3)):
                month.weight = ka.NOT_ALLOCATED


def gaps(w):
    """Mỗi kế hoạch: 12 tháng lệch chỉ tiêu năm bao nhiêu, và số em ở tháng không giao."""
    return {
        key: (
            abs(sum(months) - annual),
            sum(max(0, months[m - 1]) for m in range(1, 13) if m not in allocated),
        )
        for key, (annual, months, allocated) in snapshot(w).items()
    }


def test_ke_hoach_cu_da_lech_thi_khong_thao_tac_nao_lam_lech_them():
    r = random.Random(20261225)
    accepted, healed = 0, 0
    for index in range(1500):
        w = random_world(r)
        for unit_id in (1, 2):
            w.share_evenly(unit_id)
        leave_old_data(r, w)
        for _ in range(r.randint(3, 8)):
            before, past, opened = gaps(w), snapshot(w), w.month
            kind, action = random_action(r, w)
            trial = w.copy()
            try:
                action(trial)
            except KpiRuleViolation:
                continue
            accepted, w = accepted + 1, trial
            after = gaps(w)
            for key, gap in after.items():
                old = before.get(key, (0, 0))
                assert gap[0] <= old[0] and gap[1] <= old[1], (index, kind, key)
                assert snapshot(w)[key][0] >= 0, (index, kind, key)
                healed += gap < old
                if key in past:
                    months = snapshot(w)[key][1]
                    assert months[: opened - 1] == past[key][1][: opened - 1]
    # Phải thật sự đi qua dữ liệu lệch và có kế hoạch được chữa, nếu không thì xanh hụt.
    assert accepted > 3000 and healed > 500


# =============================================================================
# PHẦN 3. SÁU BIẾN THỂ SAI
# =============================================================================


def split_into_unallocated_months(monkeypatch):
    """Chia lại cả vào tháng không giao: người đã trả về tự có lại chỉ tiêu."""

    def wrong(plan, from_month, unit_weights, owner=None):
        left = plan.annual_enrollment_target - ka.target_before(plan, from_month)
        if left < 0:
            raise KpiRuleViolation("KPI_TARGET_BELOW_PAST", "thấp hơn")
        months = [m for m in plan.months if m.month >= from_month]
        weights = [unit_weights[m.month - 1] for m in months]
        for month, weight, share in zip(months, weights, ka.split(left, weights)):
            month.enrollment_target = share
            month.weight = Decimal(weight) / ka.WEIGHT_SCALE

    monkeypatch.setattr(ka, "redistribute", wrong)


def screen_counts_only_active_officers(monkeypatch):
    """Màn hình chỉ cộng người đang hoạt động, máy chủ cộng tất cả."""

    def wrong(self, unit_id):
        book = self.books[unit_id]
        return book.unit_plan.annual_enrollment_target - ka.allocated_total(
            plan
            for officer_id, plan in book.officer_plans.items()
            if self.users[officer_id].status == "active"
        )

    monkeypatch.setattr(World, "remaining", wrong)


def release_keeps_annual_target(monkeypatch):
    """Trả về đơn vị mà không hạ chỉ tiêu năm."""
    original = ka.release

    def wrong(plan, from_month):
        annual = plan.annual_enrollment_target
        returned = original(plan, from_month)
        plan.annual_enrollment_target = annual
        return returned

    monkeypatch.setattr(ka, "release", wrong)


def allocate_ignores_other_units(monkeypatch):
    """Giao mà không xét người ấy còn giữ chỉ tiêu ở đơn vị khác."""
    monkeypatch.setattr(World, "elsewhere", lambda self, unit_id: {})


def lowering_unit_skips_allocated_check(monkeypatch):
    """Hạ chỉ tiêu đơn vị mà không so với tổng đã giao."""
    original = ka.UnitYearPlans.change_unit

    def wrong(self, annual_target=None, weights=None):
        with monkeypatch.context() as patch:
            patch.setattr(ka, "allocated_total", lambda plans: 0)
            return original(self, annual_target, weights)

    monkeypatch.setattr(ka.UnitYearPlans, "change_unit", wrong)


def redistribute_from_january(monkeypatch):
    """Chia lại từ tháng 1 thay vì từ tháng đang mở."""
    original = ka.redistribute
    monkeypatch.setattr(
        ka,
        "redistribute",
        lambda plan, from_month, *rest: original(plan, 1, *rest),
    )


@pytest.mark.parametrize(
    "mutate, caught_by",
    [
        (split_into_unallocated_months, "I9"),
        (screen_counts_only_active_officers, "I6"),
        (release_keeps_annual_target, "I1"),
        (allocate_ignores_other_units, "I5"),
        (lowering_unit_skips_allocated_check, "I3"),
        (redistribute_from_january, "I2"),
    ],
)
def test_bien_the_sai_bi_dung_bat_bien_cua_no_bat(monkeypatch, mutate, caught_by):
    mutate(monkeypatch)
    broken, _, _ = run_sequences(seed=20261224, sequences=1500, stop_at=caught_by)
    assert caught_by in broken
