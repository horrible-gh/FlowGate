"""F172-12: the three values the server writes for a code Case it ran -- the 「actual result」, the output
evidence file and the execution time -- say what the command did, and the report and the evidence agree.
A pytest Case keeps its output file as before (only its time follows the same rule).

``record_execution`` keeps the observation on the run's case row (what the report reads) and uploads the
summary and output files; here the row store and the Flow attachment upload are replaced by recorders.
"""
from types import SimpleNamespace

from flowgate.infra import db  # noqa: F401  (loaded first: some flowgate modules imported first form a circular import)
from flowgate.ai.invoke import spec_execution
from flowgate.delivery.report.self_check import executor
from flowgate.delivery.verify.runs import evidence, spec
from flowgate.infra.process import command_requests

CASE = "TC-001"
OUTPUT_FILE = f"{CASE}-attempt-1-output.txt"
EXIT_FILE = f"{CASE}-attempt-1-exit.txt"


def record(monkeypatch, exit_code, output, duration_ms=13, output_raw=None):
    """Run ``record_execution`` for one case; returns (uploaded files by name -> bytes, the row observation)."""
    files, observed = {}, {}
    monkeypatch.setattr(evidence.test_runs, "list_cases", lambda run_id: [{"id": 7, "case_no": CASE}])
    monkeypatch.setattr(evidence.test_runs, "update_case_observation", lambda **kw: observed.update(kw))
    monkeypatch.setattr(evidence, "attempt_for", lambda doc_id, case_id, run_id=None: 1)

    def upload(flow_id, part, user, mode, test_evidence):
        files[part.filename] = part.file.read()

    monkeypatch.setattr(evidence.flow, "upload", upload)
    evidence.record_execution({"doc_id": "TS-1", "group_id": "g1"},
                              {"run_id": "run-1", "runner_id": "u1", "locale": "en"},
                              CASE, exit_code, duration_ms, output, output_raw)
    return files, observed


# -- the output evidence file ----------------------------------------------------------------------

def test_output_file_holds_the_five_bytes_printf_hello_printed(monkeypatch):
    files, _ = record(monkeypatch, 0, "hello", output_raw=b"hello")
    assert files[OUTPUT_FILE] == b"hello" and len(files[OUTPUT_FILE]) == 5


def test_output_file_keeps_spaces_and_newlines_as_printed(monkeypatch):
    files, _ = record(monkeypatch, 0, "  first \n\nlast\n", output_raw=b"  first \n\nlast\n")
    assert files[OUTPUT_FILE] == b"  first \n\nlast\n"


def test_long_output_keeps_its_last_lines_unchanged(monkeypatch):
    lines = [f" line {i} \n" for i in range(evidence.OUTPUT_LINES + 50)]
    files, _ = record(monkeypatch, 0, "".join(lines), output_raw="".join(lines).encode("utf-8"))
    assert files[OUTPUT_FILE] == "".join(lines[-evidence.OUTPUT_LINES:]).encode("utf-8")


def test_empty_output_still_writes_the_summary(monkeypatch):
    files, _ = record(monkeypatch, 0, "")
    assert files[OUTPUT_FILE] == files[EXIT_FILE]
    files, _ = record(monkeypatch, 0, "", output_raw=b"")
    assert files[OUTPUT_FILE] == files[EXIT_FILE]


def test_output_file_holds_the_bytes_written_even_when_they_are_not_utf8(monkeypatch):
    written = b"caf\xe9 \x80\xff\r\nend \xfe"
    files, _ = record(monkeypatch, 0, written.decode("utf-8", "ignore"), output_raw=written)
    assert files[OUTPUT_FILE] == written


def test_output_file_keeps_only_the_last_64_kib_of_a_longer_line(monkeypatch):
    # F172-14: one 70000-byte line -> its last 65536 bytes (the line is cut, the bytes kept are unchanged)
    written = b"x" * 10 + b"y" * 69989 + b"\n"
    files, _ = record(monkeypatch, 0, "", output_raw=written)
    assert len(written) == 70000 and executor.OUTPUT_BYTES == 65536
    assert files[OUTPUT_FILE] == written[-65536:] and len(files[OUTPUT_FILE]) == 65536


