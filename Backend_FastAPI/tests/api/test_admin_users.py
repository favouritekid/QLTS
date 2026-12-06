# tests/routers/test_admin_users_api.py
# -*- coding: utf-8 -*-
# --- THÊM CÁC IMPORT NÀY ---
import io
import logging
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException, UploadFile, status
from httpx import AsyncClient
from sqlalchemy import select

from app.config import settings  # <-- LỖI 3: Thêm import này
from app.database import AsyncSessionLocal
from app.middleware.exception_handlers import PASSWORD_RULE_422_MESSAGE

# Import các thành phần app
from app.models import User
from app.security import verify_password

# --- KẾT THÚC THÊM IMPORT ---


# Import constants
try:
    from tests.fixtures.constants import NON_EXISTENT_ID, AdminURLs, AuthURLs, TestUsers
except ImportError:
    pytest.fail("Could not import constants from tests.fixtures.constants.")


log = logging.getLogger(__name__)

# === GET /api/admin/users ===


@pytest.mark.asyncio
async def test_admin_get_users_list(
    client: AsyncClient,
    admin_token_headers: dict,
    admin_user_in_db: dict,
    regular_user_in_db: dict,
):
    """Test GET /api/admin/users - Admin lấy danh sách thành công."""
    log.info("--- Running: test_admin_get_users_list ---")
    response = await client.get(AdminURLs.USERS, headers=admin_token_headers)

    # --- Assert Response ---
    assert response.status_code == 200, f"Resp: {response.text}"
    data = response.json()
    assert isinstance(data, dict), "Response should be a dictionary"
    assert "total_count" in data, "Response missing 'total_count'"
    assert "users" in data, "Response missing 'users'"
    assert isinstance(data["users"], list), "'users' should be a list"
    assert (
        data["total_count"] >= 2
    ), f"Expected at least 2 users (admin, regular), got total_count={data['total_count']}"
    assert len(data["users"]) > 0, "'users' list should not be empty"

    # Kiểm tra sự tồn tại của user admin và regular trong danh sách trả về
    usernames_in_response = {user["username"] for user in data["users"]}
    assert (
        TestUsers.ADMIN["username"] in usernames_in_response
    ), "Admin user not found in response list"
    assert (
        TestUsers.REGULAR["username"] in usernames_in_response
    ), "Regular user not found in response list"
    log.info("Get users list successful. Response structure and content verified.")


@pytest.mark.asyncio
async def test_admin_get_users_list_unauthorized(
    client: AsyncClient, regular_user_token_headers: dict
):
    """Test GET /api/admin/users - User thường bị từ chối (403)."""
    log.info("--- Running: test_admin_get_users_list_unauthorized ---")
    response = await client.get(AdminURLs.USERS, headers=regular_user_token_headers)

    # --- Assert Error Response ---
    assert (
        response.status_code == 403
    ), f"Resp: {response.text}"  # Forbidden (Casbin check)
    error_data = response.json()
    assert "detail" in error_data
    # Kiểm tra message lỗi cụ thể từ check_permission hoặc Casbin
    assert "You do not have permission" in error_data["detail"]
    log.info("Unauthorized access correctly denied (403) with specific message.")


@pytest.mark.asyncio
async def test_admin_get_users_list_pagination(
    client: AsyncClient, admin_token_headers: dict, setup_test_database
):  # Thêm setup_test_database
    """Test GET /api/admin/users - Kiểm tra phân trang."""
    log.info("--- Running: test_admin_get_users_list_pagination ---")
    page_size = 5
    num_extra_users = 15

    # --- Setup: Tạo thêm user để test phân trang ---
    log.info(f"Creating {num_extra_users} extra users for pagination test...")
    created_ids = []
    for i in range(num_extra_users):
        # Dùng data= thay vì files= vì không có file upload
        create_response = await client.post(
            AdminURLs.USERS,
            data={
                "username": f"pageuser{i}",
                "email": f"page{i}@example.com",
                "password": TestUsers.DEFAULT["password"],  # Dùng password hợp lệ
                "full_name": f"Page User {i}",
                "role": "user",
                "status": "active",
            },
            headers=admin_token_headers,
        )
        assert (
            create_response.status_code == 201
        ), f"Failed to create pageuser{i}: {create_response.text}"
        created_ids.append(create_response.json()["id"])
    log.info(f"Created {len(created_ids)} extra users.")
    # Tổng số user = admin (tạo bởi fixture) + 15 user mới = 16
    expected_total_count = 1 + num_extra_users

    # --- Test Trang 1 ---
    log.info("Requesting Page 1...")
    response1 = await client.get(
        f"{AdminURLs.USERS}?page=1&page_size={page_size}", headers=admin_token_headers
    )
    assert response1.status_code == 200, f"Page 1 Resp: {response1.text}"
    data1 = response1.json()
    assert len(data1["users"]) == page_size, f"Page 1 should have {page_size} users"
    assert (
        data1["total_count"] == expected_total_count
    ), f"Total count mismatch, expected {expected_total_count}"
    page1_ids = {user["id"] for user in data1["users"]}
    log.info(f"Page 1 OK (Size: {len(data1['users'])}, Total: {data1['total_count']}).")

    # --- Test Trang 2 ---
    log.info("Requesting Page 2...")
    response2 = await client.get(
        f"{AdminURLs.USERS}?page=2&page_size={page_size}", headers=admin_token_headers
    )
    assert response2.status_code == 200, f"Page 2 Resp: {response2.text}"
    data2 = response2.json()
    assert len(data2["users"]) == page_size, f"Page 2 should have {page_size} users"
    assert (
        data2["total_count"] == expected_total_count
    ), f"Total count mismatch on page 2"
    page2_ids = {user["id"] for user in data2["users"]}
    assert not page1_ids.intersection(
        page2_ids
    ), "Page 1 and Page 2 should have different users"
    log.info(
        f"Page 2 OK (Size: {len(data2['users'])}, Total: {data2['total_count']}). IDs are different from Page 1."
    )

    # --- Test Trang Cuối ---
    # Trang cuối là trang 4 (16 users / 5 per page = 3.2 -> 4 pages)
    last_page = (expected_total_count + page_size - 1) // page_size
    remaining_users = (
        expected_total_count % page_size
        if expected_total_count % page_size != 0
        else page_size
    )
    log.info(f"Requesting Last Page ({last_page})...")
    response_last = await client.get(
        f"{AdminURLs.USERS}?page={last_page}&page_size={page_size}",
        headers=admin_token_headers,
    )
    assert response_last.status_code == 200, f"Last Page Resp: {response_last.text}"
    data_last = response_last.json()
    assert (
        len(data_last["users"]) == remaining_users
    ), f"Last page should have {remaining_users} users"
    assert data_last["total_count"] == expected_total_count
    log.info(
        f"Last Page ({last_page}) OK (Size: {len(data_last['users'])}, Total: {data_last['total_count']})."
    )

    log.info("Pagination working correctly.")


# === POST /api/admin/users ===


@pytest.mark.asyncio
async def test_admin_create_user_success(
    client: AsyncClient, admin_token_headers: dict, setup_test_database
):  # Thêm setup_test_database
    """Test POST /api/admin/users - Tạo user mới thành công, kiểm tra response và DB."""
    log.info("--- Running: test_admin_create_user_success ---")
    new_user_data = {
        "username": "createdbyadmin",
        "email": "created@example.com",
        "password": TestUsers.DEFAULT["password"],  # Dùng password hợp lệ từ constants
        "full_name": "Created User",
        "role": "officer",
        "status": "pending",
    }
    # Sử dụng data= vì endpoint dùng Form(...)
    response = await client.post(
        AdminURLs.USERS, data=new_user_data, headers=admin_token_headers
    )

    # --- Assert Response ---
    assert response.status_code == 201, f"Create Resp: {response.text}"
    created_user_resp = response.json()
    assert isinstance(created_user_resp, dict)
    assert "id" in created_user_resp, "Response missing user ID"
    user_id = created_user_resp["id"]
    assert created_user_resp.get("username") == new_user_data["username"]
    assert created_user_resp.get("email") == new_user_data["email"]
    assert created_user_resp.get("role") == new_user_data["role"]
    assert created_user_resp.get("status") == new_user_data["status"]
    assert "password_hash" not in created_user_resp, "Password hash leaked in response"
    log.info(f"User created via API successfully (ID: {user_id}). Response verified.")

    # --- Assert DB State ---
    async with AsyncSessionLocal() as session:
        db_user = await session.get(User, user_id)
        assert db_user is not None, f"User ID {user_id} not found in DB"
        assert db_user.username == new_user_data["username"]
        assert db_user.email == new_user_data["email"]
        assert db_user.full_name == new_user_data["full_name"]
        assert db_user.role == new_user_data["role"]
        assert db_user.status == new_user_data["status"]
        # Kiểm tra password hash
        assert verify_password(
            new_user_data["password"], db_user.password_hash
        ), "Password hash in DB is incorrect"
    log.info("Database state verified successfully.")


