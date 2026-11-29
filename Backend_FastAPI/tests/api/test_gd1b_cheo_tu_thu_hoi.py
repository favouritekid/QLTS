"""GĐ1b PR-B — owner Q4 (20-11): đổi vai / khoá tài khoản ⇒ TỰ THU HỒI mọi quyền duyệt chéo chưa hết hạn của người ấy ở MỌI
đơn vị, CÙNG giao dịch với việc đổi vai / khoá; áp cả thao tác HÀNG LOẠT; lý do ghi vào nhật ký kiểm toán
(``entity_audit_log``, khuôn ``revoke_grant``); mở khoá / trả vai KHÔNG khôi phục quyền cũ.

Mọi phép kiểm đọc CSDL từ phiên RIÊNG. Hai phiên + phiên thứ ba (``pg_blocking_pids``) cho cặp "lô chéo đang xử lý một hồ sơ
‖ đổi vai / khoá tài khoản người chạy lô" (thứ tự khoá — không vòng chờ).
"""
from __future__ import annotations

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from app.services import document_bulk_verify_service as svc
from app.repositories import document_bulk_repository as bulk_repo
from tests.api.gd1b_cheo_tro_giup import (  # noqa: F401
    THAN_404,
    bi_chan_boi_pid,
    can_bo_cheo,
    cap,
    hang,
    ho_so,
    mot,
    tao_nguoi,
)
from tests.api.gd1b_lo_tro_giup import (  # noqa: F401
    CROSS,
    Diem,
    NHAN,
    PidTheoNhan,
    boc,
    dang_nhap,
    dn,
    dong_muc,
    giay,
    lo_config,
    lo_routers,
    sql,
    xac_nhan,
)
from tests.fixtures.constants import AuthURLs

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

LY_DO_KHOA = "Tự thu hồi: tài khoản bị khoá"
LY_DO_KE_TOAN = "Tự thu hồi: tài khoản đổi vai từ Cán bộ sang Kế toán"


async def _bon_quyen(client, admin, x, unit_u, unit_u2):
    """Bốn quyền của ``x``: g1 (đơn vị U, duyệt), g2 (đơn vị U2, từ chối) — CÒN hiệu lực; g_het (đã HẾT hạn), g_tay (đã bị
    Admin thu hồi tay)."""
    g1 = await cap(client, admin, x["id"], unit_u, verify=True)
    g2 = await cap(client, admin, x["id"], unit_u2, reject=True)
    g_het = await cap(client, admin, x["id"], unit_u, verify=True)
    await sql(
        "UPDATE document_cross_review_grant SET granted_at = clock_timestamp() - interval '2 days',"
        " expires_at = clock_timestamp() - interval '1 second' WHERE id = :g",
        g=g_het,
    )
    g_tay = await cap(client, admin, x["id"], unit_u, reject=True)
    h = await dn(client, admin)
    r = await client.post(f"{CROSS}/grants/{g_tay}/revoke", headers=h, json={"reason": "Thu hồi tay"})
    assert r.status_code == 200, r.text
    return {"g1": g1, "g2": g2, "g_het": g_het, "g_tay": g_tay}


async def _thu_hoi_cua(gid):
    return await hang(
        "SELECT g.revoked_at IS NOT NULL AS da_thu_hoi, g.revoked_by_user_id, a.actor_user_id, a.reason,"
        " a.created_at IS NOT NULL AS co_luc"
        " FROM document_cross_review_grant g LEFT JOIN entity_audit_log a ON a.entity_type = 'document_cross_review_grant'"
        " AND a.entity_id = g.id AND a.action = 'revoked' WHERE g.id = :g ORDER BY a.id",
        g=gid,
    )


async def _ly_do_cot(gid):
    """E6 (owner 26-11): lý do thu hồi lưu TRÊN dòng quyền (``revoke_reason``), đọc ở phiên riêng."""
    return await mot("SELECT revoke_reason FROM document_cross_review_grant WHERE id = :g", g=gid)


