# -*- coding: utf-8 -*-
"""Cổng độ-nhìn-thấy của test: nối dây hiệu lực, lược đồ ledger, và canh chéo.

Ba nhóm khẳng định, ba mục đích khác nhau:

1. **Nối dây HIỆU LỰC** — không chỉ "step có tồn tại". Một step mang đúng tên
   vẫn có thể không bao giờ chạy: ``if: false``, hoặc ``if:
   matrix.visibility_guard`` trong khi KHÔNG leg nào đặt cờ ấy. Đây đúng bài
   học "có tên trong workflow ≠ thật sự chạy" — cùng gốc với vụ scalar gấp nuốt
   tám nodeid mà required check vẫn xanh.

2. **Lược đồ ledger** — fail-closed, kiểm giá trị dùng được chứ không kiểm sự
   tồn tại của khoá.

3. **Canh chéo** với ``TestCongCIThayDuocThuNoCanh`` ở
   ``tests/services/test_finance_killswitch.py``.

⚠️ VỀ CANH CHÉO — ĐỌC TRƯỚC KHI "DỌN TRÙNG LẶP"

Tệp này khẳng định ``test_finance_killswitch.py`` còn whole-file ở Tier 2b, và
tệp kia khẳng định ngược lại rằng tệp này còn whole-file ở Tier 5. Cả hai cùng
khẳng định step visibility còn được nối dây.

Sự trùng lặp ấy là **CỐ Ý**. Một tệp test không thể tự canh selector của chính
nó: gỡ selector ⇒ tệp không chạy ⇒ không còn ai báo đỏ. Chỉ một neo ĐỘC LẬP,
nằm ở shard KHÁC, mới bắt được. Gộp hai phép kiểm này lại "cho đỡ trùng" sẽ phá
đúng tính chất khiến chúng có giá trị.

Ranh giới với luật một-nguồn-chuẩn: phép kiểm ``#`` trong scalar gấp có **đúng
một** nguồn là ``TestCongCIThayDuocThuNoCanh`` và KHÔNG được cài lại ở đây. Chỉ
"neo còn sống" mới cố tình có hai bản.

Không cơ chế nội bộ nào chặn được một thay đổi cố ý gỡ CẢ HAI neo — mức đó
thuộc về review/ruleset bên ngoài. Canh chéo chỉ bắt lỗi thao tác thông thường,
và đó đã là phần lớn các ca thật.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import unicodedata

import pytest

yaml = pytest.importorskip("yaml")


def _goc_repo() -> pathlib.Path | None:
    for cha in pathlib.Path(__file__).resolve().parents:
        if (cha / ".github" / "workflows").is_dir():
            return cha
    return None


GOC = _goc_repo()

if GOC is None:  # pragma: no cover - chỉ xảy ra ngoài cây nguồn
    pytest.skip("không tìm thấy gốc repo", allow_module_level=True)

#: Gốc của cây backend. Selector trong `backend-test.yml` viết tương đối so
#: với thư mục này (`tests/...`), vì bước chạy CI `cd Backend_FastAPI` trước
#: khi gọi pytest. Ai phân giải selector thành đường dẫn thật PHẢI đi qua đây,
#: đừng nối vào `GOC` — nối vào `GOC` thì `is_file()` trả False cho MỌI tệp và
#: phép kiểm "tệp có thật" biến thành phép kiểm luôn đỏ (hoặc, nếu viết ngược,
#: luôn xanh).
GOC_BE = GOC / "Backend_FastAPI"

DUONG_WF = GOC / ".github" / "workflows" / "backend-test.yml"
DUONG_LEDGER = GOC / "Backend_FastAPI" / "tests" / "VISIBILITY_LEDGER.yml"
DUONG_SCRIPT = GOC / ".github" / "scripts" / "pytest_visibility_guard.py"

TEP_NAY = "tests/unit/test_ci_test_visibility.py"
TEP_NEO_CHEO = "tests/services/test_finance_killswitch.py"
#: Hai tệp cùng gác MỘT nguồn chuẩn (`app/services/payment_intent_service.py`:
#: `build_safe_return_url`). Neo bên dưới đòi chúng ở CÙNG một leg mà KHÔNG
#: ghim nhãn "Tier 2b" — nhãn đổi tên thì neo phải sống, tách lát thì neo phải đỏ.
TEP_RETURN_URL = "tests/unit/test_payment_return_url_guard.py"
TEP_PAYMENT_INTENT = "tests/services/test_payment_intent_service.py"
#: `test_conftest_db_url_guard.py` gác `tests/conftest.py` — tệp toàn cục của
#: CẢ bộ test. Nó KHÔNG thể tự canh selector của chính nó: gỡ selector thì nó
#: ngừng chạy, nên nó không bao giờ tự báo đỏ được. Neo vì thế đặt ở tệp NÀY.
TEP_CONFTEST_GUARD = "tests/unit/test_conftest_db_url_guard.py"
DUONG_SCRIPT_TRONG_WF = ".github/scripts/pytest_visibility_guard.py"
IF_HOP_LE = {"matrix.visibility_guard", "matrix.visibility_guard == true"}


def _nap_guard():
    """Nạp script guard theo đường dẫn — nó nằm ngoài package của backend."""
    spec = importlib.util.spec_from_file_location("_guard_do_nhin_thay", DUONG_SCRIPT)
    assert spec and spec.loader, "không nạp được %s" % DUONG_SCRIPT
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def guard():
    return _nap_guard()


@pytest.fixture(scope="module")
def wf() -> dict:
    return yaml.safe_load(DUONG_WF.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def cac_leg(wf) -> list[dict]:
    return wf["jobs"]["pytest-shard"]["strategy"]["matrix"]["include"]


def _selector_whole_file(cac_leg) -> set[str]:
    ra = set()
    for leg in cac_leg:
        for sel in str(leg.get("tests", "")).split():
            if "::" not in sel:
                ra.add(sel)
    return ra


def _tier_cua(cac_leg, selector: str) -> str | None:
    for leg in cac_leg:
        if selector in str(leg.get("tests", "")).split():
            return str(leg.get("tier", ""))
    return None


# ---------------------------------------------------------------------------
# 1. Nối dây HIỆU LỰC
# ---------------------------------------------------------------------------


class TestNoiDayHieuLuc:
    """Không hỏi "step có tồn tại", hỏi "step có thể chạy"."""

    def test_dung_mot_leg_bat_co_visibility_guard(self, cac_leg):
        # Đếm bằng YAML đã phân tích, KHÔNG bằng khớp chuỗi trên tệp thô: chú
        # thích ở dòng 511 có nhắc `coverage_script: true` nên `grep -c` cho 2
        # trong khi khoá matrix thật chỉ có 1. Cùng cái bẫy sẽ áp cho cờ này.
        bat = [
            str(leg.get("tier"))
            for leg in cac_leg
            if leg.get("visibility_guard") is True
        ]
        assert len(bat) == 1, (
            "phải có ĐÚNG MỘT leg đặt visibility_guard: true — 0 leg nghĩa là "
            "step không bao giờ chạy, 2 leg nghĩa là cổng chạy hai lần. "
            "Đang có: %r" % (bat,)
        )

    def test_step_goi_dung_script_va_dung_dieu_kien(self, wf):
        steps = wf["jobs"]["pytest-shard"]["steps"]
        khop = [
            s for s in steps
            if DUONG_SCRIPT_TRONG_WF in " ".join(
                # Chỉ soi DÒNG LỆNH thực thi. Một substring nằm trong `echo`
                # hay chú thích không chứng minh script được chạy — đây đúng
                # kiểu khớp trúng dòng thông báo thay vì dòng lệnh.
                dong.strip()
                for dong in str(s.get("run", "")).splitlines()
                if dong.strip() and not dong.strip().startswith("#")
            )
        ]
        assert len(khop) == 1, (
            "phải có ĐÚNG MỘT step chạy %s, đang có %d"
            % (DUONG_SCRIPT_TRONG_WF, len(khop))
        )
        step = khop[0]

        dong_lenh = [
            d.strip() for d in str(step["run"]).splitlines()
            if d.strip() and not d.strip().startswith("#")
        ]
        assert any(
            re.fullmatch(r"python3? %s" % re.escape(DUONG_SCRIPT_TRONG_WF), d)
            for d in dong_lenh
        ), "phải có một DÒNG LỆNH gọi chính xác script, đang có: %r" % (dong_lenh,)

        dieu_kien = str(step.get("if", "")).strip()
        assert dieu_kien in IF_HOP_LE, (
            "điều kiện step phải thuộc %s — `if: false` hay biểu thức khác làm "
            "step tồn tại mà không bao giờ chạy. Đang là: %r"
            % (sorted(IF_HOP_LE), dieu_kien)
        )

    def test_step_khong_duoc_continue_on_error(self, wf):
        # Khoá lệnh và khoá `if` vẫn CHƯA đủ. `continue-on-error: true` để step
        # thất bại mà job vẫn pass — cổng trả RC=1 trong khi required check
        # xanh. Đó là biến cổng thành fail-open bằng đúng MỘT dòng YAML, không
        # đụng tới lệnh, điều kiện, hay bất kỳ tệp test nào.
        steps = wf["jobs"]["pytest-shard"]["steps"]
        step = next(
            s for s in steps if DUONG_SCRIPT_TRONG_WF in str(s.get("run", ""))
        )
        coe = step.get("continue-on-error", False)
        assert coe is False, (
            "step guard KHÔNG được có `continue-on-error` khác False — nó cho "
            "phép job pass dù step đỏ. Đang là: %r" % (coe,)
        )

    def test_step_truyen_du_base_va_merge_sha(self, wf):
        steps = wf["jobs"]["pytest-shard"]["steps"]
        step = next(
            s for s in steps
            if DUONG_SCRIPT_TRONG_WF in str(s.get("run", ""))
        )
        env = step.get("env") or {}
        assert "BASE_SHA" in env and "MERGE_SHA" in env, (
            "thiếu BASE_SHA/MERGE_SHA thì script thoát 2 và cổng không đo gì"
        )
        assert "pull_request.base.sha" in str(env["BASE_SHA"])
        assert "github.sha" in str(env["MERGE_SHA"])

    def test_khong_bat_fetch_depth_0_o_checkout_chung(self, wf):
        # Bước checkout là bước CHUNG của MỌI leg. Bật full history ở đó bắt
        # từng runner matrix tải toàn bộ lịch sử + tags cho một phép so hai cây
        # vốn chỉ cần thêm đúng một commit.
        for s in wf["jobs"]["pytest-shard"]["steps"]:
            if "actions/checkout" in str(s.get("uses", "")):
                sau = (s.get("with") or {}).get("fetch-depth")
                assert sau in (None, 1), (
                    "checkout chung không được đặt fetch-depth: %r — dùng "
                    "`git fetch --no-tags --depth=1 origin $BASE_SHA` trong "
                    "riêng step guard" % (sau,)
                )


# ---------------------------------------------------------------------------
# 2. Canh chéo
# ---------------------------------------------------------------------------


class TestCanhCheoNeoDocLap:
    """Xem docstring module trước khi "dọn trùng lặp" — dư thừa là cố ý."""

    def test_neo_cheo_finance_killswitch_con_whole_file(self, cac_leg):
        assert TEP_NEO_CHEO in _selector_whole_file(cac_leg), (
            "%s phải còn whole-file trong tier: nó chứa "
            "TestCongCIThayDuocThuNoCanh — neo ĐỘC LẬP duy nhất khẳng định tệp "
            "này còn được gate. Gỡ nó đi thì không ai bắt được việc gỡ selector "
            "của chính cổng độ-nhìn-thấy." % TEP_NEO_CHEO
        )

    def test_hai_neo_o_HAI_tier_khac_nhau(self, cac_leg):
        tier_nay = _tier_cua(cac_leg, TEP_NAY)
        tier_kia = _tier_cua(cac_leg, TEP_NEO_CHEO)
        assert tier_nay and tier_kia, "cả hai neo phải nằm trong một tier nào đó"
        assert tier_nay != tier_kia, (
            "hai neo phải ở HAI shard khác nhau (%r vs %r): chung shard thì một "
            "sự cố hạ tầng của shard ấy làm im cả hai" % (tier_nay, tier_kia)
        )

    def test_khong_cai_lai_phep_kiem_dau_thang(self):
        # Luật một-nguồn-chuẩn: phép kiểm `#` trong scalar gấp thuộc về
        # TestCongCIThayDuocThuNoCanh. Nếu nó bị nhân bản sang đây thì hai bản
        # sẽ trôi khỏi nhau, và bản yếu hơn sẽ là bản còn sống.
        tho = pathlib.Path(__file__).read_text(encoding="utf-8")
        than = tho.split('"""', 2)[-1]  # bỏ docstring module
        assert "folded" not in than.lower() or "TestCongCIThayDuoc" in than, (
            "phép kiểm '#' trong scalar gấp phải ở NGUYÊN một nguồn: "
            "TestCongCIThayDuocThuNoCanh"
        )


class TestNeoCheoPaymentReturnUrl:
    """`test_payment_return_url_guard.py` không thể tự canh selector của nó.

    Đo 21-09-2026: tệp CÓ trong kho (9 ca, 3.996 B) nhưng **0 selector** trong
    toàn `.github/` ⇒ chỉ nightly chạy, còn required check vẫn XANH. Một thay
    đổi ở `build_safe_return_url` merge được mà PR gate không thấy — đúng lớp
    lỗi `ci-allowlist-tep-khong-duoc-gac`.

    Neo đặt ở tệp NÀY (Tier 5) chứ không ở tệp được neo (Tier 2b): tệp bị gỡ
    selector thì chính nó ngừng chạy, nên nó không bao giờ tự báo đỏ được.
    """

    def test_return_url_guard_con_whole_file_trong_pr_gate(self, cac_leg):
        """Bắt CẢ hai ca: gỡ hẳn selector, và hạ cấp xuống node-id.

        `_selector_whole_file` chỉ nhận token KHÔNG chứa `::`, nên một selector
        đổi thành `…py::TestX` sẽ rơi khỏi tập này và ca vẫn đỏ."""
        assert TEP_RETURN_URL in _selector_whole_file(cac_leg), (
            "%s phải còn là whole-file selector trong matrix `pytest-shard`. "
            "Không có nó thì 9 ca gác `build_safe_return_url` chỉ chạy ở nightly, "
            "còn required check vẫn xanh." % TEP_RETURN_URL
        )

    def test_return_url_guard_cung_leg_voi_payment_intent(self, cac_leg):
        """Hai neo của CÙNG một nguồn chuẩn phải ở CÙNG một lát.

        Cố ý KHÔNG ghim chuỗi "Tier 2b": đổi tên nhãn là việc vô hại, còn tách
        hai neo sang hai lát mới là việc đáng đỏ — lúc ấy một thiết lập cấp leg
        (timeout, `pytest_extra`, môi trường) chỉ áp cho một nửa."""
        tier_url = _tier_cua(cac_leg, TEP_RETURN_URL)
        tier_intent = _tier_cua(cac_leg, TEP_PAYMENT_INTENT)
        assert tier_url == tier_intent, (
            "%s đang ở leg %r còn %s ở leg %r — hai neo của cùng một nguồn "
            "chuẩn bị tách lát. (`None` nghĩa là tệp đó không còn whole-file "
            "selector nào.)" % (TEP_RETURN_URL, tier_url,
                               TEP_PAYMENT_INTENT, tier_intent)
        )


class TestNeoCheoConftestDbUrlGuard:
    """`test_conftest_db_url_guard.py` cũng không thể tự canh selector của nó.

    Đo 23-09-2026: gỡ ĐÚNG dòng selector ấy khỏi `backend-test.yml` thì
    `test_ci_test_visibility.py` vẫn **192 passed, rc=0** — không ca nào đỏ.
    Nghĩa là cổng an toàn CSDL của bộ test (`kiem_url_csdl_test` + `pytest.fail`
    khi `DATABASE_URL` trỏ vào dev/production) có thể rơi khỏi PR gate mà
    required check vẫn xanh. Đúng lớp `ci-allowlist-tep-khong-duoc-gac`.

    Cố ý KHÔNG ghim nhãn tier: chỗ đứng của tệp trong matrix KHÔNG phải bất
    biến nghiệp vụ — đổi lát là việc vô hại, còn MẤT selector mới đáng đỏ.
    (Khác với cặp `TEP_RETURN_URL`/`TEP_PAYMENT_INTENT` ở trên: hai tệp ấy gác
    CÙNG một nguồn chuẩn nên bị đòi cùng leg; tệp này đứng một mình.)
    """

    def test_conftest_guard_con_whole_file_trong_pr_gate(self, cac_leg):
        """Bắt CẢ hai ca: gỡ hẳn selector, và hạ cấp xuống node-id.

        `_selector_whole_file` chỉ nhận token KHÔNG chứa `::`, nên một selector
        đổi thành `…py::TestGuardFailClosed` cũng rơi khỏi tập này và ca vẫn
        đỏ — chọn theo node là cách mà một ca MỚI thêm vào lớp sẽ im lặng
        không được chạy."""
        assert TEP_CONFTEST_GUARD in _selector_whole_file(cac_leg), (
            "%s phải còn là whole-file selector trong matrix `pytest-shard`. "
            "Không có nó thì cổng chặn `DATABASE_URL` trỏ vào CSDL dev/"
            "production chỉ chạy ở nightly, còn required check vẫn xanh."
            % TEP_CONFTEST_GUARD
        )


# ---------------------------------------------------------------------------
# 3. Lược đồ ledger — trên ledger THẬT đang có trong cây
# ---------------------------------------------------------------------------


class TestLuocDoLedgerThat:
    def test_ledger_ton_tai_va_hop_le(self, guard):
        assert DUONG_LEDGER.is_file(), "thiếu %s" % DUONG_LEDGER
        ledger = {}
        doc = yaml.safe_load(DUONG_LEDGER.read_text(encoding="utf-8")) or []
        assert isinstance(doc, list), "ledger phải là danh sách"
        for muc in doc:
            ledger[muc["path"]] = muc

        goc = GOC / "Backend_FastAPI"
        tep_test = {
            str(p.relative_to(goc)).replace("\\", "/")
            for p in (goc / "tests").rglob("test_*.py")
        }
        loi = guard.kiem_luoc_do_ledger(ledger, tep_test)
        assert loi == [], "ledger thật vi phạm lược đồ:\n  " + "\n  ".join(loi)

    def test_moi_entry_partial_khop_dung_tap_nodeid_trong_tier(self, cac_leg):
        doc = yaml.safe_load(DUONG_LEDGER.read_text(encoding="utf-8")) or []
        trong_tier: dict[str, set[str]] = {}
        for leg in cac_leg:
            for sel in str(leg.get("tests", "")).split():
                if "::" in sel:
                    trong_tier.setdefault(sel.split("::", 1)[0], set()).add(sel)
        for muc in doc:
            if muc.get("status") != "partial":
                continue
            khai = set(muc.get("nodeids") or ())
            thuc = trong_tier.get(muc["path"], set())
            assert khai == thuc, (
                "%s: ledger khai %s nhưng tier có %s — mất coverage nodeid là "
                "thứ phải được KHAI BÁO, không phải xảy ra âm thầm"
                % (muc["path"], sorted(khai), sorted(thuc))
            )


# ---------------------------------------------------------------------------
# 4. Unit test cho logic thuần của script
# ---------------------------------------------------------------------------


def _rec(**ghi_de):
    goc = {
        "exists": True,
        "blob_oid": "a" * 40,
        "whole_selector": False,
        "nodeid_selectors": frozenset(),
        "ledger_entry": None,
        "nightly_included": True,
    }
    goc.update(ghi_de)
    return goc


class TestLuatTrangThai:
    def test_whole_file_khong_duoc_con_ledger(self, guard):
        rec = _rec(whole_selector=True, ledger_entry={"status": "partial"})
        assert any("LỖI THỜI" in d for d in guard.kiem_trang_thai_head("x.py", rec))

    def test_whole_file_sach_thi_dat(self, guard):
        assert guard.kiem_trang_thai_head("x.py", _rec(whole_selector=True)) == []

    def test_partial_khong_ledger_thi_do(self, guard):
        rec = _rec(nodeid_selectors=frozenset({"x.py::a"}))
        loi = guard.kiem_trang_thai_head("x.py", rec)
        assert loi and "KHÔNG tính là whole-file" in loi[0]

    def test_partial_lech_blob_thi_do(self, guard):
        rec = _rec(
            nodeid_selectors=frozenset({"x.py::a"}),
            ledger_entry={
                "status": "partial", "blob": "b" * 40, "nodeids": ["x.py::a"]},
        )
        loi = guard.kiem_trang_thai_head("x.py", rec)
        assert any("nội dung tệp đã đổi" in d for d in loi)

    def test_partial_lech_tap_nodeid_thi_do(self, guard):
        rec = _rec(
            nodeid_selectors=frozenset({"x.py::b"}),
            ledger_entry={
                "status": "partial", "blob": "a" * 40, "nodeids": ["x.py::a"]},
        )
        loi = guard.kiem_trang_thai_head("x.py", rec)
        assert any("tập nodeid lệch" in d for d in loi)

    def test_partial_ma_nightly_bo_qua_thi_do(self, guard):
        # Thiếu điều kiện này, một lượt thêm --ignore-glob nuốt trọn tệp trong
        # khi ledger/blob/nodeids đều khớp — và phần ngoài nodeid rơi khỏi CẢ
        # HAI cổng mà không gì đỏ.
        rec = _rec(
            nodeid_selectors=frozenset({"x.py::a"}),
            ledger_entry={
                "status": "partial", "blob": "a" * 40, "nodeids": ["x.py::a"]},
            nightly_included=False,
        )
        loi = guard.kiem_trang_thai_head("x.py", rec)
        assert any("nightly BỎ QUA" in d for d in loi)

    def test_none_khong_ledger_thi_do(self, guard):
        loi = guard.kiem_trang_thai_head("x.py", _rec())
        assert loi and "không có ledger entry" in loi[0]

    def test_none_co_nightly_only_hop_le_thi_dat(self, guard):
        rec = _rec(ledger_entry={"status": "nightly-only", "blob": "a" * 40})
        assert guard.kiem_trang_thai_head("x.py", rec) == []

    def test_none_nightly_only_ma_nightly_bo_qua_thi_do(self, guard):
        rec = _rec(
            ledger_entry={"status": "nightly-only", "blob": "a" * 40},
            nightly_included=False,
        )
        loi = guard.kiem_trang_thai_head("x.py", rec)
        assert any("nightly BỎ QUA" in d for d in loi)

    def test_tep_da_xoa_con_selector_thi_do(self, guard):
        rec = _rec(exists=False, blob_oid=None, whole_selector=True)
        loi = guard.kiem_trang_thai_head("x.py", rec)
        assert any("selector vẫn còn" in d for d in loi)


class TestGrandfatherVaThayThe:
    def test_record_khong_doi_thi_grandfather(self, guard):
        cu = {"x.py": _rec()}          # legacy NONE, không ledger
        moi = {"x.py": _rec()}
        loi, _ = guard.so_sanh(cu, moi)
        assert loi == [], "nợ cũ đứng yên thì không được chặn ai"

    def test_legacy_bi_sua_thi_do(self, guard):
        cu = {"x.py": _rec(blob_oid="a" * 40)}
        moi = {"x.py": _rec(blob_oid="c" * 40)}
        loi, _ = guard.so_sanh(cu, moi)
        assert loi, "legacy vừa bị sửa mà vẫn ngoài tier thì phải đỏ"

    def test_thay_the_nodeid_giu_nguyen_so_luong_van_do(self, guard):
        # {A,B} -> {B,C} KHÔNG phải quan hệ tập con, nhưng A đã mất coverage.
        entry = {
            "status": "partial", "blob": "a" * 40,
            "nodeids": ["x.py::A", "x.py::B"]}
        cu = {"x.py": _rec(
            nodeid_selectors=frozenset({"x.py::A", "x.py::B"}), ledger_entry=entry)}
        moi = {"x.py": _rec(
            nodeid_selectors=frozenset({"x.py::B", "x.py::C"}), ledger_entry=entry)}
        loi, ghi_chu = guard.so_sanh(cu, moi)
        assert loi, "đổi ngang số lượng vẫn là mất coverage"
        assert any("MẤT coverage nodeid" in d and "x.py::A" in d for d in ghi_chu)
        assert any("có thêm" in d and "x.py::C" in d for d in ghi_chu), (
            "chẩn đoán phải in RIÊNG mất và thêm; gộp lại thì người sửa ledger "
            "không thấy mình vừa bỏ rơi nodeid nào"
        )

    def test_tep_moi_khong_phan_loai_thi_do(self, guard):
        cu: dict = {}
        moi = {"x.py": _rec()}
        loi, _ = guard.so_sanh(cu, moi)
        assert loi, "ABSENT → NONE khác hẳn legacy NONE → NONE"


class TestNightlyIgnoreLayTuNguonChuan:
    def test_tach_duoc_ignore_glob(self, guard):
        noi_dung = (
            'env:\n  BO_QUA: '
            '"--ignore-glob=tests/integration/test_debug*.py"\n'
        )
        assert guard.cac_ignore_glob_nightly(noi_dung) == [
            "tests/integration/test_debug*.py"
        ]

    def test_them_glob_moi_lam_doi_nightly_included(self, guard):
        globs = ["tests/utils/test_file_*.py"]
        tep = "tests/utils/test_file_helpers.py"
        assert guard.nightly_thu_thap(tep, globs) is False
        assert guard.nightly_thu_thap("tests/unit/test_khac.py", globs) is True


class TestLuocDoFailClosed:
    @pytest.mark.parametrize(
        "gia_tri_nodeids",
        [[], "", {}],
        ids=["danh-sach-rong", "chuoi-rong", "anh-xa-rong"],
    )
    def test_nightly_only_co_khoa_nodeids_thi_do_du_gia_tri_falsy(
        self, guard, gia_tri_nodeids
    ):
        """Phải kiểm SỰ TỒN TẠI của khoá, không kiểm tính truthy.

        Bản đầu viết ``elif trang_thai == "nightly-only" and nodeids:`` nên
        ``[]``, ``""`` và ``{}`` đều lọt — mục ledger khi ấy hứa một đằng
        (nightly-only) mà mang cấu trúc của một đằng khác, và cổng không nói gì.

        Cùng họ với bẫy ``"skip_reason" in dep`` của ``pip_audit_count.py``,
        chỉ ngược chiều: ở đó thiếu GIÁ TRỊ dùng được là lỗi, ở đây KHOÁ CÓ MẶT
        mới là lỗi.
        """
        muc = {
            "path": "tests/x/test_a.py",
            "status": "nightly-only",
            "reason": "ly do that su",
            "blob": "a" * 40,
            "nodeids": gia_tri_nodeids,
        }
        loi = guard.kiem_luoc_do_ledger(
            {"tests/x/test_a.py": muc}, {"tests/x/test_a.py"}
        )
        assert any("nightly-only không được khai nodeids" in d for d in loi), (
            "nodeids=%r là falsy nhưng KHOÁ vẫn có mặt — phải đỏ. Lỗi thu được: %r"
            % (gia_tri_nodeids, loi)
        )

    def test_nightly_only_khong_co_khoa_nodeids_thi_dat(self, guard):
        """Ca XANH đối chứng: thiếu ca này thì một guard 'đỏ mọi thứ' cũng qua."""
        muc = {
            "path": "tests/x/test_a.py",
            "status": "nightly-only",
            "reason": "ly do that su",
            "blob": "a" * 40,
        }
        loi = guard.kiem_luoc_do_ledger(
            {"tests/x/test_a.py": muc}, {"tests/x/test_a.py"}
        )
        assert loi == [], "nightly-only hợp lệ không được báo lỗi: %r" % (loi,)

    def test_reason_toan_khoang_trang_thi_do(self, guard):
        ledger = {"tests/x/test_a.py": {
            "path": "tests/x/test_a.py", "status": "partial",
            "reason": "   ", "blob": "a" * 40, "nodeids": ["tests/x/test_a.py::t"]}}
        loi = guard.kiem_luoc_do_ledger(ledger, {"tests/x/test_a.py"})
        assert any("reason" in d for d in loi), (
            "kiểm GIÁ TRỊ dùng được, không phải sự tồn tại của khoá"
        )

    def test_ledger_chet_thi_do(self, guard):
        ledger = {"tests/x/test_da_xoa.py": {
            "path": "tests/x/test_da_xoa.py", "status": "nightly-only",
            "reason": "ly do", "blob": "a" * 40}}
        loi = guard.kiem_luoc_do_ledger(ledger, set())
        assert any("ledger chết" in d for d in loi)

    def test_khoa_la_thi_do(self, guard):
        ledger = {"tests/x/test_a.py": {
            "path": "tests/x/test_a.py", "status": "nightly-only",
            "reason": "ly do", "blob": "a" * 40, "khoa_bia_dat": 1}}
        loi = guard.kiem_luoc_do_ledger(ledger, {"tests/x/test_a.py"})
        assert any("khoá lạ" in d for d in loi)

    def test_path_vuot_thu_muc_thi_do(self, guard):
        ledger = {"../test_a.py": {
            "path": "../test_a.py", "status": "nightly-only",
            "reason": "ly do", "blob": "a" * 40}}
        loi = guard.kiem_luoc_do_ledger(ledger, set())
        assert any("tương đối" in d for d in loi)

    def test_partial_khong_co_nodeid_thi_do(self, guard):
        ledger = {"tests/x/test_a.py": {
            "path": "tests/x/test_a.py", "status": "partial",
            "reason": "ly do", "blob": "a" * 40, "nodeids": []}}
        loi = guard.kiem_luoc_do_ledger(ledger, {"tests/x/test_a.py"})
        assert any("≥1 nodeid" in d for d in loi)

    def test_nodeid_trung_lap_thi_do(self, guard):
        ledger = {"tests/x/test_a.py": {
            "path": "tests/x/test_a.py", "status": "partial", "reason": "ly do",
            "blob": "a" * 40,
            "nodeids": ["tests/x/test_a.py::t", "tests/x/test_a.py::t"]}}
        loi = guard.kiem_luoc_do_ledger(ledger, {"tests/x/test_a.py"})
        assert any("TRÙNG LẶP" in d for d in loi)


class TestSelectorTrungLapVaChongLan:
    def test_selector_trung_lap_thi_do(self, guard):
        wf = (
            "jobs:\n  pytest-shard:\n    strategy:\n      matrix:\n        include:\n"
            "          - tier: A\n            tests: >-\n              tests/a.py\n"
            "          - tier: B\n            tests: >-\n              tests/a.py\n"
        )
        with pytest.raises(guard.LoiCong, match="TRÙNG LẶP"):
            guard.phan_tich_selector(wf)

    def test_whole_file_va_nodeid_cung_tep_thi_do(self, guard):
        wf = (
            "jobs:\n  pytest-shard:\n    strategy:\n      matrix:\n        include:\n"
            "          - tier: A\n            tests: >-\n              tests/a.py\n"
            "              tests/a.py::t\n"
        )
        with pytest.raises(guard.LoiCong, match="vừa có whole-file vừa có nodeid"):
            guard.phan_tich_selector(wf)


# =============================================================================
# LEG CÁCH LY — tệp có DDL/UPDATE cấp BẢNG không được ở chung invocation
# =============================================================================

TEP_CACH_LY = "tests/api/test_adm_024_strict_default_migration.py"


class TestLegCachLy:
    """`adm_024` phải chiếm trọn một leg matrix, không chia với ai.

    Hai thao tác của tệp ấy đều ở cấp BẢNG chứ không cấp hàng:
      * ``UPDATE admission_path SET allow_unverified_submission = FALSE`` —
        không có vị từ ``id``, nên nó lật cờ của MỌI hàng, kể cả hàng mà test
        khác vừa seed;
      * ``ALTER TABLE admission_profile DISABLE TRIGGER
        enforce_applied_rules_immutability`` — DDL cấp bảng: lấy khoá
        ``SHARE ROW EXCLUSIVE`` trên cả bảng và giữ đến hết transaction
        (không nhả sau ``ENABLE``), nên mọi ``INSERT``/``UPDATE``/``DELETE``
        vào ``admission_profile`` của phiên khác phải xếp hàng — ``SELECT``
        thì không. Đây là rủi ro KHOÁ, KHÔNG phải "trigger ở lại trạng thái
        tắt": ``DISABLE`` và ``ENABLE`` nằm trong CÙNG một transaction
        (``ENABLE`` ở ``finally``), mà DDL của PostgreSQL là transactional —
        trạng thái tắt chưa commit thì phiên khác không nhìn thấy, và tiến
        trình chết thì backend abort transaction nên trigger trở lại BẬT.

    Cả hai KHÔNG phải nguy cơ TUẦN TỰ với fixture chuẩn: ``setup_test_database``
    (``tests/conftest.py:235``) dựng lược đồ MỘT lần rồi TRUNCATE toàn bộ bảng
    TRƯỚC mỗi test CSDL kế tiếp, và cả BA ca ADM-024 đều kéo fixture ấy (ca 1 qua
    ``adm024_paths`` -> ``seed_lead_dependencies``; ca 2 và 3 qua ``client``). Với
    hình dạng CI hiện tại — MỘT process pytest, không xdist, mỗi leg matrix một
    PostgreSQL/Redis RIÊNG — test tuần tự dùng fixture chuẩn KHÔNG nhìn thấy dữ
    liệu mà tệp ấy đã lật.

    Hai đường nhiễu KHÁC NHAU, đừng gộp làm một:
      * ĐỒNG THỜI — xdist, hoặc một tiến trình khác dùng CÙNG CSDL, chạy xen vào;
      * TUẦN TỰ — một test chạy SAU nhưng BỎ QUA fixture reset chuẩn. Hàng đã
        COMMIT vẫn còn đó nên KHÔNG cần đồng thời gì cả. Đây là nguy cơ THẬT; nó
        chỉ không áp với test dùng fixture chuẩn, vì fixture ấy TRUNCATE trước
        khi chạy.

    Riêng khoá ``SHARE ROW EXCLUSIVE`` thì khác: giữ tới hết transaction, và chỉ
    là rủi ro BLOCKING khi có writer ĐỒNG THỜI trên cùng CSDL.

    Ca này giữ leg riêng như DEFENSE-IN-DEPTH: cô lập hai thao tác cấp bảng và
    giữ blast radius nhỏ nếu mô hình thực thi về sau đổi — không phải vì test
    dùng fixture chuẩn đang gặp nguy cơ tuần tự hôm nay.

    Một lượt đo "chạy chung vẫn xanh" KHÔNG thay thế được ca này: nó chỉ nói
    về đúng thứ tự ấy, đúng bộ fixture ấy, đúng hôm ấy. Bất biến cấu trúc thì
    còn đúng với mọi thứ tự và mọi fixture thêm vào sau.
    """

    def test_tep_cach_ly_nam_dung_mot_leg(self, cac_leg):
        chua = [
            str(leg.get("tier", ""))
            for leg in cac_leg
            if TEP_CACH_LY in str(leg.get("tests", "")).split()
        ]
        assert len(chua) == 1, (
            "%s phải nằm trong ĐÚNG MỘT leg matrix, đang ở %d leg: %r. "
            "0 leg nghĩa là không shard nào chạy nó mà required check vẫn xanh; "
            ">1 leg nghĩa là nó chạy song song với chính nó trên hai DB."
            % (TEP_CACH_LY, len(chua), chua)
        )

    def test_leg_chua_tep_cach_ly_khong_chia_voi_ai(self, cac_leg):
        for leg in cac_leg:
            sel = str(leg.get("tests", "")).split()
            if TEP_CACH_LY not in sel:
                continue
            ban_cung_leg = [s for s in sel if s != TEP_CACH_LY]
            assert ban_cung_leg == [], (
                "leg %r chứa %s CÙNG VỚI %d selector khác: %r. "
                "Tệp này UPDATE toàn bảng `admission_path` rồi COMMIT và giữ khoá "
                "cấp bảng trên `admission_profile` đến hết transaction. Fixture "
                "chuẩn TRUNCATE giữa các test nên gộp KHÔNG chắc gây sai ở cấu "
                "hình hôm nay; leg riêng là defense-in-depth cho lúc mô hình thực "
                "thi đổi. Nếu thật sự muốn gộp thì phải gỡ hai thao tác cấp bảng "
                "ấy trước, và sửa ca này trong cùng một lần để việc gộp hiện ra "
                "trong diff."
                % (str(leg.get("tier", "")), TEP_CACH_LY,
                   len(ban_cung_leg), ban_cung_leg[:5])
            )

    def test_leg_cach_ly_khong_om_them_co_visibility_guard(self, cac_leg):
        """Leg cách ly không được kiêm cổng độ nhìn thấy.

        Cổng ấy đã có đúng một chỗ (ca `test_dung_mot_leg_bat_co_visibility_guard`
        khoá số 1). Ca này chặn lối "tiện tay" gắn thêm vào leg mới, vì leg cách
        ly là leg dễ đỏ nhất do hạ tầng — buộc cổng vào đó là tự tạo một điểm
        chết chung.
        """
        for leg in cac_leg:
            if TEP_CACH_LY in str(leg.get("tests", "")).split():
                assert not leg.get("visibility_guard"), (
                    "leg cách ly %r không được bật visibility_guard"
                    % str(leg.get("tier", ""))
                )


