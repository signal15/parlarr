# Test fonts

Subsets of the Noto fonts that the Docker image installs from Debian 13 (trixie) packages
`fonts-noto-core` 20201225-2 and `fonts-noto-cjk` 1:20240730+repack1-1. They are licensed under
the SIL Open Font License 1.1 (`OFL.txt`). The column renderer tests measure and embed only these
files, so golden snapshots do not depend on the fonts installed on the machine.

Each file keeps its original family name and every name record (copyright, licence), drops
hinting, and covers only the characters the tests use. Regenerate with fontTools' `pyftsubset`
(the source files are in `/usr/share/fonts/` of a trixie container with both packages installed):

```sh
LATIN="U+0020-007E,U+00A0-017F,U+02BB-02BF,U+1E0C-1E0D,U+1E24-1E25,U+1E62-1E63,U+1E6C-1E6D,U+1E92-1E93,U+2013-2014,U+2018-201D,U+2026,U+2060"
for f in Regular Bold Italic; do
  uv run pyftsubset truetype/noto/NotoSans-$f.ttf --unicodes="$LATIN" --no-hinting --name-IDs='*' --output-file=NotoSans-$f.ttf
done
uv run pyftsubset truetype/noto/NotoSansHebrew-Bold.ttf --unicodes="U+0020-007E,U+0591-05F4" \
  --no-hinting --name-IDs='*' --output-file=NotoSansHebrew-Bold.ttf
ARABIC_FORMS="U+FBE8-FBEB,U+FBEE-FBEF,U+FBF9-FBFB,U+FE71,U+FE77,U+FE79,U+FE7B,U+FE7D,U+FE7F-FEFC"
uv run pyftsubset truetype/noto/NotoNaskhArabic-Bold.ttf \
  --unicodes="U+0020-007E,U+060C,U+061B,U+061F,U+0621-0652,U+0660-0669,$ARABIC_FORMS" \
  --no-hinting --name-IDs='*' --output-file=NotoNaskhArabic-Bold.ttf
JA="U+3001,U+3002,U+3044,U+304B,U+304C,U+304F,U+3053,U+3055,U+3059,U+305B,U+3060,U+3061,U+3063,U+3066,U+3067,U+3068,U+3069,U+306B,U+306F,U+307E,U+3087,U+3092,U+3093,U+4E00,U+4E2D,U+4ECA,U+5F85,U+65E5,U+660E,U+6620,U+753B,U+7DD2,U+898B,U+964D,U+96E8,U+99C5,U+FF1F"
uv run pyftsubset opentype/noto/NotoSansCJK-Bold.ttc --font-number=0 \
  --unicodes="U+0020,U+005C,U+3000,U+3042,U+3046,U+3048,U+304A,$JA" \
  --no-hinting --name-IDs='*' --output-file=NotoSansCJKjp-Bold.otf
```

`ARABIC_FORMS` are the presentation forms of those Arabic letters: ffmpeg's `subtitles` filter
runs libass with simple shaping, which draws Arabic through the presentation-form code points (see
`renderer/fonts.py`). `JA` is every character of the invented Japanese cues in
`tests/fixtures/cues/ja.json` plus 中; U+005C gives the CJK font a backslash without U+2060, as
the Debian font has, for the override-injection test. After changing a font, run `make golden` and review the
column golden diff.
