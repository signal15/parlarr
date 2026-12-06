"""``parlarr probe`` and ``parlarr generate`` (02-contracts.md section 16).

The CLI is operator-trusted: any readable path is accepted, but the output rules still apply.
CLI jobs use the server's database and config dir, so a running server lists them in History.
Progress and messages go to stderr; ``--json`` writes one JSON document to stdout.
"""

import argparse
import asyncio
import contextlib
import json
import sys
import tempfile
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from parlarr.core import events
from parlarr.core.config import load_bootstrap
from parlarr.core.errors import ParlarrError
from parlarr.core.languages import Language, get_language
from parlarr.db import migrate
from parlarr.db.models.jobs import Job
from parlarr.db.session import dispose_engine, init_engine, session_scope
from parlarr.jobs import queue
from parlarr.jobs.payloads import GeneratePayload, JobStatus, JobType
from parlarr.pipeline import jobs
from parlarr.pipeline.context import PipelineSnapshot, live_snapshot
from parlarr.pipeline.language import audio_languages
from parlarr.pipeline.models import SourcePlan
from parlarr.pipeline.select import (
    build_plan,
    cached_probe,
    effective_priority,
    evaluate,
    sidecar_cues,
    transcription_configured,
)
from parlarr.pipeline.stages.transliterate import line_b
from parlarr.settings import service as settings_service
from parlarr.settings.registry import load_sections
from parlarr.settings.sections.sources import SourceKind
from parlarr.sources.models import ProbeResult, SourceError, TrackVerdict
from parlarr.sources.read import read_cues
from parlarr.translate.cost import CostEstimate, estimate_cue_count, estimate_translation

EXIT_FAILED, EXIT_USAGE, EXIT_PAUSED, EXIT_INTERRUPTED = 1, 2, 3, 130
CONFIRM_ABOVE_USD = 1.0
DEFAULT_AVG_CHARS = 40.0  # characters per cue when no track has been read yet
_TEXT = {SourceKind.EMBEDDED, SourceKind.SIDECAR}


async def _with_app[T](action: Callable[[], Coroutine[Any, Any, T]]) -> T:
    """Database (upgraded to head) and settings, as the server has them."""
    config = load_bootstrap()
    config.create_dirs()
    engine = init_engine(config.database_url)
    try:
        await migrate.upgrade_to_head(engine)
        await settings_service.init(load_sections())
        return await action()
    finally:
        await dispose_engine(engine)


def _say(message: str) -> None:
    print(message, file=sys.stderr)


@dataclass
class Preview:
    probe: ProbeResult
    language: Language | None
    verdicts: list[TrackVerdict]
    plan: SourcePlan | None
    error: str | None
    estimate: CostEstimate | None


def _only_learning_audio(probe: ProbeResult, snapshot: PipelineSnapshot) -> str | None:
    learning = {item.code for item in snapshot.languages.learning_languages}
    found = [code for code in audio_languages(probe) if code in learning]
    return found[0] if len(found) == 1 else None


async def _preview(video: Path, language: str | None, source: SourceKind | None = None) -> Preview:
    """Probe (cached), gate (sidecars read, embedded tracks provisional), plan and cost
    estimate; no LLM request."""
    snapshot = live_snapshot()
    probe = await cached_probe(video)
    lang = get_language(language or _only_learning_audio(probe, snapshot) or "")
    if lang is None:
        return Preview(probe, None, [], None, None, None)
    async with session_scope() as session:
        priority = await effective_priority(probe.video_path, session, snapshot.sources.priority)
    plan, error = None, None
    sidecars = await sidecar_cues(probe)
    try:
        plan = await build_plan(
            probe,
            lang,
            priority,
            snapshot,
            transcription_ok=transcription_configured(snapshot.transcription),
            bazarr=None,
            force_kind=source,
            force_track=None,
            track_cues=sidecars,
            work_dir=None,
        )
    except ParlarrError as exc:
        error = exc.message
    verdicts = (
        plan.verdicts if plan else evaluate(probe, lang.code, snapshot, *sidecars, ocr_ok=False)
    )
    known, avg = None, DEFAULT_AVG_CHARS
    if plan is not None and plan.primary.ref is not None and plan.primary.kind in _TEXT:
        # Read the chosen text track into a throwaway folder: the real cue count and length.
        with tempfile.TemporaryDirectory() as tmp, contextlib.suppress(SourceError):
            cues = await read_cues(plan.primary.ref, probe, Path(tmp))
            known = len(cues)
            avg = sum(len(c.text) for c in cues) / known if known else avg
    estimate = estimate_translation(
        cue_count=estimate_cue_count(probe.duration_ms, known),
        avg_chars=avg,
        settings=snapshot.translation,
        translit=line_b(lang, snapshot) is not None,
        hybrid=False,
        source_language=lang.code,
    )
    return Preview(probe, lang, verdicts, plan, error, estimate)