# ---------------------------------------------------------------------------
# 8. NEO CHÉO — hợp đồng classifier phải được required check nhìn thấy
# ---------------------------------------------------------------------------
# Tệp test của classifier nằm ở `.github/scripts/tests/`, NGOÀI `Backend_FastAPI/`.
# Nó không thể tự canh dây nối của chính nó: một PR gỡ `classifier-contract` khỏi
# `pytest.needs` sẽ làm chính nó ngừng ảnh hưởng tới cổng, mà nó vẫn xanh.
#
# Tệp NÀY nằm ở Tier 5 nên nó chạy qua required check `pytest`. Đặt neo ở đây là
# đặt vào đúng chỗ mà việc gỡ dây nối sẽ ĐỎ.

JOB_CONTRACT = "classifier-contract"
TEP_CONTRACT = ".github/scripts/tests/test_pr_classifier.py"
DUONG_WF_SHADOW = GOC / ".github" / "workflows" / "pr-classifier.yml"

#: San cua `REQUIRED_SENTINELS`. Suy tu danh sach THAT (snapshot `7b02278c`,
#: 05-09-2026).
#: Chi duoc NANG. Ha san la mot sua doi phai nhin thay duoc trong diff.
SO_SENTINEL_TOI_THIEU = 67

#: Loi bat buoc — moi ten o day khoa MOT nguon quyet dinh rieng cua classifier.
LOI_SENTINEL = {
    "test_broad_unknown_backend_khong_rong_va_dung_ly_do",
    "test_broad_self_change_khong_rong_va_dung_ly_do",
    "test_broad_shared_test_surface_khong_rong_va_dung_ly_do",
    "test_broad_empty_plan_guard_khong_rong_va_dung_ly_do",
    "test_cli_tra_ma_khac_0_khi_block",
    "test_manifest_rong_bi_tu_choi_khong_phai_bootstrap",
    "test_selector_manifest_khong_khop_tep_nao_thi_do",
    "test_record_it_hon_changed_files_thi_block",
    "test_record_nhieu_hon_changed_files_thi_block",
    "test_duong_top_level_la_hoac_ra_broad_khong_phai_no_backend_impact",
    "test_moi_duong_trong_github_deu_la_self_ke_ca_dependabot",
    "test_tron_AN_TOAN_voi_CHUA_BIET_thi_BROAD_khong_duoc_im_lang",
    "test_be_mat_VAN_HANH_khong_khop_mien_thi_BROAD_khong_phai_thoi",
    "test_cli_THUC_SU_goi_kiem_dinh_danh",
    "test_dinh_danh_commit_khong_phai_merge_thi_nem",
}


def _khoi_on(wf: dict) -> dict:
    """YAML 1.1 ép `on:` thành khoá bool `True` — cùng họ với Norway problem.

    Đo thật: `list(yaml.safe_load(backend-test.yml))` cho
    `['name', True, 'concurrency', 'jobs']`. Đọc `wf["on"]` là `KeyError`.
    """
    if "on" in wf:
        return wf["on"]
    if True in wf:
        return wf[True]
    raise AssertionError("workflow không có khối `on:`")


def _than_khong_comment_shell(than: str) -> str:
    """Bỏ comment SHELL trong thân `run:` trước khi tìm chuỗi.

    Bài học 2 dưới đây nói về comment YAML. Còn một tầng nữa: `steps[].run` giữ
    NGUYÊN comment shell (`# ...`) nằm bên trong khối lệnh. Đo thật — đột biến
    N11 giữ đủ mọi chuỗi bị khoá nhưng dời chúng vào một dòng `#` rồi ép
    `RESULT="success"`; TOÀN BỘ lớp neo vẫn xanh trong khi cổng đã tê liệt
    (snapshot `7b02278c`, 05-09-2026).
    """
    ra = []
    for dong in than.splitlines():
        cat = dong.split("#", 1)[0]
        if cat.strip():
            ra.append(cat)
    return "\n".join(ra)


# Ba bài học đã trả giá khi dựng lớp neo này, giữ lại để đừng ai đi lại:
#
#   1. `yaml.dump()` MÃ HOÁ LẠI chuỗi shell — `yaml.dump(job).count('!= "success"')`
#      cho **0** trong khi tệp có ba lần. Đừng đếm trên bản dump.
#   2. Đọc VĂN BẢN THÔ thì trúng comment: chính comment giải thích
#      "KHÔNG so `== failure`" làm phép cấm tự đỏ. Lọc comment đầu dòng vẫn sót
#      comment cuối dòng (`key: value  # ...`), và một `!= "success"` nhét vào
#      comment cuối dòng đủ để bù số đếm cho một cổng đã bị tháo.
#   3. Đúng cách là đọc CẤU TRÚC — `steps[].run` giữ nguyên chuỗi gốc, comment
#      YAML không nằm trong đó, và phạm vi khoá được vào đúng bước cần xét.


def _co_exit1_tran_trong_khoi(than: str) -> bool:
    """`exit 1` phải đứng TRẦN bên trong khối `if … != "success"; then … fi`.

    Đo thật — đột biến N12 giữ nguyên phép so và vẫn có chuỗi `exit 1`,
    chỉ bọc nó thành `[ "${QLTS_GATE_STRICT:-0}" = "1" ] && exit 1`. Phép
    `"exit 1" in than` xanh, trong khi cổng chỉ đỏ khi ai đó nhớ bật biến.
    """
    trong = False
    for dong in than.splitlines():
        goc = dong.strip()
        if '!= "success"' in goc and goc.startswith("if "):
            trong = True
            continue
        if trong:
            if goc == "fi":
                trong = False
                continue
            if goc == "exit 1":
                return True
    return False


class TestNeoCheoHopDongClassifier:
    def test_job_classifier_contract_ton_tai(self, wf):
        assert JOB_CONTRACT in wf["jobs"], (
            "job %r biến mất khỏi backend-test.yml — hợp đồng classifier không "
            "còn được required check `pytest` gom vào." % JOB_CONTRACT
        )

    def test_job_goi_dung_tep_test_classifier(self, wf):
        # Phải đọc THÂN JOB, không đọc toàn tệp: một comment còn giữ đường dẫn
        # cũ ở đâu đó trong workflow sẽ làm phép tìm trên toàn tệp xanh giả.
        than = "\n".join(str(b.get("run", "")) for b in wf["jobs"][JOB_CONTRACT]["steps"])
        assert TEP_CONTRACT in than, (
            "job %r không còn gọi %r — cổng có thể đang chạy một tệp khác, hoặc "
            "không chạy gì." % (JOB_CONTRACT, TEP_CONTRACT)
        )

    def test_job_khong_continue_on_error(self, wf):
        job = wf["jobs"][JOB_CONTRACT]
        assert not job.get("continue-on-error"), (
            "`continue-on-error` biến job đỏ thành job xanh — cổng còn tên mà "
            "hết hiệu lực."
        )
        for buoc in job.get("steps", []):
            assert not buoc.get("continue-on-error"), (
                "bước %r bật continue-on-error" % buoc.get("name")
            )

    def test_job_khong_co_dieu_kien_khien_no_bi_skip(self, wf):
        """GitHub coi check `skipped` là THÀNH CÔNG.

        Đo được ngay trong kho: trên `c6c212f8`, `Weekly Audit Alarm` và
        `Node.js Dev-scope Advisories` đều `completed | conclusion=skipped`. Một
        `if:` sai trên job này biến cổng thành xanh giả, không phải đỏ.
        """
        job = wf["jobs"][JOB_CONTRACT]
        assert "if" not in job, (
            "job %r không được có `if:` — mọi điều kiện đều là một đường để nó "
            "bị skip, và check skipped KHÔNG làm PR đỏ." % JOB_CONTRACT
        )

    def test_aggregator_needs_chua_classifier_contract(self, wf):
        needs = wf["jobs"]["pytest"]["needs"]
        assert JOB_CONTRACT in needs, (
            "`pytest.needs` không còn %r — job vẫn chạy nhưng kết quả của nó "
            "không ảnh hưởng gì tới required check." % JOB_CONTRACT
        )

    def test_aggregator_that_su_doc_ket_qua_classifier_contract(self, wf):
        """Có trong `needs` mà không đọc `result` là fail-open câm."""
        than = "\n".join(str(b.get("run", "")) for b in wf["jobs"]["pytest"]["steps"])
        assert "needs.%s.result" % JOB_CONTRACT in than, (
            "aggregator `pytest` không đọc `needs.%s.result` — phụ thuộc có mặt "
            "nhưng kết quả bị bỏ qua." % JOB_CONTRACT
        )

    def test_aggregator_phai_la_if_always_tran(self, wf):
        """Không có `always()` thì job bị skip khi một phụ thuộc đỏ — mà GitHub
        coi check `skipped` là THÀNH CÔNG, nên cổng biến mất đúng lúc cần nhất.
        """
        assert wf["jobs"]["pytest"].get("if") == "always()", (
            "aggregator `pytest` phải là `if: always()` trần; mọi biến thể kiểu "
            "`always() && needs.x.result != 'skipped'` mở lại chính lỗ đó."
        )

    def test_needs_cua_aggregator_dung_bang_tap_ghim(self, wf):
        """Khoá `needs` bằng TẬP CỐ ĐỊNH, không phải phép `in`.

        Vòng kiểm fail-closed duyệt chính `job["needs"]`, nên **gỡ một tên khỏi
        `needs` là tự loại nó khỏi phạm vi kiểm** — đo thật: gỡ
        `session-survival` thì TOÀN BỘ lớp neo vẫn xanh trong khi cổng ấy hết
        hiệu lực (snapshot `7b02278c`, 05-09-2026).
        """
        assert set(wf["jobs"]["pytest"]["needs"]) == {
            "pytest-shard", "session-survival", JOB_CONTRACT}

    def test_khong_buoc_nao_cua_cac_job_gac_bi_vo_hieu(self, wf):
        """Cấm `if:` và `continue-on-error` ở CẤP BƯỚC của ba job cổng.

        Neo cũ chỉ soi job `classifier-contract`. Đo thật: thêm `if:` hoặc
        `continue-on-error` vào một **bước** của aggregator `pytest` thì TOÀN
        BỘ lớp neo vẫn xanh trong khi phép gom ấy không còn chạy (snapshot `7b02278c`, 05-09-2026).

        ⚠️ `pytest-shard` KHÔNG nằm trong phạm vi này: nó là matrix và các leg
        có `if: matrix.<cờ>` **theo thiết kế** (`coverage_script`,
        `visibility_guard`). Điều kiện của riêng bước guard đã bị khoá ở
        `test_step_goi_dung_script_va_dung_dieu_kien` +
        `test_step_khong_duoc_continue_on_error`. Kéo `pytest-shard` vào đây
        chỉ tạo một ca đỏ vì kỳ vọng sai — đã đo.
        """
        for ten in ("pytest", JOB_CONTRACT, "session-survival"):
            job = wf["jobs"][ten]
            assert not job.get("continue-on-error"), (
                "job %r bật continue-on-error ở CẤP JOB" % ten)
            for buoc in job.get("steps", []):
                assert "if" not in buoc, (
                    "job %r bước %r có `if:` — mọi điều kiện là một đường để bước "
                    "gác không chạy." % (ten, buoc.get("name"))
                )
                assert not buoc.get("continue-on-error"), (
                    "job %r bước %r bật continue-on-error" % (ten, buoc.get("name"))
                )

    def test_cong_sentinel_dung_HIEU_tap_khong_dung_giao(self, wf):
        """Phép so tập phải là HIỆU, không phải GIAO.

        Đột biến `missing = REQUIRED & got` vẫn "so tập hợp", vẫn có biến
        `missing`, nhưng biến cổng thành *"chỉ cần có ít nhất một sentinel"*.
        Bất biến này KHÔNG tự canh được từ tệp test của classifier — logic nằm
        trong heredoc của workflow. Đây là nơi duy nhất nhìn thấy nó.
        """
        than = _than_khong_comment_shell(
            "\n".join(str(b.get("run", ""))
                      for b in wf["jobs"][JOB_CONTRACT]["steps"]))
        assert "CAN - got" in than, "cổng sentinel phải dùng HIỆU tập `CAN - got`"
        assert "CAN & got" not in than, (
            "`CAN & got` biến cổng thành 'chỉ cần có ít nhất một sentinel'")
        assert "got - CAN" in than, "phải báo cả THỪA để bắt được ca ĐỔI TÊN"

    def test_moi_phu_thuoc_cua_aggregator_deu_duoc_kiem_fail_closed(self, wf):
        """Mỗi phụ thuộc phải có RIÊNG một bước, và bước ấy phải vừa so
        `!= "success"` vừa `exit 1`.

        ⚠️ Bản đầu của ca này đếm `count('!= "success"') >= len(needs)` trên
        **văn bản toàn tệp**. Ba đột biến đo được đã lọt qua:

        * giữ phép so nhưng đổi `exit 1` thành `echo ::warning` — cổng còn phép
          so, phép so không làm gì;
        * cho một bước kiểm `pytest-shard` HAI lần rồi xoá hẳn khối `if` của
          classifier — tổng đếm vẫn đủ;
        * bù một `!= "success"` vào **comment cuối dòng** — bộ lọc chỉ loại
          comment đầu dòng.

        Đọc theo CẤU TRÚC (`steps[].run`) chặn cả ba: comment YAML không nằm
        trong giá trị `run`, và phạm vi bị khoá vào đúng bước của từng phụ thuộc.
        """
        job = wf["jobs"]["pytest"]
        buoc = [(b, _than_khong_comment_shell(str(b["run"])))
                for b in job["steps"] if "run" in b]
        for ten in job["needs"]:
            moc = "needs.%s.result" % ten
            cua_no = [x for x in buoc if moc in x[1]]
            assert len(cua_no) == 1, (
                "phụ thuộc %r phải được đọc bởi ĐÚNG MỘT bước LỆNH THẬT, thấy "
                "%d — nhiều hơn một là đếm phồng, bằng không là không ai kiểm "
                "(comment shell đã bị loại trước khi đếm)." % (ten, len(cua_no))
            )
            than = cua_no[0][1]
            assert '!= "success"' in than, (
                "bước kiểm %r không so `!= \"success\"` — `== \"failure\"` để "
                "lọt cả `cancelled` lẫn `skipped`." % ten
            )
            assert _co_exit1_tran_trong_khoi(than), (
                "bước kiểm %r không có `exit 1` TRẦN bên trong khối "
                "`!= \"success\"` — `exit 1` đứng ngoài khối, hay bị bọc thêm một "
                "điều kiện (`[ \"$X\" = 1 ] && exit 1`), đều là cổng còn hình thức "
                "mà hết hiệu lực." % ten
            )
            assert '== "failure"' not in than and "== 'failure'" not in than, (
                "bước kiểm %r dùng `== failure`." % ten
            )

    # -- than TRONG cong: neo cu chi kiem day noi NGOAI ---------------------
    # Bon dot bien duoi day tung LOT het (snapshot `7b02278c`, 05-09-2026): rut gon
    # `REQUIRED_SENTINELS` kem viec xoa dung nhung ca ay; xoa nguyen buoc
    # "Manifest THAT"; bo tang `--collect-only`; bo `skipped` khoi `bad`.
    # Chung khong dong toi day noi nao ca — chung rut ruot chinh cai cong.

    def test_danh_sach_sentinel_khong_bi_rut_gon(self, wf):
        """Sàn số lượng + một lõi tên bắt buộc.

        `REQUIRED_SENTINELS` nằm ở workflow chứ không trong tệp test, để một PR
        không thể vừa xoá ca vừa xoá dòng hằng. Nhưng một PR **vẫn** sửa được
        cả hai tệp: đo thật — gỡ 4 tên `test_broad_*` khỏi hằng VÀ xoá 4 `def`
        tương ứng thì `thiếu=∅ thừa=∅`, hợp đồng xanh, bốn nguồn BROAD hết được
        canh. Neo này là nhân chứng THỨ BA, ở một cây tệp thứ ba.

        Sàn phải được NÂNG khi danh sách dài ra — nó suy từ danh sách thật, và
        hạ sàn là một sửa đổi phải nhìn thấy được trong diff.
        """
        than = "\n".join(str(b.get("run", ""))
                         for b in wf["jobs"][JOB_CONTRACT]["steps"])
        # Ten ca CO chua chu HOA (`..._AN_TOAN_...`, `..._THUC_SU_...`) — lop
        # ky tu chi-thuong da tung bo sot 4 ten va lam san bi dem thieu.
        ten = set(re.findall(r'"(test_[A-Za-z0-9_]+)"', than))
        assert len(ten) >= SO_SENTINEL_TOI_THIEU, (
            "REQUIRED_SENTINELS còn %d tên, sàn là %d — danh sách chỉ được DÀI "
            "ra." % (len(ten), SO_SENTINEL_TOI_THIEU)
        )
        thieu = sorted(LOI_SENTINEL - ten)
        assert not thieu, (
            "gỡ khỏi `REQUIRED_SENTINELS` những sentinel lõi: %s" % thieu)

    def test_buoc_kiem_manifest_THAT_van_con(self, wf):
        """Xoá nguyên bước "Manifest THẬT" thì mọi neo cũ vẫn xanh (đã đo).

        `test_job_goi_dung_tep_test_classifier` chỉ đòi chuỗi đường dẫn tệp test
        xuất hiện đâu đó trong job — bước hợp đồng vẫn cung cấp chuỗi ấy. Mất
        bước này là `domains.yml` THẬT hết được xác thực: selector trỏ tệp đã
        xoá, sai lược đồ, `domains:` rỗng — không ai bắt.
        """
        # ⚠️ PHẢI lọc comment trước khi tìm. Đột biến
        # `pass  # C.kiem_paths_manifest(m, moi_duong)` giữ nguyên chuỗi bị khoá
        # trong khi lời gọi đã chết — đo thật, nó lọt qua phép tìm văn bản thô.
        than = _than_khong_comment_shell(
            "\n".join(str(b.get("run", ""))
                      for b in wf["jobs"][JOB_CONTRACT]["steps"]))
        # `kiem_paths_manifest` là chiều XUÔI (`paths:` phải khớp đường có
        # thật). Thiếu nó thì một `paths:` gõ sai vẫn hợp lệ, khớp 0 đường, và
        # miền lặng lẽ ngừng bắt — an toàn nhưng câm.
        for can in ("kiem_selector_manifest", "kiem_paths_manifest",
                    "nap_manifest", "git", "ls-files",
                    ".github/scripts/domains.yml"):
            assert can in than, (
                "job %r không còn xác thực manifest THẬT (thiếu %r)."
                % (JOB_CONTRACT, can))

    def test_bon_tang_cua_cong_hop_dong_deu_con(self, wf):
        """Bốn tầng, không phải một. Hai tầng đã đo là CHỊU LỰC (gỡ ra thì cổng
        xanh trên đúng đầu vào hỏng): `collected == executed` và
        `failures+errors+skipped == 0`.

        * `--collect-only` là nguồn DUY NHẤT của `collected` — JUnit không tiết
          lộ deselect. Bỏ tầng này rồi đặt `collected = tests` là hằng-đúng.
        * `skipped` trong `bad`: JUnit vẫn ghi `<testcase>` cho ca skip, nên
          `got` không thiếu tên nào — `@pytest.mark.skip` trên một sentinel lọt
          trọn nếu `bad` chỉ cộng `failures + errors`.
        """
        than = _than_khong_comment_shell(
            "\n".join(str(b.get("run", ""))
                      for b in wf["jobs"][JOB_CONTRACT]["steps"]))
        for can, vi_sao in (
            ("--collect-only", "nguồn duy nhất của `collected`; bỏ đi thì phép "
                               "`collected != executed` thành hằng-sai"),
            ('"skipped"', "`bad` phải cộng cả skipped, nếu không `@skip` trên "
                          "một sentinel lọt trọn"),
            ("tests <= 0", "lớp phòng thủ thứ hai cho lượt 0 ca"),
        ):
            assert can in than, "cổng hợp đồng mất %r — %s" % (can, vi_sao)

    # -- workflow shadow: cac thuoc tinh CAP JOB / CAP `on:` ----------------

    def test_shadow_khong_co_dieu_kien_va_khong_bi_paths_loc(self):
        """`if: false` trên job, hoặc thêm `paths:`, đều làm shadow im lặng biến
        mất — và hai neo cũ chỉ đọc `steps`, nên chúng vẫn xanh (đã đo).
        """
        doc = yaml.safe_load(DUONG_WF_SHADOW.read_text(encoding="utf-8"))
        job = doc["jobs"]["shadow-plan"]
        assert "if" not in job, "job shadow-plan có `if:` — nó sẽ skipped im lặng"
        assert not job.get("continue-on-error")
        khoi = _khoi_on(doc)["pull_request"]
        assert "paths" not in khoi, (
            "shadow phải chạy trên MỌI PR. Có `paths:` thì đúng những PR nó cần "
            "quan sát nhất (chỉ sửa tài liệu, chỉ sửa frontend) lại không có "
            "kế hoạch nào để đối chiếu."
        )

    def test_shadow_ghim_permissions_va_timeout(self):
        """Hai thuộc tính cấp job, không neo nào cũ nhìn tới.

        Mất `permissions` ⇒ rơi về mặc định kho (có thể là write). Mất
        `timeout-minutes` ⇒ một bước treo giữ check tới trần 6 giờ của Actions:
        không đỏ, không xanh, chỉ đứng đó.
        """
        doc = yaml.safe_load(DUONG_WF_SHADOW.read_text(encoding="utf-8"))
        assert doc.get("permissions") == {"contents": "read"}
        assert doc["jobs"]["shadow-plan"].get("timeout-minutes") == 10

    def test_ten_artifact_duoc_dung_o_buoc_DAU_TIEN(self):
        """`OUT` phải được dựng trước MỌI bước có thể đỏ.

        Đo thật: khi `OUT=` còn nằm trong bước "Tính kế hoạch", một bước fetch
        đỏ ở trên làm bước ấy bị SKIP ⇒ `OUT` không bao giờ vào `$GITHUB_ENV` ⇒
        `name: ${{ env.OUT }}` rỗng ⇒ upload đỏ với "Artifact name is not
        valid", che mất lý do thật và **không còn bằng chứng nào**.
        `if: always()` không cứu được, vì chính CÁI TÊN phụ thuộc bước đã skip.
        """
        doc = yaml.safe_load(DUONG_WF_SHADOW.read_text(encoding="utf-8"))
        buoc = doc["jobs"]["shadow-plan"]["steps"]
        co_out = [i for i, b in enumerate(buoc) if "OUT=" in str(b.get("run", ""))]
        assert co_out == [0], (
            "bước dựng `OUT=` phải là bước ĐẦU TIÊN và duy nhất, đang ở %r"
            % co_out)
        assert "uses" not in buoc[0], "bước dựng tên không được phụ thuộc action nào"

    def test_workflow_shadow_truyen_dung_duong_manifest(self):
        """Workflow phải truyền `--manifest .github/scripts/domains.yml`.

        Sai đường manifest bị hiểu như bootstrap "manifest vắng ở base" ⇒
        classifier chạy với 0 miền mà không ai báo. Nay `nap_manifest_tai` bắt
        HEAD phải tồn tại, nhưng dây nối vẫn phải được canh ở đây.
        """
        doc = yaml.safe_load(DUONG_WF_SHADOW.read_text(encoding="utf-8"))
        than = "\n".join(str(b.get("run", ""))
                         for b in doc["jobs"]["shadow-plan"]["steps"])
        assert "--manifest .github/scripts/domains.yml" in than, (
            "workflow shadow không truyền đúng đường manifest."
        )

    def test_workflow_shadow_khong_tat_kiem_dinh_danh(self):
        """CI KHÔNG được truyền `--khong-kiem-dinh-danh`.

        Cờ ấy tồn tại cho việc chạy tay ngoài ngữ cảnh merge của PR. Nó mặc
        định TẮT (tức kiểm định danh mặc định BẬT), nhưng một cờ tồn tại là một
        cờ có thể bị bật — và bật nó thì classifier lại tin ba SHA mà không
        chứng minh gì. Neo này ở cây tệp khác với workflow, nên bật cờ là một
        sửa đổi hai tệp, nhìn thấy được.

        `--head-sha` cũng bắt buộc: thiếu nó thì không có parent2 để đối chiếu.
        """
        doc = yaml.safe_load(DUONG_WF_SHADOW.read_text(encoding="utf-8"))
        than = _than_khong_comment_shell(
            "\n".join(str(b.get("run", ""))
                      for b in doc["jobs"]["shadow-plan"]["steps"]))
        assert "--khong-kiem-dinh-danh" not in than, (
            "workflow đang TẮT kiểm định danh ba SHA — kế hoạch khi ấy nói về "
            "một cặp cây chưa ai chứng minh là của PR này."
        )
        for can in ("--head-sha", "--base-sha", "--merge-sha"):
            assert can in than, "workflow không truyền %s" % can

    def test_workflow_shadow_luu_bang_chung_ke_ca_khi_do(self):
        """Lượt BLOCK mới là lượt cần điều tra nhất.

        Thiếu `if: always()` thì bước upload bị skip khi bước tính đỏ, và lượt
        đó không để lại gì ngoài log. `if-no-files-found: error` biến "không có
        chẩn đoán" thành ĐỎ thay vì bỏ qua im lặng.
        """
        doc = yaml.safe_load(DUONG_WF_SHADOW.read_text(encoding="utf-8"))
        up = [b for b in doc["jobs"]["shadow-plan"]["steps"]
              if str(b.get("uses", "")).startswith("actions/upload-artifact")]
        assert len(up) == 1, "phải có đúng một bước upload"
        assert up[0].get("if") == "always()", (
            "bước upload phải `if: always()` — lượt BLOCK cũng phải để lại bằng chứng."
        )
        assert up[0]["with"].get("if-no-files-found") == "error"
        # Tên artifact là `${{ env.OUT }}`; ba thành phần định danh nằm ở bước
        # dựng `OUT=`. Phải soi ĐÚNG chỗ đó, không soi khoá `name:`.
        dung_out = [b for b in doc["jobs"]["shadow-plan"]["steps"]
                    if "OUT=" in str(b.get("run", ""))]
        assert len(dung_out) == 1, "phải có đúng một bước dựng OUT="
        # Phải soi CHÍNH DÒNG gán, không soi cả thân bước: thân bước còn có
        # `PR_NUMBER=…`, `RUN_ID=…`, `RUN_ATTEMPT=…` ở trên, nên đổi
        # `OUT="shadow-plan.json"` vẫn làm phép tìm trên thân xanh (đã đo).
        than = "\n".join(
            d for d in _than_khong_comment_shell(str(dung_out[0]["run"])).splitlines()
            if d.lstrip().startswith("OUT=")
        )
        assert than.strip(), "không tìm thấy dòng gán `OUT=`"
        for can in ("PR_NUMBER", "RUN_ID", "RUN_ATTEMPT"):
            assert can in than, (
                "tên artifact phải chứa %r — `upload-artifact@v4` từ chối tên "
                "trùng bằng HTTP 409, nên thiếu `RUN_ATTEMPT` là mọi lượt "
                "re-run đỏ ở bước upload, không chỉ mất bằng chứng." % can
            )
        assert str(up[0]["with"].get("name", "")).strip() == "${{ env.OUT }}", (
            "tên artifact phải LÀ `${{ env.OUT }}` — một tên cố định kèm theo là "
            "va chạm 409 giữa các lượt."
        )
        assert str(up[0]["with"].get("path", "")).strip() == "${{ env.OUT }}", (
            "đường tệp upload phải trùng tên đã dựng; lệch đi thì "
            "`if-no-files-found: error` đỏ mọi lượt."
        )
        assert int(up[0]["with"].get("retention-days", 0)) == 90, (
            "`retention-days` phải là 90 — mặc định của repo có thể ngắn hơn "
            "chu kỳ backtest, bằng chứng bay trước khi được đọc."
        )

    def test_paths_van_phu_duong_dan_cua_classifier(self, wf):
        """Cổng phải NHÌN THẤY thứ nó canh.

        Thiếu `.github/scripts/**` thì một PR chỉ sửa classifier hoặc manifest
        không kích hoạt workflow — required check báo "expected, not run", PR
        không merge được, và lối thoát tự nhiên là chạm bừa một tệp khác.
        """
        paths = _khoi_on(wf)["pull_request"]["paths"]
        for can in (".github/workflows/**", ".github/scripts/**"):
            assert can in paths, (
                "bộ lọc `paths` thiếu %r — thay đổi mà hợp đồng classifier sinh "
                "ra để chặn lại chính là thay đổi khiến workflow không chạy." % can
            )


# ---------------------------------------------------------------------------
# 9. Hình dạng job gác + siêu dữ liệu phân vùng Tier 2
# ---------------------------------------------------------------------------
# Mục 1–8 canh *nội dung* cổng: selector nào chạy, ai gom kết quả, hợp đồng
# classifier có đủ sentinel không. Mục này canh *hình dạng* của chính job gác —
# những thuộc tính mà khi mất đi, cổng vẫn tồn tại, vẫn có tên, và vẫn xanh.

DUONG_WF_ADMISSION = GOC / ".github" / "workflows" / "admission-contract-check.yml"
DUONG_PR_CLASSIFY = GOC / ".github" / "scripts" / "pr_classify.py"
TEN_WF_ADMISSION = ".github/workflows/admission-contract-check.yml"
JOB_SHARD = "pytest-shard"
TRAN_PHUT_SHARD = 75
HOP_DONG_PHAN_VUNG = "tier2-rbac-security-v1"

#: ⚠️ DANH SÁCH đã sắp xếp, KHÔNG phải tập — cùng bài học với `PHAN_VUNG_CAN_TIER4`:
#: so bằng TẬP thì các nhãn `a`/`a`/`c`/`d` hay `a`/`c`/`c`/`d` vẫn cho ra tập
#: đủ ⇒ XANH GIẢ trong khi một lát bị nhân đôi và một lát biến mất khỏi cổng.
#: Cập nhật 29-11-2026 (nợ 60): `Tier 2a` chẻ thành `2a` + `2d` ⇒ từ HAI nhãn
#: `{"a", "c"}` thành BA nhãn `["a", "c", "d"]`. Nhãn `d`, KHÔNG phải `b`: `Tier 2b`
#: là lát xuất tệp, không thuộc hợp đồng này.
#: Cập nhật 16-12-2026 (nợ 75): `Tier 2c` chẻ thành `2c` + `2e` (tệp `test_az_phan_quyen.py`
#: sang lát `2e`) ⇒ từ BA nhãn thành BỐN nhãn `["a", "c", "d", "e"]`. Lại KHÔNG phải `b`.
PHAN_VUNG_CAN_TIER2 = ["a", "c", "d", "e"]

#: Tệp test nặng nhất của họ Tier 2 (55% lát 2c cũ) và nhãn lát DUY NHẤT được chứa nó từ nợ 75.
#: Ghim ý đồ CHI PHÍ của lần chẻ: các ca phân hoạch khác không thấy "az ở lại 2c còn 2e chứa
#: tệp khác" (digest xanh, nhãn đủ, không rỗng, không giao).
TEP_AZ_PHAN_QUYEN = "tests/security/test_az_phan_quyen.py"
NHAN_LEG_AZ_PHAN_QUYEN = "e"

#: SHA-256 của HỢP các lát Tier 2 (2a ∪ 2c ∪ 2d ∪ 2e), băm trên **tập đã sắp xếp**:
#:     json.dumps(sorted(set(2a) | set(2c) | set(2d) | set(2e)), separators=(",", ":"))
#: Vì băm trên HỢP chứ không trên từng lát, chuyển một selector giữa các lát
#: (2a↔2c↔2d↔2e, mọi chiều) KHÔNG đổi digest — cân lại tải là việc thường, không nên
#: bắt sửa hằng số. Nhưng bỏ / thêm / thay một selector thì đổi, và đó đúng là thứ
#: cần đỏ.
#: Cập nhật 08-09-2026 (Batch 15 lô 3): Tier 2c nhận thêm bốn selector —
#: `test_admission_document_permissions.py`, `test_auth_login_response_count.py`,
#: `test_auth_cookie_lifetime.py`, `test_socket_offboarding.py`. Đây là THÊM
#: selector nên digest phải đổi; giá trị cũ là
#: `7f43ac590c757ad83355aede6d8e88d5a6bf44a3da95caee0c6744b90a05fa78`.
#: Cập nhật 09-09-2026 (Batch 15 lô 4): Tier 2c nhận thêm BẢY selector security —
#: `test_csv_injection.py`, `test_idor_protection.py`, `test_phase2_fixes.py`,
#: `test_security_bugfixes.py`, `test_security_phase0.py`,
#: `test_socket_auth_session.py`, `test_socket_force_disconnect.py`.
#: Hai tệp còn lại của lô 4 vào **Tier 4** (`test_admission_action_routes_casbin_first.py`,
#: `test_admission_assign_officer_permission.py`) nên KHÔNG ảnh hưởng digest này —
#: digest chỉ phủ hợp 2a∪2c. Giá trị cũ là
#: `2a57b3c14d4fb5b124ca84a242d421b4fe12ba325c1e8bd974889310fe6ef2e1`.
#: Cập nhật 25-09-2026: Tier 2a nhận
#: `tests/services/test_auth_security_hardening.py`, Tier 2c nhận
#: `tests/unit/test_admission_idor_filters.py` — hai tệp trước nay ngoài mọi
#: tier. Đây là THÊM selector nên digest phải đổi; giá trị cũ là
#: `88b4096f125101ad34720356bf1eed6bec2012b016c378770a0672117629fb94`.
#: Cập nhật 03-10-2026: Tier 2c nhận `tests/security/test_az_phan_quyen.py`
#: (test âm tính phân quyền theo phạm vi — tệp mới). THÊM selector nên digest
#: phải đổi (61 → 62 selector); giá trị cũ là
#: `225f70b986cb46137c5a30606594384dd86a4aa2814e8de7d091902a28ae1e0b`.
#: Cập nhật 11-10-2026 (V3 — thông tư áp dụng theo hồ sơ): Tier 2c nhận
#: `tests/api/test_applicable_circular_endpoint.py` (tệp MỚI — quyền + IDOR +
#: version của endpoint đổi thông tư). THÊM selector nên digest phải đổi
#: (62 → 63 selector); giá trị cũ là
#: `f71ff45fb5e1fc9af90ab8c3d9925013afd1cfa3f38df0932f72cf53d6cac893`.
#: Cập nhật 28-10-2026 (F128 — cưỡng chế `password_reset_required`): Tier 2a
#: nhận `tests/security/test_password_reset_enforced.py`, Tier 2c nhận
#: `tests/security/test_password_change_socket_unit.py` (hai tệp MỚI). THÊM
#: selector nên digest phải đổi (63 → 65 selector); giá trị cũ là
#: `846230dbed53b1d5fcd35afed65eb22c288dd76b5eeae69547cad207ee27cc8e`.
#: Cập nhật 29-11-2026 (nợ 60): `Tier 2a` chẻ thành `2a` (24 selector) + `2d` (7
#: selector; `2c` vẫn 34). Chỉ CHUYỂN bảy selector từ 2a sang 2d — KHÔNG bỏ / thêm /
#: thay selector nào ⇒ digest KHÔNG ĐỔI (65 selector trước và sau). Hằng số đứng
#: nguyên chính là bằng chứng lượt chia lát không làm rơi tệp nào. Số đo + bảng chia:
#: khối "29-11-2026 — NỢ 60" trong `.github/workflows/backend-test.yml`.
#: Cập nhật 02-12-2026 (gói D lượt D1): Tier 2a nhận
#: `tests/integration/test_reset_gen_tombstone_real_redis.py` (tệp MỚI — G14, Redis THẬT,
#: phải ở lát có service redis). THÊM selector nên digest phải đổi (65 → 66 selector);
#: giá trị cũ là `bb0cbdf890169fc216d757d8ec5e366a0fa1353658f6a4f02d72373c5a9be2b7`.
#: Cập nhật 02-12-2026 (gói D lượt D2): Tier 2a nhận
#: `tests/integration/test_failure_counter_real_redis.py` (tệp MỚI — D2-1 / D2-5 đua trên Redis
#: THẬT, phải ở lát có service redis). THÊM selector nên digest phải đổi (66 → 67 selector);
#: giá trị cũ là `7edd91275be695580c588e78e0e3f3c31ae29b07c546194eaad43e40fb296753`.
#: Cập nhật 03-12-2026 (gói P3a, R124): Tier 2d nhận `tests/api/test_p3_doc_lai_duoi_khoa.py` (tệp MỚI — đọc lại dưới
#: khoá: cấp phiên / đặt lại / tự đổi mật khẩu + một vị từ "còn hoạt động"; HTTP + Postgres thật). THÊM selector nên
#: digest phải đổi (67 → 68 selector); giá trị cũ là
#: `66552638da89b1fcbdb4ec7149155a23b66149f45505b9709296bda3cefbebc2`.
#: Cập nhật 03-12-2026 (menu đồng bộ quyền lượt L1, nhánh tách từ b18b7246 — song song với P3a): Tier 2c nhận
#: `tests/api/test_menu_dong_bo_quyen_api.py` (tệp MỚI — request THẬT `GET /api/me/navigation`). Trên nhánh L1 một
#: mình: 67 → 68 selector, digest `b660be3725a77ce3abccfc53f876768eed1d3aaab3a0eb383c162f6597b479d0`.
#: Cập nhật 04-12-2026 (ghép main 07a92db3 vào L1): HỢP hai phía = 67 selector gốc + P3a + menu L1 = 69 selector;
#: giá trị cũ là `82e07a472365eebb16c7c0dcd12bde2e18da9bb41cdb23214ed9a58190751d7b` (main, 68 selector).
#: Cập nhật 04-12-2026 (dời lát): `tests/api/test_menu_dong_bo_quyen_api.py` RỜI Tier 2c sang `Tier 5n` (Tier 2c vượt
#: trần 75 phút — số đo ở chú thích trên `Tier 5n` trong workflow). BỎ selector khỏi Tier 2 (69 → 68) ⇒ digest về lại
#: đúng giá trị của main; giá trị cũ là `eda96cdb14803b997b969aaca8790c6f8125e0a78e8768fcbc5dec63729a4e59`. Tệp KHÔNG
#: rời cổng PR: nó vẫn ở đúng một lát (5n).
#: Cập nhật 16-12-2026 (nợ 75): `tests/security/test_az_phan_quyen.py` CHUYỂN từ Tier 2c sang lát mới `Tier 2e` (2c đo tới
#: 70,3 phút, az chiếm 55%). Chỉ CHUYỂN, không bỏ / thêm / thay selector nào (68 trước và sau) ⇒ digest KHÔNG ĐỔI — hằng số
#: đứng nguyên là bằng chứng lượt chẻ không làm rơi tệp nào. Số đo: khối "16-12-2026 — NỢ 75" trong `backend-test.yml`.
SHA_HOP_SELECTOR_TIER2 = (
    "82e07a472365eebb16c7c0dcd12bde2e18da9bb41cdb23214ed9a58190751d7b"
)

