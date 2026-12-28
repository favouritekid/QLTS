"""Lượt nạp lịch sử người phụ trách trước T0, trên bảng thật.

A=1, B=2, C=3, quản lý=4, quản trị=9; 5 = lúc gọi là cán bộ nay là quản trị, 6 = lúc gọi là quản
trị nay là cán bộ, 7 = quản trị không có dòng phân công. Tên, số liệu đều bịa.
"""
import asyncio
import hashlib
import importlib.util
from collections import namedtuple
from datetime import timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import event, text

from app import models, schemas
from app.core.constants import UserRole
from app.repositories import kpi_history_backfill_repository as repo
from app.services import admission_service, lead_service, user_service
from app.services import kpi_history_backfill_service as service
from app.utils.exceptions import BusinessRuleViolation
from scripts import backfill_lead_officer_history as script
from tests.conftest import AsyncSessionLocal, engine
from tests.integration.test_kpi_history_locking import bang_dang_khoa

pytestmark = pytest.mark.asyncio

A, B, C, QL, QT = 1, 2, 3, 4, 9
DON_VI = 14
NAM = 2025  # mọi mốc trước T0 đặt trong năm đã qua
NGUONG = "2025-12-31T00:00:00+07:00"
DAU_LO = "Đã trúng tuyển theo QĐ số 9 ngày x. KHÔNG duyệt lại"
EM_APPSHEET = list(range(1001, 1181))
EM_NHAP_THUONG = 1181


def luc(x: str) -> str:
    return f"{NAM}-{x if ' ' in x else x + ' 09:00'}+07"


N = [("07-02", "new", "contacted", A, A)]


def ca(ten, tin, nay=A, dau=None, sua=None, giao=((A, "07-01"),), su=N, goi=(), dv=DON_VI):
    return dict(ten=ten, tin=tin, nay=nay, dau=dau, sua=sua, giao=giao, su=su, goi=goi, dv=dv)


# dau: ctv = đang gắn; go = gỡ, sổ có vết; nguon = nguồn còn 'referral'; don = có đơn nhận em; trong = vết có ô nhưng
# trống; vetcu / vetmoi = chỉ còn vết nguồn rời / tới 'referral'; hong = vết sửa trống nội dung; khac = vết ô khác
CU = "09-01"  # lần sửa cộng tác viên cuối SAU lúc đoạn bắt đầu: đường ngầm có thể đã chạy
TR = "03-24"  # lần sửa cuối TRƯỚC lúc đoạn bắt đầu
CAC_CANH = [
    ca("A giữ suốt, đã tư vấn", 1),
    ca("A→B→A mất cả hai dòng giao, B đổi trạng thái lúc giữ", 0,
       su=N + [("07-10", "contacted", "qualified", B, B), ("07-20", "qualified", "qualified", A, A)]),
    ca("A→B→A mất cả hai dòng giao, B chỉ gọi điện", 0,
       su=N + [("07-20", "contacted", "qualified", A, A)], goi=[("07-10", B)]),
    ca("quản lý từng gọi trong đoạn: cũng là vết người khác", 0, goi=[("07-10", QL)]),
    ca("quản trị gọi trong đoạn: không tính", 1, goi=[("07-10", QT)]),
    ca("CTV đang gắn, có lần sửa CTV sau khi đoạn bắt đầu", 0, dau="ctv", sua=CU),
    ca("CTV đang gắn, rời 'mới' rồi hoàn tác về 'mới'", 0, dau="ctv", sua=CU,
       su=N + [("07-05", "contacted", "new", A, A), ("07-20", "new", "contacted", A, A)]),
    ca("CTV đã gỡ, sổ có vết", 0, dau="go", sua=CU),
    ca("CTV đã gỡ, nguồn còn ghi giới thiệu", 0, dau="nguon", sua=CU),
    ca("CTV đã gỡ, còn đơn nhận em", 0, dau="don", sua=CU),
    ca("mất cả bốn dấu cũ, còn vết nguồn RỜI 'referral'", 0, dau="vetcu", sua=CU),
    ca("chỉ còn vết nguồn ĐỔI SANG 'referral'", 0, dau="vetmoi", sua=CU),
    ca("vết sửa trống nội dung: không loại trừ được", 0, dau="hong", sua=CU),
    ca("vết sửa ô khác: loại trừ được", 1, dau="khac", sua=CU),
    ca("vết có ô CTV nhưng để trống: không phải em có CTV", 1, dau="trong", sua=CU),
    ca("không dấu nào, dù có người sửa CTV", 1, sua=CU),
    ca("CTV đang gắn, lần sửa CTV cuối TRƯỚC đoạn: đường ngầm không thể chạy", 1, dau="ctv", sua=TR),
    ca("nghi vấn, lần sửa CTV cuối TRƯỚC đoạn", 1, dau="vetcu", sua=TR),
    ca("CTV đang gắn, chưa ai sửa CTV bao giờ", 1, dau="ctv"),
    ca("A→B mất dòng rồi B→A có dòng: trông như A giữ suốt", 0, giao=((A, "07-01"), (A, "07-20")),
       su=N + [("07-20", "contacted", "contacted", B, A)]),
    ca("A→B mất dòng giao, sổ trạng thái có ghi, B→A mất cả hai", 0, su=N + [("07-10", "contacted", "contacted", A, B)]),
    ca("giao lại cho chính A", 1, giao=((A, "07-01"), (A, "07-20"))),
    ca("A→B mất dòng, B giữ lúc chụp", 0, nay=B),
    ca("A→B mất dòng, B→C có dòng", 0, nay=C, giao=((A, "07-01"), (C, "07-20")),
       su=N + [("07-20", "contacted", "contacted", B, C)]),
    ca("A→C đủ dòng, đủ vết", 1, nay=C, giao=((A, "07-01"), (C, "07-20")),
       su=N + [("07-20", "contacted", "contacted", A, C)]),
    ca("A→C có dòng, không vết rời A", 0, nay=C, giao=((A, "07-01"), (C, "07-20"))),
    ca("đổi đơn vị SAU đoạn: lấy đơn vị cũ trong lời ghi, không nhầm số ngành", 1, nay=C,
       giao=((A, "07-01"), ("Offering changed from #71 to #72. Unit changed from #13 to #14. Previous officer: 1", "07-20"),
             (C, "07-20 09:01")),
       su=N + [("07-20", "contacted", "contacted", A, None)], dv=13),
    ca("đổi đơn vị sau đoạn, lời ghi đọc không ra", 0, nay=C,
       giao=((A, "07-01"), ("[che]", "07-20"), (C, "07-20 09:01")),
       su=N + [("07-20", "contacted", "contacted", A, None)], dv=None),
    ca("đổi đơn vị GIỮA đoạn mà giữ người", 0,
       giao=((A, "07-01"), ("=Offering changed from #71 to #72. Unit synced #13 -> #14. Officer 1 giữ (đơn vị đích).", "07-15")),
       dv=None),
    ca("lần giao DUY NHẤT nằm ở nhật ký giao hàng loạt", 1, giao=(("@null>1", "07-01"),)),
    ca("giao hàng loạt A→C, người cũ ghi là A", 1, nay=C, giao=((A, "07-01"), ("@1>3", "07-20"))),
    ca("giao hàng loạt B→C: A→B đã mất dòng", 0, nay=C, giao=((A, "07-01"), ("@2>3", "07-20"))),
    ca("giao hàng loạt B→A: trông như A giữ suốt", 0, giao=((A, "07-01"), ("@2>1", "07-20"))),
    ca("giao hàng loạt ghi người cũ TRỐNG", 0, giao=((A, "07-01"), ("@null>1", "07-20"))),
    ca("dòng giao hàng loạt duy nhất đọc không ra", 0, giao=(("@che", "07-01"),)),
    ca("dòng giao hàng loạt kế tiếp đọc không ra", 0, giao=((A, "07-01"), ("@che", "07-20")),
       su=N + [("07-20", "contacted", "contacted", A, A)]),
    ca("em ở kho chung, giao hàng loạt ghi người cũ là B", 0, giao=(("gỡ khỏi A", "07-01"), ("@2>1", "07-20"))),
    ca("em ở kho chung rồi giao hàng loạt, khớp", 1, giao=(("gỡ khỏi A", "07-01"), ("@null>1", "07-20"))),
    ca("người gọi lúc ấy là cán bộ, nay là quản trị", 0, goi=[("07-10", 5)]),
    ca("người gọi lúc ấy là quản trị, nay là cán bộ", 1, goi=[("07-10", 6)]),
    ca("người ấy gọi SAU khi thôi quản trị: vết người khác", 0, goi=[("08-10", 6)]),
    ca("quản trị không có dòng phân công: vẫn tính", 0, goi=[("07-10", 7)]),
    ca("sổ ghi đã gỡ mà lúc chụp vẫn có người: dòng nạp cuối lệch dòng chụp", 0, giao=(("gỡ khỏi A", "07-01"),)),
    ca("giao hàng loạt đọc được người mới, người cũ không ra", 0, giao=(("@che>1", "07-01"),)),
]

