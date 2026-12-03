# -*- coding: utf-8 -*-
"""LV5 (R128 Q5, owner 03-12-2026) — dòng quyền mà migration ghi vào ``casbin_rule`` phải CÓ trong mẫu ``policy_templates.py``.

Vì sao
======

Production chỉ nhận quyền qua ``alembic upgrade head``; CSDL thử (CI, máy dev) dựng bảng bằng ``create_all()`` rồi seed
THEO MẪU. Một migration thêm quyền mà quên mẫu ⇒ production có, môi trường thử không có: test đo sai thứ sẽ chạy thật,
menu / bộ đánh giá quyền đọc mẫu báo sai, và đường "đồng bộ từ mẫu" xoá quyền ấy trên máy thật. Đo 03-12: đúng 14 dòng
ALLOW như thế (Quản lý 12, Cán bộ 2) — gói R128 Q5 đã đưa vào mẫu. Bộ này khoá để lệch không quay lại.

Chiều ngược lại (mẫu có ⇒ phải có migration) đã có khoá riêng cho quyền quyết định tiền:
``tests/unit/test_finance_decision_policies_have_migration.py``.

Cách đọc
========

Đọc TĨNH bằng AST mọi tệp ``alembic/versions/*.py`` "chạm Casbin" (``casbin_rule``, ``add_polic…``, ``remove_polic…``,
``enforcer``, ``CasbinRule``). Một dòng quyền = bộ HẰNG CHUỖI ``(vai, đối tượng, hành động[, hiệu lực])`` — trong tuple /
list (cho phép ``"p"`` đứng đầu), dict (``subject/object/action/eft`` hoặc ``v0..v3``), keyword ``v0=..`` của lời gọi,
hoặc literal SQL ``'p', 'role:…', '/…', '…'[, 'allow|deny']``. Tên hằng cấp module (``_OBJ = "/api/…"``) được thay giá trị.

Mỗi dòng đọc được (allow LẪN deny) phải: thuộc một vai hệ thống; nằm trong mẫu của vai ấy (Admin allow: được wildcard
``/*`` ``.*`` của mẫu Admin phủ); hoặc nằm trong sổ ``LICH_SU_DA_GO`` — dòng migration CŨ ghi rồi migration SAU gỡ / đổi
tên, đã đo KHÔNG còn trên production 03-12.

Giới hạn — và vì sao ca FAIL-CLOSED chứ không bỏ qua
===================================================

Bộ đọc KHÔNG hiểu: SQL ghép bằng f-string / ``.format`` / ``%`` / ``+``; vòng lặp tích chéo danh sách vai × danh sách
đối tượng; hàm trợ giúp nhận vai làm đối số (``_upsert("role:officer", "allow")``); vai / đối tượng / hiệu lực là biến
không phải hằng module; SQL có ``'role:`` không đúng khuôn một dòng ``'p'`` (``DELETE … WHERE v0 IN (…)``, dòng ``g``);
tệp chạm Casbin mà không đọc ra dòng nào. Bộ đọc cũng KHÔNG biết thứ tự / chiều (INSERT hay DELETE) — vì thế mới cần
``LICH_SU_DA_GO``.

Gặp bất kỳ dạng nào ở trên, tệp phải nằm trong ``DA_DOI_CHIEU_BANG_SO_DO`` với sha256 nội dung KHỚP; không thì ĐỎ.
Sổ ấy chỉ gồm migration đã có tới ``20c5a70b`` (= production 03-12): hiệu lực RÒNG của chúng đã đối chiếu bằng số đo
production (phiếu đọc quyền 03-12, R128 §1.3) — production ⊇ mẫu cho 5 vai, phần dư 14 dòng đã vào mẫu. Sửa một tệp
trong sổ ⇒ sha lệch ⇒ ĐỎ (phải đối chiếu lại). Migration MỚI viết theo dạng đọc được (tuple hằng + bind param) thì không
cần vào sổ; dạng không đọc được thì người viết PHẢI thêm tên + sha + lý do vào sổ — tức là CÓ người đọc tay, không lặng lẽ.

Phép đọc dừng ở MÃ: nó không chạy migration, không biết ``downgrade``/``upgrade`` nào chạy, không thay được phép đo
production. Đối chiếu production lần sau (khi có phiếu đọc mới) vẫn là việc tay.
"""
from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path

import pytest

from app.casbin_config.policy_templates import SYSTEM_ROLES, apply_template

pytestmark = pytest.mark.unit

_VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"

#: Dấu hiệu một migration "chạm Casbin" (so trên chữ thường).
_DAU_HIEU_CASBIN = re.compile(r"casbin_rule|add_polic|remove_polic|enforcer|casbinrule")

#: Một dòng quyền trong literal SQL: ``'p', 'role:…', '<đối tượng>', '<hành động>'[, 'allow'|'deny']``.
_DONG_SQL = re.compile(
    r"'p'\s*,\s*'(role:[^']+)'\s*,\s*'([^']+)'\s*,\s*'([^']+)'(?:\s*,\s*'(allow|deny)')?"
)

_HIEU_LUC = ("allow", "deny")

Dong = tuple  # (vai, đối tượng, hành động, hiệu lực)


# ---------------------------------------------------------------------------
# Bộ đọc
# ---------------------------------------------------------------------------


def _hang_chuoi_module(cay: ast.Module) -> dict:
    """Hằng chuỗi gán ở cấp module (``_OBJ = "/api/…"``, ``X: str = "…"``)."""
    hang = {}
    for nut in cay.body:
        ten = gia_tri = None
        if isinstance(nut, ast.Assign) and len(nut.targets) == 1 and isinstance(nut.targets[0], ast.Name):
            ten, gia_tri = nut.targets[0].id, nut.value
        elif isinstance(nut, ast.AnnAssign) and isinstance(nut.target, ast.Name):
            ten, gia_tri = nut.target.id, nut.value
        if ten and isinstance(gia_tri, ast.Constant) and isinstance(gia_tri.value, str):
            hang[ten] = gia_tri.value
    return hang


