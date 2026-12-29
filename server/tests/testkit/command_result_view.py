"""The whole body of ``GET /runs/{run_id}/command-result`` against a stored expected JSON file.

    body = view.read(client, run_id)
    view.expect("waiting", body, {"<ai>": provider["id"]})

``normalize`` replaces only the values that differ from run to run: the run and Flow id, the values named by the test,
the ids the server gives a refused start, the time of the answer, and the other times (``<t1>``, ``<t2>`` ... in time
order, equal times alike). List order, the keys that are there and every node key stay as they were answered.

The files are written with ``pytest --record-expected`` only (``testkit.plugin.expected``); without the option a missing
file fails the test.
"""
from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

EXPECTED = Path(__file__).resolve().parents[1] / "flow" / "graph" / "expected_command_results"
TIME_KEYS = ("started_at", "ended_at", "at")
ANSWERED_AT = "server_ts"
REFUSED_ID = re.compile(r"refused#[0-9a-f-]{32,36}")

_recording = False
recorded: dict[str, str] = {}          # {case: text} of a recording run, written at its end


def record_expected(on: bool) -> None:
    global _recording
    _recording = on


def write_recorded() -> dict[str, str]:
    """Write the recorded cases as their files; returns them."""
    EXPECTED.mkdir(exist_ok=True)
    for case, text in recorded.items():
        (EXPECTED / f"{case}.json").write_text(text, encoding="utf-8", newline="\n")
    return dict(recorded)


def read(client, run_id: str, command_seq: int | None = None) -> dict:
    """The response body of the run's latest command, or of the one that starts at ``command_seq``."""
    params = {} if command_seq is None else {"command_seq": command_seq}
    response = client.get(f"/api/v1/runs/{run_id}/command-result", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _walk(value, change, key=None):
    if isinstance(value, dict):
        return {name: _walk(item, change, name) for name, item in value.items()}
    if isinstance(value, list):
        return [_walk(item, change, key) for item in value]
    return change(key, value)


def normalize(body: dict, names: dict[str, str] | None = None) -> dict:
    """``body`` with its changing values replaced; ``names`` is ``{placeholder: value}``."""
    told = body["command_result"]
    times: set[str] = set()
    refused: dict[str, str] = {}

    def collect(key, value):
        if isinstance(value, str):
            if key in TIME_KEYS:
                times.add(value)
            for found in REFUSED_ID.findall(value):
                refused.setdefault(found, f"<refused{len(refused) + 1}>")
        return value

    _walk(told["messages"], collect)
    _walk(body, collect)
    time_names = {value: f"<t{number}>" for number, value in enumerate(sorted(times), start=1)}
    named = {told["run_id"]: "<run>", told["flow_id"]: "<flow>", **refused,
             **{str(value): placeholder for placeholder, value in (names or {}).items()}}
    longest_first = sorted(named.items(), key=lambda item: -len(item[0]))

    def replace(key, value):
        if not isinstance(value, str):
            return value
        if key == ANSWERED_AT:
            return "<now>"
        if key in TIME_KEYS:
            return time_names[value]
        for old, new in longest_first:
            value = value.replace(old, new)
        return value

    return _walk(body, replace)


def _text(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def expect(case: str, body: dict, names: dict[str, str] | None = None) -> None:
    """``body`` equals ``expected_command_results/<case>.json``; ``--record-expected`` stores it instead."""
    path = EXPECTED / f"{case}.json"
    actual = _text(normalize(body, names))
    if _recording:
        assert case not in recorded, f"the case {case} is recorded twice"
        recorded[case] = actual
        return
    assert path.is_file(), f"no expected result {path.name}: record it with --record-expected"
    expected = _text(json.loads(path.read_text(encoding="utf-8")))
    if actual != expected:
        diff = difflib.unified_diff(expected.splitlines(), actual.splitlines(), f"expected {case}", "answered",
                                    lineterm="")
        raise AssertionError("\n".join(diff))