# --- Phân hoạch Tier 4 (SPLIT 18-09-2026) -------------------------------------
HOP_DONG_PHAN_VUNG_TIER4 = "tier4-admission-lead-v1"

#: ⚠️ DANH SÁCH, KHÔNG phải tập. Ca kiểm so danh sách đã sắp xếp với hằng số
#: này. So bằng TẬP thì ba leg nhãn `a`/`a`/`b` vẫn cho `{'a','b'}` ⇒ XANH GIẢ
#: trong khi phân hoạch đã hỏng (một lát bị nhân đôi, một lát biến mất).
PHAN_VUNG_CAN_TIER4 = ["a", "b"]

#: Khoá matrix mang cờ `--durations` cho RIÊNG hai lát Tier 4, và giá trị bắt
#: buộc của nó. Đặt qua khoá matrix chứ không nhét thẳng vào chuỗi lệnh, vì
#: `steps[].run` dùng CHUNG cho cả 10 leg — sửa thẳng ở đó là áp `--durations`
#: lên mọi tier, đúng thứ đề bài cấm.
#:
#: Vì sao phải có hợp đồng khoá ba đầu này lại: cờ chỉ ĐỔI ĐẦU RA (in 25 test
#: chậm nhất), KHÔNG đổi pass/fail. Gỡ nó đi thì mọi shard vẫn xanh, mọi ca
#: vẫn chạy, và không một phép kiểm nào của kho này thấy gì — chỉ lần sau cần
#: cân lại tải mới phát hiện số liệu đã biến mất, và khi ấy phải dựng lại chi
#: phí từ dấu thời gian log (một buổi làm việc, và phép đo suýt sai vì khối
#: `warnings summary` lọt neo). Đây đúng là loại hồi quy ÂM THẦM mà guard tồn
#: tại để bắt.
KHOA_DURATIONS_TIER4 = "pytest_extra"
GIA_TRI_DURATIONS_TIER4 = "--durations=25"

#: Biểu thức mà bước chạy pytest phải chứa ĐÚNG MỘT lần.
THAM_CHIEU_DURATIONS_TIER4 = "${{ matrix.%s }}" % KHOA_DURATIONS_TIER4

#: SHA-256 của HỢP hai lát Tier 4a ∪ Tier 4b, băm trên **danh sách đã sắp xếp
#: của tập** — cùng công thức với `SHA_HOP_SELECTOR_TIER2`, qua chung helper
#: `_digest_hop` để hai chỗ không thể trôi khỏi nhau.
#:
#: Mốc đo: 18-09-2026, ngay khi chẻ leg `Tier 4` cũ (57 tệp) làm hai lát
#: 19 + 38 cân theo CHI PHÍ ĐO ĐƯỢC.
#:
#: ⚠️ Về các con số thời gian, phải tách hai loại — bản đầu của chú thích này
#: viết "46m44 – 75m17" như một khoảng thời lượng hoàn thành, và đó là sai:
#:
#:   * LƯỢT HOÀN THÀNH (dùng dựng mô hình chi phí):
#:       13-09 05:18  28m11 · 13-09 07:01  31m50 · 15-09  51m42
#:       16-09        58m58 · 17-09        46m44
#:     Mô hình lấy trung bình hai lượt 16-09 và 17-09 vì chúng cùng tập
#:     selector với `main` (tổng pytest 3090s).
#:   * LƯỢT BỊ HUỶ: 18-09 07:53 dừng ở **75m17** vì chạm `timeout-minutes: 75`.
#:     Con số này KHÔNG phải thời lượng — nó chỉ chứng minh thời lượng thật
#:     **≥ 75m17**. Ngoại suy từ 46/57 tệp đã chạy xong của lượt ấy cho
#:     ~89,5 phút. Coi 75m17 là "đã chạy xong trong 75 phút" là đọc một lượt
#:     thất bại thành một phép đo.
#:
#: Vì băm trên HỢP, chuyển một selector từ 4a sang 4b (hay ngược lại) KHÔNG đổi
#: digest — cân lại tải là việc thường. Nhưng BỎ / THÊM / THAY một selector thì
#: đổi, và đó đúng là thứ cần đỏ.
#:
#: 🔴 Sinh lại hằng số này KHÔNG phải cách hợp lệ để gỡ một tệp khỏi cổng PR.
#: Digest đỏ nghĩa là tập selector đã đổi; việc phải làm là xem tệp nào biến
#: mất và vì sao, rồi hoặc trả nó lại, hoặc ghi rõ quyết định gỡ vào chú thích
#: này cùng giá trị digest CŨ. Chạy lại lệnh dưới rồi dán số mới vào là xoá
#: sạch bằng chứng — đúng lớp lỗ hổng mà cả tệp này sinh ra để bịt.
#:
#: Sinh lại (chạy từ gốc repo) khi CỐ Ý đổi tập selector Tier 4:
#:
#:     python - <<'EOF'
#:     import hashlib, json, yaml
#:     wf = yaml.safe_load(open(".github/workflows/backend-test.yml", encoding="utf-8"))
#:     legs = wf["jobs"]["pytest-shard"]["strategy"]["matrix"]["include"]
#:     u = sorted({t for l in legs
#:                 if l.get("partition_contract") == "tier4-admission-lead-v1"
#:                 for t in str(l["tests"]).split()})
#:     print(hashlib.sha256(json.dumps(u, separators=(",", ":")).encode()).hexdigest())
#:     EOF
SHA_HOP_SELECTOR_TIER4 = (
    "5e86f2c0990fdde4fd6905b1248ee2b3edcb978491691937e95a450bc8cdace3"
)


def _nap_pr_classify():
    """Nạp `pr_classify` — CHỈ để mượn loader YAML nghiêm ngặt của nó.

    ⚠️ `sys.modules[...] = mod` PHẢI đứng TRƯỚC `exec_module`. Module ấy dùng
    `from __future__ import annotations` + `@dataclass`, và dataclass giải chú
    thích kiểu qua `sys.modules[cls.__module__].__dict__`. Thiếu dòng ấy thì
    nạp module ném `AttributeError: 'NoneType' object has no attribute
    '__dict__'` — đã đo thật trên Python 3.12.
    """
    spec = importlib.util.spec_from_file_location(
        "_pr_classify_cho_test_visibility", DUONG_PR_CLASSIFY
    )
    assert spec and spec.loader, "không nạp được %s" % DUONG_PR_CLASSIFY
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def prc():
    return _nap_pr_classify()


def _cac_leg_phan_vung(cac_leg, hop_dong: str = HOP_DONG_PHAN_VUNG):
    """Tìm các lát của MỘT hợp đồng phân hoạch bằng SIÊU DỮ LIỆU.

    Tham số `hop_dong` có mặc định là hợp đồng Tier 2 để mọi lời gọi cũ giữ
    nguyên ngữ nghĩa; Tier 4 truyền `HOP_DONG_PHAN_VUNG_TIER4`.

    Lọc theo `partition_contract`, KHÔNG theo tên hiển thị: tên hiển thị là
    văn bản cho người đọc log, sửa chữ trong đó là việc thường, và một phép
    lọc khớp 0 leg làm mọi ca dựa trên nó chạy trên tập RỖNG — tức **xanh**.
    """
    return [l for l in cac_leg
            if str(l.get("partition_contract", "")) == hop_dong]


def _digest_hop(selectors) -> str:
    """Digest chuẩn của một HỢP selector — MỘT nguồn chuẩn cho mọi lát.

    Serialize đúng như tiền lệ Tier 2: `json.dumps` trên **danh sách đã sắp
    xếp của tập**, với `separators=(",", ":")`.

    ⚠️ `separators` là BẮT BUỘC: mặc định `json.dumps` chèn khoảng trắng sau
    dấu phẩy, đổi chuỗi đầu vào và do đó đổi digest. KHÔNG truyền
    `ensure_ascii` — selector đều ASCII thuần nên nó không đổi kết quả, thêm
    vào chỉ mời người sau tưởng nó có nghĩa.

    Tier 2 và Tier 4 dùng CHUNG hàm này. `SHA_HOP_SELECTOR_TIER2` là hằng số
    lịch sử KHÔNG đổi, nên nếu hàm này serialize lệch một byte thì ca Tier 2
    đỏ NGAY — đó là phép khoá-bằng-nhau, không phải trùng lặp.
    """
    return hashlib.sha256(
        json.dumps(sorted(set(selectors)), separators=(",", ":")).encode("utf-8")
    ).hexdigest()


class TestWorkflowAdmissionTuNhinThay:
    """Cổng phải nhìn thấy chính thứ nó canh — ở CẢ HAI sự kiện.

    `admission-contract-check.yml` từng liệt kê chính nó trong
    `pull_request.paths` mà KHÔNG có trong `push.paths`. Hệ quả đo được: sửa
    chính cổng ấy rồi merge vào `main` thì nhánh `push:main` không kích hoạt gì
    — cổng không tự kiểm lại sau khi bị sửa. Đúng hình dạng
    `ci-allowlist-tep-khong-duoc-gac`, chỉ đổi chỗ đứng.
    """

    @pytest.fixture(scope="class")
    def on_adm(self, prc):
        """Đọc bằng loader NGHIÊM NGẶT, không `safe_load`.

        `safe_load` nuốt khoá trùng: một `paths:` thứ hai dán nhầm vào cùng
        block sẽ lặng lẽ THAY THẾ cái thứ nhất, và mọi phép đếm bên dưới khi
        ấy đang đếm một danh sách không phải danh sách đang có hiệu lực.
        """
        return _khoi_on(prc.yaml.load(
            DUONG_WF_ADMISSION.read_text(encoding="utf-8"),
            Loader=prc._LoaderNghiemNgat))

    @staticmethod
    def _phai_la_danh_sach_chuoi(paths, ten_su_kien):
        """`paths` dạng SCALAR làm `str.count` xanh giả.

        GitHub đòi `paths` là danh sách chuỗi (sequence of strings). Nếu ai đó viết
        ``paths: ".github/workflows/admission-contract-check.yml"`` thì YAML
        cho một `str`, và `"…yml".count("…yml")` vẫn bằng 1 — phép đếm bên
        dưới xanh trong khi lược đồ trigger đã sai. Chặn ở KIỂU, trước khi đếm.
        """
        assert type(paths) is list, (
            "`%s.paths` phải là DANH SÁCH, nhận %s (%r). `paths` dạng scalar "
            "làm mọi phép `.count()` bên dưới xanh giả."
            % (ten_su_kien, type(paths).__name__, paths)
        )
        assert all(type(p) is str for p in paths), (
            "`%s.paths` có phần tử không phải chuỗi: %r" % (
                ten_su_kien, [p for p in paths if type(p) is not str])
        )

    def test_tu_nhin_thay_o_pull_request(self, on_adm):
        paths = on_adm["pull_request"]["paths"]
        self._phai_la_danh_sach_chuoi(paths, "pull_request")
        assert paths.count(TEN_WF_ADMISSION) == 1, (
            "`pull_request.paths` phải chứa ĐÚNG MỘT lần %r — 0 lần thì sửa "
            "cổng không kích hoạt cổng; 2 lần là dấu hiệu sao chép nhầm."
            % TEN_WF_ADMISSION
        )

    def test_tu_nhin_thay_o_push(self, on_adm):
        paths = on_adm["push"]["paths"]
        self._phai_la_danh_sach_chuoi(paths, "push")
        assert paths.count(TEN_WF_ADMISSION) == 1, (
            "`push.paths` phải chứa ĐÚNG MỘT lần %r. Đây là vế từng THIẾU: "
            "PR có, push không ⇒ bản vá cổng merge vào `main` mà cổng không "
            "chạy lại lần nào." % TEN_WF_ADMISSION
        )


class TestHinhDangJobPytestShard:
    """Hai thuộc tính mà khi mất, job vẫn còn tên và vẫn xanh."""

    @pytest.fixture(scope="class")
    def job(self, wf):
        return wf["jobs"][JOB_SHARD]

    def test_shard_ghim_tran_thoi_gian(self, job):
        """Thiếu `timeout-minutes` ⇒ job kế thừa trần MẶC ĐỊNH 360 phút.

        Một leg treo khi ấy giữ required check `pytest` suốt sáu giờ ở trạng
        thái KHÔNG đỏ cũng KHÔNG xanh — không ai bị báo, PR không merge được,
        và cách thoát tự nhiên là bấm rerun chứ không phải đọc log.

        ⚠️ Phải `type(...) is int`, KHÔNG `isinstance`: `isinstance(True, int)`
        là True, nên `timeout-minutes: true` sẽ lọt. Và YAML `"75"` có nháy cho
        `str`, cũng phải đỏ.
        """
        gia_tri = job.get("timeout-minutes")
        assert type(gia_tri) is int, (
            "`%s.timeout-minutes` phải là số nguyên THẬT, nhận %r (%s). "
            "Thiếu hẳn ⇒ trần mặc định 360 phút."
            % (JOB_SHARD, gia_tri, type(gia_tri).__name__)
        )
        assert gia_tri == TRAN_PHUT_SHARD, (
            "`%s.timeout-minutes` phải là %d, đang là %d."
            % (JOB_SHARD, TRAN_PHUT_SHARD, gia_tri)
        )

    def test_shard_khong_continue_on_error(self, job):
        """`continue-on-error` biến job đỏ thành job xanh.

        ⚠️ Phạm vi có chủ ý: ca này chỉ canh `continue-on-error`, KHÔNG canh
        `if:`. `test_khong_buoc_nao_cua_cac_job_gac_bi_vo_hieu` cố tình loại
        `pytest-shard` khỏi phép cấm `if:` vì các leg matrix có
        `if: matrix.<cờ>` theo thiết kế. Hai ca vì thế không mâu thuẫn nhau.
        """
        assert not job.get("continue-on-error"), (
            "job %r bật `continue-on-error` ở CẤP JOB — mọi shard đỏ sẽ được "
            "báo là thành công." % JOB_SHARD
        )
        for buoc in job.get("steps", []):
            assert not buoc.get("continue-on-error"), (
                "bước %r của %r bật `continue-on-error`."
                % (buoc.get("name") or buoc.get("uses"), JOB_SHARD)
            )


class TestTenLegMatrixDuyNhat:
    """Tên leg đi thẳng vào tên check `pytest shard — ${{ matrix.tier }}`.

    Hai leg trùng tên sinh hai ô check không phân biệt được trên GitHub, và
    `_tier_cua` trả leg KHỚP ĐẦU TIÊN — nên bất biến "hai neo ở HAI tier khác
    nhau" mất nghĩa mà vẫn xanh. So sau NFKC + casefold vì `Tier 2A` và
    `Tier 2a` là hai chuỗi khác nhau với Python nhưng là cùng một thứ với mắt
    người đọc log.

    ⚠️ Khoảng trắng cũng phải chuẩn hoá. `"Tier 2a — X "` và `"Tier 2a — X"`
    khác nhau với `==`, mà trên GitHub là hai ô check TRÔNG y hệt nhau —
    người đọc log không có cách nào phân biệt. Chuẩn hoá bằng
    `" ".join(s.split())` để gộp cả khoảng trắng đầu/cuối lẫn khoảng trắng
    nội bộ dư.
    """

    def test_moi_ten_leg_khac_rong(self, cac_leg):
        for leg in cac_leg:
            ten = leg.get("tier")
            assert isinstance(ten, str) and ten.strip(), (
                "leg có `tier` rỗng hoặc không phải chuỗi: %r" % (ten,))
            assert ten == ten.strip(), (
                "tên leg có khoảng trắng thừa ở đầu/cuối: %r. Nó vô hình trên "
                "giao diện check nhưng làm mọi phép so tên trượt." % (ten,))

    def test_ten_leg_duy_nhat_sau_chuan_hoa(self, cac_leg):
        chuan = [" ".join(unicodedata.normalize("NFKC", str(l["tier"])).split())
                 .casefold()
                 for l in cac_leg]
        trung = sorted({t for t in chuan if chuan.count(t) > 1})
        assert not trung, (
            "tên leg TRÙNG sau NFKC + gộp khoảng trắng + casefold: %s — "
            "GitHub sẽ dựng hai check trông y hệt nhau và `_tier_cua` chỉ "
            "thấy cái đầu." % trung)


class TestSelectorThatDiQuaGuard:
    """Workflow THẬT phải đi lọt guard, không chỉ YAML tự chế.

    `TestSelectorTrungLapVaChongLan` chạy `phan_tich_selector` trên ba dòng
    YAML viết tay — nó chứng minh guard BẮT được lỗi, không chứng minh rằng
    `backend-test.yml` hiện tại còn qua được guard ấy. Hai điều khác nhau, và
    chỉ điều thứ hai mới hỏng khi ai đó sửa ma trận.
    """

    def test_workflow_that_qua_duoc_phan_tich_selector(self, guard):
        whole, nodeid = guard.phan_tich_selector(
            DUONG_WF.read_text(encoding="utf-8"))
        assert whole, "guard trả tập whole-file RỖNG — ma trận không còn selector nào"
        tong = len(whole) + sum(len(v) for v in nodeid.values())
        assert tong > 0
        # KHÔNG ghim 226/207: chúng là số ĐỘNG. Thứ cần khoá là "guard không
        # ném ngoại lệ và không trả tập rỗng".

    def test_guard_thay_dung_tap_tep_ma_fixture_thay(self, guard, cac_leg):
        """Buộc hai đường đọc ma trận phải đồng ý với nhau.

        `guard.phan_tich_selector` và fixture `cac_leg` là hai bản đọc độc lập
        của cùng một khối `matrix.include`. Nếu chúng lệch nhau thì một trong
        hai đang nhìn nhầm chỗ, và mọi phép kiểm dựa trên bản kia đều vô nghĩa.
        """
        whole, nodeid = guard.phan_tich_selector(
            DUONG_WF.read_text(encoding="utf-8"))
        tu_fixture = {x for leg in cac_leg for x in str(leg.get("tests", "")).split()}
        tu_guard = set(whole) | {x for v in nodeid.values() for x in v}
        assert tu_guard == tu_fixture, (
            "guard và fixture bất đồng: chỉ guard thấy %s; chỉ fixture thấy %s"
            % (sorted(tu_guard - tu_fixture)[:3], sorted(tu_fixture - tu_guard)[:3]))


class TestYamlThoQuaLoaderNghiemNgat:
    """`safe_load` NUỐT khoá trùng — im lặng giữ giá trị CUỐI.

    Đo thật: `yaml.safe_load("jobs:\\n  a:\\n    x: 1\\n    x: 2\\n")` trả
    `{'jobs': {'a': {'x': 2}}}`, không cảnh báo gì. Nghĩa là một `tests:` thứ
    hai dán nhầm vào cùng một leg sẽ lặng lẽ thay thế cái thứ nhất, và mọi
    phép kiểm đọc qua `safe_load` đều mù. Loader nghiêm ngặt của classifier
    từ chối ca đó, nên workflow phải qua được NÓ.
    """

    def test_backend_test_yml_qua_duoc_loader_nghiem_ngat(self, prc):
        prc.yaml.load(DUONG_WF.read_text(encoding="utf-8"),
                      Loader=prc._LoaderNghiemNgat)

    def test_loader_that_su_tu_choi_khoa_trung(self, prc):
        """Đối chứng: nếu loader không từ chối gì thì ca trên vô nghĩa."""
        with pytest.raises(prc.LoiManifest):
            prc.yaml.load("jobs:\n  a:\n    x: 1\n    x: 2\n",
                          Loader=prc._LoaderNghiemNgat)


class TestPhanVungTier2TheoSieuDuLieu:
    """Hợp đồng phân hoạch `tier2-rbac-security-v1` — BỐN lát `a` / `c` / `d` / `e`.

    Tìm các lát bằng SIÊU DỮ LIỆU, không bằng tên hiển thị. Tên hiển thị là văn
    bản cho người đọc log — đổi chữ trong đó là việc thường. Ghim phép kiểm vào
    tên hiển thị thì một lần sửa mô tả làm phép lọc khớp 0 leg, và một phép kiểm
    chạy trên tập rỗng thì **xanh**. Siêu dữ liệu `partition_contract` /
    `partition_part` tồn tại chỉ để máy tìm.

    Chia lần hai 29-11-2026 (nợ 60): lát `Tier 2a` đo 56', 58', 74'52" rồi lượt
    1 của run 46256750659 bị HUỶ ở trần `timeout-minutes: 75` (99%, 0 đỏ), nên
    được chẻ thành `2a` + `2d`. Lớp này đổi từ HAI lát sang BA lát theo đúng khuôn
    của `TestPhanVungTier4TheoSieuDuLieu`: MỖI CA MỘT BẤT BIẾN (gộp lại thì lúc đỏ
    không ai biết đỏ vì gì), so DANH SÁCH chứ không so TẬP, và thêm hai ca mà bản
    hai-lát chưa có — lát không rỗng, và kiểm "giao nhau" tách riêng. Bản cũ nhét
    kiểm giao nhau vào CHUNG ca digest (hai bất biến một ca); ca digest tự nó không
    thấy một selector nằm ở HAI lát vì băm trên HỢP đã sắp xếp nuốt trùng lặp.

    ⚠️ Phân công CÓ CHỦ Ý: ba ca (không rỗng, giao rỗng, digest) đều
    **vacuous nếu `legs` rỗng** — tập rỗng thoả mọi lượng từ phổ quát. Tính
    KHÔNG-RỖNG của hợp đồng do `test_dung_bon_leg_mang_hop_dong` gác, và chỉ nó.
    Đừng gỡ ca ấy vì "nó chỉ đếm": gỡ nó là ba ca kia im lặng biến thành vô
    nghĩa mà vẫn xanh.

    Chia lần ba 16-12-2026 (nợ 75): lát `Tier 2c` đo 53,9' · 66,5' · 70,3' cùng nội dung (702 ca) rồi bị HUỶ ở
    trần 75' hai lần, `test_az_phan_quyen.py` một mình 55% lát ⇒ tệp ấy sang lát `2e`. Lớp này đổi từ BA lát sang
    BỐN lát (`test_dung_bon_leg_mang_hop_dong`, `test_partition_part_dung_a_c_d_e`) và thêm MỘT ca ghim ý đồ chi phí
    (`test_az_chi_o_leg_e`) — các ca phân hoạch khác không phân biệt được "az ở 2e" với "az ở 2c còn 2e chứa tệp
    khác" (digest xanh vì hợp không đổi; nhãn đủ; không rỗng; không giao).
    """

    def _legs(self, cac_leg):
        return _cac_leg_phan_vung(cac_leg)

    def _theo_phan(self, cac_leg):
        """Danh sách `(nhãn, selector)` — **KHÔNG** phải dict theo nhãn.

        Dict `{part: tests}` chỉ giữ leg CUỐI khi hai leg trùng nhãn, nên nó
        NUỐT đúng ca hỏng mà `test_cac_phan_giao_rong` sinh ra để bắt. (Bản
        hai-lát cũ của lớp này đúng là dùng dict `{part: tests}`.)
        """
        return [(str(l.get("partition_part", "")), str(l.get("tests", "")).split())
                for l in self._legs(cac_leg)]

    def test_dung_bon_leg_mang_hop_dong(self, cac_leg):
        """Bất biến 1: đúng BỐN leg mang hợp đồng — không ba, không năm.

        Ca này cũng là thứ DUY NHẤT chặn `legs` rỗng cho ba ca (không rỗng, giao rỗng, digest) của lớp.
        """
        legs = self._legs(cac_leg)
        can = len(PHAN_VUNG_CAN_TIER2)
        assert len(legs) == can, (
            "phải có ĐÚNG %d leg mang `partition_contract: %s`, thấy %d — gỡ "
            "khỏi một lát, hoặc gắn cho lát thứ năm, đều làm hợp đồng phân "
            "hoạch mất nghĩa." % (can, HOP_DONG_PHAN_VUNG, len(legs)))

    def test_partition_part_dung_a_c_d_e(self, cac_leg):
        """Bất biến 2: nhãn phân vùng là đúng DANH SÁCH ['a', 'c', 'd', 'e'].

        So DANH SÁCH đã sắp xếp, **không** so TẬP: hai leg cùng nhãn `c` cho tập
        `{'a','c','d'}` (nhãn `e` quên đổi khi chép lát) — một lát bị nhân đôi
        (chạy hai lần, tốn gấp đôi) và một lát biến mất khỏi cổng, mà phép so
        tập không thấy.
        """
        phan = sorted(str(l.get("partition_part", "")) for l in self._legs(cac_leg))
        assert phan == PHAN_VUNG_CAN_TIER2, (
            "`partition_part` phải là đúng danh sách %r, thấy %r"
            % (PHAN_VUNG_CAN_TIER2, phan))

    def test_moi_phan_khong_rong(self, cac_leg):
        """Bất biến 3: không lát nào rỗng.

        Lát rỗng KHÔNG "chạy 0 ca": `pytest.ini` khai `testpaths = tests`, nên
        lệnh shard tụt thành `python -m pytest -q --tb=short --timeout=60` và
        pytest tự KHÁM PHÁ TOÀN BỘ cây test (đo 18-09-2026 ở lớp Tier 4:
        10.060 ca). Quan trọng với Tier 2 ngay sau lượt chẻ: dồn hết selector
        của `2d` về `2a` giữ nguyên digest, nhãn và số leg — chỉ ca này đỏ.
        """
        for nhan, sel in self._theo_phan(cac_leg):
            assert sel, (
                "lát Tier 2%s RỖNG. Lệnh shard sẽ không còn selector nào, và vì "
                "`pytest.ini` khai `testpaths = tests`, pytest KHÔNG chạy 0 ca — "
                "nó khám phá toàn bộ cây test (đo 18-09-2026: 10.060 ca): vỡ cô "
                "lập shard và gần như chắc chắn vượt trần 75 phút." % nhan)

    def test_cac_phan_giao_rong(self, cac_leg):
        """Bất biến 4: các lát KHÔNG giao nhau.

        Một selector ở hai lát nghĩa là tệp chạy hai lần — tốn gấp đôi mà không
        thêm phủ, và digest của HỢP không thấy (băm trên tập đã sắp xếp nuốt
        trùng lặp), nên đây là ca DUY NHẤT bắt được nó.
        """
        thay = {}
        for nhan, sel in self._theo_phan(cac_leg):
            for s in sel:
                if s in thay:
                    assert False, (
                        "selector %s xuất hiện ở CẢ lát %s lẫn lát %s — các lát "
                        "phải rời nhau" % (s, thay[s], nhan))
                thay[s] = nhan

    def test_hop_cac_phan_dung_digest(self, cac_leg):
        """Bất biến 5: HỢP các lát khớp digest đã ghim.

        Digest băm trên HỢP đã sắp xếp ⇒ chuyển selector giữa 2a/2c/2d/2e KHÔNG đổi
        (cân tải là việc thường); bỏ/thêm/thay một selector thì đổi.

        Sinh lại khi cố ý đổi tập selector Tier 2:

            python - <<'EOF'
            import hashlib, json, yaml
            wf = yaml.safe_load(open(".github/workflows/backend-test.yml", encoding="utf-8"))
            legs = wf["jobs"]["pytest-shard"]["strategy"]["matrix"]["include"]
            u = sorted({t for l in legs
                        if l.get("partition_contract") == "tier2-rbac-security-v1"
                        for t in str(l["tests"]).split()})
            print(hashlib.sha256(json.dumps(u, separators=(",", ":")).encode()).hexdigest())
            EOF

        🔴 Sinh lại hằng số KHÔNG phải cách hợp lệ để gỡ một tệp khỏi cổng PR
        (xem chú thích của `SHA_HOP_SELECTOR_TIER4`): digest đỏ nghĩa là tập
        selector đã đổi — xem tệp nào biến mất và vì sao, rồi trả nó lại hoặc ghi
        quyết định gỡ cùng digest CŨ vào chú thích hằng số.
        """
        hop = sorted({s for _, sel in self._theo_phan(cac_leg) for s in sel})
        assert hop, "hợp các lát Tier 2 RỖNG — mọi phép băm sau đây sẽ vô nghĩa"
        # Dùng CHUNG `_digest_hop` với Tier 4 — `SHA_HOP_SELECTOR_TIER2` là
        # hằng số lịch sử không đổi, nên ca này khoá luôn cách serialize của
        # helper: helper trôi một byte là đỏ ở đây trước.
        bam = _digest_hop(hop)
        assert bam == SHA_HOP_SELECTOR_TIER2, (
            "tập selector Tier 2 đã đổi: digest %s, cần %s (%d selector). "
            "Bỏ/thêm/thay một selector là đổi; chuyển giữa 2a, 2c, 2d và 2e thì "
            "KHÔNG. Sinh lại hằng số KHÔNG phải cách hợp lệ để gỡ một tệp khỏi "
            "cổng." % (bam, SHA_HOP_SELECTOR_TIER2, len(hop)))

    def test_az_chi_o_leg_e(self, cac_leg):
        """Bất biến 6: `test_az_phan_quyen.py` ở ĐÚNG lát `e` — thuộc `e` và KHÔNG thuộc `c` (nợ 75).

        Ghim ý đồ CHI PHÍ của lần chẻ 16-12-2026: az một mình 55% lát 2c cũ (38,4' trên 70,3'). Các ca còn lại của
        lớp KHÔNG thấy lỗi "đẩy nhầm tệp": đưa tệp phí sang `e` và để az ở `c` vẫn cho hợp không đổi (digest xanh),
        đủ nhãn, không lát rỗng, không giao — đúng một ca này đỏ. Cũng đỏ khi az bị gỡ khỏi `e` (về `c`, hay sang lát
        khác như `a`/`d`) để lần dọn sau âm thầm gộp lại. Hai lát cùng chứa az (ra `['c', 'e']`) cũng đỏ ở đây, dù
        `test_cac_phan_giao_rong` đã bắt trước.

        Tìm lát bằng SIÊU DỮ LIỆU `partition_part` (qua `_theo_phan`), KHÔNG bằng tên hiển thị `Tier 2e — …`. Đòi
        selector WHOLE-FILE: `…az_phan_quyen.py::TestX` (chỉ một lớp của 174 ca) không khớp ⇒ đỏ chứ không lặng lẽ
        bỏ phần lớn ca. Không vacuous khi `legs` rỗng: danh sách `[]` ≠ `['e']`.
        """
        o_nhan = [nhan for nhan, sel in self._theo_phan(cac_leg) if TEP_AZ_PHAN_QUYEN in sel]
        assert o_nhan == [NHAN_LEG_AZ_PHAN_QUYEN], (
            "%s phải là selector WHOLE-FILE ở ĐÚNG MỘT lát Tier 2 và lát đó phải mang `partition_part: %s`; "
            "thấy ở các lát mang nhãn %r. az một mình ~55%% lát 2c cũ: ở lại `c` hay về `a`/`d` là kéo cổng PR "
            "trở lại ~70 phút." % (TEP_AZ_PHAN_QUYEN, NHAN_LEG_AZ_PHAN_QUYEN, o_nhan))


