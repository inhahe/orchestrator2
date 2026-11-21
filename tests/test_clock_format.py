"""The elapsed clock: ``h:mm:ss``, minutes and seconds always two digits.

The hub writes it (``state.fmt_duration``: "working", "bg wait",
"compacting", a tool's duration) and the page writes it as it ticks on
between status updates (``Util.formatDuration``'s ``clock``), the loop
countdown too.  The two must agree, or the clock changes shape between one
second and the next.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from state import fmt_duration                          # noqa: E402

UTIL_JS = Path(__file__).resolve().parent.parent / "static" / "util.js"

CASES = [
    (0, "0:00:00"),
    (4, "0:00:04"),
    (148, "0:02:28"),
    (600, "0:10:00"),
    (6 * 3600 + 9 * 60 + 26, "6:09:26"),      # the report: it read 6:9:26
    (36000, "10:00:00"),
    (4.9, "0:00:04"),                          # truncated, not rounded
]


@pytest.mark.parametrize("seconds, shown", CASES)
def test_the_hubs_clock(seconds, shown):
    assert fmt_duration(seconds) == shown


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_pages_clock_writes_the_same():
    script = (UTIL_JS.read_text(encoding="utf-8")
              + "\n;process.stdout.write(JSON.stringify("
              + json.dumps([s for s, _ in CASES])
              + ".map((s) => Util.formatDuration(s, 'clock'))));")
    got = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                         encoding="utf-8", check=True).stdout
    assert json.loads(got) == [shown for _, shown in CASES]
