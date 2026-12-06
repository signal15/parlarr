"""Style preview frames for Settings → Output & Style (spec section 6, 02-contracts.md section 7).

``render_preview`` burns an ``.ass`` script into one frame with ffmpeg's ``ass`` filter (libass)
and complex (HarfBuzz) shaping, as players render the real output: a frame of the chosen video,
or a neutral grey 1920x1080 background. ``cached_preview`` keeps the PNGs in
``/config/cache/preview`` and prunes that folder to ``PREVIEW_CACHE_BYTES``.
``SAMPLE_CUES`` holds invented sample cues per script (brief D18: no film-derived text).
"""

import hashlib
import json
import logging
import os
import secrets
import tempfile
from pathlib import Path

from parlarr.core import ffmpeg
from parlarr.core.models import Cue, LitPair

log = logging.getLogger(__name__)

NEUTRAL_BACKGROUND = "0x404040"
PREVIEW_CACHE_BYTES = 200 * 1024 * 1024


async def render_preview(
    ass_text: str,
    *,
    out_png: Path,
    video_path: Path | None = None,
    position_ms: int = 0,
    timeout: float = 30,
    fonts_dir: Path | None = None,
) -> Path:
    """Render ``ass_text`` onto one frame and write it to ``out_png``.

    The frame is the video's frame at ``position_ms`` scaled to 1920 px wide (input seeking
    restarts the timeline at 0, so cues timed from 0 are visible), or a neutral #404040
    1920x1080 background without a video. ``fonts_dir`` is handed to libass in addition to the
    system fonts. Raises ``ffmpeg.FfmpegError`` when ffmpeg fails or produces no frame.
    """
    with tempfile.TemporaryDirectory(prefix="parlarr-preview-") as tmp:
        args = _ffmpeg_args(Path(tmp), ass_text, out_png, video_path, position_ms, fonts_dir)
        await ffmpeg.run(args, timeout=timeout, cwd=tmp)
    if not _written(out_png):
        raise ffmpeg.FfmpegError("ffmpeg produced no frame (is the position past the end?)")
    return out_png


def _ffmpeg_args(
    work: Path,
    ass_text: str,
    out_png: Path,
    video_path: Path | None,
    position_ms: int,
    fonts_dir: Path | None,
) -> list[str]:
    """Write the script into ``work`` (ffmpeg's working directory) and build the command line.
    Relative names in ``work`` keep user paths out of the filter arguments: no escaping.

    The ``ass`` filter with ``shaping=complex``, not the ``subtitles`` filter: ``subtitles`` runs
    libass with simple shaping, which misplaces Indic vowel signs (मिलते drawn as मलिते) and
    other reordering marks that players shape correctly."""
    (work / "preview.ass").write_text(ass_text, encoding="utf-8")
    subtitles = "ass=preview.ass:shaping=complex"
    if fonts_dir is not None and fonts_dir.is_dir():
        (work / "fonts").symlink_to(fonts_dir.absolute(), target_is_directory=True)
        subtitles += ":fontsdir=fonts"
    if video_path is None:
        inputs = ["-f", "lavfi", "-i", f"color=c={NEUTRAL_BACKGROUND}:s=1920x1080:d=1"]
        filters = subtitles
    else:
        inputs = ["-ss", f"{position_ms / 1000:.3f}", "-i", str(video_path.absolute())]
        filters = f"scale=1920:-2,{subtitles}"
    out_png.unlink(missing_ok=True)
    return [
        ffmpeg.FFMPEG,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        *inputs,
        "-map",
        "0:v:0",
        "-frames:v",
        "1",
        "-vf",
        filters,
        "-f",
        "image2",
        "-c:v",
        "png",
        "-y",
        str(out_png.absolute()),
    ]


