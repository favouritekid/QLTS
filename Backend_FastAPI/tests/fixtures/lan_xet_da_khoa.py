# -*- coding: utf-8 -*-
"""Dựng một lần xét theo danh sách ĐÃ KHOÁ trên CSDL thật, đi đúng bốn bước mà trigger cho phép (S2, ``admission_review_lock_ddl.py``):

lượt kiểm có dòng của từng em → đề xuất dựa vào lượt kiểm → lượt khoá (người khác người đề xuất) có kết quả cuối của từng em → câu chuyển
lần xét sang ``locked``. Không tắt trigger, không chèn thẳng trạng thái ``locked``: chèn thẳng thì ca kiểm dựng được thứ mà phần mềm không
bao giờ tạo ra.

Các bước rời (thêm em, mở lượt, chèn dòng, chuyển ``locked``) cũng dùng được riêng: ca kiểm trigger đi từng bước và làm lệch đúng một chỗ.

Chạy trên ``AsyncConnection`` hoặc ``AsyncSession``, trong MỘT giao dịch READ COMMITTED (dấu ``qlts.review_scope_aware`` chỉ sống trong giao
dịch). Không commit. Bảng chỉ tiêu của năm chưa khoá thì hàm này khoá luôn ⇒ dựng xong học vụ, chỉ tiêu, nhóm rồi mới gọi (khoá rồi thì
``QLC01`` cấm sửa).
"""
import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, Optional, Sequence, Tuple
from uuid import uuid4

from sqlalchemy import text

from app.repositories.admission_review_repository import ROW_INSERT_COLUMNS
from app.services.admission_quota_table_service import quota_fingerprint_of
from app.services.admission_review_rules import floors_snapshot, member_set_sha256, session_caps_snapshot, session_caps_unmatched_snapshot
from app.services.admission_review_service import old_decision_audit

ROW_HASH = "a" * 64

#: Câu chuyển lần xét sang ``locked`` và câu mở khoá. ``them`` = phần ghi kèm trong cùng câu (mở khoá: mặc định tăng số phiên bản).
CAU_KHOA = (
    "UPDATE admission_review_session SET status = 'locked', lock_run_id = :r, locked_by_user_id = :u, locked_at = clock_timestamp(){them} "
    "WHERE id = :s"
)
CAU_MO_KHOA = (
    "UPDATE admission_review_session SET status = 'draft', lock_run_id = NULL, locked_by_user_id = NULL, locked_at = NULL, "
    "unlocked_by_user_id = :u, unlocked_at = {luc}, unlock_reason = 'thử'{them} WHERE id = :s"
)


@dataclass(frozen=True)
class EmLanXet:
    """Một em trong danh sách. Ba khoá ô = nguyện vọng cuối đã chụp ở dòng khoá; ``outcome`` = ``admitted`` hoặc ``excluded``."""

    profile_id: int
    academic_info_id: int
    offering_id: int
    path_id: int
    choice_id: int = 7001
    outcome: str = "admitted"
    review_total: str = "21.50"


@dataclass(frozen=True)
class LanXetDaKhoa:
    session_id: int
    seq_no: int
    academic_year: int
    evaluate_run_id: int
    proposal_run_id: int
    lock_run_id: int
    proposed_by: int
    locked_by: int
    em: Tuple[EmLanXet, ...] = field(default=())


async def _mot(c, sql: str, **ts) -> Any:
    return (await c.execute(text(sql), ts)).scalar_one()


async def nguoi_gia(c, vai: str) -> int:
    ten = "lx_%s_%s" % (vai, uuid4().hex[:12])
    return await _mot(
        c,
        'INSERT INTO "user" (username, email, password_hash, role, total_lead_score) VALUES (:t, :e, \'x\', \'officer\', 0) RETURNING id',
        t=ten, e=ten + "@example.invalid",
    )


