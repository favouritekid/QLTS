# tests/unit/test_kpi_resolver.py
"""
Thứ tự ưu tiên khi đọc chỉ tiêu và mục tiêu của một cán bộ. Không chạm cơ sở dữ liệu.
"""
from types import SimpleNamespace

import pytest

from app.services.kpi_catalog import METRIC_CATALOG, get_default
from app.services.kpi_resolver import Norms, OfficerYear, days_worked

pytestmark = pytest.mark.unit

CB, DV, DV_CU = 7, 1, 2
THANG = 7


def _thang(so: int, trong_so: float = 0.1, **ghi_de):
    """Một tháng của kế hoạch. Ô không ghi đè mang số 99 để lộ khi bị đọc nhầm."""
    o = {
        "consultations_daily": 99,
        "conversion_rate": 99,
        "win_rate": 99,
        "consultation_effectiveness": 99,
        **ghi_de,
    }
    return SimpleNamespace(
        month=THANG,
        weight=trong_so,
        enrollment_target=so,
        overridden_fields={ten: {"original": 1} for ten in ghi_de},
        **o,
    )


def _ke_hoach(nam: int, *thang, sla: float = 80, gio: float = 2):
    return SimpleNamespace(
        annual_enrollment_target=nam,
        months=list(thang),
        sla_target=sla,
        response_time_target=gio,
    )


def _dinh_muc(**hang) -> Norms:
    """``cb``, ``dv``, ``truong``: định mức tư vấn mỗi ngày ở từng phạm vi."""
    khoa = {"cb": (CB, DV), "dv": (None, DV), "truong": (None, None)}
    return Norms(
        {(*khoa[k], "consultations_daily", None): so for k, so in hang.items()}
    )


def _can_bo(*ke_hoach, don_vi=None, dinh_muc=None) -> OfficerYear:
    return OfficerYear(CB, DV, ke_hoach, don_vi, dinh_muc or Norms({}))


# ---------------------------------------------------------------- nhập học


def test_chua_giao_thi_trong_du_don_vi_co_ke_hoach():
    cb = _can_bo(
        don_vi=_ke_hoach(1200, _thang(100)),
        dinh_muc=Norms(
            {
                (None, DV, "enrollments_monthly", None): 30,
                (None, None, "enrollments_annual", None): 80,
            }
        ),
    )
    assert (cb.annual_enrollment, cb.month_enrollment(THANG)) == (None, None)
    assert cb.targets(THANG)["enrollments_monthly"] is None
    assert cb.targets(THANG)["enrollments_annual"] is None


def test_thang_khong_giao_thi_trong_thang_giao_0_em_thi_la_0():
    khong_giao = _can_bo(_ke_hoach(60, _thang(0, trong_so=0)))
    giao_0 = _can_bo(_ke_hoach(60, _thang(0)))
    assert khong_giao.month_enrollment(THANG) is None
    assert giao_0.month_enrollment(THANG) == 0


def test_hai_don_vi_trong_nam_thi_cong_lai():
    """Chuyển đơn vị giữa năm: tháng 7 đã trả ở đơn vị cũ, được giao ở đơn vị mới."""
    cu = _ke_hoach(20, _thang(0, trong_so=0))
    moi = _ke_hoach(30, _thang(6))
    for thu_tu in ((cu, moi), (moi, cu)):
        cb = _can_bo(*thu_tu)
        assert (cb.annual_enrollment, cb.month_enrollment(THANG)) == (50, 6)


def test_hai_don_vi_cung_giao_mot_thang_thi_cong_ca_hai():
    """Bản cũ cho giao ở đơn vị mới khi đơn vị cũ chưa trả: tháng phải khớp với năm."""
    cu, moi = _ke_hoach(20, _thang(20)), _ke_hoach(30, _thang(30))
    for thu_tu in ((cu, moi), (moi, cu)):
        cb = _can_bo(*thu_tu)
        assert cb.annual_enrollment == cb.month_enrollment(THANG) == 50


@pytest.mark.parametrize(
    "o_cu, o_moi, tong", [(2, 3, 5), (None, 3, 3), (0, None, 0), (None, None, None)]
)
def test_thuc_dat_cua_thang_cung_cong_qua_cac_ke_hoach(o_cu, o_moi, tong):
    """Chỉ tiêu tháng cộng cả hai đơn vị thì số đã đạt cũng vậy. Chưa điền thì trống."""
    cu, moi = _thang(0, trong_so=0), _thang(30)
    cu.actual_enrollments, moi.actual_enrollments = o_cu, o_moi
    for thu_tu in ((cu, moi), (moi, cu)):
        cb = _can_bo(*(_ke_hoach(30, thang) for thang in thu_tu))
        assert cb.month_actual(THANG, "actual_enrollments") == tong
    assert _can_bo().month_actual(THANG, "actual_enrollments") is None