SAU = "clock_timestamp()"
_GOI = ("insert into consultation(lead_id,officer_id,method,created_at,consultation_date,reminder_sent) ")
# mỗi việc sau T0 đụng đúng MỘT nguồn, để mỗi chỗ cắt có ca riêng
VIEC_SAU_T0 = {
    "em được giao cho người khác và đổi đơn vị": [
        "update lead set assigned_officer_id=3-(assigned_officer_id%2), unit_id=99"],
    "có dòng giao mới": [
        f"insert into assignment_log(lead_id,officer_id,method,timestamp) select id,2,'manual',{SAU} from lead"],
    "đổi ngành, đổi đơn vị": [
        "insert into assignment_log(lead_id,officer_id,method,reason,timestamp) select id,9,'offering_change_unit_synced',"
        f"'Offering changed from #72 to #73. Unit synced #14 -> #99. Officer 2 giữ (đơn vị đích).',{SAU} from lead"],
    "người mới đổi trạng thái": [
        "insert into lead_status_history(lead_id,changed_at,old_status,new_status,old_assigned_officer_id,new_assigned_officer_id) "
        f"select l.id,{SAU},'contacted','qualified',u,u from lead l, unnest(array[2,3,1]) u"],
    "người mới gọi điện": [
        _GOI + f"select l.id,u,'phone',{SAU},{SAU},false from lead l, unnest(array[1,2,3]) u"],
    "có giao hàng loạt mới": [
        "insert into entity_audit_log(entity_type,entity_id,action,changes,created_at) "
        f"select 'Lead',id,'assigned','{{\"assigned_officer_id\":{{\"old\"\\:1,\"new\"\\:2}}}}',{SAU} from lead"],
    "người từng gọi được nâng lên quản trị": [
        "update \"user\" set role='admin' where id in (1,2,3,4)",
        f"update user_unit_assignment set end_date={SAU}, is_active=false where user_id in (1,2,3,4)",
        f"insert into user_unit_assignment(user_id,unit_id,role,start_date) select u,14,'admin',{SAU} from unnest(array[1,2,3,4]) u"],
    "quản trị bị hạ xuống cán bộ": [
        "update \"user\" set role='officer' where id=9",
        f"update user_unit_assignment set end_date={SAU}, is_active=false where user_id=9",
        f"insert into user_unit_assignment(user_id,unit_id,role,start_date) values (9,14,'officer',{SAU})"],
    "em được gắn cộng tác viên": [
        "update lead set referrer_id=7, source='referral'",
        f"insert into lead_claim(lead_id,collaborator_id,status,created_at) select id,7,'pending',{SAU} from lead "
        "where id not in (select lead_id from lead_claim)",
        "insert into entity_audit_log(entity_type,entity_id,action,changes,created_at) select 'Lead',id,'updated',"
        "'{\"referrer_id\"\\:{\"old\"\\:null,\"new\"\\:7},\"source\"\\:{\"old\"\\:\"website\",\"new\"\\:\"referral\"}}',"
        f"{SAU} from lead"],
}