async def _kiem_tu_thu_hoi(q, admin_id, ly_do):
    """g1, g2 bị TỰ thu hồi đủ ai / lúc / lý do; g_het (hết hạn) không đụng; g_tay giữ đúng một lần thu hồi tay. E6: câu
    lý do nằm CẢ trên dòng quyền (``revoke_reason``) — cùng câu với nhật ký — ở MỌI đường tự thu hồi dùng hàm này."""
    for k in ("g1", "g2"):
        assert await _thu_hoi_cua(q[k]) == [
            {"da_thu_hoi": True, "revoked_by_user_id": admin_id, "actor_user_id": admin_id, "reason": ly_do, "co_luc": True}
        ], k
        assert await _ly_do_cot(q[k]) == ly_do, k
    assert await _thu_hoi_cua(q["g_het"]) == [  # không dòng nhật ký nào (LEFT JOIN rỗng)
        {"da_thu_hoi": False, "revoked_by_user_id": None, "actor_user_id": None, "reason": None, "co_luc": False}
    ]
    assert await _ly_do_cot(q["g_het"]) is None
    assert [r["reason"] for r in await _thu_hoi_cua(q["g_tay"])] == ["Thu hồi tay"]
    assert await _ly_do_cot(q["g_tay"]) == "Thu hồi tay"


async def _chua_thu_hoi(q):
    for k in ("g1", "g2"):
        assert (await _thu_hoi_cua(q[k]))[0]["da_thu_hoi"] is False, k
    assert await mot(
        "SELECT count(*) FROM entity_audit_log WHERE entity_type = 'document_cross_review_grant' AND action = 'revoked'"
        " AND reason LIKE 'Tự thu hồi%'"
    ) == 0


# ---------------------------------------------------------------------------------------------------- (i) lẻ + hàng loạt
async def test_q4_doi_vai_le_thu_hoi_moi_quyen_con_han_o_moi_don_vi_co_nhat_ky(
    client, admin_token_headers, admin_user_in_db, can_bo_cheo, seed_other_unit, lo_config, lo_routers
):
    q = await _bon_quyen(client, admin_user_in_db, can_bo_cheo, lo_config["unit_id"], seed_other_unit["unit_id"])
    r = await client.put(f"/api/admin/users/{can_bo_cheo['id']}", headers=admin_token_headers, data={"role": "accountant"})
    assert r.status_code == 200, r.text
    assert await mot("SELECT role FROM \"user\" WHERE id = :u", u=can_bo_cheo["id"]) == "accountant"
    await _kiem_tu_thu_hoi(q, admin_user_in_db["id"], LY_DO_KE_TOAN)


async def test_q4_khoa_tai_khoan_le_thu_hoi_moi_quyen_con_han(
    client, admin_token_headers, admin_user_in_db, can_bo_cheo, seed_other_unit, lo_config, lo_routers
):
    q = await _bon_quyen(client, admin_user_in_db, can_bo_cheo, lo_config["unit_id"], seed_other_unit["unit_id"])
    r = await client.put(f"/api/admin/users/{can_bo_cheo['id']}", headers=admin_token_headers, data={"status": "inactive"})
    assert r.status_code == 200, r.text
    await _kiem_tu_thu_hoi(q, admin_user_in_db["id"], LY_DO_KHOA)


