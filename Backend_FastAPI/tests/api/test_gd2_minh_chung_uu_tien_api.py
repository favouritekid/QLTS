"""GĐ2-0 — quy tắc duyệt minh chứng ưu tiên (quyết định owner C1, 17-11, ``QUYET-DINH-OWNER-GD1B-2026-11-17.md`` nhóm C).

(a) người tải minh chứng KHÔNG tự duyệt / từ chối; (b) người duyệt = Quản lý trong đơn vị + Admin ("giống giấy tờ").
Mọi ca đi qua REQUEST THẬT trên CSDL thật (router → deps → dịch vụ → CSDL). Không dữ liệu thật. Mỗi ca kiểm một bất biến.

Đường đã rà (CLAUDE.md §6 "vá một nhánh còn bốn nhánh"):
  * ``PATCH /api/v2/admissions/{id}/priority-objects/{mã}/verify`` — (b) + (a);
  * ``PATCH …/reject`` — (b) + (a);
  * ``PUT /api/admissions/{id}`` (``priority_object_evidence`` trong thân) — lối vào thứ hai đặt "đã duyệt";
  * ``POST …/priority-evidence/{mã}/upload`` — ghi người tải, khoá hồ sơ trước;
  * cờ ``permissions.verify_priority_object`` — cùng vị từ với cổng route.
  Giấy thường (``transition_document``) không nhận dòng minh chứng (``category <> 'path'`` ⇒ 404 — sẵn có từ GĐ1b).
"""
from __future__ import annotations

import re
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import event, text

from app import models
from app.database import AsyncSessionLocal, engine
from tests.api.test_admission_doc_mutations_response_parity import (  # noqa: F401
    _create_profile,
    _login,
    parity_config,
)

pytestmark = pytest.mark.asyncio

V2 = "/api/v2/admissions"
V1 = "/api/admissions"
MA = "04"
PDF = b"%PDF-1.4\n%\xff\xff\xff\xff\n" + b"x" * 200


async def _sql(cau: str, **ts):
    async with AsyncSessionLocal() as s:
        async with s.begin():
            return await s.execute(text(cau), ts)


def _khong_cookie(client):
    """Máy chủ ưu tiên cookie ``access_token`` hơn tiêu đề ``Authorization``: cookie của lần đăng nhập SAU CÙNG sẽ đè
    vai của mọi request. Xoá cookie trước MỖI request ⇒ request đi đúng vai của tiêu đề."""
    client.cookies.clear()


async def _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, nhan, trang_thai="submitted"):
    """Hồ sơ đã ghi nhận diện ``MA`` ở trạng thái chờ xét + danh mục mã diện của năm."""
    _khong_cookie(client)
    prof = await _create_profile(client, admin_token_headers, officer_user_in_db, parity_config, nhan)
    pid = prof["id"]
    async with AsyncSessionLocal() as s:
        async with s.begin():
            co = (
                await s.execute(
                    text("SELECT count(*) FROM priority_object_config WHERE academic_year = 2026 AND sub_code = :m"),
                    {"m": MA},
                )
            ).scalar_one()
            if not co:
                s.add(
                    models.PriorityObjectConfig(
                        academic_year=2026, group_code="UT1", sub_code=MA, description="Diện thử GĐ2-0",
                        bonus_points=Decimal("1.00"), effective_from=date(2025, 1, 1), effective_to=None,
                    )
                )
            await s.execute(
                text(
                    "UPDATE admission_profile SET status = :st, priority_object_codes = CAST(:c AS jsonb) WHERE id = :p"
                ),
                {"st": trang_thai, "c": '["%s"]' % MA, "p": pid},
            )
    return pid


async def _phien_ban(pid: int) -> int:
    return (await _sql("SELECT version FROM admission_profile WHERE id = :p", p=pid)).scalar_one()


async def _minh_chung(pid: int):
    return (
        await _sql("SELECT priority_object_evidence FROM admission_profile WHERE id = :p", p=pid)
    ).scalar_one() or {}


async def _tai_len(client, headers, pid):
    _khong_cookie(client)
    return await client.post(
        f"{V2}/{pid}/priority-evidence/{MA}/upload", headers=headers,
        files={"file": ("ut.pdf", PDF, "application/pdf")},
    )


async def _duyet(client, headers, pid, **them):
    _khong_cookie(client)
    return await client.patch(
        f"{V2}/{pid}/priority-objects/{MA}/verify", headers=headers,
        json={"version": await _phien_ban(pid), "document_id": None, **them},
    )


async def _tu_choi(client, headers, pid, **them):
    _khong_cookie(client)
    return await client.patch(
        f"{V2}/{pid}/priority-objects/{MA}/reject", headers=headers,
        json={"version": await _phien_ban(pid), "reject_reason": "Minh chứng không rõ nét, cần nộp lại", **them},
    )


async def _ghi_nhan_giay(client, headers, pid):
    _khong_cookie(client)
    return await client.post(f"{V2}/{pid}/priority-evidence/{MA}/paper-submitted", headers=headers)


async def _dong_giay(pid):
    return (
        await _sql(
            "SELECT id, status, file_path, paper_submitted_by, paper_submitted_by_unknown, uploaded_by FROM profile_document "
            "WHERE profile_id = :p AND category = 'priority_evidence' AND priority_sub_code = :m",
            p=pid, m=MA,
        )
    ).one_or_none()


