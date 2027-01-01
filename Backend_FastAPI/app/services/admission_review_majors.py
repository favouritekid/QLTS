# app/services/admission_review_majors.py
"""Tên, mã và trình độ của một học vụ, dạng dùng chung cho mọi phần của màn lần xét. Hàm thuần: không CSDL, không log.

Trình độ luôn đi cùng tên ngành: nhiều ngành có cả dòng cao đẳng lẫn dòng trung cấp trùng tên, chỉ ghi tên thì người nhập số trên giấy
chọn nhầm dòng.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Tuple


@dataclass(frozen=True)
class MajorRef:
    """``MajorRef`` của khuôn phản hồi. Bốn trường sau là ``None`` khi học vụ không nối được tới loại hình hoặc ngành."""

    offering_academic_info_id: int
    major_code: Optional[str] = None
    major_name: Optional[str] = None
    degree_level: Optional[str] = None
    offering_type: Optional[str] = None


def major_refs(rows: Iterable[Any]) -> Dict[int, MajorRef]:
    """{học vụ: ``MajorRef``} từ hàng của ``admission_review_repository.read_major_rows``."""
    return {
        int(r.id): MajorRef(int(r.id), r.major_code, r.major_name, r.degree_level, r.offering_type) for r in rows
    }


def major_out(ref: MajorRef) -> Dict[str, Any]:
    return {
        "offering_academic_info_id": ref.offering_academic_info_id,
        "major_code": ref.major_code,
        "major_name": ref.major_name,
        "degree_level": ref.degree_level,
        "offering_type": ref.offering_type,
    }


def major_order(ref: MajorRef) -> Tuple[Any, ...]:
    """Khoá sắp: mã ngành, trình độ, id; học vụ thiếu mã hoặc thiếu trình độ đứng cuối bậc của nó."""
    return (
        ref.major_code is None,
        ref.major_code or "",
        ref.degree_level is None,
        ref.degree_level or "",
        ref.offering_academic_info_id,
    )


def major_name_text(ref: MajorRef) -> str:
    """``Điều dưỡng (Cao đẳng)``. Học vụ không còn tên ngành ⇒ nêu id, để còn tra được."""
    name = ref.major_name or "ngành không còn tên (học vụ số %d)" % ref.offering_academic_info_id
    return "%s (%s)" % (name, ref.degree_level) if ref.degree_level else name


def major_text(ref: MajorRef) -> str:
    """Tên kèm mã, dùng trong câu báo: ``Điều dưỡng (Cao đẳng), mã 6720301``."""
    return "%s, mã %s" % (major_name_text(ref), ref.major_code) if ref.major_code else major_name_text(ref)