async def test_q4_khoa_tai_khoan_hang_loat_thu_hoi_cua_tung_nguoi(
    client, admin_token_headers, admin_user_in_db, can_bo_cheo, seed_other_unit, lo_config, lo_routers
):
    can_bo_2 = await tao_nguoi("prb_q4_canbo2", "officer", lo_config["unit_id"])
    q1 = await _bon_quyen(client, admin_user_in_db, can_bo_cheo, lo_config["unit_id"], seed_other_unit["unit_id"])
    q2 = await _bon_quyen(client, admin_user_in_db, can_bo_2, lo_config["unit_id"], seed_other_unit["unit_id"])
    h = await dn(client, admin_user_in_db)
    r = await client.post(
        "/api/admin/users/bulk", headers=h,
        json={"action": "change_status", "user_ids": [can_bo_2["id"], can_bo_cheo["id"]], "status": "banned"},
    )
    assert r.status_code == 200, r.text
    await _kiem_tu_thu_hoi(q1, admin_user_in_db["id"], LY_DO_KHOA)
    await _kiem_tu_thu_hoi(q2, admin_user_in_db["id"], LY_DO_KHOA)


async def test_q4_dong_bo_vai_tu_casbin_doi_vai_khoi_can_bo_thu_hoi(
    client, admin_user_in_db, can_bo_cheo, seed_other_unit, lo_config, lo_routers
):
    q = await _bon_quyen(client, admin_user_in_db, can_bo_cheo, lo_config["unit_id"], seed_other_unit["unit_id"])
    h = await dn(client, admin_user_in_db)
    r = await client.post("/api/admin/roles/assign", headers=h, json={"user_id": can_bo_cheo["id"], "role": "role:manager"})
    assert r.status_code == 201, r.text
    r = await client.post("/api/admin/users/sync", headers=h, json={"user_ids": [can_bo_cheo["id"]]})
    assert r.status_code == 200 and r.json()["synced_count"] == 1, r.text
    assert await mot("SELECT role FROM \"user\" WHERE id = :u", u=can_bo_cheo["id"]) == "manager"
    await _kiem_tu_thu_hoi(q, admin_user_in_db["id"], "Tự thu hồi: tài khoản đổi vai từ Cán bộ sang Quản lý")


async def test_q4_go_vai_can_bo_khoi_nguoi_dung_thu_hoi(
    client, admin_user_in_db, can_bo_cheo, seed_other_unit, lo_config, lo_routers
):
    q = await _bon_quyen(client, admin_user_in_db, can_bo_cheo, lo_config["unit_id"], seed_other_unit["unit_id"])
    h = await dn(client, admin_user_in_db)
    r = await client.request(
        "DELETE", "/api/admin/roles/role:officer/users", headers=h,
        json={"user_ids": [can_bo_cheo["id"]], "role_to_remove": "role:officer"},
    )
    assert r.status_code == 200 and r.json()["removed_count"] == 1, r.text
    assert await mot("SELECT role FROM \"user\" WHERE id = :u", u=can_bo_cheo["id"]) == "user"
    await _kiem_tu_thu_hoi(q, admin_user_in_db["id"], "Tự thu hồi: tài khoản đổi vai từ Cán bộ sang Người dùng")


# ---------------------------------------------------------------------------------------------------- (ii) nhật ký lỗi
async def _client_500(user):
    """Client KHÔNG ném lại ngoại lệ ứng dụng (``raise_app_exceptions=False``) ⇒ nhận đúng phản hồi 500 của máy chủ."""
    from app.main import fastapi_app

    c = AsyncClient(transport=ASGITransport(app=fastapi_app, raise_app_exceptions=False), base_url="http://test",
                    headers={"User-Agent": "prb-q4-500"})
    r = await c.post(AuthURLs.LOGIN, data={"username": user["username"], "password": user["password"]})
    assert r.status_code == 200, r.text
    return c, {"Authorization": f"Bearer {r.cookies.get('access_token')}"}