@pytest.mark.parametrize(
    "dat_tay, thang_da_xong, ngay_cong",
    [
        ([], True, 20),
        ([None], True, 20),
        ([5], True, 5),
        ([0], True, 0),
        ([27], True, 27),
        ([27], False, 20),
        ([5, 10], True, 15),
        ([None, None], True, 20),
        ([5, None], True, 20),
        ([15, 15], True, 20),
        ([15, 15], False, 20),
        ([27, 10], True, 27),
    ],
)
def test_ngay_cong_cua_mot_nguoi_trong_thang(dat_tay, thang_da_xong, ngay_cong):
    """
    Lịch có 20 ngày. Mỗi phần tử là một kế hoạch đang giao tháng ấy, ``None`` là không
    đặt tay. Tháng đang chạy thì 20 là số ngày đã qua, không ai làm nhiều hơn thế được.
    """
    thang = [
        SimpleNamespace(
            working_days=99 if so is None else so,
            overridden_fields=None if so is None else {"working_days": True},
        )
        for so in dat_tay
    ]
    assert days_worked(thang, 20, month_is_over=thang_da_xong) == ngay_cong


# ---------------------------------------------------------------- mục tiêu khác


def test_thu_tu_uu_tien_tu_van_moi_ngay():
    """Gỡ dần từng lớp từ gần nhất: lớp kế tiếp phải lộ ra, đúng thứ tự."""
    cua_toi, cua_dv = {"consultations_daily": 25}, {"consultations_daily": 20}
    du = {"cb": 18, "dv": 16, "truong": 12}

    def muc_tieu(toi: dict, don_vi: dict, dinh_muc: dict):
        return _can_bo(
            _ke_hoach(60, _thang(6, **toi)),
            don_vi=_ke_hoach(1200, _thang(100, **don_vi)),
            dinh_muc=_dinh_muc(**dinh_muc),
        ).target("consultations_daily", THANG)

    assert muc_tieu(cua_toi, cua_dv, du) == 25
    assert muc_tieu({}, cua_dv, du) == 18
    assert muc_tieu({}, cua_dv, {"dv": 16, "truong": 12}) == 20
    assert muc_tieu({}, {}, {"dv": 16, "truong": 12}) == 16
    assert muc_tieu({}, {}, {"truong": 12}) == 12
    assert muc_tieu({}, {}, {}) == get_default("consultations_daily") == 10


@pytest.mark.parametrize(
    "ma",
    [m.code for m in METRIC_CATALOG.values() if m.target_source == "month"],
)
def test_so_uoc_tinh_cua_may_khong_ra_man_hinh(ma):
    cb = _can_bo(
        _ke_hoach(60, _thang(6)),
        don_vi=_ke_hoach(1200, _thang(100)),
    )
    assert cb.target(ma, THANG) == get_default(ma)


@pytest.mark.parametrize("ai", ["cán bộ", "đơn vị"])
def test_ghi_de_o_thang_khong_giao_thi_khong_tinh(ai):
    trong = _thang(0, trong_so=0, consultations_daily=25)
    co_giao = _thang(6)
    toi, don_vi = (trong, co_giao) if ai == "cán bộ" else (co_giao, trong)
    cb = _can_bo(_ke_hoach(60, toi), don_vi=_ke_hoach(1200, don_vi))
    assert cb.target("consultations_daily", THANG) == 10


def test_nguoi_dat_so_0_thi_la_0():
    assert (
        _can_bo(dinh_muc=_dinh_muc(cb=0, truong=12)).target(
            "consultations_daily", THANG
        )
        == 0
    )
    ghi_de_0 = _ke_hoach(60, _thang(6, consultations_daily=0))
    assert (
        _can_bo(ghi_de_0, dinh_muc=_dinh_muc(truong=12)).target(
            "consultations_daily", THANG
        )
        == 0
    )


def test_lien_he_dung_han_va_gio_phan_hoi_theo_ke_hoach_don_vi():
    """Bản chép trên kế hoạch cán bộ không được đọc: nó có thể đã cũ."""
    dinh_muc = Norms(
        {
            (None, DV, "sla_compliance_rate", None): 70,
            (None, None, "response_time_hours", None): 4,
        }
    )
    cua_toi = _ke_hoach(60, _thang(6), sla=55, gio=9)
    co_kh = _can_bo(cua_toi, don_vi=_ke_hoach(1200, sla=88, gio=3), dinh_muc=dinh_muc)
    khong_kh = _can_bo(cua_toi, dinh_muc=dinh_muc)
    trong = _can_bo(cua_toi)
    ma = ("sla_compliance_rate", "response_time_hours")
    assert [co_kh.target(m, THANG) for m in ma] == [88, 3]
    assert [khong_kh.target(m, THANG) for m in ma] == [70, 4]
    assert [trong.target(m, THANG) for m in ma] == [80, 2]


# ---------------------------------------------------------------- định mức


def test_dinh_muc_rieng_khong_theo_nguoi_sang_don_vi_khac():
    dinh_muc = Norms({(CB, DV_CU, "consultations_daily", None): 18})
    assert _can_bo(dinh_muc=dinh_muc).target("consultations_daily", THANG) == 10


def test_dinh_muc_dung_thang_thang_dinh_muc_ca_nam():
    dinh_muc = Norms(
        {
            (None, DV, "consultations_daily", None): 16,
            (None, DV, "consultations_daily", THANG): 22,
        }
    )
    cb = _can_bo(dinh_muc=dinh_muc)
    assert cb.target("consultations_daily", THANG) == 22
    assert cb.target("consultations_daily", THANG + 1) == 16


def test_moi_chi_so_deu_co_mat():
    muc_tieu = _can_bo().targets(THANG)
    assert set(muc_tieu) == set(METRIC_CATALOG)
    trong = {ma for ma, so in muc_tieu.items() if so is None}
    assert trong == {"enrollments_monthly", "enrollments_annual"}