async def _vet_moi_nhat(pid):
    return (
        await _sql(
            # Cột CSDL tên ``metadata`` (thuộc tính ORM ``audit_metadata``).
            'SELECT action_type, actor_id, new_value, "metadata" FROM priority_audit_log WHERE profile_id = :p '
            "ORDER BY id DESC LIMIT 1",
            p=pid,
        )
    ).one()


CAM_KET = {"unknown_submitter_ack": True, "reason": "Đã đối chiếu bản gốc tại phòng tuyển sinh"}


@pytest.fixture
def don_tep():
    pids = []
    yield pids
    for pid in pids:
        shutil.rmtree(Path("uploads") / "admissions" / str(pid), ignore_errors=True)


@pytest.fixture
async def ba_vai(client, admin_token_headers, officer_user_in_db, manager_user_in_db):
    vai = {
        "admin": admin_token_headers,
        "can_bo": await _login(client, officer_user_in_db["username"], officer_user_in_db["password"]),
        "quan_ly": await _login(client, manager_user_in_db["username"], manager_user_in_db["password"]),
    }
    _khong_cookie(client)
    return vai


# --------------------------------------------------------------------------------------------------------------------
# (b) — ai được duyệt / từ chối
# --------------------------------------------------------------------------------------------------------------------
async def test_can_bo_phu_trach_khong_duyet_duoc_minh_chung_403(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "b_cb_duyet")
    don_tep.append(pid)
    r = await _duyet(client, ba_vai["can_bo"], pid)
    assert r.status_code == 403, r.text
    assert "Quản lý trong đơn vị" in r.json().get("detail", ""), r.text
    assert (await _minh_chung(pid)).get(MA) is None


async def test_can_bo_phu_trach_khong_tu_choi_duoc_minh_chung_403(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "b_cb_tc")
    don_tep.append(pid)
    r = await _tu_choi(client, ba_vai["can_bo"], pid)
    assert r.status_code == 403, r.text
    assert "Quản lý trong đơn vị" in r.json().get("detail", ""), r.text
    assert (await _minh_chung(pid)).get(MA) is None


async def test_quan_ly_don_vi_khac_nhan_404(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, manager_other_unit_user_in_db, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "b_ql_khac")
    don_tep.append(pid)
    h = await _login(client, manager_other_unit_user_in_db["username"], manager_other_unit_user_in_db["password"])
    r = await _duyet(client, h, pid)  # _duyet xoá cookie ⇒ đúng vai của tiêu đề
    assert r.status_code == 404, r.text


