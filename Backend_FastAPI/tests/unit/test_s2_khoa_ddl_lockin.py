# -*- coding: utf-8 -*-
"""S2 "Ban thư ký quyết, Admin điều chỉnh, rồi khoá" — khoá văn bản DDL, danh mục giá trị, quyền và sổ người dùng (không CSDL).

* Bảng gõ TAY dưới đây (cột, chữ CHECK, UNIQUE, khoá ngoại, chỉ mục, hàm, trigger) là chữ của thiết kế. Nó phải bằng bản ``create_all()``
  (``app/models/admission_review*.py`` + ``admission_review_lock_ddl.py``) và bằng migration ``s2lock20261229``, mỗi thứ có mặt ĐÚNG một
  lần. Lược đồ THẬT so ở ``tests/integration/test_s2_khoa_migration.py``.
* Hai hàm có từ trước bị thay chữ: chữ mới phải chạy SAU chữ cũ ở ``create_all()``, và hạ cấp trả lại đúng chữ cũ.
* Loại lựa chọn, câu hỏi, trạng thái, loại lượt: hằng của ứng dụng bằng tập của CHECK.
* Migration: bảng định nghĩa phủ đúng mọi thứ nó thêm hoặc thay, khoá đúng bảng đúng thứ tự, hạ cấp đếm đủ năm loại dữ liệu.

Mỗi ca kiểm MỘT bất biến.
"""
import importlib.util
import inspect
import re
import warnings
from pathlib import Path
from types import SimpleNamespace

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
from tests.unit.test_s1_ddl_lockin import _cau_khoa, _check_trong_migration

pytestmark = pytest.mark.unit

