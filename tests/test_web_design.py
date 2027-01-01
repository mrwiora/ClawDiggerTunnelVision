"""How the web page shows things: what needs a person, steps, filters and themes, for every page in both languages."""

from __future__ import annotations

import ast
import html.parser
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from browser import Browser
from test_review import finding
from test_web import EVIL, NOW, Site, site, words  # noqa: F401 (site is a fixture)

from clawdigger import marks, needs, publish, web
from clawdigger import site as web_site
from clawdigger.control import PUBLISH, QUIET, Control, Found, Setup
from clawdigger.github import GitHub
from clawdigger.platform import PlatformError
from clawdigger.review import Progress
from clawdigger.settings import Unknown
from clawdigger.store import CLOSED, CONFLICT, IN_BATCH, Job

LONG = "Donaudampfschifffahrtsgesellschaft" * 8
NASTY = f"""{EVIL}"' onmouseover='x' {{}} {{0}} {LONG}"""
DAY = 24 * 3600
_VOID = {"meta", "link", "img", "br", "input", "path", "rect", "circle", "line"}


class Checked(html.parser.HTMLParser):
    """Reads a page as strictly as the policy of the page and people with a screen reader need it."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.open: list[str] = []
        self.ids: list[str] = []
        self.levels: list[int] = []
        self.scripts: list[str | None] = []
        self.named: list[str] = []  # links and buttons that are open, without a name so far
        self.feed(page)
        self.close()
        assert self.open == []
        assert len(self.ids) == len(set(self.ids))
        assert self.levels.count(1) == 1
        assert all(after <= before + 1 for before, after in zip([0, *self.levels], self.levels, strict=False)), self.levels

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        names = dict(attrs)
        assert len(names) == len(attrs), attrs
        assert not [name for name in names if name == "style" or name.startswith("on")], attrs
        assert tag not in ("style", "iframe", "object", "base")
        if tag == "script":
            self.scripts.append(names.get("src"))
        if tag == "img":
            assert "alt" in names
        if tag == "th":
            assert names.get("scope") in ("row", "col")
        if tag == "form":
            assert names["method"] == "post"
        for name in ("src", "href", "action"):
            assert not (names.get(name) or "").lower().startswith(("javascript:", "data:", "//")), attrs
        if "id" in names:
            self.ids.append(names["id"] or "")
        if re.fullmatch("h[1-6]", tag):
            self.levels.append(int(tag[1]))
        if tag not in _VOID:
            self.open.append(tag)
        if tag in ("a", "button") and "hidden" not in names and not names.get("aria-label"):
            self.named.append("")

    def handle_data(self, data: str) -> None:
        self.named = [name + data for name in self.named]

    def handle_endtag(self, tag: str) -> None:
        assert self.open.pop() == tag
        if tag in ("a", "button") and self.named:
            assert self.named.pop().strip()


def control_of(site: Site) -> Control:  # noqa: F811
    return Control(site.control)


def whole(site: Site, parts: int = 3) -> Job:  # noqa: F811
    job = site.store.job(site.store.offer("a/b", "c" * 40, "Whole repository", False, [(5, (f"{n}.py",)) for n in range(parts)],
                                          [], 12.5, NOW))
    assert job
    return job


def fill(site: Site) -> dict[str, int]:  # noqa: F811
    """Something of everything, with hostile and very long texts wherever a stranger can write one."""
    store, control = site.store, control_of(site)
    store.sign_of_life("poll", NOW - 20)
    nasty = finding(title=NASTY, text=f"`{NASTY}`", path=NASTY, analyser=NASTY, rule=NASTY, origin={"job": 1})
    review = site.review(1, nasty, nasty | {"severity": "low"}, nasty | {"kind": "clean_code", "severity": "none"})
    store.add_post(review.id, NOW)
    store.keep_guide(review, {"summary": NASTY, "cut": True, "parts": [{"title": NASTY, "text": NASTY, "files": [NASTY]}]})
    store.finish_post(review.id, "failed", NASTY)
    failed = site.job(2, "failed", reason=NASTY)
    running = site.job(3, "running")
    store.keep_progress(running, Progress(["Static analysers", "Clean code", "Counter-check"], 1, [NASTY], []))
    waiting = site.job(4)
    limited = site.job(5)
    store.postpone(limited, NOW + 60, f"limit: {NASTY}")
    job = whole(site)
    store.start_whole(job, NOW, False)
    store.begin(job, NASTY, 12.5, None)
    store.keep_part(job, 1, {}, NOW)
    control.keep_found(Found(NOW, {"a/b": "main", "c/d": "main", "e/f": "main"}, NASTY))
    control.activate("c/d", QUIET)
    control.pause("c/d")
    control.keep_setup("a/b", Setup(exists=True, overruled=NASTY, unknown=tuple(Unknown(n, NASTY) for n in range(9))))
    store.finish_command(70, "a/b", 1, "", NOW, NASTY, NASTY)
    return {"review": review.id, "failed": failed.id, "running": running.id, "waiting": waiting.id, "whole": job.id}


@pytest.mark.parametrize("language", ["en", "de"])
def test_every_page_with_texts_of_strangers(site: Site, language: str) -> None:  # noqa: F811
    """@relation(REV-040, REV-953, scope=function)"""
    jobs = fill(site)
    for path in ("/", "/?before=3", "/repositories", "/repositories/a/b", "/repositories/c/d", "/repositories/e/f", "/repositories/a/b?before=9",
                 "/consumption", "/consumption?by=model", f"/consumption?by={EVIL.replace(' ', '')}", "/x",
                 f"/jobs/{jobs['review']}?show=high", *(f"/jobs/{number}" for number in jobs.values())):
        status, page = site.get(path, language)
        assert status == (404 if path == "/x" else 200)
        assert Checked(page).scripts == ["/web.js"]
        assert "alert(" not in page or "&lt;script&gt;" in page
        policy = site.headers["Content-Security-Policy"]
        assert "default-src 'none'" in policy and "unsafe" not in policy and "style-src 'self'" in policy


@pytest.mark.parametrize("language", ["en", "de"])
def test_fresh_installation(site: Site, language: str) -> None:  # noqa: F811
    """@relation(REV-040, REV-950, scope=function)"""
    for path in ("/", "/repositories", "/repositories/a/b", "/consumption"):
        Checked(site.get(path, language)[1])
    page = words(site.get("/")[1])
    for text in ("The service has not asked GitHub yet. Nothing needs a person.", "Nothing is running.", "Nothing is waiting.", "No reviews yet."):
        assert text in page
    assert "No cost in the last 30 days" in site.get("/consumption")[1]


def test_sentence_above_the_repositories(site: Site) -> None:  # noqa: F811
    """@relation(REV-048, scope=function)"""
    control = control_of(site)
    assert "<h1>1 repository is reviewed, none is paused</h1>" in site.get("/repositories")[1]
    control.pause("a/b")
    assert "<h1>No repository is reviewed, 1 is paused</h1>" in site.get("/repositories")[1]
    for name in ("c/d", "e/f", "g/h"):
        control.activate(name, QUIET)
    control.pause("c/d")
    assert "<h1>2 Repositories werden geprüft, 2 sind pausiert</h1>" in site.get("/repositories", "de")[1]


def test_quiet_repository_says_so_also_in_a_pause(site: Site) -> None:  # noqa: F811
    """@relation(REV-049, REV-086, scope=function)"""
    control = control_of(site)
    comments, quiet = "New pull requests and commands get a comment", "nothing is written on GitHub"
    for choice, paused, seen in ((QUIET, False, (False, True)), (QUIET, True, (False, True)), (PUBLISH, True, (True, False)),
                                 (PUBLISH, False, (False, False))):
        control.activate("c/d", choice)
        if paused:
            control.pause("c/d")
        page = site.get("/repositories/c/d")[1]
        assert (comments in page, quiet in page) == seen
        assert ("Nothing new is reviewed here." in page) is paused


def test_every_text_has_a_translation() -> None:
    """Also the other way round: no translation without a text. @relation(REV-040, scope=function)"""
    folder = Path(web.__file__).parent
    tree = ast.parse((folder / "web.py").read_text(encoding="utf-8"))
    [table] = [node for node in tree.body if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "_GERMAN"]
    inside = set(map(id, ast.walk(table)))
    others = [node for name in ("signin.py", "limits.py", "store.py") for node in ast.walk(ast.parse((folder / name).read_text(encoding="utf-8")))]
    nodes = [node for node in ast.walk(tree) if id(node) not in inside]

    def texts(found: list[ast.AST]) -> set[str]:
        return {node.value for node in found if isinstance(node, ast.Constant) and isinstance(node.value, str)}

    states = {"not installed"}  # written by analysers.py
    assert set(web._GERMAN) - texts(nodes) - texts(others) - states == set()
    places = {"_t": (0,), "_around": (0,), "_none": (0,), "_to": (1,), "_section": (1,), "_button": (1,)}
    used: set[str] = {*web._TABS.values(), *web._LEVELS.values(), *web._KINDS.values(), *web._COUNTS, web._OWN_UNKNOWN, web._UNKNOWN}
    for node in nodes:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in places:
            for place in places[node.func.attr]:
                chosen = node.args[place]
                branches = [chosen]
                while any(isinstance(one, ast.IfExp) for one in branches):
                    branches = [part for one in branches
                                for part in ((one.body, one.orelse) if isinstance(one, ast.IfExp) else (one,))]
                used |= texts(branches)
    names = {"", "API", "ClawDigger"}
    assert used - set(web._GERMAN) - names == set()
    for english, german in web._GERMAN.items():
        assert english.count("{}") == german.count("{}"), english


# What needs a person ------------------------------------------------------------


def shown(site: Site, language: str = "en") -> str:  # noqa: F811
    """Only the list."""
    page = site.get("/", language)[1]
    return page[page.index('<h2 id="needs">'):page.index('<h2 id="running">')]


def test_blocking_findings_of_the_newest_review(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    site.store.sign_of_life("poll", NOW)
    site.review(1, finding(severity="critical"), finding(severity="medium"), finding(severity="low"))
    site.review(2, finding(severity="low"), finding(kind="clean_code", severity="none"))
    page = shown(site)
    assert "a/b#1 has blocking findings" in words(page)
    assert "1 critical, 1 medium: Title &lt;script&gt;" in page
    assert "does not know here whether somebody has merged" in page
    assert "a/b#2" not in page
    assert "Nothing is running. One thing needs a person." in site.get()[1]
    assert 'Needs a person: </span>1</span>' in site.get("/consumption")[1]
    assert "a/b#1 hat blockierende Befunde" in words(shown(site, "de"))


@pytest.mark.parametrize("state", ["waiting", "running", "batch"])
def test_a_newer_review_looks_at_the_findings_again(site: Site, state: str) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    site.review(1, finding())
    site.store.add_job("a/b", 1, "f" * 40, "t", "Title", "", now=NOW, ready_at=NOW + 60, state=state)
    assert "has blocking findings" not in shown(site)


@pytest.mark.parametrize(("state", "reason", "stays"), [("skipped", CLOSED, False), ("skipped", "only data", True),
                                                        ("before", "", True)])
def test_what_came_after_the_review(site: Site, state: str, reason: str, stays: bool) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    site.review(1, finding())
    site.store.add_job("a/b", 1, "f" * 40, "t", "Title", "", now=NOW, ready_at=NOW, state=state, reason=reason)
    assert ("has blocking findings" in shown(site)) is stays


def test_findings_that_are_settled_on_github(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    job = site.review(1, finding())
    site.store.add_post(job.id, NOW)
    for entries, open_ in (([publish.Entry(finding(), "new")], True), ([publish.Entry(finding(severity="low"), "new")], False), ([], False)):
        site.store.keep_verdict(job, publish.result(entries), len(entries))
        assert ("has blocking findings" in shown(site)) is open_


def test_findings_that_are_partly_settled_on_github(site: Site) -> None:  # noqa: F811
    """Only their number is stored, so the list must not name severities. @relation(REV-950, scope=function)"""
    job = site.review(1, finding(severity="critical"), finding(severity="medium"))
    site.store.add_post(job.id, NOW)
    site.store.keep_verdict(job, publish.RECOMMENDED, 2)
    assert "1 critical, 1 medium: Title" in shown(site)
    site.store.keep_verdict(job, publish.RECOMMENDED, 1)
    site.store.keep_conversations(job, {"5": False, "4": True})
    page = shown(site)
    assert "1 of 2 findings are still open: Title" in page
    assert "critical" not in page and "medium" not in page
    assert "1 von 2 Befunden sind noch offen" in shown(site, "de")


def test_old_entries_and_other_repositories_are_left_out(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    site.review(1, finding())
    site.store._db.execute("UPDATE jobs SET created = ?", (NOW - (needs.DAYS + 1) * DAY,))
    assert "has blocking findings" in shown(site)  # the review itself is new
    site.store._db.execute("UPDATE reviews SET at = ?", (NOW - (needs.DAYS + 1) * DAY,))
    assert "has blocking findings" not in shown(site)
    site.store.add_job("x/y", 1, "f" * 40, "t", "Title", "", now=NOW, ready_at=NOW, state="failed", reason="x")
    assert "Nothing." in shown(site)


def test_failed_reviews(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    site.job(1, "failed", reason=f"SnapshotError: {EVIL}")
    page = shown(site)
    assert "The review of a/b#1 failed" in words(page)
    assert "SnapshotError: &lt;script&gt;" in page
    site.store.add_job("a/b", 1, "f" * 40, "t", "Title", "", now=NOW, ready_at=NOW)
    assert "failed" not in shown(site)
    site.store.add_job("a/b", 0, "", "", "Whole repository", "", now=NOW, ready_at=NOW, state="failed", reason="x", requested=True)
    page = shown(site)
    assert "The review of a/b failed" in words(page)
    assert '<a class="button" href="/repositories/a/b"' in page


def test_advice_to_comment_only_where_commands_are_read(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    control, advice = control_of(site), "A comment with the command review"
    site.store.add_job("c/d", 1, "f" * 40, "t", "Title", "", now=NOW, ready_at=NOW, state="failed", reason="x")
    control.activate("c/d", QUIET)
    page = shown(site)
    assert "The review of c/d#1 failed" in words(page) and advice not in page
    control.activate("c/d", PUBLISH)
    assert advice in shown(site)
    control.pause("c/d")
    assert advice not in shown(site)


def test_reviews_that_could_not_be_written(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    job = site.review(1)
    site.store.add_post(job.id, NOW)
    assert "Nothing." in shown(site)
    site.store.finish_post(job.id, "failed", f"GitHub answers with 500 {EVIL}")
    assert "The review of a/b#1 could not be written to GitHub" in words(shown(site))
    site.store.finish_post(job.id, "done")
    assert "Nothing." in shown(site)


def refused(right: str) -> str:
    """The error of the real class, so that a new wording there is noticed here."""
    def ask(_method: str, address: str, _headers: dict[str, str], _body: bytes | None) -> Any:
        if address.endswith("/installation"):
            return {"id": 1, "permissions": {}}
        raise PlatformError("GitHub answers with 422", 422)

    github = GitHub.__new__(GitHub)
    github.token = lambda *_: ask("", "", {}, None)  # type: ignore[method-assign]
    try:
        github._token_for("a/b", {}, right)
    except PlatformError as error:
        return str(error)
    raise AssertionError


def test_missing_permissions(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    control = control_of(site)
    for number in (1, 2):
        job = site.review(number)
        site.store.add_post(job.id, NOW)
        site.store.postpone_post(job.id, NOW + 60, refused("Pull requests"))
    page = shown(site)
    assert words(page).count("The GitHub App lacks a permission in a/b") == 1
    assert "It needs “Pull requests: Read and write”." in page
    assert 'href="https://github.com/a/b/settings/installations"' in page
    newer = site.review(3)
    site.store.add_post(newer.id, NOW)
    site.store.finish_post(newer.id, "done")
    assert "Nothing." in shown(site)
    control.keep_setup("a/b", Setup(refused=refused('Contents" and "Pull requests')))
    assert "It needs “Contents&quot; and &quot;Pull requests: Read and write”." in shown(site)
    control.keep_setup("a/b", Setup(refused="GitHub answers with 404"))
    assert "Nothing." in shown(site)
    job = whole(site)
    site.store.keep_review(job, "m", 5, 1.0, {"verdict": "clear", "findings": []}, "", NOW)
    site.store.keep_advisory(job, "", 'the GitHub App has no permission "Repository security advisories: Read and write" in a/b')
    page = shown(site)
    assert "Repository security advisories: Read and write" in page and "GitHub offers no drafts" in page
    assert f'<a href="/jobs/{job.id}">a/b</a>' in page


def test_an_older_write_does_not_hide_a_missing_permission(site: Site) -> None:  # noqa: F811
    """The newest job of a pull request can be younger than its review. @relation(REV-950, scope=function)"""
    old = site.review(1)
    site.store.add_post(old.id, NOW)
    site.store.finish_post(old.id, "done")
    newer = site.review(2)
    site.store.add_post(newer.id, NOW)
    site.store.postpone_post(newer.id, NOW + 60, refused("Pull requests"))
    site.store.add_job("a/b", 1, "f" * 40, "t", "Title", "", now=NOW, ready_at=NOW, state="skipped", reason="only data")
    page = words(shown(site))
    assert "The GitHub App lacks a permission in a/b" in page
    assert "could not be written" not in page  # it is tried again
    site.store.finish_post(newer.id, "failed", refused("Pull requests"))
    page = words(shown(site))
    assert "The GitHub App lacks a permission in a/b" in page
    assert "The review of a/b#2 could not be written to GitHub" in page


def test_what_a_missing_permission_kept_from_being_written(site: Site) -> None:  # noqa: F811
    """Each of them, because the permission alone does not write it later. @relation(REV-950, scope=function)"""
    for number in (1, 2):
        job = site.review(number)
        site.store.add_post(job.id, NOW)
        site.store.finish_post(job.id, "failed", refused("Pull requests"))
    page = words(shown(site))
    assert page.count("The GitHub App lacks a permission in a/b") == 1
    for number in (1, 2):
        assert f"The review of a/b#{number} could not be written to GitHub" in page


def test_an_issue_says_nothing_about_the_permission_for_pull_requests(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    job = site.review(1)
    site.store.add_post(job.id, NOW)
    site.store.postpone_post(job.id, NOW + 60, refused("Pull requests"))
    later = whole(site)
    site.store.keep_review(later, "m", 5, 1.0, {"verdict": "clear", "findings": []}, "", NOW)
    site.store.add_post(later.id, NOW)
    site.store.finish_post(later.id, "done")
    assert "The GitHub App lacks a permission in a/b" in words(shown(site))


def test_app_that_is_not_installed(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    control_of(site).keep_found(Found(NOW, {"A/B": "main"}))
    assert "Nothing." in shown(site)
    control_of(site).keep_found(Found(NOW, {}))
    assert "The GitHub App is not installed in a/b" in words(shown(site))


def test_settings_of_a_repository(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    control = control_of(site)
    control.keep_setup("a/b", Setup(exists=True))
    assert "Nothing." in shown(site)
    control.keep_setup("a/b", Setup(exists=True, file=".clawdigger/config.yml", overruled="other"))
    page = shown(site)
    assert "a/b has two settings files" in words(page)
    assert "Only .clawdigger/config.yml counts, and other has no effect." in page
    control.keep_setup("a/b", Setup(exists=True, unknown=tuple(Unknown(n, f"rules: <{n}>") for n in range(7))))
    page = shown(site)
    assert "Unknown settings in a/b" in words(page)
    assert "<code>rules: &lt;4&gt;</code>, 2 more" in page


def test_long_list_folds_up(site: Site) -> None:  # noqa: F811
    """@relation(REV-950, scope=function)"""
    for number in range(1, web.FIRST + 3):
        site.job(number, "failed", reason="x")
    page = shown(site)
    assert "<summary>2 more</summary>" in page
    assert page.count("<li>") == web.FIRST + 2
    assert f"{web.FIRST + 2} things need a person." in site.get()[1]


# A running review, the queue and one review ---------------------------------------


def test_steps_of_a_running_review(site: Site) -> None:  # noqa: F811
    """@relation(REV-951, scope=function)"""
    site.store.sign_of_life("poll", NOW)
    job = site.job(1, "running")
    for path in ("/", f"/jobs/{job.id}"):
        assert "It has just begun." in site.get(path)[1]
    steps = ["Static analysers", "Search line by line", "Counter-check"]
    site.store.keep_progress(job, Progress(steps, 1, ["x", "y"], []))
    for path in ("/", f"/jobs/{job.id}"):
        page = site.get(path)[1]
        assert re.findall(r'<li class="(\w+)"', page) == ["done", "now", "todo"]
        assert '<li class="now" aria-current="step"><i></i><span><strong>Search line by line</strong>' in page
        assert "Candidates so far, before the counter-check: 2" in page
    assert "Reviews are running. Nothing needs a person." in site.get()[1]
    site.store.keep_progress(job, Progress(steps, 2, ["x"], ["y"], True))
    assert "Kandidaten: 2, verworfen: 1" in site.get(language="de")[1]
    assert "Suche Zeile für Zeile" in site.get(language="de")[1]


def test_running_review_of_a_whole_repository(site: Site) -> None:  # noqa: F811
    """@relation(REV-951, scope=function)"""
    job = whole(site, 4)
    site.store.start_whole(job, NOW, False)
    queue = '<h2 id="queue">'
    page = site.get()[1]
    assert page.index(queue) < page.index(f'href="/jobs/{job.id}"')
    site.store.begin(job, "claude-sonnet-5-6", 12.5, None)
    site.store.keep_part(job, 1, {}, NOW)
    page = site.get()[1]
    assert page.index(f'href="/jobs/{job.id}"') < page.index(queue)
    assert "1 of 4 parts are finished, 0.00 $ of about 12.50 $." in page


@pytest.mark.parametrize("batch", [None, NOW - 60])
def test_whole_repository_that_waits_for_a_reason(site: Site, batch: float | None) -> None:  # noqa: F811
    """@relation(REV-950, REV-951, scope=function)"""
    site.store.sign_of_life("poll", NOW)
    job = whole(site, 4)
    site.store.start_whole(job, NOW, batch is not None)
    job = site.store.begin(job, "claude-sonnet-5-6", 12.5, batch)
    site.store.keep_part(job, 1, {}, NOW)
    assert "<h1>Reviews are running." in site.get()[1]
    site.store.postpone(job, NOW + 600, "the repository is paused")
    page = site.get()[1]
    assert "<h1>Reviews are waiting." in page and "Goes on between" not in page
    assert page.index('<h2 id="queue">') < page.index(f'href="/jobs/{job.id}"')
    assert "1 of 4 parts are finished" in page
    assert re.search(r"Waits until [0-9:]+: the repository is paused", page)


@pytest.mark.parametrize(("more", "text"), [
    ({"ready_at": NOW + 300}, "Waits for further pushes until"), ({"ready_at": NOW - 5}, "Waits for its turn."),
    ({"ready_at": NOW + 300, "requested": True}, "Starts at"), ({"reason": CONFLICT}, "Waits until the merge conflict is resolved."),
])
def test_what_the_queue_waits_for(site: Site, more: dict[str, Any], text: str) -> None:  # noqa: F811
    """@relation(REV-040, scope=function)"""
    site.store.sign_of_life("poll", NOW)
    site.job(1, **more)
    page = site.get()[1]
    assert text in page
    assert "Reviews are waiting." in page


def test_next_attempt_and_batch(site: Site) -> None:  # noqa: F811
    """@relation(REV-040, scope=function)"""
    site.store.postpone(site.job(1), NOW + 60, "no network", 1)
    assert "An attempt failed. The next one comes at" in site.get()[1]
    batch = site.store.begin(site.job(2, "batch"), "claude-sonnet-5-6", 1.0, NOW - 60)
    assert "In the Batch API since" in site.get()[1]
    site.store.postpone(batch, NOW + 60, "ProviderError: overloaded", 1)
    for path in ("/", f"/jobs/{batch.id}"):
        page = site.get(path)[1]
        assert "In the Batch API since" not in page
        assert re.search(r"An attempt failed. The next one comes at [0-9:]+: ProviderError: overloaded", page)
    again = site.store.job(batch.id)
    assert again
    site.store.postpone(again, NOW + 30, IN_BATCH)  # the attempts before still count
    assert "In the Batch API since" in site.get(f"/jobs/{batch.id}")[1]


def test_guide_and_filter_of_a_review(site: Site) -> None:  # noqa: F811
    """@relation(REV-951, REV-953, scope=function)"""
    job = site.review(1, finding(title="Small", severity="low"), finding(title="Large", severity="critical"),
                      finding(title="Twice", kind="clean_code", rule="", severity="none"))
    address = f"/jobs/{job.id}"
    page = site.get(address)[1]
    assert "Read in this order" not in page
    assert page.index("<h3>Large") < page.index("<h3>Small") < page.index("<h3>Twice")
    assert "1 of 2 findings" in page
    assert re.search(r'<p class="level stop">.*?critical</span>', page) and not re.search(r'<p class="level stop">[^/]*low', page)
    for show, seen in (("critical", ["Large"]), ("low", ["Small"]), ("clean_code", ["Twice"]), ("high", ["Large", "Small", "Twice"]), (EVIL.split()[0], ["Large", "Small", "Twice"])):
        page = site.get(f"{address}?show={show}")[1]
        assert re.findall(r"<h3>(\w+)", page) == seen
        assert "1 of 2 findings" in page
    site.store.add_post(job.id, NOW)
    site.store.keep_guide(job, None)
    assert "Read in this order" not in site.get(address)[1]
    site.store.keep_guide(job, {"summary": "`x` is new.", "cut": False, "parts": [{"title": "First", "text": "This.", "files": ["a.py"]}]})
    page = site.get(address)[1]
    assert "Read in this order" in page and "<code>x</code> is new." in page and "<code>a.py</code>" in page
    site.store.forget_guide(job.id)
    assert "Read in this order" not in site.get(address)[1]


def test_drawings() -> None:
    """Dug is solid, still to come is dashed. @relation(REV-951, REV-953, scope=function)"""
    assert [marks.layers(level).count('height="3"') for level in ("low", "medium", "high", "critical", "none")] == [1, 2, 3, 4, 0]
    assert 'width="100.00%"' in marks.tunnel(7) and 'width="0.00%"' in marks.tunnel(-1)
    assert 'class="wall"' in marks.tunnel(0.5) and 'class="wall hard"' in marks.tunnel(0.5, hard=True)
    assert marks.parts(0, 0) == ""
    assert marks.parts(3, 5).count("<rect") == 3
    assert marks.parts(300, 500).count("<rect") == 1


# Themes -------------------------------------------------------------------------


@pytest.fixture
def asked(site: Site) -> Iterator[Any]:  # noqa: F811
    """Asks with a cookie."""
    import http.client

    def ask(cookie: str, path: str = "/") -> str:
        connection = http.client.HTTPConnection("127.0.0.1", site.server.port, timeout=10)
        connection.request("GET", path, headers={"Host": "127.0.0.1", "Cookie": cookie})
        return connection.getresponse().read().decode()

    yield ask


def test_theme(site: Site, asked: Any) -> None:  # noqa: F811
    """@relation(REV-952, scope=function)"""
    page = site.get()[1]
    assert '<html lang="en" data-theme="auto">' in page
    assert 'value="auto" aria-pressed="true">Auto<' in page
    own = f"http://127.0.0.1:{site.server.port}"
    assert site.send("theme=dark", "/theme", Referer=f"{own}/jobs/1?show=high") == 303
    assert site.headers["Location"] == "/jobs/1?show=high"
    cookie = site.headers["Set-Cookie"]
    assert cookie == f"clawdigger-theme=dark; Path=/; Max-Age={web_site._YEAR}; HttpOnly; SameSite=Lax"
    page = asked(cookie.split(";")[0])
    assert 'data-theme="dark"' in page and 'value="dark" aria-pressed="true"' in page
    for wrong in ("blue", '"><script>', ""):
        assert 'data-theme="auto"' in asked(f"clawdigger-theme={wrong}")


def test_theme_keeps_the_keyboard_focus(site: Site, tmp_path: Path) -> None:  # noqa: F811
    """In a real browser, because only its script does this. @relation(REV-092, REV-952, scope=function)"""
    with Browser(tmp_path / "profile") as browser:
        browser.open(f"http://127.0.0.1:{site.server.port}/")
        # Only then web.js listens, which has "defer". The address, because the empty page before is complete, too.
        browser.until("""location.pathname === "/" && document.readyState === "complete" """)
        browser.ask("""document.querySelector('button[value="dark"]').focus(); document.activeElement.click()""")
        browser.until("""document.documentElement.dataset.theme === "dark" """)
        browser.until("""document.querySelector('button[value="dark"]').getAttribute("aria-pressed") === "true" """)
        assert browser.ask("document.activeElement.value") == "dark"


@pytest.mark.parametrize("referer", ["", "x", "http://127.0.0.1//evil.example/", "http://127.0.0.1/\\evil.example", "http://[",
                                     "http://evil.example//evil.example"])
def test_theme_never_leads_to_another_site(site: Site, referer: str) -> None:  # noqa: F811
    """@relation(REV-050, REV-952, scope=function)"""
    assert site.send("theme=light", "/theme", Referer=referer) == 303
    assert site.headers["Location"] == "/"


@pytest.mark.parametrize(("body", "headers", "status"), [
    ("theme=blue", {}, 400), ("theme=dark&x=1", {}, 400), ("theme=dark&theme=light", {}, 400), ("", {}, 400),
    ("theme=dark%0d%0aX: 1", {}, 400), ("theme=dark", {"Origin": "http://evil.example"}, 403)])
def test_themes_that_are_refused(site: Site, body: str, headers: dict[str, str], status: int) -> None:  # noqa: F811
    """@relation(REV-050, REV-952, scope=function)"""
    assert site.send(body, "/theme", **headers) == status
    assert "Set-Cookie" not in site.headers