def _estimate_line(estimate: CostEstimate) -> str:
    size = f"about {estimate.cue_count} cues in {estimate.batches} batch(es) with {estimate.model}"
    if estimate.cost_usd is None:
        return f"Estimate: unknown cost (no price for {estimate.model}); {size}"
    return (
        f"Estimate: ${estimate.cost_usd:.4f} (${estimate.low_usd or 0:.4f} to "
        f"${estimate.high_usd or 0:.4f}) for {size}"
    )


def _print_preview(preview: Preview) -> None:
    probe = preview.probe
    print(
        f"File: {Path(probe.video_path).name} ({len(probe.tracks)} streams, "
        f"{len(probe.sidecars)} sidecars)"
    )
    if preview.language is None:
        audio = ", ".join(audio_languages(probe)) or "no tagged language"
        print(f"Language: not chosen (audio: {audio}); use --language")
        return
    print(f"Language: {preview.language.name} ({preview.language.code})")
    for verdict in preview.verdicts:
        state = "accepted" if verdict.accepted else f"usable as {verdict.usable_as}"
        reasons = "; ".join(r.message for r in verdict.reasons)
        print(f"  {verdict.label}: {state}" + (f" ({reasons})" if reasons else ""))
    if preview.plan is None:
        print(f"Source: none ({preview.error})")
    else:
        print(f"Source: {preview.plan.primary.kind} · {preview.plan.primary.label}")
        for fallback in preview.plan.fallbacks:
            print(f"  fallback: {fallback.kind} · {fallback.label}")
        for skipped in preview.plan.skipped:
            print(f"  skipped: {skipped.kind}: {skipped.reason}")
    if preview.estimate is not None:
        print(_estimate_line(preview.estimate))


def _preview_json(preview: Preview) -> dict[str, Any]:
    def dump(value: Any) -> Any:
        return None if value is None else value.model_dump(mode="json")

    return {
        "probe": dump(preview.probe),
        "language": preview.language.code if preview.language else None,
        "verdicts": [v.model_dump(mode="json") for v in preview.verdicts],
        "plan": dump(preview.plan),
        "error": preview.error,
        "estimate": dump(preview.estimate),
    }


def _video(value: str) -> Path | None:
    video = Path(value).expanduser().resolve()
    if not video.is_file():
        _say(f"parlarr: {value} is not a file")
        return None
    return video


def _run(action: Callable[[], Coroutine[Any, Any, int]]) -> int:
    try:
        return asyncio.run(_with_app(action))
    except KeyboardInterrupt:
        _say("interrupted")
        return EXIT_INTERRUPTED
    except (ParlarrError, SourceError) as exc:
        _say(f"parlarr: {exc}")
        return EXIT_FAILED


def cmd_probe(args: argparse.Namespace) -> int:
    video = _video(args.video)
    if video is None:
        return EXIT_USAGE

    async def action() -> int:
        preview = await _preview(video, args.language)
        if args.json:
            print(json.dumps(_preview_json(preview), indent=2))
        else:
            _print_preview(preview)
        return 0

    return _run(action)


def _progress(event: events.JobProgress) -> None:
    done = f" {event.done}/{event.total}" if event.done is not None and event.total else ""
    line = f"\r[{event.stage or ''}] {event.overall:4.0%}{done} {event.message}"[:120]
    sys.stderr.write(line.ljust(80))
    sys.stderr.flush()


