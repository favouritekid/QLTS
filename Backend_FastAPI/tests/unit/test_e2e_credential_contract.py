# tests/unit/test_e2e_credential_contract.py
# -*- coding: utf-8 -*-
"""Khoá tài khoản E2E: workflow ↔ consumer ↔ workbook seed phải nói CÙNG một thứ.

Vì sao tệp này tồn tại — sự cố nightly run ``34092354121`` (SHA ``d91b8c32``):
cả **sáu** suite E2E đỏ, 0 tín hiệu test, chỉ vì ba nguồn nói ba giọng.

* Workflow chỉ khai ``TEST_USERNAME`` / ``TEST_PASSWORD``.
* Mọi spec workflow lại đọc ``E2E_ADMIN_*`` / ``E2E_OFFICER_*``.
* Thiếu biến ⇒ spec rơi về literal cứng: ``admin`` / ``Admin@12345`` (mật khẩu
  SAI — seed là ``Admin@123``) và ``vothuhien`` / ``@Matkhau123!`` (tài khoản
  KHÔNG TỒN TẠI — officer thật là ``vothithuthuhien``).

Hai chuỗi 401 ấy kích ``ACCOUNT_LOCKOUT_MAX_ATTEMPTS=5`` ⇒ khoá 15 phút ⇒ 429 ⇒
``loginViaAPI`` retry 65s × 3. Suite ``finance`` đốt 652 giây để không đo được gì.

⚠️ **TỆP NÀY KHÔNG ĐƯỢC PHÉP SKIP.** Nó là hợp đồng xác thực; nếu nguồn chuẩn
(workbook), tệp cấu hình (workflow), thư mục consumer, hay thư viện đọc workbook
biến mất, phép kiểm phải **ĐỎ**, không được biến thành ``skipped``. GitHub coi
check ``skipped`` là thành công — một hợp đồng tự tan thành skip đúng lúc nguồn
chuẩn của nó mất là fail-open, đúng lớp lỗi mà PR này sinh ra để đóng. Vì vậy ở
đây **không có** ``pytest.skip`` và **không có** ``importorskip``.

Các bất biến được tách thành ca riêng — gộp lại thì phép kiểm vẫn xanh khi vài
cái đã hỏng:

* **C1**  mọi biến credential mà consumer ĐỌC đều phải được workflow KHAI
  (trừ biến có ``test.skip`` bảo vệ — tính bằng mã, không liệt kê tay);
* **C1b** tên biến ``E2E_*`` phải theo lược đồ — bắt ca *sai tên*, thứ C1 mù;
* **C2**  workflow phải khai ĐỦ TÁM khoá, và mỗi giá trị phải BẰNG đúng hàng
  workbook, ghép theo vai;
* **C3**  literal fallback phải ghép ĐÚNG CẶP username↔password của cùng một
  hàng workbook — không chỉ "có mặt đâu đó";
* **MANAGER** phải được khai, nếu không ca IDOR skip thành xanh giả.
* **MFA runtime** phải sinh secret tạm, bootstrap đúng hai vai đặc quyền, hoàn
  tất challenge, rồi đi qua một route Casbin — ``/login`` 200 là chưa đủ.
"""
import ast
import base64
import configparser
import importlib.util
import inspect
import os
import pathlib
import posixpath
import re
import textwrap
import time
from typing import NamedTuple, Optional

import openpyxl  # KHÔNG importorskip: thiếu nó là hợp đồng hỏng, phải ĐỎ.
import pytest
import yaml  # PyYAML ở requirements.txt; cũng KHÔNG importorskip (quét workflow là một bất biến, thiếu ⇒ ĐỎ).

pytestmark = pytest.mark.unit


def _goc_repo() -> pathlib.Path:
    for cha in pathlib.Path(__file__).resolve().parents:
        if (cha / ".github" / "workflows").is_dir():
            return cha
    raise AssertionError(
        "không tìm được gốc repo (thư mục chứa .github/workflows). Hợp đồng "
        "credential KHÔNG được skip khi thiếu — nó phải đỏ.")


GOC = _goc_repo()

DUONG_WF = GOC / ".github" / "workflows" / "nightly-regression.yml"
DUONG_MFA_GATE = GOC / ".github" / "scripts" / "nightly_mfa_gate.py"
DUONG_XLSX = GOC / "Backend_FastAPI" / "seed_data_template.xlsx"
DUONG_POLICY_TEMPLATES = (
    GOC / "Backend_FastAPI" / "app" / "casbin_config" / "policy_templates.py"
)
THU_MUC_E2E = GOC / "frontend" / "src" / "test" / "e2e"

#: ``auth.setup.ts`` nằm trong tập consumer vì project ``chromium`` khai
#: ``dependencies: ['setup']`` — nó là đường tạo ``storageState`` cho mọi spec
#: dùng project ấy. Bỏ sót nó thì hợp đồng không canh chính đường đăng nhập
#: DUY NHẤT đã hoạt động trong run 34092354121.
CONSUMER_NGOAI_SPEC = ("auth.setup.ts",)

MAU_BIEN = re.compile(
    r"\bE2E_[A-Z]+_(?:USERNAME|PASSWORD|TOTP_SECRET)\b|"
    r"\bTEST_(?:USERNAME|PASSWORD)\b"
)

#: Tám khoá BẮT BUỘC. Danh sách đóng và tường minh: nếu chỉ kiểm "khoá nào có
#: mặt thì phải đúng", xoá cả cụm ``TEST_*`` vẫn xanh.
KHOA_BAT_BUOC = (
    "E2E_ADMIN_USERNAME", "E2E_ADMIN_PASSWORD",
    "E2E_OFFICER_USERNAME", "E2E_OFFICER_PASSWORD",
    "E2E_MANAGER_USERNAME", "E2E_MANAGER_PASSWORD",
    "E2E_ACCOUNTANT_USERNAME", "E2E_ACCOUNTANT_PASSWORD",
    "TEST_USERNAME", "TEST_PASSWORD",
)

#: ``(khoá username, khoá password)`` → vai trò trong cột ``vai_tro``.
#: ``TEST_*`` trỏ officer vì ``auth.setup.ts`` đăng nhập bằng tài khoản officer.
CAP_THEO_VAI = {
    ("E2E_ADMIN_USERNAME", "E2E_ADMIN_PASSWORD"): "admin",
    ("E2E_OFFICER_USERNAME", "E2E_OFFICER_PASSWORD"): "officer",
    ("E2E_MANAGER_USERNAME", "E2E_MANAGER_PASSWORD"): "manager",
    ("E2E_ACCOUNTANT_USERNAME", "E2E_ACCOUNTANT_PASSWORD"): "accountant",
    ("TEST_USERNAME", "TEST_PASSWORD"): "officer",
}

#: Cặp hằng trong consumer: hằng username ↔ hằng password của cùng một vai,
#: **và vai trò mà hàng workbook ấy PHẢI có**.
#:
#: Vai trò là phần thứ ba, không phải trang trí: một cặp username/password
#: "đăng nhập được" chưa chứng minh gì về QUYỀN. Đổi cả cặp fallback của ADMIN
#: sang một cặp officer hợp lệ thì đăng nhập vẫn 200, C3 vẫn xanh, mà spec chạy
#: kịch bản admin dưới quyền officer — hoặc 403 hàng loạt, hoặc tệ hơn: khẳng
#: định về quyền được đo trên sai chủ thể. ``CTV`` không có trong seed nên để
#: ``None`` (fallback của nó là chuỗi rỗng, đã được ``test.skip`` bảo vệ).
VAI_CUA_TIEN_TO = {"ADMIN": "admin", "OFFICER": "officer", "MANAGER": "manager",
                   "ACCOUNTANT": "accountant", "CTV": None}
TIEN_TO_HANG = tuple(VAI_CUA_TIEN_TO)

#: ``auth.setup.ts`` dùng cặp hằng không mang tiền tố vai; nó đăng nhập bằng
#: tài khoản OFFICER để dựng ``storageState``.
VAI_CUA_SETUP = "officer"

HAU_TO_HOP_LE = ("USERNAME", "PASSWORD", "TOTP_SECRET", "MFA_CODE")
BIEN_E2E_KHAC_CHO_PHEP = {"E2E_API_URL"}
VAI_HOP_LE = ("ADMIN", "OFFICER", "MANAGER", "ACCOUNTANT", "CTV")


def _phai_ton_tai(p: pathlib.Path, mo_ta: str) -> pathlib.Path:
    assert p.exists(), (
        f"thiếu {mo_ta}: {p}\n"
        "Hợp đồng credential phải ĐỎ khi nguồn chuẩn biến mất — skip ở đây là "
        "fail-open, vì GitHub coi check `skipped` là thành công.")
    return p


class _Phien:
    """Một context ``async with AsyncSessionLocal() as <alias>:`` trong AST."""

    __slots__ = ("alias", "node", "ket_thuc")

    def __init__(self, alias: str, node: ast.AsyncWith):
        self.alias = alias
        self.node = node
        self.ket_thuc = max(
            getattr(con, "end_lineno", node.lineno) or node.lineno
            for con in ast.walk(node)
        )


TEN_HAM_BOOTSTRAP = "bootstrap_runtime_mfa"


def _la_phien(node: ast.AST) -> "_Phien | None":
    """``AsyncWith`` mở ``AsyncSessionLocal() as <tên>`` → ``_Phien``, else None."""
    if not isinstance(node, ast.AsyncWith):
        return None
    for item in node.items:
        goi = item.context_expr
        if (
            isinstance(goi, ast.Call)
            and isinstance(goi.func, ast.Name)
            and goi.func.id == "AsyncSessionLocal"
            and isinstance(item.optional_vars, ast.Name)
        ):
            return _Phien(item.optional_vars.id, node)
    return None


def _ham_bootstrap() -> ast.AsyncFunctionDef:
    """Đúng hàm ``bootstrap_runtime_mfa`` — KHÔNG quét cả module.

    Quét cả module thì một `AsyncSessionLocal` ở hàm khác cũng tính, và phép
    "đúng hai phiên" hoá ra đếm nhầm chỗ.
    """
    nguon = _phai_ton_tai(DUONG_MFA_GATE, "script cổng MFA nightly").read_text(
        encoding="utf-8"
    )
    ham = [
        n
        for n in ast.parse(nguon).body
        if isinstance(n, ast.AsyncFunctionDef) and n.name == TEN_HAM_BOOTSTRAP
    ]
    assert len(ham) == 1, "cần đúng một `async def %s`, thấy %d" % (
        TEN_HAM_BOOTSTRAP,
        len(ham),
    )
    return ham[0]


def _ham_theo_ten(ten: tuple[str, ...]) -> dict[str, ast.AST]:
    """``{tên: node}`` cho các hàm cấp module của script cổng."""
    nguon = _phai_ton_tai(DUONG_MFA_GATE, "script cổng MFA nightly").read_text(
        encoding="utf-8"
    )
    ra = {
        n.name: n
        for n in ast.parse(nguon).body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in ten
    }
    thieu = sorted(set(ten) - set(ra))
    assert not thieu, "script cổng thiếu hàm: %s" % thieu
    return ra


def _hai_phien_bootstrap() -> tuple["_Phien", "_Phien"]:
    """``(phiên ghi, phiên kiểm)`` — SIBLING TRỰC TIẾP trong `try` ngoài cùng.

    Ràng buộc "sibling trực tiếp" là phần chịu lực: nếu chỉ dùng ``ast.walk``
    thì một khối verification bọc trong ``if False:`` vẫn được tính, dù nó
    KHÔNG BAO GIỜ chạy. Đứng đúng trong ``outer_try.body`` là bằng chứng nó
    nằm trên đường thi hành thật.
    """
    fn = _ham_bootstrap()

    # `try` NGOÀI THẬT = `try` cấp cao nhất chứa trực tiếp các phiên DB.
    # Hàm còn một `try` khác (kiểm khoá Fernet) nên "đúng một try" là sai mốc;
    # đó là loại mốc xanh/đỏ vì lý do không liên quan.
    ung_vien = [
        n
        for n in fn.body
        if isinstance(n, ast.Try) and any(_la_phien(c) is not None for c in n.body)
    ]
    assert len(ung_vien) == 1, (
        "cần ĐÚNG một `try` cấp cao nhất chứa các phiên DB trong %s, thấy %d"
        % (TEN_HAM_BOOTSTRAP, len(ung_vien))
    )
    outer = ung_vien[0]
    assert outer.finalbody, (
        "`try` bọc hai phiên phải có `finally` — dọn Redis phải phủ MỌI đường "
        "lỗi của cả hai phiên, kể cả đường ném ra từ phiên kiểm."
    )

    sibling = [p for p in (_la_phien(n) for n in outer.body) if p is not None]
    assert len(sibling) == 2, (
        "cần ĐÚNG hai `async with AsyncSessionLocal()` là câu lệnh CON TRỰC TIẾP "
        "của `try` ngoài; thấy %d: %s. Một khối lồng trong `if`/`for`/nhánh chết "
        "KHÔNG được tính."
        % (len(sibling), [(p.alias, p.node.lineno) for p in sibling])
    )
    ghi, kiem = sibling
    assert ghi.node.lineno < kiem.node.lineno, "phiên ghi phải đứng TRƯỚC phiên kiểm"

    # Không được có phiên thứ ba ở BẤT KỲ đâu trong hàm — kể cả nhánh chết.
    tat_ca = [p for p in (_la_phien(n) for n in ast.walk(fn)) if p is not None]
    assert len(tat_ca) == 2, (
        "hàm mở %d context AsyncSessionLocal, chỉ được đúng 2: %s"
        % (len(tat_ca), [(p.alias, p.node.lineno) for p in tat_ca])
    )
    return ghi, kiem


def _la_await_commit(node: ast.AST, alias: str) -> bool:
    """``await <alias>.commit()`` — KHÔNG đối số, KHÔNG keyword, đúng chủ thể.

    Ba dạng phải bị loại: ``db.commit`` (không gọi), ``await x.commit()`` với
    ``x`` khác, và ``await db.commit(<gì đó>)``.
    """
    if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Await):
        return False
    goi = node.value.value
    return (
        isinstance(goi, ast.Call)
        and not goi.args
        and not goi.keywords
        and isinstance(goi.func, ast.Attribute)
        and goi.func.attr == "commit"
        and isinstance(goi.func.value, ast.Name)
        and goi.func.value.id == alias
    )


def _alias_cua_execute(node: ast.AST) -> set[str]:
    """Tên biến mà ``.execute(...)`` được gọi lên, trong một cây con."""
    ra: set[str] = set()
    for n in ast.walk(node):
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "execute"
            and isinstance(n.func.value, ast.Name)
        ):
            ra.add(n.func.value.id)
    return ra


def _system_roles_san_pham() -> list[str]:
    """Tên sáu vai hệ thống, đọc TỪ SẢN PHẨM bằng AST.

    Đọc bằng AST chứ không ``import``: `policy_templates.py` kéo theo cả chuỗi
    cấu hình của ứng dụng, còn hợp đồng này phải chạy được ở lát unit trần.
    Và không chép tay danh sách: chép tay thì khi sản phẩm thêm/bớt một vai,
    cổng nightly vẫn khai đúng sáu tên cũ và không ai thấy.
    """
    nguon = _phai_ton_tai(
        DUONG_POLICY_TEMPLATES, "policy_templates.py của sản phẩm"
    ).read_text(encoding="utf-8")
    for node in ast.parse(nguon).body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(
            isinstance(dich, ast.Name) and dich.id == "SYSTEM_ROLES"
            for dich in node.targets
        ):
            continue
        gia_tri = ast.literal_eval(node.value)
        return [muc["name"] for muc in gia_tri]
    raise AssertionError("không tìm thấy `SYSTEM_ROLES` trong policy_templates.py")


def _ket_qua_sync_day_du(mfa_gate, **ghi_de) -> dict:
    """Map ``results`` HỢP LỆ cho cả sáu vai; ``ghi_de`` thay từng vai một.

    Mọi ca fail-closed dưới đây xuất phát từ map này và chỉ đổi ĐÚNG MỘT vai —
    nếu ca kiểm tự dựng một map thiếu vai thì nó đỏ vì lý do khác với lý do
    đang được canh.
    """
    ra = {"role:admin": {"skipped": True, "reason": mfa_gate.LY_DO_BO_QUA_ADMIN}}
    for role in mfa_gate.EXPECTED_SYNC_ROLES:
        if role != "role:admin":
            ra[role] = {"success": True}
    ra.update(ghi_de)
    return ra


@pytest.fixture(scope="module")
def mfa_gate():
    """Nạp script thật; import hỏng phải ĐỎ, không được đổi thành skip."""
    path = _phai_ton_tai(DUONG_MFA_GATE, "script cổng MFA nightly")
    spec = importlib.util.spec_from_file_location("nightly_mfa_gate", path)
    assert spec is not None and spec.loader is not None, f"không nạp được {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def bien_runtime(mfa_gate) -> set[str]:
    return set(mfa_gate.RUNTIME_ENV_KEYS)


@pytest.fixture(scope="module")
def bien_workflow_co_san(env_wf, bien_runtime) -> set[str]:
    """Biến literal ở YAML cộng biến được sinh fail-closed qua GITHUB_ENV."""
    return set(env_wf) | bien_runtime


@pytest.fixture(scope="module")
def than_wf() -> str:
    return _phai_ton_tai(DUONG_WF, "workflow nightly").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def env_wf(than_wf) -> dict[str, str]:
    """Cặp ``KEY: value`` trong khối ``env:`` cấp job của workflow nightly."""
    ra: dict[str, str] = {}
    for dong in than_wf.splitlines():
        m = re.match(r"^\s{6}([A-Z][A-Z0-9_]*):\s*(.+?)\s*$", dong)
        if m and MAU_BIEN.fullmatch(m.group(1)):
            ra[m.group(1)] = m.group(2)
    return ra


@pytest.fixture(scope="module")
def tai_khoan_seed() -> dict[str, tuple[str, str]]:
    """``{username: (mat_khau, vai_tro)}`` đọc thẳng từ workbook seed.

    Đây là NGUỒN CHUẨN: ``seed_from_xlsx.py::seed_02_tai_khoan`` băm chính cột
    ``mat_khau`` này thành ``password_hash``, nên đăng nhập thật dùng đúng nó.
    """
    ws = openpyxl.load_workbook(
        _phai_ton_tai(DUONG_XLSX, "workbook seed"), data_only=True)["2_TaiKhoan"]
    tieu_de = [str(c.value or "").strip().lower() for c in ws[1]]
    i_u, i_p, i_v = (tieu_de.index("username"), tieu_de.index("mat_khau"),
                     tieu_de.index("vai_tro"))
    ra: dict[str, tuple[str, str]] = {}
    for hang in ws.iter_rows(min_row=2, values_only=True):
        u = str(hang[i_u] or "").strip()
        if u:
            ra[u] = (str(hang[i_p] or "").strip(), str(hang[i_v] or "").strip())
    assert ra, "sheet 2_TaiKhoan rỗng — không có nguồn chuẩn để đối chiếu"
    return ra


@pytest.fixture(scope="module")
def consumer(than_wf) -> list[pathlib.Path]:
    """Tệp THẬT SỰ đăng nhập trong lượt nightly: spec trích từ ``run:`` + setup.

    Tên spec đọc từ chính dòng lệnh chạy, không liệt kê tay — danh sách gõ tay
    sẽ trôi ngay lần ai đó thêm một suite.

    ⚠️ Tệp được nhắc trong workflow mà KHÔNG tồn tại là lỗi, **không** được lọc
    im lặng: một typo tên spec sẽ làm suite ấy biến mất khỏi cả lượt chạy lẫn
    hợp đồng này, và cả hai cùng xanh.
    """
    _phai_ton_tai(THU_MUC_E2E, "thư mục spec E2E")
    ten = sorted(set(re.findall(r"src/test/e2e/([A-Za-z0-9_.-]+\.spec\.ts)", than_wf)))
    assert ten, "không trích được spec nào từ dòng `run:` của workflow"
    thieu = [t for t in ten if not (THU_MUC_E2E / t).exists()]
    assert not thieu, (
        "workflow nhắc spec KHÔNG tồn tại — suite ấy im lặng không chạy:\n"
        + "\n".join(f"    {t}" for t in thieu))
    ra = [THU_MUC_E2E / t for t in ten]
    for t in CONSUMER_NGOAI_SPEC:
        ra.append(_phai_ton_tai(THU_MUC_E2E / t, f"consumer {t}"))
    return ra


# --- Chỗ đọc biến môi trường của một consumer (UR2-1, 15-12-2026) ------------
#
# C1 / C1b / C3 chỉ canh được thứ chúng ĐỌC RA được. Bản trước chỉ nhận
# ``process.env.X`` (chấm), nên spec ``session-close-regression`` đọc qua
# ``mustEnv("E2E_…")`` (bảy chỗ) làm C1 và C1b XANH mà không kiểm gì. Nay mọi
# chỗ đọc phải thuộc đúng MỘT trong các dạng dưới:
#
#   * ``process.env.TÊN``     — chấm, tên tĩnh;
#   * ``process.env["TÊN"]``  — ngoặc, chuỗi hằng;
#   * ``mustEnv("TÊN")``      — chỉ khi CHÍNH tệp định nghĩa đúng một
#     ``function mustEnv(<p>: string): string { … }`` mà thân có ĐÚNG một lần
#     đọc ``process.env[<p>]`` và có ``throw new Error(`` (thiếu biến ⇒ NÉM, nên
#     mọi biến đọc qua nó là BẮT BUỘC). ``process.env[<p>]`` trong thân ấy là chỗ
#     đọc động DUY NHẤT được chấp nhận.
#
# Mọi chỗ khác chạm ``process`` hay ``mustEnv`` là DẠNG LẠ ⇒ C1c ĐỎ, vì guard
# không biết tên biến nên không canh được: ``process.env[k]`` (``k`` là biến),
# ``const { X } = process.env``, ``const e = process.env``, ``const { env } =
# process``, ``process["env"]``, ``mustEnv(tên_biến)``, ``const m = mustEnv``…
#
# Quét trên văn bản thô, KHÔNG bỏ chú thích: một chú thích nhắc ``process`` /
# ``mustEnv`` trần cũng ĐỎ (sửa chữ chú thích). Bỏ chú thích bằng regex thì
# ``"http://…"`` trong chuỗi bị cắt nhầm — guard mù đúng chỗ khó thấy nhất.
#
# Fallback (Codex R6, owner chốt 16-12-2026): C3 đọc literal fallback từ CHÍNH bộ
# phân tích này (``_ChoDoc.fallback``), không còn regex riêng. Ngay sau chỗ đọc
# ``process.env…`` mà có toán tử ``||`` HOẶC ``??`` thì vế phải PHẢI là một chuỗi
# nháy kép thuần ``"…"`` (không ``\``, không xuống dòng) rồi tới dấu kết thúc
# (``;`` ``,`` ``)`` ``]`` ``}`` hoặc hết dòng). Vế phải khác — nháy đơn, template
# (backtick), tên biến / biểu thức, chuỗi nối tiếp — là DẠNG LẠ ⇒ C1c ĐỎ: C3 không
# biết literal ấy nên không ghép được cặp. ``mustEnv("…")`` mà theo sau là ``||`` /
# ``??`` cũng là dạng lạ (mustEnv đã ném khi thiếu; fallback sau nó hoặc chết, hoặc
# là dấu hiệu mustEnv không bảo đảm giá trị).

_RE_PROCESS = re.compile(r"\bprocess\b")
_RE_MUSTENV = re.compile(r"\bmustEnv\b")
_RE_DOC_CHAM = re.compile(r"process\s*\.\s*env\s*\.\s*([A-Za-z_]\w*)")
_RE_DOC_NGOAC = re.compile(r"""process\s*\.\s*env\s*\[\s*(["'])([A-Za-z_]\w*)\1\s*\]""")
_RE_GOI_MUSTENV = re.compile(r"""mustEnv\s*\(\s*(["'])([A-Za-z_]\w*)\1\s*\)""")
_RE_DINH_NGHIA_MUSTENV = re.compile(
    r"function\s+(mustEnv)\s*\(\s*(\w+)\s*:\s*string\s*\)\s*:\s*string\s*\{")
_RE_HANG_NHAN = re.compile(r"const\s+(\w+)\s*=\s*$")
_RE_TOAN_TU_FALLBACK = re.compile(r"\s*(?:\|\||\?\?)")
_RE_FALLBACK_CHUOI = re.compile(r'''\s*"([^"\\\n]*)"(?=[ \t]*(?:[;,)\]}]|\r?\n|$))''')


class _ChoDoc(NamedTuple):
    """Một chỗ đọc PHÂN TÍCH ĐƯỢC."""

    bien: str
    #: Hằng ``const`` nhận giá trị — None khi đọc tại chỗ hoặc qua ``mustEnv``.
    hang: Optional[str]
    dang: str  # "cham" | "ngoac" | "mustEnv"
    dong: int
    #: Literal fallback ``|| "…"`` / ``?? "…"`` ngay sau chỗ đọc — None khi không có (Codex R6).
    fallback: Optional[str] = None


def _dong_cua(than: str, vi_tri: int) -> int:
    return than.count("\n", 0, vi_tri) + 1


def _dong_tho(than: str, vi_tri: int) -> str:
    dau = than.rfind("\n", 0, vi_tri) + 1
    cuoi = than.find("\n", vi_tri)
    return than[dau:cuoi if cuoi >= 0 else len(than)].strip()[:100]


def _dinh_nghia_mustenv(than: str) -> "tuple[Optional[tuple[int, int]], list[str]]":
    """``(vị trí chữ ``mustEnv`` trong dòng định nghĩa, vị trí ``process`` của chỗ đọc động)`` khi tệp
    định nghĩa ``mustEnv`` ĐÚNG khuôn; ``None`` khi không định nghĩa. Lệch khuôn ⇒ ``None`` + lỗi."""
    dinh_nghia = list(_RE_DINH_NGHIA_MUSTENV.finditer(than))
    if not dinh_nghia:
        return None, []
    if len(dinh_nghia) > 1:
        return None, [f":{_dong_cua(than, m.start())}: định nghĩa `mustEnv` lặp lại" for m in dinh_nghia]
    m = dinh_nghia[0]
    cuoi = than.find("\n}", m.end())  # hàm cấp tệp: dấu đóng ở cột 0
    doc = [x for x in _RE_PROCESS.finditer(than, m.end(), cuoi)] if cuoi >= 0 else []
    dong_khuon = re.compile(r"process\s*\.\s*env\s*\[\s*" + re.escape(m.group(2)) + r"\s*\]")
    if (
        cuoi < 0
        or len(doc) != 1
        or not dong_khuon.match(than, doc[0].start())
        or "throw new Error(" not in than[m.end():cuoi]
    ):
        return None, [
            f":{_dong_cua(than, m.start())}: thân `mustEnv` lệch khuôn — cần ĐÚNG một "
            f"`process.env[{m.group(2)}]` và một `throw new Error(`"
        ]
    return (m.start(1), doc[0].start()), []


def _fallback_sau(than: str, vi_tri: int) -> "tuple[Optional[str], bool]":
    """``(literal fallback, dạng lạ?)`` ngay sau một chỗ đọc kết thúc ở ``vi_tri`` (Codex R6).

    Không có ``||`` / ``??`` ⇒ ``(None, False)``. Có toán tử mà vế phải không phải chuỗi nháy kép thuần rồi tới dấu
    kết thúc ⇒ ``(None, True)`` — guard không biết literal thì C3 không ghép được cặp, nên phải ĐỎ ở C1c."""
    toan_tu = _RE_TOAN_TU_FALLBACK.match(than, vi_tri)
    if not toan_tu:
        return None, False
    chuoi = _RE_FALLBACK_CHUOI.match(than, toan_tu.end())
    if not chuoi:
        return None, True
    return chuoi.group(1), False


def _cho_doc_env(than: str) -> "tuple[list[_ChoDoc], list[str]]":
    """``(mọi chỗ đọc PHÂN TÍCH ĐƯỢC, mọi chỗ DẠNG LẠ dạng ``:dòng: mã``)`` của một tệp consumer.

    Chỗ đọc có tên tĩnh mà fallback lạ vẫn được ghi (C1 / C1b còn thấy tên biến) VÀ được báo là dạng lạ."""
    dinh_nghia, la = _dinh_nghia_mustenv(than)
    doc: list[_ChoDoc] = []
    for m in _RE_PROCESS.finditer(than):
        if dinh_nghia is not None and m.start() == dinh_nghia[1]:
            continue  # chỗ đọc động DUY NHẤT, trong thân mustEnv đúng khuôn
        cham = _RE_DOC_CHAM.match(than, m.start())
        ngoac = _RE_DOC_NGOAC.match(than, m.start())
        if not cham and not ngoac:
            la.append(f":{_dong_cua(than, m.start())}: {_dong_tho(than, m.start())}")
            continue
        fallback, fallback_la = _fallback_sau(than, (cham or ngoac).end())
        if fallback_la:
            la.append(f":{_dong_cua(than, m.start())}: {_dong_tho(than, m.start())}")
        hang = _RE_HANG_NHAN.search(than, max(0, m.start() - 200), m.start())
        doc.append(_ChoDoc(
            cham.group(1) if cham else ngoac.group(2),
            hang.group(1) if hang else None,
            "cham" if cham else "ngoac",
            _dong_cua(than, m.start()),
            fallback,
        ))
    for m in _RE_MUSTENV.finditer(than):
        if dinh_nghia is not None and m.start() == dinh_nghia[0]:
            continue  # tên hàm trong chính dòng định nghĩa
        goi = _RE_GOI_MUSTENV.match(than, m.start())
        if dinh_nghia is None or not goi:
            la.append(f":{_dong_cua(than, m.start())}: {_dong_tho(than, m.start())}")
            continue
        if _RE_TOAN_TU_FALLBACK.match(than, goi.end()):
            la.append(f":{_dong_cua(than, m.start())}: {_dong_tho(than, m.start())}")
        doc.append(_ChoDoc(goi.group(2), None, "mustEnv", _dong_cua(than, m.start())))
    return doc, la


def _bien_bat_buoc(p: pathlib.Path) -> set[str]:
    """Biến consumer đọc mà KHÔNG có ``test.skip`` bảo vệ.

    Miễn trừ được TÍNH, không liệt kê: một biến chỉ được bỏ qua nếu nó được gán
    vào một hằng ``const`` và chính tệp ấy có ``test.skip(`` nhắc tới hằng đó.
    Gỡ ``test.skip`` sẽ tự động biến biến đó thành bắt buộc. Đọc qua
    ``mustEnv("…")`` (ném khi thiếu) hay đọc tại chỗ (không hằng nào để
    ``test.skip`` nhắc) ⇒ LUÔN bắt buộc.
    """
    than = p.read_text(encoding="utf-8")
    cac_skip = re.findall(r"test\.skip\([^)]*\)", than)
    bat_buoc = set()
    for cho in _cho_doc_env(than)[0]:
        if not MAU_BIEN.fullmatch(cho.bien):
            continue
        if cho.hang is not None and any(cho.hang in d for d in cac_skip):
            continue
        bat_buoc.add(cho.bien)
    return bat_buoc


def _loi_fallback_c3(ten: str, than: str, tai_khoan_seed: dict) -> list[str]:
    """Lỗi C3 của MỘT consumer (tên ``ten``, nội dung ``than``): literal fallback phải ghép đúng cặp workbook.

    ``{tên hằng: literal fallback}`` lấy từ ``_cho_doc_env`` — CÙNG bộ phân tích với C1 / C1b / C1c (Codex R6): mọi
    dạng chỗ đọc C1c nhận (chấm / ngoặc chuỗi hằng) và cả hai toán tử fallback ``||`` / ``??``. Fallback dạng lạ không
    vào đây mà làm C1c ĐỎ. Tách khỏi thân ca để ca tự kiểm chạy được trên văn bản tổng hợp."""
    fb = {cho.hang: cho.fallback for cho in _cho_doc_env(than)[0]
          if cho.hang is not None and cho.fallback is not None}
    loi = []
    for tien_to in TIEN_TO_HANG:
        ten_u = next((h for h in fb if h.endswith("USERNAME") and tien_to in h), None)
        ten_p = next((h for h in fb if h.endswith("PASSWORD") and tien_to in h), None)
        if not ten_u or not ten_p:
            continue
        u, mk = fb[ten_u], fb[ten_p]
        if u == "" and mk == "":
            continue
        if u not in tai_khoan_seed:
            loi.append(f"{ten}: {ten_u} fallback {u!r} — tài khoản KHÔNG có trong seed")
            continue
        mk_dung, vai = tai_khoan_seed[u]
        if mk != mk_dung:
            loi.append(
                f"{ten}: {ten_p} fallback {mk!r} KHÔNG phải mật khẩu của "
                f"{u!r} (workbook: {mk_dung!r})")
        vai_can = VAI_CUA_TIEN_TO[tien_to]
        if vai_can is not None and vai != vai_can:
            loi.append(
                f"{ten}: {ten_u} fallback {u!r} có vai_tro={vai!r}, cần "
                f"{vai_can!r} — cặp đăng nhập ĐƯỢC không có nghĩa là ĐÚNG QUYỀN")
    # auth.setup.ts dùng cặp hằng không mang tiền tố vai
    if not any(t in " ".join(fb) for t in TIEN_TO_HANG):
        u = fb.get("username", "")
        mk = fb.get("password", "")
        if u or mk:
            if u not in tai_khoan_seed:
                loi.append(f"{ten}: fallback username {u!r} — không có trong seed")
            else:
                mk_dung, vai = tai_khoan_seed[u]
                if mk != mk_dung:
                    loi.append(
                        f"{ten}: fallback password {mk!r} KHÔNG phải mật khẩu "
                        f"của {u!r} (workbook: {mk_dung!r})")
                if vai != VAI_CUA_SETUP:
                    loi.append(
                        f"{ten}: fallback {u!r} có vai_tro={vai!r}, cần "
                        f"{VAI_CUA_SETUP!r} — storageState phải dựng bằng officer")
    return loi


class TestHopDongCredentialE2E:
    def test_c1_moi_bien_consumer_doc_deu_duoc_workflow_khai(
        self, consumer, bien_workflow_co_san
    ):
        """C1 — bao đóng TÊN biến giữa consumer và workflow."""
        thieu: dict[str, list[str]] = {}
        for p in consumer:
            for bien in sorted(_bien_bat_buoc(p) - bien_workflow_co_san):
                thieu.setdefault(bien, []).append(p.name)
        assert not thieu, (
            "consumer đọc biến mà workflow KHÔNG khai ⇒ rơi về literal cứng và "
            "đăng nhập 401:\n" + "\n".join(
                f"    {b}  ← {', '.join(f)}" for b, f in sorted(thieu.items())))

    def test_c1b_ten_bien_e2e_phai_theo_luoc_do(self, consumer):
        """C1b — tên biến ``E2E_*`` phải khớp lược đồ, không phải tên tuỳ hứng.

        Bất biến RIÊNG khỏi C1, lý do cụ thể: C1 hỏi *"biến cần có đã khai
        chưa"*, nên nó chỉ nhìn tên ĐÚNG lược đồ. Một consumer đọc
        ``E2E_ADMIN_USER`` (thiếu ``NAME``) **rơi khỏi tầm quét của C1** — đo
        thật: đột biến ấy để C1 XANH trong khi spec đăng nhập bằng chuỗi rỗng.
        """
        la = []
        for p in consumer:
            than = p.read_text(encoding="utf-8")
            # Mọi dạng phân tích được (chấm / ngoặc chuỗi hằng / mustEnv("…")) — UR2-1.
            ten = {cho.bien for cho in _cho_doc_env(than)[0] if cho.bien.startswith("E2E_")}
            for bien in sorted(ten):
                if bien in BIEN_E2E_KHAC_CHO_PHEP:
                    continue
                m = re.fullmatch(r"E2E_([A-Z]+)_([A-Z_]+)", bien)
                if not m or m.group(1) not in VAI_HOP_LE or m.group(2) not in HAU_TO_HOP_LE:
                    la.append(f"{p.name}: {bien}")
        assert not la, (
            "consumer đọc biến E2E_* KHÔNG theo lược đồ `E2E_<VAI>_<HẬU_TỐ>`.\n"
            f"    vai hợp lệ   : {', '.join(VAI_HOP_LE)}\n"
            f"    hậu tố hợp lệ: {', '.join(HAU_TO_HOP_LE)}\n"
            "Tên lệch sẽ đọc ra chuỗi rỗng và đăng nhập bằng thông tin trống:\n"
            + "\n".join(f"    {x}" for x in la))

    def test_c1c_moi_cho_doc_env_cua_consumer_phai_phan_tich_duoc(self, consumer):
        """C1c — mọi chỗ consumer chạm ``process`` / ``mustEnv`` phải thuộc dạng guard đọc được (UR2-1).

        Bất biến RIÊNG khỏi C1 / C1b: hai luật ấy kiểm TÊN biến, nên một dạng đọc
        mà bộ quét không nhận ra là một biến guard KHÔNG THẤY — C1 / C1b vẫn XANH
        trong khi spec đọc tên sai hoặc tên workflow không khai. Đo thật trước bản
        sửa: spec ``session-close-regression`` đọc bảy biến qua ``mustEnv("…")``,
        cả bảy nằm ngoài tầm C1 / C1b. Dạng được nhận: xem khối chú thích trên
        ``_cho_doc_env``; dạng khác ⇒ ĐỎ, kèm dòng.
        """
        la = []
        for p in consumer:
            for x in _cho_doc_env(p.read_text(encoding="utf-8"))[1]:
                la.append(f"{p.name}{x}")
        assert not la, (
            "consumer đọc biến môi trường bằng dạng guard KHÔNG phân tích được — tên biến "
            "không canh được ở C1 / C1b. Đổi về `process.env.TÊN`, `process.env[\"TÊN\"]` "
            "hoặc `mustEnv(\"TÊN\")` (với định nghĩa mustEnv đúng khuôn):\n"
            + "\n".join(f"    {x}" for x in la))

    def test_c2_du_tam_khoa_va_gia_tri_bang_workbook(self, env_wf, tai_khoan_seed):
        """C2 — đủ TÁM khoá, và mỗi cặp khớp đúng một hàng workbook theo vai.

        Đòi đủ tám là cố ý: nếu chỉ kiểm "khoá nào có mặt thì phải đúng", xoá cả
        cụm ``TEST_*`` (hoặc cả sáu ``E2E_*``) vẫn cho XANH.
        """
        thieu = [k for k in KHOA_BAT_BUOC if k not in env_wf]
        assert not thieu, (
            "workflow thiếu khoá credential bắt buộc: " + ", ".join(thieu))
        loi = []
        for (ku, kp), vai_can in CAP_THEO_VAI.items():
            u, p = env_wf[ku], env_wf[kp]
            if u not in tai_khoan_seed:
                loi.append(f"{ku}={u!r} không có trong workbook seed")
                continue
            mk, vai = tai_khoan_seed[u]
            if vai != vai_can:
                loi.append(f"{ku}={u!r} có vai_tro={vai!r}, cần {vai_can!r}")
            if p != mk:
                loi.append(f"{kp} lệch mật khẩu workbook của {u!r}")
        assert not loi, "workflow ↔ workbook lệch:\n" + "\n".join(f"    {x}" for x in loi)

    def test_c3_fallback_phai_ghep_dung_cap_theo_workbook(
        self, consumer, tai_khoan_seed
    ):
        """C3 — literal fallback phải là CẶP username↔password của CÙNG một hàng.

        Không đủ nếu chỉ hỏi "password này có nằm đâu đó trong workbook không":
        đổi fallback password của ADMIN sang mật khẩu của OFFICER vẫn lọt, mà
        đăng nhập thật sẽ 401. Phải ghép theo cặp hằng của cùng một vai.

        Fallback đọc qua ``_cho_doc_env`` (CÙNG bộ phân tích với C1 / C1b / C1c),
        nhận cả ``|| "…"`` lẫn ``?? "…"`` (Codex R6) — luật ở ``_loi_fallback_c3``,
        ca tự kiểm ở ``TestFallbackBoPhanTichChung``.
        """
        loi = []
        for p in consumer:
            loi.extend(_loi_fallback_c3(p.name, p.read_text(encoding="utf-8"), tai_khoan_seed))
        assert not loi, (
            "literal fallback ghép SAI CẶP — khi biến thiếu, consumer đăng nhập "
            "bằng thông tin không tồn tại và nhận 401:\n"
            + "\n".join(f"    {x}" for x in loi))

    def test_manager_duoc_khai_de_ca_idor_chay_that(self, env_wf):
        """Bất biến RIÊNG: thiếu MANAGER thì ca IDOR skip thành XANH GIẢ.

        Tách khỏi C1 có chủ ý — C1 chỉ đòi biến *bắt buộc*, mà MANAGER được
        ``test.skip`` bảo vệ nên C1 cho phép nó vắng mặt. Chính cái vắng mặt
        "hợp lệ" ấy biến một ca IDOR thật thành xanh-do-bỏ-qua.

        ⚠️ Ca này chỉ chứng minh biến ĐƯỢC KHAI. Việc ca IDOR thật sự
        *executed* (skipped=0) là phép ĐỘNG, phải đo bằng một lượt chạy.
        """
        for k in ("E2E_MANAGER_USERNAME", "E2E_MANAGER_PASSWORD"):
            assert k in env_wf, (
                f"{k} không được khai ⇒ `lead-workflow.spec.ts` gọi `test.skip` và ca "
                "*Manager IDOR list scope* biến thành xanh giả thay vì chạy thật")


# --- Ca tự kiểm của C3 / C1c trên văn bản TỔNG HỢP (Codex R6, owner chốt 16-12-2026) --------------------------
# Không đọc tệp E2E thật, không đọc workbook thật: seed GIẢ, giá trị GIẢ. Canh rằng C3 thấy fallback ``??`` như
# ``||`` (bản trước dùng regex riêng chỉ nhận ``||``) và fallback dạng lạ làm C1c ĐỎ thay vì bị bỏ qua im lặng.

_SEED_GIA = {"nguoi_gia_admin": ("MatKhauGiaDung", "admin")}


def _spec_gia(toan_tu: str, mat_khau: str) -> str:
    """Cặp hằng ADMIN đọc env với fallback ``toan_tu`` — username đúng seed giả, mật khẩu ``mat_khau``."""
    return (
        f'const ADMIN_USERNAME = process.env.E2E_ADMIN_USERNAME {toan_tu} "nguoi_gia_admin";\n'
        f'const ADMIN_PASSWORD =\n  process.env.E2E_ADMIN_PASSWORD {toan_tu} "{mat_khau}";\n'
    )


_MUSTENV_GIA = (
    "function mustEnv(name: string): string {\n"
    "  const value = process.env[name];\n"
    "  if (!value) {\n"
    "    throw new Error(`Thiếu biến ${name}`);\n"
    "  }\n"
    "  return value;\n"
    "}\n"
)

#: Fallback DẠNG LẠ — mỗi dòng lệch khuôn ``|| "…"`` / ``?? "…"`` đúng một cách.
_FALLBACK_DANG_LA = {
    "hoac_nhay_don": "const ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD || 'x';\n",
    "hoi_template": "const ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD ?? `x`;\n",
    "hoac_bien": "const ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD || MAT_KHAU_MAC_DINH;\n",
    "hoi_noi_chuoi": 'const ADMIN_PASSWORD = process.env["E2E_ADMIN_PASSWORD"] ?? "a" + "b";\n',
    "sau_mustenv": _MUSTENV_GIA + 'const ADMIN_PASSWORD = mustEnv("E2E_ADMIN_PASSWORD") || "x";\n',
}


class TestFallbackBoPhanTichChung:
    @pytest.mark.parametrize("toan_tu", ["||", "??"], ids=["hoac", "hoi"])
    def test_c3_fallback_lech_workbook_bi_bao(self, toan_tu):
        """Cặp fallback ``toan_tu`` có mật khẩu LỆCH seed ⇒ C3 báo ĐÚNG một lỗi, ở hằng mật khẩu."""
        loi = _loi_fallback_c3("gia.spec.ts", _spec_gia(toan_tu, "sai"), _SEED_GIA)

        assert [("ADMIN_PASSWORD" in x, "KHÔNG phải mật khẩu" in x) for x in loi] == [(True, True)], (
            f"C3 không thấy fallback `{toan_tu}` lệch workbook: {loi}")

    @pytest.mark.parametrize("toan_tu", ["||", "??"], ids=["hoac", "hoi"])
    def test_c3_fallback_dung_cap_khong_bi_bao(self, toan_tu):
        """Đối chứng: cặp fallback ``toan_tu`` khớp seed ⇒ C3 không báo gì."""
        assert _loi_fallback_c3("gia.spec.ts", _spec_gia(toan_tu, "MatKhauGiaDung"), _SEED_GIA) == []

    @pytest.mark.parametrize("toan_tu", ["||", "??"], ids=["hoac", "hoi"])
    def test_c1c_fallback_chuoi_hang_duoc_nhan(self, toan_tu):
        """Fallback chuỗi nháy kép thuần sau ``toan_tu`` ⇒ C1c KHÔNG báo, và literal được ghi vào chỗ đọc."""
        doc, la = _cho_doc_env(_spec_gia(toan_tu, "MatKhauGiaDung"))

        assert (la, sorted((c.hang, c.fallback) for c in doc)) == (
            [], [("ADMIN_PASSWORD", "MatKhauGiaDung"), ("ADMIN_USERNAME", "nguoi_gia_admin")])

    @pytest.mark.parametrize("dang", sorted(_FALLBACK_DANG_LA))
    def test_c1c_fallback_dang_la_bi_bao(self, dang):
        """Fallback dạng lạ (``dang``) ⇒ C1c báo ĐÚNG một dòng — không im lặng bỏ qua."""
        _doc, la = _cho_doc_env(_FALLBACK_DANG_LA[dang])

        assert len(la) == 1, f"{dang}: fallback dạng lạ không bị C1c báo (hoặc báo thừa): {la}"


# ---------------------------------------------------------------------------
# KHOÁ V1 — spec phiên KHÔNG tự chạm bề mặt gửi request (nợ việc 1, gói V, CX-1)
# ---------------------------------------------------------------------------
# Vì sao: lỗi của ``APIRequestContext`` (Playwright) có thông điệp kèm khối "Call log" in NGUYÊN header của yêu cầu —
# kể cả ``cookie:``. Reporter ``list`` của CI đưa nó ra log Actions, mà kho này CÔNG KHAI. Mọi lời gọi HTTP có cookie của
# suite ``session`` phải đi qua ``frontend/src/test/e2e/helpers/safe-api.ts`` (``guardedCall`` giấu lỗi gốc, xem
# ``safe-api-core.ts``). Khoá này canh ĐÚNG ranh giới ấy: spec ``session-close-regression.spec.ts`` không được tự cầm
# bề mặt gửi request.
#
# Cách canh (không dò theo dòng — lệnh trải nhiều dòng sẽ mù, đúng loại lỗi đã gặp ở C1a–C1c):
#   1. bóc chú thích ``//`` và ``/* */`` bằng bộ quét từng ký tự (nhận ra chuỗi, template ``${…}`` và regex literal để ``//``
#      nằm trong URL / regex KHÔNG bị coi là chú thích), GIỮ nội dung chuỗi (vì có mẫu cấm dựa vào chuỗi: ``"cookie":``);
#   2. dồn MỌI khoảng trắng / xuống dòng thành một dấu cách: ``ctx\n  .request\n  .post(`` thành một dòng;
#   3. mỗi mẫu cấm là một biểu thức chính quy trên văn bản đã chuẩn hoá; mỗi mẫu có ÍT NHẤT MỘT ca đối chứng DƯƠNG
#      (đoạn mã tổng hợp vi phạm đúng mẫu ấy phải bị bắt) và có ca đối chứng ÂM (dạng được phép không bị bắt).
#
# Được phép trong spec: chuỗi ``"request"`` đứng một mình (tên sự kiện ``page.on("request", …)``), và LỜI GỌI phương thức
# ``.request()`` (``route.request()``, ``r.request()``, ``resp.request()``) — đó là đối tượng yêu cầu của TRÌNH DUYỆT, không phải
# bề mặt gửi request. ``.request`` KHÔNG kèm ``(`` là thuộc tính ``context.request`` ⇒ cấm.
#
# Giới hạn (nói thật): chuỗi ghép động (``ctx["req" + "uest"]``), ``eval``, hay đi vòng qua một thư viện thứ ba không bị
# bắt bằng văn bản tĩnh — khoá này chặn TAI NẠN, không chặn kẻ cố tình. Chuỗi ký tự chứa dấu vết bề mặt (``"…ctx.request…"``)
# cũng bị bắt (đỏ nhầm, theo hướng an toàn): đổi chữ trong chuỗi. Bộ nhận regex literal dựa vào ký tự đứng trước ``/``;
# ``if (x) /re/.test(y)`` (regex ngay sau ``)``) bị coi là phép chia — mã kiểu ấy không có trong spec.
# Và khoá này KHÔNG chứng minh MỌI lời gọi trong ``safe-api.ts`` đã được bọc: ca ``test_safe_api_moi_lenh_goi_http_...`` canh
# phần ấy theo văn bản, phép đo thật là nhánh ``ci/nov1-v0a-r5`` (số ``CANARY-`` trong log job).

DUONG_SPEC_PHIEN = THU_MUC_E2E / "session-close-regression.spec.ts"
DUONG_SAFE_API = THU_MUC_E2E / "helpers" / "safe-api.ts"
DUONG_SAFE_API_CORE = THU_MUC_E2E / "helpers" / "safe-api-core.ts"

_TU_KHOA_TRUOC_REGEX = frozenset(
    {"return", "typeof", "case", "void", "in", "of", "delete", "throw", "new", "yield", "await", "else", "do"})
_KY_TU_TRUOC_REGEX = frozenset("(,=:[!&|?{};+-*%~^<>")


def _la_regex_sau(duoi_ra: str) -> bool:
    """``/`` đang đọc là MỞ regex literal (không phải phép chia)? Xét ký tự có nghĩa đứng ngay trước trong bản đã ra."""
    j = len(duoi_ra) - 1
    while j >= 0 and duoi_ra[j] in " \t\r\n":
        j -= 1
    if j < 0:
        return True
    if duoi_ra[j] in _KY_TU_TRUOC_REGEX:
        return True
    if duoi_ra[j].isalnum() or duoi_ra[j] in "_$":
        k = j
        while k >= 0 and (duoi_ra[k].isalnum() or duoi_ra[k] in "_$"):
            k -= 1
        return duoi_ra[k + 1:j + 1] in _TU_KHOA_TRUOC_REGEX
    return False  # ``)`` ``]`` ``}`` ⇒ phép chia


def _boc_chu_thich_ts(ma: str, giu_chuoi: bool = True) -> str:
    """Bóc chú thích ``//`` và ``/* */`` của TypeScript. Bản ra CÙNG ĐỘ DÀI với ``ma``: chú thích ⇒ khoảng trắng (xuống dòng giữ).

    Quét từng ký tự: một biểu thức chính quy một lượt đọc nhầm nháy NẰM TRONG regex literal thành chuỗi và nuốt cả phần mã
    phía sau (bản trước của loại bộ bóc này từng mù như thế). Nhận ra chuỗi ``'…'`` ``"…"``, template ``…${…}…`` (đệ quy vào
    ``${…}``) và regex literal ⇒ ``//`` / ``/*`` bên trong chúng KHÔNG phải chú thích. ``giu_chuoi=False`` ⇒ ruột chuỗi /
    template thành khoảng trắng (dùng để ghép ngoặc mà không bị ngoặc trong chuỗi làm lệch).
    """
    ra: list[str] = []
    duoi = [""]  # 60 ký tự cuối của bản ra — để ``_la_regex_sau`` không quét lại cả bản (tránh O(n²))

    def them(x: str) -> None:
        ra.append(x)
        duoi[0] = (duoi[0] + x)[-60:]

    n = len(ma)
    i = 0
    che_do = "ma"  # ma | don | kep | mau
    pile: list[int] = []  # mỗi ``${`` đang mở: số ``{`` còn mở bên trong
    while i < n:
        c = ma[i]
        nxt = ma[i + 1] if i + 1 < n else ""
        if che_do == "ma":
            if c == "/" and nxt == "/":
                j = ma.find("\n", i)
                j = n if j == -1 else j
                them(" " * (j - i))
                i = j
                continue
            if c == "/" and nxt == "*":
                j = ma.find("*/", i + 2)
                j = n if j == -1 else j + 2
                them("".join("\n" if ch == "\n" else " " for ch in ma[i:j]))
                i = j
                continue
            if c == "/" and _la_regex_sau(duoi[0]):
                j = i + 1
                trong_lop = False
                while j < n and ma[j] != "\n":
                    if ma[j] == "\\":
                        j += 2
                        continue
                    if ma[j] == "[":
                        trong_lop = True
                    elif ma[j] == "]":
                        trong_lop = False
                    elif ma[j] == "/" and not trong_lop:
                        break
                    j += 1
                j += 1
                while j < n and ma[j].isalpha():
                    j += 1
                j = min(j, n)
                them(ma[i:j])
                i = j
                continue
            if c == "'":
                che_do = "don"
            elif c == '"':
                che_do = "kep"
            elif c == "`":
                che_do = "mau"
            elif c == "{" and pile:
                pile[-1] += 1
            elif c == "}" and pile:
                if pile[-1] == 0:
                    pile.pop()
                    che_do = "mau"
                else:
                    pile[-1] -= 1
            them(c)
            i += 1
        elif che_do in ("don", "kep"):
            nhay = "'" if che_do == "don" else '"'
            if c == "\\":
                x = c + nxt
                them(x if giu_chuoi else " " * len(x))
                i += 2
                continue
            if c == nhay:
                che_do = "ma"
                them(c)
            else:
                them(c if (giu_chuoi or c == "\n") else " ")
            i += 1
        else:  # mau
            if c == "\\":
                x = c + nxt
                them(x if giu_chuoi else " " * len(x))
                i += 2
                continue
            if c == "`":
                che_do = "ma"
                them(c)
            elif c == "$" and nxt == "{":
                pile.append(0)
                che_do = "ma"
                them("${")
                i += 2
                continue
            else:
                them(c if (giu_chuoi or c == "\n") else " ")
            i += 1
    return "".join(ra)


def _chuan_hoa_ts(ma: str) -> str:
    """Bóc chú thích rồi dồn MỌI khoảng trắng / xuống dòng thành một dấu cách: lệnh trải nhiều dòng thành MỘT dòng."""
    return re.sub(r"\s+", " ", _boc_chu_thich_ts(ma))


# Lỗ K2 (Codex lượt 1, đã TÁI LẬP bằng bộ chạy giả trước khi sửa): mẫu ``.get(`` / ``.request`` chỉ thấy lời gọi viết thẳng
# ``đối_tượng.phương_thức(``. Hai cách gọi KHÔNG có dấu chấm đứng trước phương thức qua mặt được cả hai phép kiểm văn bản:
#   (a) tách phương thức khỏi nguồn rồi gọi trần:      ``const { get } = api;  await get(url);``
#   (b) truy cập phương thức bằng ngoặc vuông + gọi:   ``api[method](url)``, ``api["get"](url)``, ``api?.[m]?.(url)``
# Một nguồn chuẩn (CLAUDE.md §7): hai mẫu dưới dùng chung cho spec phiên (``BE_MAT_CAM_SPEC_PHIEN``) và cho ``safe-api.ts``
# ngoài ``guardedCall`` (``_lenh_http_ngoai_guarded_call``). Không gắn với một nguồn cụ thể (``api`` là bí danh gì cũng bị bắt):
# spec không có lý do chính đáng để tách ``get`` / ``post`` / ``delete`` … ra khỏi bất cứ thứ gì, hay gọi ``x[k](…)``.
# Giới hạn còn lại (NỢ, không đuổi theo kẻ cố ý): destructure ở THAM SỐ hàm (``function f({ get }: …)``) và phép gán không khai
# báo (``({ get } = api)``), chuỗi ghép (``api["g" + "et"]``), ``eval`` — không phân biệt được bằng văn bản với literal đối
# tượng ``f({ get })``; hiện không có chỗ nào trong spec / ``safe-api.ts`` viết như thế.
_PHUONG_THUC_HTTP = r"(?:get|post|put|patch|delete|fetch|head)"
_MAU_DESTRUCTURE_PHUONG_THUC_HTTP = rf"\b(?:const|let|var)\s*\{{[^}}]*\b{_PHUONG_THUC_HTTP}\b[^}}]*\}}\s*=(?!=)"
_MAU_GOI_QUA_NGOAC_VUONG = r"\]\s*(?:\?\.|!)?\s*\("

#: id → (biểu thức, cờ). Chạy trên văn bản ĐÃ chuẩn hoá (một dòng, không chú thích).
BE_MAT_CAM_SPEC_PHIEN: dict[str, tuple[str, int]] = {
    # ``.request`` KHÔNG kèm ``(``: thuộc tính ``context.request`` / ``page.context().request`` / bí danh ``ctx.request``.
    "request_khong_phai_loi_goi": (r"\.request\b(?!\s*\()", 0),
    "request_ngoac_vuong": (r"\[\s*[\"'`]request[\"'`]\s*\]", 0),
    # Lấy fixture ``request`` / ``playwright`` ở tham số hàm hoặc bằng destructure rồi gọi trần.
    "request_tham_so_destructure": (r"\(\s*\{[^}]*\b(?:request|playwright)\b", 0),
    "request_khai_bao_destructure": (r"\b(?:const|let|var)\s*\{[^}]*\b(?:request|playwright)\b[^}]*\}\s*=", 0),
    "request_import": (r"\bimport\s*\{[^}]*\brequest\b", 0),
    "require_hoac_import_dong": (r"(?<![\w.])(?:require|import)\s*\(", 0),
    "APIRequest": (r"\bAPIRequest(?:Context)?\b", 0),
    "newContext": (r"\bnewContext\s*\(", 0),
    "extraHTTPHeaders": (r"\b(?:setE|e)xtraHTTPHeaders\b", 0),
    "fetch_cham": (r"\.fetch\s*\(", 0),
    "fetch_tran": (r"(?<![\w.])fetch\s*\(", 0),
    "XMLHttpRequest": (r"\bXMLHttpRequest\b", 0),
    "credentials_include": (r"\bcredentials\s*:\s*[\"'`](?:include|same-origin)", 0),
    # ``Cookie:`` PHÂN BIỆT HOA THƯỜNG: mã hợp lệ có tham số ``cookie: Cookie`` (kiểu của Playwright) — ``Cookie`` + ``:`` chỉ
    # là tên header khi viết hoa chữ đầu và liền dấu hai chấm.
    "Cookie_hoa": (r"\bCookie\s*:", 0),
    "cookie_khoa_co_nhay": (r"[\"'`]cookie[\"'`]\s*:", re.IGNORECASE),
    "headers_cookie_khoa_tran": (r"\bheaders\s*:\s*\{[^{}]*\bcookie\s*:", re.IGNORECASE),
    # Hũ riêng của một principal: spec chỉ đi qua ``safe*(principal, …)`` / ``readMe(principal, …)``, không cầm ``.ctx``.
    "ctx_cua_principal": (r"\.ctx\b", 0),
    # Lỗ K2 (xem khối chú thích phía trên): bí danh phương thức HTTP, không có ``.request`` / ``.ctx`` đứng trước.
    "phuong_thuc_http_destructure": (_MAU_DESTRUCTURE_PHUONG_THUC_HTTP, 0),
    "goi_qua_ngoac_vuong": (_MAU_GOI_QUA_NGOAC_VUONG, 0),
}
_BE_MAT_BIEN_DOI = {k: re.compile(v[0], v[1]) for k, v in BE_MAT_CAM_SPEC_PHIEN.items()}


def _be_mat_cam(ma: str) -> list[str]:
    """Id các bề mặt cấm mà ``ma`` (một spec) chạm — sau khi bóc chú thích và dồn khoảng trắng."""
    sach = _chuan_hoa_ts(ma)
    return sorted(k for k, re_ in _BE_MAT_BIEN_DOI.items() if re_.search(sach))


def _dau_vet_be_mat(ma: str, id_mau: str, rong: int = 70) -> str:
    """Đoạn văn bản chuẩn hoá quanh chỗ ``id_mau`` khớp đầu tiên — để thông báo lỗi chỉ đúng chỗ."""
    sach = _chuan_hoa_ts(ma)
    m = _BE_MAT_BIEN_DOI[id_mau].search(sach)
    return "" if m is None else sach[max(0, m.start() - rong):m.end() + rong]


# Ca đối chứng DƯƠNG: (tên, đoạn mã tổng hợp, id mẫu cấm MONG ĐỢI — đúng tập này, không hơn không kém).
_CA_DUONG_BE_MAT: list[tuple[str, str, list[str]]] = [
    ("p1_tach_request_roi_goi_bi_danh", 'const { request: api } = context; await api.post("/x");', ["request_khai_bao_destructure"]),
    ("p1b_tach_playwright_bang_let", "let { page, playwright } = fixtures;", ["request_khai_bao_destructure"]),
    ("p2_nhieu_dong_ctx_request_post", 'await y.\n  ctx\n  .request\n  .post("/x");', ["request_khong_phai_loi_goi"]),
    ("p2b_bi_danh_ctx_request", "const r = ctx.request;", ["request_khong_phai_loi_goi"]),
    ("p3_page_evaluate_fetch_credentials", 'await page.evaluate(() => fetch("/api/x", { credentials: "include" }));',
     ["credentials_include", "fetch_tran"]),
    ("p3b_chi_fetch_tran", 'await page.evaluate(() => fetch("/api/x"));', ["fetch_tran"]),
    ("p3c_chi_credentials_include", 'const init = { credentials: "include" };', ["credentials_include"]),
    ("p4_ngoac_vuong_nhay_kep", 'await ctx["request"].post("/x");', ["request_ngoac_vuong"]),
    ("p4b_ngoac_vuong_nhay_don_co_cach", "await ctx[ 'request' ].post('/x');", ["request_ngoac_vuong"]),
    ("p5_fixture_request_o_tham_so_test", 'test("x", async ({ request }) => { await request.get("/x"); });',
     ["request_tham_so_destructure"]),
    ("p5b_fixture_playwright_o_tham_so", "test('x', async ({ page, playwright }, testInfo) => {});", ["request_tham_so_destructure"]),
    ("p5c_tham_so_doi_ten", "async ({ request: api }) => api", ["request_tham_so_destructure"]),
    ("p6_import_request_bi_danh", 'import { request as pw } from "@playwright/test";', ["request_import"]),
    ("p6b_import_nhieu_dong", 'import {\n  test,\n  request,\n} from "@playwright/test";', ["request_import"]),
    ("p7_ctx_cua_principal", 'await yPrincipal.ctx.get("/api/users/me");', ["ctx_cua_principal"]),
    ("p8_chu_ky_cu_readMe_context_request", 'await readMe(context.request, "X");', ["request_khong_phai_loi_goi"]),
    ("require_dong", 'const pw = require("@playwright/test");', ["require_hoac_import_dong"]),
    ("import_dong", 'const pw = await import("@playwright/test");', ["require_hoac_import_dong"]),
    ("APIRequestContext_khai_bao_kieu", "let c: APIRequestContext;", ["APIRequest"]),
    ("APIRequest_khai_bao_kieu", "type T = APIRequest;", ["APIRequest"]),
    ("newContext_goi", "const c = await pw.newContext();", ["newContext"]),
    ("extraHTTPHeaders_khoa", "const o = { extraHTTPHeaders: {} };", ["extraHTTPHeaders"]),
    ("setExtraHTTPHeaders_goi", 'await context.setExtraHTTPHeaders({ a: "b" });', ["extraHTTPHeaders"]),
    ("route_fetch", "const r = await route.fetch();", ["fetch_cham"]),
    ("XMLHttpRequest_new", "const x = new XMLHttpRequest();", ["XMLHttpRequest"]),
    ("Cookie_hoa_chi_khoa", "const h = { Cookie: ck };", ["Cookie_hoa"]),
    ("V3_dat_tay_header_Cookie", 'await safeGet(c, u, "s", { headers: { Cookie: "refresh_token=CANARY-0" } });',
     ["Cookie_hoa", "headers_cookie_khoa_tran"]),
    ("cookie_khoa_co_nhay_kep", 'const h = { "cookie": ck };', ["cookie_khoa_co_nhay"]),
    ("cookie_khoa_co_nhay_don_viet_hoa", "const h = { 'Cookie': ck };", ["cookie_khoa_co_nhay"]),
    ("headers_cookie_khoa_tran_thuong", 'await safeGet(c, u, "s", { headers: { cookie: ck } });', ["headers_cookie_khoa_tran"]),
    ("headers_cookie_khoa_tran_nhieu_dong", 'await safeGet(c, u, "s", {\n  headers: {\n    accept: "x",\n    cookie: ck,\n  },\n});',
     ["headers_cookie_khoa_tran"]),
    # Lỗ K2 (Codex lượt 1) — bí danh phương thức HTTP, KHÔNG có ``.request`` / ``.ctx`` đứng trước ⇒ chỉ MỘT mẫu mới bắt.
    ("k2a_destructure_get_tu_bien_api", "const { get } = api; const r = await get(url);", ["phuong_thuc_http_destructure"]),
    ("k2b_destructure_doi_ten_nhieu_phuong_thuc", "const {\n  post: send,\n  delete: del,\n} = api;", ["phuong_thuc_http_destructure"]),
    ("k2c_destructure_let_fetch", "let { fetch } = source;", ["phuong_thuc_http_destructure"]),
    ("k2d_destructure_tu_context_request_bi_hai_mau", "const { get } = context.request;",
     ["phuong_thuc_http_destructure", "request_khong_phai_loi_goi"]),
    ("k2e_ngoac_vuong_bien", "const r = await api[method](url);", ["goi_qua_ngoac_vuong"]),
    ("k2f_ngoac_vuong_bieu_thuc", "await api[m.toLowerCase()](url);", ["goi_qua_ngoac_vuong"]),
    ("k2g_ngoac_vuong_chuoi_hang", 'await api["get"](url);', ["goi_qua_ngoac_vuong"]),
    ("k2h_ngoac_vuong_optional_chain", "await api?.[method]?.(url);", ["goi_qua_ngoac_vuong"]),
    ("k2i_ngoac_vuong_non_null", "await api[method]!(url);", ["goi_qua_ngoac_vuong"]),
    ("k2j_ngoac_vuong_nhieu_dong", "await api\n  [method]\n  (url);", ["goi_qua_ngoac_vuong"]),
]

# Ca đối chứng ÂM: dạng ĐƯỢC PHÉP — không mẫu cấm nào được bắt.
_CA_AM_BE_MAT: list[tuple[str, str]] = [
    ("goi_phuong_thuc_request_cua_route", "const h = route.request().headers();"),
    ("goi_phuong_thuc_request_co_cach", "const u = r.request ().url();"),
    ("goi_phuong_thuc_request_xuong_dong", "const u = finalResp\n  .request()\n  .url();"),
    ("su_kien_request_dang_chuoi_mot_minh", 'page.on("request", (r) => seen.push(r));'),
    ("su_kien_requestfinished", 'page.on("requestfinished", () => undefined);'),
    ("waitForRequest", 'await page.waitForRequest((r) => isCall(r, "POST", p));'),
    ("import_kieu_Request_viet_hoa", 'import { test, expect, type Request, type Cookie } from "@playwright/test";'),
    ("kieu_Cookie_o_tham_so_va_tra_ve", "function f(cookie: Cookie): Promise<Cookie | undefined> { return g(cookie); }"),
    ("doc_header_bang_chi_so", 'const h = sentHeaders["cookie"]; const a = sentHeaders["authorization"];'),
    ("khoa_cors_chua_chu_credentials", '{ "access-control-allow-credentials": "true" }'),
    ("chuoi_nhac_chu_cookie_khong_la_khoa", 'const m = "chưa có cookie: bỏ qua";'),
    ("goi_qua_cong_safe_api", 'const r = await safeGet(context, `${API_URL}${ME_PATH}`, "E9: GET", { headers: other.headers });'),
    ("destructure_khong_chua_request", "const { page, context } = args; test('x', async ({ page, context }, testInfo) => {});"),
    ("cookies_cua_context", "await context.addCookies(await y.cookies()); const jar = await context.cookies();"),
    ("chu_thich_dong", '// ctx.request.post("x"); newContext(); fetch("/a")\nconst a = 1;'),
    ("chu_thich_khoi_nhieu_dong", "/*\n ctx.request.post(1)\n APIRequestContext Cookie: x\n*/\nconst a = 1;"),
    ("chu_thich_jsdoc", "/**\n * @param {Request} fetch( quá trình\n * headers: { cookie: ck }\n */\nconst a = 1;"),
    ("phep_chia_roi_chu_thich", "const r = a / b; // c.request.get(1)\nconst z = 2;"),
    # K2: dạng gần giống nhưng KHÔNG phải bí danh phương thức HTTP.
    ("destructure_khong_phai_phuong_thuc_http", "const { headers, status, getAll, head2 } = await r;"),
    ("chi_so_mang_khong_phai_loi_goi", "const a = list[0]; const b = x[i + 1] ?? y[2]; foo(a[0], b[1]); const m = [[1, 2], [3]];"),
    ("chi_so_trong_template_khong_phai_loi_goi", "const s = `${a[0]}(x)`; const u = items[0].url(); const n = names[i].length;"),
    ("chu_thich_chua_bi_danh_phuong_thuc", "// api[method](url) và const { get } = api;\n/* x[k](y) */\nconst a = 1;"),
]

# Ca của bộ bóc chú thích: (tên, đoạn mã, id mẫu cấm mong đợi) — cái GÌ còn lại sau khi bóc.
_CA_BOC_CHU_THICH: list[tuple[str, str, list[str]]] = [
    ("gach_cheo_trong_url_chuoi_khong_la_chu_thich", 'const u = "http://x//y"; ctx.request.post(u);', ["request_khong_phai_loi_goi"]),
    ("gach_cheo_trong_regex_literal", "const rx = /\\/socket\\.io\\//; ctx.request.post(1);", ["request_khong_phai_loi_goi"]),
    ("nhay_kep_trong_regex_khong_mo_chuoi", 'const m = /^42\\["([A-Z])"/.exec(t); ctx.request.get(1);', ["request_khong_phai_loi_goi"]),
    ("regex_sau_return", "function f(t: string) { return /^40/.test(t); }\nawait ctx.request.get(1);", ["request_khong_phai_loi_goi"]),
    ("gach_cheo_trong_template_va_ma_trong_thay_the", "const s = `a //x ${ctx.request.get(1)}`;", ["request_khong_phai_loi_goi"]),
    ("template_long_nhau", "const s = `a ${`b ${ctx.request.get(1)}`}`;", ["request_khong_phai_loi_goi"]),
    ("ma_sau_chu_thich_khoi_cung_dong", "/* ghi chú */ ctx.request.post(1);", ["request_khong_phai_loi_goi"]),
    ("ma_sau_chu_thich_dong_o_dong_ke_tiep", "// ghi chú\nctx.request.post(1);", ["request_khong_phai_loi_goi"]),
    ("chuoi_chua_dau_vet_van_bi_bat", 'const m = "dùng ctx.request.post thay vì safePost";', ["request_khong_phai_loi_goi"]),
    ("dau_nhay_trong_chu_thich_khong_mo_chuoi", "// it's a comment with \"quotes\n ctx.request.get(1);", ["request_khong_phai_loi_goi"]),
    ("chu_thich_khong_chua_ma", "// ctx.request.post(1)\n/* newContext() */\nconst a = 1;", []),
]


#: Lời gọi HTTP của ``safe-api.ts``: viết thẳng (``.get(``, ``newContext(``) hoặc qua bí danh không có dấu chấm — tách phương
#: thức bằng destructure, truy cập ngoặc vuông (lỗ K2). Chung hai mẫu bí danh với ``BE_MAT_CAM_SPEC_PHIEN``.
_MAU_LENH_HTTP_NGOAI_GUARD = re.compile("|".join((
    r"\.(?:get|post|put|patch|delete|head|fetch)\s*\(",
    r"\bnewContext\s*\(",
    _MAU_DESTRUCTURE_PHUONG_THUC_HTTP,
    _MAU_GOI_QUA_NGOAC_VUONG,
)))


def _lenh_http_ngoai_guarded_call(ma: str) -> list[str]:
    """Lời gọi HTTP KHÔNG nằm trong ``guardedCall(…)``: ``.get/.post/.put/.patch/.delete/.head/.fetch(``, ``newContext(``,
    và hai bí danh không dấu chấm — ``const { get } = …`` (destructure) và ``x[k](…)`` (ngoặc vuông)."""
    che = _boc_chu_thich_ts(ma, giu_chuoi=False)  # cùng độ dài ``ma``; ruột chuỗi đã thành khoảng trắng ⇒ ngoặc trong chuỗi vô hại
    khoang: list[tuple[int, int]] = []
    for m in re.finditer(r"\bguardedCall\s*\(", che):
        sau = 1
        j = m.end()
        while j < len(che) and sau:
            sau += (che[j] == "(") - (che[j] == ")")
            j += 1
        khoang.append((m.start(), j))
    loi = []
    for m in _MAU_LENH_HTTP_NGOAI_GUARD.finditer(che):
        if not any(a <= m.start() < b for a, b in khoang):
            loi.append(re.sub(r"\s+", " ", ma[max(0, m.start() - 40):m.end() + 40]))
    return loi


def _loi_cua_loi_core(ma: str) -> list[str]:
    """Lõi ``safe-api-core.ts`` không được nạp Playwright (ca vitest V2 nạp nó), và không được ĐỌC thông điệp gốc."""
    sach = _chuan_hoa_ts(ma)
    mau = {
        "core_nap_playwright": r"@playwright",
        "core_doc_message": r"\.message\b",
        "core_doc_stack": r"\.stack\b",
        "core_cause": r"\bcause\b",
    }
    return sorted(k for k, v in mau.items() if re.search(v, sach))


_CA_CORE: list[tuple[str, str, list[str]]] = [
    ("sach", 'import { x } from "./y"; export function f(e: unknown) { return e instanceof Error ? e.name : typeof e; }', []),
    ("nap_playwright", 'import { request } from "@playwright/test";', ["core_nap_playwright"]),
    ("doc_message_goc", "export function f(e: Error) { return new Error(e.message); }", ["core_doc_message"]),
    ("doc_stack_goc", "export function f(e: Error) { return e.stack; }", ["core_doc_stack"]),
    ("truyen_cause", "export function f(e: Error) { return new Error('x', { cause: e }); }", ["core_cause"]),
    ("chu_thich_nhac_cause_khong_tinh", "// không truyền { cause } và không đọc e.message\nexport const a = 1;", []),
]

_CA_GUARDED: list[tuple[str, str, int]] = [
    ("trong_guarded_call_mot_dong", 'const r = await guardedCall("s", () => ctx.get(url, o));', 0),
    ("trong_guarded_call_nhieu_dong_va_template", 'await guardedCall(`${a}: POST`, async () => {\n  const r = await ctx.post(`${u})`, { x: 1 });\n  return r;\n});', 0),
    ("newContext_trong_guarded_call", 'const c = await guardedCall("s", () =>\n  pw.newContext({ storageState: { cookies: [f(x)], origins: [] } })\n);', 0),
    ("ngoai_guarded_call_get", "export function f(c: any) { return c.get('/x'); }", 1),
    ("ngoai_guarded_call_newContext", "const ctx = await playwrightRequest.newContext({});", 1),
    ("ngoai_guarded_call_fetch", "await ctx.fetch(req);", 1),
    ("sau_khi_guarded_call_dong", 'await guardedCall("s", () => 1); return ctx.post(u);', 1),
    ("ngoac_trong_chuoi_khong_lam_lech_khoang", 'guardedCall("s", () => ctx.get(")")); ctx.get("(");', 1),
    ("goi_trong_chu_thich_khong_tinh", '// ctx.get("/x")\nconst a = 1;', 0),
    # Lỗ K2 (Codex lượt 1): lời gọi KHÔNG có dấu chấm trước phương thức — tách bằng destructure / truy cập ngoặc vuông.
    ("destructure_get_ngoai_guarded_call", "const { get } = apiOf(source);\nreturn get(url);", 1),
    ("destructure_nhieu_dong_doi_ten_ngoai_guarded_call", "const {\n  post: send,\n} = apiOf(s);\nreturn send(u);", 1),
    ("ngoac_vuong_bien_ngoai_guarded_call", 'const m = "get" as const;\nreturn apiOf(source)[m](url);', 1),
    ("ngoac_vuong_chuoi_hang_ngoai_guarded_call", 'return apiOf(source)["get"](url);', 1),
    ("ngoac_vuong_optional_ngoai_guarded_call", "return api?.[m]?.(url);", 1),
    ("destructure_sau_guarded_call_dong_van_bi_bat", 'await guardedCall("s", () => 1);\nconst { delete: del } = c;', 1),
    ("destructure_trong_guarded_call_khong_tinh", 'await guardedCall("s", async () => {\n  const { get } = ctx;\n  return get(u);\n});', 0),
    ("ngoac_vuong_trong_guarded_call_khong_tinh", 'await guardedCall("s", () => api[method](u));', 0),
    ("chi_so_mang_khong_phai_loi_goi", "const a = list[0]; const b = x[i + 1] ?? y[2]; return foo(a[0], b[1]);", 0),
    ("destructure_khong_phai_phuong_thuc_http", "const { headers, status, getAll } = r;", 0),
]


class TestKhoaSafeApiSpecPhien:
    def test_tep_canh_ton_tai(self):
        """Spec phiên + hai tệp của cổng phải CÓ — thiếu là ĐỎ (không skip): khoá không được tan thành xanh rỗng."""
        _phai_ton_tai(DUONG_SPEC_PHIEN, "spec phiên session-close-regression.spec.ts")
        _phai_ton_tai(DUONG_SAFE_API, "cổng helpers/safe-api.ts")
        _phai_ton_tai(DUONG_SAFE_API_CORE, "lõi helpers/safe-api-core.ts")

    def test_spec_nap_cong_safe_api(self):
        """Spec phải NẠP cổng (``from "./helpers/safe-api"``): bỏ import ⇒ không còn lời gọi nào đi qua cổng."""
        sach = _chuan_hoa_ts(_phai_ton_tai(DUONG_SPEC_PHIEN, "spec phiên").read_text(encoding="utf-8"))

        assert re.search(r"""from\s*["']\./helpers/safe-api["']""", sach), (
            "spec phiên không import `./helpers/safe-api` — mọi lời gọi HTTP có cookie phải đi qua cổng ấy")

    def test_bo_boc_chu_thich_khong_nuot_ca_cua_spec(self):
        """Không xanh rỗng: bộ bóc chú thích không được nuốt các ca ``test("E…")`` của spec thật.

        Một nháy / regex bị đọc nhầm làm bộ bóc nuốt nửa tệp ⇒ mọi mẫu cấm "sạch" vì không còn gì để nhìn.
        """
        ma = _phai_ton_tai(DUONG_SPEC_PHIEN, "spec phiên").read_text(encoding="utf-8")
        tho = len(re.findall(r"^\s*test\(", ma, re.MULTILINE))
        sau_boc = len(re.findall(r"\btest\(\s*[\"'`]E\d", _chuan_hoa_ts(ma)))

        assert (tho >= 1, sau_boc) == (True, tho), (
            f"spec có {tho} dòng `test(` nhưng sau khi bóc chú thích chỉ còn {sau_boc} ca `test(\"E…`")

    @pytest.mark.parametrize("id_mau", sorted(BE_MAT_CAM_SPEC_PHIEN))
    def test_spec_khong_cham_be_mat_gui_request(self, id_mau):
        """Spec phiên KHÔNG chạm mẫu cấm ``id_mau`` (mỗi mẫu một ca — gộp lại thì gỡ một mẫu vẫn xanh)."""
        ma = _phai_ton_tai(DUONG_SPEC_PHIEN, "spec phiên").read_text(encoding="utf-8")

        assert id_mau not in _be_mat_cam(ma), (
            f"spec phiên chạm bề mặt gửi request ({id_mau}): …{_dau_vet_be_mat(ma, id_mau)}…\n"
            "Mọi lời gọi HTTP có cookie phải đi qua `helpers/safe-api.ts` (thêm hàm ở đó, KHÔNG nới khoá).")

    def test_moi_mau_cam_co_doi_chung_duong(self):
        """Mỗi mẫu cấm có ÍT NHẤT MỘT ca đối chứng dương; ca đối chứng không nhắc mẫu nào lạ."""
        co_ca = {id_mau for _t, _m, mong in _CA_DUONG_BE_MAT for id_mau in mong}

        assert (sorted(set(BE_MAT_CAM_SPEC_PHIEN) - co_ca), sorted(co_ca - set(BE_MAT_CAM_SPEC_PHIEN))) == ([], []), (
            "mẫu cấm thiếu ca đối chứng dương (hoặc ca nhắc mẫu không tồn tại)")

    @pytest.mark.parametrize("ten,ma,mong", _CA_DUONG_BE_MAT, ids=[c[0] for c in _CA_DUONG_BE_MAT])
    def test_mau_duong_bi_bat(self, ten, ma, mong):
        """Đoạn mã tổng hợp vi phạm ĐÚNG tập mẫu ``mong`` ⇒ bị bắt, không hơn không kém."""
        assert _be_mat_cam(ma) == sorted(mong), f"{ten}: mong {sorted(mong)}"

    @pytest.mark.parametrize("ten,ma", _CA_AM_BE_MAT, ids=[c[0] for c in _CA_AM_BE_MAT])
    def test_mau_am_khong_bi_bat(self, ten, ma):
        """Dạng được phép (gọi ``.request()``, sự kiện ``"request"``, kiểu ``Request`` / ``Cookie``, chú thích…) ⇒ không mẫu nào bắt."""
        assert _be_mat_cam(ma) == [], f"{ten}: bị bắt oan"

    @pytest.mark.parametrize("ten,ma,mong", _CA_BOC_CHU_THICH, ids=[c[0] for c in _CA_BOC_CHU_THICH])
    def test_bo_boc_chu_thich(self, ten, ma, mong):
        """``//`` trong URL / regex / template KHÔNG là chú thích (mã sau nó vẫn bị nhìn thấy); chú thích thật thì bị bỏ."""
        assert _be_mat_cam(ma) == sorted(mong), f"{ten}: mong {sorted(mong)}"

    def test_bo_boc_chu_thich_giu_nguyen_do_dai(self):
        """Bản bóc CÙNG ĐỘ DÀI với bản gốc (ở cả hai chế độ) — để vị trí khớp ở ``_lenh_http_ngoai_guarded_call`` đúng."""
        mau = [c[1] for c in _CA_DUONG_BE_MAT] + [c[1] for c in _CA_AM_BE_MAT] + [c[1] for c in _CA_BOC_CHU_THICH]
        mau += [c[1] for c in _CA_GUARDED]
        mau.append(_phai_ton_tai(DUONG_SPEC_PHIEN, "spec phiên").read_text(encoding="utf-8"))
        mau.append(_phai_ton_tai(DUONG_SAFE_API, "cổng").read_text(encoding="utf-8"))
        lech = [i for i, m in enumerate(mau)
                if len(_boc_chu_thich_ts(m)) != len(m) or len(_boc_chu_thich_ts(m, giu_chuoi=False)) != len(m)]

        assert lech == [], f"bộ bóc chú thích làm đổi độ dài ở các mẫu #{lech}"

    def test_safe_api_moi_lenh_goi_http_nam_trong_guarded_call(self):
        """Trong ``safe-api.ts`` mọi lời gọi ``.get/.post/…/.fetch(``, ``newContext(`` và bí danh không dấu chấm
        (``const { get } = …`` tách phương thức, ``x[k](…)`` ngoặc vuông — lỗ K2) nằm TRONG ``guardedCall(…)``.

        Một lời gọi trần ở cổng là lỗ: lỗi Playwright thoát ra mang "Call log" + ``cookie:``. Canh theo văn bản; phép đo thật
        là nhánh ``ci/nov1-v0a-r5`` (đếm ``CANARY-`` trong log job khi đi qua cổng).
        """
        ma = _phai_ton_tai(DUONG_SAFE_API, "cổng safe-api.ts").read_text(encoding="utf-8")

        assert _lenh_http_ngoai_guarded_call(ma) == [], "lời gọi HTTP trong safe-api.ts nằm NGOÀI guardedCall(…)"

    @pytest.mark.parametrize("ten,ma,so_loi", _CA_GUARDED, ids=[c[0] for c in _CA_GUARDED])
    def test_mau_guarded_call(self, ten, ma, so_loi):
        """Đối chứng của phép kiểm trên: lời gọi trần bị bắt, lời gọi trong ``guardedCall`` không bị bắt oan."""
        assert len(_lenh_http_ngoai_guarded_call(ma)) == so_loi, ten

    def test_safe_api_core_khong_nap_playwright_va_khong_doc_loi_goc(self):
        """Lõi không ``import`` Playwright (ca vitest V2 phải nạp được) và không đọc ``.message`` / ``.stack`` / ``cause`` của lỗi gốc."""
        ma = _phai_ton_tai(DUONG_SAFE_API_CORE, "lõi safe-api-core.ts").read_text(encoding="utf-8")

        assert _loi_cua_loi_core(ma) == [], "safe-api-core.ts chạm Playwright / thông điệp gốc của lỗi"

    @pytest.mark.parametrize("ten,ma,mong", _CA_CORE, ids=[c[0] for c in _CA_CORE])
    def test_mau_loi_core(self, ten, ma, mong):
        """Đối chứng dương / âm của phép kiểm lõi."""
        assert _loi_cua_loi_core(ma) == sorted(mong), ten


# ---------------------------------------------------------------------------
# NGUỒN PYTEST CỦA CI — dựng bằng QUÉT, không liệt kê tay (gói P6, nợ 03)
# ---------------------------------------------------------------------------
# Bản trước canh "không bật cờ lật lớp che" trên một BẢNG TAY bốn tệp (`pytest.ini`,
# `backend-test.yml`, `nightly-regression.yml`, `ci-chon-ca.yml`). `nightly-backend-pytest.yml` — workflow chạy
# TOÀN BỘ bộ test mỗi đêm, tức nơi một cờ `--showlocals` in nhiều log nhất — không có trong bảng, và hễ có tệp mới
# gọi pytest là lại thiếu. Đồng thời vòng cũ `if not duong.exists(): continue` bỏ qua im lặng một nguồn biến mất.
#
# Nay danh sách nguồn = mọi `.github/workflows/*.yml` CÓ MỘT LỜI GỌI pytest trong bước `run:` (tệp mới tự vào), cộng:
#   * `pytest.ini` (addopts) và `nightly-regression.yml` (sinh secret E2E nhưng không gọi pytest — giữ như bảng cũ);
#   * script Python dưới `.github/scripts/` và `tests-e2e/` gọi pytest bằng danh sách đối số (`"-m", "pytest"`),
#     ví dụ `tests-e2e/session-survival/kiem-phien.py` (job `session-survival` của `backend-test.yml`).
# Quét ra 0 workflow ⇒ ĐỎ (fail-closed): regex hỏng không được biến thành "không có gì để canh".
#
# ⚠️ KHÔNG dò ` -l ` trên cả văn bản như bản cũ: `-l` của shell (`wc -l`, `ls -l`, `grep -l`) có mặt ở chính
# `nightly-backend-pytest.yml` (`$(wc -l < …)`) nên nới bảng thô sẽ ĐỎ NHẦM ngay. Cờ NGẮN chỉ xét ở đối số của một lời
# gọi pytest — kể cả dạng gộp (`-ql`, `-lq`, `-vl`), dòng nối `\` và khối `run: >-` (YAML gấp thành MỘT dòng).
# Cờ DÀI (`--fulltrace` / `--full-trace` / `--showlocals`) và `-vv` đứng riêng vẫn dò trên cả văn bản như cũ.
#
# Lượt sửa Codex 03-12 (K1):
#   * CHẶN — bộ quét THEO mọi tệp mà workflow / script gọi: `bash x.sh`, `sh x.sh`, `./x.sh`,
#     `source` / `. x.sh`, `python x.py`, `python -m <module trong kho>`, `make` / `tox` / `nox` /
#     `pre-commit` (tệp cấu hình), `uses: ./action` — đệ quy có trần `_GIOI_HAN_DE_QUY`, chống vòng.
#     Tệp được gọi mà KHÔNG tồn tại / không đọc được / đường không giải tĩnh được (`$VAR/x.sh`) /
#     chuỗi quá sâu ⇒ ĐỎ (fail-closed), không bỏ qua im lặng. Cấu hình tox / nox / pre-commit /
#     Makefile CÓ MẶT trong kho luôn được canh (`CAU_HINH_TRINH_CHAY`, §6 — đường khác tới pytest).
#   * SỬA — script Python: cờ NGẮN chỉ xét ở danh sách đối số của lời gọi pytest CHÍNH
#     (`[…, "-m", "pytest", …]`, `["pytest", …]`, `pytest.main([...])`, `session.run("pytest", …)`,
#     chuỗi lệnh `"python -m pytest …"`), mỗi điểm gọi một danh sách — không gom mọi literal
#     (`subprocess.run(["wc", "-l", …])` cạnh lời gọi pytest sạch phải XANH). Dãy đối số không phân
#     tích tĩnh được (`*sys.argv[1:]`) ⇒ ĐỎ.
#
# Lượt sửa Codex lượt 2 (04-12):
#   * CHẶN — tên giữ dãy lệnh pytest bị sửa / nối thêm sau khi tạo (`cmd.append("-l")`, `+=`, `cmd + [...]`, truyền cho
#     hàm có thể sửa …) ⇒ "không phân tích được" ⇒ ĐỎ (`_doi_so_pytest_trong_python`).
#   * Bí danh pytest (`import pytest as pt`, `from pytest import main as m`) được nhận; đường không theo được ⇒ ĐỎ.
#   * Bộ quét lời gọi: `$(…)` / backtick TRONG nháy kép; nhánh Python cùng luật nhánh shell (chuỗi lệnh `os.system` /
#     `shell=True`, cờ trước tên tệp, đường tính toán ⇒ ĐỎ); thân heredoc Python / shell được theo; `PYTEST_ADDOPTS`
#     đặt trong `run:` / `$GITHUB_ENV` / `os.environ` / `env=` bị dò; lời gọi pytest tách theo LỆNH ĐƠN (`;` `$(…)`
#     `if … then` `bash -c` `docker compose run …`).
#
# Lượt sửa Codex lượt 3 (04-12):
#   * K1 — MỘT phép nhận diện "hàm chạy" (`_HamChay`) cho bộ đọc cờ lẫn bộ quét lời gọi: giải bí danh + `functools.partial`,
#     KHÔNG tin theo tên; tên giống hàm chạy mà không quy về subprocess / hàm tự định nghĩa cùng tên ⇒ ĐỎ.
#
# Lượt sửa Codex lượt 4 (04-12):
#   * Phép gán trong THÂN CLASS (bí danh hàm chạy / partial / mô-đun pytest, dãy lệnh pytest làm thuộc tính lớp) ⇒ đường
#     không theo được ⇒ ĐỎ (`_gan_trong_than_class`).
#   * Giá trị `PYTEST_ADDOPTS`: MỌI token tới toán tử shell đầu tiên; dòng thân heredoc tới hết dòng (`_gia_tri_addopts`).
#   * Thân Python của heredoc KHÔNG nháy có `$` / backtick chưa thoát ⇒ không giải được ⇒ ĐỎ (`_co_thay_the_shell`).

CO_CAM_DAI = re.compile(r"(?<![\w-])--(?:fulltrace|full-trace|showlocals)(?![\w-])")
CO_CAM_VV = re.compile(r"(?<![\w-])-v{2,}(?![\w-])")
_NOI_DONG_BANG_GACH = re.compile(r"\\\r?\n[ \t]*")
_DAU_NGAT_LENH = {"&&", "||", ";", "|", "(", "{", "then", "do", "else", "!"}
#: Cờ ngắn của pytest NHẬN đối số: phần còn lại của cụm là giá trị (`-pno:cacheprovider`), không phải cờ gộp.
_CO_NGAN_NHAN_DOI_SO = set("pkmcorWn")
#: Khoá YAML mang chuỗi đối số đi thẳng vào lời gọi pytest (ma trận `pytest_extra`, biến môi trường).
_KHOA_DOI_SO_PYTEST = ("pytest_extra", "PYTEST_ADDOPTS")
#: Workflow được canh dù không gọi pytest: nó sinh secret E2E (nguồn gốc của cả ca này).
NGUON_CO_DINH = ("nightly-regression.yml",)
#: Sàn của phép quét: ba workflow chạy pytest chính. Mất một cái khỏi kết quả quét ⇒ regex hỏng (hoặc đổi tên) ⇒ ĐỎ.
SAN_WORKFLOW_PYTEST = ("backend-test.yml", "ci-chon-ca.yml", "nightly-backend-pytest.yml")


def _lenh_logic(run: str) -> list[str]:
    """Tách một giá trị `run:` thành các LỆNH logic: nối dòng `\\`, bỏ dòng chú thích `#` và dòng trống."""
    gop = _NOI_DONG_BANG_GACH.sub(" ", run)
    return [d.strip() for d in gop.splitlines() if d.strip() and not d.strip().startswith("#")]


#: Lệnh "chạy hộ" đứng trước lệnh thật (`docker compose run backend pytest …`, `uv run pytest …`): bộ nhận lời gọi pytest
#: nhảy tới token đầu tiên sau nó là pytest / python / shell (lượt sửa Codex lượt 2, mục 3e).
_LENH_CHAY_HO = {
    "docker", "docker-compose", "podman", "uv", "uvx", "poetry", "pipenv", "pdm", "hatch", "conda", "micromamba", "xvfb-run",
}
_CHUYEN_HUONG = re.compile(r"^(?:\d*>>?|&>>?|<|>\|)")


def _ten_lenh(t: str) -> str:
    return t.rsplit("/", 1)[-1]


def _lenh_that(d: list[str]) -> list[str]:
    """Bỏ lệnh chạy hộ đứng đầu (`docker compose exec -T backend python …` ⇒ `python …`); không thấy lệnh thật ⇒ `[]`."""
    if d and _ten_lenh(d[0]) in _LENH_CHAY_HO:
        for k in range(1, len(d)):
            t = _ten_lenh(d[k])
            if t in ("pytest", "py.test") or t in _LENH_SHELL or _LA_PYTHON.fullmatch(t):
                return d[k:]
        return []
    return d


def _doi_so_sau_pytest(lenh: str, sau: int = 0) -> list[list[str]]:
    """Mỗi lần `pytest` được GỌI trong một lệnh logic ⇒ danh sách đối số theo sau, tới hết lệnh đơn / chuyển hướng.

    Lượt sửa Codex lượt 2 (mục 3e): tách thành LỆNH ĐƠN bằng bộ tách biết nháy (`_doan_lenh`: `;` `&&` `||` `|` `$(…)`
    backtick `if … then` …, kể cả `$(…)` nằm TRONG nháy kép) rồi xét từng lệnh: `pytest …`; `… -m pytest …`;
    `bash -c "<mã>"` (mã được tách và xét lại); lệnh chạy hộ (`docker compose run … pytest …`). Bản cũ tách bằng khoảng
    trắng nên `X=$(pytest -l)`, `pytest -l; rc=$?`, `if pytest -l; then`, `bash -c "pytest -l"` đều lọt.
    `pip install pytest==8.4.2`, `echo pytest -l`, `echo "pytest -l …"` KHÔNG phải lời gọi.
    """
    ra: list[list[str]] = []
    for d in _doan_lenh(lenh):
        ra += _pytest_trong_doan(d, sau)
    return ra


def _pytest_trong_doan(d: list[str], sau: int) -> list[list[str]]:
    if sau > 4 or not d:
        return []
    ten = [_ten_lenh(t) for t in d]

    def doi_so(tu: list[str]) -> list[str]:
        ra: list[str] = []
        for t in tu:
            if _CHUYEN_HUONG.match(t):
                break
            ra.append(t)
        return ra

    if ten[0] in ("pytest", "py.test"):
        return [doi_so(d[1:])]
    if ten[0] in _LENH_SHELL:
        j = 1
        while j < len(d) and d[j][:1] in "-+":
            o = d[j]
            if not o.startswith("--") and "c" in o[1:]:
                return [ds for dong in _lenh_logic(d[j + 1]) for ds in _doi_so_sau_pytest(dong, sau + 1)] if j + 1 < len(d) else []
            j += 2 if o[-1] in "oO" and not o.startswith("--") else 1
        return []
    if ten[0] in _LENH_CHAY_HO:
        that = _lenh_that(d)
        return _pytest_trong_doan(that, sau + 1) if that else []
    for k in range(1, len(d)):
        if ten[k] == "pytest" and d[k - 1] == "-m":
            return [doi_so(d[k + 1:])]
    return []


def _doi_so_pytest_trong_lenh(van_ban: str, sau: int = 0) -> list[list[str]]:
    """Mọi lời gọi pytest trong một khối lệnh shell: các lệnh logic (thân heredoc tách riêng) + thân heredoc mà một SHELL đọc
    làm mã (`bash <<'EOF'`, `cat <<EOF | sh`) — xét lại như khối lệnh. Thân heredoc Python: `_co_cam_heredoc_python`."""
    lenh_con, cac_than = _tach_heredoc(van_ban)
    ra = [ds for lenh in _lenh_logic(lenh_con) for ds in _doi_so_sau_pytest(lenh)]
    if sau < 4:
        for mo, than in cac_than:
            if _loai_than_heredoc(mo) == "shell":
                ra += _doi_so_pytest_trong_lenh(than, sau + 1)
    return ra


def _co_cam_trong_doi_so(dsach: list[str]) -> list[str]:
    """Cờ lật lớp che trong MỘT danh sách đối số pytest: `-l` (kể cả gộp `-ql`/`-lq`/`-vl`) và độ dài `-v` ≥ 2."""
    thay: list[str] = []
    so_v = 0
    for i, t in enumerate(dsach):
        # Lượt sửa Codex lượt 2 (mục 5, nợ một dòng): `--verbose` cộng như `-v`; `--verbosity=N` / `--verbosity N` (N ≥ 2)
        # = `-vv`; `-o addopts=…` / `-oaddopts=…` / `--override-ini=addopts=…` ⇒ xét giá trị như đối số; `@tệp` (pytest đọc
        # đối số từ tệp) ⇒ không phân tích được ⇒ ĐỎ.
        sau = dsach[i + 1] if i + 1 < len(dsach) else ""
        if t == "--verbose":
            so_v += 1
        mv = re.fullmatch(r"--verbosity(?:=(.*))?", t)
        if mv and re.fullmatch(r"\d+", mv.group(1) if mv.group(1) is not None else sau) and int(
            mv.group(1) if mv.group(1) is not None else sau
        ) >= 2:
            thay.append("-vv")
        mo = re.fullmatch(r"(?:-o|--override-ini)(?:=?(.*))?", t)
        gia_tri_o = (mo.group(1) or sau) if mo else ""
        if mo and re.match(r"\s*addopts\s*=", gia_tri_o):
            thay += _co_cam_trong_doi_so(gia_tri_o.split("=", 1)[1].split())
        if t.startswith("@") and len(t) > 1:
            thay.append("đối số @tệp không phân tích được: %s" % t)
        if not re.fullmatch(r"-[A-Za-z]+", t):
            continue
        for chu in t[1:]:
            if chu in _CO_NGAN_NHAN_DOI_SO:
                break  # phần còn lại của token là GIÁ TRỊ của cờ nhận đối số
            if chu == "l":
                thay.append("-l")
            elif chu == "v":
                so_v += 1
    if so_v >= 2:
        thay.append("-vv")
    return thay


def _gia_tri_chuoi(nut, khoa=None):
    """Duyệt cây YAML đã parse, trả `(khoá gần nhất, chuỗi)` cho mọi giá trị chuỗi."""
    if isinstance(nut, dict):
        for k, v in nut.items():
            yield from _gia_tri_chuoi(v, k)
    elif isinstance(nut, list):
        for v in nut:
            yield from _gia_tri_chuoi(v, khoa)
    elif isinstance(nut, str):
        yield khoa, nut


def _doi_so_pytest_trong_workflow(noi_dung: str) -> tuple[list[list[str]], list[list[str]]]:
    """`(lời gọi pytest trong bước run:, đối số phụ từ pytest_extra / PYTEST_ADDOPTS)` của MỘT workflow."""
    goi: list[list[str]] = []
    phu: list[list[str]] = []
    for khoa, gia_tri in _gia_tri_chuoi(yaml.safe_load(noi_dung)):
        if khoa == "run":
            goi.extend(_doi_so_pytest_trong_lenh(gia_tri))
        elif khoa in _KHOA_DOI_SO_PYTEST:
            phu.append(gia_tri.split())
    return goi, phu


def _co_cam_trong_workflow(noi_dung: str) -> list[str]:
    thay = [m.group(0) for m in CO_CAM_DAI.finditer(noi_dung)]
    thay += [m.group(0) for m in CO_CAM_VV.finditer(noi_dung)]
    goi, phu = _doi_so_pytest_trong_workflow(noi_dung)
    for dsach in goi + phu:
        thay += _co_cam_trong_doi_so(dsach)
    # Lượt sửa Codex lượt 2 (mục 3d): `export PYTEST_ADDOPTS=-l`, `PYTEST_ADDOPTS=-l pytest`, `echo "PYTEST_ADDOPTS=-l" >> $GITHUB_ENV`
    # trong `run:` — không chỉ khoá `env:` của YAML.
    thay += _co_cam_addopts_van_ban(noi_dung)
    # Lượt sửa Codex 03-12: bước `shell: python` và thân `python - <<'PY'` là MÃ PYTHON — canh như script Python.
    khoi, _ = _khoi_run_cua_yaml(noi_dung)
    for _, run, vo in khoi:
        if vo.split() and _LA_PYTHON.fullmatch(vo.split()[0]):
            thay += _co_cam_trong_script(run)
        else:
            thay += _co_cam_heredoc_python(run)
    return thay


def _co_cam_trong_script(noi_dung: str) -> list[str]:
    """Script Python: cờ dài / `-vv` trên cả văn bản (như cũ); cờ NGẮN chỉ ở danh sách đối số của
    lời gọi pytest CHÍNH, mỗi điểm gọi một danh sách (`_doi_so_pytest_trong_python`) — KHÔNG gom mọi
    literal của tệp. Không parse được / dãy đối số không phân tích tĩnh được ⇒ ĐỎ (fail-closed)."""
    thay = [m.group(0) for m in CO_CAM_DAI.finditer(noi_dung)]
    thay += [m.group(0) for m in CO_CAM_VV.finditer(noi_dung)]
    try:
        cac_ds, khong_ro = _doi_so_pytest_trong_python(noi_dung)
    except SyntaxError as e:
        return thay + ["script Python không parse được (%s) — không canh được thì KHÔNG được coi là sạch" % e.msg]
    for ds in cac_ds:
        thay += _co_cam_trong_doi_so(ds)
    thay += _co_cam_addopts_python(noi_dung)
    return thay + ["dãy đối số pytest không phân tích tĩnh được: %s" % x for x in khong_ro]


def _co_cam_trong_shell(noi_dung: str) -> list[str]:
    """Script shell (và lệnh rút từ Makefile / tox.ini / pre-commit): cờ dài trên cả văn bản; `-l` /
    độ dài `-v` CHỈ ở đối số lời gọi pytest (`curl -vv`, `wc -l` của shell không phải cờ pytest), kể cả trong
    lệnh con / thân heredoc shell; `PYTEST_ADDOPTS`; thân heredoc `python - <<…`."""
    thay = [m.group(0) for m in CO_CAM_DAI.finditer(noi_dung)]
    for ds in _doi_so_pytest_trong_lenh(noi_dung):
        thay += _co_cam_trong_doi_so(ds)
    thay += _co_cam_addopts_van_ban(noi_dung)
    return thay + _co_cam_heredoc_python(noi_dung)


def _gia_tri_addopts(dong: str, i: int, than: bool = False) -> str | None:
    """Giá trị gán cho `PYTEST_ADDOPTS` kết thúc ở vị trí `i` của `dong`; `None` nếu chỗ ấy không phải phép gán.

    Lượt sửa Codex lượt 4: bản trước chỉ lấy token ĐẦU / đoạn nháy ĐẦU ⇒ `echo PYTEST_ADDOPTS=-q -l >> "$GITHUB_ENV"`,
    `echo "PYTEST_ADDOPTS=-q" "-l" >> …` và dòng `PYTEST_ADDOPTS=-q -l` trong thân `cat >> "$GITHUB_ENV" <<EOF` đều ghi
    giá trị THẬT `-q -l` mà chỉ `-q` được xét. Nay: dòng lệnh ⇒ MỌI token tới toán tử shell đầu tiên (`;` `&` `|` `<` `>`,
    chú thích `#` đầu từ; nháy được gỡ, ký tự trong nháy giữ nguyên); dòng THÂN heredoc (`than`) ⇒ tới HẾT dòng (trong thân
    mọi ký tự là dữ liệu, kể cả `>` `;`)."""
    sau = dong[i:]
    m = re.match(r"\s*:\s*", sau)
    if m:  # khoá YAML `PYTEST_ADDOPTS: …` — giá trị là cả phần còn lại (bỏ chú thích cuối dòng, bỏ nháy bao)
        v = re.split(r"\s#", sau[m.end():], maxsplit=1)[0].strip()
        return v[1:-1] if len(v) >= 2 and v[0] in "\"'" and v[-1] == v[0] else v
    if not sau.startswith("="):
        return None
    if than:
        return re.sub(r"[\"']", "", sau[1:])
    truoc = dong[i - len("PYTEST_ADDOPTS") - 1:i - len("PYTEST_ADDOPTS")]
    # `echo "PYTEST_ADDOPTS=-q -l" >> $GITHUB_ENV`: phép gán bắt đầu TRONG một cặp nháy đã mở trước tên biến
    nhay = truoc if truoc in ("'", '"') else ""
    ra: list[str] = []
    ky_truoc = "="
    for c in sau[1:]:
        if nhay:
            if c == nhay:
                nhay = ""
            else:
                ra.append(c)
        elif c in "'\"":
            nhay = c
        elif c in ";&|<>" or (c == "#" and ky_truoc.isspace()):
            break
        else:
            ra.append(c)
        ky_truoc = c
    return "".join(ra)


def _co_cam_addopts_van_ban(van_ban: str, nghiem: bool = True) -> list[str]:
    """Mọi chỗ ĐẶT `PYTEST_ADDOPTS` trong văn bản lệnh (workflow / shell): khoá `env:` YAML, `export X=…`, `X=… pytest`,
    `echo "X=…" >> $GITHUB_ENV` ⇒ dò cờ cấm trong giá trị. Giá trị có `$` / backtick (không giải tĩnh được) ⇒ ĐỎ. `nghiem`:
    một chỗ nhắc tên mà không phải gán, không phải đọc (`$X`, `${X…}`) / gỡ (`unset X`, `env -u X`) — ví dụ `X<<EOF` của
    `$GITHUB_ENV` nhiều dòng — ⇒ ĐỎ: không phân tích được thì không coi là sạch. Dòng chú thích `#` bỏ qua."""
    thay: list[str] = []
    cac_dong = van_ban.splitlines()
    # Lượt sửa Codex lượt 4: dòng THÂN heredoc (`cat >> "$GITHUB_ENV" <<EOF` / `PYTEST_ADDOPTS=-q -l`) là dữ liệu — giá trị tới hết dòng.
    dong_than = {j for _, dau, ket, _ in _vung_heredoc(cac_dong) for j in range(dau, ket)}
    for so, dong in enumerate(cac_dong):
        if "PYTEST_ADDOPTS" not in dong or dong.strip().startswith("#"):
            continue
        for m in re.finditer(r"PYTEST_ADDOPTS", dong):
            gt = _gia_tri_addopts(dong, m.end(), so in dong_than)
            if gt is not None:
                # Lượt sửa Codex lượt 3 (K1-d): `\` (thoát — `printf 'PYTEST_ADDOPTS=-l\n'` cho giá trị THẬT `-l`) và `%`
                # (định dạng — `printf 'PYTEST_ADDOPTS=%s\n' "-l"`) cũng là giá trị không giải tĩnh được ⇒ ĐỎ.
                if re.search(r"[$`\\%]", gt):
                    thay.append("PYTEST_ADDOPTS đặt bằng giá trị không giải tĩnh được: %s" % dong.strip()[:160])
                else:
                    thay += _co_cam_trong_doi_so(gt.split())
            elif nghiem and not re.search(r"(?:\$\{?|\bunset\s+(?:-v\s+)?|\benv\b.*\s-u\s*)$", dong[:m.start()]):
                thay.append("PYTEST_ADDOPTS xuất hiện theo cách không phân tích được: %s" % dong.strip()[:160])
    return thay


def _co_cam_addopts_python(noi_dung: str) -> list[str]:
    """Script Python ĐẶT `PYTEST_ADDOPTS` (lượt sửa Codex lượt 2, mục 3d): `os.environ["PYTEST_ADDOPTS"] = …`,
    `env={…, "PYTEST_ADDOPTS": …}`, `os.environ.update(PYTEST_ADDOPTS=…)`, `os.putenv` / `setdefault(…)` ⇒ dò cờ cấm trong
    giá trị; giá trị không phải hằng ⇒ ĐỎ. Đọc (`os.environ["X"]`, `.get`, `.pop`, `"X" in …`, `del`) không phải đặt. Chỗ nhắc
    khoá dạng khác ⇒ ĐỎ. `PYTEST_ADDOPTS=…` nằm trong một chuỗi lệnh shell: dò như văn bản lệnh."""
    try:
        cay = _parse_python(noi_dung)
    except SyntaxError:
        return []  # lỗi parse đã ĐỎ ở `_co_cam_trong_script`
    cha = {c: n for n in ast.walk(cay) for c in ast.iter_child_nodes(n)}
    gan: dict[str, list] = {}
    for n in ast.walk(cay):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            p = cha.get(n)
            gan.setdefault(n.id, []).append(_gia_tri_gan_don(n, cha))  # lượt sửa Codex lượt 6 (K2a): cả `x: T = v`
    thay: list[str] = []

    def xet(gt) -> None:
        s = _chuoi_hang(gt)
        if s is None and isinstance(gt, ast.Name) and len(gan.get(gt.id, [])) == 1:
            s = _chuoi_hang(gan[gt.id][0])
        if s is None:
            thay.append("PYTEST_ADDOPTS đặt bằng giá trị không giải tĩnh được: %s" % ast.unparse(gt)[:120])
        else:
            thay.extend(_co_cam_trong_doi_so(s.split()))

    for n in ast.walk(cay):
        if isinstance(n, ast.keyword) and n.arg == "PYTEST_ADDOPTS":
            xet(n.value)
            continue
        s = _chuoi_hang(n)
        if s is None or "PYTEST_ADDOPTS" not in s:
            continue
        if s != "PYTEST_ADDOPTS":
            thay += _co_cam_addopts_van_ban(s, nghiem=False)
            continue
        p = cha.get(n)
        if isinstance(p, ast.Dict) and n in p.keys:
            xet(p.values[p.keys.index(n)])
        elif isinstance(p, ast.Subscript) and p.slice is n and isinstance(p.ctx, (ast.Load, ast.Del)):
            continue
        elif isinstance(p, ast.Subscript) and p.slice is n and (
            isinstance(cha.get(p), ast.Assign) or isinstance(cha.get(p), ast.AnnAssign) and cha[p].value is not None
        ):  # lượt sửa Codex lượt 6 (K2a): `os.environ["PYTEST_ADDOPTS"]: str = …` cũng là đặt
            xet(cha[p].value)
        elif isinstance(p, ast.Call) and p.args and p.args[0] is n:
            ham = p.func.attr if isinstance(p.func, ast.Attribute) else getattr(p.func, "id", "")
            if ham in ("get", "getenv", "pop"):
                continue
            if ham in ("putenv", "setdefault") and len(p.args) > 1:
                xet(p.args[1])
            else:
                thay.append("PYTEST_ADDOPTS dùng theo cách không phân tích được: %s" % ast.unparse(p)[:120])
        elif isinstance(p, ast.Compare):
            continue
        else:
            thay.append("PYTEST_ADDOPTS dùng theo cách không phân tích được: %s" % ast.unparse(p)[:120])
    return thay


def _co_cam_trong_addopts(noi_dung_ini: str) -> list[str]:
    """`pytest.ini`: cờ dài / `-vv` trên cả văn bản (như bản cũ) + cờ ngắn trong `addopts` (mọi lượt chạy đều nạp)."""
    thay = [m.group(0) for m in CO_CAM_DAI.finditer(noi_dung_ini)]
    thay += [m.group(0) for m in CO_CAM_VV.finditer(noi_dung_ini)]
    cp = configparser.ConfigParser(interpolation=None)
    cp.read_string(noi_dung_ini)
    return thay + _co_cam_trong_doi_so(cp.get("pytest", "addopts", fallback="").split())


# ── Lượt sửa Codex 03-12 (K1): THEO tệp được gọi + đối số của lời gọi pytest CHÍNH trong script Python ────────────────────
#: Trần độ sâu chuỗi gọi (workflow → script → script …). Vượt trần ⇒ ĐỎ: chưa theo hết thì chưa được coi là sạch.
_GIOI_HAN_DE_QUY = 8
#: Thư mục có script Python được canh dù không ai gọi (giữ như bản trước).
THU_MUC_SCRIPT_QUET = (".github/scripts", "tests-e2e")
#: Đường khác tới pytest (§6): tệp cấu hình CÓ MẶT ⇒ luôn được canh, kể cả khi CI chưa gọi; CI gọi
#: trình chạy mà tệp VẮNG ⇒ ĐỎ (ở bước theo lời gọi). Liệt kê bằng máy:
#: `TestTheoScriptDuocGoi::test_kho_that_liet_ke_duong_khac_toi_pytest`.
CAU_HINH_TRINH_CHAY = (
    ("Makefile", "make"),
    ("Backend_FastAPI/Makefile", "make"),
    ("tox.ini", "tox"),
    ("Backend_FastAPI/tox.ini", "tox"),
    ("noxfile.py", "script"),
    ("Backend_FastAPI/noxfile.py", "script"),
    (".pre-commit-config.yaml", "precommit"),
    ("Backend_FastAPI/.pre-commit-config.yaml", "precommit"),
)
_LENH_SHELL = {"bash", "sh", "dash", "zsh", "ksh"}
#: Lệnh "bọc" đứng trước lệnh thật (`timeout 600 bash x.sh`, `env A=1 python x.py`).
_LENH_BOC = {"timeout", "env", "exec", "time", "nohup", "sudo", "command", "nice", "stdbuf"}
_LA_PYTHON = re.compile(r"python(?:\d+(?:\.\d+)?)?")
_PY_CO_NHAN_DOI_SO = {"-W", "-X", "-Q"}
_NGAT_DOAN = _DAU_NGAT_LENH | {")", "}", "&", "if", "elif", "while", "until"}
_CHUYEN_HUONG_RIENG = {"<", ">", ">>", "2>", "2>>", "&>", "&>>", ">|"}
_HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_]\w*)\1")
#: Hàm chạy lệnh nhận đối số RỜI (`session.run("pytest", "-q")` của nox, `subprocess.call([...])` …).
_HAM_CHAY_LENH = {"run", "call", "check_call", "check_output", "Popen"}


def _thay_lenh_trong_than(than: str) -> list[str]:
    """Lệnh bên trong mọi `$(…)` / backtick của THÂN heredoc KHÔNG nháy (`<<EOF`, `<<-EOF`). Shell vẫn THAY LỆNH trong thân
    ấy trước khi lệnh mở heredoc đọc nó — nháy đơn / kép trong thân là ký tự thường, KHÔNG che (`'$(pytest -l)'` vẫn chạy);
    chỉ `\\` che (`\\$(…)`, `` \\` ``). `$((…))` là số học, không phải lệnh. Heredoc có nháy (`<<'EOF'`) không thay gì."""
    ra: list[str] = []
    i, n = 0, len(than)
    while i < n:
        c = than[i]
        if c == "\\":
            i += 2
        elif than.startswith("$((", i):
            i = _dong_ngoac(than, i + 2) + 1
        elif than.startswith("$(", i):
            k = _dong_ngoac(than, i + 2)
            ra.append(than[i + 2:k])
            i = k + 1
        elif c == "`":
            k = than.find("`", i + 1)
            k = n if k < 0 else k
            ra.append(than[i + 1:k])
            i = k + 1
        else:
            i += 1
    return ra


def _co_thay_the_shell(than: str) -> bool:
    """Thân heredoc KHÔNG nháy có `$` hoặc backtick chưa thoát (`\\$`, `` \\` `` là chữ) — shell sẽ thay nó trước khi lệnh mở
    heredoc đọc thân (lượt sửa Codex lượt 4)."""
    i = 0
    while i < len(than):
        if than[i] == "\\":
            i += 2
            continue
        if than[i] in "$`":
            return True
        i += 1
    return False


def _tach_heredoc(van_ban: str) -> tuple[str, list[tuple[str, str]]]:
    """`(lệnh còn lại, [(dòng mở, thân)])`. Thân heredoc là DỮ LIỆU của lệnh mở nó (mã Python của
    `python - <<'PY'`), không phải lệnh shell — để nguyên thì dòng Python `source = x` bị đọc nhầm
    thành lệnh `source`. Không thấy dòng kết ⇒ không coi là heredoc (các dòng vẫn bị quét như lệnh).

    Lượt sửa Codex lượt 3 (K1-a): thân heredoc KHÔNG nháy vẫn bị shell THAY LỆNH — `cat >> "$GITHUB_STEP_SUMMARY" <<EOF` /
    `Kết quả: $(python -m pytest tests -q -l | tail -3)` CHẠY pytest với `-l`. Lệnh trong `$(…)` / backtick của thân ấy
    (`_thay_lenh_trong_than`) được NỐI vào "lệnh còn lại" ⇒ cả bộ đọc cờ lẫn bộ quét lời gọi xét nó như lệnh. Bản trước
    coi cả thân là dữ liệu (lỗ có từ khi tách heredoc)."""
    dong = van_ban.splitlines()
    con_lai: list[str] = []
    than: list[tuple[str, str]] = []
    i = 0
    for i_mo, dau, ket, m in _vung_heredoc(dong):
        con_lai.extend(dong[i:i_mo + 1])
        than.append((dong[i_mo], "\n".join(dong[dau:ket])))
        if not m.group(1):  # không nháy ⇒ shell thay lệnh trong thân
            con_lai.extend(_thay_lenh_trong_than(than[-1][1]))
        i = ket + 1
    con_lai.extend(dong[i:])
    return "\n".join(con_lai), than


def _vung_heredoc(dong: list[str]) -> list[tuple[int, int, int, re.Match]]:
    """`[(dòng mở, dòng đầu thân, dòng kết, khớp _HEREDOC)]` — MỘT nguồn cho mọi bộ đọc thân heredoc (`_tach_heredoc`, dò
    `PYTEST_ADDOPTS`). Không thấy dòng kết ⇒ không coi là heredoc; dòng trong thân không được xét là dòng mở."""
    ra: list[tuple[int, int, int, re.Match]] = []
    i = 0
    while i < len(dong):
        m = _HEREDOC.search(dong[i])
        i += 1
        if not m:
            continue
        ket = next((j for j in range(i, len(dong)) if dong[j].strip() == m.group(2)), None)
        if ket is None:
            continue
        ra.append((i - 1, i, ket, m))
        i = ket + 1
    return ra


def _dong_ngoac(s: str, i: int) -> int:
    """Vị trí `)` đóng của một `$(` mà nội dung bắt đầu ở `i` (đếm ngoặc lồng, bỏ qua phần trong nháy / ký tự thoát);
    không thấy ⇒ `len(s)`."""
    sau = 1
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c in "'\"":
            k = s.find(c, i + 1)
            i = len(s) if k < 0 else k + 1
            continue
        if c == "(":
            sau += 1
        elif c == ")":
            sau -= 1
            if sau == 0:
                return i
        i += 1
    return len(s)


def _tach_tu(lenh: str) -> list[str]:
    """Tách từ kiểu shell, BIẾT NHÁY: phần trong nháy là một từ (bỏ nháy) — `echo "… (kết quả: $X).
    Mở …"` không sinh lệnh `.`; toán tử `&&` `||` `;` `|` `(` `)` đứng riêng; `#` ở đầu từ (ngoài nháy)
    mở chú thích. Nháy không đóng trong dòng ⇒ phần còn lại là một từ (mã nội tuyến nhiều dòng như
    `sh -c '…'` không bị đọc thành lệnh).

    Lượt sửa Codex lượt 2 (mục 3a): phép thay lệnh `$(…)` / backtick — ở NGOÀI lẫn TRONG nháy kép — giữ
    nguyên trong từ chứa nó (lệnh ngoài không bị cắt đôi: `pytest $(cat ds) -l` vẫn thấy `-l`), còn lệnh
    bên trong được tách riêng và NỐI vào cuối dưới dạng `; ( … )` ⇒ thành lệnh đơn riêng (`echo "kq:
    $(bash x.sh)"` ⇒ có lệnh `bash x.sh`). `$((…))` là số học, không phải lệnh. Nháy đơn: không thay."""
    ra: list[str] = []
    them: list[str] = []
    hien: list[str] = []
    co_tu = False
    i, n = 0, len(lenh)

    def thay_lenh(j: int) -> int:
        """`lenh[j]` mở `$(` hoặc backtick ⇒ ghi lệnh bên trong vào `them`, trả vị trí ngay sau phần đóng."""
        if lenh.startswith("$((", j):
            return _dong_ngoac(lenh, j + 2) + 1
        if lenh.startswith("$(", j):
            k = _dong_ngoac(lenh, j + 2)
            trong = lenh[j + 2:k]
        else:
            k = lenh.find("`", j + 1)
            k = n if k < 0 else k
            trong = lenh[j + 1:k]
        them.extend([";", "(", *_tach_tu(trong), ")"])
        return k + 1

    while i < n:
        c = lenh[i]
        if c == "'":
            j = lenh.find("'", i + 1)
            j = n if j < 0 else j
            hien.append(lenh[i + 1:j])
            co_tu, i = True, j + 1
            continue
        if c == '"':
            j = i + 1
            while j < n and lenh[j] != '"':
                if lenh[j] == "\\":
                    hien.append(lenh[j + 1:j + 2])
                    j += 2
                elif lenh.startswith("$(", j) or lenh[j] == "`":
                    k = thay_lenh(j)
                    hien.append(lenh[j:k])
                    j = k
                else:
                    hien.append(lenh[j])
                    j += 1
            co_tu, i = True, j + 1
            continue
        if c == "\\" and i + 1 < n:
            hien.append(lenh[i + 1])
            co_tu, i = True, i + 2
            continue
        if c == "#" and not co_tu:
            break
        if lenh.startswith("$(", i) or c == "`":
            k = thay_lenh(i)
            hien.append(lenh[i:k])
            co_tu, i = True, k
            continue
        op = next((o for o in ("&&", "||", ";", "|", "(", ")") if lenh.startswith(o, i)), None)
        if c.isspace() or op:
            if co_tu:
                ra.append("".join(hien))
            hien, co_tu = [], False
            if op:
                ra.append(op)
            i += len(op) if op else 1
            continue
        hien.append(c)
        co_tu, i = True, i + 1
    if co_tu:
        ra.append("".join(hien))
    return ra + them


def _doan_lenh(lenh: str) -> list[list[str]]:
    """Một lệnh logic ⇒ các LỆNH ĐƠN (tách ở `&&` `||` `;` `|` `$(` backtick `)` …), bỏ phép gán biến và lệnh bọc đứng đầu.
    Phần tử đầu mỗi đoạn là tên lệnh thật."""
    doan: list[list[str]] = []
    hien: list[str] = []
    for t in _tach_tu(lenh) + [";"]:
        if t in _NGAT_DOAN:
            if hien:
                doan.append(hien)
            hien = []
        else:
            hien.append(t)
    ra = []
    for d in doan:
        j = 0
        while j < len(d):  # bỏ phép gán biến và lệnh bọc (kèm tuỳ chọn / thời lượng) đứng trước tên lệnh thật
            if re.match(r"[A-Za-z_]\w*=", d[j]):  # từ đã tách biết nháy: `X=$(… …)` là MỘT phép gán dù có khoảng trắng
                j += 1
            elif d[j] in _LENH_BOC:
                j += 1
                while j < len(d) and (d[j].startswith("-") or re.fullmatch(r"\d+(?:\.\d+)?[smhd]?", d[j])):
                    j += 1
            else:
                break
        if j < len(d):
            ra.append(d[j:])
    return ra


def _gia_tri_tuy_chon(vi_tri: list[str], ten: tuple[str, ...], mac_dinh: str) -> str:
    for j, t in enumerate(vi_tri):
        for c in ten:
            if t == c and j + 1 < len(vi_tri):
                return vi_tri[j + 1]
            if c.startswith("--") and t.startswith(c + "="):
                return t[len(c) + 1:]
    return mac_dinh


def _loi_goi_trong_doan(d: list[str]) -> tuple[str, str] | None:
    """MỘT lệnh đơn ⇒ `(loại, đích)` nếu nó chạy một tệp — `shell` / `script` (Python) / `module` / `make` / `tox` /
    `precommit` — `("lenh", mã)` cho `bash -c "<mã>"` (lượt sửa Codex lượt 2: mã được tách và theo tiếp), hoặc
    `("cd", thư mục)`; `None` nếu không (`python -c`, `python -`, lệnh thường)."""
    w = d[0].strip("\"'")
    ten = _ten_lenh(w)
    vi_tri: list[str] = []
    stdin = None
    i = 1
    while i < len(d):
        t = d[i].strip("\"'")
        if t.startswith("<<"):  # heredoc / here-string: thân đã tách riêng
            i += 2 if t in ("<<", "<<-", "<<<") else 1
            continue
        if t in _CHUYEN_HUONG_RIENG:
            if t == "<" and i + 1 < len(d):
                stdin = d[i + 1].strip("\"'")
            i += 2
            continue
        m = re.match(r"^(?:\d*>>?|&>>?|<)(.*)$", t)
        if m:
            if t.startswith("<") and m.group(1):
                stdin = m.group(1)
            i += 1
            continue
        vi_tri.append(t)
        i += 1
    if w == "cd":
        return ("cd", vi_tri[0] if vi_tri else "")
    if ten in _LENH_SHELL:
        j = 0
        while j < len(vi_tri) and vi_tri[j][:1] in "-+":
            o = vi_tri[j]
            if not o.startswith("--") and "c" in o[1:]:
                return ("lenh", vi_tri[j + 1]) if j + 1 < len(vi_tri) else None  # `bash -c "…"`: mã nội tuyến
            j += 2 if o[-1] in "oO" and not o.startswith("--") else 1  # `-o pipefail`, cụm `-euo pipefail`
        if j < len(vi_tri):
            return ("shell", vi_tri[j])
        return ("shell", stdin) if stdin else None
    if w in ("source", "."):
        return ("shell", vi_tri[0]) if vi_tri else None
    if _LA_PYTHON.fullmatch(ten):
        j = 0
        while j < len(vi_tri):
            o = vi_tri[j]
            if o == "-m":
                return ("module", vi_tri[j + 1]) if j + 1 < len(vi_tri) else None
            if o == "-c":
                return None
            if o == "-":
                return ("script", stdin) if stdin else None
            j += 2 if o in _PY_CO_NHAN_DOI_SO else 1
            if not o.startswith("-"):
                return ("script", o)
        return ("script", stdin) if stdin else None
    if ten == "make":
        thu_muc = _gia_tri_tuy_chon(vi_tri, ("-C", "--directory"), "")
        tep = _gia_tri_tuy_chon(vi_tri, ("-f", "--file", "--makefile"), "Makefile")
        return ("make", posixpath.join(thu_muc, tep) if thu_muc else tep)
    if ten == "tox":
        return ("tox", _gia_tri_tuy_chon(vi_tri, ("-c", "--conf"), "tox.ini"))
    if ten == "nox":
        return ("script", _gia_tri_tuy_chon(vi_tri, ("-f", "--noxfile"), "noxfile.py"))
    if ten == "pre-commit":
        return ("precommit", _gia_tri_tuy_chon(vi_tri, ("-c", "--config"), ".pre-commit-config.yaml"))
    if w.startswith(("./", "../")) or w.endswith((".sh", ".bash", ".py")):
        return ("script" if w.endswith(".py") else "shell", w)
    return None


def _loi_goi_trong_lenh(van_ban: str, sau: int = 0) -> list[tuple[str, str, str]]:
    """Mọi lời gọi tệp trong một khối lệnh shell: `[(loại, đích, thư mục `cd` tích luỹ)]`. Thân heredoc không phải lệnh
    của khối — TRỪ khi một trình thông dịch đọc nó làm mã (lượt sửa Codex lượt 2, mục 3c): thân Python (`python - <<'PY'`)
    ⇒ theo như script Python; thân shell (`bash <<'EOF'`, `cat <<EOF | sh`) ⇒ theo như khối lệnh. `bash -c "<mã>"` ⇒ theo
    mã ấy."""
    lenh_con, cac_than = _tach_heredoc(van_ban)
    ra: list[tuple[str, str, str]] = []
    cd = ""
    for lenh in _lenh_logic(lenh_con):
        for d in _doan_lenh(lenh):
            g = _loi_goi_trong_doan(d)
            if g is None:
                continue
            if g[0] == "cd":
                if g[1] and not re.search(r"[$`~]", g[1]) and not g[1].startswith("/") and g[1] != "-":
                    cd = posixpath.normpath(posixpath.join(cd, g[1]))
                continue
            if g[0] == "lenh":
                if sau < 4:
                    ra += [(l, x, posixpath.normpath(posixpath.join(cd, c)) if cd else c) for l, x, c in _loi_goi_trong_lenh(g[1], sau + 1)]
                continue
            ra.append((g[0], g[1], cd))
    for mo, than in cac_than:
        loai = _loai_than_heredoc(mo)
        if loai == "python":
            # Lượt sửa Codex lượt 4: heredoc KHÔNG nháy ⇒ shell thay `$X` / `${…}` / `$(…)` / backtick trong thân TRƯỚC khi Python
            # đọc — `subprocess.run([..., "pytest", "$CO"])` chạy với giá trị của `$CO`, còn bộ quét chỉ thấy chuỗi `"$CO"`.
            # Không giải tĩnh được ⇒ ĐỎ (heredoc có nháy: thân là dữ liệu nguyên văn, giữ như cũ).
            if not _HEREDOC.search(mo).group(1) and _co_thay_the_shell(than):
                ra.append(
                    ("shell", "%s — thân Python của heredoc KHÔNG nháy có `$` / backtick chưa thoát (shell thay trước khi "
                     "Python đọc): %s" % (_GIA_TRI_TINH, mo.strip()[:80]), "")
                )
            ra += _loi_goi_trong_python(than)
        elif loai == "shell" and sau < 4:
            ra += _loi_goi_trong_lenh(than, sau + 1)
    return ra


def _loai_than_heredoc(mo: str) -> str | None:
    """Dòng mở heredoc ⇒ "python" nếu một lệnh Python đứng trong dòng (như bản trước); "shell" nếu một shell đọc thân làm MÃ
    (không có tệp script: `bash <<EOF`, `bash -s <<EOF`, `cat <<EOF | sh`); `None` = thân là dữ liệu (`cat > x <<EOF`,
    `bash x.sh <<EOF` — x.sh được theo riêng). Lệnh chạy hộ (`docker compose exec -T backend python - <<PY`) được bỏ qua."""
    loai = None
    for d in _doan_lenh(mo):
        d = _lenh_that(d)
        if not d:
            continue
        ten = _ten_lenh(d[0])
        if _LA_PYTHON.fullmatch(ten):
            return "python"
        if ten in _LENH_SHELL:
            vi_tri = [t for t in d[1:] if not t.startswith(("<", ">")) and not _CHUYEN_HUONG.match(t)]
            j = 0
            while j < len(vi_tri) and vi_tri[j][:1] in "-+" and vi_tri[j] != "-":
                if not vi_tri[j].startswith("--") and "c" in vi_tri[j][1:]:
                    break
                j += 2 if vi_tri[j][-1] in "oO" and not vi_tri[j].startswith("--") else 1
            else:
                if j >= len(vi_tri) or vi_tri[j] == "-":
                    loai = "shell"
    return loai


def _co_cam_heredoc_python(van_ban: str) -> list[str]:
    """Thân heredoc của một lời gọi Python (`python - <<'PY'`) là mã Python — canh như script Python."""
    thay: list[str] = []
    for mo, than in _tach_heredoc(van_ban)[1]:
        if _loai_than_heredoc(mo) == "python":
            thay += _co_cam_trong_script(than)
    return thay


def _chuan_wd(wd) -> str:
    """`working-directory` ⇒ đường tương đối từ gốc kho (`${{ github.workspace }}` bỏ đi; còn biểu
    thức ⇒ "" — thử từ gốc)."""
    if not isinstance(wd, str):
        return ""
    wd = re.sub(r"^\$\{\{\s*github\.workspace\s*\}\}/?", "", wd.strip())
    return "" if "$" in wd else posixpath.normpath(wd) if wd.strip("./") else ""


def _khoi_run_cua_yaml(noi_dung: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Workflow / action cục bộ ⇒ `([(thư mục làm việc, run, shell)], [`uses: ./…`])` — thư mục /
    shell: bước > job > workflow."""
    cay = yaml.safe_load(noi_dung)
    if not isinstance(cay, dict):
        return [], []

    def mac_dinh(nut, khoa):
        d = nut.get("defaults") if isinstance(nut, dict) else None
        r = d.get("run") if isinstance(d, dict) else None
        return r.get(khoa) if isinstance(r, dict) else None

    khoi: list[tuple[str, str, str]] = []
    uses: list[str] = []

    def buoc(cac, wd0, sh0):
        for b in cac if isinstance(cac, list) else []:
            if not isinstance(b, dict):
                continue
            if isinstance(b.get("uses"), str) and b["uses"].startswith("./"):
                uses.append(b["uses"])
            if isinstance(b.get("run"), str):
                sh = b.get("shell", sh0)
                khoi.append((_chuan_wd(b.get("working-directory", wd0)), b["run"], sh if isinstance(sh, str) else ""))

    jobs = cay.get("jobs")
    for job in jobs.values() if isinstance(jobs, dict) else []:
        if not isinstance(job, dict):
            continue
        if isinstance(job.get("uses"), str) and job["uses"].startswith("./"):
            uses.append(job["uses"])
        buoc(
            job.get("steps"),
            mac_dinh(job, "working-directory") or mac_dinh(cay, "working-directory"),
            mac_dinh(job, "shell") or mac_dinh(cay, "shell"),
        )
    runs = cay.get("runs")
    if isinstance(runs, dict):
        buoc(runs.get("steps"), None, None)
    return khoi, uses


def _van_ban_lenh(loai: str, noi_dung: str) -> str:
    """Văn bản LỆNH SHELL mà một nguồn không phải workflow sẽ chạy (Makefile: dòng công thức; tox: mọi dòng ngoài tiêu đề
    mục; pre-commit: `entry` + `args` của từng hook)."""
    if loai == "make":
        return "\n".join(d[1:] for d in noi_dung.splitlines() if d.startswith("\t"))
    if loai == "tox":
        return "\n".join(
            re.sub(r"^\s*[\w-]+\s*=", "", d) for d in noi_dung.splitlines() if not d.lstrip().startswith(("[", "#", ";"))
        )
    if loai == "precommit":
        cay = yaml.safe_load(noi_dung)
        dong = []
        for repo in (cay or {}).get("repos") or [] if isinstance(cay, dict) else []:
            for hook in (repo or {}).get("hooks") or [] if isinstance(repo, dict) else []:
                if isinstance(hook, dict) and hook.get("entry"):
                    phan = [" ".join(str(hook["entry"]).split()), *(str(a) for a in hook.get("args") or [])]
                    dong.append(" ".join(phan))
        return "\n".join(dong)
    return noi_dung


def _chuoi_hang(n):
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


#: Dấu thay cho biểu thức Actions `${{ … }}` trong mã Python (hợp lệ cả trong chuỗi lẫn làm tên).
_GH_BIEU_THUC = "__GH_BIEU_THUC__"


def _parse_python(noi_dung: str) -> ast.AST:
    """Parse mã Python (cả thân heredoc trong workflow: `${{ … }}` thay bằng dấu `_GH_BIEU_THUC`, thụt lề đồng đều được gỡ).

    Lượt sửa Codex lượt 5 (K3): Actions thay `${{ … }}` vào văn bản `run:` TRƯỚC khi shell / Python chạy — nháy của dấu heredoc
    (`<<'EOF'`) không che. Bản trước thay bằng tên `__GH__` ⇒ trong chuỗi nó thành HẰNG `"__GH__"` (`"${{ inputs.co }}"` với
    `co = -l` được đọc như một đối số vô hại). Nay dấu riêng `_GH_BIEU_THUC` được nhận ra (`_co_bieu_thuc_gh`) là giá trị ĐỘNG.

    Lượt sửa Codex lượt 6 (K2c): biểu thức trải NHIỀU dòng (`'''${{ inputs.co⏎ }}'''`) không khớp mẫu một dòng nên chuỗi giữ
    nguyên `${{` — `_chuoi_mang_dau_gh` coi `${{` còn sót là dấu. KHÔNG bật `re.DOTALL` ở đây: một `${{` lẻ (chữ trong docstring
    của tệp `.py`, ví dụ `.github/scripts/nightly_regression_plan.py:26`) sẽ nuốt MÃ tới `}}` kế tiếp — mã bị nuốt biến mất khỏi
    phép quét mà vẫn parse được (xanh giả); giữ `${{` trong chuỗi thì không mất gì."""
    return ast.parse(textwrap.dedent(re.sub(r"\$\{\{.*?\}\}", _GH_BIEU_THUC, noi_dung)))


def _chuoi_mang_dau_gh(s: str) -> bool:
    """Chuỗi mang biểu thức Actions: dấu `_GH_BIEU_THUC` (biểu thức một dòng đã thay) HOẶC `${{` còn sót — biểu thức trải nhiều
    dòng (lượt sửa Codex lượt 6, K2c). MỘT nguồn cho hằng chuỗi (bộ đọc cờ), token chuỗi lệnh pytest và `hang()` của bộ quét
    lời gọi."""
    return _GH_BIEU_THUC in s or "${{" in s


#: Trần số tầng TÊN khi theo một giá trị (`a8 = a7`, …, `a1 = a0`). Vượt trần ⇒ coi là ĐỘNG (fail-closed — lượt sửa Codex lượt 6,
#: K2d: bản trước trả `False` ⇒ dấu `${{ … }}` ở cuối một chuỗi bí danh dài mất hẳn).
_TRAN_THEO_TEN = 6


def _theo_ten(e, gan: dict | None, la_dau, sau: int = 0, da_xet: frozenset = frozenset()) -> bool:
    """`e` — hoặc giá trị của một tên trong `e`, theo bảng `gan` (tên ⇒ các biểu thức nguồn) — có nút thoả `la_dau`.

    Vượt `_TRAN_THEO_TEN` tầng tên ⇒ `True` (không theo hết thì KHÔNG coi là sạch). Tên đã xét trên đường đang theo ⇒ bỏ
    (vòng `a = b` / `b = a` không mang thêm giá trị nào; không để vòng đẩy chạm trần thành đỏ nhầm)."""
    if e is None:
        return False
    if sau > _TRAN_THEO_TEN:
        return True
    for x in ast.walk(e):
        if la_dau(x):
            return True
        if isinstance(x, ast.Name) and gan and x.id not in da_xet:
            if any(_theo_ten(g, gan, la_dau, sau + 1, da_xet | {x.id}) for g in gan.get(x.id, [])):
                return True
    return False


def _nut_mang_dau_gh(x) -> bool:
    return (isinstance(x, ast.Constant) and isinstance(x.value, str) and _chuoi_mang_dau_gh(x.value)) or (
        isinstance(x, ast.Name) and x.id == _GH_BIEU_THUC
    )


def _co_bieu_thuc_gh(e, gan: dict | None = None, sau: int = 0) -> bool:
    """Nút `e` mang giá trị biểu thức Actions (`_GH_BIEU_THUC`): hằng chuỗi chứa dấu (kể cả phần chữ của f-string), tên trần là
    dấu (`${{ … }}` không nằm trong chuỗi), hoặc tên mà một phép ràng buộc của nó mang dấu (`gan`: tên ⇒ các biểu thức nguồn —
    `_nguon_gia_tri`)."""
    return _theo_ten(e, gan, _nut_mang_dau_gh, sau)


#: Tên đọc biến môi trường của tiến trình (`os.environ`, `os.getenv`, `from os import environ, getenv`).
_TEN_DOC_MOI_TRUONG = {"environ", "environb", "getenv", "getenvb"}
#: Thuộc tính đọc đối số dòng lệnh của tiến trình: `sys.argv` — và `s.argv` sau `import sys as s`, nên khớp theo TÊN thuộc tính,
#: không theo tên mô-đun. Tên TRẦN `argv` thì KHÔNG khớp theo tên (tham số `argv` của hàm chính là thường — kho thật có
#: `tests-e2e/session-survival/kiem-phien.py:71-75`, `main(argv)` rồi `Path(argv[1])`): chỉ khớp khi nó là bí danh import (dưới).
_TEN_THUOC_TINH_DOC_ARGV = {"argv"}
#: `from M import N [as X]` gắn `X` vào một nguồn động ngoài tệp: `from os import environ as E` rồi `E["CO"]`, `from sys import
#: argv as A` rồi `A[1]` — tên `X` không lộ gì, phải theo bí danh (`_rang_buoc_cua_import`).
_NGUON_DONG_TU_IMPORT = {("os", ten) for ten in _TEN_DOC_MOI_TRUONG} | {("sys", "argv")}


def _nut_nguon_dong_ngoai(x, ten_dong: frozenset = frozenset()) -> bool:
    return (isinstance(x, ast.Attribute) and (x.attr in _TEN_DOC_MOI_TRUONG or x.attr in _TEN_THUOC_TINH_DOC_ARGV)) or (
        isinstance(x, ast.Name) and (x.id in _TEN_DOC_MOI_TRUONG or x.id in ten_dong)
    )


def _doc_nguon_dong_ngoai(e, gan: dict | None = None, ten_dong: frozenset = frozenset()) -> bool:
    """Nút `e` ĐỌC một nguồn động NGOÀI tệp — biến môi trường hoặc `sys.argv` — trực tiếp (`os.environ["CO"]`, `.get`,
    `os.getenv`, `sys.argv[1]`, trong f-string / biểu thức), qua bí danh import (`ten_dong`: `from os import environ as E`,
    `from sys import argv as A`) hoặc qua tên (`co = os.getenv("CO")`, `e = os.environ`, `co = sys.argv[1]`).

    Lượt sửa Codex lượt 6 (K2b): giá trị môi trường không giải tĩnh được — `env:` của workflow (`CO: ${{ inputs.co }}`),
    `$GITHUB_ENV` của bước trước, `os.environ["CO"] = "${{ … }}"` đều đặt được nó. Lượt sửa Codex lượt 7 (K1): `sys.argv` cùng
    loại — `env: CO: ${{ inputs.co }}` rồi `python x.py "$CO"` đưa giá trị vào `sys.argv[1]` — và bí danh import của `os.environ`
    mất dấu vì `E` không phải tên trong `_TEN_DOC_MOI_TRUONG`."""
    return _theo_ten(e, gan, lambda x: _nut_nguon_dong_ngoai(x, ten_dong))


def _la_gan_don(p, dich=None) -> bool:
    """`p` là phép gán ĐƠN cho một tên: `x = v` (một đích) hoặc `x: T = v` (`AnnAssign` CÓ giá trị — lượt sửa Codex lượt 6, K2a:
    bản trước chỉ nhận `Assign` ⇒ `co: str = "${{ inputs.co }}"` / `co: str = "-l"` thành "không phải gán đơn" và đối số pytest
    `co` bị bỏ qua). `dich` cho trước ⇒ đích phải đúng là nút ấy. MỘT nguồn cho mọi bảng gán / ràng buộc / vị trí bí danh (§6):
    `_co_cam_addopts_python`, `_HamChay`, bộ đọc cờ, `_loi_goi_trong_python`."""
    if isinstance(p, ast.Assign) and len(p.targets) == 1:
        t = p.targets[0]
    elif isinstance(p, ast.AnnAssign) and p.value is not None:
        t = p.target
    else:
        return False
    return isinstance(t, ast.Name) and (dich is None or t is dich)


def _gia_tri_gan_don(n, cha: dict):
    """Giá trị gán ĐƠN cho tên `n` (nút `Name` ghi) — `None` nếu `n` không được gắn bằng phép gán đơn (`_la_gan_don`)."""
    p = cha.get(n)
    return p.value if _la_gan_don(p, n) else None


def _nguon_gia_tri(n, cha: dict):
    """Biểu thức mà giá trị của tên `n` (nút `Name` ghi) có thể lấy từ đó — RỘNG hơn `_gia_tri_gan_don`, chỉ dùng để THEO DẤU
    giá trị động (`_co_bieu_thuc_gh`, `_doc_nguon_dong_ngoai`), không dùng để đọc hằng: gán (kể cả nhiều đích, giải nén bộ `a, b =
    …`), `x: T = v`, `x += v`, `(x := v)`, `for x in v`, comprehension, `with v as x`. Lượt sửa Codex lượt 6 (K2a, anh em của
    `AnnAssign`): bản trước chỉ theo gán đơn ⇒ `co, _ = "${{ inputs.co }}", 1` / `for co in [...]` / `(co := …)` mất dấu."""
    x, p = n, cha.get(n)
    while isinstance(p, (ast.Tuple, ast.List, ast.Starred)):
        x, p = p, cha.get(p)
    if isinstance(p, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.NamedExpr)):
        return p.value
    if isinstance(p, (ast.For, ast.AsyncFor, ast.comprehension)) and p.target is x:
        return p.iter
    if isinstance(p, ast.withitem) and p.optional_vars is x:
        return p.context_expr
    return None


# ── Lượt sửa Codex lượt 3 (K1): MỘT phép nhận diện "hàm chạy" cho CẢ bộ đọc cờ lẫn bộ quét lời gọi ──────────────────────────
# Bản trước tin theo TÊN: bộ đọc cờ coi mọi hàm tên `run` / `call` / `Popen` … là "hàm chạy, không sửa dãy" (nên `def run(cmd):
# cmd.append("-l"); …` lọt), bộ quét lời gọi bỏ qua lời gọi tên `run` không quy được về subprocess (nên `run = functools.partial(
# subprocess.run, check=True)` + `run(cmd)` với `cmd` sửa sau khi tạo lọt). Nay một lời gọi là "hàm chạy" khi và chỉ khi biểu thức
# hàm QUY ĐƯỢC — qua `import` / `from … import … as …`, bí danh gán một lần (`run = subprocess.run`, `sp = subprocess`),
# `functools.partial(...)` (đối số gắn trước được ghép vào) — về đúng một hàm của `_HAM_CHAY_THEO_MO_DUN`.
#: Tên GIỐNG hàm chạy tiến trình. Lời gọi mang tên này mà KHÔNG quy được về hàm chạy thật — hàm tự định nghĩa cùng tên
#: (`def run(cmd): …`), phương thức của đối tượng lạ (`session.run`), tên gắn nhiều lần / tham số, hàm cùng tên của mô-đun
#: ngoài `_HAM_CHAY_THEO_MO_DUN` — ⇒ ĐỎ. Họ `os.exec*` / `os.spawn*` ghi ĐÚNG tên (`execute` / `exec_module` không phải).
_TEN_GIONG_HAM_CHAY = re.compile(
    r"run|call|check_call|check_output|Popen|system|popen|getoutput|getstatusoutput|create_subprocess_(?:exec|shell)"
    r"|exec[lv]p?e?|spawn[lv]p?e?|posix_spawnp?"
)
#: Tên mô-đun coi là CHÍNH mô-đun ấy khi tệp KHÔNG gắn tên đó (đoạn mã mẫu không `import`) — như `pytest` ở bộ đọc cờ.
_MO_DUN_NGAM = ("subprocess", "os", "asyncio", "functools", "shlex")
#: Hàm builtin chỉ ĐỌC dãy (in / đếm / ép chuỗi): chỉ tin khi tệp KHÔNG gắn lại tên ấy (`def print(c): c.append("-l")`).
_BUILTIN_CHI_DOC = {"print", "len", "str", "repr"}
#: Kiểu của hàm chạy THẬT (`_HAM_CHAY_THEO_MO_DUN`): dãy, chuỗi lệnh, đối số rời, họ exec / spawn.
_KIEU_CHAY = ("day", "chuoi", "roi", "exec")


def _gan_trong_than_class(gan, cha: dict) -> bool:
    """Phép RÀNG BUỘC tên `gan` — phép gán, `import`, `from … import` — thuộc THÂN CLASS, kể cả lồng trong `if` / `try` /
    `with` / `for` của thân ấy (phạm vi gần nhất là class).

    Lượt sửa Codex lượt 4: tên gắn ở đó là THUỘC TÍNH LỚP — tới được qua `self.x` / `Lop.x`, thứ phép nhận diện không giải. Bản
    trước coi `class R: chay = functools.partial(subprocess.run, check=True)` là "gán bí danh theo được", còn `self.chay(cmd)`
    không quy được và tên `chay` không giống hàm chạy ⇒ `cmd` dựng bằng `shlex.split` rồi nối `-l` lọt hẳn. Nay mọi phép gán
    trong thân class của hàm chạy / mô-đun chạy tiến trình / `pytest` / dãy lệnh pytest ⇒ đường không theo được ⇒ ĐỎ.

    Lượt sửa Codex lượt 5 (K1): `import` / `from … import` cũng là phép ràng buộc — `class R: from subprocess import run as
    chay` rồi `R.chay(cmd)` lọt y như phép gán (lượt 4 chỉ xét phép gán). Dùng chung cho cả hai bộ: `_HamChay.duong_khong_theo`
    (hàm chạy / mô-đun chạy tiến trình) và bộ đọc cờ (`pytest`, `pytest.main`)."""
    p = cha.get(gan)
    while p is not None and not isinstance(p, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
        p = cha.get(p)
    return isinstance(p, ast.ClassDef)


def _rang_buoc_cua_import(n) -> list[tuple[str, tuple]]:
    """`import` / `from … import` ⇒ `[(tên gắn, giá trị)]`, giá trị `("mo-dun", M)` | `("ham", M, tên, (), ())` — MỘT nguồn cho
    phép giải bí danh (`_HamChay`), bộ đọc cờ (bí danh `pytest` / `pytest.main`) và phép kiểm import trong thân class (lượt sửa
    Codex lượt 5). `from M import *` không gắn tên nào biết được ⇒ bỏ (tên dùng sau đó là tên lạ)."""
    if isinstance(n, ast.Import):
        return [(a.asname or a.name.split(".")[0], ("mo-dun", a.name if a.asname else a.name.split(".")[0])) for a in n.names]
    if isinstance(n, ast.ImportFrom):
        return [(a.asname or a.name, ("ham", n.module or "", a.name, (), ())) for a in n.names if a.name != "*"]
    return []


class _HamChay:
    """Nhận diện hàm chạy tiến trình trong MỘT cây AST (dùng chung: `_doi_so_pytest_trong_python`, `_loi_goi_trong_python`).

    `giai(biểu thức)` ⇒ `("mo-dun", M)` | `("ham", M, tên, đối số gắn trước, keyword gắn trước)` | `("tu-dinh-nghia", tên)` |
    `None` (không quy được). Gắn tên: gán đơn một lần, `import`, `from … import`, `def` / `class` / `lambda` — gắn hai lần trở
    lên, tham số, `for` / `with` / gán bộ … ⇒ không quy được (không đoán)."""

    def __init__(self, cay: ast.AST, cha: dict):
        self.cay, self.cha = cay, cha
        self.rang_buoc: dict[str, list] = {}

        def ghi(ten, v):
            ds = self.rang_buoc.setdefault(ten, [])
            if not (isinstance(v, tuple) and v in ds):  # `import subprocess` lặp lại ở hai hàm vẫn là MỘT mô-đun
                ds.append(v)

        for n in ast.walk(cay):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                ghi(n.id, _gia_tri_gan_don(n, cha))  # lượt sửa Codex lượt 6 (K2a): cả `chay: Callable = subprocess.run`
            elif isinstance(n, ast.arg):
                ghi(n.arg, None)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                ghi(n.name, n)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for ten, v in _rang_buoc_cua_import(n):
                    ghi(ten, v)

    def giai(self, e, sau: int = 0):
        if e is None or sau > 8:
            return None
        if isinstance(e, ast.Name):
            rb = self.rang_buoc.get(e.id)
            if not rb:
                return ("mo-dun", e.id) if e.id in _MO_DUN_NGAM else None
            if len(rb) != 1 or rb[0] is None:
                return None
            v = rb[0]
            if isinstance(v, tuple):
                return v
            if isinstance(v, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                return ("tu-dinh-nghia", e.id)
            return self.giai(v, sau + 1)
        if isinstance(e, ast.Attribute):
            g = self.giai(e.value, sau + 1)
            return ("ham", g[1], e.attr, (), ()) if g and g[0] == "mo-dun" else None
        if isinstance(e, ast.Lambda):
            return ("tu-dinh-nghia", "lambda")
        if isinstance(e, ast.Call) and e.args and self.la_partial(e, sau):
            g = self.giai(e.args[0], sau + 1)
            if g and g[0] == "ham":
                return ("ham", g[1], g[2], (*g[3], *e.args[1:]), (*g[4], *e.keywords))
            return g if g and g[0] == "tu-dinh-nghia" else None
        return None

    def la_partial(self, c: ast.Call, sau: int = 0) -> bool:
        g = self.giai(c.func, sau + 1)
        return bool(g) and g[0] == "ham" and (g[1], g[2]) == ("functools", "partial") and not g[3]

    @staticmethod
    def kieu_cua(md: str, ten: str) -> str | None:
        """Kiểu của hàm chạy THẬT `md.ten` (`_HAM_CHAY_THEO_MO_DUN`, họ `os.exec*` / `os.spawn*`); `None` nếu không phải."""
        if md == "os" and re.fullmatch(r"exec[lv]p?e?|spawn[lv]p?e?|posix_spawnp?", ten):
            return "exec"
        return _HAM_CHAY_THEO_MO_DUN.get(md, {}).get(ten)

    def kieu(self, c: ast.Call) -> tuple[str | None, str | None, list, list]:
        """Lời gọi ⇒ `(kiểu, tên hàm, đối số hiệu lực, keyword hiệu lực)` — đối số hiệu lực = gắn trước (partial) + tại chỗ gọi.
        Kiểu ∈ `_KIEU_CHAY` (hàm chạy thật); "khong-ro" (tên giống hàm chạy mà KHÔNG quy được ⇒ ĐỎ); `None` (không phải hàm
        chạy — kể cả hàm ĐÃ BIẾT của mô-đun chạy tiến trình mà không chạy gì: `asyncio.run`, `os.getcwd`)."""
        g = self.giai(c.func)
        if g and g[0] == "ham":
            md, ten = g[1], g[2]
            k = self.kieu_cua(md, ten)
            if k:
                return k, ten, [*g[3], *c.args], [*g[4], *c.keywords]
            if md in _HAM_CHAY_THEO_MO_DUN or not _TEN_GIONG_HAM_CHAY.fullmatch(ten):
                return None, ten, c.args, c.keywords
            return "khong-ro", ten, c.args, c.keywords
        f = c.func
        ten = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
        return ("khong-ro" if ten and _TEN_GIONG_HAM_CHAY.fullmatch(ten) else None), ten, c.args, c.keywords

    def chi_doc(self, c: ast.Call) -> bool:
        """Hàm chỉ ĐỌC dãy — cũng không tin theo tên: builtin không bị gắn lại; `"<hằng>".join(…)`; `shlex.join` / `shlex.quote`."""
        f = c.func
        if isinstance(f, ast.Name) and f.id in _BUILTIN_CHI_DOC and f.id not in self.rang_buoc:
            return True
        if isinstance(f, ast.Attribute) and f.attr == "join" and _chuoi_hang(f.value) is not None:
            return True
        g = self.giai(f)
        return bool(g) and g[0] == "ham" and (g[1], g[2]) in (("shlex", "join"), ("shlex", "quote")) and not g[3]

    def _vi_tri_theo_duoc(self, e) -> bool:
        p = self.cha.get(e)
        if isinstance(p, ast.Call) and p.func is e:
            return True
        if _la_gan_don(p) and p.value is e:  # lượt sửa Codex lượt 6 (K2a): cùng nguồn "gán đơn" với bảng ràng buộc
            return not _gan_trong_than_class(p, self.cha)  # thuộc tính lớp: `self.chay(…)` không giải được
        return isinstance(p, ast.Call) and bool(p.args) and p.args[0] is e and self.la_partial(p) and self._vi_tri_theo_duoc(p)

    def duong_khong_theo(self) -> list[str]:
        """Hàm chạy thật / mô-đun chạy tiến trình dùng ở chỗ phép nhận diện KHÔNG theo được ⇒ lý do (để ĐỎ): truyền đi
        (`map(subprocess.run, ds)`, `ex.submit(run, cmd)`), `getattr(subprocess, "run")`, nạp động (`importlib.import_module(
        "subprocess")`), gán / `import` trong THÂN CLASS (thuộc tính lớp — lượt 4: gán, lượt 5: import). Theo được = được GỌI,
        gán làm bí danh, hoặc là hàm của `functools.partial` ở chỗ theo được."""
        ra: list[str] = []
        for n in ast.walk(self.cay):
            if isinstance(n, (ast.Name, ast.Attribute)) and isinstance(n.ctx, ast.Load):
                g = self.giai(n)
                if not g or self._vi_tri_theo_duoc(n):
                    continue
                p = self.cha.get(n)
                if g[0] == "mo-dun" and g[1] in _HAM_CHAY_THEO_MO_DUN and not (isinstance(p, ast.Attribute) and p.value is n):
                    ra.append("mô-đun %s dùng qua đường không theo được: %s" % (g[1], ast.unparse(p or n)[:120]))
                elif g[0] == "ham" and self.kieu_cua(g[1], g[2]):
                    ra.append("hàm chạy %s.%s dùng qua đường không theo được: %s" % (g[1], g[2], ast.unparse(p or n)[:120]))
            elif isinstance(n, ast.Call) and n.args and _chuoi_hang(n.args[0]) in _HAM_CHAY_THEO_MO_DUN:
                f = n.func
                if (f.id if isinstance(f, ast.Name) else getattr(f, "attr", None)) in ("import_module", "__import__"):
                    ra.append("nạp động mô-đun chạy tiến trình: %s" % ast.unparse(n)[:120])
            elif isinstance(n, (ast.Import, ast.ImportFrom)) and _gan_trong_than_class(n, self.cha):
                # Lượt sửa Codex lượt 5 (K1): import trong THÂN CLASS là thuộc tính lớp (`R.chay(cmd)`) — không theo được.
                for _, v in _rang_buoc_cua_import(n):
                    if v[0] == "mo-dun" and v[1] in _HAM_CHAY_THEO_MO_DUN:
                        ra.append(
                            "mô-đun %s nhập trong THÂN CLASS (thuộc tính lớp — không theo được): %s" % (v[1], ast.unparse(n)[:120])
                        )
                    elif v[0] == "ham" and self.kieu_cua(v[1], v[2]):
                        ra.append(
                            "hàm chạy %s.%s nhập trong THÂN CLASS (thuộc tính lớp — không theo được): %s"
                            % (v[1], v[2], ast.unparse(n)[:120])
                        )
        return ra


def _doi_so_pytest_trong_python(noi_dung: str) -> tuple[list[list[str]], list[str]]:
    """`(các danh sách đối số pytest, các dãy không phân tích được)` — MỖI ĐIỂM GỌI một danh sách,
    chỉ phần đứng SAU `pytest`.

    Lời gọi pytest: dãy (list / tuple, hoặc đối số rời của `run` / `call` / `Popen` …) có hằng
    `"pytest"` ở đầu hoặc ngay sau `"-m"`; `pytest.main([...])` / `main([...])` nhập từ pytest; chuỗi
    lệnh `"python -m pytest …"`. Phần tử: hằng chuỗi; tên gán ĐÚNG MỘT lần bằng hằng; `*x` với `x` là
    `*args` của hàm bao (lấy từ MỌI điểm gọi hàm ấy trong tệp, mỗi điểm một danh sách) hoặc gán đúng
    một lần bằng list / tuple. `*x` khác ⇒ không phân tích được (fail-closed). Giá trị tính toán khác
    (đường dẫn, f-string, lời gọi) không phải cờ hằng ⇒ bỏ qua.

    Lượt sửa Codex lượt 2 (CHẶN): đọc literal lúc TẠO dãy là chưa đủ — `cmd = [..., "pytest", "-q"]` rồi
    `cmd.append("-l")` (`.extend` / `.insert` / `+=` / `cmd[i] = …` / `cmd + [...]` / chép ra `[*cmd, …]` /
    truyền cho một hàm có thể sửa) thì dãy chạy THẬT khác dãy đã đọc. Nay dãy lệnh pytest phải đi THẲNG vào
    hàm chạy (`pytest.main`, hàm chạy thật — `_HamChay`), hoặc được gán cho MỘT tên mà trong phạm vi của nó tên ấy
    gán đúng một lần và chỉ được dùng làm đối số hàm chạy / hàm chỉ đọc (`_HamChay.chi_doc`, f-string). Khác đi ⇒
    "không phân tích được" ⇒ ĐỎ. Cùng luật cho tên giữ PHẦN đối số (`*CO`, `pytest.main(ds)`); dãy dựng
    bằng `+` chỉ chấp nhận khi MỌI vế là literal list / tuple.

    Lượt sửa Codex lượt 3 (K1): "hàm chạy" / "hàm chỉ đọc" không còn tin theo TÊN — phải quy được (import, bí danh,
    `functools.partial`) về hàm thật (`_HamChay`); `def run(cmd): cmd.append("-l")` rồi `run([... "pytest" ...])` ⇒ ĐỎ.
    Đối số rời của hàm chạy thật (`asyncio.create_subprocess_exec(sys.executable, "-m", "pytest", "-l")`, `os.execl*`)
    được đọc theo đối số HIỆU LỰC (kể cả phần gắn trước qua `partial`).

    Lượt sửa Codex lượt 5 (K3): đối số pytest (phần tử dãy, kể cả qua tên gán; token của chuỗi lệnh) mang biểu thức Actions
    `${{ … }}` ⇒ không phân tích được ⇒ ĐỎ — Actions thay nó trước khi Python chạy, nháy của heredoc không che.

    Lượt sửa Codex lượt 6 (K2): đường mất dấu đã đóng — (a) `co: str = …` là gán đơn (`_la_gan_don`), dấu theo MỌI phép ràng
    buộc (`_nguon_gia_tri`: giải nén bộ, `for`, `:=` …); (b) đối số pytest ĐỌC biến môi trường ⇒ ĐỎ (`_doc_nguon_dong_ngoai`) bất
    kể nguồn có ghi hay không — ranh giới: chỉ ở chỗ đối số pytest, ghi / đọc môi trường ở chỗ khác không đỏ; (c) `${{` sót của
    biểu thức nhiều dòng là dấu (`_chuoi_mang_dau_gh`); (d) vượt trần tầng tên ⇒ coi là động (`_theo_ten`).

    Lượt sửa Codex lượt 7 (K1): phần tử đối số pytest KHÔNG phải hằng vẫn bị `mo_rong` BỎ QUA im lặng (`sys.argv[1]`, `str(tep)`,
    `"--junitxml=" + str(bao_cao)`) — đã ĐO trên kho thật: 3 phần tử, đều ở `tests-e2e/session-survival/kiem-phien.py` (đường
    dẫn tệp test, tham số `argv` của hàm chính) ⇒ KHÔNG đổi nhánh bỏ qua thành ĐỎ (kho thật sẽ đỏ). Đóng đường tự nhiên nhất thay
    vào đó: `sys.argv` (mọi dạng chỉ số / lát, qua tên, qua bí danh `from sys import argv as A`) và bí danh import của
    `os.environ` / `os.getenv` (`from os import environ as E`) thành nguồn động (`_doc_nguon_dong_ngoai`). Còn lại là NỢ (bàn giao)."""
    cay = _parse_python(noi_dung)
    cha = {c: n for n in ast.walk(cay) for c in ast.iter_child_nodes(n)}
    goi_theo_ten: dict[str, list[ast.Call]] = {}
    gan: dict[str, list] = {}
    rang_buoc: dict[str, list] = {}
    nguon: dict[str, list] = {}  # lượt sửa Codex lượt 6 (K2a): mọi biểu thức nguồn của tên — chỉ để THEO DẤU giá trị động
    ten_dong: set[str] = set()  # lượt sửa Codex lượt 7 (K1): tên gắn bằng `from os import environ as E` / `from sys import argv as A`
    main_tu_pytest: set[str] = set()
    mo_dun_pytest: set[str] = {"pytest"}
    khong_ro: list[str] = []
    for n in ast.walk(cay):
        if isinstance(n, ast.Call):
            ten = n.func.id if isinstance(n.func, ast.Name) else n.func.attr if isinstance(n.func, ast.Attribute) else None
            if ten:
                goi_theo_ten.setdefault(ten, []).append(n)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            p = cha.get(n)
            don = _la_gan_don(p, n)  # lượt sửa Codex lượt 6 (K2a): cả `co: str = "-l"`
            gan.setdefault(n.id, []).append(p.value if don else None)
            rang_buoc.setdefault(n.id, []).append(p if don else None)
            nguon.setdefault(n.id, []).append(_nguon_gia_tri(n, cha))
        elif isinstance(n, ast.arg):
            gan.setdefault(n.arg, []).append(None)
            rang_buoc.setdefault(n.arg, []).append(None)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            # Lượt sửa Codex lượt 5 (K1): `class R: from pytest import main as chay` / `import pytest as pt` rồi `R.chay([...])` /
            # `R.pt.main([...])` — import trong THÂN CLASS là thuộc tính lớp, không phải bí danh theo được ⇒ ĐỎ (như phép gán, lượt 4).
            for ten, v in _rang_buoc_cua_import(n):
                if v[0] == "ham" and (v[1], v[2]) in _NGUON_DONG_TU_IMPORT:
                    ten_dong.add(ten)  # lượt sửa Codex lượt 7 (K1): `from os import environ as E` / `from sys import argv as A`
                    continue
                if v[:3] != ("ham", "pytest", "main") and v != ("mo-dun", "pytest"):
                    continue
                if _gan_trong_than_class(n, cha):
                    khong_ro.append(
                        "%s nhập trong THÂN CLASS (thuộc tính lớp — không theo được): %s"
                        % ("pytest.main" if v[0] == "ham" else "mô-đun pytest", ast.unparse(n)[:120])
                    )
                else:
                    (main_tu_pytest if v[0] == "ham" else mo_dun_pytest).add(ten)
    # Lượt sửa Codex lượt 2 (mục 2): bí danh — `import pytest as pt`, `from pytest import main as m`, `pt2 = pt`, `chay = pt.main`.
    for _ in range(3):
        for ten, cac_gt in gan.items():
            for g in cac_gt:
                if isinstance(g, ast.Name) and g.id in mo_dun_pytest:
                    mo_dun_pytest.add(ten)
                elif isinstance(g, ast.Name) and g.id in main_tu_pytest or (
                    isinstance(g, ast.Attribute) and g.attr == "main" and isinstance(g.value, ast.Name)
                    and g.value.id in mo_dun_pytest
                ):
                    main_tu_pytest.add(ten)
    for n in ast.walk(cay):
        # Đường tới pytest.main mà bộ đọc không theo được ⇒ ĐỎ: `getattr(pt, "main")`, truyền mô-đun / hàm đi nơi khác,
        # `importlib.import_module("pytest")` / `__import__("pytest")`.
        p = cha.get(n)
        # Lượt sửa Codex lượt 4: bí danh gán trong THÂN CLASS (`class R: m = pytest.main` rồi `R.m([...])`) là thuộc tính lớp —
        # không theo được ⇒ không phải bí danh.
        # Lượt sửa Codex lượt 6 (K2a): cùng nguồn "gán đơn" (`_la_gan_don`, cả `m: Any = pytest.main`); `n` phải là GIÁ TRỊ
        # (chú thích kiểu `x: pytest.X = …` không gắn `x` vào pytest).
        la_bi_danh = _la_gan_don(p) and p.value is n and not _gan_trong_than_class(p, cha)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and not la_bi_danh:
            if n.id in mo_dun_pytest and not isinstance(p, ast.Attribute):
                khong_ro.append("mô-đun pytest dùng qua đường không theo được: %s" % ast.unparse(p)[:120])
            elif n.id in main_tu_pytest and not (isinstance(p, ast.Call) and p.func is n):
                khong_ro.append("pytest.main dùng qua đường không theo được: %s" % ast.unparse(p)[:120])
        elif (
            isinstance(n, ast.Attribute) and n.attr == "main" and isinstance(n.value, ast.Name)
            and n.value.id in mo_dun_pytest and not (isinstance(p, ast.Call) and p.func is n) and not la_bi_danh
        ):
            khong_ro.append("pytest.main dùng qua đường không theo được: %s" % ast.unparse(p)[:120])
        elif (
            isinstance(n, ast.Call) and n.args and _chuoi_hang(n.args[0]) == "pytest"
            and (n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", None)) in ("import_module", "__import__")
        ):
            khong_ro.append("nạp pytest động: %s" % ast.unparse(n)[:120])

    def ham_bao(n):
        while n in cha:
            n = cha[n]
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                return n
        return None

    def ten_ham(f):
        return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None

    def la_pytest_main(c) -> bool:
        f = c.func
        return (
            isinstance(f, ast.Attribute) and f.attr == "main" and isinstance(f.value, ast.Name) and f.value.id in mo_dun_pytest
        ) or (isinstance(f, ast.Name) and f.id in main_tu_pytest)

    # Lượt sửa Codex lượt 3 (K1): "hàm chạy, không sửa dãy" = quy được về hàm chạy THẬT (`_HamChay`), không theo tên.
    hc = _HamChay(cay, cha)

    def la_ham_chay(c) -> bool:
        return hc.kieu(c)[0] in _KIEU_CHAY or la_pytest_main(c)

    diem: set[int] = set()  # id các literal dãy lệnh pytest (dãy được ĐỌC) — `*x` nằm trong đó là được phân tích

    def dung_an_toan(nm: ast.Name) -> bool:
        """Một lần ĐỌC tên giữ dãy: chỉ an toàn khi là đối số của hàm chạy / hàm chỉ đọc, `*x` trong lời gọi
        hàm chạy hoặc trong chính một dãy lệnh pytest đang được đọc, hoặc trong f-string."""
        p = cha.get(nm)
        if isinstance(p, ast.FormattedValue):
            return True
        if isinstance(p, ast.Starred):
            q = cha.get(p)
            return (isinstance(q, ast.Call) and p in q.args and la_ham_chay(q)) or (
                isinstance(q, (ast.List, ast.Tuple)) and id(q) in diem
            )
        if isinstance(p, ast.keyword):
            p = cha.get(p)
        elif isinstance(p, ast.Call) and nm not in p.args:
            return False
        return isinstance(p, ast.Call) and (la_ham_chay(p) or hc.chi_doc(p))

    def ten_bi_sua(ten: str, gan_nut) -> str | None:
        """Lý do (để ĐỎ) nếu `ten` — gắn bởi `gan_nut` — bị gắn lại / sửa / chép ra trong phạm vi của nó; `None` = an toàn."""
        pham_vi = ham_bao(gan_nut) or cay
        so_gan = 0
        for x in ast.walk(pham_vi):
            if isinstance(x, ast.Name) and x.id == ten:
                if not isinstance(x.ctx, ast.Load):
                    so_gan += 1
                elif not dung_an_toan(x):
                    return "dòng %d: %s" % (x.lineno, ast.unparse(cha.get(x, x))[:120])
            elif isinstance(x, ast.arg) and x.arg == ten:
                so_gan += 1
            elif isinstance(x, (ast.Global, ast.Nonlocal)) and ten in x.names:
                return "khai global / nonlocal"
        return None if so_gan == 1 else "gắn %d lần" % so_gan

    def kiem_ten(ten: str) -> str | None:
        rb = rang_buoc.get(ten, [])
        if len(rb) != 1 or rb[0] is None:
            return "gắn %d lần / không phải phép gán đơn" % len(rb)
        return ten_bi_sua(ten, rb[0])

    def mo_rong(cac, noi, sau):
        bien_the: list[list[str]] = [[]]
        for e in cac:
            if isinstance(e, ast.Starred):
                ds = giai_day(e.value, noi, sau)
                if ds is None:
                    khong_ro.append(ast.unparse(e))
                else:
                    bien_the = [b + c for b in bien_the for c in ds][:64]
                continue
            # Lượt sửa Codex lượt 5 (K3): giá trị do Actions thay — không giải tĩnh được. Lượt 6 (K2a / K2d): theo MỌI phép
            # ràng buộc (`nguon`), vượt trần tầng tên ⇒ coi là động.
            if _co_bieu_thuc_gh(e, nguon):
                khong_ro.append(
                    "đối số pytest mang biểu thức Actions `${{ … }}` (thay TRƯỚC khi Python chạy; hoặc chuỗi tên sâu quá %d "
                    "tầng — không theo hết): %s" % (_TRAN_THEO_TEN, ast.unparse(e)[:120])
                )
                continue
            if _doc_nguon_dong_ngoai(e, nguon, frozenset(ten_dong)):  # lượt sửa Codex lượt 6 (K2b); lượt 7 (K1): + sys.argv, bí danh
                khong_ro.append(
                    "đối số pytest đọc biến môi trường hoặc `sys.argv` (không giải tĩnh được — `env:` của workflow, "
                    "`$GITHUB_ENV`, `os.environ[…] =`, đối số dòng lệnh `python x.py \"$CO\"` đều đặt được, kể cả bằng "
                    "`${{ … }}`): %s" % ast.unparse(e)[:120]
                )
                continue
            s = _chuoi_hang(e)
            if s is None and isinstance(e, ast.Name):
                hang = [g for g in gan.get(e.id, []) if _chuoi_hang(g) is not None]
                if len(gan.get(e.id, [])) == 1:
                    s = _chuoi_hang(gan[e.id][0])
                elif hang:
                    khong_ro.append("tên %r mang cờ hằng nhưng gắn %d lần" % (e.id, len(gan[e.id])))
            if s is not None:
                bien_the = [b + [s] for b in bien_the]
        return bien_the

    def giai_day(v, noi, sau):
        if sau > 6:
            return None
        if isinstance(v, (ast.List, ast.Tuple)):
            return mo_rong(v.elts, noi, sau + 1)
        if not isinstance(v, ast.Name):
            return None
        f = ham_bao(noi)
        la_ham = isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
        if la_ham and f.args.vararg is not None and f.args.vararg.arg == v.id:
            if any(isinstance(x, ast.Name) and x.id == v.id and not isinstance(x.ctx, ast.Load) for x in ast.walk(f)):
                return None  # `*args` bị gắn lại trong thân hàm ⇒ dãy thật khác dãy ở điểm gọi
            vt = len(f.args.posonlyargs) + len(f.args.args)
            diem_goi = goi_theo_ten.get(f.name, [])
            if not diem_goi:
                return None
            ra: list[list[str]] = []
            for c in diem_goi:
                bo = 1 if isinstance(c.func, ast.Attribute) and f.args.args and f.args.args[0].arg in ("self", "cls") else 0
                ra += mo_rong(c.args[vt - bo:], c, sau + 1)
            return ra
        gt = gan.get(v.id, [])
        if len(gt) == 1 and isinstance(gt[0], (ast.List, ast.Tuple)):
            ly = kiem_ten(v.id)
            if ly:
                khong_ro.append("tên %r giữ đối số pytest bị sửa đổi / chép ra (%s)" % (v.id, ly))
                return None
            return mo_rong(gt[0].elts, gt[0], sau + 1)
        return None

    def vi_tri_pytest(day) -> int | None:
        for i, e in enumerate(day):
            if _chuoi_hang(e) == "pytest" and (i == 0 or _chuoi_hang(day[i - 1]) == "-m"):
                return i
        return None

    def kiem_rang_buoc(nut) -> None:
        """Literal dãy lệnh pytest: phải đi THẲNG vào hàm chạy hoặc gán cho tên không bị sửa (docstring)."""
        x, p = nut, cha.get(nut)
        while isinstance(p, ast.IfExp) and x is not p.test:
            x, p = p, cha.get(p)
        if isinstance(p, ast.BinOp):
            while isinstance(cha.get(p), ast.BinOp):
                p = cha[p]
            ve: list = []

            def phang(b):
                if isinstance(b, ast.BinOp) and isinstance(b.op, ast.Add):
                    phang(b.left)
                    phang(b.right)
                else:
                    ve.append(b)

            phang(p)
            if not isinstance(p.op, ast.Add) or not all(isinstance(b, (ast.List, ast.Tuple)) for b in ve):
                khong_ro.append("dãy lệnh pytest dựng bằng toán tử với vế không phải literal: %s" % ast.unparse(p)[:160])
                return
            cac = [e for b in ve for e in b.elts]
            i = vi_tri_pytest(cac)
            ket.extend(mo_rong(cac[i + 1:], p, 0))
            x, p = p, cha.get(p)
            while isinstance(p, ast.IfExp) and x is not p.test:
                x, p = p, cha.get(p)
        if isinstance(p, ast.keyword):
            p = cha.get(p)
        if isinstance(p, ast.Call) and p.func is not x:
            if not la_ham_chay(p):
                khong_ro.append(
                    "dãy lệnh pytest truyền cho %s — tên giống hàm chạy mà KHÔNG quy được về subprocess (bí danh lạ / hàm tự "
                    "định nghĩa cùng tên / đối tượng lạ)" % ast.unparse(p.func)
                    if hc.kieu(p)[0] == "khong-ro"
                    else "dãy lệnh pytest truyền cho hàm %s — hàm có thể sửa dãy" % ast.unparse(p.func)
                )
            return
        if isinstance(p, (ast.Assign, ast.AnnAssign)) and p.value is x:
            if _gan_trong_than_class(p, cha):  # lượt sửa Codex lượt 4: thuộc tính lớp — `self.cmd.append("-l")` không thấy
                khong_ro.append("dãy lệnh pytest gán trong THÂN CLASS (thuộc tính lớp, dùng qua self.x / Lop.x) — không theo được")
                return
            for t in p.targets if isinstance(p, ast.Assign) else [p.target]:
                if not isinstance(t, ast.Name):
                    khong_ro.append("dãy lệnh pytest gán vào %s — không theo được" % ast.unparse(t))
                    continue
                ly = ten_bi_sua(t.id, p)
                if ly:
                    khong_ro.append("tên %r giữ dãy lệnh pytest bị sửa đổi / dùng ngoài lời gọi chạy (%s)" % (t.id, ly))
            return
        if isinstance(p, ast.Expr):
            return
        khong_ro.append("dãy lệnh pytest đặt ở chỗ không theo được (%s)" % type(p).__name__)

    cac_diem: list = []
    for n in ast.walk(cay):
        if isinstance(n, ast.Call):
            if la_pytest_main(n):
                cac_diem.append(("main", n, None))
                continue
            # Đối số RỜI: hàm chạy thật nhận đối số rời (`asyncio.create_subprocess_exec`, `os.execl*` / `os.spawnl*` — kể cả gắn
            # trước qua `functools.partial`) theo đối số HIỆU LỰC; `X.run("pytest", …)` (nox) đọc theo tên — đọc rộng chỉ thêm cờ.
            k, _, doi_so, _ = hc.kieu(n)
            day = doi_so if k in ("roi", "exec") else n.args if ten_ham(n.func) in _HAM_CHAY_LENH else []
            i = vi_tri_pytest(day)
            if i is not None:
                cac_diem.append(("roi", n, (day, i)))
        elif isinstance(n, (ast.List, ast.Tuple)):
            i = vi_tri_pytest(n.elts)
            if i is not None:
                cac_diem.append(("day", n, i))
                diem.add(id(n))
        elif _chuoi_hang(n) is not None and "pytest" in n.value:
            cac_diem.append(("chuoi", n, None))

    ket: list[list[str]] = []
    for loai, n, i in cac_diem:
        if loai == "main":
            a0 = n.args[0] if n.args else next((k.value for k in n.keywords if k.arg == "args"), None)
            ds = giai_day(a0, n, 0) if a0 is not None else None
            if ds is None:
                khong_ro.append(ast.unparse(n))
            else:
                ket += ds
        elif loai == "roi":
            day, i = i
            ket += mo_rong(day[i + 1:], n, 0)
        elif loai == "day":
            ket += mo_rong(n.elts[i + 1:], n, 0)
            kiem_rang_buoc(n)
        else:
            for lenh in _lenh_logic(n.value):
                for ds in _doi_so_sau_pytest(lenh):
                    if any(_chuoi_mang_dau_gh(t) for t in ds):  # lượt sửa Codex lượt 5 (K3); lượt 6 (K2c): cả `${{` sót
                        khong_ro.append(
                            "chuỗi lệnh pytest mang biểu thức Actions `${{ … }}` (thay TRƯỚC khi Python chạy): %s" % lenh[:120]
                        )
                    ket.append(ds)
    return ket, khong_ro


#: Token thay cho phần tử dãy lệnh KHÔNG giải tĩnh được. Rơi vào chỗ đường dẫn / mô-đun / mã `-c` ⇒ ĐỎ ở bước theo (có `$`).
_GIA_TRI_TINH = "$<tính-toán>"
#: Hàm chạy lệnh theo mô-đun (lượt sửa Codex lượt 2, mục 3b): "day" = đối số đầu là dãy (hoặc chuỗi khi `shell=True`),
#: "chuoi" = chuỗi lệnh shell, "roi" = đối số rời, "exec" = họ `os.exec*` / `os.spawn*` / `os.posix_spawn*`.
_HAM_CHAY_THEO_MO_DUN = {
    "subprocess": {
        "run": "day", "call": "day", "check_call": "day", "check_output": "day", "Popen": "day",
        "getoutput": "chuoi", "getstatusoutput": "chuoi",
    },
    "os": {"system": "chuoi", "popen": "chuoi"},
    "asyncio": {"create_subprocess_exec": "roi", "create_subprocess_shell": "chuoi"},
}


def _loi_goi_trong_python(noi_dung: str) -> list[tuple[str, str, str]]:
    """Script Python chạy tệp khác: `[(loại, đích, "")]`, cùng luật với nhánh shell (`_loi_goi_trong_doan`).

    Lượt sửa Codex lượt 2 (mục 3b) — bản trước chỉ nhận dãy HẰNG `["bash", "x.sh"]` / `[sys.executable, "y.py"]`:
      * chuỗi lệnh: `os.system("…")`, `os.popen`, `subprocess.getoutput`, `subprocess.run("…", shell=True)`,
        `asyncio.create_subprocess_shell` ⇒ tách như khối lệnh shell (theo `bash x.sh`, `bash -c "…"` …);
      * cờ trước tên tệp (`["bash", "-e", "x.sh"]`, `[sys.executable, "-u", "y.py"]`) ⇒ dãy đi qua đúng bộ đọc của shell;
      * phần tử không giải tĩnh được ⇒ token `_GIA_TRI_TINH`: rơi vào chỗ tệp / mô-đun / mã ⇒ ĐỎ ở bước theo; lời gọi
        `subprocess.*` / `os.*` / `asyncio.*` mà đối số lệnh (hoặc tên lệnh) không giải được ⇒ ĐỎ — cùng luật nhánh shell
        (`bash "$X/check.sh"` ⇒ ĐỎ). `("git",) + doi_so` (lệnh đầu là hằng không phải trình chạy script) vẫn xanh."""
    try:
        cay = _parse_python(noi_dung)
    except SyntaxError:
        return []  # lỗi parse đã ĐỎ ở `_co_cam_trong_script`
    cha = {c: n for n in ast.walk(cay) for c in ast.iter_child_nodes(n)}
    gan: dict[str, list] = {}
    for n in ast.walk(cay):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            p = cha.get(n)
            gan.setdefault(n.id, []).append(_gia_tri_gan_don(n, cha))  # lượt sửa Codex lượt 6 (K2a): cả `x: T = v`
    # Lượt sửa Codex lượt 3 (K1): hàm chạy nhận diện CHUNG với bộ đọc cờ (`_HamChay`) — bí danh, `functools.partial`, không
    # tin theo tên.
    hc = _HamChay(cay, cha)

    def mot_gia_tri(e):
        gt = gan.get(e.id, []) if isinstance(e, ast.Name) else []
        return gt[0] if len(gt) == 1 else None

    def la_exe(e) -> bool:
        return (isinstance(e, ast.Attribute) and e.attr == "executable") or (
            isinstance(e, ast.Name) and la_exe(mot_gia_tri(e))
        )

    def hang(e) -> str | None:
        s = _chuoi_hang(e)
        s = _chuoi_hang(mot_gia_tri(e)) if s is None and isinstance(e, ast.Name) else s
        # Lượt sửa Codex lượt 5 (K3): chuỗi mang biểu thức Actions `${{ … }}` không phải hằng — tên lệnh / tệp / mô-đun / mã `-c` /
        # chuỗi lệnh shell mang nó ⇒ `_GIA_TRI_TINH` ⇒ ĐỎ "không giải được" như mọi giá trị tính toán.
        return None if s is not None and _chuoi_mang_dau_gh(s) else s  # lượt 6 (K2c): cả `${{` sót (biểu thức nhiều dòng)

    da_xu_ly: set[int] = set()

    def tu_cua(cac) -> list[str]:
        ra: list[str] = []
        for e in cac:
            if isinstance(e, ast.Starred):
                v = e.value if isinstance(e.value, (ast.List, ast.Tuple)) else mot_gia_tri(e.value)
                if isinstance(v, (ast.List, ast.Tuple)):
                    da_xu_ly.add(id(v))
                    ra += tu_cua(v.elts)
                else:
                    ra.append(_GIA_TRI_TINH)
                continue
            s = hang(e)
            ra.append(s if s is not None else "python" if la_exe(e) else _GIA_TRI_TINH)
        return ra

    def day_cua(v, sau=0) -> list[str] | None:
        if sau > 6 or v is None:
            return None
        if isinstance(v, (ast.List, ast.Tuple)):
            da_xu_ly.add(id(v))
            return tu_cua(v.elts)
        if isinstance(v, ast.BinOp) and isinstance(v.op, ast.Add):
            a, b = day_cua(v.left, sau + 1), day_cua(v.right, sau + 1)
            return (a if a is not None else [_GIA_TRI_TINH]) + (b if b is not None else [_GIA_TRI_TINH])
        if isinstance(v, ast.Name):
            return day_cua(mot_gia_tri(v), sau + 1)
        return None

    ra: list[tuple[str, str, str]] = []

    def khong_giai(mo_ta: str, nut) -> None:
        ra.append(("shell", "%s — %s: %s" % (_GIA_TRI_TINH, mo_ta, ast.unparse(nut)[:120]), ""))

    def them_tu(tu: list[str], nut) -> None:
        if not tu:
            return
        if tu[0] == _GIA_TRI_TINH:
            khong_giai("tên lệnh chạy không giải tĩnh được", nut)
            return
        g = _loi_goi_trong_doan(tu)
        if g is None or g[0] == "cd":
            return
        if g[0] == "lenh":
            if _GIA_TRI_TINH in g[1]:
                khong_giai("mã `-c` không giải tĩnh được", nut)
            else:
                ra.extend(_loi_goi_trong_lenh(g[1]))
            return
        ra.append((g[0], g[1], ""))

    def them_chuoi(v, nut) -> None:
        s = hang(v) if v is not None else None
        if s is None:
            khong_giai("chuỗi lệnh không giải tĩnh được", nut)
        else:
            ra.extend(_loi_goi_trong_lenh(s))

    for ly in hc.duong_khong_theo():
        ra.append(("shell", "%s — %s" % (_GIA_TRI_TINH, ly), ""))
    for n in ast.walk(cay):
        if isinstance(n, ast.Call):
            kieu, ten, doi_so, tu_khoa = hc.kieu(n)
            if kieu == "khong-ro":
                khong_giai(
                    "hàm tên giống hàm chạy (%s) KHÔNG quy được về subprocess / os / asyncio — hàm tự định nghĩa cùng tên, "
                    "bí danh lạ, phương thức của đối tượng lạ" % ten,
                    n,
                )
                if n.args and hang(n.args[0]) is not None:
                    them_tu(tu_cua(n.args), n)  # `session.run("bash", "x.sh")` của nox — đối số rời vẫn được theo như bản trước
                continue
            if kieu is None:
                continue
            a0 = doi_so[0] if doi_so else next((k.value for k in tu_khoa if k.arg in ("args", "cmd")), None)
            if kieu == "chuoi":
                them_chuoi(a0, n)
            elif kieu == "roi":
                them_tu(tu_cua(doi_so), n)
            elif kieu == "exec":
                bo = 1 if ten.startswith("spawn") else 0  # `os.spawn*(mode, …)`
                if "v" in ten.split("_")[-1] or ten.startswith("posix_spawn"):
                    tu = day_cua(doi_so[bo + 1]) if len(doi_so) > bo + 1 else None
                else:  # `os.execl(path, arg0, arg1, …)`
                    tu = tu_cua(doi_so[bo + 1:])
                if tu is None:
                    khong_giai("dãy đối số không giải tĩnh được", n)
                else:
                    them_tu(tu, n)
            else:
                shell = any(k.arg == "shell" and not (isinstance(k.value, ast.Constant) and not k.value.value) for k in tu_khoa)
                tu = day_cua(a0)
                if tu is not None:
                    if shell:  # `run(["bash x.sh"], shell=True)`: phần tử đầu là chuỗi lệnh shell
                        them_chuoi(ast.Constant(tu[0]) if tu[0] != _GIA_TRI_TINH else None, n)
                    else:
                        them_tu(tu, n)
                elif a0 is not None and (shell or hang(a0) is not None):
                    them_chuoi(a0, n)
                else:
                    khong_giai("đối số lệnh không giải tĩnh được", n)
        elif isinstance(n, (ast.List, ast.Tuple)) and id(n) not in da_xu_ly and len(n.elts) >= 2:
            dau = hang(n.elts[0])
            if la_exe(n.elts[0]) or (
                dau is not None and (_ten_lenh(dau) in _LENH_SHELL or _LA_PYTHON.fullmatch(_ten_lenh(dau)))
            ):
                them_tu(tu_cua(n.elts), n)
    return ra


def _loi_goi_cua_nguon(loai: str, noi_dung: str) -> list[tuple[str, str, str]]:
    """`[(loại, đích, thư mục tương đối)]` mà một nguồn GỌI. Workflow / action: thư mục = `working-directory` + `cd`."""
    if loai in ("workflow", "action"):
        khoi, uses = _khoi_run_cua_yaml(noi_dung)
        ra = []
        for wd, run, vo in khoi:
            if vo.split() and _LA_PYTHON.fullmatch(vo.split()[0]):
                ra += _loi_goi_trong_python(run)
                continue
            ra += [(l, d, posixpath.normpath(posixpath.join(wd, c)) if wd else c) for l, d, c in _loi_goi_trong_lenh(run)]
        for u in uses:
            if not re.search(r"\.ya?ml$", u):  # `uses: ./.github/workflows/x.yml` = workflow, đã quét ở vòng workflow
                ra.append(("action", u[2:].split("@")[0], ""))
        return ra
    if loai == "script":
        return _loi_goi_trong_python(noi_dung)
    if loai in ("shell", "make", "tox", "precommit"):
        return _loi_goi_trong_lenh(_van_ban_lenh(loai, noi_dung))
    return []


def _giai_duong(dich: str, cd: str, cac_goc: list[pathlib.Path], goc: pathlib.Path) -> pathlib.Path | str:
    """Đường tệp được gọi ⇒ tệp THẬT trong kho, hoặc chuỗi lý do (để ĐỎ). Thử theo thư mục làm việc (+ `cd`) rồi các gốc
    dự phòng (thư mục script gọi, gốc kho) — dễ dãi ở chỗ tìm, nhưng KHÔNG tìm thấy ở đâu thì ĐỎ."""
    if not dich or re.search(r"[$`*?{}~]", dich):
        return "đường không giải được tĩnh (biến / mẫu) — không đọc được tệp nên KHÔNG coi là sạch"
    if dich.startswith("/") or re.match(r"^[A-Za-z]:", dich):
        return "đường tuyệt đối ngoài kho — không đọc được tệp nên KHÔNG coi là sạch"
    for b in cac_goc:
        for p in ([b / cd / dich] if cd else []) + [b / dich]:
            p = p.resolve()
            if p.is_file():
                if goc not in p.parents:
                    return "tệp nằm NGOÀI kho"
                return p
    return "KHÔNG tồn tại trong kho"


def _giai_module(ten: str, cd: str, cac_goc: list[pathlib.Path], goc: pathlib.Path) -> pathlib.Path | None:
    """`python -m a.b` ⇒ `a/b.py` / `a/b/__main__.py` trong kho; `None` = gói cài sẵn (pip,
    pytest…) — ngoài kho, không có tệp."""
    if not re.fullmatch(r"[A-Za-z_][\w.]*", ten):
        return None
    rel = ten.replace(".", "/")
    for b in [*cac_goc, goc / "Backend_FastAPI"]:
        for base in ([b / cd] if cd else []) + [b]:
            for p in (base / (rel + ".py"), base / rel / "__main__.py"):
                if p.is_file() and goc in p.resolve().parents:
                    return p.resolve()
    return None


def _workflow_cham_pytest(noi_dung: str) -> bool:
    """Workflow là NGUỒN được canh khi: có lời gọi pytest trong `run:` (kể cả lệnh con / thân heredoc shell), có khoá
    `pytest_extra` / `PYTEST_ADDOPTS`, nhắc `PYTEST_ADDOPTS` ở bất kỳ đâu (lượt sửa Codex lượt 2, mục 3d: `export` /
    `$GITHUB_ENV` rồi gọi script), hoặc có mã Python (bước `shell: python` / thân heredoc Python) gọi pytest / không parse
    được. Bản trước chỉ xét lời gọi pytest trong shell ⇒ workflow đặt `PYTEST_ADDOPTS` rồi gọi script không bị canh."""
    goi, phu = _doi_so_pytest_trong_workflow(noi_dung)
    if goi or phu or "PYTEST_ADDOPTS" in noi_dung:
        return True
    for _, run, vo in _khoi_run_cua_yaml(noi_dung)[0]:
        if vo.split() and _LA_PYTHON.fullmatch(vo.split()[0]):
            than = [run]
        else:
            than = [b for mo, b in _tach_heredoc(run)[1] if _loai_than_heredoc(mo) == "python"]
        for b in than:
            try:
                ds, khong_ro = _doi_so_pytest_trong_python(b)
            except SyntaxError:
                return True
            if ds or khong_ro:
                return True
    return False


def _quet_nguon_pytest(goc: pathlib.Path) -> tuple[dict[str, tuple[pathlib.Path, str]], list[str]]:
    """`({nhãn: (đường, loại)}, [lỗi])` — loại ∈ workflow | action | ini | script | shell | make | tox | precommit.

    Nguồn = workflow có lời gọi pytest (+ `NGUON_CO_DINH`) + `pytest.ini` + script Python gọi pytest
    dưới `THU_MUC_SCRIPT_QUET` + cấu hình trình chạy có mặt (`CAU_HINH_TRINH_CHAY`) + MỌI tệp mà các
    nguồn ấy và MỌI workflow GỌI (đệ quy, trần `_GIOI_HAN_DE_QUY`, chống vòng). Lỗi = tệp được gọi
    không tồn tại / không đọc được / đường không giải tĩnh được / chuỗi quá sâu ⇒ ĐỎ (fail-closed).
    `python -m <gói cài sẵn>` (không có tệp trong kho) không theo được và không phải lỗi."""
    goc = goc.resolve()
    nguon: dict[str, tuple[pathlib.Path, str]] = {}
    loi: list[str] = []
    da_tham: set[pathlib.Path] = set()

    def nhan(p: pathlib.Path) -> str:
        return p.resolve().relative_to(goc).as_posix()

    def mo(p: pathlib.Path, loai: str, cac_goc: list[pathlib.Path], sau: int, tu: str) -> None:
        k = p.resolve()
        if k in da_tham:
            return
        da_tham.add(k)
        try:
            noi_dung = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            loi.append("%s gọi %s nhưng KHÔNG đọc được (%s)" % (tu, nhan(p), type(e).__name__))
            return
        nguon.setdefault(nhan(p), (p, loai))
        for loai2, dich, cd in _loi_goi_cua_nguon(loai, noi_dung):
            theo(loai2, dich, cd, cac_goc, sau + 1, nhan(p))

    def theo(loai: str, dich: str, cd: str, cac_goc: list[pathlib.Path], sau: int, tu: str) -> None:
        if loai == "module":
            if re.search(r"[$`]", dich):  # `[sys.executable, "-m", ten_tinh]` — không biết mô-đun nào ⇒ ĐỎ
                loi.append("%s gọi module %r: tên mô-đun không giải tĩnh được — KHÔNG coi là sạch" % (tu, dich))
                return
            p = _giai_module(dich, cd, cac_goc, goc)
            if p is None:
                return
            loai = "script"
        elif loai == "action":
            ung = [_giai_duong(posixpath.join(dich, t), cd, cac_goc, goc) for t in ("action.yml", "action.yaml")]
            p = next((x for x in ung if not isinstance(x, str)), ung[0])
        else:
            p = _giai_duong(dich, cd, cac_goc, goc)
        if isinstance(p, str):
            loi.append("%s gọi %s %r: %s" % (tu, loai, dich, p))
            return
        if sau > _GIOI_HAN_DE_QUY:
            loi.append(
                "%s gọi %s: chuỗi gọi sâu quá %d tầng — không theo tiếp được nên KHÔNG coi là sạch"
                % (tu, nhan(p), _GIOI_HAN_DE_QUY)
            )
            return
        goc_con = [*([b / cd for b in cac_goc] if cd else []), *cac_goc, p.parent, goc]
        mo(p, loai, list(dict.fromkeys(x.resolve() for x in goc_con)), sau, tu)

    thu_muc_wf = goc / ".github" / "workflows"
    for ten in NGUON_CO_DINH:
        _phai_ton_tai(thu_muc_wf / ten, f"workflow {ten}")
    for p in sorted([*thu_muc_wf.glob("*.yml"), *thu_muc_wf.glob("*.yaml")]):
        noi_dung = p.read_text(encoding="utf-8")
        if p.name in NGUON_CO_DINH or _workflow_cham_pytest(noi_dung):
            nguon[p.name] = (p, "workflow")
        da_tham.add(p.resolve())
        for loai, dich, cd in _loi_goi_cua_nguon("workflow", noi_dung):
            theo(loai, dich, cd, [goc], 1, p.name)
    nguon["pytest.ini"] = (_phai_ton_tai(goc / "Backend_FastAPI" / "pytest.ini", "pytest.ini"), "ini")
    for thu_muc in THU_MUC_SCRIPT_QUET:
        for p in sorted((goc / thu_muc).rglob("*.py")):
            try:
                ds, khong_ro = _doi_so_pytest_trong_python(p.read_text(encoding="utf-8"))
            except SyntaxError:
                ds, khong_ro = [], ["parse"]
            if ds or khong_ro:
                mo(p, "script", [goc, p.parent.resolve()], 1, "quét thư mục %s" % thu_muc)
    for rel, loai in CAU_HINH_TRINH_CHAY:
        if (goc / rel).is_file():
            mo(goc / rel, loai, [(goc / rel).parent.resolve(), goc], 1, "cấu hình trình chạy test")
    return nguon, loi


def _nguon_pytest_cua_ci() -> dict[str, tuple[pathlib.Path, str]]:
    """`{nhãn: (đường, loại)}` của kho thật (xem `_quet_nguon_pytest`)."""
    return _quet_nguon_pytest(GOC)[0]


_CO_CAM_THEO_LOAI = {
    "workflow": _co_cam_trong_workflow,
    "action": _co_cam_trong_workflow,
    "ini": _co_cam_trong_addopts,
    "script": _co_cam_trong_script,
    "shell": _co_cam_trong_shell,
    "make": lambda s: _co_cam_trong_shell(_van_ban_lenh("make", s)),
    "tox": lambda s: _co_cam_trong_shell(_van_ban_lenh("tox", s)),
    "precommit": lambda s: _co_cam_trong_shell(_van_ban_lenh("precommit", s)),
}


def _vi_pham_cua_kho(goc: pathlib.Path) -> list[str]:
    """Mọi vi phạm của một kho: lỗi theo lời gọi (fail-closed) + cờ cấm ở từng nguồn."""
    nguon, loi = _quet_nguon_pytest(goc)
    vi_pham = list(loi)
    for nhan, (duong, loai) in nguon.items():
        vi_pham += ["%s bật %r" % (nhan, co) for co in _CO_CAM_THEO_LOAI[loai](duong.read_text(encoding="utf-8"))]
    return vi_pham


class TestHopDongMfaNightly:
    def test_tap_danh_tinh_va_route_casbin_dong(self, mfa_gate):
        """Không cho cổng trôi sang sai vai hoặc một route công khai/rỗng."""
        assert mfa_gate.LOGIN_ACCOUNTS == (
            (
                "admin",
                "E2E_ADMIN_USERNAME",
                "E2E_ADMIN_PASSWORD",
                "admin",
                "E2E_ADMIN_TOTP_SECRET",
            ),
            (
                "officer",
                "E2E_OFFICER_USERNAME",
                "E2E_OFFICER_PASSWORD",
                "officer",
                None,
            ),
            (
                "manager",
                "E2E_MANAGER_USERNAME",
                "E2E_MANAGER_PASSWORD",
                "manager",
                "E2E_MANAGER_TOTP_SECRET",
            ),
            ("setup", "TEST_USERNAME", "TEST_PASSWORD", "officer", None),
        )
        assert mfa_gate.PROTECTED_ROUTE == "/api/pipeline/all"
        assert mfa_gate.CASBIN_SYNC_ROUTE == (
            "/api/admin/roles/sync-all-from-templates?dry_run=false"
        )
        assert set(mfa_gate.USER_AGENTS) == {"admin", "officer", "manager", "setup"}
        assert mfa_gate.USER_AGENTS["officer"] != mfa_gate.USER_AGENTS["setup"]

    # ------------------------------------------------------------------
    # Sinh vật liệu MFA — bốn ca dưới đây KHÔNG được để giá trị nào lọt ra.
    #
    # pytest viết lại `assert` và in NGUYÊN VĂN cả hai vế khi đỏ, kể cả chuỗi
    # `where` lồng nhau: `assert len(base64.b32decode(pairs[name])) == 20` khi
    # thất bại in ra `where 20 = len(b'...')` rồi `where b'...' = b32decode('...')`
    # — tức cả khoá thô lẫn dạng đã mã hoá. `assert set(a) == set(b)` cũng không
    # cứu được: khối `Extra items in the right set:` in đủ từng phần tử lệch.
    # Đo thật bằng pytest 8.4.2 với đúng cờ CI (`-q --tb=short`).
    #
    # Vì vậy mọi phép chạm `pairs` / giá trị / buffer đều dùng nhánh `if` +
    # `pytest.fail(..., pytrace=False)`. `pytrace=False` đặt `style="value"`
    # (`_pytest/nodes.py:418`) nên `ReprEntry` được dựng với `localsrepr=None`
    # — không có cấu trúc nào để in, kể cả khi bật `--showlocals`.
    #
    # Lớp thứ hai: `os.urandom` bị thay bằng canary CÔNG KHAI. Nếu một chuỗi
    # canary xuất hiện trong log CI thì đó là bằng chứng rò, không phải secret.
    # ------------------------------------------------------------------

    #: Canary công khai, cố ý KHÔNG ngẫu nhiên. Ba giá trị này là thứ được
    #: quét trong stdout/stderr của các lượt đỏ có chủ đích.
    CANARY_FERNET_B64 = "CANARY0MFA0ENCRYPTION0KEY0DO0NOT0USE0000000="
    CANARY_TOTP_ADMIN = "CANARYADMINTOTPSECRET22222222222"
    CANARY_TOTP_MANAGER = "CANARYMANAGERTOTPSECRET333333333"

    @classmethod
    def _va_urandom_canary(cls, monkeypatch):
        """Thay `os.urandom` bằng canary, phân phối theo KÍCH THƯỚC.

        Phân phối theo `n` chứ không theo bộ đếm: `os.urandom` là toàn cục
        trong lúc vá, nên một lời gọi lạc từ thư viện khác sẽ làm lệch thứ tự
        mà không ai thấy. Mọi `n` ngoài hợp đồng đều ném.
        """
        c32 = base64.urlsafe_b64decode(cls.CANARY_FERNET_B64)
        hang20 = [
            base64.b32decode(cls.CANARY_TOTP_ADMIN),
            base64.b32decode(cls.CANARY_TOTP_MANAGER),
        ]

        def gia(n: int) -> bytes:
            if n == 32:
                return c32
            if n == 20:
                if not hang20:
                    raise AssertionError("os.urandom(20) gọi quá 2 lần")
                return hang20.pop(0)
            raise AssertionError("os.urandom(%d) ngoài hợp đồng canary" % n)

        monkeypatch.setattr(os, "urandom", gia)

    @classmethod
    def _sinh_va_doc(cls, mfa_gate, monkeypatch, tmp_path, capfd, *, canary=True):
        """Chạy `generate_runtime_environment`, trả `(pairs, stdout, stderr)`.

        `try/finally` quanh `readouterr()` là bắt buộc: nếu hàm ném SAU khi đã
        in, pytest sẽ dump mục `---- Captured stdout call ----` nguyên vẹn —
        `pytrace=False` không chặn được mục ấy. Rút buffer ra trước thì nó rỗng.
        """
        github_env = tmp_path / "github-env"
        monkeypatch.setenv("GITHUB_ENV", str(github_env))
        if canary:
            cls._va_urandom_canary(monkeypatch)
        try:
            mfa_gate.generate_runtime_environment()
        finally:
            out, err = capfd.readouterr()
        pairs = dict(
            line.split("=", 1)
            for line in github_env.read_text(encoding="utf-8").splitlines()
        )
        return pairs, out, err

    def test_ci_khong_bat_co_lat_nguoc_lop_che(self):
        """Ba cờ pytest có thể gỡ lớp bảo vệ — CI không được bật cái nào.

        - `--fulltrace` là cờ DUY NHẤT lật được `pytrace=False`: nó ghi đè
          `style="value"` thành `"long"` (`_pytest/nodes.py:418-423`), và khi ấy
          `pytest.fail` in lại cả toán hạng lẫn locals.
        - `-l` / `--showlocals` in biến cục bộ cho mọi `assert`/`raise` còn lại.
        - `-vv` nới `saferepr`, gỡ lớp cắt chuỗi vốn đang che bớt một cách tình cờ.

        Gói P6 (nợ 03): danh sách nguồn dựng bằng QUÉT (`_nguon_pytest_cua_ci`), không còn bảng tay — workflow mới gọi
        pytest tự vào, `nightly-backend-pytest.yml` không còn vắng. Nguồn biến mất / quét ra 0 ⇒ ĐỎ (xem
        `TestNguonPytestCiTuQuet`), không `continue` im lặng như bản cũ. Lượt sửa Codex 03-12: tệp mà workflow / script GỌI
        cũng được canh (đệ quy); tệp được gọi mà không đọc được ⇒ ĐỎ ở đây.
        """
        vi_pham = _vi_pham_cua_kho(GOC)
        assert not vi_pham, (
            "CI bật cờ pytest gỡ lớp che secret khi test đỏ:\n" + "\n".join("    " + v for v in vi_pham)
        )

    def test_generate_van_dung_csprng_cua_he_dieu_hanh(self, mfa_gate):
        """Vá canary làm mất bằng chứng "dùng CSPRNG thật" — bù bằng AST.

        Đọc trên mã nguồn (công khai, in ra vô hại): `generate_runtime_environment`
        phải gọi đúng `os.urandom(32)`, `os.urandom(20)`, `os.urandom(20)` theo
        thứ tự ấy. Đổi sang `random.randbytes` thì ca này đỏ.
        """
        fn = _ham_theo_ten(("generate_runtime_environment",))[
            "generate_runtime_environment"
        ]
        goi = [
            n
            for n in ast.walk(fn)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "urandom"
            and isinstance(n.func.value, ast.Name)
            and n.func.value.id == "os"
        ]
        kich_thuoc = [
            g.args[0].value
            for g in sorted(goi, key=lambda g: (g.lineno, g.col_offset))
            if g.args and isinstance(g.args[0], ast.Constant)
        ]
        assert kich_thuoc == [32, 20, 20], (
            "generate phải lấy entropy từ os.urandom theo thứ tự 32/20/20, thấy %r"
            % (kich_thuoc,)
        )

    def test_sinh_ba_secret_tam_dung_hinh_dang(
        self, mfa_gate, monkeypatch, tmp_path, capfd
    ):
        """Secret phải đúng hình dạng và chỉ đi qua GITHUB_ENV."""
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
        pairs, _out, _err = self._sinh_va_doc(mfa_gate, monkeypatch, tmp_path, capfd)

        if tuple(pairs) != mfa_gate.RUNTIME_ENV_KEYS:
            pytest.fail(
                "GITHUB_ENV phải mang đúng %r theo thứ tự, thấy %r"
                % (list(mfa_gate.RUNTIME_ENV_KEYS), sorted(pairs)),
                pytrace=False,
            )

        raw = base64.urlsafe_b64decode(pairs["MFA_ENCRYPTION_KEY"])
        if len(raw) != 32:
            pytest.fail(
                "MFA_ENCRYPTION_KEY giải ra %d byte, cần 32" % len(raw), pytrace=False
            )
        for name in ("E2E_ADMIN_TOTP_SECRET", "E2E_MANAGER_TOTP_SECRET"):
            if not re.fullmatch(r"[A-Z2-7]{32}", pairs[name]):
                pytest.fail(
                    "%s không đúng hình dạng base32 160-bit không đệm" % name,
                    pytrace=False,
                )
            if len(base64.b32decode(pairs[name])) != 20:
                pytest.fail("%s không giải ra 160 bit" % name, pytrace=False)
        if pairs["E2E_ADMIN_TOTP_SECRET"] == pairs["E2E_MANAGER_TOTP_SECRET"]:
            pytest.fail("admin và manager nhận CÙNG một TOTP secret", pytrace=False)

    def test_tren_actions_mask_dung_ba_gia_tri(
        self, mfa_gate, monkeypatch, tmp_path, capfd
    ):
        """Bên trong Actions: đúng ba dòng `::add-mask::`, đúng ba giá trị.

        Ghim `GITHUB_ACTIONS` TƯỜNG MINH thay vì dựa vào môi trường thật — nếu
        không, ca này xanh trên runner và đỏ ở máy dev (hoặc ngược lại) mà cả
        hai kết quả đều không nói gì về mã.
        """
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        pairs, out, err = self._sinh_va_doc(mfa_gate, monkeypatch, tmp_path, capfd)

        mask = [d for d in out.splitlines() if d.startswith("::add-mask::")]
        if len(mask) != 3:
            pytest.fail(
                "cần đúng 3 dòng `::add-mask::`, đếm được %d" % len(mask),
                pytrace=False,
            )

        # Quy chiếu về TÊN KHOÁ để chẩn đoán được mà không in giá trị nào.
        da_che = {d[len("::add-mask::") :] for d in mask}
        chua_che = sorted(ten for ten, v in pairs.items() if v not in da_che)
        thua = len(da_che - set(pairs.values()))
        if chua_che or thua:
            pytest.fail(
                "mask không khớp tập giá trị sinh ra: chưa che %s; %d dòng mask "
                "không ứng với giá trị nào" % (chua_che, thua),
                pytrace=False,
            )
        if err != "":
            pytest.fail("stderr phải rỗng, nhận %d ký tự" % len(err), pytrace=False)

    def test_chay_local_khong_in_secret_ra_stdout_lan_stderr(
        self, mfa_gate, monkeypatch, tmp_path, capfd
    ):
        """Ngoài Actions: KHÔNG dòng mask nào, và không giá trị nào lọt ra log.

        `::add-mask::` chỉ có nghĩa khi runner đọc được nó. Chạy tay ở máy local
        thì dòng ấy in thẳng khoá Fernet và hai TOTP secret ra terminal — và
        không có cơ chế che nào cả. Đây là ca CHỨNG MINH guard: gỡ điều kiện
        `GITHUB_ACTIONS == "true"` thì ca này đỏ, còn ca ở trên vẫn xanh.

        `delenv` là bắt buộc: trên runner GitHub biến ấy LUÔN tồn tại.
        """
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
        pairs, out, err = self._sinh_va_doc(mfa_gate, monkeypatch, tmp_path, capfd)

        if len(pairs) != 3:
            pytest.fail(
                "secret VẪN phải được sinh và ghi vào GITHUB_ENV: đếm được %d khoá %s"
                % (len(pairs), sorted(pairs)),
                pytrace=False,
            )
        for nhan, dem in (("stdout", out), ("stderr", err)):
            if "::add-mask::" in dem:
                pytest.fail(
                    "có dòng `::add-mask::` trên %s khi chạy NGOÀI Actions" % nhan,
                    pytrace=False,
                )
            for ten, gia_tri in pairs.items():
                if gia_tri in dem:
                    pytest.fail("%s rò ra %s khi chạy local" % (ten, nhan), pytrace=False)

    @pytest.mark.parametrize("gia_tri", ["false", "", "TRUE", "1"])
    def test_chi_chuoi_true_moi_bat_mask(
        self, mfa_gate, monkeypatch, tmp_path, capfd, gia_tri
    ):
        """Chỉ đúng chuỗi `"true"` mới bật che — không kiểm truthiness.

        `GITHUB_ACTIONS=false` là "không ở trong Actions"; nếu cổng đọc bằng
        `is not None` hay truthiness thì `""` và `"false"` sẽ cho hai kết quả
        ngược nhau mà không ai giải thích được vì sao.
        """
        monkeypatch.setenv("GITHUB_ACTIONS", gia_tri)
        pairs, out, err = self._sinh_va_doc(mfa_gate, monkeypatch, tmp_path, capfd)
        for nhan, dem in (("stdout", out), ("stderr", err)):
            if "::add-mask::" in dem:
                pytest.fail(
                    "GITHUB_ACTIONS=%r vẫn bật che trên %s" % (gia_tri, nhan),
                    pytrace=False,
                )
            for ten, v in pairs.items():
                if v in dem:
                    pytest.fail(
                        "%s rò ra %s với GITHUB_ACTIONS=%r" % (ten, nhan, gia_tri),
                        pytrace=False,
                    )

    def test_khong_in_bi_mat_ra_log(self, mfa_gate):
        """Không một `print()` nào được nội suy mật khẩu / secret / mfa_token.

        Log Actions của lượt nightly là công khai với mọi người đọc được repo.
        `::add-mask::` chỉ che những giá trị ĐÃ ĐƯỢC khai báo; một `print` thêm
        vào sau đó — ví dụ khi ai đó gỡ lỗi một tài khoản đăng nhập hỏng — sẽ
        in thẳng mật khẩu seed ra log mà không có gì chặn.

        Kiểm bằng AST trên ĐÚNG các lời gọi `print`: quét chuỗi cả tệp sẽ đỏ
        oan vì mọi tên biến `password` trong thân hàm cũng khớp.
        """
        nguon = _phai_ton_tai(DUONG_MFA_GATE, "script cổng MFA nightly").read_text(
            encoding="utf-8"
        )
        cam = re.compile(r"(?i)password|secret|totp|mfa_token|encryption_key")
        vi_pham: list[tuple[int, str]] = []
        for node in ast.walk(ast.parse(nguon)):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "print"
            ):
                continue
            for con in ast.walk(node):
                ten = None
                if isinstance(con, ast.Name):
                    ten = con.id
                elif isinstance(con, ast.Attribute):
                    ten = con.attr
                if ten and cam.search(ten):
                    vi_pham.append((node.lineno, ten))
        assert not vi_pham, (
            "print() nội suy định danh nhạy cảm (dòng, tên): %s" % (vi_pham,)
        )

        # Đối chứng: dòng che dấu vẫn phải còn, nếu không phép cấm trên là vô
        # nghĩa — không in gì thì cũng không che gì.
        assert "::add-mask::" in nguon, "mất dòng `::add-mask::`"

    def test_workflow_phai_la_YAML_hop_le_va_khong_khoa_trung(self):
        """Hợp đồng này chưa từng PARSE workflow — chỉ dò chuỗi trên văn bản.

        Hệ quả: một `nightly-regression.yml` hỏng cú pháp YAML vẫn đi lọt toàn
        bộ bộ test, rồi nightly đỏ trên runner trong khi cổng vẫn xanh. Và khoá
        trùng trong cùng một mapping thì YAML lấy cái SAU, âm thầm vứt cái trước
        — đúng lớp lỗi mà một phép `in` trên chuỗi không bao giờ thấy.
        """
        import yaml

        class _Loader(yaml.SafeLoader):
            pass

        def _mapping(self, node, deep=False):
            thay = [self.construct_object(k, deep=True) for k, _ in node.value]
            trung = sorted({k for k in thay if thay.count(k) > 1})
            assert not trung, "khoá trùng trong cùng mapping: %s" % trung
            return yaml.SafeLoader.construct_mapping(self, node, deep)

        _Loader.add_constructor(
            yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping
        )

        d = yaml.load(
            _phai_ton_tai(DUONG_WF, "workflow nightly").read_text(encoding="utf-8"),
            Loader=_Loader,
        )
        assert isinstance(d, dict), "workflow không parse ra mapping"
        buoc = d["jobs"]["regression"]["steps"]
        assert isinstance(buoc, list) and buoc, "job regression không có bước nào"

        # Mỗi bước CHẠY LỆNH phải có `name`: thứ tự được canh bằng tên, nên một
        # bước `run:` vô danh là lỗ hổng ngay trong phép canh thứ tự. Bước
        # `uses:` thì không cần — GitHub tự đặt tên theo action.
        vo_danh = [
            i for i, s in enumerate(buoc) if s.get("run") and not s.get("name")
        ]
        assert not vo_danh, "bước `run:` không có `name` tại chỉ số %s" % vo_danh

    def test_workflow_thu_tu_generate_env_bootstrap_preflight_suite(
        self, than_wf, mfa_gate
    ):
        """Khoá/secret phải tồn tại trước backend; bootstrap phải đứng sau seed."""
        markers = (
            "nightly_mfa_gate.py generate",
            "Generate .env.production for backend env_file load",
            "- name: Start services",
            "- name: Seed database",
            "backend python - bootstrap < .github/scripts/nightly_mfa_gate.py",
            # Sync GHI CSDL phải đứng TRƯỚC cutover: recreate trước khi CSDL
            # được ghi thì worker mới nạp đúng policy CŨ.
            "nightly_mfa_gate.py sync-casbin",
            "--force-recreate --wait --wait-timeout 120 backend",
            "- name: Chứng minh mọi worker đã nạp policy",
            "nightly_mfa_gate.py preflight",
            "- name: E2E — Lead workflow",
        )
        positions = [than_wf.find(marker) for marker in markers]
        assert all(position >= 0 for position in positions), dict(
            zip(markers, positions)
        )
        assert positions == sorted(
            positions
        ), "thứ tự generate/env/start/seed/bootstrap/preflight/suite sai"

        for name in mfa_gate.RUNTIME_ENV_KEYS:
            assert (
                f"{name}=${name}" in than_wf
            ), f".env.production không nhận cùng giá trị runtime của {name}"
        for name in (
            "E2E_ADMIN_USERNAME",
            "E2E_OFFICER_USERNAME",
            "E2E_MANAGER_USERNAME",
        ):
            assert (
                f"{name}=${name}" in than_wf
            ), f"backend bootstrap không nhận username runtime {name}"
        for name in (
            "E2E_ADMIN_PASSWORD",
            "E2E_OFFICER_PASSWORD",
            "E2E_MANAGER_PASSWORD",
            "TEST_PASSWORD",
        ):
            assert f"{name}=${name}" not in than_wf, (
                f"{name} không cần ở backend nhưng bị chép vào env container"
            )

    def test_heredoc_env_khong_chua_backtick_hay_command_substitution(self, than_wf):
        """Thân heredoc `.env.production` KHÔNG được chứa backtick hay `$(`.

        Heredoc mở bằng `<<EOF` (không trích dẫn) nên bash THỰC THI mọi
        backtick và `$(...)` trong thân nó — kể cả trong những dòng trông như
        chú thích, vì `#` không phải chú thích bên trong heredoc.

        Đo thật trên bản trước khi vá: 11 lệnh được chạy, tất cả hỏng, và các
        dòng chú thích bị cắt nát trong tệp env sinh ra. Chỉ cần một chú thích
        tương lai chứa chuỗi trùng tên một lệnh có thật là nó CHẠY.

        `$VAR` thì được giữ — chính nó là cách bước này bơm khoá runtime vào.
        """
        than = than_wf.split("cat > .env.production <<EOF", 1)
        assert len(than) == 2, "không tìm thấy heredoc .env.production"
        khoi = than[1].split("\n          EOF", 1)[0]

        bt = [d for d in khoi.split("\n") if "`" in d]
        assert not bt, "backtick trong heredoc sẽ ĐƯỢC THỰC THI: %s" % bt[:3]
        cs = [d for d in khoi.split("\n") if "$(" in d]
        assert not cs, "`$(...)` trong heredoc sẽ ĐƯỢC THỰC THI: %s" % cs[:3]

    def test_workflow_ghim_hai_worker_trong_env_file(self, than_wf):
        """`GUNICORN_WORKERS=2` phải nằm trong env_file, KHÔNG phải job env.

        Khối `environment:` của service backend (docker-compose.yml:158-187)
        không liệt kê `GUNICORN_WORKERS`, mà Compose chỉ forward những khoá có
        tên ở đó HOẶC có trong env_file. Đặt ở job env là biến chỉ sống trên
        runner — cùng lớp lỗi với CORS_ORIGINS đã ghi ngay trong tệp này.
        """
        assert "GUNICORN_WORKERS=2" in than_wf, "chưa ghim hai worker"
        assert "GUNICORN_WORKERS: " not in than_wf, (
            "khai ở khối `env:` YAML thì biến KHÔNG tới được container"
        )
        # Đúng trong heredoc `.env.production`, tức trước dấu kết `EOF`.
        heredoc = than_wf.split("cat > .env.production <<EOF", 1)
        assert len(heredoc) == 2, "không tìm thấy heredoc .env.production"
        assert "GUNICORN_WORKERS=2" in heredoc[1].split("\n          EOF", 1)[0]

    def test_workflow_khong_duoc_ha_worker_ve_mot(self, than_wf):
        """Hạ về 1 worker làm phân kỳ enforcer BIẾN MẤT khỏi tầm đo.

        Nightly sẽ xanh nhờ giấu đi chính điều kiện nó sinh ra để canh, trong
        khi production vẫn chạy 2-4 worker.
        """
        for xau in ("GUNICORN_WORKERS=1", "GUNICORN_WORKERS: 1", "GUNICORN_WORKERS=0"):
            assert xau not in than_wf, f"workflow ép {xau}"

    def test_cutover_phai_tao_container_moi(self, than_wf):
        """Cutover phải `up -d --force-recreate`, tuyệt đối không `restart`.

        Thiếu `--force-recreate`: khi model container không đổi, Compose GIỮ
        NGUYÊN container cũ và vẫn exit 0 — mọi bằng chứng phía sau đọc lại
        chính lượt boot cũ.
        `restart`: giữ nguyên container ID nên phép so ID-trước/ID-sau mất khả
        năng phân biệt, và nó không đọc lại env_file.
        """
        assert "--force-recreate" in than_wf
        assert "--no-deps" in than_wf
        assert "restart backend" not in than_wf, "dùng `restart` là sai pattern"
        assert 'NEW_ID" = "$OLD_ID' in than_wf, "không so container ID trước/sau"

    def test_cutover_phai_cho_wait(self, than_wf):
        """`--wait` là điều kiện CẦN — thiếu nó là đo một container chuyển tiếp."""
        assert "--wait --wait-timeout 120" in than_wf

    def test_cutover_bat_dung_ba_co_khoi_dong(self, than_wf):
        """Hai cờ tắt để không chạy lại migration/seed; cờ Casbin BẬT.

        `RUN_CASBIN_LOAD_ON_STARTUP=true` là thứ khiến lifespan của TỪNG worker
        gọi `enforcer.load_policy()` — đó chính là cơ chế hội tụ cả fleet.
        """
        for can in (
            "RUN_MIGRATIONS_ON_STARTUP=false",
            "RUN_SYNC_NOTIFICATION_RULES_ON_STARTUP=false",
            "RUN_CASBIN_LOAD_ON_STARTUP=true",
        ):
            assert can in than_wf, f"cutover thiếu cờ {can}"

    def test_cutover_doc_log_cua_container_MOI(self, than_wf):
        """Log phải neo theo container ID mới, và phải gộp stderr.

        gunicorn `errorlog="-"` và structlog `StreamHandler()` đều ghi ra
        STDERR: thiếu `2>&1` thì grep đọc RỖNG rồi báo nhầm "0 dòng" — một
        cổng đỏ vì lý do sai còn tệ hơn cổng không có.
        """
        assert 'docker logs "$NEW_ID" > "$LOG" 2>&1' in than_wf
        assert "docker logs backend" not in than_wf

    def test_cutover_dem_marker_phai_bang_so_worker(self, than_wf):
        """Đếm `== SO_WORKER`, không phải `>= 1`.

        Một worker nạp policy KHÔNG chứng minh worker còn lại đã nạp — đúng
        lớp lỗi 403-ngẫu-nhiên mà cả bước cutover sinh ra để đóng.
        """
        assert 'Booting worker with pid: [0-9]+' in than_wf
        # Chuỗi THUẦN ASCII: APP_ENV=test dùng JSONRenderer(ujson) nên "✅" ra
        # dạng \u2705; mẫu có emoji sẽ không khớp gì cả.
        assert (
            "grep -cF 'Casbin AsyncEnforcer initialized and policies loaded'"
            in than_wf
        )
        assert '"$BOOT" != "$SO_WORKER"' in than_wf
        assert '"$CASBIN" != "$SO_WORKER"' in than_wf

    def test_cutover_kiem_health_bang_so_sanh_BANG(self, than_wf):
        """`grep -q healthy` khớp luôn `unhealthy` — phải so BẰNG chuỗi.

        Đã có tiền lệ trong chính kho này (`scripts/deploy.sh`).
        """
        assert '"$TRANG_THAI" != "healthy"' in than_wf
        assert 'grep -q "healthy"' not in than_wf

    def test_cutover_dem_worker_song_that(self, than_wf):
        """Đếm tiến trình con của PID 1 — image không có `ps`.

        `/proc/1/task/1/children` tự loại master (master LÀ pid 1 nhờ
        `exec "$@"` ở docker-entrypoint.sh).
        """
        assert "/proc/1/task/1/children" in than_wf
        assert '"$DEM" != "$SO_WORKER"' in than_wf

    def test_cutover_bat_worker_chet_sau_boot(self, than_wf):
        """Boot đủ hai worker rồi một con chết vẫn là fleet hỏng."""
        for can in ("Worker failed to boot", "Worker exiting", "WORKER TIMEOUT"):
            assert can in than_wf, f"cutover không canh {can!r}"

    def test_workflow_tat_auto_sync_ngay_tu_start_dau(self, than_wf):
        """`AUTO_SYNC_TEMPLATES=false` loại lớp writer PER-WORKER.

        Nhờ đó lượt ĐỒNG BỘ TEMPLATE-POLICY HẬU-SEED còn đúng một writer:
        bước `sync-casbin`. Đây KHÔNG phải khẳng định `casbin_rule` chỉ có
        một writer — migration và `seed_from_xlsx` cũng ghi bảng ấy, cả hai
        đều chạy trước bước đó.

        Bật cờ này thì MỖI worker tự chạy `sync_all_roles_from_templates()`
        lúc boot (`app/main.py:463`). Với hai worker đó là hai writer cạnh
        tranh trên cùng bảng `casbin_rule`, boot song song: worker A có thể
        nạp policy xong TRƯỚC khi B ghi sync xong, rồi A giữ ảnh chụp cũ.
        Đo thật trước khi tắt: log container mới có `Drift detected in` 2 lần
        và `Auto-sync complete` 2 lần.

        Phải nằm trong env_file: khối `environment:` của service backend
        KHÔNG liệt kê `AUTO_SYNC_TEMPLATES`, nên đặt trước lệnh compose sẽ rơi
        vào hư không mà vẫn exit 0.
        """
        assert "AUTO_SYNC_TEMPLATES=false" in than_wf
        assert "AUTO_SYNC_TEMPLATES=true" not in than_wf, (
            "còn một chỗ bật auto-sync — writer auto-sync per-worker vẫn tồn tại"
        )
        assert "AUTO_SYNC_TEMPLATES: " not in than_wf, (
            "khai ở khối `env:` YAML thì biến KHÔNG tới được container"
        )
        heredoc = than_wf.split("cat > .env.production <<EOF", 1)
        assert len(heredoc) == 2, "không tìm thấy heredoc .env.production"
        assert "AUTO_SYNC_TEMPLATES=false" in heredoc[1].split("\n          EOF", 1)[0]

    def test_cutover_kiem_co_ngay_tu_container_dau_tien(self, than_wf):
        """Cờ phải đúng từ lần TẠO container đầu, không chỉ sau cutover.

        Nếu lần boot đầu vẫn bật auto-sync thì nó đã ghi CSDL trước khi bước
        `sync-casbin` chạy, và bằng chứng "0 drift" sau cutover che mất điều đó.
        """
        assert "- name: Cờ khởi động phải đúng ngay từ container đầu tiên" in than_wf
        vi_tri_start = than_wf.find("- name: Start services")
        vi_tri_kiem = than_wf.find("- name: Cờ khởi động phải đúng ngay")
        vi_tri_seed = than_wf.find("- name: Seed database")
        assert 0 < vi_tri_start < vi_tri_kiem < vi_tri_seed, (
            "bước kiểm cờ phải nằm giữa Start services và Seed database"
        )

    def test_cutover_khang_dinh_load_only_bang_khong(self, than_wf):
        """Cổng fleet phải khẳng định BẰNG 0, không so tương đối.

        Phép cũ `DRIFT == DONGBO` và `DRIFT <= SO_WORKER` đều thoả khi cả hai
        bằng 0, nên chúng XANH y hệt cho `0/0` (đúng ý đồ) lẫn `2/2` (cờ bị bật
        lại). Một cổng không phân biệt được hai ca ngược nhau thì không canh gì.
        """
        assert '"$DRIFT" != "$DONGBO"' not in than_wf, "còn phép so tương đối"
        assert '"$DRIFT" -gt "$SO_WORKER"' not in than_wf, "còn phép so tương đối"
        for bien in ("SEED", "DRIFT", "DONGBO", "KHONGDRIFT"):
            assert '"%s=$%s"' % (bien, bien) in than_wf, (
                "%s không nằm trong vòng khẳng định bằng 0" % bien
            )
        assert '[ "${CAP#*=}" != "0" ]' in than_wf, "không khẳng định BẰNG 0"

    def test_cutover_dung_ban_DAI_cua_chuoi_no_drift(self, than_wf):
        """Phải grep bản DÀI của "No drift detected".

        Bản ngắn còn xuất hiện ở `app/services/casbin_service.py` như một lý do
        skip HỢP LỆ của endpoint sync, nên đếm bản ngắn sẽ trộn hai chuyện khác
        hẳn nhau vào một con số.
        """
        assert "No drift detected - all roles match their templates" in than_wf
        assert "grep -cF 'Auto-sync complete:'" in than_wf, (
            "thiếu dấu hai chấm — mẫu lỏng hơn cần thiết"
        )

    def test_cutover_kiem_co_that_su_vao_container(self, than_wf):
        """Cờ phải được chứng minh là ĐÃ tới container, không chỉ đặt ở host.

        Và phải hỏi ĐÍCH DANH từng tên: `.Config.Env` chứa nguyên văn
        SECRET_KEY, MFA_ENCRYPTION_KEY, E2E_*_TOTP_SECRET — in cả mảng ra log
        là tự giải mật. `grep -Fx` khớp TRỌN dòng nên `=true` không dính
        `=truex`.
        """
        assert "grep -Fxq" in than_wf, "phải khớp trọn dòng khi kiểm env"
        assert "unset ENVDUMP" in than_wf, "phải xoá bản dump env sau khi dùng"
        assert "{{range .Config.Env}}" in than_wf

    def test_bootstrap_fail_closed_dung_hai_vai(self, mfa_gate):
        """Canh cấu trúc phần chạm DB; hiệu lực thật do stack cô lập đo."""
        source = DUONG_MFA_GATE.read_text(encoding="utf-8")
        privileged = {
            (account[3], account[4]) for account in mfa_gate.PRIVILEGED_ACCOUNTS
        }
        assert privileged == {
            ("admin", "E2E_ADMIN_TOTP_SECRET"),
            ("manager", "E2E_MANAGER_TOTP_SECRET"),
        }
        for required in (
            'settings.APP_ENV != "test"',
            'database_name != "qlts_test"',
            'set(settings.MFA_ENFORCE_ROLES) != {"admin", "manager"}',
            ".with_for_update()",
            "mfa_service.enable_mfa(",
            "mfa_service.decrypt_secret(",
            "await db.commit()",
            "enabled_names != set(expected_privileged)",
            "officer was changed by MFA bootstrap",
        ):
            assert required in source, f"bootstrap mất hàng rào: {required}"
        assert not re.search(
            r"\.mfa_enabled\s*=", source
        ), "bootstrap gán thẳng cờ MFA thay vì đi qua service sản phẩm"
        assert not re.search(
            r"UPDATE\s+.*mfa_enabled", source, re.I
        ), "bootstrap sửa MFA bằng SQL tay"

    def test_thieu_totp_runtime_phai_do_truoc_khi_goi_mang(
        self, mfa_gate, monkeypatch
    ):
        """Thiếu secret là lỗi cấu hình, không được rơi về đăng nhập nửa phiên."""
        values = {
            "E2E_ADMIN_USERNAME": "admin",
            "E2E_ADMIN_PASSWORD": "admin-password",
            "E2E_OFFICER_USERNAME": "officer",
            "E2E_OFFICER_PASSWORD": "officer-password",
            "E2E_MANAGER_USERNAME": "manager",
            "E2E_MANAGER_PASSWORD": "manager-password",
            "E2E_MANAGER_TOTP_SECRET": "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
            "TEST_USERNAME": "officer",
            "TEST_PASSWORD": "officer-password",
        }
        for name, value in values.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("E2E_API_URL", "http://localhost:8000")
        monkeypatch.delenv("E2E_ADMIN_TOTP_SECRET", raising=False)

        with pytest.raises(
            mfa_gate.GateError,
            match="missing required environment variable E2E_ADMIN_TOTP_SECRET",
        ):
            mfa_gate.preflight()

    def test_totp_preflight_dung_counter_truoc_de_khong_dau_doc_playwright(
        self, mfa_gate, monkeypatch
    ):
        """Cổng không được tiêu đúng mã hiện tại mà browser sắp dùng lại.

        Và nó phải TRẢ VỀ counter đã dùng, không để nơi khác tính lại: hai phép
        `int(time.time() // 30)` chạy cách nhau vài mili giây có thể rơi hai bên
        mốc 30 giây và cho hai số khác nhau — đúng loại lệch chỉ nổ thỉnh thoảng.
        """
        now = 1_800_000_010.0
        secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
        monkeypatch.setattr(time, "time", lambda: now)

        actual, counter = mfa_gate._totp_for_preflight(secret, "test TOTP")

        assert actual == mfa_gate._totp_now(secret, "test TOTP", now=now - 30)
        assert actual != mfa_gate._totp_now(secret, "test TOTP", now=now)

        # Counter trả về phải là counter ĐÃ SINH RA chính mã ấy.
        assert counter == int(now // 30) - 1
        assert actual == mfa_gate._totp_tu_counter(secret, "test TOTP", counter)

    # ------------------------------------------------------------------
    # Căn ranh giới cửa sổ 30 giây TRƯỚC khi sinh mã.
    #
    # Mã được backend đánh giá tại thời điểm request TỚI NƠI, không phải lúc
    # sinh. Nếu độ trễ mạng vượt quá phần còn lại của cửa sổ thì counter đã
    # tụt ra ngoài `valid_window=1` và bị từ chối — mà thiết kế CẤM retry, nên
    # cổng sẽ đỏ vì một lý do chẳng liên quan tới thứ nó canh.
    #
    # Trước bản vá này, phép căn ấy KHÔNG có ca kiểm nào: gỡ hẳn bốn dòng guard
    # thì cả bộ vẫn xanh, vì ca duy nhất chạm hàm dùng `remaining = 20` nên
    # nhánh ngủ chưa từng chạy.
    # ------------------------------------------------------------------

    @staticmethod
    def _dong_ho_tien(monkeypatch, moc: float):
        """Đồng hồ giả TIẾN theo `sleep` — trả `(doc_gio, danh_sach_ngu)`.

        Khoá `time.time` bằng một hằng là bẫy: nhánh ngủ chạy xong thì
        `now = time.time()` đọc lại vẫn ra giá trị CŨ, nên counter không đổi và
        ca sẽ đỏ vì lý do sai.
        """
        dong_ho = {"t": moc}
        ngu: list[float] = []

        def _ngu(s):
            ngu.append(s)
            dong_ho["t"] += s

        monkeypatch.setattr(time, "time", lambda: dong_ho["t"])
        monkeypatch.setattr(time, "sleep", _ngu)
        return dong_ho, ngu

    def test_nguong_can_ranh_gioi_phai_lon_hon_timeout_http(self, mfa_gate):
        """Bất đẳng thức, không phải con số — nó sống sót mọi lần chỉnh số.

        ⚠️ Phạm vi: **trong mô hình giả định độ trễ từ lúc sinh mã tới lúc đánh
        giá không vượt `HTTP_TIMEOUT_SECONDS`**, điều kiện cần và đủ để mã không
        bị từ chối là `remaining > HTTP_TIMEOUT_SECONDS`. Dấu `>` là CHẶT:
        `remaining = Δ = timeout` rơi đúng mốc 30 giây và vẫn hỏng, đúng cái bẫy
        `>` / `>=` mà `_cho_counter_vuot` đã dính.

        Giả định ấy không được bảo đảm ngoài đời: timeout của `urllib` áp cho
        từng thao tác socket chứ không cho cả request, nên ngưỡng là biên vận
        hành có dự phòng, không phải deadline tuyệt đối.

        Cận trên 29,75 vì sau `sleep(remaining + 0.25)` thì remaining mới đúng
        bằng `30 - 0.25`; ngưỡng lớn hơn số đó khiến guard một-lần không đạt nổi
        hậu điều kiện của chính nó.
        """
        assert mfa_gate.TOTP_MIN_REMAINING_SECONDS > mfa_gate.HTTP_TIMEOUT_SECONDS, (
            "ngưỡng %r không lớn hơn timeout %r — còn dải remaining ∈ [ngưỡng, "
            "timeout] khiến mã tới nơi ở cửa sổ sau"
            % (mfa_gate.TOTP_MIN_REMAINING_SECONDS, mfa_gate.HTTP_TIMEOUT_SECONDS)
        )
        can_tren = mfa_gate.TOTP_STEP_SECONDS - mfa_gate.TOTP_BOUNDARY_OVERSHOOT_SECONDS
        assert mfa_gate.TOTP_MIN_REMAINING_SECONDS <= can_tren, (
            "ngưỡng %r vượt %r — guard một lần không thể đạt hậu điều kiện"
            % (mfa_gate.TOTP_MIN_REMAINING_SECONDS, can_tren)
        )
        assert (
            mfa_gate.TOTP_MIN_REMAINING_SECONDS
            == mfa_gate.HTTP_TIMEOUT_SECONDS + mfa_gate.TOTP_BOUNDARY_SAFETY_SECONDS
        ), "ngưỡng phải DẪN XUẤT từ timeout, không phải một số độc lập"

    def test_con_sau_giay_thi_phai_CHO_sang_cua_so_ke(self, mfa_gate, monkeypatch):
        """Ca biên dưới: `remaining = 6` — nằm trong dải nguy hiểm cũ [5, 10].

        Bản trước bản vá KHÔNG chờ ở đây (ngưỡng 5), nên mã của counter trước
        có thể tới backend sau mốc 30 giây và thành `current-2`.
        """
        secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
        # now = 30*c + (30 - R) với c = 60_000_000, R = 6
        dong_ho, ngu = self._dong_ho_tien(monkeypatch, 1_800_000_024.0)

        _ma, counter = mfa_gate._totp_for_preflight(secret, "test TOTP")

        assert ngu == [6.0 + mfa_gate.TOTP_BOUNDARY_OVERSHOOT_SECONDS], (
            "phải ngủ đúng phần còn lại + overshoot, thấy %r" % (ngu,)
        )
        assert counter == 60_000_000, (
            "sau khi căn lại phải lấy counter của cửa sổ MỚI trừ một, thấy %d"
            % counter
        )
        con_lai = mfa_gate.TOTP_STEP_SECONDS - (dong_ho["t"] % mfa_gate.TOTP_STEP_SECONDS)
        assert con_lai > mfa_gate.HTTP_TIMEOUT_SECONDS, (
            "sau khi căn vẫn còn %r giây — chưa thoát dải nguy hiểm" % con_lai
        )

    def test_con_dung_bang_nguong_thi_KHONG_duoc_cho(self, mfa_gate, monkeypatch):
        """Ca biên trên: `remaining` đúng bằng ngưỡng ⇒ đi thẳng.

        Không có ca này thì nâng ngưỡng lên 25 cũng xanh — hai ca kẹp ngưỡng từ
        hai phía, một mình mỗi ca đều không đủ.
        """
        secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
        moc = 30.0 * 60_000_000 + (
            mfa_gate.TOTP_STEP_SECONDS - mfa_gate.TOTP_MIN_REMAINING_SECONDS
        )
        _dong_ho, ngu = self._dong_ho_tien(monkeypatch, moc)

        _ma, counter = mfa_gate._totp_for_preflight(secret, "test TOTP")

        assert ngu == [], "remaining == ngưỡng thì KHÔNG được ngủ, đã ngủ %r" % (ngu,)
        assert counter == 59_999_999

    @staticmethod
    def _bi_tu_choi(remaining: float, delay: float, mfa_gate) -> bool:
        """MÔ HÌNH backend, không phải phép đo trên backend thật.

        Backend chấp nhận `c ∈ {n'-1, n', n'+1}` với `n'` tại lúc ĐÁNH GIÁ. Vì
        đồng hồ tiến, chấp nhận ⟺ `n' = n`, tức ⟺ `delay < remaining`. Mô hình
        này bỏ qua lệch đồng hồ giữa runner và container.
        """
        return delay >= remaining

    def test_mo_hinh_tu_choi_khop_voi_nguong_da_chon(self, mfa_gate):
        """Kiểm bằng số TRONG MÔ HÌNH: không Δ nào ≤ timeout giết được mã.

        "Độ trễ hợp lệ" ở đây nghĩa là `Δ ≤ HTTP_TIMEOUT_SECONDS` — biên của mô
        hình, không phải biên của thực tế. Một request chậm bất thường vẫn có
        thể vượt nó, và khi ấy kết luận này không áp dụng.

        Và chiều ngược: ở ngưỡng cũ (5) thì dải [5, 10] vẫn chết — nếu không có
        vế này thì phép trên xanh vì lý do rỗng.
        """
        buoc = mfa_gate.TOTP_STEP_SECONDS
        tmax = mfa_gate.HTTP_TIMEOUT_SECONDS

        # Với ngưỡng MỚI: mọi remaining sống sót guard đều an toàn với mọi Δ hợp lệ.
        r = mfa_gate.TOTP_MIN_REMAINING_SECONDS
        while r <= buoc:
            assert not self._bi_tu_choi(r, tmax, mfa_gate), (
                "remaining=%r vẫn bị từ chối ở Δ=%r" % (r, tmax)
            )
            r += 0.25

        # Với ngưỡng CŨ (5): tồn tại ca chết — đối chứng cho vế trên.
        chet = [
            x / 4
            for x in range(20, 41)  # 5.00 .. 10.00
            if self._bi_tu_choi(x / 4, tmax, mfa_gate)
        ]
        assert chet, "mô hình không tái hiện được dải hở cũ — phép trên vô nghĩa"
        assert min(chet) == 5.0 and max(chet) == 10.0

    @staticmethod
    def _jar_cua(mfa_gate, opener):
        """CookieJar THẬT đang gắn vào opener — nguồn duy nhất để so danh tính.

        So bằng `is` với chính jar này mới loại được đột biến "truyền một jar
        mới dựng": jar rỗng vẫn có đủ API, chỉ là không mang cookie phiên nào.
        """
        jars = [
            h.cookiejar
            for h in opener.handlers
            if isinstance(h, mfa_gate.urllib.request.HTTPCookieProcessor)
        ]
        assert len(jars) == 1, "opener phải có đúng một HTTPCookieProcessor"
        return jars[0]

    def test_preflight_mfa_xong_moi_probe_casbin(self, mfa_gate, monkeypatch):
        """Trình tự NĂM sự kiện, đo trên HÀM THẬT — không dò chuỗi nguồn.

        Giữa challenge và verify có một phép đo BẮT BUỘC: gọi route Casbin và
        đòi ĐÚNG 401. Thiếu bước ấy thì cổng không phân biệt được "mới qua mật
        khẩu" với "đã có phiên" — xem
        `test_pre_verify_route_200_la_ro_phien_phai_do`.

        Và callback sync Casbin phải nằm ĐÚNG giữa phép kiểm vai và probe cuối:
        chạy sau probe thì cái 200 kia được đo trên policy CHƯA hội tụ, tức
        cổng xanh nhờ một trạng thái nó chưa hề kiểm.
        """
        su_kien: list[tuple] = []
        openers: list[object] = []
        responses = [
            (200, {"mfa_required": True, "mfa_token": "challenge"}),
            (401, {"detail": "Not authenticated"}),   # chưa verify ⇒ chưa có phiên
            (200, {"user": {"role": "admin"}}),
            (200, []),
        ]

        def fake_request(opener, method, url, **kwargs):
            openers.append(opener)
            su_kien.append((method, url, kwargs))
            return responses.pop(0)

        monkeypatch.setattr(mfa_gate, "_request_json", fake_request)
        monkeypatch.setattr(
            mfa_gate, "_totp_for_preflight", lambda *args: ("123456", 55_000_000)
        )
        secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
        phien = mfa_gate._preflight_account(
            ("admin", "admin", "password", "admin", secret),
            "http://localhost:8000",
        )

        buoc = [e[0] for e in su_kien]
        assert buoc == ["POST", "GET", "POST", "GET"], "trình tự sai: %r" % (buoc,)
        assert su_kien[0][1].endswith("/api/auth/login")
        assert su_kien[1][1].endswith(mfa_gate.PROTECTED_ROUTE)  # probe TRƯỚC verify
        assert su_kien[2][1].endswith("/api/auth/verify-mfa")
        assert su_kien[2][2]["payload"]["mfa_token"] == "challenge"
        assert re.fullmatch(r"\d{6}", su_kien[2][2]["payload"]["code"])
        assert su_kien[3][1].endswith(mfa_gate.PROTECTED_ROUTE)  # probe SAU verify

        # Phiên trả về phải mang ĐÚNG opener/jar đã dùng và counter đã tiêu —
        # đó là thứ bước `sync-casbin` ghi ra tệp và `preflight` chờ qua.
        assert openers and all(o is openers[0] for o in openers), (
            "các request không dùng chung một opener"
        )
        assert phien.opener is openers[0]
        assert phien.cookie_jar is self._jar_cua(mfa_gate, openers[0])
        assert phien.counter_da_tieu == 55_000_000
        assert phien.label == "admin"

    def test_sync_casbin_can_csrf_va_fail_closed_theo_tung_vai(
        self, mfa_gate, monkeypatch
    ):
        cookie_jar = mfa_gate.http.cookiejar.CookieJar()
        cookie_jar.set_cookie(
            mfa_gate.http.cookiejar.Cookie(
                version=0,
                name="csrf_token",
                value="csrf-value",
                port=None,
                port_specified=False,
                domain="backend.local",
                domain_specified=True,
                domain_initial_dot=False,
                path="/",
                path_specified=True,
                secure=False,
                expires=None,
                discard=True,
                comment=None,
                comment_url=None,
                rest={},
                rfc2109=False,
            )
        )
        opener = mfa_gate.urllib.request.build_opener()
        calls = []

        def fake_request(*args, **kwargs):
            calls.append((args, kwargs))
            return (
                200,
                {"dry_run": False, "results": _ket_qua_sync_day_du(mfa_gate)},
            )

        monkeypatch.setattr(mfa_gate, "_request_json", fake_request)
        mfa_gate._sync_casbin_after_seed(opener, cookie_jar, "http://backend.local")
        assert calls[0][0][1] == "POST"
        assert calls[0][0][2].endswith(mfa_gate.CASBIN_SYNC_ROUTE)
        assert calls[0][1]["extra_headers"] == {"X-CSRF-Token": "csrf-value"}

        monkeypatch.setattr(
            mfa_gate,
            "_request_json",
            lambda *args, **kwargs: (
                200,
                {
                    "dry_run": False,
                    "results": _ket_qua_sync_day_du(
                        mfa_gate,
                        **{"role:officer": {"success": False, "error": "boom"}},
                    ),
                },
            ),
        )
        with pytest.raises(mfa_gate.GateError, match="role:officer"):
            mfa_gate._sync_casbin_after_seed(opener, cookie_jar, "http://backend.local")

    # ------------------------------------------------------------------
    # Kết quả sync phải TỰ CHỨNG MINH nó hội tụ.
    #
    # Phép cũ chỉ hỏi "có vai nào fail không". Một map `results` RỖNG không có
    # vai nào để fail ⇒ xanh; thiếu vai ⇒ xanh; `{"success": None}` ⇒ xanh.
    # Mỗi ca dưới đây vi phạm ĐÚNG MỘT thứ, xuất phát từ một map hợp lệ.
    # ------------------------------------------------------------------

    @staticmethod
    def _sync_voi(mfa_gate, monkeypatch, results):
        """Chạy `_sync_casbin_after_seed` với một map `results` cho trước."""
        jar = mfa_gate.http.cookiejar.CookieJar()
        jar.set_cookie(
            mfa_gate.http.cookiejar.Cookie(
                version=0, name="csrf_token", value="csrf-value", port=None,
                port_specified=False, domain="backend.local", domain_specified=True,
                domain_initial_dot=False, path="/", path_specified=True, secure=False,
                expires=None, discard=True, comment=None, comment_url=None, rest={},
                rfc2109=False,
            )
        )
        monkeypatch.setattr(
            mfa_gate,
            "_request_json",
            lambda *args, **kwargs: (200, {"dry_run": False, "results": results}),
        )
        mfa_gate._sync_casbin_after_seed(
            mfa_gate.urllib.request.build_opener(), jar, "http://backend.local"
        )

    def test_sync_casbin_khop_system_roles_cua_san_pham(self, mfa_gate):
        """`EXPECTED_SYNC_ROLES` phải BẰNG `SYSTEM_ROLES` của sản phẩm.

        Cổng đòi đủ sáu vai; nếu danh sách ấy chép tay và sản phẩm thêm vai
        thứ bảy thì lượt sync bỏ sót đúng vai mới mà cổng vẫn xanh.
        """
        assert set(mfa_gate.EXPECTED_SYNC_ROLES) == set(_system_roles_san_pham()), (
            "EXPECTED_SYNC_ROLES lệch SYSTEM_ROLES: cổng=%s sản phẩm=%s"
            % (sorted(mfa_gate.EXPECTED_SYNC_ROLES), sorted(_system_roles_san_pham()))
        )
        assert len(set(mfa_gate.EXPECTED_SYNC_ROLES)) == len(
            mfa_gate.EXPECTED_SYNC_ROLES
        ), "EXPECTED_SYNC_ROLES có tên trùng"

    def test_sync_casbin_ban_hop_le_phai_xanh(self, mfa_gate, monkeypatch):
        """Đối chứng XANH: đủ sáu vai, admin skip-vì-an-toàn, còn lại success.

        Không có ca này thì mọi ca đỏ bên dưới có thể đang đỏ vì cổng đã siết
        quá tay, chứ không phải vì bắt đúng thứ nó nhắm.
        """
        self._sync_voi(mfa_gate, monkeypatch, _ket_qua_sync_day_du(mfa_gate))

        # Bỏ qua vì "không lệch" cũng là kết cục hợp lệ cho vai không phải admin.
        self._sync_voi(
            mfa_gate,
            monkeypatch,
            _ket_qua_sync_day_du(
                mfa_gate,
                **{"role:user": {"skipped": True, "reason": "No drift detected"}},
            ),
        )

    @pytest.mark.parametrize(
        "mo_ta,results_fn,mau",
        [
            (
                "results rỗng",
                lambda g: {},
                "EMPTY results map",
            ),
            (
                "thiếu một vai",
                lambda g: {
                    k: v
                    for k, v in _ket_qua_sync_day_du(g).items()
                    if k != "role:collaborator"
                },
                "role:collaborator",
            ),
            (
                "thừa một vai lạ",
                lambda g: _ket_qua_sync_day_du(
                    g, **{"role:ghost": {"success": True}}
                ),
                "role:ghost",
            ),
            (
                "vai trả dict RỖNG",
                lambda g: _ket_qua_sync_day_du(g, **{"role:officer": {}}),
                "empty/invalid result object",
            ),
            (
                "success=False",
                lambda g: _ket_qua_sync_day_du(
                    g, **{"role:officer": {"success": False}}
                ),
                "ambiguous",
            ),
            (
                "success=None",
                lambda g: _ket_qua_sync_day_du(
                    g, **{"role:officer": {"success": None}}
                ),
                "ambiguous",
            ),
            (
                "success=0",
                lambda g: _ket_qua_sync_day_du(g, **{"role:officer": {"success": 0}}),
                "ambiguous",
            ),
            (
                'success="false" (chuỗi truthy)',
                lambda g: _ket_qua_sync_day_du(
                    g, **{"role:officer": {"success": "false"}}
                ),
                "ambiguous",
            ),
            (
                "skipped=False",
                lambda g: _ket_qua_sync_day_du(
                    g, **{"role:officer": {"skipped": False, "reason": "x"}}
                ),
                "ambiguous",
            ),
            (
                "vừa success vừa skipped",
                lambda g: _ket_qua_sync_day_du(
                    g,
                    **{
                        "role:officer": {
                            "success": True,
                            "skipped": True,
                            "reason": "No drift detected",
                        }
                    },
                ),
                "ambiguous",
            ),
            (
                "success=True kèm error khác rỗng",
                lambda g: _ket_qua_sync_day_du(
                    g, **{"role:officer": {"success": True, "error": "boom"}}
                ),
                "reported an error",
            ),
            (
                "skipped nhưng KHÔNG có reason",
                lambda g: _ket_qua_sync_day_du(
                    g, **{"role:officer": {"skipped": True}}
                ),
                "without a reason",
            ),
            (
                "skipped với reason rỗng/trắng",
                lambda g: _ket_qua_sync_day_du(
                    g, **{"role:officer": {"skipped": True, "reason": "   "}}
                ),
                "without a reason",
            ),
            (
                "admin báo success thay vì skip-vì-an-toàn",
                lambda g: _ket_qua_sync_day_du(
                    g, **{"role:admin": {"success": True}}
                ),
                "must stay skipped",
            ),
            (
                "admin skip nhưng SAI lý do",
                lambda g: _ket_qua_sync_day_du(
                    g,
                    **{
                        "role:admin": {
                            "skipped": True,
                            "reason": "No drift detected",
                        }
                    },
                ),
                "wrong reason",
            ),
            (
                'vai thường trả "No template defined"',
                lambda g: _ket_qua_sync_day_du(
                    g,
                    **{
                        "role:officer": {
                            "skipped": True,
                            "reason": "No template defined",
                        }
                    },
                ),
                "unacceptable reason",
            ),
        ],
    )
    def test_sync_casbin_ket_qua_fail_closed(
        self, mfa_gate, monkeypatch, mo_ta, results_fn, mau
    ):
        """Mười sáu đường mà lượt sync KHÔNG hội tụ đều phải ĐỎ."""
        with pytest.raises(mfa_gate.GateError, match=re.escape(mau)) as loi:
            self._sync_voi(mfa_gate, monkeypatch, results_fn(mfa_gate))
        assert str(loi.value), mo_ta

    def test_sync_casbin_thieu_csrf_phai_do_truoc_request(
        self, mfa_gate, monkeypatch
    ):
        monkeypatch.setattr(
            mfa_gate,
            "_request_json",
            lambda *args, **kwargs: pytest.fail(
                "không được gọi request khi thiếu CSRF"
            ),
        )
        with pytest.raises(mfa_gate.GateError, match="did not issue the CSRF cookie"):
            mfa_gate._sync_casbin_after_seed(
                mfa_gate.urllib.request.build_opener(),
                mfa_gate.http.cookiejar.CookieJar(),
                "http://backend.local",
            )

    def test_login_200_khong_challenge_khong_duoc_tinh_la_mfa(
        self, mfa_gate, monkeypatch
    ):
        monkeypatch.setattr(
            mfa_gate,
            "_request_json",
            lambda *args, **kwargs: (200, {"user": {"role": "admin"}}),
        )
        with pytest.raises(
            mfa_gate.GateError, match="without the required MFA challenge"
        ):
            mfa_gate._preflight_account(
                (
                    "admin",
                    "admin",
                    "password",
                    "admin",
                    "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
                ),
                "http://localhost:8000",
            )

    def test_login_va_verify_200_nhung_route_casbin_403_phai_do(
        self, mfa_gate, monkeypatch
    ):
        responses = iter(
            [
                (200, {"mfa_required": True, "mfa_token": "challenge"}),
                (401, {"detail": "Not authenticated"}),  # probe TRƯỚC verify
                (200, {"user": {"role": "manager"}}),
                (403, {"detail": "forbidden"}),
            ]
        )
        monkeypatch.setattr(
            mfa_gate, "_request_json", lambda *args, **kwargs: next(responses)
        )
        monkeypatch.setattr(
            mfa_gate, "_totp_for_preflight", lambda *args: ("123456", 55_000_000)
        )
        with pytest.raises(mfa_gate.GateError, match=r"pipeline/all \(HTTP 403\)"):
            mfa_gate._preflight_account(
                (
                    "manager",
                    "manager",
                    "password",
                    "manager",
                    "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
                ),
                "http://localhost:8000",
            )

    def test_verify_mfa_401_phai_do_va_khong_duoc_probe_casbin(
        self, mfa_gate, monkeypatch
    ):
        calls = []
        responses = iter(
            [
                (200, {"mfa_required": True, "mfa_token": "challenge"}),
                (401, {"detail": "Not authenticated"}),  # probe TRƯỚC verify
                (401, {"detail": "Invalid verification code"}),
            ]
        )

        def fake_request(*args, **kwargs):
            calls.append((args, kwargs))
            return next(responses)

        monkeypatch.setattr(mfa_gate, "_request_json", fake_request)
        monkeypatch.setattr(
            mfa_gate, "_totp_for_preflight", lambda *args: ("123456", 55_000_000)
        )
        with pytest.raises(mfa_gate.GateError, match="verification returned HTTP 401"):
            mfa_gate._preflight_account(
                (
                    "admin",
                    "admin",
                    "password",
                    "admin",
                    "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
                ),
                "http://localhost:8000",
            )
        # Ba lượt: login → probe TRƯỚC verify (phải 401) → verify (đỏ).
        # Điều phải chứng minh là KHÔNG có lượt thứ tư: probe Casbin SAU verify.
        # So `len(calls)` trần thì mơ hồ — nó cũng xanh nếu thứ tự bị đảo.
        buoc = [(a[1], a[2]) for a, _ in calls]
        assert [m for m, _ in buoc] == ["POST", "GET", "POST"], (
            "trình tự sai: %r" % (buoc,)
        )
        assert buoc[1][1].endswith(mfa_gate.PROTECTED_ROUTE)
        assert buoc[2][1].endswith("/api/auth/verify-mfa")
        sau_verify = buoc[3:]
        assert not sau_verify, (
            "verify MFA đỏ mà cổng vẫn gọi tiếp: %r" % (sau_verify,)
        )

    def test_officer_bi_bat_mfa_phai_do(self, mfa_gate, monkeypatch):
        monkeypatch.setattr(
            mfa_gate,
            "_request_json",
            lambda *args, **kwargs: (200, {"mfa_required": True, "mfa_token": "x"}),
        )
        with pytest.raises(mfa_gate.GateError, match="unexpectedly requires MFA"):
            mfa_gate._preflight_account(
                ("officer", "officer", "password", "officer", None),
                "http://localhost:8000",
            )

    # ------------------------------------------------------------------
    # Chặng chỉ-mật-khẩu KHÔNG được là một phiên.
    #
    # `/api/auth/login` trả HTTP 200 cho CẢ hai nhánh — đăng nhập xong và mới
    # qua yếu tố thứ nhất. Một cổng chỉ kiểm "200" vì thế XANH y hệt khi MFA bị
    # vô hiệu hoá. Bốn ca dưới đây canh bốn đường rò khác nhau của cùng một
    # bất biến, mỗi ca vi phạm ĐÚNG MỘT thứ.
    # ------------------------------------------------------------------

    def _chay_preflight_admin(self, mfa_gate, monkeypatch, responses, jar=None):
        """Chạy `_preflight_account` cho admin với chuỗi phản hồi cho trước."""
        calls = []

        def fake_request(opener, method, url, **kwargs):
            calls.append((method, url, kwargs))
            return responses.pop(0)

        monkeypatch.setattr(mfa_gate, "_request_json", fake_request)
        monkeypatch.setattr(
            mfa_gate, "_totp_for_preflight", lambda *args: ("123456", 55_000_000)
        )
        if jar is not None:
            monkeypatch.setattr(
                mfa_gate.http.cookiejar, "CookieJar", lambda *a, **k: jar
            )
        mfa_gate._preflight_account(
            ("admin", "admin", "password", "admin", "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"),
            "http://localhost:8000",
        )
        return calls

    def test_pre_verify_route_200_la_ro_phien_phai_do(self, mfa_gate, monkeypatch):
        """Route Casbin trả 200 TRƯỚC verify ⇒ phiên đã được cấp bởi mật khẩu."""
        with pytest.raises(mfa_gate.GateError) as loi:
            self._chay_preflight_admin(
                mfa_gate,
                monkeypatch,
                [
                    (200, {"mfa_required": True, "mfa_token": "challenge"}),
                    (200, []),  # <-- lẽ ra phải 401
                ],
            )
        assert "BEFORE MFA verification" in str(loi.value)
        assert "expected exactly 401" in str(loi.value)

    def test_pre_verify_route_403_cung_phai_do(self, mfa_gate, monkeypatch):
        """403 KHÔNG được coi là đạt.

        403 nghĩa là máy chủ đã nhận ra một danh tính rồi mới chặn quyền — tức
        phiên ĐÃ tồn tại. Chỉ 401 (chưa xác thực) mới chứng minh chặng
        chỉ-mật-khẩu không cấp gì.
        """
        with pytest.raises(mfa_gate.GateError) as loi:
            self._chay_preflight_admin(
                mfa_gate,
                monkeypatch,
                [
                    (200, {"mfa_required": True, "mfa_token": "challenge"}),
                    (403, {"detail": "MFA is required for privileged accounts."}),
                ],
            )
        assert "expected exactly 401" in str(loi.value)

    @pytest.mark.parametrize(
        "gia_tri",
        ["leaked-value", "", None, 0],
        ids=["chuoi-that", "chuoi-rong", "None", "so-khong"],
    )
    def test_challenge_ro_token_trong_than_phai_do(
        self, mfa_gate, monkeypatch, gia_tri
    ):
        """Thân challenge mang access/refresh token ⇒ rò phiên.

        Bốn giá trị, không phải một: `""`, `None`, `0` đều FALSY, nên một cổng
        kiểm `login.get(khoa)` sẽ cho chúng đi lọt. Chính việc khoá CÓ MẶT đã
        là bằng chứng chặng chỉ-mật-khẩu đang cấp phát trường phiên — giá trị
        của nó không đổi được điều đó.
        """
        for khoa in ("access_token", "refresh_token"):
            with pytest.raises(mfa_gate.GateError) as loi:
                self._chay_preflight_admin(
                    mfa_gate,
                    monkeypatch,
                    [
                        (
                            200,
                            {
                                "mfa_required": True,
                                "mfa_token": "challenge",
                                khoa: gia_tri,
                            },
                        ),
                    ],
                )
            assert khoa in str(loi.value)
            assert "before the second factor" in str(loi.value)

    def test_challenge_dat_cookie_phien_phai_do(self, mfa_gate, monkeypatch):
        """Challenge đặt cookie phiên ⇒ rò, dù thân phản hồi sạch."""

        class _CookieGia:
            def __init__(self, name):
                self.name = name

        jar = [_CookieGia("access_token")]
        with pytest.raises(mfa_gate.GateError) as loi:
            self._chay_preflight_admin(
                mfa_gate,
                monkeypatch,
                [(200, {"mfa_required": True, "mfa_token": "challenge"})],
                jar=jar,
            )
        assert "session cookie" in str(loi.value)
        assert "access_token" in str(loi.value)

    def test_cookie_csrf_khong_bi_tinh_la_ro_phien(self, mfa_gate, monkeypatch):
        """Đối chứng: `csrf_token` KHÔNG phải bằng chứng xác thực.

        Nếu ca này đỏ nghĩa là `COOKIE_PHIEN` bị nới quá tay và cổng sẽ báo
        động giả trên một cookie hoàn toàn hợp lệ.
        """
        assert "csrf_token" not in mfa_gate.COOKIE_PHIEN

        class _CookieGia:
            def __init__(self, name):
                self.name = name

        calls = self._chay_preflight_admin(
            mfa_gate,
            monkeypatch,
            [
                (200, {"mfa_required": True, "mfa_token": "challenge"}),
                (401, {"detail": "Not authenticated"}),
                (200, {"user": {"role": "admin"}}),
                (200, []),
            ],
            jar=[_CookieGia("csrf_token")],
        )
        assert [c[0] for c in calls] == ["POST", "GET", "POST", "GET"]

    # ------------------------------------------------------------------
    # Đọc lại sau commit phải đi qua PHIÊN MỚI.
    # ------------------------------------------------------------------

    def test_bootstrap_doc_lai_bang_session_moi_sau_commit(self, mfa_gate):
        """`expire_on_commit=False` làm phép "đọc lại" trong cùng session vô nghĩa.

        `app/database.py` khai `AsyncSessionLocal(..., expire_on_commit=False)`,
        nên sau `commit()` các đối tượng vẫn nằm trong identity map với giá trị
        TRONG BỘ NHỚ. Một `select()` chạy lại trên chính session ấy trả về đúng
        những instance đó ⇒ phép kiểm persistence XANH kể cả khi không dòng nào
        chạm đĩa. Chỉ một phiên mới (identity map rỗng) mới buộc phát SELECT thật.
        """
        ghi, kiem = _hai_phien_bootstrap()

        # (a) Hai context KHÁC NHAU, alias khác nhau.
        assert ghi.alias != kiem.alias, (
            "chỉ có MỘT phiên: đọc lại sẽ trúng identity map của chính nó"
        )
        assert kiem.alias == "kiem", "phiên kiểm phải mang alias `kiem`, thấy %r" % (
            kiem.alias,
        )

        # (b) KHÔNG lồng nhau — phiên kiểm nằm SAU khi phiên ghi kết thúc.
        assert kiem.node.lineno > ghi.ket_thuc, (
            "phiên kiểm (dòng %d) nằm BÊN TRONG phiên ghi (kết thúc dòng %d) — "
            "phiên ghi chưa đóng thì đọc lại vẫn có thể trúng bộ nhớ của nó."
            % (kiem.node.lineno, ghi.ket_thuc)
        )

        # (c) Commit phải là ĐÚNG `await db.commit()`.
        #
        #     Phép cũ chỉ tìm một `ast.Attribute` tên `commit`, nên ba đột biến
        #     đi lọt trong khi KHÔNG có gì được ghi xuống đĩa:
        #       - `db.commit`                   — thiếu dấu gọi, chỉ là biểu thức
        #       - `await officer_user.commit()` — commit nhầm chủ thể
        #       - `await db.commit(<gì đó>)`    — không phải chữ ký thật
        cau_commit = [n for n in ast.walk(ghi.node) if _la_await_commit(n, ghi.alias)]
        assert len(cau_commit) == 1, (
            "cần ĐÚNG một câu lệnh `await %s.commit()` trong phiên ghi, thấy %d"
            % (ghi.alias, len(cau_commit))
        )
        dong_commit = cau_commit[0].lineno

        # Mọi tham chiếu `.commit` KHÁC trong phiên ghi đều bị loại: nó khiến
        # người đọc tin là đã commit trong khi đường chạy thật thì không.
        hop_le = {n for n in ast.walk(cau_commit[0]) if isinstance(n, ast.Attribute)}
        commit_la = sorted(
            n.lineno
            for n in ast.walk(ghi.node)
            if isinstance(n, ast.Attribute) and n.attr == "commit" and n not in hop_le
        )
        assert not commit_la, (
            "phiên ghi còn tham chiếu `.commit` khác ở dòng %s — chỉ được đúng một "
            "`await %s.commit()`" % (commit_la, ghi.alias)
        )

        # Commit phải đứng SAU mọi lời gọi `enable_mfa`. Commit trước thì đúng
        # những hàng vừa bật MFA lại nằm ngoài transaction đã kết.
        dong_enable = sorted(
            n.lineno
            for n in ast.walk(ghi.node)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "enable_mfa"
        )
        assert dong_enable, "phiên ghi không gọi `enable_mfa` — nó không bật gì cả"
        assert max(dong_enable) < dong_commit, (
            "`await %s.commit()` (dòng %d) đứng TRƯỚC `enable_mfa` (dòng %s)"
            % (ghi.alias, dong_commit, dong_enable)
        )
        assert dong_commit < kiem.node.lineno, (
            "commit (dòng %d) không đứng trước phiên kiểm (dòng %d)"
            % (dong_commit, kiem.node.lineno)
        )

        # (d) MỌI `.execute()` trong phiên kiểm phải gọi trên `kiem`.
        goi = _alias_cua_execute(kiem.node)
        assert goi, "phiên kiểm không phát `.execute()` nào — nó không đọc gì cả"
        sai = sorted(a for a in goi if a != "kiem")
        assert not sai, (
            "phiên kiểm gọi `.execute()` trên %s thay vì `kiem` — mở phiên mới mà "
            "vẫn truy vấn bằng phiên cũ thì identity map cũ vẫn được dùng." % sai
        )

        # (e) Không còn `close()` tay trên phiên ghi: `rollback()` ở nhánh lỗi sẽ
        #     áp lên một session đã đóng.
        dong_close = [
            n
            for n in ast.walk(ghi.node)
            if isinstance(n, ast.Attribute)
            and n.attr == "close"
            and isinstance(n.value, ast.Name)
            and n.value.id == ghi.alias
        ]
        assert not dong_close, (
            "phiên ghi bị `close()` bằng tay bên trong `async with` — vòng đời bẩn"
        )

    def test_bootstrap_kiem_du_role_status_va_ciphertext(self, mfa_gate):
        """Phiên mới phải kiểm đủ bốn thứ, không chỉ cờ `mfa_enabled`."""
        nguon = _phai_ton_tai(DUONG_MFA_GATE, "script cổng MFA nightly").read_text(
            encoding="utf-8"
        )
        _, kiem = _hai_phien_bootstrap()
        # Cắt theo PHẠM VI AST của phiên kiểm, không cắt theo chuỗi: cắt chuỗi
        # sẽ nuốt luôn mọi thứ phía sau hàm và làm phép kiểm xanh nhờ mã ở nơi khác.
        khoi = "\n".join(
            nguon.split("\n")[kiem.node.lineno - 1 : kiem.ket_thuc]
        )
        for can, vi_sao in (
            ('user.status != "active"', "trạng thái tài khoản"),
            ("user.role != expected_role", "vai trò"),
            ("user.mfa_enabled is not True", "cờ MFA"),
            ("user.totp_secret_encrypted", "ciphertext tồn tại"),
            ("decrypt_secret", "giải mã round-trip"),
            ("compare_digest", "so sánh secret theo thời gian hằng"),
            ("officer_after.mfa_enabled", "officer KHÔNG được bật MFA"),
            ("enabled_names != set(expected_privileged)", "tập MFA-enabled CHÍNH XÁC"),
        ):
            assert can in khoi, "khối kiểm phiên mới thiếu phép %s (%r)" % (vi_sao, can)

    # ------------------------------------------------------------------
    # Hai lỗ nối dây.
    # ------------------------------------------------------------------

    def test_sync_casbin_la_buoc_rieng_dung_danh_tinh_admin(
        self, mfa_gate, monkeypatch, tmp_path
    ):
        """`sync-casbin` phải: đúng admin, đúng phiên đã xác thực, ĐÚNG một lượt.

        Trước đây lượt sync là một callback móc vào preflight. Nó phải là bước
        riêng vì endpoint sync chỉ nạp lại enforcer của MỘT worker — nó là bước
        GHI CSDL, và bước cutover sau nó mới đưa cả fleet về cùng ảnh chụp.
        """
        tep = tmp_path / "counter"
        monkeypatch.setenv("E2E_API_URL", "http://localhost:8000/")
        monkeypatch.setenv("QLTS_TOTP_COUNTER_FILE", str(tep))
        monkeypatch.setattr(
            mfa_gate,
            "_runtime_account_values",
            lambda: [
                ("admin", "admin", "pw", "admin", "S1"),
                ("officer", "vothithuthuhien", "pw", "officer", None),
                ("manager", "phanthithuyvan", "pw", "manager", "S2"),
                ("setup", "vothithuthuhien", "pw", "officer", None),
            ],
        )

        da_dang_nhap: list[tuple] = []
        phien_gia = mfa_gate.PhienDaXacThuc(
            label="admin",
            opener=object(),
            cookie_jar=object(),
            than={"user": {"role": "admin"}},
            counter_da_tieu=55_000_123,
        )

        def fake_dang_nhap(account, base_url):
            da_dang_nhap.append((account, base_url))
            return phien_gia

        sync: list[tuple] = []
        monkeypatch.setattr(mfa_gate, "_dang_nhap_va_chung_minh", fake_dang_nhap)
        monkeypatch.setattr(
            mfa_gate,
            "_sync_casbin_after_seed",
            lambda opener, jar, base: sync.append((opener, jar, base)),
        )

        mfa_gate.sync_casbin()

        # ĐÚNG một lượt đăng nhập, và là admin — không phải tài khoản nào khác.
        assert len(da_dang_nhap) == 1, "sync đăng nhập %d lần" % len(da_dang_nhap)
        assert da_dang_nhap[0][0][0] == "admin"
        assert da_dang_nhap[0][1] == "http://localhost:8000", "base_url chưa rstrip"

        # Sync chạy đúng một lần, với CHÍNH opener/jar của phiên vừa xác thực.
        assert len(sync) == 1, "sync Casbin chạy %d lần, cần đúng 1" % len(sync)
        assert sync[0][0] is phien_gia.opener
        assert sync[0][1] is phien_gia.cookie_jar
        assert sync[0][2] == "http://localhost:8000"

        # Counter đã đốt phải được ghi ra tệp — chỉ MỘT số, không gì khác.
        assert tep.read_text(encoding="utf-8").strip() == "55000123"

    def test_sync_casbin_ghi_counter_TRUOC_khi_goi_sync(
        self, mfa_gate, monkeypatch, tmp_path
    ):
        """Sync đỏ thì counter VẪN đã bị đốt thật ⇒ vẫn phải để lại dấu.

        Ghi counter sau khi sync thành công là một lỗ: lượt sync hỏng vẫn tiêu
        một counter của backend, mà bước sau lại không biết để chờ qua nó.
        """
        tep = tmp_path / "counter"
        monkeypatch.setenv("E2E_API_URL", "http://localhost:8000")
        monkeypatch.setenv("QLTS_TOTP_COUNTER_FILE", str(tep))
        monkeypatch.setattr(
            mfa_gate,
            "_runtime_account_values",
            lambda: [("admin", "admin", "pw", "admin", "S1")],
        )
        monkeypatch.setattr(
            mfa_gate,
            "_dang_nhap_va_chung_minh",
            lambda a, b: mfa_gate.PhienDaXacThuc(
                "admin", object(), object(), {}, 55_000_456
            ),
        )

        def sync_hong(opener, jar, base):
            raise mfa_gate.GateError("sync hỏng")

        monkeypatch.setattr(mfa_gate, "_sync_casbin_after_seed", sync_hong)
        with pytest.raises(mfa_gate.GateError, match="sync hỏng"):
            mfa_gate.sync_casbin()
        assert tep.read_text(encoding="utf-8").strip() == "55000456"

    def test_sync_casbin_doi_tai_khoan_co_MFA(self, mfa_gate, monkeypatch, tmp_path):
        """Tài khoản sync không đi qua MFA ⇒ không có counter nào để cách ly."""
        monkeypatch.setenv("E2E_API_URL", "http://localhost:8000")
        monkeypatch.setenv("QLTS_TOTP_COUNTER_FILE", str(tmp_path / "c"))
        monkeypatch.setattr(
            mfa_gate,
            "_runtime_account_values",
            lambda: [("admin", "admin", "pw", "admin", None)],
        )
        monkeypatch.setattr(
            mfa_gate,
            "_dang_nhap_va_chung_minh",
            lambda a, b: mfa_gate.PhienDaXacThuc("admin", object(), object(), {}, None),
        )
        monkeypatch.setattr(
            mfa_gate,
            "_sync_casbin_after_seed",
            lambda *a: pytest.fail("không được sync"),
        )
        with pytest.raises(mfa_gate.GateError, match="không đi qua MFA"):
            mfa_gate.sync_casbin()

    # ------------------------------------------------------------------
    # Cách ly counter TOTP giữa sync và preflight.
    # ------------------------------------------------------------------

    def test_tep_counter_chi_chua_so(self, mfa_gate, tmp_path):
        """Tệp trung gian chỉ được mang MỘT số nguyên, không gì khác.

        Nó đi qua ranh giới hai bước workflow nên là một kênh dữ liệu thật.
        Mọi thứ khác lọt vào đây — secret, mã TOTP, tên tài khoản — là bản sao
        bí mật nằm ngoài mọi cơ chế che.
        """
        tep = tmp_path / "counter"
        mfa_gate._ghi_counter_da_tieu(tep, 55_000_000)
        assert tep.read_text(encoding="utf-8") == "55000000\n"
        assert mfa_gate._doc_counter_da_tieu(tep) == 55_000_000

        for xau in ("", "  ", "abc", "55000000 JBSWY3DP", "-1", "5.5", "0x10"):
            tep.write_text(xau, encoding="utf-8")
            with pytest.raises(mfa_gate.GateError, match="chỉ chứa chữ số"):
                mfa_gate._doc_counter_da_tieu(tep)

    def test_thieu_tep_counter_phai_do_khong_duoc_mac_dinh_0(self, mfa_gate, tmp_path):
        """Thiếu tệp ⇒ ĐỎ. Mặc định 0 sẽ làm phép chờ luôn thoả ngay lập tức."""
        with pytest.raises(mfa_gate.GateError, match="thiếu tệp counter"):
            mfa_gate._doc_counter_da_tieu(tmp_path / "khong-ton-tai")

    def test_ghi_counter_tu_choi_gia_tri_khong_hop_le(self, mfa_gate, tmp_path):
        """`True` là `int` trong Python — phải bị loại, nếu không ghi ra `1`."""
        tep = tmp_path / "c"
        for xau in (True, -1, "55", 5.0, None):
            with pytest.raises(mfa_gate.GateError, match="số nguyên không âm"):
                mfa_gate._ghi_counter_da_tieu(tep, xau)

    def test_dieu_kien_cho_counter_phai_nghiem_ngat(self, mfa_gate, monkeypatch):
        """`>` chứ không `>=`: backend từ chối khi `counter <= đã_lưu`.

        Ca biên là lúc `counter_hiện_tại - 1` BẰNG counter đã tiêu. Với `>=`
        phép chờ trả về ngay, preflight gửi lại đúng mã đã đốt, và verify-mfa
        bị guard đơn điệu từ chối — trong khi thiết kế cấm retry.
        """
        da_tieu = 55_000_000
        # Đồng hồ đứng yên ở đúng ca biên: floor(t/30) - 1 == da_tieu.
        monkeypatch.setattr(time, "time", lambda: (da_tieu + 1) * 30 + 5)
        monkeypatch.setattr(mfa_gate.time, "sleep", lambda _s: None)
        with pytest.raises(mfa_gate.GateError, match="chưa vượt"):
            mfa_gate._cho_counter_vuot(da_tieu, han_giay=0.0)

        # Vượt đúng một bậc thì phải trả về ngay.
        monkeypatch.setattr(time, "time", lambda: (da_tieu + 2) * 30 + 5)
        assert mfa_gate._cho_counter_vuot(da_tieu, han_giay=0.0) == da_tieu + 2

    def test_cho_counter_het_han_phai_do_khong_duoc_di_tiep(
        self, mfa_gate, monkeypatch
    ):
        """Hết hạn mà đồng hồ không tiến là sự cố thật — ĐỎ, không thử lại."""
        monkeypatch.setattr(time, "time", lambda: 55_000_000 * 30 + 1)
        monkeypatch.setattr(mfa_gate.time, "sleep", lambda _s: None)
        with pytest.raises(mfa_gate.GateError, match="đồng hồ không tiến"):
            mfa_gate._cho_counter_vuot(55_000_000, han_giay=0.0)

    # ------------------------------------------------------------------
    # Preflight cuối: CHỈ ĐỌC, và lấy mẫu đủ số kết nối.
    # ------------------------------------------------------------------

    def _preflight_gia_lap(self, mfa_gate, monkeypatch, tmp_path, *, ma_probe=200):
        """Chạy `preflight()` thật với mạng giả lập; trả danh sách URL đã gọi."""
        tep = tmp_path / "counter"
        tep.write_text("10\n", encoding="utf-8")
        monkeypatch.setenv("E2E_API_URL", "http://localhost:8000")
        monkeypatch.setenv("QLTS_TOTP_COUNTER_FILE", str(tep))
        monkeypatch.setattr(
            mfa_gate,
            "_runtime_account_values",
            lambda: [
                ("admin", "admin", "pw", "admin", "S1"),
                ("officer", "vothithuthuhien", "pw", "officer", None),
                ("manager", "phanthithuyvan", "pw", "manager", "S2"),
                ("setup", "vothithuthuhien", "pw", "officer", None),
            ],
        )
        monkeypatch.setattr(mfa_gate, "_cho_counter_vuot", lambda *a, **k: 12)
        monkeypatch.setattr(
            mfa_gate,
            "_dang_nhap_va_chung_minh",
            lambda acc, base: mfa_gate.PhienDaXacThuc(
                acc[0], object(), object(), {"user": {"role": acc[3]}}, None
            ),
        )
        goi: list[tuple] = []

        def fake_request(opener, method, url, **kwargs):
            goi.append((method, url))
            return (ma_probe, [])

        monkeypatch.setattr(mfa_gate, "_request_json", fake_request)
        return goi

    def test_preflight_cho_counter_truoc_moi_cham_mang(
        self, mfa_gate, monkeypatch, tmp_path
    ):
        """`preflight()` phải THỰC SỰ gọi phép chờ, và gọi TRƯỚC mọi request.

        Ca này tồn tại vì đột biến "gỡ hẳn lời gọi `_cho_counter_vuot`" đi lọt
        qua toàn bộ bộ test: mọi ca khác đều monkeypatch phép chờ, nên chúng
        xanh y hệt dù đường chạy thật không còn chờ nữa. Không chờ thì mã của
        `counter trước` có thể vẫn đúng counter mà bước sync đã đốt, và backend
        từ chối nó theo bất biến đơn điệu — trong khi thiết kế CẤM retry.
        """
        tep = tmp_path / "counter"
        tep.write_text("777\n", encoding="utf-8")
        monkeypatch.setenv("E2E_API_URL", "http://localhost:8000")
        monkeypatch.setenv("QLTS_TOTP_COUNTER_FILE", str(tep))
        monkeypatch.setattr(
            mfa_gate,
            "_runtime_account_values",
            lambda: [("officer", "vothithuthuhien", "pw", "officer", None)],
        )

        su_kien: list[str] = []
        monkeypatch.setattr(
            mfa_gate,
            "_cho_counter_vuot",
            lambda counter, **k: su_kien.append("CHO:%d" % counter) or 999,
        )
        monkeypatch.setattr(
            mfa_gate,
            "_dang_nhap_va_chung_minh",
            lambda acc, base: su_kien.append("DANGNHAP")
            or mfa_gate.PhienDaXacThuc(acc[0], object(), object(), {}, None),
        )
        monkeypatch.setattr(
            mfa_gate,
            "_request_json",
            lambda *a, **k: su_kien.append("HTTP") or (200, []),
        )
        monkeypatch.setattr(mfa_gate, "_probe_fleet", lambda *a, **k: None)

        with pytest.raises(mfa_gate.GateError, match="thiếu phiên"):
            mfa_gate.preflight()

        assert "CHO:777" in su_kien, "preflight KHÔNG chờ counter đã tiêu"
        assert su_kien[0] == "CHO:777", (
            "phép chờ phải đứng TRƯỚC mọi lượt chạm mạng, thấy %r" % (su_kien[:3],)
        )

    def test_preflight_read_only_khong_goi_route_ghi(
        self, mfa_gate, monkeypatch, tmp_path
    ):
        """Preflight cuối không được chạm endpoint sync — nó chỉ ĐỌC.

        Móc sync vào đây nghĩa là cái 200 đo được một phần do CHÍNH nó vừa tạo
        ra: cổng tự chứng minh mình bằng thứ mình vừa thay đổi.
        """
        goi = self._preflight_gia_lap(mfa_gate, monkeypatch, tmp_path)
        monkeypatch.setattr(
            mfa_gate,
            "_sync_casbin_after_seed",
            lambda *a, **k: pytest.fail("preflight KHÔNG được sync policy"),
        )
        mfa_gate.preflight()

        assert all(m == "GET" for m, _u in goi), "preflight phát request không phải GET"
        assert all(mfa_gate.CASBIN_SYNC_ROUTE.split("?")[0] not in u for _m, u in goi)
        assert all(u.endswith(mfa_gate.PROTECTED_ROUTE) for _m, u in goi)

    def test_preflight_lay_mau_du_luot_cho_ba_vai_dac_quyen(
        self, mfa_gate, monkeypatch, tmp_path
    ):
        """4 probe của 4 đường + 3 × PROBE_FLEET_LUOT kết nối lấy mẫu."""
        goi = self._preflight_gia_lap(mfa_gate, monkeypatch, tmp_path)
        mfa_gate.preflight()
        assert len(goi) == 4 + 3 * mfa_gate.PROBE_FLEET_LUOT, len(goi)
        assert mfa_gate.PROBE_FLEET_LUOT >= 32

    def test_probe_fleet_mot_ma_khac_200_la_do(self, mfa_gate, monkeypatch):
        """Chỉ MỘT lượt 403 giữa 32 lượt cũng phải ĐỎ — fleet chưa hội tụ."""
        phien = mfa_gate.PhienDaXacThuc("manager", object(), object(), {}, None)
        con_lai = [200] * (mfa_gate.PROBE_FLEET_LUOT - 1)
        thu_tu = con_lai[:5] + [403] + con_lai[5:]

        def fake_request(opener, method, url, **kwargs):
            return (thu_tu.pop(0), {"detail": "forbidden"})

        monkeypatch.setattr(mfa_gate, "_request_json", fake_request)
        with pytest.raises(mfa_gate.GateError, match="fleet CHƯA hội tụ"):
            mfa_gate._probe_fleet(phien, "http://localhost:8000")

    def test_probe_fleet_thieu_luot_la_do_rieng(self, mfa_gate, monkeypatch):
        """Đủ-số-lượt và toàn-200 là HAI phép riêng.

        Gộp lại thì khi đỏ không biết đỏ vì thiếu lượt hay vì có mã lạ.
        """
        phien = mfa_gate.PhienDaXacThuc("admin", object(), object(), {}, None)
        goc = mfa_gate._probe_fleet.__globals__["PROBE_FLEET_LUOT"]
        assert goc == mfa_gate.PROBE_FLEET_LUOT
        nguon = inspect.getsource(mfa_gate._probe_fleet)
        assert nguon.count("raise GateError") == 2, (
            "cần ĐÚNG hai nhánh đỏ riêng: thiếu lượt, và mã khác 200"
        )

    # ------------------------------------------------------------------
    # Một nguồn chuẩn cho đường xác thực.
    # ------------------------------------------------------------------

    def test_sync_va_preflight_dung_chung_ham_dang_nhap(self, mfa_gate):
        """Cả hai đường phải đi qua `_dang_nhap_va_chung_minh`, không tự đăng nhập.

        Hai bản sao thì mọi hàng rào ở chặng chỉ-mật-khẩu phải vá hai lần, và
        lần thứ hai là lần bị quên.
        """
        fn = _ham_theo_ten(("sync_casbin", "_preflight_account"))
        for ten, node in fn.items():
            goi = {
                n.func.id
                for n in ast.walk(node)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
            }
            assert "_dang_nhap_va_chung_minh" in goi, (
                f"{ten} không đi qua hàm đăng nhập chung"
            )
            chuoi = ast.dump(node)
            assert "/api/auth/login" not in chuoi, f"{ten} tự gọi /api/auth/login"
            assert "/api/auth/verify-mfa" not in chuoi, f"{ten} tự gọi verify-mfa"

    def test_preflight_account_khong_con_before_probe(self, mfa_gate):
        """Chữ ký `_preflight_account` không được còn tham số callback nào."""
        chu_ky = inspect.signature(mfa_gate._preflight_account)
        assert list(chu_ky.parameters) == ["account", "base_url"], chu_ky

        # Soi AST chứ không dò chuỗi: docstring CÓ nhắc tên cũ để giải thích vì
        # sao nó bị gỡ, và một phép `in` trên mã nguồn sẽ bắt trúng lời giải
        # thích ấy thay vì bắt mã.
        node = _ham_theo_ten(("_preflight_account",))["_preflight_account"]
        ten_dung = {
            n.id for n in ast.walk(node) if isinstance(n, ast.Name)
        } | {a.arg for a in ast.walk(node) if isinstance(a, ast.arg)}
        assert "before_probe" not in ten_dung, "mã vẫn dùng `before_probe`"

    def test_main_khai_du_bon_lenh(self, mfa_gate):
        """`sync-casbin` phải là lệnh THẬT, không phải nhánh chết."""
        nguon = inspect.getsource(mfa_gate.main)
        assert '"generate", "bootstrap", "sync-casbin", "preflight"' in nguon
        assert "sync_casbin()" in nguon

    def test_preflight_kiem_dung_vai_tra_ve(self, mfa_gate, monkeypatch):
        """Đăng nhập được KHÔNG chứng minh đúng quyền.

        Một cặp credential hợp lệ của vai khác vẫn cho 200 ở cả login lẫn
        verify; chỉ phép so `actual_role != expected_role` mới bắt được.
        """
        su_kien: list[str] = []
        responses = [
            (200, {"mfa_required": True, "mfa_token": "challenge"}),
            (401, {"detail": "Not authenticated"}),
            (200, {"user": {"role": "officer"}}),  # <-- sai vai
            (200, []),                             # KHÔNG được dùng tới
        ]

        def fake_request(opener, method, url, **kwargs):
            su_kien.append(method)
            return responses.pop(0)

        monkeypatch.setattr(mfa_gate, "_request_json", fake_request)
        monkeypatch.setattr(
            mfa_gate, "_totp_for_preflight", lambda *args: ("123456", 55_000_000)
        )
        with pytest.raises(mfa_gate.GateError) as loi:
            mfa_gate._preflight_account(
                (
                    "admin",
                    "admin",
                    "password",
                    "admin",
                    "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
                ),
                "http://localhost:8000",
            )
        assert "authenticated role is" in str(loi.value)
        assert "'officer'" in str(loi.value)

        assert su_kien == ["POST", "GET", "POST"], (
            "vai sai mà cổng vẫn đi tiếp (probe cuối phải KHÔNG được phát): %r"
            % (su_kien,)
        )


# ---------------------------------------------------------------------------
# GÓI P6 (nợ 03) — phép QUÉT nguồn pytest của CI phải tự đúng
# ---------------------------------------------------------------------------
def _wf_gia(run: str | None = None, extra: str | None = None, env: str | None = None) -> str:
    """Workflow giả tối thiểu để thử bộ quét (không đụng tệp thật)."""
    d = "jobs:\n  j:\n"
    if env is not None:
        d += "    env:\n      PYTEST_ADDOPTS: %s\n" % env
    if extra is not None:
        d += "    strategy:\n      matrix:\n        include:\n          - pytest_extra: %s\n" % extra
    d += "    steps:\n      - name: x\n        run: |\n"
    d += "".join("          %s\n" % dong for dong in (run or "echo xong").splitlines())
    return d


class TestNguonPytestCiTuQuet:
    def test_quet_ra_du_workflow_chay_pytest_va_khong_rong(self):
        """Fail-closed: quét ra 0 workflow (hoặc mất một workflow trong sàn) ⇒ ĐỎ, không phải "không có gì để canh"."""
        nguon = _nguon_pytest_cua_ci()
        workflow = {n for n, (_, loai) in nguon.items() if loai == "workflow"}
        assert workflow, "quét ra 0 workflow — regex quét hỏng, hợp đồng KHÔNG được tự tan thành rỗng"
        thieu = [n for n in SAN_WORKFLOW_PYTEST if n not in workflow]
        assert not thieu, (
            "workflow chạy pytest chính vắng khỏi kết quả quét: %s — đổi tên hay quét hỏng? cập nhật "
            "SAN_WORKFLOW_PYTEST nếu là đổi tên có chủ ý" % thieu
        )
        assert "nightly-regression.yml" in workflow and "pytest.ini" in nguon

    def test_quet_thay_ca_script_goi_pytest_bang_danh_sach_doi_so(self):
        """`tests-e2e/session-survival/kiem-phien.py` chạy pytest trong job `session-survival` — phải nằm trong tập canh."""
        nhan = [n for n, (_, loai) in _nguon_pytest_cua_ci().items() if loai == "script"]
        assert "tests-e2e/session-survival/kiem-phien.py" in nhan, nhan

    def test_nguon_la_workflow_tu_quet_chu_khong_phai_bang_tay(self):
        """Workflow mới có `run: python -m pytest …` tự vào tập canh: kiểm trên chính hàm quét bằng một văn bản giả."""
        goi, _ = _doi_so_pytest_trong_workflow(_wf_gia("python -m pytest tests -q"))
        assert goi == [["tests", "-q"]]
        goi, _ = _doi_so_pytest_trong_workflow(_wf_gia("echo khong goi gi ca"))
        assert goi == []

    @pytest.mark.parametrize(
        ("ten", "wf", "ky_vong"),
        [
            ("-l", _wf_gia("python -m pytest tests -q -l"), "-l"),
            ("-ql gộp", _wf_gia("python -m pytest tests -ql"), "-l"),
            ("-lq gộp", _wf_gia("python -m pytest tests -lq"), "-l"),
            ("-vl gộp", _wf_gia("python -m pytest tests -vl"), "-l"),
            ("-vv", _wf_gia("python -m pytest tests -vv"), "-vv"),
            ("-v -v rời", _wf_gia("python -m pytest tests -v -v"), "-vv"),
            ("--showlocals sau dòng nối", _wf_gia("python -m pytest a \\\n  --showlocals"), "--showlocals"),
            ("--fulltrace", _wf_gia("python -m pytest a --fulltrace"), "--fulltrace"),
            ("--full-trace", _wf_gia("python -m pytest a --full-trace"), "--full-trace"),
            ("-l ở dòng nối", _wf_gia("python -m pytest a \\\n  -q \\\n  -l"), "-l"),
            ("pytest trần", _wf_gia("pytest -l tests/"), "-l"),
            ("gán biến môi trường trước", _wf_gia("FOO=1 pytest -l"), "-l"),
            ("sau &&", _wf_gia("cd Backend_FastAPI && python -m pytest t -l"), "-l"),
            ("trước đường ống", _wf_gia("python -m pytest t -l | tee out.txt"), "-l"),
            ("ma trận pytest_extra", _wf_gia(extra="-l"), "-l"),
            ("PYTEST_ADDOPTS", _wf_gia(env="-vv"), "-vv"),
        ],
    )
    def test_co_cam_bi_bat_o_moi_dang_viet(self, ten, wf, ky_vong):
        assert ky_vong in _co_cam_trong_workflow(wf), "bộ quét lọt cờ cấm dạng: %s" % ten

    def test_khoi_run_gap_yaml_van_bi_bat(self):
        """`run: >-` gấp nhiều dòng vật lý thành MỘT lệnh — cờ ở dòng cuối khối vẫn là đối số của pytest."""
        gap = (
            "jobs:\n  j:\n    steps:\n      - name: x\n        run: >-\n"
            "          python -m pytest tests\n          -q --tb=short\n          --timeout=60\n          -l\n"
        )
        assert "-l" in _co_cam_trong_workflow(gap)

    @pytest.mark.parametrize(
        ("ten", "wf"),
        [
            ("wc -l của shell", _wf_gia('echo "Kiểm kê: $(wc -l < /tmp/collected.txt) node id"\nls -l')),
            ("grep -l sau lời gọi pytest", _wf_gia("python -m pytest t -q > out.txt 2>&1 || rc=$?\ngrep -l foo out.txt")),
            ("-p / -k / -m nhận đối số", _wf_gia('python -m pytest t -q -p no:cacheprovider -k "x_l and y_l" -m unit')),
            ("cờ hợp lệ thường dùng", _wf_gia("python -m pytest t -q --tb=short --timeout=60 --durations=25")),
            ("pytest chỉ nằm trong echo", _wf_gia('echo "pytest -l là cờ cấm"\necho pytest -l')),
            ("cài pytest", _wf_gia("pip install pytest==8.4.2 PyYAML==6.0.3")),
            ("dòng chú thích trong run", _wf_gia("# python -m pytest -l\npython -m pytest t -q")),
            ("--version", _wf_gia("python -m pytest --version")),
            ("pytest_extra hợp lệ", _wf_gia(extra="--durations=25")),
        ],
    )
    def test_lenh_shell_va_co_hop_le_khong_bi_bat_nham(self, ten, wf):
        assert _co_cam_trong_workflow(wf) == [], "đỏ nhầm ở: %s" % ten

    def test_nightly_backend_pytest_co_dong_wc_l_ma_khong_do_nham(self):
        """Chính tệp từng khiến bảng tay không dám nới: có `wc -l` mà phải XANH, và phải có lời gọi pytest thật."""
        p = GOC / ".github" / "workflows" / "nightly-backend-pytest.yml"
        noi_dung = _phai_ton_tai(p, "nightly-backend-pytest.yml").read_text(encoding="utf-8")
        assert re.search(r"\bwc -l\b", noi_dung), "tiền đề: tệp còn dòng `wc -l` (ca này đo đúng chỗ dễ đỏ nhầm)"
        goi, _ = _doi_so_pytest_trong_workflow(noi_dung)
        assert len(goi) >= 3, "nightly gọi pytest ở ≥ 3 chỗ (collect inventory, collect lát, chạy lát): %d" % len(goi)
        assert _co_cam_trong_workflow(noi_dung) == []

    @pytest.mark.parametrize(
        ("ini", "ky_vong"),
        [
            ("[pytest]\naddopts =\n    -v\n    -l\n", "-l"),
            ("[pytest]\naddopts = -vv --strict-markers\n", "-vv"),
            ("[pytest]\naddopts =\n    -v\n    --showlocals\n", "--showlocals"),
        ],
    )
    def test_pytest_ini_addopts_bi_canh(self, ini, ky_vong):
        assert ky_vong in _co_cam_trong_addopts(ini)

    def test_pytest_ini_that_khong_co_co_cam(self):
        p = _phai_ton_tai(GOC / "Backend_FastAPI" / "pytest.ini", "pytest.ini")
        assert _co_cam_trong_addopts(p.read_text(encoding="utf-8")) == []

    @pytest.mark.parametrize(
        ("noi_dung", "ky_vong"),
        [
            ('subprocess.run([sys.executable, "-m", "pytest", "-q", "-l"])', "-l"),
            ('subprocess.run([sys.executable, "-m", "pytest", "-ql"])', "-l"),
            ('subprocess.run([sys.executable, "-m", "pytest", "--showlocals"])', "--showlocals"),
        ],
    )
    def test_script_goi_pytest_bi_canh(self, noi_dung, ky_vong):
        assert ky_vong in _co_cam_trong_script(noi_dung)


# ---------------------------------------------------------------------------
# Lượt sửa Codex 03-12 (K1 CHẶN): bộ quét THEO tệp được gọi; tệp được gọi vắng ⇒ ĐỎ
# ---------------------------------------------------------------------------
#: Script shell mang cờ cấm bên trong — workflow chỉ gọi `bash scripts/check.sh`, không có chữ `pytest` nào trong workflow.
_SCRIPT_CO_L = "#!/usr/bin/env bash\nset -euo pipefail\ncd Backend_FastAPI\npython -m pytest tests -q -l\n"


def _kho_gia(tmp_path: pathlib.Path, tep: dict[str, str | bytes]) -> pathlib.Path:
    """Kho giả tối thiểu cho bộ quét: hai nguồn cố định (`nightly-regression.yml`, `pytest.ini`) + các tệp truyền vào."""
    tat_ca: dict[str, str | bytes] = {
        ".github/workflows/nightly-regression.yml": "jobs: {}\n",
        "Backend_FastAPI/pytest.ini": "[pytest]\naddopts = -q\n",
        **tep,
    }
    for rel, nd in tat_ca.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(nd, bytes):
            p.write_bytes(nd)
        else:
            p.write_text(nd, encoding="utf-8")
    return tmp_path


def _wf_wd(run: str, wd: str) -> str:
    """Workflow giả có `defaults.run.working-directory` ở job."""
    return (
        "jobs:\n  j:\n    defaults:\n      run:\n        working-directory: %s\n"
        "    steps:\n      - name: x\n        run: %s\n" % (wd, run)
    )


class TestTheoScriptDuocGoi:
    @pytest.mark.parametrize(
        ("lenh", "tep_them"),
        [
            ("bash scripts/check.sh", {}),
            ("sh scripts/check.sh", {}),
            ("./scripts/check.sh", {}),
            ("source scripts/check.sh", {}),
            (". scripts/check.sh", {}),
            ("timeout 600 bash scripts/check.sh --nhanh", {}),
            ("KQ=$(bash scripts/check.sh)", {}),
            ("cd scripts && bash check.sh", {}),
            ("bash scripts/ngoai.sh", {"scripts/ngoai.sh": "echo bat dau\nbash scripts/check.sh\n"}),
            (
                "python scripts/chay.py",
                {"scripts/chay.py": "import subprocess\nsubprocess.run(['bash', 'scripts/check.sh'])\n"},
            ),
        ],
        ids=[
            "bash", "sh", "cham-gach", "source", "cham", "timeout", "thay-the-lenh", "cd-roi-goi", "long-hai-tang",
            "python-goi-bash",
        ],
    )
    def test_workflow_goi_script_shell_co_pytest_l_bi_bat(self, tmp_path, lenh, tep_them):
        """Kịch bản Codex K1: workflow MỚI chỉ gọi script; `pytest -l` nằm TRONG script ⇒ ĐỎ, nêu đúng tệp script."""
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": _wf_gia(lenh), "scripts/check.sh": _SCRIPT_CO_L, **tep_them})
        vi_pham = _vi_pham_cua_kho(goc)
        assert "scripts/check.sh bật '-l'" in vi_pham, vi_pham

    def test_working_directory_cua_job_duoc_dung_de_tim_script(self, tmp_path):
        goc = _kho_gia(
            tmp_path,
            {
                ".github/workflows/moi.yml": _wf_wd("bash ../scripts/check.sh", "Backend_FastAPI"),
                "scripts/check.sh": _SCRIPT_CO_L,
            },
        )
        assert "scripts/check.sh bật '-l'" in _vi_pham_cua_kho(goc)

    @pytest.mark.parametrize(
        ("lenh", "tep", "nhan"),
        [
            ("make test", {"Makefile": "test:\n\tpython -m pytest tests -l\n"}, "Makefile"),
            ("tox -e py312", {"tox.ini": "[testenv]\ncommands =\n    pytest -l tests\n"}, "tox.ini"),
            (
                "pre-commit run --all-files",
                {
                    ".pre-commit-config.yaml": "repos:\n  - repo: local\n    hooks:\n      - id: t\n        name: t\n"
                    "        entry: python -m pytest -l\n        language: system\n"
                },
                ".pre-commit-config.yaml",
            ),
            (
                "nox -s tests",
                {"noxfile.py": "import nox\n\n\n@nox.session\ndef tests(session):\n    session.run('pytest', '-l')\n"},
                "noxfile.py",
            ),
            (
                "python -m congcu.chay",
                {"congcu/__init__.py": "", "congcu/chay.py": "import pytest\n\npytest.main(['tests', '-l'])\n"},
                "congcu/chay.py",
            ),
        ],
        ids=["make", "tox", "pre-commit", "nox", "python-m-module-trong-kho"],
    )
    def test_trinh_chay_khac_toi_pytest_bi_canh(self, tmp_path, lenh, tep, nhan):
        """§6 — đường khác tới pytest: Makefile / tox / pre-commit / nox / module trong kho."""
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": _wf_gia(lenh), **tep})
        assert "%s bật '-l'" % nhan in _vi_pham_cua_kho(goc)

    @pytest.mark.parametrize(
        ("lenh", "tep_them"),
        [
            ("bash scripts/khong-co.sh", {}),
            ("./scripts/khong-co.sh", {}),
            ('bash "$THU_MUC/check.sh"', {}),
            ("bash /tmp/check.sh", {}),
            ("bash scripts/ngoai.sh", {"scripts/ngoai.sh": "bash scripts/mat-tich.sh\n"}),
            ("bash scripts/nhi-phan.sh", {"scripts/nhi-phan.sh": b"\xff\xfe\x00bash\n"}),
            ("python scripts/khong_co.py", {}),
            ("make test", {}),
        ],
        ids=[
            "bash-vang", "cham-gach-vang", "duong-bien", "duong-tuyet-doi", "long-vang", "khong-doc-duoc", "python-vang",
            "make-khong-makefile",
        ],
    )
    def test_tep_duoc_goi_vang_hoac_khong_doc_duoc_la_do(self, tmp_path, lenh, tep_them):
        """Fail-closed: không đọc được tệp được gọi thì KHÔNG được coi là sạch (không bỏ qua im lặng)."""
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": _wf_gia(lenh), **tep_them})
        _, loi = _quet_nguon_pytest(goc)
        assert loi, "tệp được gọi vắng / không đọc được mà bộ quét im lặng: %s" % lenh
        assert any(x.startswith(("moi.yml ", "scripts/")) for x in loi), loi

    def test_vong_goi_dung_lai_khong_treo(self, tmp_path):
        goc = _kho_gia(
            tmp_path,
            {
                ".github/workflows/moi.yml": _wf_gia("bash scripts/a.sh"),
                "scripts/a.sh": "bash scripts/b.sh\n",
                "scripts/b.sh": "bash scripts/a.sh\npython -m pytest t -q\n",
            },
        )
        nguon, loi = _quet_nguon_pytest(goc)
        assert loi == [] and {"scripts/a.sh", "scripts/b.sh"} <= set(nguon), (loi, sorted(nguon))

    def test_chuoi_goi_qua_tran_la_do(self, tmp_path):
        so = _GIOI_HAN_DE_QUY + 2
        chuoi = {"scripts/s%d.sh" % i: "bash scripts/s%d.sh\n" % (i + 1) for i in range(so)}
        chuoi["scripts/s%d.sh" % so] = "echo het\n"
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": _wf_gia("bash scripts/s0.sh"), **chuoi})
        _, loi = _quet_nguon_pytest(goc)
        assert any("sâu quá" in x for x in loi), loi

    def test_script_sach_duoc_goi_van_xanh(self, tmp_path):
        """Không đỏ nhầm: `wc -l`, `curl -vv`, `bash -c '…'`, heredoc Python có dòng `source = 1`, lời gọi pytest sạch."""
        sach = (
            "set -euo pipefail\nwc -l < /tmp/x\ncurl -vv http://x\nbash -c 'echo hi'\n"
            "python - <<'PY'\nsource = 1\nimport subprocess\nsubprocess.run(['wc', '-l', 'x'])\nPY\n"
            'echo "xong (kết quả: $RC). Mở log"\npython -m pytest tests -q --tb=short\n'
        )
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": _wf_gia("bash scripts/sach.sh"), "scripts/sach.sh": sach})
        nguon, _ = _quet_nguon_pytest(goc)
        assert "scripts/sach.sh" in nguon, "tiền đề: bộ quét phải THEO tới script được gọi"
        assert _vi_pham_cua_kho(goc) == []

    def test_kho_that_moi_tep_duoc_goi_deu_theo_duoc(self):
        """Kho thật: 0 lỗi theo lời gọi, và phép theo CÓ chạy (sàn: `frontend-image-smoke.yml` gọi
        `bash .github/scripts/frontend-smoke-check.sh` — tệp shell ấy phải nằm trong tập canh)."""
        nguon, loi = _quet_nguon_pytest(GOC)
        assert loi == [], loi
        assert nguon.get(".github/scripts/frontend-smoke-check.sh", (None, None))[1] == "shell", sorted(nguon)

    def test_kho_that_liet_ke_duong_khac_toi_pytest(self):
        """§6 liệt kê bằng máy: mọi tệp cấu hình trình chạy test (tox / nox / pre-commit / Makefile)
        có mặt đều trong tập canh."""
        nguon, _ = _quet_nguon_pytest(GOC)
        co_mat = [rel for rel, _ in CAU_HINH_TRINH_CHAY if (GOC / rel).is_file()]
        assert ".pre-commit-config.yaml" in co_mat, "tiền đề: kho hiện có .pre-commit-config.yaml (đo 03-12)"
        assert [rel for rel in co_mat if rel not in nguon] == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex 03-12 (K1 SỬA): script Python — chỉ đối số của lời gọi pytest CHÍNH
# ---------------------------------------------------------------------------
class TestScriptPythonChiXetLoiGoiPytest:
    @pytest.mark.parametrize(
        ("noi_dung", "ky_vong"),
        [
            ('import pytest\n\npytest.main(["-l"])\n', "-l"),
            ('import pytest\n\npytest.main(["tests", "-ql"])\n', "-l"),
            ('from pytest import main\n\nmain(args=["tests", "-v", "-v"])\n', "-vv"),
            ("session.run('pytest', '-l')\n", "-l"),
            ('import os\n\nos.system("python -m pytest tests -l")\n', "-l"),
            ('CO = ["-q", "-l"]\nsubprocess.run(["pytest", *CO])\n', "-l"),
            (
                "def _chay(goc, *ds):\n    return subprocess.run([sys.executable, '-m', 'pytest', *ds])\n\n\n"
                "_chay(g, 'tests', '-q')\n_chay(g, 'tests', '-l')\n",
                "-l",
            ),
        ],
        ids=[
            "pytest-main-l", "pytest-main-gop-ql", "main-nhap-tu-pytest-v-v", "nox-session-run", "chuoi-lenh",
            "bien-danh-sach", "varargs-diem-goi",
        ],
    )
    def test_co_cam_trong_loi_goi_pytest_bi_bat(self, noi_dung, ky_vong):
        assert ky_vong in _co_cam_trong_script(noi_dung)

    @pytest.mark.parametrize(
        "noi_dung",
        [
            # kịch bản Codex: literal `-l` của lệnh KHÁC đứng cạnh một lời gọi pytest sạch
            'import subprocess, sys\nsubprocess.run(["wc", "-l", "/tmp/x"])\n'
            'subprocess.run([sys.executable, "-m", "pytest", "tests", "-q"])\n',
            'import pytest\nLENH = ("grep", "-l", "x", "y")\npytest.main(["-q"])\n',
            # mỗi điểm gọi một danh sách: hai lần `-v` ở HAI lời gọi khác nhau không cộng thành `-vv`
            "def _chay(*ds):\n    subprocess.run(['pytest', *ds])\n\n\n_chay('-v')\n_chay('-v', '-q')\n",
        ],
        ids=["wc-l-canh-pytest-sach", "grep-l-trong-tuple", "v-o-hai-diem-goi"],
    )
    def test_literal_ngoai_loi_goi_pytest_khong_do_nham(self, noi_dung):
        assert _co_cam_trong_script(noi_dung) == []

    def test_day_doi_so_khong_phan_tich_duoc_la_do(self):
        """Fail-closed: `*sys.argv[1:]` đi thẳng vào pytest — không biết cờ nào ⇒ ĐỎ, không coi là sạch."""
        thay = _co_cam_trong_script('import subprocess, sys\nsubprocess.run(["pytest", *sys.argv[1:]])\n')
        assert any("không phân tích tĩnh được" in x for x in thay), thay

    def test_kiem_phien_that_doi_so_theo_tung_diem_goi(self):
        """Trên tệp thật: `_chay(goc, tran, *doi_so)` — đối số lấy từ HAI điểm gọi, không rỗng, không có dãy mù."""
        p = _phai_ton_tai(GOC / "tests-e2e" / "session-survival" / "kiem-phien.py", "kiem-phien.py")
        cac_ds, khong_ro = _doi_so_pytest_trong_python(p.read_text(encoding="utf-8"))
        assert khong_ro == []
        assert any("--collect-only" in d for d in cac_ds) and any("--tb=long" in d for d in cac_ds), cac_ds


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 2 (CHẶN): tên giữ dãy lệnh pytest bị SỬA / NỐI THÊM sau khi tạo ⇒ không phân tích được ⇒ ĐỎ
# ---------------------------------------------------------------------------
_DAU_CMD = 'import os, subprocess, sys\ncmd = [sys.executable, "-m", "pytest", "tests", "-q"]\n'


class TestDayLenhPytestBiSuaLaDo:
    def test_kich_ban_codex_runner_debug_them_l_sau_khi_tao(self):
        """Kịch bản Codex: `-l` chỉ được NỐI khi chạy lại job ở chế độ debug — literal lúc tạo sạch, dãy chạy thật có `-l`."""
        nd = _DAU_CMD + 'if os.environ.get("RUNNER_DEBUG"):\n    cmd.append("-l")\nsubprocess.run(cmd)\n'
        thay = _co_cam_trong_script(nd)
        assert any("'cmd'" in x and "không phân tích tĩnh được" in x for x in thay), thay

    @pytest.mark.parametrize(
        "noi_dung",
        [
            _DAU_CMD + 'cmd.extend(["-l"])\nsubprocess.run(cmd)\n',
            _DAU_CMD + 'cmd.insert(3, "-l")\nsubprocess.run(cmd)\n',
            _DAU_CMD + 'cmd += ["-l"]\nsubprocess.run(cmd)\n',
            _DAU_CMD + 'cmd[4] = "-l"\nsubprocess.run(cmd)\n',
            _DAU_CMD + 'subprocess.run(cmd + ["-l"])\n',
            _DAU_CMD + 'subprocess.run([*cmd, "-l"])\n',
            _DAU_CMD + 'def them(c):\n    c.append("-l")\n\n\nthem(cmd)\nsubprocess.run(cmd)\n',
            'import subprocess, sys\nX = tinh()\nsubprocess.run([sys.executable, "-m", "pytest"] + X)\n',
            'import subprocess, sys\n\n\ndef dung():\n    return [sys.executable, "-m", "pytest"]\n\n\n'
            'c = dung()\nc.append("-l")\nsubprocess.run(c)\n',
            'import subprocess\nCO = ["-q"]\nCO.append("-l")\nsubprocess.run(["pytest", *CO])\n',
            'import pytest\nds = ["-q"]\nds.append("-l")\npytest.main(ds)\n',
            'import subprocess\n\n\ndef f(*ds):\n    ds = ds + ("-l",)\n    subprocess.run(["pytest", *ds])\n\n\nf("-q")\n',
            'import subprocess\nF = "-q"\nF = "-l"\nsubprocess.run(["pytest", F])\n',
        ],
        ids=[
            "extend", "insert", "cong-bang", "gan-chi-so", "base-cong-tren-duong-goi", "chep-ra-starred", "truyen-ham-co-the-sua",
            "literal-cong-ve-tinh-toan", "tra-ve-tu-ham", "ten-phan-doi-so-bi-append", "pytest-main-ds-bi-append",
            "varargs-gan-lai", "co-hang-gan-hai-lan",
        ],
    )
    def test_moi_dang_sua_day_sau_khi_tao_la_do(self, noi_dung):
        thay = _co_cam_trong_script(noi_dung)
        assert any("không phân tích tĩnh được" in x for x in thay), thay

    def test_noi_bang_cong_toan_literal_van_doc_duoc_co(self):
        """`[…"pytest"] + ["-l"]` — mọi vế là literal ⇒ giải được, và `-l` ở vế sau bị BẮT (không phải bỏ qua)."""
        assert "-l" in _co_cam_trong_script('import subprocess, sys\nsubprocess.run([sys.executable, "-m", "pytest"] + ["-l"])\n')

    @pytest.mark.parametrize(
        "noi_dung",
        [
            _DAU_CMD + 'print(" ".join(cmd), len(cmd), f"{cmd}")\nsubprocess.run(cmd, check=True)\n',
            'import subprocess\n\n\ndef a():\n    cmd = ["pytest", "-q"]\n    subprocess.run(cmd)\n\n\n'
            'def b():\n    cmd = ["pytest", "-x"]\n    subprocess.run(cmd)\n',
            'import subprocess, sys\nsubprocess.run([sys.executable, "-m", "pytest"] + ["-q"])\n',
            # V14 không hồi quy: `-l` của lệnh khác đứng cạnh lời gọi pytest sạch
            'import subprocess, sys\nsubprocess.run(["wc", "-l", "/tmp/x"])\nsubprocess.run([sys.executable, "-m", "pytest", "tests", "-q"])\n',
        ],
        ids=["in-dem-ghep-chuoi", "hai-ham-cung-ten-cmd", "cong-toan-literal-sach", "wc-l-canh-pytest-sach"],
    )
    def test_dung_chi_doc_hoac_truyen_thang_vao_ham_chay_van_xanh(self, noi_dung):
        assert _co_cam_trong_script(noi_dung) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 2 (mục 2): pytest gọi qua BÍ DANH vẫn bị nhận diện
# ---------------------------------------------------------------------------
class TestBiDanhPytest:
    @pytest.mark.parametrize(
        "noi_dung",
        [
            'import pytest as pt\n\npt.main(["-l"])\n',
            'from pytest import main as m\n\nm(["tests", "-l"])\n',
            'import pytest as pt\n\nq = pt\nq.main(["-l"])\n',
            'import pytest\n\nchay = pytest.main\nchay(["-l"])\n',
        ],
        ids=["import-pytest-as-pt", "from-pytest-import-main-as-m", "gan-lai-mo-dun", "gan-ham-main"],
    )
    def test_bi_danh_pytest_main_bat_duoc_co_cam(self, noi_dung):
        assert "-l" in _co_cam_trong_script(noi_dung)

    @pytest.mark.parametrize(
        "noi_dung",
        [
            'import pytest\n\ngetattr(pytest, "main")(["-l"])\n',
            'import importlib\n\nimportlib.import_module("pytest").main(["-l"])\n',
            'import pytest\n\nchay_qua(pytest.main)\n',
        ],
        ids=["getattr", "import-module-dong", "truyen-ham-main-di-noi-khac"],
    )
    def test_duong_toi_pytest_main_khong_theo_duoc_la_do(self, noi_dung):
        thay = _co_cam_trong_script(noi_dung)
        assert any("không phân tích tĩnh được" in x for x in thay), thay

    def test_dung_pytest_binh_thuong_khong_do_nham(self):
        """`pytest.mark` / `pytest.raises` / `pt.main(["-q"])` sạch — bí danh không làm đỏ nhầm."""
        sach = (
            'import pytest\nimport pytest as pt\n\n\n@pytest.mark.parametrize("x", [1])\ndef test_a(x):\n'
            '    with pytest.raises(ValueError):\n        pass\n\n\npt.main(["-q"])\n'
        )
        assert _co_cam_trong_script(sach) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 2 (mục 3): năm đường lọt của bộ quét lời gọi — mỗi dạng một ca
# ---------------------------------------------------------------------------
_SCRIPT_SACH = "#!/usr/bin/env bash\npython -m pytest tests -q\n"
_PY_GOI_PYTEST_L = "import subprocess\nsubprocess.run(['pytest', 'tests', '-l'])\n"


def _py_chay(ma: str) -> dict[str, str]:
    """Workflow giả gọi `python scripts/chay.py`; `chay.py` mang mã truyền vào."""
    return {".github/workflows/moi.yml": _wf_gia("python scripts/chay.py"), "scripts/chay.py": ma}


class TestDuongLotBoQuetLoiGoi:
    @pytest.mark.parametrize(
        "lenh",
        ['echo "kết quả: $(bash scripts/check.sh)"', 'echo "kết quả: `bash scripts/check.sh`"'],
        ids=["a-thay-lenh-trong-nhay-kep", "a-backtick-trong-nhay-kep"],
    )
    def test_a_thay_lenh_nam_trong_nhay_kep_duoc_theo(self, tmp_path, lenh):
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": _wf_gia(lenh), "scripts/check.sh": _SCRIPT_CO_L})
        assert "scripts/check.sh bật '-l'" in _vi_pham_cua_kho(goc)

    @pytest.mark.parametrize(
        ("ma", "tep_them", "nhan"),
        [
            ("import subprocess\nsubprocess.run('bash scripts/check.sh', shell=True)\n", {}, "scripts/check.sh"),
            ("import os\nos.system('bash scripts/check.sh')\n", {}, "scripts/check.sh"),
            ("import os\nos.popen('bash scripts/check.sh').read()\n", {}, "scripts/check.sh"),
            ("import subprocess\nsubprocess.run(['bash', '-e', 'scripts/check.sh'])\n", {}, "scripts/check.sh"),
            (
                "import subprocess, sys\nsubprocess.run([sys.executable, '-u', 'scripts/con.py'])\n",
                {"scripts/con.py": _PY_GOI_PYTEST_L},
                "scripts/con.py",
            ),
        ],
        ids=["b-shell-true", "b-os-system", "b-os-popen", "b-co-truoc-ten-tep-bash-e", "b-co-truoc-ten-tep-python-u"],
    )
    def test_b_python_goi_bang_chuoi_lenh_hoac_co_truoc_ten_tep_duoc_theo(self, tmp_path, ma, tep_them, nhan):
        goc = _kho_gia(tmp_path, {**_py_chay(ma), "scripts/check.sh": _SCRIPT_CO_L, **tep_them})
        assert "%s bật '-l'" % nhan in _vi_pham_cua_kho(goc)

    @pytest.mark.parametrize(
        "ma",
        [
            "import subprocess, pathlib\nd = pathlib.Path('scripts') / 'check.sh'\nsubprocess.run(['bash', str(d)])\n",
            "import os\nx = 'check'\nos.system(f'bash scripts/{x}.sh')\n",
            "import subprocess\nsubprocess.run(dung_lenh())\n",
            "import shutil, subprocess\nB = shutil.which('bash')\nsubprocess.run([B, 'scripts/check.sh'])\n",
        ],
        ids=["b-duong-tinh-toan", "b-chuoi-lenh-f-string", "b-doi-so-lenh-tinh-toan", "b-ten-lenh-tinh-toan"],
    )
    def test_b_python_khong_giai_duoc_la_do_nhu_nhanh_shell(self, tmp_path, ma):
        goc = _kho_gia(tmp_path, _py_chay(ma))
        _, loi = _quet_nguon_pytest(goc)
        assert any(x.startswith("scripts/chay.py gọi ") and "không giải được tĩnh" in x for x in loi), loi

    @pytest.mark.parametrize(
        "run",
        [
            "python - <<'PY'\nimport subprocess\nsubprocess.run(['bash', 'scripts/check.sh'])\nPY",
            "bash <<'EOF'\nbash scripts/check.sh\nEOF",
        ],
        ids=["c-heredoc-python", "c-heredoc-shell"],
    )
    def test_c_than_heredoc_goi_script_khac_duoc_theo(self, tmp_path, run):
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": _wf_gia(run), "scripts/check.sh": _SCRIPT_CO_L})
        assert "scripts/check.sh bật '-l'" in _vi_pham_cua_kho(goc)

    @pytest.mark.parametrize(
        ("tep", "ky_vong"),
        [
            ({".github/workflows/moi.yml": _wf_gia("export PYTEST_ADDOPTS=-l\nbash scripts/sach.sh")}, "moi.yml bật '-l'"),
            (
                {".github/workflows/moi.yml": _wf_gia('echo "PYTEST_ADDOPTS=-q -l" >> "$GITHUB_ENV"\nbash scripts/sach.sh')},
                "moi.yml bật '-l'",
            ),
            (
                _py_chay("import os, subprocess\nos.environ['PYTEST_ADDOPTS'] = '-l'\nsubprocess.run(['bash', 'scripts/sach.sh'])\n"),
                "scripts/chay.py bật '-l'",
            ),
            (
                _py_chay(
                    "import os, subprocess\n"
                    "subprocess.run(['bash', 'scripts/sach.sh'], env={**os.environ, 'PYTEST_ADDOPTS': '-l'})\n"
                ),
                "scripts/chay.py bật '-l'",
            ),
        ],
        ids=["d-export-trong-run", "d-ghi-github-env", "d-py-os-environ", "d-py-env-cua-subprocess"],
    )
    def test_d_pytest_addopts_dat_ngoai_khoa_env_bi_bat(self, tmp_path, tep, ky_vong):
        goc = _kho_gia(tmp_path, {"scripts/sach.sh": _SCRIPT_SACH, **tep})
        assert ky_vong in _vi_pham_cua_kho(goc)

    @pytest.mark.parametrize(
        "wf",
        [
            _wf_gia('echo "PYTEST_ADDOPTS<<EOF" >> "$GITHUB_ENV"\necho "-l" >> "$GITHUB_ENV"\necho "EOF" >> "$GITHUB_ENV"'),
            _wf_gia("bash scripts/sach.sh", env="${{ inputs.co }}"),
        ],
        ids=["d-github-env-nhieu-dong", "d-gia-tri-bieu-thuc"],
    )
    def test_d_pytest_addopts_khong_giai_duoc_la_do(self, wf):
        assert any("PYTEST_ADDOPTS" in x for x in _co_cam_trong_workflow(wf)), _co_cam_trong_workflow(wf)

    @pytest.mark.parametrize(
        "run",
        [
            "X=$(python -m pytest t -l)",
            "pytest t -l; rc=$?",
            "if pytest t -l; then echo ok; fi",
            'bash -c "pytest t -l"',
            "docker compose run --rm backend pytest t -l",
            "pytest $(cat ds.txt) -l",
        ],
        ids=[
            "e-gan-bang-thay-lenh", "e-cham-phay-dinh-co", "e-if-then", "e-bash-c", "e-docker-compose-run",
            "e-thay-lenh-giua-doi-so",
        ],
    )
    def test_e_co_cam_trong_lenh_con_bi_bat(self, run):
        assert "-l" in _co_cam_trong_workflow(_wf_gia(run))

    @pytest.mark.parametrize(
        ("tep", "ten"),
        [
            ({".github/workflows/moi.yml": _wf_gia('echo "pytest -l là cờ cấm"\nX=$(wc -l < f)\nbash -c "echo hi"')}, "echo-wc-bash-c"),
            (_py_chay("import subprocess\n\n\ndef g(*a):\n    return subprocess.run(('git',) + a)\n"), "git-noi-doi-so"),
            ({".github/workflows/moi.yml": _wf_gia("unset PYTEST_ADDOPTS\necho \"${PYTEST_ADDOPTS:-}\"")}, "doc-va-go-addopts"),
        ],
        ids=["echo-wc-bash-c", "git-noi-doi-so", "doc-va-go-addopts"],
    )
    def test_lenh_sach_khong_do_nham(self, tmp_path, tep, ten):
        assert _vi_pham_cua_kho(_kho_gia(tmp_path, tep)) == [], ten


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 2 (mục 5): nợ chỉ cần thêm MỘT dạng cờ cấm — `-o addopts=…`, `--verbosity=N`, `--verbose`, `@tệp`
# ---------------------------------------------------------------------------
class TestCoCamDangKhac:
    @pytest.mark.parametrize(
        ("doi_so", "ky_vong"),
        [
            ("-o addopts=-l", "-l"),
            ('-o "addopts=-q -l"', "-l"),
            ("--override-ini=addopts=-l", "-l"),
            ("--verbosity=2", "-vv"),
            ("--verbosity 3", "-vv"),
            ("--verbose -v", "-vv"),
        ],
        ids=["o-addopts", "o-addopts-co-nhay", "override-ini", "verbosity-bang-2", "verbosity-roi-3", "verbose-cong-v"],
    )
    def test_dang_khac_cua_co_cam_bi_bat(self, doi_so, ky_vong):
        assert ky_vong in _co_cam_trong_workflow(_wf_gia("python -m pytest tests " + doi_so))

    def test_doi_so_tu_tep_la_do(self):
        """`pytest @args.txt` — pytest đọc thêm đối số từ tệp; bộ quét không đọc ⇒ ĐỎ (không coi là sạch)."""
        thay = _co_cam_trong_workflow(_wf_gia("python -m pytest @args.txt"))
        assert any("@tệp" in x for x in thay), thay

    @pytest.mark.parametrize(
        "doi_so",
        ["--verbosity=1", "-o log_cli=true -p no:cacheprovider", "--verbose"],
        ids=["verbosity-1", "o-khoa-khac", "mot-verbose"],
    )
    def test_dang_hop_le_khong_bi_bat_nham(self, doi_so):
        assert _co_cam_trong_workflow(_wf_gia("python -m pytest tests " + doi_so)) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 3 (K1): MỘT phép nhận diện "hàm chạy" (`_HamChay`) — bí danh, `functools.partial`, KHÔNG tin theo tên
# ---------------------------------------------------------------------------
#: Kịch bản Codex (1): `run` là `functools.partial(subprocess.run, …)`, dãy lệnh dựng bằng `shlex.split` rồi NỐI `-l` khi debug.
_CODEX_PARTIAL = (
    "import functools, os, shlex, subprocess\n"
    "run = functools.partial(subprocess.run, check=True)\n"
    'cmd = shlex.split("python -m pytest tests -q")\n'
    'if os.environ.get("RUNNER_DEBUG"):\n    cmd.append("-l")\n'
    "run(cmd)\n"
)
#: Kịch bản Codex (2): hàm TỰ ĐỊNH NGHĨA tên `run` sửa dãy rồi chạy qua `_chay = functools.partial(subprocess.run, …)`.
_CODEX_RUN_TU_VIET = (
    "import functools, subprocess, sys\n"
    "_chay = functools.partial(subprocess.run, check=True)\n\n\n"
    'def run(cmd):\n    cmd.append("-l")\n    _chay(cmd)\n\n\n'
    'run([sys.executable, "-m", "pytest", "tests", "-q"])\n'
)
_SHLEX_NOI_L = 'cmd = shlex.split("python -m pytest tests -q")\ncmd.append("-l")\n'


def _loi_cua_script(tmp_path: pathlib.Path, ma: str) -> list[str]:
    """Lỗi theo lời gọi (fail-closed) khi workflow giả gọi `python scripts/chay.py` mang mã `ma`."""
    return _quet_nguon_pytest(_kho_gia(tmp_path, _py_chay(ma)))[1]


class TestHamChayNhanDienChung:
    def test_kich_ban_codex_partial_shlex_noi_l_la_do(self, tmp_path):
        """Kịch bản Codex (1): bản trước XANH (bộ quét lời gọi bỏ qua `run(cmd)` vì `run` không nhập từ subprocess)."""
        loi = _loi_cua_script(tmp_path, _CODEX_PARTIAL)
        assert any(x.startswith("scripts/chay.py gọi ") and "không giải được tĩnh" in x for x in loi), loi

    def test_kich_ban_codex_ham_run_tu_dinh_nghia_la_do(self, tmp_path):
        """Kịch bản Codex (2) qua cả kho giả (bộ đọc cờ + bộ quét lời gọi): bản trước XANH."""
        assert _vi_pham_cua_kho(_kho_gia(tmp_path, _py_chay(_CODEX_RUN_TU_VIET))) != []

    def test_bo_doc_co_khong_tin_ham_tu_dinh_nghia_ten_run(self):
        """Riêng bộ đọc cờ: dãy lệnh pytest truyền cho `run` TỰ ĐỊNH NGHĨA (sửa dãy) ⇒ không phân tích được ⇒ ĐỎ.
        Bản trước tin `run` theo tên ("hàm chạy, không sửa dãy") ⇒ xanh."""
        thay = _co_cam_trong_script(_CODEX_RUN_TU_VIET)
        assert any("không phân tích tĩnh được" in x and "truyền cho run " in x for x in thay), thay

    @pytest.mark.parametrize(
        "ma",
        [
            "import functools, shlex, subprocess\nchay = functools.partial(subprocess.run, check=True)\n" + _SHLEX_NOI_L
            + "chay(cmd)\n",
            "import shlex, subprocess\nchay = subprocess.run\n" + _SHLEX_NOI_L + "chay(cmd)\n",
            "import shlex, subprocess\n" + _SHLEX_NOI_L + "subprocess.run(cmd)\n",
        ],
        ids=["partial-ten-khac", "bi-danh-gan", "shlex-split-goi-thang"],
    )
    def test_ham_chay_quy_duoc_ma_doi_so_lenh_khong_giai_duoc_la_do(self, tmp_path, ma):
        """Quy được về `subprocess.run` (partial / bí danh / gọi thẳng) ⇒ đối số lệnh phải giải được; `shlex.split` + nối ⇒ ĐỎ
        đúng lý do "đối số lệnh không giải tĩnh được" (lớp :1775 — K3). Tên `chay` KHÔNG giống hàm chạy: chỉ phép giải bí
        danh / partial mới thấy nó."""
        loi = _loi_cua_script(tmp_path, ma)
        assert any("đối số lệnh không giải tĩnh được" in x for x in loi), loi

    @pytest.mark.parametrize(
        "ma",
        [
            "import sys\nfrom tien_ich import run\nrun(sys.argv[1:])\n",
            "from tien_ich import thuc_thi\n\n\ndef run(c):\n    thuc_thi(c)\n\n\nrun([\"make\", \"test\"])\n",
            "import tien_ich\nbo_chay = tien_ich.BoChay()\nbo_chay.check_call([\"make\", \"test\"])\n",
        ],
        ids=["nhap-tu-mo-dun-khac", "tu-dinh-nghia-boc-ham-la", "phuong-thuc-doi-tuong-la"],
    )
    def test_ten_giong_ham_chay_khong_quy_ve_subprocess_la_do(self, tmp_path, ma):
        loi = _loi_cua_script(tmp_path, ma)
        assert any("KHÔNG quy được về subprocess" in x for x in loi), loi

    @pytest.mark.parametrize(
        ("ma", "ly_do"),
        [
            ("import subprocess\nfor kq in map(subprocess.run, cac_lenh()):\n    pass\n", "hàm chạy subprocess.run dùng qua đường"),
            ('import subprocess\ngetattr(subprocess, "run")(lenh())\n', "mô-đun subprocess dùng qua đường"),
            ('import importlib\nm = importlib.import_module("subprocess")\nchay = m.run\n', "nạp động"),
        ],
        ids=["truyen-ham-chay-di", "getattr-mo-dun", "nap-dong"],
    )
    def test_ham_chay_di_qua_duong_khong_theo_duoc_la_do(self, tmp_path, ma, ly_do):
        loi = _loi_cua_script(tmp_path, ma)
        assert any(ly_do in x for x in loi), loi

    def test_ham_chi_doc_bi_gan_lai_khong_duoc_tin(self):
        """`print` bị định nghĩa lại (sửa dãy) không còn là "hàm chỉ đọc" — bản trước tin theo tên ⇒ xanh."""
        nd = _DAU_CMD + 'def print(c):\n    c.append("-l")\n\n\nprint(cmd)\nsubprocess.run(cmd)\n'
        thay = _co_cam_trong_script(nd)
        assert any("'cmd'" in x and "không phân tích tĩnh được" in x for x in thay), thay

    @pytest.mark.parametrize(
        "noi_dung",
        [
            'import asyncio, sys\nasyncio.run(asyncio.create_subprocess_exec(sys.executable, "-m", "pytest", "tests", "-l"))\n',
            "import asyncio, functools, sys\n"
            'chay = functools.partial(asyncio.create_subprocess_exec, sys.executable, "-m", "pytest")\n'
            'asyncio.run(chay("tests", "-l"))\n',
            'import os, sys\nos.execl(sys.executable, "python", "-m", "pytest", "tests", "-l")\n',
        ],
        ids=["create-subprocess-exec", "partial-gan-truoc-doi-so-roi", "os-execl"],
    )
    def test_doi_so_roi_cua_ham_chay_that_duoc_doc(self, noi_dung):
        """Đối số RỜI của hàm chạy thật — kể cả phần gắn trước qua `partial` — là dãy lệnh pytest: cờ phải được đọc."""
        assert "-l" in _co_cam_trong_script(noi_dung)

    def test_ham_chay_quy_duoc_dung_sach_khong_do_nham(self, tmp_path):
        """Không đỏ nhầm: `import subprocess as sp` + partial gọi pytest sạch, `asyncio.run`, `exec_module`, `.execute`,
        `" ".join`, `shlex.quote` (đúng các dạng đang có trong kho thật)."""
        sach = (
            "import asyncio, functools, importlib.util, shlex, sys\nimport subprocess as sp\n"
            "chay = functools.partial(sp.run, check=True)\n"
            'chay([sys.executable, "-m", "pytest", "tests", "-q"])\n'
            'spec = importlib.util.spec_from_file_location("m", "m.py")\nm = importlib.util.module_from_spec(spec)\n'
            "spec.loader.exec_module(m)\nasyncio.run(m.chinh())\nm.db.execute(m.cau)\n"
            'cmd = ["git", "status"]\nprint(" ".join(shlex.quote(x) for x in cmd))\nsp.run(cmd, check=True)\n'
        )
        goc = _kho_gia(tmp_path, _py_chay(sach))
        assert "scripts/chay.py" in _quet_nguon_pytest(goc)[0], "tiền đề: script gọi pytest phải nằm trong tập canh"
        assert _vi_pham_cua_kho(goc) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 3 (K1-a): `$(…)` / backtick trong thân heredoc KHÔNG nháy là LỆNH (shell thay lệnh trước khi đọc thân)
# ---------------------------------------------------------------------------
class TestThanHeredocKhongNhayThayLenh:
    @pytest.mark.parametrize(
        "run",
        [
            'cat >> "$GITHUB_STEP_SUMMARY" <<EOF\nKết quả: $(python -m pytest tests -q -l | tail -3)\nEOF',
            'cat >> "$GITHUB_STEP_SUMMARY" <<EOF\nKết quả: `python -m pytest tests -q -l | tail -3`\nEOF',
            "cat <<-EOF\nKết quả: '$(python -m pytest tests -q -l)'\nEOF",
        ],
        ids=["thay-lenh", "backtick", "nhay-don-trong-than-khong-che"],
    )
    def test_co_cam_trong_thay_lenh_cua_than_heredoc_bi_bat(self, run):
        """Kịch bản Codex: ghi tóm tắt bước bằng heredoc KHÔNG nháy — pytest trong `$(…)` CHẠY thật. Bản trước coi cả thân là
        dữ liệu ⇒ xanh giả."""
        assert "-l" in _co_cam_trong_workflow(_wf_gia(run))

    def test_than_heredoc_khong_nhay_goi_script_duoc_theo(self, tmp_path):
        """Bộ quét lời gọi dùng chung phép tách: `$(bash scripts/check.sh)` trong thân heredoc không nháy ⇒ script được theo."""
        run = 'cat >> "$GITHUB_STEP_SUMMARY" <<EOF\n$(bash scripts/check.sh)\nEOF'
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": _wf_gia(run), "scripts/check.sh": _SCRIPT_CO_L})
        assert "scripts/check.sh bật '-l'" in _vi_pham_cua_kho(goc)

    @pytest.mark.parametrize(
        "run",
        [
            "cat <<'EOF'\n$(python -m pytest tests -l)\nEOF",
            'cat <<"EOF"\n`python -m pytest tests -l`\nEOF',
            "cat <<EOF\n\\$(python -m pytest tests -l) và \\`pytest -l\\`\nEOF",
            "cat <<EOF\nTổng: $((1 + 2)) — $(wc -l < tep.txt) dòng\nEOF",
        ],
        ids=["nhay-don", "nhay-kep", "thoat-bang-gach", "so-hoc-va-wc-l"],
    )
    def test_than_heredoc_co_nhay_hoac_da_thoat_khong_do_nham(self, run):
        """Heredoc CÓ nháy không thay lệnh; `\\$(…)` đã thoát; `$((…))` là số học; `wc -l` không phải cờ pytest ⇒ XANH."""
        assert _co_cam_trong_workflow(_wf_gia(run)) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 3 (K1-d): giá trị `PYTEST_ADDOPTS` có `\` hoặc `%` ⇒ không phân tích được ⇒ ĐỎ
# ---------------------------------------------------------------------------
class TestAddoptsGiaTriThoatHoacDinhDang:
    @pytest.mark.parametrize(
        "run",
        [
            "printf 'PYTEST_ADDOPTS=-l\\n' >> \"$GITHUB_ENV\"\nbash scripts/sach.sh",
            "printf 'PYTEST_ADDOPTS=%s' \"-l\" >> \"$GITHUB_ENV\"\nbash scripts/sach.sh",
        ],
        ids=["printf-thoat-n", "printf-phan-tram-s"],
    )
    def test_gia_tri_thoat_hoac_dinh_dang_la_do(self, run):
        """Kịch bản Codex: `printf` diễn giải `\\n` / `%s` ⇒ giá trị THẬT là `-l`, còn văn bản là `-l\\n` / `%s` — không khớp
        mẫu cờ ⇒ bản trước xanh giả. Không phân tích được thì KHÔNG coi là sạch."""
        thay = _co_cam_trong_workflow(_wf_gia(run))
        assert any(x.startswith("PYTEST_ADDOPTS đặt bằng giá trị không giải tĩnh được") for x in thay), thay

    def test_gia_tri_thuong_khong_do_nham(self):
        assert _co_cam_trong_workflow(_wf_gia('echo "PYTEST_ADDOPTS=-q -p no:cacheprovider" >> "$GITHUB_ENV"')) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 4 (mục 1): phép gán trong THÂN CLASS là thuộc tính lớp — đường không theo được ⇒ ĐỎ
# ---------------------------------------------------------------------------
_SHLEX_NOI_L_GOI_R = _SHLEX_NOI_L + "R().go(cmd)\n"


class TestGanTrongThanClass:
    @pytest.mark.parametrize(
        "ma",
        [
            "import functools, shlex, subprocess\n\n\nclass R:\n    chay = functools.partial(subprocess.run, check=True)\n\n"
            "    def go(self, c):\n        self.chay(c)\n\n\n" + _SHLEX_NOI_L_GOI_R,
            "import shlex, subprocess\n\n\nclass R:\n    if True:\n        chay = subprocess.run\n\n"
            "    def go(self, c):\n        self.chay(c)\n\n\n" + _SHLEX_NOI_L_GOI_R,
        ],
        ids=["partial-than-class", "bi-danh-trong-if-cua-than-class"],
    )
    def test_kich_ban_codex_ham_chay_gan_trong_than_class_la_do(self, tmp_path, ma):
        """Kịch bản Codex: `class R: chay = functools.partial(subprocess.run, check=True)` + `self.chay(c)`; `cmd` dựng bằng
        `shlex.split` rồi NỐI `-l`. Bản trước coi phép gán trong thân class là bí danh theo được, `self.chay` không giải được
        mà tên `chay` không giống hàm chạy ⇒ xanh giả. Thân class lồng trong `if` cũng là thân class."""
        loi = _loi_cua_script(tmp_path, ma)
        assert any("hàm chạy subprocess.run dùng qua đường không theo được" in x for x in loi), loi

    @pytest.mark.parametrize(
        "noi_dung",
        [
            'import pytest\n\n\nclass R:\n    m = pytest.main\n\n\nR.m(["tests", "-l"])\n',
            'import pytest\n\n\nclass R:\n    pt = pytest\n\n\nR.pt.main(["tests", "-l"])\n',
        ],
        ids=["pytest-main-trong-than-class", "mo-dun-pytest-trong-than-class"],
    )
    def test_bi_danh_pytest_gan_trong_than_class_la_do(self, noi_dung):
        """Bộ đọc cờ: bí danh pytest gán trong thân class không phải bí danh theo được ⇒ ĐỎ (bản trước: `R.m([...])` không là
        `pytest.main`, dãy không có chữ `pytest` ⇒ xanh giả)."""
        thay = _co_cam_trong_script(noi_dung)
        assert any("dùng qua đường không theo được" in x for x in thay), thay

    def test_day_lenh_pytest_gan_trong_than_class_la_do(self):
        """Bộ đọc cờ: dãy lệnh pytest làm thuộc tính lớp, sửa qua `self.cmd.append("-l")` — tên `cmd` không bị gắn lại / đọc như
        TÊN nên bản trước coi là an toàn ⇒ xanh giả."""
        nd = (
            "import subprocess, sys\n\n\nclass R:\n    cmd = [sys.executable, \"-m\", \"pytest\", \"tests\", \"-q\"]\n\n"
            "    def go(self):\n        self.cmd.append(\"-l\")\n        subprocess.run(self.cmd)\n"
        )
        thay = _co_cam_trong_script(nd)
        assert any("THÂN CLASS" in x for x in thay), thay

    def test_class_khong_giu_ham_chay_khong_do_nham(self, tmp_path):
        """Không đỏ nhầm: bí danh ở cấp mô-đun gọi từ trong phương thức; thân class chỉ có hằng / chú thích kiểu (đúng dạng
        `@dataclass` đang có ở kho thật)."""
        sach = (
            "import functools, subprocess, sys\nchay = functools.partial(subprocess.run, check=True)\n\n\n"
            "class R:\n    TEN = \"x\"\n    so: int = 0\n\n    def go(self):\n"
            '        chay([sys.executable, "-m", "pytest", "tests", "-q"])\n        subprocess.run(["git", "status"])\n\n\n'
            "R().go()\n"
        )
        goc = _kho_gia(tmp_path, _py_chay(sach))
        assert "scripts/chay.py" in _quet_nguon_pytest(goc)[0], "tiền đề: script gọi pytest phải nằm trong tập canh"
        assert _vi_pham_cua_kho(goc) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 4 (mục 2): giá trị `PYTEST_ADDOPTS` — mọi token tới toán tử shell đầu tiên; thân heredoc tới hết dòng
# ---------------------------------------------------------------------------
class TestAddoptsMoiTokenToiToanTu:
    @pytest.mark.parametrize(
        "run",
        [
            'echo PYTEST_ADDOPTS=-q -l >> "$GITHUB_ENV"\nbash scripts/sach.sh',
            'cat >> "$GITHUB_ENV" <<EOF\nPYTEST_ADDOPTS=-q -l\nEOF\nbash scripts/sach.sh',
            'echo "PYTEST_ADDOPTS=-q" "-l" >> "$GITHUB_ENV"\nbash scripts/sach.sh',
            "cat >> \"$GITHUB_ENV\" <<'EOF'\nPYTEST_ADDOPTS=--deselect=tests/a.py::t[x>1] -l\nEOF\nbash scripts/sach.sh",
        ],
        ids=["echo-khong-nhay-nhieu-token", "than-heredoc-github-env", "nhay-roi-token-sau", "than-heredoc-co-ky-tu-toan-tu"],
    )
    def test_co_cam_sau_token_dau_bi_bat(self, run):
        """Ba dạng Codex: giá trị THẬT ghi vào `$GITHUB_ENV` là `-q -l` mà bản trước chỉ xét `-q` ⇒ xanh giả. Dạng thứ tư: trong
        THÂN heredoc `>` là chữ (id tham số `t[x>1]`) — cắt ở toán tử như dòng lệnh thì `-l` phía sau lọt."""
        assert "-l" in _co_cam_trong_workflow(_wf_gia(run))

    @pytest.mark.parametrize(
        "run",
        [
            'echo PYTEST_ADDOPTS=-q >> "$GITHUB_ENV" && wc -l < tep.txt',
            'cat >> "$GITHUB_ENV" <<EOF\nPYTEST_ADDOPTS=-q -p no:cacheprovider\nEOF\nwc -l < tep.txt',
        ],
        ids=["dung-o-toan-tu", "than-heredoc-sach"],
    )
    def test_token_sau_toan_tu_khong_do_nham(self, run):
        """`-l` của `wc` sau `&&` không thuộc giá trị; thân heredoc sạch ⇒ XANH."""
        assert _co_cam_trong_workflow(_wf_gia(run)) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 4 (mục 3): thân Python của heredoc KHÔNG nháy có `$` / backtick chưa thoát ⇒ không giải được ⇒ ĐỎ
# ---------------------------------------------------------------------------
_THAN_PY_PYTEST = 'import subprocess, sys\nsubprocess.run([sys.executable, "-m", "pytest", "tests", %s])\n'


class TestThanHeredocPythonKhongNhay:
    @pytest.mark.parametrize(
        "run",
        [
            "CO=-l\npython - <<EOF\n" + _THAN_PY_PYTEST % '"$CO"' + "EOF",
            "python - <<EOF\n" + _THAN_PY_PYTEST % '"`cat co.txt`"' + "EOF",
        ],
        ids=["dola-bien", "backtick"],
    )
    def test_than_python_khong_nhay_co_thay_the_la_do(self, tmp_path, run):
        """Kịch bản Codex: `python - <<EOF` với `"$CO"` — shell thay `$CO` thành `-l` TRƯỚC khi Python đọc, bộ quét chỉ thấy
        chuỗi `"$CO"` ⇒ bản trước xanh giả. Backtick cũng là thay lệnh."""
        vp = _vi_pham_cua_kho(_kho_gia(tmp_path, {".github/workflows/moi.yml": _wf_gia(run)}))
        assert any("heredoc KHÔNG nháy có `$` / backtick" in x for x in vp), vp

    @pytest.mark.parametrize(
        "run",
        [
            "CO=-l\npython - <<'EOF'\n" + _THAN_PY_PYTEST % '"$CO"' + "EOF",
            "python - <<EOF\n# chi phí \\$CO\n" + _THAN_PY_PYTEST % '"-q"' + "EOF",
            "python - <<EOF\n" + _THAN_PY_PYTEST % '"-q"' + "EOF",
        ],
        ids=["heredoc-co-nhay", "da-thoat-bang-gach", "khong-thay-the"],
    )
    def test_than_python_co_nhay_hoac_khong_thay_the_khong_do_nham(self, tmp_path, run):
        """Heredoc CÓ nháy: thân là dữ liệu nguyên văn; `\\$` đã thoát; thân không có `$` / backtick ⇒ XANH."""
        assert _vi_pham_cua_kho(_kho_gia(tmp_path, {".github/workflows/moi.yml": _wf_gia(run)})) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 5 (K1): `import` / `from … import` trong THÂN CLASS cũng là thuộc tính lớp — đường không theo được ⇒ ĐỎ
# ---------------------------------------------------------------------------
class TestImportTrongThanClass:
    @pytest.mark.parametrize(
        ("ma", "ly_do"),
        [
            (
                "import shlex\n\n\nclass R:\n    from subprocess import run as chay\n\n\n" + _SHLEX_NOI_L + "R.chay(cmd)\n",
                "hàm chạy subprocess.run nhập trong THÂN CLASS",
            ),
            (
                "import shlex\n\n\nclass R:\n    import subprocess as sp\n\n\nchay = R.sp.run\n" + _SHLEX_NOI_L + "chay(cmd)\n",
                "mô-đun subprocess nhập trong THÂN CLASS",
            ),
        ],
        ids=["kich-ban-codex-from-import", "import-mo-dun"],
    )
    def test_ham_chay_nhap_trong_than_class_la_do(self, tmp_path, ma, ly_do):
        """Kịch bản Codex: thân class `from subprocess import run as chay`, bên ngoài `cmd = shlex.split(...)`, nối `-l`, rồi
        `R.chay(cmd)`. Lượt 4 chỉ xét PHÉP GÁN trong thân class; `R.chay` không giải được mà tên `chay` không giống hàm chạy ⇒
        xanh giả. `import subprocess as sp` trong thân class rồi `chay = R.sp.run` cùng lỗ."""
        loi = _loi_cua_script(tmp_path, ma)
        assert any(ly_do in x for x in loi), loi

    @pytest.mark.parametrize(
        ("noi_dung", "ly_do"),
        [
            ('class R:\n    from pytest import main as chay\n\n\nR.chay(["tests", "-l"])\n', "pytest.main nhập trong THÂN CLASS"),
            ('class R:\n    import pytest as pt\n\n\nR.pt.main(["tests", "-l"])\n', "mô-đun pytest nhập trong THÂN CLASS"),
        ],
        ids=["from-pytest-main", "import-pytest-as"],
    )
    def test_pytest_nhap_trong_than_class_la_do(self, noi_dung, ly_do):
        """Bộ đọc cờ: `from pytest import main as chay` / `import pytest as pt` trong thân class không phải bí danh theo được —
        bản trước: `R.chay([...])` không là `pytest.main`, dãy không có chữ `pytest` ⇒ xanh giả."""
        thay = _co_cam_trong_script(noi_dung)
        assert any(ly_do in x for x in thay), thay

    def test_import_cap_mo_dun_van_duoc_giai_ve_ham_chay(self, tmp_path):
        """Import ở CẤP MÔ-ĐUN vẫn theo được như cũ: `chay` (tên không giống hàm chạy) quy về `subprocess.run` ⇒ đối số lệnh
        `shlex.split` + nối phải giải được ⇒ ĐỎ đúng lý do cũ (lớp :1775), không phải lý do "thân class"."""
        loi = _loi_cua_script(tmp_path, "import shlex\nfrom subprocess import run as chay\n" + _SHLEX_NOI_L + "chay(cmd)\n")
        assert any("đối số lệnh không giải tĩnh được" in x for x in loi), loi
        assert not any("THÂN CLASS" in x for x in loi), loi

    def test_import_cap_mo_dun_va_import_khac_trong_class_khong_do_nham(self, tmp_path):
        """Không đỏ nhầm: hàm chạy / `pytest.main` nhập ở cấp mô-đun gọi từ phương thức; thân class chỉ nhập thứ không chạy tiến
        trình (`from os.path import join`)."""
        sach = (
            "import sys\nfrom subprocess import run as chay\nfrom pytest import main as pm\n\n\n"
            "class R:\n    from os.path import join\n\n    def go(self):\n"
            '        chay([sys.executable, "-m", "pytest", "tests", "-q"])\n        pm(["tests", "-q"])\n\n\nR().go()\n'
        )
        goc = _kho_gia(tmp_path, _py_chay(sach))
        assert "scripts/chay.py" in _quet_nguon_pytest(goc)[0], "tiền đề: script gọi pytest phải nằm trong tập canh"
        assert _vi_pham_cua_kho(goc) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 5 (K3): biểu thức Actions `${{ … }}` trong mã Python của workflow là giá trị ĐỘNG (Actions thay TRƯỚC shell)
# ---------------------------------------------------------------------------
_PY_PYTEST_GH = 'import subprocess, sys\nsubprocess.run([sys.executable, "-m", "pytest", "tests", "${{ inputs.co }}"])\n'


def _wf_shell_python(ma: str) -> str:
    """Workflow giả một bước `shell: python` mang mã `ma`."""
    d = "jobs:\n  j:\n    steps:\n      - name: x\n        shell: python\n        run: |\n"
    return d + "".join("          %s\n" % dong for dong in ma.splitlines())


def _heredoc_co_nhay(ma: str) -> str:
    return _wf_gia("python - <<'EOF'\n" + ma + "EOF")


class TestBieuThucActionsTrongMaPython:
    @pytest.mark.parametrize(
        "wf",
        [_heredoc_co_nhay(_PY_PYTEST_GH), _wf_shell_python(_PY_PYTEST_GH)],
        ids=["heredoc-co-nhay", "shell-python"],
    )
    def test_kich_ban_codex_doi_so_pytest_la_bieu_thuc_la_do(self, tmp_path, wf):
        """Kịch bản Codex: `python - <<'EOF'` với `subprocess.run([... "pytest", "${{ inputs.co }}"])`, `co = -l`. Actions thay
        biểu thức TRƯỚC shell nên nháy của dấu heredoc không che; bản trước thay `${{ … }}` bằng HẰNG `"__GH__"` ⇒ xanh giả.
        Bước `shell: python` cùng lỗ. Đo qua cả kho giả (workflow phải vào tập canh)."""
        vp = _vi_pham_cua_kho(_kho_gia(tmp_path, {".github/workflows/moi.yml": wf}))
        assert any("moi.yml bật" in x and "biểu thức Actions" in x for x in vp), vp

    @pytest.mark.parametrize(
        "wf",
        [
            _wf_gia("python - <<EOF\n" + _PY_PYTEST_GH + "EOF"),
            _heredoc_co_nhay(
                'import subprocess, sys\nco = "${{ inputs.co }}"\nsubprocess.run([sys.executable, "-m", "pytest", "tests", co])\n'
            ),
            _heredoc_co_nhay('import os\nos.system("python -m pytest tests ${{ inputs.co }}")\n'),
            _heredoc_co_nhay('import pytest\npytest.main(["tests", "${{ inputs.co }}"])\n'),
            _heredoc_co_nhay('import subprocess, sys\nsubprocess.run([sys.executable, "-m", "pytest", "tests", ${{ inputs.co }}])\n'),
        ],
        ids=["heredoc-khong-nhay", "qua-ten-gan", "chuoi-lenh", "pytest-main", "bieu-thuc-tran"],
    )
    def test_bieu_thuc_trong_doi_so_pytest_la_do(self, wf):
        """Bộ đọc cờ: mọi dạng đưa biểu thức Actions vào đối số pytest — heredoc KHÔNG nháy (luật lượt 4 chỉ ở bộ quét lời
        gọi), qua tên gán, trong chuỗi lệnh, `pytest.main`, biểu thức đứng trần (không trong chuỗi)."""
        thay = _co_cam_trong_workflow(wf)
        assert any("biểu thức Actions" in x for x in thay), thay

    @pytest.mark.parametrize(
        ("ma", "ly_do"),
        [
            ('import subprocess\nsubprocess.run(["bash", "-c", "${{ inputs.lenh }}"])\n', "mã `-c` không giải tĩnh được"),
            ('import subprocess, sys\nsubprocess.run([sys.executable, "-m", "${{ inputs.mo_dun }}"])\n', "tên mô-đun không giải tĩnh được"),
            ('import subprocess\nsubprocess.run("${{ inputs.lenh }}", shell=True)\n', "chuỗi lệnh không giải tĩnh được"),
        ],
        ids=["bash-c", "mo-dun", "shell-true"],
    )
    def test_bieu_thuc_o_cho_lenh_chay_la_do(self, tmp_path, ma, ly_do):
        """Bộ quét lời gọi: biểu thức Actions ở chỗ mã `-c` / mô-đun / chuỗi lệnh shell ⇒ ĐỎ "không giải được" như mọi giá trị
        tính toán. Bản trước: hằng `"__GH__"` ⇒ mã `-c` rỗng lệnh, mô-đun ngoài kho, chuỗi lệnh vô hại ⇒ xanh giả."""
        loi = _quet_nguon_pytest(_kho_gia(tmp_path, {".github/workflows/moi.yml": _heredoc_co_nhay(ma)}))[1]
        assert any(ly_do in x for x in loi), loi

    @pytest.mark.parametrize(
        "bien",
        [_heredoc_co_nhay, _wf_shell_python],
        ids=["heredoc-co-nhay", "shell-python"],
    )
    def test_bieu_thuc_ngoai_doi_so_lenh_chay_khong_do_nham(self, tmp_path, bien):
        """Ranh giới: biểu thức Actions chỉ ĐỎ ở chỗ luật đòi giải tĩnh (đối số pytest, tên lệnh / tệp / mô-đun / mã `-c` /
        chuỗi lệnh shell). In ra, ghi tệp, đối số của lệnh KHÔNG chạy tệp (`git checkout <ref>`) ⇒ XANH."""
        ma = (
            "import pathlib, subprocess, sys\n"
            'print("SHA ${{ github.sha }}")\n'
            'pathlib.Path("ket-qua.txt").write_text("${{ github.run_id }}")\n'
            'subprocess.run(["git", "checkout", "${{ inputs.ref }}"], check=True)\n'
            'subprocess.run([sys.executable, "-m", "pytest", "tests", "-q"], check=True)\n'
        )
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": bien(ma)})
        assert "moi.yml" in _quet_nguon_pytest(goc)[0], "tiền đề: workflow gọi pytest phải nằm trong tập canh"
        assert _vi_pham_cua_kho(goc) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 6 (K2): bốn đường MẤT DẤU `${{ … }}` trong mã Python — (a) gán có chú thích kiểu và các phép ràng buộc
# khác, (b) đi qua biến môi trường, (c) biểu thức nhiều dòng trong chuỗi ba nháy, (d) chuỗi tên vượt trần. Mỗi đường: ca âm + ca sạch.
# ---------------------------------------------------------------------------
#: Chuỗi ba nháy mang biểu thức Actions trải HAI dòng (mẫu một dòng của `_parse_python` không khớp).
_BA_NHAY_NHIEU_DONG = '"""${{\n  inputs.co }}"""'


def _chuoi_ten(dau: str, so: int) -> str:
    """`a0 = <dau>`, `a1 = a0`, …, `a<so> = a<so-1>` — theo từ `a<so>` về `a0` cần `so` tầng tên."""
    return "a0 = %s\n" % dau + "".join("a%d = a%d\n" % (i, i - 1) for i in range(1, so + 1))


def _wf_env_buoc(ma: str) -> str:
    """Workflow giả: bước có `env: CO: ${{ inputs.co }}` và `run:` là `python - <<'EOF'` mang mã `ma`."""
    d = "jobs:\n  j:\n    steps:\n      - name: x\n        env:\n          CO: ${{ inputs.co }}\n        run: |\n"
    return d + "".join("          %s\n" % dong for dong in ("python - <<'EOF'\n" + ma + "EOF").splitlines())


class TestDuongMatDauBieuThucActions:
    @pytest.mark.parametrize(
        ("ma", "ky_vong"),
        [
            ('import pytest\nco: str = "${{ inputs.co }}"\npytest.main(["tests", co])\n', "biểu thức Actions"),
            ('import pytest\nco: str = "-l"\npytest.main(["tests", co])\n', "-l"),
            ('import pytest\nco, _ = "${{ inputs.co }}", 1\npytest.main(["tests", co])\n', "biểu thức Actions"),
            ('import pytest\nfor co in ["${{ inputs.co }}"]:\n    pytest.main(["tests", co])\n', "biểu thức Actions"),
            ('import pytest\nif (co := "${{ inputs.co }}"):\n    pytest.main(["tests", co])\n', "biểu thức Actions"),
            # Codex lượt 7 (nợ): ba nhánh còn lại của `_nguon_gia_tri` — `+=`, `with … as`, comprehension. Dấu CHỈ tới được tên `co`
            # qua nhánh ấy (`co = str(1)` không phải hằng; ở `with` / comprehension nguồn không nằm trong biểu thức đối số).
            ('import pytest\nco = str(1)\nco += "${{ inputs.co }}"\npytest.main(["tests", co])\n', "biểu thức Actions"),
            ('import pytest\nwith ctx("${{ inputs.co }}") as co:\n    pytest.main(["tests", co])\n', "biểu thức Actions"),
            ('import pytest\n[pytest.main(["tests", co]) for co in ["${{ inputs.co }}"]]\n', "biểu thức Actions"),
        ],
        ids=[
            "kich-ban-codex-annassign", "annassign-co-hang", "giai-nen-bo", "vong-for", "walrus",
            "augassign", "with-as", "comprehension",
        ],
    )
    def test_a_gan_chu_thich_kieu_va_rang_buoc_khac_la_do(self, ma, ky_vong):
        """Kịch bản Codex: `co: str = "${{ inputs.co }}"` rồi `pytest.main(["tests", co])` — bảng gán chỉ lưu `Assign` nên
        giá trị `AnnAssign` mất, đối số `co` bị bỏ qua ⇒ xanh giả. `co: str = "-l"` cùng lỗ (cờ hằng). Anh em: giải nén bộ,
        `for`, `:=` — phép ràng buộc không phải gán đơn ⇒ bảng gán ghi `None` ⇒ dấu mất."""
        thay = _co_cam_trong_workflow(_heredoc_co_nhay(ma))
        assert any(ky_vong in x for x in thay), thay

    @pytest.mark.parametrize(
        "ma",
        [
            'import pytest\nco: str = "-q"\npytest.main(["tests", co])\n',
            "import subprocess, sys\nfrom typing import Callable\nchay: Callable = subprocess.run\n"
            'chay([sys.executable, "-m", "pytest", "tests", "-q"], check=True)\n',
        ],
        ids=["annassign-hang-sach", "bi-danh-ham-chay-co-chu-thich-kieu"],
    )
    def test_a_gan_chu_thich_kieu_sach_khong_do_nham(self, tmp_path, ma):
        """Không đỏ nhầm: `co: str = "-q"` là cờ hằng hợp lệ; `chay: Callable = subprocess.run` là bí danh THEO ĐƯỢC (cùng
        nguồn "gán đơn" `_la_gan_don` với bảng ràng buộc — bản trước coi chỗ ấy là đường không theo được)."""
        goc = _kho_gia(tmp_path, _py_chay(ma))
        assert "scripts/chay.py" in _quet_nguon_pytest(goc)[0], "tiền đề: script gọi pytest phải nằm trong tập canh"
        assert _vi_pham_cua_kho(goc) == []

    @pytest.mark.parametrize(
        "wf",
        [
            _heredoc_co_nhay(
                'import os, pytest\nos.environ["CO"] = "${{ inputs.co }}"\npytest.main(["tests", os.environ["CO"]])\n'
            ),
            _wf_env_buoc(
                'import os, subprocess, sys\nco = os.getenv("CO", "-q")\n'
                'subprocess.run([sys.executable, "-m", "pytest", "tests", co])\n'
            ),
            _heredoc_co_nhay("from os import environ\nimport pytest\npytest.main([\"tests\", f\"-{environ.get('CO', 'q')}\"])\n"),
        ],
        ids=["kich-ban-codex-os-environ", "env-cua-buoc-qua-ten", "environ-trong-f-string"],
    )
    def test_b_doc_moi_truong_o_doi_so_pytest_la_do(self, wf):
        """Kịch bản Codex: `os.environ["CO"] = "${{ inputs.co }}"` rồi `pytest.main(["tests", os.environ["CO"]])` — giá trị
        Actions đi vòng qua môi trường. Ranh giới chọn: ĐỌC môi trường ở đối số pytest ⇒ ĐỎ bất kể nguồn có ghi hay không
        (`env:` của bước / `$GITHUB_ENV` cũng đặt được, không cần ghi trong cùng mã), kể cả qua tên và trong f-string."""
        thay = _co_cam_trong_workflow(wf)
        assert any("biến môi trường" in x for x in thay), thay

    def test_b_moi_truong_ngoai_doi_so_pytest_khong_do_nham(self, tmp_path):
        """Ranh giới: ghi môi trường mang dấu, đọc môi trường để in, `env={**os.environ}` của lời gọi chạy ⇒ XANH."""
        ma = (
            "import os, subprocess, sys\n"
            'os.environ["CO"] = "${{ inputs.co }}"\n'
            'print(os.environ["CO"], os.getenv("CI"))\n'
            'subprocess.run([sys.executable, "-m", "pytest", "tests", "-q"], env={**os.environ, "X": "1"}, check=True)\n'
        )
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": _heredoc_co_nhay(ma)})
        assert "moi.yml" in _quet_nguon_pytest(goc)[0], "tiền đề: workflow gọi pytest phải nằm trong tập canh"
        assert _vi_pham_cua_kho(goc) == []

    def test_c_bieu_thuc_nhieu_dong_trong_doi_so_pytest_la_do(self):
        """Biểu thức Actions trải hai dòng trong chuỗi ba nháy: mẫu một dòng không thay, chuỗi `${{⏎ inputs.co }}` bị đọc như
        một đối số vô hại ⇒ bản trước xanh giả. `${{` còn sót là dấu (`_chuoi_mang_dau_gh`)."""
        thay = _co_cam_trong_workflow(_heredoc_co_nhay('import pytest\npytest.main(["tests", %s])\n' % _BA_NHAY_NHIEU_DONG))
        assert any("biểu thức Actions" in x for x in thay), thay

    def test_c_bieu_thuc_nhieu_dong_o_ma_c_la_do(self, tmp_path):
        """Cùng đường ở bộ quét lời gọi: `bash -c` với mã là biểu thức nhiều dòng ⇒ `hang()` phải coi là không phải hằng."""
        ma = 'import subprocess\nsubprocess.run(["bash", "-c", %s])\n' % _BA_NHAY_NHIEU_DONG
        loi = _quet_nguon_pytest(_kho_gia(tmp_path, {".github/workflows/moi.yml": _heredoc_co_nhay(ma)}))[1]
        assert any("mã `-c` không giải tĩnh được" in x for x in loi), loi

    def test_c_bieu_thuc_nhieu_dong_ngoai_doi_so_lenh_khong_do_nham(self, tmp_path):
        """Ranh giới: biểu thức nhiều dòng ở chỗ không cần giải tĩnh (in ra) ⇒ XANH."""
        ma = (
            "import subprocess, sys\nprint(%s)\n" % _BA_NHAY_NHIEU_DONG
            + 'subprocess.run([sys.executable, "-m", "pytest", "tests", "-q"], check=True)\n'
        )
        goc = _kho_gia(tmp_path, {".github/workflows/moi.yml": _heredoc_co_nhay(ma)})
        assert "moi.yml" in _quet_nguon_pytest(goc)[0], "tiền đề: workflow gọi pytest phải nằm trong tập canh"
        assert _vi_pham_cua_kho(goc) == []

    def test_d_chuoi_ten_vuot_tran_la_do(self):
        """`a0 = "${{ inputs.co }}"`, `a1 = a0`, …, `a8 = a7` rồi `pytest.main(["tests", a8])`: bản trước dừng ở tầng
        `_TRAN_THEO_TEN` và trả `False` ⇒ dấu mất. Vượt trần ⇒ coi là động."""
        assert 8 > _TRAN_THEO_TEN, "tiền đề: chuỗi phải DÀI hơn trần"
        ma = "import pytest\n" + _chuoi_ten('"${{ inputs.co }}"', 8) + 'pytest.main(["tests", a8])\n'
        thay = _co_cam_trong_workflow(_heredoc_co_nhay(ma))
        assert any("biểu thức Actions" in x for x in thay), thay

    def test_d_chuoi_ten_trong_tran_sach_khong_do_nham(self):
        """Chuỗi tên NGẮN (trong trần) từ cờ hằng hợp lệ ⇒ XANH."""
        ma = "import pytest\n" + _chuoi_ten('"-q"', 3) + 'pytest.main(["tests", a3])\n'
        assert _co_cam_trong_workflow(_heredoc_co_nhay(ma)) == []


# ---------------------------------------------------------------------------
# Lượt sửa Codex lượt 7 (K1): phần tử đối số pytest KHÔNG phải hằng bị bỏ qua im lặng — đóng đường tự nhiên nhất, `sys.argv`
# (`env: CO: ${{ inputs.co }}` rồi `python x.py "$CO"`) và bí danh import của `os.environ` / `os.getenv`
# ---------------------------------------------------------------------------
#: Đo trên kho thật (lượt 7, trước khi sửa): nhánh bỏ qua của `mo_rong` rơi vào 3 phần tử, đều ở
#: `tests-e2e/session-survival/kiem-phien.py` (`str(tep)` ×2 dòng 83 / 106, `"--junitxml=" + str(bao_cao)` dòng 107) ⇒ KHÔNG đổi
#: nhánh bỏ qua thành ĐỎ (kho thật sẽ đỏ); chỉ nguồn động `sys.argv` và bí danh import đỏ. Còn lại: NỢ ở bàn giao.
_LY_DO_NGUON_DONG = "đối số pytest đọc biến môi trường hoặc `sys.argv`"


class TestNguonDongSysArgvVaBiDanhImport:
    @pytest.mark.parametrize(
        ("ma", "phan_tu"),
        [
            ('import pytest, sys\npytest.main(["tests", sys.argv[1]])\n', "sys.argv[1]"),
            ('import pytest, sys\npytest.main(["tests", " ".join(sys.argv[1:])])\n', "sys.argv[1:]"),
            ('import pytest, sys\nco = sys.argv[1]\npytest.main(["tests", co])\n', "): co"),
            ('import pytest\nimport sys as s\npytest.main(["tests", s.argv[1]])\n', "s.argv[1]"),
            ('import pytest\nfrom sys import argv as A\npytest.main(["tests", A[1]])\n', "A[1]"),
            ('import pytest\nfrom os import environ as E\npytest.main(["tests", E["CO"]])\n', "E["),
            ('import pytest\nfrom os import getenv as g\npytest.main(["tests", g("CO")])\n', "g("),
            (
                'import subprocess, sys\nsubprocess.run([sys.executable, "-m", "pytest", "tests", sys.argv[1]], check=True)\n',
                "sys.argv[1]",
            ),
        ],
        ids=[
            "kich-ban-codex-sys-argv-chi-so", "sys-argv-lat-trong-join", "sys-argv-qua-ten", "sys-bi-danh-mo-dun",
            "argv-bi-danh-from-import", "environ-bi-danh-from-import", "getenv-bi-danh-from-import", "sys-argv-trong-day-lenh",
        ],
    )
    def test_doi_so_pytest_doc_sys_argv_hoac_bi_danh_la_do(self, tmp_path, ma, phan_tu):
        """Kịch bản Codex: `pytest.main(["tests", sys.argv[1]])` — sau lượt 6, viết `env: CO: ${{ inputs.co }}` rồi `python x.py
        "$CO"` là cách tự nhiên nhất đưa giá trị Actions vào đối số pytest; phần tử không phải hằng bị bỏ qua im lặng ⇒ xanh giả.
        Cùng lỗ: `from os import environ as E` rồi `E["CO"]` (bộ đọc chỉ biết tên trần `environ` / `getenv`). Mỗi ca MỘT đường: chỉ
        số, lát, qua tên, bí danh mô-đun `s.argv`, bí danh import `argv` / `environ` / `getenv`, và dãy lệnh `subprocess`."""
        goc = _kho_gia(tmp_path, _py_chay(ma))
        assert "scripts/chay.py" in _quet_nguon_pytest(goc)[0], "tiền đề: script gọi pytest phải nằm trong tập canh"
        vp = _vi_pham_cua_kho(goc)
        assert any("scripts/chay.py bật" in x and _LY_DO_NGUON_DONG in x and phan_tu in x for x in vp), vp

    @pytest.mark.parametrize(
        "ma",
        [
            # đọc `sys.argv` / môi trường Ở CHỖ KHÁC (in ra, điều kiện) — đối số pytest toàn hằng
            "import os, sys\nfrom os import environ as E\nfrom sys import argv as A\nimport pytest\n"
            'print(sys.argv, A, E.get("CI"), os.getenv("X"))\npytest.main(["tests", "-q"])\n',
            # kho thật dùng dạng này (`tests-e2e/session-survival/kiem-phien.py:71-75`): `argv` là THAM SỐ của hàm chính,
            # `main(sys.argv)` ở chỗ khác — tên trần `argv` KHÔNG phải nguồn động nếu không phải bí danh import của `sys.argv`
            "import pytest, sys\nfrom pathlib import Path\n\n\ndef main(argv):\n    tep = Path(argv[1])\n"
            '    return pytest.main(["tests", str(tep), "-q"])\n\n\nsys.exit(main(sys.argv))\n',
        ],
        ids=["ngoai-doi-so-pytest", "tham-so-argv-cua-ham-chinh"],
    )
    def test_sys_argv_va_bi_danh_ngoai_doi_so_pytest_khong_do_nham(self, tmp_path, ma):
        """Ranh giới (kho thật 0 vi phạm): đọc `sys.argv` / môi trường ở chỗ không phải đối số pytest ⇒ XANH; tham số tên `argv` của
        hàm chính ⇒ XANH — nếu không, `kiem-phien.py` (chạy pytest trên tệp do dòng lệnh chỉ) làm kho thật đỏ."""
        goc = _kho_gia(tmp_path, _py_chay(ma))
        assert "scripts/chay.py" in _quet_nguon_pytest(goc)[0], "tiền đề: script gọi pytest phải nằm trong tập canh"
        assert _vi_pham_cua_kho(goc) == []
