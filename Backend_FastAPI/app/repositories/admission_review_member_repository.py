# app/repositories/admission_review_member_repository.py
"""S1 "lần xét theo danh sách" — truy cập dữ liệu THUẦN của danh sách em (``admission_review_session_member``) và các câu đọc phụ
của bảng kiểm M1–M3.

KHÔNG luật nghiệp vụ: không kiểm nháp / phạm vi / ``version``, không quyết lỗi — ``admission_review_member_service`` làm, theo ĐÚNG
thứ tự khoá (khoá năm → dòng lần xét ``FOR UPDATE`` → hồ sơ theo id tăng). Bất biến CSDL do trigger + UNIQUE một phần giữ.

Mỗi hàm ĐÚNG MỘT câu, tham số là mảng id ⇒ số câu không theo số em. Không ``commit``. KHÔNG trả CCCD / điện thoại / địa chỉ
(:func:`lines_in_other_year` nhận số CCCD làm tham số so, chỉ trả SỐ DÒNG; nơi gọi phải nuốt lỗi CSDL vì thông báo của trình điều
khiển chứa tham số).

"Tập id hồ sơ đang có" nằm ở ``admission_review_repository.active_member_ids`` (bộ nạp dùng chung) — tệp này không có bản thứ hai.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set

from sqlalchemy import func, select, text, update
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app import models
from app.models.admission_review import REVIEW_SCOPE_LIST, REVIEW_SESSION_DRAFT

M = models.AdmissionReviewSessionMember
S = models.AdmissionReviewSession
W = models.AdmissionReviewRow
P = models.AdmissionProfile
U = models.User


def _ids(values: Iterable[Any]) -> List[int]:
    return sorted({int(v) for v in values})


# ---------------------------------------------------------------------------------------------------------------------
# Đọc danh sách
# ---------------------------------------------------------------------------------------------------------------------
def _members_query():
    """Em ĐANG CÓ + họ tên HIỆN TẠI của em và của người thêm (cán bộ). Mỗi hàng: ``member_id``, ``profile_id``, ``academic_year``
    (năm của lần xét), ``full_name``, ``added_at``, ``added_by_full_name``."""
    return (
        select(
            M.id.label("member_id"),
            M.profile_id,
            M.academic_year,
            P.full_name.label("full_name"),
            M.added_at,
            U.full_name.label("added_by_full_name"),
        )
        .select_from(M)
        .join(P, P.id == M.profile_id)
        .join(U, U.id == M.added_by_user_id)
        .where(M.removed_at.is_(None))
    )


async def list_members(db: AsyncSession, session_id: int) -> List[Row]:
    """Mọi em đang có của lần xét, sắp ``member_id`` tăng (= đúng thứ tự đã dán). Tối đa 1.000 (dịch vụ chặn lúc thêm)."""
    return list((await db.execute(_members_query().where(M.session_id == session_id).order_by(M.id))).all())


async def get_member(db: AsyncSession, session_id: int, member_id: int) -> Optional[Row]:
    """Một em ĐANG CÓ trong lần xét ấy. Không thuộc lần xét, hoặc đã bỏ ⇒ ``None``."""
    return (
        await db.execute(_members_query().where(M.session_id == session_id, M.id == member_id))
    ).one_or_none()


async def removed_profile_count(db: AsyncSession, session_id: int) -> int:
    """Số EM đã bỏ và hiện không còn trong danh sách (bỏ rồi đưa lại thì không tính; bỏ hai lần tính một)."""
    dang_co = select(M.profile_id).where(M.session_id == session_id, M.removed_at.is_(None))
    return int(
        (
            await db.execute(
                select(func.count(func.distinct(M.profile_id))).where(
                    M.session_id == session_id, M.removed_at.is_not(None), M.profile_id.not_in(dang_co)
                )
            )
        ).scalar_one()
    )


async def profiles_in_other_draft_lists(db: AsyncSession, session_id: int, profile_ids: Iterable[int]) -> List[int]:
    """Em nào (trong ``profile_ids``) đang có tên ở một lần xét THEO DANH SÁCH khác còn nháp."""
    ids = _ids(profile_ids)
    if not ids:
        return []
    return _ids(
        (
            await db.execute(
                select(M.profile_id)
                .join(S, S.id == M.session_id)
                .where(
                    M.profile_id.in_(ids),
                    M.removed_at.is_(None),
                    M.session_id != session_id,
                    S.status == REVIEW_SESSION_DRAFT,
                    S.scope_kind == REVIEW_SCOPE_LIST,
                )
            )
        ).scalars()
    )


# ---------------------------------------------------------------------------------------------------------------------
# Hồ sơ
# ---------------------------------------------------------------------------------------------------------------------
async def read_profiles(db: AsyncSession, profile_ids: Iterable[int]) -> Dict[int, Row]:
    """``id``, ``academic_year``, ``full_name`` của các hồ sơ (id không có thì không có khoá). Không khoá."""
    ids = _ids(profile_ids)
    if not ids:
        return {}
    rows = (await db.execute(select(P.id, P.academic_year, P.full_name).where(P.id.in_(ids)))).all()
    return {int(r.id): r for r in rows}


SQL_LINES_IN_OTHER_YEAR = text(
    """