def _chuoi(nut, hang: dict):
    """Giá trị chuỗi của một nút nếu là hằng (trực tiếp hoặc tên hằng module); không thì ``None``."""
    if isinstance(nut, ast.Constant) and isinstance(nut.value, str):
        return nut.value
    if isinstance(nut, ast.Name) and nut.id in hang:
        return hang[nut.id]
    return None


def _la_vai(s) -> bool:
    return isinstance(s, str) and s.startswith("role:")


def _dong_tu_bo(gia_tri: list, ly_do: list):
    """Một bộ giá trị (đã thay hằng) ⇒ dòng quyền, hoặc ghi lý do không đọc được. ``None`` nếu không phải dòng quyền."""
    if gia_tri and gia_tri[0] in ("p",):
        gia_tri = gia_tri[1:]
    elif gia_tri and gia_tri[0] in ("g", "g2"):
        return None  # dòng kế thừa có ptype tường minh
    if not gia_tri:
        return None
    vi_tri_vai = [i for i, v in enumerate(gia_tri) if _la_vai(v)]
    if not vi_tri_vai:
        # Không có vai hằng. Nhưng bộ (biến, "/đối tượng", "HÀNH ĐỘNG") vẫn là một dòng quyền với vai KHÔNG đọc được.
        if len(gia_tri) >= 3 and gia_tri[0] is None and isinstance(gia_tri[1], str) and gia_tri[1].startswith("/"):
            ly_do.append(f"bộ dòng quyền có vai không phải hằng: (?, {gia_tri[1]!r}, …)")
        return None
    if all(_la_vai(v) for v in gia_tri):
        # Cặp kế thừa KHÔNG có ``"g"`` đứng đầu không phân biệt được với một danh sách vai để lặp tích chéo
        # (``for role in ("role:a", "role:b")``) ⇒ báo, không đoán.
        ly_do.append(f"danh sách vai trần (tích chéo vai × đối tượng, hoặc cặp kế thừa thiếu 'g'): {gia_tri!r}")
        return None
    if vi_tri_vai != [0] or len(gia_tri) < 3:
        ly_do.append(f"vai ở vị trí lạ / bộ thiếu trường: {gia_tri!r}")
        return None
    vai, doi_tuong, hanh_dong = gia_tri[0], gia_tri[1], gia_tri[2]
    if not (isinstance(doi_tuong, str) and doi_tuong.startswith("/") and isinstance(hanh_dong, str) and hanh_dong):
        ly_do.append(f"dòng của {vai} có đối tượng / hành động không phải hằng: {gia_tri!r}")
        return None
    hieu_luc = "allow"
    if len(gia_tri) >= 4:
        if gia_tri[3] is None:
            ly_do.append(f"dòng {vai} {doi_tuong} {hanh_dong} có hiệu lực không phải hằng")
            return None
        if gia_tri[3] in _HIEU_LUC:
            hieu_luc = gia_tri[3]
        # Trường thứ tư khác allow/deny (vd tên mẫu ``"officer"``) ⇒ hiệu lực mặc định ``allow`` của ``apply_template``.
    return (vai, doi_tuong, hanh_dong, hieu_luc)


_KHOA_DICT = (
    ("subject", "object", "action", "eft"),
    ("v0", "v1", "v2", "v3"),
    ("sub", "obj", "act", "eft"),
    ("role", "obj", "action", "eft"),
    ("role", "object", "action", "eft"),
)


def _dong_tu_anh_xa(anh_xa: dict, co_khoa_khong_doc: set, ly_do: list, noi: str):
    """Dict / keyword (khoá → giá trị đã thay hằng) ⇒ dòng quyền, hoặc lý do không đọc được.

    Khoá vai mang BIẾN (không phải hằng) là dạng bind-param chuẩn ``{"v0": v0, …}`` lặp trên một tuple hằng đã đọc ở chỗ
    khác trong tệp ⇒ không báo. Nguồn vai không phải hằng (danh sách vai, hàm nhận vai, f-string) được báo ở chính chỗ nó.
    """
    for k_vai, k_dt, k_hd, k_hl in _KHOA_DICT:
        if k_vai not in anh_xa and k_vai not in co_khoa_khong_doc:
            continue
        vai = anh_xa.get(k_vai)
        if vai is None or not _la_vai(vai):
            return None
        bo = [vai, anh_xa.get(k_dt), anh_xa.get(k_hd)]
        if k_hl in anh_xa or k_hl in co_khoa_khong_doc:
            bo.append(anh_xa.get(k_hl))
        return _dong_tu_bo(bo, ly_do)
    return None


