#!/usr/bin/env python3
"""Cổng hợp đồng menu đồng bộ quyền — MỘT chỗ cho các luật đọc tệp hợp đồng (lượt L1b, kế hoạch bản 3 §2.4).

Thuần thư viện chuẩn; chạy ``python3 -I`` trên MÁY CHỦ (không cần ảnh, không cần ứng dụng). Người dùng:
  * G2 / G3 (``scripts/deploy.sh``): ``doc-giao-dien <tệp>`` — số giao diện ĐÒI (``required_nav_contract``);
  * G4 (``scripts/rollback-up.sh``): ``g4 …`` — ảnh giao diện SAU lùi có chạy được với ảnh backend SAU lùi không;
  * G1 (ca B30, ``Backend_FastAPI/tests/unit/test_menu_dong_bo_quyen_catalog.py``): đọc ``MENU_API_MARKERS`` bằng ``ast``.

``MENU_API_MARKERS``: danh sách TỆP GỌI API MENU (đường tương đối gốc ``frontend/`` — đúng dạng đường trong bản kê nguồn
``/app/.qlts-source-manifest.json`` của ảnh giao diện). CHỈ THÊM, KHÔNG XOÁ: ảnh cũ mang đường cũ; xoá một dấu là để G4 nhận
nhầm một ảnh gọi API menu thành "ảnh trước L1b".

Luật G4 (owner R147: Q-L2-11 ĐỒNG Ý; Q-L1b-7 = CẤM lùi lẻ ⇒ không có nhánh "ảnh đang chạy"):
  * ``nav-contract.json`` CÓ trong ảnh giao diện: hỏng ⇒ ĐỎ; số 0 ⇒ ĐẠT; số N > 0 ⇒ backend có
    ``navigation_contract.py`` với hằng ≥ N ⇒ ĐẠT, ngược lại ĐỎ;
  * VẮNG: đọc bản kê nguồn trong ảnh. Đọc được ⇒ có ``nav-contract.json`` hoặc một đường trong ``MENU_API_MARKERS`` ⇒ ĐỎ
    (ảnh hỏng); không có cả hai ⇒ ĐẠT "ảnh trước L1b". Không đọc được (vắng / không JSON / sai dạng / schema lạ) ⇒ ĐỎ, trừ
    khi người gọi truyền cờ cho phép (``rollback-up.sh`` chỉ truyền khi ``QLTS_ROLLBACK_FRONTEND_KHONG_HOP_DONG_ENABLED=true``
    đến từ MÔI TRƯỜNG LỆNH) ⇒ ĐẠT kèm ghi chú.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from typing import List, Optional, Sequence, Tuple

#: Tệp gọi API menu ``GET /api/me/navigation`` (đường tương đối gốc ``frontend/``). CHỈ THÊM, KHÔNG XOÁ.
MENU_API_MARKERS: Tuple[str, ...] = ("src/lib/api/navigation.ts",)

#: Tệp hợp đồng phía giao diện, đường tương đối gốc ``frontend/`` (cũng là đường trong bản kê nguồn).
FRONTEND_CONTRACT_FILE = "nav-contract.json"
FRONTEND_CONTRACT_KEY = "required_nav_contract"
BACKEND_CONTRACT_NAME = "NAV_CONTRACT_VERSION"

#: Cờ CHO PHÉP của G4 — chỉ có nghĩa khi bản kê nguồn KHÔNG đọc được; tên in ra / ghi nhật ký khi dùng.
ALLOW_UNREADABLE_MANIFEST_FLAG = "QLTS_ROLLBACK_FRONTEND_KHONG_HOP_DONG_ENABLED"

#: Một dòng ``tep`` của bản kê nguồn (``frontend/scripts/source-manifest.sh``): ``<sha256 64 hex>  <đường>``.
_MANIFEST_LINE = re.compile(r"^[0-9a-f]{64}  (.+)$")
#: ``van_tay`` của bản kê nguồn: sha256 hex thường (đúng đầu ra ``sha256sum``).
_MANIFEST_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_MANIFEST_SCHEMA = 2


class GateError(ValueError):
    """Một tệp hợp đồng / bản kê không đọc được theo đúng luật."""


def read_frontend_contract(text: str) -> int:
    """``{"required_nav_contract": <int ≥ 0>}`` — đúng một khoá, số nguyên thật (không ``true``, không chuỗi)."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise GateError("nav-contract.json không phải JSON") from exc
    if not isinstance(data, dict) or set(data) != {FRONTEND_CONTRACT_KEY}:
        raise GateError("nav-contract.json phải có ĐÚNG MỘT khoá %s" % FRONTEND_CONTRACT_KEY)
    value = data[FRONTEND_CONTRACT_KEY]
    if type(value) is not int or value < 0:
        raise GateError("%s phải là số nguyên ≥ 0" % FRONTEND_CONTRACT_KEY)
    return value


