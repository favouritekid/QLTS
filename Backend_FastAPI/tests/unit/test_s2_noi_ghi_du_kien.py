# -*- coding: utf-8 -*-
"""Mọi nơi trong ``app/`` ghi cột DỮ KIỆN của hồ sơ phải đã được phân loại: em đang giữ chỗ ở một lần xét đã khoá thì nơi ấy chặn bằng gì,
hay vì sao không cần chặn. Thêm nơi ghi mới mà chưa phân loại ⇒ đỏ, nêu tệp và dòng.

Đọc cây cú pháp, bốn kiểu ghi: gán thuộc tính (kể cả sửa tại chỗ trong cột JSON), ``setattr``, ``.values(...)``, SQL thô ``UPDATE
admission_profile``. Cây cú pháp không cho biết kiểu của đối tượng nên mọi chỗ trùng TÊN cột đều bị bắt; chỗ nào ghi vào thứ khác thì khai ở
``KHONG_PHAI_HO_SO``. Tên cột chỉ biết lúc chạy (``setattr(x, ten, …)``, ``.values(**gia_tri)``) thì ghi là ``*``."""
import ast
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import pytest

from app.models import AdmissionProfile

APP = Path(__file__).resolve().parents[2] / "app"

#: Cột mà lần xét chấm điểm, xếp chỗ hoặc Quyết định in ra từ đó.
COT_DU_KIEN = set(
    "lead_id academic_year offering_admission_config_id selected_subject_group_id uses_choice_engine applied_rules document_debt "
    "full_name dob gender email phone citizen_id social_insurance_number nationality ethnicity religion disability_type "
    "permanent_province permanent_district permanent_ward permanent_residential_group permanent_street_address permanent_commune_code "
    "place_of_birth native_place union_entry_date party_entry_date party_official_entry_date family_info "
    "academic_history gpa_overall conduct health_category graduation_year cultural_education_level vocational_qualification "
    "area_resolution_basis priority_object_codes priority_object_evidence priority_resolution_snapshot "
    "applicable_circular applicable_circular_source applicable_circular_set_at applicable_circular_set_by_id".split()
)
#: Cột ghi lại quy trình: trạng thái, ai làm gì lúc nào, vì sao; số liệu tính sẵn. Đổi trạng thái đã có chốt riêng ở ``transition``.
COT_QUY_TRINH = set(
    "id status version created_at updated_at first_submitted_at first_submitted_source cached_completion cached_readiness "
    "cached_derived_at approved_at approved_by_id approval_notes survey_sent_at survey_tracking_id rejected_at rejected_by_id "
    "rejection_reason revision_requested_at revision_requested_by_id revision_reason resubmitted_at resubmitted_by_id resubmit_notes "
    "overridden_at overridden_by_id override_reason confirmed_at confirmed_by_id confirmed_via assigned_reviewer_id assigned_at "
    "is_dropped dropped_at dropped_by_id dropped_reason major_change_requested".split()
)

