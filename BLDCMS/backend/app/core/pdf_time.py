"""PDF metadata time (CreationDate / ModDate) with the CORRECT UTC offset.

reportlab 5.0.0's TimeStamp computes the offset minutes as `(tm_gmtoff % 3600) % 60`, which is 0 for
Asia/Kolkata (+19800 s), so every BL-DCMS PDF carried "+05'00'" - an instant 30 minutes off. This module
replaces that class once, with the same behaviour and the minutes computed as `(abs(gmtoff) // 60) % 60`.
Only NEW PDFs are affected; existing (signed) PDFs are never touched. Visible PDF times are rendered
separately in IST by pdf_service (format_ist)."""
import time

from reportlab.lib import utils as _rl_utils
from reportlab.pdfbase import pdfdoc as _rl_pdfdoc

_Original = _rl_utils.TimeStamp


class CorrectOffsetTimeStamp(_Original):
    def __init__(self, invariant=None):
        super().__init__(invariant)
        if self.tzname != "UTC":                       # invariant / SOURCE_DATE_EPOCH stay UTC, unchanged
            off = time.localtime(self.t).tm_gmtoff
            self.dhh = int(off / 3600)
            self.dmm = (abs(off) // 60) % 60


if not getattr(_rl_pdfdoc.TimeStamp, "_bldcms_offset_fix", False):
    CorrectOffsetTimeStamp._bldcms_offset_fix = True
    _rl_utils.TimeStamp = CorrectOffsetTimeStamp
    _rl_pdfdoc.TimeStamp = CorrectOffsetTimeStamp
