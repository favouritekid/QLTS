"""Tìm một ``bash`` THỰC SỰ chạy được — MỘT nguồn cho các tệp test gọi script shell của kho.

Trước đây hàm này nằm trong ``tests/unit/test_nginx_template_packaging.py``; ``_chay_deploy`` của
``tests/unit/test_deploy_startup_gates.py`` thì gọi ``"bash"`` trần (Codex rà mã L1b lượt 2, K5). Nay cả hai
dùng chung hàm dưới đây.
"""
from __future__ import annotations

import os
import shutil
import subprocess


def tim_bash() -> str | None:
    """Đường dẫn tới một `bash` THỰC SỰ chạy được.

    ⚠️ Trên Windows, `shutil.which("bash")` thường trả về bash của **WSL**, và
    gọi nó bằng đường dẫn kiểu Windows cho `execvpe(/bin/bash) failed: No such
    file or directory`. Đã vấp hai lần. Nên ưu tiên Git Bash, và luôn kiểm
    bằng cách CHẠY THẬT chứ không tin `which`.

    Trên Windows còn CẤM hẳn bash của WSL (``uname -s`` = ``Linux``): nó chạy
    trong một máy khác, thấy PATH khác, nên docker GIẢ đặt ở đầu PATH của tiến
    trình test không che được docker thật bên trong WSL. Chỉ nhận Git Bash /
    MSYS / Cygwin. ``subprocess.run(["bash", …])`` trần trên Windows còn tệ hơn:
    CreateProcess tìm ``System32`` TRƯỚC PATH, nên ra đúng ``bash.exe`` của WSL.
    """
    ung_vien = [
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
        "/bin/bash",
        "/usr/bin/bash",
    ]
    duong = shutil.which("bash")
    if duong:
        ung_vien.append(duong)
    for uv in ung_vien:
        if not os.path.exists(uv):
            continue
        try:
            r = subprocess.run(
                [uv, "-c", "echo ok; uname -s 2>/dev/null || true"],
                capture_output=True,
                text=True,
                timeout=20,
            )
        except Exception:
            continue
        if r.returncode != 0 or "ok" not in r.stdout:
            continue
        if os.name == "nt" and not r.stdout.split()[-1].upper().startswith(("MINGW", "MSYS", "CYGWIN")):
            continue  # bash của WSL (hoặc thứ lạ) trên Windows — không nhận
        return uv
    return None
