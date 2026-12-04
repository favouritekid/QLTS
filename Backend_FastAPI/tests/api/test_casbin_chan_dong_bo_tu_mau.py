# -*- coding: utf-8 -*-
"""R128 Q5 (owner 03-12-2026) — đường "xoá hết quyền của vai rồi nạp lại từ mẫu" bị CHẶN trên hệ thống thật.

Tầng chủ sở hữu: ``app/services/casbin_template_resync_guard.py`` (``assert_template_resync_allowed``), gọi ở ĐẦU
``CasbinPolicyService.sync_all_roles_from_templates`` (khi ``dry_run=False``) và ``refresh_role_from_template``. Hai tầng
cho phép: ``APP_ENV`` ∈ {development, test} VÀ ``current_database()`` ∈ {qlts_dev, qlts_test}.

Mỗi ca HTTP đi request THẬT qua ASGI (fixture ``client``) bằng tài khoản Admin. Trạng thái ``casbin_rule`` đo bằng phiên CSDL
RIÊNG (``AsyncSessionLocal``), chụp TOÀN BỘ hàng trước / sau (không chỉ đếm) — đường xoá-rồi-nạp-lại có thể giữ nguyên số
dòng mà vẫn đổi nội dung.

Giả lập production: CSDL thử là ``qlts_test`` với ``APP_ENV=test`` (cả hai tầng đều CHO PHÉP), nên ca chặn phải giả lập
từng tầng riêng:
* tầng 1 — vá ``_current_app_env`` trả ``"production"`` (KHÔNG đổi ``settings.APP_ENV`` toàn cục: làm thế bật luôn CSRF
  của cả request và ca đỏ vì 403 CSRF chứ không vì hàng rào);
* tầng 2 — giữ ``APP_ENV`` thật VÀ giữ NGUYÊN tập CSDL cho phép; chặn ở TẦNG THỰC THI SQL (listener
  ``before_cursor_execute`` trên engine): câu hỏi ``current_database()`` mà hàng rào GỬI TỚI MÁY CHỦ được viết lại để máy chủ
  trả ``qlts_production``. Không bọc hàm Python nào của hàng rào (Codex lượt 3, K2): một đường tắt đọc tên từ chuỗi kết nối
  (``db.bind.url.database``) không gửi câu nào ⇒ thấy tên THẬT trong URL (``qlts_test``, được phép) ⇒ cho qua ⇒ ca ĐỎ. Ca
  khẳng định có ít nhất một lần hỏi và MỌI lần hỏi đều trên đúng phiên (C5) / đúng engine (C7).
Vá luôn làm TRONG thân ca (sau khi ``client`` đã chạy lifespan), không ở fixture: lifespan có thể tự đồng bộ ở dev / test.

* C1 — ``sync-all?dry_run=false``, không vai nào lệch (vá ``detect_template_drift``) ⇒ 409. Canh hàng rào ở ĐẦU
  ``sync_all``: thiếu nó thì vòng vai không gọi refresh lần nào và nút trả 200 "Changes applied".
* C2 — ``sync-all?dry_run=false`` có lệch thật (dòng dò của ``role:collaborator``) ⇒ 409, ``casbin_rule`` y nguyên.
* C3 — nhánh anh em ``/{role}/refresh-from-template?force=true`` ⇒ 409, ``casbin_rule`` y nguyên.
* C4 — xem trước ``sync-all?dry_run=true`` vẫn 200 ngay cả khi giả lập production, thấy dòng dò sẽ bị xoá, và KHÔNG ghi.
* C5 — tầng 2 một mình chặn được (``APP_ENV`` thật cho phép; máy chủ trả tên CSDL ngoài danh sách cho phép), và tên được
  HỎI MÁY CHỦ trên chính phiên CSDL của request.
* C6 — (Codex K3, 03-12) CLI ``scripts/maintenance/restore_casbin_rules.py`` (thêm từ mẫu rồi ``save_policy()`` = xoá
  trắng bảng rồi ghi lại model) bị chặn TRƯỚC khi dựng adapter / enforcer. Adapter và enforcer của script được thay bằng
  bản ghi lời gọi — nếu hàng rào hỏng, script chạy hết trên bản giả, KHÔNG chạm ``casbin_rule`` của CSDL thử dùng chung.
  Tên CSDL vẫn hỏi THẬT trên engine của chính script.
* C7 — (Codex K3 nợ nhẹ) như C5 cho script: ``APP_ENV`` thật, máy chủ trả tên CSDL ngoài danh sách ⇒ tầng 2 một mình chặn
  script, và tên CSDL được hỏi máy chủ trên ĐÚNG engine script dựng.
* U1 — bảng chân trị ``is_template_resync_allowed`` (bảng ĐỘC LẬP của test).
"""
import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import event, text