def _confirm(estimate: CostEstimate) -> bool:
    _say(_estimate_line(estimate))
    sys.stderr.write(f"The estimate is above ${CONFIRM_ABOVE_USD:.2f}. Continue? [y/N] ")
    sys.stderr.flush()
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def cmd_generate(args: argparse.Namespace) -> int:
    video = _video(args.video)
    if video is None:
        return EXIT_USAGE
    if args.language and get_language(args.language) is None:
        _say(f"parlarr: unknown language {args.language!r}")
        return EXIT_USAGE

    async def action() -> int:
        jobs.register()
        source = SourceKind(args.source) if args.source else None
        preview = await _preview(video, args.language, source)
        if preview.language is None:
            audio = ", ".join(audio_languages(preview.probe)) or "no tagged language"
            _say(
                f"parlarr: use --language; the file has audio in {audio}, which is not exactly "
                "one learning language"
            )
            return EXIT_USAGE
        if args.dry_run:
            if args.json:
                print(json.dumps(_preview_json(preview), indent=2))
            else:
                _print_preview(preview)
            return 0 if preview.plan is not None else EXIT_FAILED
        estimate = preview.estimate
        if (
            not args.yes
            and estimate is not None
            and (estimate.cost_usd or 0) > CONFIRM_ABOVE_USD
            and not _confirm(estimate)
        ):
            _say("cancelled; nothing was done")
            return EXIT_FAILED
        payload = GeneratePayload(
            video_path=str(video),
            language=preview.language.code,
            layout=args.layout,
            source=source,
            regenerate=args.regenerate,
        )
        summary = await queue.run_inline(
            JobType.GENERATE,
            payload,
            title=f"{video.stem} ({preview.language.code})",
            on_progress=_progress,
        )
        sys.stderr.write("\n")
        async with session_scope() as session:
            job = await session.get(Job, summary.id)
        result = job.result if job else None
        for warning in (job.warnings if job else []) or []:
            _say(f"warning: {warning.get('message')}")
        if args.json:
            print(json.dumps({"job": summary.model_dump(mode="json"), "result": result}, indent=2))
        match summary.status:
            case JobStatus.COMPLETED:
                if not args.json:
                    for path in (result or {}).get("outputs", []):
                        print(f"wrote {path}")
                return 0
            case JobStatus.PAUSED:
                _say(f"paused ({summary.pause_reason}); resume the job from Activity")
                return EXIT_PAUSED
            case JobStatus.CANCELLED:
                _say("cancelled")
                return EXIT_INTERRUPTED
        _say(f"failed ({summary.error_code}): {summary.error_message}")
        return EXIT_FAILED

    return _run(action)


def add_parser(commands: Any) -> None:
    probe = commands.add_parser(
        "probe", help="show a video's tracks, the quality-gate verdicts and the source plan"
    )
    probe.add_argument("video", help="path of the video file")
    probe.add_argument("--language", help="language to evaluate (code or name)")
    probe.add_argument("--json", action="store_true", help="print one JSON document")
    probe.set_defaults(handler=cmd_probe)

    generate = commands.add_parser(
        "generate", help="generate learning subtitles for a video in the foreground"
    )
    generate.add_argument("video", help="path of the video file")
    generate.add_argument(
        "--language",
        help="language to learn (default: the file's audio language, if it is exactly one "
        "learning language)",
    )
    generate.add_argument(
        "--layout", choices=["inline", "column", "both"], help="layout (default: settings)"
    )
    generate.add_argument(
        "--source", choices=[kind.value for kind in SourceKind], help="use only this source kind"
    )
    generate.add_argument(
        "--regenerate", action="store_true", help="replace outputs Parlarr wrote earlier"
    )
    generate.add_argument(
        "--dry-run",
        action="store_true",
        help="print the source plan and the cost estimate; change nothing",
    )
    generate.add_argument(
        "--yes", action="store_true", help="do not ask when the estimate is above $1"
    )
    generate.add_argument("--json", action="store_true", help="print one JSON document")
    generate.set_defaults(handler=cmd_generate)
