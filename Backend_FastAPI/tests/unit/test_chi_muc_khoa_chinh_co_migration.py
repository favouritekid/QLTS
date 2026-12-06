# -*- coding: utf-8 -*-
"""Nợ 13 — khoá tĩnh: model khai chỉ mục trên ĐÚNG cột khoá chính (``Column(..., primary_key=True, index=True)`` sinh
``ix_<bảng>_<cột>``) thì PHẢI có migration TẠO chỉ mục ấy và KHÔNG migration nào GỠ nó. Không CSDL, không chạy migration.

Vì sao: 9 model từng khai ``index=True`` trên ``id`` mà chuỗi migration (và production) không có chỉ mục tương ứng — hoặc có rồi
bị gỡ (``n13pkidx20261204``). ``create_all()`` của CSDL thử dựng theo MODEL nên CSDL thử có chỉ mục mà production không có:
lệch môi trường không ai thấy. Khoá này chặn tái phát theo cả hai chiều: model khai mà migration chưa tạo, và migration đã
gỡ mà model vẫn khai.

Chọn "PHẢI có migration tạo" thay vì "cấm ``index=True`` trên cột khoá chính": 48 cột khoá chính khác khai ``index=True`` VÀ
có migration tạo đúng chỉ mục ấy (CSDL thật có) — cấm thẳng thì phải sửa 48 model cho lệch theo chiều ngược lại (CSDL có chỉ
mục mà model không biết), ngoài phạm vi nợ 13.

Phía model đọc từ ``Base.metadata`` sau khi nạp MỌI module ``app/models`` (bắt cả khai báo trải nhiều dòng — phép grep theo
dòng sót ``student.py``). Phía migration đọc AST mọi tệp ``alembic/versions``: một lần TẠO là ``op.create_index(<tên>)`` /
``op.f(<tên>)``, ``op.create_table(<bảng>, …, Column(<cột>, …, index=True))`` (Alembic tạo chỉ mục của ``Column(index=True)``
— đúng đường đã dựng ``ix_login_history_id``), ``Index(<tên>, …)`` trong ``create_table``, hoặc chuỗi SQL
``CREATE [UNIQUE] INDEX [CONCURRENTLY] [IF NOT EXISTS] <tên>``; một lần GỠ là ``op.drop_index(<tên>)`` hoặc chuỗi
``DROP INDEX [CONCURRENTLY] [IF EXISTS] <tên>``. Chỉ tính phần thuộc hàm KHÁC ``downgrade`` (kể cả hằng cấp module mà hàm
ấy tham chiếu — khuôn ``UPGRADE_SQL``). Tên bảng / cột / chỉ mục là biến cấp module gán chuỗi hằng cũng được phân giải.
"""
import ast
import importlib
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

GOC = Path(__file__).resolve().parents[2]
THU_MUC_MIGRATION = GOC / "alembic" / "versions"
THU_MUC_MODEL = GOC / "app" / "models"

#: Ngoại lệ CÓ GHI NỢ: model khai chỉ mục trùng khoá chính mà chưa migration nào tạo — CHƯA đo production (phiếu 04-12 chỉ
#: đọc 9 bảng nợ 13). Rà §6 04-12 tìm ra; chờ owner quyết (bỏ ``index=True`` như nợ 13, hay thêm migration). Mục khai mà nay
#: hết vi phạm ⇒ ĐỎ (gỡ mục).
CHUA_CO_MIGRATION_DA_GHI_NO = {
    "ix_path_subject_group_item_id": "path_subject_group_item — phase2_05 tạo bảng bằng SQL thô 'id SERIAL PRIMARY KEY'",
    "ix_document_audit_log_id": "document_audit_log — audit20260126001 create_table Column('id', nullable=False), không index",
}

_TAO_SQL = re.compile(r"CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(\w+)", re.I)
_GO_SQL = re.compile(r"DROP\s+INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+EXISTS\s+)?(\w+)", re.I)