VET = {
    "go": {"referrer_id": {"old": 7, "new": None}},
    "trong": {"referrer_id": {"old": None, "new": None}},
    "vetcu": {"source": {"old": "referral", "new": "facebook"}},
    "vetmoi": {"source": {"old": "website", "new": "referral"}},
    "khac": {"gpa": {"old": 7, "new": 8}},
    "hong": None,
}


async def _chay(s, *cau):
    for c in cau:
        await s.execute(text(c))


async def _dung_nguoi(s) -> None:
    for u in (13, DON_VI, 99):
        s.add(models.OrganizationUnit(id=u, name=f"Đơn vị thử {u}", type="faculty"))
    await s.flush()
    for i, role in enumerate(["officer"] * 3 + ["manager", "admin", "officer", "admin", "officer", "admin"], 1):
        s.add(models.User(id=i, username=f"nap_{i}", email=f"nap_{i}@example.com", password_hash="x",
                          full_name=f"Người thử {i}", role=role, status="active", unit_id=DON_VI))
    await s.flush()
    phan_cong = [(u, "officer", "01-01", None) for u in (1, 2, 3)] + [
        (4, "manager", "01-01", None), (9, "admin", "01-01", None),
        (5, "officer", "01-01", "08-01"), (5, "admin", "08-01", None),
        (6, "admin", "01-01", "08-01"), (6, "officer", "08-01", None),
    ]
    for u, role, tu, den in phan_cong:
        await s.execute(
            text("insert into user_unit_assignment(user_id,unit_id,role,start_date,end_date,is_active) "
                 "values (:u,:dv,:r,cast(:tu as timestamptz),cast(:den as timestamptz),:on)"),
            dict(u=u, dv=DON_VI, r=role, tu=_gio(tu), den=_gio(den) if den else None, on=den is None),
        )
    s.add(models.Collaborator(id=7, code="CTVTHU7", full_name="CTV thử", phone="0900000007",
                              status="active", unit_id=DON_VI))
    await s.flush()
    await _chay(s, "select setval(pg_get_serial_sequence('\"user\"','id'), 100)",
                "select setval(pg_get_serial_sequence('organization_unit','id'), 100)",
                "select setval(pg_get_serial_sequence('collaborator','id'), 100)")


def _em(i: int, officer, **o) -> models.Lead:
    return models.Lead(**{
        "id": i, "full_name": f"Em thử {i}", "phone": f"09{i:08d}", "source": "facebook",
        "unit_id": DON_VI, "assigned_officer_id": officer, "created_at": _gio("06-01"), **o,
    })


def _gio(x: str):
    from datetime import datetime

    return datetime.fromisoformat(luc(x) + ":00")


async def _dung_dong_canh(s) -> None:
    import json

    for i, c in enumerate(CAC_CANH, 1):
        s.add(_em(i, c["nay"], referrer_id=7 if c["dau"] == "ctv" else None,
                  source="referral" if c["dau"] == "nguon" else "facebook"))
        await s.flush()
        if c["dau"] == "don":
            s.add(models.LeadClaim(lead_id=i, collaborator_id=7, status="pending", created_at=_gio("04-10")))
        if c["dau"] in VET:
            vet = VET[c["dau"]]
            await s.execute(
                text("insert into entity_audit_log(entity_type,entity_id,action,changes,created_at) "
                     "values ('Lead',:i,'updated',cast(:c as jsonb),cast(:t as timestamptz))"),
                dict(i=i, c=None if vet is None else json.dumps(vet), t=_gio("04-10")),
            )
        for nguoi, ngay in c["giao"]:
            if isinstance(nguoi, int):
                s.add(models.AssignmentLog(lead_id=i, officer_id=nguoi, method="manual", timestamp=_gio(ngay)))
            elif nguoi.startswith("@"):
                if nguoi == "@che":
                    doi = "[che]"
                else:
                    cu, moi = nguoi[1:].split(">")
                    doi = {"assigned_officer_id": {"old": None if cu == "null" else (cu if cu == "che" else int(cu)), "new": int(moi)}}
                await s.execute(
                    text("insert into entity_audit_log(entity_type,entity_id,action,changes,created_at) "
                         "values ('Lead',:i,'assigned',cast(:c as jsonb),cast(:t as timestamptz))"),
                    dict(i=i, c=json.dumps(doi), t=_gio(ngay)),
                )
            else:
                s.add(models.AssignmentLog(
                    lead_id=i, officer_id=9, reason=nguoi.lstrip("="), timestamp=_gio(ngay),
                    method="offering_change_unit_synced" if nguoi.startswith("=") else "system_auto_reassign"))
        for ngay, cu, moi, o_cu, o_moi in c["su"]:
            s.add(models.LeadStatusHistory(lead_id=i, changed_at=_gio(ngay), old_status=cu, new_status=moi,
                                           old_assigned_officer_id=o_cu, new_assigned_officer_id=o_moi))
        for ngay, nguoi in c["goi"]:
            s.add(models.Consultation(lead_id=i, officer_id=nguoi, method="phone",
                                      created_at=_gio(ngay), consultation_date=_gio(ngay)))
        await s.flush()


async def _dung_appsheet(s) -> None:
    for i in EM_APPSHEET + [EM_NHAP_THUONG]:
        s.add(_em(i, None, created_via="import", created_at=_gio("11-10")))
    await s.flush()
    for i in EM_APPSHEET:
        s.add(models.Consultation(lead_id=i, officer_id=9, method="system", notes=DAU_LO,
                                  created_at=_gio("11-10"), consultation_date=_gio("11-10")))
    await s.flush()


def _migration():
    tep = Path(__file__).parents[2] / "alembic" / "versions" / "kpihist20261227_lead_officer_history.py"
    spec = importlib.util.spec_from_file_location("kpihist_cho_ca_nap", tep)
    mo_dun = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mo_dun)
    return mo_dun


async def dat_control(s, *, moc_ctv):
    """Đúng câu chụp và câu dựng hàng control của migration; riêng mốc sửa CTV thì ca tự đặt."""
    mig = _migration()
    await _chay(s, "delete from lead_officer_history", "delete from kpi_history_control")
    t0 = await s.scalar(text("select clock_timestamp()"))
    for cau in (mig.SNAPSHOT_SQL, mig.INSERT_CONTROL_SQL):
        await s.execute(text(cau.replace("v_t0", "cast(:t0 as timestamptz)")), {"t0": t0})
    await s.execute(text("update kpi_history_control set referrer_edit_until=:m"), {"m": moc_ctv})
    return t0