#: Nơi ghi tự gọi ``check_profile_not_held`` TRƯỚC khi ghi.
CHAN = {
    "services/priority_override_service.py": {
        "override_kv": "area_resolution_basis priority_resolution_snapshot",
        "verify_object_evidence": "priority_object_evidence priority_resolution_snapshot",
        "reject_object_evidence": "priority_object_evidence priority_resolution_snapshot",
        "untick_priority_evidence": "priority_object_codes priority_object_evidence priority_resolution_snapshot",
    },
    "services/applicable_circular_service.py": {
        "change_applicable_circular": (
            "applicable_circular applicable_circular_source applicable_circular_set_at applicable_circular_set_by_id"
        ),
    },
    "services/admission_service.py": {
        "upload_priority_evidence_document": "priority_object_evidence priority_resolution_snapshot",
    },
}
#: Ghép tên trường THCS: bỏ qua em đang giữ chỗ và đếm riêng.
BO_QUA = {"services/thcs_school_mapping_service.py": {"ThcsSchoolMappingService.apply_mappings": "academic_history"}}
#: Chỉ chạy khi hồ sơ ở trạng thái mà em giữ chỗ không đứng được: nháp, bị từ chối, yêu cầu bổ sung; hoặc đã duyệt trở đi.
TRANG_THAI_KHAC = {
    "services/admission_service.py": {
        "update_profile": (
            "citizen_id full_name phone email dob gender permanent_province permanent_district permanent_ward permanent_residential_group "
            "permanent_street_address place_of_birth native_place social_insurance_number nationality ethnicity religion disability_type "
            "union_entry_date party_entry_date party_official_entry_date family_info academic_history cultural_education_level "
            "vocational_qualification permanent_commune_code area_resolution_basis priority_object_codes priority_object_evidence"
        ),
        "_reresolve_documents_snapshot": "applied_rules",
        "_commit_major_change_path_quota": "applied_rules",
        "submit_and_evaluate": "document_debt",
        "apply_minor_correction": "*",
    },
}
#: Đứng sau chốt đổi trạng thái (``check_status_transition``) hoặc chốt công bố (``check_new_admission``).
SAU_CHOT_TRANG_THAI = {
    "services/admission_state_service.py": {
        "transition": "*",
        "_dong_dau_lan_nop_dau": "applicable_circular applicable_circular_source applicable_circular_set_at applicable_circular_set_by_id",
    },
    "services/priority_service.py": {"freeze_priority_snapshot": "priority_resolution_snapshot"},
}
#: Đồng bộ với khách: họ tên đã chốt ở ``settle_held_full_name`` trước vòng ghi; điện thoại, email không in ở Quyết định nên vẫn đồng bộ.
THEO_KHACH = {"services/lead_profile_sync.py": {"sync_profile_from_lead": "*", "sync_lead_from_profile": "phone *"}}
#: Giấy tờ và tiền vẫn cho làm; Quyết định tính lại trước khi in.
GIAY_TO_VA_TIEN = {"services/admission_service.py": {"record_application_fee_payment": "applied_rules"}}
#: Bản tạm để xem trước khu vực, không lưu.
XEM_TRUOC = {
    "routers/admissions_v2.py": {
        "preview_priority_kv": (
            "cultural_education_level vocational_qualification area_resolution_basis permanent_commune_code academic_history "
            "priority_object_codes"
        ),
    },
}
#: ``setattr`` / ``.values`` theo tên cột lúc chạy, nhưng ghi vào bảng khác: mỗi tệp một dãy tên hàm.
KHONG_PHAI_HO_SO = {
    tep: dict.fromkeys(cac_ham.split(), "*")
    for tep, cac_ham in {
        "repositories/admission_config_repository.py": (
            "AdmissionConfigRepository.update_subject AdmissionConfigRepository.update_subject_group "
            "AdmissionConfigRepository.update_method AdmissionConfigRepository.update_criteria"
        ),
        # Hàm sửa chung của mọi kho dữ liệu: ``test_khong_ai_sua_ho_so_qua_ham_chung`` giữ cho hồ sơ không đi đường này.
        "repositories/base.py": "BaseRepository.update",
        "repositories/config_repository.py": "DistributionRuleRepository.update_and_fetch",
        "repositories/document_group_repository.py": "DocumentGroupRepository.update_group",
        "repositories/notification_repository.py": "NotificationRepository.bulk_create",
        "repositories/priority_config_repository.py": "PriorityConfigRepository.update_area PriorityConfigRepository.update_object",
        "routers/admin/installment_plans.py": "update_installment_plan",
        "scripts/import_moet_schools_3_provinces.py": "upsert_one",
        "scripts/seed_notification_template_library.py": "_upsert_template",
        "services/admission_path_service.py": "AdmissionPathService.upsert_criteria",
        "services/admission_report_service.py": "AdmissionReportService.get_weekly_report AdmissionReportService._totals",
        "services/admission_round_service.py": "AdmissionRoundService.update",
        "services/collaborator_service.py": "update_collaborator",
        "services/commission_service.py": "update_policy",
        "services/kpi_planning_service.py": "_refresh_month _write_overrides",
        "services/lead_service.py": "update_lead get_lead_timeline update_consultation",
        "services/notification_preference_service.py": "update_user_preference",
        "services/notification_rule_crud_service.py": "update_rule",
        "services/notification_template_service.py": "update_template",
        "services/organization_service.py": (
            "update_organization_unit update_major_program update_program_offering update_academic_info update_semester_tuition"
        ),
        "services/path_subject_group_service.py": "PathSubjectGroupService.update_config PathSubjectGroupService.update_item",
        "services/pipeline_service.py": "update_pipeline_stage update_consultation_status",
        "services/sms_campaign_service.py": "SmsCampaignService.update_campaign",
        "services/sms_contact_service.py": "SmsContactService.update_group SmsContactService.update_contact",
        "services/user_service.py": "update_user update_profile",
        "services/vn_locality_service.py": "VnLocalityService.update_commune",
        "services/vn_school_service.py": "VnSchoolService.update_school VnSchoolService.update_kv_assignment",
    }.items()
}
NHOM = (CHAN, BO_QUA, TRANG_THAI_KHAC, SAU_CHOT_TRANG_THAI, THEO_KHACH, GIAY_TO_VA_TIEN, XEM_TRUOC, KHONG_PHAI_HO_SO)

