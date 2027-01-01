"""Đối soát sổ người phụ trách: đóng khoảng ngừng ghi sau khi kiểm đêm báo đỏ.

Trong MỘT giao dịch: khoá hàng điều khiển, khoá bảng ``lead``, đòi bộ ghi đúng nguyên bản, hỏi sổ (có lỗi mà kiểm đêm chưa kịp ghi thì
mở khoảng ngay), chụp lại mọi em, đóng khoảng, nhận dấu hiệu bộ ghi mới. Cuối cùng in mã các em nộp học phí kỳ 1 và các lần giao nằm
trong khoảng, để quản trị rà tay. Chỉ in mã em, không in tên hay số điện thoại.

Cách chạy, trong container backend, tại ``/app``::

    python scripts/reconcile_lead_officer_history.py --closed-by "Tên người chạy"            # chạy thử, chỉ đọc
    KPI_HISTORY_RECONCILE_APPLY_ENABLED=1 python scripts/reconcile_lead_officer_history.py \\
        --closed-by "Tên người chạy" --apply --database <tên CSDL>                           # ghi thật

Chạy thử chỉ hỏi và in những gì sẽ ghi: không câu ghi nào, không khoá ``lead``. Ghi thật thì khoá ``lead``, nên người đang lưu em phải chờ
vài giây; ai đang giữ em quá 10 giây thì lệnh dừng, chạy lại sau. Hỏng ở bước nào thì cả giao dịch hoàn tác và lệnh thoát với mã khác 0.

Đỏ vì một em bị xoá cứng rồi nạp lại (``chain_broken``): nạp lại TRỌN các dòng của em ấy trong ``lead_officer_history`` từ bản sao lưu
TRƯỚC khi đối soát. Đối soát chỉ chụp người phụ trách lúc này; lần giao nào không nạp lại thì mất hẳn và không nằm trong khoảng ngừng ghi.

Đồng hồ của CSDL vừa bị chỉnh lùi thì cả hai chế độ đều dừng, nói còn chậm bao nhiêu giây: chờ đồng hồ đuổi kịp rồi chạy lại. Lùi sau khi
lệnh đã xong thì kiểm đêm đỏ lại: cũng chờ rồi chạy lại.
"""
import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import text  # noqa: E402

from app.services import kpi_history_service  # noqa: E402
from app.tasks.utils import task_db_session  # noqa: E402
from app.utils.datetime_helpers import format_vn_datetime  # noqa: E402

APPLY_FLAG = "KPI_HISTORY_RECONCILE_APPLY_ENABLED"


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Đối soát sổ người phụ trách (mặc định chạy thử, không ghi).")
    parser.add_argument("--closed-by", required=True, help="tên người đối soát, lưu vào khoảng ngừng ghi")
    parser.add_argument("--apply", action="store_true", help=f"ghi thật; cần thêm {APPLY_FLAG}=1 và --database")
    parser.add_argument("--database", help="tên CSDL đích, gõ tay; phải khớp CSDL đang nối")
    args = parser.parse_args(argv)
    if args.apply:
        if os.environ.get(APPLY_FLAG) != "1":
            parser.error(f"--apply cần biến môi trường {APPLY_FLAG}=1")
        if not args.database:
            parser.error("--apply cần --database <tên CSDL>")
    return args


async def main(args: argparse.Namespace) -> kpi_history_service.ReconcileResult:
    async with task_db_session() as db:
        connected = (await db.execute(text("SELECT current_database()"))).scalar_one()
        if args.apply and connected != args.database:
            raise SystemExit(f"DỪNG: đang nối tới CSDL {connected}, khác --database {args.database}.")
        # Câu hỏi tên CSDL không được nằm chung giao dịch: khoá hàng điều khiển phải là câu đọc đầu tiên.
        await db.rollback()

        result = await kpi_history_service.reconcile(db, closed_by=args.closed_by, apply=args.apply)
        if args.apply:
            await db.commit()
        else:
            await db.rollback()
    print_result(result, applied=args.apply, database=connected)
    return result


def print_result(result: kpi_history_service.ReconcileResult, *, applied: bool, database: str) -> None:
    mode = "ĐÃ GHI" if applied else "CHẠY THỬ, không ghi gì"
    print(f"CSDL {database}. {mode}.")
    if not result.closed:
        print("Không có khoảng ngừng ghi nào mở và sổ khớp: không có gì để đối soát.")
        return
    print(
        f"Khoảng ngừng ghi: {format_vn_datetime(result.from_at)} (+07:00) tới {format_vn_datetime(result.to_at)} (+07:00), "
        f"lý do {result.reason}."
    )
    print(f"{'Đã' if applied else 'Sẽ'} chụp lại {result.snapshot_rows} em.")
    print(f"Em nộp học phí kỳ 1 trong khoảng ({len(result.paid_lead_ids)}): {', '.join(map(str, result.paid_lead_ids)) or 'không có'}")
    print(f"Lần giao có ghi trong khoảng ({len(result.assignments)}); lần giao bộ ghi bỏ sót không có ở đây:")
    for item in result.assignments:
        print(f"  em {item.lead_id} cho người {item.officer_id} lúc {format_vn_datetime(item.effective_at)} (+07:00)")


if __name__ == "__main__":
    asyncio.run(main(parse_args()))
