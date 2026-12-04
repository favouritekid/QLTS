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
hoặc literal SQL ``'p', 'role:…', '/…', '…'[, 'allow|deny']``. Tên hằng cấp module gán ĐÚNG MỘT lần trong cả tệp
(``_OBJ = "/api/…"``) được thay giá trị; gán lại / che bóng trong hàm ⇒ không thay.

Dict / keyword mang BIẾN chỉ được chấp nhận khi CHỨNG MINH được nguồn bind (``_nguon_bind``): biến là phần tử của đích
``for (…) in <dãy hằng cấp module>`` / ``(…) = <một dòng hằng>``, ràng buộc đúng một lần trong hàm, ở đúng vị trí của
trường ấy trong mọi dòng hằng (hoặc tham số của hàm trợ giúp cấp module mà mọi lời gọi truyền vào một biến như thế). Câu
``INSERT INTO casbin_rule`` phải ánh xạ mỗi cột ptype / v0..v3 sang HẰNG hoặc bind CÙNG TÊN cột (không trộn), và câu dùng
bind phải được truyền cùng dict tham số literal.

Fail-closed ở MỨC DÒNG (Codex K5, 03-12): một dòng / dict / lời gọi chạm ``casbin_rule`` mà một trường không phân giải
được ⇒ cả tệp KHÔNG đọc trọn, dù các dòng khác đọc được và khớp mẫu.

Lượt 2 (Codex K5, 03-12): (1) mọi trường bind của MỘT dict / lời gọi (kể cả qua hàm trợ giúp, xét TỪNG lời gọi) phải về
CÙNG một đích ``for`` / unpack — hai vòng lồng / nối tiếp ghép "vai dãy B, đối tượng dãy A" ⇒ không đọc trọn; (2) tên bảng
nhận schema / ngoặc kép (``public.casbin_rule``, ``"casbin_rule"``), tên cột trong ngoặc kép; (3) lưới cuối: mọi chuỗi hằng
``"role:…"`` phải thuộc một dòng quyền / dòng kế thừa đã đọc, không thì là dấu hiệu một đường ghi bộ đọc không hiểu.

Lượt 3 (Codex lượt 3, K1, 04-12): ÁNH XẠ ĐỘNG trên đường ghi — đối số DỮ LIỆU của lời gọi ghi (``bulk_insert(<bảng>, …)``,
``execute(<câu>, …)``, ``.values(…)``, ``add(…)``) lần theo biến gán một lần / biến ``for`` / tham số hàm trợ giúp; gặp
``dict(**x)``, ``{**x}``, ``dict(x)``, ``dict(zip(…))``, dict comprehension, lời gọi trả dòng, ``*x`` ⇒ không đọc trọn (lý do
riêng). Ánh xạ có ``**`` mà không khoá casbin nào nhìn thấy được không còn thoát sớm im lặng; ``{**x}`` không còn được coi
là "dict tham số hằng".

Lượt 4 (Codex lượt 4, 04-12): (1) tên dãy cấp module trên đường ghi (``_ROWS = [lay_dong()]``) được xét TỪNG phần tử, không
còn coi cả dãy là literal; (2) ``.values(...)`` nối tiếp trên một câu Core được GHÉP theo thứ tự thành dòng cuối (lần sau
ghi đè trường lần trước); không ghép được (đối số vị trí / ``**``), ``.values`` ghi trường casbin mà thiếu ``v0`` (ghi đè
qua biến), gán thuộc tính ``.v0``..``.v3`` / ``.ptype`` ⇒ không đọc trọn.

