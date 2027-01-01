# -*- coding: utf-8 -*-
"""S1 "lần xét theo danh sách" — khoá văn bản DDL + Casbin + sổ người dùng (không CSDL).

* Bản ``create_all()`` (``app/models/admission_review_member.py`` + ``admission_review_member_ddl.py`` + ba cột mới của
  ``admission_review.py``) và bản thật ở migration ``s1list20261223`` không được trôi khỏi nhau: từng câu hàm / trigger, tên + chữ
  CHECK, cột của UNIQUE / khoá ngoại / chỉ mục. Lược đồ THẬT so ở ``tests/integration/test_s1_migration.py``.
* ``GO_S1`` (danh sách gỡ mà mọi test migration cũ dùng) == ``DROP_STATEMENTS`` của migration.
* Chuỗi Alembic một đầu; SQLSTATE mới chỉ ở đúng tệp; khoá bảng đúng thứ tự; cờ hạ cấp mang nghĩa CHO PHÉP.
* Casbin: template == migration; mỗi dòng trỏ đúng một route XEM thật đi qua ``deps.require_review_viewer``; route ghi không có dòng.
* Chạy lại được: phép đếm "đã cài chưa" của migration phủ ĐÚNG mọi đối tượng mà nó tạo.

Mỗi ca kiểm MỘT bất biến.
"""
import importlib.util
import inspect
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint

from app.models import admission_review as review_model
from app.models import admission_review_member as m
from app.models import admission_review_member_ddl as ddl

pytestmark = pytest.mark.unit

GOC = Path(__file__).resolve().parents[2]
_MIGRATION = GOC / "alembic" / "versions" / "s1list20261223_review_session_list.py"
TEP_MIGRATION = "alembic/versions/s1list20261223_review_session_list.py"
TEP_DDL = "app/models/admission_review_member_ddl.py"
BANG = "admission_review_session_member"
#: Hai tệp của ``s2lock20261229`` mang bản MỚI của hàm danh sách (và bản cũ để trả lại lúc hạ cấp).
TEP_S2 = {"app/models/admission_review_lock_ddl.py", "alembic/versions/s2lock20261229_review_session_lock.py"}
#: Thứ ``s2lock20261229`` thêm vào chính bảng danh sách — gõ TAY, chữ của chúng khoá ở ``test_s2_khoa_ddl_lockin.py``. Mọc thêm thứ khác vẫn đỏ.
COT_S2 = ["removed_as_mistake"]
CHECK_S2 = {"ck_admission_review_session_member_mistake"}
#: Ba CHECK thêm vào bảng có sẵn — gõ TAY.
CHECK_LAN_XET = {
    "ck_admission_review_session_scope_kind",
    "ck_admission_review_session_old_decision_pair",
    "ck_admission_review_session_old_decision_scope",
}
P = "/api/admission-config/review-sessions"
#: Sáu route XEM mở cho Ban thư ký (hợp đồng API S1 §1, bổ sung 3 §2) — gõ TAY. Route tìm là POST CHỈ ĐỌC (chữ tìm không lên URL).
SAU_ROUTE_XEM = {
    (P, "GET"),
    (P + "/{session_id}", "GET"),
    (P + "/{session_id}/members", "GET"),
    (P + "/{session_id}/members/export", "GET"),
    (P + "/{session_id}/members/{member_id}", "GET"),
    (P + "/{session_id}/members/search", "POST"),
}