def doc_quyen_migration(nguon: str):
    """Đọc mã nguồn MỘT migration ⇒ ``(tập dòng quyền, danh sách lý do KHÔNG đọc trọn)``.

    Danh sách lý do rỗng nghĩa là bộ đọc không thấy dạng nào nó không hiểu — KHÔNG nghĩa là chắc chắn đọc đủ (xem giới hạn
    ở đầu tệp). Tệp chạm Casbin mà không đọc ra dòng nào cũng là một lý do.
    """
    cay = ast.parse(nguon)
    hang = _hang_chuoi_module(cay)
    dong: set = set()
    ly_do: list = []

    for nut in ast.walk(cay):
        if isinstance(nut, (ast.Tuple, ast.List)):
            kq = _dong_tu_bo([_chuoi(e, hang) for e in nut.elts], ly_do)
            if kq:
                dong.add(kq)
        elif isinstance(nut, ast.Dict):
            anh_xa, khong_doc = {}, set()
            for k, v in zip(nut.keys, nut.values):
                kk = _chuoi(k, hang) if k is not None else None
                if kk is None:
                    continue
                gv = _chuoi(v, hang)
                if gv is None:
                    khong_doc.add(kk)
                else:
                    anh_xa[kk] = gv
            kq = _dong_tu_anh_xa(anh_xa, khong_doc, ly_do, "dict")
            if kq:
                dong.add(kq)
        elif isinstance(nut, ast.Call):
            anh_xa, khong_doc = {}, set()
            for kw in nut.keywords:
                if kw.arg is None:
                    continue
                gv = _chuoi(kw.value, hang)
                if gv is None:
                    khong_doc.add(kw.arg)
                else:
                    anh_xa[kw.arg] = gv
            kq = _dong_tu_anh_xa(anh_xa, khong_doc, ly_do, "keyword")
            if kq:
                dong.add(kq)
            vai_doi_so = [_chuoi(a, hang) for a in nut.args if _la_vai(_chuoi(a, hang))]
            if vai_doi_so:
                ly_do.append(f"gọi hàm với vai làm đối số: {vai_doi_so!r}")
            # ``"… casbin_rule …".format(…)`` / ``"… 'role:{}' …".format(…)``
            if isinstance(nut.func, ast.Attribute) and nut.func.attr == "format":
                goc = _chuoi(nut.func.value, hang) or ""
                if "casbin_rule" in goc.lower() or "role:" in goc:
                    ly_do.append("chuỗi SQL ghép bằng .format()")
        elif isinstance(nut, ast.JoinedStr):
            hang_trong = "".join(p.value for p in nut.values if isinstance(p, ast.Constant) and isinstance(p.value, str))
            if "casbin_rule" in hang_trong.lower() or "role:" in hang_trong:
                ly_do.append("chuỗi SQL / vai ghép bằng f-string")
        elif isinstance(nut, ast.BinOp) and isinstance(nut.op, (ast.Mod, ast.Add)):
            for ve in (nut.left, nut.right):
                s = _chuoi(ve, hang)
                if s and ("casbin_rule" in s.lower() or "role:" in s):
                    ly_do.append("chuỗi SQL / vai ghép bằng % hoặc +")
                    break
        elif isinstance(nut, ast.Constant) and isinstance(nut.value, str):
            khop = _DONG_SQL.findall(nut.value)
            for vai, doi_tuong, hanh_dong, hieu_luc in khop:
                dong.add((vai, doi_tuong, hanh_dong, hieu_luc or "allow"))
            if nut.value.count("'role:") != len(khop):
                ly_do.append("literal SQL có 'role:… không đúng khuôn một dòng 'p' (DELETE / UPDATE / dòng g / ghép)")

    if not dong:
        ly_do.append("chạm Casbin mà không đọc ra dòng quyền nào")
    return dong, ly_do


def cham_casbin(nguon: str) -> bool:
    return bool(_DAU_HIEU_CASBIN.search(nguon.lower()))


def sha_noi_dung(du_lieu: bytes) -> str:
    """sha256 nội dung, chuẩn hoá CRLF → LF (checkout Windows không làm lệch sổ)."""
    return hashlib.sha256(du_lieu.replace(b"\r\n", b"\n")).hexdigest()


def kiem_tep(ten: str, nguon: str, sha: str, da_doi_chieu: dict) -> list:
    """Lỗi về ĐỘ ĐỌC của một tệp: đọc không trọn mà không nằm trong sổ đối chiếu (hoặc sha lệch sổ)."""
    _, ly_do = doc_quyen_migration(nguon)
    if not ly_do:
        return []
    if ten not in da_doi_chieu:
        return [
            f"{ten}: bộ đọc KHÔNG đọc trọn ({'; '.join(sorted(set(ly_do)))}) và tệp không có trong "
            "DA_DOI_CHIEU_BANG_SO_DO. Viết lại theo dạng đọc được (tuple hằng (vai, đối tượng, hành động, hiệu lực) + "
            "bind param), hoặc đọc tay rồi thêm tên + sha256 + lý do vào sổ."
        ]
    if da_doi_chieu[ten] != sha:
        return [
            f"{ten}: sha256 nội dung {sha} ≠ sổ {da_doi_chieu[ten]} — tệp trong sổ đối chiếu đã bị SỬA; "
            "đối chiếu lại hiệu lực ròng rồi cập nhật sổ."
        ]
    return []


def tap_mau() -> set:
    """Tập (vai, đối tượng, hành động, hiệu lực) của MỌI vai hệ thống, đúng như ``apply_template`` seed."""
    tap = set()
    for vai in SYSTEM_ROLES:
        for p in apply_template(vai["template_id"], vai["name"]):
            tap.add((p["subject"], p["object"], p["action"], p["eft"]))
    return tap


def kiem_dong(ten: str, dong: Dong, mau: set, lich_su: frozenset):
    """Lỗi nếu dòng migration không có trong mẫu (và không phải dòng lịch sử đã gỡ). ``None`` nếu hợp lệ."""
    vai_he_thong = {v["name"] for v in SYSTEM_ROLES}
    vai, _, _, hieu_luc = dong
    if vai not in vai_he_thong:
        return f"{ten}: {' '.join(dong)} — vai không phải vai hệ thống (không có mẫu nào để so)"
    if vai == "role:admin" and hieu_luc == "allow" and ("role:admin", "/*", ".*", "allow") in mau:
        return None  # wildcard của mẫu Admin phủ mọi allow
    if dong in mau or (ten, dong) in lich_su:
        return None
    return (
        f"{ten}: {' '.join(dong)} — migration ghi dòng này nhưng mẫu policy_templates.py KHÔNG có. Thêm CÙNG dòng vào "
        "mẫu của vai (LV5); nếu migration này GỠ dòng ấy thì ghi vào LICH_SU_DA_GO kèm số đo production."
    )


def _cac_tep_cham_casbin():
    tep = sorted(_VERSIONS.glob("*.py"))
    assert tep, f"không đọc được migration nào ở {_VERSIONS}"
    kq = []
    for f in tep:
        du_lieu = f.read_bytes()
        nguon = du_lieu.decode("utf-8")
        if cham_casbin(nguon):
            kq.append((f.name, nguon, sha_noi_dung(du_lieu)))
    return kq


# ---------------------------------------------------------------------------
# Sổ đối chiếu (chỉ migration đã có tới 20c5a70b = production đo 03-12)
# ---------------------------------------------------------------------------

