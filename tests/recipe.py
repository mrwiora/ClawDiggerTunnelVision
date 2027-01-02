"""Builds small git repositories from a recipe. ``internal/recipe`` builds the same ones in Go, with the same commits.

So a test can write down what Python says about a repository, and a test in Go compares.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

Recipe = list[dict[str, Any]]


def text(data: str | bytes) -> str:
    """One character for every byte, so that JSON can hold anything."""
    return (data if isinstance(data, bytes) else data.encode("utf-8", "surrogateescape")).decode("latin-1")


def commit(files: Mapping[str, str | bytes | tuple[str, int] | None], *parents: int, modes: dict[str, str] | None = None) -> dict[str, Any]:
    """Changes files of the first parent, ``None`` deletes one. ``parents`` are places in the recipe. A text with a number stands
    so many times in the file."""
    return {"files": [{"path": text(path), "data": None if data is None else text(data[0] if isinstance(data, tuple) else data), "mode": (modes or {}).get(path, "")}
                      | ({"times": data[1]} if isinstance(data, tuple) else {}) for path, data in files.items()], "parents": list(parents)}


def build(folder: Path, recipe: Recipe) -> list[str]:
    """A bare repository. Gives the names of the commits."""
    def git(*arguments: str, given: bytes = b"") -> str:
        return subprocess.run(["git", "-C", str(folder), *arguments], input=given, capture_output=True, check=True).stdout.decode().strip()

    folder.mkdir(parents=True, exist_ok=True)
    git("init", "-q", "--bare")
    stream = b""
    for number, one in enumerate(recipe):
        stream += (f"commit refs/heads/c{number}\nmark :{number + 1}\ncommitter x <x@example.com> {1_700_000_000 + number} +0000\n"
                   "data 1\nx\n").encode()
        for place, parent in enumerate(one["parents"]):
            stream += f"{'merge' if place else 'from'} :{parent + 1}\n".encode()
        for file in one["files"]:
            path = b'"' + b"".join(b"\\%03o" % byte for byte in file["path"].encode("latin-1")) + b'"'
            if file["data"] is None:
                stream += b"D " + path + b"\n"
            else:
                data = file["data"].encode("latin-1") * file.get("times", 1)
                stream += b"M " + (file["mode"] or "100644").encode() + b" inline " + path + b"\ndata %d\n" % len(data) + data + b"\n"
        stream += b"\n"
    git("fast-import", "--quiet", given=stream)
    return [git("rev-parse", f"refs/heads/c{number}") for number in range(len(recipe))]


def shown(path: str) -> str:
    """A name that every program can read, as ``snapshot.Shown`` gives it."""
    return path.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")
