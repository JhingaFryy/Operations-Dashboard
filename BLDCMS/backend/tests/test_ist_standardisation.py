"""IST standardisation: new log lines carry IST with +05:30 (same instant); new PDFs carry the correct offset."""
import io, json, logging, re, time
from datetime import datetime, timezone

from app.core.ist_time import log_timestamp
from app.core import json_logging, logging as app_logging


def test_log_timestamp_is_ist_same_instant():
    epoch = 1765168633.123  # 2025-12-08T04:37:13.123Z
    text = log_timestamp(epoch)
    assert text.endswith("+05:30")
    assert datetime.fromisoformat(text).timestamp() == datetime.fromtimestamp(epoch, tz=timezone.utc).timestamp()


def test_pipe_and_json_formatters_emit_ist():
    record = logging.LogRecord("app.x", logging.INFO, __file__, 1, "hello", None, None)
    line = app_logging._formatter().format(record)
    assert re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+05:30 \| INFO", line)
    assert json.loads(json_logging.JsonLogFormatter().format(record))["timestamp"].endswith("+05:30")


def test_new_pdf_metadata_offset_is_correct():
    import app.core.pdf_time  # noqa: F401
    from reportlab.pdfgen import canvas
    buf = io.BytesIO(); c = canvas.Canvas(buf); c.drawString(10, 10, "x"); c.save()
    stamp = re.search(rb"/CreationDate \(D:(\d{14})([+-]\d\d)'(\d\d)'\)", buf.getvalue())
    off = time.localtime().tm_gmtoff
    assert int(stamp.group(2)) == int(off / 3600) and int(stamp.group(3)) == (abs(off) // 60) % 60