GOC = Path(__file__).resolve().parents[2]
TEP_DDL = "app/models/admission_review_lock_ddl.py"
TEP_MIGRATION = "alembic/versions/s2lock20261229_review_session_lock.py"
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
    "trg_offering_academic_info_quota_lock_guard": (
        "offering_academic_info", "BEFORE DELETE OR UPDATE OF id", "chan_sua_nhom_chi_tieu_khi_bang_khoa",
    ),
}
#: Trigger chỉ chạy với một phần các dòng: tên → điều kiện. Học vụ chưa có chỉ tiêu thì lúc nào cũng xoá được.
DIEU_KIEN_TRIGGER = {"trg_offering_academic_info_quota_lock_guard": "OLD.annual_admission_quota IS NOT NULL"}
#: Trigger CÓ TỪ TRƯỚC trên các bảng mà S2 sửa: tên → (bảng, lúc chạy, hàm). S2 không đổi chữ cái nào nhưng dựa vào cả mười.
TRIGGER_CU = {
    "trg_admission_review_session_guard": (LAN_XET, "BEFORE UPDATE OR DELETE", "admission_review_session_guard"),
    "trg_admission_review_session_scope_guard": (LAN_XET, "BEFORE UPDATE", "admission_review_session_scope_guard"),
    "trg_admission_review_session_member_guard": (
        DANH_SACH, "BEFORE INSERT OR UPDATE OR DELETE", "admission_review_session_member_guard",
    ),
    "trg_admission_review_run_guard": (LUOT, "BEFORE INSERT OR UPDATE OR DELETE", "admission_review_run_guard"),
    "trg_admission_review_run_scope_guard": (LUOT, "BEFORE INSERT", "admission_review_run_scope_guard"),
    "trg_admission_review_row_guard": (DONG, "BEFORE INSERT OR UPDATE OR DELETE", "admission_review_row_guard"),
    "trg_admission_review_selection_guard": (LUA_CHON, "BEFORE INSERT OR UPDATE OR DELETE", "admission_review_selection_guard"),
    "trg_chan_xoa_bang_chi_tieu_da_khoa": ("admission_quota_table", "BEFORE DELETE", "chan_xoa_bang_chi_tieu_da_khoa"),
    "trg_chan_sua_chi_tieu_nganh_khi_bang_khoa": (
        "offering_academic_info", "BEFORE INSERT OR UPDATE OF annual_admission_quota, academic_year, is_deleted",
        "chan_sua_chi_tieu_nganh_khi_bang_khoa",
    ),
    "trg_chan_sua_hoc_vu_da_tham_chieu": (
        "offering_academic_info", "BEFORE UPDATE OF offering_id, academic_year OR DELETE", "chan_sua_hoc_vu_da_tham_chieu",
    ),
}
#: Một câu ``CREATE TRIGGER`` đã gộp khoảng trắng: (tên, lúc, việc, bảng, điều kiện, hàm).
MAU_TRIGGER = (
    r"CREATE (?:OR REPLACE )?TRIGGER (\w+) (BEFORE|AFTER) ([A-Za-z_, ]+?) ON (\w+) FOR EACH ROW (?:WHEN \((.+?)\) )?"
    r"EXECUTE FUNCTION (\w+)\(\)"
)
#: Mã lỗi CSDL → số câu ``RAISE`` mang mã ấy ở từng câu ``CREATE FUNCTION`` (mã truyền qua tham số của hàm khoá năm thì tính riêng).
SQLSTATE = {
    "admission_review_take_year_lock": {},
    "admission_quota_table_unlock_guard": {"QLC39": 4},
    "admission_review_session_lock_guard": {"QLC36": 24},
    "admission_review_run_lock_guard": {"QLC37": 5},
    "admission_review_row_outcome_guard": {"QLC38": 2},
    "admission_review_selection_guard": {"QLC22": 8},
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
    co = [re.fullmatch(MAU_TRIGGER, _gop(c)).groups() for c in ddl.SQL_TRIGGERS]
    assert co == [(ten, *luc.split(" ", 1), bang, DIEU_KIEN_TRIGGER.get(ten), ham) for ten, (bang, luc, ham) in TRIGGER.items()]


def test_ham_dung_truoc_trigger_va_ham_chung_dung_truoc_ham_goi_no():
    loai = ["ham" if _ten_ham(c) else "trigger" for c in ddl.STATEMENTS]
    assert loai == ["ham"] * 8 + ["trigger"] * 6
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


def test_dau_chi_tieu_trong_trigger_dung_tien_to_cua_dich_vu():
    """Đổi công thức dấu ở dịch vụ (tiền tố đổi theo) mà quên trigger thì không lần xét nào khoá được nữa."""
    from app.services.admission_quota_table_service import QUOTA_FINGERPRINT_PREFIX

    assert re.findall(r"'(qfp-[^']*)'", ddl.SQL_FN_SESSION_LOCK_GUARD) == [QUOTA_FINGERPRINT_PREFIX + "|"]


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


# ── migration: chữ bằng bảng gõ tay và bằng bản create_all() ─────────────────────────────────────────────────────────────
#: Bảng CÓ SẴN mà migration chạm, ĐÚNG thứ tự khoá, kèm mức lúc cài.
KHOA_LUC_CAI = [
    ("user", "SHARE ROW EXCLUSIVE"),
    ("offering_academic_info", "SHARE ROW EXCLUSIVE"),
    ("admission_quota_table", "SHARE ROW EXCLUSIVE"),
    (LAN_XET, "ACCESS EXCLUSIVE"),
    (DANH_SACH, "ACCESS EXCLUSIVE"),
    (LUOT, "ACCESS EXCLUSIVE"),
    (DONG, "ACCESS EXCLUSIVE"),
    (LUA_CHON, "ACCESS EXCLUSIVE"),
    ("casbin_rule", "ROW EXCLUSIVE"),
]
#: Gỡ khoá ngoại và gỡ trigger đòi khoá đọc cả ở bảng được trỏ tới.
KHOA_LUC_GO = [(bang, "ROW EXCLUSIVE" if bang == "casbin_rule" else "ACCESS EXCLUSIVE") for bang, _ in KHOA_LUC_CAI]
#: Ba câu ``DO`` của migration: (cách lấy, dấu bao, mức khoá).
BA_CAU = {
    "cai": (lambda m: m._upgrade_sql(), "$s2_lock$", KHOA_LUC_CAI),
    "go": (lambda m: m._downgrade_sql(drop_data=False), "$s2_lock_down$", KHOA_LUC_GO),
    "go_co_co": (lambda m: m._downgrade_sql(drop_data=True), "$s2_lock_down$", KHOA_LUC_GO),
}
MOI_CAU = pytest.mark.parametrize("ten_cau", list(BA_CAU))
CAU_GO = pytest.mark.parametrize("ten_cau", ["go", "go_co_co"])
#: Năm loại dữ liệu mà bản cũ không giữ được: (bảng, điều kiện đếm).
BAY_LOAI = [
    (LAN_XET, "status = 'locked'"),
    (LAN_XET, "unlocked_at IS NOT NULL"),
    (LUOT, "kind <> 'evaluate'"),
    (
        LUA_CHON,
        "kind NOT IN ('admit_over_major_quota','consider_next_choice','defer_supplement','admit_without_ethnic_bonus',"
        "'exclude_this_session','keep_despite_inactive')",
    ),
    (SO_TREN_GIAY, "true"),
    (DANH_SACH, "removed_as_mistake"),
    (DONG, "seat_ties <> '{}'"),
]


def _nap(ten_tep):
    """Nạp một migration theo tên tệp (``alembic/versions`` không phải gói)."""
    spec = importlib.util.spec_from_file_location("_nap_" + ten_tep, GOC / "alembic" / "versions" / (ten_tep + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _mig():
    return _nap("s2lock20261229_review_session_lock")


def _cau_do(ten_cau) -> str:
    return BA_CAU[ten_cau][0](_mig())


def _cau_dung(ten) -> str:
    """Câu DUY NHẤT của migration dựng ràng buộc / chỉ mục ``ten``, đã gộp khoảng trắng."""
    mau = r"(?:CONSTRAINT|INDEX) %s (?:CHECK|UNIQUE|FOREIGN|ON)\b" % ten
    (cau,) = [s for s in map(_gop, _mig().SCHEMA_STATEMENTS) if re.search(mau, s)]
    return cau


def _bo_than_ham_va_chuoi(sql) -> str:
    """Còn lại đúng phần chữ SQL mà chính câu ``DO`` chạy."""
    return re.sub(r"'(?:[^']|'')*'", "''", re.sub(r"\$\$.*?\$\$", "", sql, flags=re.S))


def test_migration_noi_sau_so_lich_su_phu_trach():
    mig = _mig()
    assert (mig.revision, mig.down_revision) == ("s2lock20261229", "kpihist20261227")


def test_ham_va_trigger_cua_migration_bang_ban_create_all_tung_ky_tu():
    mig = _mig()
    assert mig.STATEMENTS == ddl.STATEMENTS
    assert (mig.FUNCTION_SIGNATURES, mig.REPLACED_FUNCTION_SIGNATURES) == (HAM_MOI, HAM_THAY_CHU)


@pytest.mark.parametrize("bang", list(COT_MOI))
def test_cot_moi_cua_migration(bang):
    """Mỗi cột một dòng, đúng thứ tự với model."""
    can = []
    for ten, kieu, cho_trong, mac_dinh in COT_MOI[bang]:
        chu = kieu.lower() + ("" if cho_trong else " NOT NULL") + ("" if mac_dinh is None else " DEFAULT " + mac_dinh)
        can.append((ten, "serial PRIMARY KEY" if ten == "id" else chu))
    cau = "\n".join(s for s in _mig().SCHEMA_STATEMENTS if re.match(r"\s*(?:ALTER|CREATE) TABLE %s\b" % bang, s))
    kieu = "serial|integer|varchar|text|jsonb|boolean|numeric|timestamp"
    assert re.findall(r"^ +(?:ADD COLUMN )?([a-z_]+) ((?:%s)\b.*?),?$" % kieu, cau, re.M) == can


@pytest.mark.parametrize("ten", list(CHU_CHECK))
def test_chu_check_cua_migration(ten):
    bang, chu = CHU_CHECK[ten]
    cau = _cau_dung(ten)
    assert re.match(r"(?:ALTER|CREATE) TABLE %s\b" % bang, cau) and _check_trong_migration(cau, ten) == chu


@pytest.mark.parametrize("ten", list(KHOA_NGOAI))
def test_khoa_ngoai_cua_migration(ten):
    bang, cot, dich, cot_dich = KHOA_NGOAI[ten]
    chu = "CONSTRAINT %s FOREIGN KEY (%s) REFERENCES %s (%s) ON DELETE RESTRICT" % (
        ten, ", ".join(cot), '"user"' if dich == "user" else dich, ", ".join(cot_dich),
    )
    cau = _cau_dung(ten)
    assert re.match(r"(?:ALTER|CREATE) TABLE %s\b" % bang, cau) and chu in cau


@pytest.mark.parametrize("ten", list(UNIQUE))
def test_unique_cua_migration(ten):
    bang, cot = UNIQUE[ten]
    cau = _cau_dung(ten)
    assert re.match(r"(?:ALTER|CREATE) TABLE %s\b" % bang, cau) and "CONSTRAINT %s UNIQUE (%s)" % (ten, ", ".join(cot)) in cau


@pytest.mark.parametrize("ten", list(CHI_MUC))
def test_chi_muc_cua_migration(ten):
    bang, cot, dieu_kien = CHI_MUC[ten]
    duoi = "" if dieu_kien is None else " WHERE " + dieu_kien
    assert _cau_dung(ten) == "CREATE INDEX %s ON %s (%s)%s" % (ten, bang, ", ".join(cot), duoi)


def test_migration_dung_moi_thu_dung_mot_lan_va_khong_them_gi_ngoai_bang_go_tay():
    cau = _gop(" ; ".join(_mig().SCHEMA_STATEMENTS))
    assert sorted(re.findall(r"(?<!DROP )CONSTRAINT (\w+)", cau)) == sorted([*CHU_CHECK, *KHOA_NGOAI, *UNIQUE])
    assert sorted(re.findall(r"CREATE (?:UNIQUE )?INDEX (\w+)", cau)) == sorted(CHI_MUC)
    assert re.findall(r"CREATE TABLE (\w+)", cau) == [SO_TREN_GIAY]
    assert set(re.findall(r"ALTER TABLE (\w+)", cau)) == set(SAU_BANG) - {SO_TREN_GIAY}


def test_luc_cai_chi_go_bon_check_bi_thay_va_gan_lai_ngay():
    cau = _gop(" ; ".join(_mig().SCHEMA_STATEMENTS))
    cap = re.findall(r"DROP CONSTRAINT (\w+), ADD CONSTRAINT (\w+) CHECK \(", cau)
    assert sorted(cap) == sorted((ten, ten) for ten in CHECK_THAY_CHU) and len(re.findall(r"\bDROP\b", cau)) == 4


# ── migration: chữ cũ mà hạ cấp trả lại ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "hang, tep, hang_goc, ban_create_all",
    [
        (
            "OLD_SQL_FN_SELECTION_GUARD", "gd2cs20261122_review_selection", "SQL_FN_SELECTION_GUARD", sel_ddl.SQL_FN_SELECTION_GUARD,
        ),
        ("OLD_SQL_FN_MEMBER_GUARD", "s1list20261223_review_session_list", "SQL_FN_MEMBER_GUARD", member_ddl.SQL_FN_MEMBER_GUARD),
    ],
    ids=["lua_chon", "danh_sach"],
)
def test_chu_cu_cua_ham_la_chu_cua_migration_truoc(hang, tep, hang_goc, ban_create_all):
    """Hạ cấp trả lại chữ này: lệch một ký tự thì migration trước đọc ra "khác định nghĩa" và không hạ tiếp được."""
    assert getattr(_mig(), hang) == getattr(_nap(tep), hang_goc) == ban_create_all


def test_ha_cap_tra_lai_chu_cu_cua_ca_hai_ham():
    mig = _mig()
    tra = [c for c in mig.DROP_STATEMENTS if "CREATE OR REPLACE FUNCTION" in c]
    assert tra == [mig.OLD_SQL_FN_SELECTION_GUARD, mig.OLD_SQL_FN_MEMBER_GUARD]


@pytest.mark.parametrize(
    "ten, tep",
    [
        ("ck_admission_review_session_status", "gd2b20261121_lan_xet_nhap"),
        ("ck_admission_review_run_kind", "gd2b20261121_lan_xet_nhap"),
        ("ck_admission_review_selection_kind", "gd2cs20261122_review_selection"),
        ("ck_admission_review_selection_note_required", "gd2cs20261122_review_selection"),
    ],
)
def test_ha_cap_tra_lai_chu_cu_cua_check(ten, tep):
    goc = _check_trong_migration(_gop(" ; ".join(_nap(tep).CREATE_TABLES)), ten)
    (tra,) = [c for c in _mig().DROP_STATEMENTS if "CONSTRAINT %s CHECK (" % ten in c]
    assert "DROP CONSTRAINT %s, ADD CONSTRAINT %s CHECK (" % (ten, ten) in tra and _check_trong_migration(tra, ten) == goc


def test_go_s2_lock_bang_drop_statements_cua_migration():
    """Danh sách gỡ mà mọi test migration cũ dùng để dựng "trước S2" (``GO_S2_LOCK``) là ĐÚNG phần hạ cấp của migration."""
    from tests.integration.test_gd2a_migration import GO_S2_LOCK

    assert GO_S2_LOCK == _mig().DROP_STATEMENTS


# ── migration: nhận ra trạng thái của CSDL ──────────────────────────────────────────────────────────────────────────────
def test_bang_dinh_nghia_phu_dung_moi_doi_tuong_them_hoac_thay():
    """Quên một đối tượng trong bảng định nghĩa ⇒ CSDL thiếu đúng thứ ấy vẫn được coi là "đủ" và bỏ qua. Chữ của từng định nghĩa thì ca chạy
    lại trên PostgreSQL thật khoá: khác một chữ là dừng."""
    can = {
        ("table", SO_TREN_GIAY), ("sequence", SO_TREN_GIAY + "_id_seq"),
        ("constraint", SO_TREN_GIAY + "_pkey"), ("index", SO_TREN_GIAY + "_pkey"),
    }
    can |= {("column", "%s.%s" % (bang, c[0])) for bang, cot in COT_MOI.items() for c in cot}
    can |= {("constraint", ten) for ten in (*CHU_CHECK, *KHOA_NGOAI, *UNIQUE)}
    can |= {("index", ten) for ten in (*CHI_MUC, *UNIQUE)}
    can |= {("function", ten) for ten in HAM_MOI + HAM_THAY_CHU} | {("trigger", ten) for ten in (*TRIGGER, *TRIGGER_CU)}
    mig = _mig()
    co = [(loai, ten) for loai, ten, _ in mig.EXPECTED_OBJECTS]
    assert set(co) == can and len(co) == len(can) == mig.INSTALLED_TOTAL == 84


def test_bang_ban_cu_phu_dung_sau_doi_tuong_bi_thay_va_muoi_trigger_giu_nguyen():
    mig = _mig()
    can = [("constraint", ten) for ten in CHECK_THAY_CHU] + [("function", ten) for ten in HAM_THAY_CHU]
    assert sorted((loai, ten) for loai, ten, _ in mig.REPLACED_OBJECTS) == sorted(can)
    can += [("trigger", ten) for ten in TRIGGER_CU]
    assert sorted((loai, ten) for loai, ten, _ in mig.OLD_OBJECTS) == sorted(can)
    # Trigger giữ nguyên: bản cũ cũng là bản mới, nên cả hai trạng thái đòi đúng một chữ.
    cu = {(loai, ten): dang for loai, ten, dang in mig.OLD_OBJECTS if loai == "trigger"}
    assert cu == {(loai, ten): (chu,) for loai, ten, chu in mig.EXPECTED_OBJECTS if ten in TRIGGER_CU}


def test_trigger_co_tu_truoc_phu_moi_trigger_cu_cua_cac_bang_bi_sua():
    """Tắt một trigger cũ thì hàm nó gọi vẫn đúng chữ mà hàng rào không chạy. Danh sách đọc từ mọi câu ``CREATE TRIGGER`` của ứng dụng trên các
    bảng mà migration khoá, nên trigger thêm sau này trên các bảng ấy mà quên khai ở đây cũng đỏ."""
    mig = _mig()
    chay = [_gop(getattr(d, "statement", "")) for d in Base.metadata.dispatch.after_create]
    # Câu sau thay câu trước cùng tên, đúng thứ tự chạy của ``create_all()``.
    co = {m.group(1): m.groups()[1:] for c in chay for m in re.finditer(MAU_TRIGGER, c) if m.group(4) in mig.BASE_TABLES}
    assert set(co) == set(TRIGGER) - {"trg_admission_review_session_cap_guard"} | set(TRIGGER_CU)

    def tach(luc, viec, bang, dieu_kien, ham):
        return luc, frozenset(viec.split(" OR ")), bang, dieu_kien, ham

    can = {ten: tach(*luc.split(" ", 1), bang, None, ham) for ten, (bang, luc, ham) in TRIGGER_CU.items()}
    giu = [re.fullmatch(MAU_TRIGGER, chu).groups() for _, _, chu in mig.KEPT_TRIGGERS]
    assert {ten: tach(*con) for ten, *con in giu} == can
    assert {ten: tach(*con) for ten, con in co.items() if ten in TRIGGER_CU} == can


def test_ham_chi_tra_o_luoc_do_da_ghim():
    """Tra bằng tên trần thì một hàm trùng tên ở ``pg_catalog`` bị nhận nhầm."""
    mig = _mig()
    du_ten = ["to_regprocedure(quote_ident(current_schema()) || '.%s')" % h for h in HAM_MOI + HAM_THAY_CHU]
    assert [h for h in du_ten if h not in mig.ACTUAL_OBJECTS] == [] and mig.ACTUAL_OBJECTS.count("to_regprocedure(") == len(du_ten)


def test_nang_cap_chi_cai_khi_dung_trang_thai_cu_va_luon_bu_casbin():
    sql = _gop(_cau_do("cai"))
    dau, cuoi = sql.index("IF n_present = 0 AND v_old_diff IS NULL THEN"), sql.index("ELSIF v_diff IS NOT NULL THEN")
    cai, ngoai = sql[dau:cuoi], sql[:dau] + sql[cuoi:]
    assert "ALTER TABLE" in cai and "CREATE TABLE" in cai and "casbin_rule" not in cai
    assert "ALTER TABLE" not in ngoai and "CREATE TABLE" not in ngoai
    assert ngoai.index("ERRCODE = 'QLC48'") < ngoai.index("INSERT INTO casbin_rule")


def test_cai_xong_so_lai_dinh_nghia_trong_cung_cau():
    sql = _gop(_cau_do("cai"))
    tao, so = sql[sql.index("IF n_present = 0 AND") : sql.index("ERRCODE = 'QLC50'")].split("WITH expected", 1)
    # Sáu trigger đều được tạo TRƯỚC câu so (câu so cũng mang chữ ``CREATE TRIGGER`` — là định nghĩa mong đợi).
    assert tao.count("CREATE TRIGGER trg_") == 6
    assert "INTO n_present, v_present, v_diff, v_old_diff" in so and "IF v_diff IS NOT NULL THEN" in so


@CAU_GO
def test_go_xong_so_lai_trong_cung_cau(ten_cau):
    """Mọi câu gỡ chạy xong chưa chứng minh phần S2 thật đã đi, cũng chưa chứng minh chữ cũ đã về."""
    sql = _gop(_cau_do(ten_cau))
    sau_go = sql[sql.rindex("DROP CONSTRAINT") : sql.index("ERRCODE = 'QLC50'")]
    assert "INTO n_present, v_present, v_diff, v_old_diff" in sau_go
    assert "IF n_present <> 0 OR v_old_diff IS NOT NULL THEN" in sau_go


# ── migration: khoá bảng, bảng nền, một câu ─────────────────────────────────────────────────────────────────────────────
@MOI_CAU
def test_khoa_bang_dung_thu_tu_dung_muc_sau_lock_timeout(ten_cau):
    """Thứ tự khớp đường ghi của ứng dụng; mức lấy NGAY mức cao nhất sẽ cần, vì nâng khoá giữa chừng là chỗ sinh khoá chết."""
    sql = _cau_do(ten_cau)
    assert _cau_khoa(sql) == BA_CAU[ten_cau][2]
    assert sql.index("set_config('lock_timeout', '10s', true)") < sql.index("LOCK TABLE")


@MOI_CAU
def test_moi_bang_co_san_nhac_toi_deu_duoc_doi_co_that_va_khoa(ten_cau):
    """Tên trần của một bảng không có ở lược đồ đã ghim thì rơi xuống bảng tạm trùng tên; không khoá thì phiên khác dời nó đi được sau lần
    kiểm cuối. Bảng số trên giấy do chính migration tạo, hoặc đã so định nghĩa trước khi gỡ."""
    mig, sql = _mig(), _cau_do(ten_cau)
    nhac = set(re.findall(r"\w+", _bo_than_ham_va_chuoi(sql))) & (set(Base.metadata.tables) | {"casbin_rule"})
    assert {LAN_XET, "admission_quota_table", "casbin_rule"} <= nhac  # tiền đề: phép dò có thấy tên bảng
    assert nhac - {SO_TREN_GIAY} <= {b for b, _ in _cau_khoa(sql)} == set(mig.BASE_TABLES)


@MOI_CAU
def test_doi_du_bang_nen_truoc_khoa_sau_khoa_va_truoc_khi_xong(ten_cau):
    """Trước khoá để câu lỗi nêu được tên bảng thiếu; sau khoá vì chỉ khi ấy bảng mới không thể bị đổi tên hay dời lược đồ nữa; sau câu quyền
    cuối cùng vì bảng trùng tên vẫn dựng được ở ``pg_catalog`` lúc khối đang chạy. Lần cuối phải hỏi khi đường tìm còn ghim."""
    sql = _cau_do(ten_cau)
    truoc, sau, cuoi = [i.start() for i in re.finditer("ERRCODE = 'QLC49'", sql)]
    khoa = [i.start() for i in re.finditer("EXECUTE format[(]'LOCK TABLE", sql)]
    quyen = max(i.start() for i in re.finditer("(?:INSERT INTO|DELETE FROM|FROM) casbin_rule", sql))
    assert len(khoa) == 9 and truoc < khoa[0] and khoa[-1] < sau < sql.index("WITH expected")
    assert quyen < cuoi < sql.index("set_config('search_path', v_search_path, true)")


@MOI_CAU
def test_moi_lan_doi_bang_nen_deu_hoi_ten_tran_ra_dung_bang_ay(ten_cau):
    sql = _gop(_cau_do(ten_cau))
    assert sql.count("AND r.oid = to_regclass(quote_ident(b.name))") == sql.count("ERRCODE = 'QLC49'") == 3


@MOI_CAU
def test_moi_chieu_la_mot_cau_do(ten_cau):
    """``env.py`` chạy AUTOCOMMIT ⇒ chỉ một câu ``DO`` mới là một giao dịch."""
    sql, dau = _cau_do(ten_cau).strip(), BA_CAU[ten_cau][1]
    assert sql.startswith("DO " + dau) and sql.endswith(dau) and sql.count(dau) == 2


@MOI_CAU
def test_khong_cau_sql_nao_cua_migration_co_dau_gach_nguoc(ten_cau):
    """``_literal`` chỉ nhân đôi dấu nháy ⇒ chữ có dấu gạch ngược sẽ đổi nghĩa khi ``standard_conforming_strings`` tắt."""
    assert chr(92) not in _cau_do(ten_cau)


# ── migration: hạ cấp khi còn dữ liệu ───────────────────────────────────────────────────────────────────────────────────
@CAU_GO
def test_ha_cap_dem_du_bay_loai_du_lieu_duoi_khoa_truoc_khi_go(ten_cau):
    sql = _gop(_cau_do(ten_cau))
    dem = re.findall(r"SELECT count\(\*\) INTO (n_\w+) FROM (\w+) WHERE (.+?);", sql)
    assert [(bang, dieu_kien) for _, bang, dieu_kien in dem] == BAY_LOAI
    assert "IF %s > 0 AND NOT %s THEN" % (" + ".join(b for b, *_ in dem), "true" if ten_cau == "go_co_co" else "false") in sql
    vi_tri = [sql.index("SELECT count(*) INTO %s " % bien) for bien, *_ in dem]
    khoa_bang_moi = sql.index("LOCK TABLE %s IN ACCESS EXCLUSIVE MODE" % SO_TREN_GIAY)
    assert khoa_bang_moi < min(vi_tri) and max(vi_tri) < sql.index("ERRCODE = 'QLC47'") < sql.index("DROP TRIGGER")


def test_khong_co_co_thi_cau_ha_cap_khong_chua_cau_xoa_hay_sua_du_lieu_nao():
    """Cờ quyết định CÂU LỆNH chứ không phải một phép hỏi lúc chạy: thiếu cờ thì không có đường nào trong câu ``DO`` xoá được dữ liệu."""
    ghi = {ten: re.findall(r"\b(?:DELETE FROM|UPDATE|INSERT INTO|TRUNCATE) (\w+)", _bo_than_ham_va_chuoi(_cau_do(ten))) for ten in BA_CAU}
    assert ghi["go"] == ["casbin_rule"]
    assert ghi["go_co_co"] == [LAN_XET, DONG, LUOT, LUOT, LUOT, LUA_CHON, "casbin_rule"]


def test_co_ha_cap_mang_nghia_cho_phep_dung_chu_1():
    mig = _mig()
    assert mig.DOWNGRADE_FLAG == "S2_LOCK_DOWNGRADE_DROP_DATA_ENABLED"
    assert 'drop_data=os.environ.get(DOWNGRADE_FLAG) == "1"' in inspect.getsource(mig.downgrade)


def test_trigger_cu_tat_de_xoa_deu_duoc_bat_lai_sau_cau_xoa_cuoi():
    """Quên bật lại một cái thì phép so sau khi gỡ thấy nó còn tắt và lùi trọn: hạ cấp không bao giờ xong."""
    mig = _mig()
    cau, n = mig._purge_statements(), len(mig.PURGE_PAUSED_TRIGGERS)
    tat = [re.fullmatch(r"ALTER TABLE (\w+) DISABLE TRIGGER (\w+)", c).groups() for c in cau[:n]]
    bat = [re.fullmatch(r"ALTER TABLE (\w+) ENABLE TRIGGER (\w+)", c).groups() for c in cau[-n:]]
    assert tat == bat == list(mig.PURGE_PAUSED_TRIGGERS) and cau[n:-n] == mig.PURGE_DATA
    assert {ten for _, ten in tat} <= set(TRIGGER_CU)
    assert "TRIGGER trg_" not in " ".join(mig.PURGE_DATA)


# ── migration: mã lỗi và câu lỗi ────────────────────────────────────────────────────────────────────────────────────────
def test_sqlstate_moi_chi_dung_o_tep_cua_s2():
    mig = _mig()
    cua_migration = (
        mig.SQLSTATE_CASBIN_COUNT, mig.SQLSTATE_DOWNGRADE_DATA_PRESENT, mig.SQLSTATE_HALF_INSTALLED, mig.SQLSTATE_BASE_MISSING,
        mig.SQLSTATE_INSTALL_MISMATCH,
    )
    assert cua_migration == ("QLC46", "QLC47", "QLC48", "QLC49", "QLC50")
    co = {}
    for thu_muc in ("app", "alembic"):
        for p in (GOC / thu_muc).rglob("*.py"):
            for ma in re.findall(r"['\"](QLC(?:3[6-9]|4[5-9]|50))['\"]", p.read_text(encoding="utf-8")):
                co.setdefault(ma, set()).add(p.relative_to(GOC).as_posix())
    assert co == {
        **{ma: {TEP_DDL, TEP_MIGRATION} for ma in ("QLC36", "QLC37", "QLC38", "QLC39", "QLC45")},
        **{ma: {TEP_MIGRATION} for ma in cua_migration},
    }


@pytest.mark.parametrize(
    "ma, lop, chu",
    [
        ("55P03", "UpgradeLockTimeout", "chờ khoá quá 10s. Câu DO đã rollback trọn"),
        ("QLC47", "S2LockDataPresent", "còn dữ liệu của bước khoá (cái lệch). Không gỡ gì."),
        ("QLC48", "S2LockHalfInstalled", "Lệch: cái lệch."),
        ("QLC49", "S2LockBaseMissing", "Tên: cái lệch."),
        ("QLC50", "S2LockInstallMismatch", "trước khi hoàn tác: cái lệch."),
        ("23505", "NoneType", "None"),
    ],
)
def test_loi_noi_ro_diem_dung_va_ke_ten_cai_lech(ma, lop, chu):
    loi = _mig()._known_error(SimpleNamespace(orig=SimpleNamespace(sqlstate=ma, detail="cái lệch")), "Nâng cấp")
    assert (type(loi).__name__, chu in str(loi)) == (lop, True)


@pytest.mark.parametrize(
    "chieu, duoi",
    [
        ("Nâng cấp", "Lệch lúc kiểm, trước khi hoàn tác: table x."),
        ("Hạ cấp", "Còn lại hoặc khác bản cũ lúc kiểm, trước khi hoàn tác: table x."),
    ],
)
def test_loi_huy_sau_khi_doi_noi_ro_da_hoan_tac(chieu, duoi):
    """Câu lỗi chỉ nói điều khối biết chắc (cùng lẽ với ca của S1): giao dịch đã rollback, và cái lệch là lúc kiểm chứ không phải bây giờ."""
    chu = str(_mig()._known_error(SimpleNamespace(orig=SimpleNamespace(sqlstate="QLC50", detail="table x")), chieu))
    assert "Giao dịch của khối DO đã bị rollback" in chu and chu.endswith(duoi)
    assert not [c for c in ("không để lại gì", "như trước", "toàn bộ") if c in chu]


# ── migration: ba dòng quyền ────────────────────────────────────────────────────────────────────────────────────────────
def test_casbin_migration_bang_mau():
    """Mẫu (dựng CSDL thử) sinh ĐÚNG các dòng migration chép cứng (dựng CSDL thật)."""
    assert set(_mig().CASBIN_POLICIES) == {("role:officer", o, a, "allow") for o, a in BA_ROUTE}


def test_casbin_cau_chen_cau_dem_cau_go_khop_danh_sach_dong():
    mig = _mig()
    chen = [re.search(r"SELECT 'p', '([^']+)', '([^']+)', '([^']+)', '([^']+)', '([^']+)', now\(\)", c) for c in mig.CASBIN_INSERTS]
    assert [r.groups()[:4] for r in chen] == list(mig.CASBIN_POLICIES)
    assert {r.group(5) for r in chen} == {mig.CASBIN_TEMPLATE_ID}
    assert re.findall(r"\('(/api/[^']+)', '([A-Z]+)'\)", mig.CASBIN_CHECK[0]) == [p[1:3] for p in mig.CASBIN_POLICIES]
    assert "n_casbin <> %d" % len(mig.CASBIN_POLICIES) in mig.CASBIN_CHECK[1]
    assert mig.CASBIN_DELETE == ("DELETE FROM casbin_rule WHERE ptype = 'p' AND template_id = '%s'" % mig.CASBIN_TEMPLATE_ID,)
