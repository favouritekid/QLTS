"""Phá thử trên câu SQL THẬT: mỗi kiểu phá phải làm ít nhất một cảnh sai, hoặc làm nạp muộn lệch.

Chuỗi cần thay phải có ĐÚNG MỘT chỗ trong câu; không có thì ca đỏ "CHƯA PHÁ", không phải xanh giả.
"""
import pytest
from sqlalchemy import text

from app.repositories import kpi_history_backfill_repository as repo
from tests.conftest import AsyncSessionLocal
from tests.integration.test_kpi_history_backfill_load import (
    CAC_CANH,
    DAU_LO,
    VIEC_SAU_T0,
    _chay,
    _dung_nguoi,
    _em,
    _gio,
    _migration,
    chup_t0,
    dung_canh,
    ket_luan,
)

pytestmark = pytest.mark.asyncio


def thay(sql: str, cap) -> str:
    for a, b in cap:
        assert sql.count(a) == 1, f"CHƯA PHÁ: {a!r} xuất hiện {sql.count(a)} lần"
        sql = sql.replace(a, b)
    return sql


_VAI = ("select 1 from user_unit_assignment p where p.user_id=c.officer_id and p.role='admin' and p.start_date<=c.created_at "
        "and (p.end_date is null or p.end_date>c.created_at)")
_NGHI = "nghi as (select unnest(cast(:suspect as integer[])) lead_id)"
_NGUON = "OR 'referral' IN (e.changes #>> '{source,old}', e.changes #>> '{source,new}')"

PHA_NAP = {
    "không cắt sổ giao ở T0": [("<:t0/*GL*/", "<'infinity'")],
    "không cắt lịch sử trạng thái ở T0": [("<:t0/*TS*/", "<'infinity'")],
    "không cắt cuộc gọi ở T0": [("<:t0/*TV*/", "<'infinity'")],
    "không cắt nhật ký giao hàng loạt ở T0": [("<:t0/*GA*/", "<'infinity'")],
    "đọc người, đơn vị hiện tại thay dòng chụp": [
        (repo.SNAPSHOT_SQL, "select id lead_id, assigned_officer_id ng, unit_id dv from lead")],
    "bỏ cả điều kiện cộng tác viên": [("ng is not null and coalesce(ctv and co_the_ngam, false) r_collaborator", "false r_collaborator")],
    "không xét mốc sửa cộng tác viên": [("coalesce(ctv and co_the_ngam, false)", "coalesce(ctv, false)")],
    "chưa ai sửa CTV mà coi như có": [("interval '5 minutes', false)", "interval '5 minutes', true)")],
    "bắt nhầm số ngành thành đơn vị": [("Unit (?\\:synced|changed from) #(\\d+)", "#(\\d+) (?\\:->|to) #\\d+")],
    "đổi đơn vị giữa đoạn vẫn tin": [("then null else dd.dv_cu", "then z.dv_chup else dd.dv_cu")],
    "đơn vị đọc không ra vẫn tin": [("not coalesce(dv is not null, false) r_no_unit", "false r_no_unit")],
    "chỉ xét cuộc gọi của cán bộ": [("and p.role='admin'", "and p.role<>'officer'")],
    "bỏ vết ở cuối đoạn": [("ng is not null and not coalesce(((kt is null", "false and not coalesce(((kt is null")],
    "bỏ vết người cũ là người khác": [("and h.cu<>g.ng", "and false")],
    "bỏ vết người mới là người khác": [("and h.moi<>g.ng", "and false")],
    "bỏ cuộc gọi của người khác": [("and tv.ng<>g.ng", "and false")],
    "đọc vai HIỆN TẠI": [(_VAI, "select 1 from \"user\" p where p.id=c.officer_id and p.role='admin'")],
    "vai lúc gọi: bỏ giờ bắt đầu": [("and p.start_date<=c.created_at", "")],
    "vai lúc gọi: bỏ giờ kết thúc": [("and (p.end_date is null or p.end_date>c.created_at)", "")],
    "không có dòng phân công thì bỏ qua cuộc gọi": [
        ("and not exists(select 1 from user_unit_assignment p",
         "and exists(select 1 from user_unit_assignment p where p.user_id=c.officer_id) "
         "and not exists(select 1 from user_unit_assignment p")],
    "bỏ nguồn giao hàng loạt": [("moi, cu, true, hong from ga", "moi, cu, true, hong from ga where false")],
    "không so người cũ trong nhật ký giao hàng loạt": [
        ("not coalesce((not co_cu_sau or cu_sau is not distinct from ng), false) r_prev_mismatch", "false r_prev_mismatch")],
    "người cũ trống thì cho qua": [("cu_sau is not distinct from ng), false)", "coalesce(cu_sau,ng) is not distinct from ng), false)")],
    "người cũ khớp mà không tính là vết cuối đoạn": [(" or (co_cu_sau and cu_sau=ng)", "")],
    "dòng giao hàng loạt đọc không ra vẫn tin": [("coalesce(g.hong, false) r_unreadable", "false r_unreadable")],
    "dòng kế tiếp đọc không ra vẫn tin": [
        ("coalesce(g.hong_sau, false) r_next_unreadable", "false r_next_unreadable"),
        ("(not co_cu_sau or cu_sau", "(hong_sau or not co_cu_sau or cu_sau")],
    "bỏ phép nối với dòng chụp": [
        ("d.kt is null and (d.ng is distinct from d.chup or d.dv is distinct from d.dv_chup) r_stitch", "false r_stitch")],
    "đọc dấu cộng tác viên lúc NẠP thay vì lúc T0": [(_NGHI, "nghi as (__DAU__)")],
}