Mỗi dòng đọc được (allow LẪN deny) phải: thuộc một vai hệ thống; nằm trong mẫu của vai ấy (Admin allow: được wildcard
``/*`` ``.*`` của mẫu Admin phủ); hoặc nằm trong sổ ``LICH_SU_DA_GO`` — dòng migration CŨ ghi rồi migration SAU gỡ / đổi
tên, đã đo KHÔNG còn trên production 03-12.

Giới hạn — và vì sao ca FAIL-CLOSED chứ không bỏ qua
===================================================

Bộ đọc KHÔNG hiểu: SQL ghép bằng f-string / ``.format`` / ``%`` / ``+`` / ``str.join``; vòng lặp tích chéo danh sách vai ×
danh sách đối tượng; hàm trợ giúp nhận vai làm đối số (``_upsert("role:officer", "allow")``); vai / đối tượng / hiệu lực
là biến không chứng minh được nguồn (biến cục bộ, gán lại, tham số); ``**`` / khoá không phải hằng / gán khoá qua chỉ số /
dãy tên cột để ``zip``; API Casbin theo vị trí (``add_policy(sub, obj, act)``); câu INSERT ánh xạ cột lạ (bind khác tên
cột, trộn hằng với bind, ``INSERT … SELECT … FROM``, bí danh), ``UPDATE casbin_rule``, câu dùng bind mà tham số không phải
dict literal; SQL có ``'role:`` không đúng khuôn một dòng ``'p'`` (``DELETE … WHERE v0 IN (…)``, dòng ``g``); dạng Core
SQLAlchemy ``t.update()`` / ``t.delete()`` / ``sa.update(t)``, ``insert().from_select(…)``, ``sa.literal(<biến>)``,
``.values(<bộ>)`` theo vị trí có trường không phải hằng; trường bind từ hai đích khác nhau; chuỗi vai ngoài mọi dòng đọc
được; ánh xạ dựng động trên đường ghi (``dict(**x)``, ``{**x}``, ``dict(x)``, ``dict(zip(…))``, comprehension, lời gọi trả
dòng); ``**`` ở bất kỳ ánh xạ / lời gọi nào; tệp chạm Casbin mà không đọc ra dòng nào. Bộ đọc cũng KHÔNG biết thứ tự / chiều (INSERT hay DELETE) — vì thế mới cần ``LICH_SU_DA_GO``.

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

#: Dấu hiệu một chuỗi đang được GHÉP thành SQL / dòng Casbin (f-string, ``.format``, ``%``, ``+``, ``str.join``).
_DAU_HIEU_GHEP = re.compile(r"casbin_rule|role:|\bptype\b|\bv[0-5]\b", re.IGNORECASE)

#: Hàm của thư viện Casbin nhận dòng quyền theo VỊ TRÍ (``add_policy(sub, obj, act)``) — bộ đọc không đọc dạng này.
_API_CASBIN_VI_TRI = re.compile(
    r"^(?:(?:add|remove|update|delete)_(?:named_)?(?:filtered_)?(?:named_)?"
    r"(?:policy|policies|grouping_policy|grouping_policies|permission_for_user|permissions_for_user|role_for_user"
    r"|roles_for_user)|casbinrule)$",
    re.IGNORECASE,
)

#: Tên bảng ``casbin_rule`` trong SQL — kèm schema (``public.casbin_rule``) và / hoặc ngoặc kép (``"casbin_rule"``). MỌI
#: regex so tên bảng dùng CHUNG mảnh này (Codex K5 lượt 2: ``public.casbin_rule`` / ``"casbin_rule"`` lọt cả INSERT lẫn
#: UPDATE vì regex chỉ nhận tên trần).
_TEN_BANG = r'(?:"?\w+"?\.)?"?casbin_rule"?(?!\w)'

#: ``INSERT INTO casbin_rule [(cột, …)] VALUES|SELECT`` — bộ đọc ánh xạ từng cột v0..v3 sang biểu thức của nó.
_CHEN_CASBIN = re.compile(r"\binsert\s+into\s+" + _TEN_BANG + r"\s*(?:\(([^)]*)\))?\s*(values|select)\b", re.IGNORECASE)
#: Mọi ``INSERT INTO casbin_rule`` (kể cả dạng ``_CHEN_CASBIN`` không nhận — bí danh, cú pháp lạ) — đếm để không bỏ sót.
_CHEN_CASBIN_MOI_DANG = re.compile(r"\binsert\s+into\s+" + _TEN_BANG, re.IGNORECASE)
_SUA_CASBIN = re.compile(r"\bupdate\s+" + _TEN_BANG, re.IGNORECASE)
_BIEU_THUC_HANG = re.compile(r"(?:cast\s*\(\s*)?'[^']*'(?:\s*::\s*\w+|\s+as\s+\w+\s*\))?", re.IGNORECASE)
_BIEU_THUC_BIND = re.compile(r"(?:cast\s*\(\s*)?:(\w+)(?:\s*::\s*\w+|\s+as\s+\w+\s*\))?", re.IGNORECASE)
_HET_SELECT = re.compile(r"\s(?:from|where|union|returning|on\s+conflict)\b", re.IGNORECASE)

_HIEU_LUC = ("allow", "deny")

#: Tên trường của một dòng ``casbin_rule`` theo vị trí (sau ``ptype``).
_TRUONG = ("v0", "v1", "v2", "v3")
_COT_CASBIN = frozenset(("ptype",) + _TRUONG)

Dong = tuple  # (vai, đối tượng, hành động, hiệu lực)


# ---------------------------------------------------------------------------
# Bộ đọc
# ---------------------------------------------------------------------------


def _dem_rang_buoc(cay: ast.AST) -> dict:
    """Số chỗ một TÊN bị gán / ràng buộc ở BẤT KỲ đâu trong tệp (gán, ``for``, đối số hàm, ``def``, ``import``,
    ``except … as``, ``global``…). Một tên chỉ được thay bằng giá trị hằng khi nó bị ràng buộc ĐÚNG MỘT lần — gán lại,
    gán có điều kiện, che bóng trong hàm ⇒ không phân giải."""
    dem: dict = {}

    def _cong(ten, n=1):
        dem[ten] = dem.get(ten, 0) + n

    for nut in ast.walk(cay):
        if isinstance(nut, ast.Name) and not isinstance(nut.ctx, ast.Load):
            _cong(nut.id)
        elif isinstance(nut, ast.arg):
            _cong(nut.arg)
        elif isinstance(nut, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            _cong(nut.name)
        elif isinstance(nut, (ast.Import, ast.ImportFrom)):
            for a in nut.names:
                _cong((a.asname or a.name).split(".")[0])
        elif isinstance(nut, ast.ExceptHandler) and nut.name:
            _cong(nut.name)
        elif isinstance(nut, (ast.Global, ast.Nonlocal)):
            for ten in nut.names:
                _cong(ten, 2)
        elif isinstance(nut, (ast.MatchAs, ast.MatchStar)) and nut.name:
            _cong(nut.name)
        elif isinstance(nut, ast.MatchMapping) and nut.rest:
            _cong(nut.rest)
    return dem


def _gan_cap_module(cay: ast.Module):
    """``(tên, nút giá trị)`` của các phép gán MỘT tên ở cấp module."""
    for nut in cay.body:
        if isinstance(nut, ast.Assign) and len(nut.targets) == 1 and isinstance(nut.targets[0], ast.Name):
            yield nut.targets[0].id, nut.value
        elif isinstance(nut, ast.AnnAssign) and isinstance(nut.target, ast.Name) and nut.value is not None:
            yield nut.target.id, nut.value


class _NguCanh:
    """Những gì bộ đọc cần biết về cả tệp: cha của từng nút, hằng / dãy cấp module gán đúng một lần, hàm cấp module."""

    def __init__(self, cay: ast.Module):
        self.cay = cay
        self.cha: dict = {}
        for p in ast.walk(cay):
            for c in ast.iter_child_nodes(p):
                self.cha[c] = p
        self.rang_buoc = _dem_rang_buoc(cay)
        self.hang: dict = {}  # tên → chuỗi
        self.nut_hang: dict = {}  # tên → nút ast.Constant
        self.day: dict = {}  # tên → nút tuple / list / phép +
        for ten, gia_tri in _gan_cap_module(cay):
            if self.rang_buoc.get(ten, 0) != 1:
                continue
            if isinstance(gia_tri, ast.Constant) and isinstance(gia_tri.value, str):
                self.hang[ten] = gia_tri.value
                self.nut_hang[ten] = gia_tri
            elif isinstance(gia_tri, (ast.Tuple, ast.List, ast.BinOp)):
                self.day[ten] = gia_tri
        self.ham = {n.name: n for n in cay.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _chuoi(nut, hang: dict):
    """Giá trị chuỗi của một nút nếu là hằng (trực tiếp hoặc tên hằng module gán một lần); không thì ``None``."""
    if isinstance(nut, ast.Constant) and isinstance(nut.value, str):
        return nut.value
    if isinstance(nut, ast.Name) and nut.id in hang:
        return hang[nut.id]
    return None


def _la_vai(s) -> bool:
    return isinstance(s, str) and s.startswith("role:")


def _ten_ham(func) -> str:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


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
        # Không có vai hằng. Bộ có đường dẫn đối tượng ("/…") mà một trường không phải hằng vẫn là một dòng quyền KHÔNG
        # đọc được — báo, không bỏ qua.
        bon = gia_tri[:4]
        if len(gia_tri) >= 3 and None in bon and any(isinstance(v, str) and v.startswith("/") for v in bon):
            ly_do.append(f"bộ dòng quyền có trường không phải hằng: {['?' if v is None else v for v in bon]!r}")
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


# --- Chứng minh nguồn bind --------------------------------------------------------------------------------------------
#
# Dạng chuẩn của migration: một dãy HẰNG cấp module ``_POLICIES = (("role:x", "/api/…", "GET", "allow"), …)``, rồi
# ``for v0, v1, v2, v3 in _POLICIES: conn.execute(text("… :v0 …"), {"v0": v0, …})``. Dict tham số mang BIẾN, nhưng biến ấy
# CHỨNG MINH được là đúng vị trí trường ấy của các dòng hằng đã đọc. Biến nào không chứng minh được ⇒ dòng ấy KHÔNG đọc
# được ⇒ cả tệp KHÔNG đọc trọn (dù các dòng khác đọc được).


def _phan_tu_day(nut, nc: _NguCanh, sau: int = 0):
    """Phần tử của một dãy literal: tuple / list, tên dãy cấp module gán một lần, phép ``+`` của chúng. Không thì None."""
    if sau > 8:
        return None
    if isinstance(nut, (ast.Tuple, ast.List)):
        return list(nut.elts)
    if isinstance(nut, ast.Name) and nut.id in nc.day:
        return _phan_tu_day(nc.day[nut.id], nc, sau + 1)
    if isinstance(nut, ast.BinOp) and isinstance(nut.op, ast.Add):
        trai, phai = _phan_tu_day(nut.left, nc, sau + 1), _phan_tu_day(nut.right, nc, sau + 1)
        if trai is None or phai is None:
            return None
        return trai + phai
    return None


def _bo_cot_dong_hang(nut, nc: _NguCanh):
    """Bố cục trường của MỘT dòng hằng đọc trọn: ``("ptype", "v0", …)`` nếu mở đầu ``"p"``, ``("v0", …)`` nếu không."""
    if not isinstance(nut, (ast.Tuple, ast.List)):
        return None
    gia_tri = [_chuoi(e, nc.hang) for e in nut.elts]
    tam: list = []
    if _dong_tu_bo(gia_tri, tam) is None or tam:
        return None
    co_p = 1 if gia_tri[0] == "p" else 0
    return (("ptype",) if co_p else ()) + _TRUONG[: len(gia_tri) - co_p]


def _ham_bao(nut, nc: _NguCanh):
    while nut is not None and not isinstance(nut, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.Module)):
        nut = nc.cha.get(nut)
    return nut if isinstance(nut, (ast.FunctionDef, ast.AsyncFunctionDef)) else None


def _nguon_bind(ten_nut, truong: str, nc: _NguCanh, cho_tham_so: bool = True):
    """CHỨNG MINH tên ``ten_nut`` mang đúng trường ``truong`` của các dòng hằng đọc trọn. Trả ĐÍCH đã chứng minh (để
    ``_cung_dich`` so các trường của cùng một dict / lời gọi), hoặc ``None``.

    Đạt khi, trong hàm bao quanh, tên bị ràng buộc ĐÚNG MỘT lần và chỗ ràng buộc là:
    * phần tử của đích ``for (…) in <dãy hằng>`` hoặc ``(…) = <một dòng hằng>``, ở ĐÚNG vị trí của ``truong`` trong MỌI
      dòng (mọi dòng đọc trọn, cùng độ dài với đích) ⇒ trả ``("for", <nút đích>)``; hoặc
    * tham số của một hàm trợ giúp cấp module (chỉ một bậc) mà MỌI lời gọi truyền vào đúng vị trí ấy một tên chứng minh
      được như trên ⇒ trả ``("tham_so", <hàm>, <vị trí>, <tên tham số>, <trường>)``.
    Gán lại, gán có điều kiện, comprehension, ``*args``, hàm trợ giúp bị truyền đi nơi khác ⇒ KHÔNG chứng minh được.
    """
    if not isinstance(ten_nut, ast.Name):
        return None
    ham = _ham_bao(ten_nut, nc)
    if ham is None:
        return None
    ten = ten_nut.id
    if any(isinstance(n, (ast.Global, ast.Nonlocal)) and ten in n.names for n in ast.walk(ham)):
        return None
    rang_buoc = [
        n for n in ast.walk(ham)
        if (isinstance(n, ast.Name) and n.id == ten and not isinstance(n.ctx, ast.Load))
        or (isinstance(n, ast.arg) and n.arg == ten)
    ]
    if len(rang_buoc) != 1:
        return None
    rb = rang_buoc[0]
    if isinstance(rb, ast.arg):
        if cho_tham_so and _tham_so_chung_minh(ham, rb, truong, nc):
            vi_tri_ts = ham.args.posonlyargs + ham.args.args
            return ("tham_so", ham, next(i for i, a in enumerate(vi_tri_ts) if a is rb), rb.arg, truong)
        return None
    dich = nc.cha.get(rb)
    if not isinstance(dich, ast.Tuple) or not all(isinstance(e, ast.Name) for e in dich.elts):
        return None
    vi_tri = next(i for i, e in enumerate(dich.elts) if e is rb)
    lenh = nc.cha.get(dich)
    if isinstance(lenh, ast.For) and lenh.target is dich:
        cac_dong = _phan_tu_day(lenh.iter, nc)
    elif isinstance(lenh, ast.Assign) and len(lenh.targets) == 1 and lenh.targets[0] is dich:
        mot = lenh.value
        if isinstance(mot, ast.Name):
            mot = nc.day.get(mot.id)
        cac_dong = [mot] if isinstance(mot, (ast.Tuple, ast.List)) else None
    else:
        return None
    if not cac_dong:
        return None
    for dong_nut in cac_dong:
        bo_cot = _bo_cot_dong_hang(dong_nut, nc)
        if bo_cot is None or len(bo_cot) != len(dich.elts) or bo_cot[vi_tri] != truong:
            return None
    return ("for", dich)


def _loi_goi_ham_tro_giup(ham, nc: _NguCanh):
    """Mọi lời gọi tới hàm trợ giúp cấp module ``ham``; ``None`` nếu tên hàm bị dùng khác lời gọi trực tiếp (truyền đi,
    gán lại) hoặc lời gọi có ``*`` / ``**`` — khi ấy không biết ai gọi nó với gì."""
    if nc.ham.get(ham.name) is not ham or nc.rang_buoc.get(ham.name, 0) != 1:
        return None
    cac_loi_goi = []
    for n in ast.walk(nc.cay):
        if isinstance(n, ast.Name) and n.id == ham.name and isinstance(n.ctx, ast.Load):
            cha = nc.cha.get(n)
            if not (isinstance(cha, ast.Call) and cha.func is n):
                return None
            if any(isinstance(a, ast.Starred) for a in cha.args) or any(k.arg is None for k in cha.keywords):
                return None
            cac_loi_goi.append(cha)
    return cac_loi_goi or None


def _doi_so_cua(goi, j: int, ten: str):
    """Đối số của lời gọi ``goi`` cho tham số thứ ``j`` tên ``ten`` (vị trí hoặc keyword); ``None`` nếu không xác định."""
    if j < len(goi.args):
        return goi.args[j]
    kw = [k for k in goi.keywords if k.arg == ten]
    return kw[0].value if len(kw) == 1 else None


def _tham_so_chung_minh(ham, tham_so, truong: str, nc: _NguCanh) -> bool:
    vi_tri = ham.args.posonlyargs + ham.args.args
    if not any(a is tham_so for a in vi_tri):
        return False
    j = next(i for i, a in enumerate(vi_tri) if a is tham_so)
    cac_loi_goi = _loi_goi_ham_tro_giup(ham, nc)
    if not cac_loi_goi:
        return False
    for goi in cac_loi_goi:
        if not _nguon_bind(_doi_so_cua(goi, j, tham_so.arg), truong, nc, cho_tham_so=False):
            return False
    return True


def _khoa_dich(dich) -> int:
    """Danh tính của một đích ``for`` / unpack: chính NÚT đích (cùng câu lệnh ⇒ cùng phần tử của cùng dãy hằng)."""
    return id(dich)


def _cung_dich(cac_dich: list, nc: _NguCanh) -> bool:
    """Mọi trường bind của MỘT dict / lời gọi phải về CÙNG một đích ``for`` / unpack (Codex K5 lượt 2, SỬA 1).

    Chứng minh từng trường riêng lẻ chưa đủ: ``for v0, v1, v2, v3 in _A: for w0, w1, w2, w3 in _B: {"v0": w0, "v1": v1,
    …}`` — mỗi trường đúng vị trí của một dãy hằng, nhưng dòng ghi ra là "vai của _B, đối tượng của _A", không có trong
    dãy nào. Hàm trợ giúp: tại MỖI lời gọi, các đối số mang trường bind phải về cùng một đích.
    """
    if not cac_dich:
        return True
    loai = {d[0] for d in cac_dich}
    if loai == {"for"}:
        return len({_khoa_dich(d[1]) for d in cac_dich}) == 1
    if loai != {"tham_so"} or len({id(d[1]) for d in cac_dich}) != 1:
        return False
    ham = cac_dich[0][1]
    cac_loi_goi = _loi_goi_ham_tro_giup(ham, nc)
    if not cac_loi_goi:
        return False
    for goi in cac_loi_goi:
        dich_goi = set()
        for _, _, j, ten, truong in cac_dich:
            d = _nguon_bind(_doi_so_cua(goi, j, ten), truong, nc, cho_tham_so=False)
            if d is None:
                return False
            dich_goi.add(_khoa_dich(d[1]))
        if len(dich_goi) != 1:
            return False
    return True


# --- Dict / keyword ---------------------------------------------------------------------------------------------------

_KHOA_DICT = (
    ("subject", "object", "action", "eft"),
    ("v0", "v1", "v2", "v3"),
    ("sub", "obj", "act", "eft"),
    ("role", "obj", "action", "eft"),
    ("role", "object", "action", "eft"),
)

#: Khoá không phải hằng (``{KHOA: …}``) — phân biệt với ``None`` (``**``).
_KHOA_KHONG_HANG = object()

#: ``_doc_anh_xa`` nhận ra một dòng KẾ THỪA (``ptype`` = ``g`` / ``g2``) — không phải dòng quyền, nhưng là dạng đã hiểu:
#: chuỗi vai trong đó không tính là "vai nằm ngoài mọi dòng đọc được".
_DONG_KE_THUA = object()


def _doc_anh_xa(cap: list, nc: _NguCanh, ly_do: list, noi: str):
    """Dict / keyword ⇒ dòng quyền, hoặc lý do KHÔNG đọc được. ``cap`` = danh sách ``(khoá, nút giá trị)``; khoá là chuỗi,
    ``None`` (``**``) hoặc ``_KHOA_KHONG_HANG``.

    Fail-closed ở MỨC DÒNG: một ánh xạ chạm ``casbin_rule`` mà một trường (ptype / vai / đối tượng / hành động / hiệu lực)
    không phải hằng và không CHỨNG MINH được nguồn bind (``_nguon_bind``) ⇒ ghi lý do, kể cả khi các dòng khác của tệp đọc
    được. Bỏ qua im lặng dòng ấy là đúng lỗ hổng K5 (Codex 03-12): dòng đọc được khớp mẫu, dòng không đọc được lọt.
    """
    khoa = {k for k, _ in cap if isinstance(k, str)}
    bo_khoa = next(
        (b for b in _KHOA_DICT if b[0] in khoa and (b[0] == "v0" or b[1] in khoa or b[2] in khoa)), None
    )
    if bo_khoa is None and not (khoa & _COT_CASBIN):
        # Codex lượt 3 (K1): ``{**x}`` / ``f(**x)`` không có khoá casbin nào NHÌN THẤY được — nhưng ``**`` có thể mang đủ
        # ptype / v0..v3. Thoát sớm im lặng ở đây là đúng lỗ ``dict(**lay_dong())``: báo, không đoán.
        if any(k is None for k, _ in cap):
            ly_do.append(
                f"{noi} có ``**`` mà không thấy khoá casbin nào — ánh xạ dựng động, không biết trường nào mang gì"
            )
            return None
        vai_la = sorted({_chuoi(v, nc.hang) for _, v in cap if _la_vai(_chuoi(v, nc.hang))})
        if vai_la:
            ly_do.append(f"{noi} mang vai hằng dưới khoá lạ (không phải ptype / v0..v3 / subject …): {vai_la!r}")
        return None
    if any(not isinstance(k, str) for k, _ in cap):
        ly_do.append(f"{noi} chạm casbin_rule có ``**`` / khoá không phải hằng — không biết trường nào mang gì")
        return None
    gia = dict(cap)
    if bo_khoa is None:
        bo_khoa = _KHOA_DICT[1]
    co_bind = False
    cac_dich: list = []  # đích đã chứng minh của từng trường bind — phải là MỘT (``_cung_dich``)
    if "ptype" in gia:
        ptype = _chuoi(gia["ptype"], nc.hang)
        if ptype in ("g", "g2"):
            return _DONG_KE_THUA  # dòng kế thừa
        if ptype is None:
            d = _nguon_bind(gia["ptype"], "ptype", nc)
            if not d:
                ly_do.append(f"{noi}: ptype không phải hằng và không chứng minh được nguồn ({ast.unparse(gia['ptype'])})")
                return None
            cac_dich.append(d)
            co_bind = True
        elif ptype != "p":
            ly_do.append(f"{noi}: ptype lạ {ptype!r}")
            return None
    gia_tri: list = []
    co_hang = False
    for i, k in enumerate(bo_khoa):
        if k not in gia:
            gia_tri.append(None)
            continue
        s = _chuoi(gia[k], nc.hang)
        d = None if s is not None else _nguon_bind(gia[k], _TRUONG[i], nc)
        if s is not None:
            gia_tri.append(s)
            co_hang = True
        elif d:
            gia_tri.append(None)
            cac_dich.append(d)
            co_bind = True
        else:
            ly_do.append(
                f"{noi}: trường {k} = {ast.unparse(gia[k])} không phải hằng và không chứng minh được nguồn bind"
            )
            return None
    if co_bind and co_hang:
        ly_do.append(f"{noi}: trộn trường hằng với trường bind trong một dòng — bộ đọc không ghép được")
        return None
    if co_bind and not _cung_dich(cac_dich, nc):
        ly_do.append(
            f"{noi}: các trường bind không cùng một đích for / unpack (dòng ghép từ hai vòng lặp / hai dãy, hoặc hàm trợ "
            "giúp được gọi với đối số từ hai đích) — dòng ghi ra có thể không nằm trong dãy hằng nào"
        )
        return None
    if co_bind:
        return None  # mọi trường lấy từ CÙNG một dòng hằng đã đọc ở literal nguồn
    if bo_khoa[0] not in gia:
        # Không có khoá vai: tham số của DELETE / WHERE, hoặc ``.values(v3=…)`` của ``t.update()`` Core — đường GHI được
        # canh ở chính câu SQL (``_kiem_sql_casbin``) / ở lời gọi Core (``_la_core_sua_xoa``), không ở đây.
        return None
    if not _la_vai(gia_tri[0]):
        ly_do.append(f"{noi}: vai hằng không có tiền tố role: ({gia_tri[0]!r})")
        return None
    bo = gia_tri[:3] + ([gia_tri[3]] if bo_khoa[3] in gia else [])
    return _dong_tu_bo(bo, ly_do)


# --- Câu SQL ------------------------------------------------------------------------------------------------------------


def _tach_bo_gia_tri(s: str, i: int, kieu: str):
    """Các bộ biểu thức cấp cao nhất sau ``VALUES`` (mọi bộ) / ``SELECT`` (một bộ, tới FROM / WHERE …) từ vị trí ``i``."""
    cac_bo, bo, cur, sau, trong_chuoi = [], [], [], 0, False
    k = i
    if kieu == "values":
        k = s.find("(", i)
        if k < 0:
            return None
        k += 1
    while k < len(s):
        ch = s[k]
        if trong_chuoi:
            cur.append(ch)
            trong_chuoi = ch != "'"
        elif ch == "'":
            trong_chuoi = True
            cur.append(ch)
        elif ch == "(":
            sau += 1
            cur.append(ch)
        elif ch == ")" and sau == 0:
            if kieu != "values":
                break
            bo.append("".join(cur))
            cac_bo.append(bo)
            bo, cur = [], []
            tiep = re.match(r"\s*,\s*\(", s[k + 1:])
            if not tiep:
                return cac_bo
            k += 1 + tiep.end()
            continue
        elif ch == ")":
            sau -= 1
            cur.append(ch)
        elif ch == "," and sau == 0:
            bo.append("".join(cur))
            cur = []
        elif ch == ";" and sau == 0:
            break
        elif kieu == "select" and sau == 0 and _HET_SELECT.match(s, k):
            break
        else:
            cur.append(ch)
        k += 1
    bo.append("".join(cur))
    cac_bo.append(bo)
    return cac_bo


def _kiem_sql_casbin(s: str, ly_do: list) -> bool:
    """Câu SQL ghi ``casbin_rule``: mỗi cột ptype / v0..v3 phải nhận HẰNG, hoặc bind CÙNG TÊN cột (``:v0`` / ``CAST(:v0 AS
    …)``); không trộn hai loại trong một dòng. ``UPDATE casbin_rule`` ⇒ không đọc được. Trả ``True`` nếu câu dùng bind —
    khi ấy giá trị đến từ dict tham số đi kèm, phải thấy được dict ấy (``doc_quyen_migration`` canh)."""
    if "casbin_rule" not in s.lower():
        return False
    if _SUA_CASBIN.search(s):
        ly_do.append("UPDATE casbin_rule — giá trị các dòng sau khi sửa không đọc được")
    cac_chen = list(_CHEN_CASBIN.finditer(s))
    if len(_CHEN_CASBIN_MOI_DANG.findall(s)) != len(cac_chen):
        ly_do.append("INSERT casbin_rule dạng lạ (bí danh / cú pháp bộ đọc không tách được cột và VALUES / SELECT)")
    dung_bind = False
    for m in cac_chen:
        if m.group(1) is None:
            ly_do.append("INSERT casbin_rule không kê cột — không ánh xạ được giá trị vào v0..v3")
            continue
        # Tên cột có thể trong ngoặc kép (``"v0"``) — bỏ ngoặc rồi mới so, không thì cột bị coi là "không phải cột
        # casbin" và bỏ qua im lặng (Codex K5 lượt 2).
        cot = [c.strip().strip('"').lower() for c in m.group(1).split(",")]
        cac_bo = _tach_bo_gia_tri(s, m.end(), m.group(2).lower())
        if not cac_bo:
            ly_do.append("INSERT casbin_rule không tách được bộ giá trị")
            continue
        for bo in cac_bo:
            if len(bo) < len(cot):
                ly_do.append(f"INSERT casbin_rule: {len(cot)} cột nhưng bộ giá trị có {len(bo)} biểu thức")
                continue
            loai = set()
            for c, e in zip(cot, bo):
                if c not in _COT_CASBIN:
                    continue
                e = " ".join(e.split())
                if _BIEU_THUC_HANG.fullmatch(e):
                    if c != "ptype":
                        loai.add("hang")
                    continue
                b = _BIEU_THUC_BIND.fullmatch(e)
                if b and b.group(1).lower() == c:
                    loai.add("bind")
                    continue
                ly_do.append(f"INSERT casbin_rule: cột {c} nhận {e!r} — không phải hằng / bind cùng tên cột")
            if loai == {"hang", "bind"}:
                ly_do.append("INSERT casbin_rule trộn hằng và bind trong một dòng — bộ đọc không ghép được")
            dung_bind = dung_bind or "bind" in loai
    return dung_bind


def _nut_sql(doi_so, nc: _NguCanh):
    """Nút hằng chuỗi mà một đối số mang: trực tiếp, qua ``text(...)`` / ``sa.text(...)``, hoặc tên hằng module."""
    if isinstance(doi_so, ast.Call) and _ten_ham(doi_so.func) == "text" and len(doi_so.args) == 1:
        doi_so = doi_so.args[0]
    if isinstance(doi_so, ast.Constant) and isinstance(doi_so.value, str):
        return doi_so
    if isinstance(doi_so, ast.Name) and doi_so.id in nc.nut_hang:
        return nc.nut_hang[doi_so.id]
    return None


def _la_dict_hang(nut) -> bool:
    """Dict literal (hoặc list / tuple dict literal) mà mọi khoá đều TƯỜNG MINH. ``{**x}`` là ánh xạ dựng động — không phải
    dict tham số hằng (Codex lượt 3, K1: bản cũ nhận mọi ``ast.Dict``, kể cả ``{**lay_dong()}``)."""

    def _mot(d) -> bool:
        return isinstance(d, ast.Dict) and all(k is not None for k in d.keys)

    if isinstance(nut, ast.Dict):
        return _mot(nut)
    return isinstance(nut, (ast.List, ast.Tuple)) and bool(nut.elts) and all(_mot(e) for e in nut.elts)


def _co_dau_hieu_ghep(chuoi_hang: list) -> bool:
    return any(_DAU_HIEU_GHEP.search(s) for s in chuoi_hang if s)


def _la_core_sua_xoa(goi: ast.Call) -> bool:
    """``t.update()`` / ``t.delete()`` (phương thức KHÔNG đối số vị trí — bảng Core / query ORM), ``sa.update(t)`` /
    ``sqlalchemy.delete(t)``, ``update(t)`` / ``delete(t)`` nhập từ sqlalchemy. ``d.update(x)`` của dict thì không."""
    if isinstance(goi.func, ast.Name):
        return bool(goi.args)
    if isinstance(goi.func, ast.Attribute):
        if isinstance(goi.func.value, ast.Name) and goi.func.value.id in ("sa", "sqlalchemy"):
            return True
        return not goi.args
    return False


def _values_vi_tri_khong_hang(goi: ast.Call, hang: dict) -> bool:
    """``.values(<bộ>)`` / ``.values([<bộ>, …])`` theo VỊ TRÍ mà một trường không phải hằng (dict thì nhánh dict canh)."""
    for a in goi.args:
        if _la_dict_hang(a):
            continue
        if isinstance(a, (ast.Tuple, ast.List)) and a.elts and all(isinstance(e, (ast.Tuple, ast.List)) for e in a.elts):
            cac_bo = a.elts
        else:
            cac_bo = [a]
        for bo in cac_bo:
            if not isinstance(bo, (ast.Tuple, ast.List)) or any(_chuoi(e, hang) is None for e in bo.elts):
                return True
    return False


# --- ``.values(...)`` nối tiếp / ghi đè từng trường (Codex lượt 4, SỬA 2) -------------------------------------------
#
# ``t.insert().values(<dòng hằng khớp mẫu>).values(v1="/api/ngoai-mau")``: lần ``.values`` sau GHI ĐÈ trường của lần trước,
# dòng ghi thật là dòng CUỐI. Đọc từng lần riêng thì lần đầu cho một dòng khớp mẫu, lần sau thiếu ``v0`` nên ``_doc_anh_xa``
# thoát im lặng (``bo_khoa[0] not in gia``) — quyền ngoài mẫu lọt.


def _chuoi_values(goi: ast.Call) -> list:
    """Mọi lời gọi ``.values(...)`` trên CÙNG một chuỗi phương thức kết thúc ở ``goi`` (lần xuống qua ``.where()``,
    ``.returning()``, ``t.insert()`` …), xếp từ TRONG ra NGOÀI = thứ tự ghi."""
    cac = []
    nut = goi
    while isinstance(nut, ast.Call) and isinstance(nut.func, ast.Attribute):
        if nut.func.attr == "values":
            cac.append(nut)
        nut = nut.func.value
    return cac[::-1]


def _ghep_values(chuoi: list):
    """Ghép các lần ``.values(k=…)`` THEO THỨ TỰ thành dòng cuối (lần sau ghi đè trường cùng tên của lần trước) ⇒
    ``[(khoá, nút)]``. ``None`` khi không tính được: một lần có đối số vị trí (bộ / dict / dãy — ánh xạ cột theo bảng lúc
    chạy, hoặc nhiều dòng) hoặc ``**``."""
    gop: dict = {}
    for goi in chuoi:
        if goi.args or any(kw.arg is None for kw in goi.keywords):
            return None
        for kw in goi.keywords:
            gop[kw.arg] = kw.value
    return list(gop.items())


def _khoa_cac_dong_values(goi: ast.Call, hang: dict) -> list:
    """Tập khoá (chuỗi) của từng dòng mà MỘT lời gọi ``.values(...)`` ghi: keyword, dict literal theo vị trí (trực tiếp
    hoặc trong list / tuple)."""
    cac = []
    if goi.keywords:
        cac.append({kw.arg for kw in goi.keywords if kw.arg is not None})
    for a in goi.args:
        for d in (a.elts if isinstance(a, (ast.List, ast.Tuple)) else [a]):
            if isinstance(d, ast.Dict):
                cac.append({_chuoi(k, hang) for k in d.keys if k is not None} - {None})
    return cac


# --- Ánh xạ động trên đường ghi (Codex lượt 3, K1) ---------------------------------------------------------------------
#
# Dòng ghi bằng ÁNH XẠ (Core / ORM: ``op.bulk_insert(t, [...])``, ``conn.execute(t.insert(), [...])``, ``.values(...)``,
# ``session.add(...)``) chỉ đọc được khi mỗi dòng là dict / bộ LITERAL — khi ấy nhánh dict / tuple / keyword ở trên đã đọc
# (hoặc báo) nó. Dòng dựng động (``dict(**lay_dong())``, ``{**x}``, ``dict(x)``, ``dict(zip(…))``, comprehension, lời gọi trả
# dòng) thì nhánh nào cũng chỉ thấy MỘT lời gọi / một tên — không trường nào để so ⇒ trước lượt này lọt im lặng, kể cả khi
# cùng tệp có dòng hằng khớp mẫu (kịch bản Codex). Bộ đọc không biết bảng đích của lời gọi là ``casbin_rule`` hay không (tên
# bảng là đối tượng lúc chạy) ⇒ trong tệp chạm Casbin, MỌI lời gọi ghi đều tính là đường ghi (fail-closed).

#: Lời gọi ghi mà đối số ĐẦU là bảng / câu lệnh, các đối số sau là dữ liệu dòng.
_GHI_BO_DOI_SO_DAU = frozenset({"bulk_insert", "execute", "executemany", "exec_driver_sql"})
#: Phương thức ghi mà MỌI đối số vị trí là dữ liệu dòng (``t.insert().values(...)``, ``session.add(...)``).
_GHI_MOI_DOI_SO = frozenset({"values", "add", "add_all", "merge"})
#: Keyword mang dữ liệu dòng của các lời gọi trên.
_GHI_KEYWORD_DU_LIEU = frozenset({"rows", "parameters", "params", "multiparams"})


def _doi_so_du_lieu_ghi(goi: ast.Call) -> list:
    """Các biểu thức mang DỮ LIỆU dòng của một lời gọi ghi; ``[]`` nếu không phải lời gọi ghi."""
    ten = _ten_ham(goi.func).lower()
    if ten in _GHI_BO_DOI_SO_DAU:
        cac = list(goi.args[1:])
    elif ten in _GHI_MOI_DOI_SO and isinstance(goi.func, ast.Attribute):
        cac = list(goi.args)
    else:
        return []
    return cac + [kw.value for kw in goi.keywords if kw.arg in _GHI_KEYWORD_DU_LIEU]


def _anh_xa_dong(nut, nc: _NguCanh, sau: int = 0):
    """Mô tả nguồn ÁNH XẠ ĐỘNG mà biểu thức dữ liệu ``nut`` của một lời gọi ghi mang, hoặc ``None`` khi mọi nhánh là literal
    (dict khoá tường minh / bộ / hằng — nhánh dict / tuple / keyword của bộ đọc đọc chúng ở chỗ khác).

    Lần theo: phần tử list / tuple, ``elt`` của comprehension, hai vế ``or`` / ``if … else``, biến gán ĐÚNG MỘT lần (cục bộ
    hoặc cấp module), biến ``for`` (về dãy được lặp), tham số của hàm trợ giúp cấp module (MỌI lời gọi). Không lần được ⇒ coi
    là động (fail-closed)."""
    if sau > 8:
        return "lần theo quá sâu"
    if nut is None or isinstance(nut, ast.Constant):
        return None
    if isinstance(nut, ast.Dict):
        return "{**…}" if any(k is None for k in nut.keys) else None
    if isinstance(nut, ast.DictComp):
        return "dict comprehension"
    if isinstance(nut, ast.Starred):
        return "*…"
    if isinstance(nut, (ast.List, ast.Tuple, ast.Set)):
        return next((m for m in (_anh_xa_dong(e, nc, sau + 1) for e in nut.elts) if m), None)
    if isinstance(nut, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
        return _anh_xa_dong(nut.elt, nc, sau + 1)
    if isinstance(nut, ast.BoolOp):
        return next((m for m in (_anh_xa_dong(v, nc, sau + 1) for v in nut.values) if m), None)
    if isinstance(nut, ast.IfExp):
        return _anh_xa_dong(nut.body, nc, sau + 1) or _anh_xa_dong(nut.orelse, nc, sau + 1)
    if isinstance(nut, ast.Call):
        ten = _ten_ham(nut.func)
        if ten == "dict" or ten.lower() == "casbinrule":
            if any(kw.arg is None for kw in nut.keywords):
                return f"{ten}(**…)"
            if nut.args:
                return f"{ten}(<đối số vị trí>)"
            return None  # ``dict(v0=…, …)`` / ``CasbinRule(v0=…, …)`` — nhánh keyword đọc
        return f"lời gọi {ast.unparse(nut.func)}()"
    if isinstance(nut, ast.Name):
        return _anh_xa_dong_cua_ten(nut, nc, sau)
    return f"biểu thức {type(nut).__name__}"


def _anh_xa_dong_cua_ten(nut: ast.Name, nc: _NguCanh, sau: int):
    ten = nut.id
    if ten in nc.hang:
        return None  # hằng chuỗi cấp module gán một lần
    if ten in nc.day:
        # Dãy cấp module gán một lần: xét TỪNG phần tử (Codex lượt 4, SỬA 1). Trả ``None`` ngay ở đây là đúng lỗ
        # ``_ROWS = [lay_dong()]`` + ``op.bulk_insert(t, _ROWS)``: ``nc.day`` nhận mọi list / tuple, kể cả list chứa lời gọi.
        # Dãy ghép ``+`` có vế không phải literal ⇒ không giải được ⇒ động.
        phan_tu = _phan_tu_day(nut, nc)
        if phan_tu is None:
            return f"dãy {ten} cấp module không giải được thành phần tử"
        return next((m for m in (_anh_xa_dong(e, nc, sau + 1) for e in phan_tu) if m), None)
    ham = _ham_bao(nut, nc)
    if ham is not None and any(isinstance(n, (ast.Global, ast.Nonlocal)) and ten in n.names for n in ast.walk(ham)):
        return f"biến {ten} khai global / nonlocal"
    rang_buoc = [] if ham is None else [
        n for n in ast.walk(ham)
        if (isinstance(n, ast.Name) and n.id == ten and not isinstance(n.ctx, ast.Load))
        or (isinstance(n, ast.arg) and n.arg == ten)
    ]
    if not rang_buoc:
        # Không ràng buộc trong hàm ⇒ tên cấp module: chỉ nhận khi gán đúng một lần bằng một phép gán cấp module.
        gia_tri = [v for t, v in _gan_cap_module(nc.cay) if t == ten]
        if nc.rang_buoc.get(ten, 0) == 1 and len(gia_tri) == 1:
            return _anh_xa_dong(gia_tri[0], nc, sau + 1)
        return f"biến {ten} không truy được nguồn"
    if len(rang_buoc) != 1:
        return f"biến {ten} bị ràng buộc {len(rang_buoc)} lần"
    rb = rang_buoc[0]
    if isinstance(rb, ast.arg):
        vi_tri = ham.args.posonlyargs + ham.args.args
        if not any(a is rb for a in vi_tri):
            return f"tham số {ten} của {ham.name}() không phải tham số vị trí"
        j = next(i for i, a in enumerate(vi_tri) if a is rb)
        cac_loi_goi = _loi_goi_ham_tro_giup(ham, nc)
        if cac_loi_goi is None:
            return f"tham số {ten} của {ham.name}() không truy được lời gọi"
        for goi in cac_loi_goi:
            m = _anh_xa_dong(_doi_so_cua(goi, j, ten), nc, sau + 1)
            if m:
                return m
        return None
    cha = nc.cha.get(rb)
    while isinstance(cha, (ast.Tuple, ast.List)) and isinstance(getattr(cha, "ctx", None), ast.Store):
        cha = nc.cha.get(cha)  # đích unpack ``for a, b in …`` / ``a, b = …`` ⇒ lần về cả dãy / giá trị
    if isinstance(cha, ast.Assign):
        return _anh_xa_dong(cha.value, nc, sau + 1)
    if isinstance(cha, ast.AnnAssign) and cha.value is not None:
        return _anh_xa_dong(cha.value, nc, sau + 1)
    if isinstance(cha, (ast.For, ast.AsyncFor, ast.comprehension)):
        return _anh_xa_dong(cha.iter, nc, sau + 1)
    return f"biến {ten} ràng buộc bằng {type(cha).__name__}"


def doc_quyen_migration(nguon: str):
    """Đọc mã nguồn MỘT migration ⇒ ``(tập dòng quyền, danh sách lý do KHÔNG đọc trọn)``.

    Danh sách lý do rỗng nghĩa là bộ đọc không thấy dạng nào nó không hiểu — KHÔNG nghĩa là chắc chắn đọc đủ (xem giới hạn
    ở đầu tệp). Một dòng / dict / lời gọi chạm ``casbin_rule`` mà một trường không phân giải được ⇒ có lý do, dù các dòng
    khác đọc được. Tệp chạm Casbin mà không đọc ra dòng nào cũng là một lý do.
    """
    cay = ast.parse(nguon)
    nc = _NguCanh(cay)
    hang = nc.hang
    dong: set = set()
    ly_do: list = []
    sql_bind: dict = {}  # id(nút) → nút: câu INSERT casbin_rule dùng bind, cần dict tham số thấy được
    sql_bind_da_dung: set = set()
    vai_da_doc: set = set()  # id(nút hằng ``"role:…"``) nằm trong một dòng quyền / dòng kế thừa đã đọc

    def _danh_dau_vai(cac_nut):
        for e in cac_nut:
            if isinstance(e, ast.Constant):
                vai_da_doc.add(id(e))
            elif isinstance(e, ast.Name) and e.id in nc.nut_hang:
                vai_da_doc.add(id(nc.nut_hang[e.id]))

    # Codex lượt 4 (SỬA 2): chuỗi ``.values(...)`` nối tiếp ≥ 2 lần — chỉ lời gọi NGOÀI CÙNG đọc dòng (ghép mọi lần theo thứ
    # tự); các lần bên trong không đọc riêng (dòng của chúng bị ghi đè, không phải dòng ghi thật).
    values_trong_chuoi: set = set()
    chuoi_values_ngoai: dict = {}  # id lời gọi .values ngoài cùng → chuỗi (trong → ngoài)
    for n in ast.walk(cay):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "values":
            chuoi = _chuoi_values(n)
            if len(chuoi) >= 2:
                values_trong_chuoi.update(id(g) for g in chuoi)
                chuoi_values_ngoai[id(n)] = chuoi
    ben_trong = {id(g) for c in chuoi_values_ngoai.values() for g in c[:-1]}
    chuoi_values_ngoai = {k: c for k, c in chuoi_values_ngoai.items() if k not in ben_trong}

    for nut in ast.walk(cay):
        if isinstance(nut, (ast.Tuple, ast.List)):
            if isinstance(nut.ctx, ast.Store):
                continue  # đích gán / ``for`` — không phải dữ liệu
            gia_tri = [_chuoi(e, hang) for e in nut.elts]
            if sum(1 for v in gia_tri if v in _COT_CASBIN) >= 2:
                ly_do.append(f"dãy tên cột casbin_rule {gia_tri!r} — dòng được ghép động (zip / dict) không đọc được")
            kq = _dong_tu_bo(gia_tri, ly_do)
            if kq:
                dong.add(kq)
            if kq or (gia_tri and gia_tri[0] in ("g", "g2")):
                _danh_dau_vai(nut.elts)
        elif isinstance(nut, ast.Dict):
            cap = []
            for k, v in zip(nut.keys, nut.values):
                if k is None:
                    cap.append((None, v))
                else:
                    kk = _chuoi(k, hang)
                    cap.append((kk if kk is not None else _KHOA_KHONG_HANG, v))
            kq = _doc_anh_xa(cap, nc, ly_do, "dict")
            if kq:
                _danh_dau_vai(nut.values)
                if kq is not _DONG_KE_THUA:
                    dong.add(kq)
        elif isinstance(nut, ast.Subscript) and isinstance(nut.ctx, ast.Store):
            if _chuoi(nut.slice, hang) in _COT_CASBIN:
                ly_do.append(f"gán khoá {_chuoi(nut.slice, hang)!r} qua chỉ số — dòng được ghép động không đọc được")
        elif isinstance(nut, ast.Attribute) and isinstance(nut.ctx, ast.Store) and nut.attr in _COT_CASBIN:
            # ``dong = CasbinRule(<dòng hằng>); dong.v1 = "/api/khac"`` — cùng khuôn ghi đè từng trường (SỬA 2, rà §6).
            ly_do.append(f"gán thuộc tính .{nut.attr} — dòng bị ghi đè từng trường, không đọc được dòng cuối")
        elif isinstance(nut, ast.Call):
            ten = _ten_ham(nut.func)
            la_values = ten == "values" and isinstance(nut.func, ast.Attribute)
            if id(nut) in values_trong_chuoi:
                cap = None
                if id(nut) in chuoi_values_ngoai:
                    cap = _ghep_values(chuoi_values_ngoai[id(nut)])
                    if cap is None:
                        ly_do.append("values() nối tiếp nhiều lần mà một lần có đối số vị trí / ``**`` — không tính được "
                                     "dòng cuối sau ghi đè")
                    else:
                        khoa_cac_dong = [{k for k, _ in cap}]
                noi = "values() nối tiếp (dòng cuối sau ghi đè)"
            else:
                cap = [(kw.arg, kw.value) for kw in nut.keywords]
                khoa_cac_dong = _khoa_cac_dong_values(nut, hang) if la_values else []
                noi = f"keyword của {ten or 'lời gọi'}()"
            if cap is not None:
                kq = _doc_anh_xa(cap, nc, ly_do, noi)
                if kq:
                    _danh_dau_vai([v for _, v in cap])
                    if kq is not _DONG_KE_THUA:
                        dong.add(kq)
                # ``.values(...)`` ghi trường casbin mà KHÔNG có ``v0``: ghi đè từng trường lên một câu Core dựng ở chỗ khác
                # (``lenh.values(v1=…)``) hoặc sửa dòng (``t.update().values(v3=…)``) — dòng cuối không đọc được. Rà §6 của
                # chỗ thoát ``bo_khoa[0] not in gia`` trong ``_doc_anh_xa``.
                if la_values:
                    for khoa in khoa_cac_dong:
                        if "v0" not in khoa and khoa & _COT_CASBIN:
                            ly_do.append(
                                f"values() ghi {sorted(khoa & _COT_CASBIN)} mà không có v0 — ghi đè từng trường lên câu "
                                "Core, không tính được dòng cuối"
                            )
            # Ánh xạ động trên đường ghi (Codex lượt 3, K1) — dòng dựng lúc chạy, không trường nào để so.
            for du_lieu in _doi_so_du_lieu_ghi(nut):
                mo_ta = _anh_xa_dong(du_lieu, nc)
                if mo_ta:
                    ly_do.append(f"ánh xạ động trên đường ghi {ten}(): {mo_ta} — không biết dòng ghi mang trường nào")
            # Dạng Core SQLAlchemy (Codex K5 lượt 2, SỬA 2) — sửa / xoá / chép dòng mà không có câu SQL nào để canh.
            if ten in ("update", "delete") and _la_core_sua_xoa(nut):
                ly_do.append(f"{ten}() dạng Core SQLAlchemy — dòng sau khi sửa / xoá không đọc được")
            if ten == "from_select":
                ly_do.append("insert().from_select(...) dạng Core — dòng chép từ câu SELECT không đọc được")
            if ten in ("literal", "literal_column") and any(_chuoi(a, hang) is None for a in nut.args[:1]):
                ly_do.append(f"{ten}(<biến>) — giá trị đưa vào câu SQL không phải hằng")
            if ten == "values" and isinstance(nut.func, ast.Attribute) and _values_vi_tri_khong_hang(nut, hang):
                ly_do.append("values() có đối số vị trí mang trường không phải hằng — không biết dòng ghi gì")
            # Danh sách tên này KHÔNG còn là chốt duy nhất cho ``**``: mọi lời gọi (kể cả ``dict(**…)``) có ``**`` mà không
            # khoá casbin nào nhìn thấy được đã bị ``_doc_anh_xa`` báo (Codex lượt 3, K1); ``dict`` thêm vào đây cho đủ khuôn.
            if any(kw.arg is None for kw in nut.keywords) and ten.lower() in ("values", "bulk_insert", "casbinrule",
                                                                                "insert", "bindparams", "dict"):
                ly_do.append(f"{ten}(**…) — không biết trường nào mang gì")
            if nut.args and _API_CASBIN_VI_TRI.match(ten):
                ly_do.append(f"gọi API Casbin {ten}() theo vị trí — bộ đọc không đọc dạng này")
            vai_doi_so = [_chuoi(a, hang) for a in nut.args if _la_vai(_chuoi(a, hang))]
            if vai_doi_so:
                ly_do.append(f"gọi hàm với vai làm đối số: {vai_doi_so!r}")
            # ``"… casbin_rule …".format(…)`` / ``"… 'role:{}' …".format(…)``
            if isinstance(nut.func, ast.Attribute) and nut.func.attr == "format":
                if _co_dau_hieu_ghep([_chuoi(nut.func.value, hang)]):
                    ly_do.append("chuỗi SQL ghép bằng .format()")
            # ``", ".join([...])`` ghép SQL
            if isinstance(nut.func, ast.Attribute) and nut.func.attr == "join" and _chuoi(nut.func.value, hang) is not None:
                if _co_dau_hieu_ghep([_chuoi(n, hang) for a in nut.args for n in ast.walk(a)]):
                    ly_do.append("chuỗi SQL / dòng Casbin ghép bằng str.join()")
            # Câu INSERT dùng bind phải đi cùng dict tham số HẰNG (dict literal / danh sách dict literal).
            if ten == "bindparams" and isinstance(nut.func, ast.Attribute):
                goc = _nut_sql(nut.func.value, nc)
                if goc is not None:
                    sql_bind_da_dung.add(id(goc))
            elif ten != "text":
                for i, a in enumerate(nut.args):
                    goc = _nut_sql(a, nc)
                    if goc is None:
                        continue
                    sql_bind_da_dung.add(id(goc))
                    tham = nut.args[i + 1] if i + 1 < len(nut.args) else next(
                        (kw.value for kw in nut.keywords if kw.arg in ("parameters", "params")), None
                    )
                    if id(goc) in sql_bind or _kiem_sql_casbin(goc.value, []):
                        if tham is None or not _la_dict_hang(tham):
                            ly_do.append(
                                f"{ten}(): câu INSERT casbin_rule dùng bind nhưng tham số không phải dict hằng thấy được"
                            )
        elif isinstance(nut, ast.JoinedStr):
            phan = [p.value for p in nut.values if isinstance(p, ast.Constant) and isinstance(p.value, str)]
            phan += [_chuoi(p.value, hang) for p in nut.values if isinstance(p, ast.FormattedValue)]
            if any(s and ("casbin_rule" in s.lower() or "role:" in s) for s in phan) or _co_dau_hieu_ghep(phan):
                ly_do.append("chuỗi SQL / vai ghép bằng f-string")
        elif isinstance(nut, ast.BinOp) and isinstance(nut.op, (ast.Mod, ast.Add)):
            if _co_dau_hieu_ghep([_chuoi(nut.left, hang), _chuoi(nut.right, hang)]):
                ly_do.append("chuỗi SQL / vai ghép bằng % hoặc +")
        elif isinstance(nut, ast.Constant) and isinstance(nut.value, str):
            khop = _DONG_SQL.findall(nut.value)
            for vai, doi_tuong, hanh_dong, hieu_luc in khop:
                dong.add((vai, doi_tuong, hanh_dong, hieu_luc or "allow"))
            if nut.value.count("'role:") != len(khop):
                ly_do.append("literal SQL có 'role:… không đúng khuôn một dòng 'p' (DELETE / UPDATE / dòng g / ghép)")
            if not isinstance(nc.cha.get(nut), ast.Expr) and _kiem_sql_casbin(nut.value, ly_do):
                sql_bind[id(nut)] = nut  # docstring (câu lệnh chuỗi trần) không bao giờ chạy — không canh

    for khoa_nut in sql_bind:
        if khoa_nut not in sql_bind_da_dung:
            ly_do.append("câu INSERT casbin_rule dùng bind mà không thấy lời gọi nào truyền nó cùng dict tham số")

    # Lưới cuối (Codex K5 lượt 2): mọi chuỗi hằng ``"role:…"`` phải thuộc một dòng quyền / dòng kế thừa ĐÃ ĐỌC. Một chuỗi
    # vai ở chỗ khác (khoá dict, phép so trong ``where``, đối số của dạng ghi lạ) là dấu hiệu một đường ghi bộ đọc không
    # hiểu — báo, dù các dòng khác của tệp đọc được.
    for nut in ast.walk(cay):
        if (isinstance(nut, ast.Constant) and _la_vai(nut.value) and id(nut) not in vai_da_doc
                and not isinstance(nc.cha.get(nut), ast.Expr)):
            ly_do.append(f"chuỗi hằng vai {nut.value!r} nằm ngoài mọi dòng quyền đọc được — dạng ghi bộ đọc không hiểu")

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
    # UPDATE casbin_rule — vào sổ ở lượt sửa Codex K5 (03-12). Đọc tay: upgrade ``UPDATE … SET v3='allow' WHERE ptype='p'
    # AND v3 IS NULL`` chỉ điền hiệu lực cho dòng cũ, không tạo cặp (vai, đối tượng, hành động) mới; downgrade trả NULL.
    # 6 dòng deny của role:accountant (tuple hằng + bind chứng minh được) vẫn được LV5 so mẫu — cả 6 có trong mẫu.
    "phase1_19b_backfill_casbin_eft_and_seed_deny_rules.py": "9e42bc054a0f362a6c58ecdbe1f62e49d623e9db6b26fc3115b60b42dac61963",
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

# Lượt sửa K5 (03-12): bản cũ của nguồn này gọi câu bind KHÔNG kèm dict tham số và trộn dòng 4 / 5 trường trong cùng một
# vòng ``for v0, v1, v2, v3`` (chạy thật sẽ vỡ khi unpack) — nay bộ đọc từ chối đúng hai điều ấy, nên viết lại cho đúng
# dạng chuẩn; hai dòng kỳ vọng giữ NGUYÊN.
_NGUON_SACH = '''
_OBJ = "/api/vi-du"
_POLICIES = (
    ("role:officer", _OBJ, "GET", "allow"),
)
_POLICIES_P = (
    ("p", "role:accountant", "/api/vi-du/{id}", "POST", "deny"),
)
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _POLICIES:
        conn.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"),
                     {"v0": v0, "v1": v1, "v2": v2, "v3": v3})
    for p, a, b, c, d in _POLICIES_P:
        conn.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES (:ptype, :v0, :v1, :v2, :v3)"),
                     {"ptype": p, "v0": a, "v1": b, "v2": c, "v3": d})
'''

#: Dạng dict mang BIẾN mà bộ đọc CHỨNG MINH được nguồn bind (đúng các khuôn đang có trong ``alembic/versions``) — phải
#: đọc TRỌN. Khoá bộ đọc khỏi chặt quá tay: chặt quá thì migration đúng chuẩn bị đẩy vào sổ, sổ phình, mất nghĩa.
_NGUON_BIND_CHUNG_MINH = {
    "unpack_mot_dong": '''
_POLICY = ("role:officer", "/api/a", "POST", "allow")
def upgrade():
    conn = op.get_bind()
    v0, v1, v2, v3 = _POLICY
    conn.execute(
        sa.text(
            """
            INSERT INTO casbin_rule (ptype, v0, v1, v2, v3, template_id, applied_at)
            SELECT 'p', CAST(:v0 AS VARCHAR), CAST(:v1 AS VARCHAR), CAST(:v2 AS VARCHAR), CAST(:v3 AS VARCHAR), 'x', NOW()
            WHERE NOT EXISTS (SELECT 1 FROM casbin_rule WHERE ptype='p' AND v0=CAST(:v0 AS VARCHAR))
            """
        ),
        {"v0": v0, "v1": v1, "v2": v2, "v3": v3},
    )
''',
    "ham_tro_giup_tham_so": '''
_A = (("role:manager", "/api/a", "POST", "allow"),)
_B = (("role:accountant", "/api/b", "GET", "deny"),)
_ALL = _A + _B
def _seed(conn, v0, v1, v2, v3):
    conn.execute(
        sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"),
        {"v0": v0, "v1": v1, "v2": v2, "v3": v3, "tid": "x"},
    )
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _ALL:
        _seed(conn, v0, v1, v2, v3)
''',
}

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
    # --- Lượt sửa Codex K5 (03-12): MỖI nguồn dưới đây có một dòng hằng đọc được (khớp mẫu) + đúng MỘT dạng không đọc
    # được. Bộ đọc cũ (53fe279a) đọc trọn cả mười bốn — dòng không đọc được bị bỏ qua im lặng.
    # Kịch bản Codex K5: một dict hằng khớp mẫu + một dict vai là BIẾN với quyền mẫu chưa có.
    "hon_hop_dict_vai_bien": '''
def upgrade():
    role = "role:manager"
    casbin_rule = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"),
                           sa.column("v3"))
    op.bulk_insert(casbin_rule, [
        {"ptype": "p", "v0": "role:manager", "v1": "/api/programs", "v2": "GET", "v3": "allow"},
        {"ptype": "p", "v0": role, "v1": "/api/new", "v2": "GET", "v3": "allow"},
    ])
''',
    "keyword_values_vai_bien": '''
def upgrade():
    role = "role:manager"
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    op.execute(t.insert().values(ptype="p", v0="role:manager", v1="/api/programs", v2="GET", v3="allow"))
    op.execute(t.insert().values(ptype="p", v0=role, v1="/api/new", v2="GET", v3="allow"))
''',
    "ham_tro_giup_bien": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def _seed(conn, v0, v1, v2, v3):
    conn.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"),
                 {"v0": v0, "v1": v1, "v2": v2, "v3": v3})
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _POLICIES:
        _seed(conn, v0, v1, v2, v3)
    vai = "role:manager"
    _seed(conn, vai, "/api/new", "GET", "allow")
''',
    "vong_lap_gan_lai": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _POLICIES:
        if v1 == "/api/a":
            v0 = "role:manager"
        conn.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"),
                     {"v0": v0, "v1": v1, "v2": v2, "v3": v3})
''',
    "hang_module_bi_che": '''
_VAI = "role:officer"
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    _VAI = "role:manager"
    op.bulk_insert(casbin_table, [{"ptype": "p", "v0": _VAI, "v1": "/api/new", "v2": "GET", "v3": "allow"}])
''',
    "bind_tham_so_khong_phai_dict": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
_SQL = "INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"
def upgrade():
    conn = op.get_bind()
    for tham_so in lay_tham_so():
        conn.execute(sa.text(_SQL), tham_so)
''',
    "sql_bind_ten_la": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _POLICIES:
        conn.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :r, :o, :a, :e)"),
                     {"r": v0, "o": v1, "a": v2, "e": v3})
''',
    "sql_tron_hang_bind": '''
_POLICIES = (("role:accountant", "/api/a", "GET"),)
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2 in _POLICIES:
        conn.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, 'deny')"),
                     {"v0": v0, "v1": v1, "v2": v2})
''',
    "sql_update": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    op.execute("UPDATE casbin_rule SET v1 = '/api/moi' WHERE v1 = '/api/a'")
''',
    "sql_insert_select_sao_chep": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    op.execute("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) SELECT ptype, v0, '/api/moi', v2, v3 FROM casbin_rule "
               "WHERE v1 = '/api/a'")
''',
    "api_casbin_vi_tri": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
async def them(enforcer, vai):
    await enforcer.add_policy(vai, "/api/new", "GET")
''',
    "day_ten_cot_zip": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
_COT = ("v0", "v1", "v2", "v3")
def upgrade():
    op.bulk_insert(casbin_table, [dict(zip(_COT, d)) for d in lay_dong()])
''',
    "gan_khoa_qua_chi_so": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    dong = {"tid": "x"}
    dong["v0"] = lay_vai()
    op.bulk_insert(casbin_table, [dong])
''',
    "dict_trai_khoa": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
_GOC = {"ptype": "p", "v1": "/api/new", "v2": "GET", "v3": "allow"}
def upgrade():
    op.bulk_insert(casbin_table, [{**_GOC, "v0": lay_vai()}])
''',
    # --- Lượt sửa Codex K5 lượt 2 (03-12): MỖI nguồn có dòng hằng đọc được (``_A`` / ``_B`` / ``_POLICIES``) + đúng MỘT
    # dạng không đọc được. Bộ đọc ``a16faef3`` đọc TRỌN cả mười một nguồn dưới đây (đo bằng Python thuần).
    # SỬA 1 — mỗi trường bind chứng minh được RIÊNG, nhưng dòng ghi ra ghép từ HAI đích: "vai của _B, đối tượng của _A"
    # = ``role:manager /api/a GET`` — không có trong dãy nào (và không có trong mẫu).
    "cung_dich_hai_vong_long": '''
_A = (("role:officer", "/api/a", "GET", "allow"),)
_B = (("role:manager", "/api/programs", "GET", "allow"),)
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _A:
        for w0, w1, w2, w3 in _B:
            conn.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"),
                         {"v0": w0, "v1": v1, "v2": v2, "v3": v3})
''',
    # Biến của vòng TRƯỚC còn sống sau vòng (Python không giới hạn phạm vi biến vòng lặp).
    "cung_dich_hai_vong_noi_tiep": '''
_A = (("role:officer", "/api/a", "GET", "allow"),)
_B = (("role:manager", "/api/programs", "GET", "allow"),)
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _A:
        conn.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"),
                     {"v0": v0, "v1": v1, "v2": v2, "v3": v3})
    for w0, w1, w2, w3 in _B:
        conn.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"),
                     {"v0": w0, "v1": v1, "v2": w2, "v3": w3})
''',
    # Hàm trợ giúp: mỗi tham số, xét riêng, mọi lời gọi đều truyền tên đúng vị trí — nhưng trong CÙNG một lời gọi, vai
    # đến từ _B còn đối tượng từ _A.
    "cung_dich_ham_tro_giup": '''
_A = (("role:officer", "/api/a", "GET", "allow"),)
_B = (("role:manager", "/api/programs", "GET", "allow"),)
def _seed(conn, v0, v1, v2, v3):
    conn.execute(sa.text("INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"),
                 {"v0": v0, "v1": v1, "v2": v2, "v3": v3})
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _A:
        for w0, w1, w2, w3 in _B:
            _seed(conn, w0, v1, v2, v3)
''',
    # SỬA 2 — dạng Core SQLAlchemy: lật deny → allow mà không có câu SQL nào.
    "core_update": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("v1"), sa.column("v3"))
    op.execute(t.update().where(t.c.v1 == "/api/x").values(v3="allow"))
''',
    "core_delete": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("v1"), sa.column("v3"))
    op.execute(t.delete().where(t.c.v3 == "deny"))
''',
    "core_values_vi_tri": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    for vai, doi_tuong in lay_cap():
        op.execute(t.insert().values(("p", vai, doi_tuong, "GET", "allow")))
''',
    "core_from_select": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    nguon = sa.table("quyen_cu", sa.column("a"), sa.column("b"), sa.column("c"), sa.column("d"), sa.column("e"))
    op.execute(t.insert().from_select([t.c.ptype, t.c.v0, t.c.v1, t.c.v2, t.c.v3],
                                      sa.select(nguon.c.a, nguon.c.b, nguon.c.c, nguon.c.d, nguon.c.e)))
''',
    # ``sa.literal(<biến>)`` — chép cùng khuôn from_select (ca trên canh from_select; ca này canh riêng phép bắt literal).
    "core_literal_bien": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    vai = lay_vai()
    op.execute(t.insert().from_select([t.c.ptype, t.c.v0, t.c.v1, t.c.v2, t.c.v3],
                                      sa.select(sa.literal("p"), sa.literal(vai), sa.literal("/api/new"),
                                                sa.literal("GET"), sa.literal("allow"))))
''',
    # Tên bảng có schema / ngoặc kép, tên cột trong ngoặc kép — regex cũ không nhận ⇒ câu bind tên lạ lọt.
    "bang_tien_to_schema": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _POLICIES:
        conn.execute(sa.text("INSERT INTO public.casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :r, :o, :a, :e)"),
                     {"r": v0, "o": v1, "a": v2, "e": v3})
''',
    "bang_ngoac_kep": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _POLICIES:
        conn.execute(sa.text('INSERT INTO "casbin_rule" (ptype, v0, v1, v2, v3) VALUES (\\'p\\', :r, :o, :a, :e)'),
                     {"r": v0, "o": v1, "a": v2, "e": v3})
''',
    "cot_ngoac_kep": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    conn = op.get_bind()
    for v0, v1, v2, v3 in _POLICIES:
        conn.execute(sa.text('INSERT INTO casbin_rule ("ptype", "v0", "v1", "v2", "v3") VALUES (\\'p\\', :r, :o, :a, :e)'),
                     {"r": v0, "o": v1, "a": v2, "e": v3})
''',
    "update_tien_to_schema": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    op.execute("UPDATE public.casbin_rule SET v3 = 'allow' WHERE v1 = '/api/x'")
''',
    # Lưới cuối: chuỗi vai làm KHOÁ dict, đi qua một hàm lạ — không dạng nào ở trên nhận ra.
    "vai_hang_ngoai_dong": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
_QUYEN = {"role:manager": [("/api/new", "GET", "allow")]}
def upgrade():
    op.bulk_insert(casbin_table, dung_dong(_QUYEN))
''',
    # --- Lượt sửa Codex lượt 3 (K1, 04-12): ÁNH XẠ ĐỘNG. MỖI nguồn có dòng hằng đọc được (khớp mẫu) + đúng MỘT nguồn ánh xạ
    # dựng động trên đường ghi. Bộ đọc ``c7c45aae`` đọc TRỌN cả mười một nguồn dưới đây (đo bằng Python thuần).
    # Kịch bản Codex (hỗn hợp): một dòng hằng hợp lệ + ``op.bulk_insert(t, [dict(**lay_dong())])``, t là bảng Casbin.
    "anh_xa_dong_dict_sao_sao": '''
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    op.bulk_insert(t, [{"ptype": "p", "v0": "role:manager", "v1": "/api/programs", "v2": "GET", "v3": "allow"}])
    op.bulk_insert(t, [dict(**lay_dong())])
''',
    "anh_xa_dong_dict_mo_rong": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    op.bulk_insert(t, [{**lay_dong()}])
''',
    "anh_xa_dong_dict_vi_tri": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    op.bulk_insert(t, [dict(lay_cap())])
''',
    # ``dict(zip(...))`` với dãy tên cột KHÔNG literal (``day_ten_cot_zip`` canh dãy tên cột literal — dạng này lọt nó).
    "anh_xa_dong_dict_zip": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    op.bulk_insert(t, [dict(zip(lay_cot(), d)) for d in lay_dong()])
''',
    "anh_xa_dong_loi_goi": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    op.bulk_insert(t, lay_cac_dong())
''',
    # Lời gọi trả dòng đi qua một biến cục bộ — đối số ghi chỉ là một tên.
    "anh_xa_dong_qua_bien": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    dong = lay_dong()
    op.bulk_insert(t, [dong])
''',
    "anh_xa_dong_dict_comp": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    op.bulk_insert(t, [{k: v for k, v in lay_cap()}])
''',
    "anh_xa_dong_execute_core": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    conn = op.get_bind()
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    conn.execute(t.insert(), [lay_dong()])
''',
    # Hàm trợ giúp ghi tham số của nó; lời gọi truyền vào một lời gọi trả dòng.
    "anh_xa_dong_tham_so_ham": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def _ghi(conn, t, dong):
    conn.execute(t.insert(), [dong])
def upgrade():
    conn = op.get_bind()
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    _ghi(conn, t, lay_dong())
''',
    # ``**`` NGOÀI đường ghi nhìn thấy được (dãy sửa tại chỗ bằng ``append`` — đối số ghi chỉ là ``[]``): chốt ``**`` ở
    # ``_doc_anh_xa`` (ánh xạ không khoá casbin nào không còn thoát sớm im lặng) là phép bắt duy nhất.
    "sao_sao_ngoai_duong_ghi": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    cac_dong = []
    cac_dong.append(dict(**lay_dong()))
    op.bulk_insert(t, cac_dong)
''',
    # ``{**x}`` làm dict tham số của câu INSERT bind — ``_la_dict_hang`` cũ nhận nó là "dict hằng".
    "bind_dict_mo_rong": '''
_POLICIES = (("role:officer", "/api/a", "GET", "allow"),)
_SQL = "INSERT INTO casbin_rule (ptype, v0, v1, v2, v3) VALUES ('p', :v0, :v1, :v2, :v3)"
def upgrade():
    conn = op.get_bind()
    conn.execute(sa.text(_SQL), {**lay_dong()})
''',
    # --- Lượt sửa Codex lượt 4 (04-12). MỖI nguồn có một dòng hằng đọc được (khớp mẫu) + đúng MỘT dạng không đọc được.
    # Bộ đọc ``4fe7ec81`` đọc TRỌN cả các nguồn dưới đây (đo bằng Python thuần).
    # SỬA 1 — kịch bản Codex: dãy CẤP MODULE chứa lời gọi; đối số ghi chỉ là tên dãy (``nc.day`` nhận nó, nhánh tên trả
    # ``None`` không xét phần tử).
    "anh_xa_dong_day_module": '''
_ROWS = [lay_dong()]
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    op.bulk_insert(t, [{"ptype": "p", "v0": "role:manager", "v1": "/api/programs", "v2": "GET", "v3": "allow"}])
    op.bulk_insert(t, _ROWS)
''',
    # SỬA 2 — ``.values`` nối tiếp mà một lần theo VỊ TRÍ (bộ hằng — bộ đọc đọc nó là một dòng) rồi ghi đè ``v1``: không
    # tính được dòng cuối (ánh xạ vị trí → cột thuộc bảng lúc chạy) ⇒ không đọc trọn.
    "core_values_noi_tiep_vi_tri": '''
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    op.execute(t.insert().values(("p", "role:manager", "/api/programs", "GET", "allow")).values(v1="/api/ngoai-mau"))
''',
    # SỬA 2, rà §6 (chỗ thoát "thiếu v0" của ``_doc_anh_xa``): câu Core dựng ở một biến, ghi đè ``v1`` qua biến ấy — không
    # còn là chuỗi phương thức liền nên không ghép được; lần ``.values`` sau thiếu ``v0``.
    "core_values_ghi_de_qua_bien": '''
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    lenh = t.insert().values(ptype="p", v0="role:manager", v1="/api/programs", v2="GET", v3="allow")
    op.execute(lenh.values(v1="/api/ngoai-mau"))
''',
    # SỬA 2, rà §6 (đường anh em của ghi đè từng trường): dòng ORM dựng bằng keyword hằng rồi gán lại thuộc tính.
    "gan_thuoc_tinh_cot": '''
def upgrade():
    phien = Session(bind=op.get_bind())
    dong = CasbinRule(ptype="p", v0="role:manager", v1="/api/programs", v2="GET", v3="allow")
    dong.v1 = "/api/ngoai-mau"
    phien.add(dong)
    phien.commit()
''',
    # K3 nợ (Codex lượt 4): hàm trợ giúp ghi tham số của nó; lời gọi ĐẦU truyền dict hằng khớp mẫu, lời gọi SAU truyền
    # lời gọi trả dòng — phải xét MỌI lời gọi (``anh_xa_dong_tham_so_ham`` chỉ có một lời gọi, không khoá điều này).
    "anh_xa_dong_tham_so_ham_nhieu_loi_goi": '''
def _ghi(conn, t, dong):
    conn.execute(t.insert(), [dong])
def upgrade():
    conn = op.get_bind()
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    _ghi(conn, t, {"ptype": "p", "v0": "role:manager", "v1": "/api/programs", "v2": "GET", "v3": "allow"})
    _ghi(conn, t, lay_dong())
''',
}

#: SỬA 2 (Codex lượt 4) — kịch bản Codex: INSERT Core gán đủ một dòng hằng KHỚP MẪU rồi nối ``.values(v1=…)`` ghi đè đối
#: tượng. Đọc được (ghép theo thứ tự) — dòng ghi thật là dòng CUỐI, NGOÀI mẫu ⇒ LV5 phải đỏ.
_NGUON_VALUES_NOI_TIEP = '''
def upgrade():
    t = sa.table("casbin_rule", sa.column("ptype"), sa.column("v0"), sa.column("v1"), sa.column("v2"), sa.column("v3"))
    op.execute(
        t.insert()
        .values(ptype="p", v0="role:manager", v1="/api/programs", v2="GET", v3="allow")
        .values(v1="/api/ngoai-mau")
    )
'''

#: Đoạn lý do MONG ĐỢI của từng dạng (Codex K5 lượt 2, SỬA 3). Ca khẳng định ĐÚNG lý do của dạng ấy, không chỉ "có lý
#: do": một nguồn có thể còn bị báo vì lý do KHÁC (lưới chuỗi vai, "0 dòng", …) trong khi phép bắt riêng của dạng đã mất
#: — khi đó ca vẫn phải ĐỎ. Dạng mới không có mục ở đây ⇒ KeyError ⇒ ĐỎ.
_LY_DO_MONG_DOI = {
    "f_string": "ghép bằng f-string",
    "tich_cheo_vai": "danh sách vai trần",
    "ham_nhan_vai": "gọi hàm với vai làm đối số",
    "khong_dong_nao": "không đọc ra dòng quyền nào",
    "sql_delete_vai": "không đúng khuôn một dòng 'p'",
    "hon_hop_dict_vai_bien": "trường v0 = role không phải hằng và không chứng minh được nguồn bind",
    "keyword_values_vai_bien": "trường v0 = role không phải hằng và không chứng minh được nguồn bind",
    "ham_tro_giup_bien": "trường v0 = v0 không phải hằng và không chứng minh được nguồn bind",
    "vong_lap_gan_lai": "trường v0 = v0 không phải hằng và không chứng minh được nguồn bind",
    "hang_module_bi_che": "trường v0 = _VAI không phải hằng và không chứng minh được nguồn bind",
    "bind_tham_so_khong_phai_dict": "dùng bind nhưng tham số không phải dict hằng thấy được",
    "sql_bind_ten_la": "INSERT casbin_rule: cột v0 nhận ':r'",
    "sql_tron_hang_bind": "INSERT casbin_rule trộn hằng và bind",
    "sql_update": "UPDATE casbin_rule",
    "sql_insert_select_sao_chep": "INSERT casbin_rule: cột v0 nhận 'v0'",
    "api_casbin_vi_tri": "gọi API Casbin add_policy() theo vị trí",
    "day_ten_cot_zip": "dãy tên cột casbin_rule",
    "gan_khoa_qua_chi_so": "gán khoá 'v0' qua chỉ số",
    "dict_trai_khoa": "``**`` / khoá không phải hằng",
    "cung_dich_hai_vong_long": "không cùng một đích for / unpack",
    "cung_dich_hai_vong_noi_tiep": "không cùng một đích for / unpack",
    "cung_dich_ham_tro_giup": "không cùng một đích for / unpack",
    "core_update": "update() dạng Core SQLAlchemy",
    "core_delete": "delete() dạng Core SQLAlchemy",
    "core_values_vi_tri": "values() có đối số vị trí mang trường không phải hằng",
    "core_from_select": "from_select(...) dạng Core",
    "core_literal_bien": "literal(<biến>)",
    "bang_tien_to_schema": "INSERT casbin_rule: cột v0 nhận ':r'",
    "bang_ngoac_kep": "INSERT casbin_rule: cột v0 nhận ':r'",
    "cot_ngoac_kep": "INSERT casbin_rule: cột v0 nhận ':r'",
    "update_tien_to_schema": "UPDATE casbin_rule",
    "vai_hang_ngoai_dong": "chuỗi hằng vai 'role:manager' nằm ngoài mọi dòng quyền đọc được",
    "anh_xa_dong_dict_sao_sao": "ánh xạ động trên đường ghi bulk_insert(): dict(**…)",
    "anh_xa_dong_dict_mo_rong": "ánh xạ động trên đường ghi bulk_insert(): {**…}",
    "anh_xa_dong_dict_vi_tri": "ánh xạ động trên đường ghi bulk_insert(): dict(<đối số vị trí>)",
    "anh_xa_dong_dict_zip": "ánh xạ động trên đường ghi bulk_insert(): dict(<đối số vị trí>)",
    "anh_xa_dong_loi_goi": "ánh xạ động trên đường ghi bulk_insert(): lời gọi lay_cac_dong()",
    "anh_xa_dong_qua_bien": "ánh xạ động trên đường ghi bulk_insert(): lời gọi lay_dong()",
    "anh_xa_dong_dict_comp": "ánh xạ động trên đường ghi bulk_insert(): dict comprehension",
    "anh_xa_dong_execute_core": "ánh xạ động trên đường ghi execute(): lời gọi lay_dong()",
    "anh_xa_dong_tham_so_ham": "ánh xạ động trên đường ghi execute(): lời gọi lay_dong()",
    "sao_sao_ngoai_duong_ghi": "có ``**`` mà không thấy khoá casbin nào",
    "bind_dict_mo_rong": "execute(): câu INSERT casbin_rule dùng bind nhưng tham số không phải dict hằng thấy được",
    "anh_xa_dong_day_module": "ánh xạ động trên đường ghi bulk_insert(): lời gọi lay_dong()",
    "core_values_noi_tiep_vi_tri": "values() nối tiếp nhiều lần mà một lần có đối số vị trí",
    "core_values_ghi_de_qua_bien": "values() ghi ['v1'] mà không có v0",
    "gan_thuoc_tinh_cot": "gán thuộc tính .v1",
    "anh_xa_dong_tham_so_ham_nhieu_loi_goi": "ánh xạ động trên đường ghi execute(): lời gọi lay_dong()",
}


def test_bo_doc_doc_trong_dang_chuan():
    dong, ly_do = doc_quyen_migration(_NGUON_SACH)
    assert ly_do == []
    assert dong == {
        ("role:officer", "/api/vi-du", "GET", "allow"),
        ("role:accountant", "/api/vi-du/{id}", "POST", "deny"),
    }


@pytest.mark.parametrize("kieu", sorted(_NGUON_BIND_CHUNG_MINH))
def test_bo_doc_doc_trong_dict_bind_chung_minh_duoc(kieu):
    _, ly_do = doc_quyen_migration(_NGUON_BIND_CHUNG_MINH[kieu])
    assert ly_do == [], f"dạng chuẩn {kieu} bị báo KHÔNG đọc trọn: {ly_do}"


def test_bo_doc_doc_literal_sql():
    dong, ly_do = doc_quyen_migration(_NGUON_SQL_LITERAL)
    assert ly_do == []
    assert dong == {("role:manager", "/api/x", "GET", "allow")}


@pytest.mark.parametrize("kieu", sorted(_NGUON_KHONG_DOC_DUOC))
def test_bo_doc_bao_dang_khong_doc_duoc(kieu):
    _, ly_do = doc_quyen_migration(_NGUON_KHONG_DOC_DUOC[kieu])
    doan = _LY_DO_MONG_DOI[kieu]
    assert any(doan in l for l in ly_do), f"dạng {kieu} phải bị báo với lý do chứa {doan!r}; nhận: {ly_do}"


@pytest.mark.parametrize("kieu", sorted(_NGUON_KHONG_DOC_DUOC))
def test_tep_moi_khong_doc_duoc_va_khong_trong_so_thi_do(kieu):
    """Biến thể "bỏ qua im lặng tệp không đọc được" phải làm ca này ĐỎ — và thông báo đỏ phải nêu ĐÚNG lý do của dạng."""
    nguon = _NGUON_KHONG_DOC_DUOC[kieu]
    loi = kiem_tep("zz_moi_khong_trong_so.py", nguon, sha_noi_dung(nguon.encode()), {})
    doan = _LY_DO_MONG_DOI[kieu]
    assert len(loi) == 1 and "KHÔNG đọc trọn" in loi[0] and doan in loi[0], loi


def test_bo_doc_values_noi_tiep_ghi_nhan_dong_cuoi():
    """SỬA 2 (Codex lượt 4): bộ đọc ghi nhận dòng CUỐI sau mọi lần ``.values`` (không phải dòng của lần đầu) — và LV5 đỏ
    vì dòng ấy không có trong mẫu."""
    dong, ly_do = doc_quyen_migration(_NGUON_VALUES_NOI_TIEP)
    cuoi = ("role:manager", "/api/ngoai-mau", "GET", "allow")
    assert ly_do == [], ly_do
    assert dong == {cuoi}, f"bộ đọc phải ghi nhận ĐÚNG dòng cuối sau ghi đè, nhận {dong}"
    assert kiem_dong("m.py", cuoi, tap_mau(), LICH_SU_DA_GO), "dòng cuối ngoài mẫu mà LV5 không báo"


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
