import subprocess
import sys

from flowgate.infra.process import stdout_copy


def run_copy(copy_file, *command):
    return subprocess.run([sys.executable, "-I", stdout_copy.__file__, str(copy_file), *command],
                          capture_output=True, timeout=60)


def test_stdout_goes_to_the_file_and_on_to_the_caller(tmp_path):
    copy = tmp_path / "out.txt"
    result = run_copy(copy, sys.executable, "-c", "print('line1'); print('line2')")
    assert result.returncode == 0
    assert result.stdout.replace(b"\r\n", b"\n") == b"line1\nline2\n"
    assert copy.read_bytes().replace(b"\r\n", b"\n") == b"line1\nline2\n"


def test_large_output_is_kept_whole(tmp_path):
    copy = tmp_path / "out.txt"
    result = run_copy(copy, sys.executable, "-c", "print('x' * 100000)")
    assert result.returncode == 0
    assert len(copy.read_bytes().strip()) == 100000
    assert len(result.stdout.strip()) == 100000


def test_exit_code_of_the_command_is_returned(tmp_path):
    result = run_copy(tmp_path / "out.txt", sys.executable, "-c", "import sys; print('x'); sys.exit(7)")
    assert result.returncode == 7


def test_stderr_stays_on_stderr_and_out_of_the_file(tmp_path):
    copy = tmp_path / "out.txt"
    result = run_copy(copy, sys.executable, "-c", "import sys; print('good'); print('bad', file=sys.stderr)")
    assert b"bad" in result.stderr
    assert b"bad" not in copy.read_bytes() and b"good" in copy.read_bytes()


def test_command_reads_no_input(tmp_path):
    copy = tmp_path / "out.txt"
    result = run_copy(copy, sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))")
    assert result.returncode == 0
    assert b"''" in copy.read_bytes()
