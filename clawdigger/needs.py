"""What needs a person, found only in what the service has stored. Nobody is asked, and nothing is guessed."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from clawdigger.control import Control, Repositories
from clawdigger.publish import RECOMMENDED
from clawdigger.settings import REPO_FILE, Settings, Unknown
from clawdigger.store import CLOSED, Store

#: Days after which a pull request or a failed review is not named any more. Nothing stored says whether somebody has
#: merged or closed the pull request since its last review.
DAYS = 14

BLOCKING, FAILED, UNWRITTEN, PERMISSION, NOT_INSTALLED, TWO_FILES, UNKNOWN, UNKNOWN_OWN = (
    "blocking", "failed", "unwritten", "permission", "not installed", "two files", "unknown", "unknown own")

#: The error of ``github.py`` for a right that the GitHub App does not have.
_PERMISSION = re.compile(r'the GitHub App has no permission "(.{1,100}?)" in ')
_UNDER_WAY = ("waiting", "running", "batch")


@dataclass(frozen=True)
class Need:
    """``kind`` says which of the fields have a value. Only ``UNKNOWN_OWN`` belongs to no repository.

    ``PERMISSION`` only has a job if confidential findings of a whole repository could not go into a private draft.
    """

    kind: str
    repository: str = ""
    number: int = 0  # of the pull request, 0: none, or the whole repository
    job: int = 0
    title: str = ""
    reason: str = ""
    levels: Mapping[str, int] = field(default_factory=dict)  # findings of the review by severity
    pending: int | None = None  # how many of them are open on GitHub, None: it has no list of them
    files: tuple[str, str] = ("", "")  # the settings file that counts, and the one without effect
    unknown: Sequence[Unknown] = ()


def find(settings: Settings, store: Store, control: Control, repositories: Repositories, now: float) -> list[Need]:
    """The most urgent kind first. Only active repositories count. @relation(REV-950, scope=function)"""
    active = repositories.active()
    rows = [row for row in store.newest(now - DAYS * 24 * 3600) if row["repository"] in active]
    # A review that is under way looks at the findings again.
    blocking = [row for row in rows if row["number"] and row["verdict"] == "open" and row["state"] not in _UNDER_WAY
                and (row["state"], row["reason"]) != ("skipped", CLOSED) and row["written"] in ("", None, RECOMMENDED)]
    levels = store.levels([row["review"] for row in blocking])
    found = [Need(BLOCKING, row["repository"], row["number"], row["review"], row["title"],
                  levels=levels.get(row["review"], {}), pending=row["pending"] if row["written"] else None) for row in blocking]
    found += [Need(FAILED, row["repository"], row["number"], row["id"], row["title"], row["reason"])
              for row in rows if row["state"] == "failed"]
    missing: dict[tuple[str, str], Need] = {}

    def lacks(name: str, right: str, job: int = 0) -> None:
        missing.setdefault((name, right), Need(PERMISSION, name, job=job, reason=right))

    # A newer review that stands on GitHub shows that the right is there now. Pull requests and issues need different ones.
    written: dict[tuple[str, bool], int] = {}
    for row in rows:
        if row["post"] == "done":
            kind = row["repository"], bool(row["number"])
            written[kind] = max(row["review"], written.get(kind, 0))
    for row in rows:
        name = row["repository"]
        right = _PERMISSION.search(row["post_reason"] or "")
        if right and row["review"] > written.get((name, bool(row["number"])), 0):
            lacks(name, right[1])
        if row["post"] == "failed":  # also then, because the right alone does not write it
            found.append(Need(UNWRITTEN, name, row["number"], row["review"], row["title"], row["post_reason"]))
        if right := _PERMISSION.search(row["refused"] or ""):
            lacks(name, right[1], row["review"])
    installed, files, unknown = control.found(), [], []
    for name in active:
        setup = control.setup(name)
        if installed.is_missing(name):
            found.append(Need(NOT_INSTALLED, name))
        elif setup and not setup.exists and (right := _PERMISSION.search(setup.refused)):
            lacks(name, right[1])
        if setup and setup.overruled:
            files.append(Need(TWO_FILES, name, files=(setup.file or REPO_FILE, setup.overruled)))
        if setup and setup.unknown:
            unknown.append(Need(UNKNOWN, name, unknown=setup.unknown))
    own = [Need(UNKNOWN_OWN, unknown=settings.unknown)] if settings.unknown else []
    return [*found, *missing.values(), *files, *unknown, *own]