async def biet_pham_vi(c) -> None:
    """Dấu giao dịch mà trigger của lần xét theo danh sách đòi."""
    await c.execute(text("SELECT set_config('qlts.review_scope_aware', '1', true)"))


async def khoa_bang_chi_tieu(c, nam: int, nguoi: int) -> int:
    """Bảng chỉ tiêu của năm ở trạng thái đã khoá; trả số phiên bản."""
    await c.execute(text("INSERT INTO admission_quota_table (academic_year) VALUES (:y) ON CONFLICT (academic_year) DO NOTHING"), {"y": nam})
    await c.execute(
        text(
            "UPDATE admission_quota_table SET status = 'locked', locked_by_user_id = :u, locked_at = clock_timestamp(), version = version + 1 "
            "WHERE academic_year = :y AND status <> 'locked'"
        ),
        {"y": nam, "u": nguoi},
    )
    return await _mot(c, "SELECT version FROM admission_quota_table WHERE academic_year = :y AND status = 'locked'", y=nam)


def _per_choice(e: EmLanXet) -> list:
    return [
        {
            "choice_id": e.choice_id, "display_order": 1, "offering_academic_info_id": e.academic_info_id, "offering_id": e.offering_id,
            "admission_path_id": e.path_id, "status": "passed_floor", "review_total": e.review_total, "reason_codes": [],
            "tuition_major_matches": True, "offering_inactive": False, "major_inactive": False,
        }
    ]


async def them_em(c, sid: int, nguoi: int, *ho_so_ids: int, nam: int = 2026) -> None:
    """SQL thêm em vào danh sách, KHÔNG tăng số phiên bản của lần xét (dịch vụ thì có tăng)."""
    for pid in ho_so_ids:
        await c.execute(
            text("INSERT INTO admission_review_session_member (session_id, academic_year, profile_id, added_by_user_id) VALUES (:s, :y, :p, :u)"),
            {"s": sid, "y": nam, "p": pid, "u": nguoi},
        )


async def bo_em(c, sid: int, nguoi: int, *ho_so_ids: int) -> None:
    await c.execute(
        text(
            "UPDATE admission_review_session_member SET removed_at = now(), removed_by_user_id = :u, remove_reason = 'thử' "
            "WHERE session_id = :s AND profile_id = ANY(:p) AND removed_at IS NULL"
        ),
        {"s": sid, "u": nguoi, "p": list(ho_so_ids)},
    )


async def dau_vao_tu_csdl(c, sid: int) -> Dict[str, Any]:
    """``inputs`` của một lượt theo danh sách, chụp từ CSDL bằng ĐÚNG các hàm của phần mềm (trigger dựng lại bằng SQL rồi so)."""
    s = (
        await c.execute(
            text("SELECT version, academic_year, old_decision_number, old_decision_date FROM admission_review_session WHERE id = :s"), {"s": sid}
        )
    ).one()
    bang = (await c.execute(text("SELECT status, version FROM admission_quota_table WHERE academic_year = :y"), {"y": s.academic_year})).one()
    hoc_vu = (
        await c.execute(
            text("SELECT id, annual_admission_quota, is_deleted FROM offering_academic_info WHERE academic_year = :y"), {"y": s.academic_year}
        )
    ).all()
    em = (
        await c.execute(text("SELECT profile_id FROM admission_review_session_member WHERE session_id = :s AND removed_at IS NULL"), {"s": sid})
    ).scalars().all()
    san = (
        await c.execute(text("SELECT offering_academic_info_id, floor_score FROM admission_review_floor WHERE session_id = :s"), {"s": sid})
    ).all()
    so = (
        await c.execute(
            text("SELECT offering_academic_info_id, major_label, max_admissions FROM admission_review_session_cap WHERE session_id = :s"), {"s": sid}
        )
    ).all()
    return {
        "academic_year": s.academic_year, "scope_kind": "list", "session_version": s.version, "member_count": len(em),
        "member_set_sha256": member_set_sha256(em), "floors": floors_snapshot(dict(tuple(x) for x in san)),
        "quota_table": {
            "status": bang.status, "version": bang.version, "quota_fingerprint": quota_fingerprint_of(tuple(x) for x in hoc_vu),
        },
        "session_caps": session_caps_snapshot({a: n for a, _, n in so if a is not None}),
        "session_caps_unmatched": session_caps_unmatched_snapshot([(t, n) for a, t, n in so if a is None]),
        "old_decision": old_decision_audit(s),
    }


