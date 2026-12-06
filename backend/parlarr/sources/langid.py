"""Lightweight language identification for subtitle cues: script first, then, for scripts that
many languages share (Latin, Cyrillic), a profile of frequent function words."""

import re
from collections import Counter
from collections.abc import Iterable, Sequence

from parlarr.core.languages import Language, all_languages, get_language
from parlarr.core.models import SourceCue
from parlarr.core.scripts import Script, dominant_script, script_of

# ponytail: profiles of frequent words (and letters only one profiled language uses) for the
# most common subtitle languages of each shared script; a language without a profile is judged
# by its script alone. Add profiles as users ask for them.
_PROFILES: dict[str, tuple[str, str]] = {
    "en": (
        "the and you is are was were what this that have has not it's i'm don't you're can't "
        "with for of to my your we he she they there do does did can will would just me be at "
        "on i it all how why where who please thanks thank hello good morning much so very "
        "wait know think want right well yeah okay here now",
        "",
    ),
    "fr": (
        "le la les et est je tu vous nous il elle ils pas que qui une un des du de ce ça c'est "
        "j'ai on mais avec pour dans sur oui non moi toi très bien où y merci suis sont mon ma "
        "mes ton ta tes son sa ses salut ouais veux sais fait faut va vais allez quoi tout rien "
        "jamais aussi alors encore comme quand chez devant après avant voilà ici là cette au aux "
        "en ne se te me lui leur "
        "dit était étais c'était m'a t'as t'es j'te j'sais n'est",
        "êëîïûùœ",
    ),
    "es": (
        "el la los las y es que no de en un una por para con qué está estoy yo tú usted pero "
        "muy sí como del al lo se me te mi mis eso esto hay has visto vamos este esta cuando "
        "también ahora aquí dónde cómo nada todo gracias hola señor llamo encanta",
        "ñ¿¡",
    ),
    "de": (
        "der die das und ist nicht ich du sie wir ein eine zu mit auf es den dem was ja nein "
        "auch aber so wie hast habe bin sind mich mir dich dir wenn haben war wird noch nur "
        "schon hier heute an",
        "ßäöü",
    ),
    "it": (
        "il lo la e è che non di un una per con sono sei io tu mi ti ma cosa come questo "
        "quello gli le del della perché sì ciao lui lei qui qua dove ho hai ha siamo bene "
        "grazie anche molto",
        "ìò",
    ),
    "pt": (
        "o a os as e é que não de um uma para com eu você ele ela mas sim isso isto está muito "
        "do da no na por se meu",
        "ãõ",
    ),
    "nl": (
        "het een niet ik jij wij ze dat van op met maar wat nee zijn hij er hoe waar niets "
        "heb hebt weet goed",
        "",
    ),
    "ru": (
        "и в не на я что он с ты это как а мы вы но да нет так его она же по мне был было меня "
        "где мой моя всё очень спасибо тебя хорошо",
        "ыэёъ",
    ),
    "uk": (
        "і в не на я що він з ти це як а ми ви але так ні та його вона мені був є до дуже "
        "дякую де мій",
        "іїєґ",
    ),
}
_WORDS: dict[str, list[str]] = {}
for _code, (_words, _) in _PROFILES.items():
    for _word in _words.split():
        _WORDS.setdefault(_word, []).append(_code)
_LETTERS = {letter: code for code, (_, letters) in _PROFILES.items() for letter in letters}
SHARED_SCRIPTS = frozenset({Script.LATIN, Script.CYRILLIC})
PROFILED = frozenset(_PROFILES)
_KANA = frozenset({Script.HIRAGANA, Script.KATAKANA})
_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")


def text_script(text: str) -> Script | None:
    """The script of a text; any kana makes it Japanese (filed under Hiragana)."""
    if any(script_of(c) in _KANA for c in text if not c.isspace()):
        return Script.HIRAGANA
    return dominant_script(text)


def word_scores(text: str) -> Counter[str]:
    """Profiled languages by the number of their frequent words in ``text``."""
    scores: Counter[str] = Counter()
    for word in _WORD.findall(text.casefold().replace("’", "'")):
        parts = {word, *word.split("'")}  # "qu'il" counts as "qu'il", "qu" and "il"
        for part in parts:
            scores.update(_WORDS.get(part, ()))
    return scores


def _scores(text: str) -> Counter[str]:
    scores = word_scores(text)
    scores.update(code for char in text.casefold() if (code := _LETTERS.get(char)))
    return scores


def _script_language(script: Script) -> str | None:
    if script is Script.HAN:
        return "zh"  # Cantonese sorts first but Mandarin subtitles are far more common
    return next((lang.code for lang in all_languages() if lang.script is script), None)


def detect(text: str) -> str | None:
    """Best-guess language code of a cue, or None when the text carries no evidence."""
    script = text_script(text)
    if script is None:
        return None
    if script not in SHARED_SCRIPTS:
        return _script_language(script)
    ranked = _scores(text).most_common(2)
    if not ranked or (len(ranked) == 2 and ranked[0][1] == ranked[1][1]):
        return None
    return ranked[0][0]


def _line_matches(line: str, language: Language) -> bool | None:
    script = text_script(line)
    if script is None:
        return None
    if script is not language.script:
        return False
    scores = _scores(line)
    if language.code not in _PROFILES or not scores:
        return True  # no evidence against it: the script agrees
    return scores[language.code] == max(scores.values())


def matches(text: str, language: Language) -> bool | None:
    """Whether every line of ``text`` looks like ``language`` (so an unsplit bilingual cue does
    not); None for text without letters."""
    results = [r for line in text.split("\n") if (r := _line_matches(line, language)) is not None]
    return all(results) if results else None


def require_language(code: str) -> Language:
    language = get_language(code)
    if language is None:
        raise ValueError(f"unknown language {code!r}")
    return language


def language_share(cues: Sequence[SourceCue], language: str) -> float:
    """Share of cues whose dominant script, and for Latin/Cyrillic the stopword profile,
    matches language. Cues without letters do not count; no countable cue gives 0.0."""
    target = require_language(language)
    results = [m for cue in cues if (m := matches(cue.text, target)) is not None]
    return sum(results) / len(results) if results else 0.0


def most_common_language(texts: Iterable[str]) -> str | None:
    """The language most texts were detected as, or None."""
    counts = Counter(code for text in texts if (code := detect(text)) is not None)
    return counts.most_common(1)[0][0] if counts else None