async def nghi_van(s):
    return await s.scalar(text("select referrer_suspect_lead_ids from kpi_history_control"))


async def chup_t0(moc_ctv=CU):
    """Đóng T0 như migration làm: xoá sổ do trigger ghi lúc dựng, chụp mọi em, chốt hàng control."""
    async with AsyncSessionLocal() as s:
        t0 = await dat_control(s, moc_ctv=None if moc_ctv is None else _gio(moc_ctv))
        await s.commit()
        return t0


async def dung_canh(*, appsheet: bool = False, moc_ctv=CU):
    async with AsyncSessionLocal() as s:
        await _dung_nguoi(s)
        await _dung_dong_canh(s)
        if appsheet:
            await _dung_appsheet(s)
        await s.commit()
    return await chup_t0(moc_ctv)


KetLuan = namedtuple("KetLuan", "dong dau")


async def ket_luan(t0, truoc=(), nghi_sql=None) -> KetLuan:
    """Đọc + kết luận đúng như script, mỗi cảnh theo mốc sửa CTV của nó; việc ``truoc`` làm rồi hoàn tác."""
    async with AsyncSessionLocal() as s:
        if nghi_sql is None:
            nghi = await nghi_van(s)
        else:
            # bản phá của câu chốt dấu: chốt lại trên dữ liệu đúng lúc T0
            nghi = list((await s.execute(text(nghi_sql))).scalars())
        await _chay(s, *truoc)
        dong, dau = [], {}
        for moc in (None, TR, CU):
            rows = await repo.fetch_history(s, t0=t0, ctv_edit=None if moc is None else _gio(moc), suspect=nghi)
            for r in rows:
                so = r["lead_id"]
                if so <= len(CAC_CANH) and CAC_CANH[so - 1]["sua"] == moc:
                    dong.append((so, r["id"], r["ng"], r["dv"], r["tin"]))
                    dau.setdefault(so, (r["tin"], r["dv"]))
        await s.rollback()
        return KetLuan(sorted(dong, key=str), dau)


async def test_tung_canh_va_chin_viec_sau_t0(setup_test_database):
    t0 = await dung_canh()
    goc = await ket_luan(t0)
    sai = []
    for so, canh in enumerate(CAC_CANH, 1):
        tin, dv = goc.dau[so]
        if tin != bool(canh["tin"]) or dv != canh["dv"]:
            sai.append((so, canh["ten"], tin, dv))
    assert not sai, f"cảnh sai kết luận: {sai}"

    lech = {}
    for ten, lenh in VIEC_SAU_T0.items():
        sau = await ket_luan(t0, truoc=lenh)
        if sau.dong != goc.dong:
            lech[ten] = len(set(sau.dong) ^ set(goc.dong))
    assert not lech, f"nạp muộn đổi kết quả: {lech}"


# ---------------------------------------------------------------- trọn đường script


def _tham_so(tmp_path, monkeypatch, ds, *, ghi: bool, nguong: str = NGUONG):
    tep = tmp_path / "ds.txt"
    tep.write_bytes("\n".join(map(str, ds)).encode())
    monkeypatch.setenv(script.ENABLE_VAR, "1")
    monkeypatch.setattr(script, "APPROVED_APPSHEET_SHA256", hashlib.sha256(tep.read_bytes()).hexdigest())
    return [
        "--appsheet-ids", str(tep),
        "--referrer-edit-limit", nguong,
    ] + (["--apply"] if ghi else [])


async def _chay_script(tmp_path, monkeypatch, ds=EM_APPSHEET, *, ghi: bool, nguong: str = NGUONG):
    async with AsyncSessionLocal() as s:
        monkeypatch.setenv(script.TARGET_VAR, await repo.current_database(s))
    return await script.main(_tham_so(tmp_path, monkeypatch, ds, ghi=ghi, nguong=nguong))


async def _dong_nap():
    async with AsyncSessionLocal() as s:
        rows = await s.execute(text(
            "select lead_id, officer_id, unit_id, effective_at, source, is_trusted, source_row_key, txid "
            "from lead_officer_history where source in ('backfill','appsheet_import','backfill_unknown') "
            "order by source_row_key"))
        da_nap = await s.scalar(text("select history_loaded_at from kpi_history_control"))
        return [tuple(r) for r in rows.all()], da_nap


async def test_chay_thu_khong_ghi_roi_ghi_roi_chay_lai(setup_test_database, tmp_path, monkeypatch, capsys):
    t0 = await dung_canh(appsheet=True)

    thu = await _chay_script(tmp_path, monkeypatch, ghi=False)
    assert await _dong_nap() == ([], None)
    assert not thu.blockers and thu.rows_written == 0
    ten = {c["ten"]: so for so, c in enumerate(CAC_CANH, 1)}
    assert ten["mất cả bốn dấu cũ, còn vết nguồn RỜI 'referral'"] in thu.distrusted["r_collaborator"]
    assert thu.appsheet_leads == len(EM_APPSHEET)
    assert thu.unknown_leads == [EM_NHAP_THUONG] == thu.plain_import_leads
    assert thu.assigned_rows == sum(1 for c in CAC_CANH for g in c["giao"] if str(g[0]).startswith("@"))
    in_ra = capsys.readouterr().out
    for doan in ("đang gắn cộng tác viên", "referrer_edit_until", "trước mốc", "chỉ dựa vào loại trừ",
                 "mã em mẫu", "'assigned'", "lệch dòng chụp", "CHẠY THỬ", "Trước lượt chạy này sổ CHƯA nạp."):
        assert doan in in_ra, doan
    for dau, so_em in thu.mark_counts.items():
        assert f"  - {dau}: {so_em} em (đo lúc chạy)" in in_ra, dau
    gio_t0 = t0.astimezone(timezone(timedelta(hours=7))).strftime("%d/%m/%Y %H:%M")
    assert f"T0: {gio_t0} (+07:00)" in in_ra
    assert "referrer_edit_until: 01/09/2025 09:00 (+07:00) (ngưỡng 31/12/2025 00:00 (+07:00))" in in_ra
    assert "+00:00" not in in_ra

    that = await _chay_script(tmp_path, monkeypatch, ghi=True)
    dong, da_nap = await _dong_nap()
    assert da_nap is not None and that.applied and that.rows_written == len(dong)
    assert len(dong) == thu.chain_rows + len(EM_APPSHEET) + 1
    nguon = [d[4] for d in dong]
    assert nguon.count("appsheet_import") == len(EM_APPSHEET) and nguon.count("backfill_unknown") == 1
    assert all(d[7] is None for d in dong)
    assert all(d[1] is None and not d[5] for d in dong if d[4] != "backfill")

    assert "Đọc lại sau khi ghi: còn đủ các dòng vừa ghi, khớp bằng chứng." in capsys.readouterr().out
    lai = await _chay_script(tmp_path, monkeypatch, ghi=True)
    assert lai.already_loaded_at == da_nap and lai.rows_written == 0 and not lai.applied
    gio_nap = da_nap.astimezone(timezone(timedelta(hours=7))).strftime("%d/%m/%Y %H:%M")
    in_ra = capsys.readouterr().out
    assert f"ĐÃ NẠP lúc {gio_nap} (+07:00)" in in_ra and "CHƯA nạp" not in in_ra
    assert await _dong_nap() == (dong, da_nap)


