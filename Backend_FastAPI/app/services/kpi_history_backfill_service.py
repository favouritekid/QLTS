# app/services/kpi_history_backfill_service.py
"""Nạp lịch sử người phụ trách TRƯỚC T0 vào ``lead_officer_history``, một lần.

Một giao dịch của nơi gọi: khoá hàng ``kpi_history_control`` bằng câu đầu tiên, đọc, kết luận
từng đoạn, khoá ``lead``, ghi, kiểm hậu điều kiện, đặt ``history_loaded_at``. Service chỉ ``flush``;
nơi gọi ``commit``. Ném lỗi ở bất kỳ bước nào ⇒ nơi gọi hoàn tác ⇒ không còn dòng nào.

Khoá ``lead`` đứng ngay trước câu ghi, không sớm hơn: phần đọc chỉ hỏi trạng thái tại T0 nên ai lưu em
lúc ấy cũng không đổi kết luận, và người đang lưu em chỉ phải chờ phần ghi. Thứ đổi được kết luận là
PHỤC HỒI một dòng cũ (cuộc tư vấn, dòng giao có giờ trước T0) hoặc sửa tay dữ liệu cũ của em. Rơi vào giữa
lượt nạp thì :func:`_verify` hỏi lại TRỌN :func:`_examine` dưới khoá và hoàn tác. Khoá ``lead`` không chặn được
người chèn vào ``entity_audit_log`` (bảng ấy không có khoá ngoại), nên script đọc lại một lần nữa sau khi
``commit``. Rơi vào sau đó thì lần chạy lại lệnh so sổ với bằng chứng và nêu tên em.

Chạy thử (``apply=False``) đọc và kết luận y hệt nhưng không ghi, không khoá ``lead``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories import kpi_history_backfill_repository as repo
from app.repositories.kpi_history_repository import lock_history_control, lock_leads
from app.utils.exceptions import BusinessRuleViolation

SAMPLE_SIZE = 20


@dataclass
class BackfillReport:
    applied: bool = False
    already_loaded_at: Optional[datetime] = None
    #: Lý do KHÔNG được ghi. Khác rỗng ⇒ không ghi gì, kể cả khi ``apply``.
    blockers: list[str] = field(default_factory=list)
    t0: Optional[datetime] = None
    referrer_edit_until: Optional[datetime] = None
    referrer_edit_limit: Optional[datetime] = None
    suspect_total: int = 0
    mark_counts: dict[str, int] = field(default_factory=dict)
    chain_rows: int = 0
    chain_leads: int = 0
    assigned_rows: int = 0
    segments_before_edit_mark: int = 0
    leads_before_edit_mark: int = 0
    #: Tin được mà trong đoạn người ấy không ghi cuộc tư vấn nào: chỉ dựa vào chỗ không thấy vết khác.
    exclusion_only: list[int] = field(default_factory=list)
    trusted_no_mark_before_edit: int = 0
    trusted_marked_after_edit: int = 0
    stitch_mismatch: list[int] = field(default_factory=list)
    #: tên lý do -> các em có ít nhất một đoạn không tin được vì lý do ấy.
    distrusted: dict[str, list[int]] = field(default_factory=dict)
    distrusted_leads: int = 0
    #: Em có mặt ở T0 mà không còn dòng chụp T0.
    missing_snapshot: list[int] = field(default_factory=list)
    #: Đã nạp từ trước, mà bằng chứng đọc lại lúc này ra khác dòng đang nằm trong sổ.
    outdated_leads: list[int] = field(default_factory=list)
    appsheet_lot_total: int = 0
    appsheet_mismatch: list[tuple[str, int]] = field(default_factory=list)
    appsheet_leads: int = 0
    unknown_leads: list[int] = field(default_factory=list)
    plain_import_leads: list[int] = field(default_factory=list)
    rows_written: int = 0
    #: Mọi dòng nạp nằm trong sổ khi lượt chạy này xong, đủ mọi cột, đọc ra từ sổ chứ không lấy lại dòng đã đưa vào câu chèn.
    loaded_rows: list[dict[str, Any]] = field(default_factory=list, repr=False)

    @property
    def exclusion_only_sample(self) -> list[int]:
        ids = self.exclusion_only
        return ids[:: max(1, len(ids) // SAMPLE_SIZE)][:SAMPLE_SIZE]


def _row_key(row_id: int) -> str:
    return f"assignment_log:{row_id}" if row_id > 0 else f"entity_audit_log:{-row_id}"


def _chain_row(row: Any) -> dict[str, Any]:
    return {
        "lead_id": row["lead_id"],
        "officer_id": row["ng"],
        # Cột không nhận trống: không đọc ra đơn vị thì để đơn vị ở dòng chụp, và dòng KHÔNG được tin.
        "unit_id": row["dv"] if row["dv"] is not None else row["dv_chup"],
        "prev_officer_id": None,
        "prev_unit_id": None,
        "effective_at": row["luc"],
        "txid": None,
        "source": repo.SOURCE_BACKFILL,
        "is_trusted": bool(row["tin"]),
        "source_row_key": _row_key(row["id"]),
    }


def _label_row(row: Any, source: str) -> dict[str, Any]:
    """Em chưa có dòng giao: không kết luận ai phụ trách, chỉ giữ đơn vị và nhãn."""
    return {
        "lead_id": row["lead_id"],
        "officer_id": None,
        "unit_id": row["dv"],
        "prev_officer_id": None,
        "prev_unit_id": None,
        "effective_at": row["luc"],
        "txid": None,
        "source": source,
        "is_trusted": False,
        "source_row_key": f"{source}:{row['lead_id']}",
    }


@dataclass(frozen=True)
class _Basis:
    """Phần không đổi suốt lượt nạp: những gì migration chốt ở T0 và danh sách người chạy đưa vào."""

    t0: datetime
    ctv_edit: Optional[datetime]
    suspect: list[int]
    lot: list[int]
    t0_lead_ids: list[int]
    appsheet_lead_ids: frozenset[int]


@dataclass(frozen=True)
class _Findings:
    #: Có chữ nào ở đây là không được ghi.
    blockers: list[str]
    missing_snapshot: list[int]
    appsheet_mismatch: list[tuple[str, int]]
    plain_import_leads: list[int]
    #: Từng đoạn giao kèm lý do tin / không tin.
    segments: list[Any]
    #: Mọi dòng mà sổ phải có.
    rows: list[dict[str, Any]]


async def _examine(db: AsyncSession, basis: _Basis) -> _Findings:
    """MỌI kết luận rút từ dữ liệu đang có trong CSDL. Phép kiểm mới phải nằm ở đây: :func:`_verify` gọi lại đúng hàm này dưới khoá, nên
    thứ gì chỉ hỏi ở ngoài là thứ người khác sửa được giữa lúc hỏi và lúc ghi."""
    blockers: list[str] = []
    missing = await repo.list_leads_missing_t0_snapshot(db, t0=basis.t0, t0_lead_ids=basis.t0_lead_ids)
    if missing:
        blockers.append(
            "Có em có mặt ở T0 mà không còn dòng chụp T0 (đã bị xoá cứng rồi nạp lại): nạp lại TRỌN các dòng "
            "của em ấy trong lead_officer_history từ bản sao lưu, không chỉ dòng chụp T0, rồi chạy lại."
        )
    checked = await repo.check_appsheet_list(db, t0=basis.t0, lead_ids=basis.appsheet_lead_ids, lot=basis.lot)
    mismatch = [(m["ly_do"], m["lead_id"]) for m in checked if m["muc"] == "dung"]
    if mismatch:
        blockers.append("Danh sách mã em AppSheet không khớp từng em với dữ liệu tại T0.")
    segments, rows = await _read_rows(
        db, t0=basis.t0, ctv_edit=basis.ctv_edit, suspect=basis.suspect, appsheet_lead_ids=basis.appsheet_lead_ids
    )
    return _Findings(
        blockers=blockers,
        missing_snapshot=missing,
        appsheet_mismatch=mismatch,
        plain_import_leads=sorted(m["lead_id"] for m in checked if m["muc"] == "bao"),
        segments=segments,
        rows=rows,
    )


async def _read_rows(
    db: AsyncSession,
    *,
    t0: datetime,
    ctv_edit: Optional[datetime],
    suspect: list[int],
    appsheet_lead_ids: frozenset[int],
) -> tuple[list[Any], list[dict[str, Any]]]:
    """Theo bằng chứng đang có trong CSDL: (từng đoạn giao kèm lý do, mọi dòng mà sổ phải có)."""
    rows = await repo.fetch_history(db, t0=t0, ctv_edit=ctv_edit, suspect=suspect)
    unassigned = await repo.fetch_unassigned_leads(
        db, t0=t0, chained=sorted({r["lead_id"] for r in rows})
    )
    labels = [
        _label_row(
            u,
            repo.SOURCE_APPSHEET_IMPORT if u["lead_id"] in appsheet_lead_ids else repo.SOURCE_BACKFILL_UNKNOWN,
        )
        for u in unassigned
    ]
    return rows, [_chain_row(r) for r in rows] + labels


def _leads_that_differ(expected: list[dict[str, Any]], loaded: list[dict[str, Any]]) -> list[int]:
    """Em có dòng nạp thiếu, thừa hoặc khác bất kỳ cột nào giữa hai bên."""
    left = {row["source_row_key"]: row for row in expected}
    right = {row["source_row_key"]: row for row in loaded}
    return sorted(
        {row["lead_id"] for key, row in (left | right).items() if left.get(key) != right.get(key)}
    )


def _leads_unlike_evidence(evidence: list[dict[str, Any]], loaded: list[dict[str, Any]]) -> list[int]:
    """Như trên, bỏ mã dòng: CSDL cấp mã lúc chèn nên bằng chứng không nói gì về nó."""
    return _leads_that_differ(evidence, [{name: row[name] for name in row if name != "id"} for row in loaded])


def _summarise(report: BackfillReport, rows: list[Any]) -> None:
    report.chain_rows = len(rows)
    report.chain_leads = len({r["lead_id"] for r in rows})
    report.assigned_rows = sum(1 for r in rows if r["id"] < 0)
    before = [r for r in rows if r["ng"] is not None and r["co_the_ngam"]]
    report.segments_before_edit_mark = len(before)
    report.leads_before_edit_mark = len({r["lead_id"] for r in before})
    held = [r for r in rows if r["ng"] is not None and r["tin"]]
    report.exclusion_only = sorted({r["lead_id"] for r in held if not r["own_call"]})
    report.trusted_no_mark_before_edit = len(
        {r["lead_id"] for r in held if r["co_the_ngam"] and not r["ctv"]}
    )
    report.trusted_marked_after_edit = len(
        {r["lead_id"] for r in held if r["ctv"] and not r["co_the_ngam"]}
    )
    report.stitch_mismatch = sorted({r["lead_id"] for r in rows if r["r_stitch"]})
    report.distrusted = {
        name: sorted({r["lead_id"] for r in rows if r[name]}) for name in repo.DISTRUST_REASONS
    }
    report.distrusted_leads = len({r["lead_id"] for r in rows if not r["tin"]})


async def load_history(
    db: AsyncSession,
    *,
    appsheet_lead_ids: frozenset[int],
    referrer_edit_limit: datetime,
    apply: bool,
) -> BackfillReport:
    """Đọc, kết luận và (nếu ``apply`` và không có gì chặn) ghi. KHÔNG commit."""
    control = await lock_history_control(db)  # câu đầu tiên của giao dịch
    if control.t0 is None:
        raise BusinessRuleViolation("kpi_history_control chưa có T0: chưa chạy migration của bộ ghi.")
    basis = _Basis(
        t0=control.t0,
        ctv_edit=control.referrer_edit_until,
        suspect=list(control.referrer_suspect_lead_ids or []),
        lot=list(control.appsheet_lot_lead_ids),
        t0_lead_ids=list(control.t0_lead_ids),
        appsheet_lead_ids=appsheet_lead_ids,
    )

    report = BackfillReport(
        t0=basis.t0,
        referrer_edit_until=basis.ctv_edit,
        referrer_edit_limit=referrer_edit_limit,
        already_loaded_at=control.history_loaded_at,
        suspect_total=len(basis.suspect),
        appsheet_lot_total=len(basis.lot),
    )
    if basis.ctv_edit is not None and basis.ctv_edit > referrer_edit_limit:
        report.blockers.append(
            "referrer_edit_until muộn hơn ngưỡng cho phép: báo quản trị trước khi nạp."
        )

    report.mark_counts = await repo.fetch_mark_counts(db, t0=basis.t0, suspect=basis.suspect)
    found = await _examine(db, basis)
    new_rows = found.rows
    report.blockers += found.blockers
    report.missing_snapshot = found.missing_snapshot
    report.appsheet_mismatch = found.appsheet_mismatch
    report.plain_import_leads = found.plain_import_leads
    _summarise(report, found.segments)
    report.appsheet_leads = sum(1 for r in new_rows if r["source"] == repo.SOURCE_APPSHEET_IMPORT)
    report.unknown_leads = [r["lead_id"] for r in new_rows if r["source"] == repo.SOURCE_BACKFILL_UNKNOWN]

    loaded = report.loaded_rows = await repo.fetch_loaded_rows(db)
    if report.already_loaded_at is not None:
        report.outdated_leads = _leads_unlike_evidence(new_rows, loaded)
        if report.outdated_leads:
            report.blockers.append(
                "Sổ đã nạp khác bằng chứng đọc lại lúc này: có dòng cũ trước T0 được phục hồi, sửa hoặc xoá sau "
                "lượt nạp. Lệnh này không sửa dòng đã nạp; báo quản trị."
            )
        return report

    if loaded:
        report.blockers.append(
            "Sổ đã có dòng nạp mà history_loaded_at còn trống: xoá dòng nạp cũ rồi chạy lại."
        )
    if not apply or report.blockers:
        return report

    # Mỗi dòng chèn giữ một em tới hết giao dịch (khoá ngoại): không khoá cả bảng trước thì một lô đang
    # giữ nhiều em và lượt nạp này chờ lẫn nhau. Các bảng bằng chứng đã giữ khoá đọc từ lượt đọc trên, nên
    # không phải kê ở đây.
    await lock_leads(db)
    await repo.insert_rows(db, new_rows)
    control.history_loaded_at = func.now()
    await db.flush()
    report.loaded_rows = await _verify(db, basis)
    report.rows_written = len(new_rows)
    report.applied = True
    return report


async def recheck_after_commit(
    db: AsyncSession, written: BackfillReport, *, appsheet_lead_ids: frozenset[int], referrer_edit_limit: datetime
) -> BackfillReport:
    """Đọc lại bằng giao dịch mới, sau khi lượt ``written`` đã ``commit``. Khác điều gì thì nằm ở ``blockers``.

    So sổ với bằng chứng là chưa đủ: xoá sạch sổ thì không còn gì để so, phục hồi đè cả CSDL thì sổ cũ khớp bằng chứng cũ. Cả hai đều không
    phải lượt vừa ghi, nên so thẳng từng dòng vừa ghi với từng dòng đọc lại, mọi cột. Cả mã dòng: các dòng cùng giờ của một em xếp theo mã,
    nên cùng nội dung mà khác mã chưa chắc đọc ra cùng một người.
    """
    recheck = await load_history(
        db, appsheet_lead_ids=appsheet_lead_ids, referrer_edit_limit=referrer_edit_limit, apply=False
    )
    lost = _leads_that_differ(written.loaded_rows, recheck.loaded_rows)
    if lost:
        recheck.blockers.append(
            f"Sổ không còn đúng các dòng vừa ghi ({len(lost)} em có dòng khác, ví dụ {lost[:SAMPLE_SIZE]}): vừa có người xoá hoặc phục hồi "
            "dữ liệu đè lên lượt nạp này."
        )
    return recheck


async def _verify(db: AsyncSession, basis: _Basis) -> list[dict[str, Any]]:
    """Đọc lại sổ và hỏi lại trọn :func:`_examine`, cùng giao dịch, khi đang giữ ``lead``. Sai một điều là ném để hoàn tác trọn; đạt thì trả
    về đúng các dòng vừa đọc lại."""
    problems = await repo.postconditions(db, t0=basis.t0, lead_ids=basis.appsheet_lead_ids)
    wrong: dict[str, Any] = {name: count for name, count in problems.items() if count}
    again = await _examine(db, basis)
    if again.blockers:
        wrong["bi_chan_khi_hoi_lai"] = (again.blockers, again.missing_snapshot, again.appsheet_mismatch)
    loaded = await repo.fetch_loaded_rows(db)
    differ = _leads_unlike_evidence(again.rows, loaded)
    if differ:
        wrong["em_khac_bang_chung_doc_lai"] = differ
    if wrong:
        raise BusinessRuleViolation(f"Hậu điều kiện của lượt nạp không đạt, hoàn tác: {wrong}")
    return loaded
