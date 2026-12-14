# tests/security/test_az_phan_quyen.py
"""Phân quyền theo phạm vi — test ÂM TÍNH cho bốn luồng.

Mỗi ca khoá ĐÚNG MỘT bất biến. Ca ``doi_chung_*`` là đối chứng dương: chúng
phải XANH cả trước lẫn sau bản vá, để chứng minh dữ liệu dựng đúng và các ca
âm không xanh vì endpoint hỏng.

Điều kiện tiên quyết lặp lại ở mọi ca âm: ``status < 500``. Đó không phải bất
biến thứ hai mà là chốt chống "xanh giả": một 500 không trả dữ liệu nên sẽ làm
bất biến "không lộ" xanh vì lý do sai.

(1) POST /api/collaborators kèm ``user_id``: create_collaborator ĐỔI User.role
    của người được gắn thành 'collaborator', mà Casbin lấy subject =
    role:{User.role} ⇒ gắn tài khoản nhân sự là tước quyền của họ. Chỉ được gắn
    tài khoản không phải nhân sự, và (trừ admin) chỉ trong đơn vị người gọi
    (chủ sở hữu: deps.validate_collaborator_create).
(2) drill-down khi phạm vi manager có 0 officer active: effective_officer_ids
    RỖNG phải ra 0 hàng, không được hiểu là "không lọc"
    (chủ sở hữu: drilldown_service._officer_scope_condition).
(3) GET /api/pipeline/board và GET /api/leads: phạm vi đơn vị chỉ lấy từ
    lead_filter (không fallback về ``unit_id`` client gửi); manager chưa gán
    đơn vị bị từ chối (chủ sở hữu: deps.get_lead_list_filter).
(4) GET /api/collaborators(+/claims): manager chưa gán đơn vị bị từ chối
    (chủ sở hữu: deps.manager_unit_scope_or_deny).
(5) F154 — cấp vai khi quản lý tài khoản (chủ sở hữu: constants.role_outranks qua deps).
(6) Gói B — B1 + R59: phạm vi danh sách tài khoản ở GET /api/admin/users, /list, /export, /export/csv
    (chủ sở hữu: deps.resolve_user_directory_scope).
(7) Gói B — B4: manager chưa gán đơn vị ⇒ 403 ở hoa hồng / KPI configs / targets / plans; /plans không rơi về
    ``unit_id`` client gửi (chủ sở hữu: deps.manager_unit_scope_or_deny).
(8) Gói B — mục 12: vai không được tạo CTV nhận CÙNG một 403 bất kể ``user_id``
    (chủ sở hữu: deps.validate_collaborator_create).
(9) Gói B lượt 2 — B2: người quản lý CTV là cán bộ đang hoạt động, cùng đơn vị CTV, ở cả tạo lẫn sửa; khoá rồi đọc lại
    bằng cùng vị từ; đổi người quản lý không kéo lead sang đơn vị khác
    (chủ sở hữu: collaborator_service.collaborator_manager_rejection).
(10) Gói B lượt 2 — nợ 59: xoá tài khoản (lẻ / hàng loạt) gỡ dòng casbin_rule ``user:<id>`` TRONG giao dịch — lùi thì còn
    vai, commit thì hết dòng (chủ sở hữu: UserRepository.delete_subject_rules, gọi từ user_service).
(11) Gói B lượt 2 — R60: Quản lý tạo tài khoản phải gắn đơn vị trong số đơn vị mình quản lý (chủ sở hữu:
    deps.resolve_new_user_unit).
(12) Gói B lượt 2 — R61: ``/api/admin/users/statistics`` đếm theo CÙNG phạm vi danh sách (chủ sở hữu:
    deps.resolve_user_directory_scope).
(13) Gói B lượt 2 — Codex lượt 1 K1: công cụ quản trị toàn trường dưới ``/api/admin/users/*`` chỉ Quản trị (deps.require_admin).
(14) Gói B lượt 3 — R65: PUT đổi đơn vị — người không phải Quản trị chỉ sang đơn vị mình quản lý, không bỏ trống (chủ sở hữu:
    deps.resolve_user_unit_change, CÙNG tập deps.user_admin_unit_choices với R60).
(15) Gói B lượt 3 — R66: gán lead theo người quản lý CTV kiểm lại vị từ B2; không đạt ⇒ lead ở đơn vị CTV, chưa gán (chủ sở
    hữu: collaborator_service.collaborator_manager_rejection). Lượt 4–5 — R69 / R72: lead không gán thẳng được (người quản lý
    trượt vị từ, hoặc CTV độc lập) ⇒ tác vụ chia tự động sau commit (chủ sở hữu: collaborator_service.submit_lead_claim).
(16) Gói B lượt 3 — R67: ``GET /api/users/me/assignable-units`` trả ĐÚNG tập của cổng máy chủ, không kèm đơn vị con.
(17) Gói B lượt 4 — R70: quyền theo ``managed_by`` (xem CTV, dùng CTV làm người giới thiệu, thấy thông báo nguồn CTV) áp CÙNG
    vị từ B2; bản SQL lọc danh sách bị khoá bằng bản Python (chủ sở hữu: collaborator_service.collaborator_managed_by /
    collaborator_managed_by_sql).
(18) Gói B lượt 5 — R74: Kế toán xem chi tiết CTV toàn trường (khớp danh sách — Q-B3), không sửa / tạm ngưng được (chủ sở
    hữu: deps.get_collaborator_for_read).
(19) Gói B lượt 6 — K1 Codex rà lại lần 2: đường chốt gán / gắn theo người quản lý CTV (tạo lead giới thiệu gán thẳng; Cán bộ
    tạo / sửa lead gắn CTV — R70) khoá dòng người ``FOR SHARE`` rồi ĐỌC LẠI vị từ B2 dưới khoá, giữ tới commit (chủ sở hữu:
    collaborator_service.lock_qualified_collaborator_manager).
(20) Vá gấp 10-12-2026 — F8: claim CTV (danh sách / chi tiết / duyệt) chỉ Quản trị (mọi đơn vị) và Quản lý (đơn vị mình), vai
    khác 404 (chủ sở hữu: deps.get_lead_claim_list_unit_scope + deps.get_lead_claim_for_review, tập
    deps.LEAD_CLAIM_VIEWER_ROLES). F3 §6: người nhận "nhân sự đơn vị" không gồm CTV (chủ sở hữu:
    notification_resolvers.UnitStaffResolver, tập constants.UNIT_STAFF_ROLES).
(21) Gói "Cán bộ và CTV" H1 (10-12-2026): người nhận tin ``ctv_proposed`` = ĐÚNG người duyệt được CTV qua request duyệt THẬT,
    trừ hai bất đối xứng có chủ ý (bị buộc đổi mật khẩu / thiếu MFA bắt buộc: vẫn nhận, duyệt ra 403); bản SQL khoá bằng bản
    Python (chủ sở hữu: collaborator_service.collaborator_approver_ids / can_approve_collaborator).
"""
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, insert, select, text, update

from app import models
from app.database import AsyncSessionLocal
from app.main import fastapi_app as app
from app.core.deps import ROLE_NOT_ASSIGNABLE_DETAIL
from app.models.pipeline import OutcomeTypeEnum
from app.security import get_password_hash
from tests.fixtures.constants import AuthURLs, TestOrgData

try:
    from casbin_async_sqlalchemy_adapter.adapter import CasbinRule
except ImportError:  # pragma: no cover
    CasbinRule = None

pytestmark = [pytest.mark.security]

UNIT_A = TestOrgData.UNIT_1["id"]  # đơn vị của manager (seed_lead_dependencies)
UNIT_B = TestOrgData.UNIT_2["id"]  # đơn vị khác (seed_other_unit)
MAT_KHAU = "AzP@ssw0rd!2026"
#: Gói B lượt 4 — R68: câu 404 owner duyệt 30-11 cho đơn vị ngoài phạm vi ở R60 / R65 — viết TAY (không import hằng) để khoá
#: đúng từng chữ.
CAU_404_DON_VI_NGOAI_PHAM_VI = "Không tìm thấy đơn vị này trong phạm vi bạn quản lý."
#: Gói B lượt 5 — R73: câu 404 owner duyệt 30-11 cho đường Quản trị (tạo / sửa tài khoản, đơn vị không tồn tại) — viết TAY.
CAU_404_DON_VI_KHONG_TON_TAI = "Không tìm thấy đơn vị này."
#: Id đơn vị KHÔNG tồn tại (không seed nào ghi) — để so câu 404 với đơn vị ngoài phạm vi CÓ tồn tại (UNIT_B).
DON_VI_KHONG_TON_TAI = 987651


# =============================================================================
# HELPER
# =============================================================================

async def _tao_user(username: str, role: str, unit_id=None) -> dict:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            user = models.User(
                username=username,
                email=f"{username}@az.test",
                password_hash=get_password_hash(MAT_KHAU),
                role=role,
                status="active",
                full_name=f"AZ {username}",
                unit_id=unit_id,
            )
            session.add(user)
            await session.flush()
            uid = user.id
            if CasbinRule is not None:
                await session.execute(
                    insert(CasbinRule).values(ptype="g", v0=f"user:{uid}", v1=f"role:{role}")
                )
    if getattr(app.state, "enforcer", None):
        await app.state.enforcer.load_policy()
    return {"id": uid, "username": username, "password": MAT_KHAU}


async def _cookie(client: AsyncClient, user: dict) -> dict:
    client.cookies.clear()
    res = await client.post(
        AuthURLs.LOGIN, data={"username": user["username"], "password": user["password"]}
    )
    assert res.status_code == 200, f"login {user['username']}: {res.status_code} {res.text}"
    token = res.cookies.get("access_token")
    assert token, "thiếu cookie access_token"
    client.cookies.clear()
    return {"Cookie": f"access_token={token}"}


async def _goi(client: AsyncClient, method: str, url: str, headers: dict, **kw):
    # Xoá jar trước MỖI lượt gọi: app ưu tiên cookie, jar còn cookie của người
    # đăng nhập sau cùng sẽ âm thầm đổi danh tính của request.
    client.cookies.clear()
    return await client.request(method, url, headers=headers, **kw)


async def _role_cua(user_id: int) -> str:
    async with AsyncSessionLocal() as session:
        return (await session.execute(
            select(models.User.role).where(models.User.id == user_id)
        )).scalar_one()


async def _tao_lead(full_name: str, phone: str, unit_id: int, officer_id=None,
                    stage_id="STAGE_A", status_id=None) -> int:
    from tests._lead_status_test_ids import INITIAL_LEAD_STATUS_ID
    async with AsyncSessionLocal() as session:
        async with session.begin():
            lead = models.Lead(
                full_name=full_name,
                phone=phone,
                source="website",
                status="new",
                unit_id=unit_id,
                assigned_officer_id=officer_id,
                pipeline_stage_id=stage_id,
                consultation_status_id=status_id or INITIAL_LEAD_STATUS_ID,
            )
            session.add(lead)
            await session.flush()
            return lead.id


def _ids_board(body) -> set:
    if not isinstance(body, dict):
        return set()
    return {l["id"] for st in body.get("stages", []) for l in (st.get("leads") or [])}


def _ids(body, key: str, field: str = "id") -> set:
    if not isinstance(body, dict):
        return set()
    return {row[field] for row in (body.get(key) or [])}


def _json(res):
    try:
        return res.json()
    except Exception:  # noqa: BLE001
        return None


# =============================================================================
# (1) LIÊN KẾT user_id KHI TẠO CTV
# =============================================================================

