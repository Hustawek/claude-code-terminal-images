#!/usr/bin/env python3
"""Runs a program (Claude Code) in its own terminal and passes its output on with
one change: the stand-in the chat-pictures mod draws, a space carrying U+E01EF,
becomes U+10EEEE, kitty's image placeholder, which Claude Code's Text refuses.
Both are one cell wide, so nothing on screen moves. Keys, window size changes and
the exit status pass through unchanged.

    placeholders.py claude [arguments...]
"""

import errno
import fcntl
import os
import pty
import select
import signal
import sys
import termios
import tty

STAND_IN = " \U000e01ef".encode()
PLACEHOLDER = "\U0010eeee".encode()
FLUSH = 0.005  # seconds a possible stand-in split across reads waits for its rest


def held_back(data):
    """How many trailing bytes could start a stand-in whose rest hasn't come yet."""
    for n in range(min(len(STAND_IN) - 1, len(data)), 0, -1):
        if STAND_IN.startswith(data[-n:]):
            return n
    return 0


def write_all(fd, data):
    while data:
        try:
            data = data[os.write(fd, data) :]
        except InterruptedError:
            continue


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    pid, child = pty.fork()
    if pid == 0:
        try:
            os.execvp(sys.argv[1], sys.argv[1:])
        finally:
            os._exit(127)
    interactive = os.isatty(0)

    def resize(*_):
        if interactive:
            size = fcntl.ioctl(0, termios.TIOCGWINSZ, b"\0" * 8)
            fcntl.ioctl(child, termios.TIOCSWINSZ, size)

    signal.signal(signal.SIGWINCH, resize)
    resize()
    saved = termios.tcgetattr(0) if interactive else None
    if interactive:
        tty.setraw(0)
    inputs = [0, child]
    pending = b""
    try:
        while True:
            try:
                ready, _, _ = select.select(inputs, [], [], FLUSH if pending else None)
            except InterruptedError:
                continue
            if not ready:
                write_all(1, pending)
                pending = b""
                continue
            if 0 in ready:
                data = os.read(0, 65536)
                if data:
                    write_all(child, data)
                else:
                    inputs.remove(
                        0
                    )  # no more input; keep showing output until the program ends
            if child in ready:
                try:
                    data = os.read(child, 65536)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    data = b""
                if not data:
                    break
                data = (pending + data).replace(STAND_IN, PLACEHOLDER)
                keep = held_back(data)
                pending = data[len(data) - keep :] if keep else b""
                write_all(1, data[: len(data) - keep])
    finally:
        write_all(1, pending)
        if saved is not None:
            termios.tcsetattr(0, termios.TCSADRAIN, saved)
    _, status = os.waitpid(pid, 0)
    sys.exit(os.waitstatus_to_exitcode(status))


if __name__ == "__main__":
    main()