class TestPhanVungTier4TheoSieuDuLieu:
    """Hợp đồng phân hoạch `tier4-admission-lead-v1` — leg Tier 4 chẻ 18-09.

    Tìm lát bằng `partition_contract`, **KHÔNG bằng tên hiển thị**. Tên hiển
    thị là văn bản cho người đọc log; ghim phép kiểm vào nó thì một lần sửa mô
    tả làm phép lọc khớp 0 leg, và phép kiểm chạy trên tập rỗng thì **xanh**.

    ⚠️ Phân công CÓ CHỦ Ý giữa các ca: bốn ca cuối (giao rỗng, digest, whole-
    file, tệp có thật) đều **vacuous nếu `legs4` rỗng** — tập rỗng thoả mọi
    lượng từ phổ quát. Tính KHÔNG-RỖNG do `test_dung_hai_leg_mang_hop_dong`
    gác, và chỉ nó. Đừng gỡ ca ấy vì "nó chỉ đếm": gỡ nó là bốn ca kia im
    lặng biến thành vô nghĩa mà vẫn xanh.

    Mỗi ca canh ĐÚNG MỘT bất biến. Gộp lại thì lúc đỏ không ai biết đỏ vì gì.
    """

    def _legs4(self, cac_leg):
        return _cac_leg_phan_vung(cac_leg, HOP_DONG_PHAN_VUNG_TIER4)

    def _theo_phan(self, cac_leg):
        """Danh sách `(nhãn, selector)` — **KHÔNG** phải dict theo nhãn.

        Dict `{part: tests}` chỉ giữ leg CUỐI khi hai leg trùng nhãn, nên nó
        NUỐT đúng ca hỏng mà `test_cac_phan_giao_rong` sinh ra để bắt.
        """
        return [(str(l.get("partition_part", "")), str(l.get("tests", "")).split())
                for l in self._legs4(cac_leg)]

    def test_dung_hai_leg_mang_hop_dong(self, cac_leg):
        """Bất biến 1: đúng HAI leg mang hợp đồng — không một, không ba.

        Ca này cũng là thứ DUY NHẤT chặn `legs4` rỗng cho bốn ca cuối lớp.
        """
        legs = self._legs4(cac_leg)
        assert len(legs) == 2, (
            "phải có ĐÚNG HAI leg mang `partition_contract: %s`, thấy %d — gỡ "
            "khỏi một lát, hoặc gắn cho lát thứ ba, đều làm hợp đồng phân hoạch "
            "mất nghĩa." % (HOP_DONG_PHAN_VUNG_TIER4, len(legs)))

    def test_partition_part_dung_a_va_b(self, cac_leg):
        """Bất biến 2: nhãn phân vùng là đúng DANH SÁCH ['a', 'b'].

        So DANH SÁCH đã sắp xếp, **không** so TẬP. Ba leg nhãn `a`/`a`/`b` cho
        tập `{'a','b'}` ⇒ so tập là **XANH GIẢ** trong khi phân hoạch đã hỏng:
        một lát bị nhân đôi (chạy hai lần) và một lát biến mất khỏi cổng.
        """
        phan = sorted(str(l.get("partition_part", "")) for l in self._legs4(cac_leg))
        assert phan == PHAN_VUNG_CAN_TIER4, (
            "`partition_part` phải là đúng danh sách %r, thấy %r"
            % (PHAN_VUNG_CAN_TIER4, phan))

    def test_moi_phan_khong_rong(self, cac_leg):
        """Bất biến 3: không lát nào rỗng.

        ⚠️ Bản đầu của docstring này ghi "pytest không có đối số ⇒ chạy 0 ca,
        exit 0". SAI, và sai theo hướng làm người đọc yên tâm nhầm. `pytest.ini`
        khai ``testpaths = tests``, nên một lát rỗng khiến lệnh shard tụt thành
        ``python -m pytest -q --tb=short --timeout=60`` và pytest tự KHÁM PHÁ
        TOÀN BỘ cây test. Đo thật trên chính cây này (18-09-2026):

            python -m pytest -q -q --collect-only   ⇒   10060 tests collected

        Tức lát rỗng không "xanh rỗng" mà chạy **10.060 ca** — gấp 8 lần cả
        Tier 4 cũ (1.247). Ba hậu quả, không cái nào là "vô hại":

        * vỡ cô lập — shard ấy nuốt luôn phần việc của mọi tier khác, nên
          "Tier 4a xanh" không còn nói lên điều gì về 19 tệp nó phải gác;
        * gần như chắc chắn vượt trần ``timeout-minutes: 75`` rồi bị huỷ, và
          một job bị huỷ KHÔNG cho biết thời lượng thật (xem chú thích của
          ``SHA_HOP_SELECTOR_TIER4`` về mốc 75m17);
        * hai lát cùng rỗng thì cùng chạy toàn cây trên hai Postgres riêng —
          các tệp này ``DROP/CREATE`` schema nên đó là hai lượt đua nhau.

        Guard vẫn đúng chỗ và vẫn cần; chỉ LÝ DO trước đây là bịa.
        """
        for nhan, sel in self._theo_phan(cac_leg):
            assert sel, (
                "lát Tier 4%s RỖNG. Lệnh shard sẽ không còn selector nào, và vì "
                "`pytest.ini` khai `testpaths = tests`, pytest KHÔNG chạy 0 ca — "
                "nó khám phá toàn bộ cây test (đo 18-09-2026: 10.060 ca). Hậu "
                "quả là vỡ cô lập shard và gần như chắc chắn vượt trần 75 phút, "
                "chứ không phải một lượt xanh rỗng." % nhan)

    def test_cac_phan_giao_rong(self, cac_leg):
        """Bất biến 4: hai lát KHÔNG giao nhau.

        Giao khác rỗng nghĩa là một tệp chạy hai lần — tốn gấp đôi mà không
        thêm phủ, và làm digest của HỢP che mất việc tệp khác đã biến mất.
        """
        cap = self._theo_phan(cac_leg)
        thay = {}
        for nhan, sel in cap:
            for s in sel:
                if s in thay:
                    assert False, (
                        "selector %s xuất hiện ở CẢ lát %s lẫn lát %s — hai lát "
                        "phải rời nhau" % (s, thay[s], nhan))
                thay[s] = nhan

    def test_hop_cac_phan_dung_digest(self, cac_leg):
        """Bất biến 5: HỢP các lát khớp digest đã ghim.

        Băm trên HỢP ⇒ chuyển selector 4a↔4b không đổi digest (cân tải là việc
        thường); bỏ/thêm/thay một selector thì đổi.
        """
        hop = sorted({s for _, sel in self._theo_phan(cac_leg) for s in sel})
        assert hop, "hợp các lát Tier 4 RỖNG — mọi phép băm sau đây sẽ vô nghĩa"
        bam = _digest_hop(hop)
        assert bam == SHA_HOP_SELECTOR_TIER4, (
            "tập selector Tier 4 đã đổi: digest %s, cần %s (%d selector). "
            "Bỏ/thêm/thay một selector là đổi; chuyển giữa 4a và 4b thì KHÔNG. "
            "Sinh lại hằng số KHÔNG phải cách hợp lệ để gỡ một tệp khỏi cổng."
            % (bam, SHA_HOP_SELECTOR_TIER4, len(hop)))

    def test_moi_selector_la_whole_file(self, cac_leg):
        """Bất biến 6: mọi selector là WHOLE-FILE, không `::node`.

        Chọn theo node là cách một ca mới thêm vào lớp/tệp sẽ im lặng không
        được chạy mà required check vẫn xanh.
        """
        theo_node = sorted(s for _, sel in self._theo_phan(cac_leg)
                           for s in sel if "::" in s)
        assert not theo_node, (
            "lát Tier 4 phải ghim whole-file; thấy selector theo node: %s"
            % theo_node)

    def test_moi_selector_tro_toi_tep_co_that(self, cac_leg):
        """Bất biến 7: mọi selector trỏ tới tệp CÓ THẬT trên đĩa.

        Selector trỏ tệp đã đổi tên / đã xoá làm pytest thoát 4 (usage error)
        — nhưng chỉ khi leg ấy thật sự chạy. Bắt ở đây thì thấy ngay tên nào.
        Cắt ở `::` TRƯỚC khi `is_file()` để ca này không đỏ lây khi ai đó thêm
        selector theo node — bất biến ấy đã có ca riêng ở trên.
        """
        thieu = sorted(s for _, sel in self._theo_phan(cac_leg) for s in sel
                       if not (GOC_BE / s.split("::", 1)[0]).is_file())
        assert not thieu, (
            "selector Tier 4 trỏ tới tệp không tồn tại dưới %s: %s"
            % (GOC_BE, thieu))


class TestHopDongDurationsTier4:
    """`--durations=25` phải ở ĐÚNG hai lát Tier 4, và bước chạy phải dùng nó.

    Cờ này là **thiết bị đo**, không phải phép kiểm: nó chỉ thêm 25 dòng vào
    log. Gỡ nó ra thì 1.247 ca vẫn chạy, mọi shard vẫn xanh, required check
    vẫn xanh — không gì trong kho này đỏ. Nghĩa là nếu không có lớp guard ở
    đây thì nó sẽ biến mất trong một lần dọn dẹp vô danh nào đó, và lần sau
    cần cân lại tải thì lại phải dựng chi phí từ dấu thời gian log.

    Bốn bất biến, MỖI CÁI MỘT CA (gộp lại thì lúc đỏ không biết đỏ vì gì):

    ====================================  ================================
    ca                                     bất biến
    ====================================  ================================
    test_dung_hai_leg_khai_durations       đúng HAI leg khai khoá
    test_hai_leg_khai_dung_la_tier4        và đó đúng là hai lát Tier 4
    test_gia_tri_durations_dung            giá trị đúng `--durations=25`
    test_buoc_chay_dung_tham_chieu_mot_lan bước pytest tham chiếu ĐÚNG 1 lần
    ====================================  ================================

    Ca 1 và ca 2 tách nhau có chủ ý: "có đúng hai leg khai" và "hai leg ấy
    chính là Tier 4a/4b" là hai mệnh đề khác nhau. Chuyển cờ từ Tier 4a sang
    Tier 1 giữ nguyên số đếm là 2 — chỉ ca 2 thấy.
    """

    @staticmethod
    def _leg_co_khoa(cac_leg):
        return [l for l in cac_leg if KHOA_DURATIONS_TIER4 in l]

    def test_dung_hai_leg_khai_durations(self, cac_leg):
        co = self._leg_co_khoa(cac_leg)
        assert len(co) == 2, (
            "phải có ĐÚNG HAI leg khai `%s`, thấy %d: %s. Thiếu một leg ⇒ lần "
            "đo sau chỉ thấy nửa bức tranh và việc cân lại tải sẽ lệch; thừa "
            "một leg ⇒ cờ đã rò sang tier khác."
            % (KHOA_DURATIONS_TIER4, len(co),
               [str(l.get("tier", "")) for l in co]))

    def test_hai_leg_khai_dung_la_tier4(self, cac_leg):
        """Đếm đúng 2 KHÔNG đủ — phải đúng HAI LÁT NÀO.

        Gỡ cờ khỏi Tier 4a rồi gắn vào Tier 1 vẫn cho tổng 2. Ca này là ca
        duy nhất phân biệt được.
        """
        sai = sorted(str(l.get("tier", "")) for l in self._leg_co_khoa(cac_leg)
                     if l.get("partition_contract") != HOP_DONG_PHAN_VUNG_TIER4)
        assert not sai, (
            "leg KHÔNG thuộc hợp đồng %r mà vẫn khai `%s`: %s — cờ đã rò sang "
            "tier khác, đúng thứ 'không vô tình áp sai sang lát khác' cấm."
            % (HOP_DONG_PHAN_VUNG_TIER4, KHOA_DURATIONS_TIER4, sai))

    def test_gia_tri_durations_dung(self, cac_leg):
        lech = sorted(
            (str(l.get("tier", "")), str(l.get(KHOA_DURATIONS_TIER4)))
            for l in self._leg_co_khoa(cac_leg)
            if str(l.get(KHOA_DURATIONS_TIER4)) != GIA_TRI_DURATIONS_TIER4)
        assert not lech, (
            "`%s` phải đúng %r, thấy %s. Một giá trị khác (ví dụ `--durations=0`, "
            "in MỌI thời lượng) vẫn 'có cờ' nên phép đếm ở ca trên vẫn xanh."
            % (KHOA_DURATIONS_TIER4, GIA_TRI_DURATIONS_TIER4, lech))

    def test_buoc_chay_dung_tham_chieu_mot_lan(self, wf):
        """Cờ khai ở matrix mà bước chạy không đọc thì nó là trang trí.

        Đọc CẤU TRÚC `steps[].run`, không đọc toàn tệp: một comment còn giữ
        chuỗi `${{ matrix.pytest_extra }}` ở đâu đó sẽ làm phép tìm trên toàn
        tệp xanh giả — cùng bài học đã ghi ở `test_job_goi_dung_tep_test_classifier`.
        """
        chay = [str(s.get("run", "")) for s in wf["jobs"]["pytest-shard"]["steps"]
                if "matrix.tests" in str(s.get("run", ""))]
        assert len(chay) == 1, (
            "phải có ĐÚNG MỘT bước chạy pytest theo `matrix.tests`, thấy %d"
            % len(chay))
        dem = chay[0].count(THAM_CHIEU_DURATIONS_TIER4)
        assert dem == 1, (
            "bước chạy pytest phải tham chiếu %r ĐÚNG MỘT lần, thấy %d. Bằng 0 "
            "⇒ khoá matrix chỉ là trang trí, hai lát khai cờ mà log vẫn không "
            "có bảng durations, và KHÔNG ca nào khác trong kho đỏ vì việc đó. "
            "Lớn hơn 1 ⇒ cờ bị nhân đôi trên dòng lệnh."
            % (THAM_CHIEU_DURATIONS_TIER4, dem))


class TestNeoCheoDeployClassifier:
    """Tệp hợp đồng deploy không thể tự canh selector và dây nối của chính nó.

    Neo nằm ở tệp Tier 5 này: gỡ BẤT KỲ tệp nào trong ba hợp đồng deploy
    (``ghim_sha``, ``startup_gates``, ``atomic_writers``) khỏi matrix, tách
    chúng sang hai leg, hoặc tháo bước kiểm skip-directive khỏi required
    ``classifier-contract``, đều phải làm một ca độc lập còn chạy chuyển đỏ.
    """

    TEP_HOP_DONG_DEPLOY = "tests/unit/test_deploy_ghim_sha.py"
    TEP_ATOMIC_WRITERS = "tests/unit/test_deploy_atomic_writers.py"
    #: BA tệp — không phải hai. Bản trước tuyên bố "ba" trong docstring mà
    #: phép so chỉ chạm HAI: chuyển `test_deploy_startup_gates.py` sang leg
    #: khác thì neo vẫn PASS. Danh sách này là thứ phép so thật sự đọc.
    TEP_DEPLOY_CUNG_LEG = (
        "tests/unit/test_deploy_ghim_sha.py",
        "tests/unit/test_deploy_startup_gates.py",
        "tests/unit/test_deploy_atomic_writers.py",
    )
    SCRIPT_DEPLOY = ".github/scripts/deploy_change_classifier.py"

    def test_hop_dong_deploy_con_la_whole_file_trong_pr_gate(self, cac_leg):
        assert self.TEP_HOP_DONG_DEPLOY in _selector_whole_file(cac_leg), (
            "%s phải còn là whole-file selector; nếu gỡ nó thì chính các hợp "
            "đồng deploy ngừng chạy mà không ai báo đỏ." % self.TEP_HOP_DONG_DEPLOY
        )

    def test_atomic_writers_con_la_whole_file_trong_pr_gate(self, cac_leg):
        """56 ca cổng ghi nguyên tử phải nằm TRONG MATRIX, không chỉ trong kho.

        Workflow chạy một DANH SÁCH SELECTOR TƯỜNG MINH. Tệp test không có tên
        trong leg nào thì KHÔNG shard nào chạy nó, mà required check vẫn XANH —
        đúng lớp lỗi đã đo 316/567 tệp đang nằm ngoài mọi tier (đo lại
        21-09-2026: universe 567 tệp test, matrix phủ 251).
        """
        assert self.TEP_ATOMIC_WRITERS in _selector_whole_file(cac_leg), (
            "%s phải còn là whole-file selector trong matrix `pytest-shard`; gỡ "
            "nó ra thì toàn bộ hợp đồng ghi nguyên tử của `deploy.sh` ngừng chạy "
            "mà không ca nào báo đỏ." % self.TEP_ATOMIC_WRITERS
        )

    def test_ba_hop_dong_deploy_o_cung_mot_leg(self, cac_leg):
        """CẢ BA tệp hợp đồng deploy phải ở CÙNG một leg.

        ⚠️ Lý do KHÔNG phải "lát khác có thể không required" — đó là một diễn
        giải SAI: job `pytest` gom kết quả của TOÀN BỘ matrix
        (`needs.pytest-shard.result`), nên mọi leg đều nằm trong required check.

        Lý do thật: ba tệp deploy dùng CHUNG một lớp mô phỏng ngữ cảnh (root +
        `root:root`, xem `_viet_shim_ngu_canh`). Mọi thiết lập ở cấp leg —
        `pytest_extra`, timeout, và bất kỳ thay đổi môi trường nào về sau —
        phải áp cho cả ba cùng lúc. Tách chúng ra phải là một quyết định có ý
        thức, không phải một lần sửa tay lặng lẽ.

        KHÔNG ghim chuỗi "Tier 5 — …": ghim nhãn bằng chữ sẽ đỏ oan chỉ vì một
        lần đổi tên. Phép so là "ba giá trị BẰNG NHAU", nên nó sống sót qua
        đổi nhãn mà vẫn bắt được việc tách lát.

        Ca này cũng bắt luôn việc GỠ HẲN một trong ba, hoặc đổi selector của nó
        thành node-id: `_tier_cua` trả `None` ⇒ ba giá trị hết bằng nhau.
        """
        tier = {t: _tier_cua(cac_leg, t) for t in self.TEP_DEPLOY_CUNG_LEG}
        assert len(set(tier.values())) == 1, (
            "ba hợp đồng deploy KHÔNG còn ở cùng một leg: %r — một thiết lập cấp "
            "leg sẽ chỉ áp cho một phần, và `None` nghĩa là tệp đó không còn "
            "whole-file selector trong matrix." % (tier,)
        )

    def test_required_classifier_contract_thuc_su_goi_guard_skip_directive(self, wf):
        job = wf["jobs"].get(JOB_CONTRACT)
        assert isinstance(job, dict), "mất job classifier-contract"
        steps = [step for step in job.get("steps", [])
                 if "check-skip-directives" in str(step.get("run", ""))]
        assert len(steps) == 1, (
            "classifier-contract phải gọi đúng một bước check-skip-directives, "
            "thấy %d." % len(steps)
        )
        body = _than_khong_comment_shell(str(steps[0].get("run", "")))
        assert self.SCRIPT_DEPLOY in body
        assert "--base \"$BASE_SHA\"" in body
        assert "--head \"$HEAD_SHA\"" in body

    def test_pr_gate_nhin_thay_ca_script_lan_tep_hop_dong(self, wf):
        on = _khoi_on(wf)
        paths = on["pull_request"].get("paths")
        assert isinstance(paths, list)
        assert ".github/scripts/**" in paths, (
            "sửa classifier deploy phải kích hoạt required backend gate")
        assert "Backend_FastAPI/**" in paths, (
            "sửa tệp hợp đồng deploy phải kích hoạt required backend gate")


# ---------------------------------------------------------------------------
# 10. NIGHTLY REGRESSION — planner, cổng nghiệm thu, census MỘT nguồn
# ---------------------------------------------------------------------------
#
# Sự cố: sáu bước E2E gác bằng
#     `always() && (github.event.inputs.suites == 'all' || contains(..., 'lead'))`
# Trên `schedule` thì `github.event.inputs` là null, GitHub ép null thành chuỗi
# rỗng ⇒ cả hai vế sai ⇒ sáu bước **skipped**, job vẫn **success**. Đo thật:
# 15/15 lượt `schedule` từ 2026-08-23 tới 2026-09-06 đều success với E2E
# chạy=0 / skipped=6 / đỏ=0. Mười lăm đêm không một ca E2E nào chạy.
#
# Bản vá thay quyết định ấy bằng `nightly_regression_plan.py`. Mục này khoá cả
# hai nửa: logic chọn suite, và cổng đối chiếu kết quả THẬT với kế hoạch.

DUONG_WF_NIGHTLY = GOC / ".github" / "workflows" / "nightly-regression.yml"
DUONG_PLANNER = GOC / ".github" / "scripts" / "nightly_regression_plan.py"
DUONG_COMPOSE_CI = GOC / "docker-compose.ci.yml"

JOB_NIGHTLY = "regression"
ID_BUOC_PLAN = "plan"
ID_BUOC_CONG = "nightly_gate"

#: SHA-256 của census suite, băm trên
#:     json.dumps([[tên, sorted(spec), project], …], separators=(",", ":"))
#: Hai phép đối chiếu chéo (planner↔step id, planner↔dòng run) vẫn XANH nếu ai
#: đó gỡ một suite khỏi CẢ hai đầu. Digest này là thứ bắt ca ấy.
#:
#: Sinh lại khi cố ý đổi tập suite:
#:
#:     python - <<'EOF'
#:     import hashlib, importlib.util, json, sys
#:     s = importlib.util.spec_from_file_location(
#:         "nrp", ".github/scripts/nightly_regression_plan.py")
#:     m = importlib.util.module_from_spec(s); sys.modules["nrp"] = m
#:     s.loader.exec_module(m)
#:     census = [[t, sorted(c["spec"]), c["project"]] for t, c in m.SUITES.items()]
#:     print(hashlib.sha256(json.dumps(
#:         census, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest())
#:     EOF
#:
#: 15-12-2026 (việc 1): thêm suite `session` ⇒ bảy suite. Digest sáu suite cũ
#: là ``53ca26f3b565c95ef604ffdef24ed7e72ea0e59613ec6a809bfb054a3f1eb15e``.
SHA_CENSUS_SUITE_NIGHTLY = (
    "374231f51c0adf083edeea69a13d2b5f053d335d1bc5064a7aae6198c3c4f989"
)


def _nap_planner():
    """Nạp `nightly_regression_plan` theo đường dẫn — nó ngoài package backend.

    ⚠️ `sys.modules[...] = mod` PHẢI đứng TRƯỚC `exec_module`, cùng lý do đã
    ghi ở `_nap_pr_classify`: nếu module về sau thêm `@dataclass` kèm
    `from __future__ import annotations` thì thiếu dòng này là
    `AttributeError: 'NoneType' object has no attribute '__dict__'`. Hiện
    planner KHÔNG dùng dataclass, nhưng đặt sẵn để bản sửa sau không vấp.
    """
    spec = importlib.util.spec_from_file_location(
        "_nightly_plan_cho_test_visibility", DUONG_PLANNER
    )
    assert spec and spec.loader, "không nạp được %s" % DUONG_PLANNER
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def planner():
    return _nap_planner()


@pytest.fixture(scope="module")
def wf_nightly(prc):
    """Đọc bằng loader NGHIÊM NGẶT, không `safe_load`.

    `safe_load` nuốt khoá trùng và im lặng giữ bản CUỐI: một `if:` thứ hai dán
    nhầm vào cùng bước sẽ thay thế cái thứ nhất mà không cảnh báo, và mọi phép
    kiểm đọc qua `safe_load` đều mù.
    """
    return prc.yaml.load(
        DUONG_WF_NIGHTLY.read_text(encoding="utf-8"), Loader=prc._LoaderNghiemNgat
    )


@pytest.fixture(scope="module")
def job_nightly(wf_nightly):
    return wf_nightly["jobs"][JOB_NIGHTLY]


@pytest.fixture(scope="module")
def url_backend_ci(prc):
    """URL backend mà mọi bước của nightly PHẢI gọi — SUY RA, không chép tay.

    Nguồn chuẩn là cổng HOST mà `docker-compose.ci.yml` publish cho `backend`.
    Một hằng số `"http://localhost:8000"` chép vào test sẽ vẫn xanh sau khi ai
    đó đổi cổng ở compose — đúng lớp lỗi mà phép kiểm này sinh ra để bắt.

    Đọc bằng loader NGHIÊM NGẶT vì cùng lý do với `wf_nightly`: `safe_load`
    nuốt khoá trùng và giữ bản CUỐI, nên một khối `ports:` thứ hai dán nhầm
    vào cùng service sẽ thay thế cái thứ nhất mà không một cảnh báo nào.
    """
    compose = prc.yaml.load(
        DUONG_COMPOSE_CI.read_text(encoding="utf-8"), Loader=prc._LoaderNghiemNgat
    )
    cong = compose["services"]["backend"]["ports"]
    assert len(cong) == 1, (
        "`backend` publish %d ánh xạ cổng trong %s — không suy được MỘT URL; "
        "sửa phép kiểm cho khớp chủ ý mới, đừng nới nó thành no-op"
        % (len(cong), DUONG_COMPOSE_CI.name)
    )
    host = str(cong[0]).split(":")[0]
    assert host.isdigit(), "cổng host %r không phải số" % host
    return "http://localhost:%s" % host


def _buoc_theo_id(job) -> dict:
    return {s["id"]: s for s in job["steps"] if isinstance(s, dict) and "id" in s}


def _chi_so_buoc(job, ten_hoac_id) -> int:
    for i, s in enumerate(job["steps"]):
        if s.get("id") == ten_hoac_id or s.get("name") == ten_hoac_id:
            return i
    raise AssertionError("không thấy bước %r trong job" % (ten_hoac_id,))


def _steps_gia(planner, outcome_theo_suite: dict) -> dict:
    """Dựng `toJSON(steps)` giả cho ĐỦ MỌI bước (bảy, từ khi có `session`).

    ⚠️ Cố ý dựng đủ mọi bước, không dựng một. Một ca chỉ chèn MỘT phần tử thì gỡ
    hẳn ràng buộc vẫn xanh — `test-input-too-weak-to-fail`.
    """
    return {
        planner.id_buoc(s): {"outcome": outcome_theo_suite[s], "conclusion": "success"}
        for s in planner.SUITES
        if outcome_theo_suite.get(s) is not None
    }


def _ke_hoach_gia(planner, chon) -> dict:
    return {
        "schema_version": 1,
        "selected": list(chon),
        "selected_count": len(chon),
        "all_suites": list(planner.SUITES),
    }


class TestPlannerNightlyChonSuite:
    """Logic chọn suite — hàm thuần, mỗi ca một bất biến.

    ⚠️ Mọi ca từ chối đều dùng `match=` trên một mảnh thông điệp RIÊNG. Không
    có `match=` thì bốn luật từ chối gộp thành một, và một
    `raise LoiKeHoach("lỗi")` chung nuốt cả bốn mà cả bốn vẫn xanh.
    """

    def test_schedule_khong_input_thi_du_sau(self, planner):
        assert planner.chon_suite("schedule", None) == tuple(planner.SUITES)

    def test_schedule_chuoi_rong_thi_du_sau(self, planner):
        """CHÍNH ca của sự cố: `${{ inputs.suites }}` trên schedule là chuỗi rỗng."""
        assert planner.chon_suite("schedule", "") == tuple(planner.SUITES)
        assert planner.chon_suite("schedule", "   ") == tuple(planner.SUITES)

    def test_schedule_ma_co_input_thi_do(self, planner):
        with pytest.raises(planner.LoiKeHoach, match="không mang input"):
            planner.chon_suite("schedule", "all")

    def test_dispatch_all_thi_du_sau(self, planner):
        assert planner.chon_suite("workflow_dispatch", "all") == tuple(planner.SUITES)

    def test_dispatch_tap_con_dung_hai(self, planner):
        ra = planner.chon_suite("workflow_dispatch", "lead,smoke")
        assert ra == ("lead", "smoke") and len(ra) == 2

    def test_dispatch_tap_con_khac_dung_ba(self, planner):
        ra = planner.chon_suite("workflow_dispatch", "finance,bugfix,unified")
        assert ra == ("finance", "bugfix", "unified") and len(ra) == 3

    def test_thu_tu_tra_ve_theo_khai_bao_khong_theo_go(self, planner):
        """`smoke,lead` và `lead,smoke` phải cho CÙNG một giá trị.

        `selected` là chuỗi đem so ở cổng cuối. Nếu nó phụ thuộc thứ tự người
        gõ thì cổng đỏ giả mỗi khi ai đó gõ đảo.
        """
        assert (planner.chon_suite("workflow_dispatch", "smoke,lead")
                == planner.chon_suite("workflow_dispatch", "lead,smoke"))

    def test_khoang_trang_quanh_token_duoc_trim(self, planner):
        assert planner.chon_suite("workflow_dispatch", " lead , smoke ") == ("lead", "smoke")

    def test_leadership_khong_khop_lead(self, planner):
        """`contains()` của GitHub cho `leadership` khớp `lead` — planner thì KHÔNG.

        Đây là quả bom thứ hai đang ngủ trong workflow cũ: nó chưa nổ chỉ vì
        `schedule` làm mọi thứ skip.
        """
        with pytest.raises(planner.LoiKeHoach, match="token suite lạ"):
            planner.chon_suite("workflow_dispatch", "leadership")

    def test_token_la_thi_do(self, planner):
        with pytest.raises(planner.LoiKeHoach, match="token suite lạ"):
            planner.chon_suite("workflow_dispatch", "payments")

    def test_dispatch_rong_thi_do(self, planner):
        with pytest.raises(planner.LoiKeHoach, match="ô `suites` rỗng"):
            planner.chon_suite("workflow_dispatch", "")

    def test_dispatch_toan_khoang_trang_thi_do(self, planner):
        with pytest.raises(planner.LoiKeHoach, match="ô `suites` rỗng"):
            planner.chon_suite("workflow_dispatch", "   ")

    def test_token_trung_lap_thi_do(self, planner):
        with pytest.raises(planner.LoiKeHoach, match="trùng lặp"):
            planner.chon_suite("workflow_dispatch", "lead,lead")

    def test_token_rong_giua_dau_phay_thi_do(self, planner):
        with pytest.raises(planner.LoiKeHoach, match="token rỗng"):
            planner.chon_suite("workflow_dispatch", "lead,,smoke")

    def test_all_tron_token_khac_thi_do(self, planner):
        with pytest.raises(planner.LoiKeHoach, match="đứng MỘT MÌNH"):
            planner.chon_suite("workflow_dispatch", "all,lead")

    def test_chu_hoa_thi_do(self, planner):
        """Đổi hành vi CÓ CHỦ Ý so với `contains()` (vốn không phân biệt hoa)."""
        with pytest.raises(planner.LoiKeHoach, match="viết thường"):
            planner.chon_suite("workflow_dispatch", "LEAD")

    def test_khoang_trang_thay_dau_phay_thi_do(self, planner):
        """Cú pháp công bố là comma-separated; `lead smoke` phải ĐỎ, không im lặng."""
        with pytest.raises(planner.LoiKeHoach, match="token suite lạ"):
            planner.chon_suite("workflow_dispatch", "lead smoke")

    def test_su_kien_la_thi_do(self, planner):
        """Allowlist ĐÓNG — không có nhánh `else: đủ mọi suite`."""
        with pytest.raises(planner.LoiKeHoach, match="không được hỗ trợ"):
            planner.chon_suite("push", "all")

    def test_thieu_ten_su_kien_thi_do(self, planner):
        with pytest.raises(planner.LoiKeHoach, match="thiếu tên sự kiện"):
            planner.chon_suite(None, "all")


class TestPlannerNightlyOutcome:
    """Cổng đối chiếu kết quả THẬT với kế hoạch.

    Mọi ca dựng đủ MỌI bước (bảy). Ca "một suite hỏng" chỉ hỏng ĐÚNG MỘT, mọi
    bước còn lại `success` — nếu dựng hai lỗi cùng lúc thì không biết nó đỏ vì gì.
    """

    def test_dung_tap_va_toan_success_thi_XANH(self, planner):
        """ĐỐI CHỨNG BẮT BUỘC.

        Thiếu ca này thì một `kiem_outcome` trả đỏ VÔ ĐIỀU KIỆN làm mọi ca đỏ
        bên dưới xanh hết — `reverse-check-must-prove-it-broke` áp cả chiều
        ngược.
        """
        chon = list(planner.SUITES)
        steps = _steps_gia(planner, {s: "success" for s in planner.SUITES})
        assert planner.kiem_outcome(_ke_hoach_gia(planner, chon), steps) == []

    def test_tap_con_dung_va_phan_con_lai_skipped_thi_XANH(self, planner):
        chon = ["lead", "smoke"]
        steps = _steps_gia(planner, {
            s: ("success" if s in chon else "skipped") for s in planner.SUITES})
        assert planner.kiem_outcome(_ke_hoach_gia(planner, chon), steps) == []

    def test_khong_suite_nao_duoc_chon_thi_do(self, planner):
        """Bất biến GỐC — kể cả khi mọi outcome đều `skipped` và NHẤT QUÁN.

        Một cổng chỉ so hai tập sẽ thấy `∅ == ∅` và báo xanh. Đó đúng là mười
        lăm đêm vừa rồi.
        """
        steps = _steps_gia(planner, {s: "skipped" for s in planner.SUITES})
        vi_pham = planner.kiem_outcome(_ke_hoach_gia(planner, []), steps)
        assert any("KHÔNG suite nào được chọn" in v for v in vi_pham), vi_pham

    def test_du_sau_duoc_chon_ma_ca_sau_skipped_thi_do(self, planner):
        """Bản sao chính xác của sự cố 15/15 lượt schedule."""
        chon = list(planner.SUITES)
        steps = _steps_gia(planner, {s: "skipped" for s in planner.SUITES})
        vi_pham = planner.kiem_outcome(_ke_hoach_gia(planner, chon), steps)
        assert len([v for v in vi_pham if "ĐƯỢC CHỌN nhưng outcome" in v]) == 7, vi_pham

    def test_mot_suite_duoc_chon_bi_skipped_thi_do(self, planner):
        """Ca 'gần đúng' — mọi suite khác xanh, một skip. Dễ lọt nhất."""
        chon = list(planner.SUITES)
        oc = {s: "success" for s in planner.SUITES}
        oc["finance"] = "skipped"
        vi_pham = planner.kiem_outcome(
            _ke_hoach_gia(planner, chon), _steps_gia(planner, oc))
        assert any("`finance` ĐƯỢC CHỌN" in v for v in vi_pham), vi_pham

    def test_suite_duoc_chon_failure_thi_do(self, planner):
        chon = list(planner.SUITES)
        oc = {s: "success" for s in planner.SUITES}
        oc["bugfix"] = "failure"
        vi_pham = planner.kiem_outcome(
            _ke_hoach_gia(planner, chon), _steps_gia(planner, oc))
        assert any("`bugfix` ĐƯỢC CHỌN" in v for v in vi_pham), vi_pham

    def test_suite_duoc_chon_cancelled_thi_do(self, planner):
        chon = list(planner.SUITES)
        oc = {s: "success" for s in planner.SUITES}
        oc["unified"] = "cancelled"
        vi_pham = planner.kiem_outcome(
            _ke_hoach_gia(planner, chon), _steps_gia(planner, oc))
        assert any("`unified` ĐƯỢC CHỌN" in v for v in vi_pham), vi_pham

    def test_suite_khong_chon_ma_da_chay_thi_do(self, planner):
        """Đấu chéo: chỉ chọn `lead` nhưng `smoke` vẫn chạy."""
        chon = ["lead"]
        oc = {s: "skipped" for s in planner.SUITES}
        oc["lead"] = "success"
        oc["smoke"] = "success"
        vi_pham = planner.kiem_outcome(
            _ke_hoach_gia(planner, chon), _steps_gia(planner, oc))
        assert any("`smoke` KHÔNG được chọn" in v for v in vi_pham), vi_pham

    def test_thieu_id_trong_steps_thi_do(self, planner):
        """Bước bị gỡ `id` hoặc bị xoá ⇒ vắng khỏi `toJSON(steps)` ⇒ đỏ."""
        chon = list(planner.SUITES)
        oc = {s: "success" for s in planner.SUITES}
        oc["finance"] = None  # vắng mặt hoàn toàn
        vi_pham = planner.kiem_outcome(
            _ke_hoach_gia(planner, chon), _steps_gia(planner, oc))
        assert any("thiếu bước `e2e_finance`" in v for v in vi_pham), vi_pham

    @pytest.mark.parametrize("la", ["", "neutral", "SUCCESS", None])
    def test_outcome_la_hoac_rong_thi_do(self, planner, la):
        """Fail-closed cho mọi giá trị chưa biết, kể cả chuỗi rỗng."""
        chon = list(planner.SUITES)
        steps = _steps_gia(planner, {s: "success" for s in planner.SUITES})
        steps[planner.id_buoc("lead")] = {"outcome": la}
        vi_pham = planner.kiem_outcome(_ke_hoach_gia(planner, chon), steps)
        assert any("không hiểu được" in v for v in vi_pham), vi_pham

    def test_census_trong_ke_hoach_lech_planner_thi_do(self, planner):
        """Kế hoạch do một bản planner KHÁC dựng ⇒ đỏ."""
        chon = list(planner.SUITES)
        kh = _ke_hoach_gia(planner, chon)
        kh["all_suites"] = kh["all_suites"][:-1]
        steps = _steps_gia(planner, {s: "success" for s in planner.SUITES})
        vi_pham = planner.kiem_outcome(kh, steps)
        assert any("khác census của planner" in v for v in vi_pham), vi_pham

    def test_selected_count_lech_thi_do(self, planner):
        chon = ["lead", "smoke"]
        kh = _ke_hoach_gia(planner, chon)
        # Lệch có chủ ý: chọn 2 mà khai bằng tổng số suite (bảy).
        kh["selected_count"] = 7
        steps = _steps_gia(planner, {
            s: ("success" if s in chon else "skipped") for s in planner.SUITES})
        vi_pham = planner.kiem_outcome(kh, steps)
        assert any("selected_count" in v for v in vi_pham), vi_pham


