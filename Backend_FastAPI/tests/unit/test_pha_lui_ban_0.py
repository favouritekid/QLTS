"""CHỈ Ở NHÁNH ci/*: phần 1/4 của bộ bản phá, kèm lượt đối chứng không phá gì."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from _pha_lui_ban import ca_doi_chung, ca_kiem  # noqa: E402

test_doi_chung = ca_doi_chung()
test_pha = ca_kiem(0, 4)
