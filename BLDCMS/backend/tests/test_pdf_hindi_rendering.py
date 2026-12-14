"""Hindi (Devanagari) text in generated PDFs.

The failure: checksheet #5170's bilingual checkpoint labels printed as black squares. Every style
used Helvetica (standard-14, not embedded, WinAnsi only), which has no Devanagari glyphs. These
tests pin the fix in app/services/pdf_fonts.py: an embedded font that has the glyphs, HarfBuzz
shaping, and English-only text left exactly as before.
"""
import os
from io import BytesIO
from types import SimpleNamespace

import pytest
from pypdf import PdfReader
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import shapeStr

from app.services import pdf_fonts
from app.services.pdf_fonts import BOLD, REGULAR, Paragraph, needs_bilingual_font, register_fonts
from app.services.pdf_service import PdfService

LABEL = ("बोगी तथा अंडर फ्रेम - अंडर गियर निरीक्षण / Bogie and under frame - Under Gear Inspection > "
         "TM केबल की जाँच / Check TM cable")
SAMPLES = ["बोगी एवं अंडर फ्रेम", "निरीक्षण, स्थिति, सुरक्षित", "क्ष, त्र, ज्ञ, श्र", "कि की कु कू कृ",
           "TM केबल की जाँच / Check TM cable", "mm, µm, °C, Ω, ≥, ≤"]


def _fonts(pdf: bytes) -> dict[str, bool]:
    """BaseFont -> embedded?, over every page."""
    found = {}
    for page in PdfReader(BytesIO(pdf)).pages:
        for ref in (page["/Resources"].get("/Font") or {}).values():
            font = ref.get_object()
            descriptor = font.get("/FontDescriptor")
            descriptor = descriptor.get_object() if descriptor else {}
            found[str(font["/BaseFont"]).split("+")[-1]] = any(
                k in descriptor for k in ("/FontFile", "/FontFile2", "/FontFile3"))
    return found


def _text(pdf: bytes) -> str:
    """Extracted text with wrapping undone (a narrow cell breaks "Check TM cable" over two lines)."""
    return " ".join(" ".join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages).split())


def _checksheet_pdf(rows, **kwargs) -> bytes:
    return PdfService(output_dir=os.environ.get("TMPDIR", "/tmp"))._render_to_bytes(
        kwargs.pop("title", "Checksheet #5170"), kwargs.pop("metadata", {"Section": "SHIFT"}),
        [{"title": "Checking Points", "headers": ["Sr. No.", "Checking Point Details", "Standard", "Authority", "Observation"],
          "rows": rows, "row_styles": kwargs.pop("row_styles", None)}], **kwargs)


def test_hindi_checkpoint_labels_render_in_an_embedded_devanagari_font():
    pdf = _checksheet_pdf([(5, LABEL, "—", "—", "OK")])
    fonts = _fonts(pdf)
    assert fonts.get("BLDCMSNotoBilingual-Regular") is True        # embedded, not a viewer font
    assert "बोगी तथा अंडर" in _text(pdf)                            # real Devanagari text, not boxes
    assert "Check TM cable" in _text(pdf)


def test_english_only_checksheets_keep_helvetica_and_embed_nothing_new():
    pdf = _checksheet_pdf([(1, "Condition of Cattel guard & rail guard and their fixing bolts", "5 mm, 25 °C", "SMI", "OK")])
    assert not any(name.startswith("BLDCMS") for name in _fonts(pdf))
    assert "fixing bolts" in _text(pdf) and "25 °C" in _text(pdf)


@pytest.mark.parametrize("text,needed", [
    ("Check TM cable", False), ("mm, µm, °C, 0.105-0.140 – OK", False),   # all in WinAnsi
    ("निरीक्षण", True), ("Ω", True), ("≥ 50", True), ("≤ 0.2", True), ("TM केबल", True),
])
def test_only_text_helvetica_cannot_show_switches_font(text, needed):
    assert needs_bilingual_font(text) is needed
    style = ParagraphStyle("t", fontName="Helvetica", fontSize=9, leading=11)
    assert Paragraph(text, style).style.fontName == (REGULAR if needed else "Helvetica")


