#!/usr/bin/env python3
"""Download a pinned Whisper model and verify its SHA-256 checksums (docs/maintainers/ci.md).

    python3 scripts/fetch_model.py faster-whisper-tiny DEST   # CTranslate2 model directory
    python3 scripts/fetch_model.py ggml-tiny DEST             # whisper.cpp model file

Files come from the official Hugging Face repositories at a pinned commit. A file already in
DEST with the right checksum is kept (an actions/cache hit); anything else is downloaded again.
Every file is verified before it is used, so a corrupted cache or a changed upstream file fails
the run instead of testing an unknown model. Standard library only.

To move to a newer revision, update the commit and the checksums below (the Hugging Face API
``/api/models/<repo>/tree/<commit>`` lists the SHA-256 of large files as ``lfs.oid``).
"""

import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

BASE_URL = "https://huggingface.co"
TIMEOUT_S = 120

# name -> (repository, commit, {file: sha256})
MODELS: dict[str, tuple[str, str, dict[str, str]]] = {
    "faster-whisper-tiny": (
        "Systran/faster-whisper-tiny",
        "d90ca5fe260221311c53c58e660288d3deb8d356",
        {
            "config.json": "a73a28cdfe1c43ccc7202fa333d1f89c202477271407ae9a7f19afa52039cac8",
            "model.bin": "dcb76c6586fc06cbdac6dd21f14cfd129cc4cdd9dce19bf4ffa62e59cbe6e6d1",
            "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
            "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
        },
    ),
    "ggml-tiny": (
        "ggerganov/whisper.cpp",
        "5359861c739e955e79d9a303bcbc70fb988958b1",
        {"ggml-tiny.bin": "be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21"},
    ),
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def fetch(name: str, dest: Path) -> None:
    """Make ``dest`` hold the verified files of model ``name``; SystemExit on a mismatch."""
    repo, commit, files = MODELS[name]
    dest.mkdir(parents=True, exist_ok=True)
    for file, expected in files.items():
        path = dest / file
        if path.is_file() and sha256(path) == expected:
            print(f"verified (cached): {file}")
            continue
        url = f"{BASE_URL}/{repo}/resolve/{commit}/{file}"
        part = dest / f"{file}.part"
        # BASE_URL is the https constant above (tests point it at a file: URL).
        response = urllib.request.urlopen(url, timeout=TIMEOUT_S)  # noqa: S310
        with response, part.open("wb") as out:
            shutil.copyfileobj(response, out)
        actual = sha256(part)
        if actual != expected:
            part.unlink()
            raise SystemExit(f"checksum mismatch for {url}: got {actual}, expected {expected}")
        part.replace(path)
        print(f"verified (downloaded): {file}")


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in MODELS:
        print(f"usage: fetch_model.py {{{','.join(MODELS)}}} DEST", file=sys.stderr)
        return 2
    fetch(argv[0], Path(argv[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
