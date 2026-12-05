"""Chặn đường "xoá hết quyền của vai rồi nạp lại từ mẫu" trên hệ thống thật (R128 Q5, owner 03-12-2026).

Vì sao tệp này tồn tại
======================

``CasbinPolicyService.refresh_role_from_template`` XOÁ MỌI dòng ``casbin_rule`` của một vai rồi nạp lại đúng các dòng
trong ``app/casbin_config/policy_templates.py``. ``sync_all_roles_from_templates(dry_run=False)`` gọi nó cho mọi vai hệ
thống có lệch. Mọi dòng có trên máy thật mà mẫu không có — thêm bằng migration, thêm tay ở trang "Vai trò và quyền" — bị
xoá trong im lặng, và không có đường lùi nào ngoài khôi phục CSDL. Đo 03-12: production có 14 dòng ALLOW mà mẫu chưa có
(Quản lý 12, Cán bộ 2 — gồm duyệt / từ chối yêu cầu mở lại lead); bấm thật là mất chúng. Gói này đưa 14 dòng ấy vào mẫu,
nhưng mẫu và máy thật vẫn có thể lệch lại bất cứ lúc nào (một migration quên mẫu, một dòng thêm tay) — nên đường xoá phải
đóng, không chỉ "lúc này tình cờ vô hại".

Đường bị chặn (mọi đường đều đi qua hai hàm service dưới đây — tầng chủ sở hữu là service, không phải router):

* ``POST /api/admin/roles/sync-all-from-templates?dry_run=false``  → ``sync_all_roles_from_templates(dry_run=False)``
* ``POST /api/admin/roles/{role_name}/refresh-from-template``      → ``refresh_role_from_template``
* ``scripts/sync_casbin_templates.py`` (chạy tay trong container)  → ``refresh_role_from_template``

Đường KHÔNG bị chặn: xem trước (``dry_run=true``, chỉ đọc enforcer trong bộ nhớ); ``/templates/apply`` (chỉ THÊM dòng,
không xoá); xoá / thêm từng dòng có chủ đích ở trang "Vai trò và quyền".

Ngoại lệ có chủ đích: môi trường thử đã cô lập
================================================

Nightly regression (``.github/scripts/nightly_mfa_gate.py`` bước ``sync-casbin``) và lượt tự đồng bộ lúc khởi động ở máy
dev (``AUTO_SYNC_TEMPLATES``, ``app/main.py``) dùng đúng đường này trên CSDL dựng mới. Chặn cả ở đó là làm đỏ nightly mà
không bảo vệ được dữ liệu thật nào. Nên đường chỉ mở khi ĐỦ HAI tầng (cùng khuôn ``seed_from_xlsx`` / bước KV của nightly):

1. ``settings.APP_ENV`` ∈ ``RESYNC_ALLOWED_APP_ENVS`` (``development`` / ``test``); và
2. tên CSDL đang nối — hỏi chính máy chủ CSDL bằng ``SELECT current_database()`` trên phiên của request, KHÔNG đọc chuỗi
   kết nối — ∈ ``RESYNC_ALLOWED_DATABASES`` (``qlts_dev`` / ``qlts_test``).

Hai tầng vì mỗi tầng một mình đều hỏng được: ``APP_ENV`` mặc định là ``development`` nên container production thiếu biến
sẽ lọt tầng 1 — tầng 2 vẫn thấy ``qlts_production`` và chặn; ngược lại một CSDL production tình cờ mang tên lạ vẫn bị tầng
1 chặn vì ``APP_ENV=production``. Danh sách là danh sách CHO PHÉP: tên lạ, tên rỗng, giá trị không phải chuỗi ⇒ chặn.

Chọn 409 (``ConflictError``) chứ không 403 / 503 — cùng lý do ``AccountingOperationLocked``: Admin CÓ quyền (403 mời đi
xin quyền), thử lại không bao giờ đổi kết quả (503 mời tự thử lại); yêu cầu xung đột với trạng thái của hệ thống.
"""

from typing import Final, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.utils.exceptions import ConflictError

