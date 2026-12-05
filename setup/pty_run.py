#!/usr/bin/env python3
"""Run a command inside a pseudo-terminal and copy its output to stdout.

    pty_run.py claude remote-control --name Studio

Why: `claude remote-control` expects a terminal; under systemd it has none and would exit.
This gives it one, so systemd can supervise it directly (restart it, start it at boot, log it).
It never reads stdin, so it does not die when systemd gives it no input. Exits with the
command's own exit code, which is what systemd's Restart= logic needs.
"""
import os
import pty
import sys


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    pid, fd = pty.fork()
    if pid == 0:
        os.environ.setdefault("TERM", "xterm-256color")
        os.execvp(sys.argv[1], sys.argv[1:])
    while True:
        try:
            data = os.read(fd, 65536)
        except OSError:  # EIO: the child closed the terminal (it exited)
            break
        if not data:
            break
        try:
            os.write(1, data)
        except OSError:
            pass
    _, status = os.waitpid(pid, 0)
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    return 128 + os.WTERMSIG(status) if os.WIFSIGNALED(status) else 1


if __name__ == "__main__":
    sys.exit(main())
