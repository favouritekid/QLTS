# tests/api/test_s1_quyen_api.py
"""S1 — quyền, đóng băng và dữ liệu cá nhân của lần xét theo danh sách, qua REQUEST THẬT với Casbin thật (hợp đồng API S1 §1, bổ sung 1
§1; thiết kế bản 4 §5.9 mục 10).

* Ban thư ký (Cán bộ / Quản lý được gán): xem + tải, CHỈ lần xét theo danh sách, không route ghi nào, không lượt chạy.
* Chưa gán / vai khác: route xem 404 cùng thân cổng (Cộng tác viên: 403 của Casbin).
* Route tìm (POST CHỈ ĐỌC) theo đúng quyền của route xem; đóng băng thì 503 như mọi POST dưới tiền tố này.
* Đóng băng tuyển sinh: bốn route ghi mới 503; route xem vẫn 200.
* Số CCCD chỉ có trong thân yêu cầu xem trước, hoặc trong thân route tìm khi người dùng dán nhầm: không vào phản hồi (kể cả 422), log,
  vết, câu lỗi CSDL.

``dn`` đổi danh tính trên client chung (xoá cookie) ⇒ sau khi đăng nhập người khác, muốn quay lại Admin phải ``dn`` lại Admin. Dữ liệu
GIẢ. Mỗi ca một bất biến.
"""
from __future__ import annotations

import io
import json
import logging
import traceback
from contextlib import contextmanager

import pytest
import pytest_asyncio
import structlog
from openpyxl import load_workbook
from sqlalchemy.exc import DBAPIError

import app.database as csdl
from app.config import settings
from app.main import fastapi_app
from tests.api.gd1b_cheo_tro_giup import THAN_404, tao_nguoi
from tests.api.gd1b_lo_tro_giup import dn
from tests.api.gd2b_lan_xet_tro_giup import P, client_500, ho_so_xet, khong_du_lieu_ca_nhan, lan_xet, nen_lan_xet, sql
from tests.api.gd2c_thu_ky_tro_giup import gan, thu_hoi
from tests.api.s1_tro_giup import bang, chay_ok, chi_tiet, lan_xet_san, loi, them_ok, theo_ho_so
from tests.fixtures.hoi_dong_seed import ma_gia

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def nen(client, admin_user_in_db, setup_test_database):
    """Một lần xét theo danh sách đã kiểm (một em trong danh sách, một em ngoài) và một lần xét toàn năm."""
    async with csdl.engine.begin() as conn:
        d = await nen_lan_xet(conn)
        d["em"], d["em_2"] = await ho_so_xet(conn, d, 44_001), await ho_so_xet(conn, d, 44_002)
    h = await dn(client, admin_user_in_db)
    d["ds"] = await lan_xet_san(client, h, d)
    await them_ok(client, h, d["ds"], [d["em"]], 2)
    d["rid"] = (await chay_ok(client, h, d["ds"], 3))["id"]
    d["mid"] = (await theo_ho_so(client, h, d["ds"]))[d["em"]]["member_id"]
    d["nam"] = await lan_xet_san(client, h, d, scope_kind="year")
    return d


async def _thu_ky(client, admin, d, vai: str) -> dict:
    nguoi = await tao_nguoi("s1_thuky_" + vai, vai, d["u1"])
    nguoi["grant_id"] = (await gan(client, admin, nguoi["id"]))["id"]
    return nguoi


def _route_xem(sid: int, mid: int) -> list:
    return [f"{P}/{sid}", f"{P}/{sid}/members", f"{P}/{sid}/members/export", f"{P}/{sid}/members/{mid}"]


def _route_ghi(d) -> list:
    """Bốn route ghi mới với thân HỢP LỆ — bị chặn thì chỉ có thể vì quyền / đóng băng."""
    s = d["ds"]
    return [
        ("POST", f"{P}/{s}/members/preview", {"codes": [ma_gia(44_002)]}),
        ("POST", f"{P}/{s}/members", {"profile_ids": [d["em_2"]], "version": 3}),
        ("POST", f"{P}/{s}/members/{d['mid']}/remove", {"reason": "Lý do giả", "version": 3}),
        ("PUT", f"{P}/{s}/old-decision",
         {"number": "9/QĐ-GIA", "signed_on": "2026-09-01", "expected_number": None, "expected_signed_on": None}),
    ]


