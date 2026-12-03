# tests/fixtures/mfa_tokens.py
"""Phát ``mfa_token`` cho test Y NHƯ ``/login`` phát (gói P3a, mục 25).

Từ P3a, ``mfa_service.create_mfa_token`` BẮT BUỘC ``password_fp`` (claim ``pwf`` = vân tay hash mật khẩu mà ``/login``
vừa kiểm đúng), và ``/verify-mfa`` từ chối token thiếu claim ấy. Test nào tự nặn ``mfa_token`` thì lấy vân tay của hash
HIỆN HÀNH trong CSDL — đúng giá trị ``/login`` sẽ chụp lúc kiểm mật khẩu — qua MỘT helper này, không tự tính lại.

Người dùng phải đã COMMIT (đọc bằng phiên ``AsyncSessionLocal`` riêng, như phiên của app).
"""
from __future__ import annotations

from sqlalchemy import select


async def mfa_token_nhu_login(username: str, user_id: int) -> str:
    """``mfa_token`` mang ``pwf`` của hash mật khẩu đang lưu cho ``user_id``."""
    from app import models
    from app.database import AsyncSessionLocal
    from app.services import mfa_service, user_service

    async with AsyncSessionLocal() as s:
        password_hash = (
            await s.execute(select(models.User.password_hash).where(models.User.id == user_id))
        ).scalar_one()
    return mfa_service.create_mfa_token(
        username, user_id, password_fp=user_service.password_fingerprint(password_hash)
    )
