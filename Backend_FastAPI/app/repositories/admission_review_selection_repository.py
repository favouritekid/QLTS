# app/repositories/admission_review_selection_repository.py
"""GĐ2-C C2 — truy cập dữ liệu THUẦN cho bảng lựa chọn của Ban thư ký (``admission_review_selection``) + hai câu đọc dòng kết quả
của lượt ``evaluate`` mới nhất. Thiết kế GĐ2-C 22-11 §2.2, §3.1.

KHÔNG luật nghiệp vụ: không kiểm ``draft``, không so mã băm, không quyết lỗi — dịch vụ ``admission_review_selection_service`` làm,
theo ĐÚNG thứ tự khoá (lần xét ``FOR UPDATE`` qua ``admission_review_repository.lock_session`` → hồ sơ ``FOR UPDATE`` →
đọc → chèn). Bất biến CSDL do trigger giữ (``app/models/admission_review_selection_ddl.py``) — hàm ở đây không lách được.

Mọi lựa chọn của một em nối thành MỘT chuỗi. Tệp này trả NGUYÊN chuỗi; dòng nào đang là câu trả lời của câu hỏi nào, đã cũ hay chưa thì
``admission_review_answers.read_answers`` nói. Dòng CUỐI chuỗi (:func:`effective_selection`) chỉ dùng để so ``supersedes_id`` lúc ghi, không
phải "lựa chọn đang hiệu lực": trả lời câu này không thay câu kia. "Dòng hiện tại" = dòng của lượt ``evaluate`` ĐÃ XONG mới nhất của lần xét
(MỘT câu con :func:`latest_done_evaluate_run_id_sql`).

Không ``commit`` (router commit). Mỗi bước có thể cần chen / bơm lỗi trong test là MỘT hàm cấp module.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import and_, case, func, select, text
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app import models
from app.models.admission_review import REVIEW_RUN_DONE, REVIEW_RUN_KIND_EVALUATE
from app.models.admission_review_selection import SELECTION_KINDS_CLEAR, SELECTION_QUESTION_BY_KIND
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
    ngoài."""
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


#: Cột của dòng kiểm mà ``admission_review_outcome.row_from_columns`` cần — MỘT danh sách cho mọi nơi tính kết quả từng em.
OUTCOME_ROW_COLUMNS = (
    W.profile_id,
    W.row_hash,
    W.reason_codes,
    W.decision_hints,
    W.considered_choice_id,
    W.ethnic_priority_state,
    W.per_choice,
    W.seat_ties,
)


def outcome_columns(row: Any) -> Dict[str, Any]:
    """Các cột :data:`OUTCOME_ROW_COLUMNS` của một dòng kiểm đã đọc trọn (đối tượng ORM)."""
    return {c.key: getattr(row, c.key) for c in OUTCOME_ROW_COLUMNS}


async def get_row(db: AsyncSession, run_id: int, profile_id: int) -> Optional[Row]:
    """Dòng kiểm của (lượt, hồ sơ), đúng các cột :data:`OUTCOME_ROW_COLUMNS`."""
    return (
        await db.execute(select(*OUTCOME_ROW_COLUMNS).where(W.run_id == run_id, W.profile_id == profile_id))
    ).one_or_none()


async def effective_selection(db: AsyncSession, session_id: int, profile_id: int) -> Optional[models.AdmissionReviewSelection]:
    """Dòng CUỐI chuỗi của (lần xét, hồ sơ), mọi loại — đọc thường, để so ``supersedes_id``. Người gọi đã giữ dòng lần xét ``FOR
    UPDATE`` (mọi đường ghi lựa chọn lấy cùng khoá ⇒ không ai chèn chen giữa lúc đọc và lúc ghi). ``limit(2)`` +
    ``scalar_one_or_none``: hai dòng cuối (chuỗi rẽ nhánh — CSDL đã chặn bằng UNIQUE) ⇒ ném lỗi, không chọn bừa một dòng."""
    return (
        await db.execute(
            select(Sel).where(Sel.session_id == session_id, Sel.profile_id == profile_id, _is_effective()).limit(2)
        )
    ).scalar_one_or_none()


async def has_answers(db: AsyncSession, session_id: int, profile_ids: Optional[Iterable[int]]) -> bool:
    """Có ít nhất một câu trả lời chưa bị bỏ không, kể cả câu đã cũ: dòng MỚI NHẤT của một em ở một câu hỏi không phải ``clear_*``. Cùng cách
    đọc với ``admission_review_answers.read_answers``, viết bằng MỘT câu ``EXISTS`` để không phải nạp cả chuỗi của mọi em (có ca so hai bên).
    ``profile_ids``: chỉ hỏi các em này; ``None`` = mọi em của lần xét."""
    later = aliased(Sel)
    newer_on_same_question = select(later.id).where(
        later.session_id == Sel.session_id,
        later.profile_id == Sel.profile_id,
        later.id > Sel.id,
        case(SELECTION_QUESTION_BY_KIND, value=later.kind) == case(SELECTION_QUESTION_BY_KIND, value=Sel.kind),
    )
    answered = select(Sel.id).where(
        Sel.session_id == session_id, Sel.kind.not_in(SELECTION_KINDS_CLEAR), ~newer_on_same_question.exists()
    )
    if profile_ids is not None:
        answered = answered.where(Sel.profile_id.in_(sorted({int(p) for p in profile_ids})))
    return bool((await db.execute(select(answered.exists()))).scalar_one())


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


async def session_selections(db: AsyncSession, session_id: int) -> List[Row]:
    """MỌI lựa chọn của MỌI hồ sơ trong lần xét, sắp ``profile_id`` rồi ``id`` tăng: chuỗi của từng em nằm liền nhau, đúng thứ tự ghi. Đọc
    trọn chuỗi chứ không lọc ở SQL, vì "dòng nào còn là câu trả lời" phụ thuộc cả những dòng đứng sau nó. Mỗi hàng: (lựa chọn, ``row_hash``
    của dòng hiện tại hoặc NULL, tên đăng nhập, họ tên người ghi, ``rule_version`` của lượt mới nhất, ``rule_version`` của lượt dựa vào)."""
    q = _selections_with_people_and_current_row(session_id).where(Sel.session_id == session_id)
    return list((await db.execute(q.order_by(Sel.profile_id, Sel.id))).all())


async def selection_history(db: AsyncSession, session_id: int, profile_id: int) -> List[Row]:
    """MỌI lựa chọn của (lần xét, hồ sơ), MỚI trước (id giảm). Mỗi hàng: (lựa chọn, ``row_hash`` dòng hiện tại, tên đăng nhập,
    họ tên người ghi, ``rule_version`` của lượt mới nhất, ``rule_version`` của lượt dựa vào)."""
    q = _selections_with_people_and_current_row(session_id).where(
        Sel.session_id == session_id, Sel.profile_id == profile_id
    )
    return list((await db.execute(q.order_by(Sel.id.desc()))).all())


async def user_summary(db: AsyncSession, user_id: int) -> Optional[Row]:
    return (await db.execute(select(U.username, U.full_name).where(U.id == user_id))).one_or_none()
