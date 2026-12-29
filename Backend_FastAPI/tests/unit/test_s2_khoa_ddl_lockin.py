# -*- coding: utf-8 -*-
"""S2 "Ban thư ký quyết, Admin điều chỉnh, rồi khoá" — khoá văn bản DDL, danh mục giá trị, quyền và sổ người dùng (không CSDL).

* Bảng gõ TAY dưới đây (cột, chữ CHECK, UNIQUE, khoá ngoại, chỉ mục, hàm, trigger) là chữ của thiết kế. Nó phải bằng bản ``create_all()``
  (``app/models/admission_review*.py`` + ``admission_review_lock_ddl.py``) và bằng migration ``s2lock20261229``, mỗi thứ có mặt ĐÚNG một
  lần. Lược đồ THẬT so ở ``tests/integration/test_s2_khoa_migration.py``.
* Hai hàm có từ trước bị thay chữ: chữ mới phải chạy SAU chữ cũ ở ``create_all()``, và hạ cấp trả lại đúng chữ cũ.
* Loại lựa chọn, câu hỏi, trạng thái, loại lượt: hằng của ứng dụng bằng tập của CHECK.

Mỗi ca kiểm MỘT bất biến.
"""
import re
import warnings
from pathlib import Path

import pytest
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import sort_tables_and_constraints

from app.models import admission_review as review_model
from app.models import admission_review_lock_ddl as ddl
from app.models import admission_review_member as member_model
from app.models import admission_review_member_ddl as member_ddl
from app.models import admission_review_selection as sel_model
from app.models import admission_review_selection_ddl as sel_ddl
from app.models import admission_review_session_cap as cap_model
from app.models.base import Base

pytestmark = pytest.mark.unit

GOC = Path(__file__).resolve().parents[2]
TEP_DDL = "app/models/admission_review_lock_ddl.py"
P = "/api/admission-config/review-sessions"

LAN_XET = "admission_review_session"
LUOT = "admission_review_run"
DONG = "admission_review_row"
DANH_SACH = "admission_review_session_member"
LUA_CHON = "admission_review_selection"
SO_TREN_GIAY = "admission_review_session_cap"
SAU_BANG = (LAN_XET, LUOT, DONG, DANH_SACH, LUA_CHON, SO_TREN_GIAY)