async def chen_dong(
    c, rid: int, e: EmLanXet, cuoi: Optional[str], *, bam: str = ROW_HASH, per_choice: Optional[list] = None, sua: Optional[dict] = None
) -> None:
    """Dòng của một em. ``cuoi`` trống ⇒ dòng của lượt kiểm (không có kết quả cuối). ``sua`` ghi đè từng cột."""
    cot: Dict[str, Any] = {
        "run_id": rid, "profile_id": e.profile_id, "profile_status": "submitted", "tab": "auto", "considered_choice_id": e.choice_id,
        "considered_display_order": 1, "considered_offering_academic_info_id": e.academic_info_id, "considered_offering_id": e.offering_id,
        "considered_admission_path_id": e.path_id, "review_total": Decimal(e.review_total), "row_hash": bam,
    }
    if cuoi is not None:
        cot.update(outcome=cuoi, decision_source="machine")
        if cuoi == "admitted":
            cot.update(
                final_choice_id=e.choice_id, final_offering_academic_info_id=e.academic_info_id, final_offering_id=e.offering_id,
                final_admission_path_id=e.path_id, final_review_total=Decimal(e.review_total),
            )
    cot.update(sua or {})
    ten = ["per_choice", *cot] + (["selection_ids"] if cuoi is not None else [])
    gia = ["CAST(:per_choice AS jsonb)", *(":" + k for k in cot)] + (["CAST('{}' AS integer[])"] if cuoi is not None else [])
    await c.execute(
        text("INSERT INTO admission_review_row (%s) VALUES (%s)" % (", ".join(ten), ", ".join(gia))),
        {"per_choice": json.dumps(per_choice or _per_choice(e)), **cot},
    )


async def chen_luot(c, sid: int, kind: str, nguoi: int, dau_vao: Dict[str, Any], *, dua_vao: Optional[int] = None,
                    moc: Optional[int] = None) -> int:
    """Một lượt đang chạy."""
    return await _mot(
        c,
        "INSERT INTO admission_review_run (session_id, kind, status, rule_version, requested_by_user_id, started_at, inputs, based_on_run_id, "
        "selection_cutoff_id) VALUES (:s, :k, 'running', 'gia', :u, clock_timestamp(), CAST(:i AS jsonb), :b, :m) RETURNING id",
        s=sid, k=kind, u=nguoi, i=json.dumps(dau_vao), b=dua_vao, m=moc,
    )


async def luot_xong(c, rid: int) -> None:
    await c.execute(
        text(
            "UPDATE admission_review_run SET status = 'done', finished_at = clock_timestamp(), duration_ms = 1, summary = CAST('{}' AS jsonb), "
            "quota_view = CAST('{}' AS jsonb) WHERE id = :r"
        ),
        {"r": rid},
    )