# Câu chốt dấu cộng tác viên nằm ở migration; các cảnh ở đây phải phân biệt được từng dấu.
PHA_DAU = {
    "bỏ vết nguồn": [(_NGUON, "")],
    "chỉ xét vết nguồn đổi SANG": [("(e.changes #>> '{source,old}', e.changes #>> '{source,new}')", "(e.changes #>> '{source,new}')")],
    "chỉ xét vết nguồn RỜI": [("(e.changes #>> '{source,old}', e.changes #>> '{source,new}')", "(e.changes #>> '{source,old}')")],
    "vết đọc không ra thì cho qua": [
        ("OR (e.action = 'updated' AND coalesce(jsonb_typeof(e.changes), 'null') <> 'object')", "")],
    "bỏ dấu đang gắn": [("l.referrer_id IS NOT NULL", "false")],
    "bỏ dấu nguồn hiện tại": [("l.source = 'referral'", "false")],
    "bỏ dấu đơn nhận em": [("EXISTS (SELECT 1 FROM lead_claim k WHERE k.lead_id = l.id)", "false")],
    "bỏ dấu vết ô cộng tác viên": [
        ("coalesce(e.changes #>> '{referrer_id,old}', e.changes #>> '{referrer_id,new}') IS NOT NULL", "false")],
}


def _sai_canh(kl):
    return [so for so, c in enumerate(CAC_CANH, 1) if kl.dau.get(so) != (bool(c["tin"]), c["dv"])]


async def _bi_bat(t0, goc, nghi_sql=None):
    """(cảnh sai, việc sau T0 làm lệch so với đúng lúc T0 không phá)."""
    dau = await ket_luan(t0, nghi_sql=nghi_sql)
    sai = _sai_canh(dau)
    if sai:
        return sai, []
    for ten, lenh in VIEC_SAU_T0.items():
        if (await ket_luan(t0, truoc=lenh, nghi_sql=nghi_sql)).dong != goc.dong:
            return [], [ten]
    return [], []


