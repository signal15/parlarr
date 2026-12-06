"""Bazarr post-processing over HTTP (02-contracts.md section 15.2; SEC-24, SEC-25, SEC-26)."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from string import Template
from typing import Any
from urllib.parse import urlsplit

import httpx2
import pytest
from fastapi import FastAPI

from parlarr.db.models.jobs import Job
from parlarr.db.session import session_scope
from parlarr.jobs import workers
from tests.helpers import TESTS_DIR
from tests.mocks.arr_library import ArrLibrary
from tests.plugins.app import SetupDone, make_client
from tests.plugins.integrations import register_output
from tests.plugins.jobs import job_count, put_settings

pytestmark = pytest.mark.anyio

FIXTURE = TESTS_DIR / "fixtures" / "webhooks" / "bazarr" / "postprocess.json"
HOSTILE = 'it\'s $(touch pwned) "x" `id` café'


@pytest.fixture
async def client(
    app: FastAPI,
    setup_done: SetupDone,
    arr_library: ArrLibrary,
    media_management: Callable[..., Awaitable[None]],
) -> AsyncIterator[httpx2.AsyncClient]:
    """French learner, the library root mapped from ``/data`` (as Bazarr sees it); worker lanes
    stopped so queued jobs stay queued."""
    await workers.stop(grace=1.0)
    root = str(arr_library.media_root)
    await media_management(roots=[root], mappings=[("/data", root)])
    await put_settings(
        "languages", nativeLanguage="en", learningLanguages=[{"code": "fr"}, {"code": "es"}]
    )
    async with make_client(app, api_key=setup_done.api_key) as http:
        yield http


def payload(library: ArrLibrary, remote_root: str = "/data") -> dict[str, Any]:
    text = Template(FIXTURE.read_text(encoding="utf-8")).substitute(media_root=remote_root)
    data: dict[str, Any] = json.loads(text)
    return data


def movie(library: ArrLibrary, index: int = 0) -> Path:
    file = library.movies[index].file
    assert file is not None
    return file.path.resolve()


async def job_row(job_id: int) -> Job:
    async with session_scope() as session:
        found = await session.get(Job, job_id)
        assert found is not None
        return found


async def test_routes_need_the_key(setup_done: SetupDone, anon_client: httpx2.AsyncClient) -> None:
    assert (await anon_client.get("/api/v1/integrations/bazarr/command")).status_code == 401
    response = await anon_client.post(
        "/api/v1/webhook/bazarr", data={"video": "/x", "language": "fr"}
    )
    assert response.status_code == 401


async def test_command_has_the_documented_shape(
    client: httpx2.AsyncClient, setup_done: SetupDone
) -> None:
    info = (await client.get("/api/v1/integrations/bazarr/command")).json()
    command = info["command"]
    base = str(client.base_url).rstrip("/")
    url = f"{base}/api/v1/webhook/bazarr?apikey={setup_done.api_key}"
    variables = [
        "{{episode}}",
        "{{subtitles}}",
        "{{subtitles_language_code2}}",
        "{{subtitles_language_code3}}",
        "{{provider}}",
    ]
    script = (
        'curl -fsS -X POST "$0" --data-urlencode "video=$1" --data-urlencode "subtitle=$2" '
        '--data-urlencode "language=$3" --data-urlencode "language3=$4" '
        '--data-urlencode "provider=$5" -o /dev/null'
    )
    assert command == f"sh -c '{script}' \"{url}\" " + " ".join(variables)
    arguments = shlex.split(command)
    assert arguments[:2] == ["sh", "-c"] and len(arguments) == 9
    assert not arguments[2].startswith('"') and not arguments[2].endswith('"')
    assert arguments[4:] == info["variables"]
    assert "Post-Processing" in info["instructions"]


def pp_replace(command: str, values: dict[str, str]) -> list[str]:
    """Bazarr's post-processing argument handling (v1.6.x ``pp_replace``): shlex split, whole
    argument placeholders replaced, empty values dropped, double quotes stripped from both
    ends of every argument."""
    out = []
    for argument in shlex.split(command):
        if argument in values:
            if not values[argument]:
                continue
            argument = values[argument]
        out.append(argument.strip('"'))
    return out


async def test_sec26_hostile_paths_reach_the_webhook_unchanged_and_enqueue(
    app: FastAPI, client: httpx2.AsyncClient, arr_library: ArrLibrary, tmp_path: Path
) -> None:
    """Acceptance 1: Bazarr's argument handling + the real ``sh`` + a stub curl."""
    source = movie(arr_library)
    hostile_video = source.with_name(f"{HOSTILE}.mkv")
    os.link(source, hostile_video)
    remote_video = "/data" + str(hostile_video)[len(str(arr_library.media_root)) :]
    remote_subtitle = remote_video[: -len(".mkv")] + ".fr.srt"
    stub = tmp_path / "bin"
    stub.mkdir()
    record = tmp_path / "curl.json"
    (stub / "curl").write_text(
        f"#!{sys.executable}\nimport json, sys\n"
        f"open({str(record)!r}, 'w').write(json.dumps(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    (stub / "curl").chmod(0o755)
    command = (await client.get("/api/v1/integrations/bazarr/command")).json()["command"]
    arguments = pp_replace(
        command,
        {
            "{{episode}}": remote_video,
            "{{subtitles}}": remote_subtitle,
            "{{subtitles_language_code2}}": "fr",
            "{{subtitles_language_code3}}": "fre",
            "{{provider}}": "",
        },
    )
    work = tmp_path / "cwd"
    work.mkdir()
    await asyncio.to_thread(
        subprocess.run,
        arguments,
        shell=False,
        cwd=work,
        env={"PATH": f"{stub}:/usr/bin:/bin"},
        check=True,
        timeout=30,
    )
    recorded = json.loads(record.read_text(encoding="utf-8"))
    fields = dict(
        recorded[i + 1].split("=", 1) for i, arg in enumerate(recorded) if arg == "--data-urlencode"
    )
    assert fields == {
        "video": remote_video,
        "subtitle": remote_subtitle,
        "language": "fr",
        "language3": "fre",
        "provider": "",
    }
    assert not any(p.name == "pwned" for p in [*work.iterdir(), *tmp_path.iterdir()])
    url = urlsplit(recorded[recorded.index("POST") + 1])
    async with make_client(app) as anon:  # the key travels in the URL, as from Bazarr
        response = await anon.post(f"{url.path}?{url.query}", data=fields)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["action"] == "queued" and len(result["jobIds"]) == 1
    job = await job_row(result["jobIds"][0])
    assert (job.video_path, job.language, job.priority, job.requested_by) == (
        str(hostile_video),
        "fr",
        -10,
        "webhook",
    )
    assert job.payload["source"] is None and job.payload["regenerate"] is False


@pytest.mark.parametrize("encoding", ["form", "json"])
async def test_form_and_json_bodies_queue_once(
    encoding: str, client: httpx2.AsyncClient, arr_library: ArrLibrary
) -> None:
    body = payload(arr_library)
    send = {"data": body} if encoding == "form" else {"json": body}
    first = (await client.post("/api/v1/webhook/bazarr", **send)).json()
    again = (await client.post("/api/v1/webhook/bazarr", **send)).json()
    assert first["action"] == "queued", first["message"]
    assert again["jobIds"] == first["jobIds"]  # SEC-25: a replay creates no second job
    assert "already queued" in again["message"]
    assert (await job_row(first["jobIds"][0])).video_path == str(movie(arr_library))


async def test_hybrid_and_regenerate_flags(
    client: httpx2.AsyncClient, arr_library: ArrLibrary
) -> None:
    await put_settings("transcription", backend="remote", remote={"baseUrl": "http://whisper:9000"})
    await register_output(movie(arr_library))
    result = (await client.post("/api/v1/webhook/bazarr", json=payload(arr_library))).json()
    job = await job_row(result["jobIds"][0])
    assert job.payload["source"] == "hybrid" and job.payload["regenerate"] is True


@pytest.mark.parametrize(
    "video",
    ["/elsewhere/film.mkv", "/data/movies/../../etc/passwd", "relative/film.mkv"],
)
async def test_paths_outside_the_roots_are_refused(
    video: str,
    client: httpx2.AsyncClient,
    arr_library: ArrLibrary,
    caplog: pytest.LogCaptureFixture,
) -> None:
    body = payload(arr_library) | {"video": video}
    response = await client.post("/api/v1/webhook/bazarr", data=body)
    assert response.status_code == 422 and response.json()["code"] == "path_not_allowed"
    assert "/elsewhere" not in caplog.text and "/etc" not in caplog.text


async def test_lesson1_bazarr_forced_subtitle_is_ignored(
    client: httpx2.AsyncClient, arr_library: ArrLibrary
) -> None:
    """Lesson 1: a forced track only covers foreign dialogue, so it never triggers generation."""
    body = payload(arr_library)
    for change in (
        {"language": "fr:forced"},
        {"subtitle": body["subtitle"].replace(".fr.srt", ".fr.forced.srt")},
    ):
        result = (await client.post("/api/v1/webhook/bazarr", data=body | change)).json()
        assert (result["accepted"], result["action"]) == (False, "ignored"), change
        assert result["jobIds"] == []


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"language": "de", "language3": "ger"}, "not a learning language"),
        ({"language": "xx"}, "unknown subtitle language"),
        ({"language": "es"}, "is learnt in French"),  # Spanish is learnt, but not in this film
    ],
)
async def test_other_languages_are_ignored(
    change: dict[str, str], reason: str, client: httpx2.AsyncClient, arr_library: ArrLibrary
) -> None:
    result = (
        await client.post("/api/v1/webhook/bazarr", data=payload(arr_library) | change)
    ).json()
    assert result["action"] == "ignored" and reason in result["message"]