@pytest.mark.parametrize("duong", ["le_doi_vai", "le_khoa", "hang_loat_khoa", "le_khoa_loi_sau_thu_hoi"])
async def test_q4_ghi_nhat_ky_kiem_toan_loi_thi_rollback_ca_doi_vai_khoa_lan_thu_hoi(
    duong, client, monkeypatch, admin_user_in_db, can_bo_cheo, seed_other_unit, lo_config, lo_routers
):
    """Ba đường đầu: tiêm lỗi vào lần ghi nhật ký kiểm toán của việc thu hồi. ``le_khoa_loi_sau_thu_hoi``: thu hồi + nhật ký
    ghi XONG, rồi một bước SAU đó của chính lệnh khoá (cắt socket) lỗi ⇒ toàn lệnh rollback ⇒ thu hồi cũng phải mất (bắt
    biến thể "thu hồi ở giao dịch RIÊNG đã commit")."""
    import app.socket_manager as sm
    from app.main import fastapi_app
    from app.services import audit_service

    q = await _bon_quyen(client, admin_user_in_db, can_bo_cheo, lo_config["unit_id"], seed_other_unit["unit_id"])
    goc = audit_service.log_audit
    da_tiem = []

    async def hong(db, entity_type, *a, **kw):
        if entity_type == "document_cross_review_grant":
            da_tiem.append(entity_type)
            raise RuntimeError("tiêm lỗi ghi nhật ký kiểm toán")
        return await goc(db, entity_type, *a, **kw)

    async def ngat_loi(*a, **kw):
        da_tiem.append("ngat_ket_noi")
        raise RuntimeError("tiêm lỗi cắt socket")

    if duong == "le_khoa_loi_sau_thu_hoi":
        monkeypatch.setattr(sm, "force_disconnect_user_strict", ngat_loi)
    else:
        monkeypatch.setattr(audit_service, "log_audit", hong)
    c, h = await _client_500(admin_user_in_db)
    try:
        if duong in ("le_khoa", "le_khoa_loi_sau_thu_hoi"):
            r = await c.put(f"/api/admin/users/{can_bo_cheo['id']}", headers=h, data={"status": "inactive"})
        elif duong == "le_doi_vai":
            r = await c.put(f"/api/admin/users/{can_bo_cheo['id']}", headers=h, data={"role": "accountant"})
        else:
            r = await c.post("/api/admin/users/bulk", headers=h,
                             json={"action": "change_status", "user_ids": [can_bo_cheo["id"]], "status": "banned"})
    finally:
        await c.aclose()
    assert da_tiem, "tiền đề: lỗi phải được tiêm ĐÚNG chỗ (nhật ký thu hồi / bước sau thu hồi)"
    # F154 (25-11): cắt socket hỏng đi qua cơ chế chung ``revoke_all_access_before_commit`` ⇒ 503 (họ fail-closed);
    # lỗi ghi nhật ký kiểm toán vẫn là 500.
    assert r.status_code == (503 if duong == "le_khoa_loi_sau_thu_hoi" else 500), r.text
    assert await mot("SELECT role FROM \"user\" WHERE id = :u", u=can_bo_cheo["id"]) == "officer"
    assert await mot("SELECT status FROM \"user\" WHERE id = :u", u=can_bo_cheo["id"]) == "active"
    await _chua_thu_hoi(q)
    # Casbin (adapter ghi bằng phiên riêng) chưa bị đụng: thu hồi chạy TRƯỚC đồng bộ vai.
    assert "role:officer" in await fastapi_app.state.enforcer.get_roles_for_user(f"user:{can_bo_cheo['id']}")


# ---------------------------------------------------------------------------------------------------- (iii) lô đang chạy
async def _lo_cheo_3_ho_so(client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, cfg, tien_to):
    ps = await ho_so(client, admin_token_headers, officer_user_in_db, cfg, 3, tien_to=tien_to)
    gid = await cap(client, admin_user_in_db, can_bo_cheo["id"], cfg["unit_id"], verify=True)
    h = await dn(client, can_bo_cheo)
    r = await client.post(f"{CROSS}/bulk-verify/preview", headers=h, json={"profile_ids": [p["id"] for p in ps], "grant_id": gid})
    assert r.status_code == 201 and r.json()["counts"]["documents"] == 6, r.text
    return ps, gid, r.json()["batch_id"]


