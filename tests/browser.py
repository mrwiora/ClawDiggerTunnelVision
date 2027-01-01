"""A real browser for what only scripts do. Without Chrome or Chromium, such a test is skipped, but not in the CI."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, NoReturn, Self

import pytest

NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser")
PATIENCE = 20.0  # seconds
#: Becomes the browser, which expects its two pipes as the files 3 and 4.
_START = """import fcntl, os, sys
pipes = [fcntl.fcntl(int(number), fcntl.F_DUPFD, 10) for number in sys.argv[1:3]]
for place, pipe in enumerate(pipes, 3):
    os.dup2(pipe, place)
os.execv(sys.argv[3], sys.argv[3:])
"""


def _missing(reason: str) -> NoReturn:
    """Like a missing analyser: a failure where all programs have to be there (CI), otherwise a skipped test."""
    if os.environ.get("CLAWDIGGER_TEST_ALL_ANALYSERS"):
        pytest.fail(reason)
    pytest.skip(reason)


class Browser:
    """Speaks the DevTools protocol over two pipes, so it needs no port and no further package."""

    def __init__(self, profile: Path) -> None:
        program = next(filter(None, map(shutil.which, NAMES)), None)
        if program is None:
            _missing("there is no Chrome or Chromium")
        orders, self._write = os.pipe()
        self._read, answers = os.pipe()
        self._process = subprocess.Popen(
            [sys.executable, "-c", _START, str(orders), str(answers), program, "--headless=new", "--remote-debugging-pipe",
             "--no-first-run", "--disable-gpu", f"--user-data-dir={profile}", "about:blank"],
            pass_fds=(orders, answers), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(orders)
        os.close(answers)
        os.set_blocking(self._read, False)
        self._number, self._rest, self._session = 0, b"", ""

    def __enter__(self) -> Self:
        try:
            target = self._send("Target.createTarget", url="about:blank")["targetId"]
            self._session = self._send("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
            self._send("Emulation.setFocusEmulationEnabled", enabled=True)
        except BaseException as error:
            self.__exit__()
            if isinstance(error, OSError):
                _missing(f"the browser does not start here: {error}")
            raise
        return self

    def __exit__(self, *_: object) -> None:
        self._process.terminate()
        try:
            self._process.wait(10)
        except subprocess.TimeoutExpired:
            self._process.kill()
            self._process.wait()
        os.close(self._write)
        os.close(self._read)

    def _send(self, method: str, **values: Any) -> dict[str, Any]:
        """Gives the answer. Everything else that the browser tells is left out."""
        self._number += 1
        order = {"id": self._number, "method": method, "params": values} | ({"sessionId": self._session} if self._session else {})
        os.write(self._write, json.dumps(order).encode() + b"\0")
        until = time.monotonic() + PATIENCE
        while time.monotonic() < until:
            while b"\0" in self._rest:
                text, self._rest = self._rest.split(b"\0", 1)
                answer = json.loads(text)
                if answer.get("id") == self._number:
                    assert "error" not in answer, answer
                    return answer["result"]
            try:
                if not (more := os.read(self._read, 65536)):
                    raise BrokenPipeError("it has ended")
                self._rest += more
            except BlockingIOError:
                time.sleep(0.01)
        raise TimeoutError(f"no answer to {method}")

    def open(self, address: str) -> None:
        self._send("Page.navigate", url=address)

    def ask(self, script: str) -> Any:
        """The value of the last expression."""
        return self._send("Runtime.evaluate", expression=script, returnByValue=True)["result"].get("value")

    def until(self, script: str) -> None:
        end = time.monotonic() + PATIENCE
        while not self.ask(script):
            assert time.monotonic() < end, script
            time.sleep(0.05)
