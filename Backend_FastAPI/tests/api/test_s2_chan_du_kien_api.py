# -*- coding: utf-8 -*-
"""Hồ sơ ĐANG GIỮ CHỖ ở một lần xét đã khoá: dữ kiện dùng để tính điểm (khu vực, diện ưu tiên và minh chứng, thông tư áp dụng, trường
THCS) không đổi được, không thì điểm trên hồ sơ lệch với điểm mà lần xét đã chốt.

Tám đường ghi, đo qua HTTP: bảy đường trả 409 kèm số lần xét, đường ghép tên trường THCS bỏ qua em ấy và đếm riêng. Mỗi ca có hai em cùng
trạng thái, chỉ khác chỗ đang giữ: em không giữ chỗ phải làm được y như trước."""
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio

import app.database as csdl
from app import models
from app.config import settings
from app.constants.admission_circular import TT76_2026
from app.database import AsyncSessionLocal
from app.models.thcs_school_name_mapping import ThcsSchoolNameMapping
from tests.api import test_council_decisions_api as qd
from tests.api.s2_giu_cho_tro_giup import dung_loi_giu_cho, giu_cho
from tests.api.test_council_decision_profile_gates_api import SACH, V2, _ban, ad, hs, tk  # noqa: F401 — fixture
from tests.fixtures.hoi_dong_seed import chen

pytestmark = pytest.mark.integration

DIEN = "04"
LY_DO = "GIA ly do du dai cho ca kiem nay"
PDF = b"%PDF-1.4\n%\xff\xff\xff\xff\n" + b"x" * 200


async def _anh(pid):
    """Mọi thứ của một hồ sơ mà tám đường này có thể đổi: cả dòng hồ sơ, giấy tờ, số dòng nhật ký ưu tiên."""
    return tuple(
        (
            await qd._q(
                "SELECT to_jsonb(p), (SELECT jsonb_agg(to_jsonb(d) ORDER BY d.id) FROM profile_document d WHERE d.profile_id = p.id), "
                "(SELECT count(*) FROM priority_audit_log n WHERE n.profile_id = p.id) FROM admission_profile p WHERE p.id = :p",
                p=pid,
            )
        )[0]
    )


@pytest_asyncio.fixture
async def hai_em(hs, ad, monkeypatch, tmp_path):  # noqa: F811
    """``(em đang giữ chỗ, em không giữ chỗ, lần xét)``: cùng "Đã nộp", cùng chọn diện 04. Tệp tải lên rơi vào thư mục tạm."""
    giu, tu_do = hs[SACH[0]][1], hs[SACH[2]][1]
    async with AsyncSessionLocal() as s, s.begin():
        s.add(
            models.PriorityObjectConfig(
                academic_year=2026, group_code="UT1", sub_code=DIEN, description="Diện giả", bonus_points=Decimal("1.00"),
                effective_from=date(2025, 1, 1), effective_to=None,
            )
        )
    await qd._sql(
        "UPDATE admission_profile SET status = 'submitted', priority_object_codes = CAST(:c AS jsonb) WHERE id = ANY(:p)",
        c='["%s"]' % DIEN, p=[giu, tu_do],
    )
    lx = await giu_cho(giu)
    with monkeypatch.context() as m:
        m.chdir(tmp_path)
        yield giu, tu_do, lx


#: nhãn: (cách gọi, đường, thân ngoài phiên bản). ``None`` = không gửi thân JSON.
DUONG = {
    "an_dinh_khu_vuc": ("POST", "/%d/override-priority-kv", {"kv_resolved": "KV1", "reason": LY_DO, "evidence_file_id": None}),
    "duyet_dien": (
        "PATCH", "/%d/priority-objects/" + DIEN + "/verify", {"document_id": None, "unknown_submitter_ack": True, "reason": LY_DO}
    ),
    "tu_choi_dien": ("PATCH", "/%d/priority-objects/" + DIEN + "/reject", {"reject_reason": LY_DO, "unknown_submitter_ack": True}),
    "bo_dien": ("DELETE", "/%d/priority-evidence/" + DIEN, {}),
    "doi_thong_tu": ("POST", "/%d/applicable-circular", {"circular": TT76_2026, "reason": LY_DO}),
    "tai_minh_chung": ("POST", "/%d/priority-evidence/" + DIEN + "/upload", None),
    "ghi_nhan_minh_chung_giay": ("POST", "/%d/priority-evidence/" + DIEN + "/paper-submitted", None),
}


async def _goi(client, h, nhan, pid):
    cach, duong, than = DUONG[nhan]
    them = {} if than is None else {"json": {**than, "version": (await _ban(pid))[1]}}
    if nhan == "tai_minh_chung":
        them = {"files": {"file": ("ut.pdf", PDF, "application/pdf")}}
    return await client.request(cach, V2 + duong % pid, headers=h, **them)


@pytest.mark.parametrize("nhan", list(DUONG))
async def test_duong_ghi_du_kien_bi_chan_khi_giu_cho_em_khac_nhu_cu(client, ad, hai_em, tmp_path, nhan):  # noqa: F811
    giu, tu_do, lx = hai_em
    truoc = await _anh(giu)
    dung_loi_giu_cho(await _goi(client, ad, nhan, giu), lx)
    assert await _anh(giu) == truoc, "bị chặn mà dữ liệu đã đổi"
    assert not list(tmp_path.rglob("*.*")), "bị chặn mà tệp đã ghi ra đĩa"
    truoc = await _anh(tu_do)
    r = await _goi(client, ad, nhan, tu_do)
    assert r.status_code in (200, 201) and await _anh(tu_do) != truoc, "em không giữ chỗ phải làm được như cũ: %s" % r.text


async def test_ghep_truong_thcs_bo_qua_em_giu_cho_va_dem_rieng(client, hs, ad, hai_em, monkeypatch):  # noqa: F811
    giu, tu_do, _lx = hai_em
    async with csdl.engine.begin() as c:
        truong = await chen(
            c, "vn_school", moet_school_code="GIA91", moet_province_code="99", name="THCS Giả", province="Tỉnh giả", level="THCS"
        )
    async with AsyncSessionLocal() as s, s.begin():
        s.add(ThcsSchoolNameMapping(normalized_name="giả chín mốt", school_id=truong, mapped_by_user_id=hs["_danh_muc"]["nguoi"]))
    await qd._sql(
        "UPDATE admission_profile SET academic_history = CAST(:h AS jsonb) WHERE id = ANY(:p)",
        h='[{"school_id": null, "school_name": "Trường THCS Giả Chín Mốt", "level": null, "year_from": 2018, "year_to": 2022, '
        '"graduation_type": "THCS"}]',
        p=[giu, tu_do],
    )
    monkeypatch.setattr(settings, "THCS_MAPPING_APPLY_ENABLED", True)
    truoc = await _anh(giu)
    ap = V2 + "/thcs-school-mapping/apply"
    thu = (await client.post(ap, json={}, headers=ad)).json()
    assert (thu["skipped_held_profiles"], thu["skipped_decision_profiles"], thu["profiles_to_change"]) == (1, 0, 1), thu
    r = await client.post(ap, json={"dry_run": False, "expected_rows_to_change": 1, "expected_profiles_to_change": 1}, headers=ad)
    assert r.status_code == 200 and r.json()["applied"] and r.json()["skipped_held_profiles"] == 1, r.text
    assert await _anh(giu) == truoc, "ghép tên trường đã chạm vào em đang giữ chỗ"
    assert (await _anh(tu_do))[0]["academic_history"][0]["school_id"] == truong