def _ket_qua(muc):
    kq = {}
    for m in muc:
        kq.setdefault(m["profile_id"], set()).add((m["result"], m["reason_code"]))
    return kq


async def _goi_nhan(nhan, ham):
    NHAN.set(nhan)
    return await ham()


async def test_q4_lo_cheo_dang_chay_bi_khoa_tai_khoan_giua_hai_ho_so_thi_dung_truoc_ho_so_ke(
    client, monkeypatch, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, lo_config, lo_routers
):
    """Ca nghiệm thu quan trọng nhất (owner): hồ sơ đã duyệt xong giữ nguyên; sau khi việc khoá commit, lô DỪNG trước khi
    ghi hồ sơ kế tiếp."""
    ps, gid, ma = await _lo_cheo_3_ho_so(
        client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, lo_config, "q4lo"
    )
    diem = Diem(lan=1)
    boc(monkeypatch, svc, "_commit_profile", diem)  # dừng NGAY SAU commit hồ sơ 1
    cb, hb = await dang_nhap(can_bo_cheo)
    ca, ha = await dang_nhap(admin_user_in_db)
    try:
        viec = asyncio.create_task(cb.post(f"{CROSS}/bulk-verify/{ma}/execute", headers=hb, json=await xac_nhan(ma)))
        await asyncio.wait_for(diem.toi.wait(), 30)
        r_khoa = await ca.put(f"/api/admin/users/{can_bo_cheo['id']}", headers=ha, data={"status": "inactive"})
        assert r_khoa.status_code == 200, r_khoa.text  # đã commit (lô đang dừng, không giữ khoá dòng nào)
        diem.di.set()
        r = await asyncio.wait_for(viec, 60)
    finally:
        diem.di.set()
        await cb.aclose()
        await ca.aclose()
    assert r.status_code == 200 and r.json()["status"] == "stopped", r.text
    kq = _ket_qua(await dong_muc(ma))
    assert kq[ps[0]["id"]] == {("recorded", None)}
    assert kq[ps[1]["id"]] == {("error", "actor_not_authorized")} and kq[ps[2]["id"]] == {("not_processed", None)}
    assert (await giay(ps[0]["id"], lo_config["codes"]["A"])).status == "verified"
    assert (await giay(ps[1]["id"], lo_config["codes"]["A"])).status == "paper_submitted"
    assert [x["reason"] for x in await _thu_hoi_cua(gid)] == [LY_DO_KHOA]


@pytest.mark.parametrize("thay_doi", [{"status": "inactive"}, {"role": "accountant"}])
async def test_q4_doi_vai_khoa_khi_lo_cheo_dang_ghi_mot_ho_so_xep_hang_o_dong_quyen_khong_be_tac(
    thay_doi, client, monkeypatch, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, lo_config,
    lo_routers,
):
    """Cặp Codex (điều phối 20-11): lô chéo ĐANG xử lý hồ sơ 1 (giữ dòng quyền FOR SHARE + hồ sơ / lead / giấy, CHƯA khoá
    người) ‖ Admin đổi vai / khoá người chạy lô (Q4: người FOR NO KEY UPDATE → quyền FOR UPDATE). C phải bị ĐÚNG phiên lô
    chặn (phiên thứ ba, ``pg_blocking_pids``); thả ⇒ lô khoá người FOR KEY SHARE (không xung đột) ⇒ ghi xong hồ sơ 1 ⇒ C
    commit ⇒ lô dừng ở hồ sơ 2. Không bên nào 500 / ``profile_busy`` (bế tắc ``40P01``)."""
    ps, gid, ma = await _lo_cheo_3_ho_so(
        client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, lo_config, "q4cap"
    )
    diem = Diem(lan=1)
    boc(monkeypatch, bulk_repo, "lock_documents", diem)  # dừng SAU khi khoá giấy hồ sơ 1, TRƯỚC khoá người
    than_chay = await xac_nhan(ma)
    cb, hb = await dang_nhap(can_bo_cheo)
    ca, ha = await dang_nhap(admin_user_in_db)
    try:
        with PidTheoNhan() as ghi:
            viec = asyncio.create_task(_goi_nhan("B", lambda: cb.post(
                f"{CROSS}/bulk-verify/{ma}/execute", headers=hb, json=than_chay)))
            await asyncio.wait_for(diem.toi.wait(), 30)
            pid_b = set(ghi.pid.get("B", ()))
            assert pid_b
            viec_c = asyncio.create_task(_goi_nhan("C", lambda: ca.put(
                f"/api/admin/users/{can_bo_cheo['id']}", headers=ha, data=thay_doi)))
            assert await bi_chan_boi_pid(viec_c, ghi, "C", pid_b) == "chan", "đổi vai / khoá phải xếp hàng sau lô"
            diem.di.set()
            r = await asyncio.wait_for(viec, 60)
            r_c = await asyncio.wait_for(viec_c, 60)
    finally:
        diem.di.set()
        await cb.aclose()
        await ca.aclose()
    assert r_c.status_code == 200, r_c.text
    assert r.status_code == 200 and r.json()["status"] == "stopped", r.text
    kq = _ket_qua(await dong_muc(ma))
    assert kq[ps[0]["id"]] == {("recorded", None)}, kq
    assert kq[ps[1]["id"]] == {("error", "actor_not_authorized")} and kq[ps[2]["id"]] == {("not_processed", None)}, kq
    assert (await _thu_hoi_cua(gid))[0]["da_thu_hoi"] is True