def _chuan_hoa(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def _mig():
    spec = importlib.util.spec_from_file_location("_s1_mig", _MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rang_buoc_model():
    """{tên: đối tượng} của bảng danh sách (trừ phần của S2) + ba CHECK mới của bảng lần xét."""
    t = m.AdmissionReviewSessionMember.__table__
    ra = {c.name: c for c in t.constraints if c.name and c.name not in CHECK_S2}
    ra.update({i.name: i for i in t.indexes})
    ra.update({c.name: c for c in review_model.AdmissionReviewSession.__table__.constraints if c.name in CHECK_LAN_XET})
    return ra


def _cau_tao(mig) -> str:
    """Mọi câu tạo cột / bảng / chỉ mục của migration, đọc từ HẰNG (chuỗi đã ghép), không từ chữ nguồn."""
    return _chuan_hoa(" ; ".join((*mig.ALTER_SESSION, *mig.CREATE_TABLES, *mig.CREATE_INDEXES)))


def _check_trong_migration(cau: str, ten: str) -> str:
    """Chữ trong ``CHECK (…)`` của ràng buộc ``ten`` (đếm ngoặc, không regex tham)."""
    dau = "CONSTRAINT %s CHECK (" % ten
    i = cau.index(dau) + len(dau)
    sau, j = 1, i
    while sau:
        if cau[j] == "(":
            sau += 1
        elif cau[j] == ")":
            sau -= 1
        j += 1
    return cau[i : j - 1]


# ── hàm + trigger ─────────────────────────────────────────────────────────────────────────────────────────────────────
def test_ham_va_trigger_create_all_khop_migration_tung_cau():
    assert [_chuan_hoa(c) for c in ddl.STATEMENTS] == [_chuan_hoa(c) for c in _mig().STATEMENTS]


def test_danh_sach_ham_ha_cap_khop_cau_create_function():
    tao = []
    for cau in ddl.STATEMENTS:
        r = re.search(r"CREATE OR REPLACE FUNCTION (\w+)\(([^)]*)\)", cau)
        if r:
            tao.append("%s(%s)" % (r.group(1), r.group(2).strip()))
    assert tuple(tao) == ddl.FUNCTION_SIGNATURES == _mig().FUNCTION_SIGNATURES


def test_trigger_danh_sach_canh_ca_them_sua_xoa():
    """Thiếu INSERT ⇒ ghi được vào lần xét toàn năm; thiếu UPDATE ⇒ sửa được dòng đã bỏ; thiếu DELETE ⇒ mất vết."""
    assert "BEFORE INSERT OR UPDATE OR DELETE ON %s FOR EACH ROW" % BANG in _chuan_hoa(ddl.SQL_TRIGGERS[0])


def test_trigger_chi_nhap_goi_dung_ham_kiem_chung_cua_gd2b():
    """ "Chỉ khi nháp" MỘT nguồn với điểm sàn và lựa chọn: gọi ``admission_review_assert_session_draft``, không tự viết phép kiểm."""
    s = _chuan_hoa(ddl.SQL_FN_MEMBER_GUARD)
    assert "PERFORM admission_review_assert_session_draft(NEW.session_id);" in s
    assert "'draft'" not in s


def test_trigger_pham_vi_la_trigger_rieng_khong_sua_bon_trigger_gd2b():
    from app.models import admission_review_ddl as cu

    assert "scope_kind" not in " ".join(cu.STATEMENTS)
    assert "BEFORE UPDATE ON admission_review_session FOR EACH ROW" in _chuan_hoa(ddl.SQL_TRIGGERS[1])


def test_trigger_pham_vi_luot_chan_luc_chen_va_coi_thieu_khoa_la_toan_nam():
    """Lượt của ảnh ứng dụng trước S1 không ghi ``scope_kind`` ⇒ phải tính là ``year``; coi thiếu khoá là "không rõ, cho qua" thì lượt toàn
    năm lọt vào lần xét ``list``."""
    assert "BEFORE INSERT ON admission_review_run FOR EACH ROW" in _chuan_hoa(ddl.SQL_TRIGGERS[2])
    assert "coalesce(NEW.inputs ->> 'scope_kind', 'year') <> v_scope" in _chuan_hoa(ddl.SQL_FN_RUN_SCOPE_GUARD)


def test_hai_trigger_hoi_dung_ten_dau_biet_pham_vi():
    """Tên tham số nằm trong chữ SQL (không nội suy được vì phải khớp migration) ⇒ khoá với hằng mà repository đặt. Thiếu tham số thì
    ``current_setting(…, true)`` trả NULL (hoặc chuỗi rỗng) ⇒ phải so ``IS DISTINCT FROM``, không so ``<>``."""
    hoi = "current_setting('%s', true) IS DISTINCT FROM '1'" % ddl.SCOPE_AWARE_SETTING
    assert [f.count(hoi) for f in (ddl.SQL_FN_SESSION_SCOPE_GUARD, ddl.SQL_FN_RUN_SCOPE_GUARD, ddl.SQL_FN_MEMBER_GUARD)] == [1, 1, 0]


def test_chi_hai_ham_ghi_cua_repository_dat_dau():
    """Dấu đặt ở nơi ghi, không ở dịch vụ: hàm ghi thứ ba mà quên thì lỗi ngay ở CSDL, còn đặt rộng (vd lúc mở kết nối) thì mọi câu SQL tay
    chạy qua ứng dụng đều qua được hàng rào."""
    from app.repositories import admission_review_repository as repo

    goi = "await mark_scope_aware(db)"
    assert all(goi in inspect.getsource(f) for f in (repo.update_session, repo.insert_run))
    dem = {}
    for p in (GOC / "app").rglob("*.py"):
        s = p.read_text(encoding="utf-8")
        n = s.count("mark_scope_aware(") + s.count("SCOPE_AWARE_SETTING") + s.count(ddl.SCOPE_AWARE_SETTING)
        if n:
            dem[p.relative_to(GOC).as_posix()] = s.count(goi)
    assert dem == {TEP_DDL: 0, "app/repositories/admission_review_repository.py": 2}


def test_khong_co_ky_tu_lam_hong_ddl_hoac_text():
    # DDL() nội suy bằng toán tử % ; text() hiểu :tên là tham số.
    for cau in (*ddl.STATEMENTS, *_mig().STATEMENTS):
        assert "%" not in cau and "::" not in cau


# ── SQLSTATE ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_sqlstate_trigger_khop_hang():
    assert ddl.SQLSTATE_REVIEW_MEMBER_GUARD == "QLC30"
    assert ddl.SQL_FN_MEMBER_GUARD.count("ERRCODE = 'QLC30'") == 5
    assert ddl.SQL_FN_SESSION_SCOPE_GUARD.count("ERRCODE = 'QLC30'") == 2
    assert ddl.SQL_FN_RUN_SCOPE_GUARD.count("ERRCODE = 'QLC30'") == 2
    mig = _mig()
    assert (mig.SQLSTATE_CASBIN_COUNT, mig.SQLSTATE_DOWNGRADE_DATA_PRESENT, mig.SQLSTATE_HALF_INSTALLED) == (
        "QLC31", "QLC32", "QLC33",
    )
    assert (mig.SQLSTATE_BASE_MISSING, mig.SQLSTATE_INSTALL_MISMATCH) == ("QLC34", "QLC35")


@pytest.mark.parametrize(
    "ma, duoc_phep",
    [("QLC30", {TEP_DDL, TEP_MIGRATION, *TEP_S2}), *((ma, {TEP_MIGRATION}) for ma in ("QLC31", "QLC32", "QLC33", "QLC34", "QLC35"))],
)
def test_sqlstate_moi_chi_dung_o_tep_s1(ma, duoc_phep):
    gap = set()
    for thu_muc in ("app", "alembic"):
        for p in (GOC / thu_muc).rglob("*.py"):
            if re.search(r"['\"]%s['\"]" % ma, p.read_text(encoding="utf-8")):
                gap.add(p.relative_to(GOC).as_posix())
    assert gap == duoc_phep


# ── bảng + cột ────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_cot_bang_danh_sach_model_bang_migration():
    cot = [c.name for c in m.AdmissionReviewSessionMember.__table__.columns]
    trong_mig = re.findall(r"^\t(\w+) [A-Z]", _mig().CREATE_TABLES[0], re.M)
    assert [c for c in trong_mig if c not in ("PRIMARY", "CONSTRAINT")] + COT_S2 == cot


def test_ba_cot_moi_cua_lan_xet_model_bang_migration():
    """Cột thêm bằng ``ALTER TABLE`` ⇒ đứng CUỐI bảng ở cả hai bản; ``scope_kind`` mặc định ``year`` ở CSDL (lần xét cũ thành toàn năm)."""
    them = re.findall(r"ADD COLUMN (\w+)", " ".join(_mig().ALTER_SESSION))
    cot = list(review_model.AdmissionReviewSession.__table__.columns)[:-6]  # sáu cột cuối: ``s2lock20261229`` thêm sau
    assert them == ["scope_kind", "old_decision_number", "old_decision_date"] == [c.name for c in cot[-3:]]
    assert not cot[-3].nullable and str(cot[-3].server_default.arg) == "'year'"
    assert "ADD COLUMN scope_kind VARCHAR(10) DEFAULT 'year' NOT NULL" in _mig().ALTER_SESSION[0]


def test_ten_rang_buoc_va_chi_muc_model_bang_migration():
    cau = _cau_tao(_mig())
    trong_mig = set(re.findall(r"CONSTRAINT ((?:ck|uq|fk)_\w+)", cau)) | set(re.findall(r"CREATE (?:UNIQUE )?INDEX (\w+) ON", cau))
    assert trong_mig == set(_rang_buoc_model())


def test_chu_check_model_bang_migration():
    cau = _cau_tao(_mig())
    checks = {ten: c for ten, c in _rang_buoc_model().items() if isinstance(c, CheckConstraint)}
    assert set(checks) == CHECK_LAN_XET | {"ck_admission_review_session_member_removed"}
    for ten, c in checks.items():
        assert _check_trong_migration(cau, ten) == _chuan_hoa(str(c.sqltext)), ten


def test_khoa_ngoai_va_chi_muc_model_bang_migration():
    """Cột của mỗi khoá ngoại (kèm bảng đích + ``ON DELETE``) và mỗi chỉ mục — model == migration."""
    cau = _cau_tao(_mig())
    for ten, c in _rang_buoc_model().items():
        assert not isinstance(c, UniqueConstraint), ten  # "tối đa một dòng đang có" là chỉ mục một phần, không phải UNIQUE cả bảng
        if isinstance(c, ForeignKeyConstraint):
            cot = ", ".join(c.column_keys)
            dich = c.elements[0].target_fullname.split(".")[0]
            dich_sql = '"user"' if dich == "user" else dich
            cot_dich = ", ".join(e.target_fullname.split(".")[1] for e in c.elements)
            mau = r"CONSTRAINT %s FOREIGN KEY\(%s\) REFERENCES %s \(%s\) ON DELETE %s" % (
                ten, re.escape(cot), re.escape(dich_sql), re.escape(cot_dich), c.ondelete,
            )
            assert re.search(mau, cau), ten
        elif isinstance(c, Index):
            cot = ", ".join(col.name for col in c.columns)
            dau = "CREATE UNIQUE INDEX" if c.unique else "CREATE INDEX"
            assert re.search(r"%s %s ON %s \(%s\)" % (dau, ten, BANG, re.escape(cot)), cau), ten


def test_mot_em_toi_da_mot_dong_dang_co():
    idx = _rang_buoc_model()["uq_admission_review_session_member_active"]
    where = str(idx.dialect_options["postgresql"]["where"])
    assert idx.unique and [c.name for c in idx.columns] == ["session_id", "profile_id"]
    assert where == m.ACTIVE_MEMBER_WHERE == "removed_at IS NULL"
    assert "ON %s (session_id, profile_id) WHERE %s" % (BANG, where) in _cau_tao(_mig())


def test_ho_so_co_khoa_ngoai_restrict():
    """Khác dòng kết quả của GĐ2-B: hồ sơ có tên trong danh sách thì không xoá cứng được (mất hồ sơ là mất một em mà không ai hay)."""
    fk = {tuple(c.column_keys): c.ondelete for c in m.AdmissionReviewSessionMember.__table__.foreign_key_constraints}
    assert fk[("profile_id",)] == "RESTRICT"
    assert set(fk.values()) == {"RESTRICT"}


def test_cot_khoa_ngoai_ghep_khong_cho_null():
    """``MATCH SIMPLE`` bỏ qua khoá ngoại ghép khi có cột NULL ⇒ (lần xét, năm) phải NOT NULL."""
    t = m.AdmissionReviewSessionMember.__table__
    assert not t.c.session_id.nullable and not t.c.academic_year.nullable


def test_so_nguoi_dung_co_hai_cot_moi_la_block_actor():
    from app.services.user_deletion_policy import USER_REFERENCES, UserRefGroup

    hang = {(r.table, r.column): r.group for r in USER_REFERENCES if r.table == BANG}
    assert hang == {
        (BANG, "added_by_user_id"): UserRefGroup.BLOCK_ACTOR,
        (BANG, "removed_by_user_id"): UserRefGroup.BLOCK_ACTOR,
    }


# ── chuỗi Alembic, khoá bảng, hạ cấp ──────────────────────────────────────────────────────────────────────────────────
def test_migration_noi_sau_n13():
    mod = _mig()
    assert (mod.revision, mod.down_revision) == ("s1list20261223", "n13pkidx20261204")


def test_mot_head_alembic_va_s1_tren_chuoi_toi_head():
    revs, downs = set(), set()
    for p in (GOC / "alembic" / "versions").glob("*.py"):
        s = p.read_text(encoding="utf-8")
        r = re.search(r"^revision\s*(?::[^=]+)?=\s*['\"]([^'\"]+)['\"]", s, re.M)
        if not r:
            continue
        revs.add(r.group(1))
        d = re.search(r"^down_revision\s*(?::[^=]+)?=\s*(\([^)]*\)|[^\n]+)", s, re.M | re.S)
        if d:
            downs.update(re.findall(r"['\"]([^'\"]+)['\"]", d.group(1)))
    heads = revs - downs
    assert len(heads) == 1, heads
    assert "s1list20261223" in revs and ("s1list20261223" in heads or "s1list20261223" in downs)


def test_go_s1_bang_drop_statements_cua_migration():
    """Danh sách gỡ mà mọi test migration cũ dùng để dựng "trước S1" (``GO_S1``) là ĐÚNG phần hạ cấp của migration."""
    from tests.integration.test_gd2a_migration import GO_S1

    assert GO_S1 == _mig().DROP_STATEMENTS


def test_khong_cau_sql_nao_cua_migration_co_dau_gach_nguoc():
    """``_literal`` chỉ nhân đôi dấu nháy ⇒ chữ có dấu gạch ngược sẽ đổi nghĩa khi ``standard_conforming_strings`` tắt."""
    mod = _mig()
    assert [t for t in (mod._upgrade_sql(), mod._downgrade_sql()) if chr(92) in t] == []


def _ten_bang_tran(sql: str) -> set:
    """Tên bảng viết TRẦN sau các từ khoá trỏ tới bảng có sẵn trong câu SQL của migration."""
    tu = r"(?:ALTER TABLE|INSERT INTO|DELETE FROM|REFERENCES|(?:INSERT|UPDATE|DELETE) ON|DROP TRIGGER \w+ ON|FROM|JOIN)"
    return set(re.findall(tu + r'\s+"?((?:admission_|casbin_|user)\w*)"?', sql))


def _cau_khoa(sql: str) -> list:
    """``(bảng, mức)`` của các câu khoá bảng CÓ SẴN, chỉ nhận câu viết đủ tên lược đồ đã ghim: tên trần thì khoá nhầm bảng tạm được."""
    mau = r"EXECUTE format\('LOCK TABLE %I\.%I IN ([A-Z ]+) MODE', current_schema\(\), '(\w+)'\)"
    return [(bang, muc) for muc, bang in re.findall(mau, _chuan_hoa(sql))]


@pytest.mark.parametrize("ham", ["_upgrade_sql", "_downgrade_sql"])
def test_moi_bang_co_san_goi_bang_ten_tran_deu_duoc_doi_co_that_va_khoa(ham):
    """Codex lần 6 Y3, lần 7 Z3: tên trần của một bảng không có ở lược đồ đã ghim thì rơi xuống bảng TẠM trùng tên ⇒ bảng nào migration
    nhắc tới cũng phải vừa nằm trong danh sách kiểm, vừa bị khoá (không khoá thì phiên khác dời đi được sau lần kiểm cuối). Bảng mới của S1
    do chính migration tạo, hoặc đã so định nghĩa trước khi gỡ."""
    mod = _mig()
    sql = getattr(mod, ham)()
    ten = _ten_bang_tran(sql) - {BANG}
    assert "casbin_rule" in ten and ten <= {b for b, _ in _cau_khoa(sql)} == set(mod.BASE_TABLES)


@pytest.mark.parametrize("ham", ["_upgrade_sql", "_downgrade_sql"])
def test_doi_du_bang_nen_truoc_khoa_sau_khoa_va_truoc_khi_xong(ham):
    """Trước khoá để câu lỗi nêu được tên bảng thiếu; sau khoá vì chỉ khi ấy bảng mới không thể bị đổi tên hay dời lược đồ nữa; sau câu quyền
    cuối cùng vì bảng trùng tên vẫn dựng được ở ``pg_catalog`` lúc khối đang chạy. Lần cuối phải hỏi khi đường tìm còn ghim."""
    sql = getattr(_mig(), ham)()
    truoc, sau, cuoi = [i.start() for i in re.finditer("ERRCODE = 'QLC34'", sql)]
    khoa = [i.start() for i in re.finditer("EXECUTE format[(]'LOCK TABLE", sql)]
    quyen = max(i.start() for i in re.finditer("(?:INSERT INTO|DELETE FROM|FROM) casbin_rule", sql))
    assert len(khoa) == 5 and truoc < khoa[0] and khoa[-1] < sau < sql.index("WITH expected")
    assert quyen < cuoi < sql.index("set_config('search_path', v_search_path, true)")


@pytest.mark.parametrize("ham", ["_upgrade_sql", "_downgrade_sql"])
def test_moi_lan_doi_bang_nen_deu_hoi_ten_tran_ra_dung_bang_ay(ham):
    sql = _chuan_hoa(getattr(_mig(), ham)())
    assert sql.count("AND r.oid = to_regclass(quote_ident(b.name))") == sql.count("ERRCODE = 'QLC34'") == 3


def test_ham_cua_s1_chi_tra_o_luoc_do_da_ghim():
    mod = _mig()
    du_ten = ["to_regprocedure(quote_ident(current_schema()) || '.%s')" % h for h in mod.FUNCTION_SIGNATURES]
    assert [h for h in du_ten if h not in mod.ACTUAL_OBJECTS] == [] and mod.ACTUAL_OBJECTS.count("to_regprocedure(") == len(du_ten)


def test_go_xong_dem_lai_trong_cung_cau():
    """Hậu điều kiện của hạ cấp, cùng lẽ với lần cài: mọi câu gỡ chạy xong chưa chứng minh phần S1 thật đã đi."""
    sql = _chuan_hoa(_mig()._downgrade_sql())
    sau_go = sql[sql.index("DROP COLUMN scope_kind") : sql.index("ERRCODE = 'QLC35'")]
    assert "INTO n_present, v_diff, v_present" in sau_go and "IF n_present <> 0 THEN" in sau_go


@pytest.mark.parametrize("chieu, cau", [("Nâng cấp", "Lệch lúc kiểm, trước khi hoàn tác: table x."), ("Hạ cấp", "Còn lại lúc kiểm, trước khi hoàn tác: table x.")])
def test_loi_huy_sau_khi_doi_noi_ro_da_hoan_tac_va_ke_ten(chieu, cau):
    """Codex lần 9 U3, lần 10 W3, lần 11 Y3: câu lỗi chỉ nói điều khối biết chắc. "Không để lại gì" bị hiểu là phần S1 đã được gỡ; "lược đồ
    y như trước" sai khi phiên khác vừa đổi thứ khác; "toàn bộ thay đổi" sai vì số đã lấy bằng ``nextval`` không trả lại khi rollback."""
    loi = SimpleNamespace(orig=SimpleNamespace(sqlstate="QLC35", detail="table x"))
    chu = str(_mig()._known_error(loi, chieu))
    assert "Giao dịch của khối DO đã bị rollback" in chu and chu.endswith(cau)
    assert not [c for c in ("không để lại gì", "như trước", "toàn bộ") if c in chu]


def test_cai_xong_so_lai_dinh_nghia_trong_cung_cau():
    sql = _chuan_hoa(_mig()._upgrade_sql())
    cai = sql[sql.index("IF n_present = 0 THEN") : sql.index("ERRCODE = 'QLC35'")]
    tao, so = cai.split("WITH expected", 1)
    # Ba trigger đều được tạo TRƯỚC câu so (câu so cũng mang chữ ``CREATE TRIGGER`` — là định nghĩa mong đợi).
    assert tao.count("CREATE TRIGGER trg_") == 3 and "INTO n_present, v_diff" in so and "IF v_diff IS NOT NULL THEN" in so


@pytest.mark.parametrize("ham", ["_upgrade_sql", "_downgrade_sql"])
def test_khoa_bang_theo_thu_tu_co_dinh_sau_lock_timeout(ham):
    """``"user"`` → lần xét → lượt → hồ sơ → quyền: cùng chiều với đường ghi của ứng dụng; bảng bị ``ALTER`` khoá ngay ở ACCESS EXCLUSIVE."""
    sql = _chuan_hoa(getattr(_mig(), ham)())
    assert _cau_khoa(sql) == [
        ("user", "SHARE ROW EXCLUSIVE"),
        ("admission_review_session", "ACCESS EXCLUSIVE"),
        ("admission_review_run", "SHARE ROW EXCLUSIVE"),
        ("admission_profile", "SHARE ROW EXCLUSIVE"),
        ("casbin_rule", "ROW EXCLUSIVE"),
    ]
    assert sql.index("set_config('lock_timeout', '10s', true)") < sql.index("LOCK TABLE")


def test_nang_cap_la_mot_cau_do():
    """``env.py`` chạy AUTOCOMMIT ⇒ chỉ một câu ``DO`` mới là một giao dịch."""
    sql = _mig()._upgrade_sql()
    assert sql.count("DO $s1_list$") == 1 and sql.strip().endswith("$s1_list$")
    assert sql.index("LOCK TABLE") < sql.index("ALTER TABLE") < sql.index("CREATE TABLE") < sql.index("INSERT INTO casbin_rule")


def test_bang_dinh_nghia_phu_dung_moi_doi_tuong_migration_tao():
    """Quên một đối tượng trong bảng định nghĩa ⇒ bản cài thiếu đúng thứ ấy vẫn được coi là "đủ" và bỏ qua. Chữ của từng định nghĩa thì ca
    chạy lại trên PostgreSQL thật khoá (``test_chay_lai_nang_cap_khi_da_cai_ma_chua_ghi_phien_ban``: khác một chữ là dừng)."""
    mig = _mig()
    ds, lx = "admission_review_session_member", "admission_review_session"
    alter, (tao,), cm = " ".join(mig.ALTER_SESSION), mig.CREATE_TABLES, " ".join(mig.CREATE_INDEXES)
    cot_moi = re.findall(r"^\t(\w+) (?:SERIAL|INTEGER|TIMESTAMP|TEXT)", tao, re.M)
    assert len(cot_moi) == tao.count("\n") - 7  # 9 cột = số dòng của câu CREATE trừ khoá chính, năm ràng buộc và dấu đóng
    assert tao.count(" SERIAL ") == 1  # mỗi cột SERIAL là một dãy số
    can = {("table", ds), ("sequence", ds + "_id_seq"), ("constraint", ds + "_pkey"), ("index", ds + "_pkey")}
    can |= {("column", "%s.%s" % (lx, c)) for c in re.findall(r"ADD COLUMN (\w+)", alter)}
    can |= {("column", "%s.%s" % (ds, c)) for c in cot_moi}
    can |= {("constraint", c) for c in re.findall(r"(?:ADD )?CONSTRAINT (\w+)", alter + tao)}
    can |= {("index", c) for c in re.findall(r"CREATE (?:UNIQUE )?INDEX (\w+)", cm)}
    can |= {("function", c) for c in mig.FUNCTION_SIGNATURES}
    can |= {("trigger", c) for c in re.findall(r"CREATE TRIGGER (\w+)", " ".join(mig.STATEMENTS))}
    co = [(loai, ten) for loai, ten, _ in mig.EXPECTED_OBJECTS]
    assert set(co) == can and len(co) == len(can) == mig.INSTALLED_TOTAL == 35


def test_nang_cap_chi_cai_khi_chua_co_gi_va_van_bu_casbin():
    sql = _chuan_hoa(_mig()._upgrade_sql())
    trong = sql[sql.index("IF n_present = 0 THEN") : sql.index("ELSIF v_diff IS NOT NULL THEN")]
    assert "ALTER TABLE" in trong and "CREATE TRIGGER" in trong and "casbin_rule" not in trong
    assert sql.index("ERRCODE = 'QLC33'") < sql.index("INSERT INTO casbin_rule")


def test_ha_cap_dem_du_lieu_duoi_khoa_truoc_khi_go():
    sql = _chuan_hoa(_mig()._downgrade_sql())
    dem = sql.index("SELECT count(*) INTO n_sessions FROM admission_review_session WHERE scope_kind <> 'year'")
    assert sql.index("LOCK TABLE %s IN ACCESS EXCLUSIVE MODE" % BANG) < dem < sql.index("DROP TRIGGER")
    assert "SELECT count(*) INTO n_members FROM %s" % BANG in sql


def test_co_ha_cap_mang_nghia_cho_phep_dung_chu_1():
    mod = _mig()
    assert mod.DOWNGRADE_FLAG == "S1_LIST_DOWNGRADE_DROP_DATA_ENABLED"
    assert 'os.environ.get(DOWNGRADE_FLAG) == "1"' in inspect.getsource(mod.downgrade)
    ha = mod._downgrade_sql()
    assert "current_setting('s1_list.allow_drop_data', true) IS DISTINCT FROM '1'" in ha and "ERRCODE = 'QLC32'" in ha


# ── Casbin ────────────────────────────────────────────────────────────────────────────────────────────────────────────
def test_casbin_template_bang_migration_chi_can_bo_allow():
    """Template (seed dev / test) sinh ĐÚNG các dòng migration chép cứng (seed production): chỉ ``role:officer`` allow, sáu route xem."""
    from app.casbin_config import policy_templates as pt

    doi_tuong = set(pt.S1_REVIEW_VIEWER_OBJECTS)
    assert doi_tuong == SAU_ROUTE_XEM
    tu_template = {
        (r["subject"], r["object"], r["action"], r["eft"])
        for tid in pt.POLICY_TEMPLATES
        for r in pt.apply_template(tid, f"role:{tid}")
        if (r["object"], r["action"]) in doi_tuong
    }
    assert tu_template == set(_mig().CASBIN_POLICIES) == {("role:officer", o, a, "allow") for o, a in SAU_ROUTE_XEM}


def test_casbin_cau_chen_cau_dem_khop_danh_sach_dong():
    mig = _mig()
    chen = [re.search(r"SELECT 'p', '([^']+)', '([^']+)', '([^']+)', '([^']+)', '([^']+)', now\(\)", c) for c in mig.CASBIN_INSERTS]
    assert [r.groups()[:4] for r in chen] == list(mig.CASBIN_POLICIES)
    assert {r.group(5) for r in chen} == {mig.CASBIN_TEMPLATE_ID}
    assert re.findall(r"\('(/api/[^']+)', '([A-Z]+)'\)", mig.CASBIN_CHECK[0]) == [p[1:3] for p in mig.CASBIN_POLICIES]
    assert "n_casbin <> %d" % len(mig.CASBIN_POLICIES) in mig.CASBIN_CHECK[1]
    assert "template_id = '%s'" % mig.CASBIN_TEMPLATE_ID in mig.CASBIN_DELETE[0]


def test_casbin_tro_dung_route_that_va_route_di_qua_cong_xem():
    """Mỗi dòng khớp ĐÚNG một route thật; route ấy khai ``deps.require_review_viewer`` (lớp quyền thật — 404 cho người chưa gán)."""
    from fastapi.routing import APIRoute

    from app.core import deps
    from app.main import fastapi_app

    def _goi(dep):
        yield dep.call
        for con in dep.dependencies:
            yield from _goi(con)

    that = {(r.path, m): r for r in fastapi_app.routes if isinstance(r, APIRoute) for m in r.methods}
    for k in sorted(SAU_ROUTE_XEM):
        assert deps.require_review_viewer in set(_goi(that[k].dependant)), k


def test_casbin_khong_mo_route_ghi_va_route_luot_chay_cho_vai_khac_admin():
    """Route ghi, route lượt chạy (E7–E9) và E10: không vai nào ngoài Admin có dòng allow — kiểm trên MỌI template. Phần Ban thư ký được ghi
    đi bằng đúng hai danh sách riêng: lựa chọn từng em, và (từ S2) lập danh sách đề xuất."""
    from app.casbin_config import policy_templates as pt

    mo = {
        (r["object"], r["action"])
        for tid in pt.POLICY_TEMPLATES
        if tid != "admin"
        for r in pt.apply_template(tid, f"role:{tid}")
        if r["eft"] == "allow" and r["object"].startswith(P)
    }
    assert mo == set(pt.S1_REVIEW_VIEWER_OBJECTS) | set(pt.GD2C_S2_SECRETARY_OBJECTS) | {
        o for o in pt.GD2C_REVIEW_SECRETARY_OBJECTS if o[0].startswith(P)
    }
    assert {o for o, a in mo if "/selections" not in o and a != "GET"} == {
        P + "/{session_id}/members/search",  # POST chỉ đọc
        P + "/{session_id}/proposals",
    }
    assert not any("/runs" in o or "/floor" in o or "/old-decision" in o for o, _ in mo)