def test_raw_output_keeps_its_last_lines_unchanged(monkeypatch):
    lines = [b" line %d \r\n" % i for i in range(evidence.OUTPUT_LINES + 50)]
    files, _ = record(monkeypatch, 0, "", output_raw=b"".join(lines))
    assert files[OUTPUT_FILE] == b"".join(lines[-evidence.OUTPUT_LINES:])


def test_pytest_case_output_file_stays_the_text_tail_as_before(monkeypatch):
    # run_pytest passes no bytes: its evidence is not part of F172-12 (only its time is)
    files, _ = record(monkeypatch, 0, "  1 passed \n")
    assert files[OUTPUT_FILE] == b"1 passed\n"


# -- the worker's raw output buffer ------------------------------------------------------------------

def fed_in_chunks(data, size=8192):
    buffer = executor.OutputLines()
    for start in range(0, len(data), size):
        buffer.add(data[start:start + size])
    return buffer


def last_lines(data):
    return b"".join(data.splitlines(keepends=True)[-executor.OUTPUT_LINES:])


def test_buffer_keeps_the_same_last_lines_as_the_whole_output():
    data = b"".join(b"row %d \xff" % i + b"z" * 300 + (b"\r\n", b"\n", b"\r")[i % 3] for i in range(5000)) + b"no end"
    buffer = fed_in_chunks(data)
    assert len(buffer.data) < len(data)               # the buffer dropped whole lines from the front
    assert buffer.value() == last_lines(data) == executor.output_lines(data)
    assert executor.OUTPUT_LINES == evidence.OUTPUT_LINES


def test_buffer_keeps_a_cr_lf_split_between_two_reads_as_one_line_end():
    data = b"".join(b"%d" % i + (b"\r\n", b"\r", b"\n", b"\r\r\n")[i % 4] for i in range(1000)) + b"last\r"
    for size in (1, 2, 3, 7):
        assert fed_in_chunks(data, size).value() == last_lines(data)


