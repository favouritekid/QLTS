# -*- coding: utf-8 -*-
"""S2 "Ban thư ký quyết, Admin điều chỉnh, rồi khoá" — migration ``s2lock20261229`` trên PostgreSQL THẬT (CSDL dùng một lần). Khuôn và
helper: ``test_s1_migration.py``.

CSDL trước nâng cấp = ``create_all()`` của model HIỆN TẠI rồi gỡ ĐÚNG phần S2 (``GO_S2_LOCK``, khoá bằng ``DROP_STATEMENTS`` ở
``tests/unit/test_s2_khoa_ddl_lockin.py``) ⇒ ở ``kpihist20261227``, kể cả chữ cũ của bốn CHECK và hai hàm.

Hai cách chạy:

* qua ĐÚNG ``alembic`` (tiến trình con): đường đi thật, gồm phiên bản, cờ, tên lỗi, dữ liệu, đi tiếp qua ``s1list20261223``;
* chạy thẳng câu ``DO`` trong một giao dịch LUÔN LÙI (:func:`_lui`): các bảng nhiều ca. Mỗi ca phá ĐÚNG một thứ rồi xem khối trả lời gì; ca sau
  không thấy dấu vết của ca trước, nên một CSDL đo được cả bảng. Lệch thì phép so nêu đúng tên ca.
"""
import contextlib
import importlib.util
import json
import re
from types import SimpleNamespace

import asyncpg
import pytest
import pytest_asyncio