def read_backend_contract(source: str) -> int:
    """``navigation_contract.py``: ĐÚNG MỘT phép gán cấp mô-đun ``NAV_CONTRACT_VERSION = <int>``, không ``import`` (đọc bằng
    ``ast`` — không chạy mã của ảnh)."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise GateError("navigation_contract.py không phân tích được") from exc
    if any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(tree)):
        raise GateError("navigation_contract.py không được import")
    found = [
        n
        for n in tree.body
        if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign))
        and any(isinstance(t, ast.Name) and t.id == BACKEND_CONTRACT_NAME for t in _targets(n))
    ]
    if len(found) != 1 or not isinstance(found[0], ast.Assign) or len(found[0].targets) != 1:
        raise GateError("navigation_contract.py phải có ĐÚNG MỘT phép gán %s" % BACKEND_CONTRACT_NAME)
    value = found[0].value
    if not isinstance(value, ast.Constant) or type(value.value) is not int or value.value < 0:
        raise GateError("%s phải là số nguyên ≥ 0" % BACKEND_CONTRACT_NAME)
    return value.value


def _targets(node: ast.stmt) -> List[ast.expr]:
    if isinstance(node, ast.Assign):
        return list(node.targets)
    return [node.target]


def read_source_manifest_paths(text: str) -> List[str]:
    """Đường tệp trong bản kê nguồn ``/app/.qlts-source-manifest.json`` (schema 2). Sai dạng ⇒ ``GateError``."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise GateError("bản kê nguồn không phải JSON") from exc
    if not isinstance(data, dict) or data.get("schema") != _MANIFEST_SCHEMA:
        raise GateError("bản kê nguồn: schema lạ")
    lines = data.get("tep")
    if not isinstance(lines, list) or not lines:
        raise GateError("bản kê nguồn: thiếu danh sách tep")
    if type(data.get("so_tep")) is not int or data["so_tep"] != len(lines):
        raise GateError("bản kê nguồn: so_tep không khớp danh sách tep")
    paths = []
    for line in lines:
        m = _MANIFEST_LINE.match(line) if isinstance(line, str) else None
        if m is None:
            raise GateError("bản kê nguồn: dòng tep sai dạng")
        paths.append(m.group(1))
    # Codex L1b lượt 1 (K3): số dòng + dạng đường CHƯA chứng minh bản kê là bản ảnh tự sinh — một danh sách bị sửa (bỏ
    # dòng ``src/lib/api/navigation.ts``, thêm dòng bù) vẫn đủ số dòng. ``van_tay`` = sha256 của ĐÚNG các dòng ``tep``,
    # mỗi dòng kết thúc ``\n`` (``frontend/scripts/source-manifest.sh``: ``sha256sum < $TMP``). Lệch ⇒ không đọc được.
    van_tay = data.get("van_tay")
    if not isinstance(van_tay, str) or not _MANIFEST_FINGERPRINT.fullmatch(van_tay):
        raise GateError("bản kê nguồn: van_tay sai dạng")
    if hashlib.sha256("".join(line + "\n" for line in lines).encode("utf-8", "surrogatepass")).hexdigest() != van_tay:
        raise GateError("bản kê nguồn: van_tay không khớp danh sách tep")
    return paths