GIO = "TIMESTAMP WITH TIME ZONE"
#: Cột mới, ĐÚNG thứ tự: (tên, kiểu, cho trống, mặc định ở CSDL). Bảng số trên giấy là bảng mới nên đủ mọi cột của nó.
COT_MOI = {
    LAN_XET: (
        ("lock_run_id", "INTEGER", True, None),
        ("locked_by_user_id", "INTEGER", True, None),
        ("locked_at", GIO, True, None),
        ("unlocked_by_user_id", "INTEGER", True, None),
        ("unlocked_at", GIO, True, None),
        ("unlock_reason", "TEXT", True, None),
    ),
    LUOT: (("based_on_run_id", "INTEGER", True, None), ("selection_cutoff_id", "INTEGER", True, None)),
    DONG: (
        ("seat_ties", "JSONB", False, "'{}'"),
        ("outcome", "VARCHAR(20)", True, None),
        ("decision_source", "VARCHAR(20)", True, None),
        ("selection_ids", "INTEGER[]", True, None),
        ("final_choice_id", "INTEGER", True, None),
        ("final_offering_academic_info_id", "INTEGER", True, None),
        ("final_offering_id", "INTEGER", True, None),
        ("final_admission_path_id", "INTEGER", True, None),
        ("final_review_total", "NUMERIC(5, 2)", True, None),
    ),
    DANH_SACH: (("removed_as_mistake", "BOOLEAN", False, "false"),),
    SO_TREN_GIAY: (
        ("id", "INTEGER", False, None),
        ("session_id", "INTEGER", False, None),
        ("offering_academic_info_id", "INTEGER", True, None),
        ("major_label", "VARCHAR(255)", True, None),
        ("max_admissions", "INTEGER", False, None),
        ("updated_by_user_id", "INTEGER", False, None),
        ("updated_at", GIO, False, "now()"),
    ),
}
#: Bốn CHECK có từ trước, S2 thay chữ (cùng tên).
CHECK_THAY_CHU = (
    "ck_admission_review_session_status",
    "ck_admission_review_run_kind",
    "ck_admission_review_selection_kind",
    "ck_admission_review_selection_note_required",
)
#: Mọi CHECK mang chữ của S2: tên → (bảng, chữ).
CHU_CHECK = {
    "ck_admission_review_session_status": (LAN_XET, "status = 'draft' OR status = 'locked' OR status = 'cancelled'"),
    "ck_admission_review_session_locked": (
        LAN_XET,
        "(status = 'locked' AND lock_run_id IS NOT NULL AND locked_by_user_id IS NOT NULL AND locked_at IS NOT NULL) "
        "OR (status <> 'locked' AND lock_run_id IS NULL AND locked_by_user_id IS NULL AND locked_at IS NULL)",
    ),
    "ck_admission_review_session_locked_scope": (LAN_XET, "status <> 'locked' OR scope_kind = 'list'"),
    "ck_admission_review_session_unlocked": (
        LAN_XET,
        "(unlocked_by_user_id IS NULL AND unlocked_at IS NULL AND unlock_reason IS NULL) "
        "OR (unlocked_by_user_id IS NOT NULL AND unlocked_at IS NOT NULL AND unlock_reason IS NOT NULL AND btrim(unlock_reason) <> '')",
    ),
    "ck_admission_review_run_kind": (LUOT, "kind = 'evaluate' OR kind = 'proposal' OR kind = 'lock'"),
    "ck_admission_review_run_based_on": (
        LUOT,
        "(kind = 'evaluate' AND based_on_run_id IS NULL AND selection_cutoff_id IS NULL) "
        "OR (kind = 'proposal' AND based_on_run_id IS NOT NULL AND selection_cutoff_id IS NOT NULL AND selection_cutoff_id >= 0) "
        "OR (kind = 'lock' AND based_on_run_id IS NOT NULL AND selection_cutoff_id IS NULL)",
    ),
    "ck_admission_review_row_seat_ties": (DONG, "jsonb_typeof(seat_ties) = 'object'"),
    "ck_admission_review_row_decision_source": (
        DONG,
        "decision_source IS NULL OR decision_source = 'machine' OR decision_source = 'secretary' OR decision_source = 'admin'",
    ),
    "ck_admission_review_row_outcome": (
        DONG,
        "(outcome IS NULL AND decision_source IS NULL AND selection_ids IS NULL AND final_choice_id IS NULL "
        "AND final_offering_academic_info_id IS NULL AND final_offering_id IS NULL AND final_admission_path_id IS NULL "
        "AND final_review_total IS NULL) "
        "OR (outcome IS NOT NULL AND outcome = 'excluded' AND decision_source IS NOT NULL AND selection_ids IS NOT NULL "
        "AND final_choice_id IS NULL AND final_offering_academic_info_id IS NULL AND final_offering_id IS NULL "
        "AND final_admission_path_id IS NULL AND final_review_total IS NULL) "
        "OR (outcome IS NOT NULL AND outcome = 'admitted' AND decision_source IS NOT NULL AND selection_ids IS NOT NULL "
        "AND final_choice_id IS NOT NULL AND final_offering_academic_info_id IS NOT NULL AND final_offering_id IS NOT NULL "
        "AND final_admission_path_id IS NOT NULL AND final_review_total IS NOT NULL)",
    ),
    "ck_admission_review_session_member_mistake": (DANH_SACH, "removed_as_mistake = false OR removed_at IS NOT NULL"),
    "ck_admission_review_selection_kind": (
        LUA_CHON,
        "kind = 'admit_over_major_quota' OR kind = 'consider_next_choice' OR kind = 'defer_supplement' "
        "OR kind = 'admit_without_ethnic_bonus' OR kind = 'exclude_this_session' OR kind = 'keep_despite_inactive' "
        "OR kind = 'admin_add' OR kind = 'admin_remove' OR kind = 'clear_seat' OR kind = 'clear_ethnic' "
        "OR kind = 'clear_inactive' OR kind = 'clear_exclude' OR kind = 'clear_admin'",
    ),
    "ck_admission_review_selection_note_required": (
        LUA_CHON,
        "(kind <> 'exclude_this_session' AND kind <> 'defer_supplement' AND kind <> 'admin_add' AND kind <> 'admin_remove') "
        "OR note IS NOT NULL",
    ),
    "ck_admission_review_selection_clear_supersedes": (
        LUA_CHON,
        "(kind <> 'clear_seat' AND kind <> 'clear_ethnic' AND kind <> 'clear_inactive' AND kind <> 'clear_exclude' "
        "AND kind <> 'clear_admin') OR supersedes_id IS NOT NULL",
    ),
    "ck_admission_review_session_cap_major": (
        SO_TREN_GIAY,
        "(offering_academic_info_id IS NOT NULL AND major_label IS NULL) "
        "OR (offering_academic_info_id IS NULL AND major_label IS NOT NULL AND btrim(major_label) <> '')",
    ),
    "ck_admission_review_session_cap_max": (SO_TREN_GIAY, "max_admissions >= 0"),
}
#: tên → (bảng, cột, bảng đích, cột đích). Mọi khoá ngoại của S2 là ``ON DELETE RESTRICT``.
KHOA_NGOAI = {
    "fk_admission_review_session_lock_run": (LAN_XET, ("lock_run_id", "id"), LUOT, ("id", "session_id")),
    "fk_admission_review_session_locked_by": (LAN_XET, ("locked_by_user_id",), "user", ("id",)),
    "fk_admission_review_session_unlocked_by": (LAN_XET, ("unlocked_by_user_id",), "user", ("id",)),
    "fk_admission_review_run_based_on": (LUOT, ("based_on_run_id", "session_id"), LUOT, ("id", "session_id")),
    "fk_admission_review_session_cap_session": (SO_TREN_GIAY, ("session_id",), LAN_XET, ("id",)),
    "fk_admission_review_session_cap_academic_info": (
        SO_TREN_GIAY, ("offering_academic_info_id",), "offering_academic_info", ("id",),
    ),
    "fk_admission_review_session_cap_updated_by": (SO_TREN_GIAY, ("updated_by_user_id",), "user", ("id",)),
}
UNIQUE = {
    "uq_admission_review_run_id_session": (LUOT, ("id", "session_id")),
    "uq_admission_review_session_cap_academic_info": (SO_TREN_GIAY, ("session_id", "offering_academic_info_id")),
    "uq_admission_review_session_cap_label": (SO_TREN_GIAY, ("session_id", "major_label")),
}
#: tên → (bảng, cột, điều kiện một phần).
CHI_MUC = {
    "ix_admission_review_row_admitted_profile": (DONG, ("profile_id",), "outcome = 'admitted'"),
    "ix_admission_review_session_cap_academic_info": (SO_TREN_GIAY, ("offering_academic_info_id",), None),
    "ix_admission_review_session_cap_updated_by_user_id": (SO_TREN_GIAY, ("updated_by_user_id",), None),
}
HAM_MOI = (
    "admission_review_take_year_lock(integer, text)",
    "admission_quota_table_unlock_guard()",
    "admission_review_session_lock_guard()",
    "admission_review_run_lock_guard()",
    "admission_review_row_outcome_guard()",
    "admission_review_session_cap_guard()",
)
HAM_THAY_CHU = ("admission_review_selection_guard()", "admission_review_session_member_guard()")
#: tên → (bảng, lúc chạy, hàm). Bớt một thao tác ở "lúc chạy" là hở đúng đường ghi ấy.
TRIGGER = {
    "trg_admission_quota_table_unlock_guard": ("admission_quota_table", "BEFORE UPDATE", "admission_quota_table_unlock_guard"),
    "trg_admission_review_session_lock_guard": (LAN_XET, "BEFORE INSERT OR UPDATE", "admission_review_session_lock_guard"),
    "trg_admission_review_run_lock_guard": (LUOT, "BEFORE INSERT OR UPDATE", "admission_review_run_lock_guard"),
    "trg_admission_review_row_outcome_guard": (DONG, "BEFORE INSERT", "admission_review_row_outcome_guard"),
    "trg_admission_review_session_cap_guard": (
        SO_TREN_GIAY, "BEFORE INSERT OR UPDATE OR DELETE", "admission_review_session_cap_guard",
    ),
}
#: Mã lỗi CSDL → số câu ``RAISE`` mang mã ấy ở từng câu ``CREATE FUNCTION`` (mã truyền qua tham số của hàm khoá năm thì tính riêng).
SQLSTATE = {
    "admission_review_take_year_lock": {},
    "admission_quota_table_unlock_guard": {"QLC39": 1},
    "admission_review_session_lock_guard": {"QLC36": 20},
    "admission_review_run_lock_guard": {"QLC37": 3},
    "admission_review_row_outcome_guard": {"QLC38": 2},
    "admission_review_selection_guard": {"QLC22": 6},
    "admission_review_session_member_guard": {"QLC30": 6},
    "admission_review_session_cap_guard": {"QLC45": 1},
}
#: Câu hỏi → các loại trả lời / bỏ trả lời câu ấy.
CAU_HOI = {
    "seat": {"admit_over_major_quota", "consider_next_choice", "clear_seat"},
    "ethnic": {"admit_without_ethnic_bonus", "defer_supplement", "clear_ethnic"},
    "inactive": {"keep_despite_inactive", "clear_inactive"},
    "exclude": {"exclude_this_session", "clear_exclude"},
    "admin": {"admin_add", "admin_remove", "clear_admin"},
}
#: Ba route mở cho Ban thư ký.
BA_ROUTE = {
    (P + "/{session_id}/outcome", "GET"),
    (P + "/{session_id}/proposals", "POST"),
    (P + "/{session_id}/selections/{profile_id}/clear", "POST"),
}