async def test_bad_bodies_answer_422(client: httpx2.AsyncClient) -> None:
    missing = await client.post("/api/v1/webhook/bazarr", data={"video": "/data/x.mkv"})
    assert missing.status_code == 422 and missing.json()["details"][0]["loc"] == [
        "body",
        "language",
    ]
    garbage = await client.post(
        "/api/v1/webhook/bazarr", content=b"{not json", headers={"content-type": "application/json"}
    )
    assert garbage.status_code == 422
    too_long = await client.post(
        "/api/v1/webhook/bazarr", json={"video": "/" + "a" * 5000, "language": "fr"}
    )
    assert too_long.status_code == 422


async def test_sec54_a_hundred_replays_create_one_job(
    client: httpx2.AsyncClient, arr_library: ArrLibrary
) -> None:
    body = payload(arr_library)
    ids = {
        tuple((await client.post("/api/v1/webhook/bazarr", data=body)).json()["jobIds"])
        for _ in range(100)
    }
    assert len(ids) == 1


async def test_blocklisted_files_are_ignored(
    client: httpx2.AsyncClient, arr_library: ArrLibrary
) -> None:
    blocked = {"videoPath": str(movie(arr_library)), "language": "fr", "reason": "invented"}
    assert (await client.post("/api/v1/blocklist", json=blocked)).status_code in (200, 201)
    result = (await client.post("/api/v1/webhook/bazarr", data=payload(arr_library))).json()
    assert result["action"] == "ignored" and "blocklisted" in result["message"]


