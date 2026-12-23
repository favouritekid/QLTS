# app/repositories/admission_review_selection_repository.py
"""GĐ2-C C2 — truy cập dữ liệu THUẦN cho bảng lựa chọn của Ban thư ký (``admission_review_selection``) + hai câu đọc dòng kết quả
của lượt ``evaluate`` mới nhất. Thiết kế GĐ2-C 22-11 §2.2, §3.1.

KHÔNG luật nghiệp vụ: không kiểm ``draft``, không so mã băm, không quyết lỗi — dịch vụ ``admission_review_selection_service`` làm,
theo ĐÚNG thứ tự khoá (lần xét ``FOR UPDATE`` qua ``admission_review_repository.lock_session`` → hồ sơ ``FOR UPDATE`` →
đọc → chèn). Bất biến CSDL do trigger giữ (``app/models/admission_review_selection_ddl.py``) — hàm ở đây không lách được.

"Lựa chọn HIỆU LỰC" của (lần xét, hồ sơ) = dòng cuối chuỗi thay thế: không dòng nào có ``supersedes_id`` trỏ tới nó (MỘT vị từ
:func:`_is_effective` cho mọi câu đọc). "Dòng hiện tại" = dòng của lượt ``evaluate`` ĐÃ XONG mới nhất của lần xét (MỘT câu con
:func:`latest_done_evaluate_run_id_sql`).

Không ``commit`` (router commit). Mỗi bước có thể cần chen / bơm lỗi trong test là MỘT hàm cấp module.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import and_, func, select, text
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import models
from app.models.admission_review import REVIEW_RUN_DONE, REVIEW_RUN_KIND_EVALUATE
from app.repositories.document_bulk_repository import db_clock  # noqa: F401 — một nguồn đồng hồ CSDL

Sel = models.AdmissionReviewSelection
R = models.AdmissionReviewRun
W = models.AdmissionReviewRow
U = models.User


def latest_done_evaluate_run_id_sql(session_id: int):
    """Câu con vô hướng: ``id`` lượt ``evaluate`` ``done`` MỚI NHẤT của lần xét (NULL nếu chưa có)."""
    return (
        select(func.max(R.id))
        .where(R.session_id == session_id, R.kind == REVIEW_RUN_KIND_EVALUATE, R.status == REVIEW_RUN_DONE)
        .scalar_subquery()
    )


def _rule_versions(session_id: int):
    """R32 / W3 (Codex 27-11): hai cột ``rule_version`` cho bản đọc lựa chọn — (lượt ``evaluate`` xong MỚI NHẤT của lần xét, lượt
    mà lựa chọn DỰA VÀO ``based_on_run_id``). Câu con vô hướng trên bí danh riêng của bảng lượt. Câu con "lượt mới nhất" bên trong
    (``max(id)`` trên ``R``) phải giữ ``FROM`` riêng — đo bằng biên dịch 28-11 (SQLAlchemy 2.0.44): kể cả câu ngoài dùng ``R`` không
    bí danh thì nó cũng KHÔNG bị tương quan (bí danh ở đây là phòng xa, không phải điều kiện đúng); khoá ở
    ``test_w3_cau_doc_lua_chon_mang_nhan_luat_cua_luot_moi_nhat_va_luot_dua_vao``. Câu dựa-vào TƯƠNG QUAN với dòng lựa chọn của câu
    ngoài (NULL khi không có lựa chọn — câu cờ "đang ngừng" nối NGOÀI)."""
    r_latest, r_based = aliased(R), aliased(R)
    latest = select(r_latest.rule_version).where(r_latest.id == latest_done_evaluate_run_id_sql(session_id))
    based = select(r_based.rule_version).where(r_based.id == Sel.based_on_run_id)
    return (
        latest.scalar_subquery().label("latest_run_rule_version"),
        based.scalar_subquery().label("based_on_run_rule_version"),
    )


def _is_effective(sel=Sel):
    """Vị từ "dòng này chưa bị thay" — MỘT chỗ."""
    later = aliased(Sel)
    return ~select(later.id).where(later.supersedes_id == sel.id).exists()


async def lock_profile(db: AsyncSession, profile_id: int) -> bool:
    """Hồ sơ ``FOR UPDATE`` (thiết kế GĐ2-C §3.1: "Ghi lựa chọn: lần xét ``FOR UPDATE`` (KHÔNG khoá năm), rồi hồ sơ ``FOR
    UPDATE``"). ``False`` = hồ sơ không còn. Một hồ sơ / lần gọi — thứ tự id tăng của nhiều hồ sơ không áp dụng."""
    return (
        await db.execute(text("SELECT id FROM admission_profile WHERE id = :p FOR UPDATE"), {"p": int(profile_id)})
    ).scalar_one_or_none() is not None


async def latest_done_evaluate_run_id(db: AsyncSession, session_id: int) -> Optional[int]:
    return (await db.execute(select(latest_done_evaluate_run_id_sql(session_id)))).scalar_one_or_none()


async def run_rule_version(db: AsyncSession, run_id: int) -> Optional[str]:
    """``rule_version`` của một lượt (R20 — cổng ghi lựa chọn so với bộ luật hiện hành)."""
    return (await db.execute(select(R.rule_version).where(R.id == run_id))).scalar_one_or_none()


async def run_inputs(db: AsyncSession, run_ids: Iterable[int]) -> Dict[int, Any]:
    """S1 — ``inputs`` đã chụp của các lượt (MỘT câu, kể cả khi tập rỗng). Chỉ lần xét theo danh sách cần: so với danh sách + điểm sàn
    hiện tại để biết lựa chọn dựa trên lượt ấy đã cũ chưa."""
    ids = sorted({int(i) for i in run_ids})
    return {int(r.id): r.inputs for r in (await db.execute(select(R.id, R.inputs).where(R.id.in_(ids)))).all()}


async def get_row(db: AsyncSession, run_id: int, profile_id: int) -> Optional[Row]:
    """Dòng kết quả (lượt, hồ sơ) — cột cần cho lựa chọn: ``row_hash``, ``considered_choice_id``, ``tab``, ``flags``,
    ``decision_hints`` (gợi ý của máy xét GĐ2-B — nguồn của "loại áp được", CLAUDE.md §7)."""
    return (
        await db.execute(
            select(W.row_hash, W.considered_choice_id, W.tab, W.flags, W.decision_hints).where(
                W.run_id == run_id, W.profile_id == profile_id
            )
        )
    ).one_or_none()


async def effective_selection(db: AsyncSession, session_id: int, profile_id: int) -> Optional[models.AdmissionReviewSelection]:
    """Lựa chọn hiệu lực của (lần xét, hồ sơ) — đọc thường. Người gọi đã giữ dòng lần xét ``FOR UPDATE`` (mọi đường ghi lựa
    chọn lấy cùng khoá ⇒ không ai chèn chen giữa lúc đọc và lúc ghi). ``limit(2)`` + ``scalar_one_or_none``: hai dòng "hiệu lực"
    (chuỗi thay thế rẽ nhánh — CSDL đã chặn bằng UNIQUE) ⇒ ném lỗi, không chọn bừa một dòng."""
    return (
        await db.execute(
            select(Sel).where(Sel.session_id == session_id, Sel.profile_id == profile_id, _is_effective()).limit(2)
        )
    ).scalar_one_or_none()


async def insert_selection(db: AsyncSession, values: dict) -> models.AdmissionReviewSelection:
    sel = Sel(**values)
    db.add(sel)
    await db.flush()
    return sel


def _selections_with_people_and_current_row(session_id: int):
    """Câu CHUNG của hai đường đọc lựa chọn. Mỗi hàng: (lựa chọn, ``row_hash`` của dòng hiện tại hoặc NULL, tên đăng nhập, họ tên
    người ghi — CÁN BỘ, không dữ liệu học sinh). Vế trái của MỌI JOIN là bảng lựa chọn, đặt TƯỜNG MINH bằng ``select_from(Sel)``:

    * ``admission_review_row`` nối NGOÀI theo (lượt ``evaluate`` xong mới nhất, hồ sơ) — hồ sơ rời lượt mới nhất vẫn giữ lựa chọn,
      ``row_hash`` NULL ⇒ ``is_stale``;
    * ``user`` nối TRONG theo người ghi (``decided_by_user_id`` NOT NULL, khoá ngoại RESTRICT).

    Vì sao phải tường minh (CI 45192218468, 23-11 — ba ca GET lựa chọn đỏ): không có ``select_from``, ORM tự tìm vế trái của
    ``outerjoin(W, …)`` trong các thực thể được SELECT trừ chính ``W`` — ở đây có HAI ứng viên: ``admission_review_selection`` và
    ``user`` (cột ``username`` / ``full_name``). Hơn một ứng viên thì nó lấy cột của điều kiện ON để loại, nhưng ON chứa câu con
    "lượt mới nhất" (cột của ``admission_review_run``) nên không ứng viên nào phủ đủ ⇒ cả hai đều "có thể" ⇒ ``InvalidRequestError:
    Can't determine which FROM clause to join from``. Lỗi nổ lúc BIÊN DỊCH câu (chưa chạm CSDL) — ca canh không cần CSDL ở
    ``tests/unit/test_gd2c_c2_ddl_lockin.py`` (mọi câu đọc của tệp này biên dịch được trên phương ngữ PostgreSQL)."""
    latest = latest_done_evaluate_run_id_sql(session_id)
    return (
        select(Sel, W.row_hash, U.username, U.full_name, *_rule_versions(session_id))
        .select_from(Sel)
        .outerjoin(W, and_(W.run_id == latest, W.profile_id == Sel.profile_id))
        .join(U, U.id == Sel.decided_by_user_id)
    )


async def list_effective_selections(db: AsyncSession, session_id: int) -> List[Row]:
    """Mọi lựa chọn HIỆU LỰC của lần xét (một dòng / hồ sơ), sắp ``profile_id`` tăng. Mỗi hàng: (lựa chọn, ``row_hash`` của dòng
    hiện tại hoặc NULL, tên đăng nhập, họ tên người ghi, ``rule_version`` của lượt mới nhất, ``rule_version`` của lượt dựa vào)."""
    q = _selections_with_people_and_current_row(session_id).where(Sel.session_id == session_id, _is_effective())
    return list((await db.execute(q.order_by(Sel.profile_id))).all())


async def selection_history(db: AsyncSession, session_id: int, profile_id: int) -> List[Row]:
    """MỌI lựa chọn của (lần xét, hồ sơ), MỚI trước (id giảm). Mỗi hàng: (lựa chọn, ``row_hash`` dòng hiện tại, tên đăng nhập,
    họ tên người ghi, ``rule_version`` của lượt mới nhất, ``rule_version`` của lượt dựa vào)."""
    q = _selections_with_people_and_current_row(session_id).where(
        Sel.session_id == session_id, Sel.profile_id == profile_id
    )
    return list((await db.execute(q.order_by(Sel.id.desc()))).all())


async def user_summary(db: AsyncSession, user_id: int) -> Optional[Row]:
    return (await db.execute(select(U.username, U.full_name).where(U.id == user_id))).one_or_none()


async def rows_with_flags_and_effective_selection(
    db: AsyncSession, session_id: int, flags: Sequence[str]
) -> List[Row]:
    """MỘT câu: các dòng của lượt ``evaluate`` mới nhất mang ÍT NHẤT một cờ trong ``flags`` + lựa chọn HIỆU LỰC (nếu có) của hồ
    sơ ấy. Mỗi hàng: ``profile_id``, ``flags``, ``row_hash``, ``selection_id``, ``selection_kind``, ``selection_row_hash``,
    ``selection_run_id`` (S1 — lượt mà lựa chọn dựa vào), ``latest_run_rule_version``, ``based_on_run_rule_version`` (R32 / W3; NULL
    khi chưa có lựa chọn). Chưa có lượt xong ⇒ rỗng. Sắp ``profile_id`` tăng."""
    latest = latest_done_evaluate_run_id_sql(session_id)
    q = (
        select(
            W.profile_id,
            W.flags,
            W.row_hash,
            Sel.id.label("selection_id"),
            Sel.kind.label("selection_kind"),
            Sel.based_on_row_hash.label("selection_row_hash"),
            Sel.based_on_run_id.label("selection_run_id"),
            *_rule_versions(session_id),
        )
        .select_from(W)
        .outerjoin(Sel, and_(Sel.session_id == session_id, Sel.profile_id == W.profile_id, _is_effective()))
        .where(W.run_id == latest, W.flags.overlap(list(flags)))
        .order_by(W.profile_id)
    )
    return list((await db.execute(q)).all())
