# tests/integration/test_gd2b_bo_dem_mot_cau_db.py
"""GĐ2-B đợt 2 — bộ đếm MỌI học vụ trong MỘT câu (``quota_occupancy_service.count_by_academic_infos``) sau Codex 22-11 lượt 2
B-P5: phần hồ sơ kiểu cũ (``pub_a2``) từng đặt điều kiện học vụ ở câu con lồng THÊM một cấp ⇒ không tương quan ⇒ tích Descartes
``FROM admission_path, offering_academic_info`` ⇒ một hồ sơ kiểu cũ ở X làm tăng cả Y.

* Mức SQL: biên dịch câu (không CSDL) — tên bảng ``offering_academic_info`` chỉ được đứng ở FROM của câu NGOÀI.
* Mức dữ liệu (số VIẾT TAY): hai học vụ X / Y; hồ sơ kiểu cũ chiếm chỗ CHỈ ở X; hồ sơ bộ máy NV có Quyết định hiệu lực ở X (phần B
  khác 0 — bộ gieo bổ sung a của Codex); hồ sơ "Đã nộp" có Quyết định hiệu lực ở Y. Đối chiếu từng học vụ với
  ``count_by_academic_info`` / ``count_by_offering_year``.
* Hợp đồng đầu ra (ca 93, thiết kế S2 + S3 §20): đúng năm cột có nhãn, đúng thứ tự, đọc ra đúng bốn khoá; danh sách rỗng ⇒ không chạy câu
  nào; học vụ không có ⇒ vắng khoá, học vụ đã xoá mềm vẫn đếm; "đã dùng" đếm EM nên có thể NHỎ hơn cách đếm công bố (vốn đếm nguyện vọng).
  Ca "đã dùng" theo từng tình huống (63, 76) ở ``test_gd2a_count_by_group_db.py``, ca có em đang giữ chỗ ở ``test_s2_bo_dem_giu_cho_db.py``,
  đều hỏi cả hai câu SQL.
"""
import re

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import quota_occupancy_service as qos
from tests.fixtures.hoi_dong_seed import ho_so, ma_gia
from tests.integration.test_quota_occupancy_db import _ghi_nhan, _hs, _x, c  # noqa: F401

pytestmark = pytest.mark.integration


def test_cau_dem_moi_hoc_vu_khong_co_tich_descartes_voi_hoc_vu_ngoai():
    sql = str(qos.academic_infos_count_statement([1, 2]).compile(dialect=postgresql.dialect()))
    # Tên bảng đứng trơn (không phải ``offering_academic_info.<cột>``) chỉ ở FROM của câu ngoài — câu con nào có nó trong FROM là
    # KHÔNG tương quan (tích Descartes).
    tron = re.findall(r"\boffering_academic_info\b(?!\.)", sql)
    assert len(tron) == 1, sql
    assert ", offering_academic_info" not in sql, sql


async def test_bo_dem_mot_cau_x_y_so_viet_tay_va_bang_ham_goc(c):
    await _hs(c, "approved", o="X", kieu_cu="X")  # H1: kiểu cũ, chiếm chỗ, đường xét X — CHỈ thuộc X
    h2 = await _hs(c, "approved", o="X", nv="X")  # H2: bộ máy NV, NV trúng X …
    await _ghi_nhan(c, [h2], "X")  # … có Quyết định hiệu lực ở X ⇒ chỉ ở phần B
    h3 = await _hs(c, "submitted", o="Y")  # H3: "Đã nộp" có Quyết định hiệu lực ở Y ⇒ phần B của Y
    await _ghi_nhan(c, [h3], "Y")
    x, y = c.info["X"], c.info["Y"]
    async with AsyncSession(bind=c) as db:
        mot_cau = await qos.count_by_academic_infos(db, academic_info_ids=[x["ai"], y["ai"]])
        for o in (x, y):
            cong_bo = await qos.count_by_academic_info(db, academic_info_id=o["ai"])
            phe_duyet = await qos.count_by_offering_year(db, offering_id=o["off"], academic_year=2026)
            assert (mot_cau[o["ai"]]["publish_count"], mot_cau[o["ai"]]["approved_count"]) == (cong_bo, phe_duyet)
    # X: công bố = A2 (H1) + B (H2) = 2; Phê duyệt cũ = A theo lead (H1) + B theo ngành (H2) = 2; vẫn là hai em ấy ⇒ đã dùng 2.
    assert mot_cau[x["ai"]] == {"publish_count": 2, "approved_count": 2, "used": 2, "held": 0}, mot_cau
    # Y: chỉ phần B của H3 — H1 KHÔNG được đếm vào Y.
    assert mot_cau[y["ai"]] == {"publish_count": 1, "approved_count": 1, "used": 1, "held": 0}, mot_cau


def test_93_cau_dem_tra_dung_nam_cot_co_nhan():
    """Hàm đọc lấy cột theo TÊN ⇒ đổi nhãn, thêm cột hay đổi thứ tự hai cột số phải làm ca này đỏ trước khi ai đọc nhầm số."""
    cot = list(qos.academic_infos_count_statement([1, 2]).selected_columns.keys())
    assert cot == ["academic_info_id", "publish_count", "approved_count", "used", "held"], "các cột của câu đếm: %s" % cot


async def test_93_danh_sach_rong_thi_khong_chay_cau_nao():
    """``db`` = None: chạy bất kỳ câu nào (kể cả câu ghi log) là lỗi ngay."""
    assert await qos.count_by_academic_infos(None, academic_info_ids=[]) == {}


async def test_93_hoc_vu_khong_co_thi_vang_khoa_hoc_vu_xoa_mem_van_dem(c):
    await _hs(c, "approved", o="X", kieu_cu="X")
    ai = c.info["X"]["ai"]
    await _x(c, "UPDATE offering_academic_info SET is_deleted = true WHERE id = :i", i=ai)
    async with AsyncSession(bind=c) as db:
        dem = await qos.count_by_academic_infos(db, academic_info_ids=[987654321, ai])
    assert dem == {ai: {"publish_count": 1, "approved_count": 1, "used": 1, "held": 0}}, dem


async def test_93_mot_em_hai_nguyen_vong_cung_trung_mot_nganh_thi_dung_mot_cho(c):
    """CSDL không cấm hai nguyện vọng của một em cùng ``admitted`` ở một ngành (hai tổ hợp môn). Cách đếm công bố đếm nguyện vọng ⇒ 2; đã
    dùng đếm em ⇒ 1. Đừng dựa vào "đã dùng" ≥ hai số kia."""
    x = c.info["X"]
    pid = await ho_so(
        c, c.info["d"], cccd=ma_gia(81999), status="admitted",
        nv=[(1, x["nganh"], x["lh"], "g1"), (2, x["nganh"], x["lh"], "g2")],
    )
    await _x(c, "UPDATE admission_profile_choice SET decision = 'admitted' WHERE admission_profile_id = :p", p=pid)
    async with AsyncSession(bind=c) as db:
        dem = await qos.count_by_academic_infos(db, academic_info_ids=[x["ai"]])
    assert dem == {x["ai"]: {"publish_count": 2, "approved_count": 0, "used": 1, "held": 0}}, dem
