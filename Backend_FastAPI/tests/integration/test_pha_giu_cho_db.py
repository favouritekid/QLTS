# -*- coding: utf-8 -*-
"""Bản phá của test_s2_giu_cho_db (KHÔNG vào main): bỏ hoặc đổi từng vế của "em đang giữ chỗ" ở CẢ ba đường đọc, đúng ca phải đỏ đúng lý do."""
import inspect

import pytest

from app.models.council_document import EFFECTIVE_ROW_CONDITION, HELD_SEAT_CONDITION, HELD_SEAT_FROM
from app.services import quota_occupancy_service as qos
from tests.integration import test_s2_giu_cho_db as T
from tests.integration.test_quota_occupancy_db import c  # noqa: F401

pytestmark = pytest.mark.integration

QD = (
    "AND NOT EXISTS (SELECT 1 FROM council_decision_row WHERE council_decision_row.profile_id = admission_review_row.profile_id AND (%s)) "
    % EFFECTIVE_ROW_CONDITION
)
RUT = "AND held_profile.status <> 'withdrawn'"
PHA = {
    "nguyen-ban": ("", "", None, {}),
    "bo-dong-trung": ("admission_review_row.outcome = 'admitted' AND ", "", "test_em_bi_loai_o_lan_da_khoa_khong_giu_cho", {}),
    "bo-quyet-dinh": (QD, "", "test_co_quyet_dinh_hieu_luc_thi_thoi_giu_huy_ghi_nhan_thi_giu_lai", {}),
    "moi-dong-quyet-dinh": (QD, QD.replace("(%s)" % EFFECTIVE_ROW_CONDITION, "true"), "test_co_quyet_dinh_hieu_luc_thi_thoi_giu_huy_ghi_nhan_thi_giu_lai", {}),
    "bo-rut": (RUT, "", "test_rut_han_moi_tra_cho", {"status": "withdrawn", "con_giu": False}),
    "cho-rut-cung-tra": (RUT, "AND held_profile.status NOT IN ('withdrawn','withdrawal_pending')", "test_rut_han_moi_tra_cho",
                         {"status": "withdrawal_pending", "con_giu": True}),
}


@pytest.mark.parametrize("ten", list(PHA))
async def test_pha_dieu_kien(c, monkeypatch, ten):  # noqa: F811
    cu, moi, ca, ts = PHA[ten]
    chu = HELD_SEAT_CONDITION
    if cu:
        assert chu.count(cu) == 1, (chu.count(cu), cu)
        chu = chu.replace(cu, moi)
    monkeypatch.setattr(qos, "HELD_SEAT_CONDITION", chu)
    monkeypatch.setattr(T, "THO", "SELECT min(admission_review_session.id) FROM %s WHERE admission_review_row.profile_id = p.id AND (%s)" % (HELD_SEAT_FROM, chu))
    if ca is None:
        for f in ("test_em_bi_loai_o_lan_da_khoa_khong_giu_cho", "test_co_quyet_dinh_hieu_luc_thi_thoi_giu_huy_ghi_nhan_thi_giu_lai"):
            await getattr(T, f)(c)
        return
    with pytest.raises(AssertionError) as loi:
        await getattr(T, ca)(c, **ts)
    print("PHA|%s|%s|%s" % (ten, ca, str(loi.value).splitlines()[0][:120]))


@pytest.mark.parametrize("duong", ["seat_held", "sessions_holding", "tho"])
async def test_pha_mot_duong_lech(c, monkeypatch, duong):  # noqa: F811
    """Chỉ MỘT đường đọc quên vế Quyết định ⇒ phép so ba đường phải đỏ."""
    lech = HELD_SEAT_CONDITION.replace(QD, "")
    assert lech != HELD_SEAT_CONDITION
    if duong == "tho":
        monkeypatch.setattr(T, "THO", "SELECT min(admission_review_session.id) FROM %s WHERE admission_review_row.profile_id = p.id AND (%s)" % (HELD_SEAT_FROM, lech))
    else:
        goc = qos._held_rows

        def held(*cot):
            ai = {f.function for f in inspect.stack()[1:4]}
            if duong not in ai:
                return goc(*cot)
            giu, qos.HELD_SEAT_CONDITION = qos.HELD_SEAT_CONDITION, lech
            try:
                return goc(*cot)
            finally:
                qos.HELD_SEAT_CONDITION = giu

        monkeypatch.setattr(qos, "_held_rows", held)
    with pytest.raises(AssertionError) as loi:
        await T.test_co_quyet_dinh_hieu_luc_thi_thoi_giu_huy_ghi_nhan_thi_giu_lai(c)
    print("PHA|lech-%s|%s" % (duong, str(loi.value).splitlines()[0][:120]))


async def test_pha_noi_nham_moi_luot_khoa(c, monkeypatch):  # noqa: F811
    """Nối theo lần xét thay vì theo lượt khoá đang dùng ⇒ dòng của lượt khoá cũ lại giữ chỗ."""
    from sqlalchemy import select, text

    from app import models

    def held(*cot):
        r, s, run = models.AdmissionReviewRow, models.AdmissionReviewSession, models.AdmissionReviewRun
        return (
            select(*cot).select_from(r).join(run, run.id == r.run_id).join(s, s.academic_year == 2026).where(text(HELD_SEAT_CONDITION))
        )

    monkeypatch.setattr(qos, "_held_rows", held)
    with pytest.raises(AssertionError) as loi:
        await T.test_khoa_lan_nua_sau_khi_mo_thi_chi_luot_khoa_dang_dung_moi_tinh(c)
    print("PHA|noi-nham|%s" % str(loi.value).splitlines()[0][:120])