SELECT d.line_no
FROM unnest(CAST(:line_nos AS integer[]), CAST(:codes AS text[])) AS d(line_no, code)
WHERE EXISTS (
    SELECT 1 FROM admission_profile p
    WHERE p.citizen_id = d.code AND p.academic_year IS DISTINCT FROM CAST(:academic_year AS integer)
)
"""
)


async def lines_in_other_year(db: AsyncSession, codes_by_line: Mapping[int, str], academic_year: int) -> Set[int]:
    """Dòng nào (trong ``{số dòng: số CCCD}``) có hồ sơ ở năm KHÁC ``academic_year``."""
    if not codes_by_line:
        return set()
    params = {
        "line_nos": [int(n) for n in codes_by_line],
        "codes": list(codes_by_line.values()),
        "academic_year": int(academic_year),
    }
    return {int(n) for n in (await db.execute(SQL_LINES_IN_OTHER_YEAR, params)).scalars()}


async def lock_profile_years(db: AsyncSession, profile_ids: Iterable[int]) -> Dict[int, Optional[int]]:
    """Khoá ``FOR SHARE`` các hồ sơ theo id TĂNG rồi trả năm của từng em — năm đứng yên tới lúc commit. Id không có thì không có
    khoá trong kết quả."""
    ids = _ids(profile_ids)
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(P.id, P.academic_year).where(P.id.in_(ids)).order_by(P.id).with_for_update(read=True, of=P)
        )
    ).all()
    return {int(r.id): r.academic_year for r in rows}


# ---------------------------------------------------------------------------------------------------------------------
# Ghi
# ---------------------------------------------------------------------------------------------------------------------
#: MỘT câu cho cả lượt; ``WITH ORDINALITY`` + ``ORDER BY`` ⇒ id dòng tăng đúng thứ tự đã dán.
SQL_INSERT_MEMBERS = text(
    """