async def _trang_thai(d) -> tuple:
    so_em = (
        await sql("SELECT count(*) FROM admission_review_session_member WHERE session_id = :s AND removed_at IS NULL", s=d["ds"])
    ).scalar_one()
    so_qd = (await sql("SELECT old_decision_number FROM admission_review_session WHERE id = :s", s=d["ds"])).scalar_one()
    return (await lan_xet(d["ds"]))[1], so_em, so_qd


# ═══════════════════════════════════════════ Ban thư ký ═══════════════════════════════════════════
@pytest.mark.parametrize("vai", ["officer", "manager"])
async def test_thu_ky_xem_va_tai_duoc_lan_xet_theo_danh_sach(client, admin_user_in_db, nen, vai):
    h = await dn(client, await _thu_ky(client, admin_user_in_db, nen, vai))
    for duong in _route_xem(nen["ds"], nen["mid"]):
        r = await client.get(duong, headers=h)
        assert r.status_code == 200, (duong, r.text)


#: vai, đơn vị, có là người phụ trách hồ sơ không → mở được trang hồ sơ không. Hồ sơ thuộc đơn vị ``u1``.
NGUOI_MO_HO_SO = {
    "quan_ly_dung_don_vi": ("manager", "u1", False, True),
    "quan_ly_don_vi_khac": ("manager", "u2", False, False),
    "can_bo_phu_trach": ("officer", "u1", True, True),
    "can_bo_dung_don_vi_khong_phu_trach": ("officer", "u1", False, False),
    "can_bo_phu_trach_nhung_don_vi_khac": ("officer", "u2", True, False),
}


@pytest.mark.parametrize("ca", list(NGUOI_MO_HO_SO))
async def test_can_open_profile_dung_nhu_trang_ho_so_that(client, admin_user_in_db, nen, ca):
    """Codex lần 6 Y4: thư ký thấy danh sách toàn trường nhưng trang hồ sơ chỉ mở theo đơn vị / người phụ trách ⇒ M2 phải nói đúng điều
    mà ``GET /admissions/{id}`` sẽ trả, cho từng loại người."""
    vai, don_vi, phu_trach, mo_duoc = NGUOI_MO_HO_SO[ca]
    nguoi = await tao_nguoi("s1_mo_ho_so", vai, nen[don_vi])
    await gan(client, admin_user_in_db, nguoi["id"])
    if phu_trach:
        await sql(
            "UPDATE lead SET assigned_officer_id = :u WHERE id = (SELECT lead_id FROM admission_profile WHERE id = :p)",
            u=nguoi["id"], p=nen["em"],
        )
    h = await dn(client, nguoi)
    m2 = await client.get(f"{P}/{nen['ds']}/members/{nen['mid']}", headers=h)
    trang = await client.get(f"/api/admissions/{nen['em']}", headers=h)
    assert m2.status_code == 200 and trang.status_code == (200 if mo_duoc else 404), (m2.text, trang.text)
    assert m2.json()["can_open_profile"] is mo_duoc


@contextmanager
def _dong_chan(vai: str, doi_tuong: str):
    """Một dòng ``deny`` GET, chỉ trong bộ nhớ của enforcer thật (không ghi CSDL), gỡ khi xong."""
    model = fastapi_app.state.enforcer.get_model()
    dong = ["role:" + vai, doi_tuong, "GET", "deny"]
    assert model.add_policy("p", "p", dong)
    try:
        yield
    finally:
        assert model.remove_policy("p", "p", dong)