from app import database
from app.database import AsyncSessionLocal
from app.main import fastapi_app
from app.services import casbin_template_resync_guard as guard
from app.services.casbin_service import CasbinPolicyService, policy_cua_role
from app.utils.exceptions import ConflictError

pytestmark = pytest.mark.security

URL_SYNC_ALL = "/api/admin/roles/sync-all-from-templates"
VAI_DO = "role:collaborator"  # vai hệ thống NHỎ nhất — nếu hàng rào hỏng, đường xoá chạm ít dòng nhất của CSDL thử
URL_REFRESH = f"/api/admin/roles/{VAI_DO}/refresh-from-template"
DONG_DO = [VAI_DO, "/api/r128_dong_bo_probe", "GET", "allow"]  # mẫu KHÔNG có ⇒ đường đồng bộ thật sẽ xoá nó
OPERATION = "casbin_template_resync"


def _enf():
    return fastapi_app.state.enforcer


async def _anh_chup_casbin_rule() -> list:
    """Toàn bộ hàng ``casbin_rule`` (trừ id / cột theo dõi) — đọc bằng phiên CSDL RIÊNG."""
    async with AsyncSessionLocal() as db:
        hang = (
            await db.execute(text("SELECT ptype, v0, v1, v2, v3, v4, v5 FROM casbin_rule"))
        ).all()
    return sorted(tuple("" if x is None else str(x) for x in h) for h in hang)


async def _gieo_dong_do():
    enf = _enf()
    if not enf.has_policy(*DONG_DO):
        assert await enf.add_policy(*DONG_DO)
    assert ("p", *DONG_DO, "", "") in await _anh_chup_casbin_rule(), "tiền đề: dòng dò phải có trong CSDL"


async def _go_dong_do():
    enf = _enf()
    if enf.has_policy(*DONG_DO):
        await enf.remove_policy(*DONG_DO)


def _gia_lap_app_env_production(monkeypatch):
    monkeypatch.setattr(guard, "_current_app_env", lambda: "production")


def _khong_vai_nao_lech():
    return patch.object(
        CasbinPolicyService,
        "detect_template_drift",
        new_callable=AsyncMock,
        return_value={"has_drift": False, "missing_in_db": [], "extra_in_db": []},
    )


def _la_tu_choi_dong_bo(r) -> None:
    assert r.status_code == 409, f"phải bị từ chối 409, nhận {r.status_code}: {r.text}"
    than = r.json()
    assert than.get("operation") == OPERATION, than
    assert than.get("error_code") == "CONFLICT", than
    assert "đã bị tắt" in than.get("detail", ""), than


#: Tên CSDL máy chủ "trả lời" trong C5 / C7 — NGOÀI tập cho phép (tập giữ nguyên, không thu hẹp).
TEN_CSDL_MAY_CHU_GIA = "qlts_production"
_HOI_TEN_CSDL = re.compile(r"current_database\s*\(\s*\)", re.IGNORECASE)


