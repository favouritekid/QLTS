"""Diễn tập lùi bản — nạp dữ liệu GIẢ (chạy TRONG container one-off của ảnh backend bản cũ, thư mục ``tests/`` gắn chỉ đọc).

Fail-closed: chỉ chạy khi có ``CHO_PHEP_DIEN_TAP_LUI=1`` VÀ tên CSDL đúng ``qlts_dientap`` VÀ chưa có hồ sơ nào. In số đếm; mật khẩu
giả sinh lúc chạy, chỉ ghi vào tệp ``/ra/du-lieu.json`` cho script gọi thử đọc.
"""
import asyncio
import json
import os
import secrets
from datetime import datetime, timezone

from sqlalchemy import text

import app.database as csdl
from app import models
from app.database import AsyncSessionLocal
from app.security import get_password_hash
from app.services.system_config_service import CURRENT_INTAKE_YEAR_KEY
import tests.fixtures.hoi_dong_seed as hds

TEN_CSDL = "qlts_dientap"
#: Bảng GIỮ nguyên sau khi dựng lược đồ bằng chuỗi migration (dữ liệu tham chiếu do migration nạp trùng mã với bộ giả ⇒ dọn hết).
BANG_GIU = ("alembic_version", "casbin_rule", "spatial_ref_sys")

_chen_goc = hds.chen


async def _chen_co_moc(conn, bang, **cot):
    """CSDL dựng bằng migration đòi mốc nộp lần đầu + thông tư áp dụng cho hồ sơ đã nộp."""
    if bang == "admission_profile" and cot.get("status") != "draft":
        cot.update(
            first_submitted_at=hds.LUC,
            first_submitted_source="submit_transition",
            applicable_circular="TT05_2021",
            applicable_circular_source="default_first_submit",
        )
    return await _chen_goc(conn, bang, **cot)


hds.chen = _chen_co_moc


async def main() -> None:
    if os.environ.get("CHO_PHEP_DIEN_TAP_LUI") != "1":
        raise SystemExit("thiếu CHO_PHEP_DIEN_TAP_LUI=1")
    # Nhập SAU khi thay ``hds.chen``: hai mô-đun này đọc tên ``chen`` của bộ nạp lúc nhập.
    import tests.api.gd2b_lan_xet_tro_giup as tro_giup

    tro_giup.chen = _chen_co_moc
    ma, pid = {}, {}
    async with csdl.engine.begin() as c:
        ten = (await c.execute(text("SELECT current_database()"))).scalar_one()
        if ten != TEN_CSDL:
            raise SystemExit("sai CSDL: chỉ chạy trên %s" % TEN_CSDL)
        if (await c.execute(text("SELECT count(*) FROM admission_profile"))).scalar_one() != 0:
            raise SystemExit("đã có hồ sơ — không nạp đè")
        bang = [
            r[0]
            for r in (
                await c.execute(
                    text("SELECT quote_ident(tablename) FROM pg_tables WHERE schemaname = 'public' AND tablename <> ALL(:g) ORDER BY 1"),
                    {"g": list(BANG_GIU)},
                )
            ).all()
        ]
        await c.execute(text("SET LOCAL session_replication_role = replica"))
        await c.execute(text("TRUNCATE %s RESTART IDENTITY" % ", ".join(bang)))
        await c.execute(text("SET LOCAL session_replication_role = origin"))
        d = await tro_giup.nen_lan_xet(c)

        async def nhom(khoa, tu, n, **kw):
            ma[khoa], pid[khoa] = [], []
            for i in range(tu, tu + n):
                pid[khoa].append(await tro_giup.ho_so_xet(c, d, i, full_name="Họ Giả Số %d" % i, **kw))
                ma[khoa].append(hds.ma_gia(i))

        await nhom("dat", 41001, 30)
        await nhom("duoi_san", 43001, 4, nv=(("duoc_cd", "cq", "g1"),), nganh_hoc_phi="duoc_cd")
        await nhom("thieu_giay_hp", 44001, 4, du_giay_hoc_phi=False)
        u1 = d["u1"]

    luc = datetime.now(timezone.utc)
    mk, nguoi = {}, {}
    async with AsyncSessionLocal() as db:
        for tk, vai in (
            ("dt_admin", "admin"),
            ("dt_canbo", "officer"),
            ("dt_canbo2", "officer"),
            ("dt_canbo3", "officer"),
            ("dt_quanly", "manager"),
        ):
            mk[tk] = "Thu-%s-9a" % secrets.token_hex(8)
            u = models.User(
                username=tk, email=tk + "@example.invalid", password_hash=get_password_hash(mk[tk]), full_name="Thử " + vai,
                role=vai, unit_id=u1, status="active", password_reset_required=False, mfa_enabled=False,
            )
            db.add(u)
            await db.flush()
            a = models.UserUnitAssignment(
                user_id=u.id, unit_id=u1, role=vai, start_date=luc, is_active=True, created_at=luc, updated_at=luc
            )
            db.add(a)
            await db.flush()
            u.current_assignment_id = a.id
            nguoi[tk] = u.id
            await db.execute(
                text("INSERT INTO casbin_rule (ptype, v0, v1) VALUES ('g', :u, :r)"), {"u": "user:%d" % u.id, "r": "role:" + vai}
            )
        mot_nganh = (await db.execute(text("SELECT min(id) FROM program_offering"))).scalar_one()
        db.add(models.OfferingDistributionConfig(offering_id=mot_nganh, unit_id=u1, is_active=True))
        # Thiếu dòng này thì Admin không thấy mục Bảng chỉ tiêu, và cổng G2 của deploy.sh đỏ trước khi tới chốt cần đo.
        await db.merge(models.SystemConfig(key=CURRENT_INTAKE_YEAR_KEY, value=2026))
        await db.commit()

    ra = {
        "mk": mk,
        "nguoi": nguoi,
        "don_vi": u1,
        "ma": ma,
        "pid": pid,
        "vong": d["vong"],
        "ai": {k: d["ai"][k] for k in ("oto_cd", "duoc_cd")},
        "nam": 2026,
    }
    duong = "/ra/du-lieu.json"
    with open(duong, "w", encoding="utf-8") as f:
        json.dump(ra, f, ensure_ascii=False)
    async with AsyncSessionLocal() as db:
        for b in ("admission_profile", "admission_profile_choice", "fee", '"user"', "casbin_rule"):
            print("NAP", b.strip('"'), (await db.execute(text("SELECT count(*) FROM " + b))).scalar_one())


asyncio.run(main())