async def _tham_so_ghi_that(tmp_path, monkeypatch) -> list:
    """Đủ mọi thứ để ``main()`` ghi thật; ca gọi nó chỉ làm hỏng MỘT điều."""
    async with AsyncSessionLocal() as s:
        monkeypatch.setenv(script.TARGET_VAR, await repo.current_database(s))
    return _tham_so(tmp_path, monkeypatch, EM_APPSHEET, ghi=True)


async def test_lenh_ghi_that_thieu_co_cho_phep_thi_khong_ghi(setup_test_database, tmp_path, monkeypatch):
    await dung_canh(appsheet=True)
    tham_so = await _tham_so_ghi_that(tmp_path, monkeypatch)
    monkeypatch.delenv(script.ENABLE_VAR)
    with pytest.raises(BusinessRuleViolation, match=script.ENABLE_VAR):
        await script.main(tham_so)
    assert await _dong_nap() == ([], None)


async def test_lenh_ghi_that_sai_ten_csdl_thi_khong_ghi(setup_test_database, tmp_path, monkeypatch):
    await dung_canh(appsheet=True)
    tham_so = await _tham_so_ghi_that(tmp_path, monkeypatch)
    monkeypatch.setenv(script.TARGET_VAR, "qlts_khac")
    with pytest.raises(BusinessRuleViolation, match=script.TARGET_VAR):
        await script.main(tham_so)
    assert await _dong_nap() == ([], None)


async def test_du_so_nhung_sai_mot_em_thi_dung(setup_test_database, tmp_path, monkeypatch):
    await dung_canh(appsheet=True)
    ds = EM_APPSHEET[:-1] + [EM_NHAP_THUONG]
    assert len(ds) == len(EM_APPSHEET)
    with pytest.raises(BusinessRuleViolation, match="không khớp từng em"):
        await _chay_script(tmp_path, monkeypatch, ds, ghi=True)
    assert await _dong_nap() == ([], None)


async def test_dong_may_cung_mau_ghi_sau_t0_khong_lam_em_thanh_em_cua_lo(setup_test_database, tmp_path, monkeypatch):
    """Em nhập thường nhận một dòng máy cùng mẫu sau T0: thêm em ấy vào danh sách thì vẫn dừng, không thêm thì vẫn nạp y như cũ."""
    await dung_canh(appsheet=True)
    async with AsyncSessionLocal() as s:
        s.add(models.Consultation(lead_id=EM_NHAP_THUONG, officer_id=9, method="system", notes=DAU_LO))
        await s.commit()
    with pytest.raises(BusinessRuleViolation, match="không khớp từng em"):
        await _chay_script(tmp_path, monkeypatch, EM_APPSHEET + [EM_NHAP_THUONG], ghi=True)
    assert await _dong_nap() == ([], None)
    ket = await _chay_script(tmp_path, monkeypatch, ghi=True)
    assert (ket.appsheet_leads, ket.appsheet_lot_total) == (len(EM_APPSHEET), len(EM_APPSHEET))
    assert ket.unknown_leads == [EM_NHAP_THUONG]


async def _xoa_cung_roi_nap_lai(em: int) -> None:
    async with AsyncSessionLocal() as s:
        await _chay(s, f"create temp table cuu on commit drop as select * from lead where id={em}",
                    f"delete from lead where id={em}", "insert into lead select * from cuu")
        await s.commit()


async def test_em_bi_xoa_cung_roi_nap_lai_sau_t0_thi_dung_toi_khi_co_lai_dong_chup(
    setup_test_database, tmp_path, monkeypatch, capsys
):
    """Danh sách em ở T0 phải là bản đã chốt, không suy từ các dòng chụp còn lại."""
    t0 = await dung_canh(appsheet=True)
    await _xoa_cung_roi_nap_lai(EM_NHAP_THUONG)
    with pytest.raises(BusinessRuleViolation, match="không còn dòng chụp T0"):
        await _chay_script(tmp_path, monkeypatch, ghi=True)
    assert await _dong_nap() == ([], None)
    assert f"không còn dòng chụp T0: 1 [{EM_NHAP_THUONG}]" in capsys.readouterr().out

    async with AsyncSessionLocal() as s:
        s.add(models.LeadOfficerHistory(lead_id=EM_NHAP_THUONG, unit_id=DON_VI, effective_at=t0, source="snapshot"))
        await s.commit()
    assert (await _chay_script(tmp_path, monkeypatch, ghi=True)).unknown_leads == [EM_NHAP_THUONG]