async def chep_luot_kiem(c, kiem: int, *, luat: str) -> int:
    """Lượt kiểm mà một bản phần mềm KHÁC đã chạy trên cùng số liệu: cùng ``inputs``, cùng các dòng, cùng phần tóm tắt, khác bộ luật. Trả số
    lượt mới."""
    rid = await _mot(
        c,
        "INSERT INTO admission_review_run (session_id, kind, status, rule_version, requested_by_user_id, started_at, inputs) "
        "SELECT session_id, kind, 'running', :luat, requested_by_user_id, clock_timestamp(), inputs FROM admission_review_run "
        "WHERE id = :kiem AND kind = 'evaluate' RETURNING id",
        luat=luat, kiem=kiem,
    )
    chep = ", ".join('"%s"' % x for x in ROW_INSERT_COLUMNS)
    await c.execute(
        text("INSERT INTO admission_review_row (run_id, %s) SELECT :moi, %s FROM admission_review_row WHERE run_id = :kiem" % (chep, chep)),
        {"moi": rid, "kiem": kiem},
    )
    await c.execute(
        text(
            "UPDATE admission_review_run r SET status = 'done', finished_at = clock_timestamp(), duration_ms = 1, summary = g.summary, "
            "quota_view = g.quota_view FROM admission_review_run g WHERE r.id = :moi AND g.id = :kiem"
        ),
        {"moi": rid, "kiem": kiem},
    )
    return rid


async def dung_lan_xet_da_khoa(
    c, em: Sequence[EmLanXet], *, nam: int, dot: int, nguoi_de_xuat: Optional[int] = None, nguoi_khoa: Optional[int] = None
) -> LanXetDaKhoa:
    """Một lần xét mới của năm ``nam`` (đợt ``dot``) đã khoá, danh sách = ``em``. Trigger đòi ít nhất một em ``admitted``."""
    nguoi_de_xuat = nguoi_de_xuat or await nguoi_gia(c, "de_xuat")
    nguoi_khoa = nguoi_khoa or await nguoi_gia(c, "khoa")
    await biet_pham_vi(c)
    ban_bang = await khoa_bang_chi_tieu(c, nam, nguoi_khoa)
    so = await _mot(c, "SELECT coalesce(max(seq_no), 0) + 1 FROM admission_review_session WHERE academic_year = :y", y=nam)
    sid = await _mot(
        c,
        "INSERT INTO admission_review_session (academic_year, admission_round_id, seq_no, created_by_user_id, scope_kind) "
        "VALUES (:y, :r, :s, :u, 'list') RETURNING id",
        y=nam, r=dot, s=so, u=nguoi_khoa,
    )
    await them_em(c, sid, nguoi_khoa, *(e.profile_id for e in em), nam=nam)
    dau_vao = await dau_vao_tu_csdl(c, sid)
    kiem = await chen_luot(c, sid, "evaluate", nguoi_khoa, dau_vao)
    for e in em:
        await chen_dong(c, kiem, e, None)
    await luot_xong(c, kiem)
    moc = await _mot(c, "SELECT coalesce(max(id), 0) FROM admission_review_selection WHERE session_id = :s", s=sid)
    de_xuat = await chen_luot(c, sid, "proposal", nguoi_de_xuat, dau_vao, dua_vao=kiem, moc=moc)
    await luot_xong(c, de_xuat)
    khoa = await chen_luot(c, sid, "lock", nguoi_khoa, dau_vao, dua_vao=de_xuat)
    for e in em:
        await chen_dong(c, khoa, e, e.outcome)
    await luot_xong(c, khoa)
    await _chuyen_khoa(c, sid, khoa, nguoi_khoa)
    return LanXetDaKhoa(sid, so, nam, kiem, de_xuat, khoa, nguoi_de_xuat, nguoi_khoa, tuple(em))


async def _chuyen_khoa(c, sid: int, khoa: int, nguoi_khoa: int) -> None:
    await c.execute(text(CAU_KHOA.format(them="")), {"r": khoa, "u": nguoi_khoa, "s": sid})
    assert await _mot(c, "SELECT status FROM admission_review_session WHERE id = :s", s=sid) == "locked"


