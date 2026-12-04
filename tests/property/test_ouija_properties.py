"""Property tests for the Ouija board (app/static/js/ouija.js), run under Node.

**Validates: Requirements 1**
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

NODE = shutil.which("node")
HARNESS = Path(__file__).with_name("ouija_harness.js")
SAFE = re.compile(r"^[A-Z ]*$")
FORBIDDEN = set("<>&\"'`")

pytestmark = pytest.mark.skipif(NODE is None, reason="node not found on PATH; cannot run ouija.js")

LETTERS = [chr(c) for c in range(65, 91)]
KEYS = st.sampled_from(LETTERS + ["SPACE", "DELETE"])
# Up to 200 keys so sequences can exceed the 64-char cap.
SEQUENCES = st.lists(KEYS, max_size=200)


def run_board(keys):
    proc = subprocess.run(
        [NODE, str(HARNESS)],
        input=json.dumps({"keys": keys}),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def expected(keys):
    buf = ""
    for k in keys:
        if k == "DELETE":
            buf = buf[:-1]
        elif len(buf) < 64:
            buf += " " if k == "SPACE" else k
    return buf


def check_value(v):
    assert SAFE.match(v), repr(v)
    assert len(v) <= 64
    assert not (FORBIDDEN & set(v))


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(SEQUENCES)
def test_assembled_string_is_safe_and_bounded(keys):
    r = run_board(keys)
    # error is set if the board touched innerHTML/insertAdjacentHTML/outerHTML
    assert r["error"] is None, r["error"]
    assert len(r["callbacks"]) == len(keys)
    for v in r["callbacks"]:
        check_value(v)
    check_value(r["final"])
    assert r["final"] == expected(keys)
    # display updated through textContent only
    assert r["display"] == r["final"]


@settings(max_examples=20, deadline=None)
@given(st.integers(min_value=0, max_value=10))
def test_delete_on_empty_buffer_is_safe(n):
    r = run_board(["DELETE"] * n)
    assert r["error"] is None
    assert r["final"] == ""
    assert r["callbacks"] == [""] * n


@settings(max_examples=20, deadline=None)
@given(st.lists(st.sampled_from(LETTERS + ["SPACE"]), min_size=65, max_size=150))
def test_length_cap_is_64(keys):
    r = run_board(keys)
    assert r["error"] is None
    assert len(r["final"]) == 64
    assert r["final"] == expected(keys)
    assert all(len(v) <= 64 for v in r["callbacks"])