SQL_THO = re.compile(r'\bUPDATE\s+(ONLY\s+)?("?\w+"?\.)?"?admission_profile"?(?!\w)', re.IGNORECASE)


def _ten_tat(cay):
    """``{tên biến: các biểu thức đã gán cho nó}`` trong một tệp; chỉ lấy ``a = x`` và ``a, b = x, y``."""
    ra = defaultdict(set)
    for nut in ast.walk(cay):
        for dich in nut.targets if isinstance(nut, ast.Assign) else ():
            song_song = isinstance(dich, ast.Tuple) and isinstance(nut.value, ast.Tuple)
            for a, b in zip(dich.elts, nut.value.elts) if song_song else [(dich, nut.value)]:
                if isinstance(a, ast.Name):
                    ra[a.id].add(ast.unparse(b))
    return ra


def _ghi_bang_khac(nut, ten_tat):
    """Câu lệnh ``update(X)…`` / ``insert(X)…`` này có CHẮC CHẮN ghi vào một bảng khác hồ sơ không; mã không nói rõ ``X`` thì không."""
    while isinstance(nut, (ast.Call, ast.Attribute)):
        if isinstance(nut, ast.Call) and re.search(r"(update|insert)$", ast.unparse(nut.func)):
            x = ast.unparse(nut.args[0] if nut.args else nut.func.value)
            lop = [t.replace(".__table__", "").rsplit(".", 1)[-1] for t in ten_tat.get(x, {x})]
            return all(re.fullmatch(r"[A-Z]\w+", ten) and ten != "AdmissionProfile" for ten in lop)
        nut = nut.func if isinstance(nut, ast.Call) else nut.value
    return False


def _cot_ghi(nut, ten_tat, trong_mo_hinh):
    """Các cột mà MỘT nút cú pháp ghi vào (``*``: tên chỉ biết lúc chạy); rỗng nếu nút không ghi gì."""

    def ten(x):
        return x.value if isinstance(x, ast.Constant) else "*"

    if isinstance(getattr(nut, "ctx", None), (ast.Store, ast.Del)):
        while isinstance(nut, ast.Subscript):
            nut = nut.value
        if isinstance(nut, ast.Attribute) and (trong_mo_hinh or ast.unparse(nut.value) != "self"):
            return [nut.attr]
    elif isinstance(nut, ast.Constant) and isinstance(nut.value, str) and SQL_THO.search(nut.value):
        return ["*"]
    elif isinstance(nut, ast.Call):
        ham = ast.unparse(nut.func).rsplit(".", 1)[-1]
        if ham in ("setattr", "flag_modified", "set_attribute") and len(nut.args) >= 2:
            return [ten(nut.args[1])]
        if ham == "values" and (nut.args or nut.keywords) and not _ghi_bang_khac(nut.func, ten_tat):
            tu_dien = [k for a in nut.args for k in (a.keys if isinstance(a, ast.Dict) else [None])]
            return [k.arg or "*" for k in nut.keywords] + [ten(k) for k in tu_dien]
    return []