async def khoa_tu_luot_kiem(
    c, kiem: int, *, nhan: Optional[Sequence[int]] = None, quyet_dinh_cu: Optional[Dict[str, str]] = None,
    nguoi_de_xuat: Optional[int] = None, nguoi_khoa: Optional[int] = None,
) -> LanXetDaKhoa:
    """Khoá một lần xét CÓ SẴN từ lượt kiểm ``kiem`` mà máy xét thật đã chạy: số liệu vào của đề xuất là đúng thứ phần mềm đã chụp (cộng
    ``quyet_dinh_cu``), dòng khoá chép từ dòng kiểm. ``nhan`` = hồ sơ được nhận; mặc định mọi em máy xét xếp thẳng (tab ``auto``). Bảng chỉ
    tiêu phải khoá TRƯỚC lượt kiểm: khoá sau thì phiên bản bảng đã khác số đã chụp."""
    sid, dau_vao = (await c.execute(text("SELECT session_id, inputs FROM admission_review_run WHERE id = :r"), {"r": kiem})).one()
    dau_vao = json.loads(dau_vao) if isinstance(dau_vao, str) else dict(dau_vao)
    nam, so = (await c.execute(text("SELECT academic_year, seq_no FROM admission_review_session WHERE id = :s"), {"s": sid})).one()
    nguoi_de_xuat = nguoi_de_xuat or await nguoi_gia(c, "de_xuat")
    nguoi_khoa = nguoi_khoa or await nguoi_gia(c, "khoa")
    if nhan is None:
        nhan = (await c.execute(text("SELECT profile_id FROM admission_review_row WHERE run_id = :r AND tab = 'auto'"), {"r": kiem})).scalars().all()
    await biet_pham_vi(c)
    dau_vao["old_decision"] = quyet_dinh_cu
    moc = await _mot(c, "SELECT coalesce(max(id), 0) FROM admission_review_selection WHERE session_id = :s", s=sid)
    de_xuat = await chen_luot(c, sid, "proposal", nguoi_de_xuat, dau_vao, dua_vao=kiem, moc=moc)
    await luot_xong(c, de_xuat)
    khoa = await chen_luot(c, sid, "lock", nguoi_khoa, dau_vao, dua_vao=de_xuat)
    chep = ", ".join('"%s"' % x for x in ROW_INSERT_COLUMNS)
    cuoi = {
        "final_choice_id": "considered_choice_id", "final_offering_academic_info_id": "considered_offering_academic_info_id",
        "final_offering_id": "considered_offering_id", "final_admission_path_id": "considered_admission_path_id",
        "final_review_total": "review_total",
    }
    await c.execute(
        text(
            "INSERT INTO admission_review_row (run_id, %s, outcome, decision_source, selection_ids, %s) "
            "SELECT :khoa, %s, CASE WHEN profile_id = ANY(:nhan) THEN 'admitted' ELSE 'excluded' END, 'machine', CAST('{}' AS integer[]), %s "
            "FROM admission_review_row WHERE run_id = :kiem"
            % (chep, ", ".join(cuoi), chep, ", ".join("CASE WHEN profile_id = ANY(:nhan) THEN %s END" % x for x in cuoi.values()))
        ),
        {"khoa": khoa, "kiem": kiem, "nhan": sorted(int(p) for p in nhan)},
    )
    await luot_xong(c, khoa)
    await _chuyen_khoa(c, sid, khoa, nguoi_khoa)
    return LanXetDaKhoa(sid, so, nam, kiem, de_xuat, khoa, nguoi_de_xuat, nguoi_khoa)


async def mo_khoa(c, lx: LanXetDaKhoa, *, nguoi: Optional[int] = None) -> None:
    """Mở khoá lần xét ⇒ mọi chỗ đang giữ được trả."""
    await biet_pham_vi(c)
    await c.execute(
        text(CAU_MO_KHOA.format(luc="clock_timestamp()", them=", version = version + 1")), {"u": nguoi or lx.locked_by, "s": lx.session_id}
    )
    assert await _mot(c, "SELECT status FROM admission_review_session WHERE id = :s", s=lx.session_id) == "draft"