async def test_em_tao_sau_t0_mang_ma_nho_hon_em_da_co_thi_van_nap(setup_test_database, tmp_path, monkeypatch):
    """Trước T0 có em chèn thẳng mã cao hơn dãy số: em tạo sau T0 mang mã nằm giữa, không phải em bị xoá rồi nạp lại."""
    await dung_canh(appsheet=True)
    async with AsyncSessionLocal() as s:
        s.add(_em(500, A))
        await s.commit()
    ket = await _chay_script(tmp_path, monkeypatch, ghi=True)
    assert ket.applied and ket.missing_snapshot == []
    assert 500 not in {d[0] for d in (await _dong_nap())[0]}


def _xen_vao_sau_luot_doc_dau(monkeypatch, viec) -> None:
    """``viec`` chạy đúng MỘT lần, khi lượt nạp đã đọc xong bằng chứng mà chưa khoá ``lead``."""
    doc_that, con_lai = repo.fetch_unassigned_leads, [viec]

    async def doc_roi_co_nguoi_xen(db, **tham_so):
        ket = await doc_that(db, **tham_so)
        if con_lai:
            await con_lai.pop()()
        return ket

    monkeypatch.setattr(repo, "fetch_unassigned_leads", doc_roi_co_nguoi_xen)


async def test_em_bi_xoa_roi_nap_lai_dung_luc_dang_nap_thi_hoan_tac(setup_test_database, tmp_path, monkeypatch):
    await dung_canh(appsheet=True)
    _xen_vao_sau_luot_doc_dau(monkeypatch, lambda: _xoa_cung_roi_nap_lai(EM_NHAP_THUONG))
    with pytest.raises(BusinessRuleViolation, match="hoàn tác.*không còn dòng chụp T0"):
        await _chay_script(tmp_path, monkeypatch, ghi=True)
    assert await _dong_nap() == ([], None)


async def _phuc_hoi_cuoc_goi_cu() -> None:
    """Cuộc gọi của B cho em 1 giữa lúc A phụ trách, giờ trước T0, nay mới được nạp lại vào bảng."""
    async with AsyncSessionLocal() as s:
        s.add(models.Consultation(lead_id=1, officer_id=B, method="phone", created_at=_gio("07-10"), consultation_date=_gio("07-10")))
        await s.commit()


async def test_dong_cu_duoc_phuc_hoi_dung_luc_dang_nap_thi_hoan_tac(setup_test_database, tmp_path, monkeypatch):
    """Lượt nạp đã đọc xong và kết luận em 1 tin được, rồi bằng chứng ngược lại mới xuất hiện."""
    await dung_canh(appsheet=True)
    _xen_vao_sau_luot_doc_dau(monkeypatch, _phuc_hoi_cuoc_goi_cu)
    with pytest.raises(BusinessRuleViolation, match=r"em_khac_bang_chung_doc_lai': \[1\]"):
        await _chay_script(tmp_path, monkeypatch, ghi=True)
    assert await _dong_nap() == ([], None)

    assert (await _chay_script(tmp_path, monkeypatch, ghi=True)).applied
    assert [d[5] for d in (await _dong_nap())[0] if d[0] == 1] == [False]


@pytest.mark.parametrize("ghi", [False, True])
async def test_dong_cu_duoc_phuc_hoi_sau_khi_nap_thi_chay_lai_neu_ten_em(setup_test_database, tmp_path, monkeypatch, capsys, ghi):
    await dung_canh(appsheet=True)
    await _chay_script(tmp_path, monkeypatch, ghi=True)
    truoc = await _dong_nap()
    assert [d[5] for d in truoc[0] if d[0] == 1] == [True], "tiền đề: em 1 đang được tin"
    await _phuc_hoi_cuoc_goi_cu()
    capsys.readouterr()
    with pytest.raises(BusinessRuleViolation, match="khác bằng chứng đọc lại"):
        await _chay_script(tmp_path, monkeypatch, ghi=ghi)
    assert "Em có dòng đã nạp khác bằng chứng đọc lại: 1 [1]" in capsys.readouterr().out
    assert await _dong_nap() == truoc


async def test_em_appsheet_bi_sua_tay_dung_luc_dang_nap_thi_hoan_tac(setup_test_database, tmp_path, monkeypatch):
    """Danh sách AppSheet đã được so xong rồi em mới thôi là em nhập: nhãn dựng từ danh sách vẫn y hệt, chỉ phép so ấy thấy được."""
    await dung_canh(appsheet=True)

    async def sua_tay():
        async with AsyncSessionLocal() as s:
            await _chay(s, "update lead set created_via='manual' where id=1001")
            await s.commit()

    _xen_vao_sau_luot_doc_dau(monkeypatch, sua_tay)
    with pytest.raises(BusinessRuleViolation, match="hoàn tác.*Danh sách mã em AppSheet không khớp.*1001"):
        await _chay_script(tmp_path, monkeypatch, ghi=True)
    assert await _dong_nap() == ([], None)


async def test_dong_cu_duoc_phuc_hoi_sau_luot_doc_cuoi_thi_lenh_nap_bao_ngay(setup_test_database, tmp_path, monkeypatch, capsys):
    """Nhật ký giao hàng loạt không có khoá ngoại tới ``lead``: khoá ``lead`` không giữ được người phục hồi nó tới hết lượt nạp."""
    await dung_canh(appsheet=True)
    kiem_that = service._verify

    async def kiem_xong_co_nguoi_xen(db, *tham_so):
        da_ghi = await kiem_that(db, *tham_so)
        async with AsyncSessionLocal() as s:
            s.add(models.EntityAuditLog(entity_type="Lead", entity_id=1, action="assigned", created_at=_gio("07-10"),
                                        changes={"assigned_officer_id": {"old": B, "new": A}}))
            await asyncio.wait_for(s.commit(), 5)
        return da_ghi

    monkeypatch.setattr(service, "_verify", kiem_xong_co_nguoi_xen)
    with pytest.raises(BusinessRuleViolation, match="ĐÃ GHI, nhưng đọc lại ngay sau đó thì khác"):
        await _chay_script(tmp_path, monkeypatch, ghi=True)
    assert "Em có dòng đã nạp khác bằng chứng đọc lại: 1 [1]" in capsys.readouterr().out
    dong, da_nap = await _dong_nap()
    assert dong and da_nap is not None


