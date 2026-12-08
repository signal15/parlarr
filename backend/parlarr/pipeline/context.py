"""The stage context, the settings snapshot and the per-job work directory (02-contracts.md
sections 6.2 and 6.3, 01-architecture.md sections 4.6 and 4.11)."""

import json
import os
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import BaseModel, TypeAdapter, ValidationError

from parlarr.core.config import load_bootstrap
from parlarr.core.errors import ParlarrError
from parlarr.core.languages import Language, get_language
from parlarr.core.models import CamelModel, Cue, SourceCue, Transcript
from parlarr.jobs.context import JobContext, write_json_atomic
from parlarr.jobs.costs import UsageEntry
from parlarr.jobs.payloads import GeneratePayload, Resource
from parlarr.pipeline import segment
from parlarr.pipeline.models import PreparedCue, SourcePlan
from parlarr.pipeline.stages import STAGE_WEIGHTS, StageId
from parlarr.pipeline.verify import VerifyReport
from parlarr.settings import secrets
from parlarr.settings.sections.languages import LanguagesSettings
from parlarr.settings.sections.media_management import MediaManagementSettings
from parlarr.settings.sections.output_style import OutputStyleSettings
from parlarr.settings.sections.processing import ProcessingSettings
from parlarr.settings.sections.sources import SourcesSettings
from parlarr.settings.sections.transcription import TranscriptionSettings
from parlarr.settings.sections.translation import ModelRef, TranslationSettings
from parlarr.settings.sections.transliteration import TransliterationSettings
from parlarr.settings.service import get_service
from parlarr.sources.models import ProbeResult
from parlarr.transcribe import Transcriber, build_transcriber
from parlarr.translate.base import TokenUsage
from parlarr.translate.batch import LlmTranslator
from parlarr.translate.cost import cost_microusd, find_price, refresh_local_server


class PipelineSnapshot(CamelModel):  # stored (secrets stripped) in jobs.snapshot
    languages: LanguagesSettings
    media_management: MediaManagementSettings
    sources: SourcesSettings
    processing: ProcessingSettings
    transcription: TranscriptionSettings
    translation: TranslationSettings
    output_style: OutputStyleSettings
    transliteration: TransliterationSettings | None = None


def _section_models() -> dict[str, type[CamelModel]]:
    """Snapshot field -> section model (an optional field's model counts too)."""
    found: dict[str, type[CamelModel]] = {}
    for name, field in PipelineSnapshot.model_fields.items():
        for kind in (field.annotation, *get_args(field.annotation)):
            if isinstance(kind, type) and issubclass(kind, CamelModel):
                found[name] = kind
    return found


def live_snapshot() -> PipelineSnapshot:
    """The current settings (with secrets), for previews and dry runs."""
    service = get_service()
    return PipelineSnapshot.model_validate(
        {name: service.get_cached(model) for name, model in _section_models().items()}
    )


async def load_snapshot(job: JobContext) -> PipelineSnapshot:
    """``jobs.snapshot`` if present, else a new snapshot of the live settings with every secret
    removed (01-architecture.md section 4.6 step 1). Secrets are always read live: they are put
    back with the settings merge rules, so a secret is reused only for an unchanged address. The
    price table is read live too, so a job paused with ``price_unknown`` continues on Resume once
    its model has a price."""
    service = get_service()
    models = _section_models()
    if job.snapshot is None:
        live = live_snapshot()
        await job.save_snapshot(
            {name: secrets.strip_secrets(getattr(live, name)) for name in models}
        )
    stored = job.snapshot or {}
    snapshot = PipelineSnapshot.model_validate(
        {
            name: secrets.merge(stored.get(name, {}), service.get_cached(model))
            for name, model in models.items()
        }
    )
    snapshot.translation.price_table = service.get_cached(TranslationSettings).price_table
    # Resolve the server once per run, off the loop: the budget checks and the ledger use it.
    await refresh_local_server(snapshot.translation.openai_compatible.base_url)
    return snapshot


