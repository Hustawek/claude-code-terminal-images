#!/usr/bin/env python3
"""chat-pictures painter, run by iTerm2 (Scripts menu, or Scripts/AutoLaunch).

The chat-pictures mod in Claude Code (on a server, seen through mosh or ssh) fills a box
under each picture it shows with kitty image placeholders: U+10EEEE in every cell,
the cell's row and column as diacritics, the picture's number as the text colour.
It copies the picture to <shared folder>/<id>.png, which a sync tool (Syncthing,
for one) brings to this Mac once. Each box row ends in two blank cells carrying invisible
marks (U+E0100 on): the picture's id, then the row's number and the box's size.

This script watches every iTerm2 session for those marks. The first time a picture
shows up in a session, it sends iTerm2 the picture from this Mac's disk with the
kitty graphics protocol, injected locally: the picture never travels through mosh.
From then on iTerm2 draws it in the placeholder cells itself, wherever the chat
scrolls them. It sends a picture again when its box or the window changes size.

The shared folder: CHAT_PICTURES_DIR, else the first line of
~/.config/chat-pictures/folder, else ~/claude-pictures (a leading ~ is the home folder).
Log: <shared folder>/painter.log.
"""

import asyncio
import base64
import fcntl
import os
import re
import time

import iterm2
import objc
import Quartz
from Foundation import NSData, NSMutableData
from iterm2 import api_pb2, rpc
from iterm2.notifications import (
    async_subscribe_to_screen_update_notification,
    async_unsubscribe,
)
from iterm2.screen import ScreenContents


def shared_folder():
    configured = os.environ.get("CHAT_PICTURES_DIR", "")
    if not configured:
        try:
            with open(os.path.expanduser("~/.config/chat-pictures/folder")) as f:
                configured = f.readline().strip()
        except OSError:
            pass
    return os.path.expanduser(configured or "~/claude-pictures")


PICS = shared_folder()
LOG = os.path.join(PICS, "painter.log")
MARK = 0xE0100  # the tag marks are U+E0100 + a number
MARKS = re.compile("[\U000e0100-\U000e01ef]")
# A row tag: 8 id marks (one per hex digit), maybe a blank, then row, rows, columns.
# iTerm2 keeps all 11 marks in the first of the tag's two cells.
TAG = re.compile(
    "([\U000e0100-\U000e010f]{8})[^\U000e0100-\U000e01ef]?([\U000e0100-\U000e01ef]{3})"
)
CAPTION = re.compile(r"\[pic ([0-9a-f]{8}) (\d+)x(\d+)\]")
CHECK = 1.0  # while a picture is still on its way, look again this often
PX_PER_COLUMN = 20  # pictures wider than this many pixels per box column are scaled down
CHUNK = 4096  # kitty: at most this much base64 per escape code


def log(message):
    try:
        os.makedirs(PICS, exist_ok=True)
        if os.path.exists(LOG) and os.path.getsize(LOG) > 2_000_000:
            os.replace(LOG, LOG + ".old")
        with open(LOG, "a") as f:
            f.write(time.strftime("%H:%M:%S ") + message + "\n")
    except OSError:
        pass


def image_number(pid):
    """The kitty image number the mod puts in the placeholders' colour."""
    return int(pid[:6], 16) or 1


# --- The picture -----------------------------------------------------------------

def png_for(pid, columns):
    """The PNG to send: the file as it is, or scaled down when it is much wider than
    the box can show. None while Syncthing hasn't brought the file yet."""
    path = os.path.join(PICS, pid + ".png")
    try:
        with open(path, "rb") as f:
            png = f.read()
    except OSError:
        return None
    if not png.startswith(b"\x89PNG"):
        return None
    with objc.autorelease_pool():
        source = Quartz.CGImageSourceCreateWithData(
            NSData.dataWithBytes_length_(png, len(png)), None
        )
        image = source and Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
        if image is None:
            return None
        width, height = Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image)
        to_width = columns * PX_PER_COLUMN
        if width <= to_width:
            return png
        to_height = max(1, round(height * to_width / width))
        context = Quartz.CGBitmapContextCreate(
            None, to_width, to_height, 8, 0,
            Quartz.CGColorSpaceCreateDeviceRGB(),
            Quartz.kCGImageAlphaPremultipliedLast,
        )
        Quartz.CGContextSetInterpolationQuality(context, Quartz.kCGInterpolationHigh)
        Quartz.CGContextDrawImage(context, Quartz.CGRectMake(0, 0, to_width, to_height), image)
        out = NSMutableData.data()
        destination = Quartz.CGImageDestinationCreateWithData(out, "public.png", 1, None)
        Quartz.CGImageDestinationAddImage(
            destination, Quartz.CGBitmapContextCreateImage(context), None
        )
        Quartz.CGImageDestinationFinalize(destination)
        return bytes(out)


def transmit_seq(number, columns, rows, png):
    """kitty graphics: send the PNG as image `number` with a virtual placement of
    columns x rows cells, which the placeholders show; no replies (q=2), so nothing
    is typed back into the program."""
    data = base64.b64encode(png)
    chunks = [data[i : i + CHUNK] for i in range(0, len(data), CHUNK)]
    out = []
    for n, chunk in enumerate(chunks):
        more = 1 if n < len(chunks) - 1 else 0
        if n == 0:
            keys = b"a=T,U=1,f=100,t=d,i=%d,c=%d,r=%d,q=2,m=%d" % (number, columns, rows, more)
        else:
            keys = b"m=%d" % more
        out.append(b"\x1b_G" + keys + b";" + chunk + b"\x1b\\")
    return b"".join(out)


# --- Reading the screen ----------------------------------------------------------