async def test_hai_dong_giao_cung_gio_thi_ma_dong_tang_dung_thu_tu_so_giao(setup_test_database, tmp_path, monkeypatch):
    """Đổi ngành gỡ người rồi chia lại trong MỘT giao dịch: hai dòng sổ giao mang cùng giờ. Sổ xếp theo giờ rồi theo mã dòng, nên chèn sai thứ
    tự là em đang có người đọc ra thành trống người."""
    await dung_canh(appsheet=True)
    async with AsyncSessionLocal() as s:
        for nguoi, cach in ((QT, "system_auto_reassign"), (A, "automatic")):
            await _chay(s, "insert into assignment_log(lead_id,officer_id,method,timestamp) "
                           f"values (1,{nguoi},'{cach}','2025-07-20 09:00+07')")
        await s.commit()
    await _chay_script(tmp_path, monkeypatch, ghi=True)
    async with AsyncSessionLocal() as s:
        doc_ra = await s.scalars(text(
            "select officer_id from lead_officer_history where lead_id=1 and source='backfill' order by effective_at, id"))
        assert list(doc_ra) == [A, None, A]


CUA_EM_1 = "lead_id=1 and source_row_key is not null"


@pytest.mark.parametrize("phuc_hoi, em_khac", [
    pytest.param(["delete from lead_officer_history where source_row_key is not null",
                  "update kpi_history_control set history_loaded_at=null"], r"\d+ em có dòng khác, ví dụ \[1, 2, 3, ", id="so_trong"),
    pytest.param(["insert into assignment_log(lead_id,officer_id,method,timestamp) values (1,1,'manual','2025-07-20 09:00+07')",
                  "insert into lead_officer_history(lead_id,officer_id,unit_id,effective_at,source,source_row_key) "
                  "select 1,1,14,timestamp,'backfill','assignment_log'||chr(58)||id from assignment_log where lead_id=1 and timestamp>'2025-07-02'"],
                 r"1 em có dòng khác, ví dụ \[1\]", id="thua_mot_dong"),
    pytest.param(["delete from consultation where lead_id=1", f"update lead_officer_history set is_trusted=true where {CUA_EM_1}"],
                 r"1 em có dòng khác, ví dụ \[1\]", id="khac_mot_o"),
    pytest.param([f"update lead_officer_history set id=nextval('lead_officer_history_id_seq') where {CUA_EM_1}"],
                 r"1 em có dòng khác, ví dụ \[1\]", id="khac_ma_dong"),
])
async def test_so_bi_phuc_hoi_de_len_ngay_sau_khi_ghi_thi_lenh_nap_khong_bao_khop(
    setup_test_database, tmp_path, monkeypatch, capsys, phuc_hoi, em_khac
):
    """Phục hồi đè một bản sao: sổ trong đó vẫn khớp bằng chứng trong đó, nên chỉ phép so với các dòng vừa ghi thấy được. Mỗi cảnh khác đúng
    MỘT điều: bản sao chưa nạp; nạp khi em 1 còn thêm một dòng giao; nạp khi chưa có cuộc gọi của B; cùng nội dung mà dòng của em 1 mang mã
    khác."""
    await dung_canh(appsheet=True)
    await _phuc_hoi_cuoc_goi_cu()
    nap_that = service.load_history

    async def phuc_hoi_roi_doc_lai(db, **tham_so):
        async with AsyncSessionLocal() as s:
            await _chay(s, *phuc_hoi)
            await s.commit()
        ket = await nap_that(db, **tham_so)
        assert not ket.blockers, "tiền đề: sổ khớp bằng chứng đang có"
        return ket

    monkeypatch.setattr(service, "load_history", phuc_hoi_roi_doc_lai)
    with pytest.raises(BusinessRuleViolation, match=rf"ĐÃ GHI, nhưng đọc lại ngay sau đó thì khác: Sổ không còn đúng các dòng vừa ghi \({em_khac}"):
        await _chay_script(tmp_path, monkeypatch, ghi=True)
    in_ra = capsys.readouterr().out
    assert "ĐÃ GHI" in in_ra and "khớp bằng chứng" not in in_ra


async def test_luot_nap_da_giu_em_thi_khong_khoa_them_bang_nao(setup_test_database, tmp_path, monkeypatch):
    """Vừa giữ ``lead`` vừa chờ một bảng con là chờ chéo với lượt đang phục hồi bảng con ấy."""
    await dung_canh(appsheet=True)
    khoa_that, kiem_that, thay = service.lock_leads, service._verify, []

    async def khoa_roi_ghi_lai(db, **tham_so):
        await khoa_that(db, **tham_so)
        thay.append(await bang_dang_khoa(db))

    async def kiem_roi_ghi_lai(db, *tham_so):
        da_ghi = await kiem_that(db, *tham_so)
        thay.append(await bang_dang_khoa(db))
        return da_ghi

    monkeypatch.setattr(service, "lock_leads", khoa_roi_ghi_lai)
    monkeypatch.setattr(service, "_verify", kiem_roi_ghi_lai)
    assert (await _chay_script(tmp_path, monkeypatch, ghi=True)).applied
    luc_giu_em, cuoi = thay
    assert "lead" in luc_giu_em and "consultation" in cuoi, "tiền đề"
    assert cuoi - luc_giu_em == set()


async def test_lo_dang_giu_nhieu_em_thi_luot_nap_cho_chu_khong_khoa_cheo(setup_test_database, tmp_path, monkeypatch):
    """Mỗi dòng nạp giữ một em tới hết giao dịch. Lô đang giữ em 5 rồi xin em 1 mà lượt nạp đã giữ em 1 và đang chờ em 5 là vòng chờ."""
    await dung_canh(appsheet=True)
    async with AsyncSessionLocal() as lo, AsyncSessionLocal() as soi:
        await _chay(lo, "select id from lead where id=5 for update")
        nap = asyncio.create_task(_chay_script(tmp_path, monkeypatch, ghi=True))
        for _ in range(400):
            if await soi.scalar(text("select exists(select 1 from pg_locks where not granted)")):
                break
            assert not nap.done(), "lượt nạp chạy xong mà không chờ ai"
            await asyncio.sleep(0.02)
        else:
            raise AssertionError("lượt nạp không tới điểm chờ")
        await _chay(lo, "select id from lead where id=1 for update")
        await lo.commit()
        ket = await asyncio.wait_for(nap, 30)
    assert ket.applied and ket.rows_written == len((await _dong_nap())[0])


