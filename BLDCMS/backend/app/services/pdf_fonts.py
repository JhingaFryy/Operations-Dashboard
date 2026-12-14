"""Hindi (Devanagari) + English text in generated PDFs.

WHY THIS EXISTS. Every PDF style used Helvetica, one of the PDF "standard 14" fonts: it is not
embedded and only covers the WinAnsi (cp1252) character set. Devanagari - and symbols such as
Ω, ≥ and ≤ - have no glyph in it, so viewers drew them as empty boxes. The stored text was never
wrong; only the rendering was.

THE FIX. A paragraph whose text Helvetica can encode is left exactly as before (English-only PDFs
render as they always did). Any other paragraph is set in the bundled "BLDCMS Noto Bilingual"
font - Noto Sans + Noto Sans Devanagari + a few Noto Sans Math operators merged into ONE font
(app/assets/fonts/README.md) - with HarfBuzz shaping switched on, and a taller line height for
Devanagari's above/below-base marks. One font per paragraph matters: reportlab shapes a word with
the font of its first fragment, so a word mixing two fonts (e.g. "(जाँच)") would not be shaped.

The font is embedded (subset) into every PDF that uses it, from a path resolved relative to this
file - never a system font, never the working directory, never the network. Shaping needs the
`uharfbuzz` package; without it the glyphs still render, but conjuncts and matras would be wrong,
so this is logged loudly rather than silently.
"""
import logging
from functools import lru_cache
from pathlib import Path

import app.core.pdf_time  # noqa: F401 - correct PDF metadata UTC offset (reportlab 5.0.0 bug)
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph as _ReportlabParagraph

logger = logging.getLogger(__name__)

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
REGULAR = "BLDCMSBilingual"
BOLD = "BLDCMSBilingual-Bold"
_FILES = {REGULAR: "BLDCMSNotoBilingual-Regular.ttf", BOLD: "BLDCMSNotoBilingual-Bold.ttf"}

# Devanagari needs room for marks above (ि ी ँ reph, up to ~1.24 em) and below (ु ू ृ, ~0.41 em)
# the baseline; Helvetica styles here use ~1.22 em.
BILINGUAL_LEADING = 1.55


@lru_cache(maxsize=1)
def register_fonts() -> bool:
    """Registers the bundled fonts once per process. Returns whether HarfBuzz shaping is available."""
    for name, file_name in _FILES.items():
        pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / file_name)))
    # Devanagari has no italic: italic text uses the upright face rather than falling back to
    # a font without the glyphs.
    pdfmetrics.registerFontFamily(REGULAR, normal=REGULAR, bold=BOLD, italic=REGULAR, boldItalic=BOLD)
    shaping = bool(pdfmetrics.getFont(REGULAR).shapable)
    if not shaping:
        logger.error("uharfbuzz is not installed: Hindi text in PDFs will render without shaping "
                     "(broken conjuncts and matras). Install the pinned uharfbuzz from requirements.txt.")
    return shaping


def needs_bilingual_font(text: str) -> bool:
    """True when Helvetica (WinAnsi) cannot show every character of `text`."""
    try:
        text.encode("cp1252")
        return False
    except UnicodeEncodeError:
        return True


def _is_bold(font_name: str) -> bool:
    return "Bold" in font_name


def _bilingual_style(style: ParagraphStyle) -> ParagraphStyle:
    shaping = register_fonts()
    return ParagraphStyle(
        name=f"{style.name}-bilingual",
        parent=style,
        fontName=BOLD if _is_bold(style.fontName) else REGULAR,
        leading=max(style.leading, round(style.fontSize * BILINGUAL_LEADING, 1)),
        shaping=1 if shaping else 0,
    )


class Paragraph(_ReportlabParagraph):
    """reportlab's Paragraph, switching to the bilingual font only when the text needs it."""

    def __init__(self, text, style=None, *args, **kwargs):
        if style is not None and isinstance(text, str) and needs_bilingual_font(text):
            style = _bilingual_style(style)
        super().__init__(text, style, *args, **kwargs)