class _MayChuTraTenCsdl:
    """Chặn ở TẦNG THỰC THI SQL (Codex lượt 3, K2): mọi câu gửi tới máy chủ qua engine đã ``gan`` mà gọi
    ``current_database()`` được viết lại để máy chủ trả ``TEN_CSDL_MAY_CHU_GIA``; ghi lại ``Connection`` đã gửi câu ấy.

    Không bọc hàm Python nào của hàng rào: muốn ca đỏ thì hàng rào phải THẬT SỰ gửi câu hỏi tên tới máy chủ. Đường tắt đọc
    ``db.bind.url.database`` không gửi câu nào ⇒ thấy tên thật trong URL (``qlts_test``, được phép) ⇒ cho qua ⇒ ca ĐỎ.
    Listener gỡ trong ``go`` (gọi ở ``finally``) — engine dùng chung của ứng dụng không mang listener sang ca khác."""

    def __init__(self):
        self.da_hoi: list = []  # ``Connection`` (đồng bộ) đã gửi câu hỏi tên CSDL
        self._da_gan: list = []
        self._nghe = self._viet_lai  # MỘT đối tượng hàm cho cả listen lẫn remove

    def _viet_lai(self, conn, cursor, statement, parameters, context, executemany):
        moi, so = _HOI_TEN_CSDL.subn(f"CAST('{TEN_CSDL_MAY_CHU_GIA}' AS TEXT)", statement)
        if not so:
            return statement, parameters
        self.da_hoi.append(conn)
        return moi, parameters

    def gan(self, engine_async) -> None:
        dong_co = engine_async.sync_engine
        event.listen(dong_co, "before_cursor_execute", self._nghe, retval=True)
        self._da_gan.append(dong_co)

    def go(self) -> None:
        for dong_co in self._da_gan:
            event.remove(dong_co, "before_cursor_execute", self._nghe)
        self._da_gan.clear()


@pytest.mark.asyncio
async def test_c1_sync_all_that_bi_tu_choi_ca_khi_khong_vai_nao_lech(client, admin_token_headers, monkeypatch):
    _gia_lap_app_env_production(monkeypatch)
    truoc = await _anh_chup_casbin_rule()
    with _khong_vai_nao_lech():
        r = await client.post(f"{URL_SYNC_ALL}?dry_run=false", headers=admin_token_headers)
    _la_tu_choi_dong_bo(r)
    assert await _anh_chup_casbin_rule() == truoc


@pytest.mark.asyncio
async def test_c2_sync_all_that_bi_tu_choi_va_khong_xoa_dong_nao(client, admin_token_headers, monkeypatch):
    await _gieo_dong_do()
    try:
        _gia_lap_app_env_production(monkeypatch)
        truoc = await _anh_chup_casbin_rule()
        r = await client.post(f"{URL_SYNC_ALL}?dry_run=false", headers=admin_token_headers)
        sau = await _anh_chup_casbin_rule()
        _la_tu_choi_dong_bo(r)
        assert len(sau) == len(truoc), f"số dòng casbin_rule đổi: {len(truoc)} → {len(sau)}"
        assert sau == truoc, "nội dung casbin_rule đổi dù đường đồng bộ bị từ chối"
        assert DONG_DO in policy_cua_role(_enf(), VAI_DO), "dòng dò biến mất khỏi enforcer"
    finally:
        await _go_dong_do()


@pytest.mark.asyncio
async def test_c3_refresh_from_template_bi_tu_choi_va_khong_xoa_dong_nao(client, admin_token_headers, monkeypatch):
    await _gieo_dong_do()
    try:
        _gia_lap_app_env_production(monkeypatch)
        truoc = await _anh_chup_casbin_rule()
        r = await client.post(f"{URL_REFRESH}?force=true", headers=admin_token_headers)
        sau = await _anh_chup_casbin_rule()
        _la_tu_choi_dong_bo(r)
        assert len(sau) == len(truoc), f"số dòng casbin_rule đổi: {len(truoc)} → {len(sau)}"
        assert sau == truoc, "nội dung casbin_rule đổi dù refresh bị từ chối"
        assert DONG_DO in policy_cua_role(_enf(), VAI_DO), "dòng dò biến mất khỏi enforcer"
    finally:
        await _go_dong_do()