# ---------------------------------------------------------------------------------------------------- (iv) mở khoá
async def test_q4_mo_khoa_ngay_trong_ngay_quyen_cu_van_thu_hoi_cho_toi_khi_admin_cap_moi(
    client, admin_token_headers, admin_user_in_db, officer_user_in_db, can_bo_cheo, seed_other_unit, lo_config,
    lo_routers,
):
    await ho_so(client, admin_token_headers, officer_user_in_db, lo_config, tien_to="q4mo")
    q = await _bon_quyen(client, admin_user_in_db, can_bo_cheo, lo_config["unit_id"], seed_other_unit["unit_id"])
    for trang_thai in ("inactive", "active"):
        r = await client.put(
            f"/api/admin/users/{can_bo_cheo['id']}", headers=admin_token_headers, data={"status": trang_thai}
        )
        assert r.status_code == 200, r.text
    await _kiem_tu_thu_hoi(q, admin_user_in_db["id"], LY_DO_KHOA)
    h = await dn(client, can_bo_cheo)
    r = await client.get(f"{CROSS}/eligibility", headers=h)
    assert r.status_code == 200 and r.json() == {"eligible": False, "grants": []}, r.text
    r = await client.get(f"{CROSS}/queue", headers=h)
    assert r.status_code == 404 and r.json() == THAN_404, r.text
    await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True, ly_do="Cấp lại sau mở khoá")
    h = await dn(client, can_bo_cheo)
    r = await client.get(f"{CROSS}/queue", headers=h)
    assert r.status_code == 200 and r.json()["total_count"] >= 1, r.text


# ---------------------------------------------------------------------------------------------------- E6 (owner 26-11)
async def test_e6_khoa_tai_khoan_danh_sach_quyen_tra_ly_do_tu_thu_hoi(
    client, admin_token_headers, admin_user_in_db, can_bo_cheo, seed_other_unit, lo_config, lo_routers
):
    """Khoá tài khoản ⇒ quyền bị tự thu hồi; ``GET /grants`` trả ``revoke_reason`` = câu tự thu hồi (CÙNG câu với quyền Thư
    ký), quyền hết hạn chưa thu hồi ⇒ ``None``, quyền Admin thu hồi tay ⇒ câu Admin nhập."""
    q = await _bon_quyen(client, admin_user_in_db, can_bo_cheo, lo_config["unit_id"], seed_other_unit["unit_id"])
    r = await client.put(f"/api/admin/users/{can_bo_cheo['id']}", headers=admin_token_headers, data={"status": "inactive"})
    assert r.status_code == 200, r.text
    h = await dn(client, admin_user_in_db)
    r = await client.get(f"{CROSS}/grants", headers=h, params={"grantee_user_id": can_bo_cheo["id"]})
    assert r.status_code == 200, r.text
    theo_id = {g["id"]: g for g in r.json()}
    assert {theo_id[q[k]]["revoke_reason"] for k in ("g1", "g2")} == {LY_DO_KHOA}, theo_id
    assert theo_id[q["g_het"]]["revoke_reason"] is None, theo_id
    assert theo_id[q["g_tay"]]["revoke_reason"] == "Thu hồi tay", theo_id