from tests.integration import test_s1_migration as s1
from tests.integration.test_gd2a_migration import GO_S2_LOCK, GOC, _create_all, _phien_ban, _tao_db, _url, _xoa_db
from tests.integration.test_kpi_history_migration import _don_vi, _em, _nguoi
from tests.unit.test_s2_khoa_ddl_lockin import (
    COT_MOI,
    DANH_SACH,
    DONG,
    HAM_MOI,
    HAM_THAY_CHU,
    LAN_XET,
    LUA_CHON,
    LUOT,
    SAU_BANG,
    SO_TREN_GIAY,
    TRIGGER,
    TRIGGER_CU,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

TRUOC = "kpihist20261227"
SAU = "s2lock20261229"
CO = "S2_LOCK_DOWNGRADE_DROP_DATA_ENABLED"
#: Sáu bảng của lần xét, và hai bảng chỉ thêm một trigger: bảng chỉ tiêu, bảng học vụ.
TAM_BANG = [*SAU_BANG, "admission_quota_table", "offering_academic_info"]
NAM_BANG_CU = [LAN_XET, LUOT, DONG, DANH_SACH, LUA_CHON]
HAM = sorted(h.split("(")[0] for h in HAM_MOI + HAM_THAY_CHU)
#: Cột mới mang giá trị khác NULL ở hàng ghi từ trước.
MAC_DINH = {(DONG, "seat_ties"): {}, (DANH_SACH, "removed_as_mistake"): False}
BANG_DIEM = "dòng kết quả có số chỗ của nhóm bằng điểm"
DAU_MO_KHOA = "lần xét có dấu mở khoá"
#: Bảy loại dữ liệu mà bản cũ không giữ được, đúng thứ tự trong câu lỗi.
BAY_LOAI = (
    "lần xét đang khoá", DAU_MO_KHOA, "lượt đề xuất hoặc lượt khoá", "lựa chọn loại mới", "dòng số trên giấy", "dấu đưa nhầm", BANG_DIEM,
)
CHIEU = pytest.mark.parametrize("chieu", ["nang", "ha"])


def _mig():
    """Mỗi lần gọi là một bản nạp MỚI: ca nào sửa hằng của nó thì chỉ bản ấy đổi."""
    spec = importlib.util.spec_from_file_location(
        "_s2_mig_tich_hop", GOC / "alembic" / "versions" / "s2lock20261229_review_session_lock.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _khoi(mig, chieu) -> str:
    return mig._upgrade_sql() if chieu == "nang" else mig._downgrade_sql(drop_data=False)


async def _alembic(ten, lenh, dich, co=None):
    return await s1._alembic(ten, lenh, dich, co=co, ten_co=CO)


async def _nang(ten):
    rc, out = await _alembic(ten, "upgrade", SAU)
    assert rc == 0, out[-3000:]


async def _luoc_do(k):
    """Lược đồ THẬT của tám bảng, đọc theo cách khác với phép so của chính migration; kèm THỨ TỰ cột."""
    ra = await s1._luoc_do(k, TAM_BANG, HAM, SO_TREN_GIAY + "_id_seq")
    thu_tu = await k.fetch(
        "SELECT attrelid::regclass::text, attname FROM pg_attribute WHERE attrelid::regclass::text = ANY($1) AND attnum > 0 "
        "AND NOT attisdropped ORDER BY 1, attnum",
        TAM_BANG,
    )
    ra["thứ tự cột"] = [tuple(r) for r in thu_tu]
    return ra


async def _hang(k, bang=NAM_BANG_CU):
    """Mọi hàng, kèm ``xmin``: số ấy đổi nghĩa là hàng đã bị ghi lại, dù giá trị không đổi."""
    ra = {}
    for b in bang:
        ds = await k.fetch("SELECT t.id, t.xmin::text, to_jsonb(t)::text FROM %s t ORDER BY t.id" % b)
        ra[b] = [(r[0], r[1], json.loads(r[2])) for r in ds]
    return ra


async def _dong_quyen(k):
    """Mọi dòng của ba route, kể cả dòng trùng và dòng không mang dấu của migration."""
    p = _mig().CASBIN_POLICIES
    ds = await k.fetch(
        "SELECT v0, v1, v2, v3 FROM casbin_rule WHERE ptype = 'p' AND v1 || ' ' || v2 = ANY($1) ORDER BY 2, 3",
        [obj + " " + act for _, obj, act, _ in p],
    )
    return [tuple(r) for r in ds]


@contextlib.asynccontextmanager
async def _lui(k):
    """Giao dịch LUÔN lùi khi ra (lồng nhau thì là điểm lưu)."""
    gd = k.transaction()
    await gd.start()
    try:
        yield
    finally:
        await gd.rollback()


async def _chay(k, khoi):
    """``None`` nếu khối chạy xong, không thì ``(SQLSTATE, DETAIL)``."""
    try:
        async with k.transaction():
            await k.execute(khoi)
    except asyncpg.PostgresError as e:
        return e.sqlstate, e.detail
    return None


async def _thu(k, khoi, pha):
    """Phá rồi chạy khối, xong lùi cả hai."""
    async with _lui(k):
        await k.execute(pha)
        return await _chay(k, khoi)


@pytest_asyncio.fixture
async def csdl_truoc_s2():
    """CSDL ở phiên bản ``kpihist20261227``: lược đồ model hiện tại trừ ĐÚNG phần S2."""
    ten = await _tao_db()
    try:
        await _create_all(ten)
        ket_noi = await asyncpg.connect(_url(ten, "postgresql"))
        try:
            for s in GO_S2_LOCK:
                await ket_noi.execute(s)
            await ket_noi.execute(
                "CREATE TABLE alembic_version (version_num varchar(32) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
            )
            await ket_noi.execute("INSERT INTO alembic_version VALUES ($1)", TRUOC)
        finally:
            await ket_noi.close()
        yield ten
    finally:
        await _xoa_db(ten)


@pytest_asyncio.fixture
async def k(csdl_truoc_s2):
    ket_noi = await asyncpg.connect(_url(csdl_truoc_s2, "postgresql"))
    try:
        yield ket_noi
    finally:
        await ket_noi.close()


# ── dữ liệu giả ─────────────────────────────────────────────────────────────────────────────────────────────────────────
#: Dòng có nguyện vọng được xếp: mã nguyện vọng = mã hồ sơ, mã băm suy từ mã hồ sơ. Hai chỗ ``%s``: cột và giá trị thêm của dòng lượt khoá.
CHEN_DONG = (
    "INSERT INTO admission_review_row (run_id, profile_id, profile_status, tab, considered_choice_id, considered_display_order, "
    "considered_offering_academic_info_id, considered_offering_id, considered_admission_path_id, review_total, floor_score, rank_in_major, "
    "within_seats, ethnic_priority_state, per_choice, row_hash%s) SELECT $1, x.em, 'submitted', 'auto', x.em, 1, 1, 1, 1, 18.5, 15, 1, true, "
    "'not_applicable', jsonb_build_array(jsonb_build_object('choice_id', x.em, 'offering_academic_info_id', 1, 'offering_id', 1, "
    "'admission_path_id', 1, 'review_total', 18.5, 'status', 'passed_floor')), lpad(to_hex(x.em), 64, '0')%s "
    "FROM (SELECT $2::integer AS em) x"
)
DONG_LUOT_KHOA = (
    ", outcome, decision_source, selection_ids, final_choice_id, final_offering_academic_info_id, final_offering_id, final_admission_path_id, "
    "final_review_total",
    ", 'admitted', 'machine', '{}', x.em, 1, 1, 1, 18.5",
)


async def _luot(k, lan_xet, nguoi, em, *, pham_vi="list", loai="evaluate", dua_vao=None, moc=None):
    """Một lượt ĐÃ XONG, mỗi em một dòng. Lượt kiểm chỉ nhắc cột cũ nên ghi được trên cả hai lược đồ."""
    moi = loai != "evaluate"
    rid = await k.fetchval(
        "INSERT INTO admission_review_run (session_id, kind, status, rule_version, requested_by_user_id, started_at, inputs%s) "
        "VALUES ($1, $2, 'running', 'gd2b-2', $3, now(), jsonb_build_object('academic_year', 2026, 'scope_kind', $4::text)%s) RETURNING id"
        % ((", based_on_run_id, selection_cutoff_id", ", $5, $6") if moi else ("", "")),
        lan_xet, loai, nguoi, pham_vi, *((dua_vao, moc) if moi else ()),
    )
    for e in em:
        await k.execute(CHEN_DONG % (DONG_LUOT_KHOA if loai == "lock" else ("", "")), rid, e)
    await k.execute(
        "UPDATE admission_review_run SET status = 'done', finished_at = now(), duration_ms = 5, summary = '{}', quota_view = '{}' WHERE id = $1",
        rid,
    )
    return rid


async def _chon(k, lan_xet, luot, em, nguoi, loai, thay=None, ly_do=None):
    return await k.fetchval(
        "INSERT INTO admission_review_selection (session_id, academic_year, profile_id, kind, choice_id, based_on_run_id, "
        "based_on_row_hash, decided_by_user_id, note, supersedes_id) "
        "VALUES ($1, 2026, $2, $3, $2, $4, lpad(to_hex($2::integer), 64, '0'), $5, $6, $7) RETURNING id",
        lan_xet, em, loai, luot, nguoi, ly_do, thay,
    )


async def _du_lieu(k):
    """Dữ liệu mà bản CŨ ghi được, đủ mọi bảng: lần xét năm, hai lần xét danh sách, một lần xét đã huỷ; em đang có và em đã bỏ; lượt kiểm và
    dòng; chuỗi lựa chọn hai loại khác nhau."""
    u, dot = await s1._nen(k)
    d = SimpleNamespace(u=u, u2=await _nguoi(k, "s2_mig_hai"))
    don_vi = await _don_vi(k)
    d.em = [
        await k.fetchval(
            "INSERT INTO admission_profile (lead_id, academic_year, status, applied_rules, created_at, updated_at) "
            "VALUES ($1, 2026, 'submitted', '{}', now(), now()) RETURNING id",
            await _em(k, don_vi),
        )
        for _ in range(4)
    ]
    await k.execute("SELECT set_config('qlts.review_scope_aware', '1', false)")
    d.nam = await s1._lan_xet_cu(k, u, dot, 1)
    d.ds, d.ds2, huy = [await s1._lan_xet_danh_sach(k, u, dot, so) for so in (2, 3, 4)]
    dong = [
        await k.fetchval(
            "INSERT INTO admission_review_session_member (session_id, academic_year, profile_id, added_by_user_id) "
            "VALUES ($1, 2026, $2, $3) RETURNING id",
            sid, e, u,
        )
        for sid, e in (*((d.ds, e) for e in d.em), (d.ds2, d.em[1]))
    ]
    d.da_bo = dong[2]
    await k.execute(
        "UPDATE admission_review_session_member SET removed_at = now(), removed_by_user_id = $2, remove_reason = 'Lý do thử' WHERE id = $1",
        d.da_bo, u,
    )
    await _luot(k, d.nam, u, d.em, pham_vi="year")
    d.luot, d.luot2 = await _luot(k, d.ds, u, d.em), await _luot(k, d.ds2, u, d.em[1:2])
    a = await _chon(k, d.ds, d.luot, d.em[0], u, "admit_over_major_quota")
    d.cuoi_em0 = await _chon(k, d.ds, d.luot, d.em[0], u, "consider_next_choice", thay=a)
    d.cuoi_em1 = await _chon(k, d.ds, d.luot, d.em[1], u, "exclude_this_session", ly_do="Lý do thử")
    await k.execute(
        "UPDATE admission_review_session SET status = 'cancelled', cancelled_by_user_id = $2, cancelled_at = now(), "
        "cancel_reason = 'Lý do thử', version = version + 1 WHERE id = $1",
        huy, u,
    )
    return d


async def _khoa_thang(k, lan_xet, luot, nguoi):
    """Đặt lần xét về ``locked`` KHÔNG qua trigger: ca hạ cấp chỉ cần dữ liệu ấy có mặt (CHECK vẫn chạy). Luật khoá đo ở ca kiểm khác."""
    async with k.transaction():
        await k.execute("SET LOCAL session_replication_role = replica")
        xong = await k.execute(
            "UPDATE admission_review_session SET status = 'locked', lock_run_id = $2, locked_by_user_id = $3, locked_at = now() WHERE id = $1",
            lan_xet, luot, nguoi,
        )
        await k.execute("SET LOCAL session_replication_role = origin")
    assert xong == "UPDATE 1"


async def _dau_mo_khoa_thang(k, lan_xet, nguoi):
    """Dấu mở khoá mà không có lượt khoá nào: trigger không cho ghi, nên ghi KHÔNG qua trigger (CHECK vẫn chạy)."""
    async with k.transaction():
        await k.execute("SET LOCAL session_replication_role = replica")
        xong = await k.execute(
            "UPDATE admission_review_session SET unlocked_by_user_id = $2, unlocked_at = now(), unlock_reason = 'Lý do thử' WHERE id = $1",
            lan_xet, nguoi,
        )
        await k.execute("SET LOCAL session_replication_role = origin")
    assert xong == "UPDATE 1"


async def _so_tren_giay(k, lan_xet, nguoi, nganh, so):
    await k.execute(
        "INSERT INTO admission_review_session_cap (session_id, major_label, max_admissions, updated_by_user_id) VALUES ($1, $2, $3, $4)",
        lan_xet, nganh, so, nguoi,
    )


async def _so_cho_bang_diem(k, luot, em):
    """Số chỗ của nhóm bằng điểm ở một dòng của lượt kiểm. Dòng kết quả bất biến nên ghi KHÔNG qua trigger."""
    async with k.transaction():
        await k.execute("SET LOCAL session_replication_role = replica")
        xong = await k.execute(
            "UPDATE admission_review_row SET seat_ties = '{\"major_quota\": {\"seats\": 1, \"tied\": 2}}' WHERE run_id = $1 AND profile_id = $2",
            luot, em,
        )
        await k.execute("SET LOCAL session_replication_role = origin")
    assert xong == "UPDATE 1"


async def _dua_nham(k, dong):
    xong = await k.execute("UPDATE admission_review_session_member SET removed_as_mistake = true WHERE id = $1", dong)
    assert xong == "UPDATE 1"


# ── nâng cấp ─────────────────────────────────────────────────────────────────────────────────────────────────────────────
async def test_nang_cap_luoc_do_bang_luoc_do_dung_tu_model(csdl_truoc_s2, k):
    """Phép khoá "migration = model" trên lược đồ THẬT của cả sáu bảng (và trigger trên hai bảng kia). Model luôn mang trạng thái head ⇒ nâng
    tới đúng bản này rồi nâng nốt tới head mới so."""
    assert await k.fetchval("SELECT to_regclass($1)", SO_TREN_GIAY) is None  # tiền đề: đã gỡ thật
    await _nang(csdl_truoc_s2)
    assert await _phien_ban(k) == SAU
    rc, out = await _alembic(csdl_truoc_s2, "upgrade", "head")
    assert rc == 0, out[-3000:]
    ten_mau = await _tao_db()
    try:
        await _create_all(ten_mau)
        km = await asyncpg.connect(_url(ten_mau, "postgresql"))
        try:
            mau = await _luoc_do(km)
        finally:
            await km.close()
    finally:
        await _xoa_db(ten_mau)
    that = await _luoc_do(k)
    for phan in mau:
        assert that[phan] == mau[phan], phan
    assert {c[0] for c in mau["cột"]} == set(TAM_BANG) and len(mau["hàm"]) == 8, "tiền đề: CSDL mẫu có phần S2"


async def test_du_lieu_co_san_khong_doi_hang_nao(csdl_truoc_s2, k):
    await _du_lieu(k)
    truoc = await _hang(k)
    await _nang(csdl_truoc_s2)
    sau, moi = await _hang(k), {}
    for bang, hang in sau.items():
        for _, _, cot in hang:
            for ten, *_ in COT_MOI.get(bang, ()):
                moi.setdefault((bang, ten), []).append(cot.pop(ten))
    assert sau == truoc and all(truoc.values())  # tiền đề: bảng nào cũng có hàng
    assert {o: [v for v in gia_tri if v != MAC_DINH.get(o)] for o, gia_tri in moi.items() if gia_tri != [MAC_DINH.get(o)] * len(gia_tri)} == {}


async def test_trigger_song_sau_nang_cap(k):
    """Tạo thẳng một lần xét đã khoá ⇒ CSDL từ chối (trigger do MIGRATION dựng, không phải ``create_all``)."""
    u, dot = await s1._nen(k)
    await k.execute(_mig()._upgrade_sql())
    chen = (
        "INSERT INTO admission_review_session (academic_year, admission_round_id, seq_no, created_by_user_id, scope_kind, status) "
        "VALUES (2026, %d, 1, %d, 'list', '%s')"
    )
    assert await _chay(k, chen % (dot, u, "locked")) == ("QLC36", None)
    assert await _chay(k, chen % (dot, u, "draft")) is None


async def test_ba_dong_quyen_moi_dong_dung_mot_lan_du_may_da_co_san_mot_dong(k):
    """Ứng dụng mới khởi động trước, tự nạp mẫu ⇒ máy đã có sẵn một trong ba dòng, không mang dấu của migration. Hạ cấp để lại dòng ấy."""
    mig = _mig()
    can = sorted(mig.CASBIN_POLICIES, key=lambda p: p[1:3])
    await k.execute("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', $1, $2, $3, $4)", *can[1])
    await k.execute(mig._upgrade_sql())
    assert await _dong_quyen(k) == can
    await k.execute(mig._downgrade_sql(drop_data=False))
    assert await _dong_quyen(k) == [can[1]]


async def test_chay_lai_nang_cap_bu_dong_quyen_thieu(k):
    mig = _mig()
    await k.execute(mig._upgrade_sql())
    await k.execute("DELETE FROM casbin_rule WHERE v1 = $1 AND v2 = $2", *mig.CASBIN_POLICIES[-1][1:3])
    assert len(await _dong_quyen(k)) == 2  # tiền đề
    await k.execute(mig._upgrade_sql())
    assert len(await _dong_quyen(k)) == 3


async def test_dong_quyen_bi_nuot_thi_lui_tron(k):
    """Câu chèn "thành công" chưa chứng minh dòng quyền có mặt: đếm lại, lệch thì phần lược đồ vừa cài cũng lùi theo."""
    truoc = await _luoc_do(k)
    await k.execute(
        "CREATE FUNCTION nuot() RETURNS trigger AS $$ BEGIN IF NEW.v2 = 'GET' THEN RETURN NULL; END IF; RETURN NEW; END $$ LANGUAGE plpgsql; "
        "CREATE TRIGGER nuot BEFORE INSERT ON casbin_rule FOR EACH ROW EXECUTE FUNCTION nuot()"
    )
    assert await _chay(k, _mig()._upgrade_sql()) == ("QLC46", None)
    assert await _luoc_do(k) == truoc and await _dong_quyen(k) == []


# ── câu DO đã xong, phiên bản chưa kịp ghi ───────────────────────────────────────────────────────────────────────────────
async def test_chay_lai_nang_cap_khi_da_cai_ma_chua_ghi_phien_ban(csdl_truoc_s2, k):
    """Giữa hai lần chạy, ứng dụng mới đã kịp ghi dữ liệu của bước khoá ⇒ dữ liệu ấy còn nguyên."""
    await _nang(csdl_truoc_s2)
    d = await _du_lieu(k)
    await _so_tren_giay(k, d.ds, d.u, "Ngành giả", 5)
    await _dua_nham(k, d.da_bo)
    truoc = await _luoc_do(k), await _hang(k, SAU_BANG)
    await s1._dat_phien_ban(k, TRUOC)
    await _nang(csdl_truoc_s2)
    assert await _phien_ban(k) == SAU and (await _luoc_do(k), await _hang(k, SAU_BANG)) == truoc


async def test_chay_lai_ha_cap_khi_da_go_ma_chua_ghi_phien_ban(csdl_truoc_s2, k):
    mig = _mig()
    truoc = await _luoc_do(k)
    for khoi in (mig._upgrade_sql(), mig._downgrade_sql(drop_data=False)):
        await k.execute(khoi)
    await s1._dat_phien_ban(k, SAU)
    rc, out = await _alembic(csdl_truoc_s2, "downgrade", TRUOC)
    assert rc == 0, out[-3000:]
    assert await _phien_ban(k) == TRUOC and await _luoc_do(k) == truoc


# ── dở dang: dừng, nêu tên cái lệch ──────────────────────────────────────────────────────────────────────────────────────
async def _cau_bo(k, loai, ten) -> str:
    """Câu gỡ một đối tượng khỏi CSDL đã cài. Chỉ mục của UNIQUE / khoá chính chỉ đi cùng ràng buộc của nó."""
    if loai in ("table", "sequence", "function"):
        return "DROP %s %s CASCADE" % (loai, ten)
    if loai == "column":
        return "ALTER TABLE %s DROP COLUMN %s CASCADE" % tuple(ten.split("."))
    if loai == "trigger":
        return "DROP TRIGGER %s ON %s" % (ten, {**TRIGGER, **TRIGGER_CU}[ten][0])
    bang = await k.fetchval("SELECT conrelid::regclass::text FROM pg_constraint WHERE conname = $1", ten)
    return "DROP INDEX %s" % ten if bang is None else "ALTER TABLE %s DROP CONSTRAINT %s CASCADE" % (bang, ten)


@CHIEU
async def test_thieu_bat_ky_doi_tuong_nao_thi_dung_va_neu_ten_no(k, chieu):
    """Đi HẾT bảng định nghĩa, gỡ từng cái khỏi CSDL đã cài. Phép so sót một cái thì CSDL thiếu đúng cái ấy vẫn được coi là đủ."""
    mig = _mig()
    await k.execute(mig._upgrade_sql())
    khoi, sai = _khoi(mig, chieu), {}
    for loai, ten, _ in mig.EXPECTED_OBJECTS:
        kq = await _thu(k, khoi, await _cau_bo(k, loai, ten))
        if kq is None or kq[0] != "QLC48" or "%s %s: thiếu" % (loai, ten) not in kq[1].split("; "):
            sai[loai + " " + ten] = kq
    assert sai == {}


def _lam_hong(mig) -> dict:
    """Ca ⇒ ``(câu phá, đối tượng)``: đối tượng vẫn còn TÊN, chỉ định nghĩa đã khác hoặc không còn hiệu lực."""
    khoa_nam = "admission_review_take_year_lock(integer, text)"
    day_so = SO_TREN_GIAY + "_id_seq"
    (trang_thai_cu,) = [c for c in mig.DROP_STATEMENTS if "ADD CONSTRAINT ck_admission_review_session_status" in c]
    return {
        "trigger_bi_tat": (
            "ALTER TABLE admission_review_run DISABLE TRIGGER trg_admission_review_run_lock_guard",
            "trigger trg_admission_review_run_lock_guard",
        ),
        "trigger_chi_chay_o_ban_sao": (
            "ALTER TABLE admission_quota_table ENABLE REPLICA TRIGGER trg_admission_quota_table_unlock_guard",
            "trigger trg_admission_quota_table_unlock_guard",
        ),
        # Hàm của trigger này là hàm S2 thay chữ: tắt nó thì thân hàm đúng từng ký tự mà luật mới không chạy.
        "trigger_cu_bi_tat": (
            "ALTER TABLE admission_review_selection DISABLE TRIGGER trg_admission_review_selection_guard",
            "trigger trg_admission_review_selection_guard",
        ),
        "trigger_cu_thieu_mot_su_kien": (
            s1._thay_trigger("trg_admission_review_run_guard", LUOT, "BEFORE INSERT OR DELETE", "admission_review_run_guard"),
            "trigger trg_admission_review_run_guard",
        ),
        "trigger_goi_ham_khac": (
            s1._thay_trigger("trg_admission_review_row_outcome_guard", DONG, "BEFORE INSERT", "admission_review_run_lock_guard"),
            "trigger trg_admission_review_row_outcome_guard",
        ),
        "trigger_thieu_mot_su_kien": (
            s1._thay_trigger("trg_admission_review_session_lock_guard", LAN_XET, "BEFORE UPDATE", "admission_review_session_lock_guard"),
            "trigger trg_admission_review_session_lock_guard",
        ),
        "trigger_bot_dieu_kien": (  # nới cho học vụ chưa có chỉ tiêu thì người cấu hình học phí bị chặn vô cớ
            s1._thay_trigger(
                "trg_offering_academic_info_quota_lock_guard", "offering_academic_info", "BEFORE DELETE OR UPDATE OF id",
                "chan_sua_nhom_chi_tieu_khi_bang_khoa",
            ),
            "trigger trg_offering_academic_info_quota_lock_guard",
        ),
        "trigger_cu_thieu_mot_cot": (
            s1._thay_trigger(
                "trg_chan_sua_chi_tieu_nganh_khi_bang_khoa", "offering_academic_info",
                "BEFORE INSERT OR UPDATE OF annual_admission_quota, academic_year", "chan_sua_chi_tieu_nganh_khi_bang_khoa",
            ),
            "trigger trg_chan_sua_chi_tieu_nganh_khi_bang_khoa",
        ),
        "ham_rong_ruot": (
            "CREATE OR REPLACE FUNCTION admission_review_row_outcome_guard() RETURNS TRIGGER AS $$ BEGIN RETURN NEW; END; $$ LANGUAGE plpgsql",
            "function admission_review_row_outcome_guard()",
        ),
        "ham_co_tham_so_mac_dinh": (
            mig.SQL_FN_TAKE_YEAR_LOCK.replace("p_errcode text)", "p_errcode text DEFAULT 'QLC36')"), "function " + khoa_nam,
        ),
        "ham_bo_qua_khi_tham_so_trong": ("ALTER FUNCTION %s STRICT" % khoa_nam, "function " + khoa_nam),
        "ham_chay_quyen_chu": (
            "ALTER FUNCTION admission_review_session_lock_guard() SECURITY DEFINER", "function admission_review_session_lock_guard()",
        ),
        "ham_mang_cau_hinh_rieng": (
            "ALTER FUNCTION admission_review_session_cap_guard() SET lock_timeout = '1s'", "function admission_review_session_cap_guard()",
        ),
        "ham_doc_anh_chup_cu": (
            "ALTER FUNCTION admission_quota_table_unlock_guard() STABLE", "function admission_quota_table_unlock_guard()",
        ),
        "ham_lua_chon_con_chu_cu": (mig.OLD_SQL_FN_SELECTION_GUARD, "function admission_review_selection_guard()"),
        "ham_danh_sach_con_chu_cu": (mig.OLD_SQL_FN_MEMBER_GUARD, "function admission_review_session_member_guard()"),
        "check_con_chu_cu": (trang_thai_cu, "constraint ck_admission_review_session_status"),
        "check_chua_kiem_du_lieu_cu": (
            s1._thay_check("ck_admission_review_session_locked_scope", "CHECK (status <> 'locked' OR scope_kind = 'list') NOT VALID", LAN_XET),
            "constraint ck_admission_review_session_locked_scope",
        ),
        "check_noi_ra": (
            s1._thay_check(
                "ck_admission_review_row_decision_source",
                "CHECK (decision_source IS NULL OR decision_source = 'machine' OR decision_source = 'secretary' OR decision_source = 'admin' "
                "OR decision_source = 'khac')",
                DONG,
            ),
            "constraint ck_admission_review_row_decision_source",
        ),
        "khoa_ngoai_xoa_lan": (
            s1._thay_check(
                "fk_admission_review_session_cap_session",
                "FOREIGN KEY (session_id) REFERENCES admission_review_session (id) ON DELETE CASCADE", SO_TREN_GIAY,
            ),
            "constraint fk_admission_review_session_cap_session",
        ),
        "khoa_ngoai_bi_tat": (
            "UPDATE pg_trigger SET tgenabled = 'D' WHERE tgconstraint = "
            "(SELECT oid FROM pg_constraint WHERE conname = 'fk_admission_review_run_based_on')",
            "constraint fk_admission_review_run_based_on",
        ),
        "chi_muc_hong": (
            "UPDATE pg_index SET indisvalid = false WHERE indexrelid = to_regclass('ix_admission_review_row_admitted_profile')",
            "index ix_admission_review_row_admitted_profile",
        ),
        "chi_muc_mat_dieu_kien": (
            "DROP INDEX ix_admission_review_row_admitted_profile; "
            "CREATE INDEX ix_admission_review_row_admitted_profile ON admission_review_row (profile_id)",
            "index ix_admission_review_row_admitted_profile",
        ),
        "bang_bat_loc_theo_dong": ("ALTER TABLE admission_review_session_cap ENABLE ROW LEVEL SECURITY", "table " + SO_TREN_GIAY),
        "cot_doi_mac_dinh": (
            "ALTER TABLE admission_review_session_member ALTER COLUMN removed_as_mistake SET DEFAULT true",
            "column admission_review_session_member.removed_as_mistake",
        ),
        "cot_doi_kieu": (
            "ALTER TABLE admission_review_row ALTER COLUMN final_review_total TYPE numeric(6, 2)",
            "column admission_review_row.final_review_total",
        ),
        "cot_cho_phep_trong": ("ALTER TABLE admission_review_row ALTER COLUMN seat_ties DROP NOT NULL", "column admission_review_row.seat_ties"),
        "cot_doi_cach_so_chu": (
            'ALTER TABLE admission_review_session_cap ALTER COLUMN major_label TYPE varchar(255) COLLATE "C"',
            "column admission_review_session_cap.major_label",
        ),
        "cot_tu_sinh": (  # biểu thức in ra y hệt giá trị mặc định
            "ALTER TABLE admission_review_row DROP COLUMN seat_ties; "
            "ALTER TABLE admission_review_row ADD COLUMN seat_ties jsonb GENERATED ALWAYS AS ('{}') STORED NOT NULL, "
            "ADD CONSTRAINT ck_admission_review_row_seat_ties CHECK (jsonb_typeof(seat_ties) = 'object')",
            "column admission_review_row.seat_ties",
        ),
        "cot_tu_tang": (
            "ALTER TABLE admission_review_session_cap ALTER COLUMN max_admissions ADD GENERATED BY DEFAULT AS IDENTITY",
            "column admission_review_session_cap.max_admissions",
        ),
        # Mặc định của cột ``id`` chỉ in TÊN dãy số ⇒ ba ca này chữ của mặc định y nguyên.
        "day_so_bi_thay_bang_bang_thuong": (
            f"ALTER TABLE {SO_TREN_GIAY} ALTER COLUMN id DROP DEFAULT; DROP SEQUENCE {day_so}; CREATE TABLE {day_so} (last_value bigint); "
            f"ALTER TABLE {SO_TREN_GIAY} ALTER COLUMN id SET DEFAULT nextval('{day_so}')",
            "sequence " + day_so,
        ),
        "day_so_khong_con_thuoc_cot": ("ALTER SEQUENCE %s OWNED BY NONE" % day_so, "sequence " + day_so),
        "day_so_quay_vong": ("ALTER SEQUENCE %s CYCLE" % day_so, "sequence " + day_so),
    }


@CHIEU
async def test_doi_tuong_con_ten_ma_khac_dinh_nghia_thi_dung_va_neu_dung_no(k, chieu):
    """Đếm theo tên thì vẫn "đủ" trong khi hàng rào đã mất. Câu lỗi nêu đúng MỘT cái lệch."""
    mig = _mig()
    await k.execute(mig._upgrade_sql())
    bang, khoi = _lam_hong(mig), _khoi(mig, chieu)
    co = {ca: await _thu(k, khoi, pha) for ca, (pha, _) in bang.items()}
    assert co == {ca: ("QLC48", ten + ": khác định nghĩa") for ca, (_, ten) in bang.items()}


@CHIEU
async def test_ban_cu_lech_mot_chu_thi_dung_khong_cai(k, chieu):
    """Sáu đối tượng bị thay phải đang ĐÚNG chữ cũ. Sai thì ai đó đã sửa tay: đè chữ mới lên là mất dấu, và hạ cấp sẽ trả lại một chữ chưa từng
    có trên máy ấy. Biến thể nhẹ nhất: CHECK y nguyên chữ nhưng chưa kiểm dữ liệu cũ; hàm khác một dấu cách trong câu báo lỗi. Mười trigger giữ
    nguyên phải đủ và đang bật: cài hàm mới lên một trigger đang tắt thì lần xét khoá rồi mà lựa chọn vẫn ghi được."""
    mig = _mig()
    pha, can = {}, {}
    for ten, bang, chu in await k.fetch(
        "SELECT conname, conrelid::regclass::text, pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = ANY($1)",
        [ten for loai, ten, _ in mig.REPLACED_OBJECTS if loai == "constraint"],
    ):
        pha["thiếu " + ten] = "ALTER TABLE %s DROP CONSTRAINT %s" % (bang, ten)
        pha["khác " + ten] = s1._thay_check(ten, chu + " NOT VALID", bang)
        can["thiếu " + ten], can["khác " + ten] = "constraint %s: thiếu" % ten, "constraint %s: khác bản cũ" % ten
    for ham, cu in zip(HAM_THAY_CHU, (mig.OLD_SQL_FN_SELECTION_GUARD, mig.OLD_SQL_FN_MEMBER_GUARD), strict=True):
        pha["thiếu " + ham] = "DROP FUNCTION %s CASCADE" % ham
        pha["khác " + ham] = cu.replace("RAISE EXCEPTION 'admission", "RAISE EXCEPTION ' admission", 1)
        # Gỡ hàm thì trigger gọi nó đi theo.
        can["thiếu " + ham] = "function %s: thiếu; trigger trg_%s: thiếu" % (ham, ham.split("(")[0])
        can["khác " + ham] = "function %s: khác bản cũ" % ham
    for ten, (bang, *_) in TRIGGER_CU.items():
        pha["thiếu " + ten], pha["tắt " + ten] = "DROP TRIGGER %s ON %s" % (ten, bang), "ALTER TABLE %s DISABLE TRIGGER %s" % (bang, ten)
        can["thiếu " + ten], can["tắt " + ten] = "trigger %s: thiếu" % ten, "trigger %s: khác bản cũ" % ten
    assert len(pha) == 32
    khoi = _khoi(mig, chieu)
    assert {ca: await _thu(k, khoi, c) for ca, c in pha.items()} == {ca: ("QLC48", lech) for ca, lech in can.items()}


@pytest.mark.parametrize("dang", ["cai_do", "go_do"])
async def test_dut_o_bat_ky_cau_nao_thi_ca_hai_chieu_deu_dung(k, dang):
    """Chạy tay từng câu một: chỉ hai đầu mút (chưa có gì, đã đủ) là trạng thái nhận được, mọi chỗ ở giữa đều phải dừng."""
    mig = _mig()
    cai = (*mig.SCHEMA_STATEMENTS, *mig.STATEMENTS)
    if dang == "go_do":
        for c in cai:
            await k.execute(c)
    cau = cai if dang == "cai_do" else mig.DROP_STATEMENTS
    khoi = [_khoi(mig, chieu) for chieu in ("nang", "ha")]
    co = [[await _thu(k, x, "SELECT 1") for x in khoi]]
    async with _lui(k):
        for c in cau:
            await k.execute(c)
            co.append([await _thu(k, x, "SELECT 1") for x in khoi])
    assert (co[0], co[-1]) == ([None, None], [None, None])
    assert [i for i, hai in enumerate(co[1:-1], 1) if [x and x[0] for x in hai] != ["QLC48", "QLC48"]] == [] and len(co) == len(cau) + 1


@pytest.mark.parametrize("tinh_trang", ["da_cai", "chua_cai"])
async def test_ham_trung_ten_trung_than_o_pg_catalog_khong_duoc_nhan_thay(k, tinh_trang):
    """Trigger viết tên trần ⇒ gọi hàm ở ``pg_catalog``, không phải hàm của S2. Tra bằng tên trần thì ra đúng hàm kia, trùng thân, nên báo khớp.
    Chưa cài: chỉ thấy được sau khi cài xong (hàm mới), hoặc thấy ngay (hai hàm có từ trước)."""
    mig = _mig()
    if tinh_trang == "da_cai":
        await k.execute(mig._upgrade_sql())
    co, can = {}, {}
    for ham in HAM_MOI + HAM_THAY_CHU:
        (cau,) = [c for c in mig.STATEMENTS if "FUNCTION %s(" % ham.split("(")[0] in c and "RETURNS" in c]
        co[ham] = await _thu(k, mig._upgrade_sql(), s1._sang_pg_catalog(cau))
        can[ham] = ("QLC48" if tinh_trang == "da_cai" or ham in HAM_THAY_CHU else "QLC50", "function %s: khác %s" % (
            ham, "bản cũ" if tinh_trang == "chua_cai" and ham in HAM_THAY_CHU else "định nghĩa",
        ))
    assert co == can


@pytest.mark.parametrize(
    "lop, neu, pha",
    [
        ("S2LockBaseMissing", "Tên: admission_review_row.", "ALTER TABLE admission_review_row RENAME TO ten_khac"),
        (
            "S2LockHalfInstalled", "Lệch: constraint ck_admission_review_run_kind: thiếu.",
            "ALTER TABLE admission_review_run DROP CONSTRAINT ck_admission_review_run_kind",
        ),
        (  # Một event trigger tắt trigger ngay khi nó được tạo ⇒ mọi câu trong khối đều "thành công" mà hàng rào không chạy.
            "S2LockInstallMismatch",
            "Lệch lúc kiểm, trước khi hoàn tác: trigger trg_admission_review_run_lock_guard: khác định nghĩa.",
            "CREATE FUNCTION tat_hang_rao() RETURNS event_trigger AS $$ BEGIN "
            "IF EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_admission_review_run_lock_guard' AND tgenabled = 'O') THEN "
            "ALTER TABLE admission_review_run DISABLE TRIGGER trg_admission_review_run_lock_guard; END IF; END $$ LANGUAGE plpgsql; "
            "CREATE EVENT TRIGGER tat_hang_rao ON ddl_command_end WHEN TAG IN ('CREATE TRIGGER') EXECUTE FUNCTION tat_hang_rao()",
        ),
    ],
    ids=["thieu_bang_nen", "do_dang", "cai_xong_ma_sai"],
)
async def test_alembic_noi_ten_loi_va_cai_lech_phien_ban_khong_doi(csdl_truoc_s2, k, lop, neu, pha):
    """``env.py`` che chữ lỗi của CSDL ⇒ người trực chỉ thấy đúng câu mà migration ném lại."""
    await k.execute(pha)
    truoc = await _luoc_do(k)
    rc, out = await _alembic(csdl_truoc_s2, "upgrade", SAU)
    assert rc != 0 and lop in out and neu in out, out[-3000:]
    assert await _phien_ban(k) == TRUOC and await _luoc_do(k) == truoc and await _dong_quyen(k) == []


# ── hậu điều kiện: khối tự thấy mình cài / gỡ thiếu ──────────────────────────────────────────────────────────────────────
async def test_cai_sot_mot_cau_thi_khoi_tu_thay_va_lui(k):
    """Bỏ bớt từng câu mà các câu còn lại vẫn chạy được: sáu trigger, hàm khoá năm, hai hàm thay chữ, chỉ mục."""
    co, can = {}, {}
    for cau in (*_mig().STATEMENTS, _mig().SCHEMA_STATEMENTS[-1]):
        mig = _mig()
        mig.STATEMENTS = tuple(c for c in mig.STATEMENTS if c != cau)
        mig.SCHEMA_STATEMENTS = tuple(c for c in mig.SCHEMA_STATEMENTS if c != cau)
        ten = re.search(r"(?:FUNCTION|TRIGGER|INDEX) (\w+)", cau).group(1)
        co[ten] = await _thu(k, mig._upgrade_sql(), "SELECT 1")
        can[ten] = ("QLC50", "trigger %s: thiếu" % ten) if ten in TRIGGER else ("42883", None)  # trigger gọi hàm chưa có
    can["admission_review_take_year_lock"] = ("QLC50", "function admission_review_take_year_lock(integer, text): thiếu")
    can["ix_admission_review_row_admitted_profile"] = ("QLC50", "index ix_admission_review_row_admitted_profile: thiếu")
    for ham in HAM_THAY_CHU:
        can[ham.split("(")[0]] = ("QLC50", "function %s: khác định nghĩa" % ham)
    assert co == can and len(co) == 15


async def test_ha_cap_sot_mot_cau_thi_khong_bao_xong_khi_chua_ve_ban_cu(k):
    """Quên trả chữ cũ của một CHECK hay một hàm thì mọi câu gỡ vẫn chạy êm, và migration trước sẽ từ chối hạ tiếp."""
    mig, cu = _mig(), await _luoc_do(k)
    await k.execute(mig._upgrade_sql())
    co, bao_xong_sai = {}, []
    for cau in mig.DROP_STATEMENTS:
        ban = _mig()
        ban.DROP_TRIGGERS = tuple(c for c in mig.DROP_TRIGGERS if c != cau)
        ban.DROP_STATEMENTS = tuple(c for c in mig.DROP_STATEMENTS if c != cau)
        async with _lui(k):
            kq = await _chay(k, ban._downgrade_sql(drop_data=False))
            if kq is None and await _luoc_do(k) != cu:
                bao_xong_sai.append(cau)
        tra = re.search(r"ADD CONSTRAINT (\w+)|CREATE OR REPLACE FUNCTION (\w+\(\))", cau)
        if tra:
            co[tra.group(1) or tra.group(2)] = kq
    assert bao_xong_sai == []
    assert co == {ten: ("QLC50", "%s %s: khác bản cũ" % (loai, ten)) for loai, ten, _ in mig.REPLACED_OBJECTS} and len(co) == 6


async def test_ha_cap_quen_bat_lai_trigger_thi_lui_tron(k):
    """Hạ cấp có cờ tắt bốn trigger để xoá. Quên bật lại một cái thì mọi câu vẫn chạy êm, còn bản cũ mất đúng hàng rào ấy."""
    mig = _mig()
    await k.execute(mig._upgrade_sql())
    truoc, co = await _luoc_do(k), {}
    for bang, ten in mig.PURGE_PAUSED_TRIGGERS:
        ban = _mig()
        cau = tuple(c for c in mig._purge_statements() if c != "ALTER TABLE %s ENABLE TRIGGER %s" % (bang, ten))
        ban._purge_statements = lambda cau=cau: cau
        co[ten] = await _chay(k, ban._downgrade_sql(drop_data=True))
        assert await _luoc_do(k) == truoc
    assert co == {ten: ("QLC50", "trigger %s: khác bản cũ" % ten) for _, ten in mig.PURGE_PAUSED_TRIGGERS} and len(co) == 4


# ── CSDL khôi phục từ bản sao lưu ────────────────────────────────────────────────────────────────────────────────────────
async def _dung_lai_tu_chu_da_in(k) -> None:
    """Dựng lại CHECK, chỉ mục, trigger, giá trị mặc định của tám bảng từ chính chữ PostgreSQL in ra — đúng việc ``pg_dump`` rồi khôi phục làm."""
    cau = [
        s1._thay_check(ten, chu, bang)
        for bang, ten, chu in await k.fetch(
            "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE contype = 'c' "
            "AND conrelid::regclass::text = ANY($1)",
            TAM_BANG,
        )
    ]
    cau += [
        "DROP INDEX %s; %s" % (ten, chu)
        for ten, chu in await k.fetch(
            "SELECT i.indexrelid::regclass::text, pg_get_indexdef(i.indexrelid) FROM pg_index i WHERE i.indrelid::regclass::text = ANY($1) "
            "AND NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid = i.indexrelid)",
            TAM_BANG,
        )
    ]
    cau += [
        "DROP TRIGGER %s ON %s; %s" % (ten, bang, chu)
        for bang, ten, chu in await k.fetch(
            "SELECT tgrelid::regclass::text, tgname, pg_get_triggerdef(oid) FROM pg_trigger WHERE NOT tgisinternal "
            "AND tgrelid::regclass::text = ANY($1)",
            TAM_BANG,
        )
    ]
    cau += [
        "ALTER TABLE %s ALTER COLUMN %s SET DEFAULT %s" % tuple(r)
        for r in await k.fetch(
            "SELECT d.adrelid::regclass::text, a.attname, pg_get_expr(d.adbin, d.adrelid) FROM pg_attrdef d "
            "JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum WHERE d.adrelid::regclass::text = ANY($1)",
            TAM_BANG,
        )
    ]
    for c in cau:
        await k.execute(c)


async def test_ban_cu_khoi_phuc_tu_ban_sao_luu_van_nang_cap_duoc(k):
    """CHECK viết bằng ``IN`` in ra hai dạng: một dạng lúc cài, một dạng sau khi khôi phục. Chỉ nhận dạng đầu thì máy khôi phục từ bản sao lưu
    bị báo dở dang và kẹt lại ở bản cũ."""
    doc = "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = ANY($1)"
    mig = _mig()
    ten = [t for loai, t, _ in mig.REPLACED_OBJECTS if loai == "constraint"]
    truoc = dict(await k.fetch(doc, ten))
    await _dung_lai_tu_chu_da_in(k)
    sau = dict(await k.fetch(doc, ten))
    assert {t for t in ten if sau[t] != truoc[t]} == set(ten) - {"ck_admission_review_run_kind"}  # tiền đề: ba CHECK đã sang dạng thứ hai
    assert await _chay(k, mig._downgrade_sql(drop_data=False)) is None  # nhận là "chưa cài"
    assert await _chay(k, mig._upgrade_sql()) is None
    assert await k.fetchval("SELECT to_regclass($1)", SO_TREN_GIAY) is not None


@CHIEU
async def test_ban_moi_khoi_phuc_tu_ban_sao_luu_van_duoc_nhan_la_da_cai_du(k, chieu):
    """Báo lệch nhầm ⇒ kẹt cả đường chạy lại lẫn đường hạ cấp."""
    mig = _mig()
    await k.execute(mig._upgrade_sql())
    truoc = await _luoc_do(k)
    await _dung_lai_tu_chu_da_in(k)
    assert await _chay(k, _khoi(mig, chieu)) is None
    if chieu == "nang":
        ten = {t for loai, t, _ in mig.EXPECTED_OBJECTS if loai == "constraint"}
        sau = await _luoc_do(k)
        assert [r for r in sau["ràng buộc"] if r[1] in ten] == [r for r in truoc["ràng buộc"] if r[1] in ten]
    else:
        assert await k.fetchval("SELECT to_regclass($1)", SO_TREN_GIAY) is None


# ── môi trường lạ ────────────────────────────────────────────────────────────────────────────────────────────────────────
async def test_luoc_do_la_dung_truoc_trong_duong_tim(k):
    """Lược đồ lạ đứng trước ``public`` và có dãy số trùng tên: cài, chạy lại, gỡ đều phải ra đúng bảng thật ở ``public``."""
    mig = _mig()
    async with _lui(k):
        await k.execute("CREATE SCHEMA la; CREATE SEQUENCE la.%s_id_seq; SET LOCAL search_path = la, public" % SO_TREN_GIAY)
        assert await k.fetchval("SELECT current_schema()") == "la"  # tiền đề
        noi = "SELECT relname, relnamespace::regnamespace::text FROM pg_class WHERE relname LIKE 'admission_review_session_cap%' ORDER BY 1, 2"
        assert [await _chay(k, mig._upgrade_sql()) for _ in range(2)] == [None, None]
        assert {(r[0], r[1]) for r in await k.fetch(noi) if r[1] == "la"} == {(SO_TREN_GIAY + "_id_seq", "la")}
        assert await k.fetchval("SELECT count(*) FROM pg_proc WHERE pronamespace = 'la'::regnamespace") == 0
        assert await _chay(k, mig._downgrade_sql(drop_data=False)) is None
        assert [tuple(r) for r in await k.fetch(noi)] == [(SO_TREN_GIAY + "_id_seq", "la")]


async def test_do_tam_trung_ten_tren_chinh_ket_noi(k):
    """Đường tìm không nêu ``pg_temp`` thì PostgreSQL tra nó TRƯỚC mọi lược đồ khác ⇒ tên trần ra đồ tạm. Cài, chạy lại, gỡ vẫn phải đúng bản
    thật."""
    mig, cu = _mig(), await _luoc_do(k)
    async with _lui(k):
        await k.execute(mig._upgrade_sql())
        moi = await _luoc_do(k)
    sai = {}
    for tam in (*SAU_BANG, SO_TREN_GIAY + "_id_seq"):
        loai = "SEQUENCE" if tam.endswith("_seq") else "TABLE"
        async with _lui(k):
            await k.execute("CREATE TEMP %s %s%s" % (loai, tam, "" if loai == "SEQUENCE" else " (id integer)"))
            assert await k.fetchval("SELECT relpersistence::text FROM pg_class WHERE oid = to_regclass($1)", tam) == "t"  # tiền đề
            for buoc, khoi, can in (("cài", _khoi(mig, "nang"), moi), ("chạy lại", _khoi(mig, "nang"), moi), ("gỡ", _khoi(mig, "ha"), cu)):
                kq = await _chay(k, khoi)
                async with _lui(k):
                    await k.execute("DROP %s pg_temp.%s" % (loai, tam))  # còn đồ tạm thì phép đọc lược đồ cũng trúng nó
                    if kq is not None or await _luoc_do(k) != can:
                        sai[tam, buoc] = kq
    assert sai == {}


@CHIEU
async def test_tra_lai_cau_hinh_cho_cau_sau_trong_cung_giao_dich(k, chieu):
    """``quote_all_identifiers`` bật ⇒ PostgreSQL in mọi tên kèm dấu nháy: bản đúng vẫn phải được nhận. Đường tìm có dấu gạch ngược +
    ``standard_conforming_strings`` tắt: ghép tay vào chuỗi SQL thì dấu ấy thành ký tự thoát."""
    mig = _mig()
    dat = {"search_path": 'la, public, "la%snoi"' % chr(92), "quote_all_identifiers": "on"}
    async with _lui(k):
        if chieu == "ha":
            await k.execute(mig._upgrade_sql())
        await k.execute("CREATE SCHEMA la; SET LOCAL standard_conforming_strings = off")
        for ten, gia_tri in dat.items():
            await k.execute("SELECT set_config('%s', $1, true)" % ten, gia_tri)
        for khoi in (_khoi(mig, chieu), _khoi(mig, chieu)):  # lần hai là chạy lại
            assert await _chay(k, khoi) is None
            doc = await k.fetchrow("SELECT current_setting('search_path'), current_setting('quote_all_identifiers')")
            assert tuple(doc) == tuple(dat.values())


@CHIEU
async def test_thieu_bang_nen_that_thi_dung_du_co_bang_tam_trung_ten(k, chieu):
    """Bảng thật bị dời hoặc đổi tên, còn chính kết nối ấy có bảng TẠM trùng tên và đủ cột. Mất chính bảng lần xét ⇒ không còn lược đồ nào để
    ghim ⇒ báo thiếu cả chín bảng."""
    mig = _mig()
    if chieu == "ha":
        await k.execute(mig._upgrade_sql())
    co, can = {}, {}
    for bang in mig.BASE_TABLES:
        for cach, cau in s1.CACH_VANG.items():
            tam = 'CREATE TEMP TABLE "%s" (LIKE public."%s" INCLUDING ALL); ' % (bang, bang)
            co[bang, cach] = await _thu(k, _khoi(mig, chieu), tam + cau % bang)
            can[bang, cach] = ("QLC49", ", ".join(sorted(mig.BASE_TABLES)) if bang == LAN_XET else bang)
    assert co == can and len(co) == 18


@CHIEU
async def test_bang_trung_ten_o_pg_catalog_thi_dung_khong_doi_gi(k, chieu):
    """``pg_catalog`` luôn được tra TRƯỚC đường tìm. Che bảng nền: ba dòng quyền sẽ chèn, đếm trên bảng kia. Che tên MỚI: các câu gỡ trúng bản
    kia mà vẫn "thành công"."""
    mig = _mig()
    if chieu == "ha":
        await k.execute(mig._upgrade_sql())
    pha = {bang: s1.BANG_CHE % (bang, bang) for bang in mig.BASE_TABLES}
    moi = "SET allow_system_table_mods = on; CREATE %s pg_catalog.%s%s"
    pha["pg_catalog." + SO_TREN_GIAY] = moi % ("TABLE", SO_TREN_GIAY, " (id integer)")
    pha["pg_catalog." + SO_TREN_GIAY + "_id_seq"] = moi % ("SEQUENCE", SO_TREN_GIAY + "_id_seq", "")
    co = {ten: await _thu(k, _khoi(mig, chieu), c) for ten, c in pha.items()}
    assert co == {ten: ("QLC49", ten) for ten in pha} and len(co) == 11


# ── khoá bảng ────────────────────────────────────────────────────────────────────────────────────────────────────────────
MUC_KHOA = (
    "AccessShareLock", "RowShareLock", "RowExclusiveLock", "ShareUpdateExclusiveLock", "ShareLock", "ShareRowExclusiveLock", "ExclusiveLock",
    "AccessExclusiveLock",
)


@CHIEU
async def test_muc_khoa_khai_ngay_tu_dau_bang_muc_ma_cac_cau_se_xin(k, chieu):
    """Chạy các câu KHÔNG kèm ``LOCK TABLE`` rồi đọc mức nặng nhất đang giữ. Khai nhẹ hơn ⇒ phải nâng khoá giữa chừng, gặp đường ghi của ứng
    dụng là khoá chết; khai nặng hơn ⇒ chặn người dùng vô cớ."""
    mig = _mig()
    if chieu == "nang":
        cau, khai = (*mig.SCHEMA_STATEMENTS, *mig.STATEMENTS, *mig.CASBIN_INSERTS), mig.UPGRADE_LOCKS
    else:
        await k.execute(mig._upgrade_sql())
        con_lai = mig.DROP_STATEMENTS[len(mig.DROP_TRIGGERS) :]
        cau, khai = (*mig.DROP_TRIGGERS, *mig._purge_statements(), *con_lai, *mig.CASBIN_DELETE), mig.DOWNGRADE_LOCKS
    giu = {}
    async with _lui(k):
        for c in cau:
            await k.execute(c)
        for ten, muc in await k.fetch(
            "SELECT c.relname, l.mode FROM pg_locks l JOIN pg_class c ON c.oid = l.relation WHERE l.pid = pg_backend_pid() AND l.granted "
            "AND l.locktype = 'relation' AND c.relnamespace = 'public'::regnamespace AND c.relname = ANY($1)",
            list(mig.BASE_TABLES),
        ):
            giu[ten] = max(giu.get(ten, muc), muc, key=MUC_KHOA.index)
    assert giu == {ten: "".join(chu.capitalize() for chu in muc.split()) + "Lock" for ten, muc in khai}


@CHIEU
async def test_cho_khoa_qua_han_thi_lui_tron(csdl_truoc_s2, k, chieu):
    """Một câu đọc dài đang giữ bảng cuối cùng phải khoá: hết hạn chờ thì cả khối lùi, không treo hàng đợi phía sau."""
    mig = _mig()
    if chieu == "ha":
        await k.execute(mig._upgrade_sql())
    mig.LOCK_TIMEOUT = "300ms"
    truoc = await _luoc_do(k)
    giu = await asyncpg.connect(_url(csdl_truoc_s2, "postgresql"))
    try:
        async with giu.transaction():
            await giu.execute("LOCK TABLE admission_review_selection IN ACCESS SHARE MODE")
            assert (await _chay(k, _khoi(mig, chieu)))[0] == "55P03"
        assert await _luoc_do(k) == truoc
        assert await _chay(k, _khoi(mig, chieu)) is None  # người đọc xong thì chạy lại được
    finally:
        await giu.close()


@CHIEU
async def test_phien_khac_khong_doi_duoc_bang_nen_khi_khoi_dang_chay(csdl_truoc_s2, k, chieu):
    """Kiểm bảng nền xong mà không khoá thì phiên khác vẫn dời được bảng, các câu sau trúng bảng trùng tên."""
    mig = _mig()
    if chieu == "ha":
        await k.execute(mig._upgrade_sql())
    doi_thu = (
        "SET lock_timeout = '300ms'; CREATE SCHEMA noi_khac; CREATE TABLE doi_duoc (ten text); DO $x$ DECLARE t text; BEGIN "
        "FOREACH t IN ARRAY ARRAY[%s] LOOP BEGIN EXECUTE format('ALTER TABLE public.%%I SET SCHEMA noi_khac', t); "
        "INSERT INTO doi_duoc VALUES (t); EXCEPTION WHEN lock_not_available THEN NULL; END; END LOOP; END $x$"
    )
    ds = ", ".join("'%s'" % b for b in mig.BASE_TABLES)
    assert await s1._chay_va_chen_ngang(csdl_truoc_s2, _khoi(mig, chieu), doi_thu % ds) == "DO"
    assert await k.fetch("SELECT ten FROM doi_duoc") == []


@CHIEU
async def test_bang_quyen_trung_ten_dung_len_giua_chung_thi_lui_tron(csdl_truoc_s2, k, chieu):
    """Khoá bảng thật không cản được phiên khác DỰNG bảng trùng tên ở ``pg_catalog`` sau hai lần kiểm đầu ⇒ phải hỏi lại trước khi xong."""
    mig = _mig()
    if chieu == "ha":
        await k.execute(mig._upgrade_sql())
    truoc = await _luoc_do(k), await _dong_quyen(k)
    loi = await s1._chay_va_chen_ngang(csdl_truoc_s2, _khoi(mig, chieu), s1.BANG_CHE % ("casbin_rule", "casbin_rule"))
    assert await s1._o_dau(k, "casbin_rule") == "pg_catalog"  # tiền đề: phiên kia dựng được thật
    assert (getattr(loi, "sqlstate", loi), getattr(loi, "detail", None)) == ("QLC49", "casbin_rule")
    await k.execute("SET allow_system_table_mods = on; DROP TABLE pg_catalog.casbin_rule")
    assert (await _luoc_do(k), await _dong_quyen(k)) == truoc


# ── hạ cấp khi còn dữ liệu của bước khoá ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("loai", BAY_LOAI)
async def test_ha_cap_con_mot_loai_du_lieu_thi_dung_va_neu_dung_so(k, loai):
    """Mỗi ca CHỈ có một loại ⇒ quên đếm loại nào thì đúng ca ấy đỏ. Dữ liệu mà bản cũ giữ được (lần xét, lượt, lựa chọn, em đã bỏ) không
    tính. Loại cuối chỉ cần bấm "Kiểm hồ sơ" một lần là có."""
    mig = _mig()
    await k.execute(mig._upgrade_sql())
    d = await _du_lieu(k)
    if loai == "lần xét đang khoá":
        await _khoa_thang(k, d.ds, d.luot, d.u)  # trỏ vào lượt kiểm: có lượt khoá thật thì ca này mang hai loại
    elif loai == DAU_MO_KHOA:
        await _dau_mo_khoa_thang(k, d.ds, d.u)
    elif loai == "lượt đề xuất hoặc lượt khoá":
        await _luot(k, d.ds, d.u, [], loai="proposal", dua_vao=d.luot, moc=d.cuoi_em1)
    elif loai == "lựa chọn loại mới":
        await _chon(k, d.ds, d.luot, d.em[0], d.u, "clear_seat", thay=d.cuoi_em0)
    elif loai == "dòng số trên giấy":
        await _so_tren_giay(k, d.ds, d.u, "Ngành giả", 5)
    elif loai == BANG_DIEM:
        await _so_cho_bang_diem(k, d.luot, d.em[0])
    else:
        await _dua_nham(k, d.da_bo)
    truoc = await _luoc_do(k), await _hang(k, SAU_BANG)
    assert await _chay(k, mig._downgrade_sql(drop_data=False)) == ("QLC47", "; ".join("%s: %d" % (x, x == loai) for x in BAY_LOAI))
    assert (await _luoc_do(k), await _hang(k, SAU_BANG)) == truoc


async def test_co_ha_cap_chi_nhan_dung_chu_1(csdl_truoc_s2, k):
    """Cờ mang nghĩa CHO PHÉP: không đặt, đặt chữ khác, đặt rỗng đều là không."""
    await _nang(csdl_truoc_s2)
    d = await _du_lieu(k)
    await _so_tren_giay(k, d.ds, d.u, "Ngành giả", 5)
    truoc = await _luoc_do(k), await _hang(k, SAU_BANG), await _dong_quyen(k)
    for gia_tri in (None, "true", "0", ""):
        rc, out = await _alembic(csdl_truoc_s2, "downgrade", TRUOC, co=gia_tri)
        assert rc != 0 and "S2LockDataPresent" in out and "dòng số trên giấy: 1" in out, (gia_tri, out[-3000:])
    assert await _phien_ban(k) == SAU and (await _luoc_do(k), await _hang(k, SAU_BANG), await _dong_quyen(k)) == truoc


async def _moi_trigger(k):
    return [tuple(r) for r in await k.fetch("SELECT tgname, tgenabled::text FROM pg_trigger WHERE NOT tgisinternal ORDER BY 1, 2")]


async def test_ha_cap_co_co_thi_xoa_dung_phan_moi_va_ve_dung_ban_cu(csdl_truoc_s2, k):
    """Đủ bảy loại dữ liệu. Chuỗi lựa chọn của một em bị cắt từ dòng loại mới đầu tiên trở đi, kể cả dòng loại cũ nối sau nó; chuỗi của em khác
    và của chính em ấy ở lần xét khác giữ nguyên, dù ghi SAU dòng bị cắt. Lượt kiểm mất số chỗ của nhóm bằng điểm đổi nhãn bộ luật (nâng lại thì
    cột ấy trống, mà bản mới đọc thẳng nó); lượt không có số chỗ nào giữ nguyên nhãn."""
    cu, trigger_cu = await _luoc_do(k), await _moi_trigger(k)
    await _nang(csdl_truoc_s2)
    moi = await _luoc_do(k)
    d = await _du_lieu(k)
    cat = await _chon(k, d.ds, d.luot, d.em[1], d.u, "clear_exclude", thay=d.cuoi_em1)
    bo = {
        cat,
        await _chon(k, d.ds, d.luot, d.em[1], d.u, "admit_without_ethnic_bonus", thay=cat),
        await _chon(k, d.ds, d.luot, d.em[3], d.u2, "admin_add", ly_do="Lý do thử"),
    }
    giu = {
        await _chon(k, d.ds, d.luot, d.em[0], d.u, "defer_supplement", thay=d.cuoi_em0, ly_do="Lý do thử"),
        await _chon(k, d.ds2, d.luot2, d.em[1], d.u, "exclude_this_session", ly_do="Lý do thử"),
    }
    assert min(giu) > max(bo)  # tiền đề: thứ phải giữ đứng SAU thứ phải xoá
    await _so_tren_giay(k, d.ds, d.u, "Ngành giả", 5)
    await _so_tren_giay(k, d.ds2, d.u, "Ngành giả khác", 0)
    await _dua_nham(k, d.da_bo)
    await _dau_mo_khoa_thang(k, d.ds2, d.u)
    await _so_cho_bang_diem(k, d.luot2, d.em[1])
    moc = await k.fetchval("SELECT max(id) FROM admission_review_selection WHERE session_id = $1", d.ds)
    de_xuat = await _luot(k, d.ds, d.u, [], loai="proposal", dua_vao=d.luot, moc=moc)
    khoa = await _luot(k, d.ds, d.u2, [d.em[0], d.em[1], d.em[3]], loai="lock", dua_vao=de_xuat)
    await _khoa_thang(k, d.ds, khoa, d.u2)

    can = {}
    for bang, hang in (await _hang(k)).items():
        cot_moi = {ten for ten, *_ in COT_MOI.get(bang, ())}
        can[bang] = [{t: v for t, v in cot.items() if t not in cot_moi} for _, _, cot in hang]
    (dang_khoa,) = [x for x in can[LAN_XET] if x["status"] == "locked"]
    dang_khoa.update(status="draft", version=dang_khoa["version"] + 1)
    can[LUOT] = [x for x in can[LUOT] if x["id"] not in (de_xuat, khoa)]
    (mat_so_cho,) = [x for x in can[LUOT] if x["id"] == d.luot2]
    mat_so_cho.update(rule_version=mat_so_cho["rule_version"] + "-ha-cap")
    can[DONG] = [x for x in can[DONG] if x["run_id"] != khoa]
    can[LUA_CHON] = [x for x in can[LUA_CHON] if x["id"] not in bo]

    rc, out = await _alembic(csdl_truoc_s2, "downgrade", TRUOC, co="1")
    assert rc == 0, out[-3000:]
    assert {bang: [cot for _, _, cot in hang] for bang, hang in (await _hang(k)).items()} == can
    assert await _phien_ban(k) == TRUOC and await _luoc_do(k) == cu and await _dong_quyen(k) == []
    assert await _moi_trigger(k) == trigger_cu  # trigger tắt để xoá đã bật lại đủ
    await _nang(csdl_truoc_s2)
    assert await _luoc_do(k) == moi


async def test_khong_co_du_lieu_moi_thi_ha_duoc_hang_giu_nguyen_va_nang_lai_duoc(csdl_truoc_s2, k):
    """Trả lại nguyên chữ cũ của hai hàm và bốn CHECK (:func:`_luoc_do` so cả thân hàm), không ghi lại hàng nào."""
    cu = await _luoc_do(k)
    await _du_lieu(k)
    truoc = await _hang(k)
    await _nang(csdl_truoc_s2)
    moi = await _luoc_do(k)
    assert moi != cu  # tiền đề
    rc, out = await _alembic(csdl_truoc_s2, "downgrade", TRUOC)
    assert rc == 0, out[-3000:]
    assert await _phien_ban(k) == TRUOC and await _dong_quyen(k) == []
    assert (await _luoc_do(k), await _hang(k)) == (cu, truoc)
    await _nang(csdl_truoc_s2)
    assert await _luoc_do(k) == moi and len(await _dong_quyen(k)) == 3


async def test_ha_thang_qua_ca_s1_roi_nang_lai_tu_do(csdl_truoc_s2, k):
    """``s1list20261223`` so định nghĩa của chính nó trước khi gỡ, gồm hàm danh sách mà S2 đã thay ⇒ S2 trả thiếu một chữ là đường lùi đứt ngay
    ở đây."""
    u, dot = await s1._nen(k)
    nam = await s1._lan_xet_cu(k, u, dot, 1)
    luot = await _luot(k, nam, u, [71, 72], pham_vi="year")
    await _chon(k, nam, luot, 71, u, "keep_despite_inactive", thay=await _chon(k, nam, luot, 71, u, "admit_over_major_quota"))
    await _nang(csdl_truoc_s2)
    moi, truoc = await _luoc_do(k), await _hang(k)
    rc, out = await _alembic(csdl_truoc_s2, "downgrade", s1.TRUOC)
    assert rc == 0, out[-3000:]
    assert await _phien_ban(k) == s1.TRUOC and await k.fetchval("SELECT to_regclass($1)", DANH_SACH) is None
    rc, out = await _alembic(csdl_truoc_s2, "upgrade", SAU)
    assert rc == 0, out[-3000:]
    assert await _phien_ban(k) == SAU and await _luoc_do(k) == moi
    sau = await _hang(k)
    assert {b: [cot for _, _, cot in h] for b, h in sau.items()} == {b: [cot for _, _, cot in h] for b, h in truoc.items()}
