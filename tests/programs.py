"""What happens to a test whose program is not there."""

from __future__ import annotations

import os
from typing import NoReturn

import pytest


def missing(reason: str) -> NoReturn:
    """A failure where all programs have to be there (CI), otherwise a skipped test."""
    if os.environ.get("CLAWDIGGER_TEST_ALL_ANALYSERS"):
        pytest.fail(reason)
    pytest.skip(reason)