def _gop(sql) -> str:
    """Gộp khoảng trắng, bỏ khoảng trắng sát trong ngoặc: câu nhiều dòng xuống dòng ngay sau ngoặc mở."""
    return re.sub(r"\s+", " ", str(sql)).strip().replace("( ", "(").replace(" )", ")")


def _bang(ten):
    return Base.metadata.tables[ten]


def _ten_cua(bang) -> dict:
    """{tên: ràng buộc / chỉ mục} của một bảng."""
    t = _bang(bang)
    return {**{c.name: c for c in t.constraints if c.name}, **{i.name: i for i in t.indexes}}


def _ten_ham(cau):
    m = re.search(r"CREATE OR REPLACE FUNCTION (\w+)\(([^)]*)\)", cau)
    return (m.group(1), m.group(2)) if m else None


def _chu_ky(cau):
    ten, tham_so = _ten_ham(cau)
    return "%s(%s)" % (ten, ", ".join(p.split()[-1] for p in tham_so.split(",") if p.strip()))


# ── bản create_all(): bảng, cột, ràng buộc ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("bang", list(COT_MOI))
def test_cot_moi_dung_cuoi_bang_dung_thu_tu_kieu_va_mac_dinh(bang):
    """Migration thêm bằng ``ALTER TABLE`` ⇒ cột mới đứng CUỐI bảng; model xếp chỗ khác thì CSDL dựng từ model và CSDL thật khác nhau."""
    cot = [
        (
            c.name, c.type.compile(postgresql.dialect()), c.nullable,
            str(c.server_default.arg) if c.server_default is not None else None,
        )
        for c in _bang(bang).columns
    ]
    assert tuple(cot[-len(COT_MOI[bang]) :]) == COT_MOI[bang]


