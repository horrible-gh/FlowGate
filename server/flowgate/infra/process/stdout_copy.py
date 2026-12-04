"""Run a command and copy its whole stdout to a file as well (test card cases, F127-6).

``python -I stdout_copy.py <file> <argv...>``: the command's stdout goes on to this process's
stdout (the queue's output tail) and, whole, to ``<file>`` (what a case's assert grades); stderr
and the exit code are the command's. The queue's controller starts it as the command itself, so
the command is its child and inside the same limits. Standard library only.
"""
import os
import subprocess
import sys


def _command(argv):
    """A ``cmd.exe /c`` argv joined like ``executor.command_line``; any other argv as given."""
    if (os.name == "nt" and len(argv) == 3 and argv[1].lower() == "/c"
            and os.path.basename(argv[0]).lower() in ("cmd", "cmd.exe")):
        return f'{argv[0]} /c "{argv[2]}"'
    return argv


def main(args):
    path, argv = args[0], args[1:]
    out = sys.stdout.buffer
    with open(path, "wb") as copy:
        proc = subprocess.Popen(_command(argv), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        read = getattr(proc.stdout, "read1", proc.stdout.read)
        while True:
            data = read(8192)
            if not data:
                break
            copy.write(data)
            out.write(data)
            out.flush()
        code = proc.wait()
    return 128 - code if code < 0 else code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