@pytest.mark.parametrize("than", [{}, {"reason": ""}, {"reason": "   "}], ids=["thieu", "rong", "khoang_trang"])
async def test_e6_admin_thu_hoi_tay_khong_ly_do_bi_tu_choi_quyen_giu_nguyen(
    client, admin_user_in_db, can_bo_cheo, lo_config, lo_routers, than
):
    """Thu hồi tay BẮT BUỘC có lý do (như quyền Thư ký): thiếu / rỗng / toàn khoảng trắng ⇒ 422, quyền vẫn còn hiệu lực."""
    g = await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    h = await dn(client, admin_user_in_db)
    r = await client.post(f"{CROSS}/grants/{g}/revoke", headers=h, json=than)
    assert r.status_code == 422, r.text
    assert (await _thu_hoi_cua(g))[0]["da_thu_hoi"] is False
    assert await _ly_do_cot(g) is None


async def test_e6_admin_thu_hoi_tay_luu_ly_do_tren_dong_quyen_va_tra_ve(
    client, admin_user_in_db, can_bo_cheo, lo_config, lo_routers
):
    """Thu hồi tay có lý do ⇒ lưu ``revoke_reason`` (đã cắt khoảng trắng hai đầu), phản hồi thu hồi + danh sách trả đúng câu."""
    g = await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    h = await dn(client, admin_user_in_db)
    r = await client.post(f"{CROSS}/grants/{g}/revoke", headers=h, json={"reason": "  Hết đợt hỗ trợ đơn vị  "})
    assert r.status_code == 200, r.text
    assert (r.json()["revoke_reason"], r.json()["is_active"]) == ("Hết đợt hỗ trợ đơn vị", False), r.text
    assert await _ly_do_cot(g) == "Hết đợt hỗ trợ đơn vị"
    r = await client.get(f"{CROSS}/grants", headers=h, params={"grantee_user_id": can_bo_cheo["id"]})
    assert r.status_code == 200, r.text
    assert [x["revoke_reason"] for x in r.json() if x["id"] == g] == ["Hết đợt hỗ trợ đơn vị"], r.text


# ---------------------------------------------------------------------------------------------------- R14 (owner 26-11)
#: Tên gõ TAY (khuôn S3/S7). Người xem (Admin) cũng là người cấp / thu hồi ở đây — tên ĐẶT riêng cho từng người.
TEN_CAN_BO_R14 = "Cán Bộ Giả R14"
TEN_ADMIN_R14 = "Quản Trị Giả R14"
TEN_DON_VI_R14 = "Đơn vị giả R14"


