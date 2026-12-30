# tests/api/s2_tro_giup.py
"""Trợ giúp DÙNG CHUNG cho test API gói S2 "Ban thư ký quyết từng em, Admin điều chỉnh". Không phải tệp test (không ``test_``).

Mọi lần ghi đi qua REQUEST THẬT, và dựa đúng khối ``decision`` mà màn chi tiết đang trả: người bấm gửi lại lượt, mã băm và dòng cuối của đúng
màn mình đang xem. Dữ liệu GIẢ, chung nền với ca S1 (``s1_tro_giup``, ``gd2b_lan_xet_tro_giup``): điểm hồ sơ 24,75; sàn ô tô 12,50 (đạt), sàn
Dược 25,00 (dưới sàn).
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Mapping, Optional, Tuple

from tests.api.gd2b_lan_xet_tro_giup import NAM, P, ho_so_xet, sql
from tests.api.s1_tro_giup import chay_ok, lan_xet_san, them_ok
from tests.integration.test_gd2b_bt35_toan_luot_db import HP

BANG = "/api/admission-config/quota-tables/%d" % NAM
QUYET_DINH_CU = {"old_decision_number": "15/QĐ-GIA", "old_decision_date": "2026-09-01"}
CHO, XET_KE = "admit_over_major_quota", "consider_next_choice"
KHONG_CONG_DT, CHO_BO_SUNG = "admit_without_ethnic_bonus", "defer_supplement"
GIU, LOAI = "keep_despite_inactive", "exclude_this_session"
LY_DO = "Lý do giả"


# ═══════════════════════════════════════════ hồ sơ giả ═══════════════════════════════════════════
async def em_sach(conn, d, so: int, **kw) -> int:
    """Máy xếp thẳng vào ngành ô tô, không hỏi gì."""
    return await ho_so_xet(conn, d, so, **kw)


async def em_chua_ro_dan_toc(conn, d, so: int, **kw) -> int:
    """Người dân tộc thiểu số chưa có mã xã hộ khẩu ⇒ máy hỏi câu về ưu tiên dân tộc."""
    from sqlalchemy import text

    pid = await ho_so_xet(conn, d, so, **kw)
    await conn.execute(
        text("UPDATE admission_profile SET ethnicity = '02', permanent_commune_code = NULL WHERE id = :p"), {"p": pid}
    )
    return pid


def duoi_san(**kw) -> dict:
    """Tham số của ``em_*`` để em chỉ có nguyện vọng Dược, dưới điểm sàn."""
    return {"nv": (("duoc_cd", "cq", "g1"),), "nganh_hoc_phi": "duoc_cd", **kw}


async def nop_hoc_phi(d, pid: int, nganh: str = "oto_cd") -> None:
    """Kế toán ghi khoản học phí học kỳ 1 đã đóng, và giấy khai sinh đã duyệt: em ``du_giay_hoc_phi=False`` nay đủ điều kiện."""
    from app.database import AsyncSessionLocal
    from tests.fixtures.hoi_dong_seed import LUC, chen

    async with AsyncSessionLocal() as s:
        async with s.begin():
            conn = await s.connection()
            await chen(
                conn, "fee", admission_profile_id=pid, academic_year=NAM, base_amount="1000", final_amount="1000",
                calculated_at=LUC, created_at=LUC, updated_at=LUC,
                **{k: v for k, v in HP.items() if k != "resolved_major"}, resolved_major_id=d["mp"][nganh],
            )
            await chen(
                conn, "profile_document", profile_id=pid, document_type_id=d["giay"]["giay_khai_sinh"], status="verified",
                actual_submission_format="certified_copy", verified_format="certified_copy", paper_submitted_by_unknown=True,
                created_at=LUC, updated_at=LUC,
            )


async def ngung_loai_hinh(d, nganh: str = "oto_cd", *, dang_mo: bool = False) -> None:
    """Loại hình của ngành ngừng tuyển ⇒ mọi em xếp vào đó có thêm câu "ngành đang ngừng"."""
    await sql(
        "UPDATE program_offering SET is_active = :m WHERE id = (SELECT offering_id FROM offering_academic_info WHERE id = :i)",
        m=dang_mo, i=d["ai"][nganh],
    )


async def dat_chi_tieu(d, so: int, nganh: str = "oto_cd") -> None:
    await sql("UPDATE offering_academic_info SET annual_admission_quota = :q WHERE id = :i", q=so, i=d["ai"][nganh])


# ═══════════════════════════════════════════ lần xét ═══════════════════════════════════════════
async def dung(client, h, d, pids: Iterable[int], *, kiem: bool = True, **them_vao) -> int:
    """Lần xét theo danh sách, có điểm sàn, có các em ``pids``, đã kiểm một lượt. ``version`` 3."""
    sid = await lan_xet_san(client, h, d, **them_vao)
    await them_ok(client, h, sid, list(pids), 2)
    if kiem:
        await chay_ok(client, h, sid, 3)
    return sid


async def phien_ban(sid: int) -> int:
    return (await sql("SELECT version FROM admission_review_session WHERE id = :s", s=sid)).scalar_one()


async def kiem_lai(client, h, sid: int) -> dict:
    return await chay_ok(client, h, sid, await phien_ban(sid))


async def khoa_bang(client, h) -> dict:
    """Admin khoá Bảng chỉ tiêu năm, gửi đúng phiên bản và dấu chỉ tiêu đang xem."""
    dang_xem = (await client.get(BANG, headers=h)).json()
    r = await client.post(
        BANG + "/lock", headers=h,
        json={"version": dang_xem["version"], "quota_fingerprint": dang_xem["quota_fingerprint"]},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def ma_em(sid: int, pid: int) -> int:
    """``member_id`` của dòng mới nhất của em, kể cả em đã bỏ."""
    return (
        await sql(
            "SELECT max(id) FROM admission_review_session_member WHERE session_id = :s AND profile_id = :p", s=sid, p=pid
        )
    ).scalar_one()


async def em(client, h, sid: int, pid: int) -> dict:
    """Chi tiết một em, kèm khối ``decision``."""
    r = await client.get(f"{P}/{sid}/members/{await ma_em(sid, pid)}", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


async def ket_qua(client, h, sid: int) -> dict:
    r = await client.get(f"{P}/{sid}/outcome", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def vuong(kq: Mapping) -> Dict[str, List[int]]:
    """``{mã: [hồ sơ]}`` của mọi điều vướng và cảnh báo; mã có câu hỏi hoặc nguyên nhân thì kèm sau dấu hai chấm."""
    return {
        ":".join(x for x in (b["code"], b["question"], b["cause"]) if x): [p["profile_id"] for p in b["profiles"]]
        for b in kq["blockers"]
    }


def dem(kq: Mapping) -> Tuple[int, int, int]:
    """(trúng, loại, chưa có kết quả)."""
    return kq["admitted"], kq["excluded"], kq["undecided"]


# ═══════════════════════════════════════════ Ban thư ký chọn, Admin điều chỉnh ═══════════════════════════════════════════
async def _khoi(client, h, sid: int, pid: int) -> dict:
    return (await em(client, h, sid, pid))["decision"]


async def chon(client, h, sid: int, pid: int, loai: str, *, ly_do: Optional[str] = None, **doi):
    k = await _khoi(client, h, sid, pid)
    than = {
        "kind": loai, "based_on_run_id": k["based_on_run_id"], "based_on_row_hash": k["row_hash"],
        "supersedes_id": k["last_selection_id"], "note": ly_do, **doi,
    }
    return await client.put(f"{P}/{sid}/selections/{pid}", headers=h, json=than)


async def bo_chon(client, h, sid: int, pid: int, cau: str, **doi):
    k = await _khoi(client, h, sid, pid)
    return await client.post(
        f"{P}/{sid}/selections/{pid}/clear", headers=h, json={"question": cau, "supersedes_id": k["last_selection_id"], **doi}
    )


async def dieu_chinh(client, h, sid: int, pid: int, loai: str, *, nv: Optional[int] = None, **doi):
    """``admin_add`` không nêu ``nv`` ⇒ nguyện vọng đầu tiên mà màn cho chọn; màn không cho chọn nguyện vọng nào thì nguyện vọng thứ nhất
    của em, để đo cổng ghi chứ không đo màn."""
    k = await _khoi(client, h, sid, pid)
    if loai == "admin_add" and nv is None:
        co = [c["choice_id"] for c in k["adjustment"]["add_choices"]]
        nv = co[0] if co else await nguyen_vong(pid)
    than = {
        "kind": loai, "choice_id": nv, "note": LY_DO, "based_on_run_id": k["based_on_run_id"],
        "based_on_row_hash": k["row_hash"], "supersedes_id": k["last_selection_id"], **doi,
    }
    return await client.put(f"{P}/{sid}/adjustments/{pid}", headers=h, json=than)


async def bo_dieu_chinh(client, h, sid: int, pid: int, **doi):
    k = await _khoi(client, h, sid, pid)
    return await client.post(
        f"{P}/{sid}/adjustments/{pid}/clear", headers=h, json={"supersedes_id": k["last_selection_id"], **doi}
    )


def ok(r) -> dict:
    assert r.status_code == 200, r.text
    return r.json()


async def nguyen_vong(pid: int, thu_tu: int = 1) -> int:
    return (
        await sql(
            "SELECT id FROM admission_profile_choice WHERE admission_profile_id = :p AND display_order = :t", p=pid, t=thu_tu
        )
    ).scalar_one()


async def so_lua_chon(sid: int) -> int:
    return (await sql("SELECT count(*) FROM admission_review_selection WHERE session_id = :s", s=sid)).scalar_one()


# ═══════════════════════════════════════════ số em trên giấy ═══════════════════════════════════════════
async def so_giay(client, h, sid: int) -> dict:
    return ok(await client.get(f"{P}/{sid}/caps", headers=h))


async def luu_so(
    client, h, sid: int, *, hoc_vu: Optional[Mapping[int, int]] = None, theo_ten: Iterable[tuple] = (), version: Optional[int] = None,
):
    """Thay toàn bộ số trên giấy. ``theo_ten``: (tên, số) của dòng ghi theo tên. ``version`` bỏ trống ⇒ phiên bản đang có."""
    return await client.put(
        f"{P}/{sid}/caps",
        headers=h,
        json={
            "version": await phien_ban(sid) if version is None else version,
            "caps": [{"offering_academic_info_id": ai, "max_admissions": n} for ai, n in (hoc_vu or {}).items()],
            "paper_only": [{"major_label": ten, "max_admissions": n} for ten, n in theo_ten],
        },
    )


def nhu_man(man: Mapping) -> dict:
    """Tham số của :func:`luu_so` khi mở màn nhập số ra rồi bấm lưu, không sửa gì: số có học vụ thì gửi theo học vụ, dù đang hiện ở phần
    "ngành khác trên giấy"."""
    co_hoc_vu = [*man["rows"], *(p for p in man["paper_only"] if p["offering_academic_info_id"] is not None)]
    return {
        "hoc_vu": {r["offering_academic_info_id"]: r["max_admissions"] for r in co_hoc_vu if r["max_admissions"] is not None},
        "theo_ten": [(p["major_label"], p["max_admissions"]) for p in man["paper_only"] if p["offering_academic_info_id"] is None],
    }


async def bo_em(client, h, sid: int, pid: int, *, dua_nham: Optional[bool] = None) -> dict:
    """Bỏ em khỏi danh sách; ``dua_nham=None`` ⇒ không gửi dấu, như màn cũ."""
    than = {"reason": "Lý do giả bỏ em", "version": await phien_ban(sid)}
    if dua_nham is not None:
        than["as_mistake"] = dua_nham
    return ok(await client.post(f"{P}/{sid}/members/{await ma_em(sid, pid)}/remove", headers=h, json=than))


async def sua_dau(client, h, sid: int, mid: int, dua_nham: bool, **doi):
    than = {"as_mistake": dua_nham, "reason": "Lý do giả sửa dấu", "version": await phien_ban(sid), **doi}
    return await client.post(f"{P}/{sid}/members/{mid}/removal-mark", headers=h, json=than)
