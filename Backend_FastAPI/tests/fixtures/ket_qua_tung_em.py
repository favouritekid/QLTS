# -*- coding: utf-8 -*-
"""Kết quả của MỘT em trong một lần xét, đọc từ CSDL thật bằng đúng các hàm của phần mềm: dòng của lượt kiểm mới nhất, chuỗi lựa chọn, rồi
``profile_outcome``. Ca kiểm nào cần biết "em ấy còn vướng gì" thì hỏi ở đây, không tự suy từ loại lựa chọn đã ghi."""
from app.database import AsyncSessionLocal
from app.repositories import admission_review_repository as review_repo
from app.repositories import admission_review_selection_repository as repo
from app.services.admission_review_answers import SelectionChain
from app.services.admission_review_outcome import profile_outcome, row_from_columns
from app.services.admission_review_selection_service import read_chains


async def ket_qua_em(sid: int, pid: int) -> tuple:
    """``(kết quả cuối, [(mã vướng, câu hỏi)])``; kết quả cuối là ``None`` khi còn vướng."""
    async with AsyncSessionLocal() as db:
        dong = row_from_columns((await repo.get_row(db, await repo.latest_done_evaluate_run_id(db, sid), pid))._mapping)
        lan_xet = await review_repo.get_session(db, sid)
        chuoi = await read_chains(db, lan_xet, await repo.session_selections(db, sid))
    kq = profile_outcome(dong, chuoi.get(pid, SelectionChain()).answers)
    return kq.outcome, [(b.code, b.question) for b in kq.blockers]