@pytest_asyncio.fixture
async def az1(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    officer = await _tao_user("az1_officer", "officer", UNIT_A)
    return {"officer": officer, "headers": await _cookie(client, officer)}


@pytest.mark.asyncio
class TestAZ1LienKetUserKhiTaoCTV:

    async def test_officer_khong_doi_duoc_role_admin(self, client, az1):
        admin = await _tao_user("az1_admin", "admin", None)
        res = await _goi(client, "POST", "/api/collaborators", az1["headers"], json={
            "full_name": "CTV gan admin", "phone": "0912000101", "user_id": admin["id"],
        })
        assert res.status_code < 500, res.text
        assert await _role_cua(admin["id"]) == "admin"

    async def test_officer_khong_doi_duoc_role_manager_don_vi_khac(self, client, az1):
        mgr = await _tao_user("az1_mgr_b", "manager", UNIT_B)
        res = await _goi(client, "POST", "/api/collaborators", az1["headers"], json={
            "full_name": "CTV gan manager", "phone": "0912000102", "user_id": mgr["id"],
        })
        assert res.status_code < 500, res.text
        assert await _role_cua(mgr["id"]) == "manager"

    async def test_officer_khong_doi_duoc_role_user_don_vi_khac(self, client, az1):
        u = await _tao_user("az1_user_b", "user", UNIT_B)
        res = await _goi(client, "POST", "/api/collaborators", az1["headers"], json={
            "full_name": "CTV gan user B", "phone": "0912000103", "user_id": u["id"],
        })
        assert res.status_code < 500, res.text
        assert await _role_cua(u["id"]) == "user"

    async def test_officer_khong_doi_duoc_role_officer_cung_don_vi(self, client, az1):
        peer = await _tao_user("az1_officer_peer", "officer", UNIT_A)
        res = await _goi(client, "POST", "/api/collaborators", az1["headers"], json={
            "full_name": "CTV gan dong nghiep", "phone": "0912000104", "user_id": peer["id"],
        })
        assert res.status_code < 500, res.text
        assert await _role_cua(peer["id"]) == "officer"

    async def test_manager_khong_tao_duoc_ctv_o_don_vi_khac(self, client, az1):
        mgr = await _tao_user("az1_mgr_a", "manager", UNIT_A)
        h = await _cookie(client, mgr)
        res = await _goi(client, "POST", "/api/collaborators", h, json={
            "full_name": "CTV don vi khac", "phone": "0912000106", "unit_id": UNIT_B,
        })
        assert res.status_code < 500, res.text
        async with AsyncSessionLocal() as session:
            n = (await session.execute(
                select(models.Collaborator.id).where(
                    models.Collaborator.phone == "0912000106",
                    models.Collaborator.unit_id == UNIT_B,
                )
            )).all()
        assert n == []

    async def test_officer_khong_doi_duoc_role_accountant_cung_don_vi(self, client, az1):
        acc = await _tao_user("az1_accountant_a", "accountant", UNIT_A)
        res = await _goi(client, "POST", "/api/collaborators", az1["headers"], json={
            "full_name": "CTV gan ke toan", "phone": "0912000107", "user_id": acc["id"],
        })
        assert res.status_code < 500, res.text
        assert await _role_cua(acc["id"]) == "accountant"

    async def test_admin_khong_doi_duoc_role_officer(self, client, az1):
        # Vế "chỉ gắn tài khoản không phải nhân sự" áp cho MỌI vai, kể cả admin.
        admin = await _tao_user("az1_admin_goi", "admin", None)
        off = await _tao_user("az1_officer_bi_gan", "officer", UNIT_A)
        h = await _cookie(client, admin)
        res = await _goi(client, "POST", "/api/collaborators", h, json={
            "full_name": "CTV admin gan officer", "phone": "0912000108",
            "unit_id": UNIT_A, "user_id": off["id"],
        })
        assert res.status_code < 500, res.text
        assert await _role_cua(off["id"]) == "officer"

    async def test_manager_khong_doi_duoc_role_user_don_vi_khac(self, client, az1):
        # unit_id của CTV là đơn vị CỦA manager: chỉ vế "user được gắn phải cùng
        # đơn vị người gọi" chặn ca này.
        mgr = await _tao_user("az1_mgr_gan_user_b", "manager", UNIT_A)
        u = await _tao_user("az1_user_b_cho_mgr", "user", UNIT_B)
        h = await _cookie(client, mgr)
        res = await _goi(client, "POST", "/api/collaborators", h, json={
            "full_name": "CTV manager gan user B", "phone": "0912000109",
            "unit_id": UNIT_A, "user_id": u["id"],
        })
        assert res.status_code < 500, res.text
        assert await _role_cua(u["id"]) == "user"

    async def test_doi_chung_officer_lien_ket_user_cung_don_vi_van_duoc(self, client, az1):
        u = await _tao_user("az1_user_a", "user", UNIT_A)
        res = await _goi(client, "POST", "/api/collaborators", az1["headers"], json={
            "full_name": "CTV hop le", "phone": "0912000105", "user_id": u["id"],
        })
        assert res.status_code == 201, res.text


# =============================================================================
# (2) DRILL-DOWN KHI PHẠM VI CÓ 0 OFFICER ACTIVE
# =============================================================================

@pytest_asyncio.fixture
async def az2(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    # Đơn vị A: CHỈ có manager, KHÔNG officer active nào ⇒ effective_officer_ids = [].
    mgr = await _tao_user("az2_mgr_a", "manager", UNIT_A)
    officer_b = await _tao_user("az2_officer_b", "officer", UNIT_B)
    lead_b = await _tao_lead("AZ2 Lead B", "0912000201", UNIT_B, officer_b["id"])
    async with AsyncSessionLocal() as session:
        async with session.begin():
            session.add(models.Consultation(
                lead_id=lead_b, officer_id=officer_b["id"], method="phone",
                consultation_status_id="sts02",
            ))
            session.add(models.LeadStatusHistory(
                lead_id=lead_b, changed_by_user_id=officer_b["id"],
                old_status="new", new_status="contacted",
                old_pipeline_stage_id="STAGE_A", new_pipeline_stage_id="stg02",
                new_consultation_status_id="sts02",
            ))
            # Dữ liệu cho nhánh enrollments_monthly của get_transitions_drilldown.
            session.add(models.ConsultationStatus(
                id="az_pos_final", name="AZ nhap hoc", color_code="#00AA00",
                stage_id="stg06", is_final=True, counts_for_funnel=True,
                outcome_type=OutcomeTypeEnum.positive,
            ))
    lead_b2 = await _tao_lead("AZ2 Lead B2", "0912000202", UNIT_B, officer_b["id"],
                              stage_id="stg06", status_id="az_pos_final")
    async with AsyncSessionLocal() as session:
        async with session.begin():
            session.add(models.LeadStatusHistory(
                lead_id=lead_b2, changed_by_user_id=officer_b["id"],
                old_status="contacted", new_status="enrolled",
                old_pipeline_stage_id="stg05", new_pipeline_stage_id="stg06",
                new_consultation_status_id="az_pos_final",
            ))
    return {
        "mgr": mgr, "officer_b": officer_b, "lead_b": lead_b, "lead_b2": lead_b2,
        "mgr_headers": await _cookie(client, mgr),
    }


@pytest.mark.asyncio
class TestAZ2DrilldownPhamViRong:

    async def test_consultations_manager_0_officer_khong_thay_don_vi_khac(self, client, az2):
        res = await _goi(client, "GET", "/api/officer/drilldowns/consultations", az2["mgr_headers"],
                         params={"scope": "unit", "metric_key": "consultations_today"})
        assert res.status_code < 500, res.text
        assert az2["lead_b"] not in _ids(_json(res), "rows", "lead_id")

    async def test_transitions_manager_0_officer_khong_thay_don_vi_khac(self, client, az2):
        res = await _goi(client, "GET", "/api/officer/drilldowns/transitions", az2["mgr_headers"],
                         params={"scope": "unit", "metric_key": "bottleneck"})
        assert res.status_code < 500, res.text
        assert az2["lead_b"] not in _ids(_json(res), "rows", "lead_id")

    async def test_enrollments_manager_0_officer_khong_thay_don_vi_khac(self, client, az2):
        res = await _goi(client, "GET", "/api/officer/drilldowns/transitions", az2["mgr_headers"],
                         params={"scope": "unit", "metric_key": "enrollments_monthly"})
        assert res.status_code < 500, res.text
        assert az2["lead_b2"] not in _ids(_json(res), "rows", "lead_id")

    async def test_cohorts_manager_0_officer_khong_thay_don_vi_khac(self, client, az2):
        res = await _goi(client, "GET", "/api/officer/drilldowns/cohorts", az2["mgr_headers"],
                         params={"scope": "unit", "metric_key": "new_lead_conversion"})
        assert res.status_code < 500, res.text
        assert az2["lead_b"] not in _ids(_json(res), "rows", "lead_id")

    async def test_officer_scope_organization_khong_thay_don_vi_khac(self, client, az2):
        # FE chuyển NGUYÊN query sang drill-down: officer xin scope=organization +
        # scope_unit_id lạ. get_officer_dashboard_scope chặn officer khác
        # 'personal' — ca này XANH cả trước bản vá, giữ lại để canh nó ở yên đó.
        off_a = await _tao_user("az2_officer_a_khac", "officer", UNIT_A)
        h = await _cookie(client, off_a)
        res = await _goi(client, "GET", "/api/officer/drilldowns/consultations", h,
                         params={"scope": "organization", "scope_unit_id": UNIT_B,
                                 "metric_key": "consultations_today"})
        assert res.status_code < 500, res.text
        assert az2["lead_b"] not in _ids(_json(res), "rows", "lead_id")

    async def test_doi_chung_admin_to_chuc_thay_tu_van_don_vi_khac(self, client, az2):
        admin = await _tao_user("az2_admin", "admin", None)
        h = await _cookie(client, admin)
        res = await _goi(client, "GET", "/api/officer/drilldowns/consultations", h,
                         params={"scope": "organization", "metric_key": "consultations_today"})
        assert az2["lead_b"] in _ids(_json(res), "rows", "lead_id"), res.text


# =============================================================================
# (3) PIPELINE BOARD
# =============================================================================

@pytest_asyncio.fixture
async def az3(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    # Đơn vị A KHÔNG có officer: tránh nhánh "đúng 1 officer" của get_lead_list_filter
    # tự thêm bộ lọc officer và che mất lỗi phạm vi đơn vị.
    mgr = await _tao_user("az3_mgr_a", "manager", UNIT_A)
    lead_a = await _tao_lead("AZ3 Lead A", "0912000301", UNIT_A)
    lead_b = await _tao_lead("AZ3 Lead B", "0912000302", UNIT_B)
    return {"mgr": mgr, "lead_a": lead_a, "lead_b": lead_b,
            "mgr_headers": await _cookie(client, mgr)}


@pytest.mark.asyncio
class TestAZ3PipelineBoard:

    async def test_board_manager_scope_va_unit_id_don_vi_khac_khong_lo(self, client, az3):
        res = await _goi(client, "GET", "/api/pipeline/board", az3["mgr_headers"],
                         params={"scope": "unit", "unit_id": UNIT_B})
        assert res.status_code < 500, res.text
        assert az3["lead_b"] not in _ids_board(_json(res))

    async def test_board_manager_scope_khong_unit_id_khong_lo(self, client, az3):
        res = await _goi(client, "GET", "/api/pipeline/board", az3["mgr_headers"],
                         params={"scope": "unit"})
        assert res.status_code < 500, res.text
        assert az3["lead_b"] not in _ids_board(_json(res))

    async def test_board_manager_unit_null_khong_lo(self, client, az3):
        mgr0 = await _tao_user("az3_mgr_null", "manager", None)
        h = await _cookie(client, mgr0)
        res = await _goi(client, "GET", "/api/pipeline/board", h)
        assert res.status_code < 500, res.text
        assert az3["lead_b"] not in _ids_board(_json(res))

    async def test_leads_list_manager_unit_null_khong_lo(self, client, az3):
        mgr0 = await _tao_user("az3_mgr_null2", "manager", None)
        h = await _cookie(client, mgr0)
        res = await _goi(client, "GET", "/api/leads", h, params={"page_size": 100})
        assert res.status_code < 500, res.text
        assert az3["lead_b"] not in _ids(_json(res), "leads")

    async def test_doi_chung_board_manager_thay_lead_don_vi_minh(self, client, az3):
        res = await _goi(client, "GET", "/api/pipeline/board", az3["mgr_headers"])
        assert az3["lead_a"] in _ids_board(_json(res)), res.text


# =============================================================================
# (4) DANH SÁCH CTV / CLAIM — manager unit_id NULL
# =============================================================================

@pytest_asyncio.fixture
async def az4(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    async with AsyncSessionLocal() as session:
        async with session.begin():
            collab_a = models.Collaborator(code="CTV-AZ-0401", full_name="AZ CTV A",
                                           phone="0912000401", status="active", unit_id=UNIT_A)
            collab_b = models.Collaborator(code="CTV-AZ-0402", full_name="AZ CTV B",
                                           phone="0912000402", status="active", unit_id=UNIT_B)
            session.add_all([collab_a, collab_b])
            await session.flush()
            ids = {"collab_a": collab_a.id, "collab_b": collab_b.id}
    lead_b = await _tao_lead("AZ4 Lead B", "0912000403", UNIT_B)
    async with AsyncSessionLocal() as session:
        async with session.begin():
            claim = models.LeadClaim(collaborator_id=ids["collab_b"], lead_id=lead_b,
                                     status="pending")
            session.add(claim)
            await session.flush()
            ids["claim_b"] = claim.id
    return ids


@pytest.mark.asyncio
class TestAZ4DanhSachCTVManagerKhongDonVi:

    async def test_list_ctv_manager_unit_null_khong_lo(self, client, az4):
        mgr0 = await _tao_user("az4_mgr_null", "manager", None)
        h = await _cookie(client, mgr0)
        res = await _goi(client, "GET", "/api/collaborators", h, params={"limit": 100})
        assert res.status_code < 500, res.text
        assert az4["collab_b"] not in _ids(_json(res), "collaborators")

    async def test_list_claims_manager_unit_null_khong_lo(self, client, az4):
        mgr0 = await _tao_user("az4_mgr_null2", "manager", None)
        h = await _cookie(client, mgr0)
        res = await _goi(client, "GET", "/api/collaborators/claims", h, params={"limit": 100})
        assert res.status_code < 500, res.text
        assert az4["claim_b"] not in _ids(_json(res), "claims")

    async def test_doi_chung_list_ctv_manager_co_unit_thay_ctv_don_vi_minh(self, client, az4):
        mgr = await _tao_user("az4_mgr_a", "manager", UNIT_A)
        h = await _cookie(client, mgr)
        res = await _goi(client, "GET", "/api/collaborators", h, params={"limit": 100})
        assert az4["collab_a"] in _ids(_json(res), "collaborators"), res.text


# =============================================================================
# (5) F154 — CẤP VAI khi quản lý tài khoản (owner 25-11 Q-A2/A6/A11/A12/A13)
# =============================================================================
#
# Điều kiện khai thác: một vai ngoài Quản trị được cấp ``/api/admin/users/*`` (feature "Quản lý Users" / template
# ``user_manager``). Fixture cấp đúng quyền ấy cho ``role:manager`` và gán Quản lý vào đơn vị A (``UserUnitAssignment`` —
# nguồn của ``get_user_managed_units``), rồi đo: chỉ tác động được người có vai THẤP hơn (cây kế thừa — MỘT hàm
# ``constants.role_outranks``), không tự tác động mình, không gán / tạo vai ngang-cao hơn hay vai Kế toán.
# Mỗi ca âm khẳng định BẤT BIẾN CSDL trước, rồi mới tới mã trạng thái (tiền đề "bị đúng cổng cấp vai chặn", không phải
# Casbin 403) — biến thể "kiểm SAU commit" vẫn trả 404 nhưng CSDL đã đổi.

MAT_KHAU_F154 = "AdminDatLai!2026x"
QUYEN_QUAN_LY_USERS = ("role:manager", "/api/admin/users/*", ".*", "allow")


async def _gan_quan_ly(user_id: int, unit_id: int) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            session.add(models.UserUnitAssignment(user_id=user_id, unit_id=unit_id, role="manager", is_active=True))


async def _cot(user_id: int, cot: str):
    async with AsyncSessionLocal() as session:
        return (await session.execute(
            select(getattr(models.User, cot)).where(models.User.id == user_id)
        )).scalar_one_or_none()


async def _co_user(user_id: int) -> bool:
    async with AsyncSessionLocal() as session:
        return (await session.execute(
            select(models.User.id).where(models.User.id == user_id)
        )).scalar_one_or_none() is not None


async def _co_username(username: str) -> bool:
    async with AsyncSessionLocal() as session:
        return (await session.execute(
            select(models.User.id).where(models.User.username == username)
        )).scalar_one_or_none() is not None


def _chi_tiet(res):
    body = _json(res)
    return body.get("detail") if isinstance(body, dict) else None


@pytest_asyncio.fixture
async def az5(client: AsyncClient, seed_lead_dependencies, seed_other_unit, test_redis_client):
    # Tạo đủ người TRƯỚC khi cấp quyền: ``_tao_user`` nạp lại policy từ CSDL sau mỗi lần tạo.
    nguoi = {
        "mgr": await _tao_user("az5_mgr_a", "manager", UNIT_A),
        "officer_a": await _tao_user("az5_officer_a", "officer", UNIT_A),
        "admin_a": await _tao_user("az5_admin_a", "admin", UNIT_A),
        "mgr2_a": await _tao_user("az5_mgr2_a", "manager", UNIT_A),
        "ke_toan_a": await _tao_user("az5_ke_toan_a", "accountant", UNIT_A),
        "ctv_a": await _tao_user("az5_ctv_a", "collaborator", UNIT_A),
        "officer_b": await _tao_user("az5_officer_b", "officer", UNIT_B),
    }
    await _gan_quan_ly(nguoi["mgr"]["id"], UNIT_A)
    enf = app.state.enforcer
    await enf.add_policy(*QUYEN_QUAN_LY_USERS)
    try:
        nguoi["h"] = await _cookie(client, nguoi["mgr"])
        yield nguoi
    finally:
        await enf.remove_policy(*QUYEN_QUAN_LY_USERS)
        for khoa in await test_redis_client.keys("user_blacklist:*"):
            await test_redis_client.delete(khoa)


async def _dat_mat_khau(client, headers: dict, target_id: int):
    return await _goi(client, "POST", f"/api/admin/users/{target_id}/password", headers,
                      json={"new_password": MAT_KHAU_F154})


@pytest.mark.asyncio
class TestAZ5F154CapVaiDatMatKhau:

    async def _bi_chan(self, client, az5, ten_dich: str):
        dich = az5[ten_dich]
        hash_truoc = await _cot(dich["id"], "password_hash")
        res = await _dat_mat_khau(client, az5["h"], dich["id"])
        assert await _cot(dich["id"], "password_hash") == hash_truoc, f"{ten_dich}: mật khẩu bị đổi ({res.status_code})"
        assert res.status_code == 404, f"tiền đề: bị cổng cấp vai chặn (404), không phải Casbin: {res.text}"

    async def test_quan_ly_khong_dat_duoc_mat_khau_quan_tri_cung_don_vi(self, client, az5):
        await self._bi_chan(client, az5, "admin_a")

    async def test_quan_ly_khong_dat_duoc_mat_khau_quan_ly_ngang_cap(self, client, az5):
        await self._bi_chan(client, az5, "mgr2_a")

    async def test_quan_ly_khong_dat_duoc_mat_khau_ke_toan_cung_don_vi(self, client, az5):
        # Owner 25-11 Q-A13: tách nhiệm vụ — đặt được mật khẩu = đăng nhập được dưới tên kế toán.
        await self._bi_chan(client, az5, "ke_toan_a")

    async def test_quan_ly_khong_dat_duoc_mat_khau_cong_tac_vien_cung_don_vi(self, client, az5):
        await self._bi_chan(client, az5, "ctv_a")

    async def test_quan_ly_khong_dat_duoc_mat_khau_can_bo_don_vi_khac(self, client, az5):
        await self._bi_chan(client, az5, "officer_b")

    async def test_quan_ly_khong_tu_dat_mat_khau_cho_minh(self, client, az5):
        hash_truoc = await _cot(az5["mgr"]["id"], "password_hash")
        res = await _dat_mat_khau(client, az5["h"], az5["mgr"]["id"])
        assert await _cot(az5["mgr"]["id"], "password_hash") == hash_truoc, f"tự đặt được ({res.status_code})"
        assert res.status_code == 403, f"tiền đề: cổng tự-thao-tác chặn: {res.text}"

    async def test_quan_tri_khong_tu_dat_mat_khau_cho_minh(self, client, az5):
        # Owner 25-11 Q-A2: Quản trị tự đổi qua trang cá nhân, không qua route quản trị.
        admin = await _tao_user("az5_admin_tu_dat", "admin", None)
        h = await _cookie(client, admin)
        hash_truoc = await _cot(admin["id"], "password_hash")
        res = await _dat_mat_khau(client, h, admin["id"])
        assert await _cot(admin["id"], "password_hash") == hash_truoc, f"Quản trị tự đặt được ({res.status_code})"
        assert res.status_code == 403, f"tiền đề: cổng tự-thao-tác chặn: {res.text}"

    async def test_doi_chung_quan_ly_dat_mat_khau_can_bo_cung_don_vi(self, client, az5):
        dich = az5["officer_a"]
        hash_truoc = await _cot(dich["id"], "password_hash")
        res = await _dat_mat_khau(client, az5["h"], dich["id"])
        assert res.status_code == 200, res.text
        assert await _cot(dich["id"], "password_hash") != hash_truoc

    async def test_doi_chung_quan_tri_dat_mat_khau_quan_tri_khac(self, client, az5):
        # Owner 25-11 Q-A12: Quản trị đặt được cho mọi người trừ chính mình — kể cả Quản trị khác.
        admin = await _tao_user("az5_admin_dat_admin", "admin", None)
        h = await _cookie(client, admin)
        dich = az5["admin_a"]
        hash_truoc = await _cot(dich["id"], "password_hash")
        res = await _dat_mat_khau(client, h, dich["id"])
        assert res.status_code == 200, res.text
        assert await _cot(dich["id"], "password_hash") != hash_truoc


@pytest.mark.asyncio
class TestAZ5F154CapVaiSuaXoaTao:

    async def test_quan_ly_khong_tu_nang_vai_len_quan_tri(self, client, az5):
        res = await _goi(client, "PUT", f"/api/admin/users/{az5['mgr']['id']}", az5["h"], data={"role": "admin"})
        assert await _cot(az5["mgr"]["id"], "role") == "manager", f"Quản lý tự nâng vai được ({res.status_code})"
        assert res.status_code == 403, f"tiền đề: cổng tự-thao-tác chặn: {res.text}"

    async def test_quan_ly_khong_gan_vai_quan_tri_cho_can_bo(self, client, az5):
        dich = az5["officer_a"]
        res = await _goi(client, "PUT", f"/api/admin/users/{dich['id']}", az5["h"], data={"role": "admin"})
        assert await _cot(dich["id"], "role") == "officer", f"gán được vai Quản trị ({res.status_code})"
        assert _chi_tiet(res) == ROLE_NOT_ASSIGNABLE_DETAIL, f"tiền đề: cổng vai-mới chặn: {res.text}"

    async def test_quan_ly_khong_gan_vai_ke_toan_cho_can_bo(self, client, az5):
        dich = az5["officer_a"]
        res = await _goi(client, "PUT", f"/api/admin/users/{dich['id']}", az5["h"], data={"role": "accountant"})
        assert await _cot(dich["id"], "role") == "officer", f"gán được vai Kế toán ({res.status_code})"
        assert _chi_tiet(res) == ROLE_NOT_ASSIGNABLE_DETAIL, f"tiền đề: cổng vai-mới chặn: {res.text}"

    async def test_quan_ly_khong_khoa_duoc_quan_tri_cung_don_vi(self, client, az5):
        dich = az5["admin_a"]
        res = await _goi(client, "PUT", f"/api/admin/users/{dich['id']}", az5["h"], data={"status": "inactive"})
        assert await _cot(dich["id"], "status") == "active", f"khoá được Quản trị ({res.status_code})"
        assert res.status_code == 404, f"tiền đề: bị cổng cấp vai chặn: {res.text}"

    async def test_doi_chung_quan_ly_sua_ho_ten_can_bo_cung_don_vi(self, client, az5):
        dich = az5["officer_a"]
        res = await _goi(client, "PUT", f"/api/admin/users/{dich['id']}", az5["h"], data={"full_name": "AZ5 Ten Moi"})
        assert res.status_code == 200, res.text
        assert await _cot(dich["id"], "full_name") == "AZ5 Ten Moi"

    async def test_quan_ly_khong_xoa_duoc_quan_tri_cung_don_vi(self, client, az5):
        # Tiền đề: còn MỘT Quản trị đang hoạt động khác ⇒ guard "admin cuối" (K4) KHÔNG che cổng cấp vai. Thiếu dòng này,
        # biến thể "DELETE không xét cấp" vẫn giữ được admin_a nhờ guard ấy (đo 25-11, log bt-g6) — ca đỏ SAI lý do.
        await _tao_user("az5_admin_con_lai", "admin", None)
        dich = az5["admin_a"]
        res = await _goi(client, "DELETE", f"/api/admin/users/{dich['id']}", az5["h"])
        assert await _co_user(dich["id"]), f"Quản lý xoá được Quản trị ({res.status_code})"
        assert res.status_code == 404, f"tiền đề: bị cổng cấp vai chặn: {res.text}"

    async def test_quan_ly_khong_xoa_duoc_ke_toan_cung_don_vi(self, client, az5):
        dich = az5["ke_toan_a"]
        res = await _goi(client, "DELETE", f"/api/admin/users/{dich['id']}", az5["h"])
        assert await _co_user(dich["id"]), f"Quản lý xoá được Kế toán ({res.status_code})"
        assert res.status_code == 404, f"tiền đề: bị cổng cấp vai chặn: {res.text}"

    async def test_quan_ly_khong_tao_duoc_tai_khoan_ke_toan(self, client, az5):
        # Owner 25-11 Q-A13: CÙNG hàm cấp vai cho route tạo — Quản lý thôi tạo được Kế toán.
        res = await _goi(client, "POST", "/api/admin/users", az5["h"], data={
            "username": "az5_tao_ke_toan", "email": "az5_tao_ke_toan@example.com",
            "password": MAT_KHAU_F154, "full_name": "AZ5 Tao Ke Toan", "role": "accountant",
        })
        assert not await _co_username("az5_tao_ke_toan"), f"Quản lý tạo được Kế toán ({res.status_code})"
        assert _chi_tiet(res) == ROLE_NOT_ASSIGNABLE_DETAIL, f"tiền đề: cổng vai-mới chặn: {res.text}"

    async def test_doi_chung_quan_ly_tao_duoc_tai_khoan_can_bo(self, client, az5):
        res = await _goi(client, "POST", "/api/admin/users", az5["h"], data={
            "username": "az5_tao_can_bo", "email": "az5_tao_can_bo@example.com",
            "password": MAT_KHAU_F154, "full_name": "AZ5 Tao Can Bo", "role": "officer",
        })
        assert res.status_code == 201, res.text
        assert await _co_username("az5_tao_can_bo")


# -----------------------------------------------------------------------------------------------------------------------
# F154 — rà Codex 25-11 CHẶN A2: lệnh NHIỀU người (``POST /api/admin/users/bulk`` mọi action, ``POST /api/admin/users/sync``)
# xét TỪNG người đích bằng CÙNG cổng phạm vi + cấp vai như PUT / DELETE; một người không đạt ⇒ từ chối CẢ lệnh, không đổi
# gì, không đăng xuất ai. Ca âm khẳng định bất biến CSDL / phiên trước, rồi mới tới mã trạng thái (tiền đề "đúng cổng").
# -----------------------------------------------------------------------------------------------------------------------
BULK_URL = "/api/admin/users/bulk"
SYNC_URL = "/api/admin/users/sync"
#: Câu 403 của ``deps.require_admin`` — chữ viết tay (khoá câu).
CAU_CHI_QUAN_TRI = "Admin access required for this operation."


async def _them_vai_casbin(user_id: int, vai: str) -> None:
    """Thêm dòng ``g, user:<id>, <vai>`` — đồng bộ vai sẽ ĐỔI vai CSDL của người ấy (nếu cổng cho qua)."""
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(insert(CasbinRule).values(ptype="g", v0=f"user:{user_id}", v1=vai))


async def _con_dung_duoc(client, headers: dict) -> int:
    res = await _goi(client, "GET", "/api/auth/check-status", headers)
    return res.status_code


@pytest.mark.asyncio
class TestAZ5F154HangLoatVaDongBo:

    async def test_bulk_quan_ly_khong_khoa_duoc_ke_toan(self, client, az5):
        dich = az5["ke_toan_a"]
        res = await _goi(client, "POST", BULK_URL, az5["h"],
                         json={"action": "change_status", "user_ids": [dich["id"]], "status": "banned"})
        assert await _cot(dich["id"], "status") == "active", f"khoá hàng loạt được Kế toán ({res.status_code})"
        assert res.status_code == 404, f"tiền đề: bị cổng cấp vai chặn: {res.text}"

    async def test_bulk_quan_ly_khong_khoa_duoc_quan_tri(self, client, az5):
        dich = az5["admin_a"]
        res = await _goi(client, "POST", BULK_URL, az5["h"],
                         json={"action": "change_status", "user_ids": [dich["id"]], "status": "banned"})
        assert await _cot(dich["id"], "status") == "active", f"khoá hàng loạt được Quản trị ({res.status_code})"
        assert res.status_code == 404, f"tiền đề: bị cổng cấp vai chặn: {res.text}"

    async def test_bulk_quan_ly_khong_xoa_duoc_quan_tri(self, client, az5):
        # Tiền đề: còn một Quản trị hoạt động khác ⇒ guard "admin cuối" không che cổng cấp vai (bài học V9).
        await _tao_user("az5_admin_con_lai_bulk", "admin", None)
        dich = az5["admin_a"]
        res = await _goi(client, "POST", BULK_URL, az5["h"], json={"action": "delete", "user_ids": [dich["id"]]})
        assert await _co_user(dich["id"]), f"xoá hàng loạt được Quản trị ({res.status_code})"
        assert res.status_code == 404, f"tiền đề: bị cổng cấp vai chặn: {res.text}"

    async def test_bulk_danh_sach_lan_mot_nguoi_khong_dat_tu_choi_ca_lenh(self, client, az5):
        # Cán bộ (đạt, id NHỎ hơn — đứng đầu) + Kế toán (không đạt): KHÔNG ai bị khoá, kể cả Cán bộ.
        can_bo, ke_toan = az5["officer_a"], az5["ke_toan_a"]
        assert can_bo["id"] < ke_toan["id"], "tiền đề: người đạt đứng đầu danh sách theo id"
        res = await _goi(client, "POST", BULK_URL, az5["h"],
                         json={"action": "change_status", "user_ids": [can_bo["id"], ke_toan["id"]], "status": "banned"})
        assert await _cot(can_bo["id"], "status") == "active", f"lệnh lẫn người không đạt vẫn chạy một phần ({res.status_code})"
        assert res.status_code == 404, f"tiền đề: bị cổng cấp vai chặn: {res.text}"

    async def test_bulk_bi_tu_choi_khong_dang_xuat_ai(self, client, az5):
        can_bo, ke_toan = az5["officer_a"], az5["ke_toan_a"]
        h_can_bo, h_ke_toan = await _cookie(client, can_bo), await _cookie(client, ke_toan)
        res = await _goi(client, "POST", BULK_URL, az5["h"],
                         json={"action": "change_status", "user_ids": [can_bo["id"], ke_toan["id"]], "status": "banned"})
        con_dung = {"cán bộ": await _con_dung_duoc(client, h_can_bo), "kế toán": await _con_dung_duoc(client, h_ke_toan)}
        assert con_dung == {"cán bộ": 200, "kế toán": 200}, f"lệnh bị từ chối mà vẫn đăng xuất người ({res.status_code}): {con_dung}"
        assert res.status_code == 404, f"tiền đề: bị cổng cấp vai chặn: {res.text}"

    async def test_doi_chung_bulk_quan_ly_khoa_can_bo_cung_don_vi(self, client, az5):
        dich = az5["officer_a"]
        res = await _goi(client, "POST", BULK_URL, az5["h"],
                         json={"action": "change_status", "user_ids": [dich["id"]], "status": "banned"})
        assert res.status_code == 200, res.text
        assert await _cot(dich["id"], "status") == "banned"

    async def test_sync_quan_ly_khong_dong_bo_duoc_ke_toan(self, client, az5):
        dich = az5["ke_toan_a"]
        await _them_vai_casbin(dich["id"], "role:officer")  # đồng bộ (nếu cho qua) sẽ đổi vai CSDL Kế toán → Cán bộ
        res = await _goi(client, "POST", SYNC_URL, az5["h"], json={"user_ids": [dich["id"]]})
        assert await _cot(dich["id"], "role") == "accountant", f"đồng bộ đổi được vai Kế toán ({res.status_code})"
        # Gói B lượt 2 (Codex K1): /sync CHỈ Quản trị — tiền đề đổi từ 404 (cổng cấp vai gói A) sang 403 cổng Quản trị.
        assert (res.status_code, _chi_tiet(res)) == (403, CAU_CHI_QUAN_TRI), f"tiền đề: cổng Quản trị chặn: {res.text}"

    async def test_sync_toan_bo_chi_quan_tri(self, client, az5):
        dich = az5["ke_toan_a"]
        await _them_vai_casbin(dich["id"], "role:officer")
        res = await _goi(client, "POST", SYNC_URL, az5["h"], json={"user_ids": None})
        assert await _cot(dich["id"], "role") == "accountant", f"Quản lý đồng bộ TOÀN BỘ được ({res.status_code})"
        assert res.status_code == 403, f"tiền đề: cổng Quản trị (gói B lượt 2) / 'toàn bộ chỉ Quản trị' (gói A) chặn: {res.text}"

    async def test_doi_chung_sync_quan_tri_dong_bo_can_bo_cung_don_vi(self, client, az5):
        # Gói B lượt 2 (Codex K1): /sync CHỈ Quản trị ⇒ đối chứng dương chuyển sang Quản trị (tên cũ:
        # ``test_doi_chung_sync_quan_ly_dong_bo_can_bo_cung_don_vi``).
        h = await _cookie(client, az5["admin_a"])
        res = await _goi(client, "POST", SYNC_URL, h, json={"user_ids": [az5["officer_a"]["id"]]})
        assert res.status_code == 200, res.text

    async def test_sync_quan_ly_khong_nang_can_bo_len_quan_tri_qua_dong_casbin(self, client, az5):
        # Cán bộ cùng đơn vị (vai HIỆN TẠI đạt cổng) nhưng có dòng Casbin role:admin sót ⇒ đồng bộ sẽ ghi vai Quản trị.
        dich = az5["officer_a"]
        h_dich = await _cookie(client, dich)
        await _them_vai_casbin(dich["id"], "role:admin")
        res = await _goi(client, "POST", SYNC_URL, az5["h"], json={"user_ids": [dich["id"]]})
        assert await _cot(dich["id"], "role") == "officer", f"Quản lý nâng được Cán bộ lên Quản trị qua đồng bộ ({res.status_code})"
        assert await _con_dung_duoc(client, h_dich) == 200, "lệnh bị từ chối mà vẫn đăng xuất người đích"
        # Gói B lượt 2 (Codex K1): cổng Quản trị đứng TRƯỚC cổng 'vai sắp có' của gói A ⇒ tiền đề đổi sang câu cổng Quản trị.
        assert (res.status_code, _chi_tiet(res)) == (403, CAU_CHI_QUAN_TRI), f"tiền đề: cổng Quản trị chặn: {res.text}"


# Quyết định owner 25-11 (Q-A2/A6/A12/A13), viết TAY — không suy từ mã: vai người thao tác ⇒ tập vai đích được tác động
# (tạo / đặt mật khẩu / sửa / xoá / gán). "Trừ chính mình" là phép so danh tính, không nằm ở bảng này.
BANG_CAP_VAI_OWNER = {
    "admin": {"admin", "manager", "accountant", "officer", "collaborator", "user"},
    "manager": {"officer", "user"},
    "accountant": {"officer", "user"},
    "officer": {"user"},
    "collaborator": set(),
    "user": set(),
}


class TestAZ5F154BangCapVaiMotNguon:

    def test_bang_cap_vai_phu_du_moi_vai_va_khop_quyet_dinh_owner(self):
        """K15 — ``role_outranks`` trên MỌI cặp vai của ``UserRole`` khớp đúng bảng owner chốt. Thêm một vai vào
        ``UserRole`` mà chưa xếp cấp ⇒ ĐỎ (khoá có vai lạ)."""
        from app.core.constants import UserRole, role_outranks

        thuc_te = {a.value: {t.value for t in UserRole if role_outranks(a, t)} for a in UserRole}
        assert thuc_te == BANG_CAP_VAI_OWNER

    def test_main_seed_canh_ke_thua_tu_mot_nguon(self):
        """``app/main.py`` seed dòng ``g`` của Casbin từ CHÍNH ``ROLE_INHERITANCE`` (nguồn của bảng cấp) — không còn danh
        sách cạnh viết tay thứ hai có thể trôi khỏi bảng cấp."""
        import re
        from pathlib import Path

        nguon = (Path(__file__).resolve().parents[2] / "app" / "main.py").read_text(encoding="utf-8")
        assert "for child, parent in ROLE_INHERITANCE" in nguon
        assert not re.search(r'\(\s*"g"\s*,\s*"role:', nguon), "main.py còn cạnh kế thừa viết tay"


# =============================================================================
# (6) GÓI B — B1 + R59: PHẠM VI DANH SÁCH TÀI KHOẢN (owner 26-11 Q-B1, 29-11 R59)
# =============================================================================
#
# Chủ sở hữu: ``deps.resolve_user_directory_scope`` (qua ``get_user_directory_scope`` / ``get_user_admin_directory_scope``).
# Quản lý chỉ thấy tài khoản thuộc đơn vị được phân công quản lý (``UserUnitAssignment``), ở CẢ BỐN đường: ``GET
# /api/admin/users``, ``/list``, ``/export``, ``/export/csv``; không có đơn vị quản lý ⇒ 0 hàng (KHÔNG phải toàn trường).
# Quản trị toàn trường; Cán bộ / Kế toán vẫn nhận dạng picker toàn trường.
# Tiền đề ``status == 200`` ở ca âm là chốt chống "xanh giả" (403 / 500 cũng "không lộ"), không phải bất biến thứ hai.
# Dữ liệu: đơn vị A có người, đơn vị B có người, có Quản trị không thuộc đơn vị nào ⇒ ba con số "đơn vị A", "toàn trường",
# "đơn vị A + B" khác nhau, nên ca tổng không thể xanh tình cờ (biến thể V1 — lọc sau phân trang).
USERS_URL = "/api/admin/users"
QUYEN_DANH_SACH_USERS_CAN_BO = ("role:officer", "/api/admin/users/*", ".*", "allow")


async def _dem_user(unit_ids=None) -> int:
    async with AsyncSessionLocal() as session:
        q = select(func.count(models.User.id))
        if unit_ids is not None:
            q = q.where(models.User.unit_id.in_(unit_ids))
        return (await session.execute(q)).scalar_one()


@pytest_asyncio.fixture
async def az6(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    # Tạo đủ người TRƯỚC khi cấp quyền: ``_tao_user`` nạp lại policy từ CSDL sau mỗi lần tạo.
    nguoi = {
        "admin": await _tao_user("az6_admin", "admin", None),
        "mgr": await _tao_user("az6_mgr_a", "manager", UNIT_A),
        # ``User.unit_id`` = A nhưng KHÔNG có dòng ``UserUnitAssignment`` ⇒ không có đơn vị QUẢN LÝ nào.
        "mgr_khong_dv": await _tao_user("az6_mgr_khong_dv", "manager", UNIT_A),
        "officer_a": await _tao_user("az6_officer_a", "officer", UNIT_A),
        "officer_b": await _tao_user("az6_officer_b", "officer", UNIT_B),
        "ke_toan_a": await _tao_user("az6_ke_toan_a", "accountant", UNIT_A),
    }
    await _gan_quan_ly(nguoi["mgr"]["id"], UNIT_A)
    enf = app.state.enforcer
    await enf.add_policy(*QUYEN_QUAN_LY_USERS)  # Quản lý có tính năng "Quản lý Users" ⇒ tới được /list, /export*
    try:
        yield nguoi
    finally:
        await enf.remove_policy(*QUYEN_QUAN_LY_USERS)


def _ids_users(body) -> set:
    if isinstance(body, dict):
        body = body.get("users")
    return {row["id"] for row in (body or [])}


@pytest.mark.asyncio
class TestAZ6PhamViDanhSachTaiKhoan:

    async def _get(self, client, az6, ai: str, url: str, **params):
        h = await _cookie(client, az6[ai])
        return await _goi(client, "GET", url, h, params=params)

    async def test_ds_quan_ly_khong_thay_tai_khoan_don_vi_khac(self, client, az6):
        res = await self._get(client, az6, "mgr", USERS_URL, page_size=500)
        assert res.status_code == 200, res.text
        assert az6["officer_b"]["id"] not in _ids_users(_json(res))

    async def test_ds_quan_ly_total_count_khop_pham_vi(self, client, az6):
        # page_size=1: trang đầu có thể đúng mà tổng vẫn sai (lọc SAU phân trang).
        res = await self._get(client, az6, "mgr", USERS_URL, page_size=1)
        assert res.status_code == 200, res.text
        assert res.json()["total_count"] == await _dem_user([UNIT_A])

    async def test_ds_quan_ly_khong_don_vi_quan_ly_ra_0_hang(self, client, az6):
        res = await self._get(client, az6, "mgr_khong_dv", USERS_URL, page_size=500)
        assert res.status_code == 200, res.text
        body = res.json()
        assert (body["total_count"], body["users"]) == (0, [])

    async def test_list_quan_ly_khong_thay_don_vi_khac(self, client, az6):
        res = await self._get(client, az6, "mgr", f"{USERS_URL}/list", limit=500)
        assert res.status_code == 200, res.text
        assert az6["officer_b"]["id"] not in _ids_users(_json(res))

    async def test_export_quan_ly_khong_thay_don_vi_khac(self, client, az6):
        res = await self._get(client, az6, "mgr", f"{USERS_URL}/export")
        assert res.status_code == 200, res.text
        assert az6["officer_b"]["id"] not in _ids_users(_json(res))

    async def test_export_csv_quan_ly_khong_thay_don_vi_khac(self, client, az6):
        res = await self._get(client, az6, "mgr", f"{USERS_URL}/export/csv")
        assert res.status_code == 200, res.text
        assert az6["officer_b"]["username"] not in res.text

    async def test_doi_chung_csv_quan_ly_thay_don_vi_minh(self, client, az6):
        # Chống "xanh giả" cho ca CSV âm: luồng CSV phải thật sự có hàng (không chỉ dòng tiêu đề).
        res = await self._get(client, az6, "mgr", f"{USERS_URL}/export/csv")
        assert res.status_code == 200, res.text
        assert az6["officer_a"]["username"] in res.text

    async def test_list_vai_khac_co_tinh_nang_khong_don_vi_ra_0_hang(self, client, az6):
        # R59: vai khác Quản trị tới /list nhờ tính năng "Quản lý Users" ⇒ CÙNG luật phạm vi; Cán bộ không có đơn vị
        # quản lý ⇒ không thấy ai (không phải toàn trường).
        enf = app.state.enforcer
        await enf.add_policy(*QUYEN_DANH_SACH_USERS_CAN_BO)
        try:
            res = await self._get(client, az6, "officer_a", f"{USERS_URL}/list", limit=500)
        finally:
            await enf.remove_policy(*QUYEN_DANH_SACH_USERS_CAN_BO)
        assert res.status_code == 200, res.text
        assert res.json() == []

    async def test_doi_chung_ds_quan_ly_thay_tai_khoan_don_vi_minh_dang_day_du(self, client, az6):
        res = await self._get(client, az6, "mgr", USERS_URL, page_size=500)
        assert res.status_code == 200, res.text
        hang = {row["id"]: row for row in res.json()["users"]}
        assert "email" in hang.get(az6["officer_a"]["id"], {}), res.text

    async def test_quan_tri_thay_toan_truong(self, client, az6):
        res = await self._get(client, az6, "admin", USERS_URL, page_size=1)
        assert res.status_code == 200, res.text
        assert res.json()["total_count"] == await _dem_user()

    @pytest.mark.parametrize("ai", ["officer_a", "ke_toan_a"])
    async def test_picker_can_bo_ke_toan_van_toan_truong(self, client, az6, ai):
        res = await self._get(client, az6, ai, USERS_URL, page_size=500)
        assert res.status_code == 200, res.text
        assert az6["officer_b"]["id"] in _ids_users(_json(res))


# =============================================================================
# (7) GÓI B — B4 (owner 26-11 Q-B4): QUẢN LÝ CHƯA GÁN ĐƠN VỊ ⇒ 403 Ở 4 MÀN HOA HỒNG / KPI
# =============================================================================
#
# Chủ sở hữu: ``deps.manager_unit_scope_or_deny``. Mỗi ca khẳng định ĐÚNG câu của cổng này (không phải 403 của Casbin /
# vai). Trước bản vá: ``unit_id = current_user.unit_id`` = ``None`` ⇒ repository không lọc ⇒ 200 + dữ liệu mọi đơn vị.
COMMISSIONS_URL = "/api/admin/commissions"
KPI_CONFIGS_URL = "/api/admin/kpi-config/configs"
KPI_TARGETS_URL = "/api/admin/kpi-config/targets"
KPI_PLANS_URL = "/api/admin/kpi-planning/plans"


async def _tao_ke_hoach_kpi(unit_id: int) -> int:
    from app.models.config import KpiPlan

    async with AsyncSessionLocal() as session:
        async with session.begin():
            plan = KpiPlan(unit_id=unit_id, fiscal_year=2026, annual_enrollment_target=10, is_active=True)
            session.add(plan)
            await session.flush()
            return plan.id


@pytest_asyncio.fixture
async def az7(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    mgr0 = await _tao_user("az7_mgr_null", "manager", None)
    return {"h": await _cookie(client, mgr0)}


@pytest.mark.asyncio
class TestAZ7QuanLyKhongDonViBi403:

    async def _bi_chan(self, client, az7, url: str):
        from app.core.deps import MANAGER_UNIT_SCOPE_MISSING_DETAIL

        res = await _goi(client, "GET", url, az7["h"])
        assert (res.status_code, _chi_tiet(res)) == (403, MANAGER_UNIT_SCOPE_MISSING_DETAIL), res.text

    async def test_commissions_quan_ly_khong_don_vi_bi_403(self, client, az7):
        await self._bi_chan(client, az7, COMMISSIONS_URL)

    async def test_kpi_configs_quan_ly_khong_don_vi_bi_403(self, client, az7):
        await self._bi_chan(client, az7, KPI_CONFIGS_URL)

    async def test_kpi_targets_quan_ly_khong_don_vi_bi_403(self, client, az7):
        await self._bi_chan(client, az7, KPI_TARGETS_URL)

    async def test_plans_quan_ly_khong_don_vi_bi_403(self, client, az7):
        await self._bi_chan(client, az7, KPI_PLANS_URL)


@pytest.mark.asyncio
class TestAZ7KeHoachKpiKhongRoiVeUnitIdClient:

    async def test_plans_quan_ly_gui_unit_id_don_vi_khac_khong_thay(self, client, seed_lead_dependencies, seed_other_unit):
        plan_b = await _tao_ke_hoach_kpi(UNIT_B)
        mgr = await _tao_user("az7_mgr_a", "manager", UNIT_A)
        h = await _cookie(client, mgr)
        res = await _goi(client, "GET", KPI_PLANS_URL, h, params={"unit_id": UNIT_B})
        assert res.status_code == 200, res.text
        assert plan_b not in _ids(_json(res), "items")

    async def test_doi_chung_plans_quan_ly_thay_ke_hoach_don_vi_minh(self, client, seed_lead_dependencies, seed_other_unit):
        plan_a = await _tao_ke_hoach_kpi(UNIT_A)
        mgr = await _tao_user("az7_mgr_a2", "manager", UNIT_A)
        h = await _cookie(client, mgr)
        res = await _goi(client, "GET", KPI_PLANS_URL, h)
        assert res.status_code == 200, res.text
        assert plan_a in _ids(_json(res), "items")


# =============================================================================
# (8) GÓI B — MỤC 12: VAI KHÔNG ĐƯỢC TẠO CTV NHẬN CÙNG MỘT MÃ BẤT KỂ user_id (chống dò tài khoản)
# =============================================================================
#
# Chủ sở hữu: ``deps.validate_collaborator_create`` — whitelist vai xét TRƯỚC mọi tra cứu. Trước bản vá: Kế toán (thừa kế
# Casbin của Cán bộ) gửi ``user_id`` không gắn được ⇒ 404, tài khoản thường cùng đơn vị ⇒ 403 (whitelist trong thân
# route) ⇒ phân biệt được. Ca khẳng định ĐÚNG câu whitelist (không phải câu Casbin "You do not have permission") cho MỌI
# ``user_id`` — nếu Casbin chặn trước thì ca đỏ, không xanh vì lý do sai.

@pytest.mark.asyncio
class TestAZ8TaoCTVKhongDoTaiKhoan:

    async def test_ke_toan_cung_ma_moi_user_id(self, client, seed_lead_dependencies, seed_other_unit):
        from app.core.constants import COLLABORATOR_CREATE_DENIED_DETAIL

        dich = {
            "khong_ton_tai": 987654321,
            "tai_khoan_thuong_cung_don_vi": (await _tao_user("az8_user_a", "user", UNIT_A))["id"],
            "nhan_su_cung_don_vi": (await _tao_user("az8_officer_a", "officer", UNIT_A))["id"],
            "tai_khoan_thuong_don_vi_khac": (await _tao_user("az8_user_b", "user", UNIT_B))["id"],
        }
        ke_toan = await _tao_user("az8_ke_toan_a", "accountant", UNIT_A)
        h = await _cookie(client, ke_toan)
        thuc_te = {}
        for i, (ten, uid) in enumerate(dich.items()):
            res = await _goi(client, "POST", "/api/collaborators", h, json={
                "full_name": f"AZ8 CTV {ten}", "phone": f"091200080{i}", "user_id": uid,
            })
            thuc_te[ten] = (res.status_code, _chi_tiet(res))
        assert thuc_te == {ten: (403, COLLABORATOR_CREATE_DENIED_DETAIL) for ten in dich}


# =============================================================================
# (9) GÓI B LƯỢT 2 — B2 (owner 26-11 Q-B2): NGƯỜI QUẢN LÝ CTV
# =============================================================================
#
# Chủ sở hữu: ``collaborator_service.collaborator_manager_rejection`` (MỘT vị từ) — tạo: đọc DƯỚI khoá ``FOR SHARE``; sửa:
# cổng sớm + khoá rồi ĐỌC LẠI bằng cùng vị từ. Mỗi ca âm khẳng định bất biến CSDL TRƯỚC (người quản lý không đổi / CTV không
# được tạo), rồi mới tới mã + câu (tiền đề "bị đúng cổng chặn", không phải Casbin / IDOR).
COLLAB_URL = "/api/collaborators"


async def _tao_ctv(code: str, phone: str, unit_id: int, managed_by=None) -> int:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            c = models.Collaborator(code=code, full_name=f"AZ9 {code}", phone=phone, status="active",
                                    unit_id=unit_id, managed_by_officer_id=managed_by)
            session.add(c)
            await session.flush()
            return c.id


async def _nguoi_quan_ly_ctv(collab_id: int):
    async with AsyncSessionLocal() as session:
        return (await session.execute(
            select(models.Collaborator.managed_by_officer_id).where(models.Collaborator.id == collab_id)
        )).scalar_one()


async def _co_ctv_sdt(phone: str) -> bool:
    async with AsyncSessionLocal() as session:
        return (await session.execute(
            select(models.Collaborator.id).where(models.Collaborator.phone == phone)
        )).first() is not None


async def _tao_lead_ctv(phone: str, unit_id: int, collab_id: int, officer_id: int) -> int:
    from tests._lead_status_test_ids import INITIAL_LEAD_STATUS_ID

    async with AsyncSessionLocal() as session:
        async with session.begin():
            lead = models.Lead(
                full_name=f"AZ9 Lead {phone}", phone=phone, source="referral", status="new", unit_id=unit_id,
                referrer_id=collab_id, assigned_officer_id=officer_id, assignment_status="assigned",
                pipeline_stage_id="STAGE_A", consultation_status_id=INITIAL_LEAD_STATUS_ID,
            )
            session.add(lead)
            await session.flush()
            return lead.id


async def _cot_lead(lead_id: int, cot: str):
    async with AsyncSessionLocal() as session:
        return (await session.execute(
            select(getattr(models.Lead, cot)).where(models.Lead.id == lead_id)
        )).scalar_one()


@pytest_asyncio.fixture
async def az9(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    nguoi = {
        "admin": await _tao_user("az9_admin", "admin", None),
        "mgr_a": await _tao_user("az9_mgr_a", "manager", UNIT_A),
        "officer_a": await _tao_user("az9_officer_a", "officer", UNIT_A),
        "officer_a2": await _tao_user("az9_officer_a2", "officer", UNIT_A),
        "officer_a_nghi": await _tao_user("az9_officer_a_nghi", "officer", UNIT_A),
        "officer_b": await _tao_user("az9_officer_b", "officer", UNIT_B),
        "user_a": await _tao_user("az9_user_a", "user", UNIT_A),
    }
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(
                update(models.User).where(models.User.id == nguoi["officer_a_nghi"]["id"]).values(status="inactive")
            )
    nguoi["ctv_a"] = await _tao_ctv("CTV-AZ-0901", "0912000901", UNIT_A, managed_by=nguoi["officer_a"]["id"])
    return nguoi


@pytest.mark.asyncio
class TestAZ9NguoiQuanLyCTV:

    async def _sua(self, client, az9, nguoi_moi: str):
        h = await _cookie(client, az9["admin"])
        return await _goi(client, "PUT", f"{COLLAB_URL}/{az9['ctv_a']}", h,
                          json={"managed_by_officer_id": az9[nguoi_moi]["id"]})

    async def test_tao_ctv_nguoi_quan_ly_don_vi_khac_bi_tu_choi(self, client, az9):
        from app.core.constants import COLLABORATOR_MANAGER_NOT_FOUND_DETAIL

        h = await _cookie(client, az9["mgr_a"])
        res = await _goi(client, "POST", COLLAB_URL, h, json={
            "full_name": "AZ9 CTV moi", "phone": "0912000911", "unit_id": UNIT_A,
            "managed_by_officer_id": az9["officer_b"]["id"],
        })
        assert not await _co_ctv_sdt("0912000911"), f"tạo được CTV do cán bộ đơn vị khác quản lý ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (404, COLLABORATOR_MANAGER_NOT_FOUND_DETAIL), res.text

    async def test_doi_chung_tao_ctv_nguoi_quan_ly_cung_don_vi(self, client, az9):
        h = await _cookie(client, az9["mgr_a"])
        res = await _goi(client, "POST", COLLAB_URL, h, json={
            "full_name": "AZ9 CTV moi 2", "phone": "0912000912", "unit_id": UNIT_A,
            "managed_by_officer_id": az9["officer_a"]["id"],
        })
        assert res.status_code == 201, res.text
        assert res.json()["managed_by_officer_id"] == az9["officer_a"]["id"]

    async def _quan_ly_tao_ctv(self, client, az9, phone: str, unit_id: int):
        h = await _cookie(client, az9["mgr_a"])
        return await _goi(client, "POST", COLLAB_URL, h, json={
            "full_name": f"AZ9 CTV {phone}", "phone": phone, "unit_id": unit_id,
        })

    async def test_quan_ly_tao_ctv_don_vi_ngoai_pham_vi_cau_404(self, client, az9):
        # R73 (owner 30-11): Quản lý A tạo CTV ở đơn vị B ⇒ CHUNG câu 404 với R60 / R65 (viết tay, khoá đúng từng chữ).
        res = await self._quan_ly_tao_ctv(client, az9, "0912000913", UNIT_B)
        assert not await _co_ctv_sdt("0912000913"), f"Quản lý tạo được CTV ở đơn vị ngoài phạm vi ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (404, CAU_404_DON_VI_NGOAI_PHAM_VI), res.text

    async def test_quan_ly_tao_ctv_don_vi_khong_ton_tai_cung_cau_ngoai_pham_vi(self, client, az9):
        # R73: đơn vị KHÔNG tồn tại và đơn vị ngoài phạm vi CÓ tồn tại (B) phải ra CÙNG (mã, câu) — khác nhau là lộ tồn tại.
        khong_co = await self._quan_ly_tao_ctv(client, az9, "0912000914", DON_VI_KHONG_TON_TAI)
        assert not await _co_ctv_sdt("0912000914"), f"tạo được CTV ở đơn vị không tồn tại ({khong_co.status_code})"
        ngoai = await self._quan_ly_tao_ctv(client, az9, "0912000915", UNIT_B)
        assert (khong_co.status_code, _chi_tiet(khong_co)) == (ngoai.status_code, _chi_tiet(ngoai)), (khong_co.text, ngoai.text)

    async def test_sua_ctv_nguoi_quan_ly_don_vi_khac_bi_tu_choi(self, client, az9):
        from app.core.constants import COLLABORATOR_MANAGER_NOT_FOUND_DETAIL

        res = await self._sua(client, az9, "officer_b")
        assert await _nguoi_quan_ly_ctv(az9["ctv_a"]) == az9["officer_a"]["id"], f"đổi được sang đơn vị khác ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (404, COLLABORATOR_MANAGER_NOT_FOUND_DETAIL), res.text

    async def test_sua_ctv_nguoi_quan_ly_ngung_hoat_dong_bi_tu_choi(self, client, az9):
        res = await self._sua(client, az9, "officer_a_nghi")
        assert await _nguoi_quan_ly_ctv(az9["ctv_a"]) == az9["officer_a"]["id"], f"đổi được sang người nghỉ ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (400, "Officer không hoạt động"), res.text

    async def test_sua_ctv_nguoi_quan_ly_khong_phai_can_bo_bi_tu_choi(self, client, az9):
        res = await self._sua(client, az9, "user_a")
        assert await _nguoi_quan_ly_ctv(az9["ctv_a"]) == az9["officer_a"]["id"], f"đổi được sang tài khoản thường ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (400, "User được chỉ định không phải là officer"), res.text

    async def test_sua_ctv_khoa_roi_doc_lai_cung_vi_tu(self, client, az9, monkeypatch):
        # Đua "đổi đơn vị giữa kiểm và ghi": móc chen vào NGAY TRƯỚC lần khoá thật dòng người quản lý mới, đổi đơn vị người ấy
        # A → B ở phiên riêng và commit (giao dịch PUT chỉ giữ ``FOR KEY SHARE`` của khoá ngoại ⇒ không chặn). Cổng sớm đã cho
        # qua; chỉ lần đọc lại DƯỚI khoá bằng CÙNG vị từ mới thấy đơn vị mới.
        from app.core.constants import COLLABORATOR_MANAGER_NOT_FOUND_DETAIL
        from app.repositories import document_bulk_repository as bulk_repo

        dich = az9["officer_a2"]["id"]
        goc = bulk_repo.lock_user_role_share
        luot = []

        async def chen_doi_don_vi(db, uid):
            if uid == dich and not luot:
                luot.append(uid)
                async with AsyncSessionLocal() as session:
                    async with session.begin():
                        await session.execute(update(models.User).where(models.User.id == uid).values(unit_id=UNIT_B))
            return await goc(db, uid)

        monkeypatch.setattr(bulk_repo, "lock_user_role_share", chen_doi_don_vi)
        res = await self._sua(client, az9, "officer_a2")
        assert luot == [dich], "tiền đề: móc phải chạy (lần khoá dòng người quản lý mới có diễn ra)"
        assert await _nguoi_quan_ly_ctv(az9["ctv_a"]) == az9["officer_a"]["id"], f"đổi đơn vị giữa chừng vẫn ghi ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (404, COLLABORATOR_MANAGER_NOT_FOUND_DETAIL), res.text

    async def test_doi_nguoi_quan_ly_khong_keo_lead_sang_don_vi_khac(self, client, az9):
        # Dữ liệu cũ: lead của CTV đơn vị A nằm ở đơn vị B (người phụ trách cũ). Đổi người quản lý sang cán bộ A ⇒ lead ở B.
        lead_b = await _tao_lead_ctv("0912000921", UNIT_B, az9["ctv_a"], az9["officer_a"]["id"])
        res = await self._sua(client, az9, "officer_a2")
        assert res.status_code == 200, res.text
        assert await _cot_lead(lead_b, "unit_id") == UNIT_B

    async def test_doi_chung_doi_nguoi_quan_ly_lead_cung_don_vi_chuyen_cho_nguoi_moi(self, client, az9):
        lead_a = await _tao_lead_ctv("0912000922", UNIT_A, az9["ctv_a"], az9["officer_a"]["id"])
        res = await self._sua(client, az9, "officer_a2")
        assert res.status_code == 200, res.text
        assert await _cot_lead(lead_a, "assigned_officer_id") == az9["officer_a2"]["id"]


# =============================================================================
# (10) GÓI B LƯỢT 2 — NỢ 59: XOÁ TÀI KHOẢN GỠ DÒNG PHÂN QUYỀN (casbin_rule) TRONG GIAO DỊCH
# =============================================================================
#
# Production 29-11: đúng một dòng mồ côi ``g, user:37, role:user`` — xoá tài khoản không gỡ grouping. Chủ sở hữu:
# ``UserRepository.delete_subject_rules`` gọi từ ``user_service.delete_user`` / ``perform_bulk_action`` (cùng giao dịch với
# câu ``DELETE "user"``). Ca "lùi": móc làm router hỏng ở bước ghi nhật ký — bước nằm SAU service ⇒ service đã chạy trọn
# (tiền đề: móc được gọi) mà router không commit. Ca khẳng định bất biến "tài khoản còn VÀ còn vai".

async def _dong_casbin(user_id: int) -> list:
    async with AsyncSessionLocal() as session:
        return [tuple(r) for r in (await session.execute(
            text("SELECT ptype, v1 FROM casbin_rule WHERE v0 = :s ORDER BY id"), {"s": f"user:{user_id}"}
        )).all()]


@pytest_asyncio.fixture
async def az10(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    admin = await _tao_user("az10_admin", "admin", None)
    dich = await _tao_user("az10_dich", "user", UNIT_A)
    assert await _dong_casbin(dich["id"]) == [("g", "role:user")], "tiền đề: người đích có đúng một dòng vai"
    return {"admin": admin, "dich": dich, "h": await _cookie(client, admin)}


def _router_hong_khi_ghi_nhat_ky(monkeypatch) -> list:
    from app.routers.admin import users as users_router

    goi = []

    async def hong(*a, **kw):
        goi.append(kw.get("action"))
        raise RuntimeError("tiêm lỗi: ghi nhật ký hỏng SAU khi service đã xoá (router lùi)")

    monkeypatch.setattr(users_router, "log_admin_activity", hong)
    return goi


async def _goi_khong_nem(method: str, url: str, headers: dict, **kw):
    # Router hỏng ⇒ ServerErrorMiddleware trả 500 rồi ném lại; transport mặc định của ``client`` ném lên test.
    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test") as c:
        return await c.request(method, url, headers=headers, **kw)


@pytest.mark.asyncio
class TestAZ10XoaTaiKhoanGoDongPhanQuyen:

    async def test_xoa_tai_khoan_lui_khong_mat_vai(self, client, az10, monkeypatch):
        goi = _router_hong_khi_ghi_nhat_ky(monkeypatch)
        res = await _goi_khong_nem("DELETE", f"{USERS_URL}/{az10['dich']['id']}", az10["h"])
        assert goi == ["delete_user"], f"tiền đề: service xoá đã chạy trọn tới bước nhật ký ({res.status_code})"
        assert await _co_user(az10["dich"]["id"]), f"tiền đề: router lùi thật ({res.status_code})"
        assert await _dong_casbin(az10["dich"]["id"]) == [("g", "role:user")], "xoá lùi mà tài khoản mất vai"

    async def test_xoa_tai_khoan_thanh_cong_go_dong_phan_quyen(self, client, az10):
        res = await _goi(client, "DELETE", f"{USERS_URL}/{az10['dich']['id']}", az10["h"])
        assert res.status_code < 300 and not await _co_user(az10["dich"]["id"]), f"tiền đề: xoá được: {res.text}"
        assert await _dong_casbin(az10["dich"]["id"]) == [], "xoá tài khoản để lại dòng phân quyền mồ côi"

    async def test_xoa_hang_loat_lui_khong_mat_vai(self, client, az10, monkeypatch):
        goi = _router_hong_khi_ghi_nhat_ky(monkeypatch)
        res = await _goi_khong_nem("POST", BULK_URL, az10["h"], json={"action": "delete", "user_ids": [az10["dich"]["id"]]})
        assert goi == ["bulk_delete"], f"tiền đề: service xoá hàng loạt đã chạy trọn tới bước nhật ký ({res.status_code})"
        assert await _co_user(az10["dich"]["id"]), f"tiền đề: router lùi thật ({res.status_code})"
        assert await _dong_casbin(az10["dich"]["id"]) == [("g", "role:user")], "xoá hàng loạt lùi mà tài khoản mất vai"

    async def test_xoa_hang_loat_thanh_cong_go_dong_phan_quyen(self, client, az10):
        res = await _goi(client, "POST", BULK_URL, az10["h"], json={"action": "delete", "user_ids": [az10["dich"]["id"]]})
        assert res.status_code == 200 and not await _co_user(az10["dich"]["id"]), f"tiền đề: xoá được: {res.text}"
        assert await _dong_casbin(az10["dich"]["id"]) == [], "xoá hàng loạt để lại dòng phân quyền mồ côi"


# =============================================================================
# (11) GÓI B LƯỢT 2 — R60 (owner 29-11): QUẢN LÝ TẠO TÀI KHOẢN PHẢI GẮN ĐƠN VỊ MÌNH QUẢN LÝ
# =============================================================================
#
# Chủ sở hữu: ``deps.resolve_new_user_unit`` (CÙNG phạm vi với danh sách — ``resolve_user_directory_scope``). Ca âm khẳng
# định TRƯỚC "không có tài khoản nào được tạo", rồi mới tới mã + câu.

async def _don_vi_cua_username(username: str):
    async with AsyncSessionLocal() as session:
        return (await session.execute(
            select(models.User.unit_id).where(models.User.username == username)
        )).scalar_one()


@pytest_asyncio.fixture
async def az11(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    nguoi = {
        "admin": await _tao_user("az11_admin", "admin", None),
        "mgr1": await _tao_user("az11_mgr1", "manager", UNIT_A),  # quản lý đúng MỘT đơn vị (A)
        "mgr2": await _tao_user("az11_mgr2", "manager", UNIT_A),  # quản lý HAI đơn vị (A, B)
        "mgr0": await _tao_user("az11_mgr0", "manager", UNIT_A),  # User.unit_id = A nhưng KHÔNG quản lý đơn vị nào
    }
    await _gan_quan_ly(nguoi["mgr1"]["id"], UNIT_A)
    await _gan_quan_ly(nguoi["mgr2"]["id"], UNIT_A)
    await _gan_quan_ly(nguoi["mgr2"]["id"], UNIT_B)
    return nguoi


@pytest.mark.asyncio
class TestAZ11QuanLyTaoTaiKhoanGanDonVi:

    async def _tao(self, client, az11, ai: str, username: str, unit_id=None):
        h = await _cookie(client, az11[ai])
        data = {"username": username, "email": f"{username}@example.com", "password": MAT_KHAU_F154,
                "full_name": f"AZ11 {username}", "role": "officer"}
        if unit_id is not None:
            data["unit_id"] = str(unit_id)
        return await _goi(client, "POST", USERS_URL, h, data=data)

    async def test_quan_ly_mot_don_vi_tao_tai_khoan_tu_dien_don_vi(self, client, az11):
        res = await self._tao(client, az11, "mgr1", "az11_tu_dien")
        assert res.status_code == 201, res.text
        assert await _don_vi_cua_username("az11_tu_dien") == UNIT_A

    async def test_quan_ly_tao_tai_khoan_don_vi_ngoai_pham_vi_bi_tu_choi(self, client, az11):
        res = await self._tao(client, az11, "mgr1", "az11_ngoai_pv", unit_id=UNIT_B)
        assert not await _co_username("az11_ngoai_pv"), f"tạo được tài khoản ở đơn vị ngoài phạm vi ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (404, CAU_404_DON_VI_NGOAI_PHAM_VI), res.text

    async def test_quan_ly_tao_tai_khoan_don_vi_khong_ton_tai_cung_cau_ngoai_pham_vi(self, client, az11):
        # R68: đơn vị KHÔNG tồn tại và đơn vị ngoài phạm vi CÓ tồn tại (B) phải ra CÙNG (mã, câu) — khác nhau là lộ tồn tại.
        khong_co = await self._tao(client, az11, "mgr1", "az11_khong_co_dv", unit_id=DON_VI_KHONG_TON_TAI)
        assert not await _co_username("az11_khong_co_dv"), f"tạo được tài khoản ở đơn vị không tồn tại ({khong_co.status_code})"
        ngoai = await self._tao(client, az11, "mgr1", "az11_ngoai_pv_2", unit_id=UNIT_B)
        assert (khong_co.status_code, _chi_tiet(khong_co)) == (ngoai.status_code, _chi_tiet(ngoai)), (khong_co.text, ngoai.text)

    async def test_quan_ly_nhieu_don_vi_phai_chon_don_vi(self, client, az11):
        from app.core.deps import NEW_USER_UNIT_REQUIRED_DETAIL

        res = await self._tao(client, az11, "mgr2", "az11_chua_chon")
        assert not await _co_username("az11_chua_chon"), f"tạo được tài khoản không đơn vị ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (400, NEW_USER_UNIT_REQUIRED_DETAIL), res.text

    async def test_doi_chung_quan_ly_nhieu_don_vi_chon_don_vi_trong_pham_vi(self, client, az11):
        res = await self._tao(client, az11, "mgr2", "az11_chon_b", unit_id=UNIT_B)
        assert res.status_code == 201, res.text
        assert await _don_vi_cua_username("az11_chon_b") == UNIT_B

    async def test_quan_ly_khong_don_vi_quan_ly_khong_tao_duoc_tai_khoan(self, client, az11):
        from app.core.deps import NEW_USER_NO_MANAGED_UNIT_DETAIL

        res = await self._tao(client, az11, "mgr0", "az11_khong_dv")
        assert not await _co_username("az11_khong_dv"), f"Quản lý không đơn vị vẫn tạo được ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (403, NEW_USER_NO_MANAGED_UNIT_DETAIL), res.text

    async def test_doi_chung_quan_tri_tao_tai_khoan_khong_can_don_vi(self, client, az11):
        res = await self._tao(client, az11, "admin", "az11_qt_tao")
        assert res.status_code == 201, res.text
        assert await _don_vi_cua_username("az11_qt_tao") is None

    async def test_quan_tri_tao_tai_khoan_don_vi_khong_ton_tai_cau_tieng_viet(self, client, az11):
        # R73 (owner 30-11): đường Quản trị, đơn vị không tồn tại ⇒ 404 câu tiếng Việt (viết tay), thay "Organization unit not found".
        res = await self._tao(client, az11, "admin", "az11_qt_khong_dv", unit_id=DON_VI_KHONG_TON_TAI)
        assert not await _co_username("az11_qt_khong_dv"), f"tạo được tài khoản ở đơn vị không tồn tại ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (404, CAU_404_DON_VI_KHONG_TON_TAI), res.text


# =============================================================================
# (12) GÓI B LƯỢT 2 — R61 (owner 29-11): /api/admin/users/statistics ĐẾM THEO ĐƠN VỊ QUẢN LÝ
# =============================================================================
#
# Chủ sở hữu: ``deps.resolve_user_directory_scope`` (qua ``get_user_admin_directory_scope``) — CÙNG phạm vi với ``/list``.
# Dữ liệu có người đơn vị B và Quản trị không đơn vị ⇒ "đơn vị A" ≠ "toàn trường".
STATS_URL = f"{USERS_URL}/statistics"
MA_NHAT_KY_AZ12 = 987650


@pytest_asyncio.fixture
async def az12(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    nguoi = {
        "admin": await _tao_user("az12_admin", "admin", None),
        "mgr": await _tao_user("az12_mgr_a", "manager", UNIT_A),
        "mgr_khong_dv": await _tao_user("az12_mgr_khong_dv", "manager", UNIT_A),
        "officer_a": await _tao_user("az12_officer_a", "officer", UNIT_A),
        "officer_b": await _tao_user("az12_officer_b", "officer", UNIT_B),
    }
    await _gan_quan_ly(nguoi["mgr"]["id"], UNIT_A)
    enf = app.state.enforcer
    await enf.add_policy(*QUYEN_QUAN_LY_USERS)  # Quản lý có tính năng "Quản lý Users" ⇒ tới được /statistics
    try:
        yield nguoi
    finally:
        await enf.remove_policy(*QUYEN_QUAN_LY_USERS)


@pytest.mark.asyncio
class TestAZ12ThongKeTheoDonVi:

    async def _thong_ke(self, client, az12, ai: str):
        h = await _cookie(client, az12[ai])
        res = await _goi(client, "GET", STATS_URL, h)
        assert res.status_code == 200, f"tiền đề: tới được /statistics: {res.text}"
        return res.json()

    async def test_thong_ke_quan_ly_dem_theo_don_vi_quan_ly(self, client, az12):
        body = await self._thong_ke(client, az12, "mgr")
        assert body["total_users"] == await _dem_user([UNIT_A])

    async def test_thong_ke_quan_ly_dem_theo_vai_khop_pham_vi(self, client, az12):
        body = await self._thong_ke(client, az12, "mgr")
        assert sum(body["users_by_role"].values()) == await _dem_user([UNIT_A])

    async def test_thong_ke_quan_ly_khong_don_vi_quan_ly_ra_0(self, client, az12):
        body = await self._thong_ke(client, az12, "mgr_khong_dv")
        assert body["total_users"] == 0

    async def test_doi_chung_thong_ke_quan_tri_toan_truong(self, client, az12):
        body = await self._thong_ke(client, az12, "admin")
        assert body["total_users"] == await _dem_user()

    async def test_thong_ke_quan_ly_khong_lo_nhat_ky_toan_truong(self, client, az12):
        async with AsyncSessionLocal() as session:
            async with session.begin():
                session.add(models.UserActivityLog(
                    actor_id=az12["admin"]["id"], action="create_user", resource_type="user",
                    resource_id=MA_NHAT_KY_AZ12, description="AZ12 nhật ký thao tác tài khoản",
                ))
        qt = await self._thong_ke(client, az12, "admin")
        assert MA_NHAT_KY_AZ12 in {a.get("resource_id") for a in qt["recent_activities"]}, "tiền đề: nhật ký đã ghi và Quản trị thấy"
        body = await self._thong_ke(client, az12, "mgr")
        assert body["recent_activities"] == []


# =============================================================================
# (13) GÓI B LƯỢT 2 — CODEX LƯỢT 1 K1 (CHẶN): CÔNG CỤ QUẢN TRỊ TOÀN TRƯỜNG DƯỚI /api/admin/users/* CHỈ QUẢN TRỊ
# =============================================================================
#
# Vai không phải Quản trị được cấp wildcard ``/api/admin/users/*`` (tính năng "Quản lý Users" / mẫu ``user_manager``) tới được
# bốn route docstring "(Admin only)": ``GET /sync/status`` (đọc toàn trường: id / username / vai lệch), ``POST /sync`` (GHI vai
# CSDL theo Casbin), ``POST /leads/bulk-assign``, ``POST /leads/import``. Chủ sở hữu: ``deps.require_admin`` gọi đầu thân route.
SYNC_STATUS_URL = f"{SYNC_URL}/status"
LEADS_IMPORT_URL = f"{USERS_URL}/leads/import"
LEADS_BULK_ASSIGN_URL = f"{USERS_URL}/leads/bulk-assign"


@pytest_asyncio.fixture
async def az13(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    nguoi = {
        "admin": await _tao_user("az13_admin", "admin", None),
        "mgr": await _tao_user("az13_mgr_a", "manager", UNIT_A),
        "user_a": await _tao_user("az13_user_a", "user", UNIT_A),
        "officer_b_lech": await _tao_user("az13_officer_b_lech", "officer", UNIT_B),
    }
    await _gan_quan_ly(nguoi["mgr"]["id"], UNIT_A)
    # Tài khoản đơn vị B LỆCH vai (CSDL officer, Casbin thêm role:admin) ⇒ sync/status (nếu cho qua) liệt kê nó.
    await _them_vai_casbin(nguoi["officer_b_lech"]["id"], "role:admin")
    enf = app.state.enforcer
    await enf.load_policy()
    await enf.add_policy(*QUYEN_QUAN_LY_USERS)
    try:
        yield nguoi
    finally:
        await enf.remove_policy(*QUYEN_QUAN_LY_USERS)


@pytest.mark.asyncio
class TestAZ13CongCuQuanTriChiQuanTri:

    async def test_sync_status_vai_co_tinh_nang_khong_phai_quan_tri_bi_tu_choi(self, client, az13):
        h = await _cookie(client, az13["mgr"])
        res = await _goi(client, "GET", SYNC_STATUS_URL, h)
        assert (res.status_code, _chi_tiet(res)) == (403, CAU_CHI_QUAN_TRI), res.text

    async def test_sync_post_vai_co_tinh_nang_khong_phai_quan_tri_bi_tu_choi(self, client, az13):
        # Đích ``user`` cùng đơn vị + dòng Casbin role:officer: cổng gói A (phạm vi + cấp vai) CHO QUA ⇒ chỉ cổng Quản trị chặn.
        dich = az13["user_a"]
        await _them_vai_casbin(dich["id"], "role:officer")
        h = await _cookie(client, az13["mgr"])
        res = await _goi(client, "POST", SYNC_URL, h, json={"user_ids": [dich["id"]]})
        assert await _cot(dich["id"], "role") == "user", f"vai không phải Quản trị đồng bộ được vai ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (403, CAU_CHI_QUAN_TRI), res.text

    async def test_leads_import_vai_co_tinh_nang_khong_phai_quan_tri_bi_tu_choi(self, client, az13):
        import io

        tep = f"full_name,phone,source,unit_id\nAZ13 Lead nhap,0912001301,website,{UNIT_A}\n".encode("utf-8")
        h = await _cookie(client, az13["mgr"])
        client.cookies.clear()
        res = await client.post(LEADS_IMPORT_URL, headers=h, files={"file": ("az13.csv", io.BytesIO(tep), "text/csv")})
        async with AsyncSessionLocal() as session:
            co_lead = (await session.execute(
                select(models.Lead.id).where(models.Lead.phone == "0912001301")
            )).first() is not None
        assert not co_lead, f"vai không phải Quản trị nhập được lead ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (403, CAU_CHI_QUAN_TRI), res.text

    async def test_leads_bulk_assign_vai_co_tinh_nang_khong_phai_quan_tri_bi_tu_choi(self, client, az13):
        h = await _cookie(client, az13["mgr"])
        res = await _goi(client, "POST", LEADS_BULK_ASSIGN_URL, h, json={"lead_ids": [987654321]})
        assert (res.status_code, _chi_tiet(res)) == (403, CAU_CHI_QUAN_TRI), res.text

    async def test_doi_chung_quan_tri_xem_sync_status(self, client, az13):
        h = await _cookie(client, az13["admin"])
        res = await _goi(client, "GET", SYNC_STATUS_URL, h)
        assert res.status_code == 200, res.text
        assert az13["officer_b_lech"]["id"] in {u["user_id"] for u in res.json()["mismatched_users"]}

    async def test_doi_chung_quan_tri_dong_bo_vai(self, client, az13):
        dich = az13["user_a"]
        await _them_vai_casbin(dich["id"], "role:officer")
        h = await _cookie(client, az13["admin"])
        res = await _goi(client, "POST", SYNC_URL, h, json={"user_ids": [dich["id"]]})
        assert res.status_code == 200, res.text
        assert await _cot(dich["id"], "role") == "officer"


# =============================================================================
# (14) GÓI B LƯỢT 3 — R65 (owner 30-11, Codex rà lại K5 chặn 1): PUT /api/admin/users/{id} ĐỔI ĐƠN VỊ
# =============================================================================
#
# Chủ sở hữu: ``deps.resolve_user_unit_change`` (CÙNG tập với R60 — ``deps.user_admin_unit_choices``). Quản lý có tính năng
# "Quản lý Users" (``/api/admin/users/*``) sửa được cán bộ đơn vị mình (cổng phạm vi + cấp vai qua), nhưng đơn vị ĐÍCH phải
# thuộc đơn vị mình quản lý và không được bỏ trống. Ca âm khẳng định TRƯỚC "đơn vị người đích không đổi", rồi mới tới mã + câu.

async def _don_vi_user(user_id: int):
    return await _cot(user_id, "unit_id")


@pytest_asyncio.fixture
async def az14(client: AsyncClient, seed_lead_dependencies, seed_other_unit, test_redis_client):
    nguoi = {
        "admin": await _tao_user("az14_admin", "admin", None),
        "mgr": await _tao_user("az14_mgr_a", "manager", UNIT_A),  # quản lý đúng MỘT đơn vị (A)
        "mgr2": await _tao_user("az14_mgr2_ab", "manager", UNIT_A),  # quản lý HAI đơn vị (A, B)
        "dich": await _tao_user("az14_dich_a", "officer", UNIT_A),
    }
    await _gan_quan_ly(nguoi["mgr"]["id"], UNIT_A)
    await _gan_quan_ly(nguoi["mgr2"]["id"], UNIT_A)
    await _gan_quan_ly(nguoi["mgr2"]["id"], UNIT_B)
    enf = app.state.enforcer
    await enf.add_policy(*QUYEN_QUAN_LY_USERS)  # Quản lý tới được PUT /api/admin/users/{id}
    try:
        yield nguoi
    finally:
        await enf.remove_policy(*QUYEN_QUAN_LY_USERS)
        for khoa in await test_redis_client.keys("user_blacklist:*"):  # đổi đơn vị ⇒ thu hồi truy cập người đích (F154)
            await test_redis_client.delete(khoa)


@pytest.mark.asyncio
class TestAZ14SuaTaiKhoanDoiDonVi:

    async def _sua(self, client, az14, ai: str, **data):
        h = await _cookie(client, az14[ai])
        return await _goi(client, "PUT", f"{USERS_URL}/{az14['dich']['id']}", h,
                          data={k: str(v) for k, v in data.items()})

    async def test_quan_ly_sua_tai_khoan_sang_don_vi_ngoai_pham_vi_bi_tu_choi(self, client, az14):
        res = await self._sua(client, az14, "mgr", unit_id=UNIT_B)
        assert await _don_vi_user(az14["dich"]["id"]) == UNIT_A, f"Quản lý A đẩy được tài khoản sang đơn vị B ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (404, CAU_404_DON_VI_NGOAI_PHAM_VI), res.text

    async def test_quan_ly_sua_tai_khoan_don_vi_khong_ton_tai_cung_cau_ngoai_pham_vi(self, client, az14):
        # R68: sửa sang đơn vị KHÔNG tồn tại và sang đơn vị ngoài phạm vi CÓ tồn tại (B) ⇒ CÙNG (mã, câu) — không lộ tồn tại.
        khong_co = await self._sua(client, az14, "mgr", unit_id=DON_VI_KHONG_TON_TAI)
        assert await _don_vi_user(az14["dich"]["id"]) == UNIT_A, f"đổi được đơn vị sang id không tồn tại ({khong_co.status_code})"
        ngoai = await self._sua(client, az14, "mgr", unit_id=UNIT_B)
        assert (khong_co.status_code, _chi_tiet(khong_co)) == (ngoai.status_code, _chi_tiet(ngoai)), (khong_co.text, ngoai.text)

    async def test_quan_tri_sua_tai_khoan_don_vi_khong_ton_tai_cau_tieng_viet(self, client, az14):
        # R73 (owner 30-11; thay ca đối chứng R68 "giữ câu cũ"): Quản trị thấy mọi đơn vị nên câu "không tồn tại" không lộ gì —
        # nay là câu tiếng Việt owner duyệt (viết tay), thay "Organization unit with id … not found.".
        res = await self._sua(client, az14, "admin", unit_id=DON_VI_KHONG_TON_TAI)
        assert await _don_vi_user(az14["dich"]["id"]) == UNIT_A, f"đổi được đơn vị sang id không tồn tại ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (404, CAU_404_DON_VI_KHONG_TON_TAI), res.text

    async def test_quan_ly_sua_tai_khoan_bo_trong_don_vi_bi_tu_choi(self, client, az14):
        res = await self._sua(client, az14, "mgr", unit_id=0)
        assert await _don_vi_user(az14["dich"]["id"]) == UNIT_A, f"Quản lý bỏ trống được đơn vị tài khoản ({res.status_code})"
        # R68: câu owner duyệt 30-11, viết tay để khoá đúng từng chữ.
        assert (res.status_code, _chi_tiet(res)) == (400, "Chỉ Quản trị được bỏ trống đơn vị của tài khoản."), res.text

    async def test_doi_chung_quan_ly_nhieu_don_vi_chuyen_trong_pham_vi(self, client, az14):
        res = await self._sua(client, az14, "mgr2", unit_id=UNIT_B)
        assert res.status_code == 200, res.text
        assert await _don_vi_user(az14["dich"]["id"]) == UNIT_B

    async def test_doi_chung_quan_ly_gui_lai_don_vi_hien_tai(self, client, az14):
        # Biểu mẫu gửi lại đúng đơn vị đang có (thuộc phạm vi) cùng ô khác ⇒ lưu được, không bị cổng mới chặn nhầm.
        res = await self._sua(client, az14, "mgr", unit_id=UNIT_A, full_name="AZ14 doi ten")
        assert res.status_code == 200, res.text
        assert await _cot(az14["dich"]["id"], "full_name") == "AZ14 doi ten"

    async def test_doi_chung_quan_tri_chuyen_don_vi_bat_ky(self, client, az14):
        res = await self._sua(client, az14, "admin", unit_id=UNIT_B)
        assert res.status_code == 200, res.text
        assert await _don_vi_user(az14["dich"]["id"]) == UNIT_B


# =============================================================================
# (15) GÓI B LƯỢT 3 — R66 (owner 30-11, Codex rà lại K5 chặn 2): GÁN LEAD THEO NGƯỜI QUẢN LÝ CTV KIỂM LẠI VỊ TỪ B2
# =============================================================================
#
# Chủ sở hữu: ``collaborator_service.collaborator_manager_rejection`` — gọi từ ``_claim_routing_officer_id`` (CTV gửi lead) và
# ``lead_service.create_lead`` (gán thẳng lead giới thiệu). Kịch bản Codex: cán bộ đang quản lý CTV đơn vị A bị chuyển sang B
# (hoặc đổi vai) SAU khi được đặt làm người quản lý — owner không cản việc ấy; lead mới phải ở đơn vị CTV, CHƯA gán người.
CTV_SUBMIT_URL = "/api/ctv/leads/submit"


async def _lead_theo_sdt(phone: str):
    async with AsyncSessionLocal() as session:
        row = (await session.execute(
            select(models.Lead.unit_id, models.Lead.assigned_officer_id, models.Lead.assignment_status)
            .where(models.Lead.phone == phone)
        )).first()
        return tuple(row) if row is not None else None


async def _sua_user(user_id: int, **values) -> None:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            await session.execute(update(models.User).where(models.User.id == user_id).values(**values))


async def _id_lead_theo_sdt(phone: str):
    async with AsyncSessionLocal() as session:
        return (await session.execute(select(models.Lead.id).where(models.Lead.phone == phone))).scalar_one_or_none()


@pytest_asyncio.fixture
async def az15(client: AsyncClient, seed_lead_dependencies, seed_other_unit, monkeypatch):
    # R69: lead CTV có người quản lý không hợp lệ đi qua tác vụ chia tự động (Celery) SAU commit — giả tác vụ cho MỌI ca của
    # lớp: ca R66 đọc trạng thái lead NGAY sau yêu cầu (chưa chia), ca R69 đọc lời gọi tác vụ.
    from unittest.mock import MagicMock

    import app.celery_utils as celery_utils

    chia = MagicMock()
    monkeypatch.setattr(celery_utils, "process_automatic_lead_assignment_task", chia)
    nguoi = {
        "chia": chia,
        "admin": await _tao_user("az15_admin", "admin", None),
        "officer_a": await _tao_user("az15_officer_a", "officer", UNIT_A),  # người quản lý CTV
        "ctv_user": await _tao_user("az15_ctv", "collaborator", UNIT_A),
    }
    async with AsyncSessionLocal() as session:
        async with session.begin():
            c = models.Collaborator(code="CTV-AZ-1501", full_name="AZ15 CTV", phone="0912001500", status="active",
                                    unit_id=UNIT_A, user_id=nguoi["ctv_user"]["id"],
                                    managed_by_officer_id=nguoi["officer_a"]["id"])
            session.add(c)
            await session.flush()
            nguoi["ctv"] = c.id
    return nguoi


@pytest.mark.asyncio
class TestAZ15GanLeadTheoNguoiQuanLyCTV:

    async def _ctv_gui(self, client, az15, phone: str):
        h = await _cookie(client, az15["ctv_user"])
        res = await _goi(client, "POST", CTV_SUBMIT_URL, h, json={"lead_data": {"full_name": f"AZ15 {phone}", "phone": phone}})
        assert res.status_code == 201, f"tiền đề: CTV gửi được lead: {res.text}"
        return await _lead_theo_sdt(phone)

    async def test_lead_ctv_nguoi_quan_ly_da_chuyen_don_vi_vao_don_vi_ctv_chua_gan(self, client, az15):
        await _sua_user(az15["officer_a"]["id"], unit_id=UNIT_B)  # chuyển cán bộ sang B — owner không cản
        assert await self._ctv_gui(client, az15, "0912001511") == (UNIT_A, None, "pending")

    async def test_lead_ctv_nguoi_quan_ly_khong_con_la_can_bo_chua_gan(self, client, az15):
        await _sua_user(az15["officer_a"]["id"], role="user")  # đổi vai khỏi cán bộ, vẫn đơn vị A, vẫn hoạt động
        assert await self._ctv_gui(client, az15, "0912001512") == (UNIT_A, None, "pending")

    async def test_doi_chung_lead_ctv_nguoi_quan_ly_hop_le_gan_thang(self, client, az15):
        assert await self._ctv_gui(client, az15, "0912001513") == (UNIT_A, az15["officer_a"]["id"], "assigned")

    async def test_lead_ctv_nguoi_quan_ly_khong_hop_le_chuyen_chia_tu_dong(self, client, az15):
        # R69 (owner 30-11): người quản lý đã rời đơn vị CTV ⇒ lead (ở đơn vị CTV, chưa gán — ca R66) vào CHÍNH tác vụ chia tự
        # động của lead tạo thường, đúng một lần, với id của lead vừa tạo.
        await _sua_user(az15["officer_a"]["id"], unit_id=UNIT_B)
        await self._ctv_gui(client, az15, "0912001514")
        lead_id = await _id_lead_theo_sdt("0912001514")
        az15["chia"].delay.assert_called_once_with(lead_id)

    async def test_doi_chung_lead_ctv_nguoi_quan_ly_hop_le_khong_goi_chia(self, client, az15):
        # Người quản lý hợp lệ ⇒ gán thẳng (ca R66 đối chứng), không đưa vào chia tự động.
        await self._ctv_gui(client, az15, "0912001515")
        az15["chia"].delay.assert_not_called()

    async def test_lead_ctv_doc_lap_chuyen_chia_tu_dong(self, client, az15):
        # R72 (owner 30-11): CTV ĐỘC LẬP (không có người quản lý) ⇒ lead mới vào CHÍNH tác vụ chia tự động của R69, đúng một lần,
        # với id lead vừa tạo. Dòng CTV sửa thẳng (bỏ người quản lý), không qua cổng sửa CTV.
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await session.execute(
                    update(models.Collaborator).where(models.Collaborator.id == az15["ctv"]).values(managed_by_officer_id=None)
                )
        await self._ctv_gui(client, az15, "0912001516")
        lead_id = await _id_lead_theo_sdt("0912001516")
        az15["chia"].delay.assert_called_once_with(lead_id)

    async def _quan_tri_tao_lead_gioi_thieu(self, client, az15, monkeypatch, phone: str, unit_id: int):
        # Lead KHÔNG gán thẳng ⇒ đi qua chia tự động (Celery) — giả tác vụ để kết quả "chưa gán" không bị lượt chia tự động
        # trong cùng yêu cầu che mất (chỉ đo quyết định gán thẳng).
        from unittest.mock import MagicMock

        import app.celery_utils as celery_utils

        monkeypatch.setattr(celery_utils, "process_automatic_lead_assignment_task", MagicMock())
        h = await _cookie(client, az15["admin"])
        res = await _goi(client, "POST", "/api/leads", h, json={
            "full_name": f"AZ15 GT {phone}", "phone": phone, "source": "website",
            "unit_id": unit_id, "referrer_id": az15["ctv"],
        })
        assert res.status_code == 201, f"tiền đề: Quản trị tạo được lead giới thiệu: {res.text}"
        return await _lead_theo_sdt(phone)

    async def test_tao_lead_gioi_thieu_nguoi_quan_ly_ctv_da_chuyen_don_vi_khong_gan_thang(self, client, az15, monkeypatch):
        # Cán bộ chuyển sang B; Quản trị tạo lead giới thiệu của CTV (đơn vị A) ở đơn vị B ⇒ mọi vế CŨ của gán thẳng đều đạt
        # (đang hoạt động, Cán bộ, cùng đơn vị lead, sẵn sàng) — chỉ vị từ B2 (cùng đơn vị CTV) chặn.
        await _sua_user(az15["officer_a"]["id"], unit_id=UNIT_B)
        lead = await self._quan_tri_tao_lead_gioi_thieu(client, az15, monkeypatch, "0912001521", UNIT_B)
        assert lead[1] is None, f"lead giới thiệu gán thẳng cho người quản lý CTV đã rời đơn vị CTV: {lead}"

    async def test_doi_chung_tao_lead_gioi_thieu_nguoi_quan_ly_ctv_hop_le_gan_thang(self, client, az15, monkeypatch):
        lead = await self._quan_tri_tao_lead_gioi_thieu(client, az15, monkeypatch, "0912001522", UNIT_A)
        assert lead[1] == az15["officer_a"]["id"], lead


# =============================================================================
# (16) GÓI B LƯỢT 3 — R67 (owner 30-11): GET /api/users/me/assignable-units — ĐƠN VỊ Ô CHỌN = ĐƠN VỊ CỔNG MÁY CHỦ
# =============================================================================
#
# Chủ sở hữu: ``deps.user_admin_unit_choices`` / ``deps.collaborator_unit_choices`` (route chỉ đọc lại). Cây đơn vị của Quản
# lý kèm đơn vị CON; cổng R60 / R65 không ⇒ ô chọn phải lấy từ đây, không từ cây.
ASSIGNABLE_UNITS_URL = "/api/users/me/assignable-units"
#: Đơn vị con của A dựng bằng id TƯỜNG MINH, trên dải id tự sinh — CÙNG khuôn ``seed_other_unit`` (``TestOrgData.UNIT_2`` =
#: 9001). Seed ghi ``organization_unit`` bằng id tường minh (UNIT_A = 1) mà KHÔNG đẩy sequence; ``TRUNCATE … RESTART IDENTITY``
#: đặt sequence về 1 ⇒ để CSDL tự sinh id thì đụng ``organization_unit_pkey`` (id 1) — lỗi setup CI biến thể 30-11.
DON_VI_CON_AZ16 = 9116


@pytest_asyncio.fixture
async def az16(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    nguoi = {
        "admin": await _tao_user("az16_admin", "admin", None),
        "mgr": await _tao_user("az16_mgr_a", "manager", UNIT_A),
    }
    await _gan_quan_ly(nguoi["mgr"]["id"], UNIT_A)
    async with AsyncSessionLocal() as session:
        async with session.begin():
            if await session.get(models.OrganizationUnit, DON_VI_CON_AZ16) is None:
                session.add(models.OrganizationUnit(
                    id=DON_VI_CON_AZ16, name="AZ16 đơn vị con của A", type="department", parent_id=UNIT_A,
                ))
    nguoi["don_vi_con"] = DON_VI_CON_AZ16
    return nguoi


@pytest.mark.asyncio
class TestAZ16DonViGanDuoc:

    async def _doc(self, client, az16, ai: str):
        h = await _cookie(client, az16[ai])
        res = await _goi(client, "GET", ASSIGNABLE_UNITS_URL, h)
        assert res.status_code == 200, res.text
        return res.json()

    async def test_don_vi_gan_duoc_cua_quan_ly_chi_don_vi_duoc_phan_cong(self, client, az16):
        body = await self._doc(client, az16, "mgr")
        assert body["user_unit_ids"] == [UNIT_A], f"kèm đơn vị con {az16['don_vi_con']}? {body}"

    async def test_don_vi_tao_ctv_cua_quan_ly_la_don_vi_cua_minh(self, client, az16):
        body = await self._doc(client, az16, "mgr")
        assert body["collaborator_unit_ids"] == [UNIT_A], body

    async def test_doi_chung_don_vi_gan_duoc_cua_quan_tri_la_ca_cay(self, client, az16):
        assert await self._doc(client, az16, "admin") == {"user_unit_ids": None, "collaborator_unit_ids": None}


# =============================================================================
# (17) GÓI B LƯỢT 4 — R70 (owner 30-11): QUYỀN THEO NGƯỜI QUẢN LÝ CTV ÁP CÙNG VỊ TỪ B2
# =============================================================================
#
# Chủ sở hữu: ``collaborator_service.collaborator_managed_by`` (Python: ``deps.get_collaborator_for_user``,
# ``lead_service.create_lead`` / ``update_lead``) và ``collaborator_managed_by_sql`` (SQL: danh sách CTV của Cán bộ, phạm vi
# thông báo nguồn CTV — danh sách lẫn bản ghi đơn lẻ). Kịch bản: cán bộ được đặt làm người quản lý CTV đơn vị A rồi bị chuyển
# sang B (owner không cản) — dựng thẳng bằng dòng CSDL lệch, KHÔNG qua cổng đặt người quản lý. Ca âm khẳng định bất biến CSDL
# trước khi tới mã + câu (khi có ghi).
DELIVERIES_URL = "/api/notification-deliveries"
CAU_CTV_GIOI_THIEU_404 = "CTV giới thiệu không tồn tại hoặc chưa kích hoạt"


async def _tao_thong_bao_ctv(collab_id: int) -> int:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            d = models.NotificationDelivery(
                event="ctv_claim_submitted", channel="zalo", recipient_kind="external", user_id=None,
                source_type="collaborator", source_id=collab_id, status="sent",
            )
            session.add(d)
            await session.flush()
            return d.id


async def _referrer_lead(lead_id: int):
    return await _cot_lead(lead_id, "referrer_id")


@pytest_asyncio.fixture
async def az17(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    nguoi = {
        "officer_giu": await _tao_user("az17_officer_giu", "officer", UNIT_A),  # vẫn ở đơn vị CTV
        "officer_chuyen": await _tao_user("az17_officer_chuyen", "officer", UNIT_B),  # đã rời đơn vị CTV (A) sang B
    }
    nguoi["ctv_giu"] = await _tao_ctv("CTV-AZ-1701", "0912001701", UNIT_A, managed_by=nguoi["officer_giu"]["id"])
    nguoi["ctv_chuyen"] = await _tao_ctv("CTV-AZ-1702", "0912001702", UNIT_A, managed_by=nguoi["officer_chuyen"]["id"])
    nguoi["tb_giu"] = await _tao_thong_bao_ctv(nguoi["ctv_giu"])
    nguoi["tb_chuyen"] = await _tao_thong_bao_ctv(nguoi["ctv_chuyen"])
    nguoi["lead_chuyen"] = await _tao_lead("AZ17 lead B", "0912001710", UNIT_B, officer_id=nguoi["officer_chuyen"]["id"])
    return nguoi


@pytest_asyncio.fixture
async def az17_ma_tran(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    """Ma trận người quản lý (trạng thái × vai × đơn vị) × CTV (đơn vị A / B). Dòng ghi thẳng (không qua cổng B2), id tự sinh
    chỉ trên ``user`` / ``collaborator`` (seed không ghi id tường minh vào hai bảng này)."""
    mat_khau = get_password_hash(MAT_KHAU)
    user_ids, collab_ids = [], []
    async with AsyncSessionLocal() as session:
        async with session.begin():
            i = 0
            for trang_thai in ("active", "inactive"):
                for vai in ("officer", "manager", "admin", "accountant", "user"):
                    for don_vi in (UNIT_A, UNIT_B, None):
                        i += 1
                        u = models.User(
                            username=f"az17_mt_{i:02d}", email=f"az17_mt_{i:02d}@az.test", password_hash=mat_khau,
                            role=vai, status=trang_thai, full_name=f"AZ17 MT {i:02d}", unit_id=don_vi,
                        )
                        session.add(u)
                        await session.flush()
                        user_ids.append(u.id)
                        for don_vi_ctv in (UNIT_A, UNIT_B):
                            c = models.Collaborator(
                                code=f"CTV-AZ17-{len(collab_ids) + 1:03d}", full_name="AZ17 MT CTV",
                                phone=f"0917{len(collab_ids) + 1:06d}", status="active", unit_id=don_vi_ctv,
                                managed_by_officer_id=u.id,
                            )
                            session.add(c)
                            await session.flush()
                            collab_ids.append(c.id)
    return {"user_ids": user_ids, "collab_ids": collab_ids}


@pytest.mark.asyncio
class TestAZ17QuyenXemTheoNguoiQuanLyCTV:

    async def _xem(self, client, az17, ai: str, ctv: str):
        h = await _cookie(client, az17[ai])
        return await _goi(client, "GET", f"{COLLAB_URL}/{az17[ctv]}", h)

    async def _ds_ctv(self, client, az17, ai: str) -> set:
        h = await _cookie(client, az17[ai])
        res = await _goi(client, "GET", COLLAB_URL, h, params={"limit": 100})
        assert res.status_code == 200, res.text
        return _ids(res.json(), "collaborators")

    async def _tao_lead_gioi_thieu(self, client, az17, ai: str, ctv: str, phone: str):
        h = await _cookie(client, az17[ai])
        return await _goi(client, "POST", "/api/leads", h, json={
            "full_name": f"AZ17 GT {phone}", "phone": phone, "source": "website", "referrer_id": az17[ctv],
        })

    async def _ds_thong_bao(self, client, az17, ai: str) -> set:
        h = await _cookie(client, az17[ai])
        res = await _goi(client, "GET", DELIVERIES_URL, h, params={"source_type": "collaborator", "page_size": 200})
        assert res.status_code == 200, res.text
        return _ids(res.json(), "deliveries")

    async def _mo_thong_bao(self, client, az17, ai: str, tb: str):
        h = await _cookie(client, az17[ai])
        return await _goi(client, "GET", f"{DELIVERIES_URL}/{az17[tb]}", h)

    async def test_can_bo_da_chuyen_don_vi_khong_xem_duoc_ctv(self, client, az17):
        res = await self._xem(client, az17, "officer_chuyen", "ctv_chuyen")
        assert res.status_code == 404, f"cán bộ đã rời đơn vị CTV vẫn xem được CTV: {res.status_code} {res.text}"

    async def test_doi_chung_can_bo_cung_don_vi_xem_duoc_ctv(self, client, az17):
        res = await self._xem(client, az17, "officer_giu", "ctv_giu")
        assert res.status_code == 200, res.text

    async def test_can_bo_da_chuyen_don_vi_khong_thay_ctv_trong_danh_sach(self, client, az17):
        assert az17["ctv_chuyen"] not in await self._ds_ctv(client, az17, "officer_chuyen")

    async def test_doi_chung_can_bo_cung_don_vi_thay_ctv_trong_danh_sach(self, client, az17):
        assert az17["ctv_giu"] in await self._ds_ctv(client, az17, "officer_giu")

    async def test_can_bo_da_chuyen_don_vi_khong_dung_ctv_lam_nguoi_gioi_thieu(self, client, az17):
        res = await self._tao_lead_gioi_thieu(client, az17, "officer_chuyen", "ctv_chuyen", "0912001721")
        assert await _lead_theo_sdt("0912001721") is None, f"tạo được lead giới thiệu bằng CTV không còn quản lý ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (404, CAU_CTV_GIOI_THIEU_404), res.text

    async def test_doi_chung_can_bo_cung_don_vi_dung_ctv_lam_nguoi_gioi_thieu(self, client, az17):
        res = await self._tao_lead_gioi_thieu(client, az17, "officer_giu", "ctv_giu", "0912001722")
        assert res.status_code == 201, res.text
        assert await _referrer_lead(res.json()["id"]) == az17["ctv_giu"]

    async def test_can_bo_da_chuyen_don_vi_khong_gan_ctv_khi_sua_lead(self, client, az17):
        h = await _cookie(client, az17["officer_chuyen"])
        res = await _goi(client, "PUT", f"/api/leads/{az17['lead_chuyen']}", h, json={"referrer_id": az17["ctv_chuyen"]})
        assert await _referrer_lead(az17["lead_chuyen"]) is None, f"gắn được CTV không còn quản lý vào lead ({res.status_code})"
        assert (res.status_code, _chi_tiet(res)) == (404, CAU_CTV_GIOI_THIEU_404), res.text

    async def test_can_bo_da_chuyen_don_vi_khong_thay_thong_bao_ctv(self, client, az17):
        assert az17["tb_chuyen"] not in await self._ds_thong_bao(client, az17, "officer_chuyen")

    async def test_can_bo_da_chuyen_don_vi_khong_mo_duoc_thong_bao_ctv(self, client, az17):
        res = await self._mo_thong_bao(client, az17, "officer_chuyen", "tb_chuyen")
        assert res.status_code == 404, f"cán bộ đã rời đơn vị CTV vẫn mở được thông báo CTV: {res.status_code} {res.text}"

    async def test_doi_chung_can_bo_cung_don_vi_thay_thong_bao_ctv(self, client, az17):
        assert az17["tb_giu"] in await self._ds_thong_bao(client, az17, "officer_giu")

    async def test_doi_chung_can_bo_cung_don_vi_mo_duoc_thong_bao_ctv(self, client, az17):
        res = await self._mo_thong_bao(client, az17, "officer_giu", "tb_giu")
        assert res.status_code == 200, res.text

    async def test_vi_tu_b2_ban_sql_bang_ban_python(self, az17_ma_tran):
        # CLAUDE.md §7: hai bản của MỘT vị từ. Tập cặp (CTV, người) bản SQL chọn PHẢI đúng bằng tập cặp bản Python nhận, trên
        # CÙNG dữ liệu CSDL (đọc lại từ phiên mới).
        from app.services.collaborator_service import collaborator_managed_by, collaborator_managed_by_sql

        cids, uids = az17_ma_tran["collab_ids"], az17_ma_tran["user_ids"]
        async with AsyncSessionLocal() as session:
            users = (await session.execute(select(models.User).where(models.User.id.in_(uids)))).scalars().all()
            collabs = (await session.execute(
                select(models.Collaborator).where(models.Collaborator.id.in_(cids))
            )).scalars().all()
            ban_sql = {tuple(r) for r in (await session.execute(
                select(models.Collaborator.id, models.User.id).where(
                    models.Collaborator.id.in_(cids),
                    models.User.id.in_(uids),
                    collaborator_managed_by_sql(models.User.id),
                )
            )).all()}
        ban_python = {(c.id, u.id) for c in collabs for u in users if collaborator_managed_by(c, u)}
        assert 0 < len(ban_python) < len(collabs), f"tiền đề: ma trận phải có cả cặp đạt lẫn cặp trượt ({len(ban_python)})"
        assert ban_sql == ban_python, f"SQL thừa {sorted(ban_sql - ban_python)} · SQL thiếu {sorted(ban_python - ban_sql)}"


# =============================================================================
# (18) GÓI B LƯỢT 5 — R74 (owner 30-11, khớp Q-B3): KẾ TOÁN XEM CHI TIẾT CTV TOÀN TRƯỜNG, CHỈ XEM
# =============================================================================
#
# Chủ sở hữu: ``deps.get_collaborator_for_read`` (cổng ĐỌC, ``COLLABORATOR_READ_ALL_ROLES``) — chỉ nối vào
# ``GET /api/collaborators/{id}``. Đường ghi giữ ``deps.get_collaborator_for_user`` + ``require_admin_or_manager``. Kế toán ở
# đơn vị A, CTV ở đơn vị B (không người quản lý) ⇒ "toàn trường" khác "đơn vị mình". Ca đối chứng sửa / tạm ngưng khẳng định
# bất biến CSDL (không đổi), sau tiền đề ``status < 500``.


async def _cot_ctv(collab_id: int, cot: str):
    async with AsyncSessionLocal() as session:
        return (await session.execute(
            select(getattr(models.Collaborator, cot)).where(models.Collaborator.id == collab_id)
        )).scalar_one()


@pytest_asyncio.fixture
async def az18(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    nguoi = {"ke_toan": await _tao_user("az18_ke_toan_a", "accountant", UNIT_A)}
    nguoi["ctv_b"] = await _tao_ctv("CTV-AZ-1801", "0912001801", UNIT_B)
    nguoi["ten_goc"] = await _cot_ctv(nguoi["ctv_b"], "full_name")
    return nguoi


@pytest.mark.asyncio
class TestAZ18KeToanXemChiTietCTV:

    async def _goi_ke_toan(self, client, az18, method: str, url: str, **kw):
        h = await _cookie(client, az18["ke_toan"])
        return await _goi(client, method, url, h, **kw)

    async def test_ke_toan_xem_duoc_chi_tiet_ctv_don_vi_khac(self, client, az18):
        res = await self._goi_ke_toan(client, az18, "GET", f"{COLLAB_URL}/{az18['ctv_b']}")
        assert res.status_code == 200, f"Kế toán không xem được chi tiết CTV đơn vị khác: {res.status_code} {res.text}"
        assert res.json()["id"] == az18["ctv_b"], res.text

    async def test_doi_chung_ke_toan_thay_ctv_don_vi_khac_trong_danh_sach(self, client, az18):
        # Q-B3: danh sách của Kế toán toàn trường — CÙNG phạm vi với chi tiết (ca trên).
        res = await self._goi_ke_toan(client, az18, "GET", COLLAB_URL, params={"limit": 100})
        assert res.status_code == 200, res.text
        assert az18["ctv_b"] in _ids(res.json(), "collaborators")

    async def test_doi_chung_ke_toan_khong_sua_duoc_ctv(self, client, az18):
        res = await self._goi_ke_toan(client, az18, "PUT", f"{COLLAB_URL}/{az18['ctv_b']}", json={"full_name": "AZ18 bi sua"})
        assert res.status_code < 500, res.text
        assert await _cot_ctv(az18["ctv_b"], "full_name") == az18["ten_goc"], f"Kế toán sửa được CTV ({res.status_code})"

    async def test_doi_chung_ke_toan_khong_tam_ngung_duoc_ctv(self, client, az18):
        res = await self._goi_ke_toan(client, az18, "POST", f"{COLLAB_URL}/{az18['ctv_b']}/suspend")
        assert res.status_code < 500, res.text
        assert await _cot_ctv(az18["ctv_b"], "status") == "active", f"Kế toán tạm ngưng được CTV ({res.status_code})"


# =============================================================================
# (19) GÓI B LƯỢT 6 — K1 CODEX RÀ LẠI LẦN 2: ĐUA VỊ TỪ B2 Ở ĐƯỜNG CHỐT GÁN / GẮN THEO NGƯỜI QUẢN LÝ CTV
# =============================================================================
#
# Chủ sở hữu: ``collaborator_service.lock_qualified_collaborator_manager`` (khoá ``FOR SHARE`` dòng người quản lý + CHÍNH vị từ B2
# trên hàng đọc dưới khoá; giữ tới commit). Hai loại ca, mỗi ca một bất biến:
# - ca "a" (đọc lại): móc chen TRƯỚC lần khoá, SAU lần kiểm cũ; phiên khác khoá cán bộ / đổi vai ``user`` (giữ đơn vị) và COMMIT
#   ⇒ lần đọc dưới khoá phải thấy. Khuôn ``TestAZ9…::test_sua_ctv_khoa_roi_doc_lai_cung_vi_tu``.
# - ca "b" (khoá): móc chen SAU lần khoá, trước khi ghi lead; phiên khác THỬ đổi dòng người (chờ ≤ 1 giây) ⇒ phải bị chặn tới
#   commit. Bất biến đọc SAU commit: không có "lead gắn theo người ấy VÀ người ấy đã không còn hợp lệ".
# Tiền đề (không phải bất biến thứ hai): móc chạy đúng một lần; ca "a" — phiên khác commit được.


async def _doi_user_phien_khac(user_id: int, **values) -> bool:
    """Phiên RIÊNG đổi dòng ``user`` và COMMIT; chờ khoá dòng tối đa 1 giây (không treo ca). ``True`` = đã commit; ``False`` = dòng
    đang bị giao dịch khác khoá (SQLSTATE 55P03). Lỗi khác ném tiếp."""
    from sqlalchemy.exc import DBAPIError

    from app.repositories.council_decision_repository import db_error_codes

    try:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                await session.execute(text("SET LOCAL lock_timeout = '1s'"))
                await session.execute(update(models.User).where(models.User.id == user_id).values(**values))
    except DBAPIError as exc:
        if db_error_codes(exc)[0] == "55P03":
            return False
        raise
    return True


async def _cot_user(user_id: int, cot: str):
    async with AsyncSessionLocal() as session:
        return (await session.execute(select(getattr(models.User, cot)).where(models.User.id == user_id))).scalar_one()


def _moc_cuoi_cong_som(monkeypatch, officer_id: int, ket_qua: list, **values) -> None:
    """Ca "a" của tạo lead giới thiệu: chen vào ``assignment_service.is_officer_at_threshold`` — vế CUỐI của cổng sớm (chỉ chạy khi
    mọi vế trước đạt), TRƯỚC lần khoá dòng người quản lý. Phiên khác đổi dòng người ấy và commit."""
    from app.services import assignment_service

    goc = assignment_service.is_officer_at_threshold

    async def moc(db, officer, *a, **kw):
        if officer.id == officer_id and not ket_qua:
            ket_qua.append(await _doi_user_phien_khac(officer_id, **values))
        return await goc(db, officer, *a, **kw)

    monkeypatch.setattr(assignment_service, "is_officer_at_threshold", moc)


def _moc_truoc_ghi_lead(monkeypatch, user_id: int, ket_qua: list, **values) -> None:
    """Ca "b" của tạo lead: chen vào ``lead_service.calculate_lead_score`` — chạy SAU khối chốt người nhận / kiểm người giới thiệu,
    TRƯỚC khi ghi lead. Phiên khác THỬ đổi dòng người (chờ khoá ≤ 1 giây)."""
    from app.services import lead_service

    goc = lead_service.calculate_lead_score

    async def moc(*a, **kw):
        if not ket_qua:
            ket_qua.append(await _doi_user_phien_khac(user_id, **values))
        return await goc(*a, **kw)

    monkeypatch.setattr(lead_service, "calculate_lead_score", moc)


def _moc_khi_nap_ctv(monkeypatch, collab_id: int, user_id: int, ket_qua: list, **values) -> None:
    """Ca "a" của R70: chen vào ``CollaboratorRepository.get_by_id`` (nạp CTV người giới thiệu — SAU khi yêu cầu đã nạp người gọi,
    TRƯỚC lần kiểm R70). Phiên khác đổi dòng người gọi và commit."""
    from app.repositories.collaborator_repository import CollaboratorRepository

    goc = CollaboratorRepository.get_by_id

    async def moc(self, collaborator_id, *a, **kw):
        if collaborator_id == collab_id and not ket_qua:
            ket_qua.append(await _doi_user_phien_khac(user_id, **values))
        return await goc(self, collaborator_id, *a, **kw)

    monkeypatch.setattr(CollaboratorRepository, "get_by_id", moc)


def _moc_truoc_commit_cua_yeu_cau(monkeypatch, user_id: int, ket_qua: list, **values) -> None:
    """Gói P6 (nợ no-61) — dò "giữ khoá TỚI COMMIT" ở PHÚT CHÓT, từ phiên CSDL khác (không spy): chen vào ``AsyncSession.commit`` mà
    ROUTER gọi (``app.routers.*``) trên phiên đã ghi lead (có ``models.Lead`` trong identity map) — SAU mọi câu ghi, ngay TRƯỚC commit
    thật — rồi phiên RIÊNG THỬ đổi dòng ``user`` (chờ khoá ≤ 1 giây, ``_doi_user_phien_khac``). ``False`` ⇒ dòng còn bị khoá ⇒ khoá
    giữ tới tận commit của yêu cầu.

    Khác ``_moc_truoc_ghi_lead``: móc ấy dò ngay SAU lần khoá (trong ``calculate_lead_score``), nên một khoá bị NHẢ sau điểm đó
    (commit giữa chừng ở service, savepoint bị rollback, khoá dời sang giao dịch khác) vẫn qua phép dò — ca "khoá tới commit" cũ chỉ
    chứng minh khoá CÓ MẶT ở điểm ấy, không chứng minh nó CÒN ở lúc commit.

    Vì sao chỉ dò commit của router, và chỉ lần ĐẦU: một commit giữa chừng ở service (đúng thứ cần bắt) diễn ra khi khoá còn giữ nên
    dò ở đó vẫn "bị chặn" và che mất việc khoá nhả ngay sau — còn commit của router là lần commit CUỐI của yêu cầu. Bản đầu của móc
    dò ở mọi commit có lead và sẽ bỏ lọt ca "commit giữa chừng" ở đường sửa (``update_lead``: lead đã nằm sẵn trong identity map từ đầu
    yêu cầu). Phiên dò không có lead và không do router gọi nên không tự dính móc."""
    import sys

    from sqlalchemy.ext.asyncio import AsyncSession

    goc = AsyncSession.commit

    async def moc(self, *a, **kw):
        do_router = sys._getframe(1).f_globals.get("__name__", "").startswith("app.routers.")
        if not ket_qua and do_router and any(isinstance(o, models.Lead) for o in self.identity_map.values()):
            ket_qua.append(await _doi_user_phien_khac(user_id, **values))
        return await goc(self, *a, **kw)

    monkeypatch.setattr(AsyncSession, "commit", moc)


@pytest.mark.asyncio
class TestAZ19DuaViTuB2:

    async def _quan_tri_tao_lead_gioi_thieu(self, client, az15, headers: dict, phone: str):
        # Tác vụ chia tự động đã giả ở fixture ``az15`` (``az15["chia"]``) ⇒ "chưa gán" chỉ đo quyết định gán thẳng.
        res = await _goi(client, "POST", "/api/leads", headers, json={
            "full_name": f"AZ19 GT {phone}", "phone": phone, "source": "website",
            "unit_id": UNIT_A, "referrer_id": az15["ctv"],
        })
        assert res.status_code == 201, f"tiền đề: Quản trị tạo được lead giới thiệu: {res.text}"
        return await _lead_theo_sdt(phone)

    async def test_tao_lead_gioi_thieu_can_bo_bi_khoa_sau_kiem_khong_gan_thang(self, client, az15, monkeypatch):
        nguoi_quan_ly = az15["officer_a"]["id"]
        h = await _cookie(client, az15["admin"])
        da_doi: list = []
        _moc_cuoi_cong_som(monkeypatch, nguoi_quan_ly, da_doi, status="inactive")
        lead = await self._quan_tri_tao_lead_gioi_thieu(client, az15, h, "0912001901")
        assert da_doi == [True], f"tiền đề: móc chạy và phiên khác commit được trước lần khoá: {da_doi}"
        assert lead[1] != nguoi_quan_ly, f"lead gán thẳng cho cán bộ bị khoá giữa lúc kiểm và lúc chốt: {lead}"

    async def test_tao_lead_gioi_thieu_can_bo_doi_vai_user_sau_kiem_khong_gan_thang(self, client, az15, monkeypatch):
        # Đổi vai, GIỮ đơn vị — đúng chỗ bản cũ hở: dòng ~:1240 chỉ đọc lại đơn vị.
        nguoi_quan_ly = az15["officer_a"]["id"]
        h = await _cookie(client, az15["admin"])
        da_doi: list = []
        _moc_cuoi_cong_som(monkeypatch, nguoi_quan_ly, da_doi, role="user")
        lead = await self._quan_tri_tao_lead_gioi_thieu(client, az15, h, "0912001902")
        assert da_doi == [True], f"tiền đề: móc chạy và phiên khác commit được trước lần khoá: {da_doi}"
        assert lead[1] != nguoi_quan_ly, f"lead gán thẳng cho người đã đổi vai sang 'user' giữa lúc kiểm và lúc chốt: {lead}"

    async def test_tao_lead_gioi_thieu_can_bo_bi_khoa_sau_kiem_chuyen_chia_tu_dong(self, client, az15, monkeypatch):
        # Không gán thẳng ⇒ CHÍNH tác vụ chia tự động của lead tạo thường, đúng một lần, với id lead vừa tạo (như R69 / R72).
        h = await _cookie(client, az15["admin"])
        da_doi: list = []
        _moc_cuoi_cong_som(monkeypatch, az15["officer_a"]["id"], da_doi, status="inactive")
        await self._quan_tri_tao_lead_gioi_thieu(client, az15, h, "0912001903")
        assert da_doi == [True], f"tiền đề: móc chạy và phiên khác commit được trước lần khoá: {da_doi}"
        az15["chia"].delay.assert_called_once_with(await _id_lead_theo_sdt("0912001903"))

    async def test_tao_lead_gioi_thieu_khoa_nguoi_quan_ly_toi_commit(self, client, az15, monkeypatch):
        nguoi_quan_ly = az15["officer_a"]["id"]
        h = await _cookie(client, az15["admin"])
        da_doi: list = []
        _moc_truoc_ghi_lead(monkeypatch, nguoi_quan_ly, da_doi, status="inactive")
        lead = await self._quan_tri_tao_lead_gioi_thieu(client, az15, h, "0912001904")
        assert len(da_doi) == 1, "tiền đề: móc phải chạy"
        trang_thai = await _cot_user(nguoi_quan_ly, "status")
        assert not (lead[1] == nguoi_quan_ly and trang_thai != "active"), (
            f"lead gán cho người quản lý bị khoá trước khi yêu cầu commit (phiên khác commit được: {da_doi[0]}): "
            f"lead={lead}, trạng thái={trang_thai}"
        )

    async def _can_bo_tao_lead_gioi_thieu(self, client, az17, headers: dict, phone: str):
        return await _goi(client, "POST", "/api/leads", headers, json={
            "full_name": f"AZ19 R70 {phone}", "phone": phone, "source": "website", "referrer_id": az17["ctv_giu"],
        })

    async def test_can_bo_doi_vai_user_sau_kiem_khong_dung_ctv_lam_nguoi_gioi_thieu(self, client, az17, monkeypatch):
        can_bo = az17["officer_giu"]["id"]
        h = await _cookie(client, az17["officer_giu"])
        da_doi: list = []
        _moc_khi_nap_ctv(monkeypatch, az17["ctv_giu"], can_bo, da_doi, role="user")
        res = await self._can_bo_tao_lead_gioi_thieu(client, az17, h, "0912001911")
        assert da_doi == [True], f"tiền đề: móc chạy và phiên khác commit được trước lần kiểm: {da_doi}"
        assert await _lead_theo_sdt("0912001911") is None, (
            f"tạo được lead giới thiệu bằng CTV sau khi người tạo đã đổi vai sang 'user' ({res.status_code})"
        )
        assert (res.status_code, _chi_tiet(res)) == (404, CAU_CTV_GIOI_THIEU_404), res.text

    async def test_can_bo_dung_ctv_lam_nguoi_gioi_thieu_khoa_toi_commit(self, client, az17, monkeypatch):
        can_bo = az17["officer_giu"]["id"]
        h = await _cookie(client, az17["officer_giu"])
        da_doi: list = []
        _moc_truoc_ghi_lead(monkeypatch, can_bo, da_doi, role="user")
        res = await self._can_bo_tao_lead_gioi_thieu(client, az17, h, "0912001912")
        assert res.status_code == 201, f"tiền đề: Cán bộ tạo được lead giới thiệu: {res.text}"
        assert len(da_doi) == 1, "tiền đề: móc phải chạy"
        nguoi_gioi_thieu = await _referrer_lead(res.json()["id"])
        vai = await _cot_user(can_bo, "role")
        assert not (nguoi_gioi_thieu == az17["ctv_giu"] and vai == "user"), (
            f"lead mang người giới thiệu CTV dù người tạo đã thành 'user' trước khi yêu cầu commit "
            f"(phiên khác commit được: {da_doi[0]})"
        )

    async def test_can_bo_doi_vai_user_sau_kiem_khong_gan_ctv_khi_sua_lead(self, client, az17, monkeypatch):
        can_bo = az17["officer_giu"]["id"]
        lead_id = await _tao_lead("AZ19 lead sua", "0912001913", UNIT_A, officer_id=can_bo)
        h = await _cookie(client, az17["officer_giu"])
        da_doi: list = []
        _moc_khi_nap_ctv(monkeypatch, az17["ctv_giu"], can_bo, da_doi, role="user")
        res = await _goi(client, "PUT", f"/api/leads/{lead_id}", h, json={"referrer_id": az17["ctv_giu"]})
        assert da_doi == [True], f"tiền đề: móc chạy và phiên khác commit được trước lần kiểm: {da_doi}"
        assert await _referrer_lead(lead_id) is None, (
            f"gắn được CTV vào lead sau khi người sửa đã đổi vai sang 'user' ({res.status_code})"
        )
        assert (res.status_code, _chi_tiet(res)) == (404, CAU_CTV_GIOI_THIEU_404), res.text

    # --- Gói P6 (nợ no-61): bằng chứng "khoá giữ TỚI COMMIT" — dò từ phiên khác ở phút chót, trước commit của yêu cầu ---------
    # Mỗi ca một bất biến: tới lúc yêu cầu sắp commit, dòng người vẫn BỊ KHOÁ (phiên khác đổi không được). Đối chứng sau commit
    # (khoá đã nhả, đổi được) chỉ để loại khả năng "bị chặn vì lý do khác / khoá rò sau commit".

    async def test_tao_lead_gioi_thieu_khoa_nguoi_quan_ly_con_giu_o_buoc_commit(self, client, az15, monkeypatch):
        nguoi_quan_ly = az15["officer_a"]["id"]
        h = await _cookie(client, az15["admin"])
        da_doi: list = []
        _moc_truoc_commit_cua_yeu_cau(monkeypatch, nguoi_quan_ly, da_doi, status="inactive")
        await self._quan_tri_tao_lead_gioi_thieu(client, az15, h, "0912001905")
        assert len(da_doi) == 1, "tiền đề: móc phải chạy đúng một lần, ở commit của router có lead"
        assert da_doi == [False], (
            f"khoá FOR SHARE dòng người quản lý đã NHẢ trước commit của yêu cầu — phiên khác đổi được dòng ấy ({da_doi})"
        )
        assert await _doi_user_phien_khac(nguoi_quan_ly, status="inactive") is True, "đối chứng: sau commit khoá phải nhả"

    async def test_can_bo_tao_lead_gan_ctv_khoa_chinh_minh_con_giu_o_buoc_commit(self, client, az17, monkeypatch):
        can_bo = az17["officer_giu"]["id"]
        h = await _cookie(client, az17["officer_giu"])
        da_doi: list = []
        _moc_truoc_commit_cua_yeu_cau(monkeypatch, can_bo, da_doi, role="user")
        res = await self._can_bo_tao_lead_gioi_thieu(client, az17, h, "0912001916")
        assert res.status_code == 201, f"tiền đề: Cán bộ tạo được lead giới thiệu: {res.text}"
        assert len(da_doi) == 1, "tiền đề: móc phải chạy đúng một lần, ở commit của router có lead"
        assert da_doi == [False], f"khoá dòng Cán bộ (R70) đã NHẢ trước commit — phiên khác đổi vai được ({da_doi})"
        assert await _doi_user_phien_khac(can_bo, role="user") is True, "đối chứng: sau commit khoá phải nhả"

    async def test_can_bo_sua_lead_gan_ctv_khoa_chinh_minh_con_giu_o_buoc_commit(self, client, az17, monkeypatch):
        can_bo = az17["officer_giu"]["id"]
        lead_id = await _tao_lead("AZ19 lead sua commit", "0912001917", UNIT_A, officer_id=can_bo)
        h = await _cookie(client, az17["officer_giu"])
        da_doi: list = []
        _moc_truoc_commit_cua_yeu_cau(monkeypatch, can_bo, da_doi, role="user")
        res = await _goi(client, "PUT", f"/api/leads/{lead_id}", h, json={"referrer_id": az17["ctv_giu"]})
        assert res.status_code == 200, f"tiền đề: Cán bộ gắn được CTV mình quản lý vào lead của mình: {res.text}"
        assert await _referrer_lead(lead_id) == az17["ctv_giu"], "tiền đề: lead đã mang người giới thiệu"
        assert len(da_doi) == 1, "tiền đề: móc phải chạy đúng một lần, ở commit của router có lead"
        assert da_doi == [False], f"khoá dòng Cán bộ (R70, đường sửa) đã NHẢ trước commit — phiên khác đổi vai được ({da_doi})"
        assert await _doi_user_phien_khac(can_bo, role="user") is True, "đối chứng: sau commit khoá phải nhả"


# =============================================================================
# (20) VÁ GẤP 10-12-2026 — F8: CLAIM CTV CHỈ QUẢN TRỊ / QUẢN LÝ ĐƯỢC XEM; F3 §6: NGƯỜI NHẬN "NHÂN SỰ ĐƠN VỊ" KHÔNG GỒM CTV
# =============================================================================
#
# Chủ sở hữu F8: ``deps.get_lead_claim_list_unit_scope`` (danh sách) và ``deps.get_lead_claim_for_review`` (chi tiết / duyệt),
# CÙNG tập ``deps.LEAD_CLAIM_VIEWER_ROLES`` (danh sách CHO PHÉP). Kế toán thừa kế Casbin của Cán bộ, và dòng Cán bộ
# ``/api/collaborators/{id}`` GET khớp cả ``/api/collaborators/claims`` (``keyMatch4`` — F1b) ⇒ Casbin không chặn; trước bản vá
# Kế toán rơi vào nhánh "không lọc" và đọc claim MỌI đơn vị kèm ``claim_data`` (SĐT, email). Claim ở HAI đơn vị (A, B) để
# "đơn vị mình" khác "toàn trường". Mã 404 (không phải 403) cho biết yêu cầu ĐÃ qua Casbin và bị chính cổng deps chặn.
# Chủ sở hữu F3 §6: ``notification_resolvers.UnitStaffResolver`` lọc vai bằng ``constants.UNIT_STAFF_ROLES``.
# Dữ liệu GIẢ: SĐT ``09000020xx``, email ``@example.invalid``.
CLAIMS_URL_AZ20 = f"{COLLAB_URL}/claims"
SDT_CLAIM_A = "0900002005"
SDT_CLAIM_B = "0900002006"


async def _trang_thai_claim(claim_id: int) -> str:
    async with AsyncSessionLocal() as session:
        return (await session.execute(
            select(models.LeadClaim.status).where(models.LeadClaim.id == claim_id)
        )).scalar_one()


@pytest_asyncio.fixture
async def az20(client: AsyncClient, seed_lead_dependencies, seed_other_unit):
    ctv_a = await _tao_ctv("CTV-AZ-2001", "0900002001", UNIT_A)
    ctv_b = await _tao_ctv("CTV-AZ-2002", "0900002002", UNIT_B)
    lead_a = await _tao_lead("AZ20 Lead A", "0900002003", UNIT_A)
    lead_b = await _tao_lead("AZ20 Lead B", "0900002004", UNIT_B)
    async with AsyncSessionLocal() as session:
        async with session.begin():
            claim_a = models.LeadClaim(collaborator_id=ctv_a, lead_id=lead_a, status="pending",
                                       claim_data={"phone": SDT_CLAIM_A, "email": "az20.a@example.invalid"})
            claim_b = models.LeadClaim(collaborator_id=ctv_b, lead_id=lead_b, status="pending",
                                       claim_data={"phone": SDT_CLAIM_B, "email": "az20.b@example.invalid"})
            session.add_all([claim_a, claim_b])
            await session.flush()
            ids = {"claim_a": claim_a.id, "claim_b": claim_b.id}
    return ids


@pytest.mark.asyncio
class TestAZ20DanhSachClaimChiVaiChoPhep:

    async def _goi_vai(self, client, username: str, role: str, unit_id, method: str, url: str, **kw):
        h = await _cookie(client, await _tao_user(username, role, unit_id))
        return await _goi(client, method, url, h, **kw)

    async def test_ke_toan_khong_doc_duoc_danh_sach_claim(self, client, az20):
        res = await self._goi_vai(client, "az20_ke_toan", "accountant", UNIT_A, "GET", CLAIMS_URL_AZ20,
                                  params={"limit": 100})
        assert res.status_code == 404, f"Kế toán đọc được danh sách claim CTV: {res.status_code} {res.text[:300]}"
        assert SDT_CLAIM_B not in res.text, "lộ claim_data đơn vị khác cho Kế toán"

    async def test_ke_toan_chua_gan_don_vi_khong_doc_duoc_danh_sach_claim(self, client, az20):
        res = await self._goi_vai(client, "az20_ke_toan_null", "accountant", None, "GET", CLAIMS_URL_AZ20,
                                  params={"limit": 100})
        assert res.status_code == 404, f"Kế toán chưa gán đơn vị: {res.status_code} {res.text[:300]}"

    async def test_can_bo_khong_doc_duoc_danh_sach_claim(self, client, az20):
        # F1b: dòng chặn Cán bộ ở thân route GIỮ NGUYÊN; cổng deps chặn trước — cả hai cùng ra 404.
        res = await self._goi_vai(client, "az20_can_bo", "officer", UNIT_A, "GET", CLAIMS_URL_AZ20,
                                  params={"limit": 100})
        assert res.status_code == 404, f"Cán bộ đọc được danh sách claim CTV: {res.status_code} {res.text[:300]}"

    async def test_quan_ly_khong_thay_claim_don_vi_khac(self, client, az20):
        res = await self._goi_vai(client, "az20_quan_ly", "manager", UNIT_A, "GET", CLAIMS_URL_AZ20,
                                  params={"limit": 100})
        assert res.status_code < 500, res.text
        assert az20["claim_b"] not in _ids(_json(res), "claims"), "Quản lý thấy claim đơn vị khác"

    async def test_doi_chung_quan_ly_thay_claim_don_vi_minh(self, client, az20):
        res = await self._goi_vai(client, "az20_quan_ly_dc", "manager", UNIT_A, "GET", CLAIMS_URL_AZ20,
                                  params={"limit": 100})
        assert res.status_code == 200, res.text
        assert az20["claim_a"] in _ids(res.json(), "claims"), res.text

    async def test_doi_chung_quan_tri_thay_claim_hai_don_vi(self, client, az20):
        res = await self._goi_vai(client, "az20_quan_tri", "admin", None, "GET", CLAIMS_URL_AZ20,
                                  params={"limit": 100})
        assert res.status_code == 200, res.text
        assert {az20["claim_a"], az20["claim_b"]} <= _ids(res.json(), "claims"), res.text

    async def test_ke_toan_khong_doc_duoc_chi_tiet_claim(self, client, az20):
        res = await self._goi_vai(client, "az20_ke_toan_ct", "accountant", UNIT_A, "GET",
                                  f"{CLAIMS_URL_AZ20}/{az20['claim_a']}")
        assert res.status_code == 404, f"Kế toán đọc được chi tiết claim: {res.status_code} {res.text[:300]}"

    async def test_ke_toan_khong_duyet_duoc_claim(self, client, az20):
        res = await self._goi_vai(client, "az20_ke_toan_duyet", "accountant", UNIT_A, "POST",
                                  f"{CLAIMS_URL_AZ20}/{az20['claim_a']}/review", json={"status": "approved"})
        assert res.status_code < 500, res.text
        assert await _trang_thai_claim(az20["claim_a"]) == "pending", f"Kế toán duyệt được claim ({res.status_code})"

    async def test_quan_ly_khong_doc_duoc_chi_tiet_claim_don_vi_khac(self, client, az20):
        res = await self._goi_vai(client, "az20_quan_ly_ct", "manager", UNIT_A, "GET",
                                  f"{CLAIMS_URL_AZ20}/{az20['claim_b']}")
        assert res.status_code == 404, f"Quản lý đọc được claim đơn vị khác: {res.status_code} {res.text[:300]}"

    async def test_ctv_khong_doc_duoc_chi_tiet_claim_qua_duong_quan_tri(self, client, az20):
        # ``GET /claims/{id}`` KHÔNG có ``check_permission`` (Casbin) — cổng deps là chặn DUY NHẤT cho CTV ở đường này.
        res = await self._goi_vai(client, "az20_ctv", "collaborator", UNIT_A, "GET",
                                  f"{CLAIMS_URL_AZ20}/{az20['claim_a']}")
        assert res.status_code == 404, f"CTV đọc được claim qua đường quản trị: {res.status_code} {res.text[:300]}"


@pytest.mark.asyncio
class TestAZ20NguoiNhanNhanSuDonViKhongGomCTV:

    async def test_unit_staff_khong_tra_ctv_co_ban_ghi_gan_don_vi(self, client, seed_lead_dependencies):
        from app.services.notification_resolvers import UnitStaffResolver

        can_bo = await _tao_user("az20_ns_can_bo", "officer", UNIT_A)
        ctv = await _tao_user("az20_ns_ctv", "collaborator", UNIT_A)
        async with AsyncSessionLocal() as session:
            async with session.begin():
                # Bản ghi gán đơn vị của CTV giống bản ``approve_collaborator`` tạo (vai ``collaborator``, đang hiệu lực).
                session.add_all([
                    models.UserUnitAssignment(user_id=can_bo["id"], unit_id=UNIT_A, role="officer", is_active=True),
                    models.UserUnitAssignment(user_id=ctv["id"], unit_id=UNIT_A, role="collaborator", is_active=True),
                ])
        async with AsyncSessionLocal() as session:
            nguoi_nhan = await UnitStaffResolver().resolve_users(session, {"unit_id": UNIT_A})
        assert can_bo["id"] in nguoi_nhan, f"tiền đề: resolver phải trả Cán bộ của đơn vị ({nguoi_nhan})"
        assert ctv["id"] not in nguoi_nhan, f"thông báo 'nhân sự đơn vị' gửi cho CTV ({nguoi_nhan})"


# =============================================================================
# (21) GÓI "CÁN BỘ VÀ CTV" H1 (10-12-2026): NGƯỜI NHẬN ``ctv_proposed`` = NGƯỜI DUYỆT ĐƯỢC CTV QUA REQUEST DUYỆT THẬT
# =============================================================================
#
# Chủ sở hữu: ``collaborator_service.collaborator_approver_ids`` (bản SQL — nguồn của resolver ``collaborator_approvers`` và
# lớp giao người nhận của dispatcher) + ``can_approve_collaborator`` (bản Python). Cổng duyệt ``POST /{id}/approve`` GIỮ
# NGUYÊN (``deps.get_collaborator_for_user`` + ``deps.require_admin_or_manager``) — ma trận đo tập người nhận BẰNG nó.
# Mỗi ô: MỘT người, MỘT CTV chờ duyệt riêng (đơn vị A). Đạt ⇔ 200 VÀ CTV ``active``; trượt ⇔ 4xx VÀ CTV vẫn ``pending`` (đọc
# phiên riêng). Ngừng hoạt động: đăng nhập TRƯỚC rồi mới đổi trạng thái ⇒ 400. Hai ô bất đối xứng (S1 bản 3): bị buộc đổi mật
# khẩu (403 PASSWORD_CHANGE_REQUIRED) và thiếu MFA bắt buộc (403) — CÓ trong tập người nhận (đọc tin sau khi xử lý xong).
# Dữ liệu GIẢ: SĐT ``09121021xx``.

_O_H1 = [
    # (số ô, vai, đơn vị người, tình huống, trong tập người nhận?, kết quả duyệt)
    pytest.param(1, "admin", None, "binh_thuong", True, 200, id="quan_tri_khong_don_vi"),
    pytest.param(2, "admin", "B", "binh_thuong", True, 200, id="quan_tri_don_vi_khac"),
    pytest.param(3, "admin", None, "ngung_hoat_dong", False, 400, id="quan_tri_ngung_hoat_dong"),
    pytest.param(4, "manager", "A", "binh_thuong", True, 200, id="quan_ly_cung_don_vi"),
    pytest.param(5, "manager", "B", "binh_thuong", False, "4xx", id="quan_ly_don_vi_khac"),
    pytest.param(6, "manager", None, "binh_thuong", False, "4xx", id="quan_ly_chua_gan_don_vi"),
    pytest.param(7, "manager", "A", "ngung_hoat_dong", False, 400, id="quan_ly_cung_don_vi_ngung_hoat_dong"),
    pytest.param(8, "manager", "B", "phan_cong_don_vi_ctv", False, "4xx", id="quan_ly_chi_phan_cong_vao_don_vi_ctv"),
    pytest.param(9, "officer", "A", "nguoi_de_xuat", False, "4xx", id="can_bo_de_xuat"),
    pytest.param(10, "accountant", "A", "binh_thuong", False, "4xx", id="ke_toan_cung_don_vi"),
    pytest.param(11, "collaborator", "A", "binh_thuong", False, "4xx", id="ctv_cung_don_vi"),
    pytest.param(12, "manager", "A", "buoc_doi_mat_khau", True, "403_doi_mat_khau", id="bat_doi_xung_buoc_doi_mat_khau"),
    pytest.param(13, "manager", "A", "thieu_mfa", True, "403_mfa", id="bat_doi_xung_thieu_mfa"),
]


async def _tao_ctv_cho_duyet(code: str, phone: str, unit_id: int, managed_by=None) -> int:
    async with AsyncSessionLocal() as session:
        async with session.begin():
            c = models.Collaborator(code=code, full_name=f"AZ21 {code}", phone=phone, status="pending",
                                    unit_id=unit_id, managed_by_officer_id=managed_by)
            session.add(c)
            await session.flush()
            return c.id


@pytest.mark.asyncio
class TestAZ21NguoiNhanCtvProposedBangCongDuyet:

    @pytest.mark.parametrize("so, vai, don_vi, tinh_huong, trong_tap, ket_qua", _O_H1)
    async def test_tap_nguoi_nhan_khop_request_duyet_that(
        self, client, seed_lead_dependencies, seed_other_unit, monkeypatch, so, vai, don_vi, tinh_huong, trong_tap, ket_qua,
    ):
        from app.config import settings
        from app.services.collaborator_service import collaborator_approver_ids

        nguoi = await _tao_user(f"az21_o{so:02d}", vai, {"A": UNIT_A, "B": UNIT_B, None: None}[don_vi])
        ctv = await _tao_ctv_cho_duyet(f"CTV-AZ-21{so:02d}", f"09121021{so:02d}", UNIT_A,
                                       managed_by=nguoi["id"] if tinh_huong == "nguoi_de_xuat" else None)
        if tinh_huong == "phan_cong_don_vi_ctv":
            async with AsyncSessionLocal() as session:
                async with session.begin():
                    session.add(models.UserUnitAssignment(user_id=nguoi["id"], unit_id=UNIT_A, role="manager",
                                                          is_active=True))
        h = await _cookie(client, nguoi)  # đăng nhập khi tài khoản còn hợp lệ
        if tinh_huong == "ngung_hoat_dong":
            await _sua_user(nguoi["id"], status="inactive")
        elif tinh_huong == "buoc_doi_mat_khau":
            await _sua_user(nguoi["id"], password_reset_required=True)
        elif tinh_huong == "thieu_mfa":
            monkeypatch.setattr(settings, "MFA_ENFORCE_ROLES", ["admin", "manager"])

        async with AsyncSessionLocal() as session:
            trong_tap_sql = nguoi["id"] in await collaborator_approver_ids(session, UNIT_A)
        res = await _goi(client, "POST", f"{COLLAB_URL}/{ctv}/approve", h)
        trang_thai = await _cot_ctv(ctv, "status")

        # Đối chứng cổng duyệt thật (ô đo đúng thứ nó định đo).
        if ket_qua == 200:
            assert (res.status_code, trang_thai) == (200, "active"), res.text[:300]
        else:
            assert 400 <= res.status_code < 500 and trang_thai == "pending", (res.status_code, res.text[:300], trang_thai)
            if ket_qua == 400:
                assert res.status_code == 400, res.text[:300]
            elif ket_qua == "403_doi_mat_khau":
                chi_tiet = _chi_tiet(res)
                assert res.status_code == 403 and isinstance(chi_tiet, dict) and chi_tiet.get("code") == "PASSWORD_CHANGE_REQUIRED", res.text[:300]
            elif ket_qua == "403_mfa":
                assert res.status_code == 403 and "MFA is required" in res.text, res.text[:300]
        # Bất biến của ô: tập người nhận == người duyệt được (trừ bất đối xứng đã khai).
        assert trong_tap_sql is trong_tap, (
            f"ô {vai}/{don_vi}/{tinh_huong}: tập người nhận {'CÓ' if trong_tap_sql else 'KHÔNG có'} người này, "
            f"cổng duyệt trả {res.status_code}"
        )

    async def test_vi_tu_nguoi_duyet_ban_sql_bang_ban_python(self, seed_lead_dependencies, seed_other_unit):
        # CLAUDE.md §7: hai bản của MỘT vị từ. Tập cặp (đơn vị CTV, người) bản SQL chọn PHẢI đúng bằng tập bản Python nhận, trên
        # CÙNG dữ liệu CSDL (đọc lại từ phiên mới).
        from types import SimpleNamespace

        from app.services.collaborator_service import can_approve_collaborator, collaborator_approver_ids

        uids = []
        async with AsyncSessionLocal() as session:
            async with session.begin():
                i = 0
                for trang_thai in ("active", "inactive", "locked"):
                    for vai in ("admin", "manager", "officer", "accountant", "collaborator", "user"):
                        for don_vi in (UNIT_A, UNIT_B, None):
                            i += 1
                            u = models.User(username=f"az21_vt_{i:02d}", email=f"az21_vt_{i:02d}@az.test",
                                            password_hash="x", role=vai, status=trang_thai, full_name=f"AZ21 VT {i:02d}",
                                            unit_id=don_vi)
                            session.add(u)
                            await session.flush()
                            uids.append(u.id)
        async with AsyncSessionLocal() as session:
            users = (await session.execute(select(models.User).where(models.User.id.in_(uids)))).scalars().all()
            ban_sql = set()
            # ``None``: giá trị Python ``None`` ⇒ SQLAlchemy dịch ``== None`` thành ``IS NULL`` — Quản lý chưa gán đơn vị KHÔNG
            # được lọt vào (bản Python đòi ``unit_id is not None``).
            for don_vi_ctv in (UNIT_A, UNIT_B, None):
                ban_sql |= {(don_vi_ctv, uid) for uid in await collaborator_approver_ids(session, don_vi_ctv) if uid in uids}
        ban_python = {(don_vi_ctv, u.id) for don_vi_ctv in (UNIT_A, UNIT_B, None) for u in users
                      if can_approve_collaborator(u, SimpleNamespace(unit_id=don_vi_ctv))}
        assert 0 < len(ban_python) < 3 * len(users), f"tiền đề: ma trận phải có cả cặp đạt lẫn cặp trượt ({len(ban_python)})"
        assert ban_sql == ban_python, f"SQL thừa {sorted(ban_sql - ban_python)} · SQL thiếu {sorted(ban_python - ban_sql)}"