@pytest.mark.asyncio
async def test_c4_xem_truoc_van_chay_va_khong_ghi(client, admin_token_headers, monkeypatch):
    await _gieo_dong_do()
    try:
        _gia_lap_app_env_production(monkeypatch)
        truoc = await _anh_chup_casbin_rule()
        r = await client.post(f"{URL_SYNC_ALL}?dry_run=true", headers=admin_token_headers)
        sau = await _anh_chup_casbin_rule()
        assert r.status_code == 200, r.text
        than = r.json()
        assert than["dry_run"] is True, than
        ket_qua_vai = than["results"][VAI_DO]
        assert ket_qua_vai.get("dry_run") is True and ket_qua_vai["would_remove"] >= 1, ket_qua_vai
        assert {"subject": VAI_DO, "object": DONG_DO[1], "action": DONG_DO[2]} in ket_qua_vai["drift"]["extra_in_db"]
        assert sau == truoc, "xem trước đã GHI vào casbin_rule"
    finally:
        await _go_dong_do()


@pytest.mark.asyncio
async def test_c5_tang_ten_csdl_mot_minh_chan_duoc(client, admin_token_headers, monkeypatch):
    # APP_ENV giữ nguyên giá trị thật (test — tầng 1 cho phép); tên CSDL hỏi THẬT từ máy chủ CSDL.
    async with AsyncSessionLocal() as db:
        ten_csdl = (await db.execute(text("SELECT current_database()"))).scalar_one()
    assert guard.is_template_resync_allowed(guard._current_app_env(), ten_csdl), (
        "tiền đề: môi trường thử phải được cả hai tầng cho phép — không thì ca này không cô lập được tầng 2"
    )
    # Lượt sửa 04-12 (biến thể (n)): KHÔNG thu hẹp ``RESYNC_ALLOWED_DATABASES`` — tập ấy cũng là thứ một đường tắt "gắn cứng
    # tên CSDL" đọc. Lượt sửa Codex lượt 3 (K2): KHÔNG bọc ``_current_database_name`` — bọc hàm thì đường tắt nằm TRONG hàm
    # (đọc ``db.bind.url.database``) vẫn bị bọc trả ``qlts_production`` ⇒ ca xanh oan. Nay máy chủ (tầng thực thi SQL) mới là
    # nơi trả tên giả; tên trong URL của engine vẫn là tên THẬT.
    assert TEN_CSDL_MAY_CHU_GIA not in guard.RESYNC_ALLOWED_DATABASES, "tiền đề: tên giả lập phải nằm NGOÀI tập cho phép"
    assert database.engine.url.database == ten_csdl, (
        "tiền đề: tên CSDL trong URL của engine phải là tên THẬT (được phép) — không thì ca không phân biệt được tên trong "
        f"URL với câu trả lời của máy chủ: URL {database.engine.url.database!r}, máy chủ {ten_csdl!r}"
    )
    # Phiên CSDL của CHÍNH request (``get_db``) và mọi kết nối nó bắt đầu giao dịch trên đó (sự kiện ``after_begin``).
    phien_request, ket_noi_request = [], []

    async def _get_db_ghi_lai():
        async with AsyncSessionLocal() as phien:
            phien_request.append(phien)
            event.listen(phien.sync_session, "after_begin", lambda _s, _t, ket_noi: ket_noi_request.append(ket_noi))
            yield phien

    may_chu = _MayChuTraTenCsdl()
    fastapi_app.dependency_overrides[database.get_db] = _get_db_ghi_lai
    try:
        may_chu.gan(database.engine)
        truoc = await _anh_chup_casbin_rule()
        with _khong_vai_nao_lech():
            r = await client.post(f"{URL_SYNC_ALL}?dry_run=false", headers=admin_token_headers)
    finally:
        may_chu.go()
        fastapi_app.dependency_overrides.pop(database.get_db, None)
    _la_tu_choi_dong_bo(r)
    assert phien_request, "request không lấy phiên CSDL qua get_db — ca không đo được phiên của request"
    assert may_chu.da_hoi, "tầng 2 không HỎI MÁY CHỦ tên CSDL (không câu current_database() nào được gửi)"
    sai_phien = [k for k in may_chu.da_hoi if not any(k is kr for kr in ket_noi_request)]
    assert not sai_phien, (
        f"tầng 2 hỏi tên CSDL trên kết nối KHÔNG thuộc phiên của request: {len(sai_phien)}/{len(may_chu.da_hoi)} lần"
    )
    assert await _anh_chup_casbin_rule() == truoc