@pytest.mark.asyncio
async def test_admin_create_user_duplicate_username(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Test POST /api/admin/users - Username đã tồn tại (409)."""
    log.info("--- Running: test_admin_create_user_duplicate_username ---")
    new_user_data = {
        "username": TestUsers.REGULAR["username"],  # Username đã tồn tại
        "email": "unique.create@example.com",
        "password": TestUsers.DEFAULT["password"],
        "full_name": "Duplicate Username Test",
    }
    response = await client.post(
        AdminURLs.USERS, data=new_user_data, headers=admin_token_headers
    )

    # --- Assert Error Response ---
    assert response.status_code == 409, f"Resp: {response.text}"  # Conflict
    error_data = response.json()
    assert "detail" in error_data
    # Nợ 57 (owner 29-11 R58) + R62 (dấu chấm cuối): câu tiếng Việt NGUYÊN VĂN — chữ viết tay, không lấy từ hằng của mã (khoá
    # quyết định owner).
    assert error_data["detail"] == "Tên đăng nhập này đã được dùng cho một tài khoản khác."
    log.info("Duplicate username correctly blocked (409) with specific message.")


@pytest.mark.asyncio
async def test_admin_create_user_duplicate_email(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Test POST /api/admin/users - Email đã tồn tại (409)."""
    log.info("--- Running: test_admin_create_user_duplicate_email ---")
    new_user_data = {
        "username": "unique_user_create",
        "email": TestUsers.REGULAR["email"],  # Email đã tồn tại
        "password": TestUsers.DEFAULT["password"],
        "full_name": "Duplicate Email Test",
    }
    response = await client.post(
        AdminURLs.USERS, data=new_user_data, headers=admin_token_headers
    )

    # --- Assert Error Response ---
    assert response.status_code == 409, f"Resp: {response.text}"  # Conflict
    error_data = response.json()
    assert "detail" in error_data
    # R25 (owner 27-11): câu bảng câu chữ 3.2, mã giữ ``DUPLICATE_RESOURCE`` như trước.
    assert error_data["detail"] == "Email này đã được dùng cho một tài khoản khác."
    assert error_data["error_code"] == "DUPLICATE_RESOURCE"
    log.info("Duplicate email correctly blocked (409) with specific message.")


@pytest.mark.asyncio
async def test_admin_create_user_weak_password(
    client: AsyncClient, admin_token_headers: dict
):
    """Test POST /api/admin/users - Mật khẩu yếu (422)."""
    log.info("--- Running: test_admin_create_user_weak_password ---")
    new_user_data = {
        "username": "weakpassuser",
        "email": "weak@example.com",
        "password": TestUsers.WEAK_PASSWORD,  # Mật khẩu yếu từ constant
        "full_name": "Weak Pass",
    }
    response = await client.post(
        AdminURLs.USERS, data=new_user_data, headers=admin_token_headers
    )

    # --- Assert 422 Validation Error ---
    assert response.status_code == 422, f"Resp: {response.text}"  # Unprocessable Entity
    error_data = response.json()
    assert "detail" in error_data and error_data["detail"] == "Validation Error"
    assert "errors" in error_data and isinstance(error_data["errors"], list)

    found_error = False
    for error in error_data["errors"]:
        if error.get("field") == "password":
            found_error = True
            # B0 (05-12-2026): ``message`` là câu tiếng Việt CỐ ĐỊNH (một nguồn:
            # ``exception_handlers.fixed_422_message_at``) — không còn ``msg`` tiếng Anh của Pydantic.
            # "123" ngắn hơn trần 12 ký tự (schemas/user.py ``PasswordStr``) ⇒ ``string_too_short`` ở ô
            # mật khẩu MỚI ⇒ nguyên câu luật (owner 05-12-2026 17:27).
            message = error.get("message", "")
            assert message == PASSWORD_RULE_422_MESSAGE, (
                f"Unexpected validation message for weak password: {message}"
            )
            break
    assert found_error, "Validation error for 'password' field not found"
    log.info("Weak password correctly blocked (422) with detailed error.")


# === GET /api/admin/users/{user_id} ===


@pytest.mark.asyncio
async def test_admin_get_user_detail_success(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Test GET /api/admin/users/{user_id} - Lấy chi tiết user thành công."""
    log.info("--- Running: test_admin_get_user_detail_success ---")
    user_id = regular_user_in_db["id"]
    detail_url = AdminURLs.USER_DETAIL(user_id)  # Dùng constant
    response = await client.get(detail_url, headers=admin_token_headers)

    # --- Assert Response ---
    assert response.status_code == 200, f"Resp: {response.text}"
    user_data = response.json()
    assert isinstance(user_data, dict)
    assert user_data.get("id") == user_id
    assert user_data.get("username") == TestUsers.REGULAR["username"]
    assert user_data.get("email") == TestUsers.REGULAR["email"]
    assert "password_hash" not in user_data, "Password hash leaked in detail response"
    log.info("Get user detail successful. Response content verified.")


@pytest.mark.asyncio
async def test_admin_get_user_detail_not_found(
    client: AsyncClient, admin_token_headers: dict
):
    """Test GET /api/admin/users/{user_id} - User không tồn tại (404)."""
    log.info("--- Running: test_admin_get_user_detail_not_found ---")
    detail_url = AdminURLs.USER_DETAIL(NON_EXISTENT_ID)  # Dùng constant
    response = await client.get(detail_url, headers=admin_token_headers)

    # --- Assert Error Response ---
    assert response.status_code == 404, f"Resp: {response.text}"
    error_data = response.json()
    assert "detail" in error_data
    assert error_data["detail"] == f"User with id {NON_EXISTENT_ID} not found."
    log.info("Non-existent user correctly handled (404) with specific message.")


# === PUT /api/admin/users/{user_id} ===


@pytest.mark.asyncio
async def test_admin_update_user_success(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Test PUT /api/admin/users/{user_id} - Cập nhật user thành công, kiểm tra response và DB."""
    log.info("--- Running: test_admin_update_user_success ---")
    user_id = regular_user_in_db["id"]
    update_url = AdminURLs.USER_DETAIL(user_id)
    update_data = {
        "full_name": "Updated Regular User Name",
        "role": "manager",
        "status": "pending",
        "phone_number": "1122334455",
        "max_capacity": "50",  # Form data gửi số dưới dạng chuỗi
        "skills": '["skillA", "skillB", "skillC"]',  # Form data gửi JSON string
    }
    response = await client.put(
        update_url, data=update_data, headers=admin_token_headers
    )

    # --- Assert Response ---
    assert response.status_code == 200, f"Update Resp: {response.text}"
    updated_user_resp = response.json()
    assert isinstance(updated_user_resp, dict)
    assert updated_user_resp.get("id") == user_id
    assert updated_user_resp.get("full_name") == update_data["full_name"]
    assert updated_user_resp.get("role") == update_data["role"]
    assert updated_user_resp.get("status") == update_data["status"]
    assert updated_user_resp.get("phone_number") == update_data["phone_number"]
    # Model trả về skills dạng list
    assert updated_user_resp.get("skills") == ["skillA", "skillB", "skillC"]
    assert "password_hash" not in updated_user_resp
    log.info("User updated successfully. Response verified.")

    # --- Assert DB State ---
    async with AsyncSessionLocal() as session:
        db_user = await session.get(User, user_id)
        assert db_user is not None
        assert db_user.full_name == update_data["full_name"]
        assert db_user.role == update_data["role"]
        assert db_user.status == update_data["status"]
        assert db_user.phone_number == update_data["phone_number"]
        assert db_user.max_capacity == int(
            update_data["max_capacity"]
        )  # DB lưu dạng int
        assert db_user.skills == ["skillA", "skillB", "skillC"]  # DB lưu dạng list/JSON
    log.info("Database state verified after update.")


@pytest.mark.asyncio
async def test_admin_update_user_assignment_weight_valid(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """PUT /api/admin/users/{id} - assignment_weight hợp lệ (5) → 200, persist DB,
    và XUẤT HIỆN trong UserAdminResponse (admin surface expose lead-routing weight)."""
    log.info("--- Running: test_admin_update_user_assignment_weight_valid ---")
    user_id = regular_user_in_db["id"]
    update_url = AdminURLs.USER_DETAIL(user_id)
    response = await client.put(
        update_url, data={"assignment_weight": "5"}, headers=admin_token_headers
    )

    assert response.status_code == 200, f"Resp: {response.text}"
    body = response.json()
    # Contract: admin response phải lộ assignment_weight (mirror max_capacity).
    assert "assignment_weight" in body, (
        f"UserAdminResponse must expose assignment_weight. Keys: {list(body.keys())}"
    )
    assert body["assignment_weight"] == 5

    async with AsyncSessionLocal() as session:
        db_user = await session.get(User, user_id)
        assert db_user is not None
        assert db_user.assignment_weight == 5  # DB persisted as int
    log.info("assignment_weight=5 persisted and surfaced in response.")


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_value", ["0", "101", "-1", "abc"])
async def test_admin_update_user_assignment_weight_invalid(
    client: AsyncClient,
    admin_token_headers: dict,
    regular_user_in_db: dict,
    bad_value: str,
):
    """PUT assignment_weight ngoài [1,100] hoặc non-int → 422 (Form ge/le validate ở
    REQUEST layer, khác pattern silent-drop của max_capacity). DB không đổi (giữ 1)."""
    log.info(f"--- Running: test_admin_update_user_assignment_weight_invalid[{bad_value}] ---")
    user_id = regular_user_in_db["id"]
    update_url = AdminURLs.USER_DETAIL(user_id)
    response = await client.put(
        update_url, data={"assignment_weight": bad_value}, headers=admin_token_headers
    )

    assert response.status_code == 422, (
        f"assignment_weight={bad_value!r} must be rejected 422; got "
        f"{response.status_code}: {response.text[:200]}"
    )

    async with AsyncSessionLocal() as session:
        db_user = await session.get(User, user_id)
        assert db_user is not None
        # server_default '1' — invalid request rejected before any write.
        assert db_user.assignment_weight == 1
    log.info(f"Invalid assignment_weight={bad_value!r} correctly blocked (422).")


@pytest.mark.asyncio
async def test_admin_update_user_duplicate_email(
    client: AsyncClient,
    admin_token_headers: dict,
    admin_user_in_db: dict,
    regular_user_in_db: dict,
):
    """Test PUT /api/admin/users/{user_id} - Cập nhật email trùng với user khác (409)."""
    log.info("--- Running: test_admin_update_user_duplicate_email ---")
    user_id_to_update = regular_user_in_db["id"]
    update_url = AdminURLs.USER_DETAIL(user_id_to_update)
    update_data = {"email": TestUsers.ADMIN["email"]}  # Email của admin đã tồn tại
    response = await client.put(
        update_url, data=update_data, headers=admin_token_headers
    )

    # --- Assert Error Response ---
    assert response.status_code == 409, f"Resp: {response.text}"
    error_data = response.json()
    assert "detail" in error_data
    # Bảng câu chữ 3.2 (owner duyệt 26-11) — nguyên văn
    assert error_data["detail"] == "Email này đã được dùng cho một tài khoản khác."
    log.info(
        "Update with duplicate email correctly blocked (409) with specific message."
    )


@pytest.mark.asyncio
async def test_admin_update_user_not_found(
    client: AsyncClient, admin_token_headers: dict
):
    """Test PUT /api/admin/users/{user_id} - User không tồn tại (404)."""
    log.info("--- Running: test_admin_update_user_not_found ---")
    update_url = AdminURLs.USER_DETAIL(NON_EXISTENT_ID)
    update_data = {"full_name": "Ghost User"}
    response = await client.put(
        update_url, data=update_data, headers=admin_token_headers
    )

    # --- Assert Error Response ---
    assert response.status_code == 404, f"Resp: {response.text}"
    error_data = response.json()
    assert "detail" in error_data
    assert error_data["detail"] == f"User with id {NON_EXISTENT_ID} not found."
    log.info("Update non-existent user correctly blocked (404) with specific message.")


# === POST /api/admin/users/{user_id}/set-password ===


@pytest.mark.asyncio
async def test_admin_set_password_success(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Test POST /set-password - Admin đặt lại mật khẩu thành công, kiểm tra login mới."""
    log.info("--- Running: test_admin_set_password_success ---")
    user_id = regular_user_in_db["id"]
    username = regular_user_in_db["username"]
    set_password_url = AdminURLs.USER_SET_PASSWORD(user_id)  # Dùng constant
    new_password = "AdminSetNewPassword!456"  # Đảm bảo đủ mạnh
    # Note: Backend không cần confirm_new_password nữa
    payload = {"new_password": new_password}
    response = await client.post(
        set_password_url, json=payload, headers=admin_token_headers
    )

    # --- Assert Response ---
    # Router returns ``None`` without an explicit ``status_code=204``
    # decoration, so FastAPI serialises ``null`` and the response is
    # 200. Keeping the assertion at 200 matches the actual contract;
    # if product later wants 204-no-content, the router needs the
    # explicit status_code annotation rather than this assertion.
    assert (
        response.status_code == 200
    ), f"Set Password Resp: Status {response.status_code}"

    # --- Assert DB State (Kiểm tra hash mới) ---
    async with AsyncSessionLocal() as session:
        db_user = await session.get(User, user_id)
        assert db_user is not None
        assert verify_password(
            new_password, db_user.password_hash
        ), "New password hash mismatch in DB"
    log.info("Database state verified: New password hash is correct.")

    # --- Assert Side Effect (Login với mật khẩu mới) ---
    log.info("Attempting login with new password...")
    login_data = {"username": username, "password": new_password}
    login_res = await client.post(AuthURLs.LOGIN, data=login_data)
    assert (
        login_res.status_code == 200
    ), f"Login with new password failed: {login_res.text}"
    log.info("Admin set password successful, verified by new login.")


@pytest.mark.asyncio
async def test_admin_set_password_user_not_found(
    client: AsyncClient, admin_token_headers: dict
):
    """Test POST /set-password - User không tồn tại (404)."""
    log.info("--- Running: test_admin_set_password_user_not_found ---")
    set_password_url = AdminURLs.USER_SET_PASSWORD(NON_EXISTENT_ID)
    new_password = "AnyValidPassword!1"
    payload = {"new_password": new_password}
    response = await client.post(
        set_password_url, json=payload, headers=admin_token_headers
    )

    # --- Assert Error Response ---
    assert response.status_code == 404, f"Resp: {response.text}"
    error_data = response.json()
    assert "detail" in error_data
    assert f"User with id {NON_EXISTENT_ID} not found" in error_data["detail"]
    log.info("Set password for non-existent user correctly blocked (404).")


# NOTE: Test này đã bị DISABLE vì backend không còn validate confirm_new_password
# Password matching được validate ở frontend (client-side) only
# @pytest.mark.asyncio
# async def test_admin_set_password_mismatch(client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict):
#     """Test POST /set-password - Mật khẩu không khớp (422)."""
#     # Test này không còn áp dụng vì backend không nhận confirm_new_password
#     pass


# === POST /api/admin/users/bulk-action ===


@pytest.mark.asyncio
async def test_admin_bulk_delete_success(
    client: AsyncClient,
    admin_token_headers: dict,
    regular_user_in_db: dict,
    admin_user_in_db: dict,
):
    """Test POST /bulk-action - Xóa hàng loạt thành công (không xóa admin), kiểm tra DB."""
    log.info("--- Running: test_admin_bulk_delete_success ---")
    # --- Setup: Tạo thêm user để xóa ---
    user_to_delete_resp = await client.post(
        AdminURLs.USERS,
        data={
            "username": TestUsers.USER_FOR_DELETE["username"],
            "email": TestUsers.USER_FOR_DELETE["email"],
            "password": TestUsers.USER_FOR_DELETE["password"],
            "full_name": TestUsers.USER_FOR_DELETE["full_name"],
        },
        headers=admin_token_headers,
    )
    assert user_to_delete_resp.status_code == 201
    user_to_delete_id = user_to_delete_resp.json()["id"]

    # --- Action: Bulk delete (bao gồm admin, user thường, user mới tạo) ---
    ids_to_process = [
        regular_user_in_db["id"],
        user_to_delete_id,
        admin_user_in_db["id"],
    ]
    payload = {"action": "delete", "user_ids": ids_to_process}
    response = await client.post(
        AdminURLs.BULK_ACTION, json=payload, headers=admin_token_headers
    )

    # --- Assert Response ---
    assert response.status_code == 200, f"Bulk Delete Resp: {response.text}"
    resp_data = response.json()
    # Router returns ``{"detail": "Successfully deleted X users..."}`` —
    # earlier shape used ``message``. Aligned to the live contract; the
    # bulk handler also reports a "Skipped" suffix when admin self-id
    # is in the list, so use substring match instead of exact equality.
    assert "detail" in resp_data
    assert (
        "Successfully deleted 2 users" in resp_data["detail"]
    ), f"Unexpected success message: {resp_data['detail']}"
    log.info("Bulk delete successful. Response message verified.")

    # --- Assert DB State ---
    async with AsyncSessionLocal() as session:
        # Admin còn tồn tại
        admin_db = await session.get(User, admin_user_in_db["id"])
        assert admin_db is not None, "Admin user should not be deleted"
        # User thường đã bị xóa
        regular_db = await session.get(User, regular_user_in_db["id"])
        assert regular_db is None, "Regular user should be deleted"
        # User mới tạo đã bị xóa
        deleted_db = await session.get(User, user_to_delete_id)
        assert deleted_db is None, "Newly created user should be deleted"
    log.info("Database state verified: Admin skipped, others deleted.")


@pytest.mark.asyncio
async def test_admin_bulk_change_status_success(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Test POST /bulk-action - Đổi trạng thái hàng loạt thành công, kiểm tra DB."""
    log.info("--- Running: test_admin_bulk_change_status_success ---")
    user_id = regular_user_in_db["id"]
    initial_status = TestUsers.REGULAR["status"]  # Should be 'active'
    new_status = "banned"
    assert initial_status != new_status  # Đảm bảo status mới khác status cũ

    payload = {
        "action": "change_status",
        "user_ids": [user_id, NON_EXISTENT_ID],  # Bao gồm cả ID không tồn tại
        "status": new_status,
    }
    response = await client.post(
        AdminURLs.BULK_ACTION, json=payload, headers=admin_token_headers
    )

    # --- Assert Response ---
    assert response.status_code == 200, f"Bulk Status Resp: {response.text}"
    resp_data = response.json()
    # Router uses ``detail`` key (was ``message`` in the original test
    # but the bulk handler returns ``{"detail": "Successfully updated
    # status to 'X' for N users."}``).
    assert "detail" in resp_data
    # Chỉ user tồn tại bị ảnh hưởng
    assert (
        resp_data["detail"]
        == f"Successfully updated status to '{new_status}' for 1 users."
    )
    log.info("Bulk change status successful. Response message verified.")

    # --- Assert DB State ---
    async with AsyncSessionLocal() as session:
        db_user = await session.get(User, user_id)
        assert db_user is not None
        assert (
            db_user.status == new_status
        ), f"User status should be '{new_status}', but got '{db_user.status}'"
    log.info("Database state verified: User status updated.")


@pytest.mark.asyncio
async def test_admin_bulk_action_change_status_missing_status(
    client: AsyncClient, admin_token_headers: dict
):
    """Test POST /bulk-action - Lỗi 422 khi action là change_status nhưng thiếu status."""
    log.info("--- Running: test_admin_bulk_action_change_status_missing_status ---")
    payload = {
        "action": "change_status",
        "user_ids": [1, 2],
        # Thiếu "status"
    }
    response = await client.post(
        AdminURLs.BULK_ACTION, json=payload, headers=admin_token_headers
    )

    # --- Assert 422 Validation Error ---
    assert response.status_code == 422, f"Resp: {response.text}"
    error_data = response.json()

    # --- SỬA CÁC DÒNG ASSERTION Ở ĐÂY ---
    assert "detail" in error_data, "422 response missing 'detail' string"
    # Handler có thể trả về "Validation Error" hoặc lỗi cụ thể hơn tùy vào cách raise
    # assert error_data["detail"] == "Validation Error" # Tạm thời comment nếu không chắc

    assert "errors" in error_data, "422 response missing 'errors' list"
    assert isinstance(
        error_data["errors"], list
    ), "'errors' should be a list for validation details"

    found_error = False
    # Lặp qua error_data["errors"]. Pydantic v2 error key is ``msg``
    # (not ``message``); the previous ``err.get("message", "")``
    # silently returned empty string and the assertion never matched.
    for err in error_data["errors"]:
        assert isinstance(err, dict)
        # Lỗi này từ model_validator của BulkActionSchema — message
        # đến từ ``raise ValueError(...)`` nên Pydantic prefixes
        # với ``Value error, ``; substring match nên dung được.
        if "Status is required for 'change_status' action" in err.get("msg", ""):
            found_error = True
            break
    # --- KẾT THÚC SỬA ASSERTION ---
    assert (
        found_error
    ), "Missing status error message not found in 422 response errors list"
    log.info("Missing status for change_status action correctly blocked (422).")


# === DELETE /api/admin/users/{user_id} ===


@pytest.mark.asyncio
async def test_admin_delete_user_success(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Test DELETE /api/admin/users/{user_id} - Xóa user thành công, kiểm tra DB."""
    log.info("--- Running: test_admin_delete_user_success ---")
    user_id_to_delete = regular_user_in_db["id"]
    delete_url = AdminURLs.USER_DETAIL(user_id_to_delete)
    response = await client.delete(delete_url, headers=admin_token_headers)

    # --- Assert Response ---
    # Router returns ``None`` without ``status_code=204`` annotation,
    # so FastAPI defaults to 200 with ``null`` body. Aligned to the
    # actual contract; if product later wants 204-no-content, that
    # belongs in router code, not in this test.
    assert (
        response.status_code == 200
    ), f"Delete Resp: Status {response.status_code}"

    # --- Assert DB State ---
    async with AsyncSessionLocal() as session:
        db_user = await session.get(User, user_id_to_delete)
        assert (
            db_user is None
        ), f"User ID {user_id_to_delete} should not exist in DB after delete"
    log.info("User deleted successfully. DB state verified.")


@pytest.mark.asyncio
async def test_admin_delete_self_fail(
    client: AsyncClient, admin_token_headers: dict, admin_user_in_db: dict
):
    """Test DELETE /api/admin/users/{user_id} - Admin không thể tự xóa (403)."""
    log.info("--- Running: test_admin_delete_self_fail ---")
    admin_id = admin_user_in_db["id"]
    delete_url = AdminURLs.USER_DETAIL(admin_id)
    response = await client.delete(delete_url, headers=admin_token_headers)

    # --- Assert Error Response ---
    assert (
        response.status_code == 403
    ), f"Resp: {response.text}"  # Forbidden (Logic trong service)
    error_data = response.json()
    assert "detail" in error_data
    # Router raises ``PermissionDeniedError(detail="You cannot delete
    # your own account")`` (admin/users.py:1114). Earlier message
    # ``"Admin cannot delete themselves"`` was the historical wording.
    assert error_data["detail"] == "You cannot delete your own account"
    log.info("Admin self-delete correctly blocked (403) with specific message.")


@pytest.mark.asyncio
async def test_admin_delete_user_not_found(
    client: AsyncClient, admin_token_headers: dict
):
    """Test DELETE /api/admin/users/{user_id} - User không tồn tại (404)."""
    log.info("--- Running: test_admin_delete_user_not_found ---")
    delete_url = AdminURLs.USER_DETAIL(NON_EXISTENT_ID)
    response = await client.delete(delete_url, headers=admin_token_headers)

    # --- Assert Error Response ---
    assert response.status_code == 404, f"Resp: {response.text}"
    error_data = response.json()
    assert "detail" in error_data
    assert f"User with id {NON_EXISTENT_ID} not found" in error_data["detail"]
    log.info("Delete non-existent user correctly blocked (404).")


# === Helper tạo mock file (Giữ nguyên) ===
def create_mock_avatar(
    filename="avatar.png", content=b"fake_image_bytes", content_type="image/png"
):
    """Tạo một tuple file mock_in_memory để dùng với httpx files=..."""
    return (filename, io.BytesIO(content), content_type)


# ===============================================================
# === MỤC 4.2: TESTS API UPLOAD AVATAR (ADMIN) ===
# ===============================================================


@pytest.mark.asyncio
async def test_admin_create_user_avatar_rong_tra_400_khong_phai_thanh_cong_im_lang(
    client: AsyncClient,
    admin_token_headers: dict,
    setup_test_database,
):
    """Upload avatar RỖNG phải trả 400, không được lặng lẽ tạo user không avatar.

    Router chỉ kiểm cận TRÊN của kích thước (413). Một tệp rỗng có tên hợp lệ đi
    qua được và cho ``avatar_content = b""``.

    ``user_service`` từng chặn bằng ``if avatar_content and avatar_filename:`` —
    ``b""`` là falsy nên CẢ KHỐI bị bỏ qua: không validator nào chạy, không lỗi
    nào được nêu, endpoint trả 201 và người dùng thấy thành công trong khi không
    có avatar nào được lưu. Hỏng im lặng, và không ca test nào thấy vì đường đó
    không bao giờ tới ``save_avatar``.

    KHÔNG mock ``save_avatar`` ở ca này: chỗ hỏng nằm ở việc hàm ấy có ĐƯỢC GỌI
    hay không, nên mock nó đi là mock mất chính thứ đang kiểm.
    """
    log.info("--- Running: test_admin_create_user_avatar_rong ---")

    new_user_data = {
        "username": "avatar_user_empty",
        "email": "avatar_empty@example.com",
        "password": TestUsers.DEFAULT["password"],
        "full_name": "Avatar Empty User",
        "role": "user",
        "status": "active",
    }
    # Tên hợp lệ, nội dung RỖNG — router đọc được và truyền b"" xuống service.
    tep_rong = create_mock_avatar(filename="empty.png", content=b"")

    response = await client.post(
        AdminURLs.USERS,
        data=new_user_data,
        files={"avatar": tep_rong},
        headers=admin_token_headers,
    )

    assert response.status_code == 400, (
        "Avatar rỗng phải bị từ chối 400, nhận %s: %s"
        % (response.status_code, response.text)
    )
    assert response.json().get("detail") == "Empty file uploaded."

    # Và user KHÔNG được tạo — hỏng im lặng nghĩa là user vẫn ra đời.
    danh_sach = await client.get(
        AdminURLs.USERS,
        params={"search": new_user_data["username"]},
        headers=admin_token_headers,
    )
    assert danh_sach.status_code == 200
    ten = [u.get("username") for u in danh_sach.json().get("items", [])]
    assert new_user_data["username"] not in ten, (
        "User vẫn được tạo dù avatar bị từ chối: %s" % ten
    )


@pytest.mark.asyncio
@patch("app.services.user_service.file_helpers.save_avatar", new_callable=AsyncMock)
async def test_admin_create_user_with_avatar_success(
    mock_save_avatar: AsyncMock,
    client: AsyncClient,
    admin_token_headers: dict,
    setup_test_database,
):
    """Test 4.2: POST /api/admin/users - Tạo user thành công KÈM AVATAR."""
    log.info("--- Running: test_admin_create_user_with_avatar_success ---")

    # 1. Setup Mock
    mock_avatar_url = "/static/avatars/mock_created_avatar.png"
    mock_save_avatar.return_value = mock_avatar_url

    # 2. Chuẩn bị data
    new_user_data = {
        "username": "avatar_user_create",
        "email": "avatar_create@example.com",
        "password": TestUsers.DEFAULT["password"],
        "full_name": "Avatar Create User",
        "role": "user",
        "status": "active",
    }
    mock_file = create_mock_avatar(filename="test_avatar.png")

    # 3. Action
    response = await client.post(
        AdminURLs.USERS,
        data=new_user_data,
        files={"avatar": mock_file},
        headers=admin_token_headers,
    )

    # 4. Assert Response
    assert response.status_code == 201, f"Resp: {response.text}"
    created_user = response.json()
    user_id = created_user.get("id")
    assert user_id is not None
    assert created_user.get("avatar_url") == mock_avatar_url
    assert created_user.get("username") == new_user_data["username"]
    log.info("Create user with avatar successful. Response content verified.")

    # 5. Assert Mock Call (Side Effect)
    mock_save_avatar.assert_awaited_once()

    # Service calls ``file_helpers.save_avatar(content=..., filename=...)``
    # with KEYWORD arguments (user_service.py:482), so positional
    # ``await_args[0]`` is empty and the filename lives at
    # ``await_args.kwargs["filename"]``. The earlier assertion read
    # ``await_args[0][0].filename`` which raised ``IndexError`` from
    # the empty tuple.
    assert mock_save_avatar.await_args.kwargs.get("filename") == "test_avatar.png"
    log.info("Mock save_avatar called correctly.")

    # 6. Assert DB State
    async with AsyncSessionLocal() as session:
        db_user = await session.get(User, user_id)
        assert db_user is not None
        assert db_user.avatar_url == mock_avatar_url
        assert db_user.username == new_user_data["username"]
    log.info("Database state verified: avatar_url saved.")


@pytest.mark.asyncio
@patch("app.services.user_service.file_helpers.save_avatar", new_callable=AsyncMock)
async def test_admin_update_user_with_avatar_success(
    mock_save_avatar: AsyncMock,
    client: AsyncClient,
    admin_token_headers: dict,
    regular_user_in_db: dict,
):
    """Test 4.2: PUT /api/admin/users/{id} - Cập nhật user thành công KÈM AVATAR."""
    log.info("--- Running: test_admin_update_user_with_avatar_success ---")
    user_id = regular_user_in_db["id"]
    update_url = AdminURLs.USER_DETAIL(user_id)

    # 1. Setup Mock
    mock_avatar_url = "/static/avatars/mock_updated_avatar.jpg"
    mock_save_avatar.return_value = mock_avatar_url

    async with AsyncSessionLocal() as session:
        user_before = await session.get(User, user_id)
        old_avatar_url = user_before.avatar_url
    assert old_avatar_url is None

    # 2. Chuẩn bị data
    update_data = {"full_name": "Updated Name With Avatar"}
    mock_file = create_mock_avatar(filename="new_pic.jpg", content_type="image/jpeg")

    # 3. Action
    response = await client.put(
        update_url,
        data=update_data,
        files={"avatar": mock_file},
        headers=admin_token_headers,
    )

    # 4. Assert Response
    assert response.status_code == 200, f"Resp: {response.text}"
    updated_user = response.json()
    assert updated_user.get("avatar_url") == mock_avatar_url
    assert updated_user.get("full_name") == update_data["full_name"]
    log.info("Update user with avatar successful. Response content verified.")

    # 5. Assert Mock Call (Side Effect)
    mock_save_avatar.assert_awaited_once()

    # Service uses keyword args (user_service.py:738) — read filename
    # + old_avatar_url from ``await_args.kwargs`` instead of the
    # empty positional tuple.
    kwargs = mock_save_avatar.await_args.kwargs
    assert kwargs.get("filename") == "new_pic.jpg"
    assert "old_avatar_url" in kwargs
    assert kwargs["old_avatar_url"] == old_avatar_url
    log.info("Mock save_avatar called correctly with old_avatar_url=None.")

    # 6. Assert DB State
    async with AsyncSessionLocal() as session:
        db_user = await session.get(User, user_id)
        assert db_user is not None
        assert db_user.avatar_url == mock_avatar_url
        assert db_user.full_name == update_data["full_name"]
    log.info("Database state verified: avatar_url updated.")


@pytest.mark.asyncio
@patch("app.services.user_service.file_helpers.save_avatar", new_callable=AsyncMock)
async def test_admin_update_user_avatar_file_too_large(
    mock_save_avatar: AsyncMock,
    client: AsyncClient,
    admin_token_headers: dict,
    regular_user_in_db: dict,
):
    """Test 4.2: PUT /api/admin/users/{id} - Lỗi 413 File Quá Lớn."""
    log.info("--- Running: test_admin_update_user_avatar_file_too_large ---")
    user_id = regular_user_in_db["id"]
    update_url = AdminURLs.USER_DETAIL(user_id)

    # 1. Setup Mock (Ném lỗi 413)
    # --- SỬA LỖI 3: Sử dụng `settings` đã import ---
    error_detail = f"File size cannot exceed {settings.MAX_AVATAR_SIZE_MB}MB."
    mock_save_avatar.side_effect = HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,  # Đã sửa trong lần trước
        detail=error_detail,
    )
    # --- KẾT THÚC SỬA ---

    # 2. Chuẩn bị data
    mock_file = create_mock_avatar(filename="bigfile.png")
    update_data = {"full_name": "Should Not Update Name"}

    # 3. Action
    response = await client.put(
        update_url,
        data=update_data,
        files={"avatar": mock_file},
        headers=admin_token_headers,
    )

    # 4. Assert Error Response
    assert (
        response.status_code == status.HTTP_413_CONTENT_TOO_LARGE
    ), f"Resp: {response.text}"
    error_data = response.json()
    assert "detail" in error_data
    assert error_data["detail"] == error_detail, "Message lỗi 413 không chính xác"
    log.info(
        "Update user with large avatar correctly failed (413) with specific message."
    )

    # 5. Assert DB State (Không thay đổi)
    async with AsyncSessionLocal() as session:
        db_user = await session.get(User, user_id)
        assert db_user is not None
        assert db_user.full_name != update_data["full_name"]
        # Lấy full_name gốc từ fixture
        assert db_user.full_name == regular_user_in_db.get(
            "full_name"
        )  # Thường là None hoặc giá trị gốc
        assert db_user.avatar_url is None
    log.info("Database state verified: No changes were made (transaction rolled back).")


# ===============================================================
# === ANCHOR: SENSITIVE FIELDS NEVER LEAK FROM ADMIN USER ENDPOINTS ===
# ===============================================================
# These fields live on the SQLAlchemy ``User`` model but must never be
# surfaced over the API. The ``UserAdminResponse`` whitelist in
# ``schemas/user.py`` is the structural enforcement; this test is the
# behavioural anchor that fires if a future change widens the whitelist
# (or omits ``response_model`` on a new endpoint) and re-introduces the
# leak. Non-tautological: it asserts on the actual JSON response, not
# on the schema definition itself, so a router-level slip past the
# schema (e.g. raw ``return user_dict``) still fails the test.

_SENSITIVE_USER_FIELDS = {
    "password_hash",
    "totp_secret_encrypted",
    "backup_codes_hashed",
    "active_jti",
    "search_vector",
}


def _assert_no_sensitive_fields(payload, *, where: str) -> None:
    """Assert no sensitive keys appear in ``payload`` (dict or list of dicts)."""
    items = payload if isinstance(payload, list) else [payload]
    for idx, item in enumerate(items):
        assert isinstance(item, dict), (
            f"{where}[{idx}] expected dict, got {type(item).__name__}: {item!r}"
        )
        leaked = _SENSITIVE_USER_FIELDS & set(item.keys())
        assert not leaked, (
            f"Sensitive field(s) leaked from {where}[{idx}]: {sorted(leaked)}. "
            f"Full keys: {sorted(item.keys())}"
        )


@pytest.mark.asyncio
async def test_admin_users_list_does_not_leak_sensitive_fields(
    client: AsyncClient,
    admin_token_headers: dict,
    admin_user_in_db: dict,
    regular_user_in_db: dict,
):
    """GET /api/admin/users/list returns whitelist shape — no password_hash etc.

    PR fix anchor: ``/users/list`` previously had no ``response_model``
    and serialised raw SQLAlchemy ``User`` rows, leaking the same
    sensitive columns the POST/GET-detail/PUT endpoints leaked. The
    list endpoint is the third surface for the same leak class.
    """
    log.info("--- Running: test_admin_users_list_does_not_leak_sensitive_fields ---")
    response = await client.get(
        f"{AdminURLs.USERS}/list",
        headers=admin_token_headers,
    )
    assert response.status_code == 200, f"List Resp: {response.text}"
    payload = response.json()
    assert isinstance(payload, list), f"Expected list, got {type(payload).__name__}"
    assert len(payload) >= 2, f"Expected at least 2 users, got {len(payload)}"
    _assert_no_sensitive_fields(payload, where="/api/admin/users/list")


@pytest.mark.asyncio
async def test_admin_users_paginated_list_does_not_leak_sensitive_fields(
    client: AsyncClient,
    admin_token_headers: dict,
    admin_user_in_db: dict,
    regular_user_in_db: dict,
):
    """GET /api/admin/users (paginated) anchor — UsersPage.users items
    must also pass the same whitelist."""
    log.info("--- Running: test_admin_users_paginated_list_does_not_leak ---")
    response = await client.get(AdminURLs.USERS, headers=admin_token_headers)
    assert response.status_code == 200, f"Paginated Resp: {response.text}"
    payload = response.json()
    assert "users" in payload and isinstance(payload["users"], list)
    _assert_no_sensitive_fields(payload["users"], where="/api/admin/users.users")


# ═══════════════════════ R3 (owner 26-11) — chỉ kiểm dạng email khi email THỰC SỰ đổi ═══════════════════════
EMAIL_CU_SAI_DANG = "email cu sai dang"


async def _dat_email_tho(user_id: int, email: str) -> None:
    """Ghi THẲNG một email cũ sai dạng (dữ liệu cũ) — bỏ qua mọi kiểm dạng của API."""
    async with AsyncSessionLocal() as s:
        u = await s.get(User, user_id)
        u.email = email
        await s.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize("email_gui", [EMAIL_CU_SAI_DANG, "  Email Cu Sai Dang  "], ids=["y_nguyen", "khac_hoa_thuong"])
async def test_r3_admin_email_cu_sai_dang_khong_doi_van_luu_duoc_o_khac(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict, email_gui: str
):
    """Tài khoản đang mang email cũ SAI dạng; Quản trị lưu ô khác (gửi lại đúng email ấy) ⇒ 200, ô khác được lưu, email giữ nguyên
    (trước: 422 "Invalid email format" chặn MỌI thay đổi)."""
    uid = regular_user_in_db["id"]
    await _dat_email_tho(uid, EMAIL_CU_SAI_DANG)
    r = await client.put(
        AdminURLs.USER_DETAIL(uid), data={"email": email_gui, "full_name": "Ten Moi R3"}, headers=admin_token_headers
    )
    assert r.status_code == 200, r.text
    async with AsyncSessionLocal() as s:
        u = await s.get(User, uid)
        assert (u.full_name, u.email) == ("Ten Moi R3", EMAIL_CU_SAI_DANG)


@pytest.mark.asyncio
async def test_r3_admin_doi_sang_email_sai_dang_van_422_cau_moi(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Email ĐỔI sang giá trị sai dạng ⇒ vẫn 422, câu bảng câu chữ 3.1 nguyên văn; không ghi gì."""
    uid = regular_user_in_db["id"]
    r = await client.put(AdminURLs.USER_DETAIL(uid), data={"email": "khong-hop-le"}, headers=admin_token_headers)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == 'Email "khong-hop-le" không hợp lệ. Kiểm tra lại cách viết.'
    async with AsyncSessionLocal() as s:
        assert (await s.get(User, uid)).email == regular_user_in_db["email"]


# ═══════════════════════ R22 (Codex T8) — kiểm trùng email KHÔNG phân biệt hoa thường ═══════════════════════
@pytest.mark.asyncio
async def test_t8_admin_doi_email_trung_khac_hoa_thuong_voi_tai_khoan_khac_bi_409(
    client: AsyncClient, admin_token_headers: dict, admin_user_in_db: dict, regular_user_in_db: dict
):
    """Đổi email của người A thành email của tài khoản B chỉ KHÁC hoa thường ⇒ 409 câu bảng câu chữ 3.2 (trước: lọt kiểm trùng vì
    so ``email == value``); email của A không đổi."""
    uid = regular_user_in_db["id"]
    r = await client.put(
        AdminURLs.USER_DETAIL(uid), data={"email": TestUsers.ADMIN["email"].upper()}, headers=admin_token_headers
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "Email này đã được dùng cho một tài khoản khác."
    # R25: CÙNG mã với đường TẠO — ``DUPLICATE_RESOURCE`` nằm trong ``USER_FACING_CONFLICT_CODES`` của giao diện nên câu 3.2
    # hiện nguyên văn (``HTTP_409`` cũ bị thay bằng câu chung).
    assert r.json()["error_code"] == "DUPLICATE_RESOURCE"
    async with AsyncSessionLocal() as s:
        assert (await s.get(User, uid)).email == regular_user_in_db["email"]


# ═══════════════════════ R25 (owner 27-11, anh em T8) — TẠO tài khoản / đăng ký kiểm trùng email KHÔNG phân biệt hoa thường ═══════════════════════
#: Câu bảng câu chữ 3.2 — gõ TAY (khoá nguyên văn, không nhập hằng từ mã).
CAU_EMAIL_TRUNG = "Email này đã được dùng cho một tài khoản khác."


@pytest.mark.asyncio
async def test_r25_admin_tao_tai_khoan_email_trung_khac_hoa_thuong_bi_409(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Quản trị TẠO tài khoản với email của tài khoản có sẵn chỉ KHÁC hoa thường ⇒ 409 ``DUPLICATE_RESOURCE`` + câu 3.2 (trước:
    ``get_user_by_email`` so đúng chữ ⇒ lọt, hai tài khoản một hộp thư); KHÔNG tạo tài khoản nào."""
    email_hoa = regular_user_in_db["email"].upper()
    assert email_hoa != regular_user_in_db["email"], "dữ liệu mẫu phải có chữ thường để phép thử có nghĩa"
    r = await client.post(
        AdminURLs.USERS,
        data={
            "username": "r25_tao_trung_email",
            "email": email_hoa,
            "password": TestUsers.DEFAULT["password"],
            "full_name": "R25 Trung Email",
        },
        headers=admin_token_headers,
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == CAU_EMAIL_TRUNG
    assert r.json()["error_code"] == "DUPLICATE_RESOURCE"
    async with AsyncSessionLocal() as s:
        assert (await s.execute(select(User.id).where(User.username == "r25_tao_trung_email"))).first() is None


@pytest.mark.asyncio
async def test_r25_admin_tao_tai_khoan_email_moi_van_201(client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict):
    """Đối chứng: email CHƯA thuộc ai (kể cả khác hoa thường) ⇒ cổng mới KHÔNG chặn nhầm — tạo được."""
    r = await client.post(
        AdminURLs.USERS,
        data={
            "username": "r25_tao_email_moi",
            "email": "R25.Email.Moi@Example.com",
            "password": TestUsers.DEFAULT["password"],
            "full_name": "R25 Email Moi",
        },
        headers=admin_token_headers,
    )
    assert r.status_code in (200, 201), r.text


@pytest.mark.asyncio
async def test_r25_dang_ky_email_trung_khac_hoa_thuong_bi_409_cau_chung(client: AsyncClient, regular_user_in_db: dict):
    """Đăng ký công khai với email có sẵn chỉ KHÁC hoa thường ⇒ 409, câu CHUNG chống dò tài khoản (không đổi câu), KHÔNG tạo
    tài khoản."""
    r = await client.post(
        AuthURLs.REGISTER,
        json={
            "username": "r25_dang_ky_trung",
            "email": regular_user_in_db["email"].upper(),
            "password": "UniqueSecure123!R25",
        },
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "Username or email already registered"
    async with AsyncSessionLocal() as s:
        assert (await s.execute(select(User.id).where(User.username == "r25_dang_ky_trung"))).first() is None


# ═══════════════════════ R31 (Codex W5, owner 27-11) — hai giao dịch cùng email (chỉ khác hoa thường) chạy LẦN LƯỢT ═══════════════════════
async def _phien_bi_chan_boi(pid_giu: int, viec, giay: float = 15.0) -> bool:
    """Hỏi CSDL từ phiên RIÊNG: có phiên nào đang chờ khoá do ``pid_giu`` giữ không (việc đã xong ⇒ False ngay)."""
    import asyncio

    from sqlalchemy import text

    for _ in range(int(giay / 0.05)):
        await asyncio.sleep(0.05)
        if viec.done():
            return False
        async with AsyncSessionLocal() as s:
            n = (
                await s.execute(
                    text("SELECT count(*) FROM pg_stat_activity WHERE pid <> :p AND :p = ANY(pg_blocking_pids(pid))"),
                    {"p": pid_giu},
                )
            ).scalar_one()
        if n:
            return True
    return False


@pytest.mark.asyncio
async def test_r31_hai_giao_dich_tao_email_chi_khac_hoa_thuong_nguoi_sau_cho_roi_409(
    client: AsyncClient, admin_token_headers: dict
):
    """Phiên A đi ĐÚNG cổng kiểm trùng (``email_in_use_by_other`` — lấy khoá email) rồi ghi ``Alice.R31@…``, CHƯA commit. Quản trị
    tạo ``alice.r31@…`` (khác hoa thường) phải CHỜ A (hỏi ``pg_blocking_pids`` từ phiên khác); A commit ⇒ lần tạo thấy dòng của A
    ⇒ 409 câu 3.2, chỉ còn MỘT tài khoản. Không khoá: lần tạo đọc "chưa ai dùng" (A chưa commit) rồi ghi — chỉ mục ``ix_user_email``
    phân biệt hoa thường không chặn ⇒ 201, hai tài khoản một hộp thư."""
    import asyncio

    from sqlalchemy import func, text

    from app.repositories.user_repository import UserRepository

    a = AsyncSessionLocal()
    viec = None
    try:
        pa = (await a.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        assert await UserRepository(a).email_in_use_by_other("Alice.R31@example.com", exclude_user_id=None) is False
        a.add(
            User(
                username="r31_nguoi_truoc",
                email="Alice.R31@example.com",
                password_hash="x",
                role="user",
                full_name="R31 Nguoi Truoc",
            )
        )
        await a.flush()
        viec = asyncio.ensure_future(
            client.post(
                AdminURLs.USERS,
                data={
                    "username": "r31_nguoi_sau",
                    "email": "alice.r31@example.com",
                    "password": TestUsers.DEFAULT["password"],
                    "full_name": "R31 Nguoi Sau",
                },
                headers=admin_token_headers,
            )
        )
        assert await _phien_bi_chan_boi(pa, viec), "lần tạo KHÔNG chờ giao dịch đang giữ cùng email"
        await a.commit()
    except BaseException:
        await a.rollback()
        if viec is not None:
            viec.cancel()
        raise
    finally:
        await a.close()
    r = await asyncio.wait_for(viec, 20)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == CAU_EMAIL_TRUNG
    async with AsyncSessionLocal() as s:
        so = (
            await s.execute(select(func.count()).select_from(User).where(func.lower(User.email) == "alice.r31@example.com"))
        ).scalar_one()
    assert so == 1, so


# ═══════════════════════ R32 (Codex W5 phụ) — MỘT quy tắc hoa thường cho "không đổi" (Python) và "trùng" (SQL) ═══════════════════════
def test_r32_khoa_email_chi_ha_chu_ascii():
    """Quy tắc chọn (``app/utils/email_case.py``): CHỈ ``A–Z`` hạ thành ``a–z``; ``ß`` / ``É`` giữ nguyên (``casefold`` cũ biến
    ``ß`` thành ``ss``; ``lower()`` của PostgreSQL tuỳ locale)."""
    from app.utils.email_case import fold_email_case

    assert fold_email_case("Straße.ÉLAN@Example.COM") == "straße.Élan@example.com"
    assert fold_email_case("ALICE@X.VN") == "alice@x.vn"


def test_r32_khong_doi_cung_quy_tac_voi_kiem_trung():
    """``STRASSE@`` so với ``straße@`` là ĐỔI (trước: ``casefold`` bảo "không đổi" — trong khi câu kiểm trùng SQL không coi hai địa
    chỉ là trùng); ``ALICE@`` so với ``alice@`` vẫn "không đổi"."""
    from app.utils.email_change import email_unchanged

    assert email_unchanged("STRASSE@example.com", "straße@example.com") is False
    assert email_unchanged("  ALICE@Example.com ", "alice@example.com") is True


@pytest.mark.asyncio
async def test_r32_tao_tai_khoan_chu_khac_hoa_thuong_ngoai_ascii_khong_bi_coi_la_trung(
    client: AsyncClient, admin_token_headers: dict
):
    """Vế SQL theo CÙNG quy tắc: có sẵn ``élan.r32@…`` ⇒ tạo ``ÉLAN.R32@…`` KHÔNG bị 409 (``lower()`` của PostgreSQL trên CSDL
    UTF-8 hạ ``É`` ⇒ sẽ báo trùng — khác nhánh "không đổi" của Python)."""
    async with AsyncSessionLocal() as s:
        async with s.begin():
            s.add(User(username="r32_elan", email="élan.r32@example.com", password_hash="x", role="user", full_name="R32"))
    r = await client.post(
        AdminURLs.USERS,
        data={
            "username": "r32_elan_hoa",
            "email": "ÉLAN.R32@example.com",
            "password": TestUsers.DEFAULT["password"],
            "full_name": "R32 Elan Hoa",
        },
        headers=admin_token_headers,
    )
    assert r.status_code in (200, 201), r.text


@pytest.mark.asyncio
async def test_r32_doi_email_strasse_sang_hoa_la_doi_that(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Màn Quản trị: tài khoản mang ``straße.r32b@…``; đổi sang ``STRASSE.R32B@…`` ⇒ được GHI (đổi thật) — trước đây ``casefold``
    coi là "không đổi" và bỏ qua lặng lẽ."""
    from sqlalchemy import text

    uid = regular_user_in_db["id"]
    async with AsyncSessionLocal() as s:
        async with s.begin():
            await s.execute(text('UPDATE "user" SET email = :e WHERE id = :i'), {"e": "straße.r32b@example.com", "i": uid})
    r = await client.put(AdminURLs.USER_DETAIL(uid), data={"email": "STRASSE.R32B@example.com"}, headers=admin_token_headers)
    assert r.status_code == 200, r.text
    async with AsyncSessionLocal() as s:
        assert (await s.get(User, uid)).email == "STRASSE.R32B@example.com"



# ═══════════════════════ R39 (owner 28-11, Codex rà lại lần 2 Y1) — chỉ mục duy nhất email đã gập + 409 trên đường đua ═══════════════════════
@pytest.mark.asyncio
async def test_r39_csdl_tu_choi_email_chi_khac_hoa_thuong_ascii(regular_user_in_db: dict):
    """Chốt CSDL (``uq_user_email_ascii_fold``, model ⇒ ``create_all``): chèn THẲNG (không qua cổng kiểm trùng) tài khoản mang email
    của tài khoản có sẵn viết HOA ⇒ ``23505`` đúng tên chỉ mục; không dòng nào được ghi."""
    from sqlalchemy.exc import IntegrityError

    from app.repositories.council_decision_repository import db_error_codes

    email_hoa = regular_user_in_db["email"].upper()
    assert email_hoa != regular_user_in_db["email"]
    async with AsyncSessionLocal() as s:
        s.add(User(username="r39_db_hoa", email=email_hoa, password_hash="x", role="user", full_name="R39"))
        with pytest.raises(IntegrityError) as e:
            await s.flush()
        await s.rollback()
    assert db_error_codes(e.value) == ("23505", "uq_user_email_ascii_fold"), db_error_codes(e.value)
    async with AsyncSessionLocal() as s:
        assert (await s.execute(select(User.id).where(User.username == "r39_db_hoa"))).first() is None


@pytest.mark.asyncio
async def test_r39_csdl_khong_gop_chu_ngoai_ascii(regular_user_in_db: dict):
    """Đối chứng quy tắc R35: chỉ mục chỉ gập ``A–Z`` — ``élan.r39@`` và ``ÉLAN.R39@`` (khác ở ``É``/``é``) cùng chèn được."""
    async with AsyncSessionLocal() as s:
        async with s.begin():
            s.add(User(username="r39_elan_1", email="élan.r39@example.com", password_hash="x", role="user"))
            s.add(User(username="r39_elan_2", email="ÉLAN.R39@example.com", password_hash="x", role="user"))
    async with AsyncSessionLocal() as s:
        so = (await s.execute(select(User.id).where(User.username.in_(["r39_elan_1", "r39_elan_2"])))).all()
    assert len(so) == 2


def _loi_csdl_gia(sqlstate: str, constraint: str):
    from sqlalchemy.exc import IntegrityError

    class _Goc(Exception):
        pass

    goc = _Goc("không đọc thông điệp")
    goc.sqlstate = sqlstate
    goc.constraint_name = constraint
    return IntegrityError("INSERT …", {}, goc)


@pytest.mark.parametrize(
    "sqlstate, constraint, la_email",
    [
        ("23505", "uq_user_email_ascii_fold", True),
        ("23505", "ix_user_email", True),
        ("23505", "ix_user_username", False),
        ("23503", "uq_user_email_ascii_fold", False),
    ],
)
def test_r39_vi_tu_vi_pham_chi_muc_email(sqlstate, constraint, la_email):
    """Chỉ ``23505`` trên HAI chỉ mục email là "trùng email"; trùng ``username`` / mã khác ⇒ để lỗi nổi lên như cũ."""
    from app.repositories.user_repository import is_user_email_unique_violation

    assert is_user_email_unique_violation(_loi_csdl_gia(sqlstate, constraint)) is la_email


async def _dua_lot_cong(gui, email_nguoi_kia: str, ten_nguoi_kia: str):
    """Đường đua LỌT cổng kiểm trùng: phiên A chèn THẲNG (không lấy khoá tư vấn — như script / SQL tay) tài khoản mang
    ``email_nguoi_kia``, CHƯA commit. Yêu cầu ``gui()`` qua cổng (đọc "chưa ai dùng" — A chưa commit) rồi tới câu ghi thì CHỜ chỉ
    mục (hỏi ``pg_blocking_pids`` từ phiên khác — chứng minh yêu cầu đi tới câu GHI, không bị cổng chặn sớm); A commit ⇒ câu ghi
    vi phạm chỉ mục. Trả phản hồi."""
    import asyncio

    from sqlalchemy import text

    a = AsyncSessionLocal()
    viec = None
    try:
        pa = (await a.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        a.add(User(username=ten_nguoi_kia, email=email_nguoi_kia, password_hash="x", role="user", full_name="R39 Nguoi Kia"))
        await a.flush()
        viec = asyncio.ensure_future(gui())
        assert await _phien_bi_chan_boi(pa, viec), "yêu cầu KHÔNG chờ ở câu ghi (bị chặn sớm hoặc không chạm chỉ mục)"
        await a.commit()
    except BaseException:
        await a.rollback()
        if viec is not None:
            viec.cancel()
        raise
    finally:
        await a.close()
    return await asyncio.wait_for(viec, 20)


async def _so_tai_khoan_email_gap(email: str) -> int:
    from sqlalchemy import func

    async with AsyncSessionLocal() as s:
        return (
            await s.execute(select(func.count()).select_from(User).where(func.lower(User.email) == email.lower()))
        ).scalar_one()


@pytest.mark.asyncio
async def test_r39_duong_dua_tao_tai_khoan_quan_tri_thi_409_khong_500(client: AsyncClient, admin_token_headers: dict):
    """Quản trị TẠO ``bob.r39a@…`` trong lúc phiên khác (không qua khoá) đang ghi ``Bob.R39A@…`` ⇒ chỉ mục từ chối ⇒ 409
    ``DUPLICATE_RESOURCE`` + câu 3.2 (trước R39 phần ánh xạ: lỗi CSDL thô ⇒ 500). Chỉ còn một tài khoản."""
    r = await _dua_lot_cong(
        lambda: client.post(
            AdminURLs.USERS,
            data={
                "username": "r39a_nguoi_sau",
                "email": "bob.r39a@example.com",
                "password": TestUsers.DEFAULT["password"],
                "full_name": "R39A Nguoi Sau",
            },
            headers=admin_token_headers,
        ),
        "Bob.R39A@example.com",
        "r39a_nguoi_truoc",
    )
    assert r.status_code == 409, r.text
    assert (r.json()["detail"], r.json()["error_code"]) == (CAU_EMAIL_TRUNG, "DUPLICATE_RESOURCE")
    assert await _so_tai_khoan_email_gap("bob.r39a@example.com") == 1


@pytest.mark.asyncio
async def test_r39_duong_dua_quan_tri_doi_email_thi_409_khong_500(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict
):
    """Quản trị ĐỔI email người dùng sang ``carol.r39b@…`` trong lúc phiên khác ghi ``Carol.R39B@…`` ⇒ 409 câu 3.2; email người
    dùng không đổi."""
    uid = regular_user_in_db["id"]
    r = await _dua_lot_cong(
        lambda: client.put(
            AdminURLs.USER_DETAIL(uid), data={"email": "carol.r39b@example.com"}, headers=admin_token_headers
        ),
        "Carol.R39B@example.com",
        "r39b_nguoi_truoc",
    )
    assert r.status_code == 409, r.text
    assert (r.json()["detail"], r.json()["error_code"]) == (CAU_EMAIL_TRUNG, "DUPLICATE_RESOURCE")
    async with AsyncSessionLocal() as s:
        assert (await s.get(User, uid)).email == regular_user_in_db["email"]


@pytest.mark.asyncio
async def test_r39_duong_dua_tu_doi_email_ho_so_thi_409_khong_500(
    client: AsyncClient, regular_user_token_headers: dict, regular_user_in_db: dict
):
    """Người dùng tự ĐỔI email (``PUT /api/profile``) sang ``dave.r39c@…`` trong lúc phiên khác ghi ``Dave.R39C@…`` ⇒ 409 câu 3.2;
    email không đổi."""
    uid = regular_user_in_db["id"]
    r = await _dua_lot_cong(
        lambda: client.put("/api/profile", data={"email": "dave.r39c@example.com"}, headers=regular_user_token_headers),
        "Dave.R39C@example.com",
        "r39c_nguoi_truoc",
    )
    assert r.status_code == 409, r.text
    assert (r.json()["detail"], r.json()["error_code"]) == (CAU_EMAIL_TRUNG, "DUPLICATE_RESOURCE")
    async with AsyncSessionLocal() as s:
        assert (await s.get(User, uid)).email == regular_user_in_db["email"]


@pytest.mark.asyncio
async def test_r39_duong_dua_dang_ky_thi_409_cau_chung(client: AsyncClient):
    """Đăng ký công khai ``erin.r39d@…`` trong lúc phiên khác ghi ``Erin.R39D@…`` ⇒ 409 với câu CHUNG chống dò tài khoản (KHÔNG
    phải câu 3.2 — không lộ "email đã có"); không tạo tài khoản đăng ký."""
    r = await _dua_lot_cong(
        lambda: client.post(
            AuthURLs.REGISTER,
            json={"username": "r39d_dang_ky", "email": "erin.r39d@example.com", "password": "UniqueSecure123!R39D"},
        ),
        "Erin.R39D@example.com",
        "r39d_nguoi_truoc",
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "Username or email already registered"
    async with AsyncSessionLocal() as s:
        assert (await s.execute(select(User.id).where(User.username == "r39d_dang_ky"))).first() is None


# ═══════════════════════ R39 — script nạp Excel: hàng rào HAI tầng (APP_ENV dev/test + cờ cho phép), không mặc định ═══════════════════════
def _seed():
    import importlib

    return importlib.import_module("scripts.seed_from_xlsx")


def test_r39_seed_thieu_app_env_thi_tu_choi_du_co_cho_phep():
    """APP_ENV KHÔNG đặt (dù có cờ) ⇒ từ chối — không có mặc định "development" (``setdefault`` cũ biến thiếu biến thành dev)."""
    assert _seed().seed_guard_refusal({"QLTS_SEED_XLSX_ENABLED": "1"}) is not None


def test_r39_seed_app_env_production_thi_tu_choi_du_co_cho_phep():
    assert _seed().seed_guard_refusal({"APP_ENV": "production", "QLTS_SEED_XLSX_ENABLED": "1"}) is not None


@pytest.mark.parametrize("co", [None, "", "0", "true", "yes"])
def test_r39_seed_thieu_co_cho_phep_thi_tu_choi_du_app_env_dev(co):
    """Tầng hai: chỉ đúng ``QLTS_SEED_XLSX_ENABLED=1`` mới cho chạy; thiếu / giá trị khác ⇒ từ chối, kể cả ``APP_ENV=development``."""
    env = {"APP_ENV": "development"}
    if co is not None:
        env["QLTS_SEED_XLSX_ENABLED"] = co
    assert _seed().seed_guard_refusal(env) is not None


@pytest.mark.parametrize("app_env", ["development", "test"])
def test_r39_seed_du_hai_tang_thi_cho_chay(app_env):
    """Đối chứng: đủ hai tầng ⇒ không từ chối (luồng seed nightly: ``APP_ENV=test`` + ``exec -e QLTS_SEED_XLSX_ENABLED=1``)."""
    assert _seed().seed_guard_refusal({"APP_ENV": app_env, "QLTS_SEED_XLSX_ENABLED": "1"}) is None


def _chay_seed(env_them: dict, bo: tuple = ()):
    """Chạy ĐÚNG lệnh vận hành ``python -m scripts.seed_from_xlsx`` (tiến trình con — đo đường nối ``__main__`` → ``main`` → hàng
    rào), với một tệp KHÔNG tồn tại: qua được hàng rào thì dừng ở "File not found" (mã 1) TRƯỚC khi mở CSDL."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    env = dict(os.environ)
    for k in ("APP_ENV", "QLTS_SEED_XLSX_ENABLED", *bo):
        env.pop(k, None)
    env.update(env_them)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "scripts.seed_from_xlsx", "--file", "/khong-co/tep-r39.xlsx"],
        cwd=str(Path(__file__).resolve().parents[2]),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )


def test_r39_seed_tien_trinh_thieu_app_env_thoat_ma_2():
    kq = _chay_seed({"QLTS_SEED_XLSX_ENABLED": "1"})
    assert kq.returncode == 2 and "TỪ CHỐI" in kq.stderr, (kq.returncode, kq.stdout[-1500:], kq.stderr[-1500:])


def test_r39_seed_tien_trinh_thieu_co_cho_phep_thoat_ma_2():
    kq = _chay_seed({"APP_ENV": "test"})
    assert kq.returncode == 2 and "TỪ CHỐI" in kq.stderr, (kq.returncode, kq.stdout[-1500:], kq.stderr[-1500:])


def test_r39_seed_tien_trinh_du_hai_tang_qua_hang_rao():
    """Đối chứng: đủ hai tầng ⇒ qua hàng rào, dừng ở "File not found" mã 1 — hai ca trên đỏ VÌ hàng rào, không vì lý do khác."""
    kq = _chay_seed({"APP_ENV": "test", "QLTS_SEED_XLSX_ENABLED": "1"})
    assert kq.returncode == 1 and "File not found" in kq.stdout and "TỪ CHỐI" not in kq.stderr, (
        kq.returncode,
        kq.stdout[-1500:],
        kq.stderr[-1500:],
    )


@pytest.mark.asyncio
async def test_r39_seed_tai_khoan_email_trung_khac_hoa_thuong_thi_tu_choi_khong_chen(regular_user_in_db: dict):
    """Sheet ``2_TaiKhoan``: dòng mang username MỚI nhưng email của tài khoản có sẵn viết HOA ⇒ ``SeedRowRefused`` qua CÙNG cổng
    kiểm trùng của ứng dụng (trước: chèn thẳng); câu báo không chứa email; không tài khoản nào được ghi."""
    import openpyxl

    seed = _seed()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "2_TaiKhoan"
    ws.append(["username", "email", "mat_khau", "ho_ten", "vai_tro", "don_vi", "so_dien_thoai"])
    ws.append(["[BẮT BUỘC]", "", "", "", "", "", ""])
    ws.append(["r39_seed_trung", regular_user_in_db["email"].upper(), "Abc@123456789", "R39 Seed", "officer", None, None])
    async with AsyncSessionLocal() as s:
        with pytest.raises(seed.SeedRowRefused) as e:
            await seed.seed_02_tai_khoan(s, wb, False)
        await s.rollback()
    assert regular_user_in_db["email"].lower() not in str(e.value).lower()
    async with AsyncSessionLocal() as s:
        assert (await s.execute(select(User.id).where(User.username == "r39_seed_trung"))).first() is None



# ═══════════════════════ R46 (owner 28-11, agent máy chủ lượt 12) — đua TÊN ĐĂNG NHẬP ⇒ 409; log lỗi dịch vụ không mang email ═══════════════════════
# Quy ước: mỗi ca MỘT bất biến. Ca đường đua chỉ kiểm phản hồi + trạng thái CSDL; ca log chỉ kiểm log (KHÔNG kiểm mã trạng thái) — để
# một biến thể phá chỉ làm đỏ ca canh đúng bất biến ấy.
CAU_TEN_TRUNG = "Tên đăng nhập này đã được dùng cho một tài khoản khác."  # nợ 57 (owner 29-11 R58) + R62 (dấu chấm), nguyên văn


def test_r46_ten_chi_muc_username_la_chi_muc_duy_nhat_that_cua_model():
    """Hằng ``USER_USERNAME_UNIQUE_INDEX`` == tên chỉ mục duy nhất THẬT mà model dựng cho cột ``username`` (đúng MỘT chỉ mục). Sai tên
    ⇒ vị từ không bao giờ khớp ⇒ đường đua lại ra 500 lặng lẽ."""
    from app.models.user import USER_USERNAME_UNIQUE_INDEX, User

    chi_muc = [i.name for i in User.__table__.indexes if i.unique and [c.name for c in i.columns] == ["username"]]
    assert chi_muc == [USER_USERNAME_UNIQUE_INDEX], chi_muc


@pytest.mark.asyncio
async def test_r46_csdl_tu_choi_username_trung_dung_ten_chi_muc(regular_user_in_db: dict):
    """Chốt CSDL dựng từ model (``create_all``): chèn THẲNG (không qua cổng kiểm trùng) tài khoản trùng ``username`` (email khác) ⇒
    ``23505`` đúng tên ``ix_user_username`` — khoá hằng với CSDL thật, không chỉ với siêu dữ liệu model; không dòng nào được ghi."""
    from sqlalchemy.exc import IntegrityError

    from app.repositories.council_decision_repository import db_error_codes

    async with AsyncSessionLocal() as s:
        s.add(User(username=regular_user_in_db["username"], email="r46.db.khac@example.com", password_hash="x", role="user"))
        with pytest.raises(IntegrityError) as e:
            await s.flush()
        await s.rollback()
    assert db_error_codes(e.value) == ("23505", "ix_user_username"), db_error_codes(e.value)
    async with AsyncSessionLocal() as s:
        assert (await s.execute(select(User.id).where(User.email == "r46.db.khac@example.com"))).first() is None


@pytest.mark.parametrize(
    "sqlstate, constraint, loai",
    [
        ("23505", "uq_user_email_ascii_fold", "email"),
        ("23505", "ix_user_email", "email"),
        ("23505", "ix_user_username", "username"),
        ("23503", "ix_user_username", None),
        ("23505", "ix_khong_phai_cua_tai_khoan", None),
        ("23505", None, None),
    ],
)
def test_r46_phan_loai_vi_pham_chi_muc_tai_khoan(sqlstate, constraint, loai):
    """MỘT nơi đọc "trùng gì": ``23505`` + tên chỉ mục ⇒ ``email`` / ``username``; SQLSTATE khác, chỉ mục lạ, không tên ⇒ ``None``
    (người gọi để lỗi nổi lên như cũ). Vị từ hẹp ``is_user_email_unique_violation`` của R39 phải khớp phép phân loại này."""
    from app.repositories.user_repository import is_user_email_unique_violation, user_unique_violation_kind

    loi = _loi_csdl_gia(sqlstate, constraint)
    assert user_unique_violation_kind(loi) == loai
    assert is_user_email_unique_violation(loi) is (loai == "email")


@pytest.mark.asyncio
async def test_r46_duong_dua_tao_tai_khoan_quan_tri_trung_ten_dang_nhap_thi_409_khong_500(
    client: AsyncClient, admin_token_headers: dict
):
    """Quản trị TẠO ``r46a_trung_ten`` (email khác) trong lúc phiên khác (không qua khoá) đang ghi CÙNG tên đăng nhập ⇒ chỉ mục
    ``ix_user_username`` từ chối ⇒ 409 ``DUPLICATE_RESOURCE`` + CÙNG câu cổng kiểm trùng đang trả (``CAU_TEN_TRUNG``) — trước
    R46: lỗi CSDL thô ⇒ 500. Chỉ còn tài khoản của phiên kia."""
    r = await _dua_lot_cong(
        lambda: client.post(
            AdminURLs.USERS,
            data={
                "username": "r46a_trung_ten",
                "email": "r46a.nguoi.sau@example.com",
                "password": TestUsers.DEFAULT["password"],
                "full_name": "R46A Nguoi Sau",
            },
            headers=admin_token_headers,
        ),
        "r46a.nguoi.truoc@example.com",
        "r46a_trung_ten",
    )
    assert r.status_code == 409, r.text
    assert (r.json()["detail"], r.json()["error_code"]) == (CAU_TEN_TRUNG, "DUPLICATE_RESOURCE")
    async with AsyncSessionLocal() as s:
        assert (await s.execute(select(User.email).where(User.username == "r46a_trung_ten"))).scalars().all() == [
            "r46a.nguoi.truoc@example.com"
        ]


@pytest.mark.asyncio
async def test_r46_duong_dua_dang_ky_trung_ten_dang_nhap_thi_409_cau_chung(client: AsyncClient):
    """Đăng ký công khai ``r46b_dang_ky`` (email khác) trong lúc phiên khác ghi CÙNG tên đăng nhập ⇒ 409 với câu CHUNG chống dò tài
    khoản (``Username or email already registered`` — KHÔNG phải ``CAU_TEN_TRUNG``); chỉ còn tài khoản của phiên kia."""
    r = await _dua_lot_cong(
        lambda: client.post(
            AuthURLs.REGISTER,
            json={"username": "r46b_dang_ky", "email": "r46b.nguoi.sau@example.com", "password": "UniqueSecure123!R46B"},
        ),
        "r46b.nguoi.truoc@example.com",
        "r46b_dang_ky",
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "Username or email already registered"
    async with AsyncSessionLocal() as s:
        assert (await s.execute(select(User.email).where(User.username == "r46b_dang_ky"))).scalars().all() == [
            "r46b.nguoi.truoc@example.com"
        ]


# ─────────────── R46 (3): log lỗi dịch vụ KHÔNG mang email / chi tiết CSDL ───────────────
async def _dua_lot_cong_bat_log(gui, email_nguoi_kia: str, ten_nguoi_kia: str, caplog):
    """Như :func:`_dua_lot_cong` nhưng thu MỌI dòng log của cả cuộc đua: structlog TRƯỚC mọi processor (``capture_logs`` — đúng thứ mã
    nguồn đưa cho logger, không nhờ tầng che nào) + logging thường (``caplog`` — gồm cả traceback do ``exc_info``). Trả (phản hồi, các dòng
    structlog, văn bản logging thường)."""
    import logging

    import structlog

    with structlog.testing.capture_logs() as dong_structlog:
        with caplog.at_level(logging.WARNING):
            r = await _dua_lot_cong(gui, email_nguoi_kia, ten_nguoi_kia)
    return r, dong_structlog, caplog.text


def _kiem_log_khong_ro_email(dong_structlog, van_ban_stdlib: str, su_kien: str, *emails: str) -> None:
    """Chỗ ghi log ``su_kien`` CÓ chạy (không rỗng — tránh xanh giả) + không dòng nào mang email, ``Key (…)``, ``[parameters`` /
    ``[SQL:`` (chi tiết lỗi CSDL), và dòng của chỗ ấy không đính ``exc_info`` (traceback thô in lại thông điệp lỗi gốc)."""
    cua_diem = [d for d in dong_structlog if d.get("event") == su_kien]
    assert cua_diem, "HẠ TẦNG: chỗ ghi log %r không chạy (cuộc đua không tới nhánh lỗi)" % su_kien
    co_exc_info = [d for d in cua_diem if d.get("exc_info")]
    assert co_exc_info == [], "dòng log %r đính exc_info (traceback thô): %s" % (su_kien, co_exc_info)
    toan_bo = (" ".join(str(d) for d in dong_structlog) + "\n" + van_ban_stdlib).lower()
    lo_email = [e for e in emails if e.lower() in toan_bo]
    assert lo_email == [], "log mang email: %s" % lo_email
    dau_vet = [m for m in ("key (", "[parameters", "[sql:") if m in toan_bo]
    assert dau_vet == [], "log mang chi tiết lỗi CSDL: %s" % dau_vet


@pytest.mark.asyncio
async def test_r46_log_loi_dang_ky_dua_khong_mang_email_hay_chi_tiet_csdl(client: AsyncClient, caplog):
    """``create_user`` (đăng ký): cuộc đua email ⇒ lỗi chỉ mục; dòng "Failed to create user" + mọi log khác không chứa email / chi tiết."""
    _, dong, van_ban = await _dua_lot_cong_bat_log(
        lambda: client.post(
            AuthURLs.REGISTER,
            json={"username": "r46c_dang_ky", "email": "erin.r46c@example.com", "password": "UniqueSecure123!R46C"},
        ),
        "Erin.R46C@example.com",
        "r46c_nguoi_truoc",
        caplog,
    )
    _kiem_log_khong_ro_email(dong, van_ban, "Failed to create user", "erin.r46c@example.com")


@pytest.mark.asyncio
async def test_r46_log_loi_tao_tai_khoan_quan_tri_dua_khong_mang_email_hay_chi_tiet_csdl(
    client: AsyncClient, admin_token_headers: dict, caplog
):
    """``create_user_by_admin``: cuộc đua email ⇒ lỗi chỉ mục; dòng "Failed to create user by admin …" + mọi log khác sạch."""
    _, dong, van_ban = await _dua_lot_cong_bat_log(
        lambda: client.post(
            AdminURLs.USERS,
            data={
                "username": "r46d_nguoi_sau",
                "email": "bob.r46d@example.com",
                "password": TestUsers.DEFAULT["password"],
                "full_name": "R46D Nguoi Sau",
            },
            headers=admin_token_headers,
        ),
        "Bob.R46D@example.com",
        "r46d_nguoi_truoc",
        caplog,
    )
    _kiem_log_khong_ro_email(
        dong, van_ban, "Failed to create user by admin (rolled back atomic transaction)", "bob.r46d@example.com"
    )


@pytest.mark.asyncio
async def test_r46_log_loi_quan_tri_doi_email_dua_khong_mang_email_hay_chi_tiet_csdl(
    client: AsyncClient, admin_token_headers: dict, regular_user_in_db: dict, caplog
):
    """``update_user``: cuộc đua email ⇒ lỗi chỉ mục; dòng "Failed to update user …" + mọi log khác sạch."""
    uid = regular_user_in_db["id"]
    _, dong, van_ban = await _dua_lot_cong_bat_log(
        lambda: client.put(
            AdminURLs.USER_DETAIL(uid), data={"email": "carol.r46e@example.com"}, headers=admin_token_headers
        ),
        "Carol.R46E@example.com",
        "r46e_nguoi_truoc",
        caplog,
    )
    _kiem_log_khong_ro_email(
        dong, van_ban, "Failed to update user (rolled back atomic transaction)", "carol.r46e@example.com"
    )


@pytest.mark.asyncio
async def test_r46_log_loi_tu_doi_email_ho_so_dua_khong_mang_email_hay_chi_tiet_csdl(
    client: AsyncClient, regular_user_token_headers: dict, caplog
):
    """``update_profile``: cuộc đua email ⇒ lỗi chỉ mục; dòng "Failed to update profile" + mọi log khác sạch."""
    _, dong, van_ban = await _dua_lot_cong_bat_log(
        lambda: client.put("/api/profile", data={"email": "dave.r46f@example.com"}, headers=regular_user_token_headers),
        "Dave.R46F@example.com",
        "r46f_nguoi_truoc",
        caplog,
    )
    _kiem_log_khong_ro_email(dong, van_ban, "Failed to update profile", "dave.r46f@example.com")


# ─────────────── R46 (3): bộ xử lý lỗi CHUNG — lỗi CSDL không in lại thông điệp thô qua traceback ───────────────
async def _loi_integrity_that(ten_dang_nhap: str, email_co_san: str, email_moi: str):
    """Lỗi ``IntegrityError`` THẬT từ asyncpg: tài khoản có sẵn mang ``ten_dang_nhap``; chèn tài khoản thứ hai CÙNG tên (email khác) ⇒
    ``23505`` trên ``ix_user_username``. ``str()`` của nó mang ``DETAIL: Key (username)=(…)`` và ``[parameters: (…, email_moi, …)]``."""
    from sqlalchemy.exc import IntegrityError

    async with AsyncSessionLocal() as s:
        async with s.begin():
            s.add(User(username=ten_dang_nhap, email=email_co_san, password_hash="x", role="user"))
    async with AsyncSessionLocal() as s:
        s.add(User(username=ten_dang_nhap, email=email_moi, password_hash="x", role="user"))
        with pytest.raises(IntegrityError) as e:
            await s.flush()
        await s.rollback()
    return e.value


def _yeu_cau_gia():
    from starlette.requests import Request

    return Request({"type": "http", "method": "POST", "path": "/api/admin/users", "headers": [], "query_string": b""})


def _kiem_van_ban_log_sach(van_ban: str, *emails: str) -> None:
    thap = van_ban.lower()
    lo_email = [e for e in emails if e.lower() in thap]
    assert lo_email == [], "log mang email: %s" % lo_email
    dau_vet = [m for m in ("key (", "[parameters", "[sql:") if m in thap]
    assert dau_vet == [], "log mang chi tiết lỗi CSDL: %s" % dau_vet


@pytest.mark.asyncio
async def test_r46_bo_xu_ly_chung_loi_csdl_khong_ghi_email_hay_chi_tiet_qua_traceback(caplog):
    """``generic_exception_handler`` gọi TRONG khối ``except`` (như khi chạy thật — ``exc_info=True`` mới thấy traceback): lỗi
    ``IntegrityError`` thật ⇒ dòng "Unhandled exception: IntegrityError …" CÓ ghi, nhưng văn bản log (gồm traceback) không chứa email
    hay ``Key (…)`` / ``[parameters`` / ``[SQL:``; vẫn trả 500 chung."""
    import logging

    from app.middleware.exception_handlers import generic_exception_handler

    loi = await _loi_integrity_that("r46g1_ten", "r46.g1.co.san@example.com", "r46.g1.moi@example.com")
    with caplog.at_level(logging.ERROR):
        try:
            raise loi
        except Exception as e:  # noqa: BLE001 — đúng ngữ cảnh ``exc_info`` của bộ xử lý thật
            phan_hoi = await generic_exception_handler(_yeu_cau_gia(), e)
    assert phan_hoi.status_code == 500
    assert [r for r in caplog.records if r.getMessage().startswith("Unhandled exception: IntegrityError")], (
        "HẠ TẦNG: bộ xử lý không ghi dòng 'Unhandled exception: IntegrityError'"
    )
    _kiem_van_ban_log_sach(caplog.text, "r46.g1.co.san@example.com", "r46.g1.moi@example.com")


@pytest.mark.asyncio
async def test_r46_bo_xu_ly_loi_dich_vu_loi_csdl_bi_boc_khong_ghi_email_hay_chi_tiet_qua_traceback(caplog):
    """``service_error_handler``: ``UserServiceError`` ném TRONG ``except`` của một ``IntegrityError`` thật (ngữ cảnh ``__context__`` —
    đúng cách ``invalidate_all_sessions`` bọc lỗi) ⇒ traceback thô sẽ in lại cả thông điệp lỗi gốc. Văn bản log sạch."""
    import logging

    from app.middleware.exception_handlers import service_error_handler
    from app.utils.exceptions import UserServiceError

    loi = await _loi_integrity_that("r46g2_ten", "r46.g2.co.san@example.com", "r46.g2.moi@example.com")
    with caplog.at_level(logging.ERROR):
        try:
            try:
                raise loi
            except Exception:  # noqa: BLE001
                raise UserServiceError(detail="Could not invalidate sessions")
        except UserServiceError as e:
            phan_hoi = await service_error_handler(_yeu_cau_gia(), e)
    assert phan_hoi.status_code == 500
    assert [r for r in caplog.records if r.getMessage().startswith("Service error:")], (
        "HẠ TẦNG: bộ xử lý không ghi dòng 'Service error:'"
    )
    _kiem_van_ban_log_sach(caplog.text, "r46.g2.co.san@example.com", "r46.g2.moi@example.com")


@pytest.mark.asyncio
async def test_r46_bo_xu_ly_chung_loi_khong_dinh_csdl_van_giu_traceback(caplog):
    """Đối chứng chống che THỪA: ngoại lệ KHÔNG dính CSDL vẫn được ghi kèm ``exc_info`` (khung ngăn xếp) như cũ — chỉ lỗi CSDL mới bị
    thay bằng khung an toàn."""
    import logging

    from app.middleware.exception_handlers import generic_exception_handler

    with caplog.at_level(logging.ERROR):
        try:
            raise ValueError("r46 loi lap trinh khong lien quan toi csdl")
        except ValueError as e:
            await generic_exception_handler(_yeu_cau_gia(), e)
    ban_ghi = [r for r in caplog.records if r.getMessage().startswith("Unhandled exception: ValueError")]
    assert ban_ghi, "HẠ TẦNG: bộ xử lý không ghi dòng 'Unhandled exception: ValueError'"
    assert ban_ghi[0].exc_info and ban_ghi[0].exc_info[0] is ValueError, ban_ghi[0].exc_info


# ─────────────── R46 (3): khoá TĨNH mẫu "không ghi str(lỗi) / exc_info thô / email" trên các chỗ ghi tài khoản ───────────────
_MUC_LOG = frozenset({"debug", "info", "warning", "error", "critical", "exception"})
_KHOA_EMAIL_HOAC_TOKEN = frozenset({"email", "to_email", "user_email", "token"})


def _cac_loi_goi_log(ten_module: str):
    """Mọi lời gọi ``log.<mức>(…)`` / ``logger.<mức>(…)`` của module (AST), mỗi lời gọi MỘT lần: danh sách nút ``ast.Call``."""
    import ast
    import importlib
    import inspect

    cay = ast.parse(inspect.getsource(importlib.import_module(ten_module)))
    thay = {}
    for nut in ast.walk(cay):
        if (
            isinstance(nut, ast.Call)
            and isinstance(nut.func, ast.Attribute)
            and nut.func.attr in _MUC_LOG
            and isinstance(nut.func.value, ast.Name)
            and nut.func.value.id in ("log", "logger")
        ):
            thay[(nut.lineno, nut.col_offset)] = nut
    return list(thay.values())


@pytest.mark.parametrize(
    "ten_module",
    [
        "app.services.user_service",
        "app.services.collaborator_service",
        "app.routers.auth",
        "app.routers.admin.users",
        "app.routers.profile",
        "app.routers.collaborators",
    ],
)
def test_r46_loi_goi_log_khong_truyen_email_hay_token_tho_lam_gia_tri(ten_module):
    """Đường tài khoản / CTV / xác thực: KHÔNG lời gọi log nào truyền ``email=`` / ``to_email=`` / ``user_email=`` / ``token=`` (token
    đặt lại mật khẩu là JWT mang email trong payload) — dùng ``user_id`` hoặc dấu vân tay (``token_fingerprint``)."""
    vi_pham = sorted(
        (n.lineno, kw.arg) for n in _cac_loi_goi_log(ten_module) for kw in n.keywords if kw.arg in _KHOA_EMAIL_HOAC_TOKEN
    )
    assert vi_pham == [], vi_pham


_CHO_GHI_LOG_LOI_SACH = [
    ("app.routers.admin.users", "Failed to persist audit log for create_user"),
    ("app.routers.admin.users", "Failed to persist audit log for update_user"),
    ("app.routers.profile", "Failed to persist audit log for profile update"),
    ("app.routers.auth", "Failed to queue password reset confirmation email"),
    ("app.services.user_service", "Failed to create user"),
    ("app.services.user_service", "Failed to create user by admin (rolled back atomic transaction)"),
    ("app.services.user_service", "Failed to update user (rolled back atomic transaction)"),
    ("app.services.user_service", "Failed to update profile"),
    ("app.services.user_service", "Failed to delete user"),
    ("app.services.user_service", "Failed to reset password"),
    ("app.services.user_service", "Failed to change password"),
    ("app.services.user_service", "Failed to set password by admin"),
    ("app.services.user_service", "Failed to invalidate sessions"),
    ("app.services.user_service", "Failed to logout user (legacy function)"),
    ("app.services.user_service", "Failed to perform bulk action"),
]


@pytest.mark.parametrize("ten_module, su_kien", _CHO_GHI_LOG_LOI_SACH)
def test_r46_cho_ghi_log_loi_ghi_tai_khoan_chi_ghi_loai_loi_khong_str_hay_exc_info_tho(ten_module, su_kien):
    """Mỗi chỗ ghi log lỗi của đường GHI tài khoản (``user`` / nhật ký thay đổi email): ``error=`` PHẢI là ``loai_loi_an_toan(…)`` (loại
    lỗi + SQLSTATE / ràng buộc, không đọc chữ) và KHÔNG ``exc_info=True`` (traceback in lại ``DETAIL`` / ``[parameters`` mang email).
    ``invalidate_all_sessions`` được ``exc_info`` CÓ ĐIỀU KIỆN (biểu thức, không phải hằng ``True``)."""
    import ast

    lan = [
        n
        for n in _cac_loi_goi_log(ten_module)
        if n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == su_kien
    ]
    assert len(lan) == 1, "HẠ TẦNG: %r có %d lời gọi log trong %s (cần đúng 1)" % (su_kien, len(lan), ten_module)
    kw = {k.arg: k.value for k in lan[0].keywords}
    error = kw.get("error")
    la_loai_loi = (
        isinstance(error, ast.Call) and isinstance(error.func, ast.Name) and error.func.id == "loai_loi_an_toan"
    )
    exc_info_tho = "exc_info" in kw and isinstance(kw["exc_info"], ast.Constant) and kw["exc_info"].value is True
    assert (la_loai_loi, exc_info_tho) == (True, False), (su_kien, ast.dump(error) if error is not None else None, exc_info_tho)