def row_tag(text):
    """(id, row, rows, columns) if this line's text holds a picture row's tag."""
    m = TAG.search(text)
    if not m:
        return None
    k, rows, columns = (ord(c) - MARK for c in m.group(2))
    if k >= rows:
        return None
    return ("".join("%x" % (ord(c) - MARK) for c in m.group(1)), k, rows, columns)


class Painter:
    """One iTerm2 session: which pictures it has been sent."""

    def __init__(self, connection, session, wake):
        self.connection, self.session, self.wake = connection, session, wake
        self.sid = session.session_id[:8]
        self.sent = {}  # id -> (columns, rows, screen size) it was sent for
        self.pending = False  # a picture on screen isn't here yet: look again in CHECK seconds
        self.check = set()  # ids to look at once more after sending, for the log
        self.said = set()  # one-time log lines already written

    def once(self, key, message):
        if key not in self.said:
            self.said.add(key)
            log(f"{self.sid} {message}")

    async def contents(self, style):
        result = await rpc.async_get_screen_contents(
            self.connection, self.session.session_id, None, style
        )
        response = result.get_buffer_response
        if response.status != api_pb2.GetBufferResponse.Status.Value("OK"):
            raise RuntimeError(api_pb2.GetBufferResponse.Status.Name(response.status))
        return ScreenContents(response)

    async def look(self):
        screen = await self.contents(style=bool(self.check))
        lines = [screen.line(y) for y in range(screen.number_of_lines)]
        boxes = {}  # id -> (columns, rows, first row seen)
        for y, line in enumerate(lines):
            text = line.string
            if not MARKS.search(text):
                continue
            tag = row_tag(text)
            if tag is None:
                self.once(("badtag", y), f"row {y} has marks but no tag: {text[-40:]!r}")
                continue
            pid, k, rows, columns = tag
            boxes.setdefault(pid, (columns, rows, y))
            self.once(("tags", pid), f"{pid} tags read fine (row {y}: {k} of {rows}, {columns} wide)")
        if not boxes:
            self.diagnose(lines)
            return
        if self.check:
            self.report(lines, boxes)
        # The window's size as iTerm2 reports it (the text on screen doesn't tell it).
        size = (
            await self.session.async_get_variable("rows"),
            await self.session.async_get_variable("columns"),
        )
        self.pending = False
        for pid, (columns, rows, _) in boxes.items():
            if self.sent.get(pid) == (columns, rows, size):
                continue
            started = time.time()
            png = await asyncio.to_thread(png_for, pid, columns)
            if png is None:
                self.pending = True
                self.once(("missing", pid), f"{pid} on screen, file not here yet")
                continue
            why = "first time" if pid not in self.sent else "box or window changed size"
            await self.session.async_inject(transmit_seq(image_number(pid), columns, rows, png))
            self.sent[pid] = (columns, rows, size)
            self.check.add(pid)
            self.wake.set()  # look once more, to log what the box cells hold now
            log(
                f"{self.sid} sent {pid} as kitty image {image_number(pid)} for {columns}x{rows} cells "
                f"({len(png) // 1024} KB, {why}) in {1000 * (time.time() - started):.0f} ms"
            )

    def report(self, lines, boxes):
        """Once per picture after sending it: what its first box cells read as, for the log."""
        for pid in list(self.check):
            if pid not in boxes:
                continue
            self.check.discard(pid)
            y = boxes[pid][2]
            line = lines[y]
            cells = []
            for x in range(3):
                try:
                    text = line.string_at(x)
                except IndexError:
                    break
                style = line.style_at(x)
                cells.append(([hex(ord(c)) for c in text], style.image if style else None))
            self.once(("report", pid), f"{pid} row {y}: first cells read {cells!r}")

    def diagnose(self, lines):
        """A caption on screen but no tags: say what the line under it holds."""
        for y, line in enumerate(lines[:-1]):
            for m in CAPTION.finditer(line.string):
                below = lines[y + 1].string
                self.once(
                    ("notags", m.group(1)),
                    f"{m.group(1)} caption at row {y} but no tags; the line under it ends "
                    f"{[hex(ord(c)) for c in below[-16:]]!r}",
                )


async def watch(connection, session_id):
    app = await iterm2.async_get_app(connection)
    session = app.get_session_by_id(session_id)
    if session is None:
        return
    wake = asyncio.Event()

    async def on_update(_connection, _message):
        wake.set()

    token = await async_subscribe_to_screen_update_notification(
        connection, on_update, session_id
    )
    painter = Painter(connection, session, wake)
    log(f"{painter.sid} watching")
    wake.set()
    try:
        while True:
            try:
                await asyncio.wait_for(
                    wake.wait(), timeout=CHECK if painter.pending else None
                )
            except asyncio.TimeoutError:
                pass
            wake.clear()
            try:
                await painter.look()
            except Exception as error:  # keep watching; say what went wrong
                if "SESSION_NOT_FOUND" in repr(error):
                    log(f"{painter.sid} closed")
                    return
                log(f"{painter.sid} error: {error!r}")
                await asyncio.sleep(0.5)
    finally:
        try:
            await async_unsubscribe(connection, token)
        except Exception:
            pass


_lock = None  # held while this painter runs


async def main(connection):
    global _lock
    # Two painters would send every picture twice: only the first one started runs.
    _lock = open(os.path.join(os.environ.get("TMPDIR", "/tmp"), "chat-pictures-painter.lock"), "w")
    try:
        fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        log("another painter is already running; this one stops")
        return
    log("painter started (kitty placeholders)")
    app = await iterm2.async_get_app(connection)
    await iterm2.EachSessionOnceMonitor.async_foreach_session_create_task(
        app, lambda sid: watch(connection, sid)
    )


if __name__ == "__main__":
    iterm2.run_forever(main)