async def test_moi_kieu_pha_cau_nap_deu_bi_bat(setup_test_database, monkeypatch):
    t0 = await dung_canh()
    goc = await ket_luan(t0)
    assert _sai_canh(goc) == []
    mig = _migration()
    lot = []
    that = repo.HISTORY_SQL
    for ten, cap in PHA_NAP.items():
        sql = thay(that, cap).replace("__DAU__", mig.REFERRER_SUSPECT_LEADS_SQL)
        monkeypatch.setattr(repo, "HISTORY_SQL", sql)
        sai, muon = await _bi_bat(t0, goc)
        print(f"PHÁ | {ten} | cảnh sai {sai} | lệch khi {muon}")
        if not sai and not muon:
            lot.append(ten)
    monkeypatch.setattr(repo, "HISTORY_SQL", that)
    for ten, cap in PHA_DAU.items():
        sai, muon = await _bi_bat(t0, goc, nghi_sql=thay(mig.REFERRER_SUSPECT_LEADS_SQL, cap))
        print(f"PHÁ | {ten} | cảnh sai {sai}")
        if not sai:
            lot.append(ten)
    assert not lot, f"kiểu phá LỌT: {lot}"


# ---------------------------------------------------------------- nhãn AppSheet

A_ = "trong danh sách nhưng không phải em nhập chưa có dòng giao"
B_ = "trong danh sách nhưng thiếu dấu lô"
D_ = "có dấu lô, là em nhập, mà ngoài danh sách"
BAO = "em nhập thường chưa có dòng giao, không gắn nhãn"
_DONG_MAY = ("insert into consultation(lead_id,officer_id,method,notes,created_at,consultation_date,reminder_sent) "
             "values ({em},9,'{cach}','" + DAU_LO + "',now(),now(),false)")
_GIAO = "insert into assignment_log(lead_id,officer_id,method,timestamp) values (3,1,'manual','2025-12-01')"
_NHAT_KY = ("insert into entity_audit_log(entity_type,entity_id,action,created_at) "
            "values ('Lead',3,'assigned','2025-12-01')")
SAU_T0 = [
    "insert into assignment_log(lead_id,officer_id,method,timestamp) select id,1,'manual',clock_timestamp() from lead",
    "insert into entity_audit_log(entity_type,entity_id,action,created_at) select 'Lead',id,'assigned',clock_timestamp() from lead",
]
# (tên, việc thêm, danh sách, chỗ lệch mong đợi)
CANH_NHAN = [
    ("danh sách đúng: chỉ báo em 4 không gắn nhãn", [], [1, 2, 3], {(BAO, 4)}),
    ("đủ 3 em nhưng nhầm em 4 thay em 3", [], [1, 2, 4], {(B_, 4), (D_, 3)}),
    ("thiếu một em", [], [1, 2], {(D_, 3), (BAO, 4)}),
    ("thừa em nhập Excel đã có giao", [], [1, 2, 3, 5], {(A_, 5), (B_, 5), (BAO, 4)}),
    ("thừa em tạo tay", [], [1, 2, 3, 6], {(A_, 6), (B_, 6), (BAO, 4)}),
    ("em trong lô từng được giao hàng loạt trước T0", [_NHAT_KY], [1, 2, 3], {(A_, 3), (BAO, 4)}),
    ("em trong lô từng có dòng giao trước T0", [_GIAO], [1, 2, 3], {(A_, 3), (BAO, 4)}),
    ("em tạo sau T0, không có dòng chụp, mang dấu lô",
     ["insert into lead(id,full_name,phone,source,status,unit_id,created_via,assignment_status,lead_score,validity_status,"
      "version,consultation_count,cached_urgency_score,is_hot_lead,is_overdue,location_proximity,occupation_relevance,"
      "academic_performance,created_at,updated_at) select 7,full_name,'0999999997',source,status,unit_id,created_via,"
      "assignment_status,lead_score,validity_status,version,consultation_count,cached_urgency_score,is_hot_lead,"
      "is_overdue,location_proximity,occupation_relevance,academic_performance,now(),now() from lead where id=1",
      _DONG_MAY.format(em=7, cach="system")], [1, 2, 3], {(BAO, 4)}),
    ("em 4 nhận dòng máy cùng mẫu sau T0, danh sách không có em ấy", [_DONG_MAY.format(em=4, cach="system")], [1, 2, 3], {(BAO, 4)}),
    ("em 4 nhận dòng máy cùng mẫu sau T0, danh sách kèm em ấy", [_DONG_MAY.format(em=4, cach="system")], [1, 2, 3, 4], {(B_, 4)}),
    ("lời ghi của một em trong lô bị sửa sau T0", ["update consultation set notes='đã sửa' where lead_id=3"], [1, 2, 3], {(BAO, 4)}),
    ("nạp MUỘN: cả lô đã được giao sau T0", SAU_T0, [1, 2, 3], {(BAO, 4)}),
]
PHA_NHAN = {
    "chỉ đếm số lượng": [
        ("where lead_id not in (select lead_id from lo)\nunion all select 'dung', 'có dấu",
         "where false\nunion all select 'dung', 'có dấu"),
        ("where lead_id in (select lead_id from lo) and lead_id not in (select lead_id from ds)", "where false")],
    "bỏ so dấu lô": [("where lead_id not in (select lead_id from lo)\n", "where false\n")],
    "bỏ so ngoài danh sách": [("where lead_id in (select lead_id from lo) and lead_id not in",
                               "where false and lead_id not in")],
    "bỏ so điều kiện em nhập": [("where lead_id not in (select lead_id from nhap)", "where false")],
    "không cắt sổ giao ở T0": [("timestamp<:t0", "timestamp<'infinity'")],
    "không cắt giao hàng loạt ở T0": [("created_at<:t0", "created_at<'infinity'")],
    "bỏ giao hàng loạt": [("action='assigned'", "action='khac'")],
    "bỏ sổ giao": [("select lead_id from assignment_log where", "select lead_id from assignment_log where false and")],
    "bỏ dòng chụp": [(" and exists(select 1 from chup s where s.lead_id=l.id)", "")],
    "bỏ created_via": [("l.created_via='import' and ", "")],
    "đọc dấu lô lúc NẠP thay vì lúc T0": [
        ("select unnest(cast(:lot as integer[])) lead_id",
         "select distinct lead_id from consultation where method='system' and notes like 'Đã trúng tuyển%'")],
}