#: Người có hồ sơ của em trong phạm vi, thêm một dòng Casbin chặn → mở được trang hồ sơ không. ``{em}`` / ``{em_2}`` = id hồ sơ.
CHAN_TRANG_HO_SO = {
    "quan_ly_bi_chan_moi_ho_so": ("manager", "/api/admissions/{{id}}", False),
    "quan_ly_bi_chan_dung_ho_so_nay": ("manager", "/api/admissions/{em}", False),
    "quan_ly_bi_chan_ho_so_khac": ("manager", "/api/admissions/{em_2}", True),
    "admin_bi_chan_moi_ho_so": ("admin", "/api/admissions/{{id}}", False),
}


@pytest.mark.parametrize("ca", list(CHAN_TRANG_HO_SO))
async def test_can_open_profile_theo_ca_chinh_sach_casbin_cua_trang_ho_so(client, admin_user_in_db, nen, ca):
    """Codex lần 7 Z4: trang hồ sơ còn qua Casbin. Chính sách chặn trang ấy mà vẫn cho xem danh sách ⇒ M2 không được nói mở được."""
    vai, doi_tuong, mo_duoc = CHAN_TRANG_HO_SO[ca]
    nguoi = admin_user_in_db if vai == "admin" else await _thu_ky(client, admin_user_in_db, nen, vai)
    h = await dn(client, nguoi)
    with _dong_chan(vai, doi_tuong.format(em=nen["em"], em_2=nen["em_2"])):
        m2 = await client.get(f"{P}/{nen['ds']}/members/{nen['mid']}", headers=h)
        trang = await client.get(f"/api/admissions/{nen['em']}", headers=h)
    assert m2.status_code == 200 and trang.status_code == (200 if mo_duoc else 403), (m2.text, trang.text)
    assert m2.json()["can_open_profile"] is mo_duoc


async def test_admin_mo_duoc_moi_ho_so_trong_danh_sach(client, admin_user_in_db, nen):
    h = await dn(client, admin_user_in_db)
    assert (await client.get(f"{P}/{nen['ds']}/members/{nen['mid']}", headers=h)).json()["can_open_profile"] is True


async def test_hoi_mo_duoc_ho_so_khong_khong_ghi_vet_xam_nhap(client, admin_user_in_db, nen):
    """Thư ký xem một em ngoài đơn vị là việc đúng quyền ⇒ không được để lại dòng "IDOR attempt" như một lần dò hồ sơ."""
    nguoi = await tao_nguoi("s1_mo_ho_so", "manager", nen["u2"])
    await gan(client, admin_user_in_db, nguoi["id"])
    h = await dn(client, nguoi)
    with structlog.testing.capture_logs() as log_m2:
        assert (await client.get(f"{P}/{nen['ds']}/members/{nen['mid']}", headers=h)).status_code == 200
    with structlog.testing.capture_logs() as log_trang:
        assert (await client.get(f"/api/admissions/{nen['em']}", headers=h)).status_code == 404
    idor = [[x["event"] for x in log if x["event"].startswith("IDOR attempt")] for log in (log_m2, log_trang)]
    assert (len(idor[0]), len(idor[1])) == (0, 1)  # vế sau: chứng minh phép bắt log nhìn thấy dòng ấy


async def test_thu_ky_chi_co_nut_chon(client, admin_user_in_db, nen):
    """Ban thư ký quyết từng em: ``available_actions`` chỉ có ``select``; không xem được lượt, không bỏ được em."""
    h = await dn(client, await _thu_ky(client, admin_user_in_db, nen, "officer"))
    than = await chi_tiet(client, h, nen["ds"])
    assert (than["available_actions"], than["can_view_runs"]) == (["select"], False)
    assert (await theo_ho_so(client, h, nen["ds"]))[nen["em"]]["can_remove"] is False