class TestHopDongWorkflowNightly:
    """Hợp đồng TĨNH trên `nightly-regression.yml`."""

    def test_qua_duoc_loader_nghiem_ngat(self, prc):
        prc.yaml.load(DUONG_WF_NIGHTLY.read_text(encoding="utf-8"),
                      Loader=prc._LoaderNghiemNgat)

    def test_sau_buoc_e2e_co_id_on_dinh(self, job_nightly, planner):
        co = {i for i in _buoc_theo_id(job_nightly) if i.startswith(planner.TIEN_TO_ID)}
        can = {planner.id_buoc(s) for s in planner.SUITES}
        assert co == can, "thừa %s · thiếu %s" % (sorted(co - can), sorted(can - co))

    def test_moi_buoc_doc_dung_output_cua_chinh_no(self, job_nightly, planner):
        """Quan hệ 1-1 planner↔bước. Đấu chéo là hỏng, không phải xanh."""
        theo_id = _buoc_theo_id(job_nightly)
        for suite in planner.SUITES:
            sid = planner.id_buoc(suite)
            dieu_kien = str(theo_id[sid].get("if", ""))
            cua_no = "steps.%s.outputs.%s" % (ID_BUOC_PLAN, sid)
            assert dieu_kien.count(cua_no) == 1, (
                "bước %r phải đọc ĐÚNG MỘT lần %r, `if` đang là %r"
                % (sid, cua_no, dieu_kien))
            for khac in planner.SUITES:
                if khac == suite:
                    continue
                assert planner.id_buoc(khac) not in dieu_kien, (
                    "bước %r đang đọc output của suite %r — dây nối đấu chéo"
                    % (sid, khac))

    def test_moi_buoc_chay_dung_spec_cua_suite_ay(self, job_nightly, planner):
        """Đổi `id` mà quên đổi lệnh sẽ bị bắt ở đây, không chỉ ở tên."""
        theo_id = _buoc_theo_id(job_nightly)
        for suite, cau_hinh in planner.SUITES.items():
            than = _than_khong_comment_shell(str(theo_id[planner.id_buoc(suite)]["run"]))
            for spec in cau_hinh["spec"]:
                assert spec in than, "bước %r thiếu spec %r" % (suite, spec)
            assert "--project=%s" % cau_hinh["project"] in than, (
                "bước %r sai `--project`" % suite)
            for khac, ch_khac in planner.SUITES.items():
                if khac == suite:
                    continue
                for spec_khac in ch_khac["spec"]:
                    if spec_khac in cau_hinh["spec"]:
                        continue
                    assert spec_khac not in than, (
                        "bước %r đang chạy spec của %r" % (suite, khac))

    def test_giu_nguyen_hai_bat_doi_xung_cua_smoke(self, job_nightly, planner):
        """`smoke` còn KHÁC HAI điểm — đã ship, đừng 'chuẩn hoá cho đều'.

        Trước đây là BA. Điểm thứ ba — "smoke không khai `E2E_API_URL`" — đã bị
        **chủ kho bãi bỏ**: nó không phải một chủ ý, nó là một mặc định ngầm.
        `smoke-all-pages.spec.ts:36` viết
        ``process.env.E2E_API_URL || "http://localhost:8000"``; giá trị mặc
        định TRÙNG giá trị đúng hôm nay nên không ai thấy, cho tới ngày cổng
        backend đổi. Hợp đồng mới nằm ở
        `test_sau_buoc_e2e_deu_khai_E2E_API_URL` và
        `test_moi_E2E_API_URL_trong_nightly_tro_dung_cong_backend_CI`.

        Hai điểm CÒN LẠI vẫn được canh ở đây, và đây là lý do ĐO ĐƯỢC của
        từng điểm — không phải suy đoán:

        * ``--project=chromium`` là BẮT BUỘC, không phải sở thích.
          `playwright.config.ts` định tuyến theo `testMatch`: project
          ``chromium`` bắt ``/smoke-all-pages\\.spec\\.ts|(responsive|ui-smoke)
          \\.spec\\.ts/`` — đúng hai tệp của bước này — trong khi
          ``e2e-workflow`` bắt ``/(lifecycle|workflow|bulk|regression|…)/``,
          KHÔNG khớp tệp nào trong hai tệp ấy. Chạy chúng dưới
          ``--project=e2e-workflow`` sẽ chọn **0 ca** mà vẫn exit 0. Thêm nữa,
          chỉ ``chromium`` mang ``storageState: authFile`` +
          ``dependencies: ['setup']`` mà hai tệp smoke cần.
        * KHÔNG ghim ``--workers=1``: trên CI `playwright.config.ts:23` đã đặt
          ``workers: process.env.CI ? 1 : undefined``, nên cờ ấy ở các bước kia
          là TƯỜNG MINH-THỪA chứ không đổi hành vi. Khoá hình dạng đã ship,
          không khoá một khẳng định về hiệu năng.
        """
        theo_id = _buoc_theo_id(job_nightly)
        smoke = theo_id[planner.id_buoc("smoke")]
        than = _than_khong_comment_shell(str(smoke["run"]))
        assert "--project=chromium" in than
        assert "--workers=1" not in than, "smoke cố ý KHÔNG ghim --workers=1"
        for suite in ("lead", "admission", "finance", "bugfix", "unified", "session"):
            b = theo_id[planner.id_buoc(suite)]
            assert "--workers=1" in _than_khong_comment_shell(str(b["run"]))

    def test_sau_buoc_e2e_deu_khai_E2E_API_URL(self, job_nightly, planner):
        """Không suite nào được rơi về literal mặc định trong tệp spec.

        `smoke-all-pages.spec.ts:36` viết
        ``process.env.E2E_API_URL || "http://localhost:8000"``. Mặc định ấy
        TRÙNG giá trị đúng hôm nay, nên một bước thiếu khoá là **vô hình** —
        cho tới lần đổi cổng backend, khi đúng bước ấy gọi nhầm địa chỉ mà
        các bước kia thì không. Khai tường minh ở MỌI bước E2E là thứ biến
        "vô hình" thành "đỏ".

        Phép kiểm này chỉ hỏi CÓ hay KHÔNG; giá trị trỏ đi đâu là bất biến
        của ca kiểm ngay dưới. Tách ra để một đột biến chỉ làm đỏ một ca.
        """
        theo_id = _buoc_theo_id(job_nightly)
        thieu = sorted(
            s for s in planner.SUITES
            if "E2E_API_URL" not in (theo_id[planner.id_buoc(s)].get("env") or {})
        )
        assert not thieu, (
            "bước E2E thiếu khoá `E2E_API_URL` nên rơi về mặc định ngầm của "
            "tệp spec: %s" % thieu)

    def test_moi_E2E_API_URL_trong_nightly_tro_dung_cong_backend_CI(
        self, job_nightly, url_backend_ci
    ):
        """MỌI bước khai `E2E_API_URL` phải trỏ ĐÚNG cổng host của backend CI.

        Không chỉ các bước E2E: bước `sync-casbin` và bước cổng MFA cũng nói
        chuyện với đúng backend ấy. Vá một nhánh thì còn bốn nhánh — nên phép
        kiểm quét cả job, không quét riêng các bước có `id`.

        Giá trị kỳ vọng SUY từ `docker-compose.ci.yml` (xem fixture
        `url_backend_ci`), nên đổi cổng ở compose mà quên workflow là ĐỎ ở
        đây, thay vì mọi suite lặng lẽ gọi vào hư không.
        """
        lech = {}
        for s in job_nightly["steps"]:
            env = s.get("env") or {}
            if "E2E_API_URL" not in env:
                continue
            if str(env["E2E_API_URL"]) != url_backend_ci:
                lech[str(s.get("id") or s.get("name"))] = str(env["E2E_API_URL"])
        assert not lech, (
            "`E2E_API_URL` phải là %r — suy từ cổng host mà %s publish cho "
            "`backend`. Các bước đang trỏ SAI: %r"
            % (url_backend_ci, DUONG_COMPOSE_CI.name, lech))

    def test_khong_continue_on_error_o_job_lan_buoc(self, job_nightly):
        assert not job_nightly.get("continue-on-error"), (
            "một dòng `continue-on-error` ở cấp job biến mọi bước đỏ thành xanh")
        for s in job_nightly["steps"]:
            assert not s.get("continue-on-error"), (
                "bước %r bật `continue-on-error`" % (s.get("name") or s.get("id")))

    def test_job_khong_co_dieu_kien_lam_no_bi_skip(self, job_nightly):
        assert "if" not in job_nightly, (
            "job này là job DUY NHẤT của workflow; một `if` ở cấp job làm cả "
            "workflow vô hình mà kết luận vẫn không đỏ")

    def test_buoc_planner_chay_TRUOC_cac_buoc_nang(self, job_nightly):
        vt = _chi_so_buoc(job_nightly, ID_BUOC_PLAN)
        for nang in ("Install dependencies", "Install Playwright browsers",
                     "Start services", "Seed database"):
            assert vt < _chi_so_buoc(job_nightly, nang), (
                "planner phải chạy trước %r — đầu vào sai thì đỏ sau vài giây, "
                "không phải sau hai mươi phút dựng stack" % nang)

    def test_cong_cuoi_la_if_always_TRAN(self, job_nightly):
        """`always() && X` KHÔNG phải `always()` — X sai thì bước skip.

        Đó đúng là cơ chế đã làm sáu bước E2E biến mất.
        """
        cong = _buoc_theo_id(job_nightly)[ID_BUOC_CONG]
        assert str(cong.get("if", "")).strip() == "always()", (
            "cổng phải là `if: always()` TRẦN, đang là %r" % cong.get("if"))

    def test_cong_dung_sau_ca_sau_buoc_e2e(self, job_nightly, planner):
        vt_cong = _chi_so_buoc(job_nightly, ID_BUOC_CONG)
        for suite in planner.SUITES:
            assert vt_cong > _chi_so_buoc(job_nightly, planner.id_buoc(suite))

    def test_cong_dung_TRUOC_buoc_upload_artifact(self, job_nightly):
        """`Upload Playwright report` gác bằng `failure()`.

        Cổng đứng SAU nó thì ca 'mọi suite xanh + cổng đỏ' không sinh artifact
        nào để đọc — đúng lúc cần đọc nhất.
        """
        assert (_chi_so_buoc(job_nightly, ID_BUOC_CONG)
                < _chi_so_buoc(job_nightly, "Upload Playwright report"))

    def test_khong_noi_suy_bieu_thuc_vao_than_run(self, job_nightly):
        """Không `run:` nào chứa `${{` — giá trị người dùng chỉ đi qua `env:`."""
        for s in job_nightly["steps"]:
            than = _than_khong_comment_shell(str(s.get("run", "")))
            assert "${{" not in than, (
                "bước %r nội suy biểu thức vào thân shell" % (s.get("name") or s.get("id")))

    def test_buoc_planner_va_cong_truyen_du_env(self, job_nightly):
        theo_id = _buoc_theo_id(job_nightly)
        env_plan = theo_id[ID_BUOC_PLAN].get("env") or {}
        assert "github.event_name" in str(env_plan.get("QLTS_EVENT_NAME", "")), (
            "thiếu `event_name` thì planner không phân biệt được `schedule` "
            "(đủ mọi suite) với dispatch ô rỗng (từ chối) — cả hai đều cho chuỗi rỗng")
        assert "inputs.suites" in str(env_plan.get("QLTS_SUITES_RAW", ""))
        env_cong = theo_id[ID_BUOC_CONG].get("env") or {}
        assert "toJSON(steps)" in str(env_cong.get("QLTS_STEPS_JSON", "")), (
            "cổng phải nhận outcome qua MỘT biến `toJSON(steps)`; mỗi suite một "
            "biến rời là một chỗ để quên khi thêm suite kế tiếp")

    def test_cong_doc_outcome_chu_khong_phai_conclusion(self, planner):
        """`conclusion` đã bị `continue-on-error` bóp méo; `outcome` thì chưa."""
        src = DUONG_PLANNER.read_text(encoding="utf-8")
        assert '"outcome"' in src or "'outcome'" in src
        assert 'buoc.get("conclusion")' not in src, (
            "đọc `conclusion` làm một dòng `continue-on-error` biến cổng thành "
            "fail-open mà cổng vẫn báo xanh")

    def test_khong_con_dieu_kien_contains_inputs_cu(self, job_nightly):
        """Neo chống hồi quy về đúng bug này ở một suite thêm sau."""
        for s in job_nightly["steps"]:
            assert "contains(github.event.inputs" not in str(s.get("if", "")), (
                "bước %r quay lại lối `contains(github.event.inputs…)` — trên "
                "`schedule` nó luôn sai và bước sẽ skip im lặng"
                % (s.get("name") or s.get("id")))

    def test_khong_them_concurrency_cho_nightly(self, wf_nightly, job_nightly):
        """`cancel-in-progress` từng giết 8 run deploy đang CHỜ DUYỆT."""
        assert "concurrency" not in wf_nightly
        assert "concurrency" not in job_nightly

    def test_cong_backend_nhin_thay_ca_hai_tep(self, wf):
        on = _khoi_on(wf)
        paths = on["pull_request"].get("paths")
        assert isinstance(paths, list)
        assert ".github/workflows/**" in paths
        assert ".github/scripts/**" in paths