def _nap_moi_model():
    """Nạp MỌI module dưới ``app/models`` để ``Base.metadata`` đủ bảng (thiếu một module ⇒ bảng ấy lọt khoá)."""
    for p in sorted(THU_MUC_MODEL.rglob("*.py")):
        rel = p.relative_to(GOC).with_suffix("")
        parts = list(rel.parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        importlib.import_module(".".join(parts))
    from app.models.base import Base

    return Base.metadata


def chi_muc_trung_khoa_chinh_cua_model():
    """``{tên chỉ mục: bảng}`` — chỉ mục của model có tập cột ĐÚNG BẰNG tập cột khoá chính."""
    out = {}
    for bang in _nap_moi_model().tables.values():
        pk = {c.name for c in bang.primary_key.columns}
        for cm in bang.indexes:
            cot = {c.name for c in cm.columns}
            if pk and cot == pk:
                out[cm.name] = bang.name
    return out


def _hang_chuoi_module(cay):
    out = {}
    for n in cay.body:
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            dich = n.targets if isinstance(n, ast.Assign) else [n.target]
            if isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                for t in dich:
                    if isinstance(t, ast.Name):
                        out[t.id] = n.value.value
    return out


def _chuoi(node, hang):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return hang.get(node.id)
    if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "f" and node.args:
        return _chuoi(node.args[0], hang)
    return None


def _ten_ham(node):
    return getattr(node.func, "attr", getattr(node.func, "id", None))


def _van_ban(nodes):
    """Mọi đoạn chuỗi hằng trong các nút (kể cả phần hằng của f-string)."""
    out = []
    for goc in nodes:
        for n in ast.walk(goc):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                out.append(n.value)
    return out


def chi_muc_tao_va_go_trong_migration(thu_muc=THU_MUC_MIGRATION):
    """``(tạo, gỡ)``: ``{tên chỉ mục: [tệp, …]}`` — chỉ tính phần thuộc hàm khác ``downgrade``."""
    tao, go = {}, {}
    for p in sorted(thu_muc.glob("*.py")):
        cay = ast.parse(p.read_text(encoding="utf-8"))
        hang = _hang_chuoi_module(cay)
        gan_module = {}
        for n in cay.body:
            if isinstance(n, (ast.Assign, ast.AnnAssign)):
                dich = n.targets if isinstance(n, ast.Assign) else [n.target]
                for t in dich:
                    if isinstance(t, ast.Name):
                        gan_module[t.id] = n.value
        for fn in [n for n in cay.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            if fn.name == "downgrade":
                continue
            # Hằng cấp module mà hàm tham chiếu (khuôn ``UPGRADE_SQL``) — MỘT bậc, kèm hằng mà hằng ấy dùng.
            ten_dung = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id in gan_module}
            ten_dung |= {
                m.id
                for t in list(ten_dung)
                for m in ast.walk(gan_module[t])
                if isinstance(m, ast.Name) and m.id in gan_module
            }
            nguon = [fn] + [gan_module[t] for t in sorted(ten_dung)]
            for s in _van_ban(nguon):
                for m in _TAO_SQL.finditer(s):
                    tao.setdefault(m.group(1), []).append(p.name)
                for m in _GO_SQL.finditer(s):
                    go.setdefault(m.group(1), []).append(p.name)
            for n in ast.walk(fn):
                if not isinstance(n, ast.Call):
                    continue
                ten = _ten_ham(n)
                if ten == "create_index" and n.args and _chuoi(n.args[0], hang):
                    tao.setdefault(_chuoi(n.args[0], hang), []).append(p.name)
                elif ten == "drop_index" and n.args and _chuoi(n.args[0], hang):
                    go.setdefault(_chuoi(n.args[0], hang), []).append(p.name)
                elif ten == "create_table" and n.args:
                    bang = _chuoi(n.args[0], hang)
                    for a in n.args[1:]:
                        if not isinstance(a, ast.Call):
                            continue
                        if _ten_ham(a) == "Column" and a.args and any(
                            k.arg == "index" and isinstance(k.value, ast.Constant) and k.value.value is True
                            for k in a.keywords
                        ):
                            tao.setdefault("ix_%s_%s" % (bang, _chuoi(a.args[0], hang)), []).append(p.name)
                        elif _ten_ham(a) == "Index" and a.args and _chuoi(a.args[0], hang):
                            tao.setdefault(_chuoi(a.args[0], hang), []).append(p.name)
    return tao, go


def test_chi_muc_trung_khoa_chinh_cua_model_deu_co_migration_tao():
    """Model khai chỉ mục trên đúng cột khoá chính mà KHÔNG migration nào tạo (ngoài sổ nợ) ⇒ ĐỎ, kèm tên."""
    model = chi_muc_trung_khoa_chinh_cua_model()
    tao_mig, _ = chi_muc_tao_va_go_trong_migration()
    thieu = sorted(
        "%s (%s)" % (cm, bang)
        for cm, bang in model.items()
        if cm not in tao_mig and cm not in CHUA_CO_MIGRATION_DA_GHI_NO
    )
    assert not thieu, (
        "model khai index=True trên cột khoá chính nhưng không migration nào tạo chỉ mục — CSDL thử (create_all) sẽ có chỉ "
        "mục mà production không có. Bỏ index=True ở model (khoá chính đã có chỉ mục duy nhất) hoặc thêm migration: %s" % thieu
    )


def test_chi_muc_trung_khoa_chinh_cua_model_khong_bi_migration_go():
    """Model vẫn khai chỉ mục mà một migration (không phải ``downgrade``) đã GỠ nó ⇒ ĐỎ (vd. trả ``index=True`` cho
    ``login_history`` sau ``n13pkidx20261204``)."""
    model = chi_muc_trung_khoa_chinh_cua_model()
    _, go_mig = chi_muc_tao_va_go_trong_migration()
    bi_go = sorted("%s (%s: %s)" % (cm, bang, ", ".join(go_mig[cm])) for cm, bang in model.items() if cm in go_mig)
    assert not bi_go, "model khai chỉ mục mà migration đã gỡ: %s" % bi_go


def test_so_no_chi_muc_khong_mo_coi():
    """Mục ``CHUA_CO_MIGRATION_DA_GHI_NO`` nay hết vi phạm (model bỏ khai, hoặc đã có migration tạo) ⇒ ĐỎ: gỡ mục."""
    model = chi_muc_trung_khoa_chinh_cua_model()
    tao_mig, _ = chi_muc_tao_va_go_trong_migration()
    mo_coi = sorted(cm for cm in CHUA_CO_MIGRATION_DA_GHI_NO if cm not in model or cm in tao_mig)
    assert not mo_coi, mo_coi


def test_no_13_chin_bang_khong_con_chi_muc_trung_khoa_chinh_trong_model():
    """Đúng 9 bảng nợ 13: model KHÔNG còn chỉ mục nào trên đúng cột khoá chính (đối chứng độc lập với bộ đọc migration)."""
    model = chi_muc_trung_khoa_chinh_cua_model()
    chin_bang = {
        "path_subject_group_config",
        "login_history",
        "notification_consent",
        "notification_consent_history",
        "notification_delivery",
        "notification_quota",
        "offering_admission_round",
        "staff_zalo_bot_link",
        "zalo_token_store",
    }
    con = sorted("%s (%s)" % (cm, bang) for cm, bang in model.items() if bang in chin_bang)
    assert not con, con


def test_bo_doc_migration_thay_ca_bon_cach_tao_va_hai_cach_go(tmp_path):
    """Bộ đọc migration (tổng hợp): thấy create_index / op.f, create_table + Column(index=True) với tên bảng là hằng module,
    SQL ``CREATE INDEX IF NOT EXISTS`` trong hằng module mà ``upgrade`` dùng; thấy drop_index và SQL ``DROP INDEX IF EXISTS``;
    BỎ QUA mọi thứ trong ``downgrade``."""
    (tmp_path / "m1.py").write_text(
        "_T = 'bang_b'\n"
        "UP = \"\"\"DO $x$ BEGIN CREATE INDEX IF NOT EXISTS ix_c_id ON c (id); DROP INDEX IF EXISTS ix_d_id; END $x$\"\"\"\n"
        "DOWN = 'CREATE INDEX ix_e_id ON e (id)'\n"
        "def upgrade():\n"
        "    op.create_index(op.f('ix_a_id'), 'a', ['id'])\n"
        "    op.create_table(_T, sa.Column('id', sa.Integer(), primary_key=True, index=True))\n"
        "    op.drop_index('ix_f_id', table_name='f')\n"
        "    op.get_bind().exec_driver_sql(UP)\n"
        "def downgrade():\n"
        "    op.get_bind().exec_driver_sql(DOWN)\n"
        "    op.drop_index('ix_a_id', table_name='a')\n",
        encoding="utf-8",
    )
    tao, go = chi_muc_tao_va_go_trong_migration(tmp_path)
    assert set(tao) == {"ix_a_id", "ix_bang_b_id", "ix_c_id"}, tao
    assert set(go) == {"ix_d_id", "ix_f_id"}, go
