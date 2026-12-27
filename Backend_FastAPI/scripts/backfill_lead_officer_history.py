"""Nạp lịch sử người phụ trách TRƯỚC T0 vào ``lead_officer_history``.

Mặc định CHẠY THỬ: khoá, đọc, kết luận, in số, rồi hoàn tác. Không ghi gì.

    python scripts/backfill_lead_officer_history.py \\
        --appsheet-ids <tệp ngoài kho> --referrer-edit-limit 2026-03-24T23:59:59+07:00

Ghi thật cần ĐỦ BA: cờ ``--apply``, biến ``KPI_BACKFILL_ENABLED=1`` và biến
``KPI_BACKFILL_TARGET_DB`` bằng đúng tên CSDL đang nối. Địa chỉ CSDL lấy từ cấu hình
của ứng dụng (``DATABASE_URL``).

Tệp danh sách: các mã em AppSheet, cách nhau bằng khoảng trắng hoặc xuống dòng; phải đúng từng byte
bản đã duyệt (:data:`APPROVED_APPSHEET_SHA256`). Đổi danh sách là đổi hằng ấy, qua một lượt duyệt mã.
Ghi thật thì khoá ``lead`` trong lúc ghi, nên người đang lưu em phải chờ; ai đang giữ em quá 10 giây
thì lệnh dừng, chạy lại sau. Ghi xong, lệnh tự đọc lại một lần nữa bằng giao dịch mới: ra khác thì nêu tên em và
thoát khác 0, dòng đã ghi vẫn còn đó.
Mã thoát 0 chỉ khi lượt chạy không bị gì chặn; có chỗ phải dừng thì ném lỗi.

Đã nạp rồi thì chạy lại không ghi gì, chỉ so sổ với bằng chứng đang có. Chạy lại như thế sau mỗi lần phục hồi
dữ liệu cũ (cuộc tư vấn, dòng giao, lịch sử trạng thái trước T0): lệnh nêu tên em nào ra khác và thoát khác 0. In ra "sổ CHƯA nạp"
nghĩa là lượt phục hồi đã xoá mất phần đã nạp: phải nạp lại.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

from app import models  # noqa: E402,F401
from app.database import AsyncSessionLocal  # noqa: E402
from app.repositories import kpi_history_backfill_repository as repo  # noqa: E402
from app.services.kpi_history_backfill_service import BackfillReport, load_history  # noqa: E402
from app.utils.datetime_helpers import format_vn_datetime  # noqa: E402
from app.utils.exceptions import BusinessRuleViolation  # noqa: E402

ENABLE_VAR = "KPI_BACKFILL_ENABLED"
TARGET_VAR = "KPI_BACKFILL_TARGET_DB"
#: sha256 của tệp danh sách đã duyệt cùng kế hoạch. Ghim ở đây chứ không nhận từ dòng lệnh: người chạy tự
#: đưa cả tệp lẫn mã băm thì phép so không chặn được gì.
APPROVED_APPSHEET_SHA256 = "bce3f1c69985b6efd9c6f04c0dca605851ddcb39f94c60b453dd033225b05352"


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Nạp lịch sử người phụ trách trước T0.")
    parser.add_argument("--apply", action="store_true", help="ghi thật (mặc định chạy thử)")
    parser.add_argument("--appsheet-ids", required=True, help="tệp mã em AppSheet, ngoài kho mã")
    parser.add_argument(
        "--referrer-edit-limit",
        required=True,
        help="ISO 8601 có múi giờ; referrer_edit_until muộn hơn mốc này thì dừng",
    )
    return parser.parse_args(argv)


def read_appsheet_ids(path: str) -> frozenset[int]:
    data = Path(path).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != APPROVED_APPSHEET_SHA256:
        raise BusinessRuleViolation(f"Tệp danh sách không phải bản đã duyệt (sha256 của tệp là {digest}).")
    words = data.decode("utf-8-sig").split()
    ids = [int(word) for word in words]
    if not ids:
        raise BusinessRuleViolation("Tệp danh sách mã em rỗng.")
    if len(set(ids)) != len(ids):
        raise BusinessRuleViolation("Tệp danh sách mã em có mã lặp.")
    return frozenset(ids)


def parse_limit(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        raise BusinessRuleViolation("--referrer-edit-limit phải ghi múi giờ, ví dụ +07:00.")
    return moment


async def require_write_permission() -> None:
    if os.environ.get(ENABLE_VAR) != "1":
        raise BusinessRuleViolation(f"--apply cần biến {ENABLE_VAR}=1.")
    async with AsyncSessionLocal() as db:
        name = await repo.current_database(db)
    if os.environ.get(TARGET_VAR) != name:
        raise BusinessRuleViolation(
            f"--apply cần biến {TARGET_VAR} bằng đúng tên CSDL đang nối ({name})."
        )


def format_report(report: BackfillReport) -> str:
    edit_until = "không có"
    if report.referrer_edit_until is not None:
        edit_until = f"{format_vn_datetime(report.referrer_edit_until)} (+07:00)"
    lines = [
        "== NẠP LỊCH SỬ NGƯỜI PHỤ TRÁCH TRƯỚC T0",
        f"T0: {format_vn_datetime(report.t0)} (+07:00)",
        f"referrer_edit_until: {edit_until} (ngưỡng {format_vn_datetime(report.referrer_edit_limit)} (+07:00))",
        f"Em chưa loại trừ được là từng có cộng tác viên (chốt ở T0): {report.suspect_total}",
    ]
    lines += [f"  - {name}: {count} em (đo lúc chạy)" for name, count in report.mark_counts.items()]
    lines += [
        f"Dòng giao nạp: {report.chain_rows} dòng của {report.chain_leads} em",
        f"Dòng giao hàng loạt (nhật ký 'assigned'): {report.assigned_rows}",
        f"Đoạn có người bắt đầu trước mốc: {report.segments_before_edit_mark} đoạn của "
        f"{report.leads_before_edit_mark} em",
        f"Em được tin chỉ dựa vào loại trừ (người phụ trách không ghi cuộc tư vấn nào trong đoạn): "
        f"{len(report.exclusion_only)}",
        f"  mã em mẫu: {report.exclusion_only_sample}",
        f"Em được tin dù đoạn trước mốc, nhờ không có dấu cộng tác viên nào: "
        f"{report.trusted_no_mark_before_edit}",
        f"Em được tin dù có dấu cộng tác viên, nhờ đoạn bắt đầu sau mốc: "
        f"{report.trusted_marked_after_edit}",
        f"Em lệch dòng chụp T0: {len(report.stitch_mismatch)} {report.stitch_mismatch}",
        f"Em có đoạn không tin được: {report.distrusted_leads}",
    ]
    for name, leads in report.distrusted.items():
        lines.append(f"  - {repo.DISTRUST_REASONS[name]}: {len(leads)} em")
    lines += [
        f"Em có mặt ở T0 mà không còn dòng chụp T0: {len(report.missing_snapshot)} {report.missing_snapshot}",
        f"Em mang dấu lô AppSheet (chốt ở T0): {report.appsheet_lot_total}",
        f"Em nhãn AppSheet: {report.appsheet_leads}",
        f"Em chưa có dòng giao, ghi {repo.SOURCE_BACKFILL_UNKNOWN}: {len(report.unknown_leads)} "
        f"{report.unknown_leads}",
        f"Em nhập thường chưa có dòng giao, không gắn nhãn AppSheet: {report.plain_import_leads}",
    ]
    if report.appsheet_mismatch:
        lines.append("Chỗ lệch của danh sách AppSheet:")
        lines += [f"  - em {lead_id}: {reason}" for reason, lead_id in report.appsheet_mismatch]
    if report.already_loaded_at is None:
        lines.append("Trước lượt chạy này sổ CHƯA nạp.")
    else:
        lines.append(f"ĐÃ NẠP lúc {format_vn_datetime(report.already_loaded_at)} (+07:00): không ghi gì.")
        lines.append(f"Em có dòng đã nạp khác bằng chứng đọc lại: {len(report.outdated_leads)} {report.outdated_leads}")
    lines += [f"DỪNG: {blocker}" for blocker in report.blockers]
    return "\n".join(lines)


async def main(argv: Optional[list[str]] = None) -> BackfillReport:
    args = parse_args(argv)
    ids = read_appsheet_ids(args.appsheet_ids)
    limit = parse_limit(args.referrer_edit_limit)
    if args.apply:
        await require_write_permission()

    async with AsyncSessionLocal() as db:
        # Thoát khối mà chưa commit (chạy thử, bị chặn, hay ném lỗi) thì phiên tự hoàn tác.
        report = await load_history(
            db, appsheet_lead_ids=ids, referrer_edit_limit=limit, apply=args.apply
        )
        print(format_report(report))
        if report.blockers:
            await db.rollback()
            raise BusinessRuleViolation("Lượt nạp bị chặn, không ghi gì: " + " | ".join(report.blockers))
        if report.applied:
            await db.commit()
            print(f"ĐÃ GHI {report.rows_written} dòng.")
            # Ai phục hồi dòng cũ sau lượt đọc cuối mà trước câu commit ở trên thì giao dịch ấy không thấy được.
            recheck = await load_history(
                db, appsheet_lead_ids=ids, referrer_edit_limit=limit, apply=False
            )
            await db.rollback()
            # Sổ trống mà dấu cũng trống thì lượt đọc lại không có gì để so, nên không có gì chặn.
            if recheck.already_loaded_at is None:
                recheck.blockers.append("Sổ không còn dấu đã nạp: vừa có người xoá hoặc phục hồi sổ đè lên lượt nạp này.")
            if recheck.blockers:
                print(format_report(recheck))
                raise BusinessRuleViolation(
                    "ĐÃ GHI, nhưng đọc lại ngay sau đó thì khác: " + " | ".join(recheck.blockers)
                )
            print("Đọc lại sau khi ghi: khớp bằng chứng.")
        else:
            await db.rollback()
            if not args.apply:
                print("CHẠY THỬ: không ghi gì. Thêm --apply để ghi.")
    return report


if __name__ == "__main__":
    asyncio.run(main())