async def test_thu_ky_chi_nhan_cau_neu_su_that_khi_ket_qua_da_cu(client, admin_user_in_db, nen):
    """Codex lần 5 X4: thư ký không kiểm lại được ⇒ bảng và lỗi tải tệp không được bảo "Cần kiểm lại"; Admin thì vẫn được chỉ việc."""
    h = await dn(client, admin_user_in_db)
    await them_ok(client, h, nen["ds"], [nen["em_2"]], 3)
    assert "Cần kiểm lại" in (await bang(client, h, nen["ds"]))["notice"]  # đối chứng: cùng bảng ấy, Admin
    h = await dn(client, await _thu_ky(client, admin_user_in_db, nen, "officer"))
    than = await bang(client, h, nen["ds"])
    assert than["notice"] == "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm."
    r = await client.get(f"{P}/{nen['ds']}/members/export", headers=h)
    assert loi(r, 409, "REVIEW_EXPORT_NOT_READY")["detail"] == than["export_blocked_text"] == (
        "Danh sách, điểm sàn, số tối đa hoặc bảng chỉ tiêu đã đổi sau lần kiểm nên chưa tải được."
    )


async def test_thu_ky_chi_thay_lan_xet_theo_danh_sach_va_khong_tao_duoc(client, admin_user_in_db, nen):
    """E2: lần xét toàn năm không hiện, kể cả khi hỏi đích danh ``scope_kind=year``; ``can_create`` sai (bổ sung 1 §1)."""
    h = await dn(client, await _thu_ky(client, admin_user_in_db, nen, "officer"))
    than = (await client.get(P, headers=h)).json()
    assert ([x["id"] for x in than["items"]], than["total"], than["can_create"]) == ([nen["ds"]], 1, False)
    assert (await client.get(P, headers=h, params={"scope_kind": "year"})).json()["total"] == 0


async def test_thu_ky_mo_lan_xet_toan_nam_thi_404_nhu_khong_co(client, admin_user_in_db, nen):
    h = await dn(client, await _thu_ky(client, admin_user_in_db, nen, "officer"))
    that, khong_co = [(await client.get(f"{P}/{i}", headers=h)) for i in (nen["nam"], 2_147_480_000)]
    assert that.status_code == khong_co.status_code == 404 and that.json() == khong_co.json(), that.text


async def test_thu_ky_goi_bang_kiem_cua_lan_xet_toan_nam_cung_404(client, admin_user_in_db, nen):
    """404, KHÔNG phải 409 ``REVIEW_SCOPE_NOT_LIST`` — câu 409 sẽ lộ rằng lần xét ấy có thật."""
    h = await dn(client, await _thu_ky(client, admin_user_in_db, nen, "officer"))
    r = await client.get(f"{P}/{nen['nam']}/members", headers=h)
    assert r.status_code == 404 and r.json()["reason_code"] == "review_session_not_found", r.text


@pytest.mark.parametrize("vai", ["officer", "manager"])
async def test_thu_ky_khong_ghi_duoc_gi(client, admin_user_in_db, nen, vai):
    h = await dn(client, await _thu_ky(client, admin_user_in_db, nen, vai))
    truoc = await _trang_thai(nen)
    for m, duong, than in _route_ghi(nen):
        r = await client.request(m, duong, headers=h, json=than)
        assert r.status_code == 403, (m, duong, r.text)
    assert await _trang_thai(nen) == truoc


async def test_thu_ky_khong_xem_duoc_luot_chay(client, admin_user_in_db, nen):
    h = await dn(client, await _thu_ky(client, admin_user_in_db, nen, "officer"))
    for duoi in ("/runs", f"/runs/{nen['rid']}", f"/runs/{nen['rid']}/rows"):
        assert (await client.get(f"{P}/{nen['ds']}{duoi}", headers=h)).status_code == 403, duoi


async def test_thu_hoi_quyen_thi_lan_goi_sau_404(client, admin_user_in_db, nen):
    nguoi = await _thu_ky(client, admin_user_in_db, nen, "officer")
    await thu_hoi(client, admin_user_in_db, nguoi["grant_id"])
    h = await dn(client, nguoi)
    r = await client.get(f"{P}/{nen['ds']}/members", headers=h)
    assert r.status_code == 404 and r.json() == THAN_404, r.text