def quet(nguon):
    """``[(hàm, cột, dòng)]`` của mọi nơi ghi cột dữ kiện trong một tệp mã."""
    cay = ast.parse(nguon)
    ten_tat, ra = _ten_tat(cay), []

    def di(nut, ham):
        if isinstance(nut, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            ham = ham + [nut.name]
        cot = _cot_ghi(nut, ten_tat, trong_mo_hinh="AdmissionProfile" in ham)
        ra.extend((".".join(ham), c, nut.lineno) for c in cot if c == "*" or c in COT_DU_KIEN)
        for con in ast.iter_child_nodes(nut):
            di(con, ham)

    di(cay, [])
    return ra


@lru_cache(maxsize=1)
def _noi_ghi():
    """``{(tệp, hàm, cột): dòng đầu tiên}`` của toàn ``app/``."""
    ra = {}
    for tep in sorted(APP.rglob("*.py")):
        for ham, cot, dong in quet(tep.read_text(encoding="utf-8")):
            ra.setdefault((tep.relative_to(APP).as_posix(), ham, cot), dong)
    return ra


def _da_khai():
    return {
        (tep, ham, cot)
        for nhom in NHOM
        for tep, cac_ham in nhom.items()
        for ham, cac_cot in cac_ham.items()
        for cot in cac_cot.split()
    }


def test_moi_cot_cua_ho_so_da_xep_loai():
    assert not COT_DU_KIEN & COT_QUY_TRINH
    lech = set(AdmissionProfile.__table__.columns.keys()) ^ (COT_DU_KIEN | COT_QUY_TRINH)
    assert not lech, "cột chưa xếp loại, hoặc đã khai mà không còn: %s" % sorted(lech)


def test_moi_noi_ghi_du_kien_da_duoc_phan_loai():
    da_khai = _da_khai()
    moi = "; ".join(
        "app/%s:%d %s ghi %s" % (tep, dong, ham or "(ngoài hàm)", cot)
        for (tep, ham, cot), dong in _noi_ghi().items()
        if (tep, ham, cot) not in da_khai
    )
    assert not moi, "nơi ghi dữ kiện hồ sơ chưa phân loại: %s. Em đang giữ chỗ thì chặn (CHAN), hoặc nêu vì sao không cần." % moi


def test_danh_sach_phan_loai_khong_con_muc_thua():
    thua = sorted(_da_khai() - set(_noi_ghi()))
    assert not thua, "đã khai mà mã không còn ghi ở đó: %s" % thua


def test_nhom_chan_hoi_giu_cho_truoc_lan_ghi_dau():
    sai = []
    for tep, cac_ham in CHAN.items():
        nguon = (APP / tep).read_text(encoding="utf-8")
        ghi = quet(nguon)
        for nut in ast.walk(ast.parse(nguon)):
            if isinstance(nut, ast.AsyncFunctionDef) and nut.name in cac_ham:
                cho = [g for g in ast.walk(nut) if isinstance(g, ast.Await)]
                hoi = [g.lineno for g in cho if ast.unparse(g.value).startswith("check_profile_not_held(")]
                if not hoi or min(hoi) > min(dong for ham, _cot, dong in ghi if ham == nut.name):
                    sai.append((tep, nut.name))
    assert not sai, "xếp vào nhóm chặn mà không hỏi giữ chỗ trước lần ghi đầu: %s" % sai


def test_khong_ai_sua_ho_so_qua_ham_chung():
    # ``AdmissionRepository`` thừa hưởng ``BaseRepository.update``, hàm gán theo tên cột: gọi nó cho hồ sơ thì phép quét không thấy cột.
    goi = []
    for tep in sorted(APP.rglob("*.py")):
        nguon = tep.read_text(encoding="utf-8")
        kho = [re.escape(t) for t in set(re.findall(r"([\w.]+) = (?:\w+\.)*AdmissionRepository\(", nguon))]
        mau = r"(?<![\w.])(?:%s)\.update\(" % "|".join(kho + [r"(?:\w+\.)*AdmissionRepository\([\w.]*\)"])
        goi += ["app/%s: %s" % (tep.relative_to(APP).as_posix(), g) for g in re.findall(mau, nguon)]
    assert not goi, "sửa hồ sơ qua hàm chung của kho dữ liệu: %s" % goi


@pytest.mark.parametrize(
    "ma, cot",
    [
        ("p.full_name = x", "full_name"),
        ("p.applied_rules['a']['b'] = x", "applied_rules"),
        ("setattr(p, 'dob', x)", "dob"),
        ("setattr(p, ten, x)", "*"),
        ("db.execute(update(models.AdmissionProfile).where(a).values(academic_history=x))", "academic_history"),
        ("t = AdmissionProfile.__table__\n    db.execute(t.update().values(**x))", "*"),
        ("db.execute(text(f'UPDATE admission_profile SET {a} = :x'))", "*"),
    ],
)
def test_phep_quet_thay_du_bon_kieu_ghi(ma, cot):
    assert [(h, c) for h, c, _d in quet("def ghi(db, p, a, x, ten):\n    " + ma)] == [("ghi", cot)]