def test_one_mib_without_a_newline_holds_at_most_64_kib_and_keeps_its_last_64_kib():
    # F172-14: 1 MiB, no line end, every 8-byte step distinct (a misplaced cut cannot match by chance)
    data = b"".join(b"%07d," % i for i in range(1024 * 1024 // 8))
    assert len(data) == 1024 * 1024 and b"\n" not in data and b"\r" not in data
    buffer, most = executor.OutputLines(), 0
    for start in range(0, len(data), 8192):
        buffer.add(data[start:start + 8192])
        most = max(most, len(buffer.data))
    assert most <= executor.OUTPUT_BYTES + 8192
    assert buffer.value() == data[-65536:] == executor.output_lines(data)


def test_last_lines_longer_than_64_kib_keep_only_their_last_64_kib():
    data = b"".join(bytes([65 + i % 26]) * 6000 + b"\n" for i in range(300)) + b"y" * (2 * 1024 * 1024) + b"\n"
    kept = fed_in_chunks(data).value()
    assert kept == last_lines(data)[-65536:] == data[-65536:] == executor.output_lines(data)
    short = b"".join(b"%d\r\n" % i for i in range(300))          # 200 short lines: the lines rule, unchanged
    assert fed_in_chunks(short).value() == last_lines(short) == evidence.output_bytes(short)


# -- the execution time ------------------------------------------------------------------------------

def test_report_row_and_evidence_summary_carry_the_same_execution_time(monkeypatch):
    files, observed = record(monkeypatch, 0, "hello", duration_ms=13)
    assert observed["duration_ms"] == 13
    assert files[EXIT_FILE].decode("utf-8").rstrip("\n").endswith("Duration: 13 ms")


def test_case_time_is_the_queue_worker_measure_of_the_process():
    assert spec_execution._execution_ms(command_requests.outcome({"status": "completed", "duration_ms": 13})) == 13


def test_case_whose_command_never_ran_has_no_execution_time():
    assert command_requests.outcome({"status": "failed"}).duration_ms is None
    assert spec_execution._execution_ms(SimpleNamespace(duration_ms=None)) == 0


# -- the actual result -------------------------------------------------------------------------------

def test_actual_result_shows_the_output_after_the_exit_code():
    assert spec_execution._with_output("exit 0", "hello") == "exit 0\noutput:\nhello"


def test_actual_result_without_output_is_the_exit_code_alone():
    assert spec_execution._with_output("exit 0", "") == "exit 0"


def test_long_output_in_the_actual_result_keeps_its_end_and_says_it_was_cut():
    keep = spec_execution.ACTUAL_OUTPUT_CHARS
    actual = spec_execution._with_output("exit 1", "a" * 50 + "b" * keep)
    head, _, shown = actual.partition(":\n")
    assert head == f"exit 1\noutput (last {keep} of {keep + 50} chars, truncated)" and shown == "b" * keep


def test_actual_result_stays_in_its_limit_and_keeps_the_output():
    actual = spec_execution._with_output("exit 1, junit 0/1 passed: " + "x" * 5000, "hello")
    assert len(actual) == spec_execution.ACTUAL_CHARS and actual.endswith("\noutput:\nhello")


def test_actual_result_shows_the_bytes_of_the_stream_the_evidence_file_keeps():
    # stderr held one byte that is not UTF-8 (its text tail is empty): the stream is chosen and shown
    assert spec_execution._with_output("exit 0", spec_execution._shown_output(b"\xff", "")) == "exit 0\noutput:\n\\xff"
    assert spec_execution._shown_output(b"caf\xc3\xa9 \xe9\r\n", "caf\u00e9 \r\n") == "caf\u00e9 \\xe9\r\n"


def test_actual_result_of_a_run_that_kept_no_bytes_shows_its_text_tail():
    assert spec_execution._shown_output(None, "hello") == "hello"
    assert spec_execution._shown_output(b"", "") == ""


# -- the report shows the execution time -------------------------------------------------------------

def test_report_lists_a_server_run_case_with_the_time_of_its_evidence_summary(monkeypatch):
    files, observed = record(monkeypatch, 0, "hello", duration_ms=13, output_raw=b"hello")
    row = {"case_id": CASE, "title": "prints hello", "required": True, "execution_mode": "automated",
           "status": "PASS", "actual": "exit 0\noutput:\nhello", "evidence": [], "duration_ms": observed["duration_ms"]}
    manual = {"case_id": "TC-002", "title": "manual", "required": False, "status": "NOT_RUN", "evidence": [],
              "duration_ms": None}
    report = spec.render_report_markdown(doc={"doc_id": "TS-1"}, run={"run_id": "run-1"}, rows=[row, manual],
                                         summary={"overall": "PASS"}, unmapped=[], conflicts=[], title="R",
                                         locale="en")
    assert files[EXIT_FILE].decode("utf-8").rstrip("\n").endswith("Duration: 13 ms")
    assert f"- {CASE} (PASS)\n  - [structured] Duration: 13 ms\n" in report
    assert "- TC-002 (NOT_RUN)\n  - none\n" in report
    assert "| exit 0<br>output:<br>hello |" in report


# -- the Windows measure: from the resume to the exit the kernel recorded -------------------------------

def test_windows_time_runs_from_the_resume_to_the_recorded_exit():
    resumed = 133_000_000_000_000_000                 # FILETIME values, 100 ns units
    assert executor.filetime_ms(resumed, resumed + 12_345_678) == 1234
    assert executor.filetime_ms(resumed, resumed) == 0
    assert executor.filetime_ms(None, resumed) is None and executor.filetime_ms(resumed, None) is None