# ═══════════════════════════════════════════ không phải Ban thư ký ═══════════════════════════════════════════
@pytest.mark.parametrize("vai", ["officer", "manager", "accountant"])
async def test_chua_duoc_gan_thi_404_o_moi_route_xem(client, nen, vai):
    h = await dn(client, await tao_nguoi("s1_chua_gan_" + vai, vai, nen["u1"]))
    for duong in [P, *_route_xem(nen["ds"], nen["mid"])]:
        r = await client.get(duong, headers=h)
        assert r.status_code == 404 and r.json() == THAN_404, (duong, r.text)


async def test_cong_tac_vien_403(client, nen):
    h = await dn(client, await tao_nguoi("s1_ctv", "collaborator", nen["u1"]))
    for duong in [P, *_route_xem(nen["ds"], nen["mid"])]:
        assert (await client.get(duong, headers=h)).status_code == 403, duong


async def test_chua_dang_nhap_401(client, nen):
    client.cookies.clear()
    for m, duong, than in [("GET", x, None) for x in _route_xem(nen["ds"], nen["mid"])] + _route_ghi(nen):
        assert (await client.request(m, duong, json=than)).status_code == 401, (m, duong)


# ═══════════════════════════════════════════ route tìm ═══════════════════════════════════════════
def _tim(client, h, sid, q="ho gia"):
    return client.post(f"{P}/{sid}/members/search", headers=h, json={"q": q})


@pytest.mark.parametrize("vai", ["officer", "manager"])
async def test_thu_ky_tim_duoc_o_lan_xet_theo_danh_sach(client, admin_user_in_db, nen, vai):
    """Đi qua Casbin THẬT: route tìm là POST ⇒ cần dòng quyền riêng, không ăn theo dòng GET của bảng kiểm."""
    h = await dn(client, await _thu_ky(client, admin_user_in_db, nen, vai))
    r = await _tim(client, h, nen["ds"])
    assert r.status_code == 200 and [x["profile_id"] for x in r.json()["items"]] == [nen["em"]], r.text
    assert r.headers.get("cache-control") == "no-store"


async def test_thu_ky_tim_o_lan_xet_toan_nam_thi_404(client, admin_user_in_db, nen):
    h = await dn(client, await _thu_ky(client, admin_user_in_db, nen, "officer"))
    r = await _tim(client, h, nen["nam"])
    assert r.status_code == 404 and r.json()["reason_code"] == "review_session_not_found", r.text


@pytest.mark.parametrize("vai, ma", [("officer", 404), ("manager", 404), ("accountant", 404), ("collaborator", 403)])
async def test_nguoi_ngoai_khong_tim_duoc(client, nen, vai, ma):
    h = await dn(client, await tao_nguoi("s1_tim_" + vai, vai, nen["u1"]))
    assert (await _tim(client, h, nen["ds"])).status_code == ma


async def test_dong_bang_thi_tim_503_bang_kiem_van_doc_duoc(client, admin_user_in_db, nen, monkeypatch):
    h = await dn(client, admin_user_in_db)
    monkeypatch.setattr(settings, "ADMISSION_FROZEN", True)
    assert (await _tim(client, h, nen["ds"])).status_code == 503
    assert (await client.get(f"{P}/{nen['ds']}/members", headers=h)).status_code == 200


# ═══════════════════════════════════════════ đóng băng ═══════════════════════════════════════════
async def test_dong_bang_bon_route_ghi_503_khong_ghi(client, admin_user_in_db, nen, monkeypatch):
    h = await dn(client, admin_user_in_db)
    truoc = await _trang_thai(nen)
    monkeypatch.setattr(settings, "ADMISSION_FROZEN", True)
    for m, duong, than in _route_ghi(nen):
        r = await client.request(m, duong, headers=h, json=than)
        assert r.status_code == 503 and r.json()["code"] == "ADMISSION_FROZEN", (m, duong, r.text)
    assert await _trang_thai(nen) == truoc


async def test_dong_bang_van_xem_va_tai_duoc(client, admin_user_in_db, nen, monkeypatch):
    h = await dn(client, admin_user_in_db)
    monkeypatch.setattr(settings, "ADMISSION_FROZEN", True)
    for duong in _route_xem(nen["ds"], nen["mid"]):
        assert (await client.get(duong, headers=h)).status_code == 200, duong