@pytest.mark.parametrize("ten", list(CHU_CHECK))
def test_chu_check_cua_model(ten):
    bang, chu = CHU_CHECK[ten]
    c = _ten_cua(bang)[ten]
    assert isinstance(c, CheckConstraint) and _gop(c.sqltext) == chu


@pytest.mark.parametrize("ten", list(KHOA_NGOAI))
def test_khoa_ngoai_cua_model(ten):
    bang, cot, dich, cot_dich = KHOA_NGOAI[ten]
    c = _ten_cua(bang)[ten]
    assert isinstance(c, ForeignKeyConstraint)
    assert (tuple(c.column_keys), {e.column.table.name for e in c.elements}, tuple(e.column.name for e in c.elements)) == (
        cot, {dich}, cot_dich,
    )
    assert c.ondelete == "RESTRICT"


@pytest.mark.parametrize("ten", list(UNIQUE))
def test_unique_cua_model(ten):
    bang, cot = UNIQUE[ten]
    c = _ten_cua(bang)[ten]
    assert isinstance(c, UniqueConstraint) and tuple(x.name for x in c.columns) == cot


@pytest.mark.parametrize("ten", list(CHI_MUC))
def test_chi_muc_cua_model(ten):
    bang, cot, dieu_kien = CHI_MUC[ten]
    i = _ten_cua(bang)[ten]
    where = i.dialect_options["postgresql"]["where"]
    assert (tuple(x.name for x in i.columns), i.unique, None if where is None else str(where)) == (cot, False, dieu_kien)


