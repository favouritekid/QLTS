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
* tầng 2 — giữ ``APP_ENV`` thật, bỏ ``qlts_test`` khỏi danh sách CSDL cho phép ⇒ tên CSDL đi từ ``SELECT
  current_database()`` THẬT.
Vá luôn làm TRONG thân ca (sau khi ``client`` đã chạy lifespan), không ở fixture: lifespan có thể tự đồng bộ ở dev / test.

* C1 — ``sync-all?dry_run=false``, không vai nào lệch (vá ``detect_template_drift``) ⇒ 409. Canh hàng rào ở ĐẦU
  ``sync_all``: thiếu nó thì vòng vai không gọi refresh lần nào và nút trả 200 "Changes applied".
* C2 — ``sync-all?dry_run=false`` có lệch thật (dòng dò của ``role:collaborator``) ⇒ 409, ``casbin_rule`` y nguyên.
* C3 — nhánh anh em ``/{role}/refresh-from-template?force=true`` ⇒ 409, ``casbin_rule`` y nguyên.
* C4 — xem trước ``sync-all?dry_run=true`` vẫn 200 ngay cả khi giả lập production, thấy dòng dò sẽ bị xoá, và KHÔNG ghi.
* C5 — tầng 2 một mình chặn được (``APP_ENV`` thật cho phép, tên CSDL thật không nằm trong danh sách).
* C6 — (Codex K3, 03-12) CLI ``scripts/maintenance/restore_casbin_rules.py`` (thêm từ mẫu rồi ``save_policy()`` = xoá
  trắng bảng rồi ghi lại model) bị chặn TRƯỚC khi dựng adapter / enforcer. Adapter và enforcer của script được thay bằng
  bản ghi lời gọi — nếu hàng rào hỏng, script chạy hết trên bản giả, KHÔNG chạm ``casbin_rule`` của CSDL thử dùng chung.
  Tên CSDL vẫn hỏi THẬT trên engine của chính script.
* C7 — (Codex K3 nợ nhẹ) như C5 cho script: ``APP_ENV`` thật, bỏ tên CSDL thật khỏi danh sách cho phép ⇒ tầng 2 một mình
  chặn script, và tên CSDL được hỏi trên ĐÚNG engine script dựng.
* U1 — bảng chân trị ``is_template_resync_allowed`` (bảng ĐỘC LẬP của test).
"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text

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
    # Lượt sửa 04-12 (cùng khuôn lỗ của C7, biến thể (n)): KHÔNG thu hẹp ``RESYNC_ALLOWED_DATABASES`` — tập ấy cũng là thứ một
    # đường tắt "gắn cứng tên CSDL" đọc, thu hẹp nó sẽ tắt luôn đường tắt và ca xanh oan. Giữ nguyên tập; phép hỏi tên vẫn
    # chạy THẬT trên phiên của request (ghi lại) nhưng trả tên KHÔNG được phép.
    da_hoi = []
    hoi_ten_that = guard._current_database_name

    async def _hoi_ten_ghi_lai(db):
        da_hoi.append(await hoi_ten_that(db))
        return "qlts_production"

    monkeypatch.setattr(guard, "_current_database_name", _hoi_ten_ghi_lai)
    assert "qlts_production" not in guard.RESYNC_ALLOWED_DATABASES, "tiền đề: tên giả lập phải nằm NGOÀI tập cho phép"
    truoc = await _anh_chup_casbin_rule()
    with _khong_vai_nao_lech():
        r = await client.post(f"{URL_SYNC_ALL}?dry_run=false", headers=admin_token_headers)
    _la_tu_choi_dong_bo(r)
    assert da_hoi == [ten_csdl], f"tầng 2 phải hỏi tên CSDL THẬT đúng một lần trên phiên của request: {da_hoi}"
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
    cho phép), tên CSDL hỏi THẬT trên engine của CHÍNH script nhưng trả về tên KHÔNG được phép (``qlts_production``), tập
    CSDL cho phép GIỮ NGUYÊN ⇒ tầng 2 một mình phải chặn, trước khi dựng adapter / enforcer."""
    async with AsyncSessionLocal() as db:
        ten_csdl = (await db.execute(text("SELECT current_database()"))).scalar_one()
    assert guard.is_template_resync_allowed(guard._current_app_env(), ten_csdl), (
        "tiền đề: môi trường thử phải được cả hai tầng cho phép — không thì ca này không cô lập được tầng 2"
    )
    mod = _nap_script_khoi_phuc()
    da_dung = _thay_adapter_enforcer_bang_ban_ghi(monkeypatch, mod)

    # Ghi lại engine script dựng và phiên mà hàng rào hỏi tên CSDL (vẫn hỏi THẬT — chỉ bọc để biết hỏi trên engine nào).
    engine_script = []
    tao_engine_that = mod.create_async_engine

    def _tao_engine_ghi_lai(*a, **k):
        engine_script.append(tao_engine_that(*a, **k))
        return engine_script[-1]

    da_hoi = []
    hoi_ten_that = guard._current_database_name

    async def _hoi_ten_ghi_lai(db):
        # Hỏi THẬT (ghi engine + tên thật để khẳng định hỏi đúng engine), rồi trả tên CSDL KHÔNG được phép.
        # Lượt sửa 04-12 (biến thể (n) lọt): bản cũ cô lập tầng 2 bằng cách BỎ tên khỏi ``RESYNC_ALLOWED_DATABASES`` —
        # chính tập mà một đường tắt "gắn cứng tên CSDL" cũng đọc ⇒ đường tắt tự tắt dưới ca, ca xanh oan. Giữ nguyên tập
        # cho phép, đổi TÊN trả về ⇒ chỉ phép hỏi tên thật mới chặn được.
        ten = await hoi_ten_that(db)
        da_hoi.append((db.bind, ten))
        return "qlts_production"

    monkeypatch.setattr(mod, "create_async_engine", _tao_engine_ghi_lai)
    monkeypatch.setattr(guard, "_current_database_name", _hoi_ten_ghi_lai)
    assert "qlts_production" not in guard.RESYNC_ALLOWED_DATABASES, "tiền đề: tên giả lập phải nằm NGOÀI tập cho phép"

    with pytest.raises(ConflictError) as loi:
        await mod.restore_casbin_rules()
    assert loi.value.public_payload == {"operation": OPERATION}, loi.value.public_payload
    assert da_dung == [], f"script đã dựng adapter / enforcer trước khi bị chặn: {da_dung}"
    assert len(engine_script) == 1 and da_hoi == [(engine_script[0], ten_csdl)], (
        f"tầng 2 phải hỏi tên CSDL trên ĐÚNG engine của script: engine {engine_script}, đã hỏi {da_hoi}"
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
