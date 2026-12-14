"""Build the bundled BL-DCMS bilingual PDF fonts (Regular, Bold) from upstream Noto releases.

The PDF renderer (reportlab) shapes a run of text with ONE font, so a single font has to carry
Latin, Devanagari and the engineering symbols used on checksheets. This merges, per weight:

  Noto Sans            - Latin, Latin-1, Latin Extended-A, Greek, punctuation, currency, letterlike
  Noto Sans Devanagari - Devanagari (+ Vedic extensions, danda, ZWJ/ZWNJ, dotted circle)
  Noto Sans Math       - only the math operators / arrows Noto Sans lacks (>= <= +- ...), no MATH table

All three are SIL Open Font License 1.1 with no Reserved Font Name, so a modified (merged) version
may be redistributed under the same licence; it is renamed so it can never be mistaken for upstream.

Usage (build machine only - needs fonttools, never installed in the application venv):
  python scripts/fonts/build_bilingual_font.py <NotoSans-W.ttf> <NotoSansDevanagari-W.ttf> <NotoSansMath-Regular.ttf> <Weight> <out.ttf>
"""
import sys
from fontTools import subset
from fontTools.merge import Merger, Options as MergeOptions
from fontTools.ttLib import TTFont

FAMILY = 'BLDCMS Noto Bilingual'

LATIN_RANGES = [(0x0020, 0x007E), (0x00A0, 0x024F), (0x0370, 0x03FF), (0x1E00, 0x1EFF), (0x2000, 0x206F),
                (0x2070, 0x209F), (0x20A0, 0x20CF), (0x2100, 0x214F), (0x2150, 0x218F), (0x25CC, 0x25CC)]
LATIN_FEATURES = ('ccmp', 'locl', 'kern', 'mark', 'mkmk')
MATH_RANGES = [(0x2190, 0x21FF), (0x2200, 0x22FF), (0x2126, 0x2126)]


def _subset(path, ranges, out, features=('*',), drop=()):
    font = TTFont(path)
    options = subset.Options()
    options.layout_features = list(features)
    options.name_IDs = ['*']
    options.name_languages = ['*']
    options.notdef_outline = True
    options.glyph_names = True
    options.drop_tables += list(drop)
    options.hinting = False
    sub = subset.Subsetter(options)
    sub.populate(unicodes=[u for a, b in ranges for u in range(a, b + 1)])
    sub.subset(font)
    font.save(out)
    return out


def build(latin, deva, math, weight, out):
    # Latin keeps only the always-on features. No 'liga'/'dlig': a ligature glyph such as "fi" has no
    # Unicode value, so it would vanish when the PDF's text is copied or searched ("fixing" -> "xing").
    tmp_latin = _subset(latin, LATIN_RANGES, out + '.latin.tmp', features=LATIN_FEATURES)
    # The Devanagari font is kept whole: every glyph is reachable only through its GSUB/GPOS.
    tmp_math = _subset(math, MATH_RANGES, out + '.math.tmp', features=(), drop=('MATH',))
    merged = Merger(options=MergeOptions(drop_tables=['vhea', 'vmtx'])).merge([tmp_latin, deva, tmp_math])

    ps_name = f"BLDCMSNotoBilingual-{weight}"
    names = merged['name']
    for rec in list(names.names):
        if rec.nameID in (1, 3, 4, 6, 16, 17, 21, 22):
            names.removeNames(nameID=rec.nameID)
    for nid, value in {1: FAMILY, 2: weight, 3: f"{ps_name};BL-DCMS merge of Noto Sans + Noto Sans Devanagari + Noto Sans Math",
                       4: f"{FAMILY} {weight}", 6: ps_name}.items():
        names.setName(value, nid, 3, 1, 0x409)
        names.setName(value, nid, 1, 0, 0)
    names.setName('Merged for BL-DCMS PDF output from Noto Sans v2.015, Noto Sans Devanagari v2.007 and '
                  'Noto Sans Math v3.000 (SIL OFL 1.1). Not the upstream Noto fonts.', 10, 3, 1, 0x409)
    merged['OS/2'].fsType = 0          # installable embedding, as upstream
    merged['OS/2'].usWeightClass = 700 if weight == 'Bold' else 400
    merged['head'].macStyle = 1 if weight == 'Bold' else 0
    merged['OS/2'].fsSelection = (merged['OS/2'].fsSelection & ~0b1100001) | (0b100000 if weight == 'Bold' else 0b1000000)
    merged.save(out)
    import os
    os.remove(tmp_latin); os.remove(tmp_math)


if __name__ == '__main__':
    build(*sys.argv[1:6])