INSERT INTO admission_review_session_member (session_id, academic_year, profile_id, added_by_user_id)
SELECT CAST(:session_id AS integer), CAST(:academic_year AS integer), t.profile_id, CAST(:actor AS integer)
FROM unnest(CAST(:profile_ids AS integer[])) WITH ORDINALITY AS t(profile_id, ord)
ORDER BY t.ord
"""
)


async def insert_members(
    db: AsyncSession, *, session_id: int, academic_year: int, profile_ids: Sequence[int], added_by_user_id: int
) -> None:
    await db.execute(
        SQL_INSERT_MEMBERS,
        {
            "session_id": int(session_id),
            "academic_year": int(academic_year),
            "actor": int(added_by_user_id),
            "profile_ids": [int(p) for p in profile_ids],
        },
    )


async def mark_removed(
    db: AsyncSession, member_id: int, *, removed_by_user_id: int, reason: str, as_mistake: bool
) -> int:
    """Điền ba cột bỏ và dấu "đưa nhầm" của một dòng ĐANG CÓ; trả số dòng đã đổi (0 = dòng không còn ở dạng đang có)."""
    result = await db.execute(
        update(M)
        .where(M.id == member_id, M.removed_at.is_(None))
        .values(
            removed_at=func.now(),
            removed_by_user_id=int(removed_by_user_id),
            remove_reason=reason,
            removed_as_mistake=bool(as_mistake),
        )
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount)


async def set_removed_as_mistake(db: AsyncSession, member_id: int, as_mistake: bool) -> int:
    """Sửa dấu "đưa nhầm" của một dòng ĐÃ BỎ; trả số dòng đã đổi. Trigger cấm đổi cột nào khác ở dòng đã bỏ."""
    result = await db.execute(
        update(M)
        .where(M.id == member_id, M.removed_at.is_not(None))
        .values(removed_as_mistake=bool(as_mistake))
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount)


# ---------------------------------------------------------------------------------------------------------------------
# Mọi dòng của danh sách, kể cả em đã bỏ (đối chiếu với số trên Quyết định cũ)
# ---------------------------------------------------------------------------------------------------------------------
async def member_lines(db: AsyncSession, session_id: int) -> List[Row]:
    """MỌI dòng của danh sách, sắp ``member_id`` tăng: em đang có, và từng lần bỏ của em đã bỏ (bỏ rồi đưa lại thì một em nhiều dòng). Mỗi
    hàng: ``member_id``, ``profile_id``, ``full_name`` HIỆN TẠI của em, ``removed_at``, ``removed_by_full_name``, ``remove_reason``,
    ``removed_as_mistake``."""
    return list(
        (
            await db.execute(
                select(
                    M.id.label("member_id"),
                    M.profile_id,
                    P.full_name.label("full_name"),
                    M.removed_at,
                    U.full_name.label("removed_by_full_name"),
                    M.remove_reason,
                    M.removed_as_mistake,
                )
                .select_from(M)
                .join(P, P.id == M.profile_id)
                .outerjoin(U, U.id == M.removed_by_user_id)
                .where(M.session_id == session_id)
                .order_by(M.id)
            )
        ).all()
    )


async def choices_of_session_profiles(db: AsyncSession, session_id: int) -> List[Row]:
    """Nguyện vọng HIỆN TẠI của mọi em từng có trong danh sách, sắp hồ sơ rồi thứ tự nguyện vọng: ``profile_id``, ``display_order``,
    ``academic_info_id`` (``None`` khi nguyện vọng không còn đường xét). Em không có nguyện vọng nào thì vắng."""
    choice, path = models.AdmissionProfileChoice, models.AdmissionPath
    listed = select(M.profile_id).where(M.session_id == session_id)
    return list(
        (
            await db.execute(
                select(
                    choice.admission_profile_id.label("profile_id"),
                    choice.display_order,
                    path.academic_info_id,
                )
                .select_from(choice)
                .outerjoin(path, path.id == choice.admission_path_id)
                .where(choice.admission_profile_id.in_(listed))
                .order_by(choice.admission_profile_id, choice.display_order)
            )
        ).all()
    )


# ---------------------------------------------------------------------------------------------------------------------
# Dòng kết quả + danh mục giấy (bảng kiểm M1–M3)
# ---------------------------------------------------------------------------------------------------------------------
async def result_rows(db: AsyncSession, run_id: int, profile_ids: Optional[Iterable[int]] = None) -> Dict[int, Any]:
    """Dòng kết quả của MỘT lượt theo id hồ sơ (``profile_ids`` = chỉ các em ấy). Lượt của lần xét theo danh sách có tối đa 1.000
    dòng."""
    q = select(W).where(W.run_id == run_id)
    if profile_ids is not None:
        q = q.where(W.profile_id.in_(_ids(profile_ids)))
    return {int(r.profile_id): r for r in (await db.execute(q)).scalars()}


async def document_type_names(db: AsyncSession, codes: Iterable[str]) -> Dict[str, str]:
    """Tên loại giấy theo mã (``config_document_type``). Mã không có trong danh mục thì không có khoá."""
    wanted = sorted({str(c) for c in codes})
    if not wanted:
        return {}
    d = models.ConfigDocumentType
    return {r.code: r.name for r in (await db.execute(select(d.code, d.name).where(d.code.in_(wanted)))).all()}
