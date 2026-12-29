"""CHỈ Ở NHÁNH ci/*: phần 2/4 của bộ bản phá."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from _pha_lui_ban import ca_kiem  # noqa: E402

test_pha = ca_kiem(1, 4)