_ADAPTERS: dict[str, TypeAdapter[Any]] = {
    "probe.json": TypeAdapter(ProbeResult),
    "plan.json": TypeAdapter(SourcePlan),
    "transcript.json": TypeAdapter(Transcript),
    "source_cues.json": TypeAdapter(list[SourceCue]),
    "native_reference.json": TypeAdapter(list[SourceCue]),
    "coverage_reference.json": TypeAdapter(list[PreparedCue]),
    "fused.json": TypeAdapter(list[PreparedCue]),
    "segmented.json": TypeAdapter(list[PreparedCue]),
    "prepared.json": TypeAdapter(list[PreparedCue]),
    "translated.json": TypeAdapter(list[Cue]),
    "transliterated.json": TypeAdapter(list[Cue]),
    "verified.json": TypeAdapter(list[Cue]),
    "verify_report.json": TypeAdapter(VerifyReport),
}


class WorkDir:
    """``/config/work/<job id>/``: every artefact of one job, written atomically (lesson 7)."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, name: str) -> Path:
        path = self.root / name
        if not path.resolve().is_relative_to(self.root.resolve()):  # names come from code only
            raise ValueError(f"{name!r} is outside the work directory")
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def exists(self, name: str) -> bool:
        return (self.root / name).is_file()

    def write_json(self, name: str, value: BaseModel | Sequence[BaseModel]) -> None:
        data = (
            value.model_dump(mode="json")
            if isinstance(value, BaseModel)
            else [item.model_dump(mode="json") for item in value]
        )
        write_json_atomic(self.path(name), data)

    def write_bytes(self, name: str, data: bytes) -> None:
        path = self.path(name)
        tmp = path.with_name(f".{path.name}.parlarr-tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    def read_model[T: BaseModel](self, name: str, model: type[T]) -> T:
        return model.model_validate_json(self.path(name).read_bytes())

    def read_list[T: BaseModel](self, name: str, model: type[T]) -> list[T]:
        return [model.model_validate(item) for item in json.loads(self.path(name).read_bytes())]

    def valid_model(self, name: str, model: type[BaseModel]) -> bool:
        """A batch or chunk file exists and validates as ``model``."""
        try:
            self.read_model(name, model)
        except ValidationError, ValueError, OSError:
            return False
        return True

    def valid(self, name: str) -> bool:
        """The artefact exists and, for the known JSON artefacts, parses and validates."""
        if not self.exists(name):
            return False
        adapter = _ADAPTERS.get(name)
        if adapter is None:
            return True
        try:
            adapter.validate_json((self.root / name).read_bytes())
        except ValidationError, ValueError, OSError:
            return False
        return True


class StageContext:
    """What a stage sees: the job, its payload, the snapshot and its work dir."""

    def __init__(
        self,
        job: JobContext,
        payload: GeneratePayload,
        snapshot: PipelineSnapshot,
        work: WorkDir,
        *,
        trusted: bool,
    ) -> None:
        self.job = job
        self.payload = payload
        self.snapshot = snapshot
        self.work = work
        self.trusted = trusted  # a CLI job: the video need not lie inside a library root
        self.stage = StageId.PROBE
        self.cue_set_id: int | None = None  # set by verify, or from the payload (re-render)
        self.results: dict[StageId, dict[str, Any]] = {}  # summaries of finished stages
        self.included: tuple[StageId, ...] = ()  # stages counted in overall progress
        self.finished: set[StageId] = set()
        # Why transcription failed in this run; set by the runner before it re-runs select
        # without transcription (D-A9), so the fallback happens at most once per run.
        self.transcription_failure: str | None = None
        # $title of the prompts: the library title the runner looked up, None for a file
        # outside the synced library; never the file name (issue #9).
        self.title: str | None = None
        self._language: Language | None = None
        self._plan: SourcePlan | None = None
        self._translator: LlmTranslator | None = None
        self._transcriber: Transcriber | None = None

    # --- results of select (read back from plan.json on resume) ---

    @property
    def plan(self) -> SourcePlan | None:
        if self._plan is None and self.work.exists("plan.json"):
            self._plan = self.work.read_model("plan.json", SourcePlan)
        return self._plan

    @plan.setter
    def plan(self, plan: SourcePlan | None) -> None:
        self._plan = plan

    @property
    def language(self) -> Language | None:
        if self._language is None and self.plan is not None:
            self._language = get_language(self.plan.language)
        return self._language

    @language.setter
    def language(self, language: Language | None) -> None:
        self._language = language

    def need_plan(self) -> SourcePlan:
        if self.plan is None:
            raise ParlarrError("the source plan is missing", code="internal_error")
        return self.plan

    def need_language(self) -> Language:
        if self.language is None:
            raise ParlarrError("the language is not resolved", code="internal_error")
        return self.language

    @property
    def video(self) -> Path:
        return Path(self.payload.video_path)

    # --- job services ---

    def overall(self, fraction: float) -> float:
        total = sum(STAGE_WEIGHTS[s] for s in self.included) or 1
        done = sum(STAGE_WEIGHTS[s] for s in self.included if s in self.finished)
        current = STAGE_WEIGHTS[self.stage] if self.stage in self.included else 0
        return min(1.0, (done + current * max(0.0, min(1.0, fraction))) / total)

    def progress(
        self,
        fraction: float,
        message: str = "",
        *,
        done: int | None = None,
        total: int | None = None,
    ) -> None:
        self.job.progress(
            stage=self.stage,
            stage_progress=fraction,
            overall=self.overall(fraction),
            message=message,
            done=done,
            total=total,
        )

    async def checkpoint(self) -> None:
        await self.job.checkpoint()

    async def ensure_budget(self, estimate_microusd: int | None, model: str | None = None) -> None:
        await self.job.ensure_budget(estimate_microusd, model)

    async def record_usage(
        self,
        task: Literal["translation", "fusion", "review", "transcription"],
        provider: str,
        model: str,
        usage: TokenUsage,
        *,
        audio_ms: int = 0,
    ) -> int | None:
        """Ledger entry; LLM costs come from ``translate.cost.find_price`` (None = unknown
        price), transcription has no price and costs nothing. Returns the cost in micro-USD."""
        cost: int | None = 0
        if task != "transcription":
            price = find_price(
                self.snapshot.translation,
                ModelRef.model_validate({"provider": provider, "model": model}),
            )
            cost = None if price is None else cost_microusd(usage, price)
        return await self.job.record_usage(
            UsageEntry(
                job_id=self.job.job_id,
                task=task,
                provider=provider,
                model=model,
                usage=usage,
                audio_ms=audio_ms,
                cost_microusd=cost,
            )
        )

    def warn(self, code: str, message: str) -> None:
        self.job.warn(code, message, stage=self.stage)

    def resource(self, name: Resource) -> AbstractAsyncContextManager[None]:
        return self.job.resource(name)

    async def translator(self) -> LlmTranslator:
        if self._translator is None:
            self._translator = LlmTranslator(self.snapshot.translation)
        return self._translator

    async def transcriber(self) -> Transcriber | None:
        if self._transcriber is None:
            processing = self.snapshot.processing

            def hallucinations(segments: Sequence[Any]) -> list[Any]:
                return segment.filter_segments(
                    segments,
                    processing.hallucination,
                    keep_music=processing.cleaning.keep_music,
                )

            self._transcriber = build_transcriber(
                self.snapshot.transcription,
                models_dir=load_bootstrap().models_dir,
                segment_filter=hallucinations,
            )
        return self._transcriber

    async def aclose(self) -> None:
        if self._translator is not None:
            await self._translator.aclose()
        if self._transcriber is not None:
            await self._transcriber.aclose()