async def test_bon_than_yeu_cau_trong_ca_dong_bang_deu_hop_le(client, admin_user_in_db, nen):
    """Đối chứng của hai ca chặn ở trên: cùng bốn thân ấy, Admin và không đóng băng ⇒ 200 (thêm và bỏ nối tiếp nên version tăng)."""
    h = await dn(client, admin_user_in_db)
    phien_ban = 3
    for m, duong, than in _route_ghi(nen):
        if "version" in than:
            than = {**than, "version": phien_ban}
            phien_ban += 1
        r = await client.request(m, duong, headers=h, json=than)
        assert r.status_code == 200, (m, duong, r.text)


# ═══════════════════════════════════════════ số CCCD ═══════════════════════════════════════════
#: Một mã khớp hồ sơ, một mã không khớp, một mã sai dạng (13 chữ số — vẫn chứa đủ một số CCCD).
def _ma_dan() -> list:
    return [ma_gia(44_002), ma_gia(49_998), ma_gia(44_002) + "7"]


def _khong_lo(chu: str) -> None:
    for ma in _ma_dan():
        assert ma not in chu


async def test_phan_hoi_xem_truoc_khong_co_cccd(client, admin_user_in_db, nen):
    h = await dn(client, admin_user_in_db)
    r = await client.post(f"{P}/{nen['ds']}/members/preview", headers=h, json={"codes": _ma_dan()})
    assert r.status_code == 200 and [x["status"] for x in r.json()["rows"]] == ["ok", "error", "error"], r.text
    _khong_lo(r.text)
    assert khong_du_lieu_ca_nhan(r.json())


async def test_tep_tai_ve_khong_co_cccd(client, admin_user_in_db, nen):
    """Đọc MỌI ô của MỌI trang tính; em trong tệp là ``em`` (mã 44_001)."""
    h = await dn(client, admin_user_in_db)
    r = await client.get(f"{P}/{nen['ds']}/members/export", headers=h)
    assert r.status_code == 200, r.text
    chu = "\n".join(str(o) for ws in load_workbook(io.BytesIO(r.content)) for hang in ws.iter_rows(values_only=True) for o in hang)
    assert "HS-2026-%05d" % nen["em"] in chu  # tiền đề: em ấy có trong tệp
    assert ma_gia(44_001) not in chu


@pytest.mark.parametrize(
    "than",
    [
        {"codes": ma_gia(44_002)},
        {"codes": [ma_gia(44_002)], ma_gia(49_998): 1},
        {"codes": [ma_gia(44_002)] * 1001},
        {"code": [ma_gia(44_002)]},
    ],
    ids=["khong_phai_mang", "khoa_la", "qua_1000", "sai_ten_truong"],
)
async def test_loi_422_khong_lap_lai_so_da_gui(client, admin_user_in_db, nen, than):
    """Thông báo mặc định của Pydantic lặp lại giá trị vào (và tên khoá lạ ở ``loc``) — route này phải bỏ cả hai."""
    h = await dn(client, admin_user_in_db)
    r = await client.post(f"{P}/{nen['ds']}/members/preview", headers=h, json=than)
    assert r.status_code == 422, r.text
    _khong_lo(r.text)


async def test_log_va_vet_cua_xem_truoc_roi_them_khong_co_cccd(client, admin_user_in_db, nen, caplog):
    h = await dn(client, admin_user_in_db)
    with structlog.testing.capture_logs() as dong_log, caplog.at_level(logging.DEBUG, logger="app"):
        await client.post(f"{P}/{nen['ds']}/members/preview", headers=h, json={"codes": _ma_dan()})
        await client.post(f"{P}/{nen['ds']}/members/preview", headers=h, json={"codes": _ma_dan()[0]})
        await them_ok(client, h, nen["ds"], [nen["em_2"]], 3)
    assert [x for x in dong_log if x["event"] == "admission_review_members_previewed"]  # tiền đề: có bắt được log của dịch vụ
    _khong_lo(json.dumps(dong_log, ensure_ascii=False, default=str) + caplog.text)
    vet = (await sql("SELECT CAST(t AS text) FROM entity_audit_log t")).scalars().all()
    assert vet
    _khong_lo("\n".join(vet))