#: Migration bộ đọc KHÔNG đọc trọn; hiệu lực ròng đã đối chiếu bằng số đo production 03-12 (R128 §1.3: production ⊇ mẫu cho
#: 5 vai, dư 14 dòng ALLOW — nay đã vào mẫu). Giá trị = sha256 nội dung (LF). Thêm mục mới = khai rằng ĐÃ ĐỌC TAY tệp đó.
DA_DOI_CHIEU_BANG_SO_DO: dict = {
    # 0 dòng
    "5448988f1a77_add_permanent_residential_group_and_.py": "41c583e2e026b0943fdf414d390bd6409fb01dc7e7ba540a832bc15ca5181e51",
    # 0 dòng
    "7bc9d00c973b_add_policy_versioning_to_criteria.py": "2f7648a6342c3dfab3222a0f56b2c8eafc9a79a4f0265d5c3d3c7758bdb385f4",
    # 0 dòng
    "a68ca73787ea_add_admission_config_tables.py": "daefa7ea3f03d755513251628d863d7e1cf2f58383c83f7da058ee8422df4263",
    # f-string
    "admwfcasbin20260723_officer_manager_admission_workflow_allow.py": "773290ad4c591538cde624c7ab92e1379943c2b077ffbe7aadcff3e35813cbcc",
    # SQL lệch khuôn
    "apptacctdeny20260713_accountant_appointments_deny.py": "9c94ef080ef9a8a99c4599744e446057cc7867b4f5e16e5803753bad93f0614d",
    # SQL lệch khuôn
    "apptcasbin20260713_officer_appointments_policy.py": "060e5c6e56c6b0d4520f9a216536a7639a46669a6ab9fd7441695e39015a6b17",
    # 0 dòng
    "b907ee4279d3_add_criteria_rule_engine_fields.py": "8226db1dd45d740f1354c0cfb9c5b433096ec1e36d2dbec239943cde0d0ca0e9",
    # f-string
    "bb2j3k4l5m6n_pr7_officer_fee_calculate_policy.py": "a16c2d0b7a4b58ccd6e9b431db342d2c1bb6aacec964ea0597703b2b2e18a923",
    # 0 dòng
    "bd234d6fb095_add_criteria_check_constraints.py": "dd079de8bde135ab43b0b2a8f75163fb9663dc4b80e7f30b8220bd28a28fef37",
    # f-string
    "bvg20260624001_casbin_payment_import_grants.py": "8241acb7bacf175ec04ca7489e0ee438d051674c7ba2ca5c0c4dd765cac669df",
    # f-string
    "bvh20260624001_casbin_payment_import_commit_grants.py": "bae4e8d5f0fbbc5f21b0f6d2007970d22c59a39a7bde19927d5acaed3bddd63e",
    # f-string
    "bvj20260625001_casbin_payment_import_void_grant.py": "700556f4eba7b7fecb53b1209193a08b91048588510264e7462cc05c3acadd33",
    # f-string
    "bvk20260626001_casbin_payment_import_read_grants.py": "49bbaa3320b156a1ab56d9efb89bbda14d185a10613918c1c107aa75a6f24383",
    # f-string
    "cc3k4l5m6n7o_pr7_installment_plans_read_policy.py": "61043f75bacdf7dc39268133dbf2a7c6e8403a5d56c14e18d5ca141a042bcdc6",
    # f-string, SQL lệch khuôn, 0 dòng
    "consultacctdeny20260716_accountant_consultation_write_deny.py": "320b5eaca0cb53d5875cbb2254578cdf41bfa37eefcf46c33ed142dd26cb4d90",
    # f-string
    "dbte20260803002_casbin_debt_report_export_grant.py": "1e1841c17862aa5e252cba48aa0873b08a9d3ae4e0f3b5d1bcc637c7a947d567",
    # f-string
    "dd5m6n7o8p9q_minor_correction_policy.py": "f6347e397a4355c247d7b194a458b7be27b96cbe5aba21b29a53bac604d9f225",
    # f-string, SQL lệch khuôn, hàm nhận vai, 0 dòng
    "distpanelcasbin20260719_officer_distribution_panel_policy.py": "b55a75c1e8a974a8b8bca06f46d316df0689908463b3674a8c6e25f4523992eb",
    # f-string, hàm nhận vai, vai lệch vị trí, 0 dòng
    "enrolllettercasbin20260718_enrollment_letter_casbin.py": "094d347ca292a5f987ce368a6213289e7245a4485305c50a8d062d5024cc3a61",
    # SQL lệch khuôn
    "g2h3i4j5k6l7_add_notification_casbin_policies.py": "0319f79628c93b180934df893e51458ef9a1f48d6e4d7455f7a3e03817455a96",
    # format, ghép %/+, đối tượng biến, 0 dòng
    "gd1b20261117_bulk_verify_documents.py": "f2c68e36c905251e1b0660fbbe165bb5ba6c6fc5b3bb6e075b9edac7cdf872ed",
    # format, ghép %/+, đối tượng biến, 0 dòng
    "gd2a20261118_quota_table.py": "28af009f74903265b0f8c4f07e50cb78273dfbb29ee5bfb8cc4ef338f6083f15",
    # f-string, format, ghép %/+, đối tượng biến, 0 dòng
    "gd2cs20261122_review_selection.py": "679146307d1ccdccaeefbe930609d70fcb1e230007dd935654d1178f43fcbe3d",
    # format, ghép %/+, đối tượng biến, 0 dòng
    "hdts20261103b_council_document_casbin.py": "ed6811f771dc20ad677b9ded975b7565332c8cf6693eeee9eb8610b8582c23c3",
    # format, ghép %/+, đối tượng biến, 0 dòng
    "hdts20261105_council_document_flags_casbin.py": "b57c9d45e41da82478fb4b637a12257afbfb209cdb97e6346bc0cdd18d37c38c",
    # format, ghép %/+, đối tượng biến, 0 dòng
    "hdts20261113_council_document_casbin_vong_gd.py": "36a60ec96b65e4d2f319192a1bc97a6dba9c6b25c89bf264fdd7b96399508b21",
    # SQL lệch khuôn
    "i4j5k6l7m8n9_add_default_casbin_policies.py": "99a85456f03e8793a8958631813f1f34c9a7a549cf27849df45f021d625b8d70",
    # f-string, SQL lệch khuôn, 0 dòng
    "majchg1c_casbin_20260723.py": "139ce51823a27c57eb0ce52bf511590e95edbc57ef30f5f46af1b7fedf881fd3",
    # f-string
    "mkchk20260811_finance_maker_checker_integrity.py": "8d7ecfa342587676f7f1982043b904e964b4c02a0eae6d5f8b12807aee316bc1",
    # SQL lệch khuôn
    "o1p2q3r4s5t6_add_officer_program_offerings_policy.py": "39d072c21c791493720fa53ebc4e0d27f124a0025ed39ade85fdf454512745ca",
    # SQL lệch khuôn
    "p2q3r4s5t6u7_add_officer_leads_policies.py": "6980c8b0e5e7aef5d46063024420798aaeaaf15f5fc0b56b8a22a3b5b49370ed",
    # f-string, SQL lệch khuôn, danh sách vai
    "p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py": "fcfd91d1c09d9c649bac119be959710ba191bac273ae4f76c948897449def7d5",
    # SQL lệch khuôn
    "p4a1b2c3d4e5_sync_policies_with_matrix.py": "c1bb42df4155a9560024e6b6803cfbb6d46c9f9652be0b0a1a53b6c20a104d2d",
    # SQL lệch khuôn
    "p5a1b2c3d4e5_remove_manager_enroll.py": "08e81b7891b4bb81f468528dedba85cb331c93dd710504a325463b02463f0b52",
    # SQL lệch khuôn, 0 dòng
    "p6a1b2c3d4e5_add_template_tracking_columns.py": "0bb3a9f4011f6fa78745d5c1206c2822f4a4c6a9783d7a016055e181e2f1d66d",
    # SQL lệch khuôn
    "p8a1b2c3d4e5_add_admission_state_machine_policies.py": "cd23c2f28a1541e0427ce6447102505f4cb3fded31553879df9cafdf1338cd60",
    # SQL lệch khuôn
    "phase3_02_fix_casbin_admin_diamond_and_dead_waitlist_reject.py": "892fff9e8de558f1cb3f0faeb5b01a331b34a756a262f74eb58b2b9eee317d7d",
    # SQL lệch khuôn, đối tượng biến, 0 dòng
    "phase3_04_seed_wave4_accountant_denies_plus_t11.py": "e333512f3a631816e4807d9e84f66586fa54edb9b7feb9e8198c7415ffb97e15",
    # f-string, SQL lệch khuôn
    "q5a1b2c3d4e5_sync_policies_add_send_confirmation.py": "484900791027280a1b068305d18369cf9c48871c1f55966407496731a68c2dde",
    # SQL lệch khuôn, 0 dòng
    "qa20260522_tighten_lead_denies.py": "42c925b3bd0c6cdb167f3e48bda0726aa3bf9aa4dedf604a2b864d47964f4747",
    # SQL lệch khuôn, đối tượng biến, 0 dòng
    "qae2e01_cleanup_dead_refunds_and_fix_leads_export_casbin.py": "44ee4b8ba0bca7fbf4dee78de10b977bae1ffa4dc7166b3498b19e97f1fcd747",
    # 0 dòng
    "qae2e02_hotfix_null_eft_casbin_rules.py": "f7df2d6a1e018d60a4e5cfb41e21848759123a61c33b408b5c2a147217c0b812",
    # danh sách vai, 0 dòng
    "r2s3t4u5v6w7_add_officer_dashboard_policies.py": "fce236d8c01a08f6c65d4997baf3cd28fc199bee1fe83843c2d2aa2b5e98fbc5",
    # f-string, SQL lệch khuôn, danh sách vai
    "rbac20260131001_add_diamond_inheritance_accountant.py": "03ea7e0d88fbd236ba5b05a2b3ac7349bfa9753fe2397aa514b995cb49ef927f",
    # SQL lệch khuôn
    "resetcasbin01_20260609_officer_reset_casbin.py": "6313e4e79056a89ce3a6bac9bf0c29fa10816171746836bc64e3dbc773c3b31e",
    # 0 dòng
    "sms20260611_create_sms_marketing_schema_phase1_create.py": "f7520db2df38c52d24c3a540e834b0e10c67f7d07ef3dd031683252bf0ebfdbf",
    # f-string
    "tcf20260626001_casbin_programs_dropdown_grant.py": "73b923d6d660421ee785518f15eff84ddc4f2366825dcf89712a63af96db1815",
    # f-string, 0 dòng
    "tcf20260627001_casbin_accountant_admin_users_picker_grant.py": "297afd5477eaad9e8a36d39c43d3a52c44fb18b36258021658b4a4d01e44f767",
    # f-string
    "tcf20260627002_casbin_smoke_picker_support_grants.py": "304542d02f1b1b01a7a88130e4439a0b3d3c71489b58b063ab7d074ee5bbfcea",
    # f-string
    "texp20260803001_casbin_tuition_export_grant.py": "1d75329c7e05ccfce644969e60c634e001162ca306e8c0f33f53059408cb2abc",
    # format, ghép %/+
    "v3circ20261011b_circular_audit_actions_and_casbin.py": "d2c88de901c46eb6c09ee467e35682edc2523ca0e85dafc7a5971a862fadffb6",
    # SQL lệch khuôn
    "x1y2z3a4b5c6_lead_creation_enhancements.py": "dd08a29184ebaeb6e34fb0b331db3633b13cb0f1a265f6f917bdb207a3f000cf",
    # danh sách vai, 0 dòng
    "zh7n8o9p0q1r2_add_my_kpi_plan_policy.py": "8872a0824634f64a9d91f9ff0681be7dbb340a61eab1354b632d360ff3391d87",
    # danh sách vai, 0 dòng
    "zi8o9p0q1r2s3_add_pipeline_board_policy.py": "914f43a52ee58ed350816f98797fb0045e0b1397cbe78fc156ec70013d47c27b",
    # SQL lệch khuôn, 0 dòng
    "zq6w7x8y9z0a1_seed_operational_baseline.py": "3529ecb922b9794b5614f944fce465d3853100cc148efa37d98fdb9049743d9a",
    # f-string
    "zz7h8i9j0k1l2_pr5_doc_permission_policies.py": "a36b1006af51d84a4bcea69e1d0cb32beeefdc5e0182fe06b1f561ea4b981d56",
}

