# Bundled PDF fonts

Used by `app/services/pdf_fonts.py` for any PDF paragraph that Helvetica cannot show (Hindi /
Devanagari, Ω, ≥, ≤ …). Embedded (subset) into the generated PDF, so viewers need no installed font.

| File | SHA-256 |
|---|---|
| `BLDCMSNotoBilingual-Regular.ttf` | `e93e9f324a50c73756a27e426ba3a12e32268208767df888487a0848e56f241e` |
| `BLDCMSNotoBilingual-Bold.ttf` | `010779c5afc12c8eefbda0d59c5399dca5209f7163be5400d860cb5409aa6281` |

Each weight is ONE font merged from three upstream Noto releases (reportlab shapes a run of text
with a single font, so Latin, Devanagari and symbols must live in the same font):

| Source | Release | Archive SHA-256 | Taken |
|---|---|---|---|
| Noto Sans (`notofonts/latin-greek-cyrillic`) | NotoSans-v2.015 | `0c34df07…89b958f5` | Latin, Latin-1, Latin Ext-A, Greek, punctuation, currency, letterlike, number forms (unhinted Regular/Bold); always-on features only — no `liga`/`dlig`, so "fi" etc. stay copyable text |
| Noto Sans Devanagari (`notofonts/devanagari`) | NotoSansDevanagari-v2.007 | `820c7da4…5ef469b1` | whole font, incl. GSUB/GPOS (unhinted Regular/Bold) |
| Noto Sans Math (`notofonts/math`) | NotoSansMath-v3.000 | `ac351837…5d748356` | arrows + math operators only (≥ ≤ ± …), MATH table dropped |

Rebuild (build machine only; needs `fonttools`, never installed in the application venv):
`scripts/fonts/build_bilingual_font.py`, then `scripts/fonts/verify_font.py` (needs `uharfbuzz`), which
checks that HarfBuzz shapes Devanagari test strings in the merged font with exactly the glyphs and
positions of upstream Noto Sans Devanagari, and Latin exactly as upstream Noto Sans.

## Licence

SIL Open Font License 1.1 — `OFL-NotoSans.txt`, `OFL-NotoSansDevanagari.txt`, `OFL-NotoSansMath.txt`.
The Noto fonts declare no Reserved Font Name; this merged, modified version is renamed
("BLDCMS Noto Bilingual") and redistributed under the same licence, as OFL §3 and §4 permit.
