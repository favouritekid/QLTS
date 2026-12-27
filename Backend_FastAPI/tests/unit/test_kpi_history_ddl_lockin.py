# -*- coding: utf-8 -*-
"""Sổ người phụ trách: bản ``create_all()`` và migration ``kpihist20261227`` không được trôi khỏi nhau (không CSDL).

Lược đồ THẬT so ở ``tests/integration/test_kpi_history_migration.py``.
"""
import importlib.util
import re
from pathlib import Path

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from app.core.constants import SYSTEM_CONSULTATION_METHOD
from app.models import kpi_history as m
from app.models import kpi_history_ddl as ddl
from app.models.council_document import APPSHEET_MARK_PREFIX

pytestmark = pytest.mark.unit

GOC = Path(__file__).resolve().parents[2]
TEP_MIGRATION = "alembic/versions/kpihist20261227_lead_officer_history.py"
BA_BANG = (m.LeadOfficerHistory, m.KpiHistoryControl, m.KpiHistoryGap)


def _mig():
    spec = importlib.util.spec_from_file_location("_kpihist_mig", GOC / TEP_MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _chuan_hoa(sql) -> str:
    return re.sub(r"\s+", " ", str(sql)).strip()


def test_ham_trigger_va_muc_luon_bat_khop_tung_ky_tu():
    """Từng KÝ TỰ, vì đối soát so thân hàm với ``pg_proc.prosrc`` và migration so bằng ``md5``."""
    assert ddl.STATEMENTS == _mig().STATEMENTS


def test_cau_dau_hieu_bo_ghi_mot_ban():
    assert ddl.TRIGGER_MARK_SQL == _mig().TRIGGER_MARK_SQL


def test_cau_tao_bang_cua_migration_la_cau_bien_dich_tu_model():
    that = [_chuan_hoa(CreateTable(b.__table__).compile(dialect=postgresql.dialect())) for b in BA_BANG]
    assert [_chuan_hoa(c) for c in _mig().CREATE_TABLES] == that


def test_cau_tao_chi_muc_cua_migration_la_cau_bien_dich_tu_model():
    that = [_chuan_hoa(CreateIndex(i).compile(dialect=postgresql.dialect())) for b in BA_BANG for i in b.__table__.indexes]
    assert [_chuan_hoa(c) for c in _mig().CREATE_INDEXES] == that


def test_chu_trigger_mong_doi_cua_doi_soat_bang_cua_migration():
    trong_mig = {(loai, ten): dn for loai, ten, dn in _mig().EXPECTED_OBJECTS}
    assert trong_mig[("trigger", ddl.TRIGGER_NAME)] == "A " + ddl.TRIGGER_DEFINITION
    assert _mig().NEW_TABLES == tuple(b.__tablename__ for b in BA_BANG)


def test_nguon_hop_le_khop_chu_check():
    assert tuple(re.findall(r"'(\w+)'", m.CHECK_HISTORY_SOURCE)) == m.HISTORY_SOURCES


def test_than_ham_mot_cau_ghi_khong_doc_bang_nao():
    """Bộ ghi đọc thêm bảng khác, nhất là hàng điều khiển, thì lưu một em phải chờ khoá của lượt kiểm hay đối soát."""
    assert ddl.FUNCTION_BODY.count("INSERT INTO") == 1
    assert not re.search(r"\b(SELECT|PERFORM|LOCK|UPDATE lead|DELETE|JOIN)\b", ddl.FUNCTION_BODY)
    # Chữ FROM duy nhất được phép là "IS NOT DISTINCT FROM".
    assert "FROM" not in ddl.FUNCTION_BODY.replace("IS NOT DISTINCT FROM", "")


def test_khong_co_ky_tu_lam_hong_ddl_hoac_text():
    # DDL() nội suy bằng toán tử % ; text() hiểu :tên là tham số.
    for cau in (*ddl.STATEMENTS, ddl.TRIGGER_MARK_SQL):
        assert "%" not in cau and "::" not in cau


def test_danh_sach_go_cua_ca_migration_cu_bang_phan_ha_cap():
    from tests.integration.test_gd2a_migration import GO_KPIHIST

    assert GO_KPIHIST == _mig().DROP_STATEMENTS


def test_noi_sau_s1_va_la_head_duy_nhat_hoac_tren_chuoi():
    from tests.unit.test_migration_go_sau_phu_du import _sau_moc

    mod = _mig()
    assert (mod.revision, mod.down_revision) == ("kpihist20261227", "s1list20261223")
    assert mod.revision in _sau_moc()


@pytest.mark.parametrize("ma", ["QLC40", "QLC41", "QLC42", "QLC43", "QLC44"])
def test_sqlstate_chi_dung_o_migration_nay(ma):
    gap = {
        p.relative_to(GOC).as_posix()
        for thu_muc in ("app", "alembic")
        for p in (GOC / thu_muc).rglob("*.py")
        if re.search(r"['\"]%s['\"]" % ma, p.read_text(encoding="utf-8"))
    }
    assert gap == {TEP_MIGRATION}


def test_ha_cap_khoa_hang_dieu_khien_truoc_lead():
    """Kiểm mỗi đêm khoá hàng điều khiển rồi mới đọc ``lead``; hạ cấp đi ngược thì hai bên khoá chéo."""
    sql = _mig()._downgrade_sql(drop_data=False)
    assert 0 < sql.index("'kpi_history_control')") < sql.index("'lead')")


def test_dau_lo_appsheet_cua_migration_khop_hang_cua_ung_dung():
    chu = re.search(r"c\.method = '([^']*)' AND c\.notes LIKE '([^']*)'", _mig().APPSHEET_LOT_SQL)
    assert chu.groups() == (SYSTEM_CONSULTATION_METHOD, APPSHEET_MARK_PREFIX + "%KHÔNG duyệt lại%")


def test_khong_khoa_ngoai_toi_nguoi_dung_va_don_vi():
    """Thêm khoá ngoại thì phải phân loại ở ``user_deletion_policy`` và làm lưu em chậm đi."""
    dich = {fk.target_fullname for b in BA_BANG for fk in b.__table__.foreign_keys}
    assert dich == {"lead.id"}