_SCRIPT_KHOI_PHUC = Path(__file__).resolve().parents[2] / "scripts" / "maintenance" / "restore_casbin_rules.py"


def _nap_script_khoi_phuc():
    spec = importlib.util.spec_from_file_location("_restore_casbin_rules_cho_test", _SCRIPT_KHOI_PHUC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _thay_adapter_enforcer_bang_ban_ghi(monkeypatch, mod) -> list:
    """Adapter / enforcer của script ⇒ bản ghi lời gọi. Hàng rào hỏng thì script chạy hết trên bản giả, KHÔNG chạm
    ``casbin_rule`` của CSDL thử dùng chung. Trả danh sách lời gọi (rỗng = chưa dựng gì)."""
    da_dung = []

    class _EnforcerGhiLai:
        def __init__(self, *a, **k):
            da_dung.append("enforcer")

        async def load_policy(self):
            da_dung.append("load_policy")

        def get_policy(self):
            return []

        def has_policy(self, *a):
            return False

        async def add_policy(self, *a):
            da_dung.append("add_policy")
            return True

        async def save_policy(self):
            da_dung.append("save_policy")

    monkeypatch.setattr(mod, "casbin", SimpleNamespace(AsyncEnforcer=_EnforcerGhiLai))
    monkeypatch.setattr(mod, "AsyncCasbinAdapter", lambda *a, **k: da_dung.append("adapter"))
    return da_dung


@pytest.mark.asyncio
async def test_c6_script_khoi_phuc_tu_mau_bi_chan_truoc_khi_dung_enforcer(monkeypatch):
    mod = _nap_script_khoi_phuc()
    da_dung = _thay_adapter_enforcer_bang_ban_ghi(monkeypatch, mod)
    _gia_lap_app_env_production(monkeypatch)

    with pytest.raises(ConflictError) as loi:
        await mod.restore_casbin_rules()
    assert loi.value.public_payload == {"operation": OPERATION}, loi.value.public_payload
    assert da_dung == [], f"script đã dựng adapter / enforcer trước khi bị chặn: {da_dung}"


@pytest.mark.asyncio
async def test_c7_script_khoi_phuc_tang_ten_csdl_mot_minh_chan_duoc(monkeypatch):
    """Codex K3 (nợ nhẹ, 03-12): C6 chỉ giả lập tầng 1. Ca này như C5 cho script — ``APP_ENV`` giữ giá trị THẬT (tầng 1
    cho phép), máy chủ trả tên CSDL KHÔNG được phép (``qlts_production``) cho câu hỏi gửi qua engine của CHÍNH script, tập
    CSDL cho phép GIỮ NGUYÊN ⇒ tầng 2 một mình phải chặn, trước khi dựng adapter / enforcer.

    Lượt sửa 04-12 (biến thể (n) lọt): bản đầu cô lập tầng 2 bằng cách BỎ tên khỏi ``RESYNC_ALLOWED_DATABASES`` — chính tập
    mà một đường tắt "gắn cứng tên CSDL" cũng đọc. Lượt sửa Codex lượt 3 (K2): bản thứ hai bọc ``_current_database_name`` trả
    ``qlts_production`` — đường tắt nằm TRONG hàm ấy (``db.bind.url.database``) vẫn bị bọc ⇒ xanh oan. Nay tên giả đến từ
    TẦNG THỰC THI SQL (``_MayChuTraTenCsdl``), tên trong URL của engine script vẫn là tên thật."""
    async with AsyncSessionLocal() as db:
        ten_csdl = (await db.execute(text("SELECT current_database()"))).scalar_one()
    assert guard.is_template_resync_allowed(guard._current_app_env(), ten_csdl), (
        "tiền đề: môi trường thử phải được cả hai tầng cho phép — không thì ca này không cô lập được tầng 2"
    )
    assert TEN_CSDL_MAY_CHU_GIA not in guard.RESYNC_ALLOWED_DATABASES, "tiền đề: tên giả lập phải nằm NGOÀI tập cho phép"
    mod = _nap_script_khoi_phuc()
    da_dung = _thay_adapter_enforcer_bang_ban_ghi(monkeypatch, mod)

    # Engine script dựng (THẬT) được gắn listener ngay khi dựng. Engine của ứng dụng cũng được gắn: hàng rào hỏi tên trên
    # engine KHÁC vẫn nhận câu trả lời giả (nên vẫn chặn) — và bị bắt ở khẳng định "đúng engine" bên dưới.
    may_chu = _MayChuTraTenCsdl()
    engine_script = []
    tao_engine_that = mod.create_async_engine

    def _tao_engine_ghi_lai(*a, **k):
        engine_script.append(tao_engine_that(*a, **k))
        may_chu.gan(engine_script[-1])
        return engine_script[-1]

    monkeypatch.setattr(mod, "create_async_engine", _tao_engine_ghi_lai)
    try:
        may_chu.gan(database.engine)
        with pytest.raises(ConflictError) as loi:
            await mod.restore_casbin_rules()
    finally:
        may_chu.go()
    assert loi.value.public_payload == {"operation": OPERATION}, loi.value.public_payload
    assert da_dung == [], f"script đã dựng adapter / enforcer trước khi bị chặn: {da_dung}"
    assert len(engine_script) == 1, f"script phải dựng đúng một engine: {engine_script}"
    assert engine_script[0].url.database == ten_csdl, (
        f"tiền đề: URL engine script mang tên THẬT (được phép): {engine_script[0].url.database!r} ≠ {ten_csdl!r}"
    )
    assert may_chu.da_hoi, "tầng 2 không HỎI MÁY CHỦ tên CSDL (không câu current_database() nào được gửi)"
    sai_engine = [k for k in may_chu.da_hoi if k.engine is not engine_script[0].sync_engine]
    assert not sai_engine, (
        f"tầng 2 hỏi tên CSDL trên engine KHÁC engine của script: {len(sai_engine)}/{len(may_chu.da_hoi)} lần"
    )


#: Bảng chân trị ĐỘC LẬP (không đọc hằng của hàng rào). ``development`` + ``qlts_production`` = container production
#: thiếu biến ``APP_ENV`` (Pydantic lấy mặc định ``development``) — tầng 2 phải chặn.
#: Khoá = id của ca (tường minh, để node id không phụ thuộc cách pytest đặt tên tham số ``None`` / ``bytes``).
CHO_PHEP = {
    "test-qlts_test": ("test", "qlts_test"),
    "development-qlts_dev": ("development", "qlts_dev"),
    "development-qlts_test": ("development", "qlts_test"),
    "test-qlts_dev": ("test", "qlts_dev"),
}
TU_CHOI = {
    "production-qlts_production": ("production", "qlts_production"),
    "development-qlts_production": ("development", "qlts_production"),
    "production-qlts_test": ("production", "qlts_test"),
    "test-qlts_production": ("test", "qlts_production"),
    "staging-qlts_test": ("staging", "qlts_test"),
    "rong-qlts_test": ("", "qlts_test"),
    "test-rong": ("test", ""),
    "none-qlts_test": (None, "qlts_test"),
    "test-none": ("test", None),
    "bytes-qlts_test": (b"test", "qlts_test"),
    "test-bytes": ("test", b"qlts_test"),
    "TEST_hoa-qlts_test": ("TEST", "qlts_test"),
    "test-QLTS_TEST_hoa": ("test", "QLTS_TEST"),
    "test_cach_cuoi-qlts_test": ("test ", "qlts_test"),
}


@pytest.mark.parametrize("ca", sorted(CHO_PHEP))
def test_u1_bang_chan_tri_cho_phep(ca):
    assert guard.is_template_resync_allowed(*CHO_PHEP[ca]) is True


@pytest.mark.parametrize("ca", sorted(TU_CHOI))
def test_u1_bang_chan_tri_tu_choi(ca):
    assert guard.is_template_resync_allowed(*TU_CHOI[ca]) is False