async def test_r14_danh_sach_quyen_tra_ho_ten_va_ten_don_vi_ke_ca_don_vi_ngung(
    client, admin_user_in_db, can_bo_cheo, lo_config, lo_routers
):
    """Danh sách + phản hồi thu hồi trả họ tên người được cấp / người cấp / người thu hồi và tên đơn vị (khuôn S3/S7); đơn vị đã
    ngừng hoạt động vẫn trả tên, không nhãn; không lộ tên đăng nhập / email."""
    u = lo_config["unit_id"]
    await sql("UPDATE organization_unit SET name = :t WHERE id = :u", t=TEN_DON_VI_R14, u=u)
    await sql('UPDATE "user" SET full_name = :t WHERE id = :i', t=TEN_CAN_BO_R14, i=can_bo_cheo["id"])
    await sql('UPDATE "user" SET full_name = :t WHERE id = :i', t=TEN_ADMIN_R14, i=admin_user_in_db["id"])
    g = await cap(client, admin_user_in_db, can_bo_cheo["id"], u, verify=True)
    h = await dn(client, admin_user_in_db)
    r = await client.post(f"{CROSS}/grants/{g}/revoke", headers=h, json={"reason": "Thu hồi R14"})
    assert r.status_code == 200, r.text
    assert (r.json()["grantee_full_name"], r.json()["revoked_by_full_name"], r.json()["unit_name"]) == (
        TEN_CAN_BO_R14, TEN_ADMIN_R14, TEN_DON_VI_R14,
    ), r.text
    await sql("UPDATE organization_unit SET is_active = false WHERE id = :u", u=u)
    r = await client.get(f"{CROSS}/grants", headers=h, params={"grantee_user_id": can_bo_cheo["id"]})
    assert r.status_code == 200, r.text
    (x,) = [q for q in r.json() if q["id"] == g]
    assert (x["grantee_full_name"], x["granted_by_full_name"], x["revoked_by_full_name"], x["unit_name"]) == (
        TEN_CAN_BO_R14, TEN_ADMIN_R14, TEN_ADMIN_R14, TEN_DON_VI_R14,
    ), x
    assert can_bo_cheo["username"] not in r.text and can_bo_cheo["email"] not in r.text, r.text


async def test_r14_chua_khai_ho_ten_hoac_chua_thu_hoi_thi_null(client, admin_user_in_db, can_bo_cheo, lo_config, lo_routers):
    """Người được cấp chưa khai họ tên ⇒ ``grantee_full_name`` null (không thay bằng tên đăng nhập — giao diện hiện "Người dùng
    #id"); quyền chưa thu hồi ⇒ ``revoked_by_full_name`` null."""
    await sql('UPDATE "user" SET full_name = NULL WHERE id = :i', i=can_bo_cheo["id"])
    g = await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    h = await dn(client, admin_user_in_db)
    r = await client.get(f"{CROSS}/grants", headers=h, params={"grantee_user_id": can_bo_cheo["id"]})
    assert r.status_code == 200, r.text
    (x,) = [q for q in r.json() if q["id"] == g]
    assert (x["grantee_full_name"], x["revoked_by_full_name"]) == (None, None), x
    assert x["unit_name"] == await mot("SELECT name FROM organization_unit WHERE id = :u", u=lo_config["unit_id"]), x


async def test_r14_danh_sach_doc_ten_mot_lan_khong_n_cong_1(
    client, admin_user_in_db, can_bo_cheo, seed_other_unit, lo_config, lo_routers, monkeypatch
):
    """Không N+1: bảng họ tên đọc ĐÚNG MỘT lần cho cả danh sách (``read_user_full_names`` — một nguồn S3) dù có nhiều quyền."""
    from app.repositories import admission_review_repository as review_repo

    for _ in range(3):
        await cap(client, admin_user_in_db, can_bo_cheo["id"], lo_config["unit_id"], verify=True)
    goc = review_repo.read_user_full_names
    lan_goi = []

    async def _dem(db, ids):
        lan_goi.append(sorted({i for i in ids if i is not None}))
        return await goc(db, ids)

    monkeypatch.setattr(review_repo, "read_user_full_names", _dem)
    h = await dn(client, admin_user_in_db)
    r = await client.get(f"{CROSS}/grants", headers=h, params={"grantee_user_id": can_bo_cheo["id"]})
    assert r.status_code == 200 and len(r.json()) >= 3, r.text
    assert len(lan_goi) == 1, lan_goi