@pytest.mark.parametrize(
    "than",
    [{"q": ma_gia(44_001), "page": 0}, {"q": [ma_gia(44_001)]}, {"q": ma_gia(44_001) * 9}, {"q": "an", ma_gia(44_001): 1}],
    ids=["trang_sai", "khong_phai_chu", "qua_dai", "khoa_la"],
)
async def test_loi_422_cua_route_tim_khong_lap_lai_chu_da_go(client, admin_user_in_db, nen, than):
    h = await dn(client, admin_user_in_db)
    r = await client.post(f"{P}/{nen['ds']}/members/search", headers=h, json=than)
    assert r.status_code == 422, r.text
    assert ma_gia(44_001) not in r.text


async def test_dan_nham_cccd_vao_o_tim_thi_khong_thay_ai_va_khong_de_lai_so(client, admin_user_in_db, nen, caplog):
    """Dán đúng số CCCD của một em CÓ trong danh sách: không tìm theo số ấy, phản hồi / log / vết không mang số ấy."""
    h = await dn(client, admin_user_in_db)
    so = ma_gia(44_001)
    with structlog.testing.capture_logs() as dong_log, caplog.at_level(logging.DEBUG):
        r = await _tim(client, h, nen["ds"], so)
    assert (r.status_code, r.json()["total"], r.json()["items"]) == (200, 0, []), r.text
    assert so not in r.text and so not in str(r.request.url)
    assert so not in json.dumps(dong_log, ensure_ascii=False, default=str) + caplog.text
    assert so not in "\n".join((await sql("SELECT CAST(t AS text) FROM entity_audit_log t")).scalars().all())


async def _doi_chieu_hong(db, codes_by_line, academic_year):
    """Lỗi giả của trình điều khiển CSDL: câu lỗi và tham số đều chứa các số CCCD, như lỗi thật."""
    raise DBAPIError("SELECT 1", {"codes": list(codes_by_line.values())}, Exception(" ".join(codes_by_line.values())))


async def test_loi_csdl_khi_doi_chieu_khong_mang_tham_so(client, admin_user_in_db, nen, monkeypatch, caplog):
    """Đường đầy đủ: phản hồi và log của một lượt đối chiếu hỏng. Hai lớp cùng che (dịch vụ + bộ xử lý lỗi chung) ⇒ ca này không chỉ ra
    lớp nào hỏng; lớp dịch vụ đo riêng ở ca dưới."""
    from app.repositories import admission_review_member_repository as kho

    monkeypatch.setattr(kho, "lines_in_other_year", _doi_chieu_hong)
    h = await dn(client, admin_user_in_db)
    with structlog.testing.capture_logs() as dong_log, caplog.at_level(logging.DEBUG):
        async with client_500() as c:
            r = await c.post(f"{P}/{nen['ds']}/members/preview", headers=h, json={"codes": _ma_dan()})
    assert r.status_code >= 500, r.text
    _khong_lo(r.text + json.dumps(dong_log, ensure_ascii=False, default=str) + caplog.text)


async def test_dich_vu_thay_loi_csdl_bang_cau_chung(nen, monkeypatch):
    """Lớp DỊCH VỤ: ngoại lệ ném ra, in cả khung ngăn xếp, không còn mang số CCCD nào."""
    from app.repositories import admission_review_member_repository as kho
    from app.services.admission_review_member_service import preview_members
    from app.utils.exceptions import ServiceError

    monkeypatch.setattr(kho, "lines_in_other_year", _doi_chieu_hong)
    async with csdl.AsyncSessionLocal() as s:
        with pytest.raises(ServiceError) as e:
            await preview_members(s, csdl.engine, nen["ds"], codes=_ma_dan())
    _khong_lo("".join(traceback.format_exception(e.value)))