class TestCensusSuiteMotNguon:
    """Census suite (bảy) chỉ có MỘT nguồn; mọi bản sao phải đối chiếu ngược."""

    def test_census_planner_khop_step_id(self, job_nightly, planner):
        tu_id = {i[len(planner.TIEN_TO_ID):] for i in _buoc_theo_id(job_nightly)
                 if i.startswith(planner.TIEN_TO_ID)}
        assert tu_id == set(planner.SUITES)

    def test_planner_ghi_dung_tap_output_ma_buoc_dang_doc(self, planner, tmp_path,
                                                          monkeypatch):
        """Ca HÀNH VI: chạy `plan` thật rồi đọc lại `$GITHUB_OUTPUT`.

        Hợp đồng tĩnh chứng minh bước `if` đọc tên nào; ca này chứng minh
        planner THẬT SỰ ghi ra đúng tên ấy. Thiếu vế thứ hai thì hai bên có thể
        cùng đúng cú pháp mà không bao giờ gặp nhau.
        """
        out = tmp_path / "gh_output.txt"
        ke_hoach = tmp_path / "plan.json"
        monkeypatch.setenv("GITHUB_OUTPUT", str(out))
        monkeypatch.setenv("QLTS_EVENT_NAME", "schedule")
        monkeypatch.delenv("QLTS_SUITES_RAW", raising=False)
        assert planner.main(["plan", "--plan-file", str(ke_hoach)]) == 0
        cap = dict(d.split("=", 1) for d in out.read_text(encoding="utf-8").splitlines() if d)
        boolean = {k for k in cap if k.startswith(planner.TIEN_TO_ID)}
        assert boolean == {planner.id_buoc(s) for s in planner.SUITES}
        assert all(cap[planner.id_buoc(s)] == "true" for s in planner.SUITES)
        assert cap["selected_count"] == "7"
        assert json.loads(ke_hoach.read_text(encoding="utf-8"))["selected_count"] == 7

    def test_thieu_GITHUB_OUTPUT_thi_do(self, planner, tmp_path, monkeypatch):
        """Không có nơi công bố kế hoạch ⇒ mọi bước E2E skip — chính bug đang vá."""
        monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
        monkeypatch.setenv("QLTS_EVENT_NAME", "schedule")
        monkeypatch.delenv("QLTS_SUITES_RAW", raising=False)
        assert planner.main(["plan", "--plan-file", str(tmp_path / "p.json")]) == 2

    def test_digest_census_khong_doi(self, planner):
        """Bắt ca 'gỡ suite khỏi CẢ planner LẪN workflow' — hai phép đối chiếu
        chéo ở trên vẫn xanh với ca ấy."""
        census = [[t, sorted(c["spec"]), c["project"]] for t, c in planner.SUITES.items()]
        bam = hashlib.sha256(
            json.dumps(census, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        assert bam == SHA_CENSUS_SUITE_NIGHTLY, (
            "census suite đã đổi: %s, cần %s. Sinh lại bằng đoạn script trong "
            "docstring của `SHA_CENSUS_SUITE_NIGHTLY` nếu đây là chủ ý."
            % (bam, SHA_CENSUS_SUITE_NIGHTLY))


# ---------------------------------------------------------------- HM1 / HM2-A / HM3
#
# Ba cổng dưới đây ra đời từ ba lỗ đã ĐO ĐƯỢC, không phải từ suy đoán:
#
#   HM1  actionlint chưa từng chạy ở tầng required. Tệ hơn: gọi actionlint mà
#        thiếu `shellcheck` thì nó BỎ QUA mọi rule SC và vẫn trả RC=0 — đo trên
#        actionlint 1.7.12: không có shellcheck → 0 finding; trỏ `-shellcheck`
#        vào đường dẫn không tồn tại → vẫn 0 finding; có shellcheck 0.10.0 → 3
#        finding. Nên một bước "chạy actionlint" là vô nghĩa nếu không có mồi
#        nhử chứng minh shellcheck đang bắn.
#
#   HM2-A `types:` thiếu `edited`. Guard đọc `pull_request.title`, mà đổi tiêu
#        đề thì không tệp nào đổi ⇒ không lượt chạy mới ⇒ check cũ vẫn xanh ⇒
#        merge được, và message squash mặc định CHÍNH LÀ tiêu đề PR.
#
#   HM3  `node-audit-dev` mang `if: github.event_name != 'pull_request'` nên
#        `skipped` trên mọi PR — mà GitHub coi `skipped` là THÀNH CÔNG.

DUONG_WF_DEPS = GOC / ".github" / "workflows" / "dependency-audit.yml"
DUONG_CANARY = GOC / ".github" / "actionlint-canary.yml"

JOB_DEV_AUDIT = "node-audit-dev"
JOB_ALARM = "audit-alarm"


@pytest.fixture(scope="module")
def wf_deps() -> dict:
    return yaml.safe_load(DUONG_WF_DEPS.read_text(encoding="utf-8"))


def _buoc_actionlint(wf: dict) -> dict:
    """Bước actionlint trong job cổng — tìm theo THÂN `run:`, không theo tên.

    Tìm theo tên thì đổi tên bước là cổng biến mất trong im lặng.
    """
    for buoc in wf["jobs"][JOB_CONTRACT].get("steps", []):
        than = _than_khong_comment_shell(str(buoc.get("run", "")))
        if "actionlint" in than:
            return buoc
    raise AssertionError(
        "không bước nào của job %r gọi actionlint — cổng lint workflow đã biến "
        "mất khỏi đường required." % JOB_CONTRACT)


class TestCongActionlintTrongRequiredGate:
    """HM1 — actionlint phải nằm trên đường `pytest` gom, và phải bắn thật."""

    def test_buoc_actionlint_ton_tai_trong_job_duoc_required_gom(self, wf):
        buoc = _buoc_actionlint(wf)
        assert JOB_CONTRACT in wf["jobs"]["pytest"]["needs"], (
            "job %r không còn được aggregator `pytest` gom — actionlint có chạy "
            "cũng không chặn được gì." % JOB_CONTRACT)
        assert buoc.get("name"), "bước actionlint phải có tên để đọc log"

    def test_buoc_actionlint_khong_bi_vo_hieu(self, wf):
        """`if:` hoặc `continue-on-error` biến cổng thành trang trí."""
        buoc = _buoc_actionlint(wf)
        assert "if" not in buoc, (
            "bước actionlint có `if:` — mọi điều kiện là một đường để nó không "
            "chạy, và check skipped KHÔNG làm PR đỏ.")
        assert not buoc.get("continue-on-error"), (
            "bước actionlint bật `continue-on-error` — nó sẽ đỏ mà PR vẫn xanh.")

    def test_ban_tai_actionlint_ghim_theo_NOI_DUNG_khong_theo_tag(self, wf):
        """Tag có thể được đẩy lại; SHA256 thì không.

        Ghim theo tag nghĩa là hôm nay lint bằng một binary, ngày mai bằng
        binary khác, mà không dòng log nào nói ra.
        """
        buoc = _buoc_actionlint(wf)
        env = buoc.get("env") or {}
        assert "ACTIONLINT_VERSION" in env, "thiếu ghim phiên bản actionlint"
        sha = str(env.get("ACTIONLINT_SHA256", ""))
        assert re.fullmatch(r"[0-9a-f]{64}", sha), (
            "ACTIONLINT_SHA256 phải là SHA-256 hạ chữ đủ 64 ký tự, thấy %r" % sha)
        than = _than_khong_comment_shell(str(buoc["run"]))
        assert "sha256sum" in than and "--check" in than, (
            "bước tải actionlint không đối chiếu SHA256 — biến ghim kia chỉ là "
            "trang trí nếu không ai kiểm nó.")

    def test_buoc_doi_shellcheck_phai_CO_MAT(self, wf):
        """Thiếu shellcheck thì actionlint im lặng bỏ qua mọi rule SC, RC=0."""
        than = _than_khong_comment_shell(str(_buoc_actionlint(wf)["run"]))
        assert "command -v shellcheck" in than, (
            "bước không kiểm sự tồn tại của shellcheck. Thiếu nó, actionlint "
            "vẫn RC=0 trong khi KHÔNG rule SC nào chạy — cổng xanh mù.")

    def test_moi_nhu_duoc_ban_va_PHAI_do(self, wf):
        """Phép kiểm chỉ đáng tin khi đã chứng minh nó đỏ được.

        Bước phải lint tệp mồi nhử TRƯỚC, và đòi nó thất bại vì đúng SC2086.
        """
        than = _than_khong_comment_shell(str(_buoc_actionlint(wf)["run"]))
        assert "actionlint-canary.yml" in than, (
            "bước không bắn mồi nhử — không có gì chứng minh shellcheck đang bật.")
        assert "SC2086" in than, (
            "bước không đòi mồi nhử đỏ vì ĐÚNG SC2086; một cái đỏ vì rule khác "
            "vẫn tương thích với việc shellcheck đã tắt tiếng.")

    def test_tep_moi_nhu_ton_tai_va_NGOAI_thu_muc_workflows(self):
        assert DUONG_CANARY.is_file(), (
            "mất tệp mồi nhử %s — bước lint sẽ đỏ vì thiếu tệp, không phải vì "
            "shellcheck câm, và thông điệp ấy đánh lạc hướng." % DUONG_CANARY)
        assert DUONG_CANARY.parent.name == ".github", (
            "mồi nhử phải nằm NGOÀI `.github/workflows/`, nếu không GitHub sẽ "
            "nạp nó như một workflow thật.")

    def test_moi_nhu_van_con_khiem_khuyet_can_do(self):
        """Ai đó "dọn dẹp" SC2086 trong mồi nhử là vô hiệu hoá cả cổng.

        Khi ấy actionlint trả RC=0 trên mồi nhử, bước báo "shellcheck câm" và
        đỏ — nhưng đỏ vì lý do sai. Ca này bắt việc dọn ấy ngay tại nguồn.
        """
        noi_dung = DUONG_CANARY.read_text(encoding="utf-8")
        canary = yaml.safe_load(noi_dung)
        thans = [str(b.get("run", ""))
                 for j in canary["jobs"].values() for b in j.get("steps", [])]
        assert any(re.search(r"echo\s+\$[A-Za-z_]", t) for t in thans), (
            "thân mồi nhử không còn phép khai triển biến TRẦN — SC2086 đã bị "
            "'sửa', và cùng với nó là phép chứng minh shellcheck đang chạy.")

    def test_khong_tat_shellcheck_bang_co_dong_lenh(self, wf):
        """`-shellcheck=` rỗng tắt toàn bộ rule SC mà vẫn cho RC=0."""
        than = _than_khong_comment_shell(str(_buoc_actionlint(wf)["run"]))
        assert "-shellcheck=" not in than.replace(" ", ""), (
            "bước truyền `-shellcheck=` — đó là tắt shellcheck toàn cục, đúng "
            "thứ mồi nhử sinh ra để ngăn.")
        assert "-pyflakes=" not in than.replace(" ", ""), (
            "bước truyền `-pyflakes=` — tắt phép kiểm mà không ai thấy.")


JOB_PY_AUDIT = "python-audit"
LENH_GUARD = "check-skip-directives"


def _cac_buoc_guard(job) -> list[dict]:
    """Các bước của job gọi `check-skip-directives` — đọc THÂN, không đọc tên."""
    return [b for b in job.get("steps", [])
            if LENH_GUARD in _than_khong_comment_shell(str(b.get("run", "")))]


class TestGuardTieuDeTrenTuyenRe:
    """HM2-A — guard tiêu đề chạy lại khi sửa title, qua đường RẺ.

    Guard đọc `pull_request.title`/`.body`. Sửa tiêu đề thì KHÔNG tệp nào đổi ⇒
    không có `edited` là không có lượt chạy mới ⇒ check cũ vẫn xanh ⇒ merge
    được, và message squash mặc định CHÍNH LÀ tiêu đề PR: nó mang `[skip
    actions]` vào `main` và `deploy.yml` không sinh run nào.

    `edited` đặt ở `dependency-audit.yml` (required `Python Dependencies`,
    ~40-55s) chứ KHÔNG ở `backend-test.yml` (tám shard, ~37 phút).
    """

    def test_dependency_audit_co_edited(self, wf_deps):
        types = _khoi_on(wf_deps)["pull_request"].get("types")
        assert types is not None, (
            "`pull_request` của dependency-audit không khai `types:` — mặc định "
            "của GitHub KHÔNG gồm `edited`, nên sửa tiêu đề vẫn không chạy lại.")
        assert "edited" in types, "thiếu `edited`; thấy %r" % (types,)

    def test_dependency_audit_giu_du_su_kien_goc(self, wf_deps):
        """Thêm `edited` không được đánh đổi bằng việc mất sự kiện khác."""
        types = set(_khoi_on(wf_deps)["pull_request"]["types"])
        thieu = {"opened", "synchronize", "reopened", "ready_for_review"} - types
        assert not thieu, "mất sự kiện gốc: %s" % sorted(thieu)

    def test_dependency_audit_pull_request_KHONG_co_paths(self, wf_deps):
        """Một `paths:` hẹp là đường để guard biến mất đúng lúc cần nhất.

        PR chỉ sửa tài liệu vẫn có tiêu đề, và tiêu đề vẫn đi thẳng vào message
        squash. Guard phải chạy trên MỌI PR nhắm `main`.
        """
        pr = _khoi_on(wf_deps)["pull_request"]
        assert "paths" not in pr and "paths-ignore" not in pr, (
            "`pull_request` của dependency-audit đã bị lọc theo đường dẫn (%r) — "
            "PR không chạm các đường ấy sẽ không chạy guard nào."
            % {k: v for k, v in pr.items() if "paths" in k})

    def test_guard_nam_trong_job_required_python_dependencies(self, wf_deps):
        job = wf_deps["jobs"][JOB_PY_AUDIT]
        assert job["name"] == "Python Dependencies", (
            "job %r đổi tên ⇒ ruleset khớp check theo TÊN nên required context "
            "hoá 'expected, not run' và mọi PR treo." % JOB_PY_AUDIT)
        guards = _cac_buoc_guard(job)
        assert len(guards) == 1, (
            "cần ĐÚNG một bước gọi %r trong %r, thấy %d — không có thì lỗ mở "
            "lại, nhiều hơn một thì không biết cái nào đang thật sự gác."
            % (LENH_GUARD, JOB_PY_AUDIT, len(guards)))

    def test_checkout_cua_python_audit_lay_du_lich_su(self, wf_deps):
        """Guard chạy `git log base..head`; checkout nông làm nó chết vì THIẾU
        OBJECT, không phải vì phát hiện vi phạm — một cái đỏ nói sai nguyên nhân.
        """
        job = wf_deps["jobs"][JOB_PY_AUDIT]
        co = [b for b in job["steps"]
              if str(b.get("uses", "")).startswith("actions/checkout")]
        assert len(co) == 1, "cần đúng một bước checkout, thấy %d" % len(co)
        assert (co[0].get("with") or {}).get("fetch-depth") == 0, (
            "checkout của %r thiếu `fetch-depth: 0`" % JOB_PY_AUDIT)

    def test_guard_chay_dung_o_goc_repo(self, wf_deps):
        """`defaults.run.working-directory` của job là `Backend_FastAPI`.

        Không ghi đè thì đường dẫn `.github/scripts/...` trỏ sai và bước chết vì
        không tìm thấy tệp.
        """
        guard = _cac_buoc_guard(wf_deps["jobs"][JOB_PY_AUDIT])[0]
        wd = str(guard.get("working-directory", ""))
        assert "github.workspace" in wd, (
            "bước guard không ghi đè `working-directory` về gốc repo (thấy %r), "
            "trong khi job mặc định là %r"
            % (wd, wf_deps["jobs"][JOB_PY_AUDIT]["defaults"]["run"]["working-directory"]))

    def test_guard_nhan_du_bon_bien(self, wf_deps):
        guard = _cac_buoc_guard(wf_deps["jobs"][JOB_PY_AUDIT])[0]
        env = guard.get("env") or {}
        assert set(env) == {"BASE_SHA", "HEAD_SHA", "PR_TITLE", "PR_BODY"}, (
            "env của guard phải đúng bốn biến, thấy %s" % sorted(env))
        assert "pull_request.title" in str(env["PR_TITLE"])
        assert "pull_request.body" in str(env["PR_BODY"])
        assert "pull_request.base.sha" in str(env["BASE_SHA"])
        assert "pull_request.head.sha" in str(env["HEAD_SHA"])

    def test_guard_co_dung_MOT_dieu_kien_va_la_dieu_kien_pull_request(self, wf_deps):
        """`if:` là con dao hai lưỡi ở đây.

        Không có nó thì bước chạy trên push/schedule với bốn biến RỖNG và chết
        vì lý do sai. Có một `if:` khác thì nó là đường để cổng bị skip — mà
        GitHub coi `skipped` là THÀNH CÔNG. Chỉ đúng một dạng được chấp nhận.
        """
        guard = _cac_buoc_guard(wf_deps["jobs"][JOB_PY_AUDIT])[0]
        dk = str(guard.get("if", "")).strip()
        assert dk == "github.event_name == 'pull_request'", (
            "điều kiện của bước guard phải đúng nguyên văn "
            "`github.event_name == 'pull_request'`, thấy %r" % dk)

    def test_guard_khong_bi_vo_hieu(self, wf_deps):
        job = wf_deps["jobs"][JOB_PY_AUDIT]
        assert not job.get("continue-on-error"), "job bật continue-on-error"
        assert "if" not in job, (
            "job %r có `if:` cấp job — cả cổng có thể bị skip." % JOB_PY_AUDIT)
        assert not _cac_buoc_guard(job)[0].get("continue-on-error"), (
            "bước guard bật continue-on-error — nó đỏ mà PR vẫn xanh.")

    def test_concurrency_tach_theo_EVENT_khong_chi_theo_ref(self, wf_deps):
        """`edited` đẻ một lượt mỗi lần lưu tiêu đề — phải có concurrency.

        Nhưng khoá theo `github.ref` TRẦN là bẫy riêng của workflow này: nó chạy
        trên cả `push:main` lẫn `schedule`, hai đường DÙNG CHUNG
        `refs/heads/main`. Nhóm theo `ref` trần thì một lần merge sẽ huỷ lượt
        cron hàng tuần, và mất luôn `audit-alarm` — thứ duy nhất biến audit đỏ
        thành issue. (`backend-test.yml` khoá theo `ref` trần là ĐÚNG với nó:
        workflow ấy chỉ chạy trên `pull_request`.)
        """
        cc = wf_deps.get("concurrency")
        assert cc, (
            "dependency-audit không có `concurrency:` — với `edited`, mỗi lần "
            "lưu tiêu đề đẻ thêm một lượt và không lượt nào bị huỷ.")
        group = str(cc.get("group", ""))
        assert "github.event_name" in group, (
            "khoá concurrency (%r) không tách theo `github.event_name` — merge "
            "vào `main` sẽ huỷ lượt cron hàng tuần." % group)
        assert cc.get("cancel-in-progress") is True

    def test_python_audit_co_tran_thoi_gian(self, wf_deps):
        """`fetch-depth: 0` kéo toàn bộ lịch sử; checkout treo mà không có trần
        sẽ giữ required context tới mặc định SÁU TIẾNG — PR không đỏ không xanh,
        chỉ đứng đó. Job đo được 36-48 giây.
        """
        tm = wf_deps["jobs"][JOB_PY_AUDIT].get("timeout-minutes")
        assert isinstance(tm, int) and 0 < tm <= 30, (
            "`python-audit` thiếu `timeout-minutes` hợp lý (thấy %r)" % tm)

    def test_backend_gate_VAN_giu_guard_lam_lop_thu_hai(self, wf):
        """Chuyển tuyến không được đánh đổi bằng việc gỡ lớp phòng thủ cũ.

        `backend-test.yml` cố ý KHÔNG nhận `edited` (tám shard, ~37 phút), nhưng
        guard của nó vẫn phải còn để canh opened/synchronize/reopened.
        """
        guards = _cac_buoc_guard(wf["jobs"][JOB_CONTRACT])
        assert len(guards) == 1, (
            "mất guard trong %r — chỉ còn MỘT lớp cho một lỗ đã biết."
            % JOB_CONTRACT)
        assert set(guards[0].get("env") or {}) == {
            "BASE_SHA", "HEAD_SHA", "PR_TITLE", "PR_BODY"}


class TestDevScopeAdvisoriesChayTrenPR:
    """HM3 — job cảnh giới không được biến mất bằng `skipped` trên PR."""

    def test_job_khong_con_if_loai_tru_pull_request(self, wf_deps):
        job = wf_deps["jobs"][JOB_DEV_AUDIT]
        dieu_kien = str(job.get("if", ""))
        assert "pull_request" not in dieu_kien, (
            "job %r vẫn loại trừ pull_request qua `if: %s`. GitHub coi "
            "`skipped` là THÀNH CÔNG, nên ở tầng PR nó chưa từng nói được gì."
            % (JOB_DEV_AUDIT, dieu_kien))

    def test_nguong_do_van_la_CRITICAL_khong_phai_HIGH(self, wf_deps):
        """Giữ nguyên policy: chỉ CRITICAL làm đỏ. HIGH chỉ được in."""
        than = "\n".join(
            _than_khong_comment_shell(str(b.get("run", "")))
            for b in wf_deps["jobs"][JOB_DEV_AUDIT].get("steps", []))
        assert re.search(r'if\s+\[\s+"\$CRIT"\s+-gt\s+"?0"?\s+\]', than), (
            "mất phép so `CRIT -gt 0` — ngưỡng đỏ của job đã đổi.")
        assert not re.search(r'if\s+\[\s+"\$HIGH"\s+-gt', than), (
            "xuất hiện phép so trên HIGH — policy ngưỡng đã đổi mà chưa ai chốt.")

    def test_binh_luan_khong_con_noi_HIGH_lam_do_moi_PR(self, wf_deps):
        """Bình luận sai là một dạng nợ: nó biện minh cho `if:` đã gỡ.

        Bản cũ viết "15 high … để nó đỏ trên mọi PR", mâu thuẫn với chính dòng
        ngay dưới ("Chỉ ĐỎ ở mức CRITICAL") và với `CRIT -gt 0` trong mã.
        """
        tho = DUONG_WF_DEPS.read_text(encoding="utf-8")
        assert "để nó đỏ trên mọi PR" not in tho, (
            "bình luận cũ còn nguyên — nó nói HIGH làm đỏ mọi PR, điều mà mã "
            "không làm.")

    def test_audit_alarm_GIU_NGUYEN_hanh_vi_tren_push_va_cron(self, wf_deps):
        """Bỏ `if:` ở job dev không được kéo theo job mở issue chạy trên PR."""
        alarm = str(wf_deps["jobs"][JOB_ALARM].get("if", ""))
        assert "pull_request" in alarm, (
            "job %r mất guard pull_request — nó có quyền `issues: write` và sẽ "
            "mở issue từ mỗi PR." % JOB_ALARM)
        assert JOB_DEV_AUDIT in wf_deps["jobs"][JOB_ALARM]["needs"], (
            "`%s.needs` không còn %r" % (JOB_ALARM, JOB_DEV_AUDIT))

    def test_ten_context_cua_hai_job_node_on_dinh(self, wf_deps):
        """Khoá TÊN CONTEXT, không khoá tư cách required.

        ⚠️ Ca này KHÔNG chứng minh `Node.js Dev-scope Advisories` nằm ngoài
        required checks — một tệp YAML không đọc được ruleset, và mọi khẳng
        định kiểu đó ở đây sẽ là suy diễn. Tư cách required phải kiểm bằng API:

            gh api repos/<owner>/<repo>/rulesets/<id> \\
              --jq '.rules[]|select(.type=="required_status_checks")
                    |.parameters.required_status_checks[].context'

        Cái ca này canh được là chuyện khác và vẫn đáng canh: tên context phải
        ỔN ĐỊNH. Ruleset khớp check theo TÊN, nên đổi tên job là âm thầm đưa nó
        ra khỏi (hoặc vào) danh sách required mà không dòng diff nào nói ra —
        `Node.js Dependencies` mà đổi tên thì required check hoá "expected, not
        run" và PR treo vĩnh viễn.
        """
        assert wf_deps["jobs"][JOB_DEV_AUDIT]["name"] == "Node.js Dev-scope Advisories"
        assert wf_deps["jobs"]["node-audit"]["name"] == "Node.js Dependencies"
        assert wf_deps["jobs"]["python-audit"]["name"] == "Python Dependencies"


# ---------------------------------------------------------------------------
# 9. Cặp đôi CƯỠNG CHẾ: bản vá isolation `_worker_id` ↔ selector Batch 15
# ---------------------------------------------------------------------------
#
# Vì sao contract này ở ĐÂY chứ không ở chính tệp socket: nó phải sống trong
# commit THÊM SELECTOR, để revert riêng commit vá mà giữ selector thì CI ĐỎ.
# Đặt chung tệp với bản vá là tự huỷ mục đích — bỏ commit vá là bỏ luôn guard.
#
# `_worker_id` là biến MODULE toàn cục của `app/socket_manager.py`. Ghi vào nó
# mà không khôi phục thì giá trị sống tới hết shard pytest (đơn tiến trình) và
# rò sang mọi tệp chạy sau — trong Tier 2c là `test_socket_offboarding.py`.
#
# ⚠️ Contract TĨNH này KHÔNG thay thế phép khôi phục ĐỘNG. Nó chứng minh mã
# không chứa dạng ghi nguy hiểm; fixture `_cam_ro_worker_id` trong chính tệp
# socket mới là thứ đo hành vi lúc chạy. Hai thứ bù nhau, không thay nhau.

DUONG_SOCKET_FD_TUONG_DOI = "tests/security/test_socket_force_disconnect.py"
DUONG_SOCKET_FD = GOC / "Backend_FastAPI" / DUONG_SOCKET_FD_TUONG_DOI
TEN_BIEN_WORKER = "_worker_id"


def _ghi_khong_khoi_phuc(tho: str) -> list[tuple[int, str]]:
    """[(dòng, mô tả)] cho các phép ghi ``_worker_id`` thuộc **những DẠNG GHI
    TĨNH ĐÃ BIẾT** mà không tự khôi phục.

    ⚠️ PHẠM VI — đọc trước khi tin kết quả
    =====================================
    Hàm này khớp theo HÌNH DẠNG AST của một tập hữu hạn các dạng viết đã liệt
    kê dưới đây. Nó **KHÔNG** là phép chứng minh "không thể ghi ``_worker_id``
    theo cách nào khác". Nằm NGOÀI mô hình, không được tuyên bố là đã canh:

    * ``exec`` / ``eval`` / chuỗi dựng lúc chạy;
    * ``globals()`` / ``sys.modules[...]`` / ``importlib`` rồi ghi gián tiếp;
    * alias hay dataflow nhiều bước (``f = sm; g = f; g._worker_id = …``),
      ngoài đúng MỘT bước alias của ``setattr`` nói ở W2;
    * mọi phép ghi phát sinh từ hàm/thư viện khác được gọi tới.

    Hai phép nhận diện hẹp, nói rõ để không ai đọc quá:

    * ``W1b`` **chỉ** phủ ``vars(...)`` và ``.__dict__`` — không phủ subscript
      nói chung;
    * ``MonkeyPatch.context`` nhận diện theo **thân khối lexical**, không theo
      luồng dữ liệu; ``monkeypatch`` nhận theo **quy ước tên fixture**.

    Và nhắc lại cho chắc: **fixture runtime mới là authority** cho những ca
    thực sự được executed — hàm này không đo hành vi.

    BẤT BIẾN PHÂN LỚP — đừng lẫn hai thứ
    ====================================
    * **Contract AST (hàm này)** = chống *revert* bản vá, và canh các **dạng
      ghi tĩnh đã biết**. Nó nói về VĂN BẢN của tệp.
    * **Fixture autouse ``_cam_ro_worker_id``** (trong chính tệp socket) =
      *authority* duy nhất cho rò lúc CHẠY, và chỉ cho những ca **thực sự được
      executed**.
    * **KHÔNG** dùng kết quả của hàm này để tuyên bố bất cứ điều gì về
      restoration lúc chạy. Sạch ở đây chỉ có nghĩa "không thấy dạng tĩnh đã
      biết", không có nghĩa "không rò".

    Các dạng bị bắt
    ===============
    * **W1** ``Assign`` / ``AnnAssign`` / ``AugAssign`` mà ĐÍCH là
      ``Attribute(attr="_worker_id")`` — ``sm._worker_id = …``,
      ``sm._worker_id: str = …``, ``sm._worker_id += …``. Khớp theo tên thuộc
      tính nên gốc là ``sm``, ``X`` hay ``app.socket_manager`` đều bị bắt.
    * **W1b** cùng ba loại gán nhưng ĐÍCH là ``Subscript`` có khoá hằng
      ``"_worker_id"`` **VÀ** gốc của subscript là **đúng một trong hai** dạng
      ghi vào không gian tên đối tượng: ``vars(<expr>)[...]`` hoặc
      ``<expr>.__dict__[...]``. Cố ý **KHÔNG** bắt mọi subscript chỉ vì trùng
      khoá — ``local_cache["_worker_id"] = …`` là dict thường, không phải phép
      ghi vào module, và báo nó là dương tính giả.
    * **W2** ``setattr(<gì đó>, "_worker_id", …)``, kể cả qua **một bước**
      alias (``gan = setattr`` rồi ``gan(...)``). Hai miễn trừ, và chỉ hai:

      - receiver tên ``monkeypatch`` — miễn theo **QUY ƯỚC ĐẶT TÊN của fixture
        pytest**, KHÔNG phải type inference: hàm này không biết và không suy ra
        kiểu của bất kỳ biểu thức nào. Một biến tên ``monkeypatch`` mà không
        phải fixture sẽ lọt, và đó là giới hạn đã biết của quy ước.
      - tên do ``with pytest.MonkeyPatch.context() as <tên>`` ràng buộc, và
        **chỉ khi lời gọi nằm LEXICALLY BÊN TRONG thân của đúng khối ``with``
        ấy**. Ra khỏi thân khối — dù cùng hàm hay ở hàm khác — context đã
        thoát, giá trị đã được hoàn tác, nên một ``mp.setattr(...)`` ở đó là
        ghi KHÔNG khôi phục và bị bắt.
    * **W3** patcher ``patch`` / ``patch.object`` nhắc tới ``"_worker_id"`` —
      cả dạng đối số tên (``patch.object(sm, "_worker_id", …)``) lẫn **dạng
      chuỗi đường dẫn** (``patch("app.socket_manager._worker_id", …)``) — mà
      KHÔNG ở vị trí tự khôi phục, tức không phải ``withitem.context_expr`` và
      không phải decorator. Bắt ``…​.start()`` không ``stop`` và patcher gán ra
      biến rồi ``.start()``.
    """
    cay = ast.parse(tho)

    def _la_ten_worker(v) -> bool:
        """Hằng chuỗi trỏ tới `_worker_id`: tên trần hoặc đuôi đường dẫn."""
        return isinstance(v, str) and (
            v == TEN_BIEN_WORKER or v.endswith("." + TEN_BIEN_WORKER)
        )

    def _la_khong_gian_ten(goc: ast.AST) -> bool:
        """Gốc subscript có phải KHÔNG GIAN TÊN của một đối tượng không?

        Đúng hai dạng: ``vars(<expr>)`` và ``<expr>.__dict__``. Một dict thường
        trùng khoá (``local_cache["_worker_id"]``) KHÔNG phải phép ghi vào
        module và không được báo.
        """
        if (
            isinstance(goc, ast.Call)
            and isinstance(goc.func, ast.Name)
            and goc.func.id == "vars"
        ):
            return True
        return isinstance(goc, ast.Attribute) and goc.attr == "__dict__"

    cho_phep: set[int] = set()
    # `mp_than[tên]` = tập id các nút nằm LEXICALLY trong thân khối `with
    # pytest.MonkeyPatch.context() as <tên>`. Miễn trừ chỉ áp trong tập ấy —
    # ra ngoài thân khối thì context đã thoát và giá trị đã được hoàn tác.
    mp_than: dict[str, set[int]] = {}
    alias_setattr: set[str] = set()  # MỘT bước: `gan = setattr`
    for nut in ast.walk(cay):
        if isinstance(nut, (ast.With, ast.AsyncWith)):
            for muc in nut.items:
                cho_phep.add(id(muc.context_expr))
                # `with pytest.MonkeyPatch.context() as mp:` → `mp` được miễn,
                # NHƯNG chỉ bên trong thân khối này.
                if (
                    isinstance(muc.context_expr, ast.Call)
                    and "MonkeyPatch.context" in ast.unparse(muc.context_expr.func)
                    and isinstance(muc.optional_vars, ast.Name)
                ):
                    trong = mp_than.setdefault(muc.optional_vars.id, set())
                    for than in nut.body:
                        for con in ast.walk(than):
                            trong.add(id(con))
        if isinstance(nut, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for dec in nut.decorator_list:
                cho_phep.add(id(dec))
        if (
            isinstance(nut, ast.Assign)
            and isinstance(nut.value, ast.Name)
            and nut.value.id == "setattr"
        ):
            for d in nut.targets:
                if isinstance(d, ast.Name):
                    alias_setattr.add(d.id)

    def _nhac_hang(goi: ast.Call) -> bool:
        moi = list(goi.args) + [k.value for k in goi.keywords]
        return any(
            isinstance(a, ast.Constant) and _la_ten_worker(a.value) for a in moi
        )

    def _duoi(goi: ast.Call) -> str:
        f = goi.func
        if isinstance(f, ast.Attribute):
            return f.attr
        return f.id if isinstance(f, ast.Name) else ""

    vi_pham: list[tuple[int, str]] = []
    for nut in ast.walk(cay):
        if isinstance(nut, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            dich = nut.targets if isinstance(nut, ast.Assign) else [nut.target]
            for d in dich:
                if isinstance(d, ast.Attribute) and d.attr == TEN_BIEN_WORKER:
                    vi_pham.append((nut.lineno, "gán trần: %s" % ast.unparse(d)))
                elif (
                    isinstance(d, ast.Subscript)
                    and isinstance(d.slice, ast.Constant)
                    and _la_ten_worker(d.slice.value)
                    and _la_khong_gian_ten(d.value)
                ):
                    vi_pham.append(
                        (nut.lineno, "ghi qua __dict__/vars: %s" % ast.unparse(d))
                    )
            continue
        if not isinstance(nut, ast.Call) or not _nhac_hang(nut):
            continue
        f = nut.func
        ten_goi = ast.unparse(f)
        la_setattr = (isinstance(f, ast.Name) and f.id in {"setattr"} | alias_setattr) or (
            isinstance(f, ast.Attribute) and f.attr == "setattr"
        )
        if la_setattr:
            duoc_mien = False
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                ten_nhan = f.value.id
                # (a) quy ước đặt tên fixture pytest — KHÔNG phải type inference
                if ten_nhan == "monkeypatch":
                    duoc_mien = True
                # (b) `mp` của MonkeyPatch.context, CHỈ trong thân khối `with`
                elif id(nut) in mp_than.get(ten_nhan, ()):
                    duoc_mien = True
            if not duoc_mien:
                vi_pham.append((nut.lineno, "setattr không khôi phục: %s" % ten_goi))
        elif _duoi(nut) in ("object", "patch") or ten_goi.endswith("patch"):
            if id(nut) not in cho_phep:
                vi_pham.append(
                    (nut.lineno, "patcher ngoài `with`/decorator: %s" % ten_goi)
                )
    return sorted(vi_pham)


#: Hai dạng ghi ``_worker_id`` HỢP LỆ vì có CẤU TRÚC PHỤC HỒI riêng. Cả hai
#: từng bị bộ dò bắt nhầm; giữ lại đây làm ca hồi quy, dùng ĐÚNG snippet đã gây
#: dương tính giả.
#:
#:   * ``monkeypatch.setattr`` — fixture của pytest; giá trị cũ được hoàn tác ở
#:     TEARDOWN của fixture, tự động, kể cả khi ca ném exception.
#:   * ``pytest.MonkeyPatch.context()`` — context manager; hoàn tác khi THOÁT
#:     khối ``with``, cũng kể cả khi thân khối ném.
#: Ngoài ra còn dạng KHÔNG PHẢI phép ghi vào module — sạch vì lý do khác hẳn:
#: một dict thường tình cờ trùng khoá. Báo nó là dương tính giả.
DANG_PHAI_SACH = (
    (
        "monkeypatch fixture",
        'def t(monkeypatch):\n    monkeypatch.setattr(sm, "_worker_id", "w")\n',
    ),
    (
        "MonkeyPatch.context() — gọi TRONG thân with",
        "def t():\n"
        "    with pytest.MonkeyPatch.context() as mp:\n"
        '        mp.setattr(sm, "_worker_id", "w")\n',
    ),
    (
        "dict thường trùng khoá — không phải ghi vào module",
        "def t():\n"
        "    local_cache = {}\n"
        '    local_cache["_worker_id"] = "metadata-only"\n',
    ),
)

#: Các DẠNG GHI TĨNH ĐÃ BIẾT mà bộ dò phải bắt. Danh sách này là hợp đồng của
#: chính bộ dò: mỗi mục từng là một đường lách thật.
DANG_GHI_PHAI_BAT = (
    ("gán trần", 'def t():\n    sm._worker_id = "w"\n'),
    ("AnnAssign", 'def t():\n    sm._worker_id: str = "w"\n'),
    ("AugAssign", 'def t():\n    sm._worker_id += "w"\n'),
    ("alias module khác", 'def t():\n    X._worker_id = "w"\n'),
    ("vars()", 'def t():\n    vars(sm)["_worker_id"] = "w"\n'),
    ("__dict__", 'def t():\n    sm.__dict__["_worker_id"] = "w"\n'),
    ("setattr trần", 'def t():\n    setattr(sm, "_worker_id", "w")\n'),
    (
        "alias setattr một bước",
        'def t():\n    gan = setattr\n    gan(sm, "_worker_id", "w")\n',
    ),
    (
        "patcher .start() không stop",
        'def t():\n    patch.object(sm, "_worker_id", "w").start()\n',
    ),
    (
        "patcher gán ra biến rồi start",
        'def t():\n    p = patch.object(sm, "_worker_id", "w")\n    p.start()\n',
    ),
    (
        "patch dạng chuỗi đường dẫn, ngoài with",
        'def t():\n    patch("app.socket_manager._worker_id", "w").start()\n',
    ),
    # Hai ca LEXICAL SCOPE: `mp` chỉ được miễn TRONG thân khối `with`. Ra khỏi
    # thân, context đã thoát và giá trị đã hoàn tác ⇒ ghi ở đó là ghi không
    # khôi phục. Trước khi vá, cả hai lọt qua bộ dò.
    (
        "mp dùng NGOÀI with, cùng hàm",
        "def a():\n"
        "    with pytest.MonkeyPatch.context() as mp:\n"
        "        pass\n"
        '    mp.setattr(sm, "_worker_id", "w")\n',
    ),
    (
        "mp dùng ở HÀM KHÁC",
        "def a():\n"
        "    with pytest.MonkeyPatch.context() as mp:\n"
        "        pass\n"
        "\n"
        "def b():\n"
        '    mp.setattr(sm, "_worker_id", "w")\n',
    ),
)


class TestCapDoiIsolationWorkerId:
    """Bốn bất biến RIÊNG BIỆT — cố ý không gộp, để đỏ ở đâu biết ngay vì gì."""

    def test_khong_ghi_tran_worker_id(self):
        """Bất biến 1: mọi phép ghi ``_worker_id`` phải TỰ KHÔI PHỤC."""
        assert DUONG_SOCKET_FD.is_file(), "thiếu %s" % DUONG_SOCKET_FD
        xau = _ghi_khong_khoi_phuc(DUONG_SOCKET_FD.read_text(encoding="utf-8"))
        assert xau == [], (
            "%s ghi `%s` mà KHÔNG tự khôi phục ở %d vị trí:\n  %s\n"
            "`%s` là biến MODULE toàn cục; pytest chạy đơn tiến trình nên giá "
            "trị rò tới hết shard, sang cả `test_socket_offboarding.py` đứng sau "
            "trong Tier 2c. Dùng `patch.object(sm, \"%s\", …)` trong `with`, hoặc "
            "`monkeypatch.setattr`."
            % (
                DUONG_SOCKET_FD_TUONG_DOI,
                TEN_BIEN_WORKER,
                len(xau),
                "\n  ".join("dòng %d — %s" % (d, m) for d, m in xau),
                TEN_BIEN_WORKER,
                TEN_BIEN_WORKER,
            )
        )

    def test_tep_socket_force_disconnect_o_tier_2c(self, cac_leg):
        """Bất biến 2: tệp còn whole-file, và ở ĐÚNG Tier 2c.

        Đọc từ ma trận YAML thật, không grep tên tệp.
        """
        assert DUONG_SOCKET_FD_TUONG_DOI in _selector_whole_file(cac_leg), (
            "%s phải có selector WHOLE-FILE: bất biến 1 chỉ có nghĩa khi tệp "
            "thật sự được một shard chạy." % DUONG_SOCKET_FD_TUONG_DOI
        )
        tier = _tier_cua(cac_leg, DUONG_SOCKET_FD_TUONG_DOI)
        assert tier and tier.startswith("Tier 2c"), (
            "%s phải ở Tier 2c (thấy %r): nó dùng chung `app.socket_manager` với "
            "`test_socket_offboarding.py` — hai tệp phải cùng một shard để bất "
            "biến isolation được kiểm ở đúng nơi rò có thể xảy ra."
            % (DUONG_SOCKET_FD_TUONG_DOI, tier)
        )

    @pytest.mark.parametrize("nhan,ma", DANG_PHAI_SACH, ids=lambda x: x)
    def test_dang_hop_le_khong_bi_bat(self, nhan, ma):
        """Bất biến 3 (HỒI QUY): dạng hợp lệ không được báo sai.

        Mỗi snippet dưới đây từng bị bộ dò bắt nhầm — hoặc vì nó CÓ cấu trúc
        phục hồi, hoặc vì nó không hề là phép ghi vào module. Một guard hay báo
        sai sẽ bị người ta tắt đi; dương tính giả cũng là lỗi, không phải "thận
        trọng".
        """
        assert _ghi_khong_khoi_phuc(ma) == [], (
            "%s bị bắt NHẦM: đây là dạng hợp lệ" % nhan
        )

    @pytest.mark.parametrize("nhan,ma", DANG_GHI_PHAI_BAT, ids=lambda x: x)
    def test_bo_do_bat_cac_dang_ghi_tinh_da_biet(self, nhan, ma):
        """Bất biến 4: bộ dò phải bắt từng dạng ghi tĩnh đã biết.

        Canh chính bộ dò. Không có ca này thì một lần "dọn dẹp" làm hụt phép
        khớp sẽ khiến bất biến 1 xanh vĩnh viễn mà chẳng canh gì.
        """
        assert _ghi_khong_khoi_phuc(ma) != [], (
            "bộ dò KHÔNG bắt được dạng %r — đường lách này đã mở lại" % nhan
        )


# ---------------------------------------------------------------------------
# 12. `workflow_dispatch` cho HAI cổng PR (23-11-2026)
# ---------------------------------------------------------------------------
#
# Owner muốn chạy cổng backend + frontend trên nhánh `ci/*` đã đẩy mà KHÔNG mở
# PR. Thêm một trigger dễ làm hỏng NGẦM bốn thứ — mỗi thứ một nhóm ca riêng:
#
#   A. hành vi `pull_request` bị đổi kèm (types / paths / thêm khoá lọc), hoặc
#      một sự kiện khác (`push`, `pull_request_target`) lẻn vào cùng lượt sửa;
#   B. lượt dispatch mang tên required check ⇒ có thể thoả required check của
#      một PR trùng SHA, dù nó THIẾU hai guard dựa trên PR;
#   C. hai guard dựa trên PR chết trên dispatch (`BASE_SHA` rỗng ⇒ đỏ vì lý do
#      sai), hoặc tệ hơn: nhánh "không áp" của dispatch lan sang lượt PR;
#   D. dispatch mở thêm quyền — token ghi, secret, environment.
#
# Đọc bằng loader NGHIÊM NGẶT (`prc._LoaderNghiemNgat`): `safe_load` im lặng
# giữ bản CUỐI của khoá trùng, nên một `name:` thứ hai dán nhầm vào job gom sẽ
# che mất cái thứ nhất mà phép kiểm vẫn xanh.

DUONG_WF_FE = GOC / ".github" / "workflows" / "frontend-test.yml"

#: Hai cổng PR ↔ tệp workflow; khoá là id của tham số hoá.
HAI_CONG_PR = {"backend": DUONG_WF, "frontend": DUONG_WF_FE}
CAC_CONG = sorted(HAI_CONG_PR)

#: `pull_request.types` của CẢ HAI cổng. CỐ Ý không có `edited` — lý do ở chú
#: thích `types:` của backend-test.yml (lỗ ấy được bịt ở dependency-audit.yml).
TYPES_PR_HAI_CONG = frozenset({"opened", "synchronize", "reopened", "ready_for_review"})

#: Ảnh chụp `pull_request.paths` tại main `df4bf025`. So bằng TẬP CON có chủ ý:
#: BỚT một đường ⇒ cổng mù với đúng đường ấy (CLAUDE.md §11) ⇒ ĐỎ; THÊM đường
#: chỉ làm cổng chạy NHIỀU hơn nên không phải sửa hằng này.
PATHS_PR_TOI_THIEU = {
    "backend": (
        "Backend_FastAPI/**", "frontend/**", ".github/workflows/**",
        ".github/dependabot.yml", ".github/scripts/**", "scripts/**",
        "docker-compose.yml", "docker-compose.override.yml",
        "docker-compose.rollback.yml", ".env.production.example", "nginx/**",
        "tests-e2e/**", "ops/**", ".gitignore",
        "Documents/ADMISSION_PRODUCTION_REPLACEMENT_RUNBOOK.md",
        "Documents/PRODUCTION_DEPLOY_GUIDE.md", "CLAUDE.md", "AGENTS.md",
    ),
    "frontend": (
        "frontend/**", "Backend_FastAPI/**", ".github/workflows/**",
        ".github/dependabot.yml", ".github/scripts/**", "scripts/**",
        "tests-e2e/**",
    ),
}

#: Context mà ruleset 16381130 của `main` đòi, đọc API 23-11-2026. Cùng lượt
#: còn `Python Dependencies` + `Node.js Dependencies` — thuộc
#: dependency-audit.yml, workflow KHÔNG có `workflow_dispatch`.
REQUIRED_BACKEND = "pytest"
REQUIRED_FRONTEND = frozenset({"Build", "Check (type+lint+test)"})
REQUIRED_HAI_CONG = REQUIRED_FRONTEND | {REQUIRED_BACKEND}

#: Hình dạng DUY NHẤT được nhận cho tên job mang required context: lượt PR ⇒
#: đúng tên required; sự kiện khác ⇒ `format()` chèn TÊN SỰ KIỆN vào.
_MAU_TEN_GOM_BE = re.compile(
    r"\$\{\{ github\.event_name == 'pull_request' && '(?P<pr>[^']+)' \|\| "
    r"format\('(?P<khac>[^']*)', github\.event_name\) \}\}"
)
_MAU_TEN_FE = re.compile(
    r"\$\{\{ github\.event_name == 'pull_request' && matrix\.task\.name \|\| "
    r"format\('(?P<khac>[^']*)', matrix\.task\.name, github\.event_name\) \}\}"
)

#: Sự kiện KHÔNG phải PR để thử tên check và thân bước guard.
#: `pull_request_target` có mặt vì nó là sự kiện nguy hiểm nhất có thể lẻn vào
#: (token ghi + secret chạy trên mã của PR).
SU_KIEN_KHAC_PR = ("workflow_dispatch", "push", "schedule", "pull_request_target")

SHA_BASE_GIA = "a" * 40
SHA_HEAD_GIA = "b" * 40
SHA_MERGE_GIA = "c" * 40

#: Lệnh mà MỖI guard phải gọi trên lượt `pull_request`, ĐÚNG thứ tự — như stub
#: `git` / `python` ghi lại (tên lệnh + đối số).
GOI_PR_CUA_GUARD = {
    "visibility": [
        "git fetch --no-tags --depth=1 origin " + SHA_BASE_GIA,
        "python " + DUONG_SCRIPT_TRONG_WF,
    ],
    "skip_directive": [
        "python .github/scripts/deploy_change_classifier.py check-skip-directives"
        " --base %s --head %s" % (SHA_BASE_GIA, SHA_HEAD_GIA),
    ],
}
CAC_GUARD = sorted(GOI_PR_CUA_GUARD)


def _format_gha(mau: str, *doi_so: str) -> str:
    """`format()` của GitHub Expressions, đủ cho dạng `{0}` / `{1}` dùng ở đây."""
    for i, gia_tri in enumerate(doi_so):
        mau = mau.replace("{%d}" % i, gia_tri)
    return mau


def _moi_chuoi(nut):
    """Mọi chuỗi (khoá lẫn giá trị) trong cây YAML đã nạp — comment YAML không có ở đây."""
    if isinstance(nut, dict):
        for khoa, gia_tri in nut.items():
            yield from _moi_chuoi(khoa)
            yield from _moi_chuoi(gia_tri)
    elif isinstance(nut, list):
        for gia_tri in nut:
            yield from _moi_chuoi(gia_tri)
    elif isinstance(nut, str):
        yield nut


@pytest.fixture(scope="module")
def hai_cong(prc) -> dict:
    return {
        ten: prc.yaml.load(duong.read_text(encoding="utf-8"),
                           Loader=prc._LoaderNghiemNgat)
        for ten, duong in HAI_CONG_PR.items()
    }


def _buoc_guard(wf_be: dict, loai: str) -> dict:
    """Tìm bước guard theo THÂN lệnh (đã bỏ comment shell), không theo tên bước."""
    if loai == "visibility":
        job, dau_hieu = JOB_SHARD, DUONG_SCRIPT_TRONG_WF
    else:
        job, dau_hieu = JOB_CONTRACT, "check-skip-directives"
    khop = [b for b in wf_be["jobs"][job]["steps"]
            if dau_hieu in _than_khong_comment_shell(str(b.get("run", "")))]
    assert len(khop) == 1, (
        "job %r phải có ĐÚNG MỘT bước gọi %r, thấy %d" % (job, dau_hieu, len(khop)))
    return khop[0]


def _stub(bien_rc: str) -> bytes:
    """Stub ghi `<tên lệnh> <đối số>` vào `$STUB_LOG`, rồi trả `$<bien_rc>`
    (mặc định 0). Một đối số RỖNG ⇒ 97, như lệnh thật: `git fetch origin ""`
    và `check-skip-directives --base ""` đều từ chối SHA rỗng — đúng cách hai
    guard cũ chết trên lượt dispatch."""
    return (
        "#!/bin/sh\n"
        'printf \'%s %s\\n\' "${0##*/}" "$*" >> "$STUB_LOG"\n'
        'for a in "$@"; do [ -n "$a" ] || exit 97; done\n'
        'exit "${' + bien_rc + ':-0}"\n'
    ).encode("utf-8")


def _chay_than_buoc(than: str, su_kien: str, thu_muc: pathlib.Path,
                    lenh_do: str | None = None):
    """Chạy thân `run:` như runner Linux (`bash -e`, mặc định khi bước không khai
    `shell:`), với `git` / `python` / `python3` là stub ghi lại lời gọi.

    `lenh_do` = tên lệnh mà stub của nó trả mã 1. Trả (mã thoát, stdout+stderr,
    danh sách lời gọi theo thứ tự). Đo HÀNH VI của thân bước, không khớp chuỗi:
    nhét lời gọi guard vào `echo`, thêm `|| true`, hay đổi điều kiện `case` đều
    giữ nguyên mọi chuỗi mà phép khớp văn bản tìm.

    Ngoài `pull_request`, `github.event.pull_request.*` KHÔNG tồn tại nên bốn
    biến lấy từ đó là chuỗi rỗng — dựng đúng như vậy, không mớm SHA giả: mớm
    SHA thì bản workflow CŨ (gọi guard vô điều kiện) cũng "thoát 0" trên
    dispatch và ca dispatch mất sức phân biệt. `github.sha` thì luôn có.
    """
    la_pr = su_kien == "pull_request"
    bash = shutil.which("bash")
    if bash is None:
        assert not os.environ.get("CI"), "runner CI phải có bash — không đo được thân bước"
        pytest.skip("không có bash để chạy thân bước")
    stub = thu_muc / "stub"
    stub.mkdir()
    for ten in ("git", "python", "python3"):
        duong = stub / ten
        duong.write_bytes(_stub("STUB_RC_" + ten.upper()))
        duong.chmod(0o755)
    tep = thu_muc / "than.sh"
    tep.write_bytes(than.encode("utf-8"))
    nhat_ky = thu_muc / "goi.log"
    env = dict(os.environ)
    # `--noprofile --norc` KHÔNG chặn `BASH_ENV`: shell không tương tác vẫn
    # nạp tệp nó trỏ tới. Gỡ để thân bước chạy đúng như trên runner sạch.
    for ten in ("BASH_ENV", "ENV", "STUB_RC_GIT", "STUB_RC_PYTHON", "STUB_RC_PYTHON3"):
        env.pop(ten, None)
    env.update({
        "PATH": str(stub) + os.pathsep + env.get("PATH", ""),
        "STUB_LOG": str(nhat_ky),
        "GITHUB_EVENT_NAME": su_kien,
        "BASE_SHA": SHA_BASE_GIA if la_pr else "",
        "HEAD_SHA": SHA_HEAD_GIA if la_pr else "",
        "MERGE_SHA": SHA_MERGE_GIA,
        "PR_TITLE": "tieu de PR" if la_pr else "",
        "PR_BODY": "",
    })
    if lenh_do is not None:
        env["STUB_RC_" + lenh_do.upper()] = "1"
    kq = subprocess.run(
        [bash, "--noprofile", "--norc", "-e", str(tep)],
        cwd=thu_muc, env=env, capture_output=True, timeout=60,
    )
    ra = (kq.stdout + kq.stderr).decode("utf-8", errors="replace")
    goi = (nhat_ky.read_text(encoding="utf-8").splitlines()
           if nhat_ky.exists() else [])
    return kq.returncode, ra, goi


class TestWorkflowDispatchHaiCongPR:
    """Hai cổng PR nhận `workflow_dispatch` mà KHÔNG đổi gì của lượt PR."""

    # --- A. trigger ------------------------------------------------------------

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_co_workflow_dispatch(self, hai_cong, cong):
        assert "workflow_dispatch" in _khoi_on(hai_cong[cong]), (
            "%s mất `workflow_dispatch` — `gh workflow run ... --ref ci/<nhánh>` "
            "sẽ bị từ chối, nhánh `ci/*` không chạy được cổng này nữa."
            % HAI_CONG_PR[cong].name)

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_workflow_dispatch_khong_co_input(self, hai_cong, cong):
        """Không input nào — nhất là `tiers` (lý do ở chú thích khối `on:`).

        Một input chọn lát trên required gate là một đường để bỏ chạy test mà
        vẫn xanh. Muốn thêm thì sửa ca này CÓ CHỦ Ý, kèm cổng đối chiếu lát
        được chọn ↔ lát thật sự chạy.
        """
        gia_tri = _khoi_on(hai_cong[cong]).get("workflow_dispatch")
        assert gia_tri is None or gia_tri == {}, (
            "%s: `workflow_dispatch` khai %r — cổng PR không nhận input."
            % (HAI_CONG_PR[cong].name, gia_tri))

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_chi_hai_su_kien_pull_request_va_workflow_dispatch(self, hai_cong, cong):
        su_kien = sorted(str(k) for k in _khoi_on(hai_cong[cong]))
        assert su_kien == ["pull_request", "workflow_dispatch"], (
            "%s nhận sự kiện %r. `push` làm cổng chạy trùng; `pull_request_target` "
            "trao token ghi + secret cho mã của PR. Thêm sự kiện là quyết định "
            "riêng, không đi kèm lượt sửa trigger dispatch."
            % (HAI_CONG_PR[cong].name, su_kien))

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_pull_request_chi_khai_types_va_paths(self, hai_cong, cong):
        pr = _khoi_on(hai_cong[cong]).get("pull_request")
        assert isinstance(pr, dict) and sorted(pr) == ["paths", "types"], (
            "%s: `pull_request` phải khai ĐÚNG `types` + `paths`, thấy %r — một "
            "`branches:` / `paths-ignore:` thêm vào âm thầm thu hẹp cổng."
            % (HAI_CONG_PR[cong].name, pr))

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_pull_request_types_giu_nguyen(self, hai_cong, cong):
        types = _khoi_on(hai_cong[cong])["pull_request"].get("types")
        assert (isinstance(types, list) and len(types) == len(set(types))
                and set(types) == TYPES_PR_HAI_CONG), (
            "%s: `pull_request.types` = %r, phải là %s."
            % (HAI_CONG_PR[cong].name, types, sorted(TYPES_PR_HAI_CONG)))

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_pull_request_paths_khong_mat_duong_nao(self, hai_cong, cong):
        paths = _khoi_on(hai_cong[cong])["pull_request"].get("paths")
        assert isinstance(paths, list), "%s: `paths` không phải danh sách" % cong
        thieu = [p for p in PATHS_PR_TOI_THIEU[cong] if p not in paths]
        assert not thieu, (
            "%s: `pull_request.paths` MẤT %r — PR chỉ chạm các đường ấy sẽ không "
            "kích hoạt cổng, required check treo hoặc guard không bao giờ chạy."
            % (HAI_CONG_PR[cong].name, thieu))

    # --- B. tên required check ---------------------------------------------------

    def test_ten_required_check_chi_tren_pull_request_backend(self, hai_cong):
        ten = str(hai_cong["backend"]["jobs"]["pytest"].get("name", ""))
        m = _MAU_TEN_GOM_BE.fullmatch(ten.strip())
        assert m, (
            "tên job gom `pytest` phải có dạng `${{ github.event_name == "
            "'pull_request' && 'pytest' || format('...{0}...', github.event_name) }}`"
            ", thấy %r. Tên tĩnh `pytest` ⇒ lượt dispatch (thiếu hai guard dựa "
            "trên PR) thoả required check của một PR trùng SHA." % ten)
        assert m.group("pr") == REQUIRED_BACKEND, (
            "lượt PR mang tên %r — ruleset đòi đúng %r, PR sẽ treo 'expected'."
            % (m.group("pr"), REQUIRED_BACKEND))
        assert "{0}" in m.group("khac"), "tên ngoài PR phải chèn tên sự kiện"
        for su_kien in SU_KIEN_KHAC_PR:
            ngoai_pr = _format_gha(m.group("khac"), su_kien)
            assert ngoai_pr not in REQUIRED_HAI_CONG, (
                "sự kiện %r cho tên %r — trùng required context." % (su_kien, ngoai_pr))

    def test_ten_required_check_chi_tren_pull_request_frontend(self, hai_cong):
        job = hai_cong["frontend"]["jobs"]["fe-check"]
        ten = str(job.get("name", ""))
        m = _MAU_TEN_FE.fullmatch(ten.strip())
        assert m, (
            "tên job `fe-check` phải có dạng `${{ github.event_name == 'pull_request'"
            " && matrix.task.name || format('{0} ... {1}', matrix.task.name, "
            "github.event_name) }}`, thấy %r." % ten)
        assert "{0}" in m.group("khac") and "{1}" in m.group("khac"), (
            "tên ngoài PR phải chèn CẢ tên task lẫn tên sự kiện, thấy %r"
            % m.group("khac"))
        for task in job["strategy"]["matrix"]["task"]:
            for su_kien in SU_KIEN_KHAC_PR:
                ngoai_pr = _format_gha(m.group("khac"), str(task.get("name")), su_kien)
                assert ngoai_pr not in REQUIRED_HAI_CONG, (
                    "task %r, sự kiện %r cho tên %r — trùng required context."
                    % (task.get("name"), su_kien, ngoai_pr))

    def test_ten_task_frontend_dung_hai_required_context(self, hai_cong):
        """Lượt PR lấy tên check từ `matrix.task.name` — đổi chữ là PR treo."""
        ten = [t.get("name") for t in
               hai_cong["frontend"]["jobs"]["fe-check"]["strategy"]["matrix"]["task"]]
        assert len(ten) == len(set(ten)) and set(ten) == REQUIRED_FRONTEND, (
            "tên task %r phải đúng hai required context %s"
            % (ten, sorted(REQUIRED_FRONTEND)))

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_khong_job_nao_khac_mang_ten_required(self, hai_cong, cong):
        """Job không khai `name:` thì check mang ĐÚNG id job. Một job mới tên
        tĩnh `pytest` / `Build` thoả required check trên MỌI sự kiện."""
        giu = {"backend": "pytest", "frontend": "fe-check"}[cong]
        trung = sorted(
            "%s → %r" % (jid, job.get("name", jid))
            for jid, job in hai_cong[cong]["jobs"].items()
            if jid != giu and str(job.get("name", jid)) in REQUIRED_HAI_CONG)
        assert not trung, "%s: job ngoài job gom mang tên required: %s" % (cong, trung)

    # --- C. hai guard dựa trên PR: chạy THẬT thân bước ---------------------------

    @pytest.mark.parametrize("loai", CAC_GUARD)
    def test_pr_goi_guard_dung_lenh_dung_thu_tu(self, hai_cong, loai, tmp_path):
        than = str(_buoc_guard(hai_cong["backend"], loai)["run"])
        rc, ra, goi = _chay_than_buoc(than, "pull_request", tmp_path)
        assert rc == 0, "lượt PR, guard xanh mà bước đỏ (rc=%d):\n%s" % (rc, ra)
        assert goi == GOI_PR_CUA_GUARD[loai], (
            "lượt PR phải gọi ĐÚNG %r, thấy %r — guard %s không còn chạy (hoặc "
            "chạy sai đối số) trên PR." % (GOI_PR_CUA_GUARD[loai], goi, loai))

    @pytest.mark.parametrize("loai,lenh", [
        (loai, lenh.split()[0])
        for loai in CAC_GUARD for lenh in GOI_PR_CUA_GUARD[loai]
    ])
    def test_pr_lenh_guard_do_thi_buoc_do(self, hai_cong, loai, lenh, tmp_path):
        than = str(_buoc_guard(hai_cong["backend"], loai)["run"])
        rc, ra, goi = _chay_than_buoc(than, "pull_request", tmp_path, lenh_do=lenh)
        assert any(g.split()[0] == lenh for g in goi), (
            "lệnh %r không được gọi — ca này không đo được gì: %r" % (lenh, goi))
        assert rc != 0, (
            "guard %s: `%s` trả 1 mà bước vẫn rc=0 — lỗi bị nuốt (`|| true`, "
            "`set +e`, lời gọi không phải lệnh cuối…), cổng thành fail-open:\n%s"
            % (loai, lenh, ra))

    @pytest.mark.parametrize("loai", CAC_GUARD)
    def test_dispatch_thoat_0(self, hai_cong, loai, tmp_path):
        than = str(_buoc_guard(hai_cong["backend"], loai)["run"])
        rc, ra, _ = _chay_than_buoc(than, "workflow_dispatch", tmp_path)
        assert rc == 0, (
            "lượt workflow_dispatch: guard %s phải không áp và thoát 0, thấy "
            "rc=%d:\n%s" % (loai, rc, ra))

    @pytest.mark.parametrize("loai", CAC_GUARD)
    def test_dispatch_khong_goi_guard(self, hai_cong, loai, tmp_path):
        than = str(_buoc_guard(hai_cong["backend"], loai)["run"])
        _, _, goi = _chay_than_buoc(than, "workflow_dispatch", tmp_path)
        assert goi == [], (
            "lượt workflow_dispatch gọi %r — không có PR nên `BASE_SHA` rỗng, "
            "guard %s sẽ đỏ vì lý do sai." % (goi, loai))

    @pytest.mark.parametrize("loai", CAC_GUARD)
    def test_dispatch_bao_notice_khong_bao_loi(self, hai_cong, loai, tmp_path):
        than = str(_buoc_guard(hai_cong["backend"], loai)["run"])
        _, ra, _ = _chay_than_buoc(than, "workflow_dispatch", tmp_path)
        assert "::notice::" in ra and "::error::" not in ra, (
            "lượt workflow_dispatch phải NÓI RÕ guard %s không áp (`::notice::`), "
            "không im lặng, không `::error::`:\n%s" % (loai, ra))

    @pytest.mark.parametrize("loai", CAC_GUARD)
    @pytest.mark.parametrize(
        "su_kien", [s for s in SU_KIEN_KHAC_PR if s != "workflow_dispatch"] + [""])
    def test_su_kien_la_thi_do(self, hai_cong, loai, su_kien, tmp_path):
        """Sự kiện chưa được thiết kế cho ⇒ ĐỎ, không đoán là PR hay dispatch."""
        than = str(_buoc_guard(hai_cong["backend"], loai)["run"])
        rc, ra, _ = _chay_than_buoc(than, su_kien, tmp_path)
        assert rc != 0, (
            "sự kiện %r: guard %s thoát 0 — một trigger mới thêm sau này sẽ lặng "
            "lẽ bỏ qua guard:\n%s" % (su_kien, loai, ra))

    # --- D. quyền: dispatch không mở thêm gì -------------------------------------

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_token_chi_doc_noi_dung(self, hai_cong, cong):
        """Lượt dispatch nhận quyền MẶC ĐỊNH của repo; ghim để không phụ thuộc
        cài đặt repo (đọc 23-11-2026: `default_workflow_permissions=read`)."""
        assert hai_cong[cong].get("permissions") == {"contents": "read"}, (
            "%s: `permissions` cấp workflow phải ĐÚNG `{contents: read}`, thấy %r"
            % (HAI_CONG_PR[cong].name, hai_cong[cong].get("permissions")))

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_khong_job_nao_tu_khai_quyen(self, hai_cong, cong):
        co = sorted(jid for jid, job in hai_cong[cong]["jobs"].items()
                    if "permissions" in job)
        assert not co, (
            "%s: job %r tự khai `permissions` — ghi đè mức `contents: read` cấp "
            "workflow." % (HAI_CONG_PR[cong].name, co))

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_khong_environment_khong_goi_workflow_khac(self, hai_cong, cong):
        """`environment` mở secret của môi trường (production); `uses` / `secrets`
        cấp job gọi workflow khác và có thể truyền secret sang."""
        vi_pham = sorted("%s.%s" % (jid, khoa)
                         for jid, job in hai_cong[cong]["jobs"].items()
                         for khoa in ("environment", "uses", "secrets") if khoa in job)
        assert not vi_pham, "%s: %r" % (HAI_CONG_PR[cong].name, vi_pham)

    @pytest.mark.parametrize("cong", CAC_CONG)
    def test_khong_tham_chieu_secret(self, hai_cong, cong):
        chuoi = list(_moi_chuoi(hai_cong[cong]))
        assert chuoi, "không đọc được chuỗi nào — phép quét vô nghĩa"
        trung = [c[:80] for c in chuoi if re.search(r"\bsecrets\b", c)]
        assert not trung, (
            "%s tham chiếu `secrets`: %r — cổng PR chạy được trên nhánh bất kỳ "
            "bằng dispatch, không được cầm secret." % (HAI_CONG_PR[cong].name, trung))

    # --- concurrency -------------------------------------------------------------

    @pytest.mark.parametrize("cong,nhom", [
        ("backend", "be-pr-${{ github.ref }}"),
        ("frontend", "fe-pr-${{ github.ref }}"),
    ])
    def test_concurrency_nhom_theo_ref(self, hai_cong, cong, nhom):
        """PR: `refs/pull/<số>/merge`; dispatch: `refs/heads/<nhánh>` ⇒ không
        chung nhóm. Bỏ `github.ref` khỏi khoá thì MỘT lượt dispatch huỷ mọi
        lượt PR đang chạy (`cancel-in-progress: true`)."""
        conc = hai_cong[cong].get("concurrency")
        assert isinstance(conc, dict) and conc.get("group") == nhom, (
            "%s: concurrency.group phải là %r, thấy %r"
            % (HAI_CONG_PR[cong].name, nhom, conc))


# ===========================================================================
# Workflow "chạy chọn ca" — `ci-chon-ca.yml` (23-11-2026)
# ===========================================================================
#
# Owner (23-11) cho thêm một workflow NHỎ, chỉ `workflow_dispatch`, chạy RIÊNG
# vài tệp / node id backend trên nhánh `ci/*`. Khác hai cổng PR ở trên, nó nhận
# một CHUỖI TỰ DO từ người gọi, nên bốn lớp rủi ro là:
#
#   A. input thành LỆNH — `${{ inputs.ca }}` dán vào thân `run:` (bị thay chuỗi
#      TRƯỚC khi shell đọc), một mục bắt đầu bằng `-` thành cờ pytest, `..`
#      thoát khỏi `tests/`;
#   B. xanh GIẢ — collect 0 ca, một mục skip cả module, phiên dừng giữa chừng,
#      mã lỗi bị nuốt;
#   C. lượt chạy MỘT PHẦN mang tên required check ⇒ thoả required của một PR;
#   D. thêm quyền / secret / sự kiện; huỷ lượt khác.
#
# Thân ba bước `kiem` / `thu-thap` / `chay` được chạy THẬT bằng bash, với
# `python` là stub đóng vai pytest — đo HÀNH VI, không khớp chuỗi. Mỗi guard
# có ca riêng, dựng sao cho CHỈ guard ấy đứng giữa đầu vào xấu và mã thoát 0
# (CLAUDE.md §3: một ca chỉ vi phạm một bất biến).

DUONG_WF_CHON_CA = GOC / ".github" / "workflows" / "ci-chon-ca.yml"
DUONG_WF_NIGHTLY_PYTEST = GOC / ".github" / "workflows" / "nightly-backend-pytest.yml"
JOB_CHON_CA = "chon-ca"
JOB_LAT_NIGHTLY = "pytest-shard"
ID_KIEM, ID_THU_THAP, ID_CHAY = "kiem", "thu-thap", "chay"
NHOM_CHON_CA = "ci-chon-ca-${{ github.ref }}-${{ github.run_id }}"
#: Trần của một lát nightly; workflow cho VÀI tệp không được dài hơn.
TRAN_PHUT_CHON_CA = 75

#: MỌI required context của ruleset 16381130 (đọc API 23-11-2026), kể cả hai
#: context của dependency-audit.yml.
REQUIRED_MOI_CONTEXT = REQUIRED_HAI_CONG | {"Python Dependencies", "Node.js Dependencies"}

#: Cây Backend_FastAPI GIẢ cho các ca chạy thân bước (bước `kiem` đòi tệp có thật).
TEP_GIA = ("tests/unit/test_a.py", "tests/api/test_b.py", "tests/test_goc.py")

#: Nuốt mã lỗi trong thân `run:`. `|| rc=$?` (ghi lại rồi xét) thì được.
_MAU_NUOT_LOI = re.compile(r"\|\|\s*(?:true\b|:(?=\s|$))|\bset\s+\+e\b")
#: Mọi đường dẫn tới input: `inputs.*` lẫn `github.event.inputs.*` / `toJSON(github.event)`.
_MAU_THAM_CHIEU_INPUT = re.compile(r"\binputs\b|\bgithub\.event\b")
#: Biến dính liền `[` (`$` + tên + `[`). Bash hiểu là giá trị biến nối `[` thường,
#: nhưng shellcheck SC1087 (mức error) đọc thành phần tử mảng thiếu ngoặc nhọn ⇒
#: actionlint của job `classifier-contract` đỏ (PR #742, 23-11-2026). Đứng sau
#: `\` hoặc `$` (`\$`, `$$`) thì không phải biến ⇒ bỏ qua.
_MAU_BIEN_DINH_NGOAC_VUONG = re.compile(r"(?<![\\$])\$[A-Za-z_][A-Za-z0-9_]*\[")

#: Mục PHẢI bị từ chối: (id, mục). `${IFS}` thay khoảng trắng — đúng mẹo của tải
#: chèn lệnh thật khi đầu vào bị tách theo khoảng trắng.
MUC_BI_TU_CHOI = [
    ("co-ngan", "-p"),
    ("co-dai", "--collect-only"),
    ("co-gan-gia-tri", "--rootdir=/"),
    ("thoat-thu-muc", "tests/../app/main.py"),
    ("thoat-roi-quay-lai", "tests/unit/../unit/test_a.py"),
    ("cham-cham-trong-tham-so", "tests/unit/test_a.py::test_x[a..b]"),
    ("duong-tuyet-doi", "/etc/passwd"),
    ("ngoai-tests", "app/main.py"),
    ("cham-dau-duong", "./tests/unit/test_a.py"),
    ("hai-gach", "tests//unit/test_a.py"),
    ("cham-phay", "tests/unit/test_a.py;touch${IFS}PWNED"),
    ("thay-lenh-dola", "$(touch${IFS}PWNED)"),
    ("thay-lenh-backtick", "`touch${IFS}PWNED`"),
    ("bien-dola", "tests/unit/test_a.py${IFS}"),
    ("ong-dan", "tests/unit/test_a.py|touch${IFS}PWNED"),
    ("va-va", "tests/unit/test_a.py&&touch${IFS}PWNED"),
    ("chuyen-huong", "tests/unit/test_a.py>PWNED"),
    ("nhay-don", "tests/unit/test_a.py'"),
    ("nhay-kep", 'tests/unit/test_a.py"'),
    ("gach-nguoc", "tests/unit/test_a.py::test_x[a\\b]"),
    ("glob", "tests/unit/test_*.py"),
    ("chu-co-dau", "tests/unit/test_\u00e1.py"),
    ("khoang-trang-khong-ngat", "tests/unit/test_a.py\u00a0"),
    ("khong-phai-tep-test", "tests/conftest.py"),
    ("thu-muc", "tests/unit"),
    ("thu-muc-gach-cuoi", "tests/unit/"),
    ("ten-rong", "tests/unit/test_a.py::"),
    ("tham-so-khong-ten", "tests/unit/test_a.py[x]"),
    ("tham-so-rong", "tests/unit/test_a.py::test_x[]"),
    ("ten-bat-dau-bang-so", "tests/unit/test_a.py::1abc"),
    ("tham-so-giua-chung", "tests/unit/test_a.py::test_x[p]::y"),
]

#: pytest GIẢ: `python -m pytest …` ⇒ ghi lời gọi, ghi `PYTHONPATH` / đích kết
#: quả mà nó nhận được vào `$STUB_ENV_LOG`, chép `$STUB_KET_QUA` (JSON-lines giả
#: của plugin) vào `$CI_CHON_CA_KET_QUA`, in `$STUB_OUT`, trả `$STUB_RC`. Mọi
#: lời gọi khác (`python - <<'PY'` phán quyết) chuyển sang trình thông dịch THẬT.
#: `$STUB_THAT` đặt ⇒ MỌI lời gọi đi sang trình thông dịch thật (pytest THẬT).
_STUB_PYTEST = (
    "#!/bin/sh\n"
    'if [ -n "${STUB_THAT:-}" ]; then exec "$REAL_PY" "$@"; fi\n'
    'if [ "$1" = "-m" ] && [ "$2" = "pytest" ]; then\n'
    '  printf \'%s %s\\n\' "${0##*/}" "$*" >> "$STUB_LOG"\n'
    '  printf \'PYTHONPATH=%s\\nKET_QUA=%s\\n\' "${PYTHONPATH:-}" "${CI_CHON_CA_KET_QUA:-}" '
    '>> "$STUB_ENV_LOG"\n'
    '  if [ -n "${STUB_KET_QUA:-}" ] && [ -n "${CI_CHON_CA_KET_QUA:-}" ]; then\n'
    '    cp "$STUB_KET_QUA" "$CI_CHON_CA_KET_QUA"\n'
    '  fi\n'
    '  if [ -n "${STUB_OUT:-}" ]; then cat "$STUB_OUT"; fi\n'
    '  exit "${STUB_RC:-0}"\n'
    'fi\n'
    'exec "$REAL_PY" "$@"\n'
)

#: Plugin THẬT của workflow, và chỗ bước `chay` tìm nó (tính từ thư mục cha của
#: `working-directory`, tức gốc repo).
DUONG_PLUGIN_TUONG_DOI = pathlib.Path(".github/scripts/plugin_chon_ca/ci_chon_ca_ghi_ket_qua.py")
DUONG_PLUGIN = GOC / DUONG_PLUGIN_TUONG_DOI


def _chep_plugin(goc_tam: pathlib.Path) -> pathlib.Path:
    """Đặt plugin THẬT vào `<goc_tam>/.github/scripts/plugin_chon_ca/`."""
    dich = goc_tam / DUONG_PLUGIN_TUONG_DOI
    dich.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DUONG_PLUGIN, dich)
    return dich


@pytest.fixture(scope="module")
def wf_chon_ca(prc) -> dict:
    return prc.yaml.load(DUONG_WF_CHON_CA.read_text(encoding="utf-8"),
                         Loader=prc._LoaderNghiemNgat)


@pytest.fixture(scope="module")
def job_chon_ca(wf_chon_ca) -> dict:
    return wf_chon_ca["jobs"][JOB_CHON_CA]


@pytest.fixture(scope="module")
def lat_nightly(prc) -> dict:
    wf = prc.yaml.load(DUONG_WF_NIGHTLY_PYTEST.read_text(encoding="utf-8"),
                       Loader=prc._LoaderNghiemNgat)
    return wf["jobs"][JOB_LAT_NIGHTLY]


def _moi_chuoi_kem_duong(nut, duong=()):
    """(đường khoá, chuỗi) cho mọi chuỗi — khoá lẫn giá trị — trong cây YAML."""
    if isinstance(nut, dict):
        for khoa, gia_tri in nut.items():
            yield from _moi_chuoi_kem_duong(khoa, duong + (khoa,))
            yield from _moi_chuoi_kem_duong(gia_tri, duong + (khoa,))
    elif isinstance(nut, list):
        for i, gia_tri in enumerate(nut):
            yield from _moi_chuoi_kem_duong(gia_tri, duong + (i,))
    elif isinstance(nut, str):
        yield duong, nut


def _cac_buoc_run(wf: dict) -> list:
    """(id job, chỉ số bước, bước) của MỌI bước có `run:` trong workflow."""
    return [(jid, i, b) for jid, job in wf["jobs"].items()
            for i, b in enumerate(job.get("steps", []))
            if isinstance(b, dict) and "run" in b]


def _doc_dong(duong: pathlib.Path) -> list:
    return duong.read_text(encoding="utf-8").splitlines()


def _ra_collect(*node: str) -> str:
    """Đầu ra `--collect-only -qq`: mỗi node id một dòng."""
    return "".join(n + "\n" for n in node)


#: Các pha mà plugin ghi cho mỗi KIỂU ca, đúng như pytest báo (`outcome`,
#: `wasxfail?`): xfail ⇒ call skipped + wasxfail; xpass không strict ⇒ call
#: passed + wasxfail; xpass strict ⇒ call failed. "chay-do" = chỉ có setup.
_PHA_THEO_KIEU = {
    "pass": [("setup", "passed", False), ("call", "passed", False), ("teardown", "passed", False)],
    "fail": [("setup", "passed", False), ("call", "failed", False), ("teardown", "passed", False)],
    "loi-setup": [("setup", "failed", False), ("teardown", "passed", False)],
    "loi-teardown": [("setup", "passed", False), ("call", "passed", False),
                     ("teardown", "failed", False)],
    "skip-setup": [("setup", "skipped", False), ("teardown", "passed", False)],
    "skip-call": [("setup", "passed", False), ("call", "skipped", False),
                  ("teardown", "passed", False)],
    "xfail": [("setup", "passed", False), ("call", "skipped", True), ("teardown", "passed", False)],
    "xpass": [("setup", "passed", False), ("call", "passed", True), ("teardown", "passed", False)],
    "xpass-strict": [("setup", "passed", False), ("call", "failed", False),
                     ("teardown", "passed", False)],
    "chay-do": [("setup", "passed", False)],
}


def _ket_qua(*cap) -> str:
    """JSON-lines như plugin `ci_chon_ca_ghi_ket_qua` ghi, từ các cặp
    (node id, kiểu ca trong `_PHA_THEO_KIEU`)."""
    dong = []
    for node, kieu in cap:
        for when, outcome, xfail in _PHA_THEO_KIEU[kieu]:
            ban_ghi = {"nodeid": node, "when": when, "outcome": outcome}
            if xfail:
                ban_ghi["wasxfail"] = "gia"
            dong.append(json.dumps(ban_ghi, ensure_ascii=False) + "\n")
    return "".join(dong)


#: Ba mục + năm node id dùng chung cho các ca của bước `chay`: lớp LỒNG, tham
#: số chứa `::` / `.` / `/`, tệp ở gốc `tests/`.
MUC_A, MUC_B, MUC_C = "tests/unit/test_a.py", "tests/api/test_b.py::test_c", "tests/test_goc.py"
NODE_A = ("tests/unit/test_a.py::TestX::TestTrong::test_1",
          "tests/unit/test_a.py::test_2[p-1.5/x::y]")
NODE_B = ("tests/api/test_b.py::test_c[p1]", "tests/api/test_b.py::test_c[p2]")
NODE_C = ("tests/test_goc.py::test_goc",)
BANG_ABC = ([(MUC_A, n) for n in NODE_A] + [(MUC_B, n) for n in NODE_B]
            + [(MUC_C, n) for n in NODE_C])
#: Hai node id KHÁC nhau mà ánh xạ JUnit cũ ra CÙNG `("tests.test_a.test_b",
#: "test_x")` (Codex 23-11, KD1).
NODE_VA_CHAM = ("tests/test_a/test_b.py::test_x", "tests/test_a.py::test_b::test_x")
#: Lời gọi pytest mà bước `chay` PHẢI phát ra (như stub ghi lại): cờ của lát
#: nightly + plugin; KHÔNG `--junit-xml`.
_LOI_GOI_CHAY = "python -m pytest %s -q --tb=short --timeout=60 %s -p ci_chon_ca_ghi_ket_qua"


def _doc_env_con(tmp_path: pathlib.Path) -> dict:
    """`PYTHONPATH` / đích kết quả mà pytest giả đã nhận (lần gọi cuối)."""
    return dict(dong.split("=", 1) for dong in _doc_dong(tmp_path / "goi_env.log"))


def _chay_buoc_chon_ca(wf: dict, id_buoc: str, tmp_path: pathlib.Path, *,
                       ca=None, ca_txt=None, bang=None, stub_out: str = "",
                       stub_rc: int = 0, stub_ket_qua=None, co_plugin: bool = False):
    """Chạy thân `run:` của bước `id_buoc` như runner Linux (`bash -e`, mặc định
    khi bước không khai `shell:`), cwd = `working-directory` GIẢ chứa `TEP_GIA`.

    `ca=None` ⇒ biến `CA` VẮNG MẶT; `ca_txt` / `bang` (các cặp mục, node id —
    `muc_nodeid.tsv`) dựng sẵn đầu ra của các bước trước trong `$RUNNER_TEMP`.
    Trả (rc, stdout+stderr, các lời gọi pytest theo thứ tự, `$RUNNER_TEMP`).
    """
    than = str(_buoc_theo_id(wf["jobs"][JOB_CHON_CA])[id_buoc]["run"])
    bash = shutil.which("bash")
    if bash is None:
        assert not os.environ.get("CI"), "runner CI phải có bash — không đo được thân bước"
        pytest.skip("không có bash để chạy thân bước")
    be = tmp_path / "be"
    for tep in TEP_GIA:
        (be / tep).parent.mkdir(parents=True, exist_ok=True)
        (be / tep).write_text("def test_gia():\n    pass\n", encoding="utf-8")
    temp = tmp_path / "runner_temp"
    temp.mkdir()
    if ca_txt is not None:
        (temp / "ca.txt").write_text("".join(m + "\n" for m in ca_txt), encoding="utf-8")
    if isinstance(bang, str):
        (temp / "muc_nodeid.tsv").write_text(bang, encoding="utf-8")
    elif bang is not None:
        (temp / "muc_nodeid.tsv").write_text(
            "".join("%s\t%s\n" % cap for cap in bang), encoding="utf-8")
    stub = tmp_path / "stub"
    stub.mkdir()
    for ten in ("python", "python3"):
        (stub / ten).write_bytes(_STUB_PYTEST.encode("utf-8"))
        (stub / ten).chmod(0o755)
    ra_gia = tmp_path / "stub_out.txt"
    ra_gia.write_text(stub_out, encoding="utf-8")
    if co_plugin:
        _chep_plugin(tmp_path)
    tep_than = tmp_path / "than.sh"
    tep_than.write_bytes(than.encode("utf-8"))
    nhat_ky = tmp_path / "goi.log"
    nhat_ky_env = tmp_path / "goi_env.log"
    env = dict(os.environ)
    # `GITHUB_STEP_SUMMARY` có thật khi test chạy TRONG Actions — gỡ để thân
    # bước giả không ghi vào tóm tắt của chính job đang chạy test.
    for ten in ("BASH_ENV", "ENV", "CA", "STUB_KET_QUA", "STUB_THAT", "GITHUB_STEP_SUMMARY",
                "CI_CHON_CA_KET_QUA"):
        env.pop(ten, None)
    env.update({
        "PATH": str(stub) + os.pathsep + env.get("PATH", ""),
        "RUNNER_TEMP": str(temp),
        "BO_QUA": str(wf["env"]["BO_QUA"]),
        "STUB_LOG": str(nhat_ky),
        "STUB_ENV_LOG": str(nhat_ky_env),
        "STUB_OUT": str(ra_gia),
        "STUB_RC": str(stub_rc),
        "REAL_PY": sys.executable,
    })
    if ca is not None:
        env["CA"] = ca
    if stub_ket_qua is not None:
        tep_kq = tmp_path / "ket_qua_gia.jsonl"
        tep_kq.write_text(stub_ket_qua, encoding="utf-8")
        env["STUB_KET_QUA"] = str(tep_kq)
    kq = subprocess.run(
        [bash, "--noprofile", "--norc", "-e", str(tep_than)],
        cwd=be, env=env, capture_output=True, timeout=60,
    )
    ra = (kq.stdout + kq.stderr).decode("utf-8", errors="replace")
    goi = _doc_dong(nhat_ky) if nhat_ky.exists() else []
    return kq.returncode, ra, goi, temp


def _tat_ca(kieu: str) -> list:
    """Mọi node id của `BANG_ABC` (đúng thứ tự) cùng MỘT kiểu ca."""
    return [(node, kieu) for _, node in BANG_ABC]


def _chay_c(wf: dict, tmp_path: pathlib.Path, ket_qua, *, bang=BANG_ABC, ca=None,
            stub_rc: int = 0, co_plugin: bool = True):
    """Bước `chay` với danh sách mục MUC_A / MUC_B / MUC_C. `ket_qua` là các cặp
    (node id, kiểu ca); `None` ⇒ pytest giả KHÔNG ghi tệp kết quả."""
    return _chay_buoc_chon_ca(
        wf, ID_CHAY, tmp_path, ca=ca, ca_txt=[MUC_A, MUC_B, MUC_C], bang=bang,
        stub_rc=stub_rc, co_plugin=co_plugin,
        stub_ket_qua=None if ket_qua is None else _ket_qua(*ket_qua))


#: Cây test cho các ca pytest THẬT. Lớp LỒNG + tham số có `.` và `/` + tệp ở gốc.
TEP_THAT_XANH = {
    "tests/unit/test_a.py": (
        "import pytest\n\n\n"
        "class TestX:\n"
        "    class TestTrong:\n"
        "        def test_1(self):\n"
        "            pass\n\n"
        '    @pytest.mark.parametrize("p", ["a-1", "b.2/c"])\n'
        "    def test_y(self, p):\n"
        "        assert p\n\n\n"
        "def test_z():\n"
        "    pass\n"
    ),
    "tests/test_goc.py": "def test_goc():\n    pass\n",
}
#: Collect ra 2 ca; lúc chạy cả 2 bị skip bằng MARKER cấp module, pytest rc 0.
TEP_THAT_SKIP_MARKER = {
    "tests/unit/test_a.py": (
        "import pytest\n\n"
        'pytestmark = pytest.mark.skip(reason="gia")\n\n\n'
        "def test_1():\n    pass\n\n\n"
        "def test_2():\n    pass\n"
    ),
}
#: Như trên nhưng skip bằng FIXTURE autouse.
TEP_THAT_SKIP_FIXTURE = {
    "tests/unit/test_a.py": (
        "import pytest\n\n\n"
        "@pytest.fixture(autouse=True)\n"
        "def _bo_qua():\n"
        '    pytest.skip("gia")\n\n\n'
        "def test_1():\n    pass\n\n\n"
        "def test_2():\n    pass\n"
    ),
}
#: Tham số ĐỔI giữa lượt collect (`--collect-only` có trong argv) và lượt chạy:
#: cùng 2 ca, khác node id.
TEP_THAT_DOI_ID = {
    "tests/unit/test_a.py": (
        "import sys\n\n"
        "import pytest\n\n"
        'IDS = ["a", "b"] if "--collect-only" in sys.argv else ["c", "d"]\n\n\n'
        '@pytest.mark.parametrize("p", IDS)\n'
        "def test_x(p):\n"
        "    pass\n"
    ),
}
#: VA CHẠM khoá JUnit (Codex 23-11, KD1): `tests/test_a/test_b.py::test_x` và
#: `tests/test_a.py::test_b::test_x` (lớp `unittest.TestCase` tên `test_b` —
#: pytest thu mọi lớp con TestCase, bất kể tên) cùng ra
#: `("tests.test_a.test_b", "test_x")`. Lớp chỉ tồn tại ở lượt collect ⇒ collect
#: 2 ca, chạy 1.
TEP_THAT_VA_CHAM = {
    "tests/test_a/test_b.py": "def test_x():\n    pass\n",
    "tests/test_a.py": (
        "import sys\n"
        "import unittest\n\n"
        'if "--collect-only" in sys.argv:\n'
        "    class test_b(unittest.TestCase):\n"
        "        def test_x(self):\n"
        "            pass\n"
    ),
}
#: Collect 2 ca, lúc chạy chỉ còn 1 (tham số rơi mất sau collect).
TEP_THAT_THIEU_MOT_CA = {
    "tests/unit/test_a.py": (
        "import sys\n\n"
        "import pytest\n\n"
        'IDS = ["a", "b"] if "--collect-only" in sys.argv else ["a"]\n\n\n'
        '@pytest.mark.parametrize("p", IDS)\n'
        "def test_x(p):\n"
        "    pass\n"
    ),
}
#: `test_1`: call đạt, TEARDOWN lỗi (fixture `yield` rồi ném).
TEP_THAT_LOI_TEARDOWN = {
    "tests/unit/test_a.py": (
        "import pytest\n\n\n"
        "@pytest.fixture\n"
        "def hong_sau():\n"
        "    yield\n"
        '    raise RuntimeError("teardown hong")\n\n\n'
        "def test_1(hong_sau):\n    pass\n\n\n"
        "def test_2():\n    pass\n"
    ),
}
#: Mọi ca của MỘT mục là xfail (không strict); mục còn lại đạt.
TEP_THAT_XFAIL_MOT_MUC = {
    "tests/unit/test_a.py": (
        "import pytest\n\n\n"
        '@pytest.mark.xfail(reason="gia", strict=False)\n'
        "def test_1():\n    assert False\n\n\n"
        '@pytest.mark.xfail(reason="gia", strict=False)\n'
        "def test_2():\n    assert False\n"
    ),
    "tests/test_goc.py": "def test_goc():\n    pass\n",
}


def _chay_that(wf: dict, tmp_path: pathlib.Path, ca: str, tep: dict,
               them_addopts: tuple = ()) -> list:
    """Chạy LẦN LƯỢT `kiem` → `thu-thap` → `chay` với pytest THẬT (đúng trình
    thông dịch đang chạy test này), trên cây tạm: `be/` = Backend_FastAPI có
    `pytest.ini` THẬT của repo (để `addopts = -v` gặp `-qq` đúng như trên runner)
    cùng các tệp `tep`; `.github/scripts/plugin_chon_ca/` = plugin THẬT. Có thể
    thêm dòng vào `addopts`. Dừng ở bước đỏ đầu tiên. Trả [(id bước, rc, đầu ra)]."""
    bash = shutil.which("bash")
    if bash is None:
        assert not os.environ.get("CI"), "runner CI phải có bash — không đo được thân bước"
        pytest.skip("không có bash để chạy thân bước")
    be = tmp_path / "be"
    be.mkdir()
    ini = (GOC_BE / "pytest.ini").read_text(encoding="utf-8")
    for co in them_addopts:
        assert ini.count("--strict-markers") == 1, "pytest.ini đổi dạng — không chèn được addopts"
        ini = ini.replace("--strict-markers", "--strict-markers\n    " + co, 1)
        assert ("    " + co) in ini, "chèn addopts %r KHÔNG xảy ra" % co
    (be / "pytest.ini").write_text(ini, encoding="utf-8")
    _chep_plugin(tmp_path)
    for duong, noi_dung in tep.items():
        (be / duong).parent.mkdir(parents=True, exist_ok=True)
        (be / duong).write_text(noi_dung, encoding="utf-8")
    temp = tmp_path / "runner_temp"
    temp.mkdir()
    stub = tmp_path / "stub"
    stub.mkdir()
    for ten in ("python", "python3"):
        (stub / ten).write_bytes(_STUB_PYTEST.encode("utf-8"))
        (stub / ten).chmod(0o755)
    env = dict(os.environ)
    for ten in ("BASH_ENV", "ENV", "STUB_KET_QUA", "GITHUB_STEP_SUMMARY",
                "PYTEST_ADDOPTS", "PYTEST_CURRENT_TEST", "CI_CHON_CA_KET_QUA"):
        env.pop(ten, None)
    env.update({
        "PATH": str(stub) + os.pathsep + env.get("PATH", ""),
        "RUNNER_TEMP": str(temp),
        "BO_QUA": str(wf["env"]["BO_QUA"]),
        "CA": ca,
        "STUB_THAT": "1",
        "REAL_PY": sys.executable,
    })
    ket_qua = []
    for id_buoc in (ID_KIEM, ID_THU_THAP, ID_CHAY):
        tep_than = tmp_path / ("%s.sh" % id_buoc)
        tep_than.write_bytes(
            str(_buoc_theo_id(wf["jobs"][JOB_CHON_CA])[id_buoc]["run"]).encode("utf-8"))
        kq = subprocess.run(
            [bash, "--noprofile", "--norc", "-e", str(tep_than)],
            cwd=be, env=env, capture_output=True, timeout=180,
        )
        ket_qua.append((id_buoc, kq.returncode,
                        (kq.stdout + kq.stderr).decode("utf-8", errors="replace")))
        if kq.returncode != 0:
            break
    return ket_qua


class TestWorkflowChayChonCa:
    """`ci-chon-ca.yml` chạy RIÊNG vài ca mà không mở đường chèn lệnh, không xanh
    giả, không thoả required check, không cầm thêm quyền."""

    # --- A. trigger + input ------------------------------------------------------

    def test_chi_workflow_dispatch(self, wf_chon_ca):
        su_kien = sorted(str(k) for k in _khoi_on(wf_chon_ca))
        assert su_kien == ["workflow_dispatch"], (
            "ci-chon-ca.yml nhận sự kiện %r. Nó chạy mã của NHÁNH với input tự do: "
            "`pull_request` / `pull_request_target` / `push` làm nó chạy ngoài ý "
            "người gọi (`pull_request_target` còn trao token ghi + secret), "
            "`workflow_call` cho workflow khác truyền input vào." % su_kien)

    def test_input_duy_nhat_la_ca_kieu_chuoi_bat_buoc(self, wf_chon_ca):
        """Một input. Thêm input (vd. chia lát) là quyết định riêng, kèm cổng
        đối chiếu lát được chọn ↔ lát thật sự chạy."""
        inputs = (_khoi_on(wf_chon_ca)["workflow_dispatch"] or {}).get("inputs")
        assert isinstance(inputs, dict) and sorted(inputs) == ["ca"], (
            "inputs phải ĐÚNG {ca}, thấy %r" % (inputs,))
        assert inputs["ca"].get("type") == "string" and inputs["ca"].get("required") is True, (
            "input `ca` phải `type: string`, `required: true`, thấy %r" % (inputs["ca"],))

    # --- B. input không bao giờ thành lệnh ------------------------------------------

    def test_khong_run_nao_chua_bieu_thuc(self, wf_chon_ca):
        """`${{ … }}` trong `run:` được THAY CHUỖI trước khi shell đọc: với input
        tự do đó là chèn lệnh (`ca="x;curl …|sh"`). Cấm MỌI biểu thức, không chỉ
        `inputs`: `toJSON(github.event)` cũng mang nguyên input vào."""
        buoc = _cac_buoc_run(wf_chon_ca)
        assert buoc, "không thấy bước `run:` nào — phép quét vô nghĩa"
        vi_pham = ["%s.steps[%d] %r" % (jid, i, b.get("name")) for jid, i, b in buoc
                   if "${{" in str(b["run"])]
        assert not vi_pham, (
            "thân `run:` chứa biểu thức `${{ }}`: %s — đưa giá trị vào qua `env:`."
            % vi_pham)

    def test_input_chi_vao_env_cua_buoc_kiem(self, wf_chon_ca, job_chon_ca):
        """Đúng MỘT chỗ chạm input: `env.CA` của bước `kiem`. Một `env:` mang input
        ở bước khác không có `${{` trong `run:` nhưng BỎ QUA phép kiểm từng mục."""
        idx = _chi_so_buoc(job_chon_ca, ID_KIEM)
        ngoai_on = {k: v for k, v in wf_chon_ca.items() if k not in ("on", True)}
        cham = [(duong, s) for duong, s in _moi_chuoi_kem_duong(ngoai_on)
                if _MAU_THAM_CHIEU_INPUT.search(s)]
        mong = [(("jobs", JOB_CHON_CA, "steps", idx, "env", "CA"), "${{ inputs.ca }}")]
        assert cham == mong, (
            "input chỉ được đi vào qua `env.CA` của bước %r; thấy %r" % (ID_KIEM, cham))

    # --- C. không thoả required check --------------------------------------------

    def test_ten_job_khong_chua_ten_required(self, wf_chon_ca):
        """Required context khớp theo TÊN check trên SHA head của PR. Một lượt
        chạy MỘT PHẦN mang tên `pytest` có thể thoả required của PR trùng SHA.
        Tên phải TĨNH (biểu thức có thể ra `pytest`) và không CHỨA tên required."""
        for jid, job in wf_chon_ca["jobs"].items():
            ten = str(job.get("name", jid))
            assert "${{" not in ten, "job %r: tên là biểu thức %r" % (jid, ten)
            trung = sorted(r for r in REQUIRED_MOI_CONTEXT if r.lower() in ten.lower())
            assert not trung, "job %r tên %r chứa required context %r" % (jid, ten, trung)

    # --- D. quyền ------------------------------------------------------------------

    def test_token_chi_doc_noi_dung(self, wf_chon_ca):
        assert wf_chon_ca.get("permissions") == {"contents": "read"}, (
            "`permissions` cấp workflow phải ĐÚNG `{contents: read}`, thấy %r"
            % (wf_chon_ca.get("permissions"),))
        co = sorted(jid for jid, job in wf_chon_ca["jobs"].items() if "permissions" in job)
        assert not co, "job %r tự khai `permissions` — ghi đè mức cấp workflow" % co

    def test_khong_environment_khong_goi_workflow_khac(self, wf_chon_ca):
        vi_pham = sorted("%s.%s" % (jid, khoa) for jid, job in wf_chon_ca["jobs"].items()
                         for khoa in ("environment", "uses", "secrets") if khoa in job)
        assert not vi_pham, "ci-chon-ca.yml: %r" % vi_pham

    def test_khong_tham_chieu_secret(self, wf_chon_ca):
        chuoi = list(_moi_chuoi(wf_chon_ca))
        assert chuoi, "không đọc được chuỗi nào — phép quét vô nghĩa"
        trung = [c[:80] for c in chuoi if re.search(r"\bsecrets\b", c)]
        assert not trung, (
            "ci-chon-ca.yml tham chiếu `secrets`: %r — ai đẩy được nhánh là chạy "
            "được mã tuỳ ý ở đây." % trung)

    # --- E. fail-closed tĩnh ---------------------------------------------------------

    def test_khong_continue_on_error_khong_if(self, job_chon_ca):
        """`if:` làm bước / job bị skip — GitHub coi skipped là đạt;
        `continue-on-error` biến đỏ thành xanh."""
        assert "if" not in job_chon_ca and "continue-on-error" not in job_chon_ca, (
            "job %r có `if` / `continue-on-error`" % JOB_CHON_CA)
        vi_pham = [(i, b.get("name") or b.get("uses"), khoa)
                   for i, b in enumerate(job_chon_ca["steps"])
                   for khoa in ("if", "continue-on-error") if khoa in b]
        assert not vi_pham, "bước có `if` / `continue-on-error`: %r" % vi_pham

    def test_khong_nuot_ma_loi_trong_run(self, wf_chon_ca):
        """Đọc thân THÔ (kể cả comment shell): một `|| true` không có lý do nằm
        trong bước này."""
        vi_pham = ["%s.steps[%d]: %r" % (jid, i, m.group(0))
                   for jid, i, b in _cac_buoc_run(wf_chon_ca)
                   for m in _MAU_NUOT_LOI.finditer(str(b["run"]))]
        assert not vi_pham, "thân `run:` nuốt mã lỗi: %s" % vi_pham

    def test_khong_bien_dinh_lien_ngoac_vuong_trong_run(self, wf_chon_ca):
        """Mẫu `case` dạng `"$cu["*` chạy đúng trong bash, nhưng shellcheck SC1087
        đọc là phần tử mảng thiếu `{}` ⇒ actionlint ở cổng PR đỏ — và chỉ lộ SAU
        khi đẩy. Ca này kéo lỗi ấy về pytest; actionlint vẫn là cổng chủ sở hữu.
        Quét thân THÔ, kể cả comment shell: chặt hơn shellcheck, có chủ ý — cắt
        comment theo `#` sẽ cắt luôn phần sau `${#mang[@]}`. Số dòng in ra tính
        như actionlint (dòng 1 = dòng đầu sau `run: |`)."""
        buoc = _cac_buoc_run(wf_chon_ca)
        assert buoc, "không thấy bước `run:` nào — phép quét vô nghĩa"
        vi_pham = ["%s.steps[%d] %r dòng %d: %s" % (jid, i, b.get("name"), so, dong.strip())
                   for jid, i, b in buoc
                   for so, dong in enumerate(str(b["run"]).splitlines(), 1)
                   if _MAU_BIEN_DINH_NGOAC_VUONG.search(dong)]
        assert not vi_pham, (
            "thân `run:` có biến dính liền `[`: %s — viết `${ten}[` (shellcheck SC1087)."
            % vi_pham)

    def test_thu_tu_buoc(self, job_chon_ca):
        """checkout → kiem → thu-thap → chay, và cài deps TRƯỚC thu-thap. Ba bước
        tự viết chạy trong Backend_FastAPI: mục trong danh sách tính từ đó."""
        cac = job_chon_ca["steps"]
        i_checkout = next(i for i, b in enumerate(cac)
                          if str(b.get("uses", "")).startswith("actions/checkout"))
        i_cai = next(i for i, b in enumerate(cac)
                     if "pip install -r requirements-dev.txt" in str(b.get("run", "")))
        i_kiem, i_tt, i_chay = (_chi_so_buoc(job_chon_ca, x)
                                for x in (ID_KIEM, ID_THU_THAP, ID_CHAY))
        assert i_checkout < i_kiem < i_tt < i_chay and i_cai < i_tt, (
            "thứ tự bước sai: checkout=%d kiem=%d cài=%d thu-thap=%d chay=%d"
            % (i_checkout, i_kiem, i_cai, i_tt, i_chay))
        for x in (ID_KIEM, ID_THU_THAP, ID_CHAY):
            assert cac[_chi_so_buoc(job_chon_ca, x)].get("working-directory") == "Backend_FastAPI", (
                "bước %r phải chạy trong Backend_FastAPI" % x)

    # --- F. concurrency + trần thời gian ---------------------------------------------

    def test_concurrency_rieng_tung_luot_khong_huy(self, wf_chon_ca):
        """`run_id` duy nhất ⇒ mỗi lượt một nhóm; `cancel-in-progress: false`.
        Bỏ `run_id` + bật huỷ thì lượt sau trên cùng nhánh giết lượt trước —
        đúng lúc đang chạy biến thể kiểm ngược song song."""
        assert wf_chon_ca.get("concurrency") == {
            "group": NHOM_CHON_CA, "cancel-in-progress": False}, (
            "concurrency phải ĐÚNG {group: %r, cancel-in-progress: false}, thấy %r"
            % (NHOM_CHON_CA, wf_chon_ca.get("concurrency")))
        co = sorted(jid for jid, job in wf_chon_ca["jobs"].items() if "concurrency" in job)
        assert not co, "job %r tự khai concurrency" % co

    def test_co_tran_thoi_gian(self, job_chon_ca):
        """Thiếu trần ⇒ một lượt treo giữ runner tới trần mặc định 6 giờ."""
        t = job_chon_ca.get("timeout-minutes")
        assert isinstance(t, int) and not isinstance(t, bool) and 0 < t <= TRAN_PHUT_CHON_CA, (
            "timeout-minutes phải là số nguyên trong (0, %d], thấy %r"
            % (TRAN_PHUT_CHON_CA, t))

    # --- G. môi trường soi gương lát nightly (CLAUDE.md §7: hai bản ⇒ khoá bằng nhau)

    @pytest.mark.parametrize("khoa", ["runs-on", "env", "services"])
    def test_moi_truong_giong_lat_nightly(self, job_chon_ca, lat_nightly, khoa):
        assert lat_nightly.get(khoa), "lát nightly không có %r — phép so rỗng" % khoa
        assert job_chon_ca.get(khoa) == lat_nightly.get(khoa), (
            "`%s` của job %r lệch lát nightly — kết quả hai nơi không còn so được "
            "với nhau. Sửa CẢ HAI cùng lượt." % (khoa, JOB_CHON_CA))

    def test_cai_python_va_deps_giong_lat_nightly(self, job_chon_ca, lat_nightly):
        def lay(job):
            py = [b.get("with") for b in job["steps"]
                  if str(b.get("uses", "")).startswith("actions/setup-python")]
            cai = [(b.get("working-directory"), b.get("run")) for b in job["steps"]
                   if "pip install" in str(b.get("run", ""))]
            return py, cai
        assert all(lay(lat_nightly)), "lát nightly không có bước setup-python / pip install"
        assert lay(job_chon_ca) == lay(lat_nightly), (
            "setup-python / cài deps lệch lát nightly: %r ≠ %r"
            % (lay(job_chon_ca), lay(lat_nightly)))

    def test_bo_qua_dong_bo_nightly(self, guard):
        """Đọc bằng CHÍNH hàm mà cổng độ-nhìn-thấy dùng cho nightly."""
        nightly = guard.cac_ignore_glob_nightly(
            DUONG_WF_NIGHTLY_PYTEST.read_text(encoding="utf-8"))
        chon_ca = guard.cac_ignore_glob_nightly(DUONG_WF_CHON_CA.read_text(encoding="utf-8"))
        assert nightly, "nightly không còn `--ignore-glob` nào — phép so rỗng"
        assert chon_ca == nightly, "BO_QUA lệch nightly: %r ≠ %r" % (chon_ca, nightly)

    # --- H. bước `kiem`: chạy THẬT thân bước -------------------------------------------

    @pytest.mark.parametrize("muc", [
        "tests/unit/test_a.py",
        "tests/test_goc.py",
        "tests/unit/test_a.py::TestX",
        "tests/unit/test_a.py::TestX::test_y",
        "tests/api/test_b.py::test_z[p-1.5,x=y/z:w@v%u+t]",
    ], ids=["tep", "tep-goc", "lop", "ham-trong-lop", "tham-so"])
    def test_kiem_nhan_muc_hop_le(self, wf_chon_ca, muc, tmp_path):
        rc, ra, _, temp = _chay_buoc_chon_ca(wf_chon_ca, ID_KIEM, tmp_path, ca=muc)
        assert rc == 0, "mục hợp lệ %r bị từ chối (rc=%d):\n%s" % (muc, rc, ra)
        assert _doc_dong(temp / "ca.txt") == [muc]

    def test_kiem_tach_khoang_trang_xuong_dong_giu_thu_tu(self, wf_chon_ca, tmp_path):
        ca = "  tests/unit/test_a.py\ttests/api/test_b.py::test_c\r\n\n tests/test_goc.py  \n"
        rc, ra, _, temp = _chay_buoc_chon_ca(wf_chon_ca, ID_KIEM, tmp_path, ca=ca)
        assert rc == 0, ra
        assert _doc_dong(temp / "ca.txt") == [
            "tests/unit/test_a.py", "tests/api/test_b.py::test_c", "tests/test_goc.py"]

    @pytest.mark.parametrize("muc", [m for _, m in MUC_BI_TU_CHOI],
                             ids=[i for i, _ in MUC_BI_TU_CHOI])
    def test_kiem_tu_choi(self, wf_chon_ca, muc, tmp_path):
        rc, ra, _, temp = _chay_buoc_chon_ca(wf_chon_ca, ID_KIEM, tmp_path, ca=muc)
        assert rc != 0, "mục %r LỌT bước kiểm:\n%s" % (muc, ra)
        assert "::error::" in ra, "từ chối mà không nói vì sao:\n%s" % ra
        assert not (temp / "ca.txt").exists(), "đỏ mà vẫn ghi danh sách cho bước sau"
        assert not list(tmp_path.rglob("PWNED*")), "tải chèn lệnh ĐÃ THỰC THI"

    def test_kiem_mot_muc_xau_thi_khong_chay_gi(self, wf_chon_ca, tmp_path):
        """Không chạy MỘT PHẦN danh sách: người gọi tưởng đã chạy đủ."""
        ca = "tests/unit/test_a.py tests/unit/test_a.py;id tests/api/test_b.py"
        rc, ra, _, temp = _chay_buoc_chon_ca(wf_chon_ca, ID_KIEM, tmp_path, ca=ca)
        assert rc != 0, ra
        assert not (temp / "ca.txt").exists()

    @pytest.mark.parametrize("ca", [None, "", " \t\r\n "],
                             ids=["vang-mat", "rong", "chi-khoang-trang"])
    def test_kiem_tu_choi_input_rong(self, wf_chon_ca, ca, tmp_path):
        rc, ra, _, temp = _chay_buoc_chon_ca(wf_chon_ca, ID_KIEM, tmp_path, ca=ca)
        assert rc != 0, "input rỗng mà bước kiểm xanh:\n%s" % ra
        assert not (temp / "ca.txt").exists()

    def test_kiem_tu_choi_trung(self, wf_chon_ca, tmp_path):
        rc, ra, _, temp = _chay_buoc_chon_ca(
            wf_chon_ca, ID_KIEM, tmp_path, ca="tests/unit/test_a.py tests/unit/test_a.py")
        assert rc != 0, ra
        assert not (temp / "ca.txt").exists()

    @pytest.mark.parametrize("hai_muc", [
        ("tests/unit/test_a.py", "tests/unit/test_a.py::TestX"),
        ("tests/unit/test_a.py::TestX::test_y", "tests/unit/test_a.py::TestX"),
        ("tests/api/test_b.py::test_z", "tests/api/test_b.py::test_z[p1]"),
        ("tests/api/test_b.py::test_z[p1]", "tests/api/test_b.py::test_z"),
    ], ids=["tep-roi-ca", "ca-roi-lop", "ham-roi-tham-so", "tham-so-roi-ham"])
    def test_kiem_tu_choi_chong_lan(self, wf_chon_ca, hai_muc, tmp_path):
        """Một ca thuộc hai mục: đếm theo mục sai, pytest chạy hai lần hoặc gộp.
        Bốn tham số ↔ bốn nhánh mẫu `case` của bước `kiem` (mục mới nằm trong
        mục cũ theo `::` / theo `[`; mục mới chứa mục cũ theo `::` / theo `[`):
        mỗi nhánh có đúng một ca mà CHỈ nhánh ấy chặn."""
        rc, ra, _, temp = _chay_buoc_chon_ca(
            wf_chon_ca, ID_KIEM, tmp_path, ca=" ".join(hai_muc))
        assert rc != 0, "hai mục chồng lấn %r lọt:\n%s" % (hai_muc, ra)
        assert not (temp / "ca.txt").exists()

    def test_kiem_tien_to_ten_khong_phai_chong_lan(self, wf_chon_ca, tmp_path):
        """`TestX` và `TestXY` là hai lớp khác nhau — luật chồng lấn không được
        so tiền tố CHUỖI trần."""
        ca = "tests/unit/test_a.py::TestX tests/unit/test_a.py::TestXY"
        rc, ra, _, temp = _chay_buoc_chon_ca(wf_chon_ca, ID_KIEM, tmp_path, ca=ca)
        assert rc == 0, ra
        assert _doc_dong(temp / "ca.txt") == ca.split()

    def test_kiem_tu_choi_tep_khong_ton_tai(self, wf_chon_ca, tmp_path):
        rc, ra, _, temp = _chay_buoc_chon_ca(
            wf_chon_ca, ID_KIEM, tmp_path, ca="tests/unit/test_khong_co.py")
        assert rc != 0, ra
        assert not (temp / "ca.txt").exists()

    # --- I. bước `thu-thap`: pytest giả ------------------------------------------------

    def test_thu_thap_xanh_dem_dung_va_goi_dung_doi_so(self, wf_chon_ca, tmp_path):
        ds = ["tests/unit/test_a.py", "tests/api/test_b.py::test_c"]
        # Dòng tổng kết và một node id in LẠI ở phần cảnh báo: không được đếm.
        ra_gia = _ra_collect(
            "tests/unit/test_a.py::TestX::test_1",
            "tests/unit/test_a.py::test_2",
            "tests/api/test_b.py::test_c[p1]",
            "tests/api/test_b.py::test_c[p2]",
        ) + "\n4 tests collected in 0.10s\n" + _ra_collect("tests/unit/test_a.py::test_2")
        rc, ra, goi, temp = _chay_buoc_chon_ca(
            wf_chon_ca, ID_THU_THAP, tmp_path, ca_txt=ds, stub_out=ra_gia)
        assert rc == 0, ra
        # Bảng mục → node id cho bước `chay`: theo thứ tự mục, trong mục theo
        # `LC_ALL=C sort` (hoa trước thường); tệp tạm đã được đổi tên.
        assert _doc_dong(temp / "muc_nodeid.tsv") == [
            "tests/unit/test_a.py\ttests/unit/test_a.py::TestX::test_1",
            "tests/unit/test_a.py\ttests/unit/test_a.py::test_2",
            "tests/api/test_b.py::test_c\ttests/api/test_b.py::test_c[p1]",
            "tests/api/test_b.py::test_c\ttests/api/test_b.py::test_c[p2]",
        ]
        assert not (temp / "muc_nodeid.tmp").exists()
        # `-qq` là bắt buộc: `-q` + `addopts = -v` ⇒ in CÂY, 0 node id.
        assert goi == ["python -m pytest %s --collect-only -qq %s"
                       % (" ".join(ds), wf_chon_ca["env"]["BO_QUA"])], goi

    def test_thu_thap_0_ca_thi_do(self, wf_chon_ca, tmp_path):
        """Đúng hình dạng đã xảy ra ở nightly: pytest in CÂY (không node id) mà
        vẫn thoát 0."""
        rc, ra, _, temp = _chay_buoc_chon_ca(
            wf_chon_ca, ID_THU_THAP, tmp_path, ca_txt=["tests/unit/test_a.py"],
            stub_out="<Module tests/unit/test_a.py>\n  <Function test_1>\n")
        assert rc != 0, "collect 0 ca mà bước xanh:\n%s" % ra
        assert not (temp / "muc_nodeid.tsv").exists()

    def test_thu_thap_mot_muc_0_ca_thi_do(self, wf_chon_ca, tmp_path):
        """Tổng > 0 nhưng MỘT mục 0 ca (tệp skip cả module) ⇒ đỏ."""
        rc, ra, _, temp = _chay_buoc_chon_ca(
            wf_chon_ca, ID_THU_THAP, tmp_path,
            ca_txt=["tests/unit/test_a.py", "tests/api/test_b.py"],
            stub_out=_ra_collect("tests/unit/test_a.py::test_1"))
        assert rc != 0, "một mục 0 ca bị các mục khác che:\n%s" % ra
        assert not (temp / "muc_nodeid.tsv").exists()

    def test_thu_thap_loi_collect_thi_do(self, wf_chon_ca, tmp_path):
        """Dòng `ERROR` mà rc 0 — chỉ phép soi `ERROR` đứng giữa ca này và xanh."""
        rc, ra, _, temp = _chay_buoc_chon_ca(
            wf_chon_ca, ID_THU_THAP, tmp_path, ca_txt=["tests/unit/test_a.py"],
            stub_out=_ra_collect("tests/unit/test_a.py::test_1")
            + "ERROR tests/api/test_b.py - ImportError: gia\n")
        assert rc != 0, ra
        assert not (temp / "muc_nodeid.tsv").exists()

    def test_thu_thap_rc_khac_0_thi_do(self, wf_chon_ca, tmp_path):
        """Node id đủ, không dòng `ERROR`, chỉ rc ≠ 0 — cô lập phép xét rc."""
        rc, ra, _, temp = _chay_buoc_chon_ca(
            wf_chon_ca, ID_THU_THAP, tmp_path, ca_txt=["tests/unit/test_a.py"],
            stub_out=_ra_collect("tests/unit/test_a.py::test_1"), stub_rc=4)
        assert rc != 0, ra
        assert not (temp / "muc_nodeid.tsv").exists()

    def test_thu_thap_ca_ngoai_moi_muc_thi_do(self, wf_chon_ca, tmp_path):
        """`TestXY` không thuộc mục `::TestX` (tiền tố chuỗi ≠ tiền tố node id):
        mục vẫn có 1 ca, nhưng tổng theo mục 1 ≠ 2 node id."""
        rc, ra, _, temp = _chay_buoc_chon_ca(
            wf_chon_ca, ID_THU_THAP, tmp_path, ca_txt=["tests/unit/test_a.py::TestX"],
            stub_out=_ra_collect("tests/unit/test_a.py::TestX::test_1",
                                 "tests/unit/test_a.py::TestXY::test_2"))
        assert rc != 0, ra
        assert not (temp / "muc_nodeid.tsv").exists()

    # --- J. bước `chay`: pytest giả (đóng vai plugin), phán quyết bằng Python THẬT -----
    #
    # `ket_qua` của `_chay_c` là các cặp (node id, kiểu ca ở `_PHA_THEO_KIEU`) —
    # JSON-lines đúng như plugin ghi. Mặc định: ba mục MUC_A / MUC_B / MUC_C,
    # bảng `BANG_ABC`, năm node id. Mỗi ca "…_thi_do" dựng sao cho CHỈ MỘT luật
    # đứng giữa nó và xanh (rc 0, danh tính khớp, trừ đúng điều đang đo).

    def test_chay_xanh_khi_dat_het_va_goi_dung_plugin(self, wf_chon_ca, tmp_path):
        rc, ra, goi, temp = _chay_c(wf_chon_ca, tmp_path, _tat_ca("pass"))
        assert rc == 0, ra
        assert ("collect 5 · chạy 5 · passed 5 · failed 0 · errors 0 · skipped 0 · chạy dở 0"
                in ra), ra
        assert "KẾT LUẬN: 5/5 ca PASSED, không ca nào skip." in ra, ra
        assert goi == [_LOI_GOI_CHAY % (" ".join((MUC_A, MUC_B, MUC_C)),
                                        wf_chon_ca["env"]["BO_QUA"])], goi
        env_con = _doc_env_con(tmp_path)
        # Thư mục plugin đứng ĐẦU PYTHONPATH, đúng thư mục riêng (không phải `.github/scripts`).
        assert (os.path.realpath(env_con["PYTHONPATH"].split(os.pathsep)[0])
                == os.path.realpath(tmp_path / DUONG_PLUGIN_TUONG_DOI.parent)), env_con
        assert env_con["KET_QUA"] == "%s/ket_qua.jsonl" % temp, env_con

    def test_chay_doc_danh_sach_da_kiem_khong_doc_input(self, wf_chon_ca, tmp_path):
        """`CA` có mặt và khác danh sách ⇒ pytest vẫn chỉ nhận danh sách ĐÃ KIỂM."""
        rc, ra, goi, _ = _chay_c(wf_chon_ca, tmp_path, _tat_ca("pass"),
                                 ca="tests/api/test_khac.py $(touch${IFS}PWNED)")
        assert rc == 0, ra
        assert goi == [_LOI_GOI_CHAY % (" ".join((MUC_A, MUC_B, MUC_C)),
                                        wf_chon_ca["env"]["BO_QUA"])], goi
        assert not list(tmp_path.rglob("PWNED*")), "tải chèn lệnh ĐÃ THỰC THI"

    def test_chay_rc_khac_0_thi_do(self, wf_chon_ca, tmp_path):
        """Kết quả đủ, đạt, đúng danh tính, chỉ rc ≠ 0 — cô lập phép xét rc."""
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, _tat_ca("pass"), stub_rc=1)
        assert rc != 0, "pytest rc=1 mà bước xanh:\n%s" % ra

    def test_chay_khong_co_tep_ket_qua_thi_do(self, wf_chon_ca, tmp_path):
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, None)
        assert rc != 0, "không có tệp kết quả mà bước xanh:\n%s" % ra

    def test_chay_thieu_plugin_thi_do_va_khong_goi_pytest(self, wf_chon_ca, tmp_path):
        rc, ra, goi, _ = _chay_c(wf_chon_ca, tmp_path, _tat_ca("pass"), co_plugin=False)
        assert rc != 0, "thiếu plugin mà bước xanh:\n%s" % ra
        assert goi == [], "thiếu plugin mà vẫn gọi pytest: %r" % goi

    def test_chay_0_ca_thi_do(self, wf_chon_ca, tmp_path):
        """Bảng rỗng khớp kết quả rỗng (danh tính bằng nhau, không mục nào) — chỉ
        phép "0 ca PASSED" đứng giữa ca này và xanh."""
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, [], bang=[])
        assert rc != 0, "chạy 0 ca mà bước xanh:\n%s" % ra

    def test_chay_thieu_ca_thi_do(self, wf_chon_ca, tmp_path):
        """Phiên dừng giữa chừng: thiếu một ca (các ca còn lại đều đạt), rc 0."""
        ket_qua = [(n, "pass") for n in NODE_A + NODE_B[:1] + NODE_C]
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, ket_qua)
        assert rc != 0, "thiếu một ca mà bước xanh:\n%s" % ra
        assert "THIẾU %s" % NODE_B[1] in ra, ra

    def test_chay_cung_so_luong_khac_node_id_thi_do(self, wf_chon_ca, tmp_path):
        """CÙNG số lượng (5), đều đạt, rc 0 — nhưng một ca KHÁC ca đã collect."""
        ket_qua = [(n, "pass") for n in NODE_A + NODE_B[:1] + NODE_C]
        ket_qua.append(("tests/api/test_b.py::test_c[p3]", "pass"))
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, ket_qua)
        assert rc != 0, "cùng số lượng, khác node id mà bước xanh:\n%s" % ra
        assert ("THIẾU %s" % NODE_B[1] in ra
                and "THỪA  tests/api/test_b.py::test_c[p3]" in ra), ra

    def test_chay_va_cham_khoa_junit_thi_do(self, wf_chon_ca, tmp_path):
        """KD1 (Codex 23-11): hai node id khác nhau, CÙNG khoá JUnit
        `("tests.test_a.test_b", "test_x")`. Collect cả hai, chạy MỘT ⇒ đỏ. So
        qua khoá (classname, name) thì hai ca nhập làm một và lượt này XANH."""
        bang = [(n.split("::")[0], n) for n in NODE_VA_CHAM]
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, [(NODE_VA_CHAM[0], "pass")], bang=bang)
        assert rc != 0, "va chạm khoá JUnit che mất một ca:\n%s" % ra
        assert "THIẾU %s" % NODE_VA_CHAM[1] in ra, ra

    @pytest.mark.parametrize("kieu", ["fail", "loi-setup", "xpass-strict"])
    def test_chay_co_ca_do_ma_rc_0_thi_do(self, wf_chon_ca, kieu, tmp_path):
        ket_qua = _tat_ca("pass")
        ket_qua[0] = (ket_qua[0][0], kieu)
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, ket_qua)
        assert rc != 0, "có ca %s mà bước xanh:\n%s" % (kieu, ra)

    def test_chay_loi_teardown_khong_tinh_passed_thi_do(self, wf_chon_ca, tmp_path):
        """call ĐẠT, teardown LỖI, rc 0 (cô lập): ca ấy KHÔNG được tính PASSED."""
        ket_qua = _tat_ca("pass")
        ket_qua[0] = (ket_qua[0][0], "loi-teardown")
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, ket_qua)
        assert rc != 0, "teardown lỗi mà ca được tính PASSED:\n%s" % ra
        assert "passed 4 · failed 0 · errors 1" in ra, ra

    def test_chay_ca_chay_do_thi_do(self, wf_chon_ca, tmp_path):
        """Chỉ có pha setup (phiên chết giữa ca), rc 0 (cô lập) ⇒ đỏ."""
        ket_qua = _tat_ca("pass")
        ket_qua[0] = (ket_qua[0][0], "chay-do")
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, ket_qua)
        assert rc != 0, "ca chạy dở mà bước xanh:\n%s" % ra
        assert "chạy dở 1" in ra, ra

    def test_chay_pha_bao_hai_lan_thi_do(self, wf_chon_ca, tmp_path):
        """Một ca được báo HAI lượt (chạy lặp) — tập vẫn khớp, mọi ca đạt."""
        rc, ra, _, _ = _chay_buoc_chon_ca(
            wf_chon_ca, ID_CHAY, tmp_path, ca_txt=[MUC_A, MUC_B, MUC_C], bang=BANG_ABC,
            co_plugin=True,
            stub_ket_qua=_ket_qua(*_tat_ca("pass")) + _ket_qua((NODE_C[0], "pass")))
        assert rc != 0, "ca chạy lặp mà bước xanh:\n%s" % ra
        assert "HAI lần" in ra, ra

    def test_chay_toan_bo_skip_thi_do(self, wf_chon_ca, tmp_path):
        """KC2: collect N, skip CẢ N lúc chạy, rc 0, danh tính khớp ⇒ đỏ."""
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, _tat_ca("skip-setup"))
        assert rc != 0, "toàn bộ ca bị skip mà bước xanh:\n%s" % ra
        assert "0 ca PASSED" in ra, ra

    @pytest.mark.parametrize("kieu", ["skip-setup", "skip-call", "xfail"])
    def test_chay_mot_muc_toan_skip_thi_do(self, wf_chon_ca, kieu, tmp_path):
        """Các mục khác đạt (passed 3 > 0), nhưng MỌI ca của MUC_B bị skip / xfail
        ⇒ đỏ — mục khác đạt KHÔNG cứu được mục toàn skip."""
        ket_qua = [(n, kieu if n in NODE_B else "pass") for n, _ in _tat_ca("pass")]
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, ket_qua)
        assert rc != 0, "một mục toàn %s bị các mục khác che:\n%s" % (kieu, ra)
        assert "Mục %s" % MUC_B in ra, ra

    def test_chay_xpass_khong_strict_tinh_passed(self, wf_chon_ca, tmp_path):
        ket_qua = _tat_ca("pass")
        ket_qua[-1] = (ket_qua[-1][0], "xpass")
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, ket_qua)
        assert rc == 0, ra
        assert "passed 5" in ra, ra

    def test_chay_skip_mot_phan_xanh_va_noi_ro(self, wf_chon_ca, tmp_path):
        """Skip / xfail một phần (mục nào cũng còn ca đạt) ⇒ xanh, nhưng cảnh báo và
        kết luận in RÕ số ca skip; không câu nào nói "đủ"."""
        ket_qua = [(n, "xfail" if n == NODE_A[1] else "pass") for n, _ in _tat_ca("pass")]
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, ket_qua)
        assert rc == 0, ra
        assert "::warning::1 ca bị SKIP / XFAIL" in ra and "skipped 1" in ra, ra
        assert "XFAIL %s" % NODE_A[1] in ra, ra
        assert "KẾT LUẬN: 4/5 ca PASSED, 1 ca SKIP / XFAIL (KHÔNG được kiểm)." in ra, ra
        assert "đủ" not in ra, "skip một phần mà vẫn có câu nói 'đủ':\n%s" % ra

    @pytest.mark.parametrize("bang", [None, "tests/unit/test_a.py khong-co-tab\n"],
                             ids=["vang-mat", "sai-dinh-dang"])
    def test_chay_bang_muc_hong_thi_do(self, wf_chon_ca, bang, tmp_path):
        rc, ra, _, _ = _chay_c(wf_chon_ca, tmp_path, _tat_ca("pass"), bang=bang)
        assert rc != 0, "bảng mục → node id %r mà bước xanh:\n%s" % (bang, ra)

    # --- K. ba bước + plugin với pytest THẬT (không stub) -----------------------------------
    #
    # Đo thứ stub không đo được: `--collect-only -qq` dưới `addopts = -v`
    # (pytest.ini THẬT) in node id; plugin THẬT ghi đúng `report.nodeid` / pha /
    # outcome / wasxfail; skip, xfail, lỗi teardown, va chạm khoá, ca rơi sau collect.

    def test_that_xanh_dem_dung_lop_long_va_tham_so(self, wf_chon_ca, tmp_path):
        ket_qua = _chay_that(wf_chon_ca, tmp_path,
                             "tests/unit/test_a.py tests/test_goc.py::test_goc", TEP_THAT_XANH)
        assert [rc for _, rc, _ in ket_qua] == [0, 0, 0], ket_qua
        ra = ket_qua[-1][2]
        assert ("collect 5 · chạy 5 · passed 5 · failed 0 · errors 0 · skipped 0 · chạy dở 0"
                in ra), ra
        assert "KẾT LUẬN: 5/5 ca PASSED" in ra, ra

    @pytest.mark.parametrize("tep", [TEP_THAT_SKIP_MARKER, TEP_THAT_SKIP_FIXTURE],
                             ids=["marker", "fixture"])
    def test_that_skip_toan_bo_sau_collect_thi_do(self, wf_chon_ca, tep, tmp_path):
        """KC2: collect ra 2 ca (thu-thap xanh), lúc chạy cả 2 bị skip, rc 0 ⇒ đỏ."""
        ket_qua = _chay_that(wf_chon_ca, tmp_path, "tests/unit/test_a.py", tep)
        assert [rc for _, rc, _ in ket_qua][:2] == [0, 0], ket_qua
        assert len(ket_qua) == 3 and ket_qua[2][1] != 0, ket_qua
        assert "pytest rc=0" in ket_qua[2][2] and "0 ca PASSED" in ket_qua[2][2], ket_qua[2][2]

    def test_that_cung_so_luong_khac_node_id_thi_do(self, wf_chon_ca, tmp_path):
        """Tham số đổi giữa lượt collect và lượt chạy: cùng 2 ca, khác node id."""
        ket_qua = _chay_that(wf_chon_ca, tmp_path, "tests/unit/test_a.py", TEP_THAT_DOI_ID)
        assert [rc for _, rc, _ in ket_qua][:2] == [0, 0], ket_qua
        assert len(ket_qua) == 3 and ket_qua[2][1] != 0, ket_qua
        ra = ket_qua[2][2]
        assert "THIẾU tests/unit/test_a.py::test_x[a]" in ra, ra
        assert "THỪA  tests/unit/test_a.py::test_x[c]" in ra, ra

    def test_that_va_cham_khoa_junit_thi_do(self, wf_chon_ca, tmp_path):
        """KD1 đúng ví dụ của Codex, với pytest THẬT: collect cả hai node id va
        chạm khoá JUnit, lúc chạy chỉ còn một (rc 0, 1 passed) ⇒ đỏ."""
        ket_qua = _chay_that(wf_chon_ca, tmp_path, "tests/test_a/test_b.py tests/test_a.py",
                             TEP_THAT_VA_CHAM)
        assert [rc for _, rc, _ in ket_qua][:2] == [0, 0], ket_qua
        assert "Collect: 2 ca từ 2 mục." in ket_qua[1][2], ket_qua[1][2]
        assert len(ket_qua) == 3 and ket_qua[2][1] != 0, ket_qua
        assert "pytest rc=0" in ket_qua[2][2], ket_qua[2][2]
        assert "THIẾU %s" % NODE_VA_CHAM[1] in ket_qua[2][2], ket_qua[2][2]

    def test_that_thieu_mot_ca_sau_collect_thi_do(self, wf_chon_ca, tmp_path):
        ket_qua = _chay_that(wf_chon_ca, tmp_path, "tests/unit/test_a.py", TEP_THAT_THIEU_MOT_CA)
        assert [rc for _, rc, _ in ket_qua][:2] == [0, 0], ket_qua
        assert len(ket_qua) == 3 and ket_qua[2][1] != 0, ket_qua
        assert "THIẾU tests/unit/test_a.py::test_x[b]" in ket_qua[2][2], ket_qua[2][2]

    def test_that_loi_teardown_thi_do(self, wf_chon_ca, tmp_path):
        ket_qua = _chay_that(wf_chon_ca, tmp_path, "tests/unit/test_a.py", TEP_THAT_LOI_TEARDOWN)
        assert [rc for _, rc, _ in ket_qua][:2] == [0, 0], ket_qua
        assert len(ket_qua) == 3 and ket_qua[2][1] != 0, ket_qua
        assert "passed 1 · failed 0 · errors 1" in ket_qua[2][2], ket_qua[2][2]

    def test_that_xfail_toan_bo_mot_muc_thi_do(self, wf_chon_ca, tmp_path):
        """Mọi ca của `tests/unit/test_a.py` là xfail, `tests/test_goc.py` đạt, rc 0
        ⇒ đỏ theo luật "mục toàn skip"."""
        ket_qua = _chay_that(wf_chon_ca, tmp_path, "tests/unit/test_a.py tests/test_goc.py",
                             TEP_THAT_XFAIL_MOT_MUC)
        assert [rc for _, rc, _ in ket_qua][:2] == [0, 0], ket_qua
        assert len(ket_qua) == 3 and ket_qua[2][1] != 0, ket_qua
        ra = ket_qua[2][2]
        assert "pytest rc=0" in ra and "passed 1" in ra, ra
        assert "Mục tests/unit/test_a.py: toàn bộ 2 ca bị SKIP / XFAIL." in ra, ra

    def test_that_junit_prefix_trong_addopts_khong_anh_huong(self, wf_chon_ca, tmp_path):
        """KD1: trước đây `--junit-prefix` trong addopts làm mọi lượt "thiếu / thừa".
        Phán quyết theo node id gốc thì nó không còn liên quan."""
        ket_qua = _chay_that(wf_chon_ca, tmp_path,
                             "tests/unit/test_a.py tests/test_goc.py::test_goc", TEP_THAT_XANH,
                             them_addopts=("--junit-prefix=tien_to",))
        assert [rc for _, rc, _ in ket_qua] == [0, 0, 0], ket_qua
        assert "KẾT LUẬN: 5/5 ca PASSED" in ket_qua[-1][2], ket_qua[-1][2]

    def test_thu_muc_plugin_chi_co_mot_module(self):
        """Bước `chay` đặt thư mục plugin ĐẦU `PYTHONPATH` của lượt chạy test. Có
        thêm module nào ở đó (vd. chép nhầm `tests/`, `conftest.py`, `app.py`) là
        nó CHE module cùng tên của bộ test — kết quả không còn tương đương nightly."""
        co = sorted(p.name for p in DUONG_PLUGIN.parent.iterdir()
                    if p.name != "__pycache__" and not p.name.endswith(".pyc"))
        assert co == [DUONG_PLUGIN.name], (
            "%s phải chỉ có %s, thấy %r" % (DUONG_PLUGIN.parent, DUONG_PLUGIN.name, co))

    def test_that_plugin_thieu_bien_dich_thi_pytest_do(self, tmp_path):
        """Fail-closed: nạp plugin mà KHÔNG có biến đích ⇒ pytest thoát ≠ 0."""
        be = tmp_path / "be"
        (be / "tests").mkdir(parents=True)
        (be / "tests" / "test_a.py").write_text("def test_1():\n    pass\n", encoding="utf-8")
        plugin = _chep_plugin(tmp_path)
        env = dict(os.environ)
        for ten in ("CI_CHON_CA_KET_QUA", "PYTEST_ADDOPTS", "PYTEST_CURRENT_TEST"):
            env.pop(ten, None)
        env["PYTHONPATH"] = str(plugin.parent) + os.pathsep + env.get("PYTHONPATH", "")
        kq = subprocess.run(
            [sys.executable, "-m", "pytest", "tests/test_a.py", "-q", "-p", "no:cacheprovider",
             "-p", "ci_chon_ca_ghi_ket_qua"],
            cwd=be, env=env, capture_output=True, timeout=120,
        )
        ra = (kq.stdout + kq.stderr).decode("utf-8", errors="replace")
        assert kq.returncode != 0, "plugin thiếu biến đích mà pytest thoát 0:\n%s" % ra
        assert "CI_CHON_CA_KET_QUA" in ra, ra