def test_model_khong_co_rang_buoc_nao_ngoai_bang_go_tay():
    """Thứ có ở sáu bảng mà không ở ba migration trước thì phải là của S2, đúng bằng bảng gõ tay trên: thêm một ràng buộc ở model mà quên
    migration là CSDL thật thiếu, không ai hay."""
    truoc = set()
    for ten in ("gd2b20261121_lan_xet_nhap", "gd2cs20261122_review_selection", "s1list20261223_review_session_list"):
        chu = (GOC / "alembic" / "versions" / (ten + ".py")).read_text(encoding="utf-8")
        truoc |= set(re.findall(r"CONSTRAINT ((?:ck|uq|fk)_\w+)", chu)) | set(re.findall(r"CREATE (?:UNIQUE )?INDEX (\w+) ON", chu))
    co = {ten for bang in SAU_BANG for ten in _ten_cua(bang)}
    moi = (set(CHU_CHECK) - set(CHECK_THAY_CHU)) | set(KHOA_NGOAI) | set(UNIQUE) | set(CHI_MUC)
    assert co - truoc == moi and set(CHECK_THAY_CHU) <= truoc


def test_hai_bang_tro_nhau_van_xep_duoc_thu_tu():
    """Lần xét trỏ lượt khoá, lượt trỏ lần xét ⇒ khoá ngoại của lần xét phải dựng sau bằng ``ALTER TABLE``. Bỏ ``use_alter`` thì phép xếp
    bảng gặp vòng: cảnh báo, rồi thứ tự tạo / xoá bảng thành hên xui."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        thu_tu = [t.name for t in Base.metadata.sorted_tables]
    assert thu_tu.index(LAN_XET) < thu_tu.index(LUOT) < thu_tu.index(DONG)
    dung_sau = {c.name for c in list(sort_tables_and_constraints(Base.metadata.tables.values()))[-1][1]}
    assert "fk_admission_review_session_lock_run" in dung_sau


@pytest.mark.parametrize("bang", SAU_BANG)
def test_khoa_chinh_van_tu_tang(bang):
    """``id`` của lần xét nằm trong khoá ngoại ghép (lượt khoá, lần xét): SQLAlchemy mặc định coi cột như vậy là KHÔNG tự tăng ⇒ mất
    ``SERIAL`` và không tạo được lần xét nào."""
    t = _bang(bang)
    assert t.autoincrement_column is t.c.id


def test_khong_khoa_ngoai_o_cot_anh_chup_va_moc_lua_chon():
    """``final_*`` là ảnh chụp, ``selection_cutoff_id`` là mốc so lớn hơn / nhỏ hơn: thêm khoá ngoại thì câu ghi phải chờ dòng nguyện vọng,
    học vụ mà người khác đang giữ, hoặc hai bảng khoá vòng nhau."""
    co = {(bang, k.parent.name) for bang in (LUOT, DONG) for k in _bang(bang).foreign_keys}
    assert co == {(LUOT, "session_id"), (LUOT, "requested_by_user_id"), (LUOT, "based_on_run_id"), (DONG, "run_id")}


def test_do_dai_ten_nganh_go_tay_mot_nguon():
    assert _bang(SO_TREN_GIAY).c.major_label.type.length == cap_model.CAP_LABEL_MAX == 255


# ── hàm + trigger ──────────────────────────────────────────────────────────────────────────────────────────────────────
def test_ham_dung_danh_sach_go_tay_moi_ham_mot_lan():
    tao = [_chu_ky(c) for c in ddl.STATEMENTS if _ten_ham(c)]
    assert (ddl.FUNCTION_SIGNATURES, ddl.REPLACED_FUNCTION_SIGNATURES) == (HAM_MOI, HAM_THAY_CHU)
    assert sorted(tao) == sorted(HAM_MOI + HAM_THAY_CHU)


def test_trigger_dung_bang_dung_luc_dung_ham():
    mau = r"CREATE TRIGGER (\w+) (BEFORE [A-Z ]+?) ON (\w+) FOR EACH ROW EXECUTE FUNCTION (\w+)\(\)"
    co = [re.fullmatch(mau, _gop(c)).groups() for c in ddl.SQL_TRIGGERS]
    assert co == [(ten, luc, bang, ham) for ten, (bang, luc, ham) in TRIGGER.items()]


def test_ham_dung_truoc_trigger_va_ham_chung_dung_truoc_ham_goi_no():
    loai = ["ham" if _ten_ham(c) else "trigger" for c in ddl.STATEMENTS]
    assert loai == ["ham"] * 8 + ["trigger"] * 5
    ten = [_ten_ham(c)[0] for c in ddl.STATEMENTS[:8]]
    goi = [i for i, c in enumerate(ddl.STATEMENTS[:8]) if "PERFORM admission_review_take_year_lock(" in c]
    assert goi and ten.index("admission_review_take_year_lock") < min(goi)


def test_khong_co_ky_tu_lam_hong_ddl_hoac_text():
    # DDL() nội suy bằng toán tử % ; text() hiểu :tên là tham số.
    chu_check = [str(c.sqltext) for b in SAU_BANG for c in _bang(b).constraints if isinstance(c, CheckConstraint)]
    assert [c for c in (*ddl.STATEMENTS, *chu_check) if "%" in c or "::" in c] == []


def test_sqlstate_khop_hang_va_dung_so_cau_o_tung_ham():
    assert (
        ddl.SQLSTATE_REVIEW_SESSION_LOCK, ddl.SQLSTATE_REVIEW_RUN_LOCK, ddl.SQLSTATE_REVIEW_ROW_OUTCOME,
        ddl.SQLSTATE_QUOTA_TABLE_UNLOCK, ddl.SQLSTATE_REVIEW_SESSION_CAP,
    ) == ("QLC36", "QLC37", "QLC38", "QLC39", "QLC45")
    co = {}
    for cau in ddl.STATEMENTS[:8]:
        ma = re.findall(r"USING ERRCODE = '(\w+)'", cau)
        co[_ten_ham(cau)[0]] = {m: ma.count(m) for m in ma}
        assert len(ma) + cau.count("USING ERRCODE = p_errcode") == cau.count("RAISE EXCEPTION")
    assert co == SQLSTATE


# ── khoá năm: một số, một hàm, không chờ ────────────────────────────────────────────────────────────────────────────────
def test_so_khoa_nam_viet_cung_bang_hang_cua_so_vung_khoa():
    """Số nằm trong chữ SQL (không nội suy được vì phải khớp migration). Lệch một chữ số thì trigger xin một khoá khác với ứng dụng: hai bên
    không còn thấy nhau, mà mọi thứ vẫn chạy êm."""
    from app.core.advisory_lock_keys import REVIEW_YEAR_NS

    xin = re.findall(r"advisory\w*\(([^,]+),", " ".join(ddl.STATEMENTS))
    assert xin == [str(REVIEW_YEAR_NS)]


def test_xin_khoa_nam_khong_cho_va_doi_read_committed_truoc():
    """Chờ ở đây là khép vòng với đường ghi đang giữ khoá năm chia sẻ mà chờ chính dòng này. Mức cô lập phải hỏi TRƯỚC: mức cao hơn đọc ảnh
    chụp cũ kể cả khi đã xin được khoá."""
    ham = _gop(ddl.SQL_FN_TAKE_YEAR_LOCK)
    assert re.findall(r"\bpg_\w*advisory\w*", " ".join(ddl.STATEMENTS)) == ["pg_try_advisory_xact_lock"]
    assert ham.index("current_setting('transaction_isolation') <> 'read committed'") < ham.index("pg_try_advisory_xact_lock(")


@pytest.mark.parametrize(
    "ham, lan", [("SQL_FN_QUOTA_TABLE_UNLOCK_GUARD", 1), ("SQL_FN_SESSION_LOCK_GUARD", 2)], ids=["mo_bang", "lan_xet"],
)
def test_xin_khoa_nam_truoc_moi_cau_doc(ham, lan):
    """Hai đầu của một bất biến ("còn lần xét khoá thì bảng phải đang khoá") cùng xin MỘT khoá năm rồi mới hỏi nhau."""
    chu = _gop(getattr(ddl, ham))
    xin = [m.start() for m in re.finditer(r"PERFORM admission_review_take_year_lock\(OLD\.academic_year, 'QLC3[69]'\)", chu)]
    doc = [m.start() for m in re.finditer(r"\bSELECT\b", chu)]
    assert len(xin) == lan and doc and max(xin) < min(doc)


# ── hai hàm bị thay chữ ─────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "ten, cu, moi",
    [
        ("admission_review_selection_guard", sel_ddl.SQL_FN_SELECTION_GUARD, ddl.SQL_FN_SELECTION_GUARD),
        ("admission_review_session_member_guard", member_ddl.SQL_FN_MEMBER_GUARD, ddl.SQL_FN_MEMBER_GUARD),
    ],
    ids=["lua_chon", "danh_sach"],
)
def test_chu_moi_cua_ham_chay_sau_chu_cu_o_create_all(ten, cu, moi):
    """``create_all()`` chạy các câu theo thứ tự đăng ký: chữ cũ đứng sau thì CSDL của mọi ca kiểm mang luật cũ trong khi CSDL thật mang luật
    mới."""
    chay = [getattr(d, "statement", "") for d in Base.metadata.dispatch.after_create]
    assert [c for c in chay if "FUNCTION %s()" % ten in c and "CREATE OR REPLACE FUNCTION" in c] == [cu, moi]


def test_hai_ham_thay_chu_van_goi_dung_ham_kiem_chung():
    """ "Chỉ khi nháp" MỘT nguồn với điểm sàn: gọi ``admission_review_assert_session_draft``, không tự viết phép kiểm."""
    for ham in (ddl.SQL_FN_SELECTION_GUARD, ddl.SQL_FN_MEMBER_GUARD, ddl.SQL_FN_SESSION_CAP_GUARD):
        assert "PERFORM admission_review_assert_session_draft(NEW.session_id);" in ham and "'draft'" not in ham


# ── danh mục giá trị ────────────────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "hang, check",
    [
        (review_model.REVIEW_SESSION_STATUSES, "ck_admission_review_session_status"),
        (review_model.REVIEW_RUN_KINDS, "ck_admission_review_run_kind"),
        (review_model.DECISION_SOURCES, "ck_admission_review_row_decision_source"),
        (sel_model.SELECTION_KINDS_ALL, "ck_admission_review_selection_kind"),
        (sel_model.SELECTION_KINDS_CLEAR, "ck_admission_review_selection_clear_supersedes"),
    ],
    ids=["trang_thai", "loai_luot", "nguoi_quyet", "loai_lua_chon", "loai_bo_tra_loi"],
)
def test_hang_cua_ung_dung_bang_tap_cua_check(hang, check):
    assert tuple(re.findall(r"'(\w+)'", CHU_CHECK[check][1])) == hang


def test_ket_qua_cuoi_bang_tap_cua_check():
    assert set(re.findall(r"outcome = '(\w+)'", CHU_CHECK["ck_admission_review_row_outcome"][1])) == set(review_model.REVIEW_OUTCOMES)
    assert review_model.REVIEW_OUTCOMES == ("admitted", "excluded")


def test_loai_bat_buoc_ly_do_bang_tap_cua_check():
    chu = CHU_CHECK["ck_admission_review_selection_note_required"][1]
    assert set(re.findall(r"kind <> '(\w+)'", chu)) == set(sel_model.SELECTION_KINDS_REASON_REQUIRED)


def test_moi_loai_thuoc_dung_mot_cau_hoi_phu_het_tap_cua_check():
    """Loại mới mà quên xếp vào câu hỏi nào thì câu trả lời ấy không bao giờ được đọc."""
    theo_cau = {}
    for loai, cau in sel_model.SELECTION_QUESTION_BY_KIND.items():
        theo_cau.setdefault(cau, set()).add(loai)
    assert theo_cau == CAU_HOI and tuple(theo_cau) == sel_model.SELECTION_QUESTIONS
    loai_check = re.findall(r"'(\w+)'", CHU_CHECK["ck_admission_review_selection_kind"][1])
    assert set(sel_model.SELECTION_QUESTION_BY_KIND) == set(loai_check) and len(loai_check) == 13


def test_loai_bo_tra_loi_cua_tung_cau_hoi():
    assert sel_model.SELECTION_CLEAR_KIND_BY_QUESTION == {
        "seat": "clear_seat", "ethnic": "clear_ethnic", "inactive": "clear_inactive", "exclude": "clear_exclude",
        "admin": "clear_admin",
    }


def test_ban_thu_ky_van_chi_gui_len_duoc_sau_loai_cu():
    """Loại của Admin và loại bỏ trả lời đi đường riêng: lọt vào tập này là Ban thư ký tự cho em vào được."""
    assert sel_model.SELECTION_KINDS == (
        "admit_over_major_quota", "consider_next_choice", "defer_supplement", "admit_without_ethnic_bonus", "exclude_this_session",
        "keep_despite_inactive",
    )


# ── quyền + sổ người dùng ───────────────────────────────────────────────────────────────────────────────────────────────
def test_casbin_ba_dong_chi_can_bo_allow():
    """Cán bộ ALLOW (Quản lý, Kế toán kế thừa); lớp quyền thật là cổng Ban thư ký. Route của Admin không có dòng ⇒ 403."""
    from app.casbin_config import policy_templates as pt

    assert set(pt.GD2C_S2_SECRETARY_OBJECTS) == BA_ROUTE and len(pt.GD2C_S2_SECRETARY_OBJECTS) == 3
    co = {
        (r["subject"], r["object"], r["action"], r["eft"])
        for tid in pt.POLICY_TEMPLATES
        for r in pt.apply_template(tid, f"role:{tid}")
        if (r["object"], r["action"]) in BA_ROUTE
    }
    assert co == {("role:officer", o, a, "allow") for o, a in BA_ROUTE}


def test_so_nguoi_dung_co_ba_cot_moi_la_block_actor():
    from app.services.user_deletion_policy import USER_REFERENCES, UserRefGroup

    ba_cot = {(LAN_XET, "locked_by_user_id"), (LAN_XET, "unlocked_by_user_id"), (SO_TREN_GIAY, "updated_by_user_id")}
    hang = [(r.table, r.column, r.group) for r in USER_REFERENCES if (r.table, r.column) in ba_cot]
    assert sorted(hang, key=str) == sorted(((b, c, UserRefGroup.BLOCK_ACTOR) for b, c in ba_cot), key=str)


def test_dau_dua_nham_mac_dinh_tat():
    c = member_model.AdmissionReviewSessionMember.__table__.c.removed_as_mistake
    assert (c.nullable, c.default.arg, str(c.server_default.arg)) == (False, False, "false")