def _written(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def _read_cached(path: Path) -> bytes | None:
    """The cached PNG, marked as most recently used; creates the cache folder on a miss."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        return None
    os.utime(path)
    return data


def cache_key(
    ass_text: str, video_path: Path | None, position_ms: int, fonts_dir: Path | None = None
) -> str:
    """Same script, same video file (path, size, mtime), position and fonts folder → same frame.

    The script names font families whether or not they are installed, so the fonts folder's
    mtime (which changes when a font is copied in) is part of the key: a new font shows up in
    the next preview without a restart.
    """
    video: list[object] = []
    if video_path is not None:
        stat = video_path.stat()
        video = [str(video_path), stat.st_size, stat.st_mtime_ns, position_ms]
    fonts = fonts_dir.stat().st_mtime_ns if fonts_dir is not None and fonts_dir.is_dir() else 0
    raw = json.dumps([ass_text, video, fonts], ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def prune_cache(cache_dir: Path, limit: int = PREVIEW_CACHE_BYTES) -> None:
    """Delete the least recently used PNGs until the folder holds at most ``limit`` bytes."""
    files = []
    for path in cache_dir.glob("*.png"):
        try:
            stat = path.stat()
        except OSError:
            continue
        files.append((stat.st_mtime_ns, stat.st_size, path))
    total = 0
    for _, size, path in sorted(files, reverse=True):
        total += size
        if total > limit:
            path.unlink(missing_ok=True)


async def cached_preview(
    ass_text: str,
    *,
    cache_dir: Path,
    video_path: Path | None = None,
    position_ms: int = 0,
    timeout: float = 30,
    fonts_dir: Path | None = None,
) -> bytes:
    """The PNG bytes of ``render_preview``, from ``cache_dir`` when the same frame exists."""
    key = cache_key(ass_text, video_path, position_ms, fonts_dir)
    out = cache_dir / f"{key}.png"
    cached = _read_cached(out)
    if cached is not None:
        return cached
    partial = cache_dir / f".{key}.{secrets.token_hex(4)}.partial"
    try:
        await render_preview(
            ass_text,
            out_png=partial,
            video_path=video_path,
            position_ms=position_ms,
            timeout=timeout,
            fonts_dir=fonts_dir,
        )
        data = partial.read_bytes()
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
    prune_cache(cache_dir)
    return data


def _cue(tokens: list[str], translit: list[str] | None, glosses: list[str], natural: str) -> Cue:
    """A sample cue whose n-th gloss translates the n-th token."""
    return Cue(
        index=0,
        start_ms=0,
        end_ms=10_000,
        source=" ".join(tokens),
        tokens=tokens,
        translit=translit,
        lit=[LitPair(gloss=gloss, token=i) for i, gloss in enumerate(glosses)],
        natural=natural,
    )


# Invented sample dialogue per Script value (the language's script): every script of
# core.languages has one, so a preview is always drawn in the language's own script (complex
# shaping, right-to-left order); "Latin" also serves scripts without a language (Other).
# Every sample says roughly "see you tomorrow at the station".
SAMPLE_CUES: dict[str, list[Cue]] = {
    "Latin": [
        _cue(
            ["On", "se", "retrouve", "demain", "devant", "la", "gare ?"],
            None,
            ["we", "each-other", "meet", "tomorrow", "outside", "the", "station"],
            "Shall we meet outside the station tomorrow?",
        )
    ],
    "Cyrillic": [
        _cue(
            ["Мы", "встретимся", "завтра", "у", "вокзала."],  # noqa: RUF001 - intended Cyrillic letters
            ["My", "vstretimsya", "zavtra", "u", "vokzala."],
            ["we", "will-meet", "tomorrow", "at", "station"],
            "We'll meet at the station tomorrow.",
        )
    ],
    "Greek": [
        _cue(
            ["Τα", "λέμε", "αύριο", "στον", "σταθμό."],  # noqa: RUF001 - intended Greek letters
            ["Ta", "léme", "ávrio", "ston", "stathmó."],
            ["them", "we-say", "tomorrow", "at-the", "station"],
            "See you at the station tomorrow.",
        )
    ],
    "Arabic": [
        _cue(
            ["نلتقي", "غدا", "أمام", "المحطة."],
            ["naltaqī", "ghadan", "amāma", "al-maḥaṭṭa."],
            ["we-meet", "tomorrow", "in-front-of", "the-station"],
            "We meet in front of the station tomorrow.",
        )
    ],
    "Hebrew": [
        _cue(
            ["נתראה", "מחר", "ליד", "התחנה."],
            ["nitra'e", "machar", "leyad", "hatachana."],
            ["we'll-see-each-other", "tomorrow", "near", "the-station"],
            "See you near the station tomorrow.",
        )
    ],
    "Han": [
        _cue(
            ["我们", "明天", "在", "车站", "见。"],
            ["wǒmen", "míngtiān", "zài", "chēzhàn", "jiàn."],
            ["we", "tomorrow", "at", "station", "see"],
            "See you at the station tomorrow.",
        )
    ],
    "Hiragana": [
        _cue(
            ["明日", "駅", "の", "前", "で", "会おう。"],
            ["ashita", "eki", "no", "mae", "de", "aou."],
            ["tomorrow", "station", "'s", "front", "at", "let's-meet"],
            "Let's meet in front of the station tomorrow.",
        )
    ],
    "Hangul": [
        _cue(
            ["내일", "역", "앞에서", "만나요."],
            ["naeil", "yeok", "apeseo", "mannayo."],
            ["tomorrow", "station", "in-front-of", "let's-meet"],
            "Let's meet in front of the station tomorrow.",
        )
    ],
    "Thai": [
        _cue(
            ["พรุ่งนี้", "เจอ", "กัน", "ที่", "สถานี"],
            ["phrûng-níi", "jooe", "kan", "thîi", "sà-thǎa-nii"],
            ["tomorrow", "meet", "each-other", "at", "station"],
            "See you at the station tomorrow.",
        )
    ],
    "Devanagari": [
        _cue(
            ["कल", "स्टेशन", "पर", "मिलते", "हैं।"],
            ["kal", "steshan", "par", "milte", "hain."],
            ["tomorrow", "station", "at", "meet", "are"],
            "See you at the station tomorrow.",
        )
    ],
    "Bengali": [
        _cue(
            ["কাল", "স্টেশনে", "দেখা", "হবে।"],
            ["kāl", "sṭeśane", "dekhā", "habe."],
            ["tomorrow", "at-station", "meeting", "will-be"],
            "See you at the station tomorrow.",
        )
    ],
    "Gurmukhi": [
        _cue(
            ["ਕੱਲ੍ਹ", "ਸਟੇਸ਼ਨ", "ਤੇ", "ਮਿਲਾਂਗੇ।"],
            ["kallh", "saṭeśan", "te", "milāṅge."],
            ["tomorrow", "station", "at", "we-will-meet"],
            "See you at the station tomorrow.",
        )
    ],
    "Gujarati": [
        _cue(
            ["કાલે", "સ્ટેશન", "પર", "મળીશું."],
            ["kāle", "sṭeśan", "par", "maḷīśuṁ."],
            ["tomorrow", "station", "at", "we-will-meet"],
            "See you at the station tomorrow.",
        )
    ],
    "Oriya": [
        _cue(
            ["କାଲି", "ଷ୍ଟେସନରେ", "ଦେଖା", "ହେବା।"],
            ["kāli", "ṣṭesanare", "dekhā", "hebā."],
            ["tomorrow", "at-station", "meeting", "will-be"],
            "See you at the station tomorrow.",
        )
    ],
    "Tamil": [
        _cue(
            ["நாளை", "நிலையத்தில்", "சந்திப்போம்."],
            ["nāḷai", "nilaiyattil", "cantippōm."],
            ["tomorrow", "at-station", "we-will-meet"],
            "See you at the station tomorrow.",
        )
    ],
    "Telugu": [
        _cue(
            ["రేపు", "స్టేషన్", "దగ్గర", "కలుద్దాం."],
            ["rēpu", "sṭēṣan", "daggara", "kaluddāṁ."],
            ["tomorrow", "station", "near", "let's-meet"],
            "See you near the station tomorrow.",
        )
    ],
    "Kannada": [
        _cue(
            ["ನಾಳೆ", "ನಿಲ್ದಾಣದಲ್ಲಿ", "ಸಿಗೋಣ."],
            ["nāḷe", "nildāṇadalli", "sigōṇa."],
            ["tomorrow", "at-station", "let's-meet"],
            "See you at the station tomorrow.",
        )
    ],
    "Malayalam": [
        _cue(
            ["നാളെ", "സ്റ്റേഷനിൽ", "കാണാം."],
            ["nāḷe", "sṟṟēṣanil", "kāṇāṁ."],
            ["tomorrow", "at-station", "we-will-see"],
            "See you at the station tomorrow.",
        )
    ],
    "Sinhala": [
        _cue(
            ["හෙට", "දුම්රිය", "ස්ථානයේදී", "හමුවෙමු."],
            ["heṭa", "dumriya", "sthānayēdī", "hamuvemu."],
            ["tomorrow", "train", "at-station", "let's-meet"],
            "See you at the station tomorrow.",
        )
    ],
    "Lao": [
        _cue(
            ["ມື້ອື່ນ", "ພົບ", "ກັນ", "ທີ່", "ສະຖານີ"],
            ["mư̄ ư̄n", "phop", "kan", "thī", "sathānī"],
            ["tomorrow", "meet", "each-other", "at", "station"],
            "See you at the station tomorrow.",
        )
    ],
    "Khmer": [
        _cue(
            ["ស្អែក", "ជួប", "គ្នា", "នៅ", "ស្ថានីយ៍"],
            ["s'aek", "chuŏb", "khnea", "nŏu", "sthanii"],
            ["tomorrow", "meet", "each-other", "at", "station"],
            "See you at the station tomorrow.",
        )
    ],
    "Myanmar": [
        _cue(
            ["မနက်ဖြန်", "ဘူတာ", "မှာ", "တွေ့ကြမယ်။"],
            ["mane'hpyan", "buta", "hma", "twe.gya.me."],
            ["tomorrow", "station", "at", "we-will-meet"],
            "See you at the station tomorrow.",
        )
    ],
    "Georgian": [
        _cue(
            ["ხვალ", "სადგურთან", "შევხვდეთ."],
            ["khval", "sadgurtan", "shevkhvdet."],
            ["tomorrow", "at-station", "let's-meet"],
            "Let's meet at the station tomorrow.",
        )
    ],
    "Armenian": [
        _cue(
            ["Վաղը", "կհանդիպենք", "կայարանում։"],  # noqa: RUF001 - Armenian full stop
            ["Vaghy", "khandipenk'", "kayaranum."],
            ["tomorrow", "we-will-meet", "at-station"],
            "We'll meet at the station tomorrow.",
        )
    ],
    "Ethiopic": [
        _cue(
            ["ነገ", "ጣቢያው", "ላይ", "እንገናኝ።"],
            ["nägä", "t'abiyaw", "lay", "ənnəgänaññ."],
            ["tomorrow", "the-station", "at", "let's-meet"],
            "Let's meet at the station tomorrow.",
        )
    ],
}
