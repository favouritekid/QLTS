#!/usr/bin/env python3
"""
Restore Casbin Rules from Policy Templates.

This script recreates ALL casbin rules for system roles from policy_templates.py
after the casbin_rule table was accidentally dropped.

Usage:
    cd Backend_FastAPI
    python scripts/maintenance/restore_casbin_rules.py

⚠️ R128 Q5 / Codex K3 (03-12-2026): script KẾT THÚC bằng ``enforcer.save_policy()`` — adapter async hiện thực nó là
``DELETE FROM casbin_rule`` rồi ghi lại TOÀN BỘ model trong bộ nhớ (đã đo, xem ``app/routers/admin/roles.py`` và
``tests/unit/test_casbin_lock_coverage.py::test_app_khong_con_goi_save_policy``). Tức là xoá-rồi-nạp-lại cả bảng, cộng
thêm các dòng mẫu ba trường (không ``eft``). ``Dockerfile`` ``COPY . .`` và ``.dockerignore`` không loại
``scripts/maintenance/`` (đọc mã, chưa đo trên ảnh), nên script chạy được trong container production với
``settings.DATABASE_URL`` của production. Vì thế nó đi qua CÙNG hàng rào với đường đồng bộ từ mẫu
(``app/services/casbin_template_resync_guard.py::assert_template_resync_allowed``) — chỉ chạy khi ``APP_ENV`` ∈
{development, test} VÀ ``current_database()`` ∈ {qlts_dev, qlts_test}; ngoài đó ném ``ConflictError`` TRƯỚC khi dựng
adapter / enforcer, tiến trình thoát ≠0. Ca kiểm: ``tests/api/test_casbin_chan_dong_bo_tu_mau.py::
test_c6_script_khoi_phuc_tu_mau_bi_chan_truoc_khi_dung_enforcer``.
"""

import asyncio
import sys
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import casbin
from casbin_async_sqlalchemy_adapter import Adapter as AsyncCasbinAdapter
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.config import settings
from app.casbin_config.policy_templates import (
    apply_template,
    POLICY_TEMPLATES,
)
from app.services.casbin_template_resync_guard import assert_template_resync_allowed


# Roles to restore with their templates
ROLE_TEMPLATE_MAPPING = {
    "role:officer": "officer",
    "role:manager": "manager",
    "role:admin": "admin",
}


async def restore_casbin_rules():
    """Restore all casbin rules from templates."""
    
    print("=" * 60)
    print("🔄 RESTORING CASBIN RULES FROM TEMPLATES")
    print("=" * 60)
    
    print("\n🔧 Connecting to database...")
    engine = create_async_engine(
        settings.DATABASE_URL,
        echo=False,
        pool_pre_ping=True,
    )

    # Hàng rào TRƯỚC khi dựng adapter / enforcer (xem docstring đầu tệp). Hỏi tên CSDL trên chính engine sẽ ghi.
    try:
        async with AsyncSession(engine) as phien:
            await assert_template_resync_allowed(phien)
    except BaseException:
        await engine.dispose()
        raise

    print("🔧 Initializing Casbin adapter...")
    adapter = AsyncCasbinAdapter(engine)

    print("🔧 Loading Casbin enforcer...")
    enforcer = casbin.AsyncEnforcer("auth_model.conf", adapter)
    await enforcer.load_policy()

    # Get current policy count
    current_policies = enforcer.get_policy()
    print(f"\n📊 Current policies count: {len(current_policies)}")

    total_added = 0
    total_skipped = 0

    # Apply templates for each role
    for role, template_id in ROLE_TEMPLATE_MAPPING.items():
        print(f"\n{'='*50}")
        print(f"📋 Applying template '{template_id}' to role '{role}'")
        print(f"{'='*50}")
        
        try:
            policies = apply_template(template_id, role)
            print(f"   Template contains {len(policies)} policies")
            
            added = 0
            skipped = 0
            
            for policy in policies:
                rule = (policy["subject"], policy["object"], policy["action"])
                
                if enforcer.has_policy(*rule):
                    skipped += 1
                else:
                    success = await enforcer.add_policy(*rule)
                    if success:
                        print(f"   ✅ Added: {rule[0]} | {rule[1]} | {rule[2]}")
                        added += 1
                    else:
                        print(f"   ❌ Failed: {rule[0]} | {rule[1]} | {rule[2]}")
            
            print(f"\n   📈 Added: {added}, Skipped: {skipped}")
            total_added += added
            total_skipped += skipped
            
        except KeyError:
            print(f"   ⚠️ Template '{template_id}' not found!")

    # Save all policies
    if total_added > 0:
        print(f"\n💾 Saving {total_added} new policies to database...")
        await enforcer.save_policy()
        print("✅ Policies saved successfully!")
    else:
        print("\n✨ No new policies to add!")

    # Show final count
    final_policies = enforcer.get_policy()
    print(f"\n{'='*60}")
    print(f"📊 SUMMARY")
    print(f"{'='*60}")
    print(f"   Before: {len(current_policies)}")
    print(f"   Added: {total_added}")
    print(f"   Skipped: {total_skipped}")
    print(f"   After: {len(final_policies)}")
    
    # List all roles with policy counts
    print(f"\n📋 Policies per role:")
    for role in ROLE_TEMPLATE_MAPPING.keys():
        role_policies = [p for p in final_policies if p[0] == role]
        print(f"   {role}: {len(role_policies)} policies")

    # Cleanup
    await engine.dispose()
    print(f"\n{'='*60}")
    print("✅ CASBIN RULES RESTORED SUCCESSFULLY!")
    print(f"{'='*60}")


if __name__ == "__main__":
    asyncio.run(restore_casbin_rules())
