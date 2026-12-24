# tests/api/s1_tro_giup.py
"""Trợ giúp DÙNG CHUNG cho test API gói S1 "lần xét theo danh sách". Không phải tệp test (không ``test_`` ⇒ pytest không thu thập).

Mọi hàm ghi đi qua REQUEST THẬT (router → deps → dịch vụ → CSDL); riêng :func:`phieu_hoan` chèn thẳng phiếu thu + phiếu hoàn vì máy
xét chỉ ĐỌC kết quả của kế toán. Dữ liệu GIẢ: danh mục + hồ sơ lấy từ ``gd2b_lan_xet_tro_giup`` (cùng nền với ca chạy kiểm GĐ2-B).

Điểm mặc định của hồ sơ giả = 24,75 (tổng môn 24,00 + khu vực 0,75) ⇒ sàn ô tô 12,50 thì đạt, sàn Dược 25,00 thì dưới sàn.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Iterable, List, Optional

from app import models
from app.database import AsyncSessionLocal
from tests.api.gd2b_lan_xet_tro_giup import NAM, P, sql

SAN_OTO, SAN_DUOC = "12.50", "25.00"


def json_cua(gia_tri):
    """Cột ``jsonb`` đọc bằng câu SQL thô về dạng chuỗi (kiểu JSON của ORM không áp cho ``text()``)."""
    return json.loads(gia_tri) if isinstance(gia_tri, str) else gia_tri


async def vet(sid: int, viec: str) -> List[dict]:
    """Dòng ``entity_audit_log`` của một lần xét theo loại việc (cũ trước)."""
    hang = (
        await sql(
            "SELECT actor_user_id, reason, old_value, new_value FROM entity_audit_log "
            "WHERE entity_type = 'admission_review_session' AND entity_id = :s AND action = :v ORDER BY id",
            s=sid, v=viec,
        )
    ).mappings().all()
    return [{**r, "old_value": json_cua(r["old_value"]), "new_value": json_cua(r["new_value"])} for r in hang]


def loi(r, http: int, ma: str, ly_do: Optional[str] = None) -> dict:
    assert r.status_code == http, r.text
    than = r.json()
    assert than["error_code"] == ma, than
    if ly_do is not None:
        assert than["reason_code"] == ly_do, than
    return than


async def tao(client, h, d, *, scope_kind: Optional[str] = "list", **them) -> dict:
    """E1. ``scope_kind=None`` ⇒ KHÔNG gửi trường ấy (như giao diện trước S1)."""
    than = {"academic_year": NAM, "admission_round_id": d["vong"], **them}
    if scope_kind is not None:
        than["scope_kind"] = scope_kind
    r = await client.post(P, headers=h, json=than)
    assert r.status_code == 201, r.text
    return r.json()


async def luu_san(client, h, d, sid: int, phien_ban: int, *, oto: str = SAN_OTO, duoc: str = SAN_DUOC) -> dict:
    r = await client.put(
        f"{P}/{sid}/floors",
        headers=h,
        json={"version": phien_ban, "floors": [
            {"offering_academic_info_id": d["ai"]["oto_cd"], "floor_score": oto},
            {"offering_academic_info_id": d["ai"]["duoc_cd"], "floor_score": duoc},
        ]},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def lan_xet_san(client, h, d, *, scope_kind: Optional[str] = "list", **them) -> int:
    """E1 + E4 ⇒ lần xét nháp ``version`` 2 có đủ điểm sàn."""
    sid = (await tao(client, h, d, scope_kind=scope_kind, **them))["id"]
    assert (await luu_san(client, h, d, sid, 1))["version"] == 2
    return sid


async def them(client, h, sid: int, pids: Iterable[int], phien_ban: int):
    """M5 — trả phản hồi thô (ca lỗi cần xem mã)."""
    return await client.post(f"{P}/{sid}/members", headers=h, json={"profile_ids": list(pids), "version": phien_ban})


async def them_ok(client, h, sid: int, pids: Iterable[int], phien_ban: int) -> dict:
    r = await them(client, h, sid, pids, phien_ban)
    assert r.status_code == 200, r.text
    return r.json()


async def bang(client, h, sid: int, **loc) -> dict:
    """M1."""
    r = await client.get(f"{P}/{sid}/members", headers=h, params=loc)
    assert r.status_code == 200, r.text
    return r.json()


async def tim(client, h, sid: int, q: str, **loc) -> dict:
    """Route tìm (chữ tìm đi trong thân)."""
    r = await client.post(f"{P}/{sid}/members/search", headers=h, json={"q": q, **loc})
    assert r.status_code == 200, r.text
    return r.json()


async def theo_ho_so(client, h, sid: int) -> dict:
    """``{id hồ sơ: mục của M1}`` — cả danh sách (tối đa 200 em, đủ cho test)."""
    return {x["profile_id"]: x for x in (await bang(client, h, sid, page_size=200))["items"]}


async def bo(client, h, sid: int, pid: int, phien_ban: int, ly_do: str = "Lý do giả bỏ em"):
    """M6 theo id hồ sơ (tra ``member_id`` ở M1)."""
    mid = (await theo_ho_so(client, h, sid))[pid]["member_id"]
    return await client.post(
        f"{P}/{sid}/members/{mid}/remove", headers=h, json={"reason": ly_do, "version": phien_ban}
    )


async def bo_ok(client, h, sid: int, pid: int, phien_ban: int) -> dict:
    r = await bo(client, h, sid, pid, phien_ban)
    assert r.status_code == 200, r.text
    return r.json()


async def chay(client, h, sid: int, phien_ban: int):
    """E6 — trả phản hồi thô."""
    return await client.post(
        f"{P}/{sid}/runs", headers=h, json={"kind": "evaluate", "session_version": phien_ban}
    )


async def chay_ok(client, h, sid: int, phien_ban: int) -> dict:
    r = await chay(client, h, sid, phien_ban)
    assert r.status_code == 202, r.text
    return r.json()


async def dong_luot(client, h, sid: int, rid: int) -> dict:
    """E9 (Admin) — ``{id hồ sơ: dòng}``."""
    r = await client.get(f"{P}/{sid}/runs/{rid}/rows", headers=h, params={"page_size": 200})
    assert r.status_code == 200, r.text
    return {x["profile_id"]: x for x in r.json()["items"]}


async def chi_tiet(client, h, sid: int) -> dict:
    """E3."""
    r = await client.get(f"{P}/{sid}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def ma_muc(muc: dict) -> List[str]:
    return [i["code"] for i in muc["issues"]]


def ma_canh_bao(muc: dict) -> List[str]:
    return [i["code"] for i in muc["warnings"]]


async def phieu_hoan(pid: int, nguoi: int, *, trang_thai: str, so_tien: str = "1000", so: int = 1) -> None:
    """Một phiếu thu đã duyệt + một phiếu hoàn ở ``trang_thai`` trên khoản học phí HK1 của em (không chạm số tiền của khoản — ca kiểm tự
    đặt ``fee.status`` / ``paid_amount`` như kế toán đã tính)."""
    from sqlalchemy import select

    luc, tien = datetime(2026, 9, 1, tzinfo=timezone.utc), Decimal(so_tien)
    async with AsyncSessionLocal() as s:
        async with s.begin():
            fee_id = (
                await s.execute(
                    select(models.Fee.id).where(models.Fee.admission_profile_id == pid, models.Fee.fee_type == "tuition")
                )
            ).scalar_one()
            cach = (
                await s.execute(select(models.PaymentMethod).where(models.PaymentMethod.code == "gia_tien_mat"))
            ).scalar_one_or_none()
            if cach is None:
                cach = models.PaymentMethod(code="gia_tien_mat", name="Tiền mặt giả")
                s.add(cach)
                await s.flush()
            hd = models.Invoice(
                fee_id=fee_id, invoice_number="GIA-HD-%d-%d" % (pid, so), installment_no=so, amount=tien,
                paid_amount=tien, status="paid", due_date=date(2026, 9, 30),
            )
            s.add(hd)
            await s.flush()
            thu = models.Payment(
                invoice_id=hd.id, method_id=cach.id, amount=tien, status="verified", payment_date=luc, created_by_id=nguoi
            )
            s.add(thu)
            await s.flush()
            s.add(
                models.RefundRequest(
                    payment_id=thu.id, reason="Lý do giả hoàn phí", amount=tien, status=trang_thai, source="withdrawal",
                    requested_by_id=nguoi, refunded_at=luc if trang_thai == "refunded" else None,
                )
            )