async def test_bazarr_regenerates_own_files_even_with_overwrite_never(
    client: httpx2.AsyncClient, arr_library: ArrLibrary
) -> None:
    """Issue #121 decision: the post-processing hook is a regenerate the user set up on purpose,
    so Parlarr's own unmodified outputs are replaced even with overwrite "never"."""
    await put_settings("media_management", overwrite="never")
    await register_output(movie(arr_library))
    result = (await client.post("/api/v1/webhook/bazarr", json=payload(arr_library))).json()
    assert result["action"] == "queued", result["message"]
    assert (await job_row(result["jobIds"][0])).payload["regenerate"] is True


@pytest.mark.parametrize("case", ["user-file", "edited-own-file"])
async def test_bazarr_never_replaces_files_parlarr_did_not_write(
    case: str, client: httpx2.AsyncClient, arr_library: ArrLibrary
) -> None:
    """...but a file Parlarr did not write, or one somebody edited, is never replaced: the
    request is ignored with the reason and no job (and no transcription or LLM cost) follows."""
    video = movie(arr_library)
    target = video.with_name(f"{video.stem}.fr.learn.ass")
    if case == "user-file":
        target.write_bytes(b"the user's own subtitle")
    else:
        await register_output(video)
        target.write_bytes(b"edited by the user")
    before = target.read_bytes()
    result = (await client.post("/api/v1/webhook/bazarr", json=payload(arr_library))).json()
    assert result["action"] == "ignored" and result["jobIds"] == []
    expected = "not written by Parlarr" if case == "user-file" else "was edited"
    assert expected in result["message"]
    assert await job_count() == 0
    assert target.read_bytes() == before