def test_bold_and_italic_styles_map_to_faces_that_have_devanagari():
    bold = ParagraphStyle("b", fontName="Helvetica-Bold", fontSize=9, leading=11)
    italic = ParagraphStyle("i", fontName="Helvetica-Oblique", fontSize=9, leading=11)
    assert Paragraph("निरीक्षण", bold).style.fontName == BOLD
    assert Paragraph("निरीक्षण", italic).style.fontName == REGULAR
    pdf = _checksheet_pdf([(1, LABEL, "", "", "ठीक")], row_styles=[{4: "fail"}],   # fail cell is bold red
                          title="बोगी एवं अंडर फ्रेम", banner="BL – डिजिटल चेकशीट")
    fonts = _fonts(pdf)
    assert fonts.get("BLDCMSNotoBilingual-Bold") is True and fonts.get("BLDCMSNotoBilingual-Regular") is True


def test_devanagari_lines_get_room_for_marks_above_and_below():
    style = ParagraphStyle("t", fontName="Helvetica", fontSize=9, leading=11)
    assert Paragraph("कि की कु कू कृ", style).style.leading >= 9 * 1.5
    assert Paragraph("Check", style).style.leading == 11


def test_devanagari_is_shaped_not_just_mapped():
    assert register_fonts() is True, "uharfbuzz must be installed (requirements.txt): without it conjuncts break"
    # A conjunct is one glyph, not three; a pre-base matra is reordered before its consonant.
    assert len(shapeStr("क्ष", REGULAR, 10)) == 1
    assert len(shapeStr("श्र", REGULAR, 10)) == 1
    ki = shapeStr("कि", REGULAR, 10)
    assert len(ki) == 2 and ki[1] == "क"
    face = pdfmetrics.getFont(REGULAR).face
    for sample in SAMPLES:
        for ch in sample:
            assert ord(ch) in face.charToGlyph, f"no glyph for {ch!r} ({ord(ch):04X})"


def test_fonts_resolve_independently_of_the_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert pdf_fonts.FONT_DIR.is_absolute()
    for name in ("BLDCMSNotoBilingual-Regular.ttf", "BLDCMSNotoBilingual-Bold.ttf", "OFL-NotoSans.txt",
                 "OFL-NotoSansDevanagari.txt", "OFL-NotoSansMath.txt"):
        assert (pdf_fonts.FONT_DIR / name).is_file()
    assert _fonts(_checksheet_pdf([(1, LABEL, "", "", "")])).get("BLDCMSNotoBilingual-Regular") is True


def test_long_bilingual_tables_paginate_without_losing_rows():
    rows = [(i, f"{LABEL} {i}", "≥ 50 MΩ", "SMI-262", "ठीक / OK") for i in range(1, 61)]
    pdf = _checksheet_pdf(rows)
    assert len(PdfReader(BytesIO(pdf)).pages) > 2
    text = _text(pdf)
    assert all(f"Check TM cable {i}" in text for i in (1, 30, 60))


def test_signature_block_with_hindi_names_and_bold_markup():
    service = PdfService(output_dir=os.environ.get("TMPDIR", "/tmp"))
    signature = SimpleNamespace(supervisor_name="टी. के. प्रसन्न कुमार", supervisor_employee_id="E1",
                                signing_timestamp=None, certificate_valid_from=None, certificate_valid_to=None,
                                certificate_subject="CN=Test", certificate_serial_number="01",
                                certificate_issuer="CN=Test CA", verification_status="VALID")
    pdf = service._render_to_bytes("Checksheet #1", {"Technician": "अवधेश सिंह"}, [],
                                   extra_story=service._signature_block("अवधेश सिंह", "E2", None, signature))
    assert "Digitally Signed By" in _text(pdf)
    assert {"BLDCMSNotoBilingual-Regular", "BLDCMSNotoBilingual-Bold"} <= set(_fonts(pdf))