async def test_quan_ly_trong_don_vi_duyet_minh_chung_can_bo_tai(
    client: AsyncClient, admin_token_headers, officer_user_in_db, manager_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "b_ql_duyet")
    don_tep.append(pid)
    r = await _tai_len(client, ba_vai["can_bo"], pid)
    assert r.status_code == 200, r.text
    nguoi_tai = (
        await _sql(
            "SELECT uploaded_by, uploaded_by_unknown FROM profile_document WHERE profile_id = :p "
            "AND category = 'priority_evidence' AND priority_sub_code = :m",
            p=pid, m=MA,
        )
    ).one()
    assert tuple(nguoi_tai) == (officer_user_in_db["id"], False)
    r = await _duyet(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 200, r.text
    mc = (await _minh_chung(pid))[MA]
    assert mc["status"] == "verified" and mc["verified_by"] == manager_user_in_db["id"], mc
    assert mc["paper_only_verification"] is False


async def test_co_verify_priority_object_theo_dung_vai(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "b_co")
    don_tep.append(pid)
    co = {}
    for vai, h in ba_vai.items():
        _khong_cookie(client)
        r = await client.get(f"{V1}/{pid}", headers=h)
        assert r.status_code == 200, (vai, r.text)
        co[vai] = r.json()["permissions"]["verify_priority_object"]
    assert co == {"admin": True, "can_bo": False, "quan_ly": True}, co


# --------------------------------------------------------------------------------------------------------------------
# (a) — người tải không tự duyệt / từ chối
# --------------------------------------------------------------------------------------------------------------------
async def test_quan_ly_tu_tai_khong_tu_duyet_409_admin_duyet_duoc(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a_ql_tu")
    don_tep.append(pid)
    assert (await _tai_len(client, ba_vai["quan_ly"], pid)).status_code == 200
    r = await _duyet(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 409, r.text
    assert r.json().get("error_code") == "OWN_SUBMISSION", r.text
    assert (await _minh_chung(pid)).get(MA) is None
    r = await _duyet(client, ba_vai["admin"], pid)
    assert r.status_code == 200, r.text
    assert (await _minh_chung(pid))[MA]["status"] == "verified"


async def test_quan_ly_tu_tai_khong_tu_tu_choi_409(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a_ql_tc")
    don_tep.append(pid)
    assert (await _tai_len(client, ba_vai["quan_ly"], pid)).status_code == 200
    r = await _tu_choi(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 409, r.text
    assert r.json().get("error_code") == "OWN_SUBMISSION", r.text
    assert (await _minh_chung(pid)).get(MA) is None


async def test_admin_tu_tai_cung_khong_tu_duyet(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a_admin_tu")
    don_tep.append(pid)
    assert (await _tai_len(client, ba_vai["admin"], pid)).status_code == 200
    r = await _duyet(client, ba_vai["admin"], pid)
    assert r.status_code == 409, r.text
    assert r.json().get("error_code") == "OWN_SUBMISSION", r.text
    r = await _duyet(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 200, r.text


async def test_tai_lai_doi_nguoi_tai_luat_theo_nguoi_tai_moi(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    """Quản lý tải ⇒ không tự duyệt; cán bộ tải LẠI tệp ⇒ người tải mới là cán bộ ⇒ quản lý duyệt được."""
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a_tai_lai")
    don_tep.append(pid)
    assert (await _tai_len(client, ba_vai["quan_ly"], pid)).status_code == 200
    assert (await _duyet(client, ba_vai["quan_ly"], pid)).status_code == 409
    assert (await _tai_len(client, ba_vai["can_bo"], pid)).status_code == 200
    r = await _duyet(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 200, r.text


async def test_tep_khong_ro_nguoi_tai_bi_chan_den_khi_tai_lai(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    """Tệp có trước GĐ2-0 (``uploaded_by`` NULL) ⇒ KHÔNG cam kết thì không ai duyệt được (409); tải lại tệp là một cách
    gỡ."""
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a_khong_ro")
    don_tep.append(pid)
    assert (await _tai_len(client, ba_vai["can_bo"], pid)).status_code == 200
    await _sql(
        "UPDATE profile_document SET uploaded_by = NULL WHERE profile_id = :p AND category = 'priority_evidence'", p=pid
    )
    for vai in ("quan_ly", "admin"):
        r = await _duyet(client, ba_vai[vai], pid)
        assert r.status_code == 409, (vai, r.text)
        assert r.json().get("error_code") == "UNKNOWN_SUBMITTER", r.text
    assert (await _tai_len(client, ba_vai["can_bo"], pid)).status_code == 200
    assert (await _duyet(client, ba_vai["quan_ly"], pid)).status_code == 200


async def test_tep_khong_ro_nguoi_tai_co_cam_ket_va_ly_do_thi_quan_ly_duyet_duoc_va_luu_vet(
    client: AsyncClient, admin_token_headers, officer_user_in_db, manager_user_in_db, parity_config, ba_vai, don_tep
):
    """Câu 1 owner 19-11 (N1b A′): Quản lý trong đơn vị đi đường cam kết + lý do ⇒ duyệt được; vết ghi ai / lý do / mã."""
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a1_tep_ck")
    don_tep.append(pid)
    assert (await _tai_len(client, ba_vai["can_bo"], pid)).status_code == 200
    await _sql(
        "UPDATE profile_document SET uploaded_by = NULL WHERE profile_id = :p AND category = 'priority_evidence'", p=pid
    )
    r = await _duyet(client, ba_vai["quan_ly"], pid, unknown_submitter_ack=True, reason="   ")
    assert r.status_code == 409 and r.json().get("error_code") == "UNKNOWN_SUBMITTER", r.text
    r = await _duyet(client, ba_vai["quan_ly"], pid, unknown_submitter_ack=False, reason="Có lý do mà không cam kết")
    assert r.status_code == 409 and r.json().get("error_code") == "UNKNOWN_SUBMITTER", r.text
    r = await _duyet(client, ba_vai["quan_ly"], pid, **CAM_KET)
    assert r.status_code == 200, r.text
    hanh_dong, nguoi, moi, them = await _vet_moi_nhat(pid)
    assert (hanh_dong, nguoi, moi["sub_code"]) == ("ut_evidence_verified", manager_user_in_db["id"], MA)
    assert (them["unknown_submitter_ack"], them["ack_reason"], them["receiver_kind"]) == (
        True, CAM_KET["reason"], "upload",
    )


async def test_cam_ket_khong_vuot_qua_vai_nguoi_duyet(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    """Đường cam kết vẫn phải qua vị từ người duyệt (C1b): cán bộ có cam kết + lý do vẫn 403."""
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a1_cb_ck")
    don_tep.append(pid)
    r = await _duyet(client, ba_vai["can_bo"], pid, **CAM_KET)
    assert r.status_code == 403, r.text


async def test_chua_ghi_nhan_giay_khong_ro_nguoi_nhan_can_cam_ket(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    """Không tệp, chưa ghi nhận bản giấy (mọi lần duyệt giấy trước bản sửa) ⇒ không rõ người nhận ⇒ như câu 1."""
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a2_khong_dong")
    don_tep.append(pid)
    r = await _duyet(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 409 and r.json().get("error_code") == "UNKNOWN_SUBMITTER", r.text
    r = await _tu_choi(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 409 and r.json().get("error_code") == "UNKNOWN_SUBMITTER", r.text
    r = await _tu_choi(client, ba_vai["quan_ly"], pid, unknown_submitter_ack=True)
    assert r.status_code == 200, r.text
    assert (await _minh_chung(pid))[MA]["status"] == "rejected"
    them = (await _vet_moi_nhat(pid))[3]
    assert (them["unknown_submitter_ack"], them["receiver_kind"]) == (True, "none")


async def test_can_bo_ghi_nhan_giay_quan_ly_duyet_duoc(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a2_cb_giay")
    don_tep.append(pid)
    r = await _ghi_nhan_giay(client, ba_vai["can_bo"], pid)
    assert r.status_code == 200, r.text
    dong = await _dong_giay(pid)
    assert (dong.status, dong.file_path, dong.paper_submitted_by, dong.paper_submitted_by_unknown) == (
        "paper_submitted", None, officer_user_in_db["id"], False,
    )
    r = await _duyet(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 200, r.text
    muc = (await _minh_chung(pid))[MA]
    assert (muc["status"], muc["document_id"], muc["paper_only_verification"]) == ("verified", dong.id, True)


async def test_nguoi_nhan_giay_khong_tu_duyet_409(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a2_ql_duyet")
    don_tep.append(pid)
    assert (await _ghi_nhan_giay(client, ba_vai["quan_ly"], pid)).status_code == 200
    r = await _duyet(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 409 and r.json().get("error_code") == "OWN_SUBMISSION", r.text
    r = await _duyet(client, ba_vai["quan_ly"], pid, **CAM_KET)  # cam kết không mở đường cho người nhận đã biết
    assert r.status_code == 409 and r.json().get("error_code") == "OWN_SUBMISSION", r.text
    assert (await _minh_chung(pid)).get(MA) is None
    r = await _duyet(client, ba_vai["admin"], pid)
    assert r.status_code == 200, r.text


async def test_nguoi_nhan_giay_khong_tu_tu_choi_409(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a2_ql_tc")
    don_tep.append(pid)
    assert (await _ghi_nhan_giay(client, ba_vai["quan_ly"], pid)).status_code == 200
    r = await _tu_choi(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 409 and r.json().get("error_code") == "OWN_SUBMISSION", r.text
    assert (await _minh_chung(pid)).get(MA) is None


async def test_giay_khong_ro_nguoi_nhan_can_cam_ket(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    """Bản ghi giấy cũ mất người nhận ⇒ xử lý như câu 1."""
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a2_giay_khong_ro")
    don_tep.append(pid)
    assert (await _ghi_nhan_giay(client, ba_vai["can_bo"], pid)).status_code == 200
    await _sql(
        "UPDATE profile_document SET paper_submitted_by = NULL WHERE profile_id = :p AND category = 'priority_evidence'",
        p=pid,
    )
    r = await _duyet(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 409 and r.json().get("error_code") == "UNKNOWN_SUBMITTER", r.text
    r = await _duyet(client, ba_vai["quan_ly"], pid, **CAM_KET)
    assert r.status_code == 200, r.text
    assert (await _vet_moi_nhat(pid))[3]["receiver_kind"] == "paper"


async def test_ghi_nhan_giay_chi_mot_lan_va_khong_khi_da_co_tep(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    """Đổi người nhận không có đường qua ghi nhận lại (chỉ từ "chưa có dòng"); đã có tệp thì không ghi nhận giấy."""
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a2_mot_lan")
    don_tep.append(pid)
    assert (await _ghi_nhan_giay(client, ba_vai["can_bo"], pid)).status_code == 200
    r = await _ghi_nhan_giay(client, ba_vai["quan_ly"], pid)
    assert r.status_code == 400, r.text
    assert (await _dong_giay(pid)).paper_submitted_by == officer_user_in_db["id"]
    pid2 = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a2_co_tep")
    don_tep.append(pid2)
    assert (await _tai_len(client, ba_vai["can_bo"], pid2)).status_code == 200
    r = await _ghi_nhan_giay(client, ba_vai["quan_ly"], pid2)
    assert r.status_code == 400, r.text


async def test_dong_bang_chan_ghi_nhan_giay_503(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep, monkeypatch
):
    from app.config import settings

    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "a2_dong_bang")
    don_tep.append(pid)
    monkeypatch.setattr(settings, "ADMISSION_FROZEN", True)
    r = await _ghi_nhan_giay(client, ba_vai["can_bo"], pid)
    assert r.status_code == 503 and r.json()["code"] == "ADMISSION_FROZEN", r.text
    assert await _dong_giay(pid) is None
    monkeypatch.setattr(settings, "ADMISSION_FROZEN", False)
    assert (await _ghi_nhan_giay(client, ba_vai["can_bo"], pid)).status_code == 200


# --------------------------------------------------------------------------------------------------------------------
# Lối vào thứ hai: PUT hồ sơ thường
# --------------------------------------------------------------------------------------------------------------------
async def _put(client, headers, pid, minh_chung):
    _khong_cookie(client)
    return await client.put(
        f"{V1}/{pid}", headers=headers,
        json={"version": await _phien_ban(pid), "priority_object_evidence": minh_chung},
    )


async def test_put_ho_so_khong_dat_duoc_da_duyet(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(
        client, admin_token_headers, officer_user_in_db, parity_config, "put_dat", trang_thai="revision_requested"
    )
    don_tep.append(pid)
    r = await _put(client, ba_vai["can_bo"], pid, {MA: {"status": "verified", "verified_by": officer_user_in_db["id"]}})
    assert r.status_code == 400, r.text
    assert (await _minh_chung(pid)).get(MA) is None


async def test_put_ho_so_khong_doi_cho_dang_cho_thanh_da_duyet(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(
        client, admin_token_headers, officer_user_in_db, parity_config, "put_doi", trang_thai="revision_requested"
    )
    don_tep.append(pid)
    await _sql(
        "UPDATE admission_profile SET priority_object_evidence = CAST(:e AS jsonb) WHERE id = :p",
        e='{"%s": {"status": "pending"}}' % MA, p=pid,
    )
    r = await _put(client, ba_vai["can_bo"], pid, {MA: {"status": "verified", "verified_by": officer_user_in_db["id"]}})
    assert r.status_code == 400, r.text
    assert (await _minh_chung(pid))[MA]["status"] == "pending"


async def test_put_ho_so_khong_bo_duoc_muc_da_duyet(
    client: AsyncClient, admin_token_headers, officer_user_in_db, admin_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(
        client, admin_token_headers, officer_user_in_db, parity_config, "put_bo", trang_thai="revision_requested"
    )
    don_tep.append(pid)
    await _sql(
        "UPDATE admission_profile SET priority_object_evidence = CAST(:e AS jsonb) WHERE id = :p",
        e='{"%s": {"status": "verified", "verified_by": %d}}' % (MA, admin_user_in_db["id"]), p=pid,
    )
    r = await _put(client, ba_vai["can_bo"], pid, {MA: {"status": "pending"}})
    assert r.status_code == 400, r.text
    r = await _put(client, ba_vai["can_bo"], pid, {})
    assert r.status_code == 400, r.text
    assert (await _minh_chung(pid))[MA]["status"] == "verified"


async def test_put_ho_so_gui_lai_nguyen_muc_da_duyet_van_qua_va_giu_ban_luu(
    client: AsyncClient, admin_token_headers, officer_user_in_db, admin_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(
        client, admin_token_headers, officer_user_in_db, parity_config, "put_lai", trang_thai="revision_requested"
    )
    don_tep.append(pid)
    goc = {"status": "verified", "verified_by": admin_user_in_db["id"], "paper_only_verification": True}
    await _sql(
        "UPDATE admission_profile SET priority_object_evidence = CAST(:e AS jsonb) WHERE id = :p",
        e='{"%s": {"status": "verified", "verified_by": %d, "paper_only_verification": true}}'
        % (MA, admin_user_in_db["id"]),
        p=pid,
    )
    r = await _put(
        client, ba_vai["can_bo"], pid,
        {MA: {"status": "verified", "verified_by": admin_user_in_db["id"], "paper_only_verification": False}},
    )
    assert r.status_code == 200, r.text
    assert (await _minh_chung(pid))[MA] == goc


@pytest.mark.parametrize(
    "muc",
    [{"status": "pending", "paper_only_verification": True}, {"status": "pending", "document_id": 1}],
)
async def test_put_ho_so_khong_gan_dau_ban_giay_hay_dong_giay_cho_muc_chua_duyet(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep, muc
):
    """Câu 2 owner 19-11: đường PUT hồ sơ thường không gắn được cờ "duyệt theo bản giấy" / dòng giấy vào mục chưa duyệt."""
    pid = await _ho_so(
        client, admin_token_headers, officer_user_in_db, parity_config, "put_dau_giay", trang_thai="revision_requested"
    )
    don_tep.append(pid)
    r = await _put(client, ba_vai["can_bo"], pid, {MA: muc})
    assert r.status_code == 400, r.text
    assert (await _minh_chung(pid)).get(MA) is None


async def test_put_ho_so_van_ghi_duoc_muc_cho_duyet(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(
        client, admin_token_headers, officer_user_in_db, parity_config, "put_cho", trang_thai="revision_requested"
    )
    don_tep.append(pid)
    r = await _put(client, ba_vai["can_bo"], pid, {MA: {"status": "pending"}})
    assert r.status_code == 200, r.text
    assert (await _minh_chung(pid))[MA]["status"] == "pending"


# --------------------------------------------------------------------------------------------------------------------
# Thứ tự khoá: tải minh chứng khoá hồ sơ TRƯỚC câu ghi dòng giấy (người tải không đổi giữa lúc xét và lúc ghi)
# --------------------------------------------------------------------------------------------------------------------
class _BatCau:
    def __init__(self):
        self.cau = []

    def __enter__(self):
        event.listen(engine.sync_engine, "before_cursor_execute", self._ghi)
        return self

    def __exit__(self, *a):
        event.remove(engine.sync_engine, "before_cursor_execute", self._ghi)

    def _ghi(self, conn, cursor, statement, parameters, context, executemany):
        self.cau.append(" ".join(statement.split()))

    def vi_tri(self, mau):
        for i, c in enumerate(self.cau):
            if re.search(mau, c, re.I | re.S):
                return i
        return None


async def test_ghi_nhan_giay_khoa_ho_so_truoc_cau_ghi_giay(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "khoa_giay")
    don_tep.append(pid)
    _khong_cookie(client)
    with _BatCau() as b:
        r = await client.post(f"{V2}/{pid}/priority-evidence/{MA}/paper-submitted", headers=ba_vai["can_bo"])
    assert r.status_code == 200, r.text
    khoa = b.vi_tri(r"FROM admission_profile .*FOR UPDATE")
    ghi = b.vi_tri(r"^INSERT INTO profile_document")
    assert khoa is not None and ghi is not None and khoa < ghi, (khoa, ghi)


async def test_tai_minh_chung_khoa_ho_so_truoc_cau_ghi_giay(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "khoa_tai")
    don_tep.append(pid)
    with _BatCau() as b:
        r = await _tai_len(client, ba_vai["can_bo"], pid)
    assert r.status_code == 200, r.text
    khoa = b.vi_tri(r"FROM admission_profile .*FOR UPDATE")
    ghi = b.vi_tri(r"^(INSERT INTO|UPDATE) profile_document")
    assert khoa is not None and ghi is not None and khoa < ghi, (khoa, ghi)


# --------------------------------------------------------------------------------------------------------------------
# Nợ 11 (Codex N1-5) + nợ 58: 7 route ghi dựng + kiểm phản hồi TRƯỚC commit — hết "500 mà đã ghi". Khuôn N1
# (``test_gd2a_bang_chi_tieu_api.py::test_n1_phan_hoi_lech_schema_500_khong_ghi_gi``): ép bước dựng phản hồi
# (``admissions_v2._evidence_response`` — chỗ DUY NHẤT 7 route dựng phản hồi, SAU mọi câu ghi của dịch vụ) trả thân lệch
# ``AdmissionProfileResponse`` ⇒ người gọi 500 VÀ ảnh CSDL đọc từ PHIÊN RIÊNG không đổi. Cấu trúc (AST):
# ``tests/unit/test_gd2_minh_chung_uu_tien_luat.py::test_n11_*`` / ``test_n58_*``.
# --------------------------------------------------------------------------------------------------------------------
async def _n11_anh_csdl(pid: int) -> tuple:
    """Ảnh CSDL của hồ sơ ``pid`` (phiên riêng): cột hồ sơ mà 7 đường ghi chạm (5 minh chứng ưu tiên — nợ 11; ấn định KV tay +
    đổi thông tư — nợ 58), mọi dòng giấy của hồ sơ, số dòng vết, số dòng outbox thông báo (khoá ``priority:<id>:…`` của duyệt /
    từ chối minh chứng và của ``PRIORITY_KV_OVERRIDDEN``)."""
    cau = (
        "SELECT version, updated_at, priority_object_codes, priority_object_evidence, priority_resolution_snapshot, "
        "area_resolution_basis, applicable_circular, applicable_circular_source, applicable_circular_set_at, "
        "applicable_circular_set_by_id FROM admission_profile WHERE id = :p",
        "SELECT id, category, priority_sub_code, status, file_path, row_version, uploaded_by, paper_submitted_by, "
        "verified_by, rejected_by FROM profile_document WHERE profile_id = :p ORDER BY id",
        "SELECT count(*) FROM priority_audit_log WHERE profile_id = :p",
        "SELECT count(*) FROM notification_outbox WHERE idempotency_key LIKE :k",
    )
    anh = []
    for c in cau:
        ts = {"k": "priority:%d:%%" % pid} if ":k" in c else {"p": pid}
        anh.append(tuple(tuple(r) for r in (await _sql(c, **ts)).all()))
    return tuple(anh)


#: route → (vai bấm, cần tải tệp trước). Duyệt / từ chối: cán bộ tải, Quản lý trong đơn vị bấm (luật người tải C1a).
#: Nợ 58: ``kv`` (``override-priority-kv``) và ``thong_tu`` (``applicable-circular``) do Quản lý / Admin bấm — dùng Admin (mọi phạm vi).
_N11_ROUTE = {
    "verify": ("quan_ly", True),
    "reject": ("quan_ly", True),
    "upload": ("can_bo", False),
    "paper": ("can_bo", False),
    "untick": ("can_bo", True),
    "kv": ("admin", False),
    "thong_tu": ("admin", False),
}

#: Lý do 20–500 ký tự cho hai route nợ 58 (cùng ngưỡng ``priority_override_service``).
_N58_LY_DO = "Đã đối chiếu giấy xác nhận nơi thường trú của thí sinh tại phòng tuyển sinh"


async def _n58_thong_tu_khac(pid: int) -> str:
    """Một thông tư KHÁC thông tư hồ sơ đang mang (hồ sơ chưa nộp qua đường chuẩn có thể chưa có cột ⇒ ``None``) — dịch vụ từ chối
    đổi sang đúng giá trị đang có (400), nên ca phải chọn giá trị khác."""
    from app.constants.admission_circular import TT05_2021, TT76_2026

    cu = (await _sql("SELECT applicable_circular FROM admission_profile WHERE id = :p", p=pid)).scalar_one()
    return TT05_2021 if cu == TT76_2026 else TT76_2026


async def _n11_goi(c, route, h, pid):
    if route == "verify":
        return await c.patch(
            f"{V2}/{pid}/priority-objects/{MA}/verify", headers=h,
            json={"version": await _phien_ban(pid), "document_id": None},
        )
    if route == "reject":
        return await c.patch(
            f"{V2}/{pid}/priority-objects/{MA}/reject", headers=h,
            json={"version": await _phien_ban(pid), "reject_reason": "Minh chứng không rõ nét, cần nộp lại"},
        )
    if route == "upload":
        return await c.post(
            f"{V2}/{pid}/priority-evidence/{MA}/upload", headers=h, files={"file": ("ut.pdf", PDF, "application/pdf")}
        )
    if route == "paper":
        return await c.post(f"{V2}/{pid}/priority-evidence/{MA}/paper-submitted", headers=h)
    if route == "kv":
        return await c.post(
            f"{V2}/{pid}/override-priority-kv", headers=h,
            json={"version": await _phien_ban(pid), "kv_resolved": "KV1", "reason": _N58_LY_DO},
        )
    if route == "thong_tu":
        return await c.post(
            f"{V2}/{pid}/applicable-circular", headers=h,
            json={"version": await _phien_ban(pid), "circular": await _n58_thong_tu_khac(pid), "reason": _N58_LY_DO},
        )
    return await c.request(
        "DELETE", f"{V2}/{pid}/priority-evidence/{MA}", headers=h, json={"version": await _phien_ban(pid)}
    )


def _n11_dung_lech(monkeypatch, goi):
    """Thay bước dựng phản hồi bằng bản trả thân LỆCH ``AdmissionProfileResponse``; ``goi`` ghi hồ sơ đã tới bước dựng (một lỗi
    nổ sớm hơn cũng cho 500 + CSDL không đổi mà không chứng minh gì)."""
    from app.routers import admissions_v2

    async def _lech(db, profile_id, current_user):
        goi.append(profile_id)
        return {"id": "khong-phai-so"}

    monkeypatch.setattr(admissions_v2, "_evidence_response", _lech)


def _n11_tep(pid) -> list:
    thu_muc = Path("uploads") / "admissions" / str(pid)
    return sorted(p.name for p in thu_muc.iterdir()) if thu_muc.exists() else []


@pytest.mark.parametrize("route", list(_N11_ROUTE))
async def test_n11_phan_hoi_lech_500_khong_ghi_gi(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep, monkeypatch, route
):
    """Thân phản hồi lệch ⇒ 500 VÀ CSDL KHÔNG đổi: minh chứng không bị duyệt / từ chối, không dòng giấy mới, không bỏ diện,
    không vết, không outbox. Thiếu phép kiểm trước ``commit`` ⇒ cùng 500 nhưng dữ liệu ĐÃ ghi (cán bộ bấm lại) — mã 500 một mình
    không phân biệt hai bản, nên ca so ẢNH CSDL."""
    from tests.api.gd2b_lan_xet_tro_giup import client_500

    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, f"n11_{route}")
    don_tep.append(pid)
    vai, can_tep = _N11_ROUTE[route]
    if can_tep:
        assert (await _tai_len(client, ba_vai["can_bo"], pid)).status_code == 200
    truoc = await _n11_anh_csdl(pid)
    goi = []
    _n11_dung_lech(monkeypatch, goi)
    async with client_500() as c:
        r = await _n11_goi(c, route, ba_vai[vai], pid)
    assert r.status_code == 500, r.text
    assert goi == [pid], goi
    assert await _n11_anh_csdl(pid) == truoc


async def test_n11_tai_tep_dung_phan_hoi_hong_thi_don_tep_tam(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep, monkeypatch
):
    """Tải tệp: dựng phản hồi hỏng TRƯỚC commit ⇒ ``finalize(False)`` dọn tệp tạm, tệp đích không được chốt — thư mục hồ sơ
    KHÔNG còn tệp nào (không ``.staging.*`` mồ côi, không ``priority_*`` của một lần tải đã lùi)."""
    from tests.api.gd2b_lan_xet_tro_giup import client_500

    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "n11_tai_don")
    don_tep.append(pid)
    goi = []
    _n11_dung_lech(monkeypatch, goi)
    async with client_500() as c:
        r = await _n11_goi(c, "upload", ba_vai["can_bo"], pid)
    assert r.status_code == 500 and goi == [pid], (r.status_code, goi)
    assert _n11_tep(pid) == []


async def test_n11_bo_tick_dung_phan_hoi_hong_thi_khong_xoa_tep(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep, monkeypatch
):
    """Bỏ diện: dựng phản hồi hỏng TRƯỚC commit ⇒ callback tệp nhận ĐÚNG ``False`` (một lần, không ``True``) ⇒ tệp minh chứng mà
    dòng giấy (đã lùi) còn trỏ tới VẪN còn trên đĩa."""
    from tests.api.gd2b_lan_xet_tro_giup import client_500
    from app.services import priority_override_service as pos

    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "n11_bo_giu")
    don_tep.append(pid)
    assert (await _tai_len(client, ba_vai["can_bo"], pid)).status_code == 200
    tep = (await _dong_giay(pid)).file_path
    assert tep and Path(tep).is_file(), tep
    goc = pos.untick_priority_evidence
    nhan = []

    async def _boc(*a, **k):
        ho_so, fin = await goc(*a, **k)

        async def _fin(committed):
            nhan.append(committed)
            await fin(committed)

        return ho_so, _fin

    monkeypatch.setattr(pos, "untick_priority_evidence", _boc)
    goi = []
    _n11_dung_lech(monkeypatch, goi)
    async with client_500() as c:
        r = await _n11_goi(c, "untick", ba_vai["can_bo"], pid)
    assert r.status_code == 500 and goi == [pid], (r.status_code, goi)
    assert nhan == [False], nhan
    assert Path(tep).is_file(), tep


async def test_n11_tai_tep_thanh_cong_van_chot_tep(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    """Đường thành công không đổi: tải tệp ⇒ 200, tệp đích (đường dẫn trong dòng giấy) có trên đĩa, không còn tệp tạm."""
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "n11_tai_chot")
    don_tep.append(pid)
    r = await _tai_len(client, ba_vai["can_bo"], pid)
    assert r.status_code == 200, r.text
    tep = (await _dong_giay(pid)).file_path
    assert _n11_tep(pid) == [Path(tep).name], (_n11_tep(pid), tep)


async def test_n11_bo_tick_thanh_cong_van_xoa_tep(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai, don_tep
):
    """Đường thành công không đổi: bỏ diện ⇒ 200, dòng giấy bị xoá VÀ tệp minh chứng bị xoá khỏi đĩa SAU commit."""
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "n11_bo_xoa")
    don_tep.append(pid)
    assert (await _tai_len(client, ba_vai["can_bo"], pid)).status_code == 200
    tep = (await _dong_giay(pid)).file_path
    assert tep and Path(tep).is_file(), tep
    _khong_cookie(client)
    r = await _n11_goi(client, "untick", ba_vai["can_bo"], pid)
    assert r.status_code == 200, r.text
    assert await _dong_giay(pid) is None and not Path(tep).exists(), tep


# --------------------------------------------------------------------------------------------------------------------
# Nợ 58: ấn định KV tay + đổi thông tư áp dụng — cùng khuôn nợ 11 (``kv`` / ``thong_tu`` trong ``_N11_ROUTE``: ca 500 ở
# ``test_n11_phan_hoi_lech_500_khong_ghi_gi``). Hai ca dưới đo ĐƯỜNG THÀNH CÔNG: phản hồi dựng TRƯỚC commit phải KHỚP đúng thứ
# đã ghi (gỡ nợ Codex N11-K3 — AST một mình không thấy một bản "hợp lệ nhưng cũ" thay vào chỗ đối tượng đã kiểm).
# --------------------------------------------------------------------------------------------------------------------
def _n58_gio(chuoi: str):
    """Chuỗi ISO của phản hồi → ``datetime`` có múi giờ, để so với cột ``timestamptz``."""
    from datetime import datetime

    return datetime.fromisoformat(chuoi)


async def test_n58_kv_thanh_cong_phan_hoi_khop_csdl(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai
):
    """``override-priority-kv`` thành công ⇒ 200 và phản hồi KHỚP CSDL: version (+1), ``updated_at``, KV, cơ sở xác định khu vực —
    và mang CẢ dòng nhật ký vừa ghi (cùng giao dịch, CHƯA commit lúc dựng phản hồi ⇒ chứng minh dựng trước commit thấy hàng đã
    ``flush``)."""
    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "n58_kv_ok")
    truoc = await _phien_ban(pid)
    _khong_cookie(client)
    r = await _n11_goi(client, "kv", ba_vai["admin"], pid)
    assert r.status_code == 200, r.text
    body = r.json()
    cot = (
        await _sql(
            "SELECT version, updated_at, area_resolution_basis, priority_resolution_snapshot "
            "FROM admission_profile WHERE id = :p",
            p=pid,
        )
    ).one()
    assert (cot.version, cot.area_resolution_basis) == (truoc + 1, "manual_override"), tuple(cot)
    assert (body["version"], body["area_resolution_basis"]) == (cot.version, cot.area_resolution_basis)
    assert _n58_gio(body["updated_at"]) == cot.updated_at
    assert body["priority_resolution_snapshot"]["kv_resolved"] == cot.priority_resolution_snapshot["kv_resolved"] == "KV1"
    assert body["priority_audit_log"][0]["action_type"] == "kv_manual_override", body["priority_audit_log"]


async def test_n58_thong_tu_thanh_cong_phan_hoi_khop_csdl(
    client: AsyncClient, admin_token_headers, officer_user_in_db, parity_config, ba_vai
):
    """``applicable-circular`` thành công ⇒ 200 và phản hồi KHỚP CSDL: version (+1), ``updated_at``, thông tư + nguồn ``manual`` +
    lúc / người đặt — và mang CẢ dòng nhật ký ``circular_changed`` vừa ghi (cùng giao dịch, chưa commit lúc dựng)."""
    from app.constants.admission_circular import CIRCULAR_SOURCE_MANUAL

    pid = await _ho_so(client, admin_token_headers, officer_user_in_db, parity_config, "n58_tt_ok")
    truoc = await _phien_ban(pid)
    moi = await _n58_thong_tu_khac(pid)
    _khong_cookie(client)
    r = await _n11_goi(client, "thong_tu", ba_vai["admin"], pid)
    assert r.status_code == 200, r.text
    body = r.json()
    cot = (
        await _sql(
            "SELECT version, updated_at, applicable_circular, applicable_circular_source, applicable_circular_set_at, "
            "applicable_circular_set_by_id FROM admission_profile WHERE id = :p",
            p=pid,
        )
    ).one()
    assert (cot.version, cot.applicable_circular, cot.applicable_circular_source) == (truoc + 1, moi, CIRCULAR_SOURCE_MANUAL), tuple(cot)
    assert (
        body["version"], body["applicable_circular"], body["applicable_circular_source"], body["applicable_circular_set_by_id"]
    ) == (cot.version, cot.applicable_circular, cot.applicable_circular_source, cot.applicable_circular_set_by_id)
    assert _n58_gio(body["updated_at"]) == cot.updated_at
    assert _n58_gio(body["applicable_circular_set_at"]) == cot.applicable_circular_set_at
    assert body["priority_audit_log"][0]["action_type"] == "circular_changed", body["priority_audit_log"]