#: Định danh ổn định đi ra client trong ``public_payload`` — giao diện / script so bằng hằng này, không dò câu chữ.
OPERATION_TEMPLATE_RESYNC: Final[str] = "casbin_template_resync"

#: Tầng 1 — giá trị ``APP_ENV`` được phép chạy đường xoá-rồi-nạp-lại. Danh sách CHO PHÉP.
RESYNC_ALLOWED_APP_ENVS: Final[frozenset] = frozenset({"development", "test"})

#: Tầng 2 — tên CSDL (``current_database()``) được phép. Danh sách CHO PHÉP. Production dùng ``qlts_production``.
RESYNC_ALLOWED_DATABASES: Final[frozenset] = frozenset({"qlts_dev", "qlts_test"})

TEMPLATE_RESYNC_BLOCKED_DETAIL: Final[str] = (
    "Chức năng đồng bộ quyền từ mẫu đã bị tắt trên hệ thống này: nó xoá toàn bộ quyền hiện có của vai rồi nạp lại "
    "từ mẫu trong mã, nên sẽ xoá cả những quyền đang được dùng trên hệ thống thật mà mẫu không có. Muốn thêm hay bớt "
    "quyền, hãy thêm / xoá từng dòng ở trang Vai trò và quyền hoặc bằng migration. Chế độ xem trước vẫn dùng được."
)


def is_template_resync_allowed(app_env: object, database_name: object) -> bool:
    """Đường xoá-rồi-nạp-lại từ mẫu có được chạy với cặp (môi trường, tên CSDL) này không.

    Hàm thuần — không đọc ``settings``, không hỏi CSDL — để bảng chân trị khoá được bằng test đơn vị. Kiểu lạ (``None``,
    ``bytes``, số) ⇒ ``False``.
    """
    if not isinstance(app_env, str) or not isinstance(database_name, str):
        return False
    return app_env in RESYNC_ALLOWED_APP_ENVS and database_name in RESYNC_ALLOWED_DATABASES


def _current_app_env() -> object:
    """``settings.APP_ENV`` đọc tại thời điểm gọi. Tách hàm để test giả lập production CHỈ cho hàng rào này — đổi
    ``settings.APP_ENV`` toàn cục sẽ bật luôn CSRF / giới hạn tần suất của cả request và làm ca đỏ vì lý do khác."""
    return settings.APP_ENV


async def _current_database_name(db: AsyncSession) -> Optional[str]:
    """Tên CSDL do CHÍNH máy chủ CSDL trả lời trên phiên này (chuỗi kết nối có thể bị viết lại ở giữa đường)."""
    return (await db.execute(text("SELECT current_database()"))).scalar_one()


async def assert_template_resync_allowed(db: AsyncSession) -> None:
    """Từ chối đường xoá-rồi-nạp-lại từ mẫu ngoài môi trường thử cô lập. Ném ``ConflictError`` (409).

    Gọi ở ĐẦU hàm service, TRƯỚC mọi thao tác xoá và NGOÀI mọi khối ``try/except Exception`` — ném bên trong khối ấy thì
    lỗi bị đổi thành ``{"success": False}`` với HTTP 200.

    ``settings.APP_ENV`` đọc TẠI THỜI ĐIỂM GỌI (không chụp lúc import). Lỗi khi hỏi tên CSDL không bị nuốt: nó nổ ra ngoài
    và đường xoá không chạy — vẫn là fail-closed.
    """
    app_env = _current_app_env()
    database_name = await _current_database_name(db)
    if not is_template_resync_allowed(app_env, database_name):
        raise ConflictError(
            detail=TEMPLATE_RESYNC_BLOCKED_DETAIL,
            # Môi trường / tên CSDL là cấu hình máy chủ — chỉ ở lại trong log, không đi ra client.
            context={
                "operation": OPERATION_TEMPLATE_RESYNC,
                "app_env": app_env,
                "database": database_name,
            },
            public_payload={"operation": OPERATION_TEMPLATE_RESYNC},
        )