async def _dung_nhan():
    """Em 1..3 là lô AppSheet; 4 nhập Excel chưa giao; 5 nhập Excel có giao; 6 tạo tay."""
    async with AsyncSessionLocal() as s:
        await _dung_nguoi(s)
        for i in range(1, 7):
            s.add(_em(i, None, created_via="manual" if i == 6 else "import", created_at=_gio("11-10")))
        await s.flush()
        for i in (1, 2, 3):
            await s.execute(text(_DONG_MAY.format(em=i, cach="system")))
        await _chay(s, "insert into assignment_log(lead_id,officer_id,method,timestamp) values (5,1,'manual','2025-09-01')")
        await s.commit()
    return await chup_t0()


async def _nhan(t0, them, ds):
    async with AsyncSessionLocal() as s:
        await _chay(s, *them)
        lot = await s.scalar(text("select appsheet_lot_lead_ids from kpi_history_control"))
        rows = await repo.check_appsheet_list(s, t0=t0, lead_ids=ds, lot=lot)
        await s.rollback()
        return {(r["ly_do"], r["lead_id"]) for r in rows}


async def test_canh_nhan_va_moi_kieu_pha_deu_bi_bat(setup_test_database, monkeypatch):
    t0 = await _dung_nhan()
    for ten, them, ds, mong in CANH_NHAN:
        assert await _nhan(t0, them, ds) == mong, ten
    that, lot = repo.APPSHEET_CHECK_SQL, []
    for ten, cap in PHA_NHAN.items():
        monkeypatch.setattr(repo, "APPSHEET_CHECK_SQL", thay(that, cap))
        sai = [i for i, (_, them, ds, mong) in enumerate(CANH_NHAN, 1) if await _nhan(t0, them, ds) != mong]
        print(f"PHÁ | nhãn: {ten} | cảnh sai {sai}")
        if not sai:
            lot.append(ten)
    assert not lot, f"kiểu phá LỌT: {lot}"
