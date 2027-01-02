"""Does one review in a container that has nothing: no network, no keys, no database and no other repository.

The program is started for every job by clawdigger-sandbox, see ``internal/sandbox``. Its standard input and output are
the connection to the coordinator, who sends the job and the commits that it needs. Everything else, such as an answer of
the model, the engine has to ask for, and the coordinator decides every time. If the connection ends, so does this.

First comes a line with the job and the size of the pack with the commits, then the pack. After that, both sides write
one JSON object per line: ``{"ask": ...}`` here, and ``{"answer": ...}`` or ``{"error": ...}`` there. The last line here
has ``result`` or ``failed``.

@relation(REV-903, scope=file)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import IO, Any

from anthropic.types import Message

from clawdigger import analysers, checkers, guide, output, vulnerabilities, whole
from clawdigger.analysers import OutputError
from clawdigger.lists import ListError
from clawdigger.provider import (
    AnthropicProvider,
    Conversation,
    ProviderError,
    plain_block,
)
from clawdigger.review import Finding, Progress, Review, readable, review
from clawdigger.settings import DATA, ReviewSettings, stored_settings
from clawdigger.snapshot import Snapshot, SnapshotError
from clawdigger.texts import Texts


class ComparisonError(Exception):
    """The packages could not be compared with the lists, and the review has nothing else to say."""


@dataclass(frozen=True)
class Plan:
    """What a review would look at, before it costs anything."""

    snapshot: Snapshot
    settings: ReviewSettings
    unread: list[str]  # files of the change that the review does not read
    look_again: bool  # whether the findings of the earlier review can be fixed by now
    same: bool  # not a single file is new since the last review, for example if only the target branch was merged
    free: bool = False  # only packages are compared, without the model
    skip: str = ""  # why there is nothing to review

    @cached_property
    def lines(self) -> int:
        return readable(self.snapshot, self.settings).size

    def nothing_to_say(self, result: Review) -> str:
        """Why the review that only compared packages is not worth a word, or an empty text."""
        if not self.free or result.fixed or not all(finding.origin for finding in result.findings):
            return ""
        compared = [report for report in result.reports if report.tool in analysers.WITH_LIST]
        states = "".join(f", {report.tool}: {report.state}" for report in compared)
        if any(report.failed for report in compared):
            raise ComparisonError(f"the packages were not compared{states}")
        return "only generated or ignored files and data" + states


def plan(snapshot: Snapshot, settings: ReviewSettings, earlier: list[Finding], look_again: bool, unread: list[str]) -> Plan:
    """``earlier`` are the open findings of the last review, and ``unread`` the files that it has not read."""
    found = Plan(snapshot, settings, snapshot.unread_files(unread), look_again,
                 same=bool(snapshot.since) and not snapshot.touched_files)
    # What counts for the model. Packages are compared without it.
    counting = replace(snapshot, ignore=(*settings.ignore, *DATA))
    moved = [finding for finding in earlier if finding.path in snapshot.moved_files] if snapshot.since else []
    from_lists = [finding for finding in moved if finding.search == 0 and finding.analyser in analysers.WITH_LIST]
    if counting.touched_files:
        return found
    if from_lists == moved and bool(moved or vulnerabilities.concerns(snapshot)):
        return replace(found, snapshot=counting, look_again=False, free=True)  # the other findings stay as they are
    if moved:
        return found
    return replace(found, skip="only generated or ignored files and data" if not snapshot.since else
                   "nothing new since the last review, except generated or ignored files and data")


class EndedError(Exception):
    """The coordinator has ended the connection, for example because a limit is reached. It goes on later."""


class RefusedError(Exception):
    """The coordinator does not give this."""


class Channel:
    """The connection to the coordinator."""

    def __init__(self, source: IO[bytes], target: IO[bytes]) -> None:
        self._source, self._target = source, target

    def job(self) -> dict[str, Any]:
        return self._line()

    def read(self, size: int) -> bytes:
        data = self._source.read(size)
        if len(data) != size:
            raise EndedError
        return data

    def tell(self, **message: Any) -> None:
        try:
            self._target.write(json.dumps(message, default=plain_block).encode() + b"\n")
            self._target.flush()
        except OSError as error:
            raise EndedError from error

    def ask(self, what: str, **more: Any) -> Any:
        self.tell(ask=what, **more)
        answer = self._line()
        if "error" in answer:
            raise RefusedError(str(answer["error"])[:500])
        return answer["answer"]

    def _line(self) -> dict[str, Any]:
        line = self._source.readline()
        if not line.endswith(b"\n"):
            raise EndedError
        return json.loads(line)


class AskingProvider(AnthropicProvider):
    """Reaches the model through the coordinator, which checks every request and pays for it."""

    def __init__(self, channel: Channel, model: str, effort: str, hour: bool, **more: Any) -> None:
        """``more`` goes with every question, such as what it is for."""
        super().__init__(model, effort, client=channel)
        self._more = more
        if hour:  # most batches need longer than the 5 minutes that the cache lasts otherwise
            self._cache = {"type": "ephemeral", "ttl": "1h"}  # type: ignore[misc]

    def _send(self, talk: Conversation) -> tuple[Any, bool]:
        try:
            found = self._client.ask("message", request=talk.request, **self._more)
        except RefusedError as error:
            raise ProviderError(str(error), talk.usage) from error
        return Message.construct(**found["message"]), bool(found["batched"])


class AskedLists:
    """Lists of vulnerabilities. The coordinator fetches them, and the container with the analysers reads them."""

    def __init__(self, channel: Channel) -> None:
        self._channel = channel

    def refresh(self, name: str) -> str:
        try:
            return str(self._channel.ask("list", name=name))
        except RefusedError as error:
            raise ListError(str(error)) from error


def _check_through(channel: Channel) -> analysers.Check:
    """The analysers run in yet another container. So one of them that is taken over cannot change the review."""
    def exchange(job: dict[str, Any]) -> dict[str, Any]:
        try:
            return channel.ask("check", job=job)
        except RefusedError as error:
            raise OutputError(str(error)) from error
    return checkers.through(exchange)


def _unpack(channel: Channel, size: int, folder: Path) -> None:
    """The commits, as a bare repository. Nothing is checked out."""
    for command, given in ((["init", "-q", "--bare", str(folder)], b""),
                           (["-C", str(folder), "index-pack", "--stdin"], channel.read(size))):
        done = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *command], input=given, capture_output=True, check=False)
        if done.returncode:
            raise SnapshotError(f"git {command[0]}: {done.stderr.decode(errors='replace').strip()[:300]}")


def _shown(path: str) -> str:
    """A name that every program can read. Git also allows names that are no text."""
    return path.encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")


def describe(channel: Channel, snapshot: Snapshot, settings: ReviewSettings, job: Mapping[str, Any]) -> dict[str, Any] | None:
    """The reviewer's guide, or ``None`` if the model gives no answer. The review is complete without it.

    @relation(REV-006, scope=function)
    """
    try:
        return guide.ask(AskingProvider(channel, job["guide"], "medium", hour=False, guide=True), readable(snapshot, settings),
                         job["description"], settings.language, job["marker"])
    except (ProviderError, KeyError, TypeError) as error:  # the others: an answer that does not fit the schema
        print(f"no description of the change: {error!r}", file=sys.stderr)
        return None


def whole_repository(channel: Channel, folder: Path, settings: ReviewSettings, job: Mapping[str, Any]) -> dict[str, Any]:
    """One step in the review of a whole repository: ``split`` it into parts, review the files of one ``part``, or
    ``combine`` the results of all parts, without the model.

    @relation(REV-052, REV-120, scope=function)
    """
    shown = whole.snapshot(folder, job["head"], settings)
    if job["whole"] == "split":
        parts, left_out = whole.split(shown, settings)
        return {"parts": [{"lines": part.lines, "files": [_shown(path) for path in part.files]} for part in parts],
                "left_out": [_shown(path) for path in left_out]}
    combines = job["whole"] == "combine"
    agreed = channel.ask("plan", unread=[], same=False, free=combines, skip="", lines=0)
    texts = Texts(settings.language, agreed["texts"])
    if combines:
        lists = vulnerabilities.Vulnerabilities(AskedLists(channel), _check_through(channel))  # type: ignore[arg-type]
        result = whole.combine(job["done"], shown, settings, texts, lists)
        return _kept(result) | {"review": output.data(result) | job["about"]}
    wanted = set(job["files"])
    files = [path for path in shown.tree if _shown(path) in wanted]
    if not files:  # without any, a snapshot has all
        raise SnapshotError("the part has no files")
    return _kept(review(
        whole.snapshot(folder, job["head"], settings, files), AskingProvider(channel, settings.model, settings.effort, job["cache_hour"]),
        "", settings, lambda chosen: analysers.run(chosen, check=_check_through(channel), packs=settings.rules), job["marker"],
        texts=texts, on_progress=_progress_to(channel)))


def _kept(result: Review) -> dict[str, Any]:
    return {"review": output.data(result), "text": output.markdown(result), "lines": result.reviewed_lines,
            "findings": len(result.findings)}


def work(channel: Channel, folder: Path) -> dict[str, Any]:
    """Gives what the coordinator keeps: the review with its guide, or why there is none. With ``only_guide``, just that."""
    job = channel.job()
    _unpack(channel, job["pack"], folder)
    settings = stored_settings(job["settings"])
    if job["whole"]:
        return whole_repository(channel, folder, settings, job)
    if job["only_guide"]:
        changed = Snapshot.open(folder, job["base"], job["head"], settings.ignore)
        return {"guide": describe(channel, changed, settings, job) if changed.touched_files else None}
    snapshot = Snapshot.open(folder, job["base"], job["head"], settings.ignore, job["since"])
    earlier = [Finding.stored(item) for item in job["earlier"]]
    # The names are compared as they were shown.
    unread = [path for path in snapshot.all_files if _shown(path) in set(job["unread"])]
    look = plan(snapshot, settings, earlier, job["look_again"], unread)
    agreed = channel.ask("plan", unread=[_shown(path) for path in look.unread], same=look.same, free=look.free, skip=look.skip,
                lines=0 if look.skip else look.lines)
    if look.skip:
        return {"skip": look.skip}
    result = review(
        look.snapshot, AskingProvider(channel, settings.model, settings.effort, job["cache_hour"]), job["description"], settings,
        lambda shown: analysers.run(shown, check=_check_through(channel), packs=settings.rules), job["marker"], earlier,
        look.look_again, Texts(settings.language, agreed["texts"]), _progress_to(channel),
        vulnerabilities.Vulnerabilities(AskedLists(channel), _check_through(channel)))  # type: ignore[arg-type]
    if skip := look.nothing_to_say(result):
        return {"skip": skip}
    # Without the model, the description of an earlier review still fits the code.
    described = {"guide": describe(channel, replace(snapshot, since=""), settings, job)} if job["guide"] and result.usage.calls else {}
    return _kept(result) | described


def _progress_to(channel: Channel) -> Callable[[Progress], None]:
    return lambda progress: channel.tell(tell="progress", progress=asdict(progress))


def main() -> int:
    # Whatever else writes to the output must not get between the messages.
    target = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    channel = Channel(sys.stdin.buffer, target)
    try:
        with tempfile.TemporaryDirectory(prefix="clawdigger-") as folder:
            try:
                channel.tell(result=work(channel, Path(folder, "repository")))
            except (ComparisonError, ProviderError, SnapshotError) as error:
                channel.tell(failed=f"{type(error).__name__}: {error}")
    except EndedError:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
