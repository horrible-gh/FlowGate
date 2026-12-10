"""F172-12: code Cases run end to end -- the run worker, the command queue's real controller, the test report (TSR)
and its evidence files. For each Case the report's 「actual result」 shows what the command printed, the output
evidence file holds the bytes it printed, and the report and the evidence summary (``…-exit.txt``) show one
execution time.
"""
import re

from flowgate.delivery.verify.repository import ts_runs
from flowgate.delivery.verify.runs import evidence, spec, tsr_report
from flowgate.delivery.verify.runs import service as runs
from flowgate.flow.card.document_edit.bridges import generated
from flowgate.infra.storage import paths
from flowgate.workspace.document.attachments import service as attachments
from flowgate.workspace.document.repository import documents
from testkit.seed import delivery_verify

BODY = """---
test_contract_version: 2
---

# Code cases

## Test Specification

### TC-001: prints hello
- procedure: run the script
- expected: it prints hello
- check: code
- run_command: python tests/hello.py

### TC-002: prints hello, and a byte that is not UTF-8 to stderr
- procedure: run the script
- expected: it exits 0
- check: code
- run_command: python tests/mixed.py
"""
HELLO = "import sys\nsys.stdout.buffer.write(b'hello')\n"
MIXED = "import sys\nsys.stdout.buffer.write(b'hello')\nsys.stdout.flush()\nsys.stderr.buffer.write(b'\\xff')\n"


def evidence_files(doc):
    """The TS's evidence files by name -> their bytes, as stored."""
    files = {}
    for row in evidence.tagged(doc):
        path, _ = attachments.resolve_download(row["doc_id"], row["filename"])
        files[row.get("display_name") or row["filename"]] = path.read_bytes()
    return files


def file_of(files, case_id, suffix):
    names = [name for name in files if name.startswith(f"{case_id}-attempt-") and name.endswith(suffix)]
    assert len(names) == 1, sorted(files)
    return files[names[0]]


def evidence_lines(report, case_id):
    """The report's evidence head of ``case_id`` and its items."""
    lines = report.split("\n")
    at = next(index for index, line in enumerate(lines) if line.startswith(f"- {case_id} ("))
    items = []
    for line in lines[at + 1:]:
        if not line.startswith("  - "):
            break
        items.append(line)
    return lines[at], items


def test_code_cases_report_and_evidence_agree(client, worktree_flow, admin_user, auto_root, command_controller):
    (auto_root / "tests").mkdir(exist_ok=True)
    (auto_root / "tests" / "hello.py").write_text(HELLO, encoding="utf-8")
    (auto_root / "tests" / "mixed.py").write_text(MIXED, encoding="utf-8")
    ts = delivery_verify.create_ts(worktree_flow, admin_user, BODY)
    queued = client.post(f"/api/v1/documents/{ts['doc_id']}/test-spec/runs")
    assert queued.status_code == 202, queued.json()
    run = ts_runs.pick_next_running()
    assert run["run_id"] == queued.json()["run_id"]

    runs.execute_run(run)

    doc = documents.get_by_id(ts["doc_id"])
    record = ts_runs.latest_spec_run(doc["doc_id"])
    assert record is not None and record["overall"] == "PASS", record
    locale = record.get("locale") or "ko"
    report, _ = generated.render_result(doc, record, ts_runs.list_cases(record["run_id"]), locale)
    tsr = tsr_report._active_tsr_for_ts(doc)
    assert tsr is not None
    stored = paths.resolve_storage_path(tsr["file_path"], tsr["project_id"], branch=tsr.get("branch") or "main")
    stored_report = stored.read_text(encoding="utf-8")
    files = evidence_files(doc)
    word = spec._REPORT_STRINGS[locale]["duration"]
    # TC-002 wrote to stderr, so stderr is its output (the rule kept from before); its one byte is shown as \xff
    for case_id, printed, shown in (("TC-001", b"hello", "hello"), ("TC-002", b"\xff", "\\xff")):
        assert file_of(files, case_id, "-output.txt") == printed
        summary = file_of(files, case_id, "-exit.txt").decode("utf-8")
        ms = int(re.search(r"(\d+) ms\s*$", summary).group(1))
        for text in (report, stored_report):
            head, items = evidence_lines(text, case_id)
            assert head.startswith(f"- {case_id} (PASS)")
            assert f"  - [structured] {word}: {ms} ms" in items, (summary, items)
            assert f"| exit 0<br>output:<br>{shown} |" in text
