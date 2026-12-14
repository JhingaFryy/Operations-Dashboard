"""Checks a rebuilt BLDCMS Noto Bilingual font against the upstream Noto fonts it was merged from.

usage: python verify_font.py <dir>   where <dir> holds fonts/BLDCMSNotoBilingual-{Regular,Bold}.ttf and the
upstream files as dl/deva/NotoSansDevanagari-W.ttf, dl/latin/NotoSans-W.ttf. Needs fonttools + uharfbuzz.
Prints RESULT OK when every Devanagari test string shapes to exactly the upstream glyphs and positions.
"""
import sys, uharfbuzz as hb
from fontTools.ttLib import TTFont
S = sys.argv[1]
def shape(path, text, liga=True):
    face = hb.Face(hb.Blob.from_file_path(path)); font = hb.Font(face)
    buf = hb.Buffer(); buf.add_str(text); buf.guess_segment_properties()
    hb.shape(font, buf, {'kern': True, 'liga': liga})
    names = [font.glyph_to_string(i.codepoint) for i in buf.glyph_infos]
    return [(n.split('#')[0], p.x_advance, p.x_offset, p.y_offset) for n, p in zip(names, buf.glyph_positions)]
deva_tests = ['बोगी एवं अंडर फ्रेम', 'निरीक्षण, स्थिति, सुरक्षित', 'क्ष त्र ज्ञ श्र', 'कि की कु कू कृ', 'केबल की जाँच',
              'बोगी तथा अंडर फ्रेम - अंडर गियर निरीक्षण', 'निम्नलिखित की अच्छी स्थिति / कार्यशीलता और अक्षुण्णता सुनिश्चित करें',
              'र्क र्की द्ध द्व ह्म ट्र प्र क्त्र', 'हिन्दी।॥', 'मैकेनिकल साइड', 'विस्तृत जाँच']
latin_tests = ['Check TM cable', 'Bogie and under frame - Under Gear Inspection', 'mm µm °C Ω 0.105-0.140', 'fi ff WAG9H']
bad = 0
for w in ('Regular', 'Bold'):
    m = f'{S}/fonts/BLDCMSNotoBilingual-{w}.ttf'
    for t in deva_tests:
        a, b = shape(m, t), shape(f'{S}/dl/deva/NotoSansDevanagari-{w}.ttf', t)
        # The space glyph comes from Noto Sans in the merge (Latin wins shared code points); compare everything else.
        strip = lambda g: [x for x in g if x[0].split('.')[0] not in ('space', 'uni00A0', 'comma', 'slash', 'hyphen', 'period')]
        ok = strip(a) == strip(b) and not any(x[0] in ('.notdef', 'uni25CC', 'dottedcircle') for x in a)
        bad += not ok
        if not ok: print('MISMATCH', w, t, strip(a)[:6], strip(b)[:6])
    for t in latin_tests:
        a, b = shape(m, t), shape(f'{S}/dl/latin/NotoSans-{w}.ttf', t, liga=False)  # merged font has no liga by design
        bad += any(x[0] in ('f_i', 'fi', 'f_f', 'ff', 'f_l', 'fl') for x in a)
        ok = a == b; bad += not ok
        if not ok: print('MISMATCH latin', w, t, a[:6], b[:6])
    cm = TTFont(m).getBestCmap()
    need = 'ABCabc0123456789µμ°ΩΩ≥≤±×–—₹।॥‌‍' + ''.join(chr(c) for c in range(0x900, 0x980) if c in TTFont(f'{S}/dl/deva/NotoSansDevanagari-{w}.ttf').getBestCmap())
    missing = [hex(ord(c)) for c in need if ord(c) not in cm]
    print(w, 'glyphs', len(TTFont(m).getGlyphOrder()), 'cmap', len(cm), 'missing', missing)
    bad += bool(missing)
print('RESULT', 'OK' if not bad else f'{bad} problems')