#: (tệp, dòng) migration CŨ ghi mà mẫu KHÔNG có và production 03-12 KHÔNG còn (migration sau đã gỡ / đổi tên chuỗi đối
#: tượng ``{lead_id}`` → ``{id}`` …). Mỗi mục đã đối chiếu: vắng mặt trên phiếu đọc quyền production 03-12.
LICH_SU_DA_GO: frozenset = frozenset({
    ("accdead_casbin_20260621_drop_dead_accountant_grants.py", ('role:accountant', '/api/fees/{id}/recalculate', 'POST', 'allow')),
    ("accdead_casbin_20260621_drop_dead_accountant_grants.py", ('role:accountant', '/api/fees/{id}/waive', 'POST', 'allow')),
    ("accdead_casbin_20260621_drop_dead_accountant_grants.py", ('role:accountant', '/api/invoices/{id}/apply-penalty', 'POST', 'allow')),
    ("accdead_casbin_20260621_drop_dead_accountant_grants.py", ('role:accountant', '/api/invoices/{id}/cancel', 'PUT', 'allow')),
    ("admwfcasbin20260723_officer_manager_admission_workflow_allow.py", ('role:officer', '/api/organization-units/tree-with-aggregation', 'GET', 'allow')),
    ("g2h3i4j5k6l7_add_notification_casbin_policies.py", ('role:manager', '/api/notifications', 'GET', 'allow')),
    ("g2h3i4j5k6l7_add_notification_casbin_policies.py", ('role:manager', '/api/notifications/mark-all-as-read', 'POST', 'allow')),
    ("g2h3i4j5k6l7_add_notification_casbin_policies.py", ('role:manager', '/api/notifications/mark-as-read', 'POST', 'allow')),
    ("g2h3i4j5k6l7_add_notification_casbin_policies.py", ('role:manager', '/api/notifications/{notification_id}', 'DELETE', 'allow')),
    ("g2h3i4j5k6l7_add_notification_casbin_policies.py", ('role:user', '/api/notifications/{notification_id}', 'DELETE', 'allow')),
    ("i4j5k6l7m8n9_add_default_casbin_policies.py", ('role:manager', '/api/leads/*', '.*', 'allow')),
    ("i4j5k6l7m8n9_add_default_casbin_policies.py", ('role:manager', '/api/profile', 'GET', 'allow')),
    ("i4j5k6l7m8n9_add_default_casbin_policies.py", ('role:manager', '/api/profile', 'PUT', 'allow')),
    ("i4j5k6l7m8n9_add_default_casbin_policies.py", ('role:officer', '/api/leads/{lead_id}', 'GET', 'allow')),
    ("i4j5k6l7m8n9_add_default_casbin_policies.py", ('role:officer', '/api/leads/{lead_id}/action', 'POST', 'allow')),
    ("i4j5k6l7m8n9_add_default_casbin_policies.py", ('role:officer', '/api/leads/{lead_id}/consultations', 'POST', 'allow')),
    ("idor20260216001_add_casbin_claim_policy.py", ('role:manager', '/api/admissions/{profile_id}/claim', 'POST', 'allow')),
    ("idor20260216001_add_casbin_claim_policy.py", ('role:manager', '/api/admissions/{profile_id}/unclaim', 'POST', 'allow')),
    ("o1p2q3r4s5t6_add_officer_program_offerings_policy.py", ('role:manager', '/api/program-offerings', 'GET', 'allow')),
    ("p2q3r4s5t6u7_add_officer_leads_policies.py", ('role:officer', '/api/leads/{lead_id}', 'GET', 'allow')),
    ("p2q3r4s5t6u7_add_officer_leads_policies.py", ('role:officer', '/api/organization-units/tree-with-aggregation', 'GET', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/*', '.*', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/export/csv', 'GET', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/export/excel', 'GET', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/{lead_id}', 'GET', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/{lead_id}', 'PUT', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/{lead_id}/action', 'POST', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/{lead_id}/applications', 'GET', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/{lead_id}/applications', 'POST', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/{lead_id}/assign', 'POST', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/{lead_id}/consultations', 'GET', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/{lead_id}/consultations', 'POST', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/{lead_id}/consultations/{consultation_id}', 'DELETE', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:manager', '/api/leads/{lead_id}/consultations/{consultation_id}', 'PUT', 'allow')),
    ("p3a1b2c3d4e5_refine_manager_policies_add_role_inheritance.py", ('role:user', '/api/notifications/{notification_id}', 'DELETE', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:manager', '/api/admissions/{profile_id}/override', 'POST', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:officer', '/api/admissions/{profile_id}/enroll', 'POST', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:officer', '/api/leads/{lead_id}/consultations', 'GET', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:officer', '/api/leads/{lead_id}/consultations/{consultation_id}', 'DELETE', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:officer', '/api/leads/{lead_id}/consultations/{consultation_id}', 'PUT', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:officer', '/api/leads/{lead_id}/insights', 'GET', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:officer', '/api/leads/{lead_id}/timeline', 'GET', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:user', '/api/notification-preferences', 'GET', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:user', '/api/notification-preferences', 'PUT', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:user', '/api/notification-preferences/{channel}', 'PUT', 'allow')),
    ("p4a1b2c3d4e5_sync_policies_with_matrix.py", ('role:user', '/api/sessions/{session_id}', 'DELETE', 'allow')),
    ("p5a1b2c3d4e5_remove_manager_enroll.py", ('role:manager', '/api/admissions/{profile_id}/enroll', 'POST', 'allow')),
    ("p8a1b2c3d4e5_add_admission_state_machine_policies.py", ('role:manager', '/api/admissions/{profile_id}/approve', 'POST', 'allow')),
    ("p8a1b2c3d4e5_add_admission_state_machine_policies.py", ('role:manager', '/api/admissions/{profile_id}/reject', 'POST', 'allow')),
    ("p8a1b2c3d4e5_add_admission_state_machine_policies.py", ('role:officer', '/api/admissions/{profile_id}/resubmit', 'POST', 'allow')),
    ("p8a1b2c3d4e5_add_admission_state_machine_policies.py", ('role:user', '/api/admissions/{profile_id}/confirm', 'POST', 'allow')),
    ("q5a1b2c3d4e5_sync_policies_add_send_confirmation.py", ('role:manager', '/api/admissions/{profile_id}/send-confirmation', 'POST', 'allow')),
    ("q9_07_e0c_seed_priority_casbin.py", ('role:officer', '/api/v2/admissions/*/override-priority-kv', 'POST', 'allow')),
    ("q9_07_e4f_remove_officer_override_kv_policy.py", ('role:officer', '/api/v2/admissions/*/override-priority-kv', 'POST', 'allow')),
    ("rbac20260131001_add_diamond_inheritance_accountant.py", ('role:accountant', '/api/fees/{id}/recalculate', 'POST', 'allow')),
    ("rbac20260131001_add_diamond_inheritance_accountant.py", ('role:accountant', '/api/fees/{id}/waive', 'POST', 'allow')),
    ("rbac20260131001_add_diamond_inheritance_accountant.py", ('role:accountant', '/api/invoices/{id}/apply-penalty', 'POST', 'allow')),
    ("rbac20260131001_add_diamond_inheritance_accountant.py", ('role:accountant', '/api/invoices/{id}/cancel', 'PUT', 'allow')),
    ("rbac20260131001_add_diamond_inheritance_accountant.py", ('role:accountant', '/api/refunds/request', 'POST', 'allow')),
    ("rbac20260131001_add_diamond_inheritance_accountant.py", ('role:accountant', '/api/refunds/{id}/process', 'PUT', 'allow')),
})

#: 14 dòng ALLOW production có mà mẫu @20c5a70b KHÔNG có — đo 03-12 (phiếu ``ket-qua-doc-quyen-menu-20261203T082659Z``,
#: R128 §1.3). Bảng ĐỘC LẬP của test (viết thẳng, không lấy từ bộ đọc) để khoá "mẫu khớp production" kể cả khi bộ đọc hỏng.
DONG_CHI_CO_TREN_PRODUCTION_0312 = frozenset({
    ("role:manager", "/api/admissions/{id}/minor-correction", "POST", "allow"),
    ("role:manager", "/api/leads/{lead_id}/reopen", "POST", "allow"),
    ("role:manager", "/api/programs", "GET", "allow"),
    ("role:manager", "/api/reopen-requests", "GET", "allow"),
    ("role:manager", "/api/reopen-requests/{request_id}/approve", "POST", "allow"),
    ("role:manager", "/api/reopen-requests/{request_id}/reject", "POST", "allow"),
    ("role:manager", "/api/v2/admissions/*/preview-priority-kv", "POST", "allow"),
    ("role:manager", "/api/v2/admissions/*/priority-evidence/*", "DELETE", "allow"),
    ("role:manager", "/api/v2/admissions/*/priority-evidence/*/upload", "POST", "allow"),
    ("role:manager", "/api/v2/admissions/*/priority-objects/*/reject", "PATCH", "allow"),
    ("role:manager", "/api/v2/admissions/*/priority-objects/*/verify", "PATCH", "allow"),
    ("role:manager", "/api/v2/admissions/priority-objects/catalog", "GET", "allow"),
    ("role:officer", "/api/leads/{lead_id}/reopen-requests", "POST", "allow"),
    ("role:officer", "/api/reopen-requests/{request_id}", "DELETE", "allow"),
})


# ---------------------------------------------------------------------------
# Ca trên kho thật
# ---------------------------------------------------------------------------


def test_lv5_moi_migration_cham_casbin_doc_duoc_hoac_da_doi_chieu():
    """Tệp chạm Casbin mà bộ đọc không đọc trọn ⇒ PHẢI có trong sổ đối chiếu với sha khớp (fail-closed, không bỏ qua)."""
    loi = []
    for ten, nguon, sha in _cac_tep_cham_casbin():
        loi += kiem_tep(ten, nguon, sha, DA_DOI_CHIEU_BANG_SO_DO)
    assert not loi, "\n".join(loi)


def test_lv5_dong_quyen_migration_ghi_deu_co_trong_mau():
    """Mọi dòng quyền đọc được từ migration ⊆ mẫu (hoặc là dòng lịch sử đã gỡ khỏi production)."""
    mau = tap_mau()
    loi = []
    so_dong = 0
    for ten, nguon, _ in _cac_tep_cham_casbin():
        dong, _ = doc_quyen_migration(nguon)
        so_dong += len(dong)
        for d in sorted(dong):
            e = kiem_dong(ten, d, mau, LICH_SU_DA_GO)
            if e:
                loi.append(e)
    assert so_dong > 0, "bộ đọc không đọc ra dòng quyền nào từ toàn kho — ca này đang xanh RỖNG"
    assert not loi, "\n".join(loi)


def test_lv5_so_doi_chieu_khong_co_muc_mo_coi():
    """Mục sổ trỏ tới tệp không còn / dòng không còn được đọc ra ⇒ sổ đang che thứ không tồn tại — ĐỎ."""
    theo_ten = {ten: nguon for ten, nguon, _ in _cac_tep_cham_casbin()}
    loi = [f"DA_DOI_CHIEU_BANG_SO_DO: {ten} không còn là migration chạm Casbin" for ten in DA_DOI_CHIEU_BANG_SO_DO
           if ten not in theo_ten]
    # Mục sổ mà bộ đọc nay đọc TRỌN được ⇒ sổ thừa — hoặc bộ đọc vừa mất một phép báo (một dạng không đọc được bị nuốt).
    loi += [f"DA_DOI_CHIEU_BANG_SO_DO: {ten} nay bộ đọc đọc trọn — gỡ khỏi sổ, hoặc kiểm bộ đọc có vừa mất phép báo nào"
            for ten in DA_DOI_CHIEU_BANG_SO_DO if ten in theo_ten and not doc_quyen_migration(theo_ten[ten])[1]]
    for ten, dong in sorted(LICH_SU_DA_GO):
        if ten not in theo_ten or dong not in doc_quyen_migration(theo_ten[ten])[0]:
            loi.append(f"LICH_SU_DA_GO: ({ten}, {' '.join(dong)}) không còn được đọc ra từ tệp ấy")
    assert not loi, "\n".join(loi)


def test_mau_khop_production_do_0312_du_14_dong():
    """R128 Q5: 14 dòng ALLOW production có mà mẫu cũ thiếu nay PHẢI nằm trong mẫu của đúng vai."""
    thieu = sorted(DONG_CHI_CO_TREN_PRODUCTION_0312 - tap_mau())
    assert len(DONG_CHI_CO_TREN_PRODUCTION_0312) == 14
    assert not thieu, f"mẫu thiếu {len(thieu)} dòng production đo 03-12: {thieu}"


# ---------------------------------------------------------------------------
# Ca canh chính bộ đọc (nguồn tổng hợp) — bộ đọc hỏng thì hai ca trên xanh giả
# ---------------------------------------------------------------------------

_NGUON_SACH = '''
_OBJ = "/api/vi-du"
_POLICIES = (
    ("role:officer", _OBJ, "GET", "allow"),
    ("p", "role:accountant", "/api/vi-du/{id}", "POST", "deny"),
)
def upgrade():
    for v0, v1, v2, v3 in _POLICIES:
        op.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"))
'''

_NGUON_SQL_LITERAL = '''
def upgrade():
    op.execute("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', 'role:manager', '/api/x', 'GET', 'allow')")
'''

_NGUON_KHONG_DOC_DUOC = {
    "f_string": '''
def upgrade():
    for obj in ("/api/a",):
        op.execute(f"INSERT INTO casbin_rule (ptype, v0, v1, v2) VALUES ('p', 'role:manager', '{obj}', 'GET')")
''',
    "tich_cheo_vai": '''
ROLES = ["role:officer", "role:manager"]
OBJS = [("/api/a", "GET")]
def upgrade():
    for role in ROLES:
        for obj, act in OBJS:
            op.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2) VALUES ('p', :r, :o, :a)"),
                       {"r": role, "o": obj, "a": act})
''',
    "ham_nhan_vai": '''
def _upsert(sub, eft):
    op.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :s, '/api/a', 'GET', :e)"),
               {"s": sub, "e": eft})
def upgrade():
    _upsert("role:officer", "allow")
''',
    "khong_dong_nao": '''
def upgrade():
    op.execute("UPDATE casbin_rule SET v3 = 'allow' WHERE v3 IS NULL")
''',
    "sql_delete_vai": '''
def upgrade():
    op.execute("DELETE FROM casbin_rule WHERE v0 IN ('role:officer', 'role:manager') AND v1 = '/api/a'")
''',
}


def test_bo_doc_doc_trong_dang_chuan():
    dong, ly_do = doc_quyen_migration(_NGUON_SACH)
    assert ly_do == []
    assert dong == {
        ("role:officer", "/api/vi-du", "GET", "allow"),
        ("role:accountant", "/api/vi-du/{id}", "POST", "deny"),
    }


def test_bo_doc_doc_literal_sql():
    dong, ly_do = doc_quyen_migration(_NGUON_SQL_LITERAL)
    assert ly_do == []
    assert dong == {("role:manager", "/api/x", "GET", "allow")}


@pytest.mark.parametrize("kieu", sorted(_NGUON_KHONG_DOC_DUOC))
def test_bo_doc_bao_dang_khong_doc_duoc(kieu):
    _, ly_do = doc_quyen_migration(_NGUON_KHONG_DOC_DUOC[kieu])
    assert ly_do, f"dạng {kieu} phải bị báo là KHÔNG đọc trọn"


@pytest.mark.parametrize("kieu", sorted(_NGUON_KHONG_DOC_DUOC))
def test_tep_moi_khong_doc_duoc_va_khong_trong_so_thi_do(kieu):
    """Biến thể "bỏ qua im lặng tệp không đọc được" phải làm ca này ĐỎ."""
    nguon = _NGUON_KHONG_DOC_DUOC[kieu]
    loi = kiem_tep("zz_moi_khong_trong_so.py", nguon, sha_noi_dung(nguon.encode()), {})
    assert len(loi) == 1 and "KHÔNG đọc trọn" in loi[0]


def test_tep_trong_so_ma_bi_sua_thi_do():
    nguon = _NGUON_KHONG_DOC_DUOC["f_string"]
    so = {"cu.py": sha_noi_dung(nguon.encode())}
    assert kiem_tep("cu.py", nguon, sha_noi_dung(nguon.encode()), so) == []
    sua = nguon + "\n# sửa\n"
    loi = kiem_tep("cu.py", sua, sha_noi_dung(sua.encode()), so)
    assert len(loi) == 1 and "bị SỬA" in loi[0]


def test_dong_khong_co_trong_mau_thi_do():
    mau = {("role:manager", "/api/a", "GET", "allow"), ("role:admin", "/*", ".*", "allow")}
    assert kiem_dong("m.py", ("role:manager", "/api/a", "GET", "allow"), mau, frozenset()) is None
    assert kiem_dong("m.py", ("role:admin", "/api/b", "POST", "allow"), mau, frozenset()) is None
    assert kiem_dong("m.py", ("role:manager", "/api/b", "GET", "allow"), mau, frozenset())
    assert kiem_dong("m.py", ("role:manager", "/api/a", "GET", "deny"), mau, frozenset())
    assert kiem_dong("m.py", ("role:admin", "/api/b", "POST", "deny"), mau, frozenset())
    assert kiem_dong("m.py", ("role:khach", "/api/a", "GET", "allow"), mau, frozenset())
    lich_su = frozenset({("m.py", ("role:manager", "/api/b", "GET", "allow"))})
    assert kiem_dong("m.py", ("role:manager", "/api/b", "GET", "allow"), mau, lich_su) is None
    assert kiem_dong("khac.py", ("role:manager", "/api/b", "GET", "allow"), mau, lich_su)
