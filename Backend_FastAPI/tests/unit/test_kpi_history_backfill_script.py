"""Cửa vào của script nạp lịch sử: mặc định chạy thử, chốt môi trường hai tầng, tệp danh sách."""
import hashlib
from pathlib import Path

import pytest

from app.utils.exceptions import BusinessRuleViolation
from scripts import backfill_lead_officer_history as script

BAT_BUOC = [
    "--appsheet-ids", "ds.txt",
    "--appsheet-sha256", "0" * 64,
    "--referrer-edit-limit", "2026-03-24T23:59:59+07:00",
]


def test_mac_dinh_la_chay_thu():
    assert script.parse_args(BAT_BUOC).apply is False
    assert script.parse_args(BAT_BUOC + ["--apply"]).apply is True


@pytest.mark.parametrize("bo", ["--appsheet-ids", "--appsheet-sha256", "--referrer-edit-limit"])
def test_ba_tham_so_khong_co_mac_dinh(bo):
    i = BAT_BUOC.index(bo)
    with pytest.raises(SystemExit):
        script.parse_args(BAT_BUOC[:i] + BAT_BUOC[i + 2 :])


def _tep(tmp_path, noi_dung: bytes):
    p = tmp_path / "ds.txt"
    p.write_bytes(noi_dung)
    return str(p), hashlib.sha256(noi_dung).hexdigest()


def test_doc_danh_sach_dung_sha(tmp_path):
    assert script.read_appsheet_ids(*_tep(tmp_path, b"3\n1\r\n2 \n")) == frozenset({1, 2, 3})


@pytest.mark.parametrize(
    "noi_dung, loi",
    [(b"", "rỗng"), (b"1\n2\n1\n", "lặp")],
)
def test_danh_sach_hong_thi_dung(tmp_path, noi_dung, loi):
    with pytest.raises(BusinessRuleViolation, match=loi):
        script.read_appsheet_ids(*_tep(tmp_path, noi_dung))


def test_sha_lech_thi_dung(tmp_path):
    path, _ = _tep(tmp_path, b"1\n2\n")
    with pytest.raises(BusinessRuleViolation, match="sha256"):
        script.read_appsheet_ids(path, hashlib.sha256(b"1\n3\n").hexdigest())


def test_nguong_phai_co_mui_gio():
    with pytest.raises(BusinessRuleViolation, match="múi giờ"):
        script.parse_limit("2026-03-24T23:59:59")


class _Phien:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


@pytest.fixture
def csdl_ten_x(monkeypatch):
    async def ten(_db):
        return "x"

    monkeypatch.setattr(script, "AsyncSessionLocal", _Phien)
    monkeypatch.setattr(script.repo, "current_database", ten)
    monkeypatch.delenv(script.ENABLE_VAR, raising=False)
    monkeypatch.delenv(script.TARGET_VAR, raising=False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bat, dich, loi",
    [
        (None, "x", script.ENABLE_VAR),
        ("true", "x", script.ENABLE_VAR),
        ("1", None, script.TARGET_VAR),
        ("1", "khac", script.TARGET_VAR),
    ],
)
async def test_ghi_that_can_du_hai_bien(csdl_ten_x, monkeypatch, bat, dich, loi):
    if bat is not None:
        monkeypatch.setenv(script.ENABLE_VAR, bat)
    if dich is not None:
        monkeypatch.setenv(script.TARGET_VAR, dich)
    with pytest.raises(BusinessRuleViolation, match=loi):
        await script.require_write_permission()


@pytest.mark.asyncio
async def test_du_hai_bien_thi_cho_qua(csdl_ten_x, monkeypatch):
    monkeypatch.setenv(script.ENABLE_VAR, "1")
    monkeypatch.setenv(script.TARGET_VAR, "x")
    await script.require_write_permission()


def test_trong_app_khong_noi_nao_goi_luot_nap():
    """Lượt nạp đọc sổ nhật ký thao tác nên chỉ được chạy từ dòng lệnh; đường web gọi tới là mở thêm một lối đọc sổ ấy."""
    goc = Path(__file__).resolve().parents[2] / "app"
    cho_phep = {
        "repositories/kpi_history_backfill_repository.py",
        "services/kpi_history_backfill_service.py",
    }
    nhac_toi = {
        tep.relative_to(goc).as_posix()
        for tep in goc.rglob("*.py")
        if "kpi_history_backfill" in tep.read_text(encoding="utf-8")
    }
    assert nhac_toi == cho_phep