async def test_moc_muon_hon_nguong_thi_dung(setup_test_database, tmp_path, monkeypatch):
    await dung_canh(appsheet=True)
    with pytest.raises(BusinessRuleViolation, match="referrer_edit_until"):
        await _chay_script(tmp_path, monkeypatch, ghi=True, nguong=f"{NAM}-08-31T00:00:00+07:00")
    assert await _dong_nap() == ([], None)


@pytest.mark.parametrize("cho", ["sau khi chèn một nửa", "hậu điều kiện", "dòng chèn sai"])
async def test_hong_giua_chung_thi_khong_con_dong_nao(setup_test_database, tmp_path, monkeypatch, cho):
    await dung_canh(appsheet=True)
    that = repo.insert_rows

    async def nua_chung(db, rows):
        await that(db, rows[: len(rows) // 2])
        raise RuntimeError("đứt giữa chừng")

    async def thieu_mot_dong(db, rows):
        await that(db, rows[1:])

    if cho == "sau khi chèn một nửa":
        monkeypatch.setattr(repo, "insert_rows", nua_chung)
        loi = pytest.raises(RuntimeError, match="đứt giữa chừng")
    elif cho == "hậu điều kiện":
        async def sai(db, **_):
            return {"em_thieu_dong": 1}

        monkeypatch.setattr(repo, "postconditions", sai)
        loi = pytest.raises(BusinessRuleViolation, match="Hậu điều kiện")
    else:
        monkeypatch.setattr(repo, "insert_rows", thieu_mot_dong)
        loi = pytest.raises(BusinessRuleViolation, match="Hậu điều kiện")
    with loi:
        await _chay_script(tmp_path, monkeypatch, ghi=True)
    assert await _dong_nap() == ([], None)


# ---------------------------------------------------------------- đường thật của ứng dụng


async def _lam_qua_ung_dung() -> None:
    """Nâng người từng gọi lên quản trị, gắn cộng tác viên qua sửa em, giao hàng loạt: đúng đường thật."""
    async with AsyncSessionLocal() as s:
        quan_tri = await s.get(models.User, QT)
        nguoi = await s.get(models.User, B)
        _, sau = await user_service.update_user(
            s, nguoi, schemas.UserUpdate(role=UserRole.ADMIN), assigned_by_user_id=QT)
        await s.commit()
        await sau()
        await s.refresh(quan_tri)
        _, sau = await lead_service.update_lead(s, 1, schemas.LeadUpdate(referrer_id=7), quan_tri)
        await s.commit()
        await sau()


async def _ho_so(lead_id: int) -> int:
    async with AsyncSessionLocal() as s:
        p = models.AdmissionProfile(lead_id=lead_id, status="submitted", citizen_id=f"0123450{lead_id:05d}",
                                    academic_year=NAM, version=1, applied_rules={})
        s.add(p)
        await s.commit()
        return p.id


async def _giao_hang_loat(profile_id: int, officer_id: int) -> None:
    async with AsyncSessionLocal() as s:
        kq = await admission_service.bulk_assign(s, [profile_id], officer_id, await s.get(models.User, QT))
        assert kq["success_count"] == 1, kq
        await s.commit()


async def test_nap_muon_qua_duong_that_ra_y_het(setup_test_database, tmp_path, monkeypatch):
    await dung_canh(appsheet=True)
    ho_so = await _ho_so(1)
    await _chay_script(tmp_path, monkeypatch, ghi=True)
    truoc, _ = await _dong_nap()

    await _lam_qua_ung_dung()
    await _giao_hang_loat(ho_so, C)
    async with AsyncSessionLocal() as s:
        # việc vừa làm phải thật sự để lại dấu ở đúng các nguồn mà lượt nạp đọc
        assert (await s.get(models.User, B)).role == "admin"
        assert (await s.get(models.Lead, 1)).referrer_id == 7
        assert await s.scalar(text(
            "select count(*) from entity_audit_log where entity_type='Lead' and action='assigned' and entity_id=1")) == 1
        await _chay(s, "delete from lead_officer_history where source in ('backfill','appsheet_import','backfill_unknown')",
                    "update kpi_history_control set history_loaded_at=null")
        await s.commit()

    await _chay_script(tmp_path, monkeypatch, ghi=True)
    sau, _ = await _dong_nap()
    assert sau == truoc


async def test_em_chi_giao_hang_loat_va_mot_dong_sau_t0(setup_test_database, tmp_path, monkeypatch):
    async with AsyncSessionLocal() as s:
        await _dung_nguoi(s)
        s.add(_em(1, None))
        await s.flush()
        await _dung_appsheet(s)
        await s.commit()
    ho_so = await _ho_so(1)
    await _giao_hang_loat(ho_so, A)
    await chup_t0()
    await _giao_hang_loat(ho_so, C)  # một dòng sau T0

    await _chay_script(tmp_path, monkeypatch, ghi=True)
    dong, _ = await _dong_nap()
    cua_em = [d for d in dong if d[0] == 1]
    assert [(d[1], d[2], d[4], d[5], d[6].split(":")[0]) for d in cua_em] == [
        (A, DON_VI, "backfill", True, "entity_audit_log")
    ]


async def test_khoa_hang_control_truoc_moi_cau_doc_va_ghi(setup_test_database, tmp_path, monkeypatch):
    await dung_canh(appsheet=True)
    cau = []

    def ghi_lai(conn, cursor, statement, parameters, context, executemany):
        cau.append(" ".join(statement.split()).lower())

    event.listen(engine.sync_engine, "before_cursor_execute", ghi_lai)
    try:
        await _chay_script(tmp_path, monkeypatch, ghi=False)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", ghi_lai)
    # ``_chay_script`` hỏi tên CSDL để đặt biến môi trường trước khi gọi script: không phải câu đọc dữ liệu.
    cua_luot = [c for c in cau if c != "select current_database()" and not c.startswith("set local")]
    assert "from kpi_history_control" in cua_luot[0] and "for update" in cua_luot[0], cua_luot[:3]