def g4(
    frontend_contract: Optional[str],
    source_manifest: Optional[str],
    backend_contract: Optional[str],
    allow_unreadable_manifest: bool = False,
) -> Tuple[bool, str, List[str]]:
    """Luật G4 trên NỘI DUNG tệp đã đọc từ hai ảnh (``None`` = tệp vắng trong ảnh). Trả ``(đạt, lý do, ghi chú)``.

    Ghi chú: ``ANH_TRUOC_L1B`` (ảnh giao diện trước L1b — đạt bằng bản kê nguồn) · ``CO_CHO_PHEP`` (bản kê không đọc
    được, đạt nhờ cờ cho phép)."""
    if frontend_contract is not None:
        try:
            required = read_frontend_contract(frontend_contract)
        except GateError as exc:
            return False, "giao diện: %s" % exc, []
        if required == 0:
            return True, "giao diện chưa đòi hợp đồng menu (0)", []
        if backend_contract is None:
            return False, "giao diện đòi hợp đồng %d nhưng backend không có navigation_contract.py" % required, []
        try:
            version = read_backend_contract(backend_contract)
        except GateError as exc:
            return False, "backend: %s" % exc, []
        if version < required:
            return False, "giao diện đòi hợp đồng %d nhưng backend chỉ đáp ứng %d" % (required, version), []
        return True, "giao diện đòi %d, backend đáp ứng %d" % (required, version), []
    try:
        if source_manifest is None:
            raise GateError("ảnh giao diện không có bản kê nguồn")
        paths = read_source_manifest_paths(source_manifest)
    except GateError as exc:
        if allow_unreadable_manifest:
            return True, "ảnh giao diện không có nav-contract.json, %s — CHO PHÉP bằng cờ %s" % (
                exc,
                ALLOW_UNREADABLE_MANIFEST_FLAG,
            ), ["CO_CHO_PHEP"]
        return False, "ảnh giao diện không có nav-contract.json và %s" % exc, []
    if FRONTEND_CONTRACT_FILE in paths:
        return False, "nguồn của ảnh giao diện CÓ nav-contract.json mà ảnh thiếu tệp (mất dòng COPY)", []
    callers = sorted(set(paths) & set(MENU_API_MARKERS))
    if callers:
        return False, "ảnh giao diện gọi API menu (%s) mà không mang hợp đồng" % ", ".join(callers), []
    return True, "ảnh giao diện trước L1b (bản kê nguồn: không nav-contract.json, không tệp gọi API menu)", [
        "ANH_TRUOC_L1B"
    ]


def _read_optional(path: Optional[str]) -> Optional[str]:
    if path is None:
        return None
    # Byte không phải UTF-8 ⇒ ký tự thay thế ⇒ JSON / AST hỏng ⇒ luật "không đọc được" (không ném ngoại lệ thô).
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def main(argv: Optional[Sequence[str]] = None) -> int:
    # Lý do G4 có tiếng Việt: locale lạ (C / cp1252) không được làm cổng đổ vì UnicodeEncodeError khi IN.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="nav_contract_gate")
    sub = parser.add_subparsers(dest="lenh", required=True)
    p_fe = sub.add_parser("doc-giao-dien", help="in số required_nav_contract của tệp")
    p_fe.add_argument("tep")
    p_g4 = sub.add_parser("g4", help="luật G4 trên tệp đã đọc từ ảnh")
    for name in ("frontend-contract", "manifest", "backend-contract"):
        group = p_g4.add_mutually_exclusive_group(required=True)
        group.add_argument("--" + name, dest=name.replace("-", "_"))
        group.add_argument("--" + name + "-absent", dest=name.replace("-", "_") + "_absent", action="store_true")
    p_g4.add_argument("--cho-phep-ban-ke-khong-doc-duoc", dest="allow", action="store_true")
    args = parser.parse_args(argv)

    if args.lenh == "doc-giao-dien":
        try:
            print(read_frontend_contract(_read_optional(args.tep)))
        except (OSError, UnicodeDecodeError, GateError) as exc:
            print("LOI=%s" % type(exc).__name__, file=sys.stderr)
            return 1
        return 0

    ok, reason, notes = g4(
        None if args.frontend_contract_absent else _read_optional(args.frontend_contract),
        None if args.manifest_absent else _read_optional(args.manifest),
        None if args.backend_contract_absent else _read_optional(args.backend_contract),
        allow_unreadable_manifest=args.allow,
    )
    print("G4=%s" % ("DAT" if ok else "DO"))
    print("G4_LY_DO=%s" % reason)
    for note in notes:
        print("G4_GHI_CHU=%s" % note)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
