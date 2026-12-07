"""Shared answer logic of the LLM mocks (docs/design/04-testing.md section 8.5).

Answers come from the invented corpus, so translations are deterministic. Knobs are per mock
instance and keyed by cue ``i``; attempts are counted per cue.

The translation gate lets a test stop a job at a known translate batch: ``set_gate(n)`` (or
``POST /__mock/gate`` with ``{"answer": n}``) answers the next ``n`` translation requests and
holds the ones after them until the gate is raised again or opened with ``None``
(``{"answer": null}``, ``/__mock/reset``). ``GET /__mock/gate`` answers ``{"answer", "held"}``,
``held`` being the number of requests waiting. Off by default. With ``persist_gate(path)`` (the
demo wires it) the gate survives a restart of the process, so a job that resumes after a kill
or ``POST /system/restart`` meets the same gate.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from functools import cache
from pathlib import Path
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from parlarr.core.scripts import Script, dominant_script
from tests.corpus import LANGUAGES, corpus
from tests.mocks.base import MockServer

TRANSLATION = "parlarr_translation_batch"
FUSION = "parlarr_fusion_batch"
UNSPACED_SCRIPTS = frozenset({Script.HAN, Script.HIRAGANA, Script.KATAKANA, Script.THAI})


@cache
def _by_text() -> dict[str, dict[str, Any]]:
    return {line["text"]: line for language in LANGUAGES for line in corpus(language)["lines"]}


def request_cues(user: str) -> list[dict[str, Any]]:
    """Cues of a request: lines of the user message that parse as objects with ``i`` and
    ``text`` (context cues also carry ``natural`` and are skipped)."""
    cues = []
    for raw in user.splitlines():
        line = raw.strip().rstrip(",")
        if not line.startswith("{"):
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and "i" in item and "text" in item and "natural" not in item:
            cues.append(item)
    return cues


def fusion_cues(user: str) -> list[dict[str, Any]]:
    """Cues of a fusion request: lines of the user message that parse as objects with ``i``,
    ``subtitle`` and ``whisper`` (the fusion ``$cues_json`` format)."""
    cues = []
    for raw in user.splitlines():
        line = raw.strip().rstrip(",")
        if not line.startswith("{"):
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and {"i", "subtitle", "whisper"} <= item.keys():
            cues.append(item)
    return cues


def translate(text: str, *, translit: bool, vocalized: bool) -> dict[str, Any]:
    """The corpus answer for ``text``, or a deterministic fallback for unknown text."""
    line = _by_text().get(text)
    if line is not None:
        return {
            "tokens": list(line["tokens"]),
            "translit": line["translit"] if translit else None,
            "vocalized": line["vocalized"] if vocalized else None,
            "lit": [{"gloss": gloss, "token": token} for gloss, token in line["lit"]],
            "natural": line["natural"],
            "notes": list(line["notes"]),
        }
    tokens = (
        list(text.replace(" ", "")) if dominant_script(text) in UNSPACED_SCRIPTS else text.split()
    )
    return {
        "tokens": tokens,
        "translit": [t.lower() for t in tokens] if translit else None,
        "vocalized": list(tokens) if vocalized else None,
        "lit": [{"gloss": t.lower(), "token": n} for n, t in enumerate(tokens)],
        "natural": f"[{text}]",
        "notes": [],
    }


class LlmMockServer(MockServer):
    """MockServer with the responder knobs (section 8.5) and a log of requested models."""

    def __init__(self, app: Any, *, error_body: Any) -> None:
        super().__init__(app, error_body=error_body)
        self.gate_file: Path | None = None
        self.held = 0  # translation requests the gate is holding
        self.reset_knobs()

    def reset_knobs(self) -> None:
        self.bad_lit: set[int] = set()  # first answer has an out-of-range lit.token
        self.missing: set[int] = set()  # first answer omits the cue
        self.always_invalid: set[int] = set()  # every answer has an out-of-range lit.token
        self.swap_natural: set[int] = set()  # answer carries the next cue's natural line
        self.no_gloss: dict[int, int] = {}  # cue -> how many of its answers have "lit": []
        self.truncate_after: int | None = None  # answers stop after this many cues
        self.models: list[str] = []  # model id of every answered request
        self.truncated = False  # whether the last answer was cut off
        self.attempts: Counter[int] = Counter()
        self.cached_systems: set[str] = set()  # system prompts the Anthropic mock has cached
        self.prefer_whisper: set[int] = set()  # fusion answers the Whisper text for these cues
        self.gate: int | None = None  # translation requests answered before the gate holds

    def reset(self) -> None:
        super().reset()
        self.reset_knobs()
        self.set_gate(None)

    def persist_gate(self, path: Path) -> None:
        """Keep the gate in ``path`` and start with the one saved there, if any."""
        self.gate_file = path
        if path.is_file():
            self.gate = json.loads(path.read_text())["answer"]

    def set_gate(self, answer: int | None) -> None:
        self.gate = answer
        if self.gate_file is None:
            return
        if answer is None:
            self.gate_file.unlink(missing_ok=True)
        else:
            self.gate_file.write_text(json.dumps({"answer": answer}))

    async def pass_gate(self, request: Request) -> bool:
        """Wait while the gate is closed, then count the request against it. False when the
        client disconnected while held: that request is not answered and uses up nothing."""
        if self.gate == 0:
            self.held += 1
            try:
                while self.gate == 0:
                    if await request.is_disconnected():
                        return False
                    await asyncio.sleep(0.05)
            finally:
                self.held -= 1
        if self.gate is not None:
            self.set_gate(self.gate - 1)
        return True

    def _control(self, method: str, path: str, body: bytes) -> Response:
        if path == "/__mock/gate" and method in ("GET", "POST"):
            if method == "POST":
                answer = json.loads(body).get("answer")
                if answer is not None and (type(answer) is not int or answer < 0):
                    return JSONResponse({"error": "answer must be null or an integer >= 0"}, 400)
                self.set_gate(answer)
            return JSONResponse({"answer": self.gate, "held": self.held})
        return super()._control(method, path, body)

    def answer(self, schema_name: str, system: str, user: str) -> dict[str, Any]:
        if schema_name == FUSION:
            return self.fuse(user)
        if schema_name != TRANSLATION:
            raise ValueError(f"the LLM mock cannot answer {schema_name}")
        prompt = f"{system}\n{user}"
        want_translit = "Fill `translit`" in prompt
        want_vocalized = "Fill `vocalized`" in prompt
        cues = request_cues(user)
        answers = []
        for n, cue in enumerate(cues):
            i = cue["i"]
            self.attempts[i] += 1
            first = self.attempts[i] == 1
            if i in self.missing and first:
                continue
            item = {
                "i": i,
                **translate(cue["text"], translit=want_translit, vocalized=want_vocalized),
            }
            if (i in self.bad_lit and first) or i in self.always_invalid:
                item["lit"].append({"gloss": "extra", "token": len(item["tokens"]) + 1})
            if self.attempts[i] <= self.no_gloss.get(i, 0):
                item["lit"] = []
            if i in self.swap_natural:
                other = cues[(n + 1) % len(cues)]["text"]
                item["natural"] = translate(other, translit=False, vocalized=False)["natural"]
            answers.append(item)
        self.truncated = self.truncate_after is not None and len(answers) > self.truncate_after
        if self.truncated:
            answers = answers[: self.truncate_after]
        return {"cues": answers}

    def fuse(self, user: str) -> dict[str, Any]:
        """Fusion (section 8.5): the subtitle text, or the Whisper text for cues in
        ``prefer_whisper`` when it differs; ``missing`` and ``truncate_after`` apply too."""
        answers = []
        for cue in fusion_cues(user):
            i = cue["i"]
            self.attempts[i] += 1
            if i in self.missing and self.attempts[i] == 1:
                continue
            whisper = (
                i in self.prefer_whisper and cue["whisper"] and cue["whisper"] != cue["subtitle"]
            )
            text = cue["whisper"] if whisper else cue["subtitle"]
            notes = [f"{cue['whisper']} → {text} (subtitle)"] if text != cue["whisper"] else []
            answers.append({"i": i, "text": text, "notes": notes})
        self.truncated = self.truncate_after is not None and len(answers) > self.truncate_after
        if self.truncated:
            answers = answers[: self.truncate_after]
        return {"cues": answers}
